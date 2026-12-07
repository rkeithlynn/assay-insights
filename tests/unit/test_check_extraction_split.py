"""`scripts/check_extraction_tools.py --split` (owner, 2026-12-03): when the model may give a
page a specific form type, measured on made-up pages before anything in the worker changed.

The proposal: a page-assignment tool that also takes evidence (the page's own title line),
other instructions, and a gate in code. **It is the worker's own since the owner approved
it (2026-12-03)**; the tool and the words as they were are kept in the script, as what the
worker's are measured against. No call is made here: a stand-in answers in the model's
place.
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
        # `main` reads the model's `strictTools` from stack config; these tests call the
        # script's functions without it, as a model whose tool is marked strict.
        loaded.__dict__["STRICT_TOOLS"] = True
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
    """The stand-in looks every tool's default up by name before it answers: the tool as
    it was, which exists in the script only, gets one here."""
    monkeypatch.setitem(stage3.DEFAULTS, DEPLOYED, deployed(GENERAL))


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


def test_the_proposed_tool_is_the_workers_own_and_the_former_one_is_kept_to_measure_against() -> (
    None
):
    cet = module()
    fields = cet.PROPOSED_SPLIT_TOOL.schema["properties"]["pages"]["items"]["properties"]
    assert set(fields) == {"page", "form_type", "confidence", "evidence"}
    was = cet.FORMER_SPLIT_TOOL.schema["properties"]["pages"]["items"]["properties"]
    assert fields["form_type"]["enum"] == list(was["form_type"]["enum"])
    for form_type in ("loan_application", "paystub", "id_document", "audit_trail", GENERAL):
        assert f"- {form_type}:" in cet.PROPOSED_SPLIT_INSTRUCTIONS
    assert "evidence" in cet.PROPOSED_SPLIT_INSTRUCTIONS
    # The proposal is the worker's own now (owner, 2026-12-03), as it was measured.
    assert cet.PROPOSED_SPLIT_TOOL is split.TOOL and split.TOOL.name == PROPOSED
    assert split.TOOL.schema == strict_schema(PageAssignments)
    assert cet.PROPOSED_SPLIT_INSTRUCTIONS is split.INSTRUCTIONS
    # What it is measured against: the tool and the words as they were, in the script only.
    assert cet.FORMER_SPLIT_TOOL.name == DEPLOYED
    assert set(was) == {"page", "form_type", "confidence"}
    assert "evidence" not in cet.FORMER_SPLIT_INSTRUCTIONS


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
    assert first.tool == module().FORMER_SPLIT_TOOL
    assert first.max_tokens == split.MAX_OUTPUT_TOKENS
    assert first.system == ask.DATA_RULES + module().FORMER_SPLIT_INSTRUCTIONS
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


# --- The second run: a wider word list, and one relaxation (owner, 2026-12-03) -------------------

SENTENCE = "Thank you for your loan application."
NO_STOP = "We received your loan application"


@pytest.mark.parametrize(
    ("form_type", "title"),
    [
        (LOAN, "MORTGAGE APPLICATION"),
        (LOAN, "REQUEST FOR A PERSONAL LOAN"),
        (LOAN, "Request for a Small Business Loan"),
        (LOAN, "Request for Loan"),
        ("paystub", "STATEMENT OF EARNINGS AND DEDUCTIONS"),
    ],
)
def test_the_wider_list_holds_the_three_title_forms_the_first_run_lost(
    form_type: str, title: str
) -> None:
    cet = module()
    assert cet.gated(title, form_type, title) == GENERAL  # as first measured
    assert cet.gated(title, form_type, title, wider=True) == form_type
    # The gate's words only: the split rules still place no such page.
    assert split.title_of(split.heading_of(title)) is None
    # "Mortgage Loan Application" holds the rules' own words, and passed already.
    assert cet.gated("Mortgage Loan Application", LOAN, "Mortgage Loan Application") == LOAN


@pytest.mark.parametrize(
    ("form_type", "line"),
    [
        # A request for a loan must end its line.
        (LOAN, "Request for Loan Payoff Statement"),
        (LOAN, "Request for a Loan Modification"),
        (LOAN, "Request for a very small personal loan"),  # three words between: too many
        (LOAN, "PROMISSORY NOTE"),
        (LOAN, "STATEMENT OF EARNINGS"),  # another type's words
        ("paystub", "MORTGAGE APPLICATION"),
        ("id_document", "MORTGAGE APPLICATION"),
    ],
)
def test_the_wider_list_admits_nothing_else(form_type: str, line: str) -> None:
    assert module().gated(line, form_type, line, wider=True) == GENERAL


def test_the_wider_words_have_bounded_repeats_only() -> None:
    """They run over document text: no star, no plus, no open-ended count."""
    for pattern in module().WIDER_TITLES.values():
        assert "*" not in pattern.pattern and "+" not in pattern.pattern
        assert ",}" not in pattern.pattern


def test_a_quote_may_be_part_of_a_short_line_written_as_a_title() -> None:
    cet = module()
    # The identity document's case: the model quoted part of its title line.
    assert cet.gated(LICENSE_TITLE, "id_document", "DRIVER LICENSE") == GENERAL
    relaxed = {"wider": True, "part_of_line": True}
    assert cet.gated(LICENSE_TITLE, "id_document", "DRIVER LICENSE", **relaxed) == "id_document"
    assert cet.gated(LICENSE_TITLE, "id_document", "driver  license", **relaxed) == "id_document"
    # Whole words of the line, in a row: not a piece of a word, not words apart.
    assert cet.gated(LICENSE_TITLE, "id_document", "RIVER LICENSE", **relaxed) == GENERAL
    assert cet.gated(LICENSE_TITLE, "id_document", "State LICENSE", **relaxed) == GENERAL
    # The line must hold the type's own title words, whatever the quote.
    assert cet.gated("State of Example", "id_document", "Example", **relaxed) == GENERAL
    assert cet.gated(LICENSE_TITLE, LOAN, "DRIVER LICENSE", **relaxed) == GENERAL


def test_the_bound_on_a_short_line_is_sixty_characters() -> None:
    cet = module()
    assert cet.SHORT_TITLE_CHARS == 60
    relaxed = {"wider": True, "part_of_line": True}
    sixty = "Department of Example Motor Vehicles Official Driver License"
    assert len(sixty) == 60 and cet.written_as_a_title(sixty)
    assert cet.gated(sixty, "id_document", "Driver License", **relaxed) == "id_document"
    longer = "Department of Example Motor Vehicles Official Drivers License"
    assert len(longer) == 61 and not cet.written_as_a_title(longer)
    assert cet.gated(longer, "id_document", "Drivers License", **relaxed) == GENERAL
    # Quoted whole, a long title line still counts: the bound is the relaxation's.
    assert cet.gated(longer, "id_document", longer, **relaxed) == "id_document"
    # Spacing does not count towards the length.
    assert cet.written_as_a_title("State   of   Example    DRIVER   LICENSE")


@pytest.mark.parametrize(
    "line",
    [
        SENTENCE,
        NO_STOP,  # no full stop: its lower-case words say it is a sentence
        "Thank you for your Loan Application.",
        "Is this a Loan Application?",
        "your loan application",
        "Please complete the loan application",
    ],
)
def test_part_of_a_sentence_about_a_loan_application_does_not_pass(line: str) -> None:
    cet = module()
    assert not cet.written_as_a_title(line)
    for quote in ("loan application", "Loan Application", "your loan application"):
        if split._folded(quote) != split._folded(line):  # quoted whole: the known limit
            assert cet.gated(line, LOAN, quote, wider=True, part_of_line=True) == GENERAL


def test_the_known_limit_stays_with_the_relaxation_and_goes_when_every_line_must_be_a_title() -> (
    None
):
    """A sentence quoted whole still passes with the relaxation (it changes nothing for a
    whole line). Held to a title's shape, it does not."""
    cet = module()
    for line in (SENTENCE, NO_STOP):
        assert cet.gated(line, LOAN, line, wider=True, part_of_line=True) == LOAN
        shaped = cet.gated(line, LOAN, line, wider=True, part_of_line=True, titled_only=True)
        assert shaped == GENERAL
    # What still passes then, and is known: a short line in a title's shape that holds the
    # words and names something else.
    for line in ("Re: Loan Application TEST-9", "Loan Application Status Notice"):
        assert cet.gated(line, LOAN, line, wider=True, titled_only=True) == LOAN
    # A true title passes every gate.
    for options in (
        {},
        {"wider": True},
        {"wider": True, "part_of_line": True, "titled_only": True},
    ):
        assert cet.gated(BANK_TITLE, LOAN, BANK_TITLE, **options) == LOAN


def test_the_probe_page_is_made_up_is_no_form_and_no_rule_places_it() -> None:
    [made] = module().split_probe_pages()
    assert made.lines[0].startswith("SYNTHETIC TEST DOCUMENT") and made.true_type == GENERAL
    assert split.title_of(split.heading_of(made.text)) is None
    assert split.marker_of(made.text) is None
    assert NO_STOP in made.lines and not any(line == SENTENCE for line in made.lines)
    for value in made.printed:
        assert value in made.text
    assert made.label not in {p.label for p in module().split_pages()}


def test_one_set_of_answers_is_judged_by_every_gate_at_no_further_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cet = module()
    license_page = page("a driver license, words before its title")
    [notice] = cet.split_probe_pages()

    def split_proposed(call: Call) -> Any:
        if "DRIVER LICENSE" in call.pages[number_of(call)]:
            return proposed("id_document", "DRIVER LICENSE")(call)  # part of its title line
        return proposed("loan_application", NO_STOP)(call)  # the sentence, quoted whole

    models = FakeModels(
        answers={DEPLOYED: deployed(GENERAL), PROPOSED: split_proposed} | EXTRACT_NOTHING
    )
    good = cet.measure_split(
        models, PROFILE, [license_page, notice], 2, spend(), gates=cet.SPLIT_GATES
    )
    assert good is True
    out = capsys.readouterr().out
    assert [gate.label for gate in cet.SPLIT_GATES] == [
        "no gate",
        "first",
        "wider",
        "w+part",
        "titled",
    ]
    for gate in cet.SPLIT_GATES:
        assert f"  {gate.label}: {gate.what}" in out

    def row(name: str) -> list[str]:
        [line] = [line for line in out.splitlines() if line.strip().startswith(name)]
        return line.split()[-6:]

    # Deployed, then: no gate, first, wider, w+part, titled.
    # The notice is called a loan application under every gate that lets a whole sentence
    # pass; the license is lost wherever a part of its line does not count.
    assert row("Of 4 answers: a wrong specific type") == ["0", "2", "2", "2", "2", "0"]
    assert row("Of 4 answers: a true type lost") == ["2", "0", "2", "2", "0", "0"]
    # The same split calls as with one gate: two a wording a page.
    names = [call.tool.name for call in models.calls]
    assert names.count(DEPLOYED) == 4 and names.count(PROPOSED) == 4


def test_the_command_measures_the_twelve_pages_and_the_probe_under_every_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cet = module()
    source = SCRIPT.read_text(encoding="utf-8")
    assert "split_pages() + split_probe_pages()," in source
    assert "gates=SPLIT_GATES," in source
    # The worker's gate is the measured one: the wider words, and part of a short line.
    assert {k: p.pattern for k, p in split.EVIDENCE_TITLES.items()} == {
        k: p.pattern for k, p in cet.WIDER_TITLES.items()
    }
    assert split.SHORT_TITLE_CHARS == cet.SHORT_TITLE_CHARS
    for shown, form_type, said in (
        (BANK_TITLE, LOAN, BANK_TITLE),
        ("MORTGAGE APPLICATION", LOAN, "MORTGAGE APPLICATION"),
        (LICENSE_TITLE, "id_document", "DRIVER LICENSE"),
        (NO_STOP, LOAN, "loan application"),
        (NO_STOP, LOAN, NO_STOP),
        ("PROMISSORY NOTE", LOAN, "PROMISSORY NOTE"),
        (BANK_TITLE, LOAN, ""),
    ):
        measured = cet.gated(shown, form_type, said, wider=True, part_of_line=True)
        assert split.kept_type(shown, form_type, said) == measured
    assert set(cet.WIDER_TITLES) == {LOAN, "paystub"}
