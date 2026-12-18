"""Migration 0028: a model's status, a selected model that cannot be retired, and the
long-prompt prices (model selection; owner, 2026-12-13). Tried as each role against a real
PostgreSQL.

- `ai_models.status` is `active` or `retired`.
- A tenant's selection names an active model, and a model a tenant selects cannot be retired:
  two foreign keys to the generated `ai_models.selectable_id`. Refused for every role, also
  for one that sees no tenant's row.
- `ai_models.long_price_in`, `long_price_out`: both or neither, only with a threshold.
- `pipeline.worker_model()` answers both prices: the same owner, language, volatility,
  security, search path and grants; the usage policy that names it is as it was.
- One column grant and nothing else: `pipeline_lookup` reads the two price columns.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from decimal import Decimal

import psycopg
import pytest
from psycopg import errors
from sqlalchemy.exc import IntegrityError

from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    MIGRATOR,
    PLATFORM_READER,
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

PIPELINE_LOOKUP = "pipeline_lookup"
VIEW_OWNER = "platform_view_owner"
PRICES = ("long_price_in", "long_price_out")
NEW = ("selectable_id", *PRICES)
SELECTION_KEYS = {
    "extraction_model": "fk_tenants_extraction_model_selectable",
    "answer_model": "fk_tenants_answer_model_selectable",
}
RESULT_COLUMNS = re.compile(r"pipeline\.worker_model\(\) m\([a-z_, ]+\)")
FUNCTION = (
    "SELECT p.proowner::regrole::text, l.lanname, p.provolatile, p.prosecdef, "
    "p.proconfig::text, p.proacl::text, p.proretset, p.pronargs, "
    "pg_get_function_result(p.oid), p.prosrc "
    "FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang "
    "WHERE p.oid = 'pipeline.worker_model()'::regprocedure"
)
MODEL = (
    "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
    "strict_tools) VALUES (%s, %s, %s, ARRAY['ingest', 'query'], 1, 5, %s, true)"
)
TENANT = "INSERT INTO assay.tenants (id, name, kind, status) VALUES (%s, %s, 'business', 'active')"


def function(name: str) -> tuple[object, ...]:
    with psycopg.connect(_conninfo(name)) as conn:
        row = conn.execute(FUNCTION).fetchone()
        assert row is not None
        return tuple(row)


def without_result_columns(policies: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
    return [
        tuple(
            RESULT_COLUMNS.sub("pipeline.worker_model() m", part) if isinstance(part, str) else part
            for part in row
        )
        for row in policies
    ]


@pytest.fixture(scope="module")
def name() -> Iterator[str]:
    """A database of this module's own, at the head revision."""
    database = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(database)
    try:
        _bootstrap_as_master(database)
        _migrate(database, "0028")
        yield database
    finally:
        _drop_database(database)


def model(name: str, status: str = "active") -> uuid.UUID:
    model_id = uuid.uuid4()
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(MODEL, (model_id, "A model", f"us.example.m-{model_id.hex[:12]}", status))
    return model_id


def tenant(name: str, **selected: uuid.UUID) -> uuid.UUID:
    tenant_id = uuid.uuid4()
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(TENANT, (tenant_id, f"Tenant {tenant_id.hex[:6]}"))
        for column, model_id in selected.items():
            conn.execute(
                f"UPDATE assay.tenants SET {column} = %s WHERE id = %s",
                (model_id, tenant_id),
            )
    return tenant_id


# --- The migration --------------------------------------------------------------------------------


def test_migration_0028_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0027")
        before, fn_before = state(name), function(name)
        _migrate(name, "0028")
        after, fn_after = state(name), function(name)

        # Three columns of one table, each empty unless written or generated.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("ai_models", column, "YES", None) for column in NEW
        }
        assert set(before["shape"]) <= set(after["shape"])

        # Two checks, one unique constraint, two foreign keys; no other constraint's words
        # change.
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) - set(was) == {
            "ck_ai_models_status",
            "ck_ai_models_long_prices",
            "uq_ai_models_selectable_id",
            *SELECTION_KEYS.values(),
        }
        assert {key: now[key] for key in was} == was
        assert (
            "'active'" in now["ck_ai_models_status"] and "'retired'" in now["ck_ai_models_status"]
        )
        for column, key in SELECTION_KEYS.items():
            assert now[key] == (f"FOREIGN KEY ({column}) REFERENCES assay.ai_models(selectable_id)")

        # Column grants. The lookup role reads the two prices, for the function. A tenant's
        # role and the platform writer have read the whole table since 0001, which shows for
        # the three new columns. Nothing for the worker, the reader or the view's owner.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row[1] for row in gained} == {"ai_models"}
        assert {row for row in gained if row[0] == PIPELINE_LOOKUP} == {
            (PIPELINE_LOOKUP, "ai_models", column, "SELECT") for column in PRICES
        }
        assert {row for row in gained if row[0] in (APP_TENANT, PLATFORM_WRITER)} == {
            (role, "ai_models", column, "SELECT")
            for role in (APP_TENANT, PLATFORM_WRITER)
            for column in NEW
        }
        assert {row[0] for row in gained} <= {
            PIPELINE_LOOKUP,
            APP_TENANT,
            PLATFORM_WRITER,
            "migrator",
            "postgres",
        }
        assert not {row for row in gained if row[0] in (APP_WORKER, PLATFORM_READER, VIEW_OWNER)}
        assert set(before["columns"]) <= set(after["columns"])

        # The function: the same owner, language, volatility, SECURITY DEFINER, search path
        # and grants. Its result gains the two prices, and its body the two names.
        assert fn_after[:8] == fn_before[:8]
        assert fn_after[0] == PIPELINE_LOOKUP and fn_after[3] is True and fn_after[2] == "s"
        assert fn_after[4] == '{"search_path=pg_catalog, pg_temp"}'
        assert fn_before[8] == (
            "TABLE(model_id uuid, profile_id text, price_in numeric, price_out numeric, "
            "strict_tools boolean, long_prompt_tokens integer)"
        )
        assert fn_after[8] == (
            "TABLE(model_id uuid, profile_id text, price_in numeric, price_out numeric, "
            "strict_tools boolean, long_prompt_tokens integer, long_price_in numeric, "
            "long_price_out numeric)"
        )
        assert str(fn_after[9]).replace(", m.long_price_in, m.long_price_out", "") == fn_before[9]
        assert after["routines"] == before["routines"]
        assert after["functions"] == before["functions"]

        # Every policy is as it was, but for the function's result columns, which the
        # catalog writes into the worker's usage policy.
        assert without_result_columns(after["policies"]) == without_result_columns(
            before["policies"]
        )
        changed = [
            (b, a) for b, a in zip(before["policies"], after["policies"], strict=True) if b != a
        ]
        assert [(b[0], b[1]) for b, _a in changed] == [("ai_usage", "app_worker_model_rows")]
        assert "long_prompt_tokens, long_price_in, long_price_out)" in str(changed[0][1][6])

        # Nothing else changes: no table grant, trigger, function, forced row-level security,
        # role membership or view.
        for key in before:
            if key not in ("shape", "constraints", "columns", "policies"):
                assert after[key] == before[key], key

        _migrate(name, "0027", down=True)
        assert state(name) == before and function(name) == fn_before
        _migrate(name, "0028")
        assert state(name) == after and function(name) == fn_after
    finally:
        _drop_database(name)


def test_the_revision_stops_if_a_tenant_selects_a_model_that_is_not_active() -> None:
    """The new foreign keys are checked against the rows there are. A selection of a retired
    model (which nothing could make through the routes) stops the revision, and nothing of
    it stays."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0027")
        before = state(name)
        retired = model(name, "retired")
        tenant(name, answer_model=retired)
        with pytest.raises(IntegrityError, match="fk_tenants_answer_model_selectable"):
            _migrate(name, "0028")
        assert state(name) == before
        # With the selection put right, the revision goes in, and the policy it gave itself
        # for its own check is gone: `migrator` sees no tenant's row afterwards, as before.
        with psycopg.connect(_conninfo(name)) as conn:
            conn.execute("UPDATE assay.tenants SET answer_model = NULL")
        _migrate(name, "0028")
        with psycopg.connect(_conninfo(name)) as conn:
            assert conn.execute(
                "SELECT count(*) FROM pg_policies WHERE schemaname = 'assay' "
                "AND tablename = 'tenants' AND 'migrator' = ANY (roles)"
            ).fetchone() == (0,)
        with psycopg.connect(_conninfo(name, MIGRATOR)) as conn:
            assert conn.execute("SELECT count(*) FROM assay.tenants").fetchone() == (0,)
    finally:
        _drop_database(name)


# --- The status ----------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["paused", "", "Active", "deleted"])
def test_a_status_is_active_or_retired_and_nothing_else(name: str, status: str) -> None:
    with (
        psycopg.connect(_conninfo(name)) as conn,
        pytest.raises(errors.CheckViolation, match="ck_ai_models_status"),
    ):
        conn.execute(MODEL, (uuid.uuid4(), "Odd", f"us.example.odd-{uuid.uuid4().hex[:8]}", status))


# --- A selection names an active model ---------------------------------------------------------


@pytest.mark.parametrize("column", sorted(SELECTION_KEYS))
@pytest.mark.parametrize("role", [None, APP_TENANT, PLATFORM_WRITER])
def test_no_role_selects_a_retired_model(name: str, column: str, role: str | None) -> None:
    retired, active = model(name, "retired"), model(name)
    tenant_id = tenant(name)
    with psycopg.connect(_conninfo(name, role)) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        update = f"UPDATE assay.tenants SET {column} = %s WHERE id = %s"
        with pytest.raises(errors.ForeignKeyViolation, match=SELECTION_KEYS[column]):
            conn.execute(update, (retired, tenant_id))
        conn.rollback()
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        # The control: an active model is selected.
        assert conn.execute(update, (active, tenant_id)).rowcount == 1


@pytest.mark.parametrize("column", sorted(SELECTION_KEYS))
@pytest.mark.parametrize("role", [None, MIGRATOR])
def test_a_model_a_tenant_selects_cannot_be_retired_by_any_role(
    name: str, column: str, role: str | None
) -> None:
    """`migrator`, which loads the catalog, sees no tenant's row (forced row-level security,
    no policy): the referential check is made past row-level security all the same."""
    selected, idle = model(name), model(name)
    tenant_id = tenant(name, **{column: selected})
    retire = "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s"
    with psycopg.connect(_conninfo(name, role)) as conn:
        if role == MIGRATOR:
            assert conn.execute("SELECT count(*) FROM assay.tenants").fetchone() == (0,)
        with pytest.raises(errors.ForeignKeyViolation, match=SELECTION_KEYS[column]):
            conn.execute(retire, (selected,))
        conn.rollback()
        # The control: a model nobody selects is retired.
        assert conn.execute(retire, (idle,)).rowcount == 1
        conn.commit()
    with psycopg.connect(_conninfo(name)) as conn:
        assert conn.execute(
            "SELECT status, selectable_id FROM assay.ai_models WHERE id = %s", (selected,)
        ).fetchone() == ("active", selected)
        assert conn.execute(
            "SELECT status, selectable_id FROM assay.ai_models WHERE id = %s", (idle,)
        ).fetchone() == ("retired", None)
        # Once the tenant selects another model, the first can be retired.
        conn.execute(
            f"UPDATE assay.tenants SET {column} = NULL WHERE id = %s",
            (tenant_id,),
        )
        assert conn.execute(retire, (selected,)).rowcount == 1


def test_a_selected_model_cannot_be_deleted_and_its_other_values_still_change(name: str) -> None:
    selected = model(name)
    tenant(name, extraction_model=selected, answer_model=selected)
    with psycopg.connect(_conninfo(name)) as conn:
        # Prices, the name and the settings are not the key: the seed updates them freely.
        assert (
            conn.execute(
                "UPDATE assay.ai_models SET price_in = 2, name = 'Renamed' WHERE id = %s",
                (selected,),
            ).rowcount
            == 1
        )
        conn.commit()
        with pytest.raises(errors.ForeignKeyViolation):
            conn.execute("DELETE FROM assay.ai_models WHERE id = %s", (selected,))


def test_the_generated_column_cannot_be_written(name: str) -> None:
    retired = model(name, "retired")
    with (
        psycopg.connect(_conninfo(name)) as conn,
        pytest.raises(errors.GeneratedAlways),
    ):
        conn.execute("UPDATE assay.ai_models SET selectable_id = id WHERE id = %s", (retired,))


# --- The long-prompt prices ----------------------------------------------------------------------

PRICED = (
    "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status, "
    "strict_tools, long_prompt_tokens, long_price_in, long_price_out) "
    "VALUES ('Priced', %s, ARRAY['ingest', 'query'], 1, 5, 'retired', false, %s, %s, %s)"
)


@pytest.mark.parametrize(
    ("threshold", "price_in", "price_out"),
    [(100_000, "0.55", "2.75"), (100_000, None, None), (None, None, None), (10_000, "0", "0")],
)
def test_a_model_has_both_long_prompt_prices_or_neither(
    name: str, threshold: int | None, price_in: str | None, price_out: str | None
) -> None:
    profile = f"us.example.priced-{uuid.uuid4().hex[:10]}"
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(PRICED, (profile, threshold, price_in, price_out))
        row = conn.execute(
            "SELECT long_price_in, long_price_out FROM assay.ai_models WHERE profile_id = %s",
            (profile,),
        ).fetchone()
    assert row == (
        None if price_in is None else Decimal(price_in),
        None if price_out is None else Decimal(price_out),
    )


@pytest.mark.parametrize(
    ("threshold", "price_in", "price_out"),
    [
        (100_000, "0.55", None),
        (100_000, None, "2.75"),
        (None, "0.55", "2.75"),
        (100_000, "-1", "2.75"),
        (100_000, "0.55", "-1"),
    ],
)
def test_one_price_alone_a_price_with_no_threshold_or_a_negative_price_is_refused(
    name: str, threshold: int | None, price_in: str | None, price_out: str | None
) -> None:
    with (
        psycopg.connect(_conninfo(name)) as conn,
        pytest.raises(errors.CheckViolation, match="ck_ai_models_long_prices"),
    ):
        conn.execute(
            PRICED,
            (f"us.example.bad-{uuid.uuid4().hex[:10]}", threshold, price_in, price_out),
        )


def test_the_embedding_model_has_no_long_prompt_price(name: str) -> None:
    with (
        psycopg.connect(_conninfo(name)) as conn,
        pytest.raises(errors.CheckViolation),
    ):
        conn.execute(
            "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status, "
            "strict_tools, long_price_in, long_price_out) "
            "VALUES ('Embed', %s, ARRAY['embed'], 1, 0, 'retired', false, 1, 1)",
            (f"example.embed-{uuid.uuid4().hex[:10]}",),
        )


# --- Who reads what ------------------------------------------------------------------------------


def test_the_worker_and_the_reader_read_no_price_column_and_the_lookup_role_reads_both(
    name: str,
) -> None:
    for role in (APP_WORKER, PLATFORM_READER):
        with (
            psycopg.connect(_conninfo(name, role)) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute("SELECT long_price_in, long_price_out FROM assay.ai_models")
    with psycopg.connect(_conninfo(name)) as conn:
        conn.execute(f"SET ROLE {PIPELINE_LOOKUP}")
        conn.execute("SELECT long_price_in, long_price_out FROM assay.ai_models").fetchall()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT selectable_id FROM assay.ai_models")


def test_an_unbound_worker_session_is_answered_with_no_model_and_eight_columns(name: str) -> None:
    with psycopg.connect(_conninfo(name, APP_WORKER)) as conn:
        cursor = conn.execute("SELECT * FROM pipeline.worker_model()")
        assert cursor.fetchall() == []
        assert [column.name for column in cursor.description or []] == [
            "model_id",
            "profile_id",
            "price_in",
            "price_out",
            "strict_tools",
            "long_prompt_tokens",
            "long_price_in",
            "long_price_out",
        ]
