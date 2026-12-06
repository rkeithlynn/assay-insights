"""Every client that makes a billed call makes exactly one try at the SDK (owner, 2026-12-04).

A billed call that timed out may have been billed. If the SDK sends it again by itself,
nothing here knows: the cost cap reserved one call, and one usage row is written. So the
SDK's own retry is off for the worker's model, embedding and OCR clients, for the probe's
two billed clients and for the seed's test calls. Retries are the pipeline's own
(`BedrockModel.converse`, `Embedder.embed`, `TextractOcr.read`): throttling, a passing
service error and no answer are each tried again there, with backoff, for five minutes.

The tries are counted on the client as it is built, where the request leaves it: nothing
reaches AWS.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import boto3
import pytest
from botocore.awsrequest import AWSResponse
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ReadTimeoutError

from assay_workers.worker import embedding, model, ocr, probe
from tests.unit.test_seed_script import seed

REGION = "us-east-1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
THROTTLED = (429, "ThrottlingException")
UNAVAILABLE = (503, "ServiceUnavailableException")
TIMED_OUT = "no answer"
OUTCOMES = [THROTTLED, UNAVAILABLE, TIMED_OUT]


@pytest.fixture(autouse=True)
def no_credentials_and_no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "made-up")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "made-up")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("AWS_MAX_ATTEMPTS", raising=False)
    monkeypatch.delenv("AWS_RETRY_MODE", raising=False)
    # The SDK waits between its own tries, where it makes any.
    monkeypatch.setattr("time.sleep", lambda seconds: None)


class Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def stream(self) -> list[bytes]:
        return [self._data]


def tries(client: Any, call: Callable[[Any], Any], outcome: Any) -> int:
    """How often the built client sends one call that meets `outcome` every time."""
    sent: list[str] = []

    def send(request: Any) -> AWSResponse:
        sent.append(request.url)
        if outcome == TIMED_OUT:
            raise ReadTimeoutError(endpoint_url=request.url)
        status, code = outcome
        body = json.dumps({"__type": code, "message": "made up"}).encode()
        headers = {"x-amzn-errortype": code, "content-type": "application/json"}
        return AWSResponse(request.url, status, headers, Body(body))  # type: ignore[arg-type]

    client._endpoint.http_session.send = send
    with pytest.raises((ClientError, BotoCoreError)):
        call(client)
    return len(sent)


def converse(client: Any) -> Any:
    return client.converse(
        modelId="us.made-up", messages=[{"role": "user", "content": [{"text": "ok"}]}]
    )


def invoke(client: Any) -> Any:
    return client.invoke_model(modelId="made-up", body=b"{}")


def read(client: Any) -> Any:
    return client.detect_document_text(Document={"Bytes": PNG})


def built() -> list[tuple[str, Any, Callable[[Any], Any]]]:
    script = seed()
    seeds = boto3.Session(region_name=REGION).client(
        "bedrock-runtime", config=script.TEST_CLIENT_CONFIG
    )
    return [
        ("the worker's model client", model.BedrockModel.for_region(REGION)._client, converse),
        ("the worker's embedding client", embedding.Embedder.for_region(REGION)._client, invoke),
        ("the worker's OCR client", ocr.TextractOcr.for_region(REGION)._client, read),
        ("the probe's model client", probe._bedrock_client(REGION), converse),
        ("the probe's embedding call", probe._bedrock_client(REGION), invoke),
        ("the probe's Textract client", probe._textract_client(REGION), read),
        ("the seed's test call", seeds, converse),
        ("the seed's embedding test call", seeds, invoke),
    ]


@pytest.mark.parametrize("outcome", OUTCOMES, ids=["throttled", "service error", "no answer"])
def test_every_client_that_makes_a_billed_call_sends_it_once(outcome: Any) -> None:
    for name, client, call in built():
        assert tries(client, call, outcome) == 1, name


@pytest.mark.parametrize("outcome", OUTCOMES, ids=["throttled", "service error", "no answer"])
def test_the_count_sees_a_second_try_where_the_sdk_makes_one(outcome: Any) -> None:
    """The setting as it was written until 2026-12-04: `max_attempts: 1` is one retry, so two
    tries. The count above is not one by accident."""
    was = Config(
        connect_timeout=5, read_timeout=120, retries={"max_attempts": 1, "mode": "standard"}
    )
    client = boto3.client("bedrock-runtime", region_name=REGION, config=was)
    assert tries(client, converse, outcome) == 2
    unnamed = boto3.client("bedrock-runtime", region_name=REGION, config=Config(read_timeout=120))
    assert tries(unnamed, converse, outcome) > 1


class Counted:
    """A client that answers `failures` times with an error, then with `answer`."""

    def __init__(self, error: Exception, failures: int, answer: Any) -> None:
        self.error, self.failures, self.answer, self.calls = error, failures, answer, 0

    def _next(self, **_: Any) -> Any:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.answer

    converse = invoke_model = detect_document_text = _next


def error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "made up"}}, "Call")


@pytest.mark.parametrize(
    "failure",
    [
        error("ThrottlingException"),
        error("ServiceUnavailableException"),
        error("InternalServerException"),
        ReadTimeoutError(endpoint_url="https://made-up"),
    ],
    ids=["throttled", "unavailable", "server error", "no answer"],
)
def test_the_pipelines_own_retry_tries_a_model_call_again(failure: Exception) -> None:
    """What the owner asked to have confirmed first: with the SDK's retry off, a throttled
    call, a passing service error and a timeout are still tried again, by this code."""
    slept: list[float] = []
    client = Counted(failure, 2, {"output": {"message": {"content": []}}, "usage": {}})
    asked = model.BedrockModel(client, sleep=slept.append, clock=lambda: 0.0, jitter=lambda: 1.0)
    tool = model.Tool(name="t", description="d", schema={"type": "object"})
    asked.converse(
        profile_id="us.made-up", system="s", text="t", tool=tool, max_tokens=10, strict=True
    )
    assert client.calls == 3 and len(slept) == 2


@pytest.mark.parametrize(
    "failure",
    [
        error("ThrottlingException"),
        error("ServiceUnavailableException"),
        error("InternalServerError"),
        ReadTimeoutError(endpoint_url="https://made-up"),
    ],
    ids=["throttled", "unavailable", "server error", "no answer"],
)
def test_the_pipelines_own_retry_tries_a_page_again(failure: Exception) -> None:
    slept: list[float] = []
    client = Counted(failure, 2, {"Blocks": [], "DetectDocumentTextModelVersion": "1.0"})
    reader = ocr.TextractOcr(client, sleep=slept.append, clock=lambda: 0.0, jitter=lambda: 1.0)
    reader.read(PNG)
    assert client.calls == 3 and len(slept) == 2


def test_the_worker_clients_name_one_try_and_the_embedding_client_is_the_models() -> None:
    one = {"total_max_attempts": 1, "mode": "standard"}
    assert dict(model.CLIENT_CONFIG.retries) == one  # type: ignore[attr-defined]
    assert dict(ocr.CLIENT_CONFIG.retries) == one  # type: ignore[attr-defined]
    for client in (
        model.BedrockModel.for_region(REGION)._client,
        embedding.Embedder.for_region(REGION)._client,
    ):
        assert (client.meta.config.read_timeout, dict(client.meta.config.retries)) == (120, one)
