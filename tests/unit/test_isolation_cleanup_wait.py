"""The isolation run's cleanup-session removal waits out one thing only: the S3 Vectors
endpoint's policy, which gained an allow with the stale-vectors head and takes minutes to be
in effect (owner, 2026-12-21, 1c; the lesson of 2026-11-29). On a clock the test moves; no
AWS call.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests.isolation import test_storage as storage_tests
from tests.isolation.endpoint_policies import ENDPOINT_POLICY_WORDS

CONTEXT: Any = SimpleNamespace(vector_bucket="made-up-bucket", vector_index="documents")
BY_THE_ENDPOINT = f"no {ENDPOINT_POLICY_WORDS} allows the s3vectors:DeleteVectors action"
BY_THE_SESSION = "no session policy allows the s3vectors:DeleteVectors action"


def refusal(message: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": message}}, "DeleteVectors"
    )


class Api:
    """Answers each call with the next of `answers`: an error to raise, or a status."""

    def __init__(self, answers: list[ClientError | int]) -> None:
        self.answers = answers
        self.calls: list[dict[str, Any]] = []

    def delete_vectors(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(answer, ClientError):
            raise answer
        return {"ResponseMetadata": {"HTTPStatusCode": answer}}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    made = Clock()
    # The module's own `time`, and no other module's.
    monkeypatch.setattr(
        "tests.isolation.test_storage.time",
        SimpleNamespace(monotonic=made.monotonic, sleep=made.sleep),
    )
    return made


def remove(api: Api) -> int:
    return storage_tests._removed_once_the_endpoint_admits_it(api, CONTEXT, "a/2/000000")  # type: ignore[arg-type]


def test_a_removal_that_is_admitted_at_once_is_made_once_and_waits_for_nothing(
    clock: Clock,
) -> None:
    api = Api([200])
    assert remove(api) == 200
    assert clock.slept == []
    assert api.calls == [
        {"vectorBucketName": "made-up-bucket", "indexName": "documents", "keys": ["a/2/000000"]}
    ]


def test_the_endpoint_policys_own_refusal_is_waited_out_and_the_call_made_again(
    clock: Clock,
) -> None:
    api = Api([refusal(BY_THE_ENDPOINT), refusal(BY_THE_ENDPOINT), 200])
    assert remove(api) == 200
    assert clock.slept == [storage_tests.ENDPOINT_ALLOW_EVERY] * 2
    assert len(api.calls) == 3


def test_any_other_refusal_fails_at_once(clock: Clock) -> None:
    """A session policy that does not carry the action is a fault, not a delay."""
    api = Api([refusal(BY_THE_SESSION), 200])
    with pytest.raises(ClientError, match="session policy"):
        remove(api)
    assert clock.slept == [] and len(api.calls) == 1


def test_a_refusal_that_is_still_the_endpoints_at_the_limit_fails(clock: Clock) -> None:
    api = Api([refusal(BY_THE_ENDPOINT)])
    with pytest.raises(ClientError, match=ENDPOINT_POLICY_WORDS):
        remove(api)
    # It asked for the whole of its limit and no longer.
    assert sum(clock.slept) == storage_tests.ENDPOINT_ALLOW_SECONDS
    assert len(api.calls) == len(clock.slept) + 1
    assert (storage_tests.ENDPOINT_ALLOW_SECONDS, storage_tests.ENDPOINT_ALLOW_EVERY) == (
        90.0,
        10.0,
    )
