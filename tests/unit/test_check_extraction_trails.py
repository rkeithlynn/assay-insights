"""`scripts/check_extraction_tools.py --audit-trails` (owner, 2026-12-02): the audit-trail tool
on made-up certificates of completion, counting the answers that have their signers and no
event at all. That is the case the signers step asks once more, after file 33 in dev.

No call is made here: a stand-in answers in the model's place.
"""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import ask, signers
from tests.unit.stage3 import Call, FakeModels, prose
from tests.unit.test_make_test_files import page_texts
from tests.unit.test_worker_stamps_step import every_signer

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_extraction_tools.py"
PROFILE = "us.example.small-v1:0"
TOOL = "record_signing"


def module() -> ModuleType:
    name = "check_extraction_tools_trails_under_test"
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


def spend(limit: str | None = "1") -> Any:
    return module().Spend(Decimal("1"), Decimal("5"), None if limit is None else Decimal(limit))


def no_events(call: Call) -> dict[str, Any]:
    return every_signer(call) | {"events": []}


def first_signer_only(call: Call) -> dict[str, Any]:
    whole = every_signer(call)
    return whole | {"signers": whole["signers"][:1], "events": whole["events"][:1]}


def page(label: str) -> Any:
    [found] = [p for p in module().trail_pages() if p.label == label]
    return found


def test_the_pages_are_four_made_up_certificates() -> None:
    pages = module().trail_pages()
    assert [(p.label, p.signers) for p in pages] == [
        ("one signer", 1),
        ("two signers", 2),
        ("three signers", 3),
        ("two signers, events listed", 2),
    ]
    for made in pages:
        assert made.text.startswith("SYNTHETIC TEST DOCUMENT")
        assert "CERTIFICATE OF COMPLETION" in made.text
        # Every signer the page is said to name is on it, with a signed time.
        assert made.text.count("Signer: ") == made.signers
        assert made.text.count("Testperson <") == made.signers
        assert made.text.count("@example.test") == made.signers
    assert "Event history" in pages[3].text and "Event history" not in pages[1].text


def test_the_two_signer_page_is_file_33s_certificate_as_the_worker_reads_it() -> None:
    """The page that showed the problem in dev, with the text a typed page gives: one space
    where the page has several."""
    make = module().made_up_files()
    read = page_texts(make.pdf(make.without_stamp_pages()))[2]
    lines = [line for line in read.replace("\r\n", "\n").split("\n") if line.strip()]
    ours = [line for line in page("two signers").text.split("\n") if line.strip()]
    assert ours == lines


def test_the_tool_is_sent_as_the_signers_step_sends_it() -> None:
    models = FakeModels(answers={TOOL: every_signer})
    assert module().measure_trails(models, PROFILE, [page("two signers")], 1, spend()) is True
    [call] = models.calls
    assert call.profile_id == PROFILE
    assert call.tool == signers.TOOL and call.max_tokens == signers.MAX_OUTPUT_TOKENS
    assert call.system == ask.DATA_RULES + signers.INSTRUCTIONS
    assert list(call.pages) == [1] and "Una Testperson" in call.pages[1]


def test_the_answers_are_counted_by_what_they_hold_and_no_value_is_printed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    models = FakeModels(
        answers={
            TOOL: [every_signer, no_events, first_signer_only, lambda call: prose(), no_events]
        }
    )
    assert module().measure_trails(models, PROFILE, [page("two signers")], 5, spend()) is True
    assert len(models.calls) == 5
    out = capsys.readouterr().out
    assert "  record_signing (two signers), 5 answers" in out
    assert f"    {'every signer, with an event for each':<44}{1:>6}" in out
    assert f"    {'its signers and no event at all':<44}{2:>6}" in out
    assert f"    {'something else':<44}{1:>6}" in out
    assert f"    {'not usable':<44}{1:>6}" in out
    assert "      not usable: 1 x not one call of the tool (stop reason end_turn)" in out
    assert "Of 5 answers, 2 had their signers and no event at all" in out
    assert "tokens in" in out and "at the catalog's prices" in out
    # Names and numbers only: nothing of an answer or of the page.
    for value in ("Testperson", "example.test", "198.51", "2026-11-02"):
        assert value not in out


def test_an_answer_counted_as_no_event_is_one_the_step_asks_once_more() -> None:
    m = module()
    trail = page("two signers")
    whole = every_signer(Call(PROFILE, "", ask.frame([(1, trail.text)]), signers.TOOL, 100))
    assert len(whole["signers"]) == 2 and len(whole["events"]) == 2
    assert m.trail_shape(trail, whole) == m.TRAIL_WHOLE
    without = whole | {"events": []}
    assert m.trail_shape(trail, without) == m.TRAIL_NO_EVENT
    assert signers._no_event(signers._check(without)) is True
    # One signer of the two, or an event for one of them only, is neither.
    one_event = whole | {"events": whole["events"][:1]}
    assert m.trail_shape(trail, one_event) == m.TRAIL_OTHER
    assert signers._no_event(signers._check(one_event)) is False
    nobody = {"envelope_id": "", "signers": [], "events": []}
    assert m.trail_shape(trail, nobody) == m.TRAIL_OTHER
    # An answer the tool's class refuses is not counted as any of them.
    with pytest.raises(ValueError):
        m.trail_shape(trail, whole | {"extra": 1})


def test_every_page_is_asked_and_the_totals_are_over_all_of_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    m = module()
    models = FakeModels(answers={TOOL: every_signer})
    assert m.measure_trails(models, PROFILE, m.trail_pages(), 2, spend()) is True
    assert len(models.calls) == 8  # four pages, twice each
    out = capsys.readouterr().out
    for label in ("one signer", "two signers", "three signers", "two signers, events listed"):
        assert f"  record_signing ({label}), 2 answers" in out
    assert "Of 8 answers, 0 had their signers and no event at all" in out


def test_the_measurement_stops_before_a_call_that_could_pass_the_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    m = module()
    models = FakeModels(answers={TOOL: every_signer})
    # The first call is judged by its worst case, which this limit has no room for.
    tight = spend("0.000001")
    assert m.measure_trails(models, PROFILE, [page("one signer")], 3, tight) is False
    assert models.calls == []
    out = capsys.readouterr().out
    assert "STOPPED: the next call could take the cost over $0.000001." in out
    assert "Of 0 answers, 0 had their signers and no event at all" in out


def test_the_mode_needs_a_cost_limit_and_names_no_model() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'parser.error("--audit-trails needs --max-cost: every call is billed")' in source
    assert "if args.audit_trails and args.max_cost is None:" in source
    # The limit is checked before anything is sent: before the client is made.
    assert source.index("--audit-trails needs --max-cost") < source.index("boto3.Session(")
