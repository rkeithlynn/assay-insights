"""The embedding model's request, reply, cost and retries (build step 6, second half,
stage 4a). No call is made here: Bedrock is a stand-in, and so is the clock.

Stage 4a is plumbing: only the isolation probe and `scripts/seed.py` call the model, each with
fixed words. These tests hold what the step of stage 4b will rest on.
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from assay_workers.worker import embedding

MODEL = "example.embed-text-v9:0"
DIMENSIONS = 8
TEXT = "A fixed sentence. ZZ-MARKER-e41d"
SOURCE = Path(embedding.__file__)


def reply(
    vector: Any = None, *, tokens: Any = 21, request_id: str = "req-1", headers: Any = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"embedding": [0.5] * DIMENSIONS if vector is None else vector}
    if tokens is not None:
        body["inputTextTokenCount"] = tokens
    return {
        "body": io.BytesIO(json.dumps(body).encode()),
        "ResponseMetadata": {"RequestId": request_id, "HTTPHeaders": headers or {}},
    }


def error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": f"refused {TEXT}"}}, "InvokeModel")


class Bedrock:
    """Answers each call with the next of `answers`: a response, or an error to raise."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.requests: list[dict[str, Any]] = []

    def invoke_model(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def embedder(client: Bedrock, clock: Clock, **settings: Any) -> embedding.Embedder:
    return embedding.Embedder(
        client, sleep=clock.sleep, clock=clock, jitter=lambda: 1.0, **settings
    )


# --- The request ---------------------------------------------------------------------------------


def test_the_request_is_one_text_the_size_wanted_and_nothing_else() -> None:
    request = embedding.request(model_id=MODEL, text=TEXT, dimensions=1024)
    assert set(request) == {"modelId", "contentType", "accept", "body"}
    assert request["modelId"] == MODEL
    assert request["contentType"] == request["accept"] == "application/json"
    # Normalised: the tenants' indexes compare by cosine.
    assert json.loads(request["body"]) == {"inputText": TEXT, "dimensions": 1024, "normalize": True}


@pytest.mark.parametrize("dimensions", [0, -1, True, 1.5, "1024", None])
def test_a_request_needs_the_size_of_the_index_it_is_for(dimensions: Any) -> None:
    with pytest.raises(ValueError, match="size of the index"):
        embedding.request(model_id=MODEL, text=TEXT, dimensions=dimensions)


def test_there_is_no_request_for_no_text() -> None:
    with pytest.raises(ValueError, match="nothing to embed"):
        embedding.request(model_id=MODEL, text="", dimensions=DIMENSIONS)


def test_no_model_id_and_no_size_is_written_in_the_module() -> None:
    """The model comes from the database for the task's grant, and the size from stack
    config: neither is the module's to know (working rules: no model IDs in code)."""
    source = SOURCE.read_text(encoding="utf-8")
    for written in ("amazon.", "titan", "1024", "us-east-1"):
        assert written not in source.lower(), written


# --- The reply -----------------------------------------------------------------------------------


def test_a_reply_is_a_vector_the_tokens_read_and_the_request_id() -> None:
    got = embedding.parse(reply([1, 0.25, -0.5, 0, 0, 0, 0, 0], tokens=7), DIMENSIONS)
    assert got == embedding.Embedding(
        vector=(1.0, 0.25, -0.5, 0.0, 0.0, 0.0, 0.0, 0.0), input_tokens=7, request_id="req-1"
    )
    assert all(isinstance(value, float) for value in got.vector)


def test_the_token_count_is_read_from_the_headers_when_the_body_has_none() -> None:
    headers = {"x-amzn-bedrock-input-token-count": "33"}
    assert embedding.parse(reply(tokens=None, headers=headers), DIMENSIONS).input_tokens == 33
    # The body's own count wins when both are there.
    assert embedding.parse(reply(tokens=12, headers=headers), DIMENSIONS).input_tokens == 12


@pytest.mark.parametrize(
    "vector",
    [
        [0.5] * (DIMENSIONS - 1),
        [0.5] * (DIMENSIONS + 1),
        [],
        "0.5" * DIMENSIONS,
        [*[0.5] * (DIMENSIONS - 1), "0.5"],
        [*[0.5] * (DIMENSIONS - 1), True],
        [*[0.5] * (DIMENSIONS - 1), None],
        [*[0.5] * (DIMENSIONS - 1), float("nan")],
        [*[0.5] * (DIMENSIONS - 1), float("inf")],
        {"float": [0.5] * DIMENSIONS},
    ],
)
def test_a_reply_that_is_not_a_vector_of_the_size_asked_for_is_no_embedding(vector: Any) -> None:
    """A vector of the wrong size would be refused by the index, and one of the wrong kind
    must never be written to it. The call was billed all the same: the failure carries what
    it cost, for its usage row."""
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedding.parse(reply(vector, tokens=19), DIMENSIONS)
    assert failed.value.error_type == "UnexpectedEmbedding"
    assert failed.value.input_tokens == 19 and failed.value.request_id == "req-1"


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"body": io.BytesIO(b"not json")},
        {"body": io.BytesIO(b"[1, 2, 3]")},
        {"body": io.BytesIO(json.dumps({"embeddingsByType": {}}).encode())},
        {"body": None},
    ],
)
def test_a_reply_that_cannot_be_read_is_no_embedding(response: dict[str, Any]) -> None:
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedding.parse(response, DIMENSIONS)
    assert failed.value.error_type == "UnexpectedEmbedding"
    assert failed.value.input_tokens == 0


# --- Cost ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tokens", "price", "cost"),
    [
        (0, "0.02", "0"),
        (1, "0.02", "0.000001"),  # 0.00000002, rounded up to the sixth place
        (310, "0.02", "0.000007"),  # 0.0000062
        (50, "0.02", "0.000001"),
        (1_000_000, "0.02", "0.02"),
        (75_000, "0.02", "0.0015"),
        (310, "0", "0"),
    ],
)
def test_a_call_costs_its_tokens_at_the_catalogs_price_rounded_up(
    tokens: int, price: str, cost: str
) -> None:
    model = embedding.EmbedModel(uuid.uuid4(), MODEL, Decimal(price))
    assert embedding.cost(tokens, model) == Decimal(cost)


def test_the_record_never_says_less_than_the_price_gives() -> None:
    model = embedding.EmbedModel(uuid.uuid4(), MODEL, Decimal("0.02"))
    for tokens in range(0, 5000, 37):
        exact = Decimal(tokens) * Decimal("0.02") / 1_000_000
        assert embedding.cost(tokens, model) >= exact


# --- Retries -------------------------------------------------------------------------------------


def test_a_call_that_is_answered_is_made_once() -> None:
    client, clock = Bedrock(reply()), Clock()
    got = embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert len(got.vector) == DIMENSIONS and clock.slept == []
    [request] = client.requests
    assert json.loads(request["body"])["inputText"] == TEXT


@pytest.mark.parametrize(
    "busy",
    [
        error("ThrottlingException"),
        error("ServiceUnavailableException"),
        error("InternalServerException"),
        error("ModelTimeoutException"),
        EndpointConnectionError(endpoint_url="https://bedrock-runtime"),
    ],
)
def test_a_busy_bedrock_is_asked_again_with_growing_waits(busy: Exception) -> None:
    client, clock = Bedrock(busy, busy, busy, reply()), Clock()
    got = embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert len(got.vector) == DIMENSIONS
    assert len(client.requests) == 4
    assert clock.slept == [1.0, 2.0, 4.0]


def test_a_bedrock_that_stays_busy_fails_the_call_by_the_errors_name_after_five_minutes() -> None:
    client, clock = Bedrock(*[error("ThrottlingException")] * 200), Clock()
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert failed.value.error_type == "ThrottlingException"
    assert 0 < sum(clock.slept) <= 300
    # The waits grow to half a minute and stay there.
    assert max(clock.slept) == 30.0


@pytest.mark.parametrize(
    "code", ["AccessDeniedException", "ValidationException", "ResourceNotFoundException"]
)
def test_a_refusal_is_not_asked_again(code: str) -> None:
    client, clock = Bedrock(error(code), reply()), Clock()
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert failed.value.error_type == code
    assert len(client.requests) == 1 and clock.slept == []


def test_nothing_of_the_text_or_the_errors_message_is_kept_or_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """What is recorded of a failed call is the error's name. Its message can quote the
    request, and the text is a tenant's (from stage 4b)."""
    caplog.set_level(logging.DEBUG)
    client, clock = Bedrock(error("ValidationException")), Clock()
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert "ZZ-MARKER" not in str(failed.value) and "ZZ-MARKER" not in repr(failed.value)
    assert failed.value.__cause__ is None
    assert "ZZ-MARKER" not in caplog.text
    source = SOURCE.read_text(encoding="utf-8")
    assert "log." not in source and "logging" not in source and "print(" not in source


def test_an_error_with_no_usable_name_is_named_unknown() -> None:
    bad = ClientError({"Error": {"Code": "not a name!", "Message": TEXT}}, "InvokeModel")
    client, clock = Bedrock(bad), Clock()
    with pytest.raises(embedding.EmbeddingFailed) as failed:
        embedder(client, clock).embed(model_id=MODEL, text=TEXT, dimensions=DIMENSIONS)
    assert failed.value.error_type == "UnknownError"


def test_the_usage_rows_names_are_the_ones_the_database_admits() -> None:
    """The usage policy (migration 0016) admits an embedding row under the job `embed` and
    the step `embed`, and no other."""
    assert (embedding.SERVICE, embedding.OPERATION) == ("bedrock", "InvokeModel")
    assert (embedding.JOB, embedding.STEP) == ("embed", "embed")
