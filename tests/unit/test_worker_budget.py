"""The cost cap per attempt (stage 3b; owner, 2026-11-28, and question C)."""

from __future__ import annotations

import logging
import random
import threading
from decimal import Decimal

import pytest

from assay_workers.worker import model
from assay_workers.worker.budget import (
    REQUEST_OVERHEAD_TOKENS,
    UNDER_RESERVED,
    Budget,
    CostCapReached,
    worst_case,
)
from assay_workers.worker.model import Reply, WorkerModel

CHEAP = WorkerModel(
    model_id=None,
    profile_id="us.test",
    price_in=Decimal("1.00"),
    price_out=Decimal("5.00"),
    strict_tools=True,
)
DEAR = WorkerModel(
    model_id=None,
    profile_id="us.test",
    price_in=Decimal("15.00"),
    price_out=Decimal("75.00"),
    strict_tools=True,
)


def reply(tokens_in: int, tokens_out: int) -> Reply:
    return Reply(
        stop_reason="tool_use",
        calls=({},),
        other_calls=0,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        request_id=None,
    )


def test_nothing_is_sent_that_would_pass_the_cap() -> None:
    budget = Budget(Decimal("3"))
    first = budget.reserve(Decimal("2"))
    with pytest.raises(CostCapReached):
        budget.reserve(Decimal("1.000001"))
    # The refusal held nothing.
    assert budget.committed == Decimal("2")
    # Exactly up to the cap is allowed: the cap is the most, not one cent less.
    second = budget.reserve(Decimal("1"))
    assert budget.committed == Decimal("3") and budget.spent == Decimal("0")
    budget.settle(first, Decimal("0.40"))
    budget.release(second)
    assert budget.spent == Decimal("0.40") == budget.committed


def test_a_reservation_becomes_what_was_billed() -> None:
    budget = Budget(Decimal("1"))
    held = budget.reserve(Decimal("0.90"))
    budget.settle(held, Decimal("0.10"))
    # The room the worst case had held is free again.
    budget.reserve(Decimal("0.90"))
    with pytest.raises(CostCapReached):
        budget.reserve(Decimal("0.01"))


def test_the_recorded_total_never_passes_the_cap_whatever_the_calls_cost() -> None:
    """Many calls from several threads, each billed anything up to its worst case: what was
    billed and what is held never exceed the cap at any moment."""
    cap = Decimal("3")
    budget = Budget(cap)
    seen: list[Decimal] = []
    rng = random.Random(11)  # noqa: S311  (a repeatable sequence, not a secret)
    sizes = [Decimal(rng.randint(1, 60)) / 100 for _ in range(400)]

    def worker(chunk: list[Decimal]) -> None:
        for worst in chunk:
            try:
                held = budget.reserve(worst)
            except CostCapReached:
                continue
            seen.append(budget.committed)
            budget.settle(held, worst * Decimal(rng.randint(0, 100)) / 100)
            seen.append(budget.committed)

    threads = [threading.Thread(target=worker, args=(sizes[i::4],)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert seen and max(seen) <= cap
    assert budget.spent <= cap


@pytest.mark.parametrize("wm", [CHEAP, DEAR], ids=["cheap", "dear"])
def test_a_reservation_is_never_below_what_is_billed(wm: WorkerModel) -> None:
    """Question C's owed test. A call is billed for its input tokens and its output tokens. A
    token is never shorter than a byte, and Bedrock never returns more output than the cap
    the request set, so the worst case reserved (every byte a token, the request's overhead,
    the whole output cap) is at least the cost of any reply the call can get."""
    rng = random.Random(7)  # noqa: S311  (a repeatable sequence, not a secret)
    for _ in range(2000):
        input_bytes = rng.randint(1, 500_000)
        max_out = rng.choice([200, 4096, 8192])
        worst = worst_case(
            input_bytes=input_bytes,
            max_output_tokens=max_out,
            price_in=wm.price_in,
            price_out=wm.price_out,
        )
        # The most tokens such a call can be billed for.
        most = reply(input_bytes + REQUEST_OVERHEAD_TOKENS, max_out)
        assert worst >= model.cost(most, wm)
        # And a typical one: about four bytes a token.
        usual = reply(input_bytes // 4 + rng.randint(300, 800), rng.randint(1, max_out))
        assert worst >= model.cost(usual, wm)


def test_the_worst_case_is_rounded_up_like_a_cost() -> None:
    # (1 + 2048) tokens in at 1.10 and 1 out at 5.50, per million: 0.0000022594 thousand.
    assert worst_case(
        input_bytes=1, max_output_tokens=1, price_in=Decimal("1.10"), price_out=Decimal("5.50")
    ) == Decimal("0.002260")
    assert worst_case(
        input_bytes=120_000,
        max_output_tokens=4096,
        price_in=Decimal("1.00"),
        price_out=Decimal("5.00"),
    ) == Decimal("0.142528")


def test_a_call_billed_more_than_was_reserved_is_reported_loudly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """It would mean a worst case that is not one. Numbers only in the line."""
    budget = Budget(Decimal("3"))
    held = budget.reserve(Decimal("0.10"))
    with caplog.at_level(logging.ERROR, logger="assay.worker"):
        budget.settle(held, Decimal("0.25"))
    [record] = [r for r in caplog.records if r.getMessage() == UNDER_RESERVED]
    assert record.levelno == logging.ERROR
    assert (record.reserved, record.billed) == ("0.10", "0.25")  # type: ignore[attr-defined]
    assert budget.spent == Decimal("0.25")


@pytest.mark.parametrize("cap", ["0", "-1", "NaN", "Infinity"])
def test_a_cap_must_be_a_real_amount_above_zero(cap: str) -> None:
    with pytest.raises(ValueError, match="above zero"):
        Budget(Decimal(cap))
