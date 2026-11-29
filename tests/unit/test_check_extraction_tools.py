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
    return sys.modules[name]


def assign(call: Call) -> dict[str, Any]:
    kinds = ["loan_application", "paystub", "audit_trail", "id_document", "general_form"]
    return {
        "pages": [
            {"page": page, "form_type": kinds[page - 1], "confidence": 0.9} for page in call.pages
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
    models = reads_the_package(assign_pages=assign)
    try:
        assert script().run(models, PROFILE, texts) is True
    finally:
        texts.close()
    assert [call.tool.name for call in models.calls] == [
        "assign_pages",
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
            "assign_pages": assign,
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
