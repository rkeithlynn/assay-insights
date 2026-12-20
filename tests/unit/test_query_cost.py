"""The Ask path's ceiling in bytes, its costing and the worst case the cap per question is
judged by (owner, 2026-12-13). Pure code: no database, no model.

A token is never shorter than a byte, so a request of at most `ceiling_bytes` has at most
that many prompt tokens; a call's worst case is its bytes as tokens, the request's own
overhead and its whole output cap, at the catalog's prices."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

from assay_api import query
from assay_workers.worker import ask as worker_ask
from assay_workers.worker import budget as worker_budget

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAIN = query.QueryModel(
    model_id="m", profile_id="us.example.plain", price_in=Decimal("5.50"),
    price_out=Decimal("27.50"), strict_tools=True,
)  # fmt: skip
LONG = query.QueryModel(
    model_id="m", profile_id="us.example.long", price_in=Decimal("0.11"),
    price_out=Decimal("0.55"), strict_tools=False, long_prompt_tokens=100_000,
    long_price_in=Decimal("0.55"), long_price_out=Decimal("2.75"),
)  # fmt: skip


def sent_bytes(arguments: dict[str, Any]) -> int:
    """The bytes of a request as it is sent: the instructions, the tool and the message."""
    spec = arguments["toolConfig"]["tools"][0]["toolSpec"]
    schema = json.dumps(spec["inputSchema"]["json"], separators=(",", ":"))
    parts = [
        arguments["system"][0]["text"],
        spec["name"],
        spec["description"],
        schema,
        arguments["messages"][0]["content"][0]["text"],
    ]
    return sum(len(part.encode("utf-8")) for part in parts)


def test_the_two_shares_are_the_workers_own() -> None:
    assert query.LONG_PROMPT_SHARE_PERCENT == worker_ask.LONG_PROMPT_SHARE_PERCENT
    assert query.REQUEST_OVERHEAD_TOKENS == worker_budget.REQUEST_OVERHEAD_TOKENS


def test_a_model_with_one_price_has_the_general_ceiling() -> None:
    assert query.ceiling_bytes(PLAIN) == query.MAX_REQUEST_BYTES == 128_000


def test_a_model_with_a_threshold_is_held_under_it() -> None:
    ceiling = query.ceiling_bytes(LONG)
    assert ceiling == 100_000 * 90 // 100 - 2048 == 87_952
    # Every byte a token, and the request's own overhead: still under the threshold.
    assert ceiling + query.REQUEST_OVERHEAD_TOKENS < 100_000
    # A threshold far above the general ceiling does not raise it.
    high = query.QueryModel("m", "us.example.high", Decimal(1), Decimal(1), True, 2_000_000)
    assert query.ceiling_bytes(high) == query.MAX_REQUEST_BYTES


@pytest.mark.parametrize("data", ["", "plain text " * 50, "ünïcödé ✓ " * 400])
def test_the_size_counted_is_the_size_sent(data: str) -> None:
    question = "What is the loan amount — and who signed?"
    arguments = query.request(profile_id="p", strict=False, question=question, data=data)
    assert query.request_bytes(question, data) == sent_bytes(arguments)


@pytest.mark.parametrize("model", [PLAIN, LONG])
def test_data_is_cut_at_a_whole_character_to_fit_the_ceiling(model: query.QueryModel) -> None:
    question = "Q?" * 100
    data = "é✓a" * 100_000  # two, three and one bytes: a cut can fall inside a character
    fitted = query.fitted(model, question, data)
    assert data.startswith(fitted) and fitted != data
    size = query.request_bytes(question, fitted)
    assert query.ceiling_bytes(model) - 3 <= size <= query.ceiling_bytes(model)
    arguments = query.request(profile_id="p", strict=False, question=question, data=fitted)
    assert sent_bytes(arguments) <= query.ceiling_bytes(model)
    # Data that fits is left as it is.
    assert query.fitted(model, question, "short") == "short"


def test_a_ceiling_with_no_room_for_data_is_said_so() -> None:
    tiny = query.QueryModel("m", "us.example.tiny", Decimal(1), Decimal(1), True, 10_000)
    assert query.ceiling_bytes(tiny) == 9000 - 2048
    with pytest.raises(query.NoRoomForData):
        query.fitted(tiny, "Q" * 6000, "data")


def test_a_call_above_the_threshold_is_costed_at_the_long_prompt_prices() -> None:
    at = query.call_cost(LONG, 100_000, 1_000)
    above = query.call_cost(LONG, 100_001, 1_000)
    assert at == Decimal("0.011550")  # 100,000 x 0.11 + 1,000 x 0.55, per million
    assert above == Decimal("0.057751")  # 100,001 x 0.55 + 1,000 x 2.75, rounded up
    assert query.call_prices(LONG, 100_000) == (Decimal("0.11"), Decimal("0.55"))
    assert query.call_prices(LONG, 100_001) == (Decimal("0.55"), Decimal("2.75"))


def test_a_model_with_no_long_prompt_prices_keeps_its_one_price() -> None:
    unpriced = query.QueryModel("m", "us.example.u", Decimal(2), Decimal(10), True, 100_000)
    assert query.call_prices(unpriced, 500_000) == (Decimal(2), Decimal(10))
    assert query.call_prices(PLAIN, 500_000) == (Decimal("5.50"), Decimal("27.50"))


@pytest.mark.parametrize("model", [PLAIN, LONG])
def test_the_worst_case_is_never_below_what_a_call_inside_it_costs(
    model: query.QueryModel,
) -> None:
    for size in (0, 1, 5_000, query.ceiling_bytes(model)):
        worst = query.worst_case(model, size)
        for tokens_in in (0, size // 4, size, size + query.REQUEST_OVERHEAD_TOKENS):
            for tokens_out in (0, 100, query.MAX_OUTPUT_TOKENS):
                assert query.call_cost(model, tokens_in, tokens_out) <= worst


def test_the_worst_case_at_the_ceiling_in_numbers() -> None:
    # (128,000 + 2,048) x 5.50 + 2,048 x 27.50, per million.
    assert query.worst_case(PLAIN, query.ceiling_bytes(PLAIN)) == Decimal("0.771584")
    # (87,952 + 2,048) x 0.11 + 2,048 x 0.55: the ordinary prices, under the threshold.
    assert query.worst_case(LONG, query.ceiling_bytes(LONG)) == Decimal("0.011027")


def test_the_embeddings_worst_case_counts_every_byte_a_token() -> None:
    assert query.embedding_worst_case("é" * 1000, Decimal("0.02")) == Decimal("0.000040")


def test_no_model_of_the_dev_stack_is_refused_outright_at_the_stacks_cap() -> None:
    """One call at each catalog model's ceiling, with the largest question's embedding, costs
    less than the stack's cap: the cap refuses no model of today's catalog. It is there for a
    dearer model or a larger ceiling."""
    config = yaml.safe_load((REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8"))[
        "config"
    ]
    cap = Decimal(config["assay-platform:questionCostCap"])
    embed = query.embedding_worst_case(
        "\U0001f600" * query.MAX_QUESTION_CHARS,
        Decimal(config["assay-platform:embeddingModel"]["priceIn"]),
    )
    worst: dict[str, Decimal] = {}
    for entry in config["assay-platform:aiModels"]:
        if "query" not in entry["jobs"]:
            continue
        model = query.QueryModel(
            model_id=None,
            profile_id=entry["profileId"],
            price_in=Decimal(entry["priceIn"]),
            price_out=Decimal(entry["priceOut"]),
            strict_tools=entry["strictTools"],
            long_prompt_tokens=entry.get("longPromptTokens"),
            long_price_in=Decimal(entry["longPromptPriceIn"])
            if "longPromptPriceIn" in entry
            else None,
            long_price_out=(
                Decimal(entry["longPromptPriceOut"]) if "longPromptPriceOut" in entry else None
            ),
        )
        worst[entry["name"]] = embed + query.worst_case(model, query.ceiling_bytes(model))
    assert len(worst) == 5
    assert all(amount <= cap for amount in worst.values()), worst
    # The dearest is under the cap by about a fifth: two full tries of it would not be.
    assert Decimal("0.75") < max(worst.values()) < Decimal("0.80")
