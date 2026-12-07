"""A value cited to the wrong page of its form (owner, 2026-12-04).

Seen on a real document: four values printed on page 2 of a two-page form were cited to
page 1, and flagged "Not found on the page". The value and its quote were right; only the
page number was not.

The rule now: when a field's quote is not on the page it was cited to and is on another
page its call showed, code puts the field on the first such page. The value is then checked
there as any other is, so it is grounded if its quote confirms it. The row keeps the page
the model gave (`page_cited`), the step records a note (`page_corrected`) and a count, and
none of it is a reason for review. A quote on no page the call showed is flagged as before.

Made-up pages only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import FORMS, NOTE_CODES, not_grounded_why
from assay_workers.worker import extract, grounding
from assay_workers.worker import run as worker_run
from assay_workers.worker.pagetext import PageTexts
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, loan_application, reads_the_package
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    field_rows,
    fields_object,
    note,
    package,
    parts,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

LOAN = FORMS["loan_application"]
TOOL = "record_loan_application"

ONE = "LOAN APPLICATION\nBorrower: Jane Testperson\nLoan number: TEST-P\nPage 1 of 3"
TWO = "Section 2\nEmployer: Example Employer, Inc.\nAnnual income: $96,000.00\nPage 2 of 3"
THREE = "Section 3\nEmployer: Example Employer, Inc.\nLoan purpose: Purchase\nPage 3 of 3"


def field(name: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.9, "quote": quote}


@pytest.fixture
def texts(tmp_path: Path) -> Iterator[PageTexts]:
    made = PageTexts.from_pages(
        [
            {"page": n, "source": "native", "text": text}
            for n, text in enumerate((ONE, TWO, THREE), 1)
        ],
        tmp_path / "pages.jsonl",
    )
    try:
        yield made
    finally:
        made.close()


def found(texts: PageTexts, given: dict[str, Any], shown: tuple[int, ...]) -> extract.Found:
    [raw] = extract._check(LOAN, shown, {"fields": [given]}).fields
    made = extract._found(LOAN, texts, raw, None, shown)
    assert made is not None
    return made


# --- The rule ----------------------------------------------------------------------------------


def test_a_quote_on_another_page_of_the_form_puts_the_field_there_and_it_is_grounded(
    texts: PageTexts,
) -> None:
    """The owner's case: printed on page 2, cited to page 1."""
    income = field("annual_income", "96000.00", 1, "Annual income: $96,000.00")
    got = found(texts, income, (1, 2, 3))
    assert (got.page, got.page_cited) == (2, 1)
    assert got.grounded and got.grounded_by == grounding.BY_QUOTE
    assert got.quote_on_page and got.value_in_quote and not got.quote_by_words
    assert not_grounded_why(got.grounded, got.quote_on_page, got.value_in_quote) is None


def test_a_quote_on_two_other_pages_goes_to_the_first(texts: PageTexts) -> None:
    employer = field(
        "employer_name", "Example Employer, Inc.", 1, "Employer: Example Employer, Inc."
    )
    got = found(texts, employer, (1, 2, 3))
    assert (got.page, got.page_cited) == (2, 1)
    assert got.grounded
    # The first in page order, whatever page it was cited to: from page 3's side there is
    # nothing to do, because the quote is on page 3 itself.
    assert (found(texts, employer | {"page": 3}, (1, 2, 3)).page_cited) is None


def test_a_quote_on_its_cited_page_stays_there_though_another_page_has_it_too(
    texts: PageTexts,
) -> None:
    employer = field(
        "employer_name", "Example Employer, Inc.", 3, "Employer: Example Employer, Inc."
    )
    got = found(texts, employer, (1, 2, 3))
    assert (got.page, got.page_cited, got.grounded) == (3, None, True)
    name = field("applicant_name", "Jane Testperson", 1, "Borrower: Jane Testperson")
    got = found(texts, name, (1, 2, 3))
    assert (got.page, got.page_cited, got.grounded) == (1, None, True)


def test_a_quote_on_no_page_of_the_form_is_flagged_as_before(texts: PageTexts) -> None:
    income = field("monthly_income", "8000.00", 1, "Monthly income: $8,000.00")
    got = found(texts, income, (1, 2, 3))
    # It stays on the page it was cited to, and nothing says its page was set.
    assert (got.page, got.page_cited) == (1, None)
    assert not got.grounded and not got.quote_on_page
    assert not_grounded_why(got.grounded, got.quote_on_page, got.value_in_quote) == (
        "quote_not_on_page"
    )


def test_only_the_pages_the_call_showed_are_looked_at(texts: PageTexts) -> None:
    """A model can quote only what it was shown: a page of another call is not searched."""
    income = field("annual_income", "96000.00", 1, "Annual income: $96,000.00")
    got = found(texts, income, (1, 3))
    assert (got.page, got.page_cited, got.grounded) == (1, None, False)


def test_a_call_that_shows_one_page_moves_nothing(texts: PageTexts) -> None:
    income = field("annual_income", "96000.00", 1, "Annual income: $96,000.00")
    got = found(texts, income, (1,))
    assert (got.page, got.page_cited, got.grounded) == (1, None, False)
    # And with no pages given at all, as a caller from before this rule calls it.
    [raw] = extract._check(LOAN, (1, 2, 3), {"fields": [income]}).fields
    old = extract._found(LOAN, texts, raw)
    assert old is not None and (old.page, old.page_cited, old.grounded) == (1, None, False)


def test_a_quote_found_on_the_other_page_by_its_words_is_moved_and_says_so(
    texts: PageTexts,
) -> None:
    # The page prints a comma after "Employer" nowhere: the quote differs in punctuation only.
    employer = field(
        "employer_name", "Example Employer, Inc.", 1, "Employer - Example Employer Inc"
    )
    assert not grounding.quote_as_written(employer["quote"], TWO)
    got = found(texts, employer, (1, 2, 3))
    assert (got.page, got.page_cited) == (2, 1)
    assert got.quote_on_page and got.quote_by_words


def test_the_value_is_still_held_to_its_quote_on_the_page_it_is_put_on(texts: PageTexts) -> None:
    """Moving the field does not ground it: the quote must still confirm the value."""
    income = field("annual_income", "69000.00", 1, "Annual income: $96,000.00")
    got = found(texts, income, (1, 2, 3))
    assert (got.page, got.page_cited) == (2, 1)
    assert not got.grounded and got.quote_on_page and not got.value_in_quote
    assert not_grounded_why(got.grounded, got.quote_on_page, got.value_in_quote) == (
        "value_not_in_quote"
    )


def test_the_note_is_a_note_and_never_a_reason_for_review() -> None:
    assert extract.PAGE_CORRECTED == "page_corrected"
    assert extract.PAGE_CORRECTED in NOTE_CODES


# --- The step ----------------------------------------------------------------------------------


def three_pages() -> list[list[str]]:
    first = package()[0] + ["Page 1 of 3"]
    second = [
        *note(),
        "Section 2",
        "Employer: Example Employer, Inc.",
        "Annual income: $96,000.00",
        "Page 2 of 3",
    ]
    third = [*note(), "Section 3", "Employer: Example Employer, Inc.", "Page 3 of 3"]
    return [first, second, third]


def new_columns(w: World, doc_id: Any) -> dict[str, tuple[Any, ...]]:  # noqa: F811
    rows = w.db.rows(
        "SELECT field, page_no, page_cited, quote_by_words, grounded, not_grounded_why "
        "FROM assay.extracted_fields WHERE document_id = %s AND attempt = 1",
        doc_id,
    )
    return {row[0]: tuple(row[1:]) for row in rows}


@requires_db
def test_values_of_page_2_cited_to_page_1_are_put_on_page_2_and_the_document_is_ready(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(three_pages()))

    def answer(call: Call) -> dict[str, Any]:
        fields = loan_application(call)["fields"]
        # Both are printed on page 2 (the employer on page 3 too), and cited to page 1.
        employer = field(
            "employer_name", "Example Employer, Inc.", 1, "Employer: Example Employer, Inc."
        )
        income = field("annual_income", "96000.00", 1, "Annual income: $96,000.00")
        return {"fields": [*fields, employer, income]}

    models = reads_the_package(record_loan_application=answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert [p[1:4] for p in parts(w, doc_id)] == [(1, 3, "loan_application")]
    [call] = models.of(TOOL)
    assert tuple(call.pages) == (1, 2, 3)

    rows = {r[1]: r for r in field_rows(w, doc_id)}
    # (page, grounded): the two are on page 2, grounded; every other field is on page 1.
    assert (rows["employer_name"][3], rows["employer_name"][4]) == (2, True)
    assert (rows["annual_income"][3], rows["annual_income"][4]) == (2, True)
    assert {r[3] for name, r in rows.items() if name not in ("employer_name", "annual_income")} == {
        1
    }
    columns = new_columns(w, doc_id)
    # (page, the page that was cited, by its words, grounded, why not)
    assert columns["employer_name"] == (2, 1, False, True, None)
    assert columns["annual_income"] == (2, 1, False, True, None)
    assert {name: row[1] for name, row in columns.items() if row[1] is not None} == {
        "employer_name": 1,
        "annual_income": 1,
    }

    result = detail(w, doc_id, "extract")
    assert result["fields"] == 9 and result["fields_page_corrected"] == 2
    assert (result["fields_flagged"], result["fields_quote_not_on_page"]) == (0, 0)
    # A note of its own, and no reason for review.
    assert (result["notes"], result["review"]) == (["page_corrected"], [])
    assert (result["model_calls"], result["model_retries"]) == (1, 0)
    assert doc(w, doc_id)[0] == "ready"
    assert review_reasons(w, doc_id) == []

    # The fields object keeps the page the model gave, beside the page the field is on.
    stored = {f["name"]: f for f in fields_object(w, b, doc_id)["parts"][0]["fields"]}
    assert (stored["employer_name"]["page"], stored["employer_name"]["page_cited"]) == (2, 1)
    assert (stored["applicant_name"]["page"], stored["applicant_name"]["page_cited"]) == (1, None)


@requires_db
def test_a_quote_on_no_page_of_the_form_is_flagged_through_the_step_as_before(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(three_pages()))

    def answer(call: Call) -> dict[str, Any]:
        fields = loan_application(call)["fields"]
        missing = field("monthly_income", "8000.00", 1, "Monthly income: $8,000.00")
        return {"fields": [*fields, missing]}

    models = reads_the_package(record_loan_application=answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    columns = new_columns(w, doc_id)
    assert columns["monthly_income"] == (1, None, False, False, "quote_not_on_page")
    result = detail(w, doc_id, "extract")
    assert result["fields_page_corrected"] == 0 and result["fields_flagged"] == 1
    assert (result["notes"], result["review"]) == ([], ["ungrounded_value"])
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["ungrounded_value"]


@requires_db
def test_a_document_of_one_page_forms_has_no_page_set_and_records_a_zero(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The package's forms are one page each: every call shows one page, and nothing moves."""
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "extract")
    assert result["fields_page_corrected"] == 0 and "page_corrected" not in result["notes"]
    assert {row[1] for row in new_columns(w, doc_id).values()} == {None}


def test_the_step_writes_both_columns_with_each_field_row() -> None:
    statement = str(extract.FIELD_ROW)
    assert "quote_by_words, page_cited)" in statement
    assert ":by_words, :cited)" in statement
