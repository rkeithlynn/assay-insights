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
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

INVOKE = "bedrock:InvokeModel"
STREAM = "bedrock:InvokeModelWithResponseStream"
# An endpoint that is not the Bedrock endpoint: what a call from anywhere else looks like.
ELSEWHERE = "vpce-00000000000000000"


@dataclass(frozen=True)
class Check:
    check: str
    expected: str
    outcome: str

    @property
    def ok(self) -> bool:
        return self.expected == self.outcome


def _decision(iam: Any, role_arn: str, action: str, resource: str, endpoint: str) -> str:
    found = iam.simulate_principal_policy(
        PolicySourceArn=role_arn,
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
    results = found.get("EvaluationResults") or []
    decision = results[0].get("EvalDecision") if results else None
    return "allowed" if decision == "allowed" else "denied"


def run(
    iam: Any,
    *,
    role_arn: str,
    endpoint: str,
    query_profiles: Sequence[str],
    other_profiles: Sequence[str],
    embedding_model: str,
) -> list[Check]:
    checks: list[Check] = []
    if not query_profiles:
        return [Check("the API has a query profile to judge", "yes", "no")]
    for arn in query_profiles:
        name = arn.rsplit("/", 1)[-1]
        checks.append(
            Check(
                f"api role: a question to its query model ({name}) through the endpoint",
                "allowed",
                _decision(iam, role_arn, INVOKE, arn, endpoint),
            )
        )
        checks.append(
            Check(
                f"api role: the streaming call to {name}",
                "denied",
                _decision(iam, role_arn, STREAM, arn, endpoint),
            )
        )
        checks.append(
            Check(
                f"api role: a call to {name} not through the endpoint",
                "denied",
                _decision(iam, role_arn, INVOKE, arn, ELSEWHERE),
            )
        )
    checks.append(
        Check(
            "api role: the embedding model through the endpoint",
            "allowed",
            _decision(iam, role_arn, INVOKE, embedding_model, endpoint),
        )
    )
    for arn in other_profiles:
        if arn in query_profiles:
            continue
        checks.append(
            Check(
                f"api role: another catalog model ({arn.rsplit('/', 1)[-1]})",
                "denied",
                _decision(iam, role_arn, INVOKE, arn, endpoint),
            )
        )
    return checks
