"""The worker's database session bound to one package (temporary packages, slice 3, part 2a;
migration 0039).

The task that reads a draft package signs in as `app_worker`. What ties it to its one
package is the token of a live grant of a `ready` package, checked again on every use; what
it may then write is a usage row for that package and the record of its read, and nothing
else. Tried here as each role against a real PostgreSQL.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import text

from assay_db import grants, packages
from assay_db.roles import APP_TENANT, APP_WORKER
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    _seed,
    requires_db,
)
from tests.unit.test_db_migration_0037 import NOW, Tenant, _clean, verdict
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import _admin, _bind, _claim, _document, worker
from tests.unit.test_db_worker_stage3 import OTHER_PROFILE, PROFILE, add_model, choose
from tests.unit.test_package_grants import claim, ready

pytestmark = requires_db

ROW_SECURITY = "row-level security"
PERMISSION = "permission denied"
REFUSED = "package grant refused"
OTHER_ROLES = ("platform_reader", "platform_writer", "platform_view_owner", "audit_writer", "tss")
NEW_FUNCTIONS = ("bind_package_worker", "bound_package", "bound_package_tenant")
COUNTS = (
    "files",
    "pages",
    "pages_ocr",
    "pages_unread",
    "fields",
    "fields_flagged",
    "model_calls",
)

MODEL_CALL = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, package_id, page_no, input_tokens, output_tokens, cost, request_id) "
    "VALUES (%s, %s, 'bedrock', 'Converse', %s, 'profile', %s, %s, 1, 120, 30, 0.000297, 'req-1')"
)
TEXTRACT_CALL = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
    "package_id, page_no, input_tokens, output_tokens, units, unit, unit_price, "
    "cost, request_id) VALUES (%s, 'ingest', 'textract', 'DetectDocumentText', '1.0', %s, "
    "1, 0, 0, 1, 'page', 0.0015, 0.0015, 'req-1')"
)
# A usage row with nothing but what the table requires, as a role that sees every row.
BARE = (
    "INSERT INTO assay.ai_usage (tenant_id, job, package_id, service, operation, input_tokens, "
    "output_tokens, units, unit, unit_price, cost) "
    "VALUES (%s, 'ingest', %s, 'textract', 'DetectDocumentText', 0, 0, 1, 'page', 0, 0)"
)
READ = (
    "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason, files, pages, "
    "pages_ocr, pages_unread, fields, fields_flagged, model_calls) "
    "VALUES (%s, %s, %s, %s, 2, 5, 1, 0, 14, 1, 4)"
)


@pytest.fixture(scope="module")
def db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own: these tests give tenants models, packages and usage
    rows, and other modules count the shared database's rows."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        first = _bootstrap_as_master(name)
        _migrate(name)
        url = _conninfo(name)
        yield TestDb(
            name=name,
            url=url,
            seed=_seed(url),
            roles_after_failed_attempt=db.roles_after_failed_attempt,
            first_bootstrap=first,
        )
    finally:
        _drop_database(name)


@pytest.fixture
def clean(db: TestDb, a: Tenant) -> Iterator[None]:
    """Asked for after `a`, so it runs before `a`'s own cleaning: what names a package goes
    before the packages do."""
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    yield
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.ai_usage WHERE package_id IS NOT NULL")
        conn.execute("DELETE FROM assay.package_grants")
        conn.execute("UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    _clean(db)


def claimed(db: TestDb, tenant: uuid.UUID, document: uuid.UUID) -> str:
    """A worker slot for a document's attempt, and its token."""
    token = _claim(db, tenant, document)
    assert token
    return token


def bind(conn: psycopg.Connection, package: uuid.UUID, token: str | None) -> uuid.UUID:
    row = conn.execute("SELECT pipeline.bind_package_worker(%s, %s)", (package, token)).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def bound_to(conn: psycopg.Connection) -> tuple[Any, Any]:
    row = conn.execute(
        "SELECT pipeline.bound_package_tenant(), pipeline.bound_package()"
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def document_of(conn: psycopg.Connection) -> tuple[Any, Any]:
    row = conn.execute("SELECT pipeline.bound_tenant(), pipeline.bound_document()").fetchone()
    assert row is not None
    return row[0], row[1]


def models(db: TestDb) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Each tenant with its own selected ingest model, and one nobody selected."""
    model_a, model_b = add_model(db, PROFILE), add_model(db, OTHER_PROFILE, price_in="3.30")
    choose(db, db.seed.tenant_a, model_a)
    choose(db, db.seed.tenant_b, model_b)
    return model_a, model_b, add_model(db, PROFILE)


def end(a: Tenant, package: uuid.UUID, how: str) -> None:
    """The package stops being ready, or its grant stops being live."""
    with a.tx() as conn:
        if how == "withdrawn":
            assert packages.withdraw(conn, package, NOW)
        elif how in ("refused", "expired"):
            reason = {"refused": "threat_found", "expired": "period_over"}[how]
            conn.execute(
                text(
                    "UPDATE assay.packages SET status = :s, reason = :r, ended_at = now() "
                    "WHERE id = :id"
                ),
                {"s": how, "r": reason, "id": package},
            )
        elif how == "grant_ended":
            conn.execute(
                text("UPDATE assay.package_grants SET ended_at = now() WHERE package_id = :id"),
                {"id": package},
            )
        else:
            raise AssertionError(how)


ENDINGS = ("withdrawn", "refused", "expired", "grant_ended", "grant_expired", "claimed_again")


def ended(db: TestDb, a: Tenant, package: uuid.UUID, how: str) -> None:
    if how == "grant_expired":
        _admin(
            db,
            "UPDATE assay.package_grants SET expires_at = now() - interval '1 second' "
            "WHERE package_id = %s",
            package,
        )
    elif how == "claimed_again":
        assert claim(a, package)  # a second claim ends the first grant: its token is dead
    else:
        end(a, package, how)


# --- The binding ---------------------------------------------------------------------------------


def test_a_live_grant_of_a_ready_package_binds_the_session_to_that_package(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    package, other = ready(a, files=2), ready(b)
    token = claim(a, package)
    claim(b, other)
    with worker(db) as conn:
        assert bound_to(conn) == (None, None)
        assert bind(conn, package, token) == a.tenant
        assert bound_to(conn) == (a.tenant, package)
        # Bound to a package is bound to no document, and no document is seen.
        assert document_of(conn) == (None, None)
        assert conn.execute("SELECT count(*) FROM assay.documents").fetchone() == (0,)
        # It still names no tenant for itself.
        conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(b.tenant),))
        assert bound_to(conn) == (a.tenant, package)
    # The binding ends with the session.
    with worker(db) as conn:
        assert bound_to(conn) == (None, None)


@pytest.mark.parametrize("role", [APP_TENANT, *OTHER_ROLES])
def test_only_app_worker_may_bind_or_ask_what_it_is_bound_to(db: TestDb, role: str) -> None:
    for call in (
        f"SELECT pipeline.bind_package_worker('{uuid.uuid4()}', 'token')",
        "SELECT pipeline.bound_package()",
        "SELECT pipeline.bound_package_tenant()",
    ):
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(call)


def test_a_token_that_is_not_the_packages_binds_nothing(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    package, other = ready(a), ready(b)
    token, other_token = claim(a, package), claim(b, other)
    never_claimed = ready(a)
    for presented in (
        (package, token + "x"),
        (package, other_token),
        (other, token),
        (never_claimed, token),
        (uuid.uuid4(), token),
        (package, grants.token_hash(token)),  # the stored hash is no token
        (package, f"{package}:{token}"),
        (package, ""),
        (package, None),
    ):
        with worker(db) as conn:
            with pytest.raises(errors.InsufficientPrivilege, match=REFUSED) as refused:
                bind(conn, *presented)
            # The refusal says nothing of what was presented.
            assert token not in str(refused.value) and str(package) not in str(refused.value)
            assert bound_to(conn) == (None, None)


def test_a_package_that_is_not_ready_yet_binds_nothing(db: TestDb, a: Tenant, clean: None) -> None:
    made = a.make("envelope", "paystub")
    verdict(a, made, 0, "clean")  # one of two files: still uploading
    token = claim(a, made.package_id)
    with worker(db) as conn:
        with pytest.raises(errors.InsufficientPrivilege, match=REFUSED):
            bind(conn, made.package_id, token)
        verdict(a, made, 1, "clean")
        assert bind(conn, made.package_id, token) == a.tenant


@pytest.mark.parametrize("how", ENDINGS)
def test_a_bound_session_is_bound_to_nothing_once_its_package_or_grant_is_over(
    db: TestDb, a: Tenant, clean: None, how: str
) -> None:
    """Checked again on every use: the session that was reading when the package was
    withdrawn, refused or expired, or when its grant ended, writes nothing more."""
    model_a, _, _ = models(db)
    package = ready(a)
    token = claim(a, package)
    with worker(db) as conn:
        bind(conn, package, token)
        conn.execute(MODEL_CALL, (a.tenant, "ingest", model_a, "extract", package))
        conn.execute(READ, (a.tenant, package, "read", None))
        ended(db, a, package, how)
        assert bound_to(conn) == (None, None)
        assert conn.execute("SELECT * FROM pipeline.worker_model()").fetchall() == []
        assert conn.execute("SELECT * FROM pipeline.worker_limits()").fetchall() == []
        for statement, values in (
            (MODEL_CALL, (a.tenant, "ingest", model_a, "extract", package)),
            (TEXTRACT_CALL, (a.tenant, package)),
            (READ, (a.tenant, package, "failed", "package_ended")),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(statement, values)
        # And the same token binds no new session.
        with worker(db) as fresh, pytest.raises(errors.InsufficientPrivilege, match=REFUSED):
            bind(fresh, package, token)


def test_a_session_is_bound_to_a_document_or_to_a_package_and_never_to_both(
    db: TestDb, a: Tenant, clean: None
) -> None:
    s = db.seed
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    document_token = claimed(db, s.tenant_a, document)
    package = ready(a)
    token = claim(a, package)

    # A document's session that then binds a package has lost its document.
    with worker(db) as conn:
        _bind(conn, document, 1, document_token)
        assert document_of(conn) == (s.tenant_a, document)
        assert bound_to(conn) == (None, None)
        bind(conn, package, token)
        assert bound_to(conn) == (a.tenant, package)
        assert document_of(conn) == (None, None)
        assert conn.execute("SELECT count(*) FROM assay.documents").fetchone() == (0,)

    # A package's session that then binds a document has lost its package.
    with worker(db) as conn:
        bind(conn, package, token)
        _bind(conn, document, 1, document_token)
        assert document_of(conn) == (s.tenant_a, document)
        assert bound_to(conn) == (None, None)

    # A session that sets both settings by hand is bound to the document alone: it holds
    # both tokens, and gains nothing a second session would not have.
    with worker(db) as conn:
        conn.execute(
            "SELECT set_config('app.worker_grant', %s, false), "
            "set_config('app.package_grant', %s, false)",
            (f"{document}:1:{document_token}", f"{package}:{token}"),
        )
        assert document_of(conn) == (s.tenant_a, document)
        assert bound_to(conn) == (None, None)

    # A refused bind changes nothing: the session stays where it was.
    with worker(db) as conn:
        _bind(conn, document, 1, document_token)
        with pytest.raises(errors.InsufficientPrivilege, match=REFUSED):
            bind(conn, package, token + "x")
        assert document_of(conn) == (s.tenant_a, document)
        assert bound_to(conn) == (None, None)


def test_a_document_token_binds_no_package_and_a_package_token_no_document(
    db: TestDb, a: Tenant, clean: None
) -> None:
    s = db.seed
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    document_token = claimed(db, s.tenant_a, document)
    package = ready(a)
    token = claim(a, package)
    with worker(db) as conn:
        with pytest.raises(errors.InsufficientPrivilege, match=REFUSED):
            bind(conn, package, document_token)
        with pytest.raises(errors.InsufficientPrivilege, match=REFUSED):
            bind(conn, document, document_token)
        with pytest.raises(errors.InsufficientPrivilege):
            _bind(conn, package, 1, token)
        with pytest.raises(errors.InsufficientPrivilege):
            _bind(conn, document, 1, token)
        assert bound_to(conn) == (None, None) and document_of(conn) == (None, None)


# --- The model and the page limit ----------------------------------------------------------------


def test_the_two_lookups_answer_a_packages_session_for_its_tenant(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    model_a, model_b, _ = models(db)
    _admin(db, "UPDATE assay.tenants SET max_pages = 40 WHERE id = %s", a.tenant)
    try:
        package, other = ready(a), ready(b)
        token, other_token = claim(a, package), claim(b, other)
        with worker(db) as conn:
            assert conn.execute("SELECT * FROM pipeline.worker_model()").fetchall() == []
            assert conn.execute("SELECT * FROM pipeline.worker_limits()").fetchall() == []
            bind(conn, package, token)
            [row] = conn.execute("SELECT * FROM pipeline.worker_model()").fetchall()
            assert row[0] == model_a and len(row) == 8
            assert conn.execute("SELECT * FROM pipeline.worker_limits()").fetchall() == [(40,)]
            bind(conn, other, other_token)
            [row] = conn.execute("SELECT model_id FROM pipeline.worker_model()").fetchall()
            assert row == (model_b,)
    finally:
        _admin(db, "UPDATE assay.tenants SET max_pages = 100 WHERE id = %s", a.tenant)


def test_the_two_lookups_answer_a_documents_session_as_before(
    db: TestDb, a: Tenant, clean: None
) -> None:
    """One row, the document's tenant's, also when the same tenant has a live package grant
    this session does not hold."""
    model_a, _, _ = models(db)
    s = db.seed
    package = ready(a)
    claim(a, package)
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    document_token = claimed(db, s.tenant_a, document)
    with worker(db) as conn:
        _bind(conn, document, 1, document_token)
        rows = conn.execute("SELECT model_id FROM pipeline.worker_model()").fetchall()
        assert rows == [(model_a,)]
        assert len(conn.execute("SELECT * FROM pipeline.worker_limits()").fetchall()) == 1


@pytest.mark.parametrize("case", ["none_selected", "not_available", "retired_in_list"])
def test_a_tenant_with_no_usable_ingest_model_gets_none_for_a_package(
    db: TestDb, a: Tenant, clean: None, case: str
) -> None:
    model_a, _, unselected = models(db)
    if case == "none_selected":
        choose(db, a.tenant, None)
    elif case == "not_available":
        choose(db, a.tenant, model_a, available=("query",))
    else:
        # Selected and available, and no ingest model: the catalog says query alone.
        query_only = add_model(db, PROFILE, jobs=("query",))
        choose(db, a.tenant, query_only)
    package = ready(a)
    token = claim(a, package)
    with worker(db) as conn:
        bind(conn, package, token)
        assert conn.execute("SELECT * FROM pipeline.worker_model()").fetchall() == []
        # There is no fallback: no model call can be recorded, for any model.
        for model in (model_a, unselected):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(MODEL_CALL, (a.tenant, "ingest", model, "extract", package))


# --- A package's usage rows ----------------------------------------------------------------------


def usage(db: TestDb, package: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT service, job, step, model_id, document_id, attempt, units FROM assay.ai_usage "
            "WHERE package_id = %s ORDER BY service, step",
            (package,),
        ).fetchall()


def test_the_worker_records_its_bound_packages_calls_and_nothing_else(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    model_a, model_b, unselected = models(db)
    package, sibling, other = ready(a), ready(a), ready(b)
    token = claim(a, package)
    claim(a, sibling)
    claim(b, other)
    with worker(db) as conn:
        bind(conn, package, token)
        conn.execute(MODEL_CALL, (a.tenant, "ingest", model_a, "extract", package))
        conn.execute(TEXTRACT_CALL, (a.tenant, package))
        refused: list[tuple[str, tuple[Any, ...]]] = [
            # Another package of its tenant, another tenant's, and no package at all.
            (MODEL_CALL, (a.tenant, "ingest", model_a, "extract", sibling)),
            (TEXTRACT_CALL, (a.tenant, sibling)),
            (MODEL_CALL, (b.tenant, "ingest", model_b, "extract", other)),
            (MODEL_CALL, (b.tenant, "ingest", model_a, "extract", package)),
            (TEXTRACT_CALL, (b.tenant, package)),
            (MODEL_CALL, (a.tenant, "ingest", model_a, "extract", None)),
            (TEXTRACT_CALL, (a.tenant, None)),
            # A model that is not its tenant's selected one, and a call with no step.
            (MODEL_CALL, (a.tenant, "ingest", unselected, "extract", package)),
            (MODEL_CALL, (a.tenant, "ingest", model_b, "extract", package)),
            (MODEL_CALL, (a.tenant, "ingest", model_a, None, package)),
            # No embedding is made for a package.
            (MODEL_CALL, (a.tenant, "embed", model_a, "embed", package)),
        ]
        for statement, values in refused:
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(statement, values)
        # It reads none of it, changes none of it, and dates no row itself.
        for statement in (
            "SELECT count(*) FROM assay.ai_usage",
            "SELECT package_id FROM assay.ai_usage",
            "UPDATE assay.ai_usage SET cost = 0",
            "DELETE FROM assay.ai_usage",
            "INSERT INTO assay.ai_usage (tenant_id, job, package_id, at) VALUES "
            f"('{a.tenant}', 'ingest', '{package}', now())",
            "INSERT INTO assay.ai_usage (tenant_id, job, package_id, summary_id) VALUES "
            f"('{a.tenant}', 'ingest', '{package}', '{uuid.uuid4()}')",
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(statement)
    assert usage(db, package) == [
        ("bedrock", "ingest", "extract", model_a, None, None, None),
        ("textract", "ingest", None, None, None, None, 1),
    ]
    assert usage(db, sibling) == [] and usage(db, other) == []


def test_a_documents_session_records_nothing_for_a_package(
    db: TestDb, a: Tenant, clean: None
) -> None:
    model_a, _, _ = models(db)
    s = db.seed
    package = ready(a)
    claim(a, package)
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    document_token = claimed(db, s.tenant_a, document)
    with worker(db) as conn:
        _bind(conn, document, 1, document_token)
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(MODEL_CALL, (a.tenant, "ingest", model_a, "extract", package))
        # Its own document's row with a package beside it is no row at all.
        with pytest.raises(errors.CheckViolation, match="ck_ai_usage_package"):
            conn.execute(
                "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, "
                "model_version, step, document_id, attempt, package_id, page_no, input_tokens, "
                "output_tokens, cost, request_id) VALUES (%s, 'ingest', 'bedrock', 'Converse', "
                "%s, 'profile', 'extract', %s, 1, %s, 1, 1, 1, 0.000001, 'req-1')",
                (a.tenant, model_a, document, package),
            )
    assert usage(db, package) == []


@pytest.mark.parametrize(
    "also",
    [
        "job = 'query'",
        "job = 'analysis'",
        "attempt = 1",
        "chat_audit_id = gen_random_uuid()",
        "analysis_id = gen_random_uuid()",
        "summary_id = gen_random_uuid()",
    ],
)
def test_a_packages_usage_row_is_the_ingest_jobs_and_names_nothing_else_for_every_role(
    db: TestDb, a: Tenant, clean: None, also: str
) -> None:
    package = ready(a)
    with psycopg.connect(db.url) as conn:
        conn.execute(
            BARE,
            (a.tenant, package),
        )
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                f"UPDATE assay.ai_usage SET {also} WHERE package_id = %s",  # nosec B608
                (package,),
            )
        conn.rollback()


def test_a_usage_row_outlives_its_package(db: TestDb, a: Tenant, clean: None) -> None:
    """A cost record: no foreign key, so it stays whatever becomes of the package."""
    package = uuid.uuid4()  # no such package
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute(
            BARE,
            (a.tenant, package),
        )
    assert len(usage(db, package)) == 1


def test_the_tenant_reads_its_own_packages_usage_and_no_other_role_gained_the_column(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    model_a, _, _ = models(db)
    package = ready(a)
    token = claim(a, package)
    with worker(db) as conn:
        bind(conn, package, token)
        conn.execute(MODEL_CALL, (a.tenant, "ingest", model_a, "extract", package))
    query = text("SELECT count(*) FROM assay.ai_usage WHERE package_id = :id")
    with a.tx() as conn:
        assert conn.execute(query, {"id": package}).scalar_one() == 1
    with b.tx() as conn:
        assert conn.execute(query, {"id": package}).scalar_one() == 0
    with psycopg.connect(db.url) as conn:
        holders = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT grantee, privilege_type FROM information_schema.column_privileges "
                "WHERE table_schema = 'assay' AND table_name = 'ai_usage' "
                "AND column_name = 'package_id' AND grantee <> 'migrator'"
            )
        }
        # No view in schema `platform` shows it.
        views = conn.execute(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = 'platform' "
            "AND column_name = 'package_id'"
        ).fetchall()
    assert holders == {
        (APP_WORKER, "INSERT"),
        (APP_TENANT, "SELECT"),
        (APP_TENANT, "INSERT"),
        (APP_TENANT, "UPDATE"),
    }
    assert views == []


# --- The record of a read ------------------------------------------------------------------------


def reads(db: TestDb, package: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT outcome, reason, files, pages, pages_ocr, pages_unread, fields, "
            "fields_flagged, model_calls FROM assay.package_reads WHERE package_id = %s "
            "ORDER BY at",
            (package,),
        ).fetchall()


def test_the_worker_writes_its_bound_packages_read_and_reads_nothing(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    package, sibling, other = ready(a), ready(a), ready(b)
    token = claim(a, package)
    claim(a, sibling)
    claim(b, other)
    with worker(db) as conn:
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(READ, (a.tenant, package, "read", None))  # unbound
        bind(conn, package, token)
        conn.execute(READ, (a.tenant, package, "read", None))
        conn.execute(READ, (a.tenant, package, "failed", "page_unreadable"))
        for values in (
            (a.tenant, sibling, "read", None),
            (b.tenant, other, "read", None),
            (b.tenant, package, "read", None),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(READ, values)
        for statement in (
            "SELECT count(*) FROM assay.package_reads",
            "UPDATE assay.package_reads SET fields = 0",
            "DELETE FROM assay.package_reads",
            # It chooses neither a row's ID nor its time.
            "INSERT INTO assay.package_reads (id, tenant_id, package_id, outcome) VALUES "
            f"(gen_random_uuid(), '{a.tenant}', '{package}', 'read')",
            "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, at) VALUES "
            f"('{a.tenant}', '{package}', 'read', now() - interval '1 year')",
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(statement)
    assert reads(db, package) == [
        ("read", None, 2, 5, 1, 0, 14, 1, 4),
        ("failed", "page_unreadable", 2, 5, 1, 0, 14, 1, 4),
    ]
    assert reads(db, sibling) == [] and reads(db, other) == []


def test_a_tenant_reads_and_writes_its_own_reads_and_changes_none(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    package, other = ready(a), ready(b)
    insert = text(
        "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason) "
        "VALUES (:t, :p, 'failed', 'task_died')"
    )
    with a.tx() as conn:
        conn.execute(insert, {"t": a.tenant, "p": package})
    with b.tx() as conn:
        conn.execute(insert, {"t": b.tenant, "p": other})
    count = text("SELECT package_id FROM assay.package_reads")
    with a.tx() as conn:
        assert conn.execute(count).scalars().all() == [package]
    with b.tx() as conn:
        assert conn.execute(count).scalars().all() == [other]
    # Not for the other tenant, and not its own row under the other tenant's package.
    for tenant, named in ((b.tenant, other), (a.tenant, other)):
        with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(a.tenant),))
            with pytest.raises((errors.InsufficientPrivilege, errors.ForeignKeyViolation)):
                conn.execute(
                    "INSERT INTO assay.package_reads (tenant_id, package_id, outcome) "
                    "VALUES (%s, %s, 'read')",
                    (tenant, named),
                )
    for statement in (
        "UPDATE assay.package_reads SET fields = 9",
        "DELETE FROM assay.package_reads",
    ):
        with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(a.tenant),))
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(statement)


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("outcome", "'done'"),
        ("outcome", "'READ'"),
        ("outcome, reason", "'read', 'a_reason'"),  # a read that ended well has none
        ("outcome", "'failed'"),  # a failure has a code
        ("outcome, reason", "'failed', ''"),
        ("outcome, reason", "'failed', 'Has Words In It'"),
        ("outcome, reason", "'failed', 'x'"),
        ("outcome, reason", "'failed', 'a_code_that_runs_on_for_longer_than_forty_characters'"),
        ("outcome, reason", "'failed', 'jane.testperson@example.test'"),
        *((f"outcome, {column}", "'read', -1") for column in COUNTS),
    ],
)
def test_the_database_holds_a_reads_shape_for_every_role(
    db: TestDb, a: Tenant, clean: None, columns: str, values: str
) -> None:
    package = ready(a)
    with psycopg.connect(db.url) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            f"INSERT INTO assay.package_reads (tenant_id, package_id, {columns}) "  # nosec B608
            f"VALUES (%s, %s, {values})",
            (a.tenant, package),
        )


def test_a_read_has_no_column_that_could_hold_a_documents_words(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        columns: dict[str, str] = dict(
            conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'assay' AND table_name = 'package_reads'"
            ).fetchall()
        )
    assert columns == {
        "id": "uuid",
        "tenant_id": "uuid",
        "package_id": "uuid",
        "at": "timestamp with time zone",
        "outcome": "text",
        "reason": "text",
        **dict.fromkeys(COUNTS, "integer"),
    }
    # The two text columns are each held to a fixed word or a code's form by a check
    # (`test_the_database_holds_a_reads_shape_for_every_role`).


def test_the_table_is_under_forced_row_level_security_and_no_other_role_has_it(
    db: TestDb, a: Tenant, clean: None
) -> None:
    with psycopg.connect(db.url) as conn:
        forced = conn.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'assay' AND c.relname = 'package_reads'"
        ).fetchone()
        table = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT grantee, privilege_type FROM information_schema.table_privileges "
                "WHERE table_schema = 'assay' AND table_name = 'package_reads' "
                "AND grantee <> 'migrator'"
            )
        }
        by_column = {
            (row[0], row[1], row[2])
            for row in conn.execute(
                "SELECT grantee, column_name, privilege_type "
                "FROM information_schema.column_privileges WHERE table_schema = 'assay' "
                "AND table_name = 'package_reads' AND grantee NOT IN ('migrator', %s)",
                (APP_TENANT,),
            )
        }
        views = conn.execute(
            "SELECT table_name FROM information_schema.view_table_usage "
            "WHERE view_schema = 'platform' AND table_name = 'package_reads'"
        ).fetchall()
    assert forced == (True, True)
    assert table == {(APP_TENANT, "SELECT"), (APP_TENANT, "INSERT")}
    assert by_column == {
        (APP_WORKER, column, "INSERT")
        for column in ("tenant_id", "package_id", "outcome", "reason", *COUNTS)
    }
    assert views == []
    for role in (*OTHER_ROLES, "pipeline_lookup"):
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT count(*) FROM assay.package_reads")
    # migrator owns it and, under forced row-level security, sees no row.
    package = ready(a)
    with a.tx() as tenant:
        tenant.execute(
            text(
                "INSERT INTO assay.package_reads (tenant_id, package_id, outcome) "
                "VALUES (:t, :p, 'read')"
            ),
            {"t": a.tenant, "p": package},
        )
    with psycopg.connect(db.url) as conn:
        conn.execute("SET ROLE migrator")
        assert conn.execute("SELECT count(*) FROM assay.package_reads").fetchone() == (0,)


# --- The functions, and the migration as a whole -------------------------------------------------

DESCRIBED = (
    "SELECT p.proname, pg_get_function_result(p.oid), pg_get_function_arguments(p.oid), "
    "r.rolname, p.prosecdef, p.provolatile::text, p.proconfig::text, p.proacl::text "
    "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
    "JOIN pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname = 'pipeline' AND p.proname = ANY(%s) ORDER BY 1"
)
SOURCES = (
    "SELECT p.proname, p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname = 'pipeline' AND p.proname = ANY(%s) ORDER BY 1"
)
LOOKUPS = ["worker_limits", "worker_model"]


def test_the_three_functions_are_locked_down(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(DESCRIBED, (list(NEW_FUNCTIONS),)).fetchall()
        grantees = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT routine_name, grantee FROM information_schema.routine_privileges "
                "WHERE routine_schema = 'pipeline' AND routine_name = ANY(%s)",
                (list(NEW_FUNCTIONS),),
            )
        }
    path = '{"search_path=pg_catalog, pg_temp"}'
    arguments = "p_package uuid, p_token text"
    assert [row[:7] for row in rows] == [
        ("bind_package_worker", "uuid", arguments, "pipeline_lookup", True, "v", path),
        ("bound_package", "uuid", "", "pipeline_lookup", True, "s", path),
        ("bound_package_tenant", "uuid", "", "pipeline_lookup", True, "s", path),
    ]
    assert grantees == {
        (name, role) for name in NEW_FUNCTIONS for role in (APP_WORKER, "pipeline_lookup")
    }
    # Not for PUBLIC.
    for row in rows:
        assert "=X/" not in row[7].replace("app_worker=X/", "").replace("pipeline_lookup=X/", "")


def _with(name: str, query: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    with psycopg.connect(_conninfo(name)) as conn:
        return conn.execute(query, params).fetchall()


def test_migration_0039_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0038")
        before = state(name)
        described = _with(name, DESCRIBED, (LOOKUPS,))
        sources = dict(_with(name, SOURCES, (LOOKUPS,)))
        _migrate(name, "0039")
        after = state(name)

        gained = {row[:2] for row in set(after["shape"]) - set(before["shape"])}
        assert gained == {
            ("ai_usage", "package_id"),
            *(
                ("package_reads", column)
                for column in ("id", "tenant_id", "package_id", "at", "outcome", "reason", *COUNTS)
            ),
        }
        assert set(before["shape"]) <= set(after["shape"])
        assert set(before["constraints"]) <= set(after["constraints"])
        assert {row[0] for row in set(after["constraints"]) - set(before["constraints"])} == {
            "ck_ai_usage_package",
            "ck_package_reads_outcome",
            "ck_package_reads_reason",
            "ck_package_reads_counts",
            "fk_package_reads_tenant_id_package_id_packages",
            "fk_package_reads_tenant_id_tenants",
            "pk_package_reads",
        }
        # Every policy there was is there as it was, the worker's model rule among them.
        assert set(before["policies"]) <= set(after["policies"])
        assert {row[:2] for row in set(after["policies"]) - set(before["policies"])} == {
            ("ai_usage", "app_worker_bound_package_insert"),
            ("package_reads", "app_tenant_own_tenant"),
            ("package_reads", "app_worker_bound_insert"),
        }
        assert set(after["functions"]) - set(before["functions"]) == {
            ("pipeline", function) for function in NEW_FUNCTIONS
        }
        assert before["triggers"] == after["triggers"]
        assert before["members"] == after["members"]
        assert before["view"] == after["view"] and before["view_meta"] == after["view_meta"]

        # The two lookups: the same name, arguments, result, owner, settings and grants;
        # each one's text is what it was, and then a second branch.
        assert _with(name, DESCRIBED, (LOOKUPS,)) == described
        now = dict(_with(name, SOURCES, (LOOKUPS,)))
        for lookup in LOOKUPS:
            was = sources[lookup].rstrip()
            assert now[lookup].startswith(was), lookup
            added = now[lookup][len(was) :]
            assert added.lstrip().startswith("UNION ALL"), lookup
            assert "package_grants" in added and "p.status = 'ready'" in added, lookup
            assert "worker_grants" not in added.replace("app.worker_grant", ""), lookup

        new = {row[:4] for row in set(after["columns"]) - set(before["columns"])}
        assert {role for role, *_ in new} <= {"migrator", APP_TENANT, APP_WORKER}
        assert {
            (table, column, kind) for role, table, column, kind in new if role == APP_WORKER
        } == {
            ("ai_usage", "package_id", "INSERT"),
            *(
                ("package_reads", column, "INSERT")
                for column in ("tenant_id", "package_id", "outcome", "reason", *COUNTS)
            ),
        }
        # The tenant role: the new column under the table grants it holds, and the new
        # table for reading and inserting. Nothing by column to change or remove.
        tenant = {(table, kind) for role, table, _column, kind in new if role == APP_TENANT}
        assert tenant == {
            ("ai_usage", "SELECT"),
            ("ai_usage", "INSERT"),
            ("ai_usage", "UPDATE"),
            ("package_reads", "SELECT"),
            ("package_reads", "INSERT"),
        }
        assert {
            row for row in set(after["tables"]) - set(before["tables"]) if row[0] != "migrator"
        } == {
            (APP_TENANT, "package_reads", "INSERT"),
            (APP_TENANT, "package_reads", "SELECT"),
        }
        assert {
            row
            for row in set(after["routines"]) - set(before["routines"])
            if row[0] not in ("migrator", "postgres")
        } == {
            (role, function, "EXECUTE")
            for function in NEW_FUNCTIONS
            for role in (APP_WORKER, "pipeline_lookup")
        }

        _migrate(name, "0038", down=True)
        assert state(name) == before
        assert _with(name, DESCRIBED, (LOOKUPS,)) == described
        assert dict(_with(name, SOURCES, (LOOKUPS,))) == sources
        _migrate(name, "0039")
        assert state(name) == after
        assert dict(_with(name, SOURCES, (LOOKUPS,))) == now
    finally:
        _drop_database(name)


def test_the_migration_is_not_taken_back_while_a_usage_row_names_a_package() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name)
        seed = _seed(_conninfo(name))
        with psycopg.connect(_conninfo(name), autocommit=True) as conn:
            conn.execute(
                BARE,
                (seed.tenant_a, uuid.uuid4()),
            )
        with pytest.raises(Exception, match="ck_ai_usage_no_package_rows"):
            _migrate(name, "0038", down=True)
        with psycopg.connect(_conninfo(name), autocommit=True) as conn:
            assert conn.execute(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'assay' "
                "AND table_name = 'ai_usage' AND column_name = 'package_id'"
            ).fetchone() == (1,)
            conn.execute("DELETE FROM assay.ai_usage WHERE package_id IS NOT NULL")
        _migrate(name, "0038", down=True)
    finally:
        _drop_database(name)
