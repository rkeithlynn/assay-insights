"""Document types, the demo slice (owner, 2026-12-07; head 2; migration 0026).

A tenant admin defines a document type: a code, a title, a few title hints, and the fields a
document of that type is expected to have, each optional unless marked required. The admin
assigns a type to a document (a suggestion by title match, in code, is offered; no model is
asked). A type may list reasons for review that it ignores.

What the worker does with a document's type, at its last step (`embed`):

- a required field that no stored field matches by name is a reason for review of its own,
  `required_field_missing`;
- a reason for review the type ignores no longer sends the document to review; it is still
  recorded, as `ignored`, in the step's event, and shown.

**The platform's ceiling** (BUILD_SPEC.md section 14): only the reasons in `IGNORABLE` may
ever be ignored, and every reason in `NEVER_IGNORED` never is. Both lists are held in the
database too (`ck_document_type_reasons_reason`), so no route and no session can store
another. A missing required field cannot be ignored: the field is made optional instead.

Everything here is the tenant's own data and wording (titles, hints, field names). It never
goes into an instruction, an event or an audit row a master role reads: codes and IDs only.
"""

from __future__ import annotations

import re

# The reason for review a missing required field records (owner, 2026-12-07).
REQUIRED_FIELD_MISSING = "required_field_missing"

# The reasons a type may ignore (BUILD_SPEC.md section 14: `signature_unchecked`,
# `signing_times_disagree`, `low_split_confidence`, a field not grounded, `another_label`,
# `role_term_differs`, `value_beside_a_blank`), by the codes the pipeline records them under.
IGNORABLE: tuple[str, ...] = (
    "signature_unchecked",
    "signing_times_disagree",
    "low_split_confidence",
    "ungrounded_value",
    "value_under_another_label",
    "role_term_differs",
    "value_beside_a_blank",
)

# Never ignored, whatever a type says: the system did not finish its own work, the parts do
# not belong together, or the PDF changed after signing (BUILD_SPEC.md section 14). A scan
# hold is no reason for review: such a document never reaches the last step.
NEVER_IGNORED: tuple[str, ...] = (
    "signature_modified",
    "envelope_ids_disagree",
    "signers_disagree",
    "no_text",
    "pages_unread",
    "validation_failed",
    "extraction_incomplete",
    "page_text_truncated",
    "supporting_file_hash_mismatch",
    REQUIRED_FIELD_MISSING,
)

# The kinds a field may be (the pipeline's value kinds).
FIELD_KINDS: tuple[str, ...] = ("text", "date", "amount", "number", "code", "percent")

# Limits (the plan's, for the demo).
CODE_PATTERN = re.compile(r"^[A-Z0-9]{1,10}$")
TITLE_MAX = 80
HINT_MIN, HINT_MAX = 2, 80
HINTS_MAX = 5
FIELD_NAME_MAX = 60
FIELD_HINT_MAX = 120
FIELDS_MAX = 40
TYPES_MAX = 50
# Letters, digits, spaces and a few marks, on one line: a tenant's wording, never markup.
TEXT_PATTERN = re.compile(r"^[A-Za-z0-9 \-'&.,/()]+$")


def words(value: str) -> tuple[str, ...]:
    """A name's words, case-folded, with everything that is not a letter or a digit a
    space: "Loan amount", "loan_amount" and "LOAN-AMOUNT" read alike."""
    return tuple(re.sub(r"[^0-9a-z]+", " ", value.casefold()).split())


def matches(required: str, stored: str) -> bool:
    """A stored field's name or label holds every word of a required field's name, in any
    order. Code matching only: no model is asked (owner, 2026-12-07)."""
    want = words(required)
    have = set(words(stored))
    return bool(want) and all(word in have for word in want)


def missing(required: list[str] | tuple[str, ...], stored: set[str] | frozenset[str]) -> list[str]:
    """The required fields that no stored name or label matches, in the type's order."""
    return [name for name in required if not any(matches(name, s) for s in stored)]


def ignored(review: set[str], ignore: list[str] | tuple[str, ...]) -> set[str]:
    """The reasons of `review` that the type ignores and that may be ignored at all. A reason
    on the never list stays, whatever was stored."""
    allowed = set(IGNORABLE) - set(NEVER_IGNORED)
    return {reason for reason in review if reason in ignore and reason in allowed}


def suggestion_score(hints: list[str] | tuple[str, ...], title: str, seen: list[str]) -> int:
    """How well a type's title and hints match what a document shows (its form titles and
    its file name): the number of hints, and the title itself, whose words are all among
    the words of one of `seen`. Code matching only."""
    phrases = [title, *hints]
    found = 0
    for phrase in phrases:
        want = words(phrase)
        if want and any(all(w in set(words(s)) for w in want) for s in seen):
            found += 1
    return found
