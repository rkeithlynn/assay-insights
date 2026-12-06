"""Values a model returned, on their way to the database (question B, 2026-11-29).

Every value is checked and typed in code before it is sent, so that the database never has a
reason to refuse one, and so never a reason to quote one in its own error log. A text value
loses its control characters (PostgreSQL's JSON type refuses a NUL), has its spacing
collapsed and is cut at its limit. A sensitive value is cut to its last four characters
(question A): the whole value is kept only in the tenant's fields object.
"""

from __future__ import annotations

import json
import re
import unicodedata

MASK_KEPT = 4
_NOT_ALNUM = re.compile(r"[^0-9A-Za-z]")

# A reason for review: a value a model returned was left out in code, because it was not
# what its column holds or nothing was left of it once cleaned (owner, 2026-11-29).
VALUE_DROPPED = "value_dropped"


def clean(value: str, limit: int) -> str | None:
    """Plain text for a text column: no control characters, spacing collapsed, cut at the
    column's limit. None for nothing."""
    kept = "".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in value)
    text = " ".join(kept.split())[:limit]
    return text or None


def json_text(value: str) -> str:
    """A string as the JSON a `jsonb` column takes."""
    return json.dumps(value)


def masked(value: str) -> str:
    """The last four letters and digits of a sensitive value, and nothing of a value too
    short for that to hide anything."""
    plain = _NOT_ALNUM.sub("", value)
    return plain[-MASK_KEPT:] if len(plain) > MASK_KEPT else ""
