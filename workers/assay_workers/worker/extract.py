"""Step 8, extract fields (BUILD_SPEC.md section 8; build step 6, second half, stage 3b).

For each part the split step found, except the audit trail (step 7 reads that):

1. **One call a part**, with the part's schema as the only tool (`assay_schemas.extraction`:
   `LoanApplication`, `Paystub`, `IdDocument`, or the fallback `GeneralForm`), and the part's
   text as data (`ask`). A part longer than one call is read in windows of whole pages with
   one page of overlap; the windows' answers are merged in code (`merged`): for a field a
   form has once, **the first window whose confidence is at or above the low-confidence
   threshold wins, and if none reaches it, the highest confidence**; the same value from two
   windows agrees; and **values that differ raise a note on that field**
   (`parts_disagreed`; owner, 2026-12-01). A title is at the start of a form, and a footer
   that repeats it is on every page.
2. **The same class validates the answer**: unknown keys refused, names from the form's own
   set, lengths and list sizes, no name twice unless the form allows it, every page inside
   the pages the call was shown. Anything else is asked once more; then the part has no
   fields and the document goes on, flagged.
3. **The stored form** (`normal`; owner, 2026-11-30): a date is stored as `YYYY-MM-DD`, an
   amount as digits with a point and a leading minus, a whole number as digits, a rate
   or percentage as its number, never divided by a hundred; text and codes as the page
   writes them. A date written in numbers alone is read in the stack's
   default order (`defaultDateOrder`); with no default set, and for a value that cannot be
   read as its kind, the value is stored as written and flagged. Values stay text.
   **Grounding** (`grounding`) still compares with the page's own wording: each value's
   quote must be on its page and must confirm the value. A value that fails is kept, marked
   not grounded and flagged. **Which of the two rules failed is recorded** (owner,
   2026-12-01): two booleans a field in the fields object, two counts in the event. **A text
   value or a code those rules refuse can still be grounded by the looser check**
   (`grounding.looser`: the page itself shows the value); it then carries a note,
   `grounded_loosely`, which is never a reason for review.
   **A value whose quote joins a label to the value printed under it in a header table
   is grounded by its place** (owner, 2026-12-06; `positions.header_pair`): only when,
   by the words' boxes, the value's cell stands under the quoted label's cell and under
   no other. It carries a note, `grounded_by_position`. Any other result stays flagged,
   and the field's evidence says which (`position`).
   **And the label a grounded value is stored under is checked** (owner, 2026-12-06;
   `positions.label_check`): it must be the label beside, directly above or directly
   below the value. Where its own label holds none of those places and another label
   of the form holds one, the field is flagged: `value_under_another_label`, a reason
   for review. The value stays grounded: it is on the page; its label is in question.
4. **The text-layer flag**: for a value on a page read by OCR that kept its text layer,
   whether the quote is in that text layer too. Stored; never a reason for review.
5. **Sensitive fields** (question A): government ID, account and routing numbers and a
   general form's reference numbers are whole only in the fields object, which is under the
   tenant's key. The database row holds the last four characters and says so (`masked`).
   **One exception** (owner, 2026-12-01): a general form's reference number that equals, as
   a code, an identifier the same document's attempt already stores whole (a loan
   application's loan number) is stored whole too, because masking it would hide nothing.
   It is decided in code once every form of the document is read, from the values alone:
   never from a label, and never for a tax ID, an identity document number or a bank number.
6. **The fields object**, `derived/fields/{doc}.json`: every part, every field with its whole
   value, quote and flags, and what the audit trail said. Its S3 version ID goes into the
   step's event, and is handed to `embed`, which puts it into `documents.fields_version_id`.
7. **The content pointer is not moved here** (stage 4b; owner's decision 7, 2026-11-30):
   `embed`, the last content step, moves `documents.content_attempt` to this attempt, with the
   text version this attempt read and the fields version written here, in the transaction
   that sets the final status. Until then readers see the previous attempt's content, whole:
   this attempt's field rows are there, and nothing reads them yet.

Reasons for review recorded here, in the event's `review` list, and handed to `embed`, which
makes the final status from them:
`validation_failed`, `ungrounded_value`, `page_text_truncated`, `extraction_incomplete` (the
cost cap had no room for a call: that form is skipped), `value_dropped` (nothing was left
of a returned value once it was cleaned, so it was left out) and `page_not_shown` (a field
named a page its call was not shown, and was left out by itself).

**A field's page** (owner, 2026-12-01). Where a call shows one page, the code sets every
field's page to it and does not take it from the model (a model was seen to name page 1 for a
page that was not page 1, in about half its answers, and the whole answer was refused for
it). Where a call shows several pages, a field that names a page outside them is dropped on
its own, counted (`fields_page_not_shown`) and is a reason for review; the rest of the answer
is kept. A whole answer is refused only when it cannot be read at all. The grounding check
still requires each quote on the page its field ends up with.

**A name given twice** for a field a form has once (owner, 2026-12-01) is treated as two
windows that disagree: `merged` picks the value kept by its one rule, and the row is marked
(`parts_disagreed`, "Read differently elsewhere") when the values differ. The same value
twice raises nothing.

**Notes, in a list of their own (`notes`), never a reason for review** (owner, 2026-11-30):
`low_confidence` (a field below `fieldConfidenceThreshold`, and nothing else: the model's
number is not calibrated), `parts_disagreed` (the windows of a long form gave different
values for a field), `empty_form` (a general form from which nothing at all
was extracted), `date_order_unclear` and `value_as_written` (the stored form, point 3), and
`grounded_loosely` (a value the looser check grounded: owner, 2026-12-01). The
step's "to check" number (`fields_flagged`) counts the fields not found on the page, and no
note.

**Every field is optional** (owner, 2026-11-30): documents vary greatly, and not every
document has a loan number. A missing field is never flagged, never a reason for review, and
never fails a document. Nothing here knows which fields a form "should" have.

Every value here is content chosen by whoever made the PDF, by way of a model. None is
logged; none becomes a key, a path or SQL; each is checked and cleaned before it is sent to
the database.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text as sql

from assay_schemas.evidence import FieldEvidence
from assay_schemas.extraction import (
    AUDIT_TRAIL,
    CODE,
    FORMS,
    GENERAL_FORM,
    MAX_LABEL_CHARS,
    MAX_QUOTE_CHARS,
    MAX_VALUE_CHARS,
    NOTE_CODES,
    SCHEMA_VERSION,
    FormSpec,
    not_grounded_why,
    strict_schema,
)
from assay_workers.worker import ask, grounding, normal, positions, roles
from assay_workers.worker.context import (
    CONTINUE,
    NOT_ELIGIBLE,
    Deps,
    Document,
    Part,
    Source,
    event,
)
from assay_workers.worker.model import Tool, WorkerModel
from assay_workers.worker.pagetext import OCR, NotInHand, PageTexts
from assay_workers.worker.values import VALUE_DROPPED, clean, json_text, masked

log = logging.getLogger("assay.worker")

STEP = "extract"
# As the split's, for every model (owner, 2026-12-04; 4,096 before). A model that thinks
# spends output tokens on it: a made-up statement of 41 values took up to 3,311. A reply
# cut at the cap is what it was: not one finished call, asked once more, then review.
MAX_OUTPUT_TOKENS = 8_192
CONTENT_TYPE = "application/json"
OBJECT_SCHEMA = 1

VALIDATION_FAILED = "validation_failed"
LOW_CONFIDENCE = "low_confidence"
UNGROUNDED_VALUE = "ungrounded_value"
EMPTY_FORM = "empty_form"
PAGE_TEXT_TRUNCATED = "page_text_truncated"
EXTRACTION_INCOMPLETE = "extraction_incomplete"
# A field named a page its call was not shown, and was left out by itself (owner, 2026-12-01).
PAGE_NOT_SHOWN = "page_not_shown"
# A note (`NOTE_CODES`): a value was grounded by the looser check, not by its quote.
GROUNDED_LOOSELY = "grounded_loosely"
# A note (`NOTE_CODES`): a long form was read in several windows, and they gave different
# values for a field. The winning window's value is kept (`merged`).
PARTS_DISAGREED = "parts_disagreed"
# A note (`NOTE_CODES`; owner, 2026-12-04): a field's quote is not on the page it was
# cited to and is on another page of the same form its call showed. Code sets the page
# to the first such page (`_found`), and the value is then checked there as any other.
PAGE_CORRECTED = "page_corrected"
# A note (owner, 2026-12-06): a form listed more values than one form keeps, twice (the
# second time after `TOO_MANY_RETRY`), so none were kept from it. Never
# `validation_failed`, never a reason for review.
TOO_MANY_VALUES = "too_many_values"
LIST_TOO_LONG = "list_too_long"
# Added to the second ask after a list that was too long (measured 2026-12-06: it cleared
# 10 of 10 on made-up file 50).
TOO_MANY_RETRY = (
    "Your previous answer listed more values than can be kept. Answer again with at most"
    " 60: leave out every row of a table or schedule, and keep its title and any totals."
)
# A reason for review a type's policy may waive (owner, 2026-12-06): a value read beside
# an empty blank (a run of underscores), stored without the blank's marks.
VALUE_BESIDE_A_BLANK = "value_beside_a_blank"
_BLANK_MARKS = re.compile(r"_{3,}")
# A note (`NOTE_CODES`; owner, 2026-12-06): a value found under its label in a header
# table, by the words' boxes.
GROUNDED_BY_POSITION = "grounded_by_position"
# A reason for review (owner, 2026-12-06): a grounded value printed by another label of
# its form and not by its own (`positions.label_check`).
VALUE_UNDER_ANOTHER_LABEL = "value_under_another_label"
# A reason for review of its own, which a type's policy may waive (owner, 2026-12-06):
# a party bound by a defined term to another role than its label names (`roles`).
ROLE_TERM_DIFFERS = roles.ROLE_TERM_DIFFERS
# The one sensitive name the whole-value exception applies to (owner, 2026-12-01).
REFERENCE_NUMBER = "reference_number"

# This step's field row. `grounded_by`: how a grounded value was found (migration 0017).
# `not_grounded_why`: which rule refused one that is not (migration 0020).
# `quote_by_words`: the quote is on its page by its words; `page_cited`: the page the
# model gave, where code set another (migration 0021). `not_grounded_evidence`: how a value
# that is not grounded differs from its page, in numbers and codes (migration 0023).
FIELD_ROW = sql(
    # `kind`: what kind of value the row holds, by the form's schema (migration 0031).
    "INSERT INTO assay.extracted_fields (tenant_id, document_id, attempt, part_id, kind, field, "
    "value, page_no, confidence, schema_version, model_version, grounded, text_layer_match, "
    "masked, grounded_by, parts_disagreed, label_check, not_grounded_why, not_grounded_evidence, "
    "quote_by_words, page_cited) "
    "VALUES (:tenant, :document, "
    ":attempt, :part, :kind, :field, CAST(:value AS jsonb), :page, :confidence, :schema, "
    ":version, "
    ":grounded, :layer, :masked, :by, :disagreed, :label_check, :why, "
    "CAST(:evidence AS jsonb), "
    ":by_words, :cited)"
)

FORMATS = (
    "For each value you find, record: name (one of the names below), value, page (the "
    "number of the page it is on), confidence (between 0 and 1) and quote: a few words "
    "copied exactly from that page that show the value as the page writes it.\n"
    "Every name is optional: documents differ, and most have only some of these values. "
    "Record only what the pages show. Leave out any name whose value is not on the pages. "
    "Never guess a value, and never fill a name in to make the form complete.\n"
    # Never work a value out, and a name is not a place to put a value that does not match it
    # (owner, 2026-12-01; measured on made-up pages before it was applied: CLAUDE.md, "A value
    # the model worked out").
    "Record a value only if a page prints that value itself. Never work a value out: do not "
    "calculate one from other values (a length of time from two dates, a total from its "
    "parts, an age from a date of birth), do not convert one into another unit (years into "
    "months, a yearly amount into a monthly one), and do not put one together from pieces "
    "printed in different places. A value printed across consecutive lines, such as an "
    "address, is one printed value: record it whole. If the pages print only what a value "
    "could be worked out from, leave that name out.\n"
    "Record a value only under a name it matches. If no name fits what the page prints, "
    "leave that value out: a monthly payment is not a monthly income.\n"
    "Write a date as YYYY-MM-DD. Write an amount of money or a number as a plain number, "
    "without a currency sign or thousands separators (250000.00), with the decimals the "
    "page shows. Write names, addresses and identifiers as the page writes them."
)
FIELD_NOTES: Mapping[str, Mapping[str, str]] = {
    "loan_application": {
        "applicant_name": "the borrower or applicant",
        "applicant_ssn": "the applicant's Social Security or tax ID number",
        "loan_term_months": (
            "the loan's term in months, as a whole number (360 where the page says 360 "
            "months), only where a page states the term itself. If the page states the term "
            "only in another unit, write it with that unit as the page does (30 years). If no "
            "page states a term, leave it out. A loan date and a maturity date are not a "
            "stated term"
        ),
        "interest_rate": (
            "the annual interest rate in percent: the number alone (7.25 for 7.25%), "
            "with a quote that shows its percent sign or the word percent"
        ),
        "bank_account_number": "a bank account number",
        "bank_routing_number": "a bank routing number",
    },
    "paystub": {
        "employee_ssn": "the employee's Social Security or tax ID number, as written",
        "deductions": "total deductions for the pay period",
        "ytd_gross_pay": "year-to-date gross pay",
        "ytd_net_pay": "year-to-date net pay",
        "deposit_account_number": "the account the pay was deposited to",
    },
    "id_document": {
        "document_type": "what kind of identity document it is",
        "document_number": "the licence, passport or ID number",
        # Measured on 2026-12-01 (owner): a page that prints the authority as a bare line,
        # with no label, gave it in 1 answer of 10 without this note and in 10 of 10 with it.
        "issuing_authority": "the state, country or agency that issued the document",
    },
    "general_form": {
        "title": "the form's title (once)",
        "party": (
            "each person or organisation the form names, including whoever signed or sent it"
        ),
        "date": "each date the form gives",
        "amount": "each amount of money the form gives",
        # Owner, 2026-12-05: a general form had no name for a rate, so one model left
        # every rate out and another recorded it as an amount of money.
        "rate": (
            "each rate or percentage the form gives (an interest rate, a fee in "
            "percent): the number alone (7.25 for 7.25%), with a quote that shows its "
            "percent sign or the word percent. Never an amount of money"
        ),
        "reference_number": "each account, policy, case, invoice or other reference number",
    },
}


def instructions(spec: FormSpec) -> str:
    """The fixed instructions for one form. Built from the schema: no document is in them."""
    names = "\n".join(
        f"- {name}" + (f": {note}" if (note := FIELD_NOTES[spec.form_type].get(name)) else "")
        for name in spec.kinds
    )
    extra = (
        "\nFor each value also record label: what the form itself calls it. A form usually "
        "has several parties, dates, amounts and reference numbers: record every one the "
        "pages give, each as its own entry with its own label, not only the first."
        if spec.form_type == GENERAL_FORM
        else ""
    )
    return f"The pages are a {spec.title}. {FORMATS}{extra}\nThe names:\n{names}"


TOOLS: Mapping[str, Tool] = {
    form_type: Tool(
        name=spec.tool,
        description=f"Record the values found in a {spec.title}.",
        schema=strict_schema(spec.model),
    )
    for form_type, spec in FORMS.items()
}


@dataclass(frozen=True)
class Found:
    """One field, checked: what the model said, and what the checks made of it."""

    name: str
    label: str | None
    value: str
    page: int
    confidence: float
    quote: str
    grounded: bool
    text_layer_match: str | None
    sensitive: bool
    # Why the value is not in its kind's stored form, if it is not (`normal`).
    as_written: str | None = None
    # Today's two rules, each by itself (owner, 2026-12-01): the quote is on the named page;
    # the quote confirms the value. Recorded so that "why was it flagged" can be answered.
    quote_on_page: bool = True
    value_in_quote: bool = True
    # The quote is on the page by its words and not character for character (owner,
    # 2026-12-03).
    quote_by_words: bool = False
    # How a grounded value was found: `grounding.BY_QUOTE` (both rules held) or
    # `grounding.BY_PAGE` (the looser check). None for a value that is not grounded.
    grounded_by: str | None = None
    # A reference number stored whole because the document already stores the same value
    # whole (`stored_whole`).
    unmasked: bool = False
    # The quote confirms this amount or whole number only because a number in brackets in it
    # says again the number the words before it spell (`grounding.restated`). Counted.
    restated: bool = False
    # The windows of a long form gave different values for this field, and this is the first
    # window's (`merged`; migration 0018).
    disagreed: bool = False
    # The page the model cited, where code set another (`_found`; owner, 2026-12-04).
    # None: `page` is the page that was cited.
    page_cited: int | None = None
    # For a value that is not grounded: how its quote and its page differ, in numbers and
    # fixed codes (`evidence_of`; owner, 2026-12-04). None for a grounded value.
    evidence: dict[str, Any] | None = None
    # For a quote that is not on its page: what the header-table check found
    # (`positions.header_pair`; owner, 2026-12-06). None: not looked at.
    position: str | None = None
    # For a grounded value whose quote is on its page: whether the label it is stored
    # under is beside, above or below it (`positions.label_check`). None: not judged.
    label_check: str | None = None

    @property
    def field(self) -> str:
        """The row's `field`: the name, with a general form's own label."""
        return self.name if self.label is None else f"{self.name}: {self.label}"


@dataclass(frozen=True)
class Checked:
    """An answer the step can use: its fields, each on a page the call was shown, and how
    many fields were left out because they named a page it was not shown."""

    fields: list[Any]
    page_not_shown: int = 0


def _check(spec: FormSpec, pages: Sequence[int], given: Mapping[str, Any]) -> Checked:
    """The same class that was the tool, and what a class cannot say: every field on a page
    the call was shown.

    The page (owner, 2026-12-01): a call that shows one page has its fields on that page,
    whatever number the model wrote; in a call that shows several, a field that names a page
    outside them is left out by itself and counted. Neither refuses the answer.

    A name given twice for a field a form has once does not refuse it either (owner,
    2026-12-01): both reads go on to `merged`, which treats them as two windows that disagree.
    A whole answer is refused only when it cannot be read at all: the class above."""
    form = spec.model.model_validate(dict(given))
    fields: list[Any] = list(form.fields)  # type: ignore[attr-defined]
    outside = 0
    if len(pages) == 1:
        fields = [f.model_copy(update={"page": pages[0]}) for f in fields]
    else:
        kept = [f for f in fields if f.page in pages]
        outside = len(fields) - len(kept)
        fields = kept
    return Checked(fields, outside)


def evidence_of(
    *,
    on_page: bool,
    confirmed: bool,
    quote: str,
    value: str,
    page: Any,
    position: str | None = None,
) -> dict[str, Any] | None:
    """For a value that is not grounded: why, which reading of the page its quote was
    compared with, how often the value's own writing is on the page, and, where the quote
    is not on the page, how the two differ (`grounding.how_it_differs`). Made through
    `FieldEvidence`, so it is numbers, true or false and codes from fixed lists: **never a
    word of the quote, the value or the page.**"""
    why = not_grounded_why(False, on_page, confirmed)
    if why is None:
        return None
    seen = grounding.how_it_differs(quote, value, page.text)
    facts: dict[str, Any] = {
        "why": why,
        "page_source": page.source,
        "page_placed": page.placed,
        "value_on_page": seen["value_on_page"],
    }
    if not on_page:
        facts.update({key: seen[key] for key in seen if key != "value_on_page"})
        # What the header-table check found, where the quote is a label run then a
        # value run of a page with boxes (owner, 2026-12-06). Nothing otherwise.
        if position not in (None, positions.POSITIONS_NOT_KNOWN, positions.NOT_LABEL_THEN_VALUE):
            facts["position"] = position
    return FieldEvidence.model_validate(facts).model_dump()


def _found(
    spec: FormSpec,
    texts: PageTexts,
    raw: Any,
    date_order: str | None = None,
    shown: Sequence[int] = (),
) -> Found | None:
    """One returned field, cleaned and checked against its page. None if nothing is left of
    its value once it is cleaned. `date_order`: the stack's default order for a date written
    in numbers alone, if it has one.

    `shown`: the pages its call showed. **A quote that is not on the page the field was
    cited to, and is on another page the call showed, puts the field on the first such
    page** (owner, 2026-12-04; `page_cited` keeps the page the model gave). A model that
    reads a form of two pages sometimes cites a value of page 2 to page 1. The value is
    then checked against that page as any other is. A quote on no page shown stays on
    its cited page, and is not grounded by it."""
    value = clean(raw.value, MAX_VALUE_CHARS)
    quote = clean(raw.quote, MAX_QUOTE_CHARS)
    if value is None:
        return None
    number, cited = raw.page, None
    if quote is not None and not grounding.quote_on_page(quote, texts.page(number).text):
        for other in sorted(shown):
            if other != raw.page and grounding.quote_on_page(quote, texts.page(other).text):
                number, cited = other, raw.page
                break
    page = texts.page(number)
    label = clean(getattr(raw, "label", "") or "", MAX_LABEL_CHARS)
    kind = spec.kinds[raw.name]
    kept = normal.stored(kind, value, quote or "", date_order)
    # Grounding compares with the page's own wording. A value in its stored form is checked
    # as that; one stored as written is grounded if the model's value is confirmed (it wrote
    # a date for "03/04/2026", and that date is one of its readings) or the quote holds the
    # stored words themselves.
    confirmed = quote is not None and (
        grounding.confirms(kind, kept.value if kept.reason is None else value, quote)
        or (
            kept.reason is not None
            and grounding.normalise(kept.value) in grounding.normalise(quote)
        )
    )
    on_page = quote is not None and grounding.quote_on_page(quote, page.text)
    by: str | None = grounding.BY_QUOTE if confirmed and on_page else None
    if by is None and grounding.looser(kind, kept.value, quote or "", page.text):
        # The two rules refused it and the page itself shows it (a text value or a code
        # only): grounded, with a note that says how.
        by = grounding.BY_PAGE
    position: str | None = None
    if not on_page and quote is not None:
        # A label joined to the value under it in a header table (owner, 2026-12-06):
        # grounded by its place only when its cell stands under that label and no other.
        position = positions.header_pair(
            page.words,
            page.boxes,
            quote,
            kept.value if kept.reason is None else value,
            kind,
        )
        if by is None and position == positions.UNDER_OWN_LABEL:
            by = grounding.BY_POSITION
    return Found(
        name=raw.name,
        label=label if spec.form_type == GENERAL_FORM else None,
        value=kept.value,
        page=number,
        page_cited=cited,
        confidence=float(raw.confidence),
        quote=quote or "",
        grounded=by is not None,
        quote_on_page=on_page,
        quote_by_words=on_page and not grounding.quote_as_written(quote or "", page.text),
        value_in_quote=confirmed,
        grounded_by=by,
        restated=confirmed
        and grounding.confirmed_by_restatement(
            kind, kept.value if kept.reason is None else value, quote or ""
        ),
        as_written=kept.reason,
        text_layer_match=(
            grounding.text_layer_match(quote or "", page.text_layer) if page.source == OCR else None
        ),
        sensitive=raw.name in spec.sensitive,
        position=position,
        evidence=(
            None
            if by is not None
            else evidence_of(
                on_page=on_page,
                confirmed=confirmed,
                quote=quote or "",
                value=kept.value,
                page=page,
                position=position,
            )
        ),
    )


def own_label(spec: FormSpec, found: Found) -> str:
    """The label a value is stored under, in words: a general form's own label, or the
    name of any other form's field ("loan_amount" is "loan amount")."""
    if spec.form_type == GENERAL_FORM and found.label:
        return found.label
    return found.name.replace("_", " ")


def label_checked(spec: FormSpec, texts: PageTexts, fields: Sequence[Found]) -> list[Found]:
    """Each grounded field whose quote is on its page, or that is grounded by its place
    under a label, with whether the label it is stored under is beside, directly above or
    directly below its value
    (`positions.label_check`; owner, 2026-12-06). The other labels it is held against
    are the form's other names and, for a general form, the other labels of the same
    answer. Every other field as it was."""
    labels = [own_label(spec, f) for f in fields]
    if spec.form_type != GENERAL_FORM:
        labels += [name.replace("_", " ") for name in spec.kinds]
    checked: list[Found] = []
    for f in fields:
        page = texts.page(f.page) if f.grounded and f.quote else None
        quote: str | None = None
        if page is not None and f.quote_on_page:
            quote = f.quote
        elif page is not None and f.grounded_by == grounding.BY_POSITION:
            # Grounded by its place under a label (owner, 2026-12-06: the label guard runs
            # on these rows too): the value is found where the header-table check found it.
            quote = positions.header_value(
                page.words, page.boxes, f.quote, f.value, spec.kinds[f.name]
            )
        if page is None or quote is None:
            checked.append(f)
            continue
        mine = own_label(spec, f)
        code = positions.label_check(
            page.words,
            page.boxes,
            quote=quote,
            value=f.value,
            kind=spec.kinds[f.name],
            own=mine,
            others=[label for label in labels if label != mine],
        )
        checked.append(dataclasses.replace(f, label_check=code))
    return checked


def without_blank_marks(raws: Sequence[Any]) -> tuple[list[Any], int, int]:
    """A blank's marks taken out of each returned value (owner, 2026-12-06): a run of three
    underscores or more. A value of nothing but marks is a blank: left out and counted, never
    flagged. A value with words left is kept without the marks, and counted as read beside a
    blank (`VALUE_BESIDE_A_BLANK`). Also: how many blanks, how many beside one."""
    kept: list[Any] = []
    blanks = beside = 0
    for raw in raws:
        if not _BLANK_MARKS.search(raw.value):
            kept.append(raw)
            continue
        rest = clean(_BLANK_MARKS.sub(" ", raw.value), MAX_VALUE_CHARS)
        if rest is None or not any(ch.isalnum() for ch in rest):
            blanks += 1
            continue
        beside += 1
        kept.append(raw.model_copy(update={"value": rest}))
    return kept, blanks, beside


def role_checked(
    texts: PageTexts, results: Sequence[tuple[Part, list[Found]]]
) -> tuple[list[tuple[Part, list[Found]]], int, int]:
    """Each general form's parties held to the defined terms of its pages, a term judging
    when any party label of the document names it (`roles.judged`; owner, 2026-12-06): a
    grounded party bound to another role than its label names gets `label_check`
    `role_term_differs`. A field already printed by another label stays so. Also: how many
    were, and how many terms of the forms' pages stand after a blank."""
    out: list[tuple[Part, list[Found]]] = []
    differs = 0
    after_blank = 0
    labels = [
        f.label
        for part, fields in results
        if part.form_type == GENERAL_FORM
        for f in fields
        if f.name == roles.PARTY
    ]
    for part, fields in results:
        if part.form_type != GENERAL_FORM:
            out.append((part, fields))
            continue
        pages = [texts.page(n).text for n in range(part.start_page, part.end_page + 1)]
        parties = [k for k, f in enumerate(fields) if f.name == roles.PARTY]
        judged, blanks = roles.judged(
            [(fields[k].label, fields[k].value) for k in parties], pages, labels
        )
        after_blank += blanks
        changed = list(fields)
        for k, bound_elsewhere in zip(parties, judged, strict=True):
            f = fields[k]
            if bound_elsewhere and f.grounded and f.label_check != positions.ANOTHER_LABEL:
                changed[k] = dataclasses.replace(f, label_check=ROLE_TERM_DIFFERS)
                differs += 1
        out.append((part, changed))
    return out, differs, after_blank


def merged(
    spec: FormSpec, windows: Sequence[Sequence[Found]], *, threshold: float
) -> tuple[list[Found], int]:
    """The windows' answers as one list, and how many names the windows disagreed on
    (owner, 2026-12-01). `threshold` is the low-confidence threshold the fields are held to.

    **For a name a form has once, the first window whose confidence is at or above the
    threshold wins**: a title is at the start of a form, and a footer that repeats it is on
    every page. **If no window reaches the threshold, the highest confidence wins** (the
    first of equals), so a doubtful early read does not beat a confident later one. The
    winner's value, page and confidence are kept.

    Whether two values are the same is decided as a repeatable name's values are: case and
    spacing ignored. Windows that give the same value agree, and nothing is noted. Windows
    that give **different values** disagree: the winner is kept, and marked (`disagreed`).

    A repeatable name keeps each different value once, the first time it is given."""
    single: dict[str, list[Found]] = {}
    many: dict[tuple[str, str], Found] = {}
    for window in windows:
        for found in window:
            if found.name in spec.repeatable:
                many.setdefault((found.name, grounding.normalise(found.value)), found)
            else:
                single.setdefault(found.name, []).append(found)
    chosen: list[Found] = []
    disagreed = 0
    for given in single.values():
        winner = next((f for f in given if f.confidence >= threshold), None)
        if winner is None:
            # `max` keeps the first of equals.
            winner = max(given, key=lambda f: f.confidence)
        value = grounding.normalise(winner.value)
        if any(grounding.normalise(f.value) != value for f in given):
            winner = dataclasses.replace(winner, disagreed=True)
            disagreed += 1
        chosen.append(winner)
    order = {name: index for index, name in enumerate(spec.kinds)}
    fields = [*chosen, *many.values()]
    fields.sort(key=lambda f: (order[f.name], f.page, f.value))
    return fields, disagreed


def stored_whole(
    results: Sequence[tuple[Part, Sequence[Found]]],
    envelope_ids: Sequence[str] = (),
) -> tuple[list[tuple[Part, list[Found]]], int]:
    """The forms' fields with one exception to masking applied, and how many fields it
    changed (owner, 2026-12-01).

    A general form's reference number that equals, as a code, an identifier this document
    already stores whole is stored whole too: the same value is in the database beside it,
    so its last four characters would hide nothing. Looked at once every form is read, over
    the whole document, so the order of the forms does not matter. Decided from the values
    alone, never from a label a model gave. It reaches a general form's reference numbers
    and no other sensitive name: a tax ID, an identity document number and a bank number
    stay masked whatever they equal.

    `envelope_ids` (owner, 2026-12-04): the envelope IDs the signers step stored whole,
    an audit trail's that is on its own pages and each envelope stamp read by rule. The
    extract step reads no audit-trail page, so without them a reference number that is
    the document's envelope ID stayed masked beside the same ID stored whole. With none
    handed on, nothing is stored whole for them."""
    whole = {
        code
        for part, fields in results
        for f in fields
        if not f.sensitive
        and FORMS[part.form_type].kinds[f.name] == CODE
        and (code := grounding.code(f.value))
    }
    whole |= {code for value in envelope_ids if (code := grounding.code(value))}
    changed = 0
    out: list[tuple[Part, list[Found]]] = []
    for part, fields in results:
        kept: list[Found] = []
        for f in fields:
            if (
                part.form_type == GENERAL_FORM
                and f.name == REFERENCE_NUMBER
                and f.sensitive
                and grounding.code(f.value) in whole
            ):
                f = dataclasses.replace(f, sensitive=False, unmasked=True)
                changed += 1
            kept.append(f)
        out.append((part, kept))
    return out, changed


def write_fields_object(
    target: Path,
    *,
    doc: Document,
    text_version: str,
    model_version: str | None,
    parts: Sequence[tuple[Part, Sequence[Found]]],
    trail: Mapping[str, Any] | None,
) -> None:
    """The fields object: the tenant's own copy, with every value whole."""
    value = {
        "schema": OBJECT_SCHEMA,
        "document_id": str(doc.document_id),
        "attempt": doc.attempt,
        "text_version_id": text_version,
        "schema_version": SCHEMA_VERSION,
        "model_version": model_version,
        "parts": [
            {
                "part_id": str(part.id),
                "form_type": part.form_type,
                "start_page": part.start_page,
                "end_page": part.end_page,
                "method": part.method,
                "confidence": part.confidence,
                "fields": [
                    {
                        "name": f.name,
                        "label": f.label,
                        "value": f.value,
                        "page": f.page,
                        # The page the model cited, where code set another: the
                        # quote is on `page` and was not on this one.
                        "page_cited": f.page_cited,
                        "confidence": f.confidence,
                        "quote": f.quote,
                        "grounded": f.grounded,
                        # Which of the two rules held, and how a grounded value was found:
                        # by its quote, or on the page itself (the looser check).
                        "quote_on_page": f.quote_on_page,
                        "quote_by_words": f.quote_by_words,
                        "value_in_quote": f.value_in_quote,
                        "grounded_by": f.grounded_by,
                        "text_layer_match": f.text_layer_match,
                        "sensitive": f.sensitive,
                        # A reference number kept whole because the document already stores
                        # the same value whole.
                        "unmasked": f.unmasked,
                        # The windows of a long form gave different values for it; this
                        # is the winning window's.
                        "parts_disagreed": f.disagreed,
                        # Why it is stored as the page writes it, if it is (`normal`).
                        "as_written": f.as_written,
                        # For a value that is not grounded: how its quote and its page
                        # differ, in numbers and fixed codes.
                        "not_grounded_evidence": f.evidence,
                        # Whether the label it is stored under is the one by the value.
                        "label_check": f.label_check,
                    }
                    for f in fields
                ],
            }
            for part, fields in parts
        ],
        "audit_trail": trail,
    }
    target.write_bytes(json.dumps(value, separators=(",", ":")).encode("utf-8"))


@dataclass
class FormsRead:
    """What reading a set of forms gave: each form's fields, checked; why a person should
    look (`review`: reasons and notes together, as codes); the answers, for the calls they
    cost; and the counts a step's record is made from."""

    results: list[tuple[Part, list[Found]]]
    review: set[str]
    answers: list[ask.Answer[Checked]]
    every: list[Found]
    ungrounded: int
    loosely: int
    low: int
    corrected: int
    disagreed: int
    unmasked: int
    empty: int
    blank: int
    beside_blank: int
    too_many: int
    outside: int
    by_position: int
    under_another: int
    role_differs: int
    after_blank: int


def read_forms(
    texts: PageTexts,
    forms: Sequence[Part],
    *,
    model: Callable[[], WorkerModel],
    asker: Callable[[Sequence[ask.Question[Checked]]], list[ask.Answer[Checked]]],
    date_order: str | None,
    threshold: float,
    whole: Callable[[list[tuple[Part, list[Found]]]], tuple[list[tuple[Part, list[Found]]], int]],
) -> FormsRead:
    """Read each form's fields from its pages: one question a window, each answer checked,
    each value grounded against its page, the windows of a long form merged. For a
    document's attempt (`extract`) and for a draft package's read alike: `asker` asks the
    questions and records every call that was billed; `model()` is the tenant's ingest
    model, asked for only if there is a form to read.

    Nothing here writes anything, and nothing of a page or an answer is logged."""
    review: set[str] = set()

    # One question a window; `asked` says which part and pages each belongs to.
    questions: list[ask.Question[Checked]] = []
    # With each: the pages its call showed, for a field cited to the wrong one of them.
    asked: list[tuple[int, FormSpec, tuple[int, ...]]] = []
    for index, part in enumerate(forms):
        spec = FORMS[part.form_type]
        pages = list(range(part.start_page, part.end_page + 1))
        # For a model with a higher price for long prompts, a window is also sized in
        # bytes (owner, 2026-12-04). For any other model: nothing, as before.
        room = ask.text_room(
            model(),
            instructions=instructions(spec),
            tool=TOOLS[part.form_type],
        )
        for window in ask.windows(texts, pages, max_bytes=room):
            if window.cut:
                review.add(PAGE_TEXT_TRUNCATED)

            def check(
                given: Mapping[str, Any],
                spec: FormSpec = spec,
                shown: tuple[int, ...] = window.pages,
            ) -> Checked:
                return _check(spec, shown, given)

            questions.append(
                ask.Question(
                    step=STEP,
                    instructions=instructions(spec),
                    block=ask.window_block(window),
                    tool=TOOLS[part.form_type],
                    max_tokens=MAX_OUTPUT_TOKENS,
                    page=window.first,
                    check=check,
                    again_notes={LIST_TOO_LONG: TOO_MANY_RETRY},
                )
            )
            asked.append((index, spec, tuple(window.pages)))
    answers = asker(questions) if questions else []

    per_part: list[list[list[Found]]] = [[] for _ in forms]
    answered = [True] * len(forms)
    dropped = 0
    # Entries returned with no value at all: a field that is not there, said the long way.
    # Left out, counted, never flagged (every field is optional).
    empty = 0
    blank = 0
    beside_blank = 0
    too_many = 0
    # Fields left out because they named a page their call was not shown.
    outside = 0
    for (index, spec, shown), answer in zip(asked, answers, strict=True):
        if answer.value is None:
            answered[index] = False
            if not answer.skipped and answer.refused and answer.refused[-1] == LIST_TOO_LONG:
                # Too long twice: the form keeps no fields, with a note of its own.
                too_many += 1
                review.add(TOO_MANY_VALUES)
                continue
            review.add(EXTRACTION_INCOMPLETE if answer.skipped else VALIDATION_FAILED)
            continue
        outside += answer.value.page_not_shown
        given, blanks, beside = without_blank_marks(
            [raw for raw in answer.value.fields if raw.value.strip()]
        )
        empty += len(answer.value.fields) - len(given) - blanks
        blank += blanks
        beside_blank += beside
        found = [_found(spec, texts, raw, date_order, shown) for raw in given]
        per_part[index].append(label_checked(spec, texts, [f for f in found if f is not None]))
        dropped += sum(1 for f in found if f is None)
    if dropped:
        review.add(VALUE_DROPPED)
    if beside_blank:
        review.add(VALUE_BESIDE_A_BLANK)
    if outside:
        review.add(PAGE_NOT_SHOWN)

    results: list[tuple[Part, list[Found]]] = []
    disagreed = 0
    for index, part in enumerate(forms):
        fields, differing = merged(FORMS[part.form_type], per_part[index], threshold=threshold)
        disagreed += differing
        results.append((part, fields))
        if part.form_type == GENERAL_FORM and not fields and answered[index]:
            review.add(EMPTY_FORM)
    # Every form is read: what the caller stores whole stays whole (`whole`: a document's
    # attempt gives `stored_whole`; a package's read unmasks nothing).
    results, unmasked = whole(results)
    results, role_differs, after_blank = role_checked(texts, results)
    every = [f for _part, fields in results for f in fields]
    ungrounded = sum(1 for f in every if not f.grounded)
    loosely = sum(1 for f in every if f.grounded_by == grounding.BY_PAGE)
    low = sum(1 for f in every if f.confidence < threshold)
    # Fields whose page code set, because their quote is on another page of the form.
    corrected = sum(1 for f in every if f.page_cited is not None)
    if ungrounded:
        review.add(UNGROUNDED_VALUE)
    if loosely:
        review.add(GROUNDED_LOOSELY)
    # A value stored as the page writes it, because nothing may choose its form for it.
    review.update(f.as_written for f in every if f.as_written is not None)
    # Two notes, each for its own thing (owner, 2026-12-01): a field under the threshold,
    # and a field the windows of a long form gave different values for. The step's notes
    # and the rows' marks then agree.
    if low:
        review.add(LOW_CONFIDENCE)
    if disagreed:
        review.add(PARTS_DISAGREED)
    # A note of its own (owner, 2026-12-04): the row says which field and which page.
    if corrected:
        review.add(PAGE_CORRECTED)
    # Owner, 2026-12-06: a note for a value found under its label in a header table, and a
    # reason for review for one printed by another label than its own.
    by_position = sum(1 for f in every if f.grounded_by == grounding.BY_POSITION)
    under_another = sum(1 for f in every if f.label_check == positions.ANOTHER_LABEL)
    if by_position:
        review.add(GROUNDED_BY_POSITION)
    if under_another:
        review.add(VALUE_UNDER_ANOTHER_LABEL)
    if role_differs:
        review.add(ROLE_TERM_DIFFERS)
    return FormsRead(
        results=results,
        review=review,
        answers=answers,
        every=every,
        ungrounded=ungrounded,
        loosely=loosely,
        low=low,
        corrected=corrected,
        disagreed=disagreed,
        unmasked=unmasked,
        empty=empty,
        blank=blank,
        beside_blank=beside_blank,
        too_many=too_many,
        outside=outside,
        by_position=by_position,
        under_another=under_another,
        role_differs=role_differs,
        after_blank=after_blank,
    )


def extract(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    if source.parts is None or source.text_version is None:
        raise NotInHand
    forms = [part for part in source.parts if part.form_type != AUDIT_TRAIL]
    threshold = deps.extract.field_threshold
    got = read_forms(
        texts,
        forms,
        model=lambda: ask.model_in_hand(deps, source),
        asker=lambda questions: ask.ask(deps, doc, source, questions),
        date_order=deps.extract.date_order,
        threshold=threshold,
        # A reference number the document already stores whole stays whole.
        whole=lambda results: stored_whole(results, source.envelope_ids),
    )
    results, review, answers, every = got.results, got.review, got.answers, got.every
    ungrounded, loosely, low, corrected = got.ungrounded, got.loosely, got.low, got.corrected
    disagreed, unmasked, empty, blank = got.disagreed, got.unmasked, got.empty, got.blank
    beside_blank, too_many, outside = got.beside_blank, got.too_many, got.outside
    by_position, under_another = got.by_position, got.under_another
    role_differs, after_blank = got.role_differs, got.after_blank

    with deps.engine.begin() as conn:
        current = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
    if current is None:
        # "Process again" started a newer attempt meanwhile: this one writes nothing.
        log.warning("superseded while extracting; nothing written", extra=doc.fields)
        return NOT_ELIGIBLE

    model_version = None if source.model is None else source.model.profile_id
    target = source.private / "fields.json"
    # The audit-trail parts are in the object too, with no fields of this step's.
    by_id = {part.id: fields for part, fields in results}
    write_fields_object(
        target,
        doc=doc,
        text_version=source.text_version,
        model_version=model_version,
        parts=[(part, by_id.get(part.id, [])) for part in source.parts],
        trail=source.trail,
    )
    # Fresh credentials: the ones the PDF was downloaded with may have run out.
    storage = deps.storage()
    version = storage.objects.upload(
        storage.context.fields_key(doc.document_id), target, CONTENT_TYPE
    )
    if not version:
        raise RuntimeError("the fields object has no version ID")

    rows = [
        {
            "tenant": doc.tenant_id,
            "document": doc.document_id,
            "attempt": doc.attempt,
            "part": part.id,
            "field": f.field,
            # A sensitive value: its last four characters, and no more, leave the bucket.
            "value": json_text(masked(f.value) if f.sensitive else f.value),
            "page": f.page,
            "confidence": f.confidence,
            "schema": SCHEMA_VERSION,
            "version": model_version,
            "grounded": f.grounded,
            "layer": f.text_layer_match,
            "masked": f.sensitive,
            "by": f.grounded_by,
            "disagreed": f.disagreed,
            # Whether the label it is stored under is the one by the value: a code.
            "label_check": f.label_check if f.grounded else None,
            # Which rule refused a value that is not grounded: a code, never a quote.
            "why": not_grounded_why(f.grounded, f.quote_on_page, f.value_in_quote),
            # The quote is on its page by its words; and the page the model cited, where
            # code set another. A true or false and a page number: never a quote.
            "by_words": f.quote_by_words,
            "cited": f.page_cited,
            # How a value that is not grounded differs from its page: numbers and fixed
            # codes, made through `FieldEvidence`. Never a quote, never a value.
            "evidence": None if f.grounded or f.evidence is None else json.dumps(f.evidence),
            # What kind of value it is, by the form's own schema (migration 0031): what the
            # database reads the typed value from. Nothing for a name the schema lacks.
            "kind": FORMS[part.form_type].kinds.get(f.name),
        }
        for part, fields in results
        for f in fields
    ]
    detail = {
        "parts": len(forms),
        "fields": len(every),
        # The fields a person should look at: those not found on the page. A low confidence
        # is a note (owner, 2026-11-30), and so is a value stored as written.
        "fields_flagged": ungrounded,
        "fields_ungrounded": ungrounded,
        # Which of the two rules failed, each counted over every field (owner, 2026-12-01),
        # whether or not the looser check then grounded the value. Counts only.
        "fields_quote_not_on_page": sum(1 for f in every if not f.quote_on_page),
        "fields_value_not_in_quote": sum(1 for f in every if not f.value_in_quote),
        # Quotes found on their page by their words and not as written. A count only.
        "fields_quote_by_words": sum(1 for f in every if f.quote_by_words),
        "fields_grounded_loosely": loosely,
        # Reference numbers stored whole because the document already stores the value whole.
        "fields_unmasked": unmasked,
        "fields_low_confidence": low,
        "fields_disagreed": disagreed,
        "fields_empty": empty,
        "fields_blank": blank,
        "fields_beside_a_blank": beside_blank,
        "forms_too_many_values": too_many,
        # Fields left out because they named a page their call was not shown.
        "fields_page_not_shown": outside,
        # Fields cited to a page that does not print their quote, and put on the first
        # page of the form that does (owner, 2026-12-04).
        "fields_page_corrected": corrected,
        # Amounts and whole numbers confirmed by a number in brackets read as a
        # restatement of the words before it, not as a negative (owner, 2026-12-01).
        "fields_restated": sum(1 for f in every if f.restated),
        # Found under their label in a header table; printed by another label (owner,
        # 2026-12-06).
        "fields_grounded_by_position": by_position,
        "fields_under_another_label": under_another,
        "fields_role_term_differs": role_differs,
        "terms_after_blank": after_blank,
        "model_calls": sum(answer.calls for answer in answers),
        "model_retries": sum(answer.retries for answer in answers),
        # Why each answer the step refused was refused: a fixed code to a count, and
        # nothing of an answer (owner, 2026-12-05).
        "answers_refused": ask.refused_counts(answers),
        # Two lists (owner, 2026-11-30): reasons for review, and notes, which never are one.
        "review": sorted(review - NOTE_CODES),
        "notes": sorted(review & NOTE_CODES),
        # The threshold the fields were held to, so a reader can mark the same ones.
        "field_threshold": threshold,
        "version_id": version,
    }
    with deps.engine.begin() as conn:
        # The content pointer stays where it is: `embed`, the last content step, moves it
        # (stage 4b). The row is locked so that "Process again" cannot start a newer attempt
        # under this write.
        mine = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt FOR UPDATE"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
        if mine is None:
            raise RuntimeError("the document is no longer this attempt's to write")
        if rows:
            conn.execute(FIELD_ROW, rows)
        event(conn, doc, STEP, CONTINUE, detail)
    # For `embed`: the fields version the pointer will carry, and the reasons for review
    # (never the notes) the final status is made from.
    source.fields_version = version
    source.review.update(review - NOTE_CODES)
    # For a document type's required fields (owner, 2026-12-07): every stored field's
    # name and, for a general form, its label. In memory only.
    source.field_names = frozenset({f.name for f in every} | {f.label for f in every if f.label})
    numbers = {k: v for k, v in detail.items() if isinstance(v, int) and not isinstance(v, bool)}
    log.info("fields extracted", extra={**doc.fields, **numbers})
    return CONTINUE
