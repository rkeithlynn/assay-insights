"""A worker call reported above its model's long-prompt threshold is costed at the model's
long-prompt prices (owner, 2026-12-13). Pure code."""

from __future__ import annotations

from decimal import Decimal

import pytest

from assay_workers.worker import model


def reply(tokens_in: int, tokens_out: int) -> model.Reply:
    return model.Reply(
        stop_reason="tool_use",
        calls=(),
        other_calls=0,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        request_id=None,
    )


PLAIN = model.WorkerModel("m", "us.example.plain", Decimal("1.10"), Decimal("5.50"), True)
LONG = model.WorkerModel(
    "m",
    "us.example.long",
    Decimal("0.11"),
    Decimal("0.55"),
    False,
    long_prompt_tokens=100_000,
    long_price_in=Decimal("0.55"),
    long_price_out=Decimal("2.75"),
)
UNPRICED = model.WorkerModel(
    "m", "us.example.unpriced", Decimal("0.11"), Decimal("0.55"), False, long_prompt_tokens=100_000
)


def test_at_the_threshold_the_ordinary_prices_and_above_it_the_long_prompt_prices() -> None:
    assert model.prices(100_000, LONG) == (Decimal("0.11"), Decimal("0.55"))
    assert model.prices(100_001, LONG) == (Decimal("0.55"), Decimal("2.75"))
    # 100,000 x 0.11 + 1,000 x 0.55; then 100,001 x 0.55 + 1,000 x 2.75, rounded up.
    assert model.cost(reply(100_000, 1_000), LONG) == Decimal("0.011550")
    assert model.cost(reply(100_001, 1_000), LONG) == Decimal("0.057751")


@pytest.mark.parametrize("tokens", [0, 1, 99_999, 100_001, 5_000_000])
def test_a_model_with_one_price_or_no_long_prompt_prices_keeps_its_prices(tokens: int) -> None:
    assert model.prices(tokens, PLAIN) == (Decimal("1.10"), Decimal("5.50"))
    assert model.prices(tokens, UNPRICED) == (Decimal("0.11"), Decimal("0.55"))


def test_a_cost_is_never_below_what_the_prices_give() -> None:
    # One token over, one token out: rounded up to the sixth place.
    assert model.cost(reply(100_001, 1), LONG) == Decimal("0.055004")
