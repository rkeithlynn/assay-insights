"""`scripts/check_extraction_tools.py` tries every call once (owner, 2026-12-04), so that a
measurement's cost limit means what it says.

- Its client is the worker's own: one try at the SDK.
- It has no retry of its own: a call that is throttled, meets a service error or gets no
  answer is not sent again, where a worker's step would try for five minutes. It ends the
  run as a refused call.

The tries are counted on the client as the script builds it, where the request leaves it:
nothing reaches AWS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ReadTimeoutError

from assay_workers.worker import model
from tests.unit.test_check_extraction_tools import script
from tests.unit.test_one_try_at_the_sdk import OUTCOMES, REGION, Counted, error, tries

ROOT = Path(__file__).resolve().parents[2]
TOOL = model.Tool(name="t", description="d", schema={"type": "object"})


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "made-up")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "made-up")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("AWS_MAX_ATTEMPTS", raising=False)
    monkeypatch.delenv("AWS_RETRY_MODE", raising=False)


def ask(asked: model.BedrockModel) -> Any:
    return asked.converse(
        profile_id="us.made-up", system="s", text="t", tool=TOOL, max_tokens=10, strict=True
    )


@pytest.mark.parametrize("outcome", OUTCOMES, ids=["throttled", "service error", "no answer"])
def test_the_script_sends_a_call_once_and_never_again(outcome: Any) -> None:
    """Through the script's own model, as `main` builds it: the client's one try at the SDK
    and no retry of the script's. Nothing waits."""
    slept: list[float] = []
    asked = script().one_try(boto3.Session(region_name=REGION))
    asked._sleep = slept.append  # what a retry of its own would wait with
    sent = tries(asked._client, lambda _client: _raises(asked), outcome)
    assert sent == 1
    assert slept == []


def _raises(asked: model.BedrockModel) -> None:
    """A refused call reaches the script as `ModelFailed`; `tries` expects the SDK's own
    error, so it is raised again here as the script's."""
    try:
        ask(asked)
    except model.ModelFailed as failure:
        raise error(failure.error_type) from None


def test_the_scripts_model_is_the_workers_client_with_no_retry_of_its_own() -> None:
    module = script()
    assert module.RETRY_SECONDS == 0
    asked = module.one_try(boto3.Session(region_name=REGION))
    config = asked._client.meta.config
    assert (config.read_timeout, dict(config.retries)) == (
        120,
        {"total_max_attempts": 1, "mode": "standard"},
    )
    assert asked._retry_seconds == 0
    # A worker's step tries for five minutes.
    assert model.RETRY_SECONDS == 300
    source = (ROOT / "scripts/check_extraction_tools.py").read_text(encoding="utf-8")
    # One place builds the script's model, and every mode uses it.
    assert source.count("model.BedrockModel(") == 1
    assert source.count("bedrock = one_try(session)") == 1
    assert "retry_seconds=RETRY_SECONDS" in source


@pytest.mark.parametrize(
    "failure",
    [
        error("ThrottlingException"),
        error("ServiceUnavailableException"),
        ReadTimeoutError(endpoint_url="https://made-up"),
    ],
    ids=["throttled", "unavailable", "no answer"],
)
def test_the_count_sees_a_second_try_where_a_step_would_make_one(failure: Exception) -> None:
    """The same failure through a model with the worker's own five minutes is tried again;
    with the script's setting it is tried once. So the count above is not one by accident."""
    answer: dict[str, Any] = {"output": {"message": {"content": []}}, "usage": {}}
    slept: list[float] = []
    steps = Counted(failure, 2, answer)
    ask(model.BedrockModel(steps, sleep=slept.append, clock=lambda: 0.0, jitter=lambda: 1.0))
    assert steps.calls == 3 and len(slept) == 2

    slept.clear()
    once = Counted(failure, 2, answer)
    asked = model.BedrockModel(
        once,
        sleep=slept.append,
        clock=lambda: 0.0,
        jitter=lambda: 1.0,
        retry_seconds=script().RETRY_SECONDS,
    )
    with pytest.raises(model.ModelFailed):
        ask(asked)
    assert once.calls == 1 and slept == []
