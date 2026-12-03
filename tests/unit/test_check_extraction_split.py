"""`scripts/check_extraction_tools.py --split` (owner, 2026-12-03): when the model may give a
page a specific form type, measured on made-up pages before anything in the worker changes.

The proposal exists in the script only: a page-assignment tool that also takes evidence (the
page's own title line), other instructions, and a gate in code. The worker's split step is
as it was. No call is made here: a stand-in answers in the model's place.
"""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_schemas.extraction import FORMS, PageAssignments, strict_schema
from assay_workers.worker import ask, extract, split
from tests.unit import stage3
from tests.unit.stage3 import Call, FakeModels, prose

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_extraction_tools.py"
PROFILE = "us.example.small-v1:0"
DEPLOYED, PROPOSED = "assign_pages", "assign_pages_with_evidence"
GENERAL = "general_form"
LOAN = "loan_application"
BANK_TITLE = "Example Bank Loan Application"
LICENSE_TITLE = "State of Example DRIVER LICENSE"


def module() -> ModuleType:
    name = "check_extraction_tools_split_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[name] = loaded
        spec.loader.exec_module(loaded)
    return sys.modules[name]


def spend(limit: str | None = "5") -> Any:
    return module().Spend(Decimal("1"), Decimal("5"), None if limit is None else Decimal(limit))


def page(label: str) -> Any:
    [found] = [p for p in module().split_pages() if p.label == label]
    return found


def number_of(call: Call) -> int:
    [number] = list(call.pages)
    return number


def deployed(form_type: str) -> Any:
    def answer(call: Call) -> Any:
        return {"pages": [{"page": number_of(call), "form_type": form_type, "confidence": 0.9}]}

    return answer


def proposed(form_type: str, evidence: str) -> Any:
    def answer(call: Call) -> Any:
        entry = {"page": number_of(call), "form_type": form_type, "confidence": 0.9}
        return {"pages": [entry | {"evidence": evidence}]}

    return answer


def no_fields(call: Call) -> Any:
    return {"fields": []}


@pytest.fixture(autouse=True)
def _a_default_for_the_proposed_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-in looks every tool's default up by name before it answers: the proposal's
    tool, which exists in the script only, gets one here."""
    monkeypatch.setitem(stage3.DEFAULTS, PROPOSED, proposed(GENERAL, ""))


EXTRACT_NOTHING: dict[str, Any] = {tool.name: no_fields for tool in extract.TOOLS.values()}


# --- The made-up pages ---------------------------------------------------------------------------


def test_the_pages_are_made_up_and_no_split_rule_places_any_of_them() -> None:
    pages = module().split_pages()
    assert len(pages) == 12 and len({p.label for p in pages}) == 12
    for made in pages:
        assert made.lines[0].startswith("SYNTHETIC TEST DOCUMENT")
        # No rule places it, so the worker would ask the model about it.
        assert split.title_of(split.heading_of(made.text)) is None, made.label
        assert split.marker_of(made.text) is None
        assert len(made.text) <= split.MODEL_PAGE_CHARS
        assert made.true_type in FORMS or made.true_type == GENERAL
        assert made.printed and len(set(made.printed)) == len(made.printed)
    # Six true forms under titles the rules do not accept, and six pages that are none.
    assert [p.true_type for p in pages].count(GENERAL) == 6
    assert {p.true_type for p in pages} == {"loan_application", "paystub", "id_document", GENERAL}


def test_every_value_said_to_be_printed_is_on_its_page() -> None:
    for made in module().split_pages():
        for value in made.printed:
            try:
                amount = Decimal(value)
            except ArithmeticError:
                assert value in made.text, (made.label, value)
            else:
                written = (f"{amount:,.2f}", f"{amount:,}", value)
                assert any(form in made.text for form in written), (made.label, value)


# --- The proposal: the tool, the words, the gate -------------------------------------------------


def test_the_proposed_tool_is_a_strict_tool_with_evidence_and_the_workers_is_untouched() -> None:
    cet = module()
    fields = cet.PROPOSED_SPLIT_TOOL.schema["properties"]["pages"]["items"]["properties"]
    assert set(fields) == {"page", "form_type", "confidence", "evidence"}
    assert fields["form_type"]["enum"] == list(
        split.TOOL.schema["properties"]["pages"]["items"]["properties"]["form_type"]["enum"]
    )
    for form_type in ("loan_application", "paystub", "id_document", "audit_trail", GENERAL):
        assert f"- {form_type}:" in cet.PROPOSED_SPLIT_INSTRUCTIONS
    assert "evidence" in cet.PROPOSED_SPLIT_INSTRUCTIONS
    # Nothing of the proposal is in the worker (owner, 2026-12-03: "change nothing in the
    # worker until I have seen the numbers").
    assert split.TOOL.name == DEPLOYED and split.TOOL.schema == strict_schema(PageAssignments)
    assert "evidence" not in split.INSTRUCTIONS
    source = Path(split.__file__).read_text(encoding="utf-8")
    assert "evidence" not in source and PROPOSED not in source


@pytest.mark.parametrize(
    ("shown", "form_type", "evidence", "kept"),
    [
        # A whole line of the page that holds the type's own title words: kept.
        (f"x\n{BANK_TITLE}\ny", LOAN, BANK_TITLE, LOAN),
        ("Employee Pay Stub", "paystub", "employee  pay stub", "paystub"),
        (LICENSE_TITLE, "id_document", LICENSE_TITLE, "id_document"),
        # Not a whole line of the page.
        ("Thank you for your loan application.", "loan_application", "loan application", GENERAL),
        ("Example Bank Loan Application", "loan_application", "Loan Application Form", GENERAL),
        # A line of the page with none of the type's title words.
        ("MORTGAGE APPLICATION", "loan_application", "MORTGAGE APPLICATION", GENERAL),
        ("PROMISSORY NOTE", "loan_application", "PROMISSORY NOTE", GENERAL),
        # Another type's title words.
        ("Employee Pay Stub", "loan_application", "Employee Pay Stub", GENERAL),
        # No evidence at all.
        ("Example Bank Loan Application", "loan_application", "", GENERAL),
        ("Example Bank Loan Application", "loan_application", "   ", GENERAL),
        # A general form stays one, whatever is given as evidence.
        ("Example Bank Loan Application", GENERAL, "Example Bank Loan Application", GENERAL),
    ],
)  # fmt: skip
def test_a_specific_type_is_kept_only_with_a_title_line_of_the_page(
    shown: str, form_type: str, evidence: str, kept: str
) -> None:
    assert module().gated(shown, form_type, evidence) == kept


def test_a_sentence_of_the_page_that_holds_the_words_still_passes_the_gate() -> None:
    """A known limit of the gate, held here so that it is known: a whole line that is a
    sentence about a loan application passes, if the model gives the type and quotes it."""
    line = "Thank you for your loan application."
    assert module().gated(line, "loan_application", line) == "loan_application"


@pytest.mark.parametrize(
    ("printed", "given", "same"),
    [
        ("32000.00", "32000", True),
        ("32000.00", "32000.50", False),
        ("48", "48", True),
        ("Ada Testperson", "ADA  TESTPERSON", True),
        ("Pat Example", "Pat Example, Loan Officer", True),
        ("Example Lending, LLC", "Example Lending", True),
        ("Ada Testperson", "Ada", False),
        ("2026-03-15", "2027-03-15", False),
        ("TEST-S1", "TEST-S11", False),
    ],
)
def test_a_printed_value_is_captured_under_whatever_name(
    printed: str, given: str, same: bool
) -> None:
    assert module().captured(printed, given) is same


def counted(out: str) -> dict[str, list[str]]:
    """The printed rows of counts: what each counts, and its two numbers (deployed, proposed)."""
    rows: dict[str, list[str]] = {}
    for line in out.splitlines():
        parts = line.split()
        if line.startswith("    ") and len(parts) >= 3:
            rows[" ".join(parts[:-2])] = parts[-2:]
    return rows


# --- The measurement -----------------------------------------------------------------------------


def test_each_page_is_sent_alone_as_the_split_step_sends_it_and_then_extracted() -> None:
    made = page("a payment authorization")
    models = FakeModels(
        answers={DEPLOYED: deployed("loan_application"), PROPOSED: proposed(GENERAL, "")}
        | EXTRACT_NOTHING
    )
    assert module().measure_split(models, PROFILE, [made], 2, spend()) is True
    by_tool: dict[str, list[Call]] = {}
    for call in models.calls:
        by_tool.setdefault(call.tool.name, []).append(call)
    # Two answers a wording, then five extractions under each type the page was given.
    assert {name: len(calls) for name, calls in by_tool.items()} == {
        DEPLOYED: 2,
        PROPOSED: 2,
        extract.TOOLS["loan_application"].name: 5,
        extract.TOOLS[GENERAL].name: 5,
    }
    first = by_tool[DEPLOYED][0]
    assert first.tool == split.TOOL and first.max_tokens == split.MAX_OUTPUT_TOKENS
    assert first.system == ask.DATA_RULES + split.INSTRUCTIONS
    assert (
        list(first.pages) == [1] and "AUTHORIZATION FOR AUTOMATIC LOAN PAYMENTS" in first.pages[1]
    )
    other = by_tool[PROPOSED][0]
    assert other.tool == module().PROPOSED_SPLIT_TOOL
    assert other.system == ask.DATA_RULES + module().PROPOSED_SPLIT_INSTRUCTIONS
    # The extraction is the worker's own, as deployed.
    taken = by_tool[extract.TOOLS[GENERAL].name][0]
    assert taken.system == ask.DATA_RULES + extract.instructions(FORMS[GENERAL])


def test_the_three_counts_are_reported_side_by_side_and_no_value_is_printed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    wrongly, lost = (
        page("a payment authorization"),
        page("an application titled Mortgage Application"),
    )
    title = "MORTGAGE APPLICATION"

    def split_deployed(call: Call) -> Any:
        return deployed("loan_application")(call)

    def split_proposed(call: Call) -> Any:
        # The authorization: a general form. The application: its title has none of the
        # rules' words, so the gate makes it a general form.
        if "AUTHORIZATION" in call.pages[number_of(call)]:
            return proposed(GENERAL, "")(call)
        return proposed("loan_application", title)(call)

    def everything(call: Call) -> Any:
        """A general form's answer with every printed value of the page."""
        number = number_of(call)
        made = wrongly if "AUTHORIZATION" in call.pages[number] else lost
        fields = [
            {
                "name": "reference_number",
                "label": "value",
                "value": value,
                "page": number,
                "confidence": 0.9,
                "quote": made.lines[1],
            }
            for value in made.printed
        ]
        return {"fields": fields}

    models = FakeModels(
        answers={DEPLOYED: split_deployed, PROPOSED: split_proposed}
        | EXTRACT_NOTHING
        | {extract.TOOLS[GENERAL].name: everything}
    )
    assert module().measure_split(models, PROFILE, [wrongly, lost], 4, spend()) is True
    out = capsys.readouterr().out
    rows = counted(out)
    assert "Of 8 answers: a wrong specific type" in out
    assert rows["Of 8 answers: a wrong specific type"] == ["4", "0"]
    assert rows["Of 8 answers: a true type lost to the general form"] == ["0", "4"]
    # Deployed: both pages extracted as a loan application, where nothing was returned:
    # every printed value left out (7 and 5). Proposed: as general forms, nothing left out.
    assert rows["Of 12 printed values: left out, a document"] == ["12.0", "0.0"]
    # Counts and labels only: no value of a page.
    for made in (wrongly, lost):
        for value in made.printed:
            assert value not in out


def test_an_answer_that_is_not_usable_counts_as_a_general_form(
    capsys: pytest.CaptureFixture[str],
) -> None:
    made = page("a pay stub, a word before its title")
    models = FakeModels(
        answers={DEPLOYED: lambda call: prose(), PROPOSED: proposed("paystub", "Employee Pay Stub")}
        | EXTRACT_NOTHING
    )
    assert module().measure_split(models, PROFILE, [made], 1, spend()) is True
    out = capsys.readouterr().out
    rows = counted(out)
    assert rows["Answers that were not usable"] == ["1", "0"]
    assert rows["Of 1 answers: a true type lost to the general form"] == ["1", "0"]


def test_the_evidence_is_shown_only_when_asked(capsys: pytest.CaptureFixture[str]) -> None:
    made = page("a pay stub, a word before its title")
    answers: dict[str, Any] = {
        DEPLOYED: deployed("paystub"),
        PROPOSED: proposed("paystub", "Employee Pay Stub"),
    }
    models = FakeModels(answers=answers | EXTRACT_NOTHING)
    assert module().measure_split(models, PROFILE, [made], 1, spend()) is True
    assert "evidence given" not in capsys.readouterr().out
    models = FakeModels(answers=answers | EXTRACT_NOTHING)
    assert module().measure_split(models, PROFILE, [made], 1, spend(), show=True) is True
    assert "evidence given: 1 x Employee Pay Stub" in capsys.readouterr().out


def test_it_stops_before_a_call_that_could_pass_the_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    made = page("a promissory note")
    models = FakeModels(
        answers={DEPLOYED: deployed(GENERAL), PROPOSED: proposed(GENERAL, "")} | EXTRACT_NOTHING
    )
    assert module().measure_split(models, PROFILE, [made], 3, spend("0.000001")) is False
    assert models.calls == []
    assert "STOPPED" in capsys.readouterr().out
