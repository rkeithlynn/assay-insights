"""`scripts/check_extraction_tools.py --wording`: two wordings of the forms' instructions on
the same made-up pages, counted side by side (owner, 2026-12-01).

A wording is measured before it is changed. The second wording lives in the script's own
process: the worker's instructions are what its source says before, during and after.

No test here calls a model: `tests/unit/stage3.py` answers in its place.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_schemas.extraction import FORMS
from assay_workers.worker import ask, extract
from assay_workers.worker.model import ModelFailed
from assay_workers.worker.pagetext import PageTexts
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_check_extraction_tools import PROFILE, SCRIPT, script

LOAN_TOOL = "record_loan_application"
ADDED = "Never work a value out."
TERM_NOTE = "the term in months, only where a page states it"


def module() -> ModuleType:
    return script()


def wording_file(tmp_path: Path, **content: Any) -> Path:
    path = tmp_path / "wording.json"
    path.write_text(json.dumps(content), encoding="utf-8", newline="\n")
    return path


def proposed(tmp_path: Path) -> Any:
    return module().wording_from(
        wording_file(
            tmp_path,
            formats=f"{extract.FORMATS} {ADDED}",
            notes={"loan_application": {"loan_term_months": TERM_NOTE}},
        )
    )


def texts_of(pages: list[Any], tmp_path: Path) -> PageTexts:
    return PageTexts.from_pages(
        [{"page": n, "source": "native", "text": page.text} for n, page in enumerate(pages, 1)],
        tmp_path / "pages.jsonl",
    )


def field(name: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.9, "quote": quote}


def spend(limit: str | None = None) -> Any:
    return module().Spend(Decimal("1"), Decimal("5"), None if limit is None else Decimal(limit))


# --- The second wording ------------------------------------------------------------------------


def test_a_wording_file_replaces_the_common_part_and_lays_its_notes_over_the_workers(
    tmp_path: Path,
) -> None:
    wording = proposed(tmp_path)
    assert wording.label == "proposed"
    assert wording.formats == f"{extract.FORMATS} {ADDED}"
    loan = wording.notes["loan_application"]
    assert loan["loan_term_months"] == TERM_NOTE
    # Every other note is the worker's own, for this form and for every other.
    ours = extract.FIELD_NOTES
    assert {k: v for k, v in loan.items() if k != "loan_term_months"} == {
        k: v for k, v in ours["loan_application"].items() if k != "loan_term_months"
    }
    others = {form: dict(notes) for form, notes in ours.items() if form != "loan_application"}
    assert {
        form: dict(notes) for form, notes in wording.notes.items() if form != "loan_application"
    } == others


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"formats": ""},
        {"formats": "   "},
        {"formats": 3},
        {"formats": "words", "notes": []},
        {"formats": "words", "notes": {"no_such_form": {"a": "b"}}},
        {"formats": "words", "notes": {"loan_application": {"no_such_field": "b"}}},
        {"formats": "words", "notes": {"loan_application": {"loan_term_months": 3}}},
        {"formats": "words", "notes": {"loan_application": "a note"}},
        {"formats": "words", "instructions": "anything else"},
    ],
)
def test_a_wording_file_that_is_anything_else_is_refused(
    tmp_path: Path, content: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):
        module().wording_from(wording_file(tmp_path, **content))


def test_the_second_wording_is_in_force_only_inside_the_block_and_the_workers_is_untouched(
    tmp_path: Path,
) -> None:
    """The measurement changes nothing the worker sends: its wording is the same object
    before and after, also when the block ends in an error."""
    wording = proposed(tmp_path)
    spec = FORMS["loan_application"]
    formats, notes, before = extract.FORMATS, extract.FIELD_NOTES, extract.instructions(spec)
    with module().worded(wording):
        inside = extract.instructions(spec)
    assert ADDED in inside and TERM_NOTE in inside and ADDED not in before
    assert extract.FORMATS is formats and extract.FIELD_NOTES is notes
    assert extract.instructions(spec) == before
    with pytest.raises(RuntimeError), module().worded(wording):
        raise RuntimeError
    assert extract.FORMATS is formats and extract.FIELD_NOTES is notes
    # No wording: the worker's own, and nothing is swapped.
    with module().worded(None):
        assert extract.instructions(spec) == before


def test_the_script_writes_no_file_and_does_not_change_the_workers_source() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "write_text" not in source and "open(" not in source
    # The one place the worker's wording is swapped, and it is put back in a `finally`.
    assert source.count("extract.FORMATS, extract.FIELD_NOTES = ") == 2
    assert "finally:\n        extract.FORMATS, extract.FIELD_NOTES = kept" in source
    # Every call is billed: the comparison does not run without a limit.
    assert 'parser.error("--wording needs --max-cost: every call is billed")' in source


# --- The made-up pages -------------------------------------------------------------------------


def test_every_value_said_to_be_printed_is_on_its_page_and_the_term_is_where_it_should_be() -> None:
    m = module()
    pages = {page.label: page for page in m.worked_out_pages()}
    assert list(pages) == [
        "two dates, no term",
        "term in years",
        "term in months",
        "address in two lines",
        "a note with two dates and a clause",
    ]
    for page in pages.values():
        assert page.form_type == "loan_application"
        assert page.text.startswith("SYNTHETIC TEST DOCUMENT")
    # The three ways a term is given.
    assert "term" not in pages["two dates, no term"].text.lower()
    assert "month" not in pages["two dates, no term"].text.lower().replace("monthly payment", "")
    assert "Loan term: 30 years" in pages["term in years"].text
    assert "months" not in pages["term in years"].text
    assert "Loan term: 360 months" in pages["term in months"].text
    named = {label: dict(page.on_page) for label, page in pages.items()}
    assert "loan_term_months" not in named["two dates, no term"]
    assert "loan_term_months" not in named["term in years"]
    assert named["term in months"]["loan_term_months"] == "360"
    # The address: two lines, each followed by another column's text on the same line.
    lines = pages["address in two lines"].text.splitlines()
    assert "Mailing address: 400 Example Road Lender: Example Lending, LLC" in lines
    assert "Suite 12, Atlanta, GA 30301 Loan officer: Pat Example" in lines
    assert named["address in two lines"]["applicant_address"] == m.TWO_LINE_ADDRESS
    assert m.TWO_LINE_ADDRESS not in pages["address in two lines"].text


def test_the_three_sets_are_made_up_pages_for_the_forms_tools_only() -> None:
    m = module()
    assert sorted(m.PAGE_SETS) == ["clean", "general", "worked-out"]
    assert [(p.label, p.form_type) for p in m.clean_pages()] == [
        ("loan application", "loan_application"),
        ("paystub", "paystub"),
        ("identity document", "id_document"),
    ]
    assert [p.label for p in m.general_form_pages()] == ["storage agreement", "letter", "invoice"]
    for build in m.PAGE_SETS.values():
        for page in build():
            assert "SYNTHETIC TEST DOCUMENT" in page.text or "Example" in page.text
            assert page.form_type in extract.TOOLS


def test_half_an_address_is_not_the_address(tmp_path: Path) -> None:
    m = module()
    whole = m.TWO_LINE_ADDRESS
    loan = "loan_application"
    assert m._present(
        loan, "applicant_address", "400 Example Road\nSuite 12, Atlanta, GA 30301", whole
    )
    assert m._present(
        loan, "applicant_address", "400 example road suite 12 atlanta ga 30301", whole
    )
    assert not m._present(loan, "applicant_address", "400 Example Road", whole)
    assert not m._present(loan, "applicant_address", "Suite 12, Atlanta, GA 30301", whole)
    assert not m._present(
        loan, "applicant_address", "400 Example Road Lender: Example Lending, LLC Suite 12", whole
    )
    # The other kinds, in their stored form.
    assert m._present(loan, "loan_number", "test-a2", "TEST-A2")
    assert m._present(loan, "loan_term_months", "120", "120")
    assert not m._present(loan, "loan_term_months", "120 months", "120")
    assert m._present(loan, "loan_amount", "75000.00", "75000.00")


# --- The counts, side by side ------------------------------------------------------------------


def test_each_page_is_sent_under_each_wording_and_the_counts_stand_beside_each_other(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = module()
    pages = [m.worked_out_pages()[0], m.worked_out_pages()[3]]  # two dates; the address
    texts = texts_of(pages, tmp_path)

    def answer(call: Call) -> dict[str, Any]:
        page = next(iter(call.pages))
        careful = ADDED in call.system
        if page == 1:
            fields = [
                field("applicant_name", "Mia Testperson", 1, "Borrower: Mia Testperson"),
                field("loan_number", "TEST-M1", 1, "Loan TEST-M1"),
                field("loan_amount", "18000.00", 1, "Principal amount: $18,000.00"),
            ]
            if not careful:  # the worker's wording: the term is worked out from the dates
                fields.append(field("loan_term_months", "60", 1, "maturity date): 2030-12-15"))
            return {"fields": fields}
        fields = [field("applicant_name", "Ora Testperson", 2, "Applicant: Ora Testperson")]
        if not careful:  # the second wording: the address is left out
            fields.append(
                field(
                    "applicant_address",
                    "400 Example Road Suite 12, Atlanta, GA 30301",
                    2,
                    "400 Example Road",
                )
            )
        return {"fields": fields}

    models = FakeModels(answers={LOAN_TOOL: answer})
    spent = spend()
    try:
        good = m.compare(
            models, PROFILE, texts, list(enumerate(pages, 1)), (None, proposed(tmp_path)), 3,
            True, spent,
        )  # fmt: skip
    finally:
        texts.close()
    assert good is True
    # Three answers a page a wording, a page at a time, the worker's wording first.
    assert len(models.calls) == 12
    assert [ADDED in call.system for call in models.calls] == ([False] * 3 + [True] * 3) * 2
    assert [next(iter(call.pages)) for call in models.calls] == [1] * 6 + [2] * 6
    # As the extract step sends it: the fixed rules, then the form's instructions.
    first, second = models.calls[0], models.calls[3]
    assert first.system == ask.DATA_RULES + extract.instructions(FORMS["loan_application"])
    assert second.system.startswith(ask.DATA_RULES) and TERM_NOTE in second.system
    # The same page and the same tool under both; only the frame's random marker differs.
    assert first.text.splitlines()[2:-1] == second.text.splitlines()[2:-1]
    assert first.text.splitlines()[2].startswith("SYNTHETIC TEST DOCUMENT")
    assert first.tool == second.tool == extract.TOOLS["loan_application"]

    out = capsys.readouterr().out.splitlines()

    def row(start: str) -> list[str]:
        [line] = [line for line in out if line.strip().startswith(start)]
        return line.split()[-2:]

    assert out[1].split() == ["current", "proposed"]
    assert f"  {LOAN_TOOL} (two dates, no term), 3 answers a wording" in out
    assert f"  {LOAN_TOOL} (address in two lines), 3 answers a wording" in out
    # A term nobody printed: given in all three under the worker's wording, never under the
    # other, and never found on the page.
    assert row("given: loan_term_months") == ["3", "0"]
    assert row("of those, not found on the page: loan_term_months") == ["3", "0"]
    assert "      current: 3 x 60 [not found on the page]" in out
    assert "      proposed: 3 x (not given)" in out
    # The address: left out in none, and in all three.
    assert row("left out: applicant_address 400 Example Road Suite 12") == ["0", "3"]
    assert row("left out: applicant_name Mia Testperson") == ["0", "0"]
    # Values the answers never gave are left out under both.
    assert row("left out: interest_rate 7.25") == ["3", "3"]
    assert row("left out: loan_term_months 120") == ["3", "3"]
    assert row("Of 9 values printed on the pages, times left out") == ["12", "15"]
    assert out[-1].endswith("at the catalog's prices.")
    assert spent.tokens_in > 0 and spent.tokens_out == 12 * 60


def test_without_show_no_value_of_a_page_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = module()
    pages = [m.worked_out_pages()[2]]
    texts = texts_of(pages, tmp_path)
    models = FakeModels(
        answers={
            LOAN_TOOL: lambda call: {
                "fields": [
                    field("applicant_name", "Liv Testperson", 1, "Applicant: Liv Testperson")
                ]
            }
        }
    )
    try:
        assert m.compare(
            models, PROFILE, texts, [(1, pages[0])], (None, proposed(tmp_path)), 2, False, spend()
        )
    finally:
        texts.close()
    out = capsys.readouterr().out
    assert "left out: value 1 (applicant_name)" in out and "given: applicant_name" in out
    for value in ("Liv Testperson", "TEST-Z1", "250000.00", "300 Example Avenue"):
        assert value not in out


def test_an_answer_that_is_not_usable_left_everything_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = module()
    pages = [m.worked_out_pages()[2]]
    texts = texts_of(pages, tmp_path)
    # T2 (owner, 2026-12-01): an answer the tool's own class refuses. Neither a page that
    # was not shown (P4) nor a name given twice makes an answer unusable any more.
    given = field("applicant_name", "Liv Testperson", 1, "Applicant: Liv Testperson")
    bad = {"fields": [given | {"confidence": 7}]}
    models = FakeModels(answers={LOAN_TOOL: lambda call: bad})
    try:
        assert m.compare(models, PROFILE, texts, [(1, pages[0])], (None,), 2, True, spend())
    finally:
        texts.close()
    out = capsys.readouterr().out
    assert "usable answers" in out and out.count("         0") >= 1
    assert "left out: applicant_name Liv Testperson" in out
    [line] = [x for x in out.splitlines() if "left out: applicant_name" in x]
    assert line.split()[-1] == "2"


# --- The cost ----------------------------------------------------------------------------------


def test_the_cost_is_the_tokens_at_the_catalogs_prices() -> None:
    spent = spend()
    spent.add(1_000_000, 0)
    spent.add(0, 200_000)
    assert spent.cost == Decimal("2")  # 1 a million in, 5 a million out
    assert spent.dearest == Decimal("1")


def test_the_measurement_stops_before_a_call_that_could_pass_the_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = module()
    pages = [m.worked_out_pages()[2]]
    texts = texts_of(pages, tmp_path)
    models = FakeModels(answers={LOAN_TOOL: lambda call: {"fields": []}})
    try:
        case = m.form_case(texts, 1, pages[0])
        # One call costs its tokens in at 1 and 60 out at 5, a million.
        one = spend().of(len(case.block.encode()) // 4 + 50, 60)
        # Room for the first call's worst case and for three calls, not for a fifth.
        limit = one * 5 - Decimal("0.0000001")
        tight = m.Spend(Decimal("1"), Decimal("5"), limit)
        # The first call is judged by its worst case: its whole text a token a byte and its
        # whole output cap. That is far more than five real calls, so it does not fit.
        size = len((ask.DATA_RULES + case.instructions + case.block).encode())
        assert tight.of(size, case.max_tokens) > limit
        assert tight.room_for(case) is False
        generous = m.Spend(Decimal("1"), Decimal("5"), Decimal("1"))
        assert m.compare(models, PROFILE, texts, [(1, pages[0])], (None,), 2, False, generous)
        sent = len(models.calls)
        # Now a limit that the calls so far have all but used up.
        used = m.Spend(Decimal("1"), Decimal("5"), generous.cost + one)
        used.add(generous.tokens_in, generous.tokens_out)
        used.dearest = one
        assert m.compare(models, PROFILE, texts, [(1, pages[0])], (None,), 5, False, used) is False
    finally:
        texts.close()
    # Twice the dearest call must fit: with room for one, nothing more was sent.
    assert len(models.calls) == sent
    assert "STOPPED: the next call could take the cost over $" in capsys.readouterr().out


def test_a_call_bedrock_refuses_stops_the_measurement(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = module()
    pages = [m.worked_out_pages()[2]]
    texts = texts_of(pages, tmp_path)

    def refused(call: Call) -> dict[str, Any]:
        raise ModelFailed("ValidationException")

    models = FakeModels(answers={LOAN_TOOL: refused})
    try:
        assert (
            m.compare(models, PROFILE, texts, [(1, pages[0])], (None,), 3, False, spend()) is False
        )
    finally:
        texts.close()
    assert len(models.calls) == 1
    assert f"{LOAN_TOOL}: REFUSED (ValidationException)" in capsys.readouterr().out
