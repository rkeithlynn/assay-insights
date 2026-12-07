"""Migration 0025 (owner, 2026-12-06): one more label-check code, `role_term_differs`, for a
party bound by a defined term to another role than its label names. Tried as the worker
against a real PostgreSQL. Nothing but the check's list of codes changes.
"""

from __future__ import annotations

import uuid

import pytest
from psycopg import errors

from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.test_db_migration_0023 import part_of
from tests.unit.test_db_migration_0024 import FIELD
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import worker
from tests.unit.test_db_worker_stage3 import World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db


def test_the_worker_writes_the_new_code_on_a_grounded_row_only(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        conn.execute(
            FIELD, (part, s.tenant_a, world.a1, 1, "p25_role", True, "quote", "role_term_differs")
        )
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                FIELD, (part, s.tenant_a, world.a1, 1, "p25_bad", False, None, "role_term_differs")
            )


def test_migration_0025_widens_one_check_and_nothing_else_and_goes_down_and_up() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0024")
        before = state(name)
        _migrate(name, "0025")
        after = state(name)
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) == set(was)
        changed = {key for key in was if was[key] != now[key]}
        assert changed == {"ck_extracted_fields_label_check"}
        assert "'role_term_differs'" in now["ck_extracted_fields_label_check"]
        assert "'role_term_differs'" not in was["ck_extracted_fields_label_check"]
        for key in before:
            if key != "constraints":
                assert after[key] == before[key], key
        _migrate(name, "0024", down=True)
        assert state(name) == before
        _migrate(name, "0025")
        assert state(name) == after
    finally:
        _drop_database(name)
