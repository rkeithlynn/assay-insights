"""What the extraction model is asked for, and what is accepted of its answer (BUILD_SPEC.md
section 8, steps 6 to 8; build step 6, second half, stage 3b).

Every class here is used twice, as section 8 asks: `strict_schema(cls)` is the one tool a
request offers, and the same class validates the tool call that comes back. A reply is content
chosen by a model that read content chosen by whoever made a PDF: nothing in it is trusted
until this module and the worker's own checks have passed it.

- **The shape is deliberately plain**, so that one request shape works on every catalog model
  with a `strict` tool: objects, arrays, strings, numbers and enums; every property required;
  no unions and no optional values. A value the document does not have is left out of the
  list (a form's fields) or sent as an empty string (an audit trail's).
- **A form's answer is a list of fields**, each with its `name` (one of the form's own),
  `value`, `page`, `confidence` and a short `quote` from the page, which the worker's
  grounding check looks for. Lengths, ranges and list sizes are checked here, by the class:
  the tool's schema cannot carry them.
- **Four form schemas** (section 8): `LoanApplication`, `Paystub`, `IdDocument` and the
  fallback `GeneralForm`. The audit trail is read by `AuditTrail` (step 7), and pages are
  assigned to forms by `PageAssignments` (step 6).
- **Sensitive fields** (owner, 2026-11-29): government ID, account and routing numbers and a
  general form's reference numbers. The worker keeps them whole only in the tenant's fields
  object; `FormSpec.sensitive` says which they are.

No model ID, prompt or instruction is here: only shapes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# The version of these schemas, kept with every extracted field (`schema_version`).
# 2 (owner, 2026-12-05): a sixth kind, `percent`; a general form has the name `rate`;
# a loan application's `interest_rate` is of that kind and no longer an amount. **A
# row written under 1 is left as it is**: nothing rewrites a stored value.
SCHEMA_VERSION = "2"

# The five kinds of part a document is split into (step 6). Fixed: a page is always one of
# these, whatever a model says.
LOAN_APPLICATION = "loan_application"
PAYSTUB = "paystub"
ID_DOCUMENT = "id_document"
AUDIT_TRAIL = "audit_trail"
GENERAL_FORM = "general_form"
FormType = Literal["loan_application", "paystub", "id_document", "audit_trail", "general_form"]
FORM_TYPES: tuple[str, ...] = get_args(FormType)

# What kind of value a field holds: how the grounding check confirms it against its quote.
TEXT, DATE, AMOUNT, INTEGER, CODE = "text", "date", "amount", "integer", "code"
# A rate or percentage (owner, 2026-12-05): its number as the page writes it, never
# divided by a hundred. Its quote must show the number as a percentage.
PERCENT = "percent"
Kind = Literal["text", "date", "amount", "integer", "code", "percent"]

# The form a value of each kind is stored in (owner, 2026-11-30). Values stay text: this is
# what later reporting converts, so **a kind's stored form does not change without a
# decision**. Text and codes are stored as the page writes them and have no form here. A
# value that could not be put in its kind's form is stored as written, and flagged.
STORED_FORM: Mapping[str, re.Pattern[str]] = {
    # 2026-10-15
    DATE: re.compile(r"\d{4}-\d{2}-\d{2}"),
    # 250000.00, 6.125, -1000.00, 250000: digits, a point, the decimals the page shows.
    AMOUNT: re.compile(r"-?\d+(?:\.\d+)?"),
    # 360
    INTEGER: re.compile(r"-?\d+"),
    # 7.25 for "7.25%", 6.000 for "6.000 percent": the page's number, with the decimals
    # the page shows, and no percent sign. Never 0.0725.
    PERCENT: re.compile(r"-?\d+(?:\.\d+)?"),
}


# Notes and reasons for review are two kinds (owner, 2026-11-30). **A note describes the
# document and is never a reason for review**: a value stored as the page writes it, a date
# whose order nothing decides, a general form that gave no value, a field the model gave a
# low confidence (its number is not calibrated). Every other code a step records is a reason
# for review, which stage 4 applies. Notes are recorded in a list of their own (`notes`),
# never in `review`.
# How a grounded value was found (`extracted_fields.grounded_by`; owner, 2026-12-01): by its
# quote (the two grounding rules held), or on the page itself (the looser check).
GROUNDED_BY_QUOTE, GROUNDED_BY_PAGE = "quote", "page"
# Or by its place under its label in a header table, by the words' boxes (owner,
# 2026-12-06; migration 0024).
GROUNDED_BY_POSITION = "position"
# Whether the label a grounded value is stored under is the one beside, directly
# above or directly below it (owner, 2026-12-06; migration 0024). Only
# `another_label` is a reason for review.
LABEL_CHECKS = (
    "label_matches",
    "another_label",
    "no_label_near",
    "in_running_text",
    "positions_not_known",
    "own_label_not_printed",
    # A party bound by a defined term to another role than its label names (owner,
    # 2026-12-06; migration 0025): a reason for review of its own.
    "role_term_differs",
)
# Why a value is not grounded (`extracted_fields.not_grounded_why`; owner, 2026-12-03;
# migration 0020): which of the two grounding rules refused it. A code, never text: the
# quote is not on the named page; the quote does not confirm the value; or both.
QUOTE_NOT_ON_PAGE, VALUE_NOT_IN_QUOTE = "quote_not_on_page", "value_not_in_quote"
QUOTE_AND_VALUE = "quote_and_value"
NOT_GROUNDED_WHYS = (QUOTE_NOT_ON_PAGE, VALUE_NOT_IN_QUOTE, QUOTE_AND_VALUE)


def not_grounded_why(grounded: bool, quote_on_page: bool, value_in_quote: bool) -> str | None:
    """The code for a value that is not grounded, from the two rules each by itself.
    Nothing for a grounded value, however it was grounded."""
    if grounded:
        return None
    if not quote_on_page and not value_in_quote:
        return QUOTE_AND_VALUE
    if not quote_on_page:
        return QUOTE_NOT_ON_PAGE
    if not value_in_quote:
        return VALUE_NOT_IN_QUOTE
    return None


NOTE_CODES = frozenset(
    {
        "value_as_written",
        "date_order_unclear",
        "empty_form",
        "low_confidence",
        # A value grounded by the looser check, not by its quote (owner, 2026-12-01).
        "grounded_loosely",
        # The windows of a long form gave different values for a field (owner, 2026-12-01).
        "parts_disagreed",
        # A value was cited to a page of its form that does not print its quote, and is
        # shown on the first page of the form that does (owner, 2026-12-04).
        "page_corrected",
        # A form that listed more values than one form keeps, twice: none were kept from
        # it (owner, 2026-12-06).
        "too_many_values",
        # A value found under its label in a header table, by the words' boxes (owner,
        # 2026-12-06).
        "grounded_by_position",
    }
)


def in_stored_form(kind: str, value: str) -> bool:
    """Whether `value` is in its kind's stored form. Always true for a kind that has none."""
    pattern = STORED_FORM.get(kind)
    return pattern is None or pattern.fullmatch(value) is not None


MAX_VALUE_CHARS = 500
MAX_QUOTE_CHARS = 300
MAX_LABEL_CHARS = 80
MAX_FIELDS = 60
MAX_PAGES_PER_CALL = 40
# As much of a page as a model is shown when pages are assigned: it can copy no
# longer line. Evidence that is no line of the page is refused by the step's gate, not
# here, so a long quote never refuses a whole answer.
MAX_EVIDENCE_CHARS = 1_500
MAX_SIGNERS = 10
MAX_SIGNING_EVENTS = 100

# A value may be empty (owner, 2026-11-30): a model that returns a name with no value,
# where it should have left the name out, has that entry dropped. It is a field that is not
# there, and every field is optional: the answer is not refused and nothing is flagged.
Value = Annotated[str, StringConstraints(max_length=MAX_VALUE_CHARS)]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=MAX_QUOTE_CHARS)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=MAX_LABEL_CHARS)]
Short = Annotated[str, StringConstraints(max_length=200)]
PageNo = Annotated[int, Field(ge=1, le=100_000)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]

# The keywords a strict tool's schema may carry. Everything else Pydantic writes (titles,
# lengths, ranges, defaults) is left out of the tool and enforced by the class instead.
SCHEMA_KEYWORDS = frozenset(
    {"type", "properties", "required", "additionalProperties", "items", "enum", "description"}
)


class Strict(BaseModel):
    """Unknown keys are refused, and a number is never read from a string."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


# --- Step 6: which form each page belongs to ---------------------------------------------------


class PageAssignment(Strict):
    page: PageNo
    form_type: FormType
    confidence: Confidence
    # The page's own title line that names the form, copied from the page; empty for a
    # general form. Checked against the page's text by the split step.
    evidence: Annotated[str, StringConstraints(max_length=MAX_EVIDENCE_CHARS)]


class PageAssignments(Strict):
    pages: Annotated[list[PageAssignment], Field(max_length=MAX_PAGES_PER_CALL)]


# --- Step 8: a form's fields -------------------------------------------------------------------


class FieldValue(Strict):
    """One field as a model returns it. `name` is narrowed by each form's own class."""

    name: str
    value: Value
    page: PageNo
    confidence: Confidence
    # A few words copied from the page that show the value: checked against the page's text.
    quote: Quote


LoanApplicationField = Literal[
    "applicant_name",
    "applicant_date_of_birth",
    "applicant_ssn",
    "applicant_address",
    "applicant_phone",
    "applicant_email",
    "co_applicant_name",
    "employer_name",
    "annual_income",
    "monthly_income",
    "loan_number",
    "loan_amount",
    "loan_term_months",
    "interest_rate",
    "loan_purpose",
    "property_address",
    "application_date",
    "bank_account_number",
    "bank_routing_number",
]
PaystubField = Literal[
    "employee_name",
    "employee_ssn",
    "employer_name",
    "pay_period_start",
    "pay_period_end",
    "pay_date",
    "gross_pay",
    "deductions",
    "net_pay",
    "ytd_gross_pay",
    "ytd_net_pay",
    "deposit_account_number",
]
IdDocumentField = Literal[
    "full_name",
    "document_type",
    "document_number",
    "date_of_birth",
    "issue_date",
    "expiry_date",
    "issuing_authority",
    "address",
]
GeneralFormField = Literal["title", "party", "date", "amount", "rate", "reference_number"]


class LoanApplicationValue(FieldValue):
    name: LoanApplicationField


class PaystubValue(FieldValue):
    name: PaystubField


class IdDocumentValue(FieldValue):
    name: IdDocumentField


class GeneralFormValue(FieldValue):
    name: GeneralFormField
    # What the form itself calls the value ("Policy number", "Seller"): a general form's
    # fields have no names of their own.
    label: Label


class LoanApplication(Strict):
    fields: Annotated[list[LoanApplicationValue], Field(max_length=MAX_FIELDS)]


class Paystub(Strict):
    fields: Annotated[list[PaystubValue], Field(max_length=MAX_FIELDS)]


class IdDocument(Strict):
    fields: Annotated[list[IdDocumentValue], Field(max_length=MAX_FIELDS)]


class GeneralForm(Strict):
    fields: Annotated[list[GeneralFormValue], Field(max_length=MAX_FIELDS)]


@dataclass(frozen=True)
class FormSpec:
    """One form schema: its class, the tool's name, and what the worker needs to know about
    each field."""

    form_type: str
    model: type[Strict]
    tool: str
    title: str
    kinds: Mapping[str, str]
    # Whole only in the tenant's fields object; the database holds the last four characters.
    sensitive: frozenset[str] = frozenset()
    # A name that may appear more than once (a general form's parties, dates and amounts).
    repeatable: frozenset[str] = frozenset()


FORMS: Mapping[str, FormSpec] = {
    LOAN_APPLICATION: FormSpec(
        form_type=LOAN_APPLICATION,
        model=LoanApplication,
        tool="record_loan_application",
        title="loan application",
        kinds={
            "applicant_name": TEXT,
            "applicant_date_of_birth": DATE,
            "applicant_ssn": CODE,
            "applicant_address": TEXT,
            "applicant_phone": CODE,
            "applicant_email": TEXT,
            "co_applicant_name": TEXT,
            "employer_name": TEXT,
            "annual_income": AMOUNT,
            "monthly_income": AMOUNT,
            "loan_number": CODE,
            "loan_amount": AMOUNT,
            "loan_term_months": INTEGER,
            "interest_rate": PERCENT,
            "loan_purpose": TEXT,
            "property_address": TEXT,
            "application_date": DATE,
            "bank_account_number": CODE,
            "bank_routing_number": CODE,
        },
        sensitive=frozenset({"applicant_ssn", "bank_account_number", "bank_routing_number"}),
    ),
    PAYSTUB: FormSpec(
        form_type=PAYSTUB,
        model=Paystub,
        tool="record_paystub",
        title="paystub",
        kinds={
            "employee_name": TEXT,
            "employee_ssn": CODE,
            "employer_name": TEXT,
            "pay_period_start": DATE,
            "pay_period_end": DATE,
            "pay_date": DATE,
            "gross_pay": AMOUNT,
            "deductions": AMOUNT,
            "net_pay": AMOUNT,
            "ytd_gross_pay": AMOUNT,
            "ytd_net_pay": AMOUNT,
            "deposit_account_number": CODE,
        },
        sensitive=frozenset({"employee_ssn", "deposit_account_number"}),
    ),
    ID_DOCUMENT: FormSpec(
        form_type=ID_DOCUMENT,
        model=IdDocument,
        tool="record_id_document",
        title="identity document",
        kinds={
            "full_name": TEXT,
            "document_type": TEXT,
            "document_number": CODE,
            "date_of_birth": DATE,
            "issue_date": DATE,
            "expiry_date": DATE,
            "issuing_authority": TEXT,
            "address": TEXT,
        },
        sensitive=frozenset({"document_number"}),
    ),
    GENERAL_FORM: FormSpec(
        form_type=GENERAL_FORM,
        model=GeneralForm,
        tool="record_general_form",
        title="form",
        kinds={
            "title": TEXT,
            "party": TEXT,
            "date": DATE,
            "amount": AMOUNT,
            "rate": PERCENT,
            "reference_number": CODE,
        },
        sensitive=frozenset({"reference_number"}),
        repeatable=frozenset({"party", "date", "amount", "rate", "reference_number"}),
    ),
}

for _spec, _names in (
    (FORMS[LOAN_APPLICATION], LoanApplicationField),
    (FORMS[PAYSTUB], PaystubField),
    (FORMS[ID_DOCUMENT], IdDocumentField),
    (FORMS[GENERAL_FORM], GeneralFormField),
):
    if set(_spec.kinds) != set(get_args(_names)) or not _spec.sensitive <= set(_spec.kinds):
        raise RuntimeError(f"the {_spec.form_type} schema and its field kinds differ")


def repeated(spec: FormSpec, names: list[str]) -> list[str]:
    """The names that appear more than once and may not."""
    seen: set[str] = set()
    twice: list[str] = []
    for name in names:
        if name in seen and name not in spec.repeatable and name not in twice:
            twice.append(name)
        seen.add(name)
    return twice


# --- Step 7: the e-signature audit trail --------------------------------------------------------


class TrailSigner(Strict):
    """One signer the audit trail names. An empty string: the trail does not say."""

    name: Short
    email: Short
    signed_at: Short


class TrailEvent(Strict):
    # Which signer, by position in `signers` (1 for the first); 0 when the event names none.
    signer: Annotated[int, Field(ge=0, le=MAX_SIGNERS)]
    # What happened, in a few words. Empty like any other string here if the trail does not
    # say: the instructions tell the model so, and one such event must not refuse the whole
    # answer. The step leaves an event with no description out and says that it did.
    event: Short
    occurred_at: Short
    ip_address: Short
    auth_method: Short


class AuditTrail(Strict):
    envelope_id: Short
    signers: Annotated[list[TrailSigner], Field(max_length=MAX_SIGNERS)]
    events: Annotated[list[TrailEvent], Field(max_length=MAX_SIGNING_EVENTS)]


# --- The tool's schema ---------------------------------------------------------------------------


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema of `model` as a `strict` tool takes it: references written out, every
    property required, no further properties, and only the keywords in `SCHEMA_KEYWORDS`.

    Raises if the class has a shape a strict tool cannot carry (a union, an optional value):
    such a class must not become a tool by accident.
    """
    raw = model.model_json_schema()
    definitions: Mapping[str, Any] = raw.get("$defs", {})

    def clean(node: Mapping[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            node = definitions[str(node["$ref"]).rsplit("/", 1)[1]]
        if "anyOf" in node or "oneOf" in node or "allOf" in node:
            raise ValueError("a strict tool's schema has no unions")
        if "type" not in node:
            raise ValueError("a strict tool's schema names every type")
        out: dict[str, Any] = {k: v for k, v in node.items() if k in SCHEMA_KEYWORDS}
        if node["type"] == "object":
            properties = {k: clean(v) for k, v in node.get("properties", {}).items()}
            if set(node.get("required", ())) != set(properties):
                raise ValueError("a strict tool's schema has no optional properties")
            out["properties"] = properties
            out["required"] = list(properties)
            out["additionalProperties"] = False
        if node["type"] == "array":
            out["items"] = clean(node["items"])
        return out

    return clean(raw)
