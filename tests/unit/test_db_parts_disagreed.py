"""Migration 0018 (owner, 2026-12-01): a field the windows of a long form disagreed on.

`extracted_fields.parts_disagreed` is true for a field whose value the windows of a long form
gave differently, and false otherwise. Tried as each role against a real PostgreSQL.

- The worker, bound to one attempt of one document, writes the column in its own rows and
  cannot read it. A row that does not name it holds false.
- The migration gains exactly one column and one column grant, and goes down and up cleanly.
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
    requires_db,
)
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import worker
from tests.unit.test_db_worker_stage3 import FIELD as UNNAMED
from tests.unit.test_db_worker_stage3 import PART, PERMISSION, ROW_SECURITY, World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "parts_disagreed) VALUES (%s, %s, %s, %s, %s, '\"A value\"'::jsonb, 1, 0.95, '1', "
    "'profile', true, NULL, false, %s)"
)


def test_the_worker_marks_its_own_rows_and_a_row_that_does_not_say_holds_false(
    db: TestDb, world: World
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "pd_differed", True))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "pd_agreed", False))
        # The statement of before the column existed (a worker of the commit before).
        conn.execute(UNNAMED, (part, s.tenant_a, world.a1, 1))
        for tenant, document, attempt in (
            (s.tenant_a, world.a2, 1),
            (s.tenant_b, world.b1, 1),
            (s.tenant_a, world.a1, 2),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(FIELD, (part, tenant, document, attempt, "pd_other", True))
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT field, parts_disagreed FROM assay.extracted_fields "
            "WHERE part_id = %s ORDER BY field",
            (part,),
        ).fetchall()
    assert rows == [("borrower_name", False), ("pd_agreed", False), ("pd_differed", True)]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT parts_disagreed FROM assay.extracted_fields",
        "UPDATE assay.extracted_fields SET parts_disagreed = false",
    ],
)
def test_the_worker_cannot_read_or_change_the_column(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_migration_0018_gains_one_column_and_one_grant_and_goes_down_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0017")
        before = state(name)
        _migrate(name, "0018")
        after = state(name)

        # One column: never empty, false unless a row says otherwise.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("extracted_fields", "parts_disagreed", "NO", "false")
        }
        assert set(before["shape"]) <= set(after["shape"])
        # One column grant to the worker: INSERT, and nothing it can read.
        columns = set(after["columns"]) - set(before["columns"])
        assert {row for row in columns if row[0] == APP_WORKER} == {
            (APP_WORKER, "extracted_fields", "parts_disagreed", "INSERT")
        }
        assert {row[0] for row in columns} <= {APP_WORKER, APP_TENANT, "migrator", "postgres"}
        assert {row[1:3] for row in columns} == {("extracted_fields", "parts_disagreed")}
        # Nothing else changes, a constraint included.
        for key in before:
            if key not in ("shape", "columns"):
                assert after[key] == before[key], key

        _migrate(name, "0017", down=True)
        assert state(name) == before
        _migrate(name, "0018")
        assert state(name) == after
    finally:
        _drop_database(name)
