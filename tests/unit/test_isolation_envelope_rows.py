"""The isolation Lambda's envelope-type checks (tests/isolation/test_rows.py; migration 0032),
run here against a real PostgreSQL, as `app_tenant`, exactly as the Lambda runs them.

They run in AWS only otherwise. This shows two things before a deploy: each passes on a
correct database, and each fails when what it guards is broken.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from assay_db.roles import APP_TENANT
from tests.isolation import envelope_seed
from tests.isolation import test_rows as rows
from tests.unit import envelope_rows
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


def rules_code(code: str) -> bool:
    """A code as the database's check takes one (migration 0032)."""
    return re.fullmatch(r"[A-Z0-9]{1,10}", code) is not None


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
    """Two tenants, each with a type of its own and a document that has it: more than the
    two isolation tenants hold in dev, so that a broken policy has something to show."""
    out = {}
    with psycopg.connect(_conninfo(name)) as conn:
        for label in ("a", "b"):
            tenant, user, batch, doc = (uuid.uuid4() for _ in range(4))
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
            conn.execute(
                "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
                "VALUES (%s, %s, 'closed', %s)",
                (batch, tenant, user),
            )
            conn.execute(
                "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
                "status) VALUES (%s, %s, %s, %s, 'made-up.pdf', 'ready')",
                (doc, tenant, batch, user),
            )
            made = envelope_rows.a_type(
                conn, tenant, "FIXTURE", required=["Made-up field"], ignore=["ungrounded_value"]
            )
            envelope_rows.give(conn, tenant, doc, made.envelope)
            conn.execute(
                "INSERT INTO assay.envelope_type_examples (tenant_id, envelope_type_id, "
                "document_id, attempt, origin) VALUES (%s, %s, %s, 1, 'assigned')",
                (tenant, made.envelope, doc),
            )
    return SimpleNamespace(tenant_a=out["a"], tenant_b=out["b"])


@pytest.fixture
def as_tenant(name: str) -> Iterator[AsTenant]:
    """As tests/isolation/conftest.py's: a transaction as `app_tenant`, always rolled back."""
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(name, APP_TENANT)),
        poolclass=NullPool,
    )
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


def test_the_isolation_checks_cover_every_table_of_the_slice() -> None:
    assert set(rows.ENVELOPE_TABLES) == set(envelope_rows.TABLES)
    deleted = {s.removeprefix("DELETE FROM assay.") for s in rows.ENVELOPE_NEVER if "DELETE" in s}
    assert deleted == set(envelope_rows.TABLES)


@pytest.mark.parametrize("table", rows.ENVELOPE_TABLES)
def test_no_table_shows_another_tenants_rows_on_a_correct_database(
    env: Any, as_tenant: AsTenant, table: str
) -> None:
    rows.test_envelope_type_tables_show_no_other_tenants_rows(env, as_tenant, table)
    # And the fixture gave each tenant a row of it, so the check had something to hide.
    own = as_tenant(env.tenant_a).execute(text(f"SELECT count(*) FROM assay.{table}")).scalar_one()
    assert own >= 1, table


def test_each_refusal_holds_on_a_correct_database(env: Any, as_tenant: AsTenant) -> None:
    rows.test_a_tenant_cannot_take_a_code_or_make_a_definition_for_another(env, as_tenant)
    rows.test_a_code_and_a_version_never_change_and_nothing_is_deleted(env, as_tenant)
    rows.test_an_envelope_type_cannot_ignore_a_reason_that_is_never_ignored(env, as_tenant)
    rows.test_the_database_holds_the_version_rules_for_the_tenants_role(env, as_tenant)


def test_the_checks_fail_when_what_they_guard_is_broken(
    name: str, env: Any, as_tenant: AsTenant
) -> None:
    """Each break is made and undone by the tables' owner; nothing of it is left behind."""
    release = as_tenant.release  # type: ignore[attr-defined]

    def broken(statement: str, undo: str, check: Callable[[], None]) -> None:
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(statement)
        try:
            # The check fails: by its own assertion, or because the statement it expected
            # to be refused for want of a grant now runs into something else.
            with pytest.raises((AssertionError, pytest.fail.Exception, DBAPIError)):
                check()
        finally:
            # First end the check's own transactions: the owner's statement would wait for
            # the locks they hold.
            release()
            with psycopg.connect(_conninfo(name)) as conn:
                conn.execute(undo)

    # A policy that shows every tenant's rows to every tenant.
    for table in ("form_types", "document_envelopes"):
        broken(
            f"CREATE POLICY everyone ON assay.{table} FOR SELECT TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda table=table: rows.test_envelope_type_tables_show_no_other_tenants_rows(  # type: ignore[misc]
                env, as_tenant, table
            ),
        )
    # A policy that lets a tenant write a code for another.
    broken(
        "CREATE POLICY anyone ON assay.type_codes FOR INSERT TO app_tenant WITH CHECK (true)",
        "DROP POLICY anyone ON assay.type_codes",
        lambda: rows.test_a_tenant_cannot_take_a_code_or_make_a_definition_for_another(
            env, as_tenant
        ),
    )
    # A tenant's role that could change a code, or delete.
    for privilege, table in (("UPDATE (code)", "type_codes"), ("DELETE", "envelope_type_examples")):
        broken(
            f"GRANT {privilege} ON assay.{table} TO {APP_TENANT}",
            f"REVOKE {privilege} ON assay.{table} FROM {APP_TENANT}",
            lambda: rows.test_a_code_and_a_version_never_change_and_nothing_is_deleted(
                env, as_tenant
            ),
        )
    # The ceiling's check gone, and a version rule gone.
    reasons = "ck_envelope_type_reasons_reason"
    broken(
        f"ALTER TABLE assay.envelope_type_reasons DROP CONSTRAINT {reasons}",
        f"ALTER TABLE assay.envelope_type_reasons ADD CONSTRAINT {reasons} "
        "CHECK (reason IN ('signature_unchecked', 'signing_times_disagree', "
        "'low_split_confidence', 'ungrounded_value', 'value_under_another_label', "
        "'role_term_differs', 'value_beside_a_blank'))",
        lambda: rows.test_an_envelope_type_cannot_ignore_a_reason_that_is_never_ignored(
            env, as_tenant
        ),
    )
    for trigger, table in (
        ("type_version_rises", "form_types"),
        ("version_row_is_written_once", "form_type_versions"),
        ("range_row_follows_its_type", "envelope_type_forms"),
        ("type_version_is_recorded", "form_types"),
    ):
        broken(
            f"ALTER TABLE assay.{table} DISABLE TRIGGER {trigger}",
            f"ALTER TABLE assay.{table} ENABLE TRIGGER {trigger}",
            lambda: rows.test_the_database_holds_the_version_rules_for_the_tenants_role(
                env, as_tenant
            ),
        )


# --- The seed of the two test tenants (owner, 2026-12-23) -----------------------------------


def _counts(name: str, tenant: uuid.UUID) -> dict[str, int]:
    """How many rows of each envelope table a tenant has, read as the tables' owner."""
    with psycopg.connect(_conninfo(name)) as conn:
        out = {}
        for table in envelope_rows.TABLES:
            row = conn.execute(
                f"SELECT count(*) FROM assay.{table} WHERE tenant_id = %s", (tenant,)
            ).fetchone()
            assert row is not None
            out[table] = int(row[0])
        return out


def _seed(name: str, tenant: uuid.UUID) -> bool:
    """`envelope_seed.ensure` as the Lambda's fixture runs it: as `app_tenant`, committed."""
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(name, APP_TENANT)),
        poolclass=NullPool,
    )
    try:
        with engine.begin() as conn:
            return envelope_seed.ensure(conn, tenant)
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


def test_the_seed_gives_a_tenant_a_row_in_every_envelope_table_as_the_tenants_own_role(
    env: Any, seeded: Any
) -> None:
    for tenant in (env.tenant_a, env.tenant_b):
        before, wrote, after = seeded[tenant]
        assert wrote is True
        # A row or two in each of the eleven (two codes: the form's and the envelope type's).
        assert {table: after[table] - before[table] for table in envelope_rows.TABLES} == {
            "type_codes": 2,
            **{table: 1 for table in envelope_rows.TABLES if table != "type_codes"},
        }


def test_the_seed_writes_once(name: str, env: Any, seeded: Any) -> None:
    for tenant in (env.tenant_a, env.tenant_b):
        assert _seed(name, tenant) is False
        assert _seed(name, tenant) is False
        assert _counts(name, tenant) == seeded[tenant][2]


def test_nothing_of_the_seed_is_offered_or_processed(name: str, env: Any, seeded: Any) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        for tenant in (env.tenant_a, env.tenant_b):
            for table, column, value in rows.SEEDED:
                found = conn.execute(
                    f"SELECT status FROM assay.{table} WHERE tenant_id = %s AND {column} = %s",
                    (tenant, value),
                ).fetchall()
                assert found == [("retired",)], table
            document = conn.execute(
                "SELECT status, batch_id FROM assay.documents WHERE id = %s",
                (envelope_seed.document_id(tenant),),
            ).fetchone()
            assert document == ("discarded", envelope_seed.batch_id(tenant))
            # No upload of it and no step of it: nothing to scan, queue or start.
            for table in ("batch_files", "document_events"):
                rows_of_it = conn.execute(
                    f"SELECT count(*) FROM assay.{table} WHERE document_id = %s",
                    (envelope_seed.document_id(tenant),),
                ).fetchone()
                assert rows_of_it == (0,), table
        # The worker's lookup answers for an active type only: never for the seed's.
        definition = conn.execute(
            "SELECT pg_get_functiondef('pipeline.worker_envelope_type()'::regprocedure)"
        ).fetchone()
        assert definition is not None and "'active'" in definition[0]


def test_the_seed_holds_no_code_the_other_checks_use() -> None:
    """The checks above it write `ISOTEST...` codes and a field named 'Isolation test' in
    transactions that are rolled back: the seed's own words are others, so neither meets
    the other's row."""
    source = Path(rows.__file__).read_text(encoding="utf-8")
    assert "ISOTEST" in source
    for word in (envelope_seed.FORM_CODE, envelope_seed.ENVELOPE_CODE):
        assert not word.startswith("ISOTEST")
        assert rules_code(word)
    assert envelope_seed.FIELD_NAME != "Isolation test"


@pytest.mark.parametrize("table", rows.ENVELOPE_TABLES)
def test_each_tenant_sees_only_its_own_real_rows_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any, table: str
) -> None:
    rows.test_each_tenant_has_envelope_rows_and_sees_only_its_own(env, as_tenant, None, table)


def test_the_checks_on_real_rows_hold_on_a_correct_database(
    env: Any, as_tenant: AsTenant, seeded: Any
) -> None:
    rows.test_a_tenant_cannot_read_or_change_another_tenants_envelope_rows_by_their_ids(
        env, as_tenant, None
    )
    rows.test_a_tenant_cannot_use_another_tenants_form_or_envelope_type(env, as_tenant, None)


def test_the_checks_on_real_rows_fail_when_what_they_guard_is_broken(
    name: str, env: Any, as_tenant: AsTenant, seeded: Any
) -> None:
    """Each break is made and undone by the tables' owner, and a constraint is put back as
    it was found."""
    release = as_tenant.release  # type: ignore[attr-defined]

    def broken(statement: str, undo: str, check: Callable[[], None]) -> None:
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(statement)
        try:
            with pytest.raises((AssertionError, pytest.fail.Exception, DBAPIError)):
                check()
        finally:
            release()
            with psycopg.connect(_conninfo(name)) as conn:
                conn.execute(undo)

    # A policy that shows every tenant's rows to every tenant: seen at once, now that the
    # other tenant has rows.
    for table in rows.ENVELOPE_TABLES:
        broken(
            f"CREATE POLICY everyone ON assay.{table} FOR SELECT TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda table=table: rows.test_each_tenant_has_envelope_rows_and_sees_only_its_own(  # type: ignore[misc]
                env, as_tenant, None, table
            ),
        )
    # A policy that lets a tenant read and change another tenant's rows by their IDs.
    for table in ("field_definitions", "form_types", "envelope_types"):
        broken(
            f"CREATE POLICY everyone ON assay.{table} TO app_tenant USING (true)",
            f"DROP POLICY everyone ON assay.{table}",
            lambda: (
                rows.test_a_tenant_cannot_read_or_change_another_tenants_envelope_rows_by_their_ids(
                    env, as_tenant, None
                )
            ),
        )
    # A foreign key that no longer carries the tenant's own form, or its own envelope type.
    for table, constraint in (
        ("envelope_type_forms", "fk_envelope_type_forms_form_version"),
        ("document_envelopes", "fk_document_envelopes_envelope_type"),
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
            lambda: rows.test_a_tenant_cannot_use_another_tenants_form_or_envelope_type(
                env, as_tenant, None
            ),
        )
