"""The evidence records hold numbers and codes from fixed lists, and no text (owner,
2026-12-04).

`FieldEvidence` says how a field that is not grounded differs from its page;
`PageSplitEvidence` says how a page came to be in its part. The owner's condition on both:
**only numbers and codes from fixed lists, with no text from a document.**

That is held here on the classes themselves, because every record the worker writes is made
through them and every record the API sends is accepted by them:

- no field of either class can hold a free string: each is a whole number, a number
  between 0 and 1, a true or false, nothing, or one of a fixed list of codes;
- an unknown key is refused, so nothing can be carried beside the fields;
- a text put in any field's place is refused, whatever the field;
- the lists of codes are exactly these. A new code is a deliberate change to this file.

`tests/unit/test_worker_evidence.py` holds the same on what the worker really writes, with
a document's own words planted in what it reads.
"""

from __future__ import annotations

import re
from typing import Any, get_args

import pytest
from pydantic import BaseModel, ValidationError

from assay_schemas import evidence
from assay_schemas.evidence import FieldEvidence, PageSplitEvidence
from assay_schemas.extraction import FORM_TYPES

# Words a document might hold. None of them is a code.
PLANTED = "Jane Testperson of 12 Example Street owes $1,250.00"

FIELD: dict[str, Any] = {
    "version": 1,
    "why": "quote_not_on_page",
    "page_source": "native",
    "page_placed": False,
    "value_on_page": 1,
    "quote_pieces": 3,
    "pieces_on_page": 3,
    "longest_run": 2,
    "run_from": 2,
    "break_kind": "piece_elsewhere_on_page",
    "two_runs": True,
    "gap_words": 3,
    "gap_lines": 1,
}
PAGE: dict[str, Any] = {
    "version": 1,
    "page": 5,
    "placed_by": "model",
    "rule": None,
    "said": "general_form",
    "kept": "general_form",
    "confidence": 0.9,
    "title_given": True,
    "title": "counted",
    "starts_part": True,
    "joined": "own_title",
}
BY_RULE: dict[str, Any] = PAGE | {
    "placed_by": "rule",
    "rule": "title",
    "said": None,
    "kept": "audit_trail",
    "confidence": None,
    "title_given": None,
    "title": None,
    "joined": "rule_title",
}

CODE = r"^[a-z][a-z_]*$"


def kinds(model: type[BaseModel]) -> dict[str, list[dict[str, Any]]]:
    """Each field's JSON schema, as the alternatives it may be, with references resolved."""
    schema = model.model_json_schema()
    named = schema.get("$defs", {})

    def resolved(part: dict[str, Any]) -> list[dict[str, Any]]:
        if "$ref" in part:
            return resolved(named[part["$ref"].rsplit("/", 1)[1]])
        if "anyOf" in part:
            return [leaf for option in part["anyOf"] for leaf in resolved(option)]
        return [part]

    assert schema["additionalProperties"] is False
    return {name: resolved(part) for name, part in schema["properties"].items()}


# --- The owner's assertion: numbers and codes from fixed lists, and nothing else ------------------


@pytest.mark.parametrize("model", [FieldEvidence, PageSplitEvidence])
def test_no_field_can_hold_a_text_only_a_number_a_true_or_false_or_a_fixed_code(
    model: type[BaseModel],
) -> None:

    seen = kinds(model)
    assert set(seen) == set(model.model_fields)
    for name, options in seen.items():
        for option in options:
            if "const" in option:
                # The record's own version: one fixed whole number.
                assert option["const"] == 1 and name == "version", name
            elif "enum" in option:
                # A code from a fixed list: lower-case words joined by underscores.
                assert option.get("type") == "string", name
                assert option["enum"] and all(re.match(CODE, code) for code in option["enum"]), name
            else:
                # Never a free string, an object or a list.
                assert option.get("type") in ("integer", "number", "boolean", "null"), (
                    name,
                    option,
                )
            for key in ("pattern", "format", "items", "properties"):
                assert key not in option, (name, key)


@pytest.mark.parametrize(
    ("model", "good"),
    [(FieldEvidence, FIELD), (PageSplitEvidence, PAGE), (PageSplitEvidence, BY_RULE)],
)
def test_a_text_in_any_fields_place_is_refused(
    model: type[BaseModel], good: dict[str, Any]
) -> None:
    # Q3 (owner, 2026-12-06): a page's record also has `kept_why`, empty here.
    extra = {"kept_why": None} if model is PageSplitEvidence else {}
    assert model.model_validate(good).model_dump() == good | extra
    for name in model.model_fields:
        for text in (PLANTED, "", "Payment receipt", "1"):
            with pytest.raises(ValidationError):
                model.model_validate(good | {name: text})


@pytest.mark.parametrize(("model", "good"), [(FieldEvidence, FIELD), (PageSplitEvidence, PAGE)])
def test_an_unknown_key_is_refused_so_nothing_rides_beside_the_fields(
    model: type[BaseModel], good: dict[str, Any]
) -> None:
    for key, value in (("quote", PLANTED), ("title_line", "Payment receipt"), ("note", 1)):
        with pytest.raises(ValidationError):
            model.model_validate(good | {key: value})


@pytest.mark.parametrize(
    ("model", "good", "name", "wrong"),
    [
        # A number is a number: never a text that reads as one, never a true or false.
        (FieldEvidence, FIELD, "value_on_page", "1"),
        (FieldEvidence, FIELD, "value_on_page", True),
        (FieldEvidence, FIELD, "value_on_page", 1.5),
        (FieldEvidence, FIELD, "value_on_page", -1),
        (FieldEvidence, FIELD, "run_from", 0),
        (FieldEvidence, FIELD, "quote_pieces", 10_000_001),
        # A true or false is not a number or a word.
        (FieldEvidence, FIELD, "page_placed", 1),
        (FieldEvidence, FIELD, "two_runs", "true"),
        (PageSplitEvidence, PAGE, "starts_part", 0),
        # A confidence is a number from 0 to 1.
        (PageSplitEvidence, PAGE, "confidence", "0.9"),
        (PageSplitEvidence, PAGE, "confidence", 1.01),
        (PageSplitEvidence, PAGE, "page", 0),
        # A code is one of its list, in its own case.
        (FieldEvidence, FIELD, "why", "Quote_Not_On_Page"),
        (FieldEvidence, FIELD, "break_kind", "word"),
        (PageSplitEvidence, PAGE, "title", "payment receipt"),
        (PageSplitEvidence, PAGE, "kept", "Loan application"),
        (PageSplitEvidence, PAGE, "said", "receipt"),
        (PageSplitEvidence, PAGE, "joined", "counted"),
        # Another version is another record.
        (FieldEvidence, FIELD, "version", 2),
        (PageSplitEvidence, PAGE, "version", "1"),
    ],
)
def test_each_kind_of_value_is_held_strictly(
    model: type[BaseModel], good: dict[str, Any], name: str, wrong: Any
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(good | {name: wrong})


def test_the_lists_of_codes_are_exactly_these() -> None:
    assert get_args(evidence.NotGroundedWhy) == (
        "quote_not_on_page",
        "value_not_in_quote",
        "quote_and_value",
    )
    assert get_args(evidence.PageSource) == ("native", "ocr")
    assert set(get_args(evidence.BreakKind)) == {
        "word_not_on_page",
        "number_not_on_page",
        "number_written_differently",
        "piece_elsewhere_on_page",
        "characters_only",
    }
    assert set(get_args(evidence.PlacedBy)) == {"rule", "model", "no_answer"}
    assert set(get_args(evidence.RuleCode)) == {
        "title",
        "numbered_page",
        "running_title",
        "no_text",
        # Q1 (owner, 2026-12-06): an audit trail's last rows on a page of their own.
        "trail_continuation",
    }
    assert set(get_args(evidence.TitleCode)) == {
        "counted",
        "none_given",
        "not_on_page",
        "not_written_as_title",
        "sentence_case_after_first_lines",
        "line_of_page_before",
        "section_heading",
        "attached_heading",
    }
    assert set(get_args(evidence.JoinedCode)) == {
        "first_page",
        "rule_title",
        "rule_other_type",
        "own_title",
        "other_type",
        "attached_after_rule_page",
        "rule_continues",
        "same_title",
        "same_type",
        "no_title_same_type",
        # Q1 (owner, 2026-12-06): the kept type joins.
        "no_title_same_kept_type",
        "attached_heading",
    }
    # Q1 (owner, 2026-12-06): why the title-word gate did not keep a type.
    assert set(get_args(evidence.KeptWhy)) == {
        "no_evidence_given",
        "no_line_names_the_type",
        "evidence_not_that_line",
        "part_of_a_line_not_a_title",
    }
    # The form types are the split's own five.
    assert set(FORM_TYPES) == {
        "loan_application",
        "paystub",
        "id_document",
        "audit_trail",
        "general_form",
    }
    assert evidence.EVIDENCE_VERSION == 1


def test_the_codes_that_begin_a_part_are_six_of_the_twelve() -> None:
    joined = set(get_args(evidence.JoinedCode))
    assert joined >= evidence.STARTS_A_PART
    assert joined - evidence.STARTS_A_PART == {
        "rule_continues",
        "same_title",
        "same_type",
        "no_title_same_type",
        "no_title_same_kept_type",  # Q2 (owner, 2026-12-06)
        "attached_heading",
    }


def test_a_field_whose_quote_is_on_its_page_has_only_the_first_four_facts() -> None:
    short = {
        "why": "value_not_in_quote",
        "page_source": "ocr",
        "page_placed": True,
        "value_on_page": 0,
    }
    made = FieldEvidence.model_validate(short).model_dump()
    assert made == FIELD | short | dict.fromkeys(
        (
            "quote_pieces",
            "pieces_on_page",
            "longest_run",
            "run_from",
            "break_kind",
            "two_runs",
            "gap_words",
            "gap_lines",
        )
    )


# --- What may be sent: a stored record only as the class accepts it ------------------------------


def test_a_stored_record_is_sent_only_as_the_class_accepts_it() -> None:
    assert evidence.field_evidence(FIELD) == FIELD
    # Q3 (owner, 2026-12-06): with `kept_why`, empty.
    empty = {"kept_why": None}
    assert evidence.split_evidence([PAGE, BY_RULE]) == [PAGE | empty, BY_RULE | empty]
    assert evidence.split_evidence([]) == []


@pytest.mark.parametrize(
    "stored",
    [
        None,
        PLANTED,
        7,
        [FIELD],
        FIELD | {"quote": PLANTED},
        FIELD | {"break_kind": PLANTED},
        FIELD | {"value_on_page": PLANTED},
        {key: value for key, value in FIELD.items() if key != "why"},
    ],
)
def test_a_stored_field_record_with_anything_else_in_it_is_not_sent(stored: Any) -> None:
    assert evidence.field_evidence(stored) is None


@pytest.mark.parametrize(
    "stored",
    [
        None,
        PLANTED,
        PAGE,
        [PAGE, PLANTED],
        [PAGE | {"title": "Payment receipt"}],
        [PAGE, BY_RULE | {"title_line": PLANTED}],
        [{key: value for key, value in PAGE.items() if key != "joined"}],
    ],
)
def test_a_stored_part_record_with_anything_else_in_it_is_not_sent_at_all(stored: Any) -> None:
    """One page's record that is not accepted withholds the whole part's: nothing of it is
    sent in part."""
    assert evidence.split_evidence(stored) is None
