"""The audit record of a list answer (owner, 2026-12-22 and 2026-12-25).

A question answered by code over every ready document (a list, a count or a filter) leaves
two records on its audit row, `chat_audit`:

- `PlanRecord`: the plan that ran, **as codes**: which fields, which comparison, which
  kind, the sort and whether only the first of the order was asked for. **No value and no
  second value**: not the amount compared with, not the dates of a range, not a text.
  Those stay with the answer, in the tenant's bucket only.
- `CountsRecord`: the answer's numbers.

**A field is named by a code that does not move**: its form's fixed type and its own fixed
name (`loan_application.loan_amount`), and `audit_trail.signed_date` for the signed date.
Both are the platform's own words. Never its place in the field list (`F12`), which means
something else as soon as the list changes, and never a label.

Both records hold numbers, true or false, and codes from fixed lists, and nothing else.
That is the classes' own shape: unknown keys are refused, and no field is a string of any
other kind. The API writes a record only through these classes.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StrictInt

from assay_schemas import extraction

AnsweredBy = Literal["passages", "list"]
PASSAGES, LIST = "passages", "list"
ANSWERED_BY: tuple[str, ...] = get_args(AnsweredBy)

# The comparisons a plan may ask for: the plan tool's own fixed words.
Comparison = Literal[
    "equal",
    "not_equal",
    "above",
    "at_least",
    "below",
    "at_most",
    "between",
    "has_value",
    "has_no_value",
]
COMPARISONS: tuple[str, ...] = get_args(Comparison)
Kind = Literal["text", "date", "amount", "integer", "code", "percent"]
Direction = Literal["ascending", "descending"]

# Why code would not run a plan: one fixed code, and nothing of the plan.
Refusal = Literal[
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
]
REFUSALS: tuple[str, ...] = get_args(Refusal)

SIGNED_DATE = f"{extraction.AUDIT_TRAIL}.signed_date"
# The forms whose fields a plan may name: the built-in forms, never a general form.
COVERED_FORMS = (extraction.LOAN_APPLICATION, extraction.PAYSTUB, extraction.ID_DOCUMENT)
MAX_CONDITIONS = 3
MAX_FIELDS = 8
# The most documents a list answer shows, and so the most its row names.
MAX_LISTED = 50


def field_code(form: str, name: str) -> str:
    """The code of one field: its form's type and its own name; the signed date's own."""
    return SIGNED_DATE if form == extraction.AUDIT_TRAIL else f"{form}.{name}"


def field_codes() -> frozenset[str]:
    """Every code a record may name: each field of a built-in form that is not masked, and
    the signed date. The platform's own words, fixed by the code."""
    return frozenset(
        {
            field_code(form, name)
            for form in COVERED_FORMS
            for name in extraction.FORMS[form].kinds
            if name not in extraction.FORMS[form].sensitive
        }
        | {SIGNED_DATE}
    )


FIELD_CODES = field_codes()


def _known(code: str) -> str:
    if code not in FIELD_CODES:
        raise ValueError("not a field a plan may name")
    return code


FieldCode = Annotated[str, AfterValidator(_known)]
Count = Annotated[StrictInt, Field(ge=0, le=100_000_000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConditionRecord(_Strict):
    fields: Annotated[list[FieldCode], Field(min_length=1, max_length=MAX_FIELDS)]
    comparison: Comparison
    kind: Kind


class SortRecord(_Strict):
    fields: Annotated[list[FieldCode], Field(min_length=1, max_length=MAX_FIELDS)]
    direction: Direction


class PlanRecord(_Strict):
    """The plan that ran, as codes. No value."""

    conditions: Annotated[list[ConditionRecord], Field(max_length=MAX_CONDITIONS)]
    sort: SortRecord | None = None
    first: StrictBool


class CountsRecord(_Strict):
    """A list answer's numbers. `ready = matched + not_matched + no_field + not_compared`;
    `not_covered` is apart (the ready documents with none of the built-in forms); `rows` is
    how many the answer showed."""

    ready: Count
    matched: Count
    not_matched: Count
    no_field: Count
    not_compared: Count
    not_covered: Count
    rows: Annotated[StrictInt, Field(ge=0, le=MAX_LISTED)]
    # Only for "the first of an order": how many share the first place.
    first_shared: Count | None = None
    # Only when the plan names the signed date.
    no_audit_trail: Count | None = None


def recorded(model: type[_Strict], stored: Any) -> dict[str, Any] | None:
    """A stored record as its class accepts it, or nothing: never sent in part."""
    try:
        return model.model_validate(stored).model_dump()
    except ValueError:
        return None
