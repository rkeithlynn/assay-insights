"""Evidence of how a value was flagged and how a page was split (owner, 2026-12-04).

Two records the worker writes beside its results, for a tenant admin to read in the
document's diagnostic file:

- `FieldEvidence`: for a field that is not grounded, how its quote and its page differ.
- `PageSplitEvidence`: for each page of a document, what placed it, what code made of the
  title a model quoted for it, and why it is in its part.
- `StepRefusals` (owner, 2026-12-05): for a step that asks a model, why each answer it
  refused was refused, as a fixed code and a count. Nothing of the answer itself.

**Both hold numbers, true or false, and codes from fixed lists, and nothing else: no word
of a document, no quote, no value, no title.** That is the classes' own shape: every field
is a whole number, a number between 0 and 1, a true or false, or one of a `Literal`'s
values, unknown keys are refused, and no field is a string of any other kind. The worker
makes every record through these classes, and the API sends a stored record only if the
same class accepts it. `tests/unit/test_evidence_schemas.py` holds the shape.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from assay_schemas.extraction import FormType

EVIDENCE_VERSION = 1

# --- A field that is not grounded -----------------------------------------------------------

NotGroundedWhy = Literal["quote_not_on_page", "value_not_in_quote", "quote_and_value"]
PageSource = Literal["native", "ocr"]
# What kind of piece the quote stops matching the page at.
WORD_NOT_ON_PAGE = "word_not_on_page"
NUMBER_NOT_ON_PAGE = "number_not_on_page"
NUMBER_WRITTEN_DIFFERENTLY = "number_written_differently"
PIECE_ELSEWHERE_ON_PAGE = "piece_elsewhere_on_page"
CHARACTERS_ONLY = "characters_only"
BreakKind = Literal[
    # A word of the quote that is nowhere on the page.
    "word_not_on_page",
    # A number of the quote that is nowhere on the page, in any writing.
    "number_not_on_page",
    # A number the page has with the same digits and another sign, separator or decimals.
    "number_written_differently",
    # A piece that is on the page, at another place than the quote puts it.
    "piece_elsewhere_on_page",
    # The quote and the page differ in characters only: a hyphen, an apostrophe, a ligature,
    # a space that is not a plain space. Letter for letter and digit for digit it is there.
    "characters_only",
]

# What the header-table check found for a quote that is not on its page (owner,
# 2026-12-06; `positions.header_pair`).
PositionCode = Literal[
    # The value's cell stands under the quoted label's cell: grounded by position.
    "under_own_label",
    # It stands under another label of the same row.
    "under_another_label",
    # It is not in the rows just below the label, or something is printed between.
    "not_below_its_label",
    # The label or the value is not one cell of its row.
    "not_one_cell",
    # The quote is not a label run then a value run of the page that shows the value.
    "not_label_then_value",
    # The page has no boxes for its words.
    "positions_not_known",
]

Count = Annotated[StrictInt, Field(ge=0, le=10_000_000)]
Place = Annotated[StrictInt, Field(ge=1, le=10_000_000)]


class FieldEvidence(BaseModel):
    """How a field that is not grounded differs from its page. Numbers and codes only.

    A "piece" is a word or a number as the grounding check compares them
    (`grounding.pieces`). The page is the one the field is on; of a very long page, its
    first pieces only (`grounding.MAX_EVIDENCE_PIECES`)."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    # Which of the two grounding rules refused the value.
    why: NotGroundedWhy
    # Which reading of the page the quote was compared with: its text layer or OCR, and
    # whether pieces of it drawn out of place were put where they are printed.
    page_source: PageSource
    page_placed: StrictBool
    # How often the value's own writing is on the page, whole.
    value_on_page: Count
    # The rest says how the quote differs from the page. All empty where the quote is on
    # the page (`why` is `value_not_in_quote`).
    # The quote's pieces, and how many of them are on the page at all.
    quote_pieces: Count | None = None
    pieces_on_page: Count | None = None
    # The longest run of the quote's pieces that is a run of the page's, and the place in
    # the quote of its first piece (counted from 1).
    longest_run: Count | None = None
    run_from: Place | None = None
    # The kind of the piece the run stops at: the piece after it, or the piece before it
    # where the run reaches the quote's end.
    break_kind: BreakKind | None = None
    # Whether the quote is two runs of the page: the longest run from its start, then all
    # the rest after it. And how many of the page's pieces and line breaks lie between.
    two_runs: StrictBool | None = None
    gap_words: Count | None = None
    gap_lines: Count | None = None
    # Where the quote is not on the page and the page has boxes for its words: what the
    # header-table check found (owner, 2026-12-06). Nothing in a record made before.
    # Left out of a record when there is none, as in a record made before it existed.
    position: PositionCode | None = Field(default=None, exclude_if=lambda v: v is None)


# --- A page's place in its part ---------------------------------------------------------------

PlacedBy = Literal[
    "rule",
    "model",
    # The model gave no answer that could be used, twice: a general form at confidence 0.
    "no_answer",
]
RuleCode = Literal[
    # A form's title in the page's heading.
    "title",
    # The next numbered page of the form before it ("Page 2 of 3").
    "numbered_page",
    # The very title line of the page before it, on neither page a page number.
    "running_title",
    # A page with no text.
    "no_text",
    # A page straight after an audit-trail page a rule placed, with no heading of its
    # own, that is little but the trail's last rows: dates the trail's page also has,
    # each with its time on the next line (owner, 2026-12-05).
    "trail_continuation",
]
TitleCode = Literal[
    # The quoted line is the page's own title.
    "counted",
    # The model quoted nothing.
    "none_given",
    # The quote is no line of the page, nor whole words in a row of one.
    "not_on_page",
    # It is a line of the page that is not written as a title.
    "not_written_as_title",
    # It is a short line in sentence case that stands after the page's first lines.
    "sentence_case_after_first_lines",
    # It is also a line of the page before: a running title or a notice that repeats.
    "line_of_page_before",
    # It is numbered or named as a section, an article, a part or a clause.
    "section_heading",
    # It begins as a schedule, an exhibit or the like does: something attached.
    "attached_heading",
]
JoinedCode = Literal[
    # The document's first page.
    "first_page",
    # It begins a part: a rule's title; a rule placed it in another form; its own title;
    # another type than the page before; an attached heading after a page a rule placed.
    "rule_title",
    "rule_other_type",
    "own_title",
    "other_type",
    "attached_after_rule_page",
    # It goes on in the part before it: by a rule; under the same title; in the same
    # specific type; with no title of its own and the type the page before was given; as
    # the heading of something attached.
    "rule_continues",
    "same_title",
    "same_type",
    "no_title_same_type",
    # With no title of its own, and the type it keeps is the part's, whatever the
    # model called the two pages (owner, 2026-12-05).
    "no_title_same_kept_type",
    "attached_heading",
]
STARTS_A_PART = frozenset(
    {
        "first_page",
        "rule_title",
        "rule_other_type",
        "own_title",
        "other_type",
        "attached_after_rule_page",
    }
)


# Why a page a model placed keeps another type than the model gave it (owner,
# 2026-12-05): which test of the title-word gate (`split.kept_type`) the model's
# evidence for a specific type did not pass. The page is then a general form.
KeptWhy = Literal[
    # The model gave a specific type and quoted no evidence for it.
    "no_evidence_given",
    # No line shown of the page holds one of the type's own title words.
    "no_line_names_the_type",
    # A line of the page names the type, and the quote is neither that line nor whole
    # words in a row of it.
    "evidence_not_that_line",
    # The quote is part of a line that names the type and is not written as a title.
    "part_of_a_line_not_a_title",
]


class PageSplitEvidence(BaseModel):
    """How one page came to be in its part. Numbers and codes only."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    page: Place
    placed_by: PlacedBy
    # For a page a rule placed: which rule.
    rule: RuleCode | None = None
    # For a page a model placed: the type it gave, before any gate. And for every page the
    # type it keeps.
    said: FormType | None = None
    kept: FormType
    # For a page a model placed whose specific type the title-word gate did not keep:
    # which of the gate's tests refused it. Nothing for any other page, and nothing in
    # a record made before this key existed.
    kept_why: KeptWhy | None = None
    confidence: Annotated[float, Field(strict=True, ge=0, le=1)] | None = None
    # For a page a model placed: whether it quoted a title, and what code made of it.
    title_given: StrictBool | None = None
    title: TitleCode | None = None
    # Whether the page begins a part, and the rule that says so or joins it to the part
    # before it.
    starts_part: StrictBool
    joined: JoinedCode


# --- An answer a step refused --------------------------------------------------------------
#
# A step that asks a model keeps nothing of an answer it refuses (owner, 2026-12-05): only
# why, as one of these codes. The first three groups are the three ways an answer is
# refused (`ask.reply_refusal`, `ask.check_refusal`).

RefusedStep = Literal["split", "signers", "extract"]
RefusedCode = Literal[
    # The reply is not one finished call of the request's tool.
    # No call of the tool at all: words alone, or a decline.
    "no_tool_call",
    # More than one call of the tool.
    "several_tool_calls",
    # A call of a tool the request did not offer.
    "another_tool",
    # The reply stopped at the cap on its output.
    "cut_at_output_cap",
    # One call of the tool, and the model did not stop to make it.
    "not_stopped_for_the_call",
    # One finished call whose input the tool's own class refuses: the first thing the
    # class objected to, by its kind.
    "unknown_key",
    "missing_key",
    "wrong_type",
    # A name, a form type or another value that is not one of the list it must be from.
    "name_not_in_list",
    # A text over its length, a text that may not be empty, a list over its size, a
    # number outside its range.
    "text_too_long",
    "text_empty",
    "list_too_long",
    "number_out_of_range",
    # Refused by the class for any other reason.
    "refused_by_schema",
    # One finished call the step's own check refuses.
    # The pages it names are not exactly the pages it was shown (the split).
    "pages_not_those_shown",
    # Refused by the step for any other reason.
    "refused_by_step",
]
REFUSED_CODES: frozenset[str] = frozenset(get_args(RefusedCode))


class RefusedAnswer(BaseModel):
    """How many answers a step refused for one reason. A code and a number."""

    model_config = ConfigDict(extra="forbid")

    code: RefusedCode
    count: Annotated[StrictInt, Field(ge=1, le=100_000)]


class StepRefusals(BaseModel):
    """The answers one step of one attempt refused, by reason. An empty list: it asked
    and refused none, or had nothing to ask."""

    model_config = ConfigDict(extra="forbid")

    attempt: Place
    step: RefusedStep
    refused: list[RefusedAnswer]


def refused_answers(value: Any) -> list[dict[str, Any]] | None:
    """A step event's stored count of refused answers (a code to a number) as the class
    accepts it, in the codes' order, or nothing: what may be sent."""
    if not isinstance(value, dict):
        return None
    try:
        return [
            RefusedAnswer.model_validate({"code": code, "count": count}).model_dump()
            for code, count in sorted(value.items())
        ]
    except TypeError, ValueError:
        return None


def field_evidence(value: Any) -> dict[str, Any] | None:
    """A stored field's evidence as the class accepts it, or nothing: what may be sent."""
    if not isinstance(value, dict):
        return None
    try:
        return FieldEvidence.model_validate(value).model_dump()
    except ValueError:
        return None


def split_evidence(value: Any) -> list[dict[str, Any]] | None:
    """A stored part's evidence as the class accepts it, page by page, or nothing."""
    if not isinstance(value, list):
        return None
    try:
        return [PageSplitEvidence.model_validate(entry).model_dump() for entry in value]
    except ValueError:
        return None
