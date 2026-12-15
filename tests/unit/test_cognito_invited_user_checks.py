"""The isolation run's checks for a newly invited user (owner, 2026-12-14).

On the day the tenant pool began to require MFA, a newly invited user was asked to set up an
authenticator app twice: once on Cognito's own page, and once more by the portal, because
the pre-token trigger read the user as having no MFA. The replica's seven MFA checks had
passed: they ask Cognito alone.

These checks ask Cognito and the trigger's own rule together. Here they run against a
stand-in that behaves as Cognito was seen to behave, with no call leaving the machine: they
pass with the trigger's rule as it is now, and **fail by name with the rule as it was**.
"""

from __future__ import annotations

import io
import json
import logging
from typing import Any

import pytest
from botocore.exceptions import ClientError

from assay_api import claims, cognito_pre_token
from tests.isolation import cognito_clients as checks


def refused(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "no"}}, "Operation")


class Cognito:
    """One user pool as Cognito was seen to behave on 2026-12-14 (CloudTrail, and
    `AdminGetUser` on both deployed pools):

    - a pool that requires MFA has a new user set a password, then set up an authenticator
      app, in one sign-in;
    - **an authenticator app set up from that challenge is not listed among the user's MFA
      settings**: only `SetUserMFAPreference` lists it, and it is refused to a user with no
      authenticator app.

    `lets_in`: a pool that signs the invited user in with no authenticator app.
    `self_service`: a pool that lets any user turn the setting on for themselves."""

    def __init__(self, *, lets_in: bool = False, self_service: bool = False) -> None:
        self.mode = "OPTIONAL"
        self.lets_in, self.self_service = lets_in, self_service
        self.users: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, str] = {}
        self.secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

    def _session(self, kind: str, email: str) -> str:
        session = f"{kind}-{len(self.sessions)}"
        self.sessions[session] = email
        return session

    # --- the IAM-signed client ---
    def set_user_pool_mfa_config(self, *, UserPoolId: str, **config: Any) -> dict[str, Any]:
        self.mode = config["MfaConfiguration"]
        return {"MfaConfiguration": self.mode}

    def get_user_pool_mfa_config(self, *, UserPoolId: str) -> dict[str, Any]:
        return {"MfaConfiguration": self.mode}

    def admin_create_user(self, *, Username: str, **request: Any) -> dict[str, Any]:
        assert request["MessageAction"] == "SUPPRESS"
        self.users[Username] = {
            "temporary": request.get("TemporaryPassword"),
            "password": None,
            "app": False,
            "listed": False,
        }
        return {}

    def admin_set_user_password(self, *, Username: str, Password: str, **_: Any) -> dict[str, Any]:
        self.users[Username].update(password=Password, temporary=None)
        return {}

    def _after_password(self, email: str) -> dict[str, Any]:
        user = self.users[email]
        if user["listed"] or (user["app"] and self.mode == "ON"):
            return {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": self._session("code", email)}
        if self.mode == "ON" and not self.lets_in:
            return {"ChallengeName": "MFA_SETUP", "Session": self._session("setup", email)}
        return {"AuthenticationResult": {"AccessToken": f"token-of:{email}"}}

    def admin_initiate_auth(self, *, AuthParameters: dict[str, str], **_: Any) -> dict[str, Any]:
        email, given = AuthParameters["USERNAME"], AuthParameters["PASSWORD"]
        user = self.users[email]
        if user["temporary"] is not None and given == user["temporary"]:
            session = self._session("password", email)
            return {"ChallengeName": "NEW_PASSWORD_REQUIRED", "Session": session}
        if user["password"] is None or given != user["password"]:
            raise refused("NotAuthorizedException")
        return self._after_password(email)

    def admin_respond_to_auth_challenge(
        self, *, ChallengeName: str, Session: str, ChallengeResponses: dict[str, str], **_: Any
    ) -> dict[str, Any]:
        email = self.sessions[Session]
        assert ChallengeResponses["USERNAME"] == email
        user = self.users[email]
        if ChallengeName == "NEW_PASSWORD_REQUIRED":
            assert Session.startswith("password-")
            user.update(password=ChallengeResponses["NEW_PASSWORD"], temporary=None)
            return self._after_password(email)
        assert ChallengeName == "MFA_SETUP" and Session.startswith("verified-")
        return {"AuthenticationResult": {"AccessToken": f"token-of:{email}"}}

    def admin_get_user(self, *, UserPoolId: str, Username: str) -> dict[str, Any]:
        user: dict[str, Any] = {"Username": Username}
        if self.users[Username]["listed"]:
            user["UserMFASettingList"] = ["SOFTWARE_TOKEN_MFA"]
        return user

    # --- the user's own calls ---
    def associate_software_token(self, *, Session: str) -> dict[str, Any]:
        assert Session.startswith("setup-")
        session = self._session("associated", self.sessions[Session])
        return {"SecretCode": self.secret, "Session": session}

    def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
        assert Session.startswith("associated-")
        if UserCode != checks.totp(self.secret):
            raise refused("CodeMismatchException")
        email = self.sessions[Session]
        # Set up, and not listed: what Cognito does for a set-up made from its challenge.
        self.users[email]["app"] = True
        return {"Status": "SUCCESS", "Session": self._session("verified", email)}

    def set_user_mfa_preference(self, *, AccessToken: str, **settings: Any) -> dict[str, Any]:
        assert settings == {"SoftwareTokenMfaSettings": {"Enabled": True, "PreferredMfa": True}}
        user = self.users[AccessToken.removeprefix("token-of:")]
        if not user["app"] and not self.self_service:
            raise refused("InvalidParameterException")
        user["listed"] = True
        return {}


@pytest.fixture(autouse=True)
def nothing_remembered() -> None:
    """Test setup: each test starts as a trigger that has just started."""
    cognito_pre_token._pool_answers.clear()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """A move of the MFA mode is read back with a pause between reads: none here."""
    monkeypatch.setattr("tests.isolation.cognito_clients.time.sleep", lambda seconds: None)


def rule_as_it_was(pool_id: str, username: str, client: Any) -> tuple[bool, str]:
    """The trigger's rule until 2026-12-14: the user's own MFA settings, and nothing else."""
    return cognito_pre_token.has_totp(pool_id, username, client), "user_setting"


def rehearse(pool: Cognito, rule: checks.Rule = cognito_pre_token.passed_mfa) -> list[checks.Check]:
    return checks.invited_user_rehearsal(
        pool,
        pool,
        pool_id="pool",
        client_id="client",
        tenant_attribute="custom:tenant_id",
        rule=rule,
    )


def failing(found: list[checks.Check]) -> list[str]:
    return [f"{c.check}: expected {c.expected}, was {c.outcome}" for c in found if not c.ok]


SAYS_PASSED = "replica: the pre-token trigger's rule says that user's session passed MFA"


def test_with_the_triggers_rule_as_it_is_every_check_passes() -> None:
    pool = Cognito()
    found = rehearse(pool)
    assert failing(found) == []
    assert [c.check for c in found] == [
        "replica (invited user): the pool requires MFA",
        "replica: a newly invited user is first asked for a new password",
        "replica: then, in the same sign-in, to set up an authenticator app",
        "replica: the invited user sets it up once and is signed in",
        SAYS_PASSED,
        "replica (invited user): the pool is optional again",
        "replica: with MFA optional, the rule says a user without an authenticator app "
        "did not pass MFA",
        "replica: that user cannot make the rule say otherwise by turning the setting "
        "on for themselves",
    ]
    # It ends as it began, and the invited user set up exactly one authenticator app, which
    # Cognito does not list: the fact the trigger's rule has to live with.
    assert pool.mode == "OPTIONAL"
    [invited] = [u for email, u in pool.users.items() if email.startswith("invited-")]
    assert invited["app"] is True and invited["listed"] is False


def test_with_the_triggers_rule_as_it_was_the_check_fails_by_name() -> None:
    """The check that would have caught it: the same pool, the same user, and the rule that
    read only the user's own settings."""
    assert failing(rehearse(Cognito(), rule_as_it_was)) == [
        f"{SAYS_PASSED}: expected passed_mfa, was no_mfa"
    ]


def test_a_pool_that_lets_the_invited_user_in_with_no_authenticator_app_fails_by_name() -> None:
    problems = failing(rehearse(Cognito(lets_in=True)))
    assert problems == [
        "replica: then, in the same sign-in, to set up an authenticator app: "
        "expected challenge:MFA_SETUP, was signed_in",
        "replica: the invited user sets it up once and is signed in: "
        "expected signed_in, was not_offered",
        # Since 2026-12-14 (owner): with no sign-in that came out of the set-up there is no
        # session to judge, so the rule's check fails too and says why.
        f"{SAYS_PASSED}: expected passed_mfa, was not_judged: the set-up did not end in a "
        "sign-in (not_offered)",
    ]


def test_a_user_who_could_turn_the_setting_on_for_themselves_fails_the_last_check() -> None:
    """The backstop rests on this: with the pool optional, the rule trusts the user's listed
    setting, so Cognito must refuse to list one for a user with no authenticator app."""
    problems = failing(rehearse(Cognito(self_service=True)))
    assert problems == [
        "replica: that user cannot make the rule say otherwise by turning the setting "
        "on for themselves: expected no_mfa, was passed_mfa"
    ]


def test_the_rule_the_run_uses_is_the_triggers_own_and_the_logger_is_left_alone() -> None:
    root = logging.getLogger()
    before = root.level
    root.setLevel(logging.WARNING)
    try:
        assert checks.trigger_rule() is cognito_pre_token.passed_mfa
        assert root.level == logging.WARNING
    finally:
        root.setLevel(before)
    # The claim's name is written once more in the isolation module, which the isolation
    # Lambda's image also holds without the API's code: the two must be the same word.
    assert checks.MFA_CLAIM == claims.MFA_CLAIM


def test_the_isolation_module_does_not_import_the_api_at_its_top() -> None:
    """The isolation Lambda's image has this module and no API code."""
    from pathlib import Path

    source = Path(checks.__file__).read_text(encoding="utf-8")
    top = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not [line for line in top if "assay_api" in line]
    assert "        from assay_api import cognito_pre_token" in source


# --- The deployed trigger, asked directly ----------------------------------------------------


class Lambda:
    """The Lambda API's `invoke`, answering as the trigger would (or not)."""

    def __init__(self, answer: Any = None, *, error: str | None = None, raises: bool = False):
        self.answer, self.error, self.raises = answer, error, raises
        self.events: list[dict[str, Any]] = []
        self.functions: list[str] = []

    def invoke(self, *, FunctionName: str, Payload: bytes) -> dict[str, Any]:
        self.functions.append(FunctionName)
        self.events.append(json.loads(Payload))
        if self.raises:
            raise refused("AccessDeniedException")
        result: dict[str, Any] = {"Payload": io.BytesIO(json.dumps(self.answer).encode())}
        if self.error:
            result["FunctionError"] = self.error
        return result


def says(mfa: object) -> dict[str, Any]:
    added = {"tenant_id": "t", "mfa": mfa}
    return {
        "response": {
            "claimsAndScopeOverrideDetails": {
                "accessTokenGeneration": {"claimsToAddOrOverride": added}
            }
        }
    }


def ask(fake: Lambda, required: bool) -> checks.Check:
    [check] = checks.deployed_trigger(
        fake,
        function_name="the-trigger",
        tenant_pool="us-east-1_Example",
        region="us-east-1",
        tenant_required=required,
    )
    return check


@pytest.mark.parametrize(
    ("required", "mfa", "ok"),
    [(True, True, True), (True, False, False), (False, False, True), (False, True, False)],
)
def test_the_deployed_triggers_answer_must_be_what_the_pool_requires(
    required: bool, mfa: bool, ok: bool
) -> None:
    fake = Lambda(says(mfa))
    check = ask(fake, required)
    assert (
        check.check == "deployed: the pre-token trigger's answer for a session of the tenant pool"
    )
    assert check.expected == ("mfa:true" if required else "mfa:false")
    assert check.outcome == ("mfa:true" if mfa else "mfa:false")
    assert check.ok is ok
    # One question, to the function named, about the deployed tenant pool; for a user and a
    # tenant that exist nowhere, and marked as no sign-in.
    assert fake.functions == ["the-trigger"]
    [event] = fake.events
    assert event["version"] == "2" and event["userPoolId"] == "us-east-1_Example"
    assert event["triggerSource"] == "IsolationRun_NoSignIn"
    assert event["userName"].startswith("isolation-")
    assert set(event["request"]["userAttributes"]) == {"custom:tenant_id"}


def test_the_event_the_run_sends_is_one_the_trigger_accepts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real handler is given the very event, with a stand-in for Cognito: it answers in
    the shape the check reads, for a pool that requires MFA and for one that does not."""

    class Pool:
        def __init__(self, mode: str) -> None:
            self.mode = mode

        def get_user_pool_mfa_config(self, **_: str) -> dict[str, Any]:
            return {"MfaConfiguration": self.mode}

        def admin_get_user(self, **_: str) -> dict[str, Any]:
            raise refused("UserNotFoundException")

    class Trigger(Lambda):
        def invoke(self, *, FunctionName: str, Payload: bytes) -> dict[str, Any]:
            self.answer = cognito_pre_token.handler(json.loads(Payload), None)
            return super().invoke(FunctionName=FunctionName, Payload=Payload)

    for mode, required in (("ON", True), ("OPTIONAL", False)):
        cognito_pre_token._pool_answers.clear()  # another pool: a function just started
        monkeypatch.setattr(cognito_pre_token, "_client", Pool(mode))
        assert ask(Trigger(), required).ok, mode
        # And the wrong way round fails: the check is not satisfied by any answer.
        assert not ask(Trigger(), not required).ok, mode


@pytest.mark.parametrize(
    ("fake", "outcome"),
    [
        (Lambda({"errorMessage": "boom"}, error="Unhandled"), "the trigger raised an error"),
        (Lambda(raises=True), "not invoked:AccessDeniedException"),
        (Lambda({"response": {}}), "an answer that is not the trigger's"),
        (Lambda("not an object"), "an answer that is not the trigger's"),
        (Lambda(says(None)), "mfa:null"),
        (Lambda(says("true")), 'mfa:"true"'),
    ],
)
def test_anything_but_the_triggers_own_true_or_false_fails(fake: Lambda, outcome: str) -> None:
    for required in (True, False):
        check = ask(fake, required)
        assert check.outcome == outcome and not check.ok


def test_the_run_asks_the_deployed_trigger_only_when_it_is_told_its_name() -> None:
    """`run` is handed the function's name by the script (stack output
    `pre_token_function_name`); the script hands it over."""
    from pathlib import Path

    root = Path(checks.__file__).resolve().parents[2]
    script = (root / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    assert (
        'pre_token_function=pulumi("stack", "output", "pre_token_function_name", stack=stack)'
        in script
    )
    source = Path(checks.__file__).read_text(encoding="utf-8")
    assert "    if pre_token_function:\n        checks += deployed_trigger(" in source
    program = (root / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert 'pulumi.export("pre_token_function_name", auth.pre_token.function.name)' in program
