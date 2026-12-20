"""Migration 0022: a catalog model's `strict` mark and long-prompt threshold (the catalog
deploy; owner, 2026-12-04). Tried as each role against a real PostgreSQL.

- `ai_models.strict_tools` (never empty, no default) and `ai_models.long_prompt_tokens`
  (empty, or at least 10,000). Models there before keep the mark; the embedding model has
  neither setting.
- `pipeline.worker_model()` answers both for the grant's tenant's model: the same owner,
  language, volatility, security, search path and grants; the usage policy that names it is
  as it was.
- `platform.ai_models_v` shows both: the same owner, grant and options.
- Two column grants and nothing else: `pipeline_lookup` and `platform_view_owner` read the
  two columns of `ai_models`.
"""

from __future__ import annotations

import importlib.util
import re
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, APP_WORKER, PLATFORM_READER, PLATFORM_WRITER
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
from tests.unit.test_db_worker import _admin, worker
from tests.unit.test_db_worker_stage3 import World, bound
from tests.unit.test_db_worker_stage3 import db as db  # a database of that module's own
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

PIPELINE_LOOKUP = "pipeline_lookup"
VIEW_OWNER = "platform_view_owner"
NEW = ("strict_tools", "long_prompt_tokens")
# A function's result columns, as the catalog writes them into a policy that reads from it.
RESULT_COLUMNS = re.compile(r"pipeline\.worker_model\(\) m\([a-z_, ]+\)")

FUNCTION = (
    "SELECT p.proowner::regrole::text, l.lanname, p.provolatile, p.prosecdef, "
    "p.proconfig::text, p.proacl::text, p.proretset, p.pronargs, "
    "pg_get_function_result(p.oid), p.prosrc "
    "FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang "
    "WHERE p.oid = 'pipeline.worker_model()'::regprocedure"
)
VIEW_COLUMNS = (
    "SELECT column_name, data_type FROM information_schema.columns "
    "WHERE table_schema = 'platform' AND table_name = 'ai_models_v' ORDER BY ordinal_position"
)
VIEW_META = (
    "SELECT c.relowner::regrole::text, c.relacl::text, c.reloptions::text "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'platform' AND c.relname = 'ai_models_v'"
)
VIEW_TEXT = "SELECT pg_get_viewdef('platform.ai_models_v'::regclass, true)"


def more(name: str) -> dict[str, Any]:
    with psycopg.connect(_conninfo(name)) as conn:
        return {
            "function": conn.execute(FUNCTION).fetchone(),
            "view_columns": conn.execute(VIEW_COLUMNS).fetchall(),
            "view_meta": conn.execute(VIEW_META).fetchone(),
            "view_text": conn.execute(VIEW_TEXT).fetchone(),
        }


def without_result_columns(policies: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
    return [
        tuple(
            RESULT_COLUMNS.sub("pipeline.worker_model() m", part) if isinstance(part, str) else part
            for part in row
        )
        for row in policies
    ]


# --- The migration --------------------------------------------------------------------------------


def test_migration_0022_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0021")
        before, more_before = state(name), more(name)
        _migrate(name, "0022")
        after, more_after = state(name), more(name)

        # Two columns of one table. Neither has a default: a model is loaded with the value
        # its config gives.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("ai_models", "strict_tools", "NO", None),
            ("ai_models", "long_prompt_tokens", "YES", None),
        }
        assert set(before["shape"]) <= set(after["shape"])

        # Two checks, and no other constraint's words change.
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) - set(was) == {
            "ck_ai_models_long_prompt_tokens",
            "ck_ai_models_embed_no_tool_settings",
        }
        assert {key: now[key] for key in was} == was
        assert "long_prompt_tokens >= 10000" in now["ck_ai_models_long_prompt_tokens"]

        # Column grants: the lookup role and the view's owner read the two columns. A
        # tenant's role and the platform writer have read the whole table since 0001, which
        # shows for the new columns. Nothing for the worker or the reader.
        gained = set(after["columns"]) - set(before["columns"])
        on_the_table = {row for row in gained if row[1] == "ai_models"}
        assert {row for row in on_the_table if row[0] in (PIPELINE_LOOKUP, VIEW_OWNER)} == {
            (role, "ai_models", column, "SELECT")
            for role in (PIPELINE_LOOKUP, VIEW_OWNER)
            for column in NEW
        }
        assert {row for row in gained if row[0] in (APP_TENANT, PLATFORM_WRITER)} == {
            (role, "ai_models", column, "SELECT")
            for role in (APP_TENANT, PLATFORM_WRITER)
            for column in NEW
        }
        # The reader's is the view's: its two new columns, by the view's one grant.
        assert {row for row in gained if row[0] == PLATFORM_READER} == {
            (PLATFORM_READER, "ai_models_v", column, "SELECT") for column in NEW
        }
        # The view's owner has an owner's rights on its own view's two new columns, as on
        # the other seven: they reach no table.
        assert {row[1:3] for row in gained if row[1] == "ai_models_v"} == {
            ("ai_models_v", column) for column in NEW
        }
        assert {row[0] for row in gained if row[1] == "ai_models_v"} <= {
            VIEW_OWNER,
            PLATFORM_READER,
            "migrator",
            "postgres",
        }
        others = {
            row
            for row in on_the_table
            if row[0]
            not in (
                PIPELINE_LOOKUP,
                VIEW_OWNER,
                APP_TENANT,
                PLATFORM_WRITER,
                PLATFORM_READER,
                "migrator",
                "postgres",
            )
        }
        assert others == set()
        assert not {row for row in gained if row[0] == APP_WORKER}
        assert set(before["columns"]) <= set(after["columns"])

        # The function: the same owner, language, volatility, SECURITY DEFINER, search path
        # and grants. Its result gains the two columns, and its body the two names.
        was_fn, now_fn = more_before["function"], more_after["function"]
        assert now_fn[:8] == was_fn[:8]
        assert now_fn[0] == PIPELINE_LOOKUP and now_fn[3] is True and now_fn[2] == "s"
        assert now_fn[4] == '{"search_path=pg_catalog, pg_temp"}'
        assert was_fn[8] == (
            "TABLE(model_id uuid, profile_id text, price_in numeric, price_out numeric)"
        )
        assert now_fn[8] == (
            "TABLE(model_id uuid, profile_id text, price_in numeric, price_out numeric, "
            "strict_tools boolean, long_prompt_tokens integer)"
        )
        assert now_fn[9].replace(", m.strict_tools, m.long_prompt_tokens", "") == was_fn[9]
        assert now_fn[9].count("m.strict_tools") == now_fn[9].count("m.long_prompt_tokens") == 1
        # Who may call it: the worker and its owner, as before. Nothing for PUBLIC.
        assert after["routines"] == before["routines"]
        assert after["functions"] == before["functions"]

        # Every policy is as it was. The worker's usage policy names the function, and the
        # catalog writes the function's result columns into it: that list, and nothing else.
        assert without_result_columns(after["policies"]) == without_result_columns(
            before["policies"]
        )
        changed = [
            (b, a) for b, a in zip(before["policies"], after["policies"], strict=True) if b != a
        ]
        assert [(b[0], b[1]) for b, _a in changed] == [("ai_usage", "app_worker_model_rows")]
        [(_was_policy, now_policy)] = changed
        assert "m(model_id, profile_id, price_in, price_out, strict_tools, long_prompt_tokens)" in (
            str(now_policy[6])
        )

        # The view: two columns more at its end; the same owner, grant and options.
        assert more_after["view_columns"][:7] == more_before["view_columns"]
        assert more_after["view_columns"][7:] == [
            ("strict_tools", "boolean"),
            ("long_prompt_tokens", "integer"),
        ]
        assert more_after["view_meta"] == more_before["view_meta"]
        assert more_after["view_meta"][0] == VIEW_OWNER
        assert "security_barrier=true" in more_after["view_meta"][2]
        assert (
            more_after["view_text"][0].replace(",\n    strict_tools,\n    long_prompt_tokens", "")
            == more_before["view_text"][0]
        )

        # Nothing else changes: no table grant, trigger, forced row-level security, role
        # membership, or anything of the master step view.
        for key in before:
            if key not in ("shape", "constraints", "columns", "policies"):
                assert after[key] == before[key], key

        _migrate(name, "0021", down=True)
        assert state(name) == before and more(name) == more_before
        _migrate(name, "0022")
        assert state(name) == after and more(name) == more_after
    finally:
        _drop_database(name)


def test_the_models_there_keep_the_mark_and_the_embedding_model_has_none() -> None:
    """A catalog loaded before this revision: every chat model's requests have carried the
    mark, so each keeps it. The embedding model is sent no tool. After the revision nothing
    is filled in for a row that does not say."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0021")
        insert = (
            "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status) "
            "VALUES (%s, %s, %s, 1, 5, %s)"
        )
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute(insert, ("One", "us.example.one-v1", ["ingest", "query"], "active"))
            conn.execute(insert, ("Two", "us.example.two-v1", ["query"], "active"))
            conn.execute(insert, ("Old", "us.example.old-v1", ["ingest"], "retired"))
            conn.execute(insert, ("Embed", "example.embed-v1", ["embed"], "active"))
        _migrate(name, "0022")
        with psycopg.connect(_conninfo(name)) as conn:
            rows = conn.execute(
                "SELECT name, strict_tools, long_prompt_tokens FROM assay.ai_models ORDER BY name"
            ).fetchall()
            assert rows == [
                ("Embed", False, None),
                ("Old", True, None),
                ("One", True, None),
                ("Two", True, None),
            ]
        with (
            psycopg.connect(_conninfo(name)) as conn,
            pytest.raises(errors.NotNullViolation, match="strict_tools"),
        ):
            conn.execute(insert, ("New", "us.example.new-v1", ["ingest"], "active"))
        # Going back keeps every model, without the two settings.
        _migrate(name, "0021", down=True)
        with psycopg.connect(_conninfo(name)) as conn:
            assert conn.execute("SELECT count(*) FROM assay.ai_models").fetchone() == (4,)
    finally:
        _drop_database(name)


# --- The two columns ------------------------------------------------------------------------------

INSERT = (
    "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status, "
    "strict_tools, long_prompt_tokens) VALUES (%s, %s, %s, 1, 5, 'retired', %s, %s)"
)


@pytest.mark.parametrize("threshold", [10_000, 100_000, 2_000_000, None])
@pytest.mark.parametrize("strict", [True, False])
def test_a_chat_model_has_a_mark_and_may_have_a_threshold(
    db: TestDb, strict: bool, threshold: int | None
) -> None:
    profile = f"us.example.settings-{uuid.uuid4().hex[:10]}"
    _admin(db, INSERT, "Settings", profile, ["ingest", "query"], strict, threshold)
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            "SELECT strict_tools, long_prompt_tokens FROM assay.ai_models WHERE profile_id = %s",
            (profile,),
        ).fetchone()
    assert row == (strict, threshold)


@pytest.mark.parametrize("threshold", [9_999, 1, 0, -100_000])
def test_a_threshold_is_at_least_ten_thousand(db: TestDb, threshold: int) -> None:
    with (
        psycopg.connect(db.url) as conn,
        pytest.raises(errors.CheckViolation, match="ck_ai_models_long_prompt_tokens"),
    ):
        conn.execute(
            INSERT, ("Low", f"us.example.low-{uuid.uuid4().hex[:10]}", ["ingest"], True, threshold)
        )


@pytest.mark.parametrize(("strict", "threshold"), [(True, None), (False, 100_000), (True, 100_000)])
def test_an_embedding_model_has_neither_setting(
    db: TestDb, strict: bool, threshold: int | None
) -> None:
    with (
        psycopg.connect(db.url) as conn,
        pytest.raises(errors.CheckViolation, match="ck_ai_models_embed_no_tool_settings"),
    ):
        conn.execute(
            INSERT,
            ("Embed", f"example.embed-{uuid.uuid4().hex[:10]}", ["embed"], strict, threshold),
        )
    # With neither, it is a row like any embedding model's.
    _admin(db, INSERT, "Embed", f"example.embed-{uuid.uuid4().hex[:10]}", ["embed"], False, None)


def test_a_model_with_no_mark_is_refused_there_is_no_default(db: TestDb) -> None:
    with (
        psycopg.connect(db.url) as conn,
        pytest.raises(errors.NotNullViolation, match="strict_tools"),
    ):
        conn.execute(
            "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status) "
            "VALUES ('None', %s, ARRAY['ingest'], 1, 5, 'retired')",
            (f"us.example.none-{uuid.uuid4().hex[:10]}",),
        )


# --- What the worker learns -----------------------------------------------------------------------

SIX = (
    "SELECT model_id, profile_id, price_in, price_out, strict_tools, long_prompt_tokens "
    "FROM pipeline.worker_model()"
)


def settings(db: TestDb, model: uuid.UUID, strict: bool, threshold: int | None) -> None:
    _admin(
        db,
        "UPDATE assay.ai_models SET strict_tools = %s, long_prompt_tokens = %s WHERE id = %s",
        strict,
        threshold,
        model,
    )


def test_a_bound_worker_learns_its_own_tenants_models_two_settings(
    db: TestDb, world: World
) -> None:
    s = db.seed
    settings(db, world.model_a, False, 100_000)
    settings(db, world.model_b, True, None)
    try:
        with worker(db) as conn:
            assert conn.execute(SIX).fetchall() == []  # not bound: nothing
            bound(db, conn, world.a1, s.tenant_a)
            [row] = conn.execute(SIX).fetchall()
        assert row[0] == world.model_a and row[4:] == (False, 100_000)
        # The grant's tenant's model, never another tenant's.
        with worker(db) as conn:
            bound(db, conn, world.b1, s.tenant_b)
            [row] = conn.execute(SIX).fetchall()
        assert row[0] == world.model_b and row[4:] == (True, None)
        # The four columns a worker of before this revision names are as they were.
        with worker(db) as conn:
            bound(db, conn, world.a1, s.tenant_a)
            [old] = conn.execute(
                "SELECT model_id, profile_id, price_in, price_out FROM pipeline.worker_model()"
            ).fetchall()
        assert old[0] == world.model_a and len(old) == 4
    finally:
        settings(db, world.model_a, True, None)
        settings(db, world.model_b, True, None)


@pytest.mark.parametrize("column", NEW)
def test_the_worker_still_reads_no_catalog_table(db: TestDb, world: World, column: str) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"SELECT {column} FROM assay.ai_models")


@pytest.mark.parametrize("role", [APP_TENANT, PLATFORM_READER, PLATFORM_WRITER, "tss"])
def test_no_other_role_may_ask_for_a_workers_model_still(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(SIX)


def readable(db: TestDb, role: str, relation: str) -> set[str]:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT a.attname FROM pg_attribute a WHERE a.attrelid = %s::regclass "
            "AND a.attnum > 0 AND NOT a.attisdropped "
            "AND has_column_privilege(%s, a.attrelid, a.attnum, 'SELECT')",
            (relation, role),
        ).fetchall()
    return {str(row[0]) for row in rows}


def test_the_lookup_role_and_the_views_owner_read_two_columns_more_and_no_other(
    db: TestDb,
) -> None:
    assert readable(db, PIPELINE_LOOKUP, "assay.ai_models") == {
        "id",
        "profile_id",
        "price_in",
        "price_out",
        "jobs",
        "status",
        *NEW,
        # Migration 0028 (owner, 2026-12-13): the two long-prompt prices, which
        # `worker_model()` now answers with. The view's owner reads neither.
        "long_price_in",
        "long_price_out",
    }
    assert readable(db, VIEW_OWNER, "assay.ai_models") == {
        "id",
        "name",
        "profile_id",
        "jobs",
        "price_in",
        "price_out",
        "status",
        *NEW,
    }
    # Neither may write a thing of the catalog; no application role can.
    with psycopg.connect(db.url) as conn:
        for role in (PIPELINE_LOOKUP, VIEW_OWNER, APP_WORKER, APP_TENANT, PLATFORM_WRITER):
            for privilege in ("INSERT", "UPDATE", "DELETE"):
                row = conn.execute(
                    "SELECT has_table_privilege(%s, 'assay.ai_models', %s), "
                    "has_any_column_privilege(%s, 'assay.ai_models', %s)",
                    (role, privilege, role, "INSERT" if privilege == "DELETE" else privilege),
                ).fetchone()
                assert row == (False, False), (role, privilege)
    assert readable(db, APP_WORKER, "assay.ai_models") == set()
    assert readable(db, PLATFORM_READER, "assay.ai_models") == set()


# --- What both master roles see -------------------------------------------------------------------


def test_the_reader_sees_both_settings_in_the_catalog_view_and_no_tenant(
    db: TestDb, world: World
) -> None:
    settings(db, world.model_a, False, 100_000)
    try:
        with as_role(db, PLATFORM_READER) as conn:
            rows = conn.execute(
                "SELECT model_id, strict_tools, long_prompt_tokens FROM platform.ai_models_v "
                "WHERE model_id = ANY(%s)",
                ([world.model_a, world.model_b],),
            ).fetchall()
            described = conn.execute("SELECT * FROM platform.ai_models_v").description
            assert described is not None
            columns = [column.name for column in described]
        assert sorted(rows, key=lambda r: str(r[0])) == sorted(
            [(world.model_a, False, 100_000), (world.model_b, True, None)],
            key=lambda r: str(r[0]),
        )
        assert columns == [
            "model_id",
            "name",
            "profile_id",
            "jobs",
            "price_in",
            "price_out",
            "status",
            "strict_tools",
            "long_prompt_tokens",
        ]
    finally:
        settings(db, world.model_a, True, None)
    # The reader still has the view alone: never the table.
    with as_role(db, PLATFORM_READER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT strict_tools FROM assay.ai_models")


@pytest.mark.parametrize("role", [APP_TENANT, APP_WORKER, "tss", "audit_writer"])
def test_no_other_role_reads_the_catalog_view(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT strict_tools FROM platform.ai_models_v")


# --- The worker's usage policy, character for character (owner, 2026-12-04) -----------------------

POLICY = (
    "SELECT p.polpermissive, p.polcmd, "
    "ARRAY(SELECT r.rolname::text FROM pg_roles r WHERE r.oid = ANY (p.polroles) ORDER BY 1), "
    "pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid) "
    "FROM pg_policy p WHERE p.polrelid = 'assay.ai_usage'::regclass "
    "AND p.polname = 'app_worker_model_rows'"
)
# The policy's check as PostgreSQL stores it, at 0021. The catalog writes, after a function's
# alias, the names of the function's result columns: `{columns}` is that list.
STORED_CHECK = (
    "((service = 'textract'::text) OR ((service = 'bedrock'::text) AND (operation IS NOT NULL) "
    "AND (step IS NOT NULL) AND (model_id IS NOT NULL) AND (((job = 'ingest'::text) AND "
    "(model_id = ( SELECT m.model_id\n   FROM pipeline.worker_model() m({columns})))) OR "
    "((job = 'embed'::text) AND (step = 'embed'::text) AND (model_id = ( SELECT m.model_id\n"
    "   FROM pipeline.worker_embed_model() m(model_id, bedrock_model_id, price_in)))))))"
)
COLUMNS_0021 = "model_id, profile_id, price_in, price_out"
ADDED_BY_0022 = ", strict_tools, long_prompt_tokens"
VERSIONS = Path(__file__).resolve().parents[2] / "db" / "assay_db" / "migrations" / "versions"


def policy(name: str) -> tuple[Any, ...]:
    with psycopg.connect(_conninfo(name)) as conn:
        row = conn.execute(POLICY).fetchone()
    assert row is not None
    return tuple(row)


def revision(prefix: str) -> Any:
    [path] = sorted(VERSIONS.glob(f"{prefix}_*.py"))
    spec = importlib.util.spec_from_file_location(f"revision_{prefix}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_usage_policy_reads_the_same_before_and_after_character_for_character() -> None:
    """Migration 0022 drops the worker's usage policy and makes it again, because the function
    it names is made again with two more result columns.

    - **What is handed to PostgreSQL is the same text, character for character**: the words of
      0016.
    - **What PostgreSQL stores is the same, character for character, but for one thing it
      writes itself**: after the function's alias it lists the function's result columns, so
      that list is two names longer. Nothing else differs: not a character of the check, not
      the policy's kind (restrictive), its command (INSERT), its one role, or its lack of a
      USING clause.
    - After a downgrade the stored policy is the one of before, with no exception."""
    # The text the two revisions hand over.
    assert revision("0022").USAGE_CHECK_0016 == revision("0016").USAGE_CHECK
    assert revision("0022").USAGE_POLICY == revision("0016").USAGE_POLICY == "app_worker_model_rows"

    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0021")
        before = policy(name)
        _migrate(name, "0022")
        after = policy(name)
        _migrate(name, "0021", down=True)
        back = policy(name)
        _migrate(name, "0022")
        again = policy(name)
    finally:
        _drop_database(name)

    # Restrictive, for INSERT, for the worker alone, with no USING clause: as it was.
    assert before[:4] == after[:4] == (False, "a", [APP_WORKER], None)
    # The stored check, whole.
    assert before[4] == STORED_CHECK.format(columns=COLUMNS_0021)
    assert after[4] == STORED_CHECK.format(columns=COLUMNS_0021 + ADDED_BY_0022)
    # The one difference, and nothing else: with the two names taken out of the function's own
    # column list, the stored policy is the one of before, character for character.
    assert after[4].count(ADDED_BY_0022) == 1 and ADDED_BY_0022 not in before[4]
    assert after[4].replace(ADDED_BY_0022, "", 1) == before[4]
    assert len(after[4]) == len(before[4]) + len(ADDED_BY_0022)
    # Down, and up again.
    assert back == before
    assert again == after
