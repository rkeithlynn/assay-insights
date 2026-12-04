"""What a search for a planted value leaves out of a log record, and nothing else (owner,
2026-12-04)."""

from __future__ import annotations

import logging

import pytest

from tests.unit.ids_and_times import (
    LOGGINGS_OWN_NUMBERS,
    outside_ids_and_times,
    set_by_the_application,
)


def record(message: str, *args: object, **extra: object) -> logging.LogRecord:
    made = logging.getLogger("a test").makeRecord(
        "a test", logging.INFO, "file.py", 1, message, args, None, extra=extra
    )
    # As if logging's own numbers held the four digits by chance.
    made.created = 1796394329.4329
    made.msecs = 432.9
    made.relativeCreated = 14329.4329
    made.thread = 4329
    made.process = 43290
    return made


def searched(made: logging.LogRecord) -> str:
    return outside_ids_and_times(repr(set_by_the_application(made)))


def test_loggings_own_five_numbers_are_left_out_and_they_are_exactly_these() -> None:
    assert LOGGINGS_OWN_NUMBERS == ("created", "msecs", "relativeCreated", "thread", "process")
    made = record("fields extracted")
    assert "4329" in repr(made.__dict__)
    assert "4329" not in searched(made)
    assert set(made.__dict__) - set(set_by_the_application(made)) == set(LOGGINGS_OWN_NUMBERS)
    # The record itself is not changed.
    assert made.thread == 4329


def test_everything_the_application_sets_is_still_searched() -> None:
    assert "4329" in searched(record("a value ending 4329"))
    assert "4329" in searched(record("a value ending %s", "4329"))
    assert "4329" in searched(record("a value ending %(last)s", {"last": "4329"}))
    assert "4329" in searched(record("fields extracted", last_four="4329"))
    assert "4329" in searched(record("fields extracted", fields={"applicant_ssn": 4329}))
    # Logging's other fields are searched too: only the five numbers are left out.
    made = record("fields extracted")
    made.lineno = 4329
    assert "4329" in searched(made)
    made = record("fields extracted")
    made.threadName = "worker-4329"
    assert "4329" in searched(made)


@pytest.mark.parametrize("name", LOGGINGS_OWN_NUMBERS)
@pytest.mark.parametrize("value", ["4329", None, True, [4329]])
def test_a_field_that_is_left_out_must_be_a_number(name: str, value: object) -> None:
    made = record("fields extracted")
    setattr(made, name, value)
    with pytest.raises(AssertionError):
        set_by_the_application(made)


def test_a_record_without_one_of_the_five_is_not_passed_over() -> None:
    made = record("fields extracted")
    del made.__dict__["thread"]
    with pytest.raises(KeyError):
        set_by_the_application(made)
