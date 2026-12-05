"""The embedding model in the catalog, and `scripts/seed.py`'s part in loading it (build step
6, second half, stage 4a; owner, 2026-11-30).

It is the one named exception to "only `us.` inference profiles" (BUILD_SPEC.md section 2):
it has no profile, so its row carries its model ID, and its one job is `embed`. It comes from
stack config (`embeddingModel`), never from code, with its price left for the owner.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_db import catalog
from assay_workers.worker import embedding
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
from tests.unit.test_seed_script import seed

REPO_ROOT = Path(__file__).resolve().parents[2]
INGEST = {
    "name": "Model One",
    "profile_id": "us.example.one-v1:0",
    "jobs": ["ingest", "query"],
    "price_in": "1",
    "price_out": "5",
    "strict_tools": True,
}
EMBED = {
    "name": "Example Embeddings",
    "profile_id": "example.embed-text-v9:0",
    "jobs": ["embed"],
    "price_in": "0.02",
    "price_out": "0",
}


# --- The catalog's own checks (no database) ------------------------------------------------------


def test_an_embedding_model_is_a_catalog_entry_named_by_its_model_id() -> None:
    [model] = catalog.parse_models([EMBED])
    assert model == catalog.CatalogModel(
        name="Example Embeddings",
        profile_id="example.embed-text-v9:0",
        jobs=("embed",),
        price_in=Decimal("0.02"),
        price_out=Decimal("0"),
        # The catalog deploy: an embedding model is sent no tool, and has one price.
        strict_tools=False,
        long_prompt_tokens=None,
    )


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({**EMBED, "profile_id": "us.example.embed-v1"}, "model ID"),
        ({**EMBED, "profile_id": "global.example.embed-v1"}, "model ID"),
        ({**EMBED, "profile_id": ""}, "model ID"),
        ({**EMBED, "jobs": ["embed", "ingest"]}, "embed job alone"),
        ({**EMBED, "jobs": ["embed", "query"]}, "embed job alone"),
        ({**EMBED, "price_in": ""}, "price_in is not set"),
        # A model that reads forms or answers questions is still called through a profile.
        ({**INGEST, "profile_id": "example.embed-text-v9:0"}, "us. inference profile"),
    ],
)
def test_an_embedding_entry_is_checked(entry: dict[str, object], message: str) -> None:
    with pytest.raises(catalog.CatalogError, match=message):
        catalog.parse_models([entry])


def test_a_catalog_has_one_embedding_model_at_most() -> None:
    other = {**EMBED, "profile_id": "example.embed-text-v10:0"}
    with pytest.raises(catalog.CatalogError, match="only one embedding model"):
        catalog.parse_models([INGEST, EMBED, other])
    assert len(catalog.parse_models([INGEST, EMBED])) == 2


def test_no_model_id_is_written_in_the_catalog_code() -> None:
    source = (REPO_ROOT / "db" / "assay_db" / "catalog.py").read_text(encoding="utf-8").lower()
    for written in ("amazon.", "titan", "anthropic", "claude"):
        assert written not in source, written


# --- Loading it (as migrator, against a real PostgreSQL) -----------------------------------------


@pytest.fixture(scope="module")
def own_db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own: these tests add an embedding model to the catalog,
    and other modules need the shared database's catalog to have exactly their own."""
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


def load(db: TestDb, models: list[dict[str, Any]]) -> dict[str, list[str]]:
    engine = migrator_engine(db.name)
    try:
        with engine.begin() as conn:
            return catalog.seed_models(conn, catalog.parse_models(models))
    finally:
        engine.dispose()


def rows(db: TestDb) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT profile_id, jobs, price_in, price_out, status FROM assay.ai_models "
            "WHERE 'embed' = ANY (jobs) ORDER BY profile_id"
        ).fetchall()


@requires_db
def test_the_embedding_model_is_loaded_with_the_catalog_and_a_new_one_retires_it(
    own_db: TestDb,
) -> None:
    assert load(own_db, [INGEST, EMBED]) == {
        "inserted": ["us.example.one-v1:0", "example.embed-text-v9:0"],
        "updated": [],
    }
    assert rows(own_db) == [
        ("example.embed-text-v9:0", ["embed"], Decimal("0.020000"), Decimal("0"), "active")
    ]
    # Loaded again with another price: updated in place, nothing retired.
    assert load(own_db, [{**EMBED, "price_in": "0.03"}]) == {
        "inserted": [],
        "updated": ["example.embed-text-v9:0"],
    }
    # Another embedding model: the one before it is retired, so that exactly one is active
    # (`pipeline.worker_embed_model()` answers for one only). The ingest model is untouched.
    newer = {**EMBED, "name": "Newer Embeddings", "profile_id": "example.embed-text-v10:0"}
    assert load(own_db, [newer]) == {
        "inserted": ["example.embed-text-v10:0"],
        "updated": [],
        "retired": ["example.embed-text-v9:0"],
    }
    assert [(row[0], row[4]) for row in rows(own_db)] == [
        ("example.embed-text-v10:0", "active"),
        ("example.embed-text-v9:0", "retired"),
    ]
    with psycopg.connect(own_db.url) as conn:
        assert conn.execute(
            "SELECT status FROM assay.ai_models WHERE profile_id = 'us.example.one-v1:0'"
        ).fetchone() == ("active",)


@requires_db
def test_a_tenant_is_never_given_the_embedding_model_as_a_default(own_db: TestDb) -> None:
    """Defaults are inference profiles for `ingest` and `query`; the embedding model is
    neither, and `tenant_models` has no job for it."""
    load(own_db, [INGEST, EMBED])
    with pytest.raises(catalog.CatalogError, match="inference profile IDs"):
        catalog.DefaultModels(ingest=EMBED["profile_id"], query=INGEST["profile_id"])  # type: ignore[arg-type]
    with psycopg.connect(own_db.url) as conn:
        listed = conn.execute(
            "SELECT count(*) FROM assay.tenant_models tm JOIN assay.ai_models m "
            "ON m.id = tm.model_id WHERE 'embed' = ANY (m.jobs)"
        ).fetchone()
    assert listed == (0,)


# --- scripts/seed.py ------------------------------------------------------------------------------

CONFIG = {"name": "Example Embeddings", "modelId": "example.embed-text-v9:0", "priceIn": "0.02"}


def test_the_seed_script_makes_the_embedding_model_a_catalog_entry() -> None:
    script = seed()
    assert script.embedding_from_config(CONFIG) == EMBED
    # What the migration Lambda's `seed_models` then takes, with the rest of the catalog.
    assert len(catalog.parse_models([INGEST, script.embedding_from_config(CONFIG)])) == 2


@pytest.mark.parametrize("price", ["", "   ", None])
def test_the_seed_script_refuses_a_blank_embedding_price(price: Any) -> None:
    script = seed()
    with pytest.raises(script.SeedFailed, match="embeddingModel priceIn"):
        script.embedding_from_config(CONFIG | {"priceIn": price})


@pytest.mark.parametrize("raw", [None, [], "model"])
def test_the_seed_script_refuses_an_embedding_model_that_is_not_one(raw: Any) -> None:
    script = seed()
    with pytest.raises(script.SeedFailed, match="embeddingModel"):
        script.embedding_from_config(raw)


class EmbeddingBedrock:
    """Bedrock for the seed script's test calls: `InvokeModel` answers with a vector."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.requests: list[dict[str, Any]] = []
        self.conversed = 0

    def invoke_model(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        body = {"embedding": [0.1] * self.size, "inputTextTokenCount": 1}
        return {"body": io.BytesIO(json.dumps(body).encode()), "ResponseMetadata": {}}

    def converse(self, **_: Any) -> dict[str, Any]:
        self.conversed += 1
        raise AssertionError("the embedding model is never asked a question")


class Session:
    def __init__(self, bedrock: EmbeddingBedrock) -> None:
        self._bedrock = bedrock

    def client(self, name: str, **_: Any) -> EmbeddingBedrock:
        assert name == "bedrock-runtime"
        return self._bedrock


def test_the_embedding_models_test_call_is_one_fixed_word_in_the_indexes_size(
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = seed()
    bedrock = EmbeddingBedrock(1024)
    script.check_models(Session(bedrock), [EMBED], 1024)
    [request] = bedrock.requests
    # Exactly what step 10 will send, built by the worker's own request builder.
    assert request == embedding.request(
        model_id="example.embed-text-v9:0", text=script.TEST_EMBED_TEXT, dimensions=1024
    )
    assert json.loads(request["body"]) == {"inputText": "ok", "dimensions": 1024, "normalize": True}
    assert bedrock.conversed == 0
    assert "ok" in capsys.readouterr().out


def test_an_embedding_model_that_answers_in_another_size_stops_the_seed() -> None:
    script = seed()
    with pytest.raises(script.SeedFailed, match="did not answer with a vector of 1024 numbers"):
        script.check_models(Session(EmbeddingBedrock(512)), [EMBED], 1024)


def test_the_embedding_model_is_not_checked_without_the_indexes_size() -> None:
    script = seed()
    bedrock = EmbeddingBedrock(1024)
    with pytest.raises(script.SeedFailed, match="vectorDimensions"):
        script.check_models(Session(bedrock), [EMBED])
    assert bedrock.requests == []


def test_the_seed_script_names_no_model_and_no_price() -> None:
    source = (REPO_ROOT / "scripts" / "seed.py").read_text(encoding="utf-8").lower()
    for written in ("amazon.", "titan-embed", "0.02"):
        assert written not in source, written
