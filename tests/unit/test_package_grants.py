"""Who may read a ready package (temporary packages, slice 3, part 1; migration 0038).

"Nothing reads an uploaded file before its scan verdict is clean" (owner, 2026-12-27), as
a storage control: the one session that reads a cases bucket is issued by the storage
service against a package grant, to the pipeline's worker task alone, and a grant answers
only while its package is `ready`.

The database half is tried as each role against a real PostgreSQL; the storage service's
half with the stand-ins of `test_tss_service.py`.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import text

from assay_db import grants, package_grants, packages
from assay_db.roles import APP_TENANT, APP_WORKER
from assay_tss import handler as tss_handler
from assay_tss import keys, policies, service
from assay_tss.models import (
    PACKAGE_ACCESS,
    REQUESTABLE_ACCESS,
    PackageWorkerRequest,
    StorageAccess,
)
from assay_tss.service import CallerGrant
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.test_db_migration_0037 import NOW, Tenant, _clean, verdict
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_stage4a import state
from tests.unit.test_tss_service import (
    API,
    API_NARROW,
    SETTINGS,
    STEPS,
    STEPS_CALLER,
    TENANT_A,
    TENANT_B,
    TOKEN,
    WORKER,
    WORKER_CALLER,
    FakeReader,
    FakeSts,
    client,
    event,
    good_body,
    profile,
    request,
    resolver,
)

PACKAGE = uuid.UUID("c0000000-0000-4000-8000-000000000001")
OTHER_PACKAGE = uuid.UUID("c0000000-0000-4000-8000-000000000002")
TTL = dt.timedelta(minutes=70)
NO_CAP = 1000
OTHER_ROLES = ("platform_reader", "platform_writer", "platform_view_owner", "audit_writer")


# --- The database: a grant, and what the storage service is told ---------------------------------


@pytest.fixture
def clean(db: TestDb) -> Iterator[None]:
    yield
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_grants")
        conn.execute("DELETE FROM assay.worker_grants")
    _clean(db)


def ready(t: Tenant, files: int = 1) -> uuid.UUID:
    """A package of `files` files, each scanned clean: ready."""
    made = t.make(*(["envelope"] + ["paystub"] * (files - 1)))
    for n in range(files):
        verdict(t, made, n, "clean")
    return made.package_id


def claim(t: Tenant, package_id: uuid.UUID, *, cap: int = NO_CAP, ttl: dt.timedelta = TTL) -> Any:
    with t.tx() as conn:
        return package_grants.claim(
            conn, tenant_id=t.tenant, package_id=package_id, max_per_tenant=cap, ttl=ttl
        )


def asked(db: TestDb, package_id: uuid.UUID, token: str) -> Any:
    """What the storage service's role is told for this package and token."""
    with psycopg.connect(db.url) as conn:
        conn.execute("SET ROLE tss")
        row = conn.execute(
            "SELECT pipeline.package_grant(%s, %s)", (package_id, grants.token_hash(token))
        ).fetchone()
    assert row is not None
    return row[0]


@requires_db
def test_a_live_grant_of_a_ready_package_names_its_tenant_and_nothing_else(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
) -> None:
    package = ready(a, files=2)
    token = claim(a, package)
    assert isinstance(token, str) and ":" not in token
    assert asked(db, package, token) == a.tenant
    # Only the token's hash is stored.
    with psycopg.connect(db.url) as conn:
        stored = conn.execute("SELECT token_hash FROM assay.package_grants").fetchall()
    assert stored == [(grants.token_hash(token),)] and token not in stored[0][0]
    # Another token, another package, and the other tenant's package with this token: nothing.
    assert asked(db, package, token + "x") is None
    other = ready(b)
    assert asked(db, other, token) is None
    assert asked(db, uuid.uuid4(), token) is None


@requires_db
@pytest.mark.parametrize("how", ["uploading", "refused", "withdrawn", "expired"])
def test_a_grant_answers_only_while_its_package_is_ready(
    db: TestDb,
    a: Tenant,
    clean: None,
    how: str,
) -> None:
    """The control itself: a package that is not ready has no reading session, whatever
    grant exists for it. A grant made while it was ready stops answering the moment it is
    no longer ready."""
    if how == "uploading":
        made = a.make("envelope", "paystub")
        verdict(a, made, 0, "clean")  # one of two files: still uploading
        package = made.package_id
        token = claim(a, package)
        assert asked(db, package, token) is None
        verdict(a, made, 1, "clean")
        assert asked(db, package, token) == a.tenant
        return
    package = ready(a)
    token = claim(a, package)
    assert asked(db, package, token) == a.tenant
    with a.tx() as conn:
        if how == "withdrawn":
            assert packages.withdraw(conn, package, NOW)
        else:
            status, reason = {
                "refused": ("refused", "threat_found"),
                "expired": ("expired", "period_over"),
            }[how]
            conn.execute(
                text(
                    "UPDATE assay.packages SET status = :s, reason = :r, ended_at = now() "
                    "WHERE id = :id"
                ),
                {"s": status, "r": reason, "id": package},
            )
    assert asked(db, package, token) is None


@requires_db
def test_an_ended_or_expired_grant_answers_nothing_and_a_new_claim_ends_the_one_before(
    db: TestDb,
    a: Tenant,
    clean: None,
) -> None:
    package = ready(a)
    first = claim(a, package)
    second = claim(a, package)
    # A repeated claim leaves one live grant: the earlier token is dead.
    assert asked(db, package, first) is None and asked(db, package, second) == a.tenant
    with a.tx() as conn:
        assert package_grants.end(conn, package_id=package) == 1
        assert package_grants.end(conn, package_id=package) == 0
    assert asked(db, package, second) is None
    # A grant past its expiry.
    late = claim(a, package, ttl=dt.timedelta(seconds=-1))
    assert late is not None and asked(db, package, late) is None


@requires_db
def test_a_grant_is_one_of_the_tenants_worker_slots(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
) -> None:
    first, second, third = ready(a), ready(a), ready(a)
    assert claim(a, first, cap=2) is not None
    # A document's attempt holds a slot too.
    with a.tx() as conn:
        assert grants.claim(
            conn,
            tenant_id=a.tenant,
            document_id=db.seed.doc_a,
            attempt=1,
            max_per_tenant=NO_CAP,
            ttl=TTL,
        )
        assert package_grants.live_slots(conn) == 2
    assert claim(a, second, cap=2) is None
    # The other tenant's slots are its own.
    assert claim(b, ready(b), cap=1) is not None
    # A slot comes free when a grant ends, and an expired grant holds none.
    with a.tx() as conn:
        package_grants.end(conn, package_id=first)
    assert claim(a, second, cap=2) is not None
    assert claim(a, third, cap=2) is None
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("UPDATE assay.package_grants SET expires_at = now() - interval '1 second'")
    assert claim(a, third, cap=2) is not None


@requires_db
def test_a_tenant_writes_grants_for_its_own_packages_only_and_never_extends_one(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
) -> None:
    package = ready(a)
    token = claim(a, package)
    assert token is not None
    # The other tenant sees no such grant, ends none, and cannot make one for this package.
    with b.tx() as conn:
        assert conn.execute(text("SELECT count(*) FROM assay.package_grants")).scalar() == 0
        assert package_grants.end(conn, package_id=package) == 0
    with pytest.raises(Exception, match=r"row-level security|foreign key"), b.tx() as conn:
        conn.execute(
            text(
                "INSERT INTO assay.package_grants (tenant_id, package_id, token_hash, expires_at) "
                "VALUES (:t, :p, :h, now() + interval '1 hour')"
            ),
            {"t": a.tenant, "p": package, "h": "ab" * 32},
        )
    assert asked(db, package, token) == a.tenant
    # Its own tenant ends a grant, and that is all it may change: never the expiry, the
    # token or whose it is. Nothing is deleted.
    for change in (
        "expires_at = now() + interval '1 day'",
        f"token_hash = '{'cd' * 32}'",
        f"package_id = '{uuid.uuid4()}'",
        f"tenant_id = '{b.tenant}'",
    ):
        with pytest.raises(Exception, match="permission denied"), a.tx() as conn:
            conn.execute(text(f"UPDATE assay.package_grants SET {change}"))
    with pytest.raises(Exception, match="permission denied"), a.tx() as conn:
        conn.execute(text("DELETE FROM assay.package_grants"))
    # A token that is no SHA-256 is refused by the table itself.
    with pytest.raises(Exception, match="ck_package_grants_token_hash"), a.tx() as conn:
        conn.execute(
            text(
                "INSERT INTO assay.package_grants (tenant_id, package_id, token_hash, expires_at) "
                "VALUES (:t, :p, 'the-token-itself', now() + interval '1 hour')"
            ),
            {"t": a.tenant, "p": package},
        )


@requires_db
def test_the_table_and_the_lookup_are_locked_down(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        assert conn.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
            ("assay.package_grants",),
        ).fetchone() == (True, True)
        row = conn.execute(
            "SELECT pg_get_function_result(p.oid), r.rolname, p.prosecdef, p.proconfig::text "
            "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'pipeline' AND p.proname = 'package_grant'"
        ).fetchone()
        grantees = {
            r[0]
            for r in conn.execute(
                "SELECT grantee FROM information_schema.routine_privileges "
                "WHERE routine_schema = 'pipeline' AND routine_name = 'package_grant'"
            )
        }
        in_views = conn.execute(
            "SELECT table_schema, table_name FROM information_schema.columns "
            "WHERE table_schema <> 'assay' AND table_name = 'package_grants'"
        ).fetchall()
    assert row == ("uuid", "pipeline_lookup", True, '{"search_path=pg_catalog, pg_temp"}')
    assert grantees == {"tss", "pipeline_lookup"}
    assert in_views == []
    # No role but the tenant's own reads the table; the storage service's reads nothing of
    # it, and learns a tenant only by asking with a token's hash.
    for role in (*OTHER_ROLES, APP_WORKER, "tss"):
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT id FROM assay.package_grants")
    # Only the storage service's role may ask: not the tenant's, the worker's or a master's.
    for role in (*OTHER_ROLES, APP_WORKER, APP_TENANT):
        if role == "platform_view_owner":
            continue  # it cannot use schema `pipeline` at all
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT pipeline.package_grant(%s, %s)", (uuid.uuid4(), "ab" * 32))
    # The lookup's owner reads what its function needs of a grant, and no more.
    with psycopg.connect(db.url) as conn:
        conn.execute("SET ROLE pipeline_lookup")
        conn.execute(
            "SELECT tenant_id, package_id, token_hash, expires_at, ended_at "
            "FROM assay.package_grants"
        )
        for column in ("id", "created_at"):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(f"SELECT {column} FROM assay.package_grants")


@requires_db
def test_migration_0038_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0037")
        before = state(name)
        _migrate(name, "0038")
        after = state(name)

        gained = {row[:2] for row in set(after["shape"]) - set(before["shape"])}
        assert gained == {
            ("package_grants", column)
            for column in (
                "id",
                "tenant_id",
                "package_id",
                "token_hash",
                "created_at",
                "expires_at",
                "ended_at",
            )
        }
        assert set(before["shape"]) <= set(after["shape"])
        assert set(before["constraints"]) <= set(after["constraints"])
        assert set(before["policies"]) <= set(after["policies"])
        assert set(after["functions"]) - set(before["functions"]) == {("pipeline", "package_grant")}
        assert {row[:2] for row in set(after["policies"]) - set(before["policies"])} == {
            ("package_grants", "app_tenant_own_tenant"),
            ("package_grants", "pipeline_lookup_read"),
        }
        new = {row[:4] for row in set(after["columns"]) - set(before["columns"])}
        # By column: the one thing the tenant role may change, and what the lookup reads.
        assert {
            (table, column)
            for role, table, column, kind in new
            if kind == "UPDATE" and role == APP_TENANT
        } == {("package_grants", "ended_at")}
        assert {
            (table, column) for role, table, column, kind in new if role == "pipeline_lookup"
        } == {
            ("packages", "id"),
            *(
                ("package_grants", column)
                for column in ("tenant_id", "package_id", "token_hash", "expires_at", "ended_at")
            ),
        }
        assert {kind for role, _table, _column, kind in new if role == "pipeline_lookup"} == {
            "SELECT"
        }
        # No other role gained a column of anything: the owner of the tables apart.
        assert {role for role, *_ in new} <= {"migrator", APP_TENANT, "pipeline_lookup"}
        assert {kind for role, _t, _c, kind in new if role == APP_TENANT} == {
            "SELECT",
            "INSERT",
            "UPDATE",
        }

        # On a table: the tenant role's read and insert of the new table, nothing else.
        assert {
            row for row in set(after["tables"]) - set(before["tables"]) if row[0] != "migrator"
        } == {
            (APP_TENANT, "package_grants", "INSERT"),
            (APP_TENANT, "package_grants", "SELECT"),
        }
        assert {
            row
            for row in set(after["routines"]) - set(before["routines"])
            if row[0] not in ("migrator", "postgres")
        } == {("tss", "package_grant", "EXECUTE"), ("pipeline_lookup", "package_grant", "EXECUTE")}

        _migrate(name, "0037", down=True)
        assert state(name) == before
        _migrate(name, "0038")
        assert state(name) == after
    finally:
        _drop_database(name)


# --- The storage service: the session, and who is issued one -------------------------------------


class Reader(FakeReader):
    """`test_tss_service`'s stand-in, with package grants: (package, SHA-256 of the token)
    -> the tenant of the live grant of a ready package."""

    def __init__(self, *profiles: Any) -> None:
        super().__init__(*profiles)
        self.package_grants: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        self.package_lookups: list[tuple[uuid.UUID, str]] = []

    def package_grant(self, package_id: uuid.UUID, token_sha256: str) -> uuid.UUID | None:
        self.package_lookups.append((package_id, token_sha256))
        return self.package_grants.get((package_id, token_sha256))


def package_resolver(tenant: uuid.UUID = TENANT_A) -> tuple[service.Resolver, Reader, FakeSts]:
    reader, sts = Reader(profile(TENANT_A), profile(TENANT_B)), FakeSts()
    reader.package_grants[(PACKAGE, service.token_hash(TOKEN))] = tenant
    return service.Resolver(SETTINGS, reader, sts), reader, sts  # type: ignore[arg-type]


def package_request(package: uuid.UUID = PACKAGE, token: str = TOKEN) -> PackageWorkerRequest:
    return PackageWorkerRequest.model_validate({"package_id": str(package), "token": token})


def package_body(**changes: Any) -> dict[str, Any]:
    return {"package_id": str(PACKAGE), "token": TOKEN} | changes


def test_the_reading_session_is_one_packages_files_and_its_text_object_and_nothing_else() -> None:
    policy = policies.package_read_policy(profile(TENANT_A), package_id=PACKAGE)
    cases = "arn:aws:s3:::assay-dev-c-aaaaaaaa"
    files, text_object, key = policy["Statement"]
    assert files == {
        "Effect": "Allow",
        "Action": ["s3:GetObject"],
        "Resource": f"{cases}/uploads/{PACKAGE}/*",
    }
    assert text_object == {
        "Effect": "Allow",
        "Action": ["s3:GetObject", "s3:PutObject"],
        "Resource": f"{cases}/text/{PACKAGE}.json",
    }
    assert key == {
        "Effect": "Allow",
        "Action": ["kms:Decrypt", "kms:GenerateDataKey"],
        "Resource": profile(TENANT_A).kms_key_arn,
    }
    # Every statement allows, and nothing in it removes, lists, tags, reads a version by ID,
    # or reaches the archive bucket, a vector or the face collection.
    text = policies.package_read_policy_json(profile(TENANT_A), package_id=PACKAGE)
    assert len(text) < policies.SESSION_POLICY_MAX_CHARS // 2
    for word in (
        "Delete",
        "List",
        "Tagging",
        "GetObjectVersion",
        "assay-dev-t-",
        "s3vectors",
        "rekognition",
        "commentary/",
        "summary/",
        str(OTHER_PACKAGE),
    ):
        assert word not in text, word
    actions = {action for statement in policy["Statement"] for action in statement["Action"]}
    assert actions == {"s3:GetObject", "s3:PutObject", "kms:Decrypt", "kms:GenerateDataKey"}


def test_the_reserved_id_has_no_reading_policy_and_no_tenant_wide_one_exists() -> None:
    with pytest.raises(ValueError, match="reserved"):
        policies.package_read_policy(profile(TENANT_A), package_id=keys.RESERVED_DOCUMENT_ID)
    # No policy for a tenant as a whole: only for a named package.
    with pytest.raises(ValueError, match="package_read_policy"):
        policies.session_policy(StorageAccess.CASE_READ, profile(TENANT_A), account_id="0" * 12)
    with pytest.raises(ValueError):
        policies.package_session_policy(
            StorageAccess.CASE_READ, profile(TENANT_A), package_id=PACKAGE
        )
    assert StorageAccess.CASE_READ not in REQUESTABLE_ACCESS
    assert StorageAccess.CASE_READ not in PACKAGE_ACCESS


def test_a_package_is_read_for_the_tenant_its_grant_names() -> None:
    subject, reader, sts = package_resolver(TENANT_B)
    context = subject.resolve_package_worker(package_request(), caller=WORKER)

    # The tenant is the grant's: the request named none.
    assert context.tenant_id == TENANT_B and context.cases_bucket == "assay-dev-c-bbbbbbbb"
    assert context.access is StorageAccess.CASE_READ and context.package_id == PACKAGE
    assert context.document_id is None
    assert reader.asked == [TENANT_B]
    # The database is asked for the token's hash, never the token.
    assert reader.package_lookups == [(PACKAGE, service.token_hash(TOKEN))]
    assert reader.grant_lookups == []

    [call] = sts.calls
    assert call["DurationSeconds"] == 900
    assert call["RoleSessionName"] == "t-bbbbbbbb-case_read"
    assert call["SourceIdentity"] == f"worker.{PACKAGE.hex[:12]}-pkg"
    assert {t["Key"]: t["Value"] for t in call["Tags"]}["cases_bucket"] == "assay-dev-c-bbbbbbbb"
    assert call["Policy"] == policies.package_read_policy_json(
        profile(TENANT_B), package_id=PACKAGE
    )
    assert TOKEN not in call["Policy"] and "aaaaaaaa" not in call["Policy"]
    # Its keys are built through the context, for its own package.
    file_id = uuid.UUID("f0000000-0000-4000-8000-000000000001")
    assert context.cases_upload_key(file_id) == f"uploads/{PACKAGE}/{file_id}"
    assert context.cases_text_key() == f"text/{PACKAGE}.json"


@pytest.mark.parametrize(
    "presented", [{"token": TOKEN + "x"}, {"package": OTHER_PACKAGE}, {"package": uuid.uuid4()}]
)
def test_a_package_grant_that_does_not_match_gets_nothing(presented: dict[str, Any]) -> None:
    subject, _, sts = package_resolver()
    with pytest.raises(service.PackageGrantRefused) as refused:
        subject.resolve_package_worker(package_request(**presented), caller=WORKER)
    assert refused.value.status == 403 and refused.value.code == "package_grant_refused"
    assert sts.calls == []


def test_the_reserved_id_is_never_read_as_a_package() -> None:
    subject, reader, sts = package_resolver()
    reader.package_grants[(keys.RESERVED_DOCUMENT_ID, service.token_hash(TOKEN))] = TENANT_A
    with pytest.raises(service.PackageGrantRefused):
        subject.resolve_package_worker(package_request(keys.RESERVED_DOCUMENT_ID), caller=WORKER)
    assert reader.package_lookups == [] and sts.calls == []


@pytest.mark.parametrize(
    "caller",
    [
        API_NARROW,
        API,
        STEPS,
        CallerGrant(service="cases", access=frozenset({StorageAccess.CASE_REMOVE})),
        CallerGrant(service="sweeper", access=frozenset({StorageAccess.CASE_REMOVE})),
        # Every access there is, the worker's among them, is still not the worker.
        CallerGrant(service="isolation", access=frozenset(StorageAccess)),
        CallerGrant(service="x", access=frozenset({StorageAccess.CASE_READ})),
    ],
)
def test_only_the_worker_task_is_issued_a_packages_read(caller: CallerGrant) -> None:
    subject, reader, sts = package_resolver()
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve_package_worker(package_request(), caller=caller)
    assert reader.package_lookups == [] and sts.calls == []


@pytest.mark.parametrize("with_package", [False, True])
def test_no_one_is_issued_a_packages_read_by_name(with_package: bool) -> None:
    """Not on `/resolve`, for a caller with every access a caller can be given, with or
    without a package named: only against a grant."""
    subject, reader, sts = package_resolver()
    everything = CallerGrant(
        service="api", access=frozenset(StorageAccess) - {StorageAccess.WORKER}
    )
    asked_for = request(access=StorageAccess.CASE_READ)
    if with_package:
        asked_for = asked_for.model_copy(update={"package_id": PACKAGE})
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(asked_for, caller=everything)
    assert reader.asked == [] and reader.package_lookups == [] and sts.calls == []


def test_a_document_grant_reads_no_package_and_a_package_grant_no_document() -> None:
    """The two kinds of grant do not stand in for each other: each request is looked up in
    its own table, under its own ID."""
    subject, reader, sts = package_resolver()
    # A document's attempt, presented with a package's ID and token.
    from tests.unit.test_tss_service import worker_request

    with pytest.raises(service.WorkerGrantRefused):
        subject.resolve_worker(worker_request(PACKAGE, 1, TOKEN), caller=WORKER)
    assert reader.package_lookups == [] and sts.calls == []


def test_the_workers_route_serves_a_packages_read(caplog: pytest.LogCaptureFixture) -> None:
    subject, _, _ = package_resolver()
    caplog.set_level(logging.INFO)
    response = tss_handler.handle(
        event(package_body(), user_arn=WORKER_CALLER, resource="/resolve-worker"), SETTINGS, subject
    )
    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["access"] == "case_read" and body["package_id"] == str(PACKAGE)
    assert body["tenant_id"] == str(TENANT_A) and body.get("document_id") is None
    # The token and the credentials are never logged; the package is.
    assert TOKEN not in caplog.text and "secret-from-sts" not in caplog.text
    record = caplog.records[-1]
    assert record.package_id == str(PACKAGE) and record.access == "case_read"  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("request_event", "status", "error"),
    [
        # Every other caller is refused...
        (event(package_body(), resource="/resolve-worker"), 403, "access_not_allowed"),
        (
            event(package_body(), user_arn=STEPS_CALLER, resource="/resolve-worker"),
            403,
            "access_not_allowed",
        ),
        (
            event(package_body(), user_arn=None, resource="/resolve-worker"),
            403,
            "caller_not_allowed",
        ),
        # ...the worker gets nothing without a matching grant...
        (
            event(
                package_body(token=TOKEN + "x"), user_arn=WORKER_CALLER, resource="/resolve-worker"
            ),
            403,
            "package_grant_refused",
        ),
        (
            event(
                package_body(package_id=str(OTHER_PACKAGE)),
                user_arn=WORKER_CALLER,
                resource="/resolve-worker",
            ),
            403,
            "package_grant_refused",
        ),
        # ...and can name neither a tenant, nor a document beside its package.
        (
            event(
                package_body(tenant_id=str(TENANT_B)),
                user_arn=WORKER_CALLER,
                resource="/resolve-worker",
            ),
            400,
            "invalid_request",
        ),
        (
            event(
                package_body(document_id=str(PACKAGE), attempt=1),
                user_arn=WORKER_CALLER,
                resource="/resolve-worker",
            ),
            400,
            "invalid_request",
        ),
        (
            event(package_body(token="short"), user_arn=WORKER_CALLER, resource="/resolve-worker"),
            400,
            "invalid_request",
        ),
        # On everyone's route the worker is refused, whatever it names.
        (
            event(
                good_body(source_identity="worker.x", access="case_read"), user_arn=WORKER_CALLER
            ),
            403,
            "access_not_allowed",
        ),
        (
            event(
                good_body(source_identity="worker.x", access="case_read", package_id=str(PACKAGE)),
                user_arn=WORKER_CALLER,
            ),
            403,
            "access_not_allowed",
        ),
    ],
)
def test_package_read_refusals(
    request_event: dict[str, Any], status: int, error: str, caplog: pytest.LogCaptureFixture
) -> None:
    subject, _, sts = package_resolver()
    caplog.set_level(logging.INFO)
    response = tss_handler.handle(request_event, SETTINGS, subject)
    assert response["statusCode"] == status
    assert json.loads(response["body"]) == {"error": error}
    assert sts.calls == []
    assert TOKEN not in caplog.text


def test_a_document_request_is_still_read_as_one() -> None:
    """A body with no `package_id`, and a body that is no JSON object, go to the document
    request's own validation, as before."""
    assert tss_handler._names_a_package(json.dumps(package_body())) is True
    for body in ('{"document_id": "x", "attempt": 1, "token": "t"}', "[]", "not json", '"s"', ""):
        assert tss_handler._names_a_package(body) is False


def test_the_client_asks_for_a_package_on_the_workers_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    subject, _, _ = package_resolver()
    wire = subject.resolve_package_worker(package_request(), caller=WORKER).to_wire()
    tss = client()
    seen: list[tuple[str, bytes]] = []

    def fake_signed(path: str, body: bytes) -> Any:
        seen.append((path, body))
        return object()

    monkeypatch.setattr(tss, "signed_request", fake_signed)
    monkeypatch.setattr(tss, "send", lambda _request: wire)
    context = tss.resolve_package_worker(PACKAGE, TOKEN)
    assert seen[0][0] == "/resolve-worker"
    assert json.loads(seen[0][1]) == {"package_id": str(PACKAGE), "token": TOKEN}
    assert context.access is StorageAccess.CASE_READ and context.package_id == PACKAGE


def test_the_caller_lists_are_as_they_were() -> None:
    """No caller's list of accesses names a package's read, and the worker's is worker
    access alone: nothing in the stack's configuration changes for this."""
    assert frozenset({StorageAccess.WORKER}) == service.WORKER_ONLY
    assert resolver()[0] is not None  # the stand-ins of test_tss_service still build
    for grant in SETTINGS.callers.values():
        assert StorageAccess.CASE_READ not in grant.access
