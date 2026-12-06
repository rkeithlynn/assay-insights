"""The embedding model, for step 10 (build step 6, second half, stage 4).

One operation, `InvokeModel`, on the platform's one embedding model, named by its model ID:
it has no `us.` inference profile, so it is the one named exception to the Bedrock rule
(BUILD_SPEC.md section 2), and a call is served in the Region it is made in. The call is made
by the worker task's main process with the task's own role, through the VPC's
`bedrock-runtime` endpoint; never from a sandbox child, a Lambda or tenant credentials. Which
model, and its price, come from the database for the task's own grant
(`pipeline.worker_embed_model()`): no model ID is written here.

**Stage 4a builds the plumbing only.** The isolation probe calls it with a fixed sentence and
`scripts/seed.py` with a fixed word: nothing of any tenant's. The step that embeds a
document's chunks arrives in stage 4b.

- **The request** is one text and the size of the vector wanted, which is the size of every
  tenant's vector index (stack config `vectorDimensions`), normalised: the indexes compare by
  cosine. Nothing else: nothing that names a tenant, a document, a file or a key.
- **The reply** is a list of numbers and a count of the tokens that were read. A reply of
  another shape or size is no embedding (`EmbeddingFailed`): a vector of the wrong size would
  be refused by the index, and one of the wrong kind must never be written to it.
- **Throttling, a server error or no answer are tried again**, with backoff and jitter, for
  up to five minutes a call, exactly as the model calls of steps 6 to 8 are
  (`assay_workers.worker.model`). After that, and at once for anything else
  (`AccessDeniedException` among them), the call fails with the error's own name, which is
  all that is ever recorded of it.

Nothing here logs a text, a vector or any part of one.
"""

from __future__ import annotations

import json
import math
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from assay_workers.worker.model import (
    CLIENT,
    CLIENT_CONFIG,
    COST_PLACES,
    FIRST_DELAY_SECONDS,
    MAX_DELAY_SECONDS,
    MAX_REQUEST_ID_CHARS,
    RETRIED,
    RETRY_SECONDS,
    SERVICE,
    TOKENS_PER_PRICE,
    ModelFailed,
    _code,
)

OPERATION = "InvokeModel"
JOB = "embed"  # ai_usage.job, and the catalog model's one job
STEP = "embed"  # ai_usage.step: the usage policy admits an embedding row under no other
CONTENT_TYPE = "application/json"
# The model's own count of the tokens it read, in the reply's body and, if the body cannot be
# read, in the response's headers.
TOKENS_FIELD = "inputTextTokenCount"
TOKENS_HEADER = "x-amzn-bedrock-input-token-count"
# What the reply is called when it is not an embedding of the size asked for.
NOT_AN_EMBEDDING = "UnexpectedEmbedding"
__all__ = [
    "CLIENT",
    "JOB",
    "OPERATION",
    "SERVICE",
    "STEP",
    "EmbedModel",
    "Embedder",
    "Embedding",
    "EmbeddingFailed",
    "cost",
    "parse",
    "request",
]


class EmbeddingFailed(ModelFailed):
    """The call cannot be made, got no answer in time, or was answered with something that
    is not an embedding of the size asked for. `error_type` is a name, never a message.
    `input_tokens` is what the model said it read, when a reply came at all: such a call was
    billed, and its caller records it."""

    def __init__(self, error_type: str, *, input_tokens: int = 0, request_id: str | None = None):
        super().__init__(error_type)
        self.input_tokens = input_tokens
        self.request_id = request_id


@dataclass(frozen=True)
class EmbedModel:
    """The platform's embedding model, as `pipeline.worker_embed_model()` answers for the
    task's grant: its catalog ID, the model ID Bedrock knows it by, and its price for a
    million input tokens."""

    model_id: Any  # uuid.UUID, as the database returns it
    bedrock_model_id: str
    price_in: Decimal


@dataclass(frozen=True)
class Embedding:
    """One text's vector. Numbers only."""

    vector: tuple[float, ...]
    input_tokens: int
    request_id: str | None


def request(*, model_id: str, text: str, dimensions: int) -> dict[str, Any]:
    """The arguments of one `InvokeModel` call, and nothing beyond them."""
    if not text:
        raise ValueError("there is nothing to embed")
    if isinstance(dimensions, bool) or not isinstance(dimensions, int) or dimensions < 1:
        raise ValueError("an embedding needs the size of the index it is for")
    return {
        "modelId": model_id,
        "contentType": CONTENT_TYPE,
        "accept": CONTENT_TYPE,
        "body": json.dumps({"inputText": text, "dimensions": dimensions, "normalize": True}),
    }


def _count(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return 0


def parse(response: Mapping[str, Any], dimensions: int) -> Embedding:
    """The vector in an `InvokeModel` response, the tokens it cost and its request ID.

    Raises `EmbeddingFailed` (`UnexpectedEmbedding`) for anything that is not exactly
    `dimensions` finite numbers, carrying the token count if the reply gave one."""
    metadata = response.get("ResponseMetadata") or {}
    request_id = metadata.get("RequestId")
    request_id = request_id[:MAX_REQUEST_ID_CHARS] if isinstance(request_id, str) else None
    tokens = _count((metadata.get("HTTPHeaders") or {}).get(TOKENS_HEADER))
    try:
        raw = response["body"]
        body = json.loads(raw.read() if hasattr(raw, "read") else raw)
    except KeyError, ValueError, TypeError, OSError:
        raise EmbeddingFailed(
            NOT_AN_EMBEDDING, input_tokens=tokens, request_id=request_id
        ) from None
    if isinstance(body, dict):
        tokens = _count(body.get(TOKENS_FIELD)) or tokens
    vector = body.get("embedding") if isinstance(body, dict) else None
    if (
        not isinstance(vector, list)
        or len(vector) != dimensions
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in vector
        )
    ):
        raise EmbeddingFailed(NOT_AN_EMBEDDING, input_tokens=tokens, request_id=request_id)
    return Embedding(
        vector=tuple(float(value) for value in vector), input_tokens=tokens, request_id=request_id
    )


def cost(input_tokens: int, model: EmbedModel) -> Decimal:
    """What the call cost at the catalog's price, in US dollars, to six places. Rounded up:
    the record never says less than the price gives. An embedding has no output tokens."""
    dollars = Decimal(input_tokens) * model.price_in / TOKENS_PER_PRICE
    return dollars.quantize(COST_PLACES, rounding=ROUND_UP)


class Embedder:
    """`InvokeModel` on the embedding model, tried again with backoff while Bedrock is busy."""

    def __init__(
        self,
        client: Any,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = random.random,
        retry_seconds: float = RETRY_SECONDS,
    ) -> None:
        self._client = client
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter
        self._retry_seconds = retry_seconds

    @classmethod
    def for_region(cls, region: str) -> Embedder:
        import boto3

        client: Any = boto3.client(CLIENT, region_name=region, config=CLIENT_CONFIG)  # type: ignore[call-overload]
        return cls(client)

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedding:
        arguments = request(model_id=model_id, text=text, dimensions=dimensions)
        deadline = self._clock() + self._retry_seconds
        delay = FIRST_DELAY_SECONDS
        while True:
            try:
                return parse(self._client.invoke_model(**arguments), dimensions)
            except ClientError as error:
                name = _code(error)
                if name not in RETRIED:
                    raise EmbeddingFailed(name) from None
            except BotoCoreError as error:
                # No answer at all: a timeout, a connection that could not be made.
                name = type(error).__name__
            # Half the delay at least, so the calls of several tasks spread out.
            wait = delay * (0.5 + self._jitter() / 2)
            if self._clock() + wait > deadline:
                raise EmbeddingFailed(name) from None
            self._sleep(wait)
            delay = min(delay * 2, MAX_DELAY_SECONDS)
