"""Migration 0030 (owner, 2026-12-19): how long a question took.

Four whole numbers of milliseconds: three on `chat_audit` and one on `ai_usage`. Tried as
each role against a real PostgreSQL.

- The tenant role writes and reads them for its own tenant's rows, by the table-level grants
  it has always held on both tables. A negative number is refused.
- **The worker cannot write a duration**: its INSERT on `ai_usage` is by column, and the
  migration grants none.
- No master role, no lookup role and no view has any of the four.
- The migration gains exactly four columns and two checks, no grant, no policy and no
  function, and goes down and up cleanly.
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
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

NEW = {
    ("ai_usage", "duration_ms", "YES", None),
    ("chat_audit", "db_wait_ms", "YES", None),
    ("chat_audit", "search_ms", "YES", None),
    ("chat_audit", "total_ms", "YES", None),
}
CHECKS = {"ck_ai_usage_duration", "ck_chat_audit_timings"}


def _question(conn: psycopg.Connection, db: TestDb) -> tuple[uuid.UUID, uuid.UUID]:
    s = db.seed
    conversation, question = uuid.uuid4(), uuid.uuid4()
    conn.execute(
        "INSERT INTO assay.chat_conversations (id, tenant_id, user_id) VALUES (%s, %s, %s)",
        (conversation, s.tenant_a, s.user_a),
    )
    conn.execute(
        "INSERT INTO assay.chat_audit (id, tenant_id, conversation_id, user_id, db_wait_ms, "
        "search_ms) VALUES (%s, %s, %s, %s, 12, 345)",
        (question, s.tenant_a, conversation, s.user_a),
    )
    return conversation, question


def test_the_tenant_role_records_a_questions_timings_for_its_own_tenant(db: TestDb) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        _, question = _question(conn, db)
        conn.execute(
            "UPDATE assay.chat_audit SET total_ms = 4000 WHERE tenant_id = %s AND id = %s",
            (s.tenant_a, question),
        )
        assert conn.execute(
            "SELECT db_wait_ms, search_ms, total_ms FROM assay.chat_audit WHERE id = %s",
            (question,),
        ).fetchone() == (12, 345, 4000)
        # Another tenant's session sees no such question, and changes none.
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_b),))
        assert (
            conn.execute(
                "UPDATE assay.chat_audit SET total_ms = 1 WHERE id = %s", (question,)
            ).rowcount
            == 0
        )


@pytest.mark.parametrize("column", ["db_wait_ms", "search_ms", "total_ms"])
def test_a_negative_timing_is_refused(db: TestDb, column: str) -> None:
    with as_role(db, APP_TENANT, db.seed.tenant_a) as conn:
        _, question = _question(conn, db)
        with pytest.raises(errors.CheckViolation, match="ck_chat_audit_timings"):
            conn.execute(
                f"UPDATE assay.chat_audit SET {column} = -1 WHERE id = %s",
                (question,),
            )


def test_a_usage_rows_duration_is_empty_or_zero_and_up(db: TestDb) -> None:
    s = db.seed
    insert = (
        "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
        "input_tokens, output_tokens, cost, units, unit, unit_price, duration_ms) VALUES "
        "(%s, 'ingest', 'textract', 'DetectDocumentText', '1.0', 0, 0, 0.0015, 1, 'page', "
        "0.0015, %s) RETURNING duration_ms"
    )
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        assert conn.execute(insert, (s.tenant_a, 1500)).fetchone() == (1500,)
        assert conn.execute(insert, (s.tenant_a, None)).fetchone() == (None,)
        assert conn.execute(insert, (s.tenant_a, 0)).fetchone() == (0,)
        with pytest.raises(errors.CheckViolation, match="ck_ai_usage_duration"):
            conn.execute(insert, (s.tenant_a, -1))


def test_the_worker_may_write_a_duration_since_0031_and_read_none(db: TestDb) -> None:
    """Its INSERT on `ai_usage` is by column. 0030 granted none; **0031 grants
    `duration_ms`, for INSERT alone** (owner, 2026-12-20 and 2026-12-22). It still cannot
    read one."""
    with psycopg.connect(db.url) as conn:
        granted = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.column_privileges "
                "WHERE table_schema = 'assay' AND table_name = 'ai_usage' AND grantee = %s",
                (APP_WORKER,),
            )
        }
    assert granted and "duration_ms" in granted
    with psycopg.connect(db.url) as conn:
        how = {
            row[0]
            for row in conn.execute(
                "SELECT privilege_type FROM information_schema.column_privileges "
                "WHERE table_schema = 'assay' AND table_name = 'ai_usage' AND grantee = %s "
                "AND column_name = 'duration_ms'",
                (APP_WORKER,),
            )
        }
    assert how == {"INSERT"}
    # The column itself no longer refuses the insert: an unbound session's row is refused by
    # row security, which is what binds a usage row to its attempt.
    with as_role(db, APP_WORKER) as conn, pytest.raises(errors.InsufficientPrivilege) as refused:
        conn.execute(
            "INSERT INTO assay.ai_usage (tenant_id, job, input_tokens, output_tokens, cost, "
            "duration_ms) VALUES (%s, 'ingest', 0, 0, 0, 5)",
            (db.seed.tenant_a,),
        )
    assert "row-level security" in str(refused.value)
    with as_role(db, APP_WORKER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT duration_ms FROM assay.ai_usage")


def test_no_master_role_lookup_role_or_view_has_a_timing(db: TestDb) -> None:
    names = ("db_wait_ms", "search_ms", "total_ms", "duration_ms")
    with psycopg.connect(db.url) as conn:
        in_views = conn.execute(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns "
            "WHERE column_name = ANY(%s) AND table_schema <> 'assay'",
            (list(names),),
        ).fetchall()
        by_column = conn.execute(
            "SELECT grantee, table_name, column_name FROM information_schema.column_privileges "
            "WHERE table_schema = 'assay' AND column_name = ANY(%s) "
            "AND grantee NOT IN (%s, 'migrator', 'postgres')",
            (list(names), APP_TENANT),
        ).fetchall()
    assert in_views == []
    # Whoever else can name a timing holds the whole table, as before the migration.
    with psycopg.connect(db.url) as conn:
        whole = {
            row[0]
            for row in conn.execute(
                "SELECT grantee FROM information_schema.table_privileges WHERE table_schema = "
                "'assay' AND table_name IN ('chat_audit', 'ai_usage')"
            )
        }
    # But for the worker's INSERT of `duration_ms` (migration 0031), and nothing else.
    by_column_only = {row for row in by_column if row[0] not in whole}
    assert by_column_only == {(APP_WORKER, "ai_usage", "duration_ms")}
    with psycopg.connect(db.url) as conn:
        assert conn.execute(
            "SELECT privilege_type FROM information_schema.column_privileges "
            "WHERE table_schema = 'assay' AND table_name = 'ai_usage' "
            "AND column_name = 'duration_ms' AND grantee = %s",
            (APP_WORKER,),
        ).fetchall() == [("INSERT",)]
    # Tried as each role. Two of them cannot sign in: the superuser takes their place.
    for role in ("platform_reader", "platform_view_owner", "pipeline_lookup", "audit_writer"):
        for table, column in (("chat_audit", "total_ms"), ("ai_usage", "duration_ms")):
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT {column} FROM assay.{table}")


def test_migration_0030_gains_four_columns_and_two_checks_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0029")
        before = state(name)
        _migrate(name, "0030")
        after = state(name)

        assert set(after["shape"]) - set(before["shape"]) == NEW
        assert set(before["shape"]) <= set(after["shape"])
        assert {row[0] for row in set(after["constraints"]) - set(before["constraints"])} == CHECKS
        assert set(before["constraints"]) <= set(after["constraints"])
        # A column of a table whose grant is table-level shows for its holders; nobody whose
        # grant is by column gains one.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row[1:3] for row in gained} == {row[:2] for row in NEW}
        assert APP_WORKER not in {row[0] for row in gained}
        assert {row[0] for row in gained} <= {row[0] for row in before["tables"]} | {"postgres"}
        # Nothing else changes: no grant on a table, no policy, no function, no view.
        for key in before:
            if key not in ("shape", "columns", "constraints"):
                assert after[key] == before[key], key

        _migrate(name, "0029", down=True)
        assert state(name) == before
        _migrate(name, "0030")
        assert state(name) == after
    finally:
        _drop_database(name)
