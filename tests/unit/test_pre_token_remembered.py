"""The pre-token trigger remembers its pool's answer, and a failed lookup decides nothing
(owner, 2026-12-14; proposed).

`mfa: false` sends a user to the portal's set-up screen, and a set-up there replaces the
authenticator app the user already has. So a lookup that fails may not say `false`, any more
than `true`: with an answer remembered it is used; with none, Cognito issues no token and
the user tries again.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from assay_api import cognito_pre_token as trigger
from tests.unit.test_pre_token import EVENT, TENANT_ID, FakeCognito, claims

THROTTLED = ClientError({"Error": {"Code": "TooManyRequestsException"}}, "GetUserPoolMfaConfig")
UNREACHABLE = EndpointConnectionError(endpoint_url="https://cognito-idp.example.test")
POOL = {"UserPoolId": "us-east-1_Example"}


class Clock:
    def __init__(self) -> None:
        self.now = 500.0


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    trigger._pool_answers.clear()
    moved = Clock()
    monkeypatch.setattr(trigger, "_now", lambda: moved.now)
    return moved


def token(fake: FakeCognito, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """One token generation in the same running function: nothing is cleared."""
    monkeypatch.setattr(trigger, "_client", fake)
    return claims(trigger.handler(copy.deepcopy(EVENT), None))


def test_the_pool_is_asked_once_and_then_remembered_for_five_minutes(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeCognito(mfa=None, pool="ON")
    for seconds in (0, 1, 60, 299):
        clock.now = 500.0 + seconds
        assert token(fake, monkeypatch) == {"tenant_id": TENANT_ID, "mfa": True}
    assert fake.pool_calls == [POOL] and fake.calls == []
    assert trigger.POOL_ANSWER_SECONDS == 300
    # After that it is asked again, and a pool that was changed meanwhile is followed.
    clock.now = 500.0 + 300
    fake.pool = "OPTIONAL"
    assert token(fake, monkeypatch)["mfa"] is False
    assert fake.pool_calls == [POOL, POOL]


def test_a_pool_that_stopped_requiring_mfa_is_followed_within_five_minutes_not_at_once(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The price of remembering, stated: for up to five minutes after a pool's setting is
    changed, a function that was already running answers by the setting as it was."""
    fake = FakeCognito(mfa=[], pool="ON")
    assert token(fake, monkeypatch)["mfa"] is True
    fake.pool = "OPTIONAL"
    clock.now += 200
    assert token(fake, monkeypatch)["mfa"] is True
    clock.now += 100
    assert token(fake, monkeypatch)["mfa"] is False


@pytest.mark.parametrize("error", [THROTTLED, UNREACHABLE])
@pytest.mark.parametrize("listed", [None, [], ["SOFTWARE_TOKEN_MFA"]])
def test_a_failed_lookup_with_nothing_remembered_issues_no_token(
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    listed: list[str] | None,
) -> None:
    """Not `mfa: true` (fail closed), and not `mfa: false` either: that would show the
    set-up screen to a user who has an authenticator app, and a set-up replaces it."""
    fake = FakeCognito(mfa=listed, pool="ON", pool_error=error)
    monkeypatch.setattr(trigger, "_client", fake)
    with caplog.at_level("ERROR"), pytest.raises(trigger.TryAgain) as raised:
        trigger.handler(copy.deepcopy(EVENT), None)
    # What Cognito shows the user who was signing in.
    assert str(raised.value) == "Sign-in could not be completed just now. Please try again."
    # The user was not read: nothing was decided at all.
    assert fake.calls == []
    assert any("nothing is remembered; no token" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("error", [THROTTLED, UNREACHABLE])
@pytest.mark.parametrize("pool", ["ON", "OPTIONAL"])
def test_a_failed_lookup_uses_the_answer_that_is_remembered_however_old(
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    pool: str,
) -> None:
    fake = FakeCognito(mfa=["SOFTWARE_TOKEN_MFA"] if pool == "OPTIONAL" else None, pool=pool)
    first = token(fake, monkeypatch)
    assert first["mfa"] is True
    fake.pool_error = error
    clock.now += 3 * 3600
    with caplog.at_level("ERROR"):
        assert token(fake, monkeypatch) == first
    assert len(fake.pool_calls) == 2
    assert any("the remembered answer is used" in r.getMessage() for r in caplog.records)
    # And once the pool answers again, its answer is the one remembered from then on.
    fake.pool_error = None
    assert token(fake, monkeypatch) == first
    clock.now += 10
    assert token(fake, monkeypatch) == first
    assert len(fake.pool_calls) == 3


@pytest.mark.parametrize("error", [THROTTLED, UNREACHABLE])
def test_a_users_setting_that_cannot_be_read_issues_no_token(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """Asked only where the pool leaves MFA optional. The same danger: `false` would show
    the set-up screen to a user whose authenticator app could not be seen."""
    fake = FakeCognito(mfa=["SOFTWARE_TOKEN_MFA"], pool="OPTIONAL")
    assert token(fake, monkeypatch)["mfa"] is True

    def failing(**kwargs: str) -> dict[str, Any]:
        raise error

    monkeypatch.setattr(fake, "admin_get_user", failing)
    with pytest.raises(trigger.TryAgain):
        trigger.handler(copy.deepcopy(EVENT), None)


def test_a_user_cognito_does_not_know_is_an_answer_not_a_failure(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the isolation run's question to the deployed trigger rests on, for a pool that
    leaves MFA optional: a made-up user has no authenticator app."""
    fake = FakeCognito(mfa=None, pool="OPTIONAL")

    def unknown(**kwargs: str) -> dict[str, Any]:
        raise ClientError({"Error": {"Code": "UserNotFoundException"}}, "AdminGetUser")

    monkeypatch.setattr(fake, "admin_get_user", unknown)
    assert token(fake, monkeypatch) == {"tenant_id": TENANT_ID, "mfa": False}


def test_a_caller_with_its_own_client_is_always_answered_by_the_pool_itself(clock: Clock) -> None:
    """The isolation run changes a replica pool and asks again at once: nothing remembered
    may answer it, and what it asks is not remembered for anyone else."""
    rule: Any = trigger.passed_mfa
    replica = FakeCognito(mfa=None, pool="ON")
    assert rule("us-east-1_Example", "someone", replica) == (True, "pool_requires_mfa")
    replica.pool = "OPTIONAL"
    assert rule("us-east-1_Example", "someone", replica) == (False, "user_setting")
    assert len(replica.pool_calls) == 2
    assert trigger._pool_answers == {}
    # And a failure there is a failure, with the trigger's own memory left out of it.
    trigger._pool_answers["us-east-1_Example"] = (True, clock.now)
    replica.pool_error = THROTTLED
    with pytest.raises(trigger.TryAgain):
        rule("us-east-1_Example", "someone", replica)


def test_one_pools_answer_is_never_another_pools(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeCognito(mfa=None, pool="ON")
    assert token(fake, monkeypatch)["mfa"] is True
    fake.pool = "OPTIONAL"
    monkeypatch.setattr(trigger, "_client", fake)
    other = copy.deepcopy(EVENT)
    other["userPoolId"] = "us-east-1_Other"
    assert claims(trigger.handler(other, None))["mfa"] is False
    assert [c["UserPoolId"] for c in fake.pool_calls] == ["us-east-1_Example", "us-east-1_Other"]
