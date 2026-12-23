"""The isolation Lambda's envelope-type checks (tests/isolation/test_rows.py; migration 0032),
run here against a real PostgreSQL, as `app_tenant`, exactly as the Lambda runs them.

They run in AWS only otherwise. This shows two things before a deploy: each passes on a
correct database, and each fails when what it guards is broken.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from assay_db.roles import APP_TENANT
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
