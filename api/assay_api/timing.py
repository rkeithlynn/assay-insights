"""How long a step of a request took, as whole milliseconds (owner, 2026-12-19).

Numbers only: nothing here sees a question, a document or a name. The clock is the
process's own monotonic one, so a change of the machine's time cannot make a duration
negative or wrong.
"""

from __future__ import annotations

import time

# What a database integer column holds: about 24 days. A longer duration is recorded as this.
MAX_MS = 2_147_483_647


def clock() -> float:
    """Now, in seconds, on a clock that only goes forward."""
    return time.perf_counter()


def ms(seconds: float) -> int:
    """A duration as whole milliseconds: never negative, never over `MAX_MS`."""
    return max(0, min(MAX_MS, round(seconds * 1000)))


def since(started: float) -> int:
    """The milliseconds from `started` (a reading of `clock`) to now."""
    return ms(clock() - started)
