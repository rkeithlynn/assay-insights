"""`scripts/check_extraction_tools.py`: each of the six tools sent once, in the worker's own
request shape, on synthetic text, to the stack's default ingest model (stage 3b)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import ask
from assay_workers.worker.model import ModelFailed
from assay_workers.worker.pagetext import PageTexts
from tests.unit.stage3 import Call, FakeModels, prose, reads_the_package

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_extraction_tools.py"
PROFILE = "us.example.small-v1:0"


def script() -> ModuleType:
    name = "check_extraction_tools_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        # `main` reads the model's `strictTools` from stack config; these tests call the
        # script's functions without it, as a model whose tool is marked strict.
        module.__dict__["STRICT_TOOLS"] = True
    return sys.modules[name]


def assign(call: Call) -> dict[str, Any]:
    kinds = ["loan_application", "paystub", "audit_trail", "id_document", "general_form"]

    def title_line(page: int) -> str:
        """The page's own title line: its first line after the synthetic-document note."""
        lines = [line for line in call.pages[page].splitlines() if line.strip()]
        return "" if kinds[page - 1] == "general_form" else lines[1]

    return {
        "pages": [
            {
                "page": page,
                "form_type": kinds[page - 1],
                "confidence": 0.9,
                "evidence": title_line(page),
            }
            for page in call.pages
        ]
    }


@pytest.fixture
def texts(tmp_path: Path) -> PageTexts:
    pages = script().synthetic_pages()
    return PageTexts.from_pages(
        [{"page": n, "source": "native", "text": text} for n, text in enumerate(pages, 1)],
        tmp_path / "pages.jsonl",
    )


def test_every_tool_is_sent_once_as_a_step_would_send_it(
    texts: PageTexts, capsys: pytest.CaptureFixture[str]
) -> None:
    models = reads_the_package(assign_pages_with_evidence=assign)
    try:
        assert script().run(models, PROFILE, texts) is True
    finally:
        texts.close()
    assert [call.tool.name for call in models.calls] == [
        "assign_pages_with_evidence",
        "record_signing",
        "record_loan_application",
        "record_paystub",
        "record_id_document",
        "record_general_form",
    ]
    for call in models.calls:
        assert call.profile_id == PROFILE
        # The step's own instructions and the step's own framing of the text as data.
        assert call.system.startswith(ask.DATA_RULES)
        assert (
            call.text.startswith("BEGIN DOCUMENT TEXT ") and "SYNTHETIC TEST DOCUMENT" in call.text
        )
    out = capsys.readouterr().out
    assert out.count("ok: ") == 6
    assert "record_loan_application: ok: 7 fields, 7 grounded" in out
    # Counts only: nothing a model returned is printed.
    assert "Jane Testperson" not in out and "250000" not in out


def test_a_refused_schema_a_prose_answer_and_a_bad_answer_each_fail_the_check(
    texts: PageTexts, capsys: pytest.CaptureFixture[str]
) -> None:
    def refused(call: Call) -> Any:
        raise ModelFailed("ValidationException")

    def bad(call: Call) -> dict[str, Any]:
        return {"fields": [{"name": "employee_name", "value": "SECRET-VALUE", "page": 99}]}

    models = FakeModels(
        answers={
            "assign_pages_with_evidence": assign,
            "record_signing": refused,
            "record_loan_application": lambda call: prose(),
            "record_paystub": bad,
        }
    )
    try:
        assert script().run(models, PROFILE, texts) is False
    finally:
        texts.close()
    out = capsys.readouterr().out
    assert "record_signing: REFUSED (ValidationException)" in out
    assert "record_loan_application: NOT ONE TOOL CALL" in out
    assert "record_paystub: ANSWER REFUSED BY THE STEP'S CHECK" in out
    assert "SECRET-VALUE" not in out
    # The tools after a failure are still tried: one run shows every problem.
    assert "record_general_form: ok" in out


def test_the_script_names_no_model_and_reads_the_stacks_default_ingest_model() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'stack_config("defaultIngestModel"' in source
    assert not re.search(r"anthropic|claude|haiku|sonnet|opus|us\.[a-z]+\.", source.lower())
    # Synthetic text only: the package of the test-file script and two made-up pages.
    for page in script().synthetic_pages():
        assert page.startswith("SYNTHETIC TEST DOCUMENT")


# --- `--repeat`: how much the answers differ from call to call (owner, 2026-11-29) ----------------


def test_repeat_says_which_values_differed_and_prints_no_value_unless_asked(
    texts: PageTexts, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.unit.stage3 import audit_trail, paystub

    def no_events(call: Call) -> dict[str, Any]:
        return audit_trail(call) | {"events": []}

    def models() -> FakeModels:
        # Of three answers about the audit trail, the second has no event; of three about
        # the paystub, the last is prose.
        return reads_the_package(
            assign_pages_with_evidence=assign,
            record_signing=[audit_trail, no_events, audit_trail],
            record_paystub=[paystub, paystub, lambda call: prose()],
        )

    try:
        sent = models()
        assert script().measure(sent, PROFILE, texts, 3, False) is True
        assert len(sent.calls) == 18  # six tools, three times each
        out = capsys.readouterr().out
        assert "record_signing: 3 of 3 answers usable" in out
        assert "    events: differs in 1 of 3 (2 answers)" in out
        assert "    signer 1 name: the same in all 3" in out
        assert "record_paystub: 2 of 3 answers usable" in out
        assert "    net_pay: differs in 1 of 3 (2 answers)" in out
        assert "    applicant_name: the same in all 3" in out
        # Names and numbers only.
        assert "Jane Testperson" not in out and "250000" not in out and "198.51" not in out

        assert script().measure(models(), PROFILE, texts, 3, True) is True
        shown = capsys.readouterr().out
        assert "      2 x 198.51.100.7" in shown and "      1 x (not given)" in shown
        assert "      1 x (no usable answer)" in shown
    finally:
        texts.close()


def test_repeat_stops_at_a_tool_bedrock_refuses(
    texts: PageTexts, capsys: pytest.CaptureFixture[str]
) -> None:
    def refused(call: Call) -> dict[str, Any]:
        raise ModelFailed("ValidationException")

    try:
        models = reads_the_package(assign_pages_with_evidence=assign, record_signing=refused)
        assert script().measure(models, PROFILE, texts, 2, False) is False
    finally:
        texts.close()
    assert "record_signing: REFUSED (ValidationException)" in capsys.readouterr().out


# --- `--general-forms`: what is left out (owner, 2026-11-30) --------------------------------------


def general_texts(tmp_path: Path) -> PageTexts:
    pages = [text for _label, text, _on_page in script().general_pages()]
    return PageTexts.from_pages(
        [{"page": n, "source": "native", "text": text} for n, text in enumerate(pages, 1)],
        tmp_path / "general.jsonl",
    )


def entry(name: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {
        "name": name,
        "label": name,
        "value": value,
        "page": page,
        "confidence": 0.9,
        "quote": quote,
    }


def test_the_general_forms_report_says_how_often_each_value_on_the_page_is_left_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    texts = general_texts(tmp_path)

    def careful(call: Call) -> dict[str, Any]:
        page = next(iter(call.pages))
        if page == 2:  # the letter: everything on it
            return {
                "fields": [
                    entry("party", "Example Employer, Inc.", 2, "Example Employer, Inc."),
                    entry("party", "Jane Testperson", 2, "Jane Testperson"),
                    entry("party", "Pat Example", 2, "Pat Example"),
                    entry("date", "2026-11-03", 2, "November 3, 2026"),
                    entry("date", "2021-03-01", 2, "since March 1, 2021"),
                    entry("date", "2026-03-04", 2, "dated 03/04/2026"),
                    entry("amount", "96000.00", 2, "salary is $96,000"),
                    entry("reference_number", "HR-2026-0042", 2, "reference HR-2026-0042"),
                ]
            }
        return {"fields": []}

    def careless(call: Call) -> dict[str, Any]:
        fields = careful(call)["fields"]
        return {"fields": [f for f in fields if f["value"] != "Pat Example"]}

    try:
        cases = script().general_cases(texts)
        assert [case.label for case in cases] == ["storage agreement", "letter", "invoice"]
        models = FakeModels(answers={"record_general_form": [careful, careless]})
        assert script().measure(models, PROFILE, [cases[1]], 3, True) is True
    finally:
        texts.close()
    out = capsys.readouterr().out
    assert "record_general_form (letter): 3 of 3 answers usable" in out
    assert "on the page, party Pat Example: left out in 2 of 3" in out
    assert "on the page, party Jane Testperson: left out in 0 of 3" in out
    # In their stored form: the date in words as a date, the amount with the page's decimals,
    # and the date that reads two ways as the page writes it.
    assert "on the page, date 2026-11-03: left out in 0 of 3" in out
    assert "on the page, amount 96000: left out in 0 of 3" in out
    assert "on the page, date 03/04/2026: left out in 0 of 3" in out
    assert (
        "Of 8 values on the pages, 1 were left out at least once; the most often, in 2 of 3." in out
    )


def test_what_is_on_each_general_page_is_on_it(tmp_path: Path) -> None:
    """The report is only as good as its list: every value it expects is written on the page
    it is expected on."""
    from assay_workers.worker import grounding, normal

    for _label, text, on_page in script().general_pages():
        for name, value in on_page:
            if name == "date":
                written = [
                    r
                    for r in grounding.date_readings(text)
                    if value in (r.written, *map(str, r.dates))
                ]
                assert written, (name, value)
            elif name == "amount":
                tokens = [
                    normal.stored("amount", t, text).value for t in grounding.number_tokens(text)
                ]
                assert value in tokens, (name, value)
            else:
                assert grounding.normalise(value) in grounding.normalise(text), (name, value)


def test_the_checker_reads_a_date_in_numbers_in_the_stacks_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The letter's 03/04/2026 is compared as the worker would store it: the fourth of March
    under month first, the page's own wording with no default."""
    module = script()
    for order, kept in (
        ("month_first", "2026-03-04"),
        ("day_first", "2026-04-03"),
        (None, "03/04/2026"),
    ):
        monkeypatch.setattr(module, "DATE_ORDER", order)
        assert module._same("date", kept, "03/04/2026")
        assert module._same("date", "2026-11-03", "2026-11-03")
        assert not module._same("date", "2026-12-25", "03/04/2026")
