"""`scripts/check_extraction_tools.py --wording`: the made-up note that is like the owner's
real one in kind (owner, 2026-12-01), the quote shown for a watched name, and the printed
values of the clean pages.

The owner gave kinds, not values: every value on the page is made up, and no value of the
owner's document is, or may be, in it. No test here calls a model.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import FORMS
from assay_workers.worker import grounding
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_check_extraction_tools import PROFILE, SCRIPT, script
from tests.unit.test_check_extraction_wording import LOAN_TOOL, field, spend, texts_of

MM_DD_YYYY = re.compile(r"\b(\d{2})-(\d{2})-(\d{4})\b")


def note() -> Any:
    [page] = [p for p in script().worked_out_pages() if p.label == script().NOTE_LABEL]
    return page


def test_the_note_has_the_kinds_the_owner_named() -> None:
    page = note()
    lines = page.text.splitlines()
    assert page.form_type == "loan_application"
    assert lines[0].startswith("SYNTHETIC TEST DOCUMENT")
    # A header box near the top: one row of labels, and one row of values beneath it.
    labels, values = lines[2], lines[3]
    assert labels.split()[:3] == ["Principal", "Loan", "Date"] and "Maturity" in labels
    assert "Loan No" in labels and not any(ch.isdigit() for ch in labels)
    assert ":" not in labels and ":" not in values
    # The loan date and the maturity, both MM-DD-YYYY, a year apart.
    dates = [dt.date(int(y), int(m), int(d)) for m, d, y in MM_DD_YYYY.findall(values)]
    assert len(dates) == 2 and MM_DD_YYYY.findall(page.text) == MM_DD_YYYY.findall(values)
    loan_date, maturity = dates
    months = (maturity.year - loan_date.year) * 12 + maturity.month - loan_date.month
    assert months == 12 and maturity.day == loan_date.day
    # A separate labelled date of the note, written out in words.
    [dated] = [line for line in lines if line.startswith("Date of Note:")]
    assert re.fullmatch(r"Date of Note: [A-Z][a-z]+ \d{1,2}, \d{4}", dated)
    # A payment paragraph: one payment of all principal on a stated date, and regular
    # monthly payments of interest from a stated date. No term, and no count of payments.
    [payment] = [line for line in lines if line.startswith("PAYMENT.")]
    assert "one payment of all outstanding principal" in payment
    assert "regular monthly payments of all accrued unpaid interest, beginning" in payment
    assert not re.search(r"\b\d+ (monthly )?payments\b", page.text)
    assert "term" not in page.text.lower()
    # A default clause with a number of months, as a word and in digits, that is not the
    # loan's term, and equals the months between the two dates.
    [default] = [line for line in lines if line.startswith("DEFAULT.")]
    assert "within the preceding twelve (12) months" in default
    assert [int(n) for n in re.findall(r"\((\d+)\) months", page.text)] == [months]
    assert page.text.count("months") == 1


def test_the_note_names_what_it_prints_and_no_term_and_shows_the_terms_quote() -> None:
    page = note()
    assert dict(page.on_page) == {
        "applicant_name": "Pia Testperson",
        "loan_number": "TEST-N7",
        "loan_amount": "25000.00",
    }
    assert page.quoted == frozenset({"loan_term_months"})
    # Every other page shows no quote.
    m = script()
    others = [p for build in m.PAGE_SETS.values() for p in build() if p.label != m.NOTE_LABEL]
    assert others and all(p.quoted == frozenset() for p in others)


def test_a_watched_names_quote_is_shown_beside_its_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Whether a term came from the two dates or from the clause can only be told by where
    the model says it read it: both give the same number."""
    m = script()
    page = note()
    texts = texts_of([page], tmp_path)
    answers = [
        lambda call: {
            "fields": [
                field("applicant_name", "Pia Testperson", 1, "Borrower: Pia Testperson"),
                field("loan_term_months", "12", 1, "within the preceding twelve (12) months"),
            ]
        },
        lambda call: {
            "fields": [field("loan_term_months", "12", 1, "03-15-2026 03-15-2027")],
        },
    ]

    def answer(call: Call) -> dict[str, Any]:
        return answers[len(models.calls) % 2](call)

    models = FakeModels(answers={LOAN_TOOL: answer})
    try:
        assert m.compare(models, PROFILE, texts, [(1, page)], (None,), 4, True, spend())
    finally:
        texts.close()
    out = capsys.readouterr().out
    # Each answer's value with where it was read, after any other mark the value carries.
    assert out.count("[quote: within the preceding twelve (12) months]") == 1
    assert out.count("[quote: 03-15-2026 03-15-2027]") == 1
    # The value is not in the dates' quote, so that one is also not found on the page.
    assert "2 x 12 [not found on the page] [quote: 03-15-2026 03-15-2027]" in out
    [given] = [line for line in out.splitlines() if "given: loan_term_months" in line]
    assert given.split()[-1] == "4"
    # A name that is not watched has no quote beside it.
    assert "Pia Testperson [quote" not in out


def test_every_printed_value_of_the_clean_pages_is_named_so_that_leaving_one_out_counts() -> None:
    m = script()
    for page in m.clean_pages():
        assert page.on_page, page.label
        kinds = FORMS[page.form_type].kinds
        words = " ".join(grounding.words(page.text))
        for name, value in page.on_page:
            assert name in kinds
            if kinds[name] in ("text", "code"):
                # As the page writes it: the same words, in order.
                assert " ".join(grounding.words(value)) in words, (page.label, name)
    named = {page.label: [name for name, _ in page.on_page] for page in m.clean_pages()}
    assert "loan_term_months" in named["loan application"]
    assert len(named["paystub"]) == 7 and len(named["identity document"]) == 8


def test_an_answer_that_is_not_usable_says_why_and_shows_no_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seen on 2026-12-01: sent as page 11, the note's answers named page 1 for every field
    in about half the answers, and the step's check refuses such an answer whole."""
    m = script()
    page = note()
    texts = texts_of([page], tmp_path)
    answers = [
        # A page the call was not shown.
        {"fields": [field("applicant_name", "Pia Testperson", 7, "Borrower: Pia Testperson")]},
        # Refused by the tool's own class: a confidence that is no number between 0 and 1.
        {"fields": [field("applicant_name", "Pia Testperson", 1, "Borrower") | {"confidence": 7}]},
        # A name twice.
        {
            "fields": [
                field("loan_number", "TEST-N7", 1, "TEST-N7"),
                field("loan_number", "0007", 1, "0007"),
            ]
        },
    ]

    def answer(call: Call) -> dict[str, Any]:
        return answers[(len(models.calls) - 1) % 3]

    models = FakeModels(answers={LOAN_TOOL: answer})
    try:
        assert m.compare(models, PROFILE, texts, [(1, page)], (None,), 6, True, spend())
    finally:
        texts.close()
    out = capsys.readouterr().out
    assert "      not usable, current: 2 x a page that was not shown" in out
    assert "      not usable, current: 2 x a name appears twice" in out
    [refused] = [line for line in out.splitlines() if "refused by the tool's class" in line]
    assert refused.startswith("      not usable, current: 2 x refused by the tool's class: ")
    assert "fields.confidence (" in refused
    # Places and kinds only: nothing an answer said is in the reason.
    for said in ("Pia Testperson", "Borrower", "TEST-N7"):
        assert said not in "\n".join(x for x in out.splitlines() if "not usable" in x)


def test_chosen_pages_are_numbered_in_the_order_given_and_an_unknown_one_stops_the_script() -> None:
    """The note is sent as page 1 by naming it first: sent as page 11, half its answers
    named page 1 (the page-number finding of 2026-12-01)."""
    m = script()
    every = [page for build in m.PAGE_SETS.values() for page in build()]
    chosen = m.pages_named(every, [m.NOTE_LABEL, "term in months", "loan application"])
    assert [page.label for page in chosen] == [m.NOTE_LABEL, "term in months", "loan application"]
    for wrong in (["no such page"], ["term in months", "term in months"]):
        with pytest.raises(SystemExit, match="--page takes each of these once"):
            m.pages_named(every, wrong)


def test_a_wording_can_be_measured_against_another_file_in_place_of_the_workers(
    tmp_path: Path,
) -> None:
    m = script()
    path = tmp_path / "first.json"
    path.write_text('{"formats": "words"}', encoding="utf-8", newline="\n")
    assert m.wording_from(path).label == "proposed"
    assert m.wording_from(path, m.AGAINST).label == "against"
    source = SCRIPT.read_text(encoding="utf-8")
    assert "first = None if args.against is None else wording_from(args.against, AGAINST)" in source
    assert "(first, proposed), args.repeat" in source
