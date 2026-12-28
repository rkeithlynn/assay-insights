"""The isolation Lambda's checks on a draft package's tables and the Envelope summary's
(tests/isolation/test_rows.py; migrations 0036 to 0044), run here against a real
PostgreSQL, as `app_tenant`, exactly as the Lambda runs them.

They run in AWS only otherwise. This shows three things before a deploy: the seed gives
each tenant a row in each of the six tables, once, and leaves nothing to scan, read, offer
or bill; each check passes on a correct database; and each fails when what it guards is
broken.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from assay_db import packages, records
from assay_db.roles import APP_TENANT
from tests.isolation import package_seed
from tests.isolation import test_rows as rows
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)

pytestmark = requires_db

AsTenant = Callable[[uuid.UUID | None], Connection]
# The six tables of migrations 0036 to 0044 that hold a tenant's rows.
TABLES = (
    "packages",
    "package_files",
    "package_grants",
    "package_reads",
    "envelope_summaries",
    "record_removals",
)
MODEL = uuid.UUID("5b0e7a52-3c1d-4f86-9a47-d2e6f1c80b33")
OTHER_MODEL = uuid.UUID("9c4d1f08-6b2a-4e75-8d19-a7f3c5e20b64")


@pytest.fixture(scope="module")
def name() -> Iterator[str]:
    database = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(database)
    try:
        _bootstrap_as_master(database)
        _migrate(database)
        yield database
    finally:
        _drop_database(database)


@pytest.fixture(scope="module")
def env(name: str) -> Any:
    """Two tenants as the isolation run has them, each with a user, and a catalog of two
    models. Neither has a draft package yet."""
    out = {}
    with psycopg.connect(_conninfo(name)) as conn:
        for model, label in ((MODEL, "one"), (OTHER_MODEL, "two")):
            conn.execute(
                "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
                "status, strict_tools) VALUES (%s, %s, %s, ARRAY['ingest', 'query'], 1, 5, "
                "'active', false)",
                (model, f"Made-up model {label}", f"us.made-up-{label}"),
            )
        for label in ("a", "b"):
            tenant, user = uuid.uuid4(), uuid.uuid4()
            out[label] = tenant
            conn.execute(
                "INSERT INTO assay.tenants (id, name, kind, status) "
                "VALUES (%s, %s, 'business', 'active')",
                (tenant, f"Isolation Test {label.upper()}"),
            )
            conn.execute(
                "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
                "VALUES (%s, %s, %s, %s, 'U', 'tenant-admin', 'active')",
                (user, tenant, str(uuid.uuid4()), f"{label}@example.test"),
            )
    return SimpleNamespace(tenant_a=out["a"], tenant_b=out["b"])


def _engine(name: str) -> Engine:
    return create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(name, APP_TENANT)),
        poolclass=NullPool,
    )


@pytest.fixture
def as_tenant(name: str) -> Iterator[AsTenant]:
    """As tests/isolation/conftest.py's: a transaction as `app_tenant`, always rolled back."""
    engine = _engine(name)
    connections: list[Connection] = []

    def _connect(tenant_id: uuid.UUID | None) -> Connection:
        conn = engine.connect()
        connections.append(conn)
        if tenant_id is not None:
            conn.execute(
                text("SELECT pg_catalog.set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        return conn

    def release() -> None:
        while connections:
            conn = connections.pop()
            conn.rollback()
            conn.close()

    _connect.release = release  # type: ignore[attr-defined]
    try:
        yield _connect
    finally:
        release()
        engine.dispose()


def _counts(name: str, tenant: uuid.UUID) -> dict[str, int]:
    """How many rows of each table a tenant has, read as the tables' owner."""
    with psycopg.connect(_conninfo(name)) as conn:
        out = {}
        for table in TABLES:
            row = conn.execute(
                f"SELECT count(*) FROM assay.{table} WHERE tenant_id = %s", (tenant,)
            ).fetchone()
            assert row is not None
            out[table] = int(row[0])
        return out


def _seed(name: str, tenant: uuid.UUID) -> bool:
    """`package_seed.ensure` as the Lambda's fixture runs it: as `app_tenant`, committed."""
    engine = _engine(name)
    try:
        with engine.begin() as conn:
            return package_seed.ensure(conn, tenant)
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def seeded(name: str, env: Any) -> dict[uuid.UUID, tuple[dict[str, int], bool, dict[str, int]]]:
    """Both tenants seeded once: for each, its rows before, what the seed said, its rows
    after."""
    out = {}
    for tenant in (env.tenant_a, env.tenant_b):
        before = _counts(name, tenant)
        out[tenant] = (before, _seed(name, tenant), _counts(name, tenant))
    return out


# --- The seed ------------------------------------------------------------------------------------


def test_the_isolation_checks_cover_the_six_tables() -> None:
    assert rows.PACKAGE_TABLES == TABLES
    deleted = {s.removeprefix("DELETE FROM assay.") for s in rows.PACKAGE_NEVER if "DELETE" in s}
    assert deleted == set(TABLES)
    written = {s.split()[2] for s in (rows.A_PACKAGE, *rows.PACKAGE_INSERTS)}
    assert written == {f"assay.{table}" for table in TABLES}


def test_the_seed_gives_a_tenant_one_row_in_each_table_and_writes_once(
    name: str, env: Any, seeded: Any
) -> None:
    for tenant in (env.tenant_a, env.tenant_b):
        before, wrote, after = seeded[tenant]
        assert wrote is True
        assert before == dict.fromkeys(TABLES, 0)
        assert after == dict.fromkeys(TABLES, 1)
        assert _seed(name, tenant) is False
        assert _counts(name, tenant) == after


def test_the_sweeper_the_worker_and_the_retention_find_nothing_of_the_seed(
    name: str, env: Any, seeded: Any
) -> None:
    """The seed's package is no work for anybody, today or in two years."""
    engine = _engine(name)
    try:
        for tenant in (env.tenant_a, env.tenant_b):
            with engine.begin() as conn:
                conn.execute(
                    text("SELECT pg_catalog.set_config('app.tenant_id', :tid, true)"),
                    {"tid": str(tenant)},
                )
                for now in (
                    dt.datetime.now(dt.UTC),
                    dt.datetime.now(dt.UTC) + dt.timedelta(days=730),
                ):
                    assert packages.tenants_with_work(conn, now) == []
                    assert packages.expire_due(conn, tenant, now) == []
                    assert packages.refuse_overdue(conn, now) == []
                    assert packages.files_kept_longer_than(conn, 0, now) == 0
                assert packages.tenants_with_ready(conn) == []
                assert packages.to_empty(conn) == []
                assert packages.to_read(conn) == []
                later = dt.datetime.now(dt.UTC) + dt.timedelta(days=730)
                assert records.tenants_past_period(conn, later) == []
                assert records.past_period(conn, later, 100) == []
                # Its file's key is a registered upload's, and it has its verdict already.
                package, file = package_seed.package_id(tenant), package_seed.file_id(tenant)
                assert packages.tenant_for_upload(conn, f"uploads/{package}/{file}") == tenant
    finally:
        engine.dispose()
    with psycopg.connect(_conninfo(name)) as conn:
        for tenant in (env.tenant_a, env.tenant_b):
            for table in ("ai_usage", "audit_log", "analyses"):
                assert conn.execute(
                    f"SELECT count(*) FROM assay.{table} WHERE tenant_id = %s", (tenant,)
                ).fetchone() == (0,), table
            assert conn.execute(
                "SELECT status, result_key, error_code, statements_shown "
                "FROM assay.envelope_summaries WHERE tenant_id = %s",
                (tenant,),
            ).fetchall() == [("failed", None, package_seed.ERROR_CODE, 0)]
            # The removal's record is of no summary there is.
            assert conn.execute(
                "SELECT count(*) FROM assay.record_removals r JOIN assay.envelope_summaries s "
                "ON s.id = r.record_id WHERE r.tenant_id = %s",
                (tenant,),
            ).fetchone() == (0,)


def test_with_no_model_in_the_catalog_the_seed_says_so_and_writes_nothing(
    name: str, env: Any
) -> None:
    class NoModels:
        """The connection, but for a catalog that is empty."""

        def __init__(self, conn: Connection) -> None:
            self.conn = conn

        def execute(self, statement: Any, values: Any = None) -> Any:
            if "assay.ai_models" in str(statement):
                return SimpleNamespace(scalar=lambda: None)
            return self.conn.execute(statement, values)

    tenant, user = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(
            "INSERT INTO assay.tenants (id, name, kind, status) "
            "VALUES (%s, 'Made-up tenant', 'business', 'active')",
            (tenant,),
        )
        conn.execute(
            "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
            "VALUES (%s, %s, %s, 'c@example.test', 'U', 'tenant-admin', 'active')",
            (user, tenant, str(uuid.uuid4())),
        )
    engine = _engine(name)
    try:
        with pytest.raises(package_seed.NoCatalogModel), engine.begin() as conn_:
            package_seed.ensure(NoModels(conn_), tenant)  # type: ignore[arg-type]
    finally:
        engine.dispose()
    assert _counts(name, tenant) == dict.fromkeys(TABLES, 0)


# --- The checks, on a correct database -----------------------------------------------------------


@pytest.mark.parametrize("table", TABLES)
def test_each_tenant_sees_only_its_own_rows_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any, table: str
) -> None:
    rows.test_each_tenant_has_package_rows_and_sees_only_its_own(env, as_tenant, None, table)


def test_each_refusal_holds_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any
) -> None:
    rows.test_a_tenant_changes_nothing_of_another_tenants_package(env, as_tenant, None)
    rows.test_a_tenant_cannot_write_a_package_row_for_another(env, as_tenant, None)
    rows.test_a_tenant_cannot_use_another_tenants_package(env, as_tenant, None)
    rows.test_what_is_recorded_of_a_package_never_changes_and_nothing_is_deleted(
        env, as_tenant, None
    )


# --- The checks, when what they guard is broken --------------------------------------------------


def test_the_checks_fail_when_what_they_guard_is_broken(
    name: str, env: Any, as_tenant: AsTenant, seeded: Any
) -> None:
    """Each break is made and undone by the tables' owner, and a constraint is put back as
    it was found: nothing of it is left behind."""
    release = as_tenant.release  # type: ignore[attr-defined]

    def broken(statement: str, undo: str, check: Callable[[], None]) -> None:
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(statement)
        try:
            # By the check's own assertion, or because the statement it expected to be
            # refused now runs into something else.
            with pytest.raises((AssertionError, pytest.fail.Exception, DBAPIError)):
                check()
        finally:
            # First end the check's own transactions: the owner's statement would wait for
            # the locks they hold.
            release()
            with psycopg.connect(_conninfo(name)) as conn:
                conn.execute(undo)

    for table in TABLES:
        # A policy that shows every tenant's rows to every tenant, and one that lets a
        # tenant write a row for another.
        broken(
            f"CREATE POLICY everyone ON assay.{table} FOR SELECT TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda table=table: rows.test_each_tenant_has_package_rows_and_sees_only_its_own(  # type: ignore[misc]
                env, as_tenant, None, table
            ),
        )
        broken(
            f"CREATE POLICY anyone ON assay.{table} FOR INSERT TO app_tenant WITH CHECK (true)",
            f"DROP POLICY anyone ON assay.{table}",
            lambda: rows.test_a_tenant_cannot_write_a_package_row_for_another(env, as_tenant, None),
        )
        broken(
            f"GRANT DELETE ON assay.{table} TO {APP_TENANT}",
            f"REVOKE DELETE ON assay.{table} FROM {APP_TENANT}",
            lambda: rows.test_what_is_recorded_of_a_package_never_changes_and_nothing_is_deleted(
                env, as_tenant, None
            ),
        )
    # A policy that lets a tenant change another's package, its file or its grant.
    for table in ("packages", "package_files", "package_grants"):
        broken(
            f"CREATE POLICY everyone ON assay.{table} TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda: rows.test_a_tenant_changes_nothing_of_another_tenants_package(
                env, as_tenant, None
            ),
        )
    # A foreign key that no longer carries the tenant's own package.
    for table in (*TABLES[1:], "analyses"):
        with psycopg.connect(_conninfo(name)) as conn:
            found = conn.execute(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE contype = 'f' AND conrelid = %s::regclass "
                "AND confrelid = 'assay.packages'::regclass",
                (f"assay.{table}",),
            ).fetchall()
        assert len(found) == 1, table
        constraint, definition = found[0]
        broken(
            f"ALTER TABLE assay.{table} DROP CONSTRAINT {constraint}",
            f"ALTER TABLE assay.{table} ADD CONSTRAINT {constraint} {definition}",
            lambda: rows.test_a_tenant_cannot_use_another_tenants_package(env, as_tenant, None),
        )
    # A role that could move what is recorded.
    for column, table in (
        ("file_days", "packages"),
        ("kind", "package_files"),
        ("expires_at", "package_grants"),
        ("outcome", "package_reads"),
        ("status", "envelope_summaries"),
        ("removed_at", "record_removals"),
    ):
        broken(
            f"GRANT UPDATE ({column}) ON assay.{table} TO {APP_TENANT}",
            f"REVOKE UPDATE ({column}) ON assay.{table} FROM {APP_TENANT}",
            lambda: rows.test_what_is_recorded_of_a_package_never_changes_and_nothing_is_deleted(
                env, as_tenant, None
            ),
        )


def test_everything_is_as_it_was_after_the_breaks(name: str, env: Any, seeded: Any) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        policies = conn.execute(
            "SELECT count(*) FROM pg_policies WHERE schemaname = 'assay' "
            "AND policyname IN ('everyone', 'anyone')"
        ).fetchone()
        assert policies == (0,)
    for tenant in (env.tenant_a, env.tenant_b):
        assert _counts(name, tenant) == seeded[tenant][2]
