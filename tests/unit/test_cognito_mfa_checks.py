"""The isolation run's MFA checks (owner, 2026-12-13): they pass on a pool that behaves as
the rehearsal requires and fail, by name, on one that does not. Stand-ins for Cognito: no
call leaves the machine."""

from __future__ import annotations

from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests.isolation import cognito_clients as checks


def refused(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "no"}}, "Operation")


class Pool:
    """One user pool with one user: its MFA setting, and whether the user has an
    authenticator app. `move` and `after` are how it departs from Cognito's expected
    behaviour, for the tests that must fail."""

    def __init__(self, *, move: str = "accepts", after: str = "asks_setup") -> None:
        self.mode = "OFF"
        self.enrolled = False
        self.secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.move, self.after = move, after
        self.sessions = 0

    # --- the IAM-signed client ---
    def set_user_pool_mfa_config(self, *, UserPoolId: str, **config: Any) -> dict[str, Any]:
        assert config["SoftwareTokenMfaConfiguration"] == {"Enabled": True}
        wanted = config["MfaConfiguration"]
        if wanted == "ON" and self.move == "refuses":
            raise refused("InvalidParameterException")
        if not (wanted == "ON" and self.move == "ignores"):
            self.mode = wanted
        return {"MfaConfiguration": self.mode}

    def get_user_pool_mfa_config(self, *, UserPoolId: str) -> dict[str, Any]:
        return {
            "MfaConfiguration": self.mode,
            "SoftwareTokenMfaConfiguration": {"Enabled": True},
        }

    def admin_create_user(self, **_: Any) -> dict[str, Any]:
        return {}

    def admin_set_user_password(self, **_: Any) -> dict[str, Any]:
        return {}

    def admin_initiate_auth(self, **request: Any) -> dict[str, Any]:
        assert request["AuthFlow"] == "ADMIN_USER_PASSWORD_AUTH"
        if self.enrolled:
            return {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": "s"}
        if self.mode == "ON":
            if self.after == "refuses_the_user":
                raise refused("NotAuthorizedException")
            if self.after == "lets_the_user_in":
                return {"AuthenticationResult": {"AccessToken": "t"}}
            self.sessions += 1
            return {"ChallengeName": "MFA_SETUP", "Session": f"setup-{self.sessions}"}
        return {"AuthenticationResult": {"AccessToken": "t"}}

    def admin_respond_to_auth_challenge(self, **request: Any) -> dict[str, Any]:
        assert request["ChallengeName"] == "MFA_SETUP" and request["Session"] == "verified"
        if not self.enrolled:
            raise refused("NotAuthorizedException")
        return {"AuthenticationResult": {"AccessToken": "t"}}

    # --- the user's own calls ---
    def associate_software_token(self, *, Session: str) -> dict[str, Any]:
        assert Session.startswith("setup-")
        return {"SecretCode": self.secret, "Session": "associated"}

    def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
        assert Session == "associated"
        if UserCode != checks.totp(self.secret):
            raise refused("CodeMismatchException")
        self.enrolled = True
        return {"Status": "SUCCESS", "Session": "verified"}


@pytest.fixture(autouse=True)
def a_clock_the_tests_move(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test setup (2026-12-14): a move of the MFA mode is read back with a pause between
    reads, up to a limit. Here a pause takes no time and moves the clock."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(checks, "_now", lambda: now[0])
    monkeypatch.setattr("tests.isolation.cognito_clients.time.sleep", sleep)


def rehearse(pool: Pool) -> list[checks.Check]:
    return checks.mfa_rehearsal(
        pool, pool, pool_id="pool", client_id="client", tenant_attribute="custom:tenant_id"
    )


def failing(found: list[checks.Check]) -> list[str]:
    return [f"{c.check}: expected {c.expected}, was {c.outcome}" for c in found if not c.ok]


def test_a_pool_that_moves_in_place_passes_every_check() -> None:
    pool = Pool()
    found = rehearse(pool)
    assert failing(found) == []
    assert [c.check for c in found] == [
        "replica: starts with MFA optional, as the tenant pool was made",
        "replica: with MFA optional, a user without an authenticator app is signed in",
        "replica: the pool moves from optional to required MFA in place",
        "replica: with MFA required, that user is asked to set up an authenticator app",
        "replica: the user sets it up from that challenge and is signed in",
        "replica: at the next sign-in that user is asked for the code",
        "replica: the way back (required to optional) is accepted in place",
    ]
    # It ends as it began: optional.
    assert pool.mode == "OPTIONAL"


@pytest.mark.parametrize(
    ("move", "problem"),
    [
        (
            "refuses",
            "replica: the pool moves from optional to required MFA in place: "
            "expected accepted, was refused:InvalidParameterException",
        ),
        (
            "ignores",
            # Since 2026-12-14 a move is read back until it holds, and a move that never
            # does says which condition never came (it read "reads:OPTIONAL" and no more).
            "replica: the pool moves from optional to required MFA in place: "
            "expected accepted, was reads:OPTIONAL (the pool did not read ON 3 times in a "
            "row within 30 seconds of the move)",
        ),
    ],
)
def test_a_pool_that_cannot_move_in_place_fails_by_name(move: str, problem: str) -> None:
    problems = failing(rehearse(Pool(move=move)))
    assert problems[0] == problem
    # And what follows from it is said too: the user was never asked to set anything up.
    assert (
        "replica: with MFA required, that user is asked to set up an authenticator app: "
        "expected challenge:MFA_SETUP, was signed_in"
    ) in problems


@pytest.mark.parametrize(
    ("after", "outcome"),
    [
        ("refuses_the_user", "refused:NotAuthorizedException"),
        ("lets_the_user_in", "signed_in"),
    ],
)
def test_a_user_who_is_locked_out_or_let_in_without_mfa_fails_by_name(
    after: str, outcome: str
) -> None:
    problems = failing(rehearse(Pool(after=after)))
    assert problems[0] == (
        "replica: with MFA required, that user is asked to set up an authenticator app: "
        f"expected challenge:MFA_SETUP, was {outcome}"
    )
    assert (
        "replica: the user sets it up from that challenge and is signed in: "
        "expected signed_in, was not_offered"
    ) in problems


def test_the_code_is_the_one_an_authenticator_app_shows() -> None:
    # RFC 6238's test secret ("12345678901234567890") and times, SHA-1, as six digits.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert checks.totp(secret, 59) == "287082"
    assert checks.totp(secret, 1111111109) == "081804"
    assert checks.totp(secret, 1234567890) == "005924"
    # A secret as Cognito gives it, without padding, in either case.
    assert checks.totp("gezdgnbvgy3tqojq", 59) == checks.totp("GEZDGNBVGY3TQOJQ", 59)


class Deployed:
    def __init__(self, modes: dict[str, str], extra: dict[str, Any] | None = None) -> None:
        self.modes, self.extra = modes, extra or {}

    def get_user_pool_mfa_config(self, *, UserPoolId: str) -> dict[str, Any]:
        return {
            "MfaConfiguration": self.modes[UserPoolId],
            "SoftwareTokenMfaConfiguration": {"Enabled": True},
            **self.extra,
        }


POOLS = {"tenant": "t-pool", "platform": "p-pool"}


@pytest.mark.parametrize("required", [True, False])
def test_the_deployed_pools_are_as_the_stack_says(required: bool) -> None:
    tenant = "ON" if required else "OPTIONAL"
    found = checks.deployed_mfa(Deployed({"t-pool": tenant, "p-pool": "ON"}), POOLS, required)
    assert failing(found) == [] and len(found) == 4
    # The other setting than the stack says fails, for the tenant pool.
    other = "OPTIONAL" if required else "ON"
    problems = failing(
        checks.deployed_mfa(Deployed({"t-pool": other, "p-pool": "ON"}), POOLS, required)
    )
    assert problems == [f"tenant pool: MFA is as the stack says: expected {tenant}, was {other}"]


def test_a_platform_pool_without_required_mfa_or_a_second_factor_fails() -> None:
    problems = failing(
        checks.deployed_mfa(Deployed({"t-pool": "OPTIONAL", "p-pool": "OPTIONAL"}), POOLS, False)
    )
    assert problems == ["platform pool: MFA is as the stack says: expected ON, was OPTIONAL"]
    with_sms = Deployed({"t-pool": "ON", "p-pool": "ON"}, {"SmsMfaConfiguration": {}})
    assert failing(checks.deployed_mfa(with_sms, POOLS, True)) == [
        f"{kind} pool: the authenticator app is its one MFA factor: "
        "expected authenticator app, was SMS, authenticator app"
        for kind in ("platform", "tenant")
    ]
