"""Contract Analysis: a group of documents checked against an envelope type (owner,
2026-12-27). The check itself, with no database and no model.

- A built-in form is present when a document of the group has a part of that fixed type.
- One of the tenant's own forms is present when a general form's stored title holds every
  word of the form's title or of one of its hints.
- A required field is filled when a value was stored under a name or label that holds
  every word of its name: the pipeline's own rule (`doctypes.matches`).
- Only an expected form counts as missing; only required fields are listed.
- The record takes two words for a form and two for a field, and nothing else.

Every name here is made up.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from pydantic import ValidationError

from assay_api import typecheck
from assay_schemas import analysis as rules
from assay_schemas import doctypes

TYPE_ID = "3f0c8d2e-5a41-4b7e-9c1d-2e6f7a8b9c0d"


def form(
    position: int,
    title: str = "",
    *,
    hints: tuple[str, ...] = (),
    built_in: str | None = None,
    expected: bool = True,
    required: tuple[str, ...] = (),
) -> typecheck.FormOfType:
    return typecheck.FormOfType(position, title, hints, built_in, expected, required)


def of_type(*forms: typecheck.FormOfType) -> typecheck.TypeOfEnvelope:
    return typecheck.TypeOfEnvelope(TYPE_ID, 3, "ELOANPKT", "Loan packet", tuple(forms))


def value(
    document: int,
    name: str,
    *,
    label: str = "",
    page: int | None = 1,
    form_type: str = "general_form",
    title: str | None = None,
) -> typecheck.StoredValue:
    return typecheck.StoredValue(document, page, form_type, name, label, title)


def docs(*forms: tuple[str, ...]) -> list[typecheck.DocForms]:
    return [typecheck.DocForms(n, held) for n, held in enumerate(forms, start=1)]


def test_a_built_in_form_is_present_when_a_document_has_a_part_of_its_type() -> None:
    checked = typecheck.check(
        of_type(
            form(1, built_in="loan_application"),
            form(2, built_in="paystub"),
            form(3, built_in="id_document"),
        ),
        docs(("loan_application", "audit_trail"), ("general_form",), ("paystub",)),
        [],
    )
    assert [(f.built_in, f.state, f.documents) for f in checked.forms] == [
        ("loan_application", "present", [1]),
        ("paystub", "present", [3]),
        ("id_document", "not_found", []),
    ]
    assert (checked.forms_missing, checked.fields_missing) == (1, 0)
    assert checked.fields == []


def test_a_tenants_form_is_present_by_its_title_or_a_hint_among_the_stored_form_titles() -> None:
    packet = form(1, "Loan packet", hints=("Promissory note", "Loan disclosure statement"))
    stored = [
        value(1, "title", title="PROMISSORY NOTE - Fixed Rate"),
        value(2, "title", title="Payment Authorization"),
        value(3, "title", title="Statement of Loan Disclosure"),
    ]
    checked = typecheck.check(of_type(packet), docs((), (), ()), stored)
    [found] = checked.forms
    assert (found.title, found.built_in, found.state, found.documents) == (
        "Loan packet",
        None,
        "present",
        [1, 3],
    )
    # Without a title that holds the words: not found, whatever else the documents store.
    other = [value(1, "title", title="Payment Authorization"), value(1, "party", label="Loan")]
    missed = typecheck.check(of_type(packet), docs(()), other)
    assert (missed.forms[0].state, missed.forms[0].documents, missed.forms_missing) == (
        "not_found",
        [],
        1,
    )


@pytest.mark.parametrize(
    "stored",
    [
        # A title of a built-in form's part is no general form's title.
        value(1, "title", form_type="loan_application", title="Loan packet"),
        # A value that is no title, though its label has the words.
        value(1, "party", label="Loan packet"),
        # Part of the words only.
        value(1, "title", title="Packet"),
    ],
)
def test_a_tenants_form_is_told_by_a_general_forms_title_and_nothing_else(
    stored: typecheck.StoredValue,
) -> None:
    checked = typecheck.check(of_type(form(1, "Loan packet")), docs(("general_form",)), [stored])
    assert checked.forms[0].state == "not_found"


def test_a_form_that_is_not_expected_is_never_counted_as_missing() -> None:
    checked = typecheck.check(
        of_type(form(1, built_in="paystub", expected=False), form(2, "Rider", expected=False)),
        docs(("loan_application",)),
        [],
    )
    assert [(f.expected, f.state) for f in checked.forms] == [
        (False, "not_found"),
        (False, "not_found"),
    ]
    assert checked.forms_missing == 0


def test_a_required_field_is_filled_by_the_pipelines_own_rule_and_says_where() -> None:
    packet = form(
        1,
        "Loan packet",
        required=("Borrower", "loan_number", "Maturity date", "Late fee"),
    )
    stored = [
        value(2, "party", label="Borrower name", page=3),
        value(1, "party", label="Co-Borrower", page=1),  # "co-borrower" has the word too
        value(1, "loan_number", form_type="loan_application", page=1),
        value(1, "date", label="Date of maturity", page=2),
        value(1, "amount", label="Fee", page=2),
    ]
    checked = typecheck.check(of_type(packet), docs((), ()), stored)
    got = {f.name: (f.state, [(p.document, p.page) for p in f.places]) for f in checked.fields}
    assert got == {
        "Borrower": ("filled", [(1, 1), (2, 3)]),
        "loan_number": ("filled", [(1, 1)]),
        "Maturity date": ("filled", [(1, 2)]),
        "Late fee": ("not_filled", []),
    }
    assert checked.fields_missing == 1
    # The rule is the pipeline's, word for word: what it calls missing is what is not filled.
    names = {v.name for v in stored} | {v.label for v in stored if v.label}
    assert doctypes.missing(list(packet.required), names) == ["Late fee"]


def test_a_value_stored_with_no_page_fills_its_field_and_has_no_place() -> None:
    checked = typecheck.check(
        of_type(form(1, "Note", required=("Lender",))),
        docs(()),
        [value(1, "party", label="Lender", page=None)],
    )
    [lender] = checked.fields
    assert (lender.state, lender.places) == ("filled", [])
    assert checked.fields_missing == 0


def test_a_field_has_at_most_four_places_and_a_name_is_listed_once_a_form() -> None:
    stored = [value(1, "party", label="Borrower", page=n) for n in range(1, 9)]
    checked = typecheck.check(
        of_type(form(1, "Note", required=("Borrower", "borrower", "BORROWER "))), docs(()), stored
    )
    [borrower] = checked.fields
    assert (
        [p.page for p in borrower.places]
        == [1, 2, 3, 4]
        == list(range(1, rules.MAX_FIELD_PLACES + 1))
    )


def test_a_built_in_form_has_no_field_list_and_an_optional_field_is_never_listed() -> None:
    # The route hands over required names only: a form with none lists none.
    checked = typecheck.check(
        of_type(form(1, built_in="loan_application"), form(2, "Note")),
        docs(("loan_application",)),
        [value(1, "title", title="Note"), value(1, "amount", label="Principal")],
    )
    assert checked.fields == [] and checked.fields_missing == 0
    assert [f.state for f in checked.forms] == ["present", "present"]


def test_the_record_names_the_type_by_its_id_and_version_and_takes_only_its_own_words() -> None:
    checked = typecheck.check(of_type(form(1, built_in="paystub")), docs(("paystub",)), [])
    assert (checked.version, checked.envelope_type_id, checked.envelope_type_version) == (
        rules.TYPE_CHECK_VERSION,
        TYPE_ID,
        3,
    )
    assert rules.FORM_STATES == ("present", "not_found")
    assert rules.FIELD_STATES == ("filled", "not_filled")
    whole = checked.model_dump()
    assert rules.type_check_of(whole) == checked
    # Never in part: one word that is not the record's own, one key more, and it is nothing.
    for broken in (
        {**whole, "forms": [{**whole["forms"][0], "state": "missing"}]},
        {**whole, "note": "x"},
        {**whole, "envelope_type_id": "not-an-id"},
        {**whole, "forms_missing": -1},
    ):
        assert rules.type_check_of(broken) is None
    with pytest.raises(ValidationError):
        rules.CheckedField(form=1, name="x", state="agree", places=[])  # type: ignore[arg-type]


def test_a_tenants_wording_is_matched_as_words_and_is_never_a_pattern() -> None:
    # Marks a pattern would read are no words at all: nothing matches everything.
    hostile = form(1, ".*", hints=("(?s).+", "%"), required=(".*", "%", "_"))
    stored = [value(1, "title", title="Anything at all"), value(1, "party", label="Anyone")]
    checked = typecheck.check(of_type(hostile), docs(("general_form",)), stored)
    assert checked.forms[0].state == "not_found"
    # A name with no word in it is not listed at all: it could never be filled.
    assert checked.fields == []


def test_the_check_asks_no_model_and_reads_nothing_of_the_summary() -> None:
    source = Path(typecheck.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert not any("bedrock" in name or "summary" in name or "query" in name for name in imported)
    assert "converse" not in source
