"""Migration 0017 (owner, 2026-12-01): how a grounded field's value was found on its page.

`extracted_fields.grounded_by` is `quote` (the two grounding rules held), `page` (the looser
check found the value on the page itself), or nothing. Tried as each role against a real
PostgreSQL, never only as a superuser.

- The worker, bound to one attempt of one document, writes the column in its own rows and
  cannot read it.
- The column holds one of the two words, and only for a grounded field.
- The migration gains exactly one column, one check and one column grant, and goes down and
  up cleanly.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, APP_WORKER
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import worker
from tests.unit.test_db_worker_stage3 import PART, PERMISSION, ROW_SECURITY, World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by) VALUES (%s, %s, %s, %s, %s, '\"A value\"'::jsonb, 1, 0.95, '1', 'profile', "
    "%s, NULL, false, %s)"
)


def stored(db: TestDb, document: uuid.UUID) -> dict[str, tuple[object, object]]:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT field, grounded, grounded_by FROM assay.extracted_fields "
            "WHERE document_id = %s AND field LIKE 'by_%%'",
            (document,),
        ).fetchall()
    return {field: (grounded, by) for field, grounded, by in rows}


def test_the_worker_says_how_each_of_its_fields_was_grounded(db: TestDb, world: World) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "by_quote", True, "quote"))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "by_page", True, "page"))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "by_nothing", False, None))
        # Not said at all: a grounded field of a worker from before the column existed.
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "by_unsaid", True, None))
        # Its policy still binds every row to its own tenant, document and attempt.
        for tenant, document, attempt in (
            (s.tenant_a, world.a2, 1),
            (s.tenant_b, world.b1, 1),
            (s.tenant_a, world.a1, 2),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(FIELD, (part, tenant, document, attempt, "by_other", True, "page"))
    assert stored(db, world.a1) == {
        "by_quote": (True, "quote"),
        "by_page": (True, "page"),
        "by_nothing": (False, None),
        "by_unsaid": (True, None),
    }


@pytest.mark.parametrize(
    ("grounded", "by"),
    [
        # Not one of the two words.
        (True, "value"),
        (True, "looser"),
        (True, ""),
        (True, "QUOTE"),
        # A field that is not grounded was found by nothing.
        (False, "quote"),
        (False, "page"),
        (None, "page"),
    ],
)
def test_the_column_holds_one_of_two_words_and_only_for_a_grounded_field(
    db: TestDb, world: World, grounded: bool | None, by: str
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "refused", grounded, by))
    # The table has forced row-level security: the error names the constraint and no value.
    assert "ck_extracted_fields_grounded_by" in str(refused.value)
    assert "A value" not in str(refused.value)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT grounded_by FROM assay.extracted_fields",
        "UPDATE assay.extracted_fields SET grounded_by = 'quote'",
    ],
)
def test_the_worker_cannot_read_or_change_the_column(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_a_tenants_role_reads_the_column_for_its_own_tenant_only(db: TestDb, world: World) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "seen", True, "page"))
    query = "SELECT grounded_by FROM assay.extracted_fields WHERE field = 'seen'"
    with as_role(db, APP_TENANT, tenant=s.tenant_a) as conn:
        assert ("page",) in conn.execute(query).fetchall()
    with as_role(db, APP_TENANT, tenant=s.tenant_b) as conn:
        assert conn.execute(query).fetchall() == []


def test_migration_0017_gains_one_column_one_check_and_one_grant_and_goes_down_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0016")
        before = state(name)
        _migrate(name, "0017")
        after = state(name)

        # One column, which may be empty and has no default.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("extracted_fields", "grounded_by", "YES", None)
        }
        assert set(before["shape"]) <= set(after["shape"])
        # One check, word for word.
        gained = set(after["constraints"]) - set(before["constraints"])
        assert [row[0] for row in gained] == ["ck_extracted_fields_grounded_by"]
        definition = str(next(iter(gained))[1])
        assert "grounded IS TRUE" in definition
        assert "'quote'" in definition and "'page'" in definition
        assert set(before["constraints"]) <= set(after["constraints"])
        # One column grant to the worker: INSERT, and nothing it can read.
        columns = set(after["columns"]) - set(before["columns"])
        assert {row for row in columns if row[0] == APP_WORKER} == {
            (APP_WORKER, "extracted_fields", "grounded_by", "INSERT")
        }
        # The roles that already hold the whole table hold the new column with it; no other
        # role gains anything.
        assert {row[0] for row in columns} <= {APP_WORKER, APP_TENANT, "migrator", "postgres"}
        assert {row[1:3] for row in columns} == {("extracted_fields", "grounded_by")}
        # Nothing else changes: no table grant, function, routine grant, policy, trigger,
        # forced row-level security, role membership or view.
        for key in before:
            if key not in ("shape", "constraints", "columns"):
                assert after[key] == before[key], key

        _migrate(name, "0016", down=True)
        assert state(name) == before
        _migrate(name, "0017")
        assert state(name) == after
    finally:
        _drop_database(name)
