"""Retiring a model by config and seed, and the long-prompt prices on their way into the
catalog (model selection; owner, 2026-12-13).

- An entry that says `retired` is given that status by `seed_models`. While a tenant has the
  model selected the database refuses it, the loader says so (`ModelInUse`), and nothing of
  that load is written.
- A load of the whole catalog (the migration Lambda's command) stops, before it writes
  anything, when an active chat model is not in the list.
- `models_in_use` names each tenant and job, for the role that reads every tenant's row.
- The loader takes both long-prompt prices or neither, and only with a threshold.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from assay_db import catalog
from assay_db.roles import PLATFORM_WRITER
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    _seed,
    migrator_engine,
    requires_db,
)


def entry(name: str, **more: Any) -> dict[str, Any]:
    return {
        "name": name,
        "profile_id": f"us.example.{name.lower().replace(' ', '-')}",
        "jobs": ["ingest", "query"],
        "price_in": "1",
        "price_out": "5",
        "strict_tools": True,
    } | more


ONE, TWO, THREE = entry("One"), entry("Two"), entry("Three")
EMBED = {
    "name": "Example Embeddings",
    "profile_id": "example.embed-text-v9:0",
    "jobs": ["embed"],
    "price_in": "0.02",
    "price_out": "0",
}


@pytest.fixture
def own_db(db: TestDb) -> Iterator[TestDb]:
    """A database for one test: each loads a catalog of its own."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        first = _bootstrap_as_master(name)
        _migrate(name)
        url = _conninfo(name)
        yield TestDb(
            name=name,
            url=url,
            seed=_seed(url),
            roles_after_failed_attempt=db.roles_after_failed_attempt,
            first_bootstrap=first,
        )
    finally:
        _drop_database(name)


def load(db: TestDb, models: list[dict[str, Any]], *, whole: bool = True) -> dict[str, list[str]]:
    engine = migrator_engine(db.name)
    try:
        with engine.begin() as conn:
            return catalog.seed_models(conn, catalog.parse_models(models), whole_catalog=whole)
    finally:
        engine.dispose()


def statuses(db: TestDb) -> dict[str, str]:
    with psycopg.connect(db.url) as conn:
        return {
            str(profile): str(status)
            for profile, status in conn.execute(
                "SELECT profile_id, status FROM assay.ai_models"
            ).fetchall()
        }


def select(db: TestDb, tenant: uuid.UUID, column: str, profile: str | None) -> None:
    with psycopg.connect(db.url) as conn:
        conn.execute(
            f"UPDATE assay.tenants SET {column} = "
            "(SELECT id FROM assay.ai_models WHERE profile_id = %s) WHERE id = %s",
            (profile, tenant),
        )


# --- The loader's reading of an entry ---------------------------------------------------------


def test_an_entry_may_say_it_is_retired_and_says_nothing_by_default() -> None:
    assert catalog.CatalogModel.parse(ONE).retired is False
    assert catalog.CatalogModel.parse(ONE | {"retired": False}).retired is False
    assert catalog.CatalogModel.parse(ONE | {"retired": True}).retired is True
    for odd in ("true", 1, "yes"):
        with pytest.raises(catalog.CatalogError, match="retired must be true or false"):
            catalog.CatalogModel.parse(ONE | {"retired": odd})


def test_the_embedding_model_is_not_retired_by_a_mark() -> None:
    with pytest.raises(catalog.CatalogError, match="retired by loading another"):
        catalog.CatalogModel.parse(EMBED | {"retired": True})
    assert catalog.CatalogModel.parse(EMBED | {"retired": False}).retired is False


def test_the_loader_takes_both_long_prompt_prices_or_neither_and_only_with_a_threshold() -> None:
    priced = catalog.CatalogModel.parse(
        ONE | {"long_prompt_tokens": 100_000, "long_price_in": "0.55", "long_price_out": "2.75"}
    )
    assert (priced.long_price_in, priced.long_price_out) == (Decimal("0.55"), Decimal("2.75"))
    plain = catalog.CatalogModel.parse(ONE | {"long_prompt_tokens": 100_000})
    assert (plain.long_price_in, plain.long_price_out) == (None, None)
    blank = catalog.CatalogModel.parse(ONE | {"long_price_in": "", "long_price_out": None})
    assert (blank.long_price_in, blank.long_price_out) == (None, None)
    with pytest.raises(catalog.CatalogError, match="go together"):
        catalog.CatalogModel.parse(ONE | {"long_prompt_tokens": 100_000, "long_price_in": "1"})
    with pytest.raises(catalog.CatalogError, match="need long_prompt_tokens"):
        catalog.CatalogModel.parse(ONE | {"long_price_in": "1", "long_price_out": "2"})
    for bad in ("-1", "much", "NaN"):
        with pytest.raises(catalog.CatalogError, match="long_price_in"):
            catalog.CatalogModel.parse(
                ONE | {"long_prompt_tokens": 100_000, "long_price_in": bad, "long_price_out": "2"}
            )
    with pytest.raises(catalog.CatalogError, match="one price"):
        catalog.CatalogModel.parse(EMBED | {"long_price_in": "1", "long_price_out": "1"})


# --- Retiring ------------------------------------------------------------------------------------


@requires_db
def test_an_entry_that_says_retired_is_retired_and_one_that_no_longer_says_so_is_active_again(
    own_db: TestDb,
) -> None:
    assert load(own_db, [ONE, TWO, EMBED]) == {
        "inserted": [ONE["profile_id"], TWO["profile_id"], EMBED["profile_id"]],
        "updated": [],
    }
    result = load(own_db, [ONE | {"retired": True}, TWO, EMBED])
    assert result["retired"] == [ONE["profile_id"]]
    assert statuses(own_db) == {
        ONE["profile_id"]: "retired",
        TWO["profile_id"]: "active",
        EMBED["profile_id"]: "active",
    }
    # Loaded again as retired: nothing new to say.
    assert "retired" not in load(own_db, [ONE | {"retired": True}, TWO, EMBED])
    # Once retired, its entry may go: the whole-catalog load no longer misses it.
    assert "retired" not in load(own_db, [TWO, EMBED])
    assert statuses(own_db)[ONE["profile_id"]] == "retired"
    # The mark taken away again: the model is active again.
    load(own_db, [ONE, TWO, EMBED])
    assert statuses(own_db)[ONE["profile_id"]] == "active"


@requires_db
@pytest.mark.parametrize("column", ["extraction_model", "answer_model"])
def test_a_model_a_tenant_has_selected_is_not_retired_and_nothing_of_that_load_is_written(
    own_db: TestDb, column: str
) -> None:
    load(own_db, [ONE, TWO, EMBED])
    select(own_db, own_db.seed.tenant_a, column, ONE["profile_id"])
    before = statuses(own_db)
    with pytest.raises(catalog.ModelInUse, match="is selected by a tenant") as refused:
        # Three, a new model, comes before the refusal and after it: neither is written.
        load(own_db, [THREE, ONE | {"retired": True}, TWO | {"name": "Renamed"}, EMBED])
    assert ONE["profile_id"] in str(refused.value)
    # No tenant's name or ID is in the loader's own words: `migrator` sees no tenant's row.
    assert str(own_db.seed.tenant_a) not in str(refused.value)
    assert statuses(own_db) == before
    with psycopg.connect(own_db.url) as conn:
        assert conn.execute(
            "SELECT name FROM assay.ai_models WHERE profile_id = %s", (TWO["profile_id"],)
        ).fetchone() == ("Two",)
    # The tenant selects another model: the same load then goes through.
    select(own_db, own_db.seed.tenant_a, column, TWO["profile_id"])
    result = load(own_db, [THREE, ONE | {"retired": True}, TWO | {"name": "Renamed"}, EMBED])
    assert result["retired"] == [ONE["profile_id"]]
    assert statuses(own_db)[ONE["profile_id"]] == "retired"


@requires_db
def test_a_retired_model_cannot_be_selected_afterwards(own_db: TestDb) -> None:
    load(own_db, [ONE | {"retired": True}, TWO, EMBED])
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        select(own_db, own_db.seed.tenant_a, "answer_model", ONE["profile_id"])


# --- The whole catalog ---------------------------------------------------------------------------


@requires_db
def test_a_whole_catalog_load_stops_when_an_active_chat_model_is_left_out(own_db: TestDb) -> None:
    load(own_db, [ONE, TWO, EMBED])
    before = statuses(own_db)
    with pytest.raises(catalog.CatalogError, match="active in the catalog and not in the list"):
        load(own_db, [TWO | {"name": "Renamed"}, THREE, EMBED])
    # Stopped before anything was written: no new model, no new name.
    assert statuses(own_db) == before
    with pytest.raises(catalog.CatalogError, match=ONE["profile_id"].replace(".", r"\.")):
        load(own_db, [TWO, EMBED])


@requires_db
def test_the_embedding_model_is_not_what_a_whole_catalog_load_misses(own_db: TestDb) -> None:
    """A list without the embedding model is no load of it: only chat models are missed. And
    a second embedding model still retires the first, as before."""
    load(own_db, [ONE, EMBED])
    load(own_db, [ONE])
    other = EMBED | {"profile_id": "example.embed-text-v10:0", "name": "Next"}
    assert load(own_db, [ONE, other])["retired"] == [EMBED["profile_id"]]


@requires_db
def test_a_load_of_part_of_the_catalog_leaves_the_rest_alone_as_before(own_db: TestDb) -> None:
    load(own_db, [ONE, TWO, EMBED])
    assert load(own_db, [THREE], whole=False) == {
        "inserted": [THREE["profile_id"]],
        "updated": [],
    }
    assert statuses(own_db)[ONE["profile_id"]] == "active"


# --- Who selects a model -------------------------------------------------------------------------


@requires_db
def test_models_in_use_names_each_tenant_and_job_for_the_role_that_reads_every_tenant(
    own_db: TestDb,
) -> None:
    load(own_db, [ONE, TWO, THREE, EMBED])
    a, b = own_db.seed.tenant_a, own_db.seed.tenant_b
    select(own_db, a, "extraction_model", ONE["profile_id"])
    select(own_db, a, "answer_model", ONE["profile_id"])
    select(own_db, b, "answer_model", ONE["profile_id"])
    select(own_db, b, "extraction_model", TWO["profile_id"])
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(own_db.name, PLATFORM_WRITER)),
        poolclass=NullPool,
    )
    try:
        with engine.begin() as conn:
            found = catalog.models_in_use(conn, [ONE["profile_id"], THREE["profile_id"]])
            none = catalog.models_in_use(conn, [THREE["profile_id"]])
    finally:
        engine.dispose()
    assert none == []
    assert found == [
        {"tenant_id": str(a), "tenant_name": "Tenant A", "profile_id": ONE["profile_id"], "job": j}
        for j in ("ingest", "query")
    ] + [
        {
            "tenant_id": str(b),
            "tenant_name": "Tenant B",
            "profile_id": ONE["profile_id"],
            "job": "query",
        }
    ]
