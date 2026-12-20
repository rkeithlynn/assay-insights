"""The isolation Lambda's profile checks (tests/isolation/test_rows.py; migration 0029), run
here against a real PostgreSQL, as `app_tenant`, exactly as the Lambda runs them.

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
from sqlalchemy.pool import NullPool

from assay_db.roles import ALL_ROLES, APP_TENANT, MIGRATOR, PLATFORM_READER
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
KEY_AND_NAME = (
    rows.test_a_tenant_adds_and_removes_no_profile_and_never_changes_its_key_or_its_legal_name
)
STATEMENTS: list[str] = next(
    mark.args[1]
    for mark in KEY_AND_NAME.pytestmark  # type: ignore[attr-defined]
    if mark.name == "parametrize"
)


@pytest.fixture(scope="module")
def name() -> Iterator[str]:
    database = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(database)
    try:
        _bootstrap_as_master(database)
        # Two tenants there before the revision, as the two isolation tenants are in dev:
        # the revision itself gives each its profile.
        _migrate(database, "0028")
        yield database
    finally:
        _drop_database(database)


@pytest.fixture(scope="module")
def env(name: str) -> Any:
    a, b = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(_conninfo(name)) as conn:
        for tenant_id, label in ((a, "Isolation Test A"), (b, "Isolation Test B")):
            conn.execute(
                "INSERT INTO assay.tenants (id, name, kind, status) "
                "VALUES (%s, %s, 'business', 'active')",
                (tenant_id, label),
            )
    _migrate(name, "0029")
    return SimpleNamespace(tenant_a=a, tenant_b=b)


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


def test_the_isolation_checks_name_every_role_but_the_tenants_own_and_the_owner() -> None:
    assert set(rows.NOT_THE_TENANTS_OWN) == set(ALL_ROLES) - {APP_TENANT, MIGRATOR}


def test_each_profile_check_passes_on_a_correct_database(env: Any, as_tenant: AsTenant) -> None:
    rows.test_a_tenant_reads_and_changes_its_own_profile_and_not_the_others(env, as_tenant)
    rows.test_what_master_roles_read_of_a_profile_has_the_last_four_digits_and_no_ein(as_tenant)


@pytest.mark.parametrize("statement", STATEMENTS)
def test_each_refusal_holds_on_a_correct_database(
    env: Any, as_tenant: AsTenant, statement: str
) -> None:
    KEY_AND_NAME(env, as_tenant, statement)


@pytest.mark.parametrize("role", rows.NOT_THE_TENANTS_OWN)
def test_no_role_reads_an_ein_on_a_correct_database(as_tenant: AsTenant, role: str) -> None:
    rows.test_no_role_but_the_tenants_own_can_read_an_ein(as_tenant, role)


def test_the_checks_fail_when_what_they_guard_is_broken(
    name: str, env: Any, as_tenant: AsTenant
) -> None:
    """Each break is made and undone by the tables' owner; nothing of it is left behind."""
    release = as_tenant.release  # type: ignore[attr-defined]

    def broken(statement: str, undo: str, check: Callable[[], None]) -> None:
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(statement)
        try:
            with pytest.raises((AssertionError, pytest.fail.Exception)):
                check()
        finally:
            # First end the check's own transactions: the owner's statement would wait for
            # the locks they hold.
            release()
            with psycopg.connect(_conninfo(name)) as conn:
                conn.execute(undo)

    # A master role given the EIN.
    broken(
        f"GRANT SELECT (ein) ON assay.tenant_profile TO {PLATFORM_READER}",
        f"REVOKE SELECT (ein) ON assay.tenant_profile FROM {PLATFORM_READER}",
        lambda: rows.test_no_role_but_the_tenants_own_can_read_an_ein(as_tenant, PLATFORM_READER),
    )
    # A tenant's role that could remove its profile, or rename itself.
    for privilege, table, statement in (
        ("DELETE", "tenant_profile", "DELETE FROM assay.tenant_profile"),
        ("UPDATE (name)", "tenants", "UPDATE assay.tenants SET name = 'Renamed by itself'"),
    ):
        broken(
            f"GRANT {privilege} ON assay.{table} TO {APP_TENANT}",
            f"REVOKE {privilege} ON assay.{table} FROM {APP_TENANT}",
            lambda statement=statement: KEY_AND_NAME(env, as_tenant, statement),  # type: ignore[misc]
        )
    # A policy that shows every tenant's profile to every tenant.
    broken(
        "CREATE POLICY everyone ON assay.tenant_profile FOR SELECT TO app_tenant USING (true)",
        "DROP POLICY everyone ON assay.tenant_profile",
        lambda: rows.test_a_tenant_reads_and_changes_its_own_profile_and_not_the_others(
            env, as_tenant
        ),
    )
