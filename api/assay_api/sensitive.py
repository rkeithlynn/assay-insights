"""A whole sensitive number is never shown: an account, card, Social Security or identity
document number is cut to its last four, by its shape.

Shared by what shows a document's words to a person outside its own pane: Contract
Analysis and the Envelope summary. Plain code: nothing here knows either.
"""

from __future__ import annotations

import re

BULLETS = "\u2022\u2022\u2022\u2022 "
MASK_KEPT = 4

_SENSITIVE = re.compile(
    r"(?<![\w.,/-])(?:"
    # A Social Security number as it is written.
    r"\d{3}[- ]\d{2}[- ]\d{4}"
    # A card number in groups.
    r"|(?:\d{4}[- ]){2,4}\d{1,4}"
    # Nine digits or more in one run: an account, routing or card number.
    r"|\d{9,}"
    # Letters then seven digits or more: an identity document's number.
    r"|[A-Za-z]{1,3}-?\d{7,}"
    r")(?![\w/-]|[.,]\d)"
)
_ALNUM = re.compile(r"[^A-Za-z0-9]")


def masked(text: str) -> str:
    """`text` with every number that has a sensitive number's shape cut to its last four."""

    def last_four(match: re.Match[str]) -> str:
        plain = _ALNUM.sub("", match[0])
        return BULLETS + plain[-MASK_KEPT:]

    return _SENSITIVE.sub(last_four, text)


def has_whole_sensitive_number(text: str) -> bool:
    return _SENSITIVE.search(text) is not None
