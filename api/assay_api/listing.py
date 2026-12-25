"""A list, a count or a filter over a tenant's documents, answered from the extracted fields
by code (BUILD_SPEC.md section 9, step 2a; owner, 2026-12-21 and 2026-12-22: the narrow
version, built as measured on 2026-12-22).

1. **The model plans and never writes a query.** The answer call carries a second tool,
   `list_documents`. A plan is up to three conditions (fields, a comparison, a value), at
   most one thing to sort by, whether only the first row is wanted, and at most one
   sentence to stand above the list. A field is named by an ID (F1, F2, ...) from a list
   the request carries as data.
2. **The fields are the built-in forms' own, and the signed date** (`FIELDS`): every field
   of a loan application, a pay stub and an identity document that is not masked, and the
   latest signing time of the document's e-signature audit trail, as a date in UTC. **A
   general form's fields are not covered**: their labels are a model's own reading of a
   page, and over them a plan was wrong in a third of the answers (measured 2026-12-22).
   Every answer says how many ready documents that leaves out.
3. **Code runs the plan over every `ready` document of the tenant**, at each document's
   content attempt, in the tenant's own transaction (row security holds it to the tenant).
   The statements are fixed; a plan supplies parameters and never a word of a statement.
   Only a value that is grounded, not flagged by the label guard, not masked and readable
   as its kind (`value_number`, `value_date`) is compared. Text and codes are compared for
   equality only, ignoring case and spacing.
4. **"Has no value" is asked only of the documents that have the field's form** (owner,
   2026-12-22). A document without that form is counted under "no such field", never as a
   match.
5. **Code writes the rows and the counts.** Of the model's words only the one sentence is
   kept, and only if it is one line with no number and no document label of its own.

Nothing of a plan's values, a row or a count's document is logged: the route logs codes and
numbers, and the answer is stored under `chat/` in the tenant's bucket like every answer.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from assay_schemas import extraction, listaudit

TOOL_NAME = "list_documents"
TOOL_DESCRIPTION = "Give the plan for a list, a count, a filter or a largest or smallest."
# The built-in forms whose fields can be searched. A general form is not among them, and an
# audit trail gives the signed date alone.
FORM_WORDS: Mapping[str, str] = {
    "loan_application": "Loan application",
    "paystub": "Pay stub",
    "id_document": "Identity document",
}
COVERED_FORMS = tuple(FORM_WORDS)
AUDIT_TRAIL = "audit_trail"
SIGNED_LABEL = "Signed date (from the e-signature audit trail)"
NUMBERS = frozenset({extraction.AMOUNT, extraction.INTEGER, extraction.PERCENT})
ORDERED = frozenset({"above", "at_least", "below", "at_most", "between"})
COMPARISONS = (
    "equal",
    "not_equal",
    "above",
    "at_least",
    "below",
    "at_most",
    "between",
    "has_value",
    "has_no_value",
)
MAX_CONDITIONS = 3
MAX_ROWS = 50
# The most values of one field shown in a row, and the most characters of one value.
MAX_VALUES_SHOWN = 3
MAX_VALUE_CHARS = 120
# A grounded value the label guard flagged is never compared (as in the documents in play).
FLAGGED_LABEL_CHECKS = ("another_label", "role_term_differs")


# --- The fields that can be searched -----------------------------------------------------------


@dataclass(frozen=True)
class SearchField:
    """One field a plan may name. `form` is the form type its values belong to (the audit
    trail's for the signed date, which has no `name`)."""

    id: str
    form: str
    name: str
    kind: str
    label: str

    @property
    def signed(self) -> bool:
        return self.form == AUDIT_TRAIL


def search_fields() -> tuple[SearchField, ...]:
    """Every field of the built-in forms that is not masked, in the schemas' own order, then
    the signed date. Fixed by the code: nothing a tenant or a document wrote is in it."""
    out: list[SearchField] = []
    for form in COVERED_FORMS:
        spec = extraction.FORMS[form]
        for name, kind in spec.kinds.items():
            if name in spec.sensitive:
                continue
            label = f"{FORM_WORDS[form]}: {name.replace('_', ' ')}"
            out.append(SearchField(f"F{len(out) + 1}", form, name, kind, label))
    out.append(SearchField(f"F{len(out) + 1}", AUDIT_TRAIL, "", extraction.DATE, SIGNED_LABEL))
    return tuple(out)


FIELDS = search_fields()
BY_ID: Mapping[str, SearchField] = {f.id: f for f in FIELDS}

# How many ready documents have a value that can be compared, for each built-in field.
FIELD_COUNTS = text(
    "SELECT p.form_type, f.field, count(DISTINCT f.document_id) AS documents "
    "FROM assay.extracted_fields f "
    "JOIN assay.documents d ON d.tenant_id = f.tenant_id AND d.id = f.document_id "
    "AND f.attempt = d.content_attempt "
    "JOIN assay.document_parts p ON p.tenant_id = f.tenant_id AND p.id = f.part_id "
    "WHERE d.status = 'ready' AND p.form_type = ANY(:forms) AND f.value IS NOT NULL "
    "AND f.grounded IS TRUE AND f.masked IS NOT TRUE "
    "AND (f.label_check IS NULL OR NOT (f.label_check = ANY(:flagged))) "
    "GROUP BY p.form_type, f.field"
)
SIGNED = text(
    "SELECT s.document_id, max(s.signed_at) AS signed_at FROM assay.signers s "
    "JOIN assay.documents d ON d.tenant_id = s.tenant_id AND d.id = s.document_id "
    "AND s.attempt = d.content_attempt "
    "WHERE d.status = 'ready' AND s.source = 'audit_trail' AND s.signed_at IS NOT NULL "
    "GROUP BY s.document_id"
)
DOCUMENTS = text(
    "SELECT id, file_name, received_at FROM assay.documents "
    "WHERE status = 'ready' AND content_attempt IS NOT NULL ORDER BY received_at, id"
)
FORMS_OF = text(
    "SELECT p.document_id, p.form_type, min(p.start_page) AS first_page "
    "FROM assay.document_parts p "
    "JOIN assay.documents d ON d.tenant_id = p.tenant_id AND d.id = p.document_id "
    "AND p.attempt = d.content_attempt "
    "WHERE d.status = 'ready' AND p.form_type = ANY(:forms) "
    "GROUP BY p.document_id, p.form_type"
)
VALUES = text(
    "SELECT f.document_id, p.form_type, f.field, f.value, f.value_number, f.value_date, "
    "f.masked, f.grounded, f.label_check, f.page_no "
    "FROM assay.extracted_fields f "
    "JOIN assay.documents d ON d.tenant_id = f.tenant_id AND d.id = f.document_id "
    "AND f.attempt = d.content_attempt "
    "JOIN assay.document_parts p ON p.tenant_id = f.tenant_id AND p.id = f.part_id "
    "WHERE d.status = 'ready' AND f.value IS NOT NULL "
    "AND p.form_type = ANY(:forms) AND f.field = ANY(:names) "
    "ORDER BY f.document_id, f.page_no NULLS LAST, f.id"
)


def field_counts(conn: Connection) -> dict[str, int]:
    """For each field of `FIELDS`, by its ID: how many ready documents have a value of it
    that can be compared. Numbers only."""
    found = {
        (r.form_type, r.field): int(r.documents)
        for r in conn.execute(
            FIELD_COUNTS, {"forms": list(COVERED_FORMS), "flagged": list(FLAGGED_LABEL_CHECKS)}
        )
    }
    signed = len(conn.execute(SIGNED).all())
    return {f.id: signed if f.signed else found.get((f.form, f.name), 0) for f in FIELDS}


def field_block(counts: Mapping[str, int]) -> str:
    """The field list as the request's data carries it, as measured: an ID, a kind, a name
    and a number for each. Every word of it is the platform's own."""
    lines = ["The lender's fields in use (ID | kind | name | documents):"]
    lines.extend(
        f"  {f.id} | {f.kind} | {f.label} | {counts.get(f.id, 0)} documents" for f in FIELDS
    )
    return "\n".join(lines) + "\n\n"


# --- The plan ------------------------------------------------------------------------------------

_IDS: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Field IDs that mean the same thing: F1, F2, ...",
}
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "conditions": {
            "type": "array",
            "description": (
                "Up to three conditions, or none for a sort alone; a document must meet all "
                "of them."
            ),
            "items": {
                "type": "object",
                "properties": {
                    "fields": _IDS,
                    "comparison": {
                        "type": "string",
                        "enum": list(COMPARISONS),
                        "description": (
                            "has_no_value is asked only of the documents that have the "
                            "field's form."
                        ),
                    },
                    "value": {"type": "string"},
                    "value_to": {
                        "type": "string",
                        "description": "The upper end, for between only.",
                    },
                },
                "required": ["fields", "comparison", "value", "value_to"],
                "additionalProperties": False,
            },
        },
        "sort_fields": {
            **_IDS,
            "description": "The field to sort by, as its IDs; empty for no order.",
        },
        "sort_direction": {"type": "string", "enum": ["none", "ascending", "descending"]},
        "rows": {
            "type": "string",
            "enum": ["all", "first"],
            "description": "first: only the first row of the order.",
        },
    },
    "required": ["conditions", "sort_fields", "sort_direction", "rows"],
    "additionalProperties": False,
}


class ConditionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: list[str] = Field(max_length=40)
    comparison: str = Field(max_length=20)
    value: str = Field(max_length=200)
    value_to: str = Field(max_length=200)


class PlanIn(BaseModel):
    """A plan as a model gave it: its shape only. `checked` decides whether it can be run."""

    model_config = ConfigDict(extra="forbid")
    conditions: list[ConditionIn] = Field(max_length=20)
    sort_fields: list[str] = Field(max_length=40)
    sort_direction: str = Field(max_length=20)
    rows: str = Field(max_length=10)


class PlanRefused(Exception):
    """A plan code will not run. `code` is one of a fixed set and holds nothing of the plan."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


REFUSALS = (
    "nothing_asked",
    "too_many_conditions",
    "no_field",
    "unknown_field",
    "kinds_differ",
    "unknown_comparison",
    "comparison_not_for_kind",
    "value_not_read",
    "sort_incomplete",
    "first_without_sort",
)

Value = Decimal | dt.date | str


@dataclass(frozen=True)
class Condition:
    fields: tuple[SearchField, ...]
    kind: str
    comparison: str
    low: Value | None = None
    high: Value | None = None
    # The values as the plan wrote them: kept with the answer, in the tenant's bucket only.
    written: tuple[str, str] = ("", "")


@dataclass(frozen=True)
class Plan:
    conditions: tuple[Condition, ...]
    sort: tuple[SearchField, ...]
    descending: bool
    first: bool


def _fields(ids: Sequence[str]) -> tuple[SearchField, ...]:
    if not ids:
        raise PlanRefused("no_field")
    out: list[SearchField] = []
    for raw in ids:
        found = BY_ID.get(raw.strip().upper())
        if found is None:
            raise PlanRefused("unknown_field")
        if found not in out:
            out.append(found)
    if len({NUMBERS if f.kind in NUMBERS else f.kind for f in out}) != 1:
        raise PlanRefused("kinds_differ")
    return tuple(out)


def _normal(value: str) -> str:
    return " ".join(value.split()).casefold()


def _read(kind: str, written: str) -> Value:
    """A plan's value as its field's kind, or the plan is refused. Never guessed: a number is
    plain digits with at most one point, a date is `YYYY-MM-DD`."""
    value = written.strip()
    if kind in NUMBERS:
        if not re.fullmatch(r"-?\d{1,15}(\.\d{1,6})?", value):
            raise PlanRefused("value_not_read")
        try:
            return Decimal(value)
        except InvalidOperation:  # pragma: no cover - the pattern admits only numbers
            raise PlanRefused("value_not_read") from None
    if kind == extraction.DATE:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise PlanRefused("value_not_read")
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            raise PlanRefused("value_not_read") from None
    if not value:
        raise PlanRefused("value_not_read")
    return _normal(value)


def checked(given: PlanIn) -> Plan:
    """The plan as code will run it, or `PlanRefused`. Every field is one of `FIELDS`, every
    comparison fits its fields' kind, and every value reads as that kind."""
    if len(given.conditions) > MAX_CONDITIONS:
        raise PlanRefused("too_many_conditions")
    conditions: list[Condition] = []
    for c in given.conditions:
        fields = _fields(c.fields)
        kind = fields[0].kind
        if c.comparison not in COMPARISONS:
            raise PlanRefused("unknown_comparison")
        if c.comparison in ORDERED and kind not in NUMBERS and kind != extraction.DATE:
            raise PlanRefused("comparison_not_for_kind")
        low = high = None
        if c.comparison not in ("has_value", "has_no_value"):
            low = _read(kind, c.value)
            if c.comparison == "between":
                high = _read(kind, c.value_to)
        conditions.append(
            Condition(fields, kind, c.comparison, low, high, (c.value.strip(), c.value_to.strip()))
        )
    sort: tuple[SearchField, ...] = ()
    descending = False
    if given.sort_direction in ("ascending", "descending"):
        sort = _fields(given.sort_fields)
        descending = given.sort_direction == "descending"
    elif given.sort_direction != "none" or given.sort_fields:
        raise PlanRefused("sort_incomplete")
    first = given.rows == "first"
    if given.rows not in ("all", "first"):
        raise PlanRefused("sort_incomplete")
    if first and not sort:
        raise PlanRefused("first_without_sort")
    if not conditions and not sort:
        raise PlanRefused("nothing_asked")
    return Plan(tuple(conditions), sort, descending, first)


@dataclass(frozen=True)
class Found:
    """One stored value of a field in a document. `value` is set only if it can be compared."""

    shown: str
    page: int | None
    value: Value | None


@dataclass
class Facts:
    """What a plan is run over: every ready document, the built-in forms each has, and the
    stored values of the plan's own fields."""

    documents: list[tuple[uuid.UUID, str, dt.datetime | None]] = field(default_factory=list)
    forms: dict[uuid.UUID, dict[str, int]] = field(default_factory=dict)
    values: dict[tuple[uuid.UUID, str], list[Found]] = field(default_factory=dict)


def _shown(value: Any) -> str:
    return " ".join(str(value).split())[:MAX_VALUE_CHARS]


def facts(conn: Connection, plan: Plan) -> Facts:
    """Read what the plan needs, in the caller's own transaction. Four fixed statements; the
    plan gives the form types and field names it asks about as parameters."""
    out = Facts()
    out.documents = [(r.id, r.file_name, r.received_at) for r in conn.execute(DOCUMENTS)]
    for r in conn.execute(FORMS_OF, {"forms": [*COVERED_FORMS, AUDIT_TRAIL]}):
        out.forms.setdefault(r.document_id, {})[r.form_type] = int(r.first_page)
    used = {f for c in plan.conditions for f in c.fields} | set(plan.sort)
    by_name = {(f.form, f.name): f for f in used if not f.signed}
    if by_name:
        rows = conn.execute(
            VALUES,
            {
                "forms": sorted({form for form, _ in by_name}),
                "names": sorted({name for _, name in by_name}),
            },
        )
        for r in rows:
            found = by_name.get((r.form_type, r.field))
            if found is None:
                continue
            comparable = (
                r.grounded is True
                and r.masked is not True
                and r.label_check not in FLAGGED_LABEL_CHECKS
                and isinstance(r.value, str)
            )
            value: Value | None = None
            if comparable:
                if found.kind in NUMBERS:
                    value = None if r.value_number is None else Decimal(r.value_number)
                elif found.kind == extraction.DATE:
                    value = r.value_date
                else:
                    value = _normal(r.value) or None
            out.values.setdefault((r.document_id, found.id), []).append(
                Found(_shown(r.value), r.page_no, value)
            )
    signed = next((f for f in used if f.signed), None)
    if signed is not None:
        for r in conn.execute(SIGNED):
            day = r.signed_at.astimezone(dt.UTC).date()
            page = out.forms.get(r.document_id, {}).get(AUDIT_TRAIL)
            out.values.setdefault((r.document_id, signed.id), []).append(
                Found(f"{day.isoformat()} (UTC)", page, day)
            )
    return out


MET, NOT_MET, NO_FIELD, NOT_COMPARED = "met", "not_met", "no_field", "not_compared"


def _meets(c: Condition, value: Value) -> bool:
    low, high = c.low, c.high
    if c.comparison == "equal":
        return value == low
    if c.comparison == "not_equal":
        return value != low
    # Ordered: numbers and dates only (`checked`), and both sides are of the one kind.
    if c.comparison == "above":
        return value > low  # type: ignore[operator]
    if c.comparison == "at_least":
        return value >= low  # type: ignore[operator]
    if c.comparison == "below":
        return value < low  # type: ignore[operator]
    if c.comparison == "at_most":
        return value <= low  # type: ignore[operator]
    return low <= value <= high  # type: ignore[operator]


def _judged(c: Condition, document_id: uuid.UUID, data: Facts) -> str:
    """What one condition says of one document."""
    stored = [v for f in c.fields for v in data.values.get((document_id, f.id), [])]
    # A document that has a value of the field has the field's form, whatever its parts say.
    has_form = bool(stored) or any(f.form in data.forms.get(document_id, {}) for f in c.fields)
    comparable = [v.value for v in stored if v.value is not None]
    if c.comparison == "has_no_value":
        # Asked only of the documents that have the field's form (owner, 2026-12-22).
        if not has_form:
            return NO_FIELD
        return NOT_MET if stored else MET
    if c.comparison == "has_value":
        if comparable:
            return MET
        if stored:
            return NOT_COMPARED
        return NOT_MET if has_form else NO_FIELD
    if comparable:
        return MET if any(_meets(c, v) for v in comparable) else NOT_MET
    if stored:
        return NOT_COMPARED
    # An audit trail that names no signing time has the signed date's form and no value: it
    # does not match, and is never counted among the documents with no audit trail.
    return NOT_MET if has_form and _signed_alone(c.fields) else NO_FIELD


def _signed_alone(fields: tuple[SearchField, ...]) -> bool:
    """Whether a condition, or a sort, asks about the signed date and nothing else."""
    return bool(fields) and all(f.signed for f in fields)


@dataclass(frozen=True)
class Row:
    document_id: uuid.UUID
    file_name: str
    received_at: dt.datetime | None
    # What the row shows: each field the plan named that the document has a value of.
    values: tuple[tuple[str, str, int | None], ...]
    page: int


@dataclass(frozen=True)
class Listing:
    """A plan's result. The counts are over the tenant's ready documents and add up:
    `ready = matched + not_matched + no_field + not_compared`. `not_covered` is apart: the
    ready documents with none of the built-in forms.

    `no_audit_trail` (owner, 2026-12-22) is part of `no_field`, and is given only when the
    plan names the signed date: the documents that lack what was asked only because they
    have no audit trail. The answer's line says those in their own words.

    `first_shared` (owner, 2026-12-23) is given only for "the first of an order": how many
    documents share the first place, counted before the rows are cut at `MAX_ROWS`. The
    rows' own number is not that count: a tie of more than `MAX_ROWS` shows `MAX_ROWS`."""

    rows: tuple[Row, ...]
    ready: int
    matched: int
    no_field: int
    not_compared: int
    not_covered: int
    no_audit_trail: int | None = None
    first_shared: int | None = None

    @property
    def not_matched(self) -> int:
        return self.ready - self.matched - self.no_field - self.not_compared


def _short(f: SearchField) -> str:
    return "signed" if f.signed else f.name.replace("_", " ")


def run(plan: Plan, data: Facts) -> Listing:
    """Run the plan over every ready document. Nothing here reads the database."""
    matched: list[tuple[uuid.UUID, str, dt.datetime | None]] = []
    no_field = not_compared = no_trail = 0
    for document in data.documents:
        document_id = document[0]
        asked = plan.conditions
        if asked:
            outcomes = [_judged(c, document_id, data) for c in asked]
        else:
            # A sort alone: the documents that have a value to sort by. (An audit trail with
            # no signing time has nothing to sort by, and is not a document without one.)
            asked = (Condition(plan.sort, plan.sort[0].kind, "has_value"),)
            outcomes = [_judged(asked[0], document_id, data)]
            if not _signed_alone(plan.sort):
                outcomes = [NO_FIELD if o == NOT_MET else o for o in outcomes]
        if NOT_MET in outcomes:
            continue
        if all(o == MET for o in outcomes):
            matched.append(document)
        elif NO_FIELD in outcomes:
            no_field += 1
            # Lacking only because it has no audit trail: every condition it has no field
            # for asks about the signed date alone.
            lacking = [c for c, o in zip(asked, outcomes, strict=True) if o == NO_FIELD]
            if all(_signed_alone(c.fields) for c in lacking):
                no_trail += 1
        else:
            not_compared += 1

    def sort_value(document_id: uuid.UUID) -> Value | None:
        found = [
            v.value
            for f in plan.sort
            for v in data.values.get((document_id, f.id), [])
            if v.value is not None
        ]
        if not found:
            return None
        return max(found) if plan.descending else min(found)

    ordered = matched
    first_shared: int | None = None
    if plan.sort:
        keyed = [(sort_value(d[0]), d) for d in matched]
        have = sorted(
            ((v, d) for v, d in keyed if v is not None),
            key=lambda pair: pair[0],
            reverse=plan.descending,
        )
        # A document that matched and has nothing to sort by is kept, last.
        ordered = [d for _, d in have] + [d for v, d in keyed if v is None]
        if plan.first:
            # The first of the order, and every document that shares its value.
            ordered = [d for v, d in have if v == have[0][0]] if have else []
            # Counted here, before the rows are cut: the count is exact whatever is shown.
            first_shared = len(ordered)
    shown_fields: list[SearchField] = []
    for f in [f for c in plan.conditions for f in c.fields] + list(plan.sort):
        if f not in shown_fields:
            shown_fields.append(f)
    rows: list[Row] = []
    for document_id, file_name, received_at in ordered[:MAX_ROWS]:
        values: list[tuple[str, str, int | None]] = []
        for f in shown_fields:
            # The values that were compared first, then any that could not be; in one order
            # every time.
            stored = sorted(
                data.values.get((document_id, f.id), []),
                key=lambda v: (v.value is None, v.page or 0, v.shown),
            )
            for v in stored[:MAX_VALUES_SHOWN]:
                values.append((_short(f), v.shown, v.page))
        # The row's page: its first value's, or the first page of a form the plan asked about.
        forms = data.forms.get(document_id, {})
        page = (
            next((p for _, _, p in values if p), None)
            or next((forms[f.form] for f in shown_fields if f.form in forms), None)
            or 1
        )
        rows.append(Row(document_id, file_name, received_at, tuple(values), page))
    covered = sum(
        1 for d in data.documents if any(form in data.forms.get(d[0], {}) for form in COVERED_FORMS)
    )
    return Listing(
        rows=tuple(rows),
        ready=len(data.documents),
        matched=len(matched),
        no_field=no_field,
        not_compared=not_compared,
        not_covered=len(data.documents) - covered,
        no_audit_trail=no_trail if any(f.signed for f in shown_fields) else None,
        first_shared=first_shared,
    )


# --- What the answer says -----------------------------------------------------------------------


def used_fields(plan: Plan) -> list[str]:
    """The fields the plan treated as the asked thing, by their names, each once: the
    conditions' in their order, then the sort's."""
    out: list[str] = []
    for f in [f for c in plan.conditions for f in c.fields] + list(plan.sort):
        if f.label not in out:
            out.append(f.label)
    return out


def _extreme_of(kind: str, descending: bool) -> str:
    if kind == extraction.DATE:
        return "latest" if descending else "earliest"
    if kind in NUMBERS:
        return "largest" if descending else "smallest"
    return "last" if descending else "first"


def _extreme(plan: Plan) -> str:
    return _extreme_of(plan.sort[0].kind, plan.descending)


def _sorted_by(plan: Plan) -> str:
    """The field a plan sorts by, named in full (owner, 2026-12-22): its name on the list."""
    return " or ".join(f.label for f in plan.sort)


def count_sentence(plan: Plan, found: Listing) -> str:
    """The count, in the code's own words: exact, and said when rows were left out. The
    conditions and the order are said before it (`said_above`)."""
    if plan.first:
        if not found.rows:
            return f"No ready document has a value to compare for {_sorted_by(plan)}."
        among = "matching documents" if plan.conditions else "ready documents that have a value"
        # How many share it, never how many rows are shown (owner, 2026-12-23): the rows
        # stop at `MAX_ROWS`, and the count does not.
        shared = len(found.rows) if found.first_shared is None else found.first_shared
        first = "1 is first" if shared == 1 else f"{shared} share the first place"
        sentence = f"Of {found.matched} {among}, {first}."
        if len(found.rows) < shared:
            sentence += f" The first {len(found.rows)} of them are listed."
        return sentence
    one = found.matched == 1
    sentence = (
        f"{found.matched} of {found.ready} ready document{'' if found.ready == 1 else 's'} "
        f"match{'es' if one else ''}."
    )
    if len(found.rows) < found.matched:
        sentence += f" The first {len(found.rows)} are listed."
    return sentence


def row_line(name: str, row: Row) -> str:
    """One row of the list: the document's name, then each value with its field."""
    values = "; ".join(f"{label} {value}" for label, value, _ in row.values)
    return f"- {name}: {values}" if values else f"- {name}"


def stored_plan(plan: Plan) -> dict[str, Any]:
    """The plan as it is kept with the answer (the tenant's bucket only): field names, the
    comparisons and the values as the plan wrote them."""
    return {
        "conditions": [
            {
                "fields": [f.label for f in c.fields],
                "comparison": c.comparison,
                "value": c.written[0],
                "value_to": c.written[1],
            }
            for c in plan.conditions
        ],
        "sort": (
            {
                "fields": [f.label for f in plan.sort],
                "direction": "descending" if plan.descending else "ascending",
            }
            if plan.sort
            else None
        ),
        "first": plan.first,
    }


# --- What a plan did, in the code's own words ---------------------------------------------------

BY_LABEL: Mapping[str, SearchField] = {f.label: f for f in FIELDS}
# The most characters of a text value a condition's words show.
MAX_SAID_CHARS = 80
# Each comparison of one value as the code says it: for a number or a text, and for a date.
SAID: Mapping[str, tuple[str, str]] = {
    "equal": ("is", "is"),
    "not_equal": ("is not", "is not"),
    "above": ("is above", "is after"),
    "at_least": ("is at least", "is on or after"),
    "below": ("is below", "is before"),
    "at_most": ("is at most", "is on or before"),
}
SAID_WITHOUT_A_VALUE: Mapping[str, str] = {
    "has_value": "has a value",
    "has_no_value": "has no value",
}


@dataclass(frozen=True)
class PlanWords:
    """What a plan did, said by code (owner, 2026-12-22): each condition that ran, with its
    field, its comparison and its value; and the order, if it had one. Nothing here is a
    model's wording: a value is the plan's own, which code read as a number, a date or a
    text before it ran."""

    conditions: tuple[str, ...]
    sorted_by: str | None
    first_only: bool


def _said_fields(labels: Any) -> tuple[SearchField, ...] | None:
    if not isinstance(labels, list) or not labels:
        return None
    found = [BY_LABEL.get(label) if isinstance(label, str) else None for label in labels]
    if any(f is None for f in found):
        return None
    return tuple(f for f in found if f is not None)


def _said_value(kind: str, written: Any) -> str | None:
    """A plan's value as the words show it: a number or a date exactly as code read it, a
    text in quotation marks. Nothing if code would not have read it."""
    if not isinstance(written, str):
        return None
    try:
        read = _read(kind, written)
    except PlanRefused:
        return None
    if isinstance(read, Decimal):
        return written.strip()
    if isinstance(read, dt.date):
        return read.isoformat()
    shown = " ".join(written.split())[:MAX_SAID_CHARS]
    return f'"{shown}" (case and spacing ignored)'


def plan_words(stored: Any) -> PlanWords | None:
    """The words for a plan as `stored_plan` keeps it, or nothing if it is not such a plan.
    Made from the stored plan, so that an answer read back later says exactly what ran."""
    if not isinstance(stored, dict) or not isinstance(stored.get("conditions"), list):
        return None
    conditions: list[str] = []
    for c in stored["conditions"]:
        if not isinstance(c, dict):
            return None
        fields = _said_fields(c.get("fields"))
        comparison = c.get("comparison")
        if fields is None or not isinstance(comparison, str):
            return None
        kind = fields[0].kind
        a_date = kind == extraction.DATE
        named = " or ".join(f.label for f in fields)
        if comparison in SAID_WITHOUT_A_VALUE:
            conditions.append(f"{named} {SAID_WITHOUT_A_VALUE[comparison]}")
            continue
        low = _said_value(kind, c.get("value"))
        if low is None:
            return None
        if comparison in SAID:
            conditions.append(f"{named} {SAID[comparison][1 if a_date else 0]} {low}")
        elif comparison == "between":
            high = _said_value(kind, c.get("value_to"))
            if high is None:
                return None
            conditions.append(
                f"{named} is from {low} to {high}, both days included"
                if a_date
                else f"{named} is between {low} and {high}, both included"
            )
        else:
            return None
    sorted_by: str | None = None
    sort = stored.get("sort")
    if sort is not None:
        if not isinstance(sort, dict) or sort.get("direction") not in ("ascending", "descending"):
            return None
        fields = _said_fields(sort.get("fields"))
        if fields is None:
            return None
        extreme = _extreme_of(fields[0].kind, sort["direction"] == "descending")
        sorted_by = f"{' or '.join(f.label for f in fields)}, {extreme} first"
    first = stored.get("first") is True
    if (first and sorted_by is None) or (not conditions and sorted_by is None):
        return None
    return PlanWords(tuple(conditions), sorted_by, first)


# "With every document that shares it" was untrue of a tie of more than `MAX_ROWS` (owner,
# 2026-12-25): the count's sentence says how many share the place and how many are listed.
FIRST_ONLY = (
    f"Only the first of that order is listed, with the documents that share it, {MAX_ROWS} at most."
)


def ran_sentences(words: PlanWords) -> list[str]:
    """What ran, as sentences: the conditions, then the order. One wording, wherever it is
    said."""
    out: list[str] = []
    if not words.conditions:
        out.append("No condition.")
    elif len(words.conditions) == 1:
        out.append(f"Condition: {words.conditions[0]}.")
    else:
        every = "; ".join(words.conditions)
        out.append(f"Conditions, every one of which a document had to meet: {every}.")
    if words.sorted_by:
        out.append(f"Sorted by {words.sorted_by}.")
    if words.first_only:
        out.append(FIRST_ONLY)
    return out


def said_above(plan: Plan) -> str:
    """What stands above a list answer's rows, before the count (owner, 2026-12-22): the
    conditions and the order in the code's own words, made from the plan that ran. No word
    of it is a model's: a list answer carries no sentence of the model's at all."""
    words = plan_words(stored_plan(plan))
    if words is None:  # pragma: no cover - a checked plan always has words
        raise ValueError("a checked plan has no words")
    return " ".join(ran_sentences(words))


def audit_plan(plan: Plan) -> dict[str, Any]:
    """The plan for the question's audit row (owner, 2026-12-25): codes, and no value. Each
    field by its form's fixed type and its own fixed name, never by its place in the list
    or its label. Made through the shared class, so nothing else can be in it."""

    def codes(fields: Sequence[SearchField]) -> list[str]:
        return [listaudit.field_code(f.form, f.name) for f in fields]

    return listaudit.PlanRecord.model_validate(
        {
            "conditions": [
                {"fields": codes(c.fields), "comparison": c.comparison, "kind": c.kind}
                for c in plan.conditions
            ],
            "sort": (
                {
                    "fields": codes(plan.sort),
                    "direction": "descending" if plan.descending else "ascending",
                }
                if plan.sort
                else None
            ),
            "first": plan.first,
        }
    ).model_dump()


def audit_counts(found: Listing) -> dict[str, Any]:
    """A list answer's numbers for its audit row, through the shared class."""
    return listaudit.CountsRecord(
        ready=found.ready,
        matched=found.matched,
        not_matched=found.not_matched,
        no_field=found.no_field,
        not_compared=found.not_compared,
        not_covered=found.not_covered,
        rows=len(found.rows),
        first_shared=found.first_shared,
        no_audit_trail=found.no_audit_trail,
    ).model_dump()


def log_codes(plan: Plan) -> dict[str, Any]:
    """What the log may say of a plan: codes and numbers, and nothing of a value."""
    return {
        "plan_conditions": len(plan.conditions),
        "plan_comparisons": [c.comparison for c in plan.conditions],
        "plan_kinds": [c.kind for c in plan.conditions],
        "plan_fields": sorted({f.id for c in plan.conditions for f in c.fields}),
        "plan_sorted": bool(plan.sort),
        "plan_first": plan.first,
    }
