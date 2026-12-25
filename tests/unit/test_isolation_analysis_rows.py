"""The isolation Lambda's Contract Analysis checks (tests/isolation/test_rows.py; migration
0033; owner, 2026-12-25), run here against a real PostgreSQL, as `app_tenant`, exactly as
the Lambda runs them.

They run in AWS only otherwise. This shows three things before a deploy: the seed gives
each tenant a row in each of the four tables, once, and leaves nothing offered, run or
billed; each check passes on a correct database; and each fails when what it guards is
broken.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from assay_db.roles import APP_TENANT
from tests.isolation import analysis_seed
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
# The four tables of migration 0033, as its own test names them.
TABLES = ("tenant_analysis_models", "analyses", "analysis_documents", "analysis_findings")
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
    models. Neither has a row of Contract Analysis yet."""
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
        for table in (*TABLES, "batches", "documents"):
            row = conn.execute(
                f"SELECT count(*) FROM assay.{table} WHERE tenant_id = %s", (tenant,)
            ).fetchone()
            assert row is not None
            out[table] = int(row[0])
        return out


def _seed(name: str, tenant: uuid.UUID) -> bool:
    """`analysis_seed.ensure` as the Lambda's fixture runs it: as `app_tenant`, committed."""
    engine = _engine(name)
    try:
        with engine.begin() as conn:
            return analysis_seed.ensure(conn, tenant)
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


def test_the_isolation_checks_cover_the_four_tables_of_the_migration() -> None:
    assert rows.ANALYSIS_TABLES == TABLES
    deleted = {s.removeprefix("DELETE FROM assay.") for s in rows.ANALYSIS_NEVER if "DELETE" in s}
    assert deleted == set(TABLES)
    # Every table of the migration that has an ID of the analysis is asked for it.
    assert {table for table, _column in rows.ANALYSIS_BY_ID} == set(TABLES) - {
        "tenant_analysis_models"
    }


def test_the_seed_gives_a_tenant_one_row_in_each_table_as_the_tenants_own_role(
    env: Any, seeded: Any
) -> None:
    for tenant in (env.tenant_a, env.tenant_b):
        before, wrote, after = seeded[tenant]
        assert wrote is True
        assert before == dict.fromkeys((*TABLES, "batches", "documents"), 0)
        assert after == dict.fromkeys((*TABLES, "batches", "documents"), 1)


def test_the_seed_writes_once(name: str, env: Any, seeded: Any) -> None:
    for tenant in (env.tenant_a, env.tenant_b):
        assert _seed(name, tenant) is False
        assert _seed(name, tenant) is False
        assert _counts(name, tenant) == seeded[tenant][2]


def test_nothing_of_the_seed_is_offered_run_or_billed(name: str, env: Any, seeded: Any) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        for tenant in (env.tenant_a, env.tenant_b):
            # The model row allows nothing and is no default: the allowed list, which reads
            # only rows that allow, is as empty as it was, so "an admin has chosen" is too.
            models = conn.execute(
                "SELECT allowed, is_default, selectable_id FROM assay.tenant_analysis_models "
                "WHERE tenant_id = %s",
                (tenant,),
            ).fetchall()
            assert models == [(False, False, None)]
            analysis = conn.execute(
                "SELECT id, status, error_code, result_key, model_answered, documents, "
                "findings, findings_code, findings_model FROM assay.analyses WHERE tenant_id = %s",
                (tenant,),
            ).fetchall()
            assert analysis == [
                (
                    analysis_seed.analysis_id(tenant),
                    "failed",
                    analysis_seed.ERROR_CODE,
                    None,
                    False,
                    1,
                    1,
                    1,
                    0,
                )
            ]
            # No model was called for it: no usage row, so nothing on Billing; no audit row.
            usage = conn.execute(
                "SELECT count(*) FROM assay.ai_usage WHERE tenant_id = %s", (tenant,)
            ).fetchone()
            assert usage == (0,)
            audit = conn.execute(
                "SELECT count(*) FROM assay.audit_log WHERE tenant_id = %s", (tenant,)
            ).fetchone()
            assert audit == (0,)
            document = conn.execute(
                "SELECT status, batch_id FROM assay.documents WHERE id = %s",
                (analysis_seed.document_id(tenant),),
            ).fetchone()
            assert document == ("discarded", analysis_seed.batch_id(tenant))
            # No upload of it and no step of it: nothing to scan, queue or start.
            for table in ("batch_files", "document_events"):
                of_it = conn.execute(
                    f"SELECT count(*) FROM assay.{table} WHERE document_id = %s",
                    (analysis_seed.document_id(tenant),),
                ).fetchone()
                assert of_it == (0,), table


def test_the_api_reads_only_rows_that_allow_so_the_seeds_row_changes_no_tenants_models() -> None:
    """The API's own statement for a tenant's allowed models, read from its source: a row
    that does not allow is not among them."""
    from assay_api.routes import analyses

    assert "FROM assay.tenant_analysis_models" in analyses.ALLOWED
    assert "WHERE tenant_id = :tenant AND allowed" in analyses.ALLOWED


def test_a_tenant_that_already_chose_that_model_keeps_its_own_row(name: str) -> None:
    """An admin of a test tenant may have allowed the very model the seed names before the
    seed first runs: the seed then leaves that row as it is, and writes the rest."""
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
        first = conn.execute("SELECT id FROM assay.ai_models ORDER BY id LIMIT 1").fetchone()
        assert first is not None
        conn.execute(
            "INSERT INTO assay.tenant_analysis_models "
            "(tenant_id, model_id, selectable_id, allowed, is_default) "
            "VALUES (%s, %s, %s, true, true)",
            (tenant, first[0], first[0]),
        )
    assert _seed(name, tenant) is True
    with psycopg.connect(_conninfo(name)) as conn:
        kept = conn.execute(
            "SELECT model_id, allowed, is_default FROM assay.tenant_analysis_models "
            "WHERE tenant_id = %s",
            (tenant,),
        ).fetchall()
        assert kept == [(first[0], True, True)]
        assert _counts(name, tenant)["analyses"] == 1


def test_with_no_model_in_the_catalog_the_seed_says_so_and_writes_nothing() -> None:
    database = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(database)
    try:
        _bootstrap_as_master(database)
        _migrate(database)
        tenant, user = uuid.uuid4(), uuid.uuid4()
        with psycopg.connect(_conninfo(database)) as conn:
            conn.execute(
                "INSERT INTO assay.tenants (id, name, kind, status) "
                "VALUES (%s, 'Made-up tenant', 'business', 'active')",
                (tenant,),
            )
            conn.execute(
                "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
                "VALUES (%s, %s, %s, 'd@example.test', 'U', 'tenant-admin', 'active')",
                (user, tenant, str(uuid.uuid4())),
            )
        with pytest.raises(analysis_seed.NoCatalogModel):
            _seed(database, tenant)
        assert _counts(database, tenant) == dict.fromkeys((*TABLES, "batches", "documents"), 0)
    finally:
        _drop_database(database)


# --- The checks, on a correct database -----------------------------------------------------------


@pytest.mark.parametrize("table", TABLES)
def test_each_tenant_sees_only_its_own_rows_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any, table: str
) -> None:
    rows.test_each_tenant_has_analysis_rows_and_sees_only_its_own(env, as_tenant, None, table)


def test_each_refusal_holds_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any
) -> None:
    rows.test_a_tenant_cannot_read_or_change_another_tenants_analysis_rows(env, as_tenant, None)
    rows.test_a_tenant_cannot_write_an_analysis_row_for_another(env, as_tenant, None)
    rows.test_a_tenant_cannot_use_another_tenants_analysis_or_document(env, as_tenant, None)
    rows.test_an_analysis_never_changes_and_nothing_of_it_is_deleted(env, as_tenant, None)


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
            # The check fails: by its own assertion, or because the statement it expected
            # to be refused now runs into something else.
            with pytest.raises((AssertionError, pytest.fail.Exception, DBAPIError)):
                check()
        finally:
            # First end the check's own transactions: the owner's statement would wait for
            # the locks they hold.
            release()
            with psycopg.connect(_conninfo(name)) as conn:
                conn.execute(undo)

    # A policy that shows every tenant's rows to every tenant, on each of the four.
    for table in TABLES:
        broken(
            f"CREATE POLICY everyone ON assay.{table} FOR SELECT TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda table=table: rows.test_each_tenant_has_analysis_rows_and_sees_only_its_own(  # type: ignore[misc]
                env, as_tenant, None, table
            ),
        )
    # The same, seen by the analysis's own ID; and one that lets a tenant change another's
    # allowed models.
    for table in ("analyses", "analysis_documents", "analysis_findings"):
        broken(
            f"CREATE POLICY everyone ON assay.{table} FOR SELECT TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda: rows.test_a_tenant_cannot_read_or_change_another_tenants_analysis_rows(
                env, as_tenant, None
            ),
        )
    broken(
        "CREATE POLICY everyone ON assay.tenant_analysis_models TO app_tenant USING (true)",
        "DROP POLICY everyone ON assay.tenant_analysis_models",
        lambda: rows.test_a_tenant_cannot_read_or_change_another_tenants_analysis_rows(
            env, as_tenant, None
        ),
    )
    # A policy that lets a tenant write a row for another, on each of the four.
    for table in TABLES:
        broken(
            f"CREATE POLICY anyone ON assay.{table} FOR INSERT TO app_tenant WITH CHECK (true)",
            f"DROP POLICY anyone ON assay.{table}",
            lambda: rows.test_a_tenant_cannot_write_an_analysis_row_for_another(
                env, as_tenant, None
            ),
        )
    # A foreign key that no longer carries the tenant's own analysis, or its own document.
    for table, constraint in (
        ("analysis_findings", "fk_analysis_findings_tenant_id_analysis_id_analyses"),
        ("analysis_documents", "fk_analysis_documents_tenant_id_analysis_id_analyses"),
        ("analysis_documents", "fk_analysis_documents_tenant_id_document_id_documents"),
    ):
        with psycopg.connect(_conninfo(name)) as conn:
            found = conn.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s "
                "AND conrelid = %s::regclass",
                (constraint, f"assay.{table}"),
            ).fetchone()
        assert found is not None, constraint
        broken(
            f"ALTER TABLE assay.{table} DROP CONSTRAINT {constraint}",
            f"ALTER TABLE assay.{table} ADD CONSTRAINT {constraint} {found[0]}",
            lambda: rows.test_a_tenant_cannot_use_another_tenants_analysis_or_document(
                env, as_tenant, None
            ),
        )
    # A tenant's role that could change an analysis or a finding, or delete.
    for privilege, table in (
        ("UPDATE (status)", "analyses"),
        ("UPDATE (code)", "analysis_findings"),
        ("UPDATE (attempt)", "analysis_documents"),
        ("UPDATE (model_id)", "tenant_analysis_models"),
        ("DELETE", "analysis_findings"),
        ("DELETE", "tenant_analysis_models"),
    ):
        broken(
            f"GRANT {privilege} ON assay.{table} TO {APP_TENANT}",
            f"REVOKE {privilege} ON assay.{table} FROM {APP_TENANT}",
            lambda: rows.test_an_analysis_never_changes_and_nothing_of_it_is_deleted(
                env, as_tenant, None
            ),
        )


def test_everything_is_as_it_was_after_the_breaks(name: str, env: Any, seeded: Any) -> None:
    """The break test's own check: the checks pass again, so each break was undone."""
    with psycopg.connect(_conninfo(name)) as conn:
        policies = conn.execute(
            "SELECT count(*) FROM pg_policies WHERE schemaname = 'assay' "
            "AND policyname IN ('everyone', 'anyone')"
        ).fetchone()
        assert policies == (0,)
    for tenant in (env.tenant_a, env.tenant_b):
        assert _counts(name, tenant) == seeded[tenant][2]
