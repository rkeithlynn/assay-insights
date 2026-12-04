"""How long the isolation probe's model call and the seed's test call wait (owner,
2026-12-04): 120 seconds, where the probe waited 20 and the seed 60.

- The probe's Bedrock client alone: its Textract, S3 Vectors and S3 clients keep 20 seconds.
- One try a call for the probe's Bedrock client. botocore's `max_attempts` counts retries,
  not tries; `total_max_attempts` counts tries.
- The waits still fit the limit the isolation run gives the probe task.
- The isolation Lambda's own Bedrock call is not changed: it sends no tool, expects a
  refusal, and waits 20 seconds.

No client here makes a call: each is only built, and read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_infra import isolation
from assay_workers.worker import model, probe
from tests.unit.test_seed_script import MODELS, FakeBedrock, seed, tool_call
from tests.unit.test_tenant_scripts import run_isolation

ROOT = Path(__file__).resolve().parents[2]
REGION = "us-east-1"


def settings(client: Any) -> tuple[int, int, dict[str, Any]]:
    config = client.meta.config
    return config.connect_timeout, config.read_timeout, dict(config.retries)


@pytest.fixture(autouse=True)
def no_credentials_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "made-up")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "made-up")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("AWS_MAX_ATTEMPTS", raising=False)
    monkeypatch.delenv("AWS_RETRY_MODE", raising=False)


# --- The probe ------------------------------------------------------------------------------------


def test_the_probes_model_client_waits_120_seconds_and_tries_once() -> None:
    assert probe.MODEL_READ_TIMEOUT_SECONDS == 120
    client = probe._bedrock_client(REGION)
    assert client.meta.service_model.service_name == model.CLIENT
    # One try in all: no silent second call after a timeout.
    assert settings(client) == (5, 120, {"total_max_attempts": 1, "mode": "standard"})
    # As long as the worker's own model client waits.
    assert model.CLIENT_CONFIG.read_timeout == 120  # type: ignore[attr-defined]


def test_the_probes_other_clients_keep_20_seconds() -> None:
    """A refusal must come fast: an endpoint that cannot be reached must not look like one."""
    for client in (probe._textract_client(REGION), probe._vectors_client(REGION)):
        connect, read, retries = settings(client)
        assert (connect, read) == (5, 20), client.meta.service_model.service_name
        # `max_attempts: 2` in the client's config is two retries: three tries in all.
        assert retries["total_max_attempts"] == 3
    source = (ROOT / "workers/assay_workers/worker/probe.py").read_text(encoding="utf-8")
    # Only the Bedrock client is built with the longer wait.
    assert source.count("config=MODEL_CLIENT_CONFIG") == 1
    assert source.count("config=CLIENT_CONFIG") == 3
    assert "model.CLIENT, region_name=region, config=MODEL_CLIENT_CONFIG" in source


def test_the_probes_waits_fit_the_time_the_isolation_run_gives_its_task() -> None:
    """The longest the probe can wait, if every wait runs to its limit: the endpoint policy's
    wait, one more embedding call after it, both of its asks of the model, and the wait for
    a grant's end. The run gives the task 30 minutes."""
    longest = (
        probe.ENDPOINT_WAIT_SECONDS
        + probe.MODEL_READ_TIMEOUT_SECONDS
        + probe.PROBE_TRIES * probe.MODEL_READ_TIMEOUT_SECONDS
        + probe.END_WAIT_SECONDS
    )
    assert (probe.ENDPOINT_WAIT_SECONDS, probe.PROBE_TRIES, probe.END_WAIT_SECONDS) == (900, 2, 240)
    assert longest == 1500
    assert run_isolation.WORKER_PROBE_TIMEOUT_SECONDS == 1800
    # Five minutes are left for everything else the probe does, which takes a minute or two.
    assert run_isolation.WORKER_PROBE_TIMEOUT_SECONDS - longest == 300


# --- The seed's test call -------------------------------------------------------------------------


class Recording:
    def __init__(self, bedrock: FakeBedrock) -> None:
        self.bedrock = bedrock
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def client(self, name: str, **settings: Any) -> FakeBedrock:
        self.asked.append((name, settings))
        return self.bedrock


def test_the_seeds_test_call_waits_120_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    script = seed()
    assert script.TEST_READ_TIMEOUT_SECONDS == 120
    session = Recording(FakeBedrock([tool_call()]))
    script.check_models(session, MODELS)
    [(name, given)] = session.asked
    assert name == "bedrock-runtime" and set(given) == {"config"}
    assert given["config"].read_timeout == 120
    # One client for every test call: the embedding model's waits as long.
    assert capsys.readouterr().out.count("ok") == len(MODELS)


def test_the_seeds_retries_are_botocores_own_and_are_not_changed_here() -> None:
    """Recorded for the owner, not changed: the seed's client names no retries, so botocore's
    standard mode makes up to three tries of a call that times out. Each may be billed."""
    import boto3

    script = seed()
    source = (ROOT / "scripts" / "seed.py").read_text(encoding="utf-8")
    assert "Config(read_timeout=TEST_READ_TIMEOUT_SECONDS)" in source
    client = boto3.client(
        "bedrock-runtime",
        region_name=REGION,
        config=script.Config(read_timeout=script.TEST_READ_TIMEOUT_SECONDS),
    )
    assert settings(client)[2] == {"mode": "standard"}
    from botocore.retries import standard

    assert standard.DEFAULT_MAX_ATTEMPTS == 3


# --- The isolation Lambda: unchanged --------------------------------------------------------------


def test_the_isolation_lambdas_bedrock_call_sends_no_tool_and_still_waits_20_seconds() -> None:
    """Its call expects the endpoint's refusal, which comes at once. Where a policy is not
    yet in effect the call is answered: a plain sentence with no tool, 16 tokens at most, so
    there is no long answer to wait for."""
    source = (ROOT / "tests/isolation/test_bedrock.py").read_text(encoding="utf-8")
    line = 'CONFIG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 1})'
    assert line in source
    assert "MAX_TOKENS = 16" in source
    assert "toolConfig" not in source and "tool" not in source.split("def fixed_request")[1][:400]
    asking = (ROOT / "tests/isolation/endpoint_policies.py").read_text(encoding="utf-8")
    assert (
        "config=test_bedrock.CONFIG" in asking and "test_bedrock.fixed_request(profile)" in asking
    )
    # The function's own limit, for all of its tests together.
    assert isolation.TIMEOUT_SECONDS == 300
