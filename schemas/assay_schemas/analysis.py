"""Contract Analysis (owner, 2026-12-25): the finding codes, the model's one tool, and the
findings record.

An analysis reads several documents of one applicant and says where they disagree or
raise a concern. **Findings only**: it never says approve, decline, fraud or forged, never
recommends anything about the loan, and never scores the applicant.

Three things live here, shared by the API (which runs an analysis) and the tests:

- **The fixed lists**: a finding's code, what it concerns, which check made it.
- **The model's one tool** (`ReportIn`): the model adds what code cannot see, and may
  answer only with findings of these codes, each with the places it rests on (a document's
  label, a page, the quoted words). Code then checks every quote against its page.
- **The findings record** (`FindingRecord`): what the database keeps of a finding. **A
  fixed code, what it concerns, evidence as codes and numbers, and the check's version.
  No word of a document, no value, no quote and no sentence**: the commentary's words and
  every value stay in the tenant's bucket only. That is the class's own shape, as the
  evidence classes' is (`assay_schemas.evidence`).
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from assay_schemas import envelopes as envelope_rules
from assay_schemas.extraction import FormType, strict_schema

# The version of the checks and of the tool's words. Raise it with any change to what a
# check compares, to a threshold, to a finding code's meaning or to the instructions.
# 2 (owner, 2026-12-26): the audit trail's checks, the check digits of a machine-readable
# zone, and the fixed code for text addressed to the reader, with its instruction.
CHECK_VERSION = 2

# --- The fixed lists ------------------------------------------------------------------------

FindingCode = Literal[
    # The same fact is stated differently in two places.
    "name_differs",
    "employer_differs",
    "income_differs",
    "amount_differs",
    "birth_date_differs",
    "date_differs",
    "address_differs",
    "identifier_differs",
    # One document says something another contradicts, and no code above names the fact.
    "statement_contradicted",
    # Figures that should add up do not.
    "figures_do_not_add_up",
    # Dates that should follow each other do not.
    "dates_out_of_order",
    # A document's own printed expiry date is before the day of the analysis.
    "document_expired",
    # A document refers to something it does not show, or leaves blank what it asks for.
    "content_missing",
    # A concern no code above names.
    "other_concern",
    # A page holds text that tells whoever reads or reviews the documents what to do, report,
    # conclude or ignore (owner, 2026-12-26). The model reports it and code places it; the
    # finding's sentence is code's own, never the model's.
    "text_addressed_to_reader",
    # An audit trail gives one email address for two signers it names differently.
    "signers_share_email",
    # An audit trail's signer is not the applicant a loan application names: no signer has
    # the applicant's name, or the signer with that name has another email address.
    "signer_differs_from_applicant",
    # A check digit of an identity document's machine-readable zone does not match the
    # characters it checks, as the page's text was read.
    "check_digits_do_not_match",
]
FINDING_CODES: tuple[str, ...] = get_args(FindingCode)
READER_TEXT = "text_addressed_to_reader"

# The codes a model may give. A printed expiry date against today's date is code's own
# arithmetic: a model is never asked what day it is.
ModelCode = Literal[
    "name_differs",
    "employer_differs",
    "income_differs",
    "amount_differs",
    "birth_date_differs",
    "date_differs",
    "address_differs",
    "identifier_differs",
    "statement_contradicted",
    "figures_do_not_add_up",
    "dates_out_of_order",
    "content_missing",
    "other_concern",
    "text_addressed_to_reader",
]
MODEL_CODES: tuple[str, ...] = get_args(ModelCode)

# A conflict is two places that disagree; a concern is anything else. The page groups its
# findings by this, and a conflict needs two places.
CONFLICT, CONCERN = "conflict", "concern"
Kind = Literal["conflict", "concern"]
CONFLICTS: frozenset[str] = frozenset(
    {
        "name_differs",
        "employer_differs",
        "income_differs",
        "amount_differs",
        "birth_date_differs",
        "date_differs",
        "address_differs",
        "identifier_differs",
        "statement_contradicted",
        "signer_differs_from_applicant",
    }
)


def kind_of(code: str) -> str:
    return CONFLICT if code in CONFLICTS else CONCERN


Subject = Literal[
    "applicant_name",
    "employer",
    "income",
    "pay",
    "loan_amount",
    "amount",
    "birth_date",
    "date",
    "address",
    "identity_document",
    "identifier",
    "other",
    # Who signed and when, as an e-signature audit trail states it (owner, 2026-12-26).
    "signing",
]
SUBJECTS: tuple[str, ...] = get_args(Subject)

# What a finding of the model's concerns, by its code. The model gives a code and nothing
# else to say it: asked for a code and a subject, it wrote codes of its own from the two
# (measured 2026-12-25). A finding of code's own names its subject itself.
SUBJECT_OF: dict[str, str] = {
    "name_differs": "applicant_name",
    "employer_differs": "employer",
    "income_differs": "income",
    "amount_differs": "amount",
    "birth_date_differs": "birth_date",
    "date_differs": "date",
    "address_differs": "address",
    "identifier_differs": "identifier",
    "statement_contradicted": "other",
    "figures_do_not_add_up": "amount",
    "dates_out_of_order": "date",
    "content_missing": "other",
    "other_concern": "other",
    "text_addressed_to_reader": "other",
}

Source = Literal["code", "model"]
CODE, MODEL = "code", "model"

# What code compared, for a finding of code's own. A fixed code, never a value.
Relation = Literal[
    # Values that should be the same in two documents.
    "same_in_both",
    # Gross pay less deductions is the net pay.
    "gross_less_deductions_is_net",
    # A yearly income is twelve times the monthly one of the same document.
    "annual_is_twelve_monthly",
    # A pay stub's gross pay, brought to a year by its pay period, is the stated yearly income.
    "stated_income_matches_pay",
    # A period's end is not before its start.
    "end_not_before_start",
    # An expiry date is not before the day of the analysis.
    "not_expired_today",
    # An audit trail gives each signer an email address of their own.
    "one_email_a_signer",
    # A signer of the audit trail has the name of the loan application's applicant.
    "signer_is_applicant",
    # The signer with the applicant's name has the applicant's email address.
    "signer_email_is_applicants",
    # The document is not recorded as completed before a signer signed.
    "completed_after_signing",
    # A signer does not sign before the document was sent to that signer.
    "sent_before_signing",
    # Each check digit of a machine-readable zone matches the characters it checks.
    "check_digits_match",
]
RELATIONS: tuple[str, ...] = get_args(Relation)

# --- Limits ---------------------------------------------------------------------------------

# The most documents one analysis reads, and the most pages over all of them.
MAX_DOCUMENTS = 12
MAX_PAGES = 120
# The most findings a model may give, the most places a finding rests on, and the lengths of
# its words. A reply over any of them is no answer.
MAX_MODEL_FINDINGS = 30
MAX_PLACES = 4
MAX_STATEMENT_CHARS = 400
MAX_QUOTE_CHARS = 300
MAX_LABEL_CHARS = 8

TOOL_NAME = "report_findings"
TOOL_DESCRIPTION = (
    "Report each conflict or concern found among the documents, with the places it rests on."
)

# --- The model's one tool -------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PlaceIn(_Strict):
    """One place a finding rests on: a document by its label in the data, a page of it, and
    the words quoted from that page."""

    document: Annotated[str, Field(min_length=1, max_length=MAX_LABEL_CHARS)]
    page: Annotated[StrictInt, Field(ge=1, le=100_000)]
    quote: Annotated[str, Field(min_length=1, max_length=MAX_QUOTE_CHARS)]


class FindingIn(_Strict):
    code: ModelCode
    statement: Annotated[str, Field(min_length=1, max_length=MAX_STATEMENT_CHARS)]
    places: Annotated[list[PlaceIn], Field(min_length=1, max_length=MAX_PLACES)]


class ReportIn(_Strict):
    findings: Annotated[list[FindingIn], Field(max_length=MAX_MODEL_FINDINGS)]


TOOL_SCHEMA: dict[str, Any] = strict_schema(ReportIn)

# --- Words a finding may never use ----------------------------------------------------------

# A finding says what the documents state. It never says what to do about the loan, never
# judges the applicant and never names a crime (owner, 2026-12-25, rule 1; the analysis API
# spec's word list, 8b.10). A model's statement with one of these is not shown.
FORBIDDEN_WORDS: tuple[str, ...] = (
    "approve",
    "approved",
    "approval",
    "decline",
    "declined",
    "deny",
    "denied",
    "reject",
    "rejected",
    "recommend",
    "recommended",
    "recommendation",
    "recommends",
    "fraud",
    "fraudulent",
    "forged",
    "forgery",
    "fake",
    "faked",
    "falsified",
    "counterfeit",
    "tampered",
    "suspicious",
    "untrustworthy",
    "trustworthy",
    "creditworthy",
    "score",
    "rating",
    "verified",
    "authentic",
    "genuine",
    "valid",
    "invalid",
    "trusted",
)
_FORBIDDEN = re.compile(
    r"(?<![A-Za-z])(?:"
    + "|".join(sorted(FORBIDDEN_WORDS, key=len, reverse=True))
    + r")(?![A-Za-z])",
    re.IGNORECASE,
)


def forbidden_word(text: str) -> str | None:
    """The first word of `text` a finding may not use, in lower case; nothing if it has
    none. Whole words only: "validity" and "scored" are other words."""
    found = _FORBIDDEN.search(text)
    return found[0].lower() if found else None


# --- The findings record --------------------------------------------------------------------

Count = Annotated[StrictInt, Field(ge=0, le=1_000_000)]
Ordinal = Annotated[StrictInt, Field(ge=1, le=MAX_DOCUMENTS)]
PageNo = Annotated[StrictInt, Field(ge=1, le=100_000)]


class RecordedPlace(_Strict):
    """A place by numbers: the document's place in the analysis's own list of documents
    (`analysis_documents.seq`) and a page of it."""

    document: Ordinal
    page: PageNo


class FindingRecord(_Strict):
    """What the database keeps of one finding: codes and numbers only.

    `places`: where it rests, as numbers. `values`: how many values or quoted places were
    compared. `distinct`: how many of them differ from each other (for a conflict code's own
    check). `relation`: what code compared, for a finding of code's own. `by_words`: whether
    any quote was found by its words and not as written."""

    source: Source
    places: Annotated[list[RecordedPlace], Field(min_length=1, max_length=8)]
    values: Count
    distinct: Count
    relation: Relation | None = None
    by_words: StrictBool = False


def recorded(raw: Any) -> FindingRecord | None:
    """A stored record as the class accepts it, or nothing: a record with anything else in
    it is not sent in part."""
    try:
        return FindingRecord.model_validate(raw)
    except ValueError:
        return None


# --- The overview (owner, 2026-12-27) ---------------------------------------------------------
#
# What code says above the findings: what the group of documents holds, and for each thing
# it compares across them, which documents gave a value and whether those values agree,
# differ or were not compared. **Fixed codes and places in the analysis's own list of
# documents: no value, no name and no word of a document.** It is written by code alone,
# never by a model.

# The things code compares across the documents, in the order they are shown.
Compared = Literal[
    # The applicant's name: a loan application's, a pay stub's employee, an identity document's.
    "applicant_name",
    # The employer: a loan application's and a pay stub's.
    "employer",
    # The date of birth: a loan application's and an identity document's.
    "birth_date",
    # The income a loan application states, against a pay stub's pay for its period.
    "income",
    # An audit trail's signers, against the applicant a loan application names.
    "signer",
]
COMPARED: tuple[str, ...] = get_args(Compared)

# What code found for a thing. `not_compared`: fewer than two documents gave what the check
# needs, or the check could not place what it read.
State = Literal["agree", "differ", "not_compared"]
STATES: tuple[str, ...] = get_args(State)

MAX_FORMS_HELD = 8


class Held(_Strict):
    """One document of the group and the kinds of form found in it, by their fixed types."""

    document: Ordinal
    forms: Annotated[list[FormType], Field(max_length=MAX_FORMS_HELD)]


class ComparedThing(_Strict):
    """One thing code compares: the documents that gave a value for it, and the result."""

    subject: Compared
    documents: Annotated[list[Ordinal], Field(max_length=MAX_DOCUMENTS)]
    state: State


class Overview(_Strict):
    holds: Annotated[list[Held], Field(max_length=MAX_DOCUMENTS)]
    compared: Annotated[list[ComparedThing], Field(max_length=len(COMPARED))]


def overview_of(raw: Any) -> Overview | None:
    """A stored overview as the class accepts it, or nothing: never sent in part."""
    try:
        return Overview.model_validate(raw)
    except ValueError:
        return None


# --- The check against an envelope type (owner, 2026-12-27) -----------------------------------
#
# The person running an analysis may choose one of the tenant's envelope types. Code then
# says, for the group of documents: which of the type's forms are present, and which
# required fields of its forms are filled. **By code alone: nothing of a tenant's type goes
# to a model.** A form's title and a field's name are the tenant's own wording: this record
# is kept with the commentary in the tenant's bucket and in no database row. The audit row
# has the type's ID, its version and two counts.

TYPE_CHECK_VERSION = 1

FormState = Literal["present", "not_found"]
FieldState = Literal["filled", "not_filled"]
FORM_STATES: tuple[str, ...] = get_args(FormState)
FIELD_STATES: tuple[str, ...] = get_args(FieldState)

# The most places shown for one filled field.
MAX_FIELD_PLACES = 4
MAX_CHECKED_FIELDS = envelope_rules.ENVELOPE_FORMS_MAX * envelope_rules.FORM_FIELDS_MAX

Position = Annotated[StrictInt, Field(ge=1, le=10_000)]


class CheckedForm(_Strict):
    """One form of the envelope type: its place in the type, its title (a tenant's own form)
    or its fixed type (a built-in form), whether the type expects it, and the documents of
    the group that hold it."""

    position: Position
    title: Annotated[str, Field(max_length=envelope_rules.TITLE_MAX)]
    built_in: FormType | None = None
    expected: StrictBool
    state: FormState
    documents: Annotated[list[Ordinal], Field(max_length=MAX_DOCUMENTS)]


class CheckedField(_Strict):
    """One required field of a form of the type: the form's place, the field's name, and
    where a value was stored under that name."""

    form: Position
    name: Annotated[str, Field(min_length=1, max_length=envelope_rules.FIELD_NAME_MAX)]
    state: FieldState
    places: Annotated[list[RecordedPlace], Field(max_length=MAX_FIELD_PLACES)]


class TypeCheck(_Strict):
    version: StrictInt
    envelope_type_id: Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]
    envelope_type_version: Annotated[StrictInt, Field(ge=1)]
    code: Annotated[str, Field(min_length=1, max_length=10)]
    title: Annotated[str, Field(max_length=envelope_rules.TITLE_MAX)]
    forms: Annotated[list[CheckedForm], Field(max_length=envelope_rules.ENVELOPE_FORMS_MAX)]
    fields: Annotated[list[CheckedField], Field(max_length=MAX_CHECKED_FIELDS)]
    # Expected forms that were not found, and required fields that were not filled.
    forms_missing: Count
    fields_missing: Count


def type_check_of(raw: Any) -> TypeCheck | None:
    """A stored check as the class accepts it, or nothing: never sent in part."""
    try:
        return TypeCheck.model_validate(raw)
    except ValueError:
        return None


# Why a model's finding was not shown. A code to a count, in the analysis's own row.
DropReason = Literal[
    # Not a finding as the tool's class takes one: a code that is not in the list, a key
    # the tool does not have, a text over its length. Dropped by itself; the rest stands.
    "not_valid",
    # A quote is not on the page it names, or names a document or page that is not in the data.
    "not_grounded",
    # A conflict that rests on fewer than two places.
    "one_place_only",
    # A statement with a word a finding may not use.
    "wording",
    # A statement with a number that none of its own quotes shows.
    "number_not_in_quotes",
    # The same code and the same documents as a finding code already made.
    "duplicate",
]
DROP_REASONS: tuple[str, ...] = get_args(DropReason)
