"""Bedrock, for the steps that ask a model (steps 6 to 8; build step 6, second half, stage 3).

One operation, Converse, on the tenant's selected ingest model, through that model's `us.`
inference profile. The call is made by the worker task's main process with the task's own
role, through the VPC's `bedrock-runtime` endpoint; never from a sandbox child, a Lambda or
tenant credentials. Which model, and its prices, come from the database for the task's own
grant (`pipeline.worker_model()`): no model ID is written here.

**Two callers.** The steps of stage 3b (`split`, `signers`, `extract`), through
`assay_workers.worker.ask`: that is where tenant text goes to a model, framed as data. And
the isolation probe, with a fixed prompt and nothing of any tenant's, as in stage 3a.

- **The request** (owner's decision 2, 2026-11-28): the instructions in the system prompt,
  one tool and tool choice `auto`. Never a forced choice: newer models refuse one. No
  sampling parameters, no thinking settings, no prompt caching, no streaming, no request
  metadata, and nothing that names a tenant, a file or a key. Output tokens are capped by
  the caller.
- **The tool's `strict` mark is the model's own setting** (owner, 2026-12-04;
  `ai_models.strict_tools`, from stack config). `request` is the one place a request is
  built: it sets the mark for a model whose catalog row says so, and for any other model
  the request has no `strict` key at all. The caller's own check of every answer is the
  same either way.
- **Thinking is never set**: a model runs with its own default (owner, 2026-12-04).
- **The reply** is content chosen by a model that read content chosen by whoever made a PDF:
  data, never instructions. `Reply.single_call` is the one tool call's input when the reply
  is exactly that, and nothing otherwise; what it holds is still unchecked.
- **Throttling, a server error or no answer are tried again**, with backoff and jitter, for
  up to five minutes a call (owner decision C). After that, and at once for anything else
  (`AccessDeniedException` among them), the call fails with the error's own name
  (`ModelFailed.error_type`), which is all that is ever recorded of it.

Nothing here logs a prompt, a reply or any part of one.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from typing import Any

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

SERVICE = "bedrock"  # ai_usage.service
OPERATION = "Converse"
CLIENT = "bedrock-runtime"
# One try a call at the SDK (owner, 2026-12-04): `total_max_attempts` counts tries, where
# botocore's `max_attempts` counts retries (as this was written until then, it made two).
# The backoff below is the only retry, so its limit is the limit, and no call is sent a
# second time without this code knowing.
CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=120, retries={"total_max_attempts": 1, "mode": "standard"}
)
RETRY_SECONDS = 300.0
FIRST_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 30.0
# Too many calls, or Bedrock's own trouble: worth another try.
RETRIED = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelTimeoutException",
        "ModelNotReadyException",
        "RequestTimeout",
        "RequestTimeoutException",
    }
)
# The model stopped in order to call a tool.
TOOL_USE = "tool_use"
# An error's name as it may be stored: the same form the pipeline's failure handler accepts.
ERROR_NAME = re.compile(r"[A-Za-z0-9_.]{1,64}")
UNNAMED = "UnknownError"
MAX_REQUEST_ID_CHARS = 128
MAX_STOP_REASON_CHARS = 32
# Catalog prices are US dollars per million tokens; a cost is kept to six places.
TOKENS_PER_PRICE = 1_000_000
COST_PLACES = Decimal("0.000001")


class ModelFailed(Exception):
    """The call cannot be made, or got no usable answer in time. `error_type` is the
    service's error code or the exception's type: a name, never a message."""

    def __init__(self, error_type: str) -> None:
        self.error_type = error_type if ERROR_NAME.fullmatch(error_type) else UNNAMED
        super().__init__(self.error_type)


@dataclass(frozen=True)
class WorkerModel:
    """The tenant's selected ingest model, as `pipeline.worker_model()` answers for the
    task's grant: its catalog ID, its inference profile, its prices for a million tokens
    in and out, and its two request settings (migration 0022).

    `strict_tools`: whether a request to it marks its tool `strict`. No default: whoever
    makes one says which. `long_prompt_tokens`: the number of prompt tokens above which AWS
    charges the model a higher price, or nothing for a model with one price; a request to
    such a model is held under it (`ask.text_room`). `long_price_in`, `long_price_out`
    (migration 0028): those higher prices, for a million tokens; a call whose reply reports
    more prompt tokens than the threshold is costed at them (`cost`)."""

    model_id: Any  # uuid.UUID, as the database returns it
    profile_id: str
    price_in: Decimal
    price_out: Decimal
    strict_tools: bool
    long_prompt_tokens: int | None = None
    long_price_in: Decimal | None = None
    long_price_out: Decimal | None = None


@dataclass(frozen=True)
class Tool:
    """The one tool a request offers: a name, what it is for, and its input's JSON schema."""

    name: str
    description: str
    schema: Mapping[str, Any]


@dataclass(frozen=True)
class Reply:
    """What came back. Everything in `calls` is untrusted content."""

    # Bedrock's word for why the model stopped.
    stop_reason: str
    # The input of each call the model made of the request's tool, in order.
    calls: tuple[Mapping[str, Any], ...]
    # Calls of a tool under any other name: there is no such tool.
    other_calls: int
    input_tokens: int
    output_tokens: int
    request_id: str | None

    @property
    def single_call(self) -> Mapping[str, Any] | None:
        """The call's input, when the reply is exactly one call of the request's tool and the
        model stopped to make it. Anything else (prose alone, two calls, another tool, a
        reply cut off at the token cap, a decline) is no answer."""
        if self.stop_reason != TOOL_USE or len(self.calls) != 1 or self.other_calls:
            return None
        return self.calls[0]


def request(
    *, profile_id: str, system: str, text: str, tool: Tool, max_tokens: int, strict: bool
) -> dict[str, Any]:
    """The arguments of one Converse call, and nothing beyond them.

    `strict`: the model's own setting (`WorkerModel.strict_tools`). True marks the tool
    `strict`; false leaves the key out altogether, which is the request that was measured
    for a model that runs without the mark."""
    if max_tokens < 1:
        raise ValueError("a call needs a cap on its output tokens")
    spec: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "inputSchema": {"json": dict(tool.schema)},
    }
    if strict is True:
        spec["strict"] = True
    elif strict is not False:
        raise ValueError("whether the tool is strict is true or false")
    return {
        "modelId": profile_id,
        "system": [{"text": system}],
        "messages": [{"role": "user", "content": [{"text": text}]}],
        "inferenceConfig": {"maxTokens": max_tokens},
        "toolConfig": {
            "tools": [{"toolSpec": spec}],
            "toolChoice": {"auto": {}},
        },
    }


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def parse(response: Mapping[str, Any], tool: Tool) -> Reply:
    """The calls of `tool` in a Converse response, its token counts and its request ID."""
    message = (response.get("output") or {}).get("message") or {}
    calls: list[Mapping[str, Any]] = []
    others = 0
    for block in message.get("content") or []:
        use = block.get("toolUse") if isinstance(block, Mapping) else None
        if not isinstance(use, Mapping):
            continue
        given = use.get("input")
        if use.get("name") == tool.name and isinstance(given, Mapping):
            calls.append(given)
        else:
            others += 1
    usage = response.get("usage") or {}
    reason = response.get("stopReason")
    request_id = (response.get("ResponseMetadata") or {}).get("RequestId")
    return Reply(
        stop_reason=reason[:MAX_STOP_REASON_CHARS] if isinstance(reason, str) else "",
        calls=tuple(calls),
        other_calls=others,
        input_tokens=_count(usage.get("inputTokens")),
        output_tokens=_count(usage.get("outputTokens")),
        request_id=request_id[:MAX_REQUEST_ID_CHARS] if isinstance(request_id, str) else None,
    )


def prices(input_tokens: int, model: WorkerModel) -> tuple[Decimal, Decimal]:
    """The two prices a call of that many prompt tokens is charged at: the model's
    long-prompt prices when the reply reports more than its threshold and the catalog has
    them (owner, 2026-12-13), its ordinary prices otherwise."""
    if (
        model.long_prompt_tokens is not None
        and input_tokens > model.long_prompt_tokens
        and model.long_price_in is not None
        and model.long_price_out is not None
    ):
        return model.long_price_in, model.long_price_out
    return model.price_in, model.price_out


def cost(reply: Reply, model: WorkerModel) -> Decimal:
    """What the call cost at the catalog's prices, in US dollars, to six places. Rounded up:
    the record never says less than the prices give. A call reported above the model's
    long-prompt threshold is costed at its long-prompt prices (`prices`)."""
    price_in, price_out = prices(reply.input_tokens, model)
    dollars = (
        Decimal(reply.input_tokens) * price_in + Decimal(reply.output_tokens) * price_out
    ) / TOKENS_PER_PRICE
    return dollars.quantize(COST_PLACES, rounding=ROUND_UP)


def _code(error: ClientError) -> str:
    code = (error.response.get("Error") or {}).get("Code")
    return code if isinstance(code, str) and ERROR_NAME.fullmatch(code) else UNNAMED


class BedrockModel:
    """Converse, tried again with backoff while Bedrock is busy."""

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
    def for_region(cls, region: str) -> BedrockModel:
        import boto3

        # Used as `Any`, as the Textract client is: only `converse` is called. (boto3's stubs
        # want the service's name as a literal.)
        client: Any = boto3.client(CLIENT, region_name=region, config=CLIENT_CONFIG)  # type: ignore[call-overload]
        return cls(client)

    def converse(
        self,
        *,
        profile_id: str,
        system: str,
        text: str,
        tool: Tool,
        max_tokens: int,
        strict: bool,
    ) -> Reply:
        arguments = request(
            profile_id=profile_id,
            system=system,
            text=text,
            tool=tool,
            max_tokens=max_tokens,
            strict=strict,
        )
        deadline = self._clock() + self._retry_seconds
        delay = FIRST_DELAY_SECONDS
        while True:
            try:
                return parse(self._client.converse(**arguments), tool)
            except ClientError as error:
                name = _code(error)
                if name not in RETRIED:
                    raise ModelFailed(name) from None
            except BotoCoreError as error:
                # No answer at all: a timeout, a connection that could not be made.
                name = type(error).__name__
            # Half the delay at least, so the calls of several tasks spread out.
            wait = delay * (0.5 + self._jitter() / 2)
            if self._clock() + wait > deadline:
                raise ModelFailed(name) from None
            self._sleep(wait)
            delay = min(delay * 2, MAX_DELAY_SECONDS)
