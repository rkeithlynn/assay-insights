"""A catalog model's two request settings, from stack config to the catalog (the catalog
deploy; owner, 2026-12-04).

- The catalog loader (`assay_db.catalog`) takes `strict_tools` for every chat model, with no
  default, and `long_prompt_tokens` where an entry has it. The embedding model has neither.
- `scripts/seed.py` passes both on from `aiModels`, and test-calls each model with its own
  mark: the request the pipeline will send it.
- `scripts/check_extraction_tools.py` sends the stack's default ingest model's own mark.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_db import catalog
from assay_workers.worker import model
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
from tests.unit.test_check_extraction_tools import script as extraction_script
from tests.unit.test_seed_script import PROSE, FakeBedrock, FakeSession, seed, tool_call

CHAT = {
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


# --- The loader's own checks (no database) --------------------------------------------------------


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("threshold", [None, 10_000, 100_000])
def test_a_chat_model_is_loaded_with_its_mark_and_its_threshold(
    strict: bool, threshold: int | None
) -> None:
    raw = CHAT | {"strict_tools": strict}
    if threshold is not None:
        raw["long_prompt_tokens"] = threshold
    [parsed] = catalog.parse_models([raw])
    assert (parsed.strict_tools, parsed.long_prompt_tokens) == (strict, threshold)


@pytest.mark.parametrize("given", [..., None, "true", "false", 1, 0, ""])
def test_a_chat_model_that_does_not_say_its_mark_is_refused(given: object) -> None:
    """No default: nothing is loaded for a model whose config does not say."""
    raw = {key: value for key, value in CHAT.items() if key != "strict_tools"}
    if given is not ...:
        raw["strict_tools"] = given
    with pytest.raises(catalog.CatalogError, match="strict_tools is not set; say true or false"):
        catalog.parse_models([raw])


@pytest.mark.parametrize("threshold", [9_999, 0, -5, "100000", 100000.5, True])
def test_a_threshold_that_is_not_a_whole_number_of_ten_thousand_or_more_is_refused(
    threshold: object,
) -> None:
    with pytest.raises(catalog.CatalogError, match="long_prompt_tokens must be a whole number"):
        catalog.parse_models([CHAT | {"long_prompt_tokens": threshold}])


def test_the_embedding_model_has_no_mark_and_no_threshold() -> None:
    [parsed] = catalog.parse_models([EMBED])
    assert (parsed.strict_tools, parsed.long_prompt_tokens) == (False, None)
    assert catalog.parse_models([EMBED | {"strict_tools": False}])[0].strict_tools is False
    with pytest.raises(catalog.CatalogError, match="sent no tool"):
        catalog.parse_models([EMBED | {"strict_tools": True}])
    with pytest.raises(catalog.CatalogError, match="one price"):
        catalog.parse_models([EMBED | {"long_prompt_tokens": 100_000}])


# --- Loading it (as migrator, against a real PostgreSQL) ------------------------------------------


@pytest.fixture(scope="module")
def own_db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own: these tests load a catalog of their own."""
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


def settings(db: TestDb) -> dict[str, tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return {
            str(row[0]): tuple(row[1:])
            for row in conn.execute(
                "SELECT profile_id, strict_tools, long_prompt_tokens, status FROM assay.ai_models "
                "WHERE profile_id = ANY(%s)",
                ([CHAT["profile_id"], "us.example.new-v1", EMBED["profile_id"]],),
            ).fetchall()
        }


@requires_db
def test_the_seed_stores_both_settings_and_a_second_seed_changes_them(own_db: TestDb) -> None:
    new = CHAT | {
        "name": "Model New",
        "profile_id": "us.example.new-v1",
        "strict_tools": False,
        "long_prompt_tokens": 100_000,
    }
    result = load(own_db, [CHAT, new, EMBED])
    assert sorted(result["inserted"]) == sorted(
        [str(CHAT["profile_id"]), "us.example.new-v1", str(EMBED["profile_id"])]
    )
    assert settings(own_db) == {
        CHAT["profile_id"]: (True, None, "active"),
        "us.example.new-v1": (False, 100_000, "active"),
        EMBED["profile_id"]: (False, None, "active"),
    }
    # Config changed: the mark goes on, and the threshold is taken away. The model the seed
    # does not list is left alone, settings and all (the seed retires no chat model).
    again = load(
        own_db, [{key: value for key, value in new.items() if key != "long_prompt_tokens"}
                 | {"strict_tools": True}]
    )  # fmt: skip
    assert again == {"inserted": [], "updated": ["us.example.new-v1"]}
    assert settings(own_db) == {
        CHAT["profile_id"]: (True, None, "active"),
        "us.example.new-v1": (True, None, "active"),
        EMBED["profile_id"]: (False, None, "active"),
    }


# --- scripts/seed.py ------------------------------------------------------------------------------

CONFIG = [
    {
        "name": "Marked",
        "profileId": "us.example.marked-v1:0",
        "jobs": ["ingest", "query"],
        "priceIn": "1.10",
        "priceOut": "5.50",
        "strictTools": True,
    },
    {
        "name": "Plain",
        "profileId": "us.example.plain-v1",
        "jobs": ["ingest", "query"],
        "priceIn": "0.11",
        "priceOut": "0.55",
        "strictTools": False,
        "longPromptTokens": 100_000,
        # An entry with a threshold gives its two long-prompt prices (owner, 2026-12-13).
        "longPromptPriceIn": "0.55",
        "longPromptPriceOut": "2.75",
    },
]


def test_the_seed_passes_both_settings_on_as_the_loader_takes_them() -> None:
    script = seed()
    models = script.catalog_from_config(CONFIG)
    assert [(m["strict_tools"], m["long_prompt_tokens"]) for m in models] == [
        (True, None),
        (False, 100_000),
    ]
    parsed = catalog.parse_models(models)
    assert [(m.name, m.strict_tools, m.long_prompt_tokens) for m in parsed] == [
        ("Marked", True, None),
        ("Plain", False, 100_000),
    ]


@pytest.mark.parametrize("given", [..., None, "true", 1])
def test_the_seed_stops_on_an_entry_that_does_not_say_its_mark(given: object) -> None:
    script = seed()
    entry = {key: value for key, value in CONFIG[0].items() if key != "strictTools"}
    if given is not ...:
        entry["strictTools"] = given
    with pytest.raises(script.SeedFailed, match="strictTools: true or strictTools: false") as said:
        script.catalog_from_config([entry, CONFIG[1]])
    assert "Marked" in str(said.value) and "Plain" not in str(said.value)


def test_each_model_is_test_called_with_its_own_mark(capsys: pytest.CaptureFixture[str]) -> None:
    """The test call is the request the pipeline will send that model: a strict tool for the
    model whose entry says so, and no `strict` key for the other."""
    script = seed()
    bedrock = FakeBedrock([tool_call()])
    script.check_models(FakeSession(bedrock), script.catalog_from_config(CONFIG))
    marked, plain = bedrock.requests
    assert (marked["modelId"], plain["modelId"]) == (
        "us.example.marked-v1:0",
        "us.example.plain-v1",
    )
    assert marked["toolConfig"]["tools"][0]["toolSpec"]["strict"] is True
    assert "strict" not in plain["toolConfig"]["tools"][0]["toolSpec"]
    for request, strict in ((marked, True), (plain, False)):
        assert request == model.request(
            profile_id=request["modelId"],
            system=script.TEST_SYSTEM,
            text=script.TEST_PROMPT,
            tool=script.TEST_TOOL,
            max_tokens=script.TEST_MAX_TOKENS,
            strict=strict,
        )
        # Nothing about thinking: each model runs with its own default.
        assert set(request) == {"modelId", "system", "messages", "inferenceConfig", "toolConfig"}
    assert capsys.readouterr().out.count("ok") == 2


def test_a_model_with_no_mark_is_never_test_called() -> None:
    script = seed()
    bedrock = FakeBedrock([tool_call()])
    with pytest.raises(script.SeedFailed, match="strictTools is not set"):
        script.check_models(
            FakeSession(bedrock), [{"name": "Unsaid", "profile_id": "us.example.unsaid-v1"}]
        )
    assert bedrock.requests == []


def test_a_plain_model_that_never_calls_the_tool_stops_the_seed_in_its_own_words() -> None:
    script = seed()
    bedrock = FakeBedrock([PROSE])
    with pytest.raises(script.SeedFailed, match="a tool that is not strict and tool choice auto"):
        script.check_models(FakeSession(bedrock), script.catalog_from_config(CONFIG[1:]))
    assert len(bedrock.requests) == 2


# --- scripts/check_extraction_tools.py ------------------------------------------------------------


def test_the_extraction_check_reads_the_models_mark_from_stack_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = extraction_script()
    monkeypatch.setattr(module, "stack_object", lambda key, stack: CONFIG)
    assert module.model_strict("any/stack", "us.example.marked-v1:0") is True
    assert module.model_strict("any/stack", "us.example.plain-v1") is False
    unsaid = [{key: value for key, value in CONFIG[0].items() if key != "strictTools"}]
    monkeypatch.setattr(module, "stack_object", lambda key, stack: unsaid)
    for profile in ("us.example.marked-v1:0", "us.example.not-there-v1"):
        with pytest.raises(ValueError, match="strictTools: true or false"):
            module.model_strict("any/stack", profile)


def test_the_extraction_check_sends_no_call_before_the_mark_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = extraction_script()
    monkeypatch.setattr(module, "STRICT_TOOLS", None)
    with pytest.raises(ValueError, match="strictTools was not read"):
        module.strict_tools()
    for value in (True, False):
        monkeypatch.setattr(module, "STRICT_TOOLS", value)
        assert module.strict_tools() is value
    assert module.__file__ is not None
    source = Path(module.__file__).read_text(encoding="utf-8")
    # Every Converse call of the script carries the model's own mark; `main` reads it.
    assert source.count("bedrock.converse(") == source.count("strict=strict_tools(),") == 4
    assert "STRICT_TOOLS = model_strict(args.stack, profile_id)" in source
