"""Migration 0013 (owner, 2026-11-28): a tenant's page limit, and the time of every AI call.
Tried as each role against a real PostgreSQL. Never only as a superuser.

- A tenant admin's role (`app_tenant`) changes its own tenant's `max_pages`, never above the
  ceiling, never the ceiling, never another tenant's.
- The master admin's role (`platform_writer`) sets the ceiling.
- The worker learns its bound tenant's limit from `pipeline.worker_limits()` and still reads
  no `tenants` row.
- The master step view gains one number, for an `inspect` event only.
- `ai_usage` gets a time the worker cannot set; rows that existed are dated from their
  document's events and marked as estimated; no read path is added.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    PLATFORM_READER,
    PLATFORM_WRITER,
    TSS,
)
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    _seed,
    as_role,
    requires_db,
)
from tests.unit.test_db_worker import _admin, _bind, _claim, _document, worker

pytestmark = requires_db

LIMITS = "SELECT max_pages, max_pages_ceiling FROM assay.tenants WHERE id = %s"


@pytest.fixture(scope="module")
def db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own, migrated and seeded like the session's.

    These tests add tenants and documents and change limits. Other modules count the rows of
    the session's shared database, so nothing here may touch it. (It is still asked for: it
    is what resets the server and creates the roles.)"""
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


def limits(db: TestDb, tenant: uuid.UUID) -> tuple[int, int]:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(LIMITS, (tenant,)).fetchone()
    assert row is not None
    return int(row[0]), int(row[1])


@pytest.fixture
def reset(db: TestDb) -> None:
    """Both business tenants back at the defaults before each test."""
    _admin(db, "UPDATE assay.tenants SET max_pages = 100, max_pages_ceiling = 250")
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")


# --- The columns --------------------------------------------------------------------------------


def test_a_tenant_starts_at_100_pages_under_a_ceiling_of_250(db: TestDb, reset: None) -> None:
    tenant = uuid.uuid4()
    _admin(
        db,
        "INSERT INTO assay.tenants (id, name, kind, status) "
        "VALUES (%s, 'New', 'business', 'active')",
        tenant,
    )
    assert limits(db, tenant) == (100, 250)


@pytest.mark.parametrize("pages", [0, -1, 251, 100000])
def test_the_database_refuses_a_limit_below_one_or_above_the_ceiling(
    db: TestDb, reset: None, pages: int
) -> None:
    """Whatever the API does: as superuser, where no grant or policy is in the way."""
    with psycopg.connect(db.url) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "UPDATE assay.tenants SET max_pages = %s WHERE id = %s", (pages, db.seed.tenant_a)
        )
    with psycopg.connect(db.url) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "UPDATE assay.tenants SET max_pages_ceiling = 0 WHERE id = %s", (db.seed.tenant_a,)
        )


# --- app_tenant: its own limit, and nothing else --------------------------------------------------


def test_a_tenant_admin_changes_its_own_limit_up_to_the_ceiling(db: TestDb, reset: None) -> None:
    s = db.seed
    for pages in (1, 37, 250):
        with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_a),))
            changed = conn.execute(
                "UPDATE assay.tenants SET max_pages = %s WHERE id = %s", (pages, s.tenant_a)
            ).rowcount
        assert changed == 1
        assert limits(db, s.tenant_a) == (pages, 250)
    # The other tenant is as it was.
    assert limits(db, s.tenant_b) == (100, 250)


def test_a_tenant_admin_cannot_go_over_the_ceiling(db: TestDb, reset: None) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
        conn.execute("UPDATE assay.tenants SET max_pages = 251 WHERE id = %s", (s.tenant_a,))
    assert limits(db, s.tenant_a) == (100, 250)


def test_a_tenant_admin_cannot_change_its_own_ceiling(db: TestDb, reset: None) -> None:
    s = db.seed
    for statement in (
        "UPDATE assay.tenants SET max_pages_ceiling = 1000 WHERE id = %s",
        "UPDATE assay.tenants SET max_pages = 900, max_pages_ceiling = 1000 WHERE id = %s",
    ):
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute(statement, (s.tenant_a,))
    assert limits(db, s.tenant_a) == (100, 250)


def test_a_tenant_admin_cannot_read_or_change_another_tenants_limit(
    db: TestDb, reset: None
) -> None:
    s = db.seed
    with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_a),))
        # Read: the other tenant's row is not there.
        assert conn.execute(LIMITS, (s.tenant_b,)).fetchone() is None
        assert conn.execute("SELECT id FROM assay.tenants").fetchall() == [(s.tenant_a,)]
        # Write: no row to change, by ID or without one.
        assert (
            conn.execute(
                "UPDATE assay.tenants SET max_pages = 5 WHERE id = %s", (s.tenant_b,)
            ).rowcount
            == 0
        )
        assert conn.execute("UPDATE assay.tenants SET max_pages = 6").rowcount == 1
    # The update without an ID reached its own row only.
    assert limits(db, s.tenant_a) == (6, 250)
    assert limits(db, s.tenant_b) == (100, 250)


def test_with_no_tenant_set_no_limit_is_read_or_changed(db: TestDb, reset: None) -> None:
    s = db.seed
    with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
        assert conn.execute("SELECT count(*) FROM assay.tenants").fetchone() == (0,)
        assert conn.execute("UPDATE assay.tenants SET max_pages = 5").rowcount == 0
    assert limits(db, s.tenant_a) == limits(db, s.tenant_b) == (100, 250)


# --- platform_writer and platform_reader --------------------------------------------------------


def test_the_master_admins_role_sets_the_ceiling_and_lowers_the_limit_with_it(
    db: TestDb, reset: None
) -> None:
    s = db.seed
    with psycopg.connect(_conninfo(db.name, PLATFORM_WRITER)) as conn:
        conn.execute(
            "UPDATE assay.tenants SET max_pages_ceiling = 1000 WHERE id = %s", (s.tenant_a,)
        )
    assert limits(db, s.tenant_a) == (100, 1000)
    # Lowering the ceiling below the tenant's value is refused unless the value comes down in
    # the same statement: the two can never disagree, even for a moment.
    with (
        psycopg.connect(_conninfo(db.name, PLATFORM_WRITER)) as conn,
        pytest.raises(errors.CheckViolation),
    ):
        conn.execute("UPDATE assay.tenants SET max_pages_ceiling = 50 WHERE id = %s", (s.tenant_a,))
    with psycopg.connect(_conninfo(db.name, PLATFORM_WRITER)) as conn:
        conn.execute(
            "UPDATE assay.tenants SET max_pages_ceiling = 50, max_pages = LEAST(max_pages, 50) "
            "WHERE id = %s",
            (s.tenant_a,),
        )
    assert limits(db, s.tenant_a) == (50, 50)


def test_the_master_roles_read_both_numbers(db: TestDb, reset: None) -> None:
    s = db.seed
    with as_role(db, PLATFORM_READER) as conn:
        assert conn.execute(LIMITS, (s.tenant_b,)).fetchone() == (100, 250)
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(
                "UPDATE assay.tenants SET max_pages_ceiling = 9 WHERE id = %s", (s.tenant_b,)
            )


# --- The worker ---------------------------------------------------------------------------------


def test_the_worker_gets_its_bound_tenants_limit_and_reads_no_tenant_row(
    db: TestDb, reset: None
) -> None:
    s = db.seed
    _admin(db, "UPDATE assay.tenants SET max_pages = 40 WHERE id = %s", s.tenant_a)
    _admin(
        db,
        "UPDATE assay.tenants SET max_pages = 7, max_pages_ceiling = 9 WHERE id = %s",
        s.tenant_b,
    )
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    with worker(db) as conn:
        # Never bound: no row at all.
        assert conn.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall() == []
        token = _claim(db, s.tenant_a, document)
        assert token
        _bind(conn, document, 1, token)
        assert conn.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall() == [(40,)]
        # A raised limit is seen by the same session's next question.
        _admin(db, "UPDATE assay.tenants SET max_pages = 200 WHERE id = %s", s.tenant_a)
        assert conn.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall() == [(200,)]
        # It reads no tenant row itself, its own tenant's included.
        for statement in (
            "SELECT max_pages FROM assay.tenants",
            "SELECT count(*) FROM assay.tenants",
            "UPDATE assay.tenants SET max_pages = 999",
        ):
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)
        # The grant ends: the function answers with nothing.
        _admin(
            db, "UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", document
        )
        assert conn.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall() == []


def test_the_limit_is_the_lesser_of_the_tenants_value_and_its_ceiling(
    db: TestDb, reset: None
) -> None:
    """The check keeps the value under the ceiling; the function does not rely on it."""
    s = db.seed
    document = _document(db, s.tenant_b, s.user_b, s.batch_b)
    _admin(
        db,
        "UPDATE assay.tenants SET max_pages = 9, max_pages_ceiling = 9 WHERE id = %s",
        s.tenant_b,
    )
    with worker(db) as conn:
        token = _claim(db, s.tenant_b, document)
        assert token
        _bind(conn, document, 1, token)
        assert conn.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall() == [(9,)]


@pytest.mark.parametrize(
    "role", [APP_TENANT, TSS, PLATFORM_READER, PLATFORM_WRITER, "audit_writer"]
)
def test_only_the_worker_may_ask_for_the_limit(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT max_pages FROM pipeline.worker_limits()")


# --- The lookup owner's reach on `tenants` ------------------------------------------------------


def test_the_lookup_owner_reads_six_columns_of_tenants_and_nothing_else_of_it(
    db: TestDb, reset: None
) -> None:
    """`pipeline_lookup` owns `worker_limits()`. Its read policy on `tenants` shows it every
    tenant's row (the function finds the grant's tenant among them), so what it may read of a
    row is what matters: `id`, `max_pages` and `max_pages_ceiling`, tried as the role itself.
    Every other column is refused, by name and by `*`, and it can change nothing.

    Three columns at migration 0013, which is what the owner asked to have confirmed on
    2026-11-29. Migration 0014 adds the fourth, `extraction_model` (P9, approved 2026-11-28):
    the tenant's selected ingest model, which `worker_model()` reads.
    Migration 0044 adds two whole numbers, the periods a draft's commentary and summary are
    kept for, which `tenants_with_records_past_period()` compares with a record's age."""
    s = db.seed
    with psycopg.connect(db.url) as conn:
        columns = [
            row[0]
            for row in conn.execute(
                "SELECT attname FROM pg_attribute WHERE attrelid = 'assay.tenants'::regclass "
                "AND attnum > 0 AND NOT attisdropped ORDER BY attnum"
            ).fetchall()
        ]
    allowed = {
        "id",
        "max_pages",
        "max_pages_ceiling",
        "extraction_model",
        "summary_retention_days",
        "commentary_retention_days",
    }
    assert allowed < set(columns) and len(columns) >= 10

    def as_lookup(statement: str) -> list[tuple[object, ...]]:
        # The role cannot sign in: a superuser takes it on, as PostgreSQL then checks every
        # privilege and policy as that role.
        with psycopg.connect(db.url) as conn:
            conn.execute("SET ROLE pipeline_lookup")
            return conn.execute(statement).fetchall()

    rows = as_lookup("SELECT id, max_pages, max_pages_ceiling FROM assay.tenants")
    assert {row[0] for row in rows} >= {s.tenant_a, s.tenant_b}
    assert all(row[1:] == (100, 250) for row in rows if row[0] in (s.tenant_a, s.tenant_b))

    for column in columns:
        if column in allowed:
            assert as_lookup(f"SELECT {column} FROM assay.tenants LIMIT 1")
            continue
        with pytest.raises(errors.InsufficientPrivilege):
            as_lookup(f"SELECT {column} FROM assay.tenants LIMIT 1")
    for statement in (
        "SELECT * FROM assay.tenants",
        "SELECT t FROM assay.tenants t",
        "SELECT count(*) FROM assay.tenants WHERE name <> ''",
        "UPDATE assay.tenants SET max_pages = 1",
        "UPDATE assay.tenants SET max_pages_ceiling = 1000",
        "DELETE FROM assay.tenants",
        "INSERT INTO assay.tenants (name, kind) VALUES ('x', 'business')",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            as_lookup(statement)
    # Its policies on `tenants`: one, for SELECT.
    with psycopg.connect(db.url) as conn:
        policies = conn.execute(
            "SELECT policyname, cmd, roles::text FROM pg_policies "
            "WHERE schemaname = 'assay' AND tablename = 'tenants' "
            "AND 'pipeline_lookup' = ANY(roles)"
        ).fetchall()
    assert policies == [("pipeline_lookup_read", "SELECT", "{pipeline_lookup}")]
    assert limits(db, s.tenant_a) == limits(db, s.tenant_b) == (100, 250)


# --- The master step view -----------------------------------------------------------------------


def test_the_master_step_view_shows_the_limit_of_an_inspect_event_and_only_as_a_number(
    db: TestDb, reset: None
) -> None:
    s = db.seed
    document = _document(db, s.tenant_b, s.user_b, s.batch_b)
    events = (
        ("inspect", '{"error": "over_page_limit", "pages": 240, "page_limit": 100}'),
        # Another step's `page_limit` is not shown.
        ("text", '{"page_limit": 100, "pages": 3}'),
        # Whatever wrote these, none is a plain whole number.
        ("inspect", '{"page_limit": "one hundred secret pages"}'),
        ("inspect", '{"page_limit": -5}'),
        ("inspect", '{"page_limit": 1.5}'),
    )
    with psycopg.connect(db.url) as conn:
        for step, detail in events:
            conn.execute(
                "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
                "VALUES (%s, %s, %s, 'failed', %s)",
                (s.tenant_b, document, step, detail),
            )
    with as_role(db, PLATFORM_READER) as conn:
        rows = conn.execute(
            "SELECT step, error_code, page_limit FROM platform.ingestion_events_v "
            "WHERE document_id = %s ORDER BY at",
            (document,),
        ).fetchall()
        everything = conn.execute(
            "SELECT * FROM platform.ingestion_events_v WHERE document_id = %s", (document,)
        ).fetchall()
    assert rows == [
        ("inspect", "over_page_limit", 100),
        ("text", None, None),
        ("inspect", None, None),
        ("inspect", None, None),
        ("inspect", None, None),
    ]
    assert "secret" not in " ".join(str(value) for row in everything for value in row)


# --- ai_usage.at --------------------------------------------------------------------------------

USAGE = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
    "document_id, attempt, page_no, input_tokens, output_tokens, units, unit, unit_price, "
    "cost, request_id) VALUES (%s, 'ingest', 'textract', 'DetectDocumentText', '1.0', %s, %s, "
    "%s, 0, 0, 1, 'page', 0.0015, 0.0015, 'req-1')"
)


def test_a_new_usage_row_is_dated_by_the_database_and_the_worker_cannot_date_it(
    db: TestDb, reset: None
) -> None:
    s = db.seed
    document = _document(db, s.tenant_a, s.user_a, s.batch_a)
    before = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5)
    with worker(db) as conn:
        token = _claim(db, s.tenant_a, document)
        assert token
        _bind(conn, document, 1, token)
        conn.execute(USAGE, (s.tenant_a, document, 1, 1))
        # Its INSERT is by column, and neither new column is granted.
        for column, value in (("at", "2020-01-01T00:00:00Z"), ("at_estimated", "true")):
            dated = USAGE.replace("request_id)", f"request_id, {column})").replace(
                "'req-1')", f"'req-2', '{value}')"
            )
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(dated, (s.tenant_a, document, 1, 2))
        # And it still cannot read the table, or change a row of it.
        for statement in ("SELECT at FROM assay.ai_usage", "UPDATE assay.ai_usage SET at = now()"):
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT at, at_estimated FROM assay.ai_usage WHERE document_id = %s", (document,)
        ).fetchall()
    assert len(rows) == 1
    at, estimated = rows[0]
    assert estimated is False
    assert before <= at <= dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5)


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER, TSS, "audit_writer"])
def test_no_master_or_service_role_reads_usage(db: TestDb, role: str) -> None:
    """No read path was added: the table is as closed as it was."""
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT at, cost FROM assay.ai_usage")


def test_rows_that_existed_are_dated_from_their_documents_events_and_marked_estimated() -> None:
    """Migration 0013 on a database that already holds usage rows, as dev does."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0012")
        tenant, user, batch = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        with_text, with_events, with_nothing = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        text_at = dt.datetime(2026, 11, 27, 20, 58, 13, tzinfo=dt.UTC)
        older_attempt = dt.datetime(2026, 11, 20, 9, 0, tzinfo=dt.UTC)
        other_at = dt.datetime(2026, 11, 26, 8, 30, tzinfo=dt.UTC)
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(
                "INSERT INTO assay.tenants (id, name, kind, status) "
                "VALUES (%s, 'T', 'business', 'active')",
                (tenant,),
            )
            conn.execute(
                "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role) "
                "VALUES (%s, %s, 'sub', 'a@example.test', 'A', 'tenant-admin')",
                (user, tenant),
            )
            conn.execute(
                "INSERT INTO assay.batches (id, tenant_id, opened_by) VALUES (%s, %s, %s)",
                (batch, tenant, user),
            )
            for document in (with_text, with_events, with_nothing):
                conn.execute(
                    "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
                    "attempt) VALUES (%s, %s, %s, %s, 'x.pdf', 2)",
                    (document, tenant, batch, user),
                )
            for document, step, attempt, at in (
                # Attempt 2's text step, and an earlier attempt's, which must not be used.
                (with_text, "text", 2, text_at),
                (with_text, "text", 1, older_attempt),
                (with_text, "companion", 2, text_at + dt.timedelta(hours=3)),
                # No text event at all: the document's latest event stands in.
                (with_events, "worker", 2, other_at),
                (with_events, "isolation_probe", 2, other_at - dt.timedelta(hours=1)),
            ):
                conn.execute(
                    "INSERT INTO assay.document_events (tenant_id, document_id, step, status, "
                    "attempt, at) VALUES (%s, %s, %s, 'continue', %s, %s)",
                    (tenant, document, step, attempt, at),
                )
            for document in (with_text, with_text, with_events, with_nothing):
                conn.execute(USAGE, (tenant, document, 2, 1))

        before = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5)
        _migrate(name, "0013")

        with psycopg.connect(_conninfo(name)) as conn:
            rows = conn.execute(
                "SELECT document_id, at, at_estimated FROM assay.ai_usage ORDER BY at"
            ).fetchall()
            # The policies the migration gave itself are gone, and row security is still forced.
            policies = conn.execute(
                "SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'assay' "
                "AND tablename IN ('ai_usage', 'document_events') ORDER BY 1, 2"
            ).fetchall()
            forced = conn.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('ai_usage', 'document_events') ORDER BY 1"
            ).fetchall()
            # A row written after the migration is not estimated.
            conn.execute(USAGE, (tenant, with_nothing, 2, 2))
            later = conn.execute(
                "SELECT at_estimated FROM assay.ai_usage WHERE page_no = 2"
            ).fetchall()
        assert all(estimated is True for _document, _at, estimated in rows)
        dated = {(document, at) for document, at, _estimated in rows}
        assert (with_text, text_at) in dated
        assert (with_events, other_at) in dated
        assert [at for document, at, _ in rows if document == with_text] == [text_at, text_at]
        # With nothing to go by: the time of the migration.
        (fallback,) = [at for document, at, _ in rows if document == with_nothing]
        assert before <= fallback <= dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5)
        assert "usage_time_backfill" not in {policy for _table, policy in policies}
        assert ("ai_usage", "app_worker_bound_insert") in policies
        assert forced == [("ai_usage", True, True), ("document_events", True, True)]
        assert later == [(False,)]
    finally:
        _drop_database(name)


def test_migration_0013_goes_down_and_up_again_cleanly() -> None:
    def state(name: str) -> dict[str, list[tuple[object, ...]]]:
        queries = {
            "functions": "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace WHERE n.nspname IN ('pipeline', 'assay') ORDER BY 1, 2",
            "policies": "SELECT tablename, policyname, cmd FROM pg_policies "
            "WHERE schemaname = 'assay' ORDER BY 1, 2",
            "columns": "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges WHERE table_schema IN ('assay', "
            "'platform') AND grantee IN ('app_worker', 'app_tenant', 'pipeline_lookup', "
            "'platform_reader') ORDER BY 1, 2, 3, 4",
            "shape": "SELECT table_name, column_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'assay' "
            "AND table_name IN ('tenants', 'ai_usage') ORDER BY 1, 2",
            "constraints": "SELECT conname FROM pg_constraint c JOIN pg_namespace n "
            "ON n.oid = c.connamespace WHERE n.nspname = 'assay' ORDER BY 1",
            "indexes": "SELECT indexname FROM pg_indexes WHERE schemaname = 'assay' ORDER BY 1",
            "view": "SELECT column_name FROM information_schema.columns WHERE table_schema = "
            "'platform' AND table_name = 'ingestion_events_v' ORDER BY ordinal_position",
            "view_owner": "SELECT viewowner FROM pg_views WHERE schemaname = 'platform' "
            "AND viewname = 'ingestion_events_v'",
        }
        with psycopg.connect(_conninfo(name)) as conn:
            return {key: conn.execute(query).fetchall() for key, query in queries.items()}

    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0012")
        before = state(name)
        _migrate(name, "0013")
        after = state(name)

        assert set(after["functions"]) - set(before["functions"]) == {("pipeline", "worker_limits")}
        # One policy more, and it is the lookup owner's read of `tenants`.
        assert set(after["policies"]) - set(before["policies"]) == {
            ("tenants", "pipeline_lookup_read", "SELECT")
        }
        gained = set(after["columns"]) - set(before["columns"])
        # On `tenants`, app_tenant gained exactly one column to update. (On `ai_usage` it has
        # held the whole table since migration 0001, so the two new columns come with it.)
        assert {row for row in gained if row[0] == APP_TENANT and row[1] == "tenants"} == {
            (APP_TENANT, "tenants", "max_pages", "UPDATE"),
            (APP_TENANT, "tenants", "max_pages", "SELECT"),
            (APP_TENANT, "tenants", "max_pages_ceiling", "SELECT"),
        }
        assert {row[1] for row in gained if row[0] == APP_TENANT} == {"tenants", "ai_usage"}
        assert {row[1:] for row in gained if row[0] == "pipeline_lookup"} == {
            ("tenants", column, "SELECT") for column in ("id", "max_pages", "max_pages_ceiling")
        }
        assert {row[1:] for row in gained if row[0] == PLATFORM_READER} >= {
            ("ingestion_events_v", "page_limit", "SELECT")
        }
        # The worker gained no column of any table: only the right to call one function.
        assert {row for row in gained if row[0] == APP_WORKER} == set()
        assert set(after["constraints"]) - set(before["constraints"]) == {
            ("ck_tenants_max_pages",),
            ("ck_tenants_max_pages_ceiling",),
        }
        assert set(after["indexes"]) - set(before["indexes"]) == {("ix_ai_usage_tenant_id_at",)}
        assert [row[0] for row in after["view"]][-1] == "page_limit"
        assert after["view_owner"] == before["view_owner"] == [("platform_view_owner",)]

        _migrate(name, "0012", down=True)
        assert state(name) == before
        _migrate(name, "0013")
        assert state(name) == after
    finally:
        _drop_database(name)
