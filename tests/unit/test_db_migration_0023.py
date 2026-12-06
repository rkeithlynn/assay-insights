"""Migration 0023 (owner, 2026-12-04): why a field was flagged and how each page was split.
Tried as each role against a real PostgreSQL, never only as a superuser.

1. `extracted_fields.not_grounded_evidence`: one JSON object of numbers and fixed codes, for
   a field that is not grounded. Empty for a grounded field: a check refuses it there.
2. `document_parts.split_evidence`: one JSON list with an entry a page of the part.

The worker writes both in the rows of its own attempt and can read neither. A tenant's role
reads them for its own tenant. **No master role, no lookup role and no view in schema
`platform` has either.** The migration gains the two columns, their two checks and the
worker's two column grants, and nothing else.

What may be inside either value is not the database's to say: `assay_schemas.evidence` holds
that, and `test_evidence_schemas.py` and `test_worker_evidence.py` test it.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    AUDIT_WRITER,
    PIPELINE_LOOKUP,
    PLATFORM_READER,
    PLATFORM_VIEW_OWNER,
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
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import worker
from tests.unit.test_db_worker_stage3 import FIELD as FIELD_BEFORE
from tests.unit.test_db_worker_stage3 import PART as PART_BEFORE
from tests.unit.test_db_worker_stage3 import PERMISSION, ROW_SECURITY, World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

# Planted in every value of a failing insert: no error may carry it.
MARKER = "ZZ-MARKER-23ev"

# A part and a field as the worker writes them since this revision.
PART = (
    "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
    "end_page, form_type, method, confidence, split_evidence) "
    "VALUES (%s, %s, %s, %s, 1, 2, 'general_form', 'model', 0.9, CAST(%s AS jsonb))"
)
FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by, not_grounded_why, not_grounded_evidence) VALUES (%s, %s, %s, %s, %s, "
    "'\"A value\"'::jsonb, 1, 0.95, '1', 'profile', %s, NULL, false, %s, %s, CAST(%s AS jsonb))"
)
SPLIT = [
    {"version": 1, "page": 1, "placed_by": "model", "kept": "general_form", "joined": "first_page"},
    {"version": 1, "page": 2, "placed_by": "model", "kept": "general_form", "joined": "same_type"},
]
WHY = {"version": 1, "why": "quote_not_on_page", "page_source": "native", "value_on_page": 0}


def part_of(
    conn: psycopg.Connection, tenant: uuid.UUID, document: uuid.UUID, evidence: object = SPLIT
) -> uuid.UUID:
    part = uuid.uuid4()
    conn.execute(PART, (part, tenant, document, 1, json.dumps(evidence)))
    return part


def flagged(
    part: uuid.UUID, tenant: uuid.UUID, document: uuid.UUID, name: str, evidence: object = WHY
) -> tuple[object, ...]:
    """A field that is not grounded, with its evidence."""
    return (part, tenant, document, 1, name, False, None, "quote_not_on_page", json.dumps(evidence))


# --- The worker writes both, for its own attempt ------------------------------------------------


def test_the_worker_writes_both_records_for_its_own_attempt(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        conn.execute(FIELD, flagged(part, s.tenant_a, world.a1, "p23_flagged"))
        # A grounded field has none.
        conn.execute(
            FIELD, (part, s.tenant_a, world.a1, 1, "p23_grounded", True, "quote", None, None)
        )
        # A field that is not grounded may have none: a row of a worker that could not say.
        conn.execute(
            FIELD,
            (part, s.tenant_a, world.a1, 1, "p23_unsaid", False, None, "quote_not_on_page", None),
        )
        # A worker from before this revision names neither column: both stay empty.
        before = uuid.uuid4()
        conn.execute(PART_BEFORE, (before, s.tenant_a, world.a1, 1))
        conn.execute(FIELD_BEFORE, (before, s.tenant_a, world.a1, 1))
        # Its policies still bind every row to its own tenant, document and attempt.
        for tenant, document, attempt in (
            (s.tenant_a, world.a2, 1),
            (s.tenant_b, world.b1, 1),
            (s.tenant_a, world.a1, 2),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(PART, (uuid.uuid4(), tenant, document, attempt, json.dumps(SPLIT)))
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(
                    FIELD,
                    (part, tenant, document, attempt, "p23_other", False, None, None, "{}"),
                )
    with psycopg.connect(db.url) as conn:
        fields: dict[str, object] = dict(
            conn.execute(
                "SELECT field, not_grounded_evidence FROM assay.extracted_fields "
                "WHERE part_id = ANY(%s)",
                ([part, before],),
            ).fetchall()
        )
        parts: dict[uuid.UUID, object] = dict(
            conn.execute(
                "SELECT id, split_evidence FROM assay.document_parts WHERE id = ANY(%s)",
                ([part, before],),
            ).fetchall()
        )
    assert fields == {
        "p23_flagged": WHY,
        "p23_grounded": None,
        "p23_unsaid": None,
        "borrower_name": None,
    }
    assert parts == {part: SPLIT, before: None}


# --- The two checks -----------------------------------------------------------------------------


def test_a_grounded_field_can_have_no_evidence(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(
                FIELD,
                (
                    part,
                    s.tenant_a,
                    world.a1,
                    1,
                    "refused",
                    True,
                    "quote",
                    None,
                    json.dumps(WHY | {"planted": MARKER}),
                ),
            )
    # The table has forced row-level security: the error names the constraint and no value.
    assert "ck_extracted_fields_not_grounded_evidence" in str(refused.value)
    assert MARKER not in str(refused.value) and "A value" not in str(refused.value)


@pytest.mark.parametrize("evidence", [[WHY], MARKER, 7, True])
def test_a_fields_evidence_is_one_json_object(db: TestDb, world: World, evidence: object) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(FIELD, flagged(part, s.tenant_a, world.a1, "refused", evidence))
    assert "ck_extracted_fields_not_grounded_evidence" in str(refused.value)
    assert MARKER not in str(refused.value)


@pytest.mark.parametrize("evidence", [SPLIT[0], MARKER, 7, False])
def test_a_parts_evidence_is_one_json_list(db: TestDb, world: World, evidence: object) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.CheckViolation) as refused:
            part_of(conn, s.tenant_a, world.a1, evidence)
    assert "ck_document_parts_split_evidence" in str(refused.value)
    assert MARKER not in str(refused.value)


def test_a_value_that_is_not_json_is_refused_without_its_words(db: TestDb, world: World) -> None:
    """The worker sends JSON it made itself (`json.dumps` of a validated record), so this
    cannot happen in the step. If it did, the value is in the error's DETAIL, which the
    cluster's log setting (`terse`) drops; never in the message."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.DataError) as refused:
            conn.execute(PART, (uuid.uuid4(), s.tenant_a, world.a1, 1, f"{MARKER} is not json"))
    assert MARKER not in str(refused.value.diag.message_primary)


# --- Who reads them ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT not_grounded_evidence FROM assay.extracted_fields",
        "SELECT split_evidence FROM assay.document_parts",
        "UPDATE assay.extracted_fields SET not_grounded_evidence = NULL",
        "UPDATE assay.document_parts SET split_evidence = NULL",
    ],
)
def test_the_worker_cannot_read_or_change_either_column(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_a_tenants_role_reads_both_columns_for_its_own_tenant_only(
    db: TestDb, world: World
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        conn.execute(FIELD, flagged(part, s.tenant_a, world.a1, "p23_seen"))
    fields = "SELECT not_grounded_evidence FROM assay.extracted_fields WHERE field = 'p23_seen'"
    parts = "SELECT split_evidence FROM assay.document_parts WHERE id = %s"
    with as_role(db, APP_TENANT, tenant=s.tenant_a) as conn:
        assert (WHY,) in conn.execute(fields).fetchall()
        assert conn.execute(parts, (part,)).fetchall() == [(SPLIT,)]
    with as_role(db, APP_TENANT, tenant=s.tenant_b) as conn:
        assert conn.execute(fields).fetchall() == []
        assert conn.execute(parts, (part,)).fetchall() == []


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER])
@pytest.mark.parametrize(
    ("table", "column"),
    [("extracted_fields", "not_grounded_evidence"), ("document_parts", "split_evidence")],
)
def test_no_master_role_and_no_other_service_role_reads_either_column(
    db: TestDb, role: str, table: str, column: str
) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT {column} FROM assay.{table}")


def test_no_view_and_no_function_has_either_column(db: TestDb) -> None:
    """No view in schema `platform`, and none anywhere else, shows either column or names it;
    no function of the lookup schemas reads it; and neither NOLOGIN owner is granted it."""
    with psycopg.connect(db.url) as conn:
        shown = conn.execute(
            "SELECT table_schema, table_name FROM information_schema.columns "
            "WHERE column_name IN ('not_grounded_evidence', 'split_evidence') "
            "AND NOT (table_schema = 'assay' AND table_name IN "
            "('extracted_fields', 'document_parts'))"
        ).fetchall()
        views = conn.execute(
            "SELECT schemaname, viewname FROM pg_views "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') "
            "AND (definition LIKE '%%not_grounded_evidence%%' "
            "OR definition LIKE '%%split_evidence%%')"
        ).fetchall()
        functions = conn.execute(
            "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace WHERE n.nspname IN ('pipeline', 'assay', 'auth_events', "
            "'platform') AND (p.prosrc LIKE '%%not_grounded_evidence%%' "
            "OR p.prosrc LIKE '%%split_evidence%%')"
        ).fetchall()
        granted = conn.execute(
            "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges "
            "WHERE column_name IN ('not_grounded_evidence', 'split_evidence') "
            "AND grantee = ANY(%s)",
            ([PLATFORM_VIEW_OWNER, PIPELINE_LOOKUP, PLATFORM_READER, PLATFORM_WRITER, TSS],),
        ).fetchall()
    assert (shown, views, functions, granted) == ([], [], [], [])


# --- The migration -------------------------------------------------------------------------------


def test_migration_0023_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0022")
        before = state(name)
        _migrate(name, "0023")
        after = state(name)

        # Two columns, one in each table: each may be empty and has no default.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("extracted_fields", "not_grounded_evidence", "YES", None),
            ("document_parts", "split_evidence", "YES", None),
        }
        assert set(before["shape"]) <= set(after["shape"])
        # Constraints: one for each column, and no other constraint's words change.
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) - set(was) == {
            "ck_extracted_fields_not_grounded_evidence",
            "ck_document_parts_split_evidence",
        }
        assert {key: now[key] for key in was} == was
        field_check = now["ck_extracted_fields_not_grounded_evidence"]
        assert "grounded IS FALSE" in field_check and "'object'" in field_check
        assert "'array'" in now["ck_document_parts_split_evidence"]
        # Column grants: the worker's INSERT on the two columns, and a tenant role's own
        # table-level rights showing for them. Nothing for a master role, the view's owner,
        # the lookup role or any other.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row for row in gained if row[0] == APP_WORKER} == {
            (APP_WORKER, "extracted_fields", "not_grounded_evidence", "INSERT"),
            (APP_WORKER, "document_parts", "split_evidence", "INSERT"),
        }
        assert {row[1:] for row in gained if row[0] == APP_TENANT} == {
            (table, column, privilege)
            for table, column in (
                ("extracted_fields", "not_grounded_evidence"),
                ("document_parts", "split_evidence"),
            )
            for privilege in ("SELECT", "INSERT", "UPDATE")
        }
        others = {
            row for row in gained if row[0] not in (APP_WORKER, APP_TENANT, "migrator", "postgres")
        }
        assert others == set()
        assert set(before["columns"]) <= set(after["columns"])
        # Nothing else changes: no table grant, function, routine grant, policy, trigger,
        # view, forced row-level security or role membership.
        for key in before:
            if key not in ("shape", "columns", "constraints"):
                assert after[key] == before[key], key

        _migrate(name, "0022", down=True)
        assert state(name) == before
        _migrate(name, "0023")
        assert state(name) == after
        # A worker's statement of before the revision is refused nothing by it.
        with psycopg.connect(_conninfo(name)) as conn:
            row = conn.execute(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'assay' "
                "AND column_name IN ('not_grounded_evidence', 'split_evidence') "
                "AND is_nullable = 'YES' AND column_default IS NULL"
            ).fetchone()
        assert row == (2,)
    finally:
        _drop_database(name)
