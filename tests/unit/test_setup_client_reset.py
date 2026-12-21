"""The replica's rehearsal of a set-up after an admin's reset (owner, 2026-12-21; Head B).

The portal's set-up page is also where a user goes after an admin reset their authenticator
app: their own password, then a new app. The rehearsal runs here against the stand-in of the
first rehearsal (`test_cognito_setup_client_checks.Pool`), with a reset added to it. It passes
on that stand-in, and each check fails by name when the one thing it guards is broken.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.isolation import cognito_clients as checks
from tests.unit.test_cognito_setup_client_checks import SLEEP, Pool, refused

LABEL = "replica (set-up client)"


class ResetPool(Pool):
    """The first rehearsal's pool, with the set-up client it left behind and an admin's reset.

    - `keeps_app`: the reset deletes nothing, so the user's old app still answers;
    - `refuses_reset`: Cognito refuses the reset;
    - `lets_in_after`: after a reset the password alone signs the user in;
    - `no_client`: the rehearsal before left no set-up client."""

    def __init__(self, **broken: Any) -> None:
        super().__init__(**broken)
        if not broken.get("no_client"):
            made = self.create_user_pool_client(
                GenerateSecret=False,
                ExplicitAuthFlows=checks.SETUP_FLOWS,
                PreventUserExistenceErrors="ENABLED",
                AuthSessionValidity=3,
                ReadAttributes=[],
                WriteAttributes=[],
            )["UserPoolClient"]
            made["ClientName"] = checks.SETUP_CLIENT_NAME
        self.signed.clear()
        self.resets: list[str] = []

    def list_user_pool_clients(self, *, UserPoolId: str, MaxResults: int) -> dict[str, Any]:
        self.signed.append("list_user_pool_clients")
        return {"UserPoolClients": list(self.clients.values())}

    def admin_delete_software_token(self, *, UserPoolId: str, Username: str) -> dict[str, Any]:
        self.signed.append("admin_delete_software_token")
        if self.broken.get("refuses_reset"):
            raise refused("NotAuthorizedException")
        if not self.broken.get("keeps_app"):
            self.users[Username]["app"] = False
        self.resets.append(Username)
        return {}

    def admin_user_global_sign_out(self, *, UserPoolId: str, Username: str) -> dict[str, Any]:
        self.signed.append("admin_user_global_sign_out")
        return {}

    def _after_password(self, email: str, client_id: str) -> dict[str, Any]:
        if self.broken.get("lets_in_after") and email in self.resets:
            return {"AuthenticationResult": {"AccessToken": "t"}}
        return super()._after_password(email, client_id)


@pytest.fixture(autouse=True)
def no_real_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "MODE_READS_IN_A_ROW", 1)
    monkeypatch.setattr(SLEEP, lambda seconds: None)


def rehearse(pool: ResetPool) -> list[checks.Check]:
    return checks.reset_rehearsal(pool, pool, pool_id="pool", tenant_attribute="custom:tenant_id")


def failing(found: list[checks.Check]) -> list[str]:
    return [
        f"{c.check.removeprefix(f'{LABEL}: ')}: expected {c.expected}, was {c.outcome}"
        for c in found
        if not c.ok
    ]


CHECKS = [
    "the pool requires MFA again, for a reset",
    "an admin's reset of a user's app is accepted",
    "after the reset the user's own password is answered with the set-up challenge",
    "a new app is set up from there, as far as its verified code",
    "and the next sign-in asks for the new app's code",
    "the pool is optional again, after the reset",
]


def test_a_user_whose_app_was_reset_sets_a_new_one_up_with_their_own_password() -> None:
    pool = ResetPool()
    found = rehearse(pool)
    assert [c.check.removeprefix(f"{LABEL}: ") for c in found] == CHECKS
    assert failing(found) == []
    # The pool was required for the rehearsal and is optional again after it.
    assert pool.moves == ["ON", "OPTIONAL"]
    # With the owner's credentials: the fixture and the reset, and no new client.
    assert pool.signed == [
        "set_user_pool_mfa_config",
        "list_user_pool_clients",
        "admin_create_user",
        "admin_delete_software_token",
        "admin_user_global_sign_out",
        "set_user_pool_mfa_config",
    ]
    # Every sign-in call is the public one, and none answers the set-up challenge: the flow
    # stops at the verified code both times, as the page does.
    assert pool.unsigned == [
        "initiate_auth:USER_PASSWORD_AUTH",
        "respond_to_auth_challenge:NEW_PASSWORD_REQUIRED",
        "associate_software_token",
        "verify_software_token",
        "initiate_auth:USER_PASSWORD_AUTH",
        "associate_software_token",
        "verify_software_token",
        "initiate_auth:USER_PASSWORD_AUTH",
    ]


@pytest.mark.parametrize(
    ("broken", "says"),
    [
        (
            {"keeps_app": True},
            [
                "after the reset the user's own password is answered with the set-up challenge: "
                "expected challenge:MFA_SETUP, was challenge:SOFTWARE_TOKEN_MFA",
                "a new app is set up from there, as far as its verified code: expected "
                "verified:SUCCESS, was not_offered",
                "and the next sign-in asks for the new app's code: expected "
                "challenge:SOFTWARE_TOKEN_MFA, was not_offered",
            ],
        ),
        (
            {"lets_in_after": True},
            [
                "after the reset the user's own password is answered with the set-up challenge: "
                "expected challenge:MFA_SETUP, was signed_in",
                "a new app is set up from there, as far as its verified code: expected "
                "verified:SUCCESS, was not_offered",
                "and the next sign-in asks for the new app's code: expected "
                "challenge:SOFTWARE_TOKEN_MFA, was not_offered",
            ],
        ),
        (
            {"refuses_reset": True},
            [
                "an admin's reset of a user's app is accepted: expected allowed, was "
                "NotAuthorizedException",
                "after the reset the user's own password is answered with the set-up challenge: "
                "expected challenge:MFA_SETUP, was not_offered",
                "a new app is set up from there, as far as its verified code: expected "
                "verified:SUCCESS, was not_offered",
                "and the next sign-in asks for the new app's code: expected "
                "challenge:SOFTWARE_TOKEN_MFA, was not_offered",
            ],
        ),
        (
            {"forgets_unfinished": True},
            [
                "and the next sign-in asks for the new app's code: expected "
                "challenge:SOFTWARE_TOKEN_MFA, was challenge:MFA_SETUP",
            ],
        ),
        (
            {"no_client": True},
            [
                "an admin's reset of a user's app is accepted: expected allowed, was no app to "
                "reset (not_offered)",
                "after the reset the user's own password is answered with the set-up challenge: "
                "expected challenge:MFA_SETUP, was not_offered",
                "a new app is set up from there, as far as its verified code: expected "
                "verified:SUCCESS, was not_offered",
                "and the next sign-in asks for the new app's code: expected "
                "challenge:SOFTWARE_TOKEN_MFA, was not_offered",
            ],
        ),
    ],
)
def test_each_check_fails_by_name_when_what_it_guards_is_broken(
    broken: dict[str, Any], says: list[str]
) -> None:
    assert failing(rehearse(ResetPool(**broken))) == says


def test_the_reset_is_the_apis_own_two_calls() -> None:
    """The rehearsal resets as the admin function does (assay_api.cognito_admin.reset_mfa)."""
    root = Path(checks.__file__).resolve().parents[2]
    admin = (root / "api" / "assay_api" / "cognito_admin.py").read_text(encoding="utf-8")
    reset = admin[admin.index("def reset_mfa(") : admin.index("\ndef mfa_status(")]
    source = Path(checks.__file__).read_text(encoding="utf-8")
    rehearsal = source[
        source.index("def reset_rehearsal(") : source.index("\ndef replica_attempt(")
    ]
    for call in ("admin_delete_software_token(", "admin_user_global_sign_out("):
        assert call in reset and rehearsal.count(call) == 1


def test_it_is_the_replicas_last_rehearsal_and_makes_no_client_and_no_loop() -> None:
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("def replica_attempt(") : source.index("\ndef run(")]
    assert body.index("checks += setup_client_rehearsal(") < body.index(
        "checks += reset_rehearsal("
    )
    assert body.index("checks += reset_rehearsal(") < body.index(
        "cognito.delete_user_pool(UserPoolId=pool_id)"
    )
    rehearsal = source[
        source.index("def reset_rehearsal(") : source.index("\ndef replica_attempt(")
    ]
    for never in ("create_user_pool_client(", "update_user_pool", "delete_user_pool", "while "):
        assert never not in rehearsal, never
    # It finds the client by the name the rehearsal before it gave it.
    assert source.count("ClientName=SETUP_CLIENT_NAME,") == 1
    assert 'c.get("ClientName") == SETUP_CLIENT_NAME' in rehearsal
