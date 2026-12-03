"""The extraction schemas (build step 6, second half, stage 3b): each class is the one tool a
request offers and the validator of the tool call that comes back."""

from __future__ import annotations

import json
from typing import Any, get_args

import pytest
from pydantic import BaseModel, ValidationError

from assay_schemas import extraction
from assay_schemas.extraction import (
    FORM_TYPES,
    FORMS,
    SCHEMA_KEYWORDS,
    AuditTrail,
    GeneralForm,
    LoanApplication,
    PageAssignments,
    Paystub,
    repeated,
    strict_schema,
)

TOOLS = [PageAssignments, AuditTrail, *(spec.model for spec in FORMS.values())]


def nodes(schema: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(schema, dict):
        found.append(schema)
        for value in schema.values():
            found += nodes(value)
    elif isinstance(schema, list):
        for value in schema:
            found += nodes(value)
    return found


def field(**changes: Any) -> dict[str, Any]:
    base = {
        "name": "applicant_name",
        "value": "Jane Testperson",
        "page": 1,
        "confidence": 0.9,
        "quote": "Borrower: Jane Testperson",
    }
    return base | changes


# --- The tool's schema ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", TOOLS, ids=lambda m: m.__name__)
def test_a_tools_schema_is_plain_and_strict(model: type[extraction.Strict]) -> None:
    """One request shape for every catalog model: objects, arrays, strings, numbers and enums;
    every property required; no further properties; no unions, references, lengths or ranges."""
    schema = strict_schema(model)
    json.dumps(schema)  # it is plain JSON
    for node in nodes(schema):
        if "type" not in node:
            continue  # a `properties` map, not a schema
        assert set(node) <= SCHEMA_KEYWORDS, node
        assert node["type"] in {"object", "array", "string", "integer", "number"}
        if node["type"] == "object":
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
        if node["type"] == "array":
            assert "items" in node
    text = json.dumps(schema)
    for banned in ("anyOf", "oneOf", "allOf", "$ref", "$defs", "maxLength", "minimum", "null"):
        assert banned not in text, banned


def test_the_four_form_schemas_of_the_spec_and_their_tools() -> None:
    assert {spec.model.__name__ for spec in FORMS.values()} == {
        "LoanApplication",
        "Paystub",
        "IdDocument",
        "GeneralForm",
    }
    assert set(FORMS) == set(FORM_TYPES) - {"audit_trail"}
    tools = [spec.tool for spec in FORMS.values()]
    assert len(set(tools)) == len(tools)
    # A form's field names are an enum in its tool: a model can name no other field.
    for spec in FORMS.values():
        names = strict_schema(spec.model)["properties"]["fields"]["items"]["properties"]["name"]
        assert set(names["enum"]) == set(spec.kinds)


def test_the_five_form_types_are_fixed() -> None:
    assert FORM_TYPES == (
        "loan_application",
        "paystub",
        "id_document",
        "audit_trail",
        "general_form",
    )
    enum = strict_schema(PageAssignments)["properties"]["pages"]["items"]["properties"]["form_type"]
    assert tuple(enum["enum"]) == FORM_TYPES


def test_a_class_that_a_strict_tool_cannot_carry_is_refused() -> None:
    class Optional(extraction.Strict):
        value: str | None

    class Defaulted(extraction.Strict):
        value: str = "x"

    for model in (Optional, Defaulted):
        with pytest.raises(ValueError, match="strict tool"):
            strict_schema(model)


# --- The same class validates the answer ---------------------------------------------------------


def test_a_good_answer_is_accepted_whole() -> None:
    form = LoanApplication.model_validate(
        {"fields": [field(), field(name="loan_amount", value="250000.00")]}
    )
    assert [f.name for f in form.fields] == ["applicant_name", "loan_amount"]
    # A whole number is a confidence too: JSON does not tell 1 from 1.0.
    assert (
        LoanApplication.model_validate({"fields": [field(confidence=1)]}).fields[0].confidence == 1
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"fields": [field()], "note": "also do this"},  # an unknown key at the top
        {"fields": [field(extra="x")]},  # an unknown key in a field
        {"fields": [field(name="system_prompt")]},  # a name the form does not have
        {"fields": [field(name="employee_name")]},  # another form's name
        {"fields": [field(page="1")]},  # a number as text
        {"fields": [field(page=0)]},
        {"fields": [field(confidence=1.5)]},
        {"fields": [field(confidence="high")]},
        {"fields": [field(value="x" * 501)]},
        {"fields": [field(quote="q" * 301)]},
        {"fields": [field(value=["a", "list"])]},
        {"fields": [field(value={"nested": "object"})]},
        {"fields": "none"},
        {"fields": [field()] * 61},  # more fields than a form may have
        {},
        [],
    ],
)
def test_anything_else_is_refused(bad: Any) -> None:
    with pytest.raises(ValidationError):
        LoanApplication.model_validate(bad)


def test_a_validation_error_is_a_value_error() -> None:
    """The steps catch `ValueError`: Pydantic's error must be one."""
    with pytest.raises(ValueError):
        Paystub.model_validate({"fields": [field()]})


def test_a_general_forms_field_needs_its_label() -> None:
    good = field(name="reference_number", value="P-123", label="Policy number")
    assert GeneralForm.model_validate({"fields": [good]}).fields[0].label == "Policy number"
    with pytest.raises(ValidationError):
        GeneralForm.model_validate({"fields": [field(name="reference_number")]})
    with pytest.raises(ValidationError):
        GeneralForm.model_validate({"fields": [good | {"label": "L" * 81}]})


def test_a_name_may_repeat_only_where_the_form_allows_it() -> None:
    assert repeated(FORMS["loan_application"], ["applicant_name", "loan_amount"]) == []
    assert repeated(
        FORMS["loan_application"], ["loan_amount", "applicant_name", "loan_amount"]
    ) == ["loan_amount"]
    general = FORMS["general_form"]
    assert repeated(general, ["party", "party", "date", "date", "amount"]) == []
    assert repeated(general, ["title", "party", "title"]) == ["title"]


def test_page_assignments_and_the_audit_trail() -> None:
    answer = PageAssignments.model_validate(
        {"pages": [{"page": 2, "form_type": "paystub", "confidence": 0.8, "evidence": "PAY STUB"}]}
    )
    assert answer.pages[0].form_type == "paystub"
    assert answer.pages[0].evidence == "PAY STUB"
    # A strict tool requires every property: an answer with no evidence is refused.
    with pytest.raises(ValidationError):
        PageAssignments.model_validate(
            {"pages": [{"page": 2, "form_type": "paystub", "confidence": 0.8}]}
        )
    with pytest.raises(ValidationError):
        PageAssignments.model_validate(
            {"pages": [{"page": 2, "form_type": "tax_return", "confidence": 0.8, "evidence": ""}]}
        )
    with pytest.raises(ValidationError):
        PageAssignments.model_validate(
            {
                "pages": [
                    {"page": n, "form_type": "paystub", "confidence": 0.8, "evidence": ""}
                    for n in range(1, 42)
                ]
            }
        )
    trail = AuditTrail.model_validate(
        {
            "envelope_id": "E-1",
            "signers": [{"name": "Jane", "email": "", "signed_at": ""}],
            "events": [
                {
                    "signer": 1,
                    "event": "Signed",
                    "occurred_at": "",
                    "ip_address": "",
                    "auth_method": "",
                }
            ],
        }
    )
    assert trail.signers[0].name == "Jane"
    with pytest.raises(ValidationError):
        AuditTrail.model_validate({"envelope_id": "E-1", "signers": [], "events": [], "run": "rm"})
    with pytest.raises(ValidationError):
        AuditTrail.model_validate(
            {
                "envelope_id": "E",
                "signers": [{"name": "x", "email": "", "signed_at": ""}] * 11,
                "events": [],
            }
        )


# --- Sensitive fields (question A) ---------------------------------------------------------------


def test_the_sensitive_fields_are_the_ones_the_owner_named() -> None:
    """Government ID, account and routing numbers, and a general form's reference numbers."""
    assert {form: set(spec.sensitive) for form, spec in FORMS.items()} == {
        "loan_application": {"applicant_ssn", "bank_account_number", "bank_routing_number"},
        "paystub": {"employee_ssn", "deposit_account_number"},
        "id_document": {"document_number"},
        "general_form": {"reference_number"},
    }
    # A date of birth is not one of them: it is whole in the database.
    assert "applicant_date_of_birth" not in FORMS["loan_application"].sensitive
    assert "date_of_birth" not in FORMS["id_document"].sensitive


def test_every_field_has_a_kind_the_grounding_check_knows() -> None:
    for spec in FORMS.values():
        assert set(spec.kinds.values()) <= set(get_args(extraction.Kind))


# --- Every field is optional (owner, 2026-11-30) ------------------------------------------------


def a_field(name: str, form_type: str) -> dict[str, Any]:
    entry = field(name=name, value="x", quote="x")
    return entry | {"label": "what the form calls it"} if form_type == "general_form" else entry


@pytest.mark.parametrize("form_type", list(FORMS))
def test_a_form_validates_with_any_of_its_fields_and_with_none(form_type: str) -> None:
    """Documents vary greatly: not every document has a loan number. No field of any form
    is required, so an answer with one field, with any few, or with none at all is valid."""
    spec = FORMS[form_type]
    names = list(spec.kinds)
    assert len(spec.model.model_validate({"fields": []}).fields) == 0  # type: ignore[attr-defined]
    for name in names:
        spec.model.model_validate({"fields": [a_field(name, form_type)]})
    # Every run of the names, from each start: any few of them, in any place of the list.
    for start in range(len(names)):
        for end in range(start + 1, len(names) + 1):
            chosen = [a_field(name, form_type) for name in names[start:end]]
            spec.model.model_validate({"fields": chosen})
    # And every other name alone with the last, so no name needs its neighbour.
    for name in names[:-1]:
        spec.model.model_validate(
            {"fields": [a_field(name, form_type), a_field(names[-1], form_type)]}
        )


def test_no_schema_has_a_list_that_must_have_an_entry() -> None:
    """Nothing in any tool's schema says "at least one": not a form's fields, not a trail's
    signers or events."""
    tools: list[type[BaseModel]] = [
        PageAssignments,
        AuditTrail,
        *(spec.model for spec in FORMS.values()),
    ]
    for tool in tools:
        raw = tool.model_json_schema()
        for node in nodes(raw):
            assert "minItems" not in node, tool
            assert "minContains" not in node, tool


def test_the_audit_trail_validates_with_nothing_in_it() -> None:
    assert AuditTrail.model_validate({"envelope_id": "", "signers": [], "events": []})
    AuditTrail.model_validate(
        {
            "envelope_id": "",
            "signers": [{"name": "", "email": "", "signed_at": ""}],
            "events": [
                {"signer": 0, "event": "", "occurred_at": "", "ip_address": "", "auth_method": ""}
            ],
        }
    )


def test_no_form_names_a_field_it_expects() -> None:
    """There is no list of expected or required fields anywhere in a form's description: a
    missing field is never flagged, never a reason for review, never a failure."""
    for spec in FORMS.values():
        assert not any("required" in name or "expected" in name for name in vars(spec)), (
            spec.form_type
        )


def test_a_returned_field_with_no_value_is_valid_and_is_not_a_reason_to_refuse_an_answer() -> None:
    """Owner, 2026-11-30: a model that returns a name with an empty value, where it should
    have left the name out, has that entry dropped. The answer is not refused."""
    for empty in ("", "   "):
        form = LoanApplication.model_validate(
            {"fields": [field(), field(name="loan_number", value=empty)]}
        )
        assert len(form.fields) == 2
    # A value is still text, and still has its limit.
    for bad in (None, 5, ["a"], "x" * 501):
        with pytest.raises(ValidationError):
            LoanApplication.model_validate({"fields": [field(value=bad)]})
