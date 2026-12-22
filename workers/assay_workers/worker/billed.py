"""The worker's own count of what it was billed (the catalog deploy; owner, 2026-12-04).

One line of numbers for each call the worker was billed for: a model call, an embedding, a
Textract page. It is written where the call's usage row is written, just before the row, so a
call whose row is then refused or cannot be sent is still counted. A metric filter on the
worker's log group adds up `cost`, and one alarm watches that sum over 24 hours
(`assay_infra.pipeline`: `BILLED_CALL_LINES`, `BILLED_CALL_COST`).

The line holds a service, an operation, a step and a cost in US dollars: no content, and no
tenant or document. The cost is written as a plain JSON number (`logs.Number`).
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal

from assay_workers.worker.logs import Number

log = logging.getLogger("assay.worker")

# The message a metric filter matches. Change it with the filter (a test holds the two).
BILLED_CALL = "billed call"
# The most a call's duration is recorded as: the column is a whole number of milliseconds.
MAX_DURATION_MS = 2_000_000_000


def elapsed_ms(started: float) -> int:
    """Whole milliseconds since `started` (a `time.monotonic()` reading): how long a billed
    call took, as its caller measured it, the client's own retries and waits included
    (owner, 2026-12-20; `ai_usage.duration_ms`, migration 0031). Never negative, and it
    fits its column."""
    return max(0, min(MAX_DURATION_MS, int((time.monotonic() - started) * 1000)))


def billed_call(*, service: str, operation: str, step: str, cost: Decimal) -> None:
    """Say that a call was billed, and what it cost at the configured prices."""
    log.info(
        BILLED_CALL,
        extra={"service": service, "operation": operation, "step": step, "cost": Number(cost)},
    )
