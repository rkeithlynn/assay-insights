"""The cost cap per attempt (owner, 2026-11-28 and question C, 2026-11-29).

One platform value in stack config (`attemptCostCap`, US dollars), counting Textract and
Bedrock together. Before each call the task **reserves that call's worst case** and does not
send it if the total would pass the cap. When the call has returned, the reservation is
replaced by what the call was billed. So the total never passes the cap, whatever a document
makes a model say: the recorded worst case is the cap, and nothing overshoots.

- A Textract page's worst case is its price: one page, one unit.
- A model call's worst case is its whole input counted by its size in bytes (a token is never
  shorter than a byte) and its output cap, at the catalog's prices.

A call that was billed more than was reserved for it would mean the worst case is not one:
`settle` says so at ERROR, which raises the worker's alarm. No test has seen it; a test holds
the arithmetic (`tests/unit/test_worker_budget.py`).

The total is kept in the task's memory. A task repeated for the same attempt starts from
zero; that is rare (the state machine starts an attempt's task once), and each task's own
spend is still bounded by the cap.
"""

from __future__ import annotations

import logging
import threading
from decimal import ROUND_UP, Decimal

log = logging.getLogger("assay.worker")

# The document's code when the cap stops it (during Textract, or while splitting).
ATTEMPT_COST_CAP = "attempt_cost_cap"
COST_PLACES = Decimal("0.000001")
TOKENS_PER_PRICE = 1_000_000
# What a request adds to its text before the model sees it: the tool-use preamble and the
# message framing. Counted in every reservation, generously.
REQUEST_OVERHEAD_TOKENS = 2_048
UNDER_RESERVED = "a call was billed more than was reserved for it"


class CostCapReached(Exception):
    """The next call's worst case would take the attempt past its cap. It is not sent."""

    error_type = "AttemptCostCap"


def worst_case(
    *, input_bytes: int, max_output_tokens: int, price_in: Decimal, price_out: Decimal
) -> Decimal:
    """The most a model call can cost: every byte of its input a token, and all of its
    output cap used. Rounded up to the sixth place, as a call's cost is."""
    tokens_in = input_bytes + REQUEST_OVERHEAD_TOKENS
    dollars = (
        Decimal(tokens_in) * price_in + Decimal(max_output_tokens) * price_out
    ) / TOKENS_PER_PRICE
    return dollars.quantize(COST_PLACES, rounding=ROUND_UP)


class Budget:
    """One attempt's spend against the cap. Safe to use from the task's call threads."""

    def __init__(self, cap: Decimal) -> None:
        if not cap.is_finite() or cap <= 0:
            raise ValueError("the cost cap must be above zero")
        self._cap = cap
        self._lock = threading.Lock()
        self._spent = Decimal(0)
        self._held = Decimal(0)

    @property
    def cap(self) -> Decimal:
        return self._cap

    @property
    def spent(self) -> Decimal:
        """What the calls that have returned were billed."""
        with self._lock:
            return self._spent

    @property
    def committed(self) -> Decimal:
        """What was billed, and the worst case of every call still under way."""
        with self._lock:
            return self._spent + self._held

    def reserve(self, worst: Decimal) -> Decimal:
        """Hold a call's worst case, or raise `CostCapReached` and hold nothing."""
        if worst < 0:
            raise ValueError("a worst case is zero or more")
        with self._lock:
            if self._spent + self._held + worst > self._cap:
                raise CostCapReached
            self._held += worst
        return worst

    def settle(self, worst: Decimal, actual: Decimal) -> None:
        """The call returned and was billed `actual`: its reservation becomes that."""
        with self._lock:
            self._held -= worst
            self._spent += actual
        if actual > worst:
            # Numbers only. This would mean a worst case that is not one.
            log.error(UNDER_RESERVED, extra={"reserved": str(worst), "billed": str(actual)})

    def release(self, worst: Decimal) -> None:
        """The call was not billed (it was refused, or never answered)."""
        self.settle(worst, Decimal(0))
