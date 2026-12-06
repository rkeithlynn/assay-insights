"""The page of an extracted field (owner, 2026-12-01).

Seen on a made-up note sent as page 11: in about half its answers the model put page 1 on
every field, and the step refused the whole answer for it ("a page that was not shown"),
asked once more, and then the form had no fields and the document needed review.

The rule now:

- where a call shows one page, the code sets every field's page to it and does not take it
  from the model;
- where a call shows several pages, a field that names a page outside them is dropped on its
  own, counted and is a reason for review, and the rest of the answer is kept;
- a whole answer is refused only when it cannot be read at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from assay_schemas.extraction import FORMS
from assay_workers.worker import extract
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, loan_application, reads_the_package
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    field_rows,
    note,
    package,
    parts,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

LOAN = FORMS["loan_application"]
TOOL = "record_loan_application"


def field(name: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.9, "quote": quote}


NAME = field("applicant_name", "Jane Testperson", 1, "Borrower: Jane Testperson")
NUMBER = field("loan_number", "TEST-T", 1, "Loan number: TEST-T")


# --- The check itself --------------------------------------------------------------------------


@pytest.mark.parametrize("named", [1, 2, 11, 99])
def test_a_call_that_shows_one_page_has_its_fields_on_that_page_whatever_the_model_wrote(
    named: int,
) -> None:
    checked = extract._check(LOAN, (11,), {"fields": [NAME | {"page": named}, NUMBER]})
    assert [(f.name, f.page) for f in checked.fields] == [
        ("applicant_name", 11),
        ("loan_number", 11),
    ]
    assert checked.page_not_shown == 0


def test_in_a_call_that_shows_several_pages_a_field_outside_them_is_dropped_alone() -> None:
    given = {
        "fields": [
            NAME | {"page": 4},
            NUMBER | {"page": 1},  # the call was shown pages 4 to 6
            field("loan_amount", "250000.00", 6, "Amount: $250,000.00"),
            field("property_address", "100 Example Street", 7, "Property: 100 Example Street"),
        ]
    }
    checked = extract._check(LOAN, (4, 5, 6), given)
    # The two inside are kept, each on the page it named: nothing is moved.
    assert [(f.name, f.page) for f in checked.fields] == [
        ("applicant_name", 4),
        ("loan_amount", 6),
    ]
    assert checked.page_not_shown == 2


def test_an_answer_that_cannot_be_read_is_still_refused_whole() -> None:
    """A page that is no number is the tool's own class refusing the answer, on one page or
    on several: that is not a page outside the call."""
    for pages in ((1,), (1, 2)):
        with pytest.raises(ValidationError):
            extract._check(LOAN, pages, {"fields": [NAME | {"page": "one"}]})
        with pytest.raises(ValidationError):
            extract._check(LOAN, pages, {"fields": "all of them"})


# --- The step ----------------------------------------------------------------------------------


@requires_db
@pytest.mark.parametrize("named", [2, 99])
def test_a_wrong_page_in_a_one_page_call_no_longer_costs_the_form_its_fields(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    named: int,
) -> None:
    """Was (until 2026-12-01): asked twice, no field rows, `validation_failed`. The loan
    application of the package is page 1; page 2 is its paystub and page 99 no page at all."""
    doc_id, b, job = start(w, pdf(package()))
    models = reads_the_package(
        record_loan_application=lambda call: {"fields": [NAME | {"page": named}]}
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    # Asked once: the answer is kept, and the field is on the page the call showed.
    assert len(models.of(TOOL)) == 1
    rows = [r for r in field_rows(w, doc_id) if r[0] == "loan_application"]
    assert [(r[1], r[3], r[4]) for r in rows] == [("applicant_name", 1, True)]
    result = detail(w, doc_id, "extract")
    assert (result["review"], result["model_retries"]) == ([], 0)
    assert result["fields_page_not_shown"] == 0


@requires_db
def test_a_field_outside_a_several_page_call_is_dropped_alone_counted_and_a_reason_for_review(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The owner's test: one field names a page outside the pages shown. It alone is left
    out; it is counted; the reason is raised; the rest of the answer is kept."""
    first = package()[0] + ["Page 1 of 3"]
    second = [*note(), "Section 2", "Employer: Example Employer, Inc.", "Page 2 of 3"]
    third = [*note(), "Section 3", "Declarations: none.", "Page 3 of 3"]
    doc_id, b, job = start(w, pdf([first, second, third]))

    def answer(call: Call) -> dict[str, Any]:
        fields = loan_application(call)["fields"]
        outside = field("employer_name", "Example Employer, Inc.", 9, "Employer: Example Employer")
        return {"fields": [*fields, outside]}

    models = reads_the_package(record_loan_application=answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    # One part of three pages, read in one call that showed all three.
    assert [p[1:4] for p in parts(w, doc_id)] == [(1, 3, "loan_application")]
    [call] = models.of(TOOL)
    assert tuple(call.pages) == (1, 2, 3)
    # Everything else the answer gave is kept, each on its own page; the one outside is not.
    rows = field_rows(w, doc_id)
    assert sorted(r[1] for r in rows) == [
        "applicant_date_of_birth",
        "applicant_name",
        "applicant_phone",
        "loan_amount",
        "loan_number",
        "loan_term_months",
        "property_address",
    ]
    assert {r[3] for r in rows} == {1}
    result = detail(w, doc_id, "extract")
    assert result["fields"] == 7 and result["fields_page_not_shown"] == 1
    assert result["review"] == ["page_not_shown"]
    # Not asked again, and not `validation_failed`: the answer was usable.
    assert (result["model_calls"], result["model_retries"]) == (1, 0)
    # A reason for review, never a note: the document needs review, for that reason alone.
    assert result["notes"] == []
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["page_not_shown"]


def test_the_reason_is_a_reason_for_review_and_no_note() -> None:
    from assay_schemas.extraction import NOTE_CODES

    assert extract.PAGE_NOT_SHOWN == "page_not_shown"
    assert extract.PAGE_NOT_SHOWN not in NOTE_CODES
