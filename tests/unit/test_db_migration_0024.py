"""Migration 0024 (owner, 2026-12-06): a value grounded by its place, and the check of the
label a value is stored under. Tried as each role against a real PostgreSQL.

1. `extracted_fields.grounded_by` may also be `position`, and nothing else new.
2. `extracted_fields.label_check`: one of five fixed codes, on a grounded row only.

The worker writes both in the rows of its own attempt; a tenant's role reads them for its
own tenant; no master role and no view in schema `platform` has the new column.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, PLATFORM_READER, PLATFORM_VIEW_OWNER
from tests.unit.pgtest import TestDb, as_role, requires_db
from tests.unit.test_db_migration_0023 import part_of
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_worker import worker
from tests.unit.test_db_worker_stage3 import ROW_SECURITY, World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

MARKER = "ZZ-MARKER-24lc"
FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by, label_check) VALUES (%s, %s, %s, %s, %s, '\"A value\"'::jsonb, 1, 0.95, '2', "
    "'profile', %s, NULL, false, %s, %s)"
)
CODES = (
    "label_matches",
    "another_label",
    "no_label_near",
    "in_running_text",
    "positions_not_known",
    "own_label_not_printed",
)


def test_the_worker_writes_position_and_each_code_for_its_own_attempt(
    db: TestDb, world: World
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "p24_pos", True, "position", None))
        for code in CODES:
            conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, f"p24_{code}", True, "quote", code))
        # Its policies still bind every row to its own tenant, document and attempt.
        for tenant, document, attempt in ((s.tenant_b, world.b1, 1), (s.tenant_a, world.a1, 2)):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(
                    FIELD,
                    (part, tenant, document, attempt, "p24_x", True, "quote", "label_matches"),
                )
    with psycopg.connect(db.url) as conn:
        stored: dict[Any, Any] = dict(
            conn.execute(
                "SELECT field, coalesce(label_check, grounded_by) FROM assay.extracted_fields "
                "WHERE part_id = %s",
                (part,),
            ).fetchall()
        )
    assert stored == {"p24_pos": "position", **{f"p24_{code}": code for code in CODES}}


@pytest.mark.parametrize(
    ("grounded", "by", "check"),
    [
        (True, "looser", None),  # no other way of grounding is admitted
        (True, MARKER, None),
        (False, "position", None),  # grounded_by only on a grounded row
        (True, "quote", MARKER),  # a code from the list only
        (True, "quote", "Another_Label"),
        (False, None, "label_matches"),  # a label is checked only for a grounded value
    ],
)
def test_anything_else_is_refused_without_its_words(
    db: TestDb, world: World, grounded: bool, by: str | None, check: str | None
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        part = part_of(conn, s.tenant_a, world.a1)
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "p24_bad", grounded, by, check))
    assert MARKER not in str(refused.value)


def test_the_worker_cannot_read_the_column_and_a_tenant_reads_its_own(
    db: TestDb, world: World
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT label_check FROM assay.extracted_fields LIMIT 1")
    with as_role(db, APP_TENANT, tenant=s.tenant_a) as conn:
        conn.execute("SELECT label_check FROM assay.extracted_fields").fetchall()


def test_no_master_role_reads_the_column(db: TestDb) -> None:
    with as_role(db, PLATFORM_READER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT label_check FROM assay.extracted_fields LIMIT 1")
    # The view owner cannot sign in; it holds no grant on the column either.
    with psycopg.connect(db.url) as conn:
        held = conn.execute(
            "SELECT has_column_privilege(%s, 'assay.extracted_fields', 'label_check', 'SELECT')",
            (PLATFORM_VIEW_OWNER,),
        ).fetchone()
    assert held == (False,)


def test_the_migration_adds_one_column_one_check_one_grant_and_widens_one_check(
    db: TestDb,
) -> None:
    with psycopg.connect(db.url) as conn:
        checks: dict[Any, Any] = dict(
            conn.execute(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'assay.extracted_fields'::regclass AND contype = 'c' "
                "AND conname IN ('ck_extracted_fields_grounded_by', "
                "'ck_extracted_fields_label_check')"
            ).fetchall()
        )
        grants = {
            row[0]
            for row in conn.execute(
                "SELECT grantee FROM information_schema.column_privileges WHERE table_schema = "
                "'assay' AND table_name = 'extracted_fields' AND column_name = 'label_check' "
                "AND privilege_type = 'INSERT'"
            ).fetchall()
        }
    assert "'position'" in checks["ck_extracted_fields_grounded_by"]
    assert all(f"'{code}'" in checks["ck_extracted_fields_label_check"] for code in CODES)
    assert "app_worker" in grants
