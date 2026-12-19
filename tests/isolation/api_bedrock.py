"""The API task role's Bedrock permission, judged by IAM's own policy simulator against the
deployed role (owner, 2026-12-07). Run by `scripts/run_isolation.py` on the owner's machine:
the role cannot be assumed to try it, and a simulation sends nothing to Bedrock and costs
nothing.

What must hold: `InvokeModel` on each query profile and on the embedding model, through the
Bedrock endpoint, is allowed; the streaming call, any other catalog model, and a call that
did not come through the endpoint are refused. The endpoint's own policy is a second line,
which the isolation Lambda's Bedrock test shows refusing anyone else.

Since 2026-12-13 the API may call every catalog model with the `query` job (owner): three
checks a query profile and one for the embedding model. In a stack whose catalog models
all have the `query` job there is no "other catalog model" left to refuse; a catalog
model without the job still gets that check.

**Throttling is waited out; a decision never is** (owner, 2026-12-19, after IAM throttled the
simulator at the last of sixteen decisions and the run ended in a traceback).

- A call IAM throttles is made again after a pause that doubles (2, 4, 8, 16 and 30
  seconds), six tries in all for one decision: a minute at most.
- Only throttling is tried again. A decision IAM gave is taken as it is, the first time, and
  any other error is raised as it is.
- A decision that is still throttled after the last try raises `Throttled`, with the checks
  made so far: the section did not finish. It is never read as "denied".
- **An answer with no decision in it is no decision** (`no_decision`), and fails whatever was
  expected. Before, it read as "denied", which a check that expects a refusal would have
  passed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

INVOKE = "bedrock:InvokeModel"
STREAM = "bedrock:InvokeModelWithResponseStream"
# An endpoint that is not the Bedrock endpoint: what a call from anywhere else looks like.
ELSEWHERE = "vpce-00000000000000000"
# IAM's words for a refusal, and ours for an answer that holds no decision.
DENIALS = frozenset({"implicitDeny", "explicitDeny"})
NO_DECISION = "no_decision"
# The error codes that mean "asked too fast", and nothing about the role's permission.
THROTTLING = frozenset({"Throttling", "ThrottlingException", "TooManyRequestsException"})
# The pause before each further try of a throttled call: six tries, a minute at most.
THROTTLE_PAUSES = (2.0, 4.0, 8.0, 16.0, 30.0)


@dataclass(frozen=True)
class Check:
    check: str
    expected: str
    outcome: str

    @property
    def ok(self) -> bool:
        return self.expected == self.outcome


class Throttled(Exception):
    """IAM throttled one decision at every try. `checks` are the decisions made before it."""

    def __init__(self, at: str, tries: int, seconds: float) -> None:
        super().__init__(f"the policy simulator was throttled {tries} times at {at}")
        self.at, self.tries, self.seconds = at, tries, seconds
        self.checks: list[Check] = []


def throttled(error: ClientError) -> bool:
    return str(error.response.get("Error", {}).get("Code")) in THROTTLING


def read(found: dict[str, Any]) -> str:
    """IAM's decision in the checks' words. Nothing but IAM's own "allowed" is allowed, and
    nothing but its own two refusals is denied."""
    results = found.get("EvaluationResults") or []
    decision = results[0].get("EvalDecision") if results else None
    if decision == "allowed":
        return "allowed"
    return "denied" if decision in DENIALS else NO_DECISION


@dataclass(frozen=True)
class Simulator:
    """IAM's policy simulator for one role, asked one decision at a time."""

    iam: Any
    role_arn: str
    pause: Callable[[float], None] = time.sleep

    def decision(self, name: str, action: str, resource: str, endpoint: str) -> str:
        waited = 0.0
        for tries, pause in enumerate((*THROTTLE_PAUSES, None), start=1):
            try:
                found = self.iam.simulate_principal_policy(
                    PolicySourceArn=self.role_arn,
                    ActionNames=[action],
                    ResourceArns=[resource],
                    ContextEntries=[
                        {
                            "ContextKeyName": "aws:SourceVpce",
                            "ContextKeyValues": [endpoint],
                            "ContextKeyType": "string",
                        }
                    ],
                )
            except ClientError as error:
                # Throttling only. Any other error says something, and is raised as it is.
                if not throttled(error):
                    raise
                if pause is None:
                    raise Throttled(name, tries, waited) from None
                self.pause(pause)
                waited += pause
                continue
            # A decision is taken the first time it is given, whatever it is.
            return read(found)
        raise AssertionError("unreachable")  # pragma: no cover


def _decision(iam: Any, role_arn: str, action: str, resource: str, endpoint: str) -> str:
    """One decision, with the simulator's own handling of throttling."""
    return Simulator(iam, role_arn).decision("a decision", action, resource, endpoint)


def run(
    iam: Any,
    *,
    role_arn: str,
    endpoint: str,
    query_profiles: Sequence[str],
    other_profiles: Sequence[str],
    embedding_model: str,
    pause: Callable[[float], None] = time.sleep,
) -> list[Check]:
    checks: list[Check] = []
    if not query_profiles:
        return [Check("the API has a query profile to judge", "yes", "no")]
    simulator = Simulator(iam, role_arn, pause)

    def judge(name: str, expected: str, action: str, resource: str, through: str) -> None:
        try:
            checks.append(
                Check(name, expected, simulator.decision(name, action, resource, through))
            )
        except Throttled as stopped:
            stopped.checks = list(checks)
            raise

    for arn in query_profiles:
        name = arn.rsplit("/", 1)[-1]
        judge(
            f"api role: a question to its query model ({name}) through the endpoint",
            "allowed",
            INVOKE,
            arn,
            endpoint,
        )
        judge(f"api role: the streaming call to {name}", "denied", STREAM, arn, endpoint)
        judge(
            f"api role: a call to {name} not through the endpoint",
            "denied",
            INVOKE,
            arn,
            ELSEWHERE,
        )
    judge(
        "api role: the embedding model through the endpoint",
        "allowed",
        INVOKE,
        embedding_model,
        endpoint,
    )
    for arn in other_profiles:
        if arn in query_profiles:
            continue
        judge(
            f"api role: another catalog model ({arn.rsplit('/', 1)[-1]})",
            "denied",
            INVOKE,
            arn,
            endpoint,
        )
    return checks
