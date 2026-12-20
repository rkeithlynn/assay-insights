"""Migration 0029: a tenant's profile (owner, 2026-12-13). Tried as each role against a real
PostgreSQL.

- One table, `tenant_profile`, one row a business tenant, under forced row-level security.
- A tenant's role reads its own row and changes the profile's columns, never the key, the
  country or the generated last four digits; it adds and removes nothing.
- The platform writer makes the row (the tenant and its display name) and can neither read
  nor change it.
- **No role but the tenant's own reads `ein`.** Master roles read
  `platform.tenant_profiles_v`, which has the last four digits in its place.
- Nothing on `tenants` changes: a tenant's role still updates exactly three of its columns.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import (
    ALL_ROLES,
    APP_TENANT,
    APP_WORKER,
    MIGRATOR,
    PLATFORM_READER,
    PLATFORM_VIEW_OWNER,
    PLATFORM_WRITER,
)
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

TABLE = "tenant_profile"
VIEW = "tenant_profiles_v"
EDITABLE = (
    "display_name",
    "ein",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "zip",
    "phone",
    "primary_email",
    "billing_email",
    "alerts_email",
)
TENANT_UPDATES = (*EDITABLE, "updated_at", "updated_by")
VIEW_COLUMNS = (
    "tenant_id",
    "display_name",
    "ein_last4",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "zip",
    "country",
    "phone",
    "primary_email",
    "billing_email",
    "alerts_email",
    "updated_at",
)
ALL_COLUMNS = (*VIEW_COLUMNS, "ein", "updated_by")
TENANT = "INSERT INTO assay.tenants (id, name, kind, status) VALUES (%s, %s, %s, 'active')"
# Made up: an EIN's form, and no real organization's.
EIN = "00-1234567"


def add_tenant(name: str, label: str, kind: str = "business") -> uuid.UUID:
    tenant_id = uuid.uuid4()
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(TENANT, (tenant_id, label, kind))
    return tenant_id


def as_tenant(name: str, tenant_id: uuid.UUID) -> psycopg.Connection:
    conn = psycopg.connect(_conninfo(name, APP_TENANT))
    conn.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
    conn.commit()
    return conn


@pytest.fixture(scope="module")
def name() -> Iterator[str]:
    """A database of this module's own, at 0029."""
    database = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(database)
    try:
        _bootstrap_as_master(database)
        _migrate(database, "0029")
        yield database
    finally:
        _drop_database(database)


@pytest.fixture(scope="module")
def pair(name: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Two tenants, each with its profile, made as the platform writer makes one."""
    a, b = add_tenant(name, "Tenant A, LLC"), add_tenant(name, "Tenant B, Inc.")
    with psycopg.connect(_conninfo(name, PLATFORM_WRITER)) as conn:
        for tenant_id, label in ((a, "Tenant A, LLC"), (b, "Tenant B, Inc.")):
            conn.execute(
                "INSERT INTO assay.tenant_profile (tenant_id, display_name) VALUES (%s, %s)",
                (tenant_id, label),
            )
    with as_tenant(name, b) as conn:
        conn.execute("UPDATE assay.tenant_profile SET ein = '00-7654321'")
    return a, b


# --- The migration --------------------------------------------------------------------------------


def test_migration_0029_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0028")
        before = state(name)
        _migrate(name, "0029")
        after = state(name)

        # One table, and no column of any other.
        gained = set(after["shape"]) - set(before["shape"])
        assert {row[0] for row in gained} == {TABLE}
        assert {row[1] for row in gained} == set(ALL_COLUMNS)
        assert set(before["shape"]) <= set(after["shape"])
        assert (TABLE, True, True) in after["forced"]
        assert [row for row in after["forced"] if row[0] != TABLE] == before["forced"]

        # Its constraints, and no other constraint's words change.
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) - set(was) == {
            "pk_tenant_profile",
            "fk_tenant_profile_tenant_id_tenants",
            *(f"ck_tenant_profile_{column}" for column in (*EDITABLE, "country")),
        }
        assert {key: now[key] for key in was} == was

        # Three policies, all on the new table. No policy of `tenants` or any other table
        # is left behind by the backfill.
        new_policies = set(after["policies"]) - set(before["policies"])
        assert {(row[0], row[1], row[2], row[4]) for row in new_policies} == {
            (TABLE, "app_tenant_own_tenant", "ALL", "{app_tenant}"),
            (TABLE, "platform_writer_insert", "INSERT", "{platform_writer}"),
            (TABLE, "platform_view_owner_all", "SELECT", "{platform_view_owner}"),
        }
        assert set(before["policies"]) <= set(after["policies"])

        # Table-level: the tenant's role reads the table, the reader reads the view.
        new_tables = {
            row for row in set(after["tables"]) - set(before["tables"]) if row[0] in ALL_ROLES
        }
        assert {row for row in new_tables if row[0] != MIGRATOR} == {
            (APP_TENANT, TABLE, "SELECT"),
            (PLATFORM_READER, VIEW, "SELECT"),
            *(
                (PLATFORM_VIEW_OWNER, VIEW, privilege)
                for privilege in (
                    "DELETE",
                    "INSERT",
                    "REFERENCES",
                    "SELECT",
                    "TRIGGER",
                    "TRUNCATE",
                    "UPDATE",
                )
            ),
        }

        # Column-level, role by role. `ein` is the tenant's role's alone.
        new_columns = {
            row
            for row in set(after["columns"]) - set(before["columns"])
            if row[0] in ALL_ROLES and row[0] != MIGRATOR and row[1] == TABLE
        }
        assert {row for row in new_columns if row[0] == APP_TENANT} == {
            *((APP_TENANT, TABLE, column, "SELECT") for column in ALL_COLUMNS),
            *((APP_TENANT, TABLE, column, "UPDATE") for column in TENANT_UPDATES),
        }
        assert {row for row in new_columns if row[0] == PLATFORM_WRITER} == {
            (PLATFORM_WRITER, TABLE, "tenant_id", "INSERT"),
            (PLATFORM_WRITER, TABLE, "display_name", "INSERT"),
        }
        assert {row for row in new_columns if row[0] == PLATFORM_VIEW_OWNER} == {
            (PLATFORM_VIEW_OWNER, TABLE, column, "SELECT") for column in VIEW_COLUMNS
        }
        assert {row[0] for row in new_columns} == {APP_TENANT, PLATFORM_WRITER, PLATFORM_VIEW_OWNER}
        # Nothing new on any other table: `tenants` among them.
        assert not {
            row
            for row in set(after["columns"]) - set(before["columns"])
            if row[1] not in (TABLE, VIEW)
        }
        assert set(before["columns"]) <= set(after["columns"])

        # No function, trigger, routine grant, role membership or other view changes.
        for key in ("functions", "routines", "members", "triggers", "pointer_guard", "view"):
            assert after[key] == before[key], key
        assert after["view_meta"] == before["view_meta"]

        _migrate(name, "0028", down=True)
        assert state(name) == before
        with psycopg.connect(_conninfo(name)) as conn:
            assert conn.execute("SELECT to_regclass('platform.tenant_profiles_v')").fetchone() == (
                None,
            )
        _migrate(name, "0029")
        assert state(name) == after
    finally:
        _drop_database(name)


def test_every_business_tenant_there_is_gets_a_profile_under_its_legal_name() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0028")
        first = add_tenant(name, "Cobalt Harbor Lending, LLC (fictional)")
        second = add_tenant(name, "Second Example Bank")
        platform = add_tenant(name, "The platform", kind="platform")
        _migrate(name, "0029")
        with psycopg.connect(_conninfo(name)) as conn:
            rows = conn.execute(
                "SELECT tenant_id, display_name, ein, country, updated_at "
                "FROM assay.tenant_profile ORDER BY display_name"
            ).fetchall()
            # The two policies the backfill gave the migrator are gone.
            policies = conn.execute(
                "SELECT policyname FROM pg_policies WHERE schemaname = 'assay' "
                "AND policyname LIKE 'migrator%'"
            ).fetchall()
        assert rows == [
            (first, "Cobalt Harbor Lending, LLC (fictional)", None, "US", None),
            (second, "Second Example Bank", None, "US", None),
        ]
        assert platform not in {row[0] for row in rows}
        assert policies == []
        with psycopg.connect(_conninfo(name, MIGRATOR)) as conn:
            assert conn.execute("SELECT count(*) FROM assay.tenants").fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM assay.tenant_profile").fetchone() == (0,)
    finally:
        _drop_database(name)


# --- The tenant's own role ------------------------------------------------------------------------


def test_a_tenant_reads_and_changes_its_own_profile_and_no_other(
    name: str, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = pair
    with as_tenant(name, a) as conn:
        assert conn.execute("SELECT tenant_id FROM assay.tenant_profile").fetchall() == [(a,)]
        changed = conn.execute(
            "UPDATE assay.tenant_profile SET display_name = 'Tenant A', ein = %s, "
            "address_line1 = '1 Example Street', city = 'Springfield', state = 'GA', "
            "zip = '30301-0001', phone = '+14045550100', primary_email = 'a@example.test', "
            "updated_at = now()",
            (EIN,),
        ).rowcount
        assert changed == 1
        # Another tenant's row is not there to change, named or not.
        assert (
            conn.execute(
                "UPDATE assay.tenant_profile SET display_name = 'Taken' WHERE tenant_id = %s",
                (b,),
            ).rowcount
            == 0
        )
        assert conn.execute(
            "SELECT display_name, ein, ein_last4, country FROM assay.tenant_profile"
        ).fetchall() == [("Tenant A", EIN, "4567", "US")]
    with as_tenant(name, b) as conn:
        assert conn.execute("SELECT display_name, ein FROM assay.tenant_profile").fetchall() == [
            ("Tenant B, Inc.", "00-7654321")
        ]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE assay.tenant_profile SET tenant_id = gen_random_uuid()",
        "UPDATE assay.tenant_profile SET country = 'US'",
        "UPDATE assay.tenant_profile SET ein_last4 = '0000'",
        "INSERT INTO assay.tenant_profile (tenant_id, display_name) "
        "VALUES (gen_random_uuid(), 'Another')",
        "DELETE FROM assay.tenant_profile",
        "TRUNCATE assay.tenant_profile",
    ],
)
def test_a_tenant_never_changes_the_key_the_country_or_the_last_four_and_adds_or_removes_nothing(
    name: str, pair: tuple[uuid.UUID, uuid.UUID], statement: str
) -> None:
    # The generated column is refused as generated, whoever asks; the rest for want of the
    # privilege.
    refusals = (errors.InsufficientPrivilege, errors.GeneratedAlways)
    with as_tenant(name, pair[0]) as conn, pytest.raises(refusals) as refused:
        conn.execute(statement)
    assert isinstance(refused.value, errors.GeneratedAlways) == ("ein_last4" in statement)


def test_a_tenants_role_still_updates_exactly_three_columns_of_tenants(name: str) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        columns = conn.execute(
            "SELECT column_name FROM information_schema.column_privileges "
            "WHERE table_schema = 'assay' AND table_name = 'tenants' AND grantee = %s "
            "AND privilege_type = 'UPDATE' ORDER BY 1",
            (APP_TENANT,),
        ).fetchall()
        table_level = conn.execute(
            "SELECT has_table_privilege(%s, 'assay.tenants', 'UPDATE')", (APP_TENANT,)
        ).fetchone()
    assert [row[0] for row in columns] == ["answer_model", "extraction_model", "max_pages"]
    assert table_level == (False,)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        # A Social Security number's form is no EIN.
        ("ein", "123-45-6789"),
        ("ein", "001234567"),
        ("ein", "00-12345678"),
        ("ein", ""),
        ("display_name", ""),
        ("display_name", "x" * 201),
        ("address_line1", ""),
        ("address_line1", "x" * 101),
        ("city", "x" * 61),
        ("state", "ga"),
        ("state", "GEO"),
        ("zip", "3030"),
        ("zip", "30301-12"),
        ("zip", "ABCDE"),
        ("phone", "4045550100"),
        ("phone", "+11045550100"),
        ("phone", "+140455501000"),
        ("primary_email", "not-an-address"),
        ("billing_email", "two@@example.test"),
        ("alerts_email", "spaced out@example.test"),
        ("alerts_email", "x" * 250 + "@example.test"),
    ],
)
def test_the_database_refuses_a_value_that_is_not_in_its_form(
    name: str, pair: tuple[uuid.UUID, uuid.UUID], column: str, value: str
) -> None:
    with as_tenant(name, pair[0]) as conn:
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(f"UPDATE assay.tenant_profile SET {column} = %s", (value,))
        # The refusal names the check, and never the value.
        assert f"ck_tenant_profile_{column}" in str(refused.value)
        assert value == "" or value not in str(refused.value)


def test_the_country_is_the_united_states_and_nothing_else(name: str) -> None:
    tenant_id = add_tenant(name, "Elsewhere")
    with psycopg.connect(_conninfo(name)) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO assay.tenant_profile (tenant_id, display_name, country) "
            "VALUES (%s, 'Elsewhere', 'CA')",
            (tenant_id,),
        )


# --- The platform writer --------------------------------------------------------------------------


def test_the_platform_writer_makes_a_profile_and_can_neither_read_nor_change_it(
    name: str, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tenant_id = add_tenant(name, "Made Now")
    with psycopg.connect(_conninfo(name, PLATFORM_WRITER)) as conn:
        conn.execute(
            "INSERT INTO assay.tenant_profile (tenant_id, display_name) VALUES (%s, 'Made Now')",
            (tenant_id,),
        )
    for statement in (
        "SELECT display_name FROM assay.tenant_profile",
        "SELECT count(*) FROM assay.tenant_profile",
        "UPDATE assay.tenant_profile SET display_name = 'Changed'",
        "DELETE FROM assay.tenant_profile",
        # Nothing but the tenant and its display name can be given at creation.
        f"INSERT INTO assay.tenant_profile (tenant_id, display_name, ein) "
        f"VALUES (gen_random_uuid(), 'With an EIN', '{EIN}')",
        "SELECT * FROM platform.tenant_profiles_v",
    ):
        with (
            psycopg.connect(_conninfo(name, PLATFORM_WRITER)) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute(statement)


def test_a_tenant_has_one_profile(name: str, pair: tuple[uuid.UUID, uuid.UUID]) -> None:
    with (
        psycopg.connect(_conninfo(name, PLATFORM_WRITER)) as conn,
        pytest.raises(errors.UniqueViolation),
    ):
        conn.execute(
            "INSERT INTO assay.tenant_profile (tenant_id, display_name) VALUES (%s, 'Again')",
            (pair[0],),
        )


# --- Master roles, and everyone else --------------------------------------------------------------


def test_master_roles_read_every_profile_through_the_view_with_no_ein(
    name: str, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = pair
    with as_tenant(name, a) as conn:
        conn.execute("UPDATE assay.tenant_profile SET ein = %s", (EIN,))
    with psycopg.connect(_conninfo(name, PLATFORM_READER)) as conn:
        columns = [
            d.name
            for d in conn.execute("SELECT * FROM platform.tenant_profiles_v").description or []
        ]
        rows: dict[uuid.UUID, str | None] = dict(
            conn.execute(
                "SELECT tenant_id, ein_last4 FROM platform.tenant_profiles_v "
                "WHERE tenant_id = ANY(%s)",
                ([a, b],),
            ).fetchall()
        )
        everything = repr(conn.execute("SELECT * FROM platform.tenant_profiles_v").fetchall())
    assert columns == list(VIEW_COLUMNS)
    assert "ein" not in columns
    assert rows == {a: "4567", b: "4321"}
    assert EIN not in everything and "00-7654321" not in everything
    for statement in (
        "SELECT ein FROM assay.tenant_profile",
        "SELECT display_name FROM assay.tenant_profile",
        "SELECT ein FROM platform.tenant_profiles_v",
    ):
        with (
            psycopg.connect(_conninfo(name, PLATFORM_READER)) as conn,
            pytest.raises((errors.InsufficientPrivilege, errors.UndefinedColumn)),
        ):
            conn.execute(statement)


def test_the_view_is_the_view_owners_and_the_readers_alone(name: str) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        owner = conn.execute(
            "SELECT viewowner FROM pg_views WHERE schemaname = 'platform' AND viewname = %s",
            (VIEW,),
        ).fetchone()
        readers = conn.execute(
            "SELECT grantee FROM information_schema.table_privileges "
            "WHERE table_schema = 'platform' AND table_name = %s AND privilege_type = 'SELECT' "
            "AND grantee <> %s ORDER BY 1",
            (VIEW, PLATFORM_VIEW_OWNER),
        ).fetchall()
        options = conn.execute(
            "SELECT c.reloptions::text FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'platform' AND c.relname = %s",
            (VIEW,),
        ).fetchone()
    assert owner == (PLATFORM_VIEW_OWNER,)
    assert [row[0] for row in readers] == [PLATFORM_READER]
    assert options == ("{security_barrier=true}",)


@pytest.mark.parametrize("role", sorted(set(ALL_ROLES) - {APP_TENANT, MIGRATOR}))
def test_no_role_but_the_tenants_own_can_read_the_ein(name: str, role: str) -> None:
    with psycopg.connect(_conninfo(name)) as conn:
        column = conn.execute(
            "SELECT has_column_privilege(%s, 'assay.tenant_profile', 'ein', 'SELECT'), "
            "has_column_privilege(%s, 'assay.tenant_profile', 'ein', 'UPDATE'), "
            "has_table_privilege(%s, 'assay.tenant_profile', 'SELECT')",
            (role, role, role),
        ).fetchone()
    assert column == (False, False, False), role


def test_a_worker_session_reads_nothing_of_a_profile(name: str) -> None:
    with (
        psycopg.connect(_conninfo(name, APP_WORKER)) as conn,
        pytest.raises(errors.InsufficientPrivilege),
    ):
        conn.execute("SELECT display_name FROM assay.tenant_profile")


def test_a_session_with_no_tenant_sees_no_profile(
    name: str, pair: tuple[uuid.UUID, uuid.UUID]
) -> None:
    with psycopg.connect(_conninfo(name, APP_TENANT)) as conn:
        assert conn.execute("SELECT count(*) FROM assay.tenant_profile").fetchone() == (0,)
        assert conn.execute("UPDATE assay.tenant_profile SET city = 'Nowhere'").rowcount == 0
