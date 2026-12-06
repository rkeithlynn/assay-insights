"""Three fixes to field extraction after the first real documents (owner, 2026-12-01), run
through the worker's own steps against a real PostgreSQL with a stand-in model:

1. **Which grounding rule failed is recorded**: two booleans a field in the fields object,
   two counts on the `extract` event. Counts only in the event and the log.
2. **The looser check**: a text value or a code the two rules refuse is grounded when the
   page itself shows it, and carries a note (`grounded_loosely`), never a reason for review.
3. **A reference number the document already stores whole is stored whole too**: a general
   form's reference number only, decided once every form is read, from the values alone.

Every text here is made up. `tests/unit/test_worker_grounding_looser.py` has the looser
check's own limits.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import NOTE_CODES
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels, loan_application, reads_the_package
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import every_stored_value, start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    fields_object,
    note,
    package,
    parts,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db


def one(name: str, value: str, quote: str, page: int = 1, **more: Any) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.9, "quote": quote} | more


def grounding_rows(w: World, doc_id: uuid.UUID) -> dict[str, tuple[Any, ...]]:  # noqa: F811
    rows = w.db.rows(
        "SELECT field, value, grounded, grounded_by, masked FROM assay.extracted_fields "
        "WHERE document_id = %s AND attempt = 1",
        doc_id,
    )
    return {field: (value, grounded, by, masked) for field, value, grounded, by, masked in rows}


# --- 1 and 2: which rule failed, and the looser check --------------------------------------------

ADDRESS = "200 Sample Avenue Suite 9, Sampletown, EX 00001"


def flagged_page() -> list[list[str]]:
    """A loan application with an address printed across two lines and a number in a box
    whose labels are one row and whose values are the next."""
    pages = package()[:1]
    pages[0] += [
        "Mailing address:",
        "200 Sample Avenue Suite 9",
        "Sampletown, EX 00001",
        "Principal Loan No Officer",
        "$250,000.00 0000098765 XYZ",
    ]
    return pages


def five_fields(call: Call) -> dict[str, Any]:
    return {
        "fields": [
            # Both rules hold.
            one("applicant_name", "Jane Testperson", "Borrower: Jane Testperson"),
            # The quote is the two printed lines; the value joins them with a comma the page
            # does not have: the value is not in the quote.
            one("applicant_address", ADDRESS, "200 Sample Avenue Suite 9\nSampletown, EX 00001"),
            # The quote puts the box's label beside its value: the quote is not on the page.
            one("loan_number", "0000098765", "Loan No 0000098765"),
            # Invented, with made-up evidence: the quote is not on the page, and neither are
            # the value's words.
            one("employer_name", "Acme Corp", "Employer: Acme Corp"),
            # The quote is on the page and shows another amount.
            one("loan_amount", "999999.00", "Amount: $250,000.00"),
        ]
    }


def test_which_rule_failed_is_recorded_and_the_looser_check_grounds_what_the_page_shows(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    doc_id, b, job = start(w, pdf(flagged_page()))
    models = reads_the_package(record_loan_application=five_fields)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"

    # The database row: whether it is grounded, and how.
    assert grounding_rows(w, doc_id) == {
        "applicant_name": ("Jane Testperson", True, "quote", False),
        "applicant_address": (ADDRESS, True, "page", False),
        "loan_number": ("0000098765", True, "page", False),
        "employer_name": ("Acme Corp", False, None, False),
        "loan_amount": ("999999.00", False, None, False),
    }
    # The tenant's fields object: each of the two rules by itself, for every field.
    stored = {f["name"]: f for f in fields_object(w, b, doc_id)["parts"][0]["fields"]}
    said = {
        name: (f["quote_on_page"], f["value_in_quote"], f["grounded"], f["grounded_by"])
        for name, f in stored.items()
    }
    assert said == {
        "applicant_name": (True, True, True, "quote"),
        "applicant_address": (True, False, True, "page"),
        "loan_number": (False, True, True, "page"),
        "employer_name": (False, True, False, None),
        "loan_amount": (True, False, False, None),
    }
    # The event: counts only. Each rule's failures are counted over every field, whether or
    # not the looser check then grounded the value.
    result = detail(w, doc_id, "extract")
    counts = {
        key: result[key]
        for key in (
            "fields",
            "fields_flagged",
            "fields_ungrounded",
            "fields_quote_not_on_page",
            "fields_value_not_in_quote",
            "fields_grounded_loosely",
            "fields_unmasked",
        )
    }
    assert counts == {
        "fields": 5,
        "fields_flagged": 2,
        "fields_ungrounded": 2,
        "fields_quote_not_on_page": 2,
        "fields_value_not_in_quote": 2,
        "fields_grounded_loosely": 2,
        "fields_unmasked": 0,
    }
    assert all(type(value) is int for value in counts.values())
    # Two values were not found on the page: a reason for review. Two were found by the
    # looser check: a note, in the notes' own list.
    assert (result["review"], result["notes"]) == (["ungrounded_value"], ["grounded_loosely"])
    # The event names no field and holds no value or quote.
    assert "Sample Avenue" not in repr(result) and "0000098765" not in repr(result)
    assert "applicant_address" not in repr(result)
    # The log line: the same counts, and nothing else of the fields.
    [line] = [r for r in caplog.records if r.getMessage() == "fields extracted"]
    for key, value in counts.items():
        assert line.__dict__[key] == value
    assert "Sample Avenue" not in caplog.text and "0000098765" not in caplog.text
    assert "Loan No" not in caplog.text


def test_the_note_is_a_note_and_a_document_whose_only_mark_it_is_ends_ready(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    assert "grounded_loosely" in NOTE_CODES
    doc_id, b, job = start(w, pdf(flagged_page()))

    def application(call: Call) -> dict[str, Any]:
        return {"fields": five_fields(call)["fields"][:3]}

    models = reads_the_package(record_loan_application=application)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "extract")
    assert (result["review"], result["notes"]) == ([], ["grounded_loosely"])
    assert (result["fields_flagged"], result["fields_grounded_loosely"]) == (0, 2)
    # A note never makes a document need review.
    assert doc(w, doc_id)[0] == "ready"
    assert review_reasons(w, doc_id) == []


def test_a_date_an_amount_and_a_whole_number_keep_the_two_rules_in_the_step(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """Each value is printed on the page, and each quote puts a label beside it that the page
    has elsewhere. A code would be grounded by the page; these three are not."""
    doc_id, b, job = start(w, pdf(package()[:1]))

    def application(call: Call) -> dict[str, Any]:
        return {
            "fields": [
                one("applicant_date_of_birth", "1980-01-01", "Born 1980-01-01"),
                one("loan_amount", "250000.00", "Principal $250,000.00"),
                one("loan_term_months", "360", "Months 360"),
            ]
        }

    models = reads_the_package(record_loan_application=application)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert {name: row[1:3] for name, row in grounding_rows(w, doc_id).items()} == {
        "applicant_date_of_birth": (False, None),
        "loan_amount": (False, None),
        "loan_term_months": (False, None),
    }
    result = detail(w, doc_id, "extract")
    assert (result["fields_ungrounded"], result["fields_grounded_loosely"]) == (3, 0)
    assert (result["review"], result["notes"]) == (["ungrounded_value"], [])


def test_a_document_read_well_records_no_failure_and_no_note(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "extract")
    assert (
        result["fields_quote_not_on_page"],
        result["fields_value_not_in_quote"],
        result["fields_grounded_loosely"],
        result["fields_unmasked"],
    ) == (0, 0, 0, 0)
    assert result["notes"] == []
    # Every field of this step was grounded by its quote. (The audit trail's envelope ID is
    # the signers step's row, which says nothing of how.)
    by = w.db.rows(
        "SELECT DISTINCT f.grounded_by FROM assay.extracted_fields f "
        "JOIN assay.document_parts p ON p.id = f.part_id "
        "WHERE f.document_id = %s AND p.form_type <> 'audit_trail'",
        doc_id,
    )
    assert by == [("quote",)]


# --- 3: a reference number the document already stores whole --------------------------------------

LOAN = "LN-2026-0042"


def statement_page() -> list[str]:
    return [
        *note(),
        "ACCOUNT STATEMENT",
        "Loan reference: LN 2026 0042",
        "Statement number: REF-000777",
        "Customer number: CN-555-0199",
    ]


def application_page() -> list[str]:
    [page] = package(loan=LOAN)[:1]
    return [*page, f"Deposit account: {LOAN}"]


def statement(call: Call) -> dict[str, Any]:
    [page] = call.pages

    def ref(label: str, value: str, quote: str) -> dict[str, Any]:
        return one("reference_number", value, quote, page) | {"label": label}

    return {
        "fields": [
            # The loan application's own loan number, as this page writes it.
            ref("Loan reference", "LN 2026 0042", "Loan reference: LN 2026 0042"),
            # Another number, which the model labels as if it were the loan number.
            ref("Loan number", "REF-000777", "Statement number: REF-000777"),
            ref("Customer number", "CN-555-0199", "Customer number: CN-555-0199"),
        ]
    }


def application(call: Call) -> dict[str, Any]:
    [page] = call.pages
    fields = [f | {"page": page} for f in loan_application(call)["fields"]]
    # A bank number that happens to equal the loan number: sensitive, whatever it equals.
    fields.append(one("bank_account_number", LOAN, f"Deposit account: {LOAN}", page))
    return {"fields": fields}


@pytest.mark.parametrize("statement_first", [True, False])
def test_a_reference_number_the_document_stores_whole_is_whole_whatever_the_forms_order(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    statement_first: bool,
) -> None:
    pages = [statement_page(), application_page()]
    if not statement_first:
        pages.reverse()
    doc_id, b, job = start(w, pdf(pages))
    models = FakeModels(
        answers={"record_general_form": statement, "record_loan_application": application}
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    order = (
        ["general_form", "loan_application"]
        if statement_first
        else ["loan_application", "general_form"]
    )
    assert [p[3] for p in parts(w, doc_id)] == order

    rows = grounding_rows(w, doc_id)
    # The loan application's loan number is whole, as it always was.
    assert rows["loan_number"] == (LOAN, True, "quote", False)
    # The general form's reference number that equals it, as a code, is whole too: masking
    # it would hide nothing.
    assert rows["reference_number: Loan reference"] == ("LN 2026 0042", True, "quote", False)
    # Every other reference number keeps its last four characters, whatever its label says.
    assert rows["reference_number: Loan number"] == ("0777", True, "quote", True)
    assert rows["reference_number: Customer number"] == ("0199", True, "quote", True)
    # Never a bank number, a tax ID or an identity document number: masked, though it equals
    # the loan number.
    assert rows["bank_account_number"] == ("0042", True, "quote", True)

    assert detail(w, doc_id, "extract")["fields_unmasked"] == 1
    general = next(
        p for p in fields_object(w, b, doc_id)["parts"] if p["form_type"] == "general_form"
    )
    kept = {f["label"]: (f["sensitive"], f["unmasked"]) for f in general["fields"]}
    assert kept == {
        "Loan reference": (False, True),
        "Loan number": (True, False),
        "Customer number": (True, False),
    }
    # The masked values are whole in the fields object, and in no table.
    everything = every_stored_value(w)
    assert "REF-000777" not in everything and "CN-555-0199" not in everything


def test_with_no_whole_value_to_equal_a_reference_number_stays_masked(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The loan application is not in this document: nothing stores the number whole."""
    doc_id, b, job = start(w, pdf([statement_page()]))
    models = FakeModels(answers={"record_general_form": statement})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    rows = grounding_rows(w, doc_id)
    assert rows["reference_number: Loan reference"] == ("0042", True, "quote", True)
    assert detail(w, doc_id, "extract")["fields_unmasked"] == 0
