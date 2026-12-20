"""The isolation run's judgement of the API role's Bedrock permission: it passes on the
permission as built and fails on one that allows too much."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tests.isolation import api_bedrock

ROLE = "arn:aws:iam::123456789012:role/assay-dev-api-task-role"
ENDPOINT = "vpce-0123456789abcdef0"
QUERY = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.example.query-model"
OTHER = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.example.other-model"
EMBED = "arn:aws:bedrock:us-east-1::foundation-model/example.embed-model"


@dataclass
class FakeIam:
    allows: Callable[[str, str, str], bool]

    def simulate_principal_policy(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["PolicySourceArn"] == ROLE
        [action], [resource] = kwargs["ActionNames"], kwargs["ResourceArns"]
        endpoint = kwargs["ContextEntries"][0]["ContextKeyValues"][0]
        decision = "allowed" if self.allows(action, resource, endpoint) else "implicitDeny"
        return {"EvaluationResults": [{"EvalDecision": decision}]}


def as_built(action: str, resource: str, endpoint: str) -> bool:
    return action == api_bedrock.INVOKE and resource in {QUERY, EMBED} and endpoint == ENDPOINT


def judge(allows: Callable[[str, str, str], bool]) -> list[api_bedrock.Check]:
    return api_bedrock.run(
        FakeIam(allows),
        role_arn=ROLE,
        endpoint=ENDPOINT,
        query_profiles=[QUERY],
        other_profiles=[QUERY, OTHER],
        embedding_model=EMBED,
    )


def test_the_permission_as_built_passes_every_check() -> None:
    checks = judge(as_built)
    assert len(checks) == 5 and all(c.ok for c in checks)


def test_a_permission_that_allows_too_much_fails() -> None:
    assert not all(c.ok for c in judge(lambda a, r, e: as_built(api_bedrock.INVOKE, r, e)))
    assert not all(c.ok for c in judge(lambda a, r, e: a == api_bedrock.INVOKE and e == ENDPOINT))
    assert not all(
        c.ok for c in judge(lambda a, r, e: a == api_bedrock.INVOKE and r in {QUERY, EMBED})
    )
    assert not all(c.ok for c in judge(lambda a, r, e: False))


def test_no_query_profile_is_a_failure_not_a_pass() -> None:
    checks = api_bedrock.run(
        FakeIam(as_built),
        role_arn=ROLE,
        endpoint=ENDPOINT,
        query_profiles=[],
        other_profiles=[],
        embedding_model=EMBED,
    )
    assert [c.ok for c in checks] == [False]
