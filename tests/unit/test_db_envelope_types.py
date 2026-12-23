"""Migration 0032: envelope types, slice 1 (owner, 2026-12-22).

Against a real PostgreSQL 17, signed in as each role itself. The tenant role reads, adds and
changes only what it may, and deletes nothing; a code is taken once, for a form or for an
envelope type, and never changed; **the version rules hold for every role, the tables' owner
and a superuser included**; the platform's never list is refused by the database; another
tenant's rows are invisible and cannot be named; the worker reads only its bound document's
envelope type, through its lookup; the demo's rows are moved exactly, and the way back
restores them and is refused where it must be.

They replace the demo's `test_db_document_types.py`: each of its tests has its counterpart
here, named in this file's last comment.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from assay_db import envelopes, models
from assay_db.roles import APP_TENANT
from assay_schemas import doctypes
from assay_schemas import envelopes as rules
from tests.unit import envelope_rows as rows
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import _admin, _bind, _claim, _document, worker

pytestmark = requires_db

MIGRATION = importlib.import_module("assay_db.migrations.versions.0032_envelope_types")
DEMO = importlib.import_module("assay_db.migrations.versions.0026_document_types")
TABLES = MIGRATION.TABLES


def test_the_lists_are_one_in_code_in_the_model_and_in_the_migration(db: TestDb) -> None:
    assert models.ENVELOPE_IGNORABLE == doctypes.IGNORABLE == MIGRATION.IGNORABLE
    assert not set(doctypes.IGNORABLE) & set(doctypes.NEVER_IGNORED)
    # The owner's never list (BUILD_SPEC.md section 14), and a missing required field.
    for reason in (
        "signature_modified",
        "envelope_ids_disagree",
        "signers_disagree",
        "no_text",
        "pages_unread",
        "validation_failed",
        "extraction_incomplete",
        "page_text_truncated",
        doctypes.REQUIRED_FIELD_MISSING,
    ):
        assert reason in doctypes.NEVER_IGNORED
    assert models.FIELD_DEFINITION_KINDS == rules.FIELD_KINDS == MIGRATION.KINDS
    # `number` of the demo is `integer` (owner, 2026-12-22).
    assert "number" not in rules.FIELD_KINDS and "integer" in rules.FIELD_KINDS
    assert models.TYPE_STATUSES == rules.STATUSES == MIGRATION.STATUSES
    assert models.TYPE_CODE_KINDS == rules.CODE_KINDS == MIGRATION.CODE_KINDS
    assert models.BUILT_IN_FORMS == rules.BUILT_IN_FORMS == MIGRATION.BUILT_IN_FORMS
    assert models.LOOK_ALIKE_CODES == rules.LOOK_ALIKE_CODES == MIGRATION.LOOK_ALIKE_CODES
    assert models.ENVELOPE_ORIGINS == rules.ORIGINS == MIGRATION.ORIGINS
    assert models.EXAMPLE_ORIGINS == rules.EXAMPLE_ORIGINS == MIGRATION.EXAMPLE_ORIGINS
    assert models.PLATFORM_FIELD_NAMES == tuple(rules.PLATFORM_FIELDS) == MIGRATION.PLATFORM_FIELDS
    assert (models.NAME_KEY, models.PAGES, models.RANGE) == (
        MIGRATION.NAME_KEY,
        MIGRATION.PAGES,
        MIGRATION.RANGE,
    )
    assert set(MIGRATION.TABLES) == set(rows.TABLES)
    # A name is compared the same way in code and in the database's unique index.
    names = ["Loan amount", "loan_amount", "LOAN-AMOUNT", "  Fee (late) ", "A&B / C.d, e'f", "x"]
    with psycopg.connect(db.url) as conn:
        for name in names:
            got = conn.execute(f"SELECT {MIGRATION.NAME_KEY.replace('name', '%s::text')}", (name,))
            assert got.fetchone() == (rules.name_key(name),), name


def test_every_platform_field_has_one_kind_and_a_tenants_name_never_equals_one() -> None:
    assert len(rules.PLATFORM_FIELDS) == 38
    assert set(rules.PLATFORM_FIELDS.values()) <= set(rules.FIELD_KINDS)
    assert set(rules.PLATFORM_FIELDS) >= rules.PLATFORM_SENSITIVE
    assert rules.name_key("Loan amount") in rules.PLATFORM_NAME_KEYS
    assert rules.name_key("Principal amount") not in rules.PLATFORM_NAME_KEYS
    # A tenant's code is capitals and digits, so it is never a built-in form's.
    for built_in in rules.BUILT_IN_FORMS:
        assert not rules.code_allowed(built_in)
    for code in rules.LOOK_ALIKE_CODES:
        assert rules.CODE_PATTERN.match(code) and not rules.code_allowed(code)
    assert rules.envelope_code_for("LOAN", set()) == "ELOAN"
    assert rules.envelope_code_for("LOAN", {"ELOAN", "E1"}) == "E2"
    assert rules.envelope_code_for("ABCDEFGHIJ", set()) == "E1"


@contextmanager
def committed(db: TestDb, tenant: uuid.UUID) -> Iterator[psycopg.Connection]:
    """A transaction as app_tenant in `tenant` that commits (as_role rolls back)."""
    with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
        yield conn


@contextmanager
def session(db: TestDb, who: str, tenant: uuid.UUID) -> Iterator[psycopg.Connection]:
    """A transaction that is rolled back: as the tenant's role, or as a superuser (whom no
    grant and no policy holds back, so only the database's own rules can refuse it)."""
    if who == "superuser":
        with psycopg.connect(db.url) as conn:
            try:
                yield conn
            finally:
                conn.rollback()
    else:
        with as_role(db, APP_TENANT, tenant) as conn:
            yield conn


def _clear(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        rows.clear(conn)


@pytest.fixture
def made(db: TestDb) -> Iterator[rows.Made]:
    """A type of tenant A, committed: two required fields, one optional, one ignored reason."""
    _clear(db)
    with committed(db, db.seed.tenant_a) as conn:
        made = rows.a_type(
            conn,
            db.seed.tenant_a,
            "LOAN",
            required=["Borrower", "Principal amount"],
            optional=["Maturity"],
            ignore=["low_split_confidence"],
        )
    yield made
    _clear(db)


def test_a_tenant_makes_and_changes_its_types_and_deletes_nothing(
    db: TestDb, made: rows.Made
) -> None:
    s = db.seed
    with committed(db, s.tenant_a) as conn:
        conn.execute("UPDATE assay.form_types SET status = 'retired' WHERE id = %s", (made.form,))
        conn.execute(
            "UPDATE assay.field_definitions SET name = 'Debtor', sensitive = true, "
            "updated_at = now() WHERE id = %s",
            (made.definitions[0],),
        )
    for table in TABLES:
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute(f"DELETE FROM assay.{table}")
    for statement in (
        "UPDATE assay.type_codes SET code = 'OTHER'",
        "UPDATE assay.type_codes SET kind = 'envelope'",
        "UPDATE assay.form_types SET code = 'OTHER'",
        "UPDATE assay.envelope_types SET code = 'OTHER'",
        "UPDATE assay.field_definitions SET kind = 'date'",
        "UPDATE assay.form_type_versions SET title = 'Other'",
        "UPDATE assay.envelope_type_versions SET title = 'Other'",
        "UPDATE assay.form_type_fields SET required = false",
        "UPDATE assay.envelope_type_reasons SET reason = 'ungrounded_value'",
        "UPDATE assay.document_envelopes SET document_id = gen_random_uuid()",
        "UPDATE assay.envelope_type_examples SET origin = 'upload'",
        f"UPDATE assay.form_types SET tenant_id = '{s.tenant_b}'",
    ):
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute(statement)


EXPECTED_UPDATE_COLUMNS: dict[str, set[str]] = {
    "type_codes": set(),
    "field_definitions": {"name", "sensitive", "status", "updated_at"},
    "form_types": {"status", "version"},
    "form_type_versions": set(),
    "form_type_fields": {"version_to"},
    "envelope_types": {"status", "version"},
    "envelope_type_versions": set(),
    "envelope_type_forms": {"version_to"},
    "envelope_type_reasons": {"version_to"},
    "document_envelopes": {"envelope_type_id", "origin", "assigned_by", "assigned_at"},
    "envelope_type_examples": set(),
}


def test_the_tenant_role_updates_only_these_columns_and_never_a_code(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        columns = conn.execute(
            "SELECT table_name, privilege_type, column_name "
            "FROM information_schema.column_privileges "
            "WHERE grantee = %s AND table_schema = 'assay' AND table_name = ANY(%s)",
            (APP_TENANT, list(TABLES)),
        ).fetchall()
        table_level = conn.execute(
            "SELECT table_name, privilege_type FROM information_schema.table_privileges "
            "WHERE grantee = %s AND table_schema = 'assay' AND table_name = ANY(%s)",
            (APP_TENANT, list(TABLES)),
        ).fetchall()
        others = conn.execute(
            "SELECT DISTINCT grantee FROM information_schema.table_privileges "
            "WHERE table_schema = 'assay' AND table_name = ANY(%s) "
            "UNION SELECT DISTINCT grantee FROM information_schema.column_privileges "
            "WHERE table_schema = 'assay' AND table_name = ANY(%s)",
            (list(TABLES), list(TABLES)),
        ).fetchall()
    assert set(EXPECTED_UPDATE_COLUMNS) == set(TABLES)
    for table in TABLES:
        updatable = {c for t, p, c in columns if t == table and p == "UPDATE"}
        assert updatable == EXPECTED_UPDATE_COLUMNS[table], table
        assert {p for t, p in table_level if t == table} == {"SELECT", "INSERT"}, table
        assert (table, "UPDATE", "tenant_id") not in set(columns)
    # The tables' owner, the tenant's role and the lookup's owner: no master role, no worker
    # role, no view owner has anything on any of them.
    assert {g for (g,) in others} == {"migrator", APP_TENANT, "pipeline_lookup"}


# --- The version rules, for every role --------------------------------------------------------

WHO = ("app_tenant", "superuser")


def _refused(db: TestDb, who: str, *statements: str) -> None:
    """The last statement is refused by a rule of the database's own (a check)."""
    with session(db, who, db.seed.tenant_a) as conn:
        for statement in statements[:-1]:
            conn.execute(statement)
        with pytest.raises(errors.CheckViolation):
            conn.execute(statements[-1])


# (the type's table, its versions' table, the column that names the type, a range table,
#  the rest of a new range row)
FAMILIES = (
    ("form_types", "form_type_versions", "form_type_id", "form_type_fields",
     "platform_field, position", "'loan_amount', 9"),
    ("envelope_types", "envelope_type_versions", "envelope_type_id", "envelope_type_reasons",
     "reason", "'ungrounded_value'"),
    ("envelope_types", "envelope_type_versions", "envelope_type_id", "envelope_type_forms",
     "built_in_form, position", "'paystub', 9"),
)  # fmt: skip


@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("family", FAMILIES, ids=lambda f: f[3])
def test_the_database_holds_the_version_rules_for_every_role(
    db: TestDb, made: rows.Made, who: str, family: tuple[str, ...]
) -> None:
    parent, versions, column, ranges, more, values = family
    tenant = f"'{db.seed.tenant_a}'"
    type_id = f"'{made.form if parent == 'form_types' else made.envelope}'"
    kind = "form" if parent == "form_types" else "envelope"
    bump = f"UPDATE assay.{parent} SET version = version + 1 WHERE id = {type_id}"
    row_of = (
        f"INSERT INTO assay.{versions} (tenant_id, {column}, version, title) "
        f"VALUES ({tenant}, {type_id}, %s, 'Next')"
    )
    opened = (
        f"INSERT INTO assay.{ranges} (tenant_id, {column}, {more}, version_from, version_to) "
        f"VALUES ({tenant}, {type_id}, {values}, %s, %s)"
    )
    close = f"UPDATE assay.{ranges} SET version_to = %s WHERE {column} = {type_id}"

    # A type is made at version 1.
    _refused(
        db,
        who,
        f"INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES ({tenant}, 'NEW1', '{kind}')",
        f"INSERT INTO assay.{parent} (tenant_id, code, version) VALUES ({tenant}, 'NEW1', 2)",
    )
    # Its version rises by exactly one.
    _refused(db, who, f"UPDATE assay.{parent} SET version = version + 2 WHERE id = {type_id}")
    _refused(
        db,
        who,
        bump,
        bump,
        row_of % 3,
        f"UPDATE assay.{parent} SET version = 2 WHERE id = {type_id}",
    )
    # A transaction cannot end with a version that has no row of its own.
    _refused(db, who, bump, "SET CONSTRAINTS ALL IMMEDIATE")
    # A version's row is written for the current version only.
    _refused(db, who, row_of % 2)
    _refused(db, who, bump, row_of % 3)
    # A range row begins at the current version, open.
    _refused(db, who, opened % (2, "NULL"))
    _refused(db, who, bump, row_of % 2, opened % (1, "NULL"))
    _refused(db, who, bump, row_of % 2, opened % (2, 3))
    # version_to is the current version, and is set once.
    _refused(db, who, close % 2)
    _refused(db, who, bump, row_of % 2, close % 3)
    _refused(db, who, bump, row_of % 2, close % 2, bump, row_of % 3, close % 3)

    # The save the rules are for: the next version, its row, a row closed and one opened.
    with session(db, who, db.seed.tenant_a) as conn:
        conn.execute(bump)
        conn.execute(row_of % 2)
        conn.execute(close % 2)
        conn.execute(opened % (2, "NULL"))
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert conn.execute(
            f"SELECT count(*) FROM assay.{ranges} WHERE {column} = {type_id} AND version_to = 2"
        ).fetchone() != (0,)


def test_what_no_grant_lets_the_tenant_try_is_refused_to_the_owner_too(
    db: TestDb, made: rows.Made
) -> None:
    """A version's row and a range row are never changed, a definition's kind never, and
    `sensitive` never goes back: as a superuser, whom no grant holds back."""
    one = "UPDATE assay.field_definitions SET sensitive = true"
    for statements in (
        ("UPDATE assay.form_type_versions SET title = 'Other'",),
        ("UPDATE assay.envelope_type_versions SET pages_max = 3",),
        ("UPDATE assay.form_type_fields SET required = NOT required",),
        ("UPDATE assay.form_type_fields SET position = position + 1",),
        ("UPDATE assay.envelope_type_forms SET expected = false",),
        ("UPDATE assay.envelope_type_reasons SET reason = 'ungrounded_value'",),
        ("UPDATE assay.field_definitions SET kind = 'date'",),
        (one, "UPDATE assay.field_definitions SET sensitive = false"),
    ):
        _refused(db, "superuser", *statements)
    # And as the tenant's role, the one of these it has a grant for.
    _refused(db, "app_tenant", one, "UPDATE assay.field_definitions SET sensitive = false")


# --- Codes ------------------------------------------------------------------------------------


def test_a_code_is_one_namespace_never_reused_and_never_a_look_alike(
    db: TestDb, made: rows.Made
) -> None:
    s = db.seed
    tenant = (s.tenant_a,)
    # LOAN is a form's, ELOAN an envelope type's: neither can be taken again, for either.
    for code, kind in (("LOAN", "form"), ("LOAN", "envelope"), ("ELOAN", "form")):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.UniqueViolation):
            conn.execute(
                "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (%s, %s, %s)",
                (s.tenant_a, code, kind),
            )
    # A form cannot stand on an envelope type's code, nor an envelope type on a form's.
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute("INSERT INTO assay.form_types (tenant_id, code) VALUES (%s, 'ELOAN')", tenant)
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO assay.envelope_types (tenant_id, code) VALUES (%s, 'LOAN')", tenant
        )
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO assay.form_types (tenant_id, code, code_kind) VALUES (%s, 'ELOAN', 'envelope')",  # noqa: E501
            tenant,
        )
    # A code no row of type_codes holds is no code.
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute("INSERT INTO assay.form_types (tenant_id, code) VALUES (%s, 'NOCODE')", tenant)
    for code in (*rules.LOOK_ALIKE_CODES, "loan", "TOOLONGCODE1", "A B", ""):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(
                "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (%s, %s, 'form')",
                (s.tenant_a, code),
            )
    # Another tenant's codes are its own.
    with as_role(db, APP_TENANT, s.tenant_b) as conn:
        rows.a_form(conn, s.tenant_b, "LOAN")


def test_a_name_is_one_definition_among_the_active_ones(db: TestDb, made: rows.Made) -> None:
    s = db.seed
    for name in ("borrower", "BORROWER", " Borrower ", "Borrower."):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.UniqueViolation):
            rows.a_definition(conn, s.tenant_a, name, "date")
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(
            "UPDATE assay.field_definitions SET status = 'retired' WHERE id = %s",
            (made.definitions[0],),
        )
        rows.a_definition(conn, s.tenant_a, "borrower", "date")
    with as_role(db, APP_TENANT, s.tenant_b) as conn:
        rows.a_definition(conn, s.tenant_b, "Borrower")
    for name, kind, error in (
        ("", "text", errors.CheckViolation),
        ("x" * 61, "text", errors.CheckViolation),
        ("Other", "number", errors.CheckViolation),
        ("Other", "currency", errors.CheckViolation),
    ):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(error):
            rows.a_definition(conn, s.tenant_a, name, kind)


# --- What a row may hold ----------------------------------------------------------------------


def test_a_use_names_exactly_one_field_and_a_platform_field_is_one_of_the_list(
    db: TestDb, made: rows.Made
) -> None:
    s = db.seed
    insert = (
        "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, definition_id, "
        "platform_field, position, version_from) VALUES (%s, %s, %s, %s, 9, 1)"
    )
    for definition, platform in (
        (None, None),
        (made.definitions[0], "loan_amount"),
        (None, "not_a_field"),
        (None, "Loan amount"),
    ):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(insert, (s.tenant_a, made.form, definition, platform))
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        for name in rules.PLATFORM_FIELDS:
            conn.execute(insert, (s.tenant_a, made.form, None, name))
    # A form in an envelope type: one of the tenant's at a version it has, or a built-in one.
    form_row = (
        "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
        "form_type_id, form_version, built_in_form, version_from) VALUES (%s, %s, 9, %s, %s, %s, 1)"
    )
    for form, version, built_in, error in (
        (None, None, None, errors.CheckViolation),
        (made.form, 1, "paystub", errors.CheckViolation),
        (made.form, None, None, errors.CheckViolation),
        (None, None, "not_a_form", errors.CheckViolation),
        (made.form, 7, None, errors.ForeignKeyViolation),
    ):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(error):
            conn.execute(form_row, (s.tenant_a, made.envelope, form, version, built_in))
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        for built_in in rules.BUILT_IN_FORMS:
            conn.execute(form_row, (s.tenant_a, made.envelope, None, None, built_in))


@pytest.mark.parametrize("reason", doctypes.NEVER_IGNORED)
def test_a_reason_that_is_never_ignored_cannot_be_stored(
    db: TestDb, made: rows.Made, reason: str
) -> None:
    s = db.seed
    for who in WHO:
        with session(db, who, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(
                "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
                "version_from) VALUES (%s, %s, %s, 1)",
                (s.tenant_a, made.envelope, reason),
            )


@pytest.mark.parametrize("reason", doctypes.IGNORABLE)
def test_each_ignorable_reason_can_be_stored(db: TestDb, made: rows.Made, reason: str) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(
            "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
            "version_from) VALUES (%s, %s, %s, 1)",
            (s.tenant_a, made.envelope, reason),
        )


def test_a_documents_row_says_cleared_exactly_when_it_names_no_type(
    db: TestDb, made: rows.Made
) -> None:
    s = db.seed
    row = (
        "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, origin) "
        "VALUES (%s, %s, %s, %s)"
    )
    for envelope, origin in (
        (made.envelope, "cleared"),
        (None, "assigned"),
        (None, "upload"),
        (made.envelope, "recognised"),
    ):
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(row, (s.tenant_a, s.doc_a, envelope, origin))
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(row, (s.tenant_a, s.doc_a, made.envelope, "upload"))
        # One row a document.
        with pytest.raises(errors.UniqueViolation):
            conn.execute(row, (s.tenant_a, s.doc_a, None, "cleared"))
    # An example is a type a person gave: never a clearing.
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO assay.envelope_type_examples (tenant_id, envelope_type_id, document_id, "
            "attempt, origin) VALUES (%s, %s, %s, 1, 'cleared')",
            (s.tenant_a, made.envelope, s.doc_a),
        )


def test_another_tenants_rows_are_invisible_and_cannot_be_named(
    db: TestDb, made: rows.Made
) -> None:
    s = db.seed
    with committed(db, s.tenant_a) as conn:
        rows.give(conn, s.tenant_a, s.doc_a, made.envelope)
    with as_role(db, APP_TENANT, s.tenant_b) as conn:
        for table in TABLES:
            assert conn.execute(f"SELECT count(*) FROM assay.{table}").fetchone() == (0,)
    # The composite keys refuse another tenant's type, form and definition; the policy
    # refuses a row written for another tenant.
    for statement, params in (
        (
            "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, "
            "origin) VALUES (%s, %s, %s, 'assigned')",
            (s.tenant_b, s.doc_b, made.envelope),
        ),
        (
            "INSERT INTO assay.envelope_type_examples (tenant_id, envelope_type_id, document_id, "
            "attempt, origin) VALUES (%s, %s, %s, 1, 'assigned')",
            (s.tenant_b, made.envelope, s.doc_b),
        ),
        (
            "UPDATE assay.batches SET envelope_type_id = %s WHERE tenant_id = %s",
            (made.envelope, s.tenant_b),
        ),
    ):
        with as_role(db, APP_TENANT, s.tenant_b) as conn, pytest.raises(errors.ForeignKeyViolation):
            conn.execute(statement, params)
    with as_role(db, APP_TENANT, s.tenant_b) as conn, pytest.raises(errors.InsufficientPrivilege):
        rows.a_definition(conn, s.tenant_a, "Theirs")
    # A row for another tenant's form: that form does not exist for this session, so the
    # version rule refuses the row before the policy is even asked.
    with as_role(db, APP_TENANT, s.tenant_b) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, platform_field, "
            "position, version_from) VALUES (%s, %s, 'loan_amount', 9, 1)",
            (s.tenant_a, made.form),
        )


# --- The worker's lookup ------------------------------------------------------------------------


@contextmanager
def tenant_engine(db: TestDb, tenant: uuid.UUID) -> Iterator[Any]:
    """A SQLAlchemy transaction as app_tenant in `tenant`, as the API opens one."""
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(db.name, APP_TENANT)),
        poolclass=NullPool,
    )
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            yield conn
    finally:
        engine.dispose()


def test_the_worker_reads_its_bound_documents_envelope_type_and_nothing_else(db: TestDb) -> None:
    _clear(db)
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    s = db.seed
    mine = _document(db, s.tenant_a, s.user_a, s.batch_a)
    other = _document(db, s.tenant_a, s.user_a, s.batch_a)
    with committed(db, s.tenant_a) as conn:
        made = rows.a_type(
            conn,
            s.tenant_a,
            "LOAN",
            required=["Principal amount", "Borrower"],
            optional=["Optional"],
            platform_required=["loan_number"],
            ignore=["low_split_confidence"],
        )
        another = rows.a_type(conn, s.tenant_a, "OTHER", required=["Something else"])
        rows.give(conn, s.tenant_a, mine, made.envelope)
        rows.give(conn, s.tenant_a, other, another.envelope, "upload")
    token = _claim(db, s.tenant_a, mine)
    assert token is not None
    function = "SELECT * FROM pipeline.worker_envelope_type()"
    with worker(db) as conn:
        assert conn.execute(function).fetchall() == []
        _bind(conn, mine, 1, token)
        # The type's ID and version, the required fields' names in the form's order (a
        # platform field by its fixed name), and the reasons it ignores.
        assert conn.execute(function).fetchall() == [
            (
                made.envelope,
                1,
                ["Principal amount", "Borrower", "loan_number"],
                ["low_split_confidence"],
            )
        ]
        for table in TABLES:
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(f"SELECT 1 FROM assay.{table}")
    # A new version of the form is a new version of the envelope type, and the lookup
    # answers by it: a field taken out is no longer required, and its row is still there.
    with tenant_engine(db, s.tenant_a) as conn:
        saved = envelopes.change_form(
            conn,
            made.form,
            tenant_id=s.tenant_a,
            user_id=s.user_a,
            spec=envelopes.FormSpec(
                title="Made-up form",
                title_hints=("made-up hint",),
                fields=(
                    envelopes.FieldUse(made.definitions[1], None, True, None),
                    envelopes.FieldUse(made.definitions[2], None, True, None),
                ),
            ),
            status="active",
        )
        assert (saved.version, saved.new_version, saved.reached) == (2, True, (made.envelope,))
        envelopes.set_ignored_reasons(
            conn,
            made.envelope,
            tenant_id=s.tenant_a,
            user_id=s.user_a,
            reasons=["ungrounded_value"],
            ignorable=doctypes.IGNORABLE,
            never_ignored=doctypes.NEVER_IGNORED,
        )
    with worker(db) as conn:
        _bind(conn, mine, 1, token)
        assert conn.execute(function).fetchall() == [
            (made.envelope, 3, ["Borrower", "Optional"], ["ungrounded_value"])
        ]
    with psycopg.connect(db.url) as conn:
        kept = conn.execute(
            "SELECT count(*) FROM assay.form_type_fields WHERE form_type_id = %s", (made.form,)
        ).fetchone()
    # Four uses as made; two closed and opened again at the new version (a new place, a new
    # required mark). Nothing is deleted.
    assert kept == (6,)
    # A retired type is no type.
    _admin(db, "UPDATE assay.envelope_types SET status = 'retired' WHERE id = %s", made.envelope)
    with worker(db) as conn:
        _bind(conn, mine, 1, token)
        assert conn.execute(function).fetchall() == []
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    _clear(db)
    # The shared database's later tests count documents: these two go again.
    for table in ("worker_grants", "document_events", "batch_files"):
        _admin(db, f"DELETE FROM assay.{table} WHERE document_id IN (%s, %s)", mine, other)
    _admin(db, "DELETE FROM assay.documents WHERE id IN (%s, %s)", mine, other)


def test_the_lookup_is_a_locked_down_definer_and_its_predecessor_is_gone(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        found = conn.execute(
            "SELECT p.proname, p.prosecdef, p.proconfig::text, r.rolname, "
            "pg_get_function_result(p.oid) FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner "
            "WHERE n.nspname = 'pipeline' AND p.proname IN ('worker_envelope_type', "
            "'worker_document_type')"
        ).fetchall()
        grantees = conn.execute(
            "SELECT grantee FROM information_schema.routine_privileges "
            "WHERE routine_schema = 'pipeline' AND routine_name = 'worker_envelope_type' "
            "AND grantee <> 'pipeline_lookup'"
        ).fetchall()
    assert found == [
        (
            "worker_envelope_type",
            True,
            '{"search_path=pg_catalog, pg_temp"}',
            "pipeline_lookup",
            "TABLE(envelope_type_id uuid, version integer, required_fields text[], "
            "ignored_reasons text[])",
        )
    ]
    assert grantees == [("app_worker",)]


def test_matching_by_name_is_code_only() -> None:
    stored = frozenset({"loan_amount", "title", "Account holder"})
    assert doctypes.missing(["Loan amount", "Account holder", "Borrower"], stored) == ["Borrower"]
    assert doctypes.matches("account holder", "Primary account holder")
    assert not doctypes.matches("", "anything")
    assert doctypes.ignored(
        {"low_split_confidence", "no_text", "ungrounded_value"},
        ("low_split_confidence", "no_text"),
    ) == {"low_split_confidence"}
    assert doctypes.suggestion_score(["loan packet"], "Loan packet", ["01-loan-packet-x.pdf"]) == 2
    assert doctypes.suggestion_score(["receipt"], "Payment receipt", ["01-loan-packet.pdf"]) == 0


# --- The move of the demo's rows, and the way back ----------------------------------------------

T0 = "2026-12-07 10:00:00+00"


def _demo_tenant(conn: psycopg.Connection, label: str) -> dict[str, Any]:
    tenant, user, batch = (uuid.uuid4() for _ in range(3))
    conn.execute(
        "INSERT INTO assay.tenants (id, name, kind, status) VALUES (%s, %s, 'business', 'active')",
        (tenant, label),
    )
    conn.execute(
        "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
        "VALUES (%s, %s, %s, %s, 'U', 'tenant-admin', 'active')",
        (user, tenant, str(uuid.uuid4()), f"{label.lower()}@example.test"),
    )
    conn.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) VALUES (%s, %s, 'closed', %s)",  # noqa: E501
        (batch, tenant, user),
    )
    docs = []
    for attempt in (1, 3, 1):
        doc = uuid.uuid4()
        docs.append(doc)
        conn.execute(
            "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
            "status, attempt) VALUES (%s, %s, %s, %s, 'made-up.pdf', 'ready', %s)",
            (doc, tenant, batch, user, attempt),
        )
    return {"tenant": tenant, "user": user, "docs": docs}


def _demo_type(
    conn: psycopg.Connection,
    world: dict[str, Any],
    code: str,
    minute: int,
    fields: list[tuple[str, str, bool, str | None, bool]],
    reasons: list[tuple[str, bool]] | None = None,
    status: str = "active",
) -> uuid.UUID:
    """A demo type as migration 0026 stores one. A field: name, kind, required, hint,
    retired. A reason: its code, retired."""
    type_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO assay.document_types (id, tenant_id, code, title, title_hints, status, "
        "created_by, created_at) VALUES (%s, %s, %s, %s, ARRAY[%s], %s, %s, "
        "%s::timestamptz + make_interval(mins => %s))",
        (type_id, world["tenant"], code, f"Title of {code}", f"hint of {code}", status,
         world["user"], T0, minute),
    )  # fmt: skip
    for position, (name, kind, required, hint, retired) in enumerate(fields):
        conn.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, required, "
            "hint, position, retired_at) VALUES (%s, %s, %s, %s, %s, %s, %s, "
            "CASE WHEN %s THEN now() END)",
            (world["tenant"], type_id, name, kind, required, hint, position, retired),
        )
    for reason, retired in reasons or []:
        conn.execute(
            "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason, retired_at) "
            "VALUES (%s, %s, %s, CASE WHEN %s THEN now() END)",
            (world["tenant"], type_id, reason, retired),
        )
    return type_id


def _all(conn: psycopg.Connection, statement: str, *params: object) -> list[tuple[Any, ...]]:
    return conn.execute(statement, params).fetchall()


def test_the_demos_rows_are_moved_exactly_and_the_way_back_restores_them() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0031")
        url = _conninfo(name)
        with psycopg.connect(url) as conn:
            one, two = _demo_tenant(conn, "One"), _demo_tenant(conn, "Two")
            loan = _demo_type(
                conn,
                one,
                "LOAN",
                0,
                [
                    ("Borrower", "text", True, "Who borrows", False),
                    ("Amount", "number", True, None, False),
                    ("Old", "text", True, None, True),
                ],
                [("low_split_confidence", False), ("ungrounded_value", True)],
            )
            note = _demo_type(
                conn,
                one,
                "NOTE",
                1,
                [
                    ("borrower", "text", False, None, False),
                    ("Amount", "amount", False, None, False),
                    ("Loan number", "code", True, None, False),
                ],
            )
            long_code = _demo_type(conn, one, "ABCDEFGHIJ", 2, [])
            # A form's code that is what LOAN's envelope type would have been given.
            taken = _demo_type(conn, one, "ELOAN", 3, [])
            gone = _demo_type(
                conn, one, "GONE", 4, [("Borrower", "text", True, None, False)], status="retired"
            )
            theirs = _demo_type(conn, two, "LOAN", 0, [("Borrower", "date", True, None, False)])
            for world, doc, type_id in (
                (one, one["docs"][0], loan),
                (one, one["docs"][1], gone),
                (one, one["docs"][2], None),
                (two, two["docs"][1], theirs),
            ):
                conn.execute(
                    "INSERT INTO assay.document_type_assignments (tenant_id, document_id, "
                    "type_id, assigned_by, assigned_at) VALUES (%s, %s, %s, %s, %s)",
                    (world["tenant"], doc, type_id, world["user"], T0),
                )
        before = state(name)
        with psycopg.connect(url) as conn:
            demo_types = _all(
                conn,
                "SELECT id, tenant_id, code, title, title_hints, status FROM assay.document_types ORDER BY 1",  # noqa: E501
            )

        _migrate(name, "0032")

        with psycopg.connect(url) as conn:
            # Each demo type is a form with its ID, code and status, at version 1, with its
            # title and hints in the version's row.
            assert (
                _all(
                    conn,
                    "SELECT t.id, t.tenant_id, t.code, v.title, v.title_hints, t.status "
                    "FROM assay.form_types t JOIN assay.form_type_versions v "
                    "ON v.form_type_id = t.id AND v.version = 1 WHERE t.version = 1 ORDER BY 1",
                )
                == demo_types
            )
            # One definition for one name and kind in the tenant; `number` is `integer`;
            # the same name with another kind has its kind after its name; a retired field
            # is not moved; nothing of one tenant is in the other.
            assert _all(
                conn,
                "SELECT t.name, d.name, d.kind, d.status FROM assay.field_definitions d "
                "JOIN assay.tenants t ON t.id = d.tenant_id ORDER BY 1, 2",
            ) == [
                ("One", "Amount", "integer", "active"),
                ("One", "Amount (amount)", "amount", "active"),
                ("One", "Borrower", "text", "active"),
                ("One", "Loan number", "code", "active"),
                ("Two", "Borrower", "date", "active"),
            ]
            uses = (
                "SELECT d.name, f.required, f.hint, f.position, f.version_from, f.version_to "
                "FROM assay.form_type_fields f JOIN assay.field_definitions d "
                "ON d.id = f.definition_id AND d.tenant_id = f.tenant_id "
                "WHERE f.form_type_id = %s ORDER BY f.position"
            )
            assert _all(conn, uses, loan) == [
                ("Borrower", True, "Who borrows", 0, 1, None),
                ("Amount", True, None, 1, 1, None),
            ]
            assert _all(conn, uses, note) == [
                ("Borrower", False, None, 0, 1, None),
                ("Amount (amount)", False, None, 1, 1, None),
                ("Loan number", True, None, 2, 1, None),
            ]
            assert _all(conn, uses, theirs) == [("Borrower", True, None, 0, 1, None)]
            # An envelope type of that one form, with the same title and status and a code
            # of its own: the one the rule in code gives, in the same order.
            types = _all(
                conn,
                "SELECT f.form_type_id, e.code, v.title, e.status, e.version, f.form_version, "
                "f.position, f.expected, e.id FROM assay.envelope_types e "
                "JOIN assay.envelope_type_versions v ON v.envelope_type_id = e.id AND v.version = 1 "  # noqa: E501
                "JOIN assay.envelope_type_forms f ON f.envelope_type_id = e.id",
            )
            by_form = {row[0]: row for row in types}
            assert len(types) == 6 and set(by_form) == {row[0] for row in demo_types}
            form_codes = {"LOAN", "NOTE", "ABCDEFGHIJ", "ELOAN", "GONE"}
            codes: set[str] = set(form_codes)
            for form_id, code in (
                (loan, "LOAN"),
                (note, "NOTE"),
                (long_code, "ABCDEFGHIJ"),
                (taken, "ELOAN"),
                (gone, "GONE"),
            ):
                expected = rules.envelope_code_for(code, codes)
                codes.add(expected)
                assert by_form[form_id][1:8] == (
                    expected,
                    f"Title of {code}",
                    "retired" if code == "GONE" else "active",
                    1,
                    1,
                    0,
                    True,
                ), code
            assert [by_form[f][1] for f in (loan, note, long_code, taken, gone)] == [
                "E1",
                "ENOTE",
                "E2",
                "EELOAN",
                "EGONE",
            ]
            assert by_form[theirs][1] == "ELOAN"
            assert _all(
                conn,
                "SELECT t.name, c.kind, count(*) FROM assay.type_codes c JOIN assay.tenants t "
                "ON t.id = c.tenant_id GROUP BY 1, 2 ORDER BY 1, 2",
            ) == [
                ("One", "envelope", 5),
                ("One", "form", 5),
                ("Two", "envelope", 1),
                ("Two", "form", 1),
            ]
            # A reason that was not retired is the envelope type's.
            assert _all(
                conn,
                "SELECT envelope_type_id, reason, version_from, version_to FROM assay.envelope_type_reasons",  # noqa: E501
            ) == [(by_form[loan][8], "low_split_confidence", 1, None)]
            # An assignment is the document's row, with who and when; a cleared one stays
            # cleared; a type a person gave is an example, at the document's attempt.
            assert _all(
                conn,
                "SELECT document_id, envelope_type_id, origin, assigned_by, "
                "assigned_at = %s::timestamptz FROM assay.document_envelopes ORDER BY 1",
                T0,
            ) == sorted(
                [
                    (one["docs"][0], by_form[loan][8], "assigned", one["user"], True),
                    (one["docs"][1], by_form[gone][8], "assigned", one["user"], True),
                    (one["docs"][2], None, "cleared", one["user"], True),
                    (two["docs"][1], by_form[theirs][8], "assigned", two["user"], True),
                ]
            )
            assert _all(
                conn,
                "SELECT document_id, envelope_type_id, attempt, origin FROM assay.envelope_type_examples ORDER BY 1",  # noqa: E501
            ) == sorted(
                [
                    (one["docs"][0], by_form[loan][8], 1, "assigned"),
                    (one["docs"][1], by_form[gone][8], 3, "assigned"),
                    (two["docs"][1], by_form[theirs][8], 3, "assigned"),
                ]
            )
            # No policy of the migration's own is left; every new table has forced
            # row-level security; the demo's tables and function are gone.
            assert (
                _all(conn, "SELECT policyname FROM pg_policies WHERE policyname LIKE 'migrator%%'")
                == []
            )
            assert _all(
                conn,
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'assay' AND c.relname = ANY(%s) AND c.relrowsecurity "
                "AND c.relforcerowsecurity",
                list(TABLES),
            ) == [(len(TABLES),)]
            assert _all(
                conn,
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'assay' AND c.relname = ANY(%s)",
                list(DEMO.TABLES),
            ) == [(0,)]

        # The way back: the demo's tables as 0026 made them, with the rows that were moved.
        _migrate(name, "0031", down=True)
        assert state(name) == before
        with psycopg.connect(url) as conn:
            assert (
                _all(
                    conn,
                    "SELECT id, tenant_id, code, title, title_hints, status FROM assay.document_types ORDER BY 1",  # noqa: E501
                )
                == demo_types
            )
            assert _all(
                conn,
                "SELECT name, kind, required, hint, position FROM assay.document_type_fields "
                "WHERE type_id = %s ORDER BY position",
                loan,
            ) == [("Borrower", "text", True, "Who borrows", 0), ("Amount", "number", True, None, 1)]
            assert _all(conn, "SELECT type_id, reason FROM assay.document_type_reasons") == [
                (loan, "low_split_confidence")
            ]
            assert _all(
                conn, "SELECT document_id, type_id FROM assay.document_type_assignments ORDER BY 1"
            ) == sorted(
                [
                    (one["docs"][0], loan),
                    (one["docs"][1], gone),
                    (one["docs"][2], None),
                    (two["docs"][1], theirs),
                ]
            )
            assert (
                _all(conn, "SELECT policyname FROM pg_policies WHERE policyname LIKE 'migrator%%'")
                == []
            )

        # And up again; then something the demo's tables cannot hold refuses the way back.
        _migrate(name, "0032")
        with psycopg.connect(url) as conn:
            conn.execute(
                "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, platform_field, "
                "position, version_from) VALUES (%s, %s, 'loan_amount', 9, 1)",
                (one["tenant"], loan),
            )
        with pytest.raises(RuntimeError, match="0032 cannot be undone"):
            _migrate(name, "0031", down=True)
        with psycopg.connect(url) as conn:
            assert _all(conn, "SELECT version_num FROM assay.alembic_version") == [("0032",)]
            assert (
                _all(conn, "SELECT policyname FROM pg_policies WHERE policyname LIKE 'migrator%%'")
                == []
            )
    finally:
        _drop_database(name)


def test_a_demo_type_with_a_code_that_is_now_reserved_stops_the_migration() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0031")
        with psycopg.connect(_conninfo(name)) as conn:
            _demo_type(conn, _demo_tenant(conn, "One"), "PAYSTUB", 0, [])
        with pytest.raises(Exception, match="reserved from now on"):
            _migrate(name, "0032")
        with psycopg.connect(_conninfo(name)) as conn:
            assert _all(conn, "SELECT version_num FROM assay.alembic_version") == [("0031",)]
            assert _all(conn, "SELECT count(*) FROM assay.document_types") == [(1,)]
    finally:
        _drop_database(name)


def test_migration_0032_goes_down_and_up_cleanly_and_never_switches_row_security_off() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0031")
        before = state(name)
        _migrate(name, "0032")
        after = state(name)
        gained = {row[0] for row in set(after["shape"]) - set(before["shape"])}
        lost = {row[0] for row in set(before["shape"]) - set(after["shape"])}
        assert gained == {*TABLES, "batches"} and lost == set(DEMO.TABLES)
        assert {
            row[:2] for row in set(after["shape"]) - set(before["shape"]) if row[0] == "batches"
        } == {("batches", "envelope_type_id")}
        _migrate(name, "0031", down=True)
        assert state(name) == before
        _migrate(name, "0032")
        assert state(name) == after
    finally:
        _drop_database(name)
    source = importlib.util.find_spec(MIGRATION.__name__)
    assert source is not None and source.origin is not None
    text = Path(source.origin).read_text(encoding="utf-8").upper()
    assert "DISABLE ROW LEVEL SECURITY" not in text and "NO FORCE ROW" not in text
    assert "BYPASSRLS" not in text


# The demo's tests (test_db_document_types.py, removed with its tables) and what holds the
# same thing here:
#
# - the ceiling is one list in code, in the model and in the migration:
#   test_the_lists_are_one_in_code_in_the_model_and_in_the_migration
# - a tenant makes and changes its types and deletes nothing:
#   test_a_tenant_makes_and_changes_its_types_and_deletes_nothing
# - the tenant role updates only these columns and never a code:
#   test_the_tenant_role_updates_only_these_columns_and_never_a_code
# - a reason that is never ignored cannot be stored (10 cases):
#   test_a_reason_that_is_never_ignored_cannot_be_stored (10 cases, as the tenant's role and as a
#   superuser)
# - each ignorable reason can be stored (7 cases): test_each_ignorable_reason_can_be_stored (7
#   cases)
# - another tenant's types are invisible and cannot be assigned:
#   test_another_tenants_rows_are_invisible_and_cannot_be_named
# - the worker reads its bound document's type and nothing else:
#   test_the_worker_reads_its_bound_documents_envelope_type_and_nothing_else
# - matching by name is code only: test_matching_by_name_is_code_only (unchanged)
