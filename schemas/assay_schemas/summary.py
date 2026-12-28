"""The Envelope summary's own lists (owner, 2026-12-27): its topics, its tool, the words
it may not use, and its record.

**"Summary" means the Envelope summary and nothing else.** It is what a signer would be
shown before signing: what the envelope says, in plain words. It states what the envelope
says and gives no advice.

**It shares nothing with Contract Analysis** (`assay_schemas.analysis`): not a code, not a
sentence, not a class. That module is internal commentary for risk, compliance and
underwriting; this one is text for a signer. Neither imports the other, and a test holds it.

- **A summary is a list of statements under fixed topics.** A topic is a code; its heading
  is code's own words (`HEADINGS`), the same for every tenant and every model.
- **Every statement is grounded**: it gives one to three places (a document by its label in
  the data, a page, words quoted from that page), and code checks each
  (`assay_api.summary.judged`).
- **The record** (`SummaryRecord`) holds numbers and fixed codes: how many statements were
  given, how many are shown under each topic, and why each other one is not shown. No word
  of a statement and no word of a document.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from assay_schemas.extraction import strict_schema

# Raised with any change to the instructions, the tool, the topics, the words a statement
# may not use, or a rule that decides whether a statement is shown.
WORDING_VERSION = 3

# --- Topics ---------------------------------------------------------------------------------

Topic = Literal[
    "parties",
    "agreement",
    "payments",
    "costs",
    "dates",
    "duties",
    "signing",
    "other",
]
# The order a summary shows them in.
TOPICS: tuple[str, ...] = get_args(Topic)

# Each topic's heading, as the summary shows it. Code's words: no model writes a heading.
HEADINGS: dict[str, str] = {
    "parties": "Who the documents name",
    "agreement": "What is being agreed",
    "payments": "What is paid, and when",
    "costs": "Interest, fees and other charges",
    "dates": "Dates the documents give",
    "duties": "What the documents ask of the signer",
    "signing": "How the documents are signed",
    "other": "Other things the documents say",
}

# The fixed sentences under every summary (for the owner's legal review; no model writes
# them). Part of the summary: a signer would be given them with it.
DISCLAIMER = (
    "This is a summary of the documents in plain words. It does not replace them and it is "
    "not advice. Where the summary and a document differ, the document is what counts."
)

# --- Limits ---------------------------------------------------------------------------------

# The most pages one summary reads (one envelope; the pipeline's own page limit is a
# tenant's, and may be higher: such an envelope is refused, never cut).
MAX_PAGES = 120
MAX_DOCUMENTS = 12
# The most statements a model may give, the most places one rests on, and their lengths.
MAX_STATEMENTS = 40
MAX_PLACES = 3
MAX_TEXT_CHARS = 300
# A quote is a whole sentence of a page, however it is broken over lines.
MAX_QUOTE_CHARS = 600
MAX_LABEL_CHARS = 8

TOOL_NAME = "write_summary"
TOOL_DESCRIPTION = (
    "Write the summary as a list of short statements, each under a topic and with the "
    "places it is taken from."
)

# --- The model's one tool -------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PlaceIn(_Strict):
    """Where a statement is taken from: a document by its label in the data, a page of it,
    and the words quoted from that page."""

    document: Annotated[str, Field(min_length=1, max_length=MAX_LABEL_CHARS)]
    page: Annotated[StrictInt, Field(ge=1, le=100_000)]
    quote: Annotated[str, Field(min_length=1, max_length=MAX_QUOTE_CHARS)]


class StatementIn(_Strict):
    topic: Topic
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    places: Annotated[list[PlaceIn], Field(min_length=1, max_length=MAX_PLACES)]


class SummaryIn(_Strict):
    statements: Annotated[list[StatementIn], Field(max_length=MAX_STATEMENTS)]


TOOL_SCHEMA: dict[str, Any] = strict_schema(SummaryIn)

# --- Words a statement may never use ----------------------------------------------------------

# A summary states what the envelope says. It gives no advice and no opinion of the terms,
# and it never reports on the documents (a difference, something left out): that is not a
# summary's work. A statement with one of these is not shown.
ADVICE_WORDS: tuple[str, ...] = (
    "should",
    "shouldn't",
    "ought",
    "recommend",
    "recommended",
    "recommends",
    "recommendation",
    "advise",
    "advised",
    "advises",
    "advisable",
    "suggest",
    "suggested",
    "suggests",
    "suggestion",
    "consider",
    "beware",
    "careful",
    "carefully",
    "warning",
    "tip",
)
OPINION_WORDS: tuple[str, ...] = (
    "good",
    "bad",
    "great",
    "excellent",
    "fair",
    "unfair",
    "favorable",
    "favourable",
    "unfavorable",
    "unfavourable",
    "reasonable",
    "unreasonable",
    "generous",
    "harsh",
    "cheap",
    "expensive",
    "competitive",
    "risky",
    "safe",
    "unusual",
    "typical",
    "normal",
    "standard",
    "unfortunately",
    "fortunately",
)
REPORT_WORDS: tuple[str, ...] = (
    "conflict",
    "conflicts",
    "conflicting",
    "discrepancy",
    "discrepancies",
    "inconsistent",
    "inconsistency",
    "mismatch",
    "disagree",
    "disagrees",
    "contradict",
    "contradicts",
    "suspicious",
    "fraud",
    "fraudulent",
    "forged",
    "forgery",
    "fake",
    "incorrect",
    "mistake",
    "error",
    "concern",
    "concerns",
    "concerning",
)
FORBIDDEN_WORDS: tuple[str, ...] = (*ADVICE_WORDS, *OPINION_WORDS, *REPORT_WORDS)
_FORBIDDEN = re.compile(
    r"(?<![A-Za-z'])(?:"
    + "|".join(re.escape(w) for w in sorted(FORBIDDEN_WORDS, key=len, reverse=True))
    + r")(?![A-Za-z'])",
    re.IGNORECASE,
)


# "Good" that says how long something holds, and is no opinion of it (owner, 2026-12-28):
# "good through" and "good until"; "good for" only before a number or a length of time.
_COUNTED = (
    r"\d|(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty"
    r"|forty|fifty|sixty|seventy|eighty|ninety)\b"
)
_LASTS = re.compile(
    r"(?<![A-Za-z'])good\s{1,4}(?:(?:through|until)\b"
    rf"|for\s{{1,4}}(?:{_COUNTED}|(?:an?|one)\s{{1,4}}(?:hour|day|week|month|quarter|year)\b))",
    re.IGNORECASE,
)


# Words a document itself uses to state a right or a duty: "an error on a statement", "a
# mistake in the balance" (owner, 2026-12-28). Each may stand in a statement only when the
# same word is in one of the statement's own quotes; otherwise it is a report on the
# documents, and the statement is dropped.
QUOTED_WORDS = frozenset({"error", "mistake"})


def forbidden_word(text: str, quotes: Sequence[str] = ()) -> str | None:
    """The first word of `text` a statement may not use, in lower case; nothing if it has
    none. Whole words only. A "good" that says how long something holds is not one, and
    neither is one of `QUOTED_WORDS` that one of `quotes` has as a word of its own."""
    for found in _FORBIDDEN.finditer(_LASTS.sub("", text)):
        word = found[0].lower()
        if word in QUOTED_WORDS and any(
            word == there[0].lower() for quote in quotes for there in _FORBIDDEN.finditer(quote)
        ):
            continue
        return word
    return None


# --- The record ------------------------------------------------------------------------------

# Why a statement a model gave is not shown.
Dropped = Literal[
    "not_valid",
    "not_grounded",
    "wording",
    "number_not_in_quotes",
    "name_not_on_page",
    "condition_left_out",
    "duplicate",
]
DROPPED: tuple[str, ...] = get_args(Dropped)

Count = Annotated[StrictInt, Field(ge=0, le=1_000_000)]


class SummaryRecord(_Strict):
    """A summary by numbers and fixed codes: nothing of its words."""

    wording_version: Annotated[StrictInt, Field(ge=1, le=1_000_000)]
    given: Count
    shown: Count
    by_topic: dict[Topic, Count]
    dropped: dict[Dropped, Count]
    # Places of shown statements whose page code set from where the quoted words are.
    places_corrected: Count = 0


def recorded(raw: Any) -> SummaryRecord | None:
    """A stored record, only as the class accepts it."""
    try:
        return SummaryRecord.model_validate(raw)
    except ValidationError:
        return None
