"""The API's calls to Bedrock (owner, 2026-12-07): the embedding model for a question, and
the tenant's query model for its answer. Through the VPC's `bedrock-runtime` endpoint, with
the API task's own role, whose policy allows `InvokeModel` on the profiles in
`QUERY_PROFILES` and on the embedding model and nothing else (assay_infra.pipeline
.api_query_policy). No streaming call.

Nothing here logs a request or a reply: a question, a passage and an answer are tenant
content, and live only under `chat/` in the tenant's bucket.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

CLIENT = "bedrock-runtime"
# One try at the SDK; the retry below is the only one, so its limit is the limit.
CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=90, retries={"total_max_attempts": 1, "mode": "standard"}
)
RETRIED = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelTimeoutException",
        "ModelNotReadyException",
    }
)
TRIES = 3
FIRST_DELAY_SECONDS = 1.0
CONTENT_TYPE = "application/json"
TOKENS_HEADER = "x-amzn-bedrock-input-token-count"


class BedrockFailed(Exception):
    """A call failed or its reply could not be read. `code` is the error's name, never text
    of the request."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Embedded:
    vector: tuple[float, ...]
    input_tokens: int
    request_id: str | None


class Bedrock(Protocol):
    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedded: ...

    def converse(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]: ...


def _code(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        name = exc.response.get("Error", {}).get("Code")
        return name if isinstance(name, str) and name.isidentifier() else "ClientError"
    return type(exc).__name__


class BotoBedrock:
    def __init__(self, *, region: str) -> None:
        self._client: Any = boto3.client(CLIENT, region_name=region, config=CLIENT_CONFIG)  # type: ignore[call-overload]

    def _call(self, method: str, arguments: Mapping[str, Any]) -> Any:
        delay = FIRST_DELAY_SECONDS
        for attempt in range(TRIES):
            try:
                return getattr(self._client, method)(**arguments)
            except (ClientError, BotoCoreError) as exc:
                code = _code(exc)
                if code not in RETRIED or attempt == TRIES - 1:
                    raise BedrockFailed(code) from None
                time.sleep(delay + random.uniform(0, delay / 2))  # noqa: S311  # nosec B311
                delay *= 2
        raise BedrockFailed("NoAnswer")

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedded:
        response = self._call(
            "invoke_model",
            {
                "modelId": model_id,
                "contentType": CONTENT_TYPE,
                "accept": CONTENT_TYPE,
                "body": json.dumps(
                    {"inputText": text, "dimensions": dimensions, "normalize": True}
                ),
            },
        )
        metadata = response.get("ResponseMetadata") or {}
        try:
            body = json.loads(response["body"].read())
            vector = tuple(float(x) for x in body["embedding"])
        except KeyError, ValueError, TypeError, OSError:
            raise BedrockFailed("UnexpectedEmbedding") from None
        if len(vector) != dimensions:
            raise BedrockFailed("UnexpectedEmbedding")
        tokens = body.get("inputTextTokenCount")
        if not isinstance(tokens, int):
            header = (metadata.get("HTTPHeaders") or {}).get(TOKENS_HEADER)
            tokens = int(header) if isinstance(header, str) and header.isdigit() else 0
        request_id = metadata.get("RequestId")
        return Embedded(vector, tokens, request_id if isinstance(request_id, str) else None)

    def converse(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        response: Mapping[str, Any] = self._call("converse", arguments)
        return response
