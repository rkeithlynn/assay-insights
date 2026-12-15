"""The tenant pool's pre-token-generation trigger (assay_api.cognito_pre_token). No AWS calls."""

from __future__ import annotations

import copy
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from assay_api import cognito_pre_token as trigger

TENANT_ID = str(uuid.uuid4())

# The shape of a V2_0 event, trimmed to what the trigger reads.
EVENT: dict[str, Any] = {
    "version": "2",
    "triggerSource": "TokenGeneration_HostedAuth",
    "region": "us-east-1",
    "userPoolId": "us-east-1_Example",
    "userName": "3f1c-user",
    "callerContext": {"awsSdkVersion": "aws-sdk-unknown-unknown", "clientId": "client"},
    "request": {
        "userAttributes": {
            "sub": "3f1c-user",
            "email": "user@example.test",
            "custom:tenant_id": TENANT_ID,
        },
        "groupConfiguration": {"groupsToOverride": ["tenant-admin"]},
        "scopes": ["openid"],
    },
    "response": {"claimsAndScopeOverrideDetails": None},
}


@pytest.fixture(autouse=True)
def nothing_remembered() -> None:
    """Test setup (2026-12-14): the trigger remembers a pool's answer in the running function;
    each test starts as a function that has just started."""
    trigger._pool_answers.clear()


class FakeCognito:
    """Cognito as the trigger reads it: a user's MFA settings (`calls`), and since 2026-12-14
    the pool's own MFA setting (`pool_calls`). `pool` is the pool's `MfaConfiguration`:
    optional unless a test says otherwise, as the tenant pool was when these tests were
    written. `error` fails every call; `pool_error` only the pool's."""

    def __init__(
        self,
        mfa: list[str] | None = None,
        error: Exception | None = None,
        *,
        pool: str | None = "OPTIONAL",
        pool_error: Exception | None = None,
    ) -> None:
        self.mfa = mfa
        self.error = error
        self.pool = pool
        self.pool_error = pool_error
        self.calls: list[dict[str, str]] = []
        self.pool_calls: list[dict[str, str]] = []

    def get_user_pool_mfa_config(self, **kwargs: str) -> dict[str, Any]:
        self.pool_calls.append(kwargs)
        if self.error is not None or self.pool_error is not None:
            raise self.error or self.pool_error  # type: ignore[misc]
        return {} if self.pool is None else {"MfaConfiguration": self.pool}

    def admin_get_user(self, **kwargs: str) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        user: dict[str, Any] = {"Username": kwargs["Username"]}
        if self.mfa is not None:
            user["UserMFASettingList"] = self.mfa
        return user


def run(fake: FakeCognito, monkeypatch: pytest.MonkeyPatch, **changes: Any) -> dict[str, Any]:
    # Each run is a function that has just started: nothing of an earlier pool is remembered.
    trigger._pool_answers.clear()
    monkeypatch.setattr(trigger, "_client", fake)
    event = copy.deepcopy(EVENT)
    event.update(changes)
    return trigger.handler(event, None)


def claims(result: dict[str, Any]) -> dict[str, Any]:
    details = result["response"]["claimsAndScopeOverrideDetails"]
    return dict(details["accessTokenGeneration"]["claimsToAddOrOverride"])


@pytest.mark.parametrize(
    ("mfa", "expected"),
    [(["SOFTWARE_TOKEN_MFA"], True), ([], False), (None, False), (["EMAIL_OTP"], False)],
)
def test_adds_tenant_id_and_mfa(
    monkeypatch: pytest.MonkeyPatch, mfa: list[str] | None, expected: bool
) -> None:
    fake = FakeCognito(mfa=mfa)
    result = run(fake, monkeypatch)
    assert claims(result) == {"tenant_id": TENANT_ID, "mfa": expected}
    assert fake.calls == [{"UserPoolId": "us-east-1_Example", "Username": "3f1c-user"}]


@pytest.mark.parametrize(
    "error",
    [
        ClientError({"Error": {"Code": "TooManyRequestsException"}}, "AdminGetUser"),
        EndpointConnectionError(endpoint_url="https://cognito-idp.us-east-1.amazonaws.com"),
    ],
)
def test_cognito_failure_issues_no_token(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Until 2026-12-14 (`test_cognito_failure_fails_closed_without_blocking_sign_in`): the
    token was issued with `mfa: false`. That sends a user to the portal's set-up screen, and
    a set-up there replaces the authenticator app the user already has. Now a failed lookup
    decides nothing: no token, and the user tries again."""
    with pytest.raises(trigger.TryAgain):
        run(FakeCognito(error=error), monkeypatch)


@pytest.mark.parametrize("value", [None, "", "not-a-uuid", "../other"])
def test_no_token_without_a_valid_tenant_id(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    event = copy.deepcopy(EVENT)
    attributes = event["request"]["userAttributes"]
    if value is None:
        del attributes["custom:tenant_id"]
    else:
        attributes["custom:tenant_id"] = value
    fake = FakeCognito(mfa=["SOFTWARE_TOKEN_MFA"])
    with pytest.raises(trigger.TenantIdMissing):
        run(fake, monkeypatch, request=event["request"])
    assert fake.calls == []


def test_tenant_id_is_normalised() -> None:
    assert trigger.tenant_id_of({"custom:tenant_id": TENANT_ID.upper()}) == TENANT_ID


def test_refuses_v1_events(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="version 2"):
        run(FakeCognito(mfa=[]), monkeypatch, version="1")


def test_ignores_a_group_override_attempt_in_the_event(monkeypatch: pytest.MonkeyPatch) -> None:
    """The trigger only adds claims; it never changes groups or scopes."""
    result = run(FakeCognito(mfa=[]), monkeypatch)
    details = result["response"]["claimsAndScopeOverrideDetails"]
    assert set(details) == {"accessTokenGeneration"}
    assert set(details["accessTokenGeneration"]) == {"claimsToAddOrOverride"}


# --- The pool's own requirement (2026-12-14) -------------------------------------------------
#
# A user who sets up an authenticator app on Cognito's own page, because the pool requires MFA,
# is never listed as having TOTP turned on. Reading the user alone gave such a user
# `mfa: false`, and the portal then had them set up a second authenticator app.

THROTTLED = ClientError({"Error": {"Code": "TooManyRequestsException"}}, "GetUserPoolMfaConfig")


@pytest.mark.parametrize("listed", [None, [], ["SOFTWARE_TOKEN_MFA"], ["EMAIL_OTP"]])
def test_a_session_of_a_pool_that_requires_mfa_passed_mfa_whatever_the_user_lists(
    monkeypatch: pytest.MonkeyPatch, listed: list[str] | None
) -> None:
    fake = FakeCognito(mfa=listed, pool="ON")
    result = run(fake, monkeypatch)
    assert claims(result) == {"tenant_id": TENANT_ID, "mfa": True}
    # The pool is asked, by its ID from the event, and the user is then not read at all.
    assert fake.pool_calls == [{"UserPoolId": "us-east-1_Example"}]
    assert fake.calls == []


@pytest.mark.parametrize("pool", ["OPTIONAL", "OFF", None, "", "on", "On", "REQUIRED", "ON "])
@pytest.mark.parametrize(
    ("listed", "expected"), [(["SOFTWARE_TOKEN_MFA"], True), ([], False), (None, False)]
)
def test_any_other_pool_setting_leaves_it_to_the_users_own_setting(
    monkeypatch: pytest.MonkeyPatch, pool: str | None, listed: list[str] | None, expected: bool
) -> None:
    """Only the exact word Cognito gives for "required" counts: anything else, a setting that
    is missing among them, is a pool that does not require MFA."""
    fake = FakeCognito(mfa=listed, pool=pool)
    assert claims(run(fake, monkeypatch))["mfa"] is expected
    assert len(fake.pool_calls) == 1 and len(fake.calls) == 1


@pytest.mark.parametrize(
    "pool_error",
    [THROTTLED, EndpointConnectionError(endpoint_url="https://cognito-idp.example.test")],
)
@pytest.mark.parametrize(("listed", "expected"), [(["SOFTWARE_TOKEN_MFA"], True), ([], False)])
def test_a_pool_that_cannot_be_read_never_makes_mfa_true_by_itself(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    pool_error: Exception,
    listed: list[str],
    expected: bool,
) -> None:
    """Fail closed: the pool would say "required", and its answer does not arrive. Until
    2026-12-14 the user's own setting then decided (`mfa` true or false, the user read
    once). Now, with nothing remembered, no token is issued and the user is not read:
    `false` would have shown the set-up screen to a user who has an authenticator app."""
    fake = FakeCognito(mfa=listed, pool="ON", pool_error=pool_error)
    with caplog.at_level("ERROR"), pytest.raises(trigger.TryAgain):
        run(fake, monkeypatch)
    assert fake.calls == []
    assert any("GetUserPoolMfaConfig failed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "source",
    [
        "TokenGeneration_HostedAuth",
        "TokenGeneration_Authentication",
        "TokenGeneration_NewPasswordChallenge",
        "TokenGeneration_RefreshTokens",
    ],
)
def test_the_rule_is_the_same_for_every_kind_of_token_generation(
    monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    assert claims(run(FakeCognito(mfa=None, pool="ON"), monkeypatch, triggerSource=source))["mfa"]
    assert not claims(run(FakeCognito(mfa=None), monkeypatch, triggerSource=source))["mfa"]


@pytest.mark.parametrize(
    ("pool", "listed", "basis"),
    [
        ("ON", None, "pool_requires_mfa"),
        ("OPTIONAL", ["SOFTWARE_TOKEN_MFA"], "user_setting"),
        ("OPTIONAL", None, "user_setting"),
    ],
)
def test_the_log_says_which_of_the_two_decided_and_names_nobody(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    pool: str,
    listed: list[str] | None,
    basis: str,
) -> None:
    with caplog.at_level("INFO"):
        run(FakeCognito(mfa=listed, pool=pool), monkeypatch)
    [line] = [r.getMessage() for r in caplog.records if "tenant claims added" in r.getMessage()]
    assert f'"mfa_basis": "{basis}"' in line
    # No user name and no email address: the tenant's ID, two codes and true or false.
    assert "3f1c-user" not in line and "user@example.test" not in line


def test_passed_mfa_asks_the_client_it_is_given() -> None:
    """The isolation run calls the trigger's own rule against a replica pool, with a client
    of its own: nothing of the module's client is used then."""
    given = FakeCognito(mfa=None, pool="ON")
    rule: Any = trigger.passed_mfa  # a stand-in is not the SDK's client type
    assert rule("us-east-1_Replica", "someone", given) == (True, "pool_requires_mfa")
    assert given.pool_calls == [{"UserPoolId": "us-east-1_Replica"}]
    optional = FakeCognito(mfa=["SOFTWARE_TOKEN_MFA"])
    assert rule("us-east-1_Replica", "someone", optional) == (True, "user_setting")
    assert optional.calls == [{"UserPoolId": "us-east-1_Replica", "Username": "someone"}]
    assert rule("us-east-1_Replica", "someone", FakeCognito(mfa=[])) == (
        False,
        "user_setting",
    )


def test_the_trigger_reads_two_things_of_its_own_pool_and_writes_nothing() -> None:
    """Its role's policy, whole: its own log, a user's MFA settings, and the pool's MFA
    setting. Both Cognito actions are read-only and name the one pool."""
    import json

    from assay_infra.auth import trigger_role_policy

    pool = "arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_Example"
    log_group = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/example"
    statements = json.loads(trigger_role_policy(log_group=log_group, user_pool=pool))["Statement"]
    assert statements == [
        {
            "Sid": "Logs",
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": f"{log_group}:*",
        },
        {
            "Sid": "ReadMfaSettings",
            "Effect": "Allow",
            "Action": "cognito-idp:AdminGetUser",
            "Resource": pool,
        },
        {
            "Sid": "ReadPoolMfaRequirement",
            "Effect": "Allow",
            "Action": "cognito-idp:GetUserPoolMfaConfig",
            "Resource": pool,
        },
    ]
    # The two calls the trigger makes are the two its role allows, and no other.
    source = (
        Path(__file__).resolve().parents[2] / "api" / "assay_api" / "cognito_pre_token.py"
    ).read_text(encoding="utf-8")
    called = set(re.findall(r"\)\.([a-z_]+)\(UserPoolId=", source))
    assert called == {"admin_get_user", "get_user_pool_mfa_config"}
