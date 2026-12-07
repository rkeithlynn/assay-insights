"""`scripts/seed.py`'s test call to each catalog model (BUILD_SPEC.md section 7b), in the
request shape the pipeline's steps use (owner's decision 2, 2026-11-28; stage 3b)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import model

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seed.py"


def seed() -> ModuleType:
    name = "seed_script_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def tool_call(name: str = "report_status") -> dict[str, Any]:
    return {
        "stopReason": "tool_use",
        "output": {
            "message": {
                "content": [
                    {"toolUse": {"name": name, "input": {"status": "ok"}, "toolUseId": "1"}}
                ]
            }
        },
        "usage": {"inputTokens": 20, "outputTokens": 5},
    }


PROSE = {
    "stopReason": "end_turn",
    "output": {"message": {"content": [{"text": "OK"}]}},
    "usage": {"inputTokens": 20, "outputTokens": 1},
}


class FakeBedrock:
    def __init__(self, answers: list[dict[str, Any]]) -> None:
        self.answers = answers
        self.requests: list[dict[str, Any]] = []

    def converse(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class FakeSession:
    def __init__(self, bedrock: FakeBedrock) -> None:
        self._bedrock = bedrock

    def client(self, name: str, **_: Any) -> FakeBedrock:
        assert name == "bedrock-runtime"
        return self._bedrock


# Each says whether its tool is marked strict, as every `aiModels` entry does since the
# catalog deploy (owner, 2026-12-04). Both are marked here, as the three models were;
# a model that is not is in tests/unit/test_catalog_model_settings.py.
MODELS = [
    {"name": "Small", "profile_id": "us.example.small-v1:0", "strict_tools": True},
    {"name": "Large", "profile_id": "us.example.large-v1", "strict_tools": True},
]


def test_the_test_call_has_the_shape_the_steps_use(capsys: pytest.CaptureFixture[str]) -> None:
    script = seed()
    bedrock = FakeBedrock([tool_call()])
    script.check_models(FakeSession(bedrock), MODELS)
    assert [r["modelId"] for r in bedrock.requests] == [m["profile_id"] for m in MODELS]
    for request in bedrock.requests:
        # Exactly what a step sends: the worker's own request builder made it.
        assert request == model.request(
            profile_id=request["modelId"],
            system=script.TEST_SYSTEM,
            text=script.TEST_PROMPT,
            tool=script.TEST_TOOL,
            max_tokens=script.TEST_MAX_TOKENS,
            strict=True,
        )
        [tool] = request["toolConfig"]["tools"]
        assert tool["toolSpec"]["strict"] is True
        assert request["toolConfig"]["toolChoice"] == {"auto": {}}  # never forced
        # Room to think before the one short call (owner, 2026-12-04; 200 before).
        assert request["inferenceConfig"] == {"maxTokens": 1024}
        assert set(request) == {"modelId", "system", "messages", "inferenceConfig", "toolConfig"}
    assert capsys.readouterr().out.count("ok") == 2


def test_a_model_that_answers_in_prose_is_asked_once_more(
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = seed()
    bedrock = FakeBedrock([PROSE, tool_call()])
    script.check_models(FakeSession(bedrock), MODELS[:1])
    assert len(bedrock.requests) == 2
    assert "ok" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [PROSE, tool_call("some_other_tool")])
def test_a_model_that_never_calls_the_tool_stops_the_seed(answer: dict[str, Any]) -> None:
    script = seed()
    bedrock = FakeBedrock([answer])
    with pytest.raises(script.SeedFailed, match="did not answer with one call"):
        script.check_models(FakeSession(bedrock), MODELS)
    # Asked twice, and the second model was never tried.
    assert len(bedrock.requests) == 2


def test_the_test_call_sends_fixed_words_only() -> None:
    script = seed()
    source = SCRIPT.read_text(encoding="utf-8")
    assert "forced" not in source.lower().replace("never a forced", "")
    for words in (script.TEST_SYSTEM, script.TEST_PROMPT):
        assert "{" not in words  # nothing is put into them
