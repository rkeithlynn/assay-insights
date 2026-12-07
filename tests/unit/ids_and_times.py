"""A response's or a log record's text with every ID and every time taken out (owner,
2026-12-04).

A test that plants a made-up number and looks for its last four digits anywhere in some text
meets random digits there too: IDs and times. Four of them can read like anything, by
chance. So the four digits are looked for outside IDs and times, **and each ID and time
that is skipped must read as one**: nothing else is left out of the search.

Moved here unchanged from `test_api_stage3b.py` (e0fe26a), so that the worker's test of
sensitive values can use the same helper.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import uuid

# An ID and a time, as the API writes them: random digits, where four of them can read like
# anything.
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?")


def outside_ids_and_times(text: str) -> str:
    """`text` with every ID and every time taken out (owner, 2026-12-04). Each one that is
    skipped must read as an ID or as a time: nothing else is left out of the search."""
    for found in _ID.findall(text):
        assert str(uuid.UUID(found)) == found.lower(), found
    for found in _TIME.findall(text):
        moment = dt.datetime.fromisoformat(found.replace(" ", "T"))
        assert 2020 <= moment.year <= 2100, found
    return _TIME.sub(" ", _ID.sub(" ", text))


# What logging itself puts into every record as a number: when it was made (seconds, about
# seventeen digits), the same as milliseconds, and the thread's and the process's IDs. Random
# digits again.
LOGGINGS_OWN_NUMBERS = ("created", "msecs", "relativeCreated", "thread", "process")


def set_by_the_application(record: logging.LogRecord) -> dict[str, object]:
    """A log record's fields without logging's own five numbers (owner, 2026-12-04). Each one
    left out must be a number. Everything the application sets stays: the message, its
    arguments and every extra field."""
    fields = dict(record.__dict__)
    for name in LOGGINGS_OWN_NUMBERS:
        value = fields.pop(name)
        assert isinstance(value, int | float) and not isinstance(value, bool), (name, value)
    return fields
