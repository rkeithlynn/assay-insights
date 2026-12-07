"""Structured JSON logs on stdout, which the awslogs driver sends to CloudWatch.

The level is in `level`, as in the Lambda functions' logs, so the same metric filter
(`{ $.level = "ERROR" }`) raises the worker's alarm. An exception is logged by its type
only, never its message or traceback: a message can quote what a library was handed.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
import sys
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

# Attributes every LogRecord has; anything else was passed through `extra=`.
_STANDARD = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


@dataclass(frozen=True)
class Number:
    """A number a log line carries as a JSON number, in plain decimal digits: `0.000012`,
    never `1.2e-05` and never a string. For a value a metric filter reads from the line
    (a billed call's cost)."""

    value: Decimal

    def __post_init__(self) -> None:
        if not self.value.is_finite():
            raise ValueError("a logged number must be finite")

    def __str__(self) -> str:
        return format(self.value, "f")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # A `Number` is written by its digits, after everything else is encoded: its place
        # is held by a value made for this one line, which nothing else in it can be.
        numbers: dict[str, str] = {}
        for key, value in vars(record).items():
            if key in _STANDARD:
                continue
            if isinstance(value, Number):
                held = secrets.token_hex(16)
                numbers[held] = str(value)
                value = held
            entry[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            entry["error_type"] = record.exc_info[0].__name__
        line = json.dumps(entry, default=str)
        for held, digits in numbers.items():
            line = line.replace(f'"{held}"', digits)
        return line


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    # botocore logs request details at DEBUG; keep it and its friends at WARNING.
    for noisy in ("boto3", "botocore", "urllib3", "sqlalchemy"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
