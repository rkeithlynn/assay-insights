"""The isolation run's checks for a first sign-in outside Cognito's page (owner, 2026-12-20).

The tenant pool goes on requiring MFA, and a new user's authenticator app is to be set up on
a screen of the portal's own, through Cognito's API, on a second app client that allows the
plain password flow and nothing else. Before any deployed pool gets such a client, the
replica pool rehearses it.

Here the rehearsal runs against a stand-in that behaves as AWS's pages say Cognito does,
with no call leaving the machine. It passes on that stand-in, and **each check fails by name
when the stand-in is made to break the one thing it guards**.
"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests.isolation import cognito_clients as checks

ROOT = Path(__file__).resolve().parents[2]
LABEL = "replica (set-up client)"
SLEEP = "tests.isolation.cognito_clients.time.sleep"
PORTAL_CLIENT = "portal-replica-client"
REAL_CLIENT = {"ReadAttributes": ["email", "name"], "WriteAttributes": ["name"]}


def refused(code: str, message: str = "no") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "Operation")


def token_for(client_id: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"client_id": client_id}).encode()).decode()
    return f"header.{payload.rstrip('=')}.signature"


class Pool:
    """One user pool that requires MFA, with a set-up client, as AWS's pages describe it.

    Each switch breaks one thing:
    - `stores_flows`: what the client is stored with, where it should be the password flow;
    - `existence`: what its user-existence setting is stored as;
    - `open_flow`: a programmatic flow it answers with a challenge;
    - `reveals_users`: an unknown email is answered by another error than a wrong password;
    - `lets_in`: a new user is signed in after the new password, with no authenticator app;
    - `portal_token`: its tokens name the portal's client;
    - `no_code`: a user with an app is signed in on the password alone;
    - `any_code`: a wrong code is accepted;
    - `forgets_unfinished`: an app whose code was verified is not registered until the
      challenge is answered;
    - `keeps_temporary`: a temporary password still works after the new one is set;
    - `starts_over`: an abandoned set-up is asked for a new password again;
    - `sessions_last`: a challenge's session never expires;
    - `refuses_client`: the set-up client cannot be made."""

    def __init__(self, **broken: Any) -> None:
        self.broken = broken
        self.mode = "OPTIONAL"
        self.moves: list[str] = []
        self.users: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, tuple[str, float]] = {}
        self.clients: dict[str, dict[str, Any]] = {}
        self.secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.clock = 0.0
        self.signed: list[str] = []
        self.unsigned: list[str] = []

    # --- time: the run's own clock and its one sleep ---
    def now(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def _session(self, kind: str, email: str) -> str:
        session = f"{kind}-{len(self.sessions)}"
        self.sessions[session] = (email, self.clock)
        return session

    def _owner(self, session: str) -> str:
        email, issued = self.sessions[session]
        minutes = next(iter(self.clients.values()))["AuthSessionValidity"]
        if self.clock - issued > minutes * 60 and not self.broken.get("sessions_last"):
            raise refused("NotAuthorizedException", "Invalid session for the user.")
        return email

    # --- the IAM-signed client ---
    def set_user_pool_mfa_config(self, *, UserPoolId: str, **config: Any) -> dict[str, Any]:
        self.signed.append("set_user_pool_mfa_config")
        self.mode = config["MfaConfiguration"]
        self.moves.append(self.mode)
        return {}

    def get_user_pool_mfa_config(self, *, UserPoolId: str) -> dict[str, Any]:
        return {"MfaConfiguration": self.mode}

    def create_user_pool_client(self, **request: Any) -> dict[str, Any]:
        self.signed.append("create_user_pool_client")
        if self.broken.get("refuses_client"):
            raise refused("InvalidParameterException")
        assert request["GenerateSecret"] is False
        client_id = f"set-up-client-{len(self.clients)}"
        self.clients[client_id] = {
            "ClientId": client_id,
            "ExplicitAuthFlows": self.broken.get("stores_flows", request["ExplicitAuthFlows"]),
            "PreventUserExistenceErrors": self.broken.get(
                "existence", request["PreventUserExistenceErrors"]
            ),
            "AuthSessionValidity": request["AuthSessionValidity"],
            "ReadAttributes": request["ReadAttributes"],
            "WriteAttributes": request["WriteAttributes"],
        }
        return {"UserPoolClient": self.clients[client_id]}

    def describe_user_pool_client(self, *, UserPoolId: str, ClientId: str) -> dict[str, Any]:
        return {"UserPoolClient": self.clients[ClientId]}

    def admin_create_user(self, *, Username: str, **request: Any) -> dict[str, Any]:
        self.signed.append("admin_create_user")
        assert request["MessageAction"] == "SUPPRESS"
        self.users[Username] = {
            "temporary": request["TemporaryPassword"],
            "password": None,
            "app": False,
        }
        return {}

    def admin_get_user(self, *, UserPoolId: str, Username: str) -> dict[str, Any]:
        user = self.users[Username]
        status = "FORCE_CHANGE_PASSWORD" if user["password"] is None else "CONFIRMED"
        return {"Username": Username, "UserStatus": status}

    # --- the public calls: no credentials ---
    def _after_password(self, email: str, client_id: str) -> dict[str, Any]:
        user = self.users[email]
        if user["app"] and not self.broken.get("no_code"):
            return {"ChallengeName": "SOFTWARE_TOKEN_MFA", "Session": self._session("code", email)}
        if not user["app"] and not self.broken.get("lets_in"):
            assert self.mode == "ON", "a set-up challenge is asked for only while MFA is required"
            return {"ChallengeName": "MFA_SETUP", "Session": self._session("setup", email)}
        named = PORTAL_CLIENT if self.broken.get("portal_token") else client_id
        return {"AuthenticationResult": {"AccessToken": token_for(named)}}

    def initiate_auth(
        self, *, ClientId: str, AuthFlow: str, AuthParameters: dict[str, str]
    ) -> dict[str, Any]:
        self.unsigned.append(f"initiate_auth:{AuthFlow}")
        if AuthFlow != "USER_PASSWORD_AUTH":
            if AuthFlow == self.broken.get("open_flow"):
                return {"ChallengeName": "PASSWORD_VERIFIER", "Session": "open"}
            raise refused(
                "InvalidParameterException", f"{AuthFlow} flow not enabled for this client"
            )
        email, given = AuthParameters["USERNAME"], AuthParameters["PASSWORD"]
        user = self.users.get(email)
        if user is None:
            if self.broken.get("reveals_users"):
                raise refused("UserNotFoundException", "User does not exist.")
            raise refused("NotAuthorizedException", "Incorrect username or password.")
        still_good = user["password"] is None or self.broken.get("keeps_temporary")
        if user["temporary"] is not None and given == user["temporary"] and still_good:
            session = self._session("password", email)
            return {"ChallengeName": "NEW_PASSWORD_REQUIRED", "Session": session}
        if user["password"] is None or given != user["password"]:
            raise refused("NotAuthorizedException", "Incorrect username or password.")
        if self.broken.get("starts_over") and not user["app"]:
            session = self._session("password", email)
            return {"ChallengeName": "NEW_PASSWORD_REQUIRED", "Session": session}
        return self._after_password(email, ClientId)

    def respond_to_auth_challenge(
        self, *, ClientId: str, ChallengeName: str, Session: str, ChallengeResponses: dict[str, str]
    ) -> dict[str, Any]:
        self.unsigned.append(f"respond_to_auth_challenge:{ChallengeName}")
        email = self._owner(Session)
        assert ChallengeResponses["USERNAME"] == email
        user = self.users[email]
        if ChallengeName == "NEW_PASSWORD_REQUIRED":
            assert Session.startswith("password-")
            user["password"] = ChallengeResponses["NEW_PASSWORD"]
            return self._after_password(email, ClientId)
        if ChallengeName == "SOFTWARE_TOKEN_MFA":
            assert Session.startswith("code-")
            given = ChallengeResponses["SOFTWARE_TOKEN_MFA_CODE"]
            if given != checks.totp(self.secret) and not self.broken.get("any_code"):
                raise refused("CodeMismatchException")
            return {"AuthenticationResult": {"AccessToken": token_for(ClientId)}}
        assert ChallengeName == "MFA_SETUP" and Session.startswith("verified-")
        user["app"] = True
        named = PORTAL_CLIENT if self.broken.get("portal_token") else ClientId
        return {"AuthenticationResult": {"AccessToken": token_for(named)}}

    def associate_software_token(self, *, Session: str) -> dict[str, Any]:
        self.unsigned.append("associate_software_token")
        assert Session.startswith("setup-")
        email = self._owner(Session)
        return {"SecretCode": self.secret, "Session": self._session("associated", email)}

    def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
        self.unsigned.append("verify_software_token")
        assert Session.startswith("associated-")
        email = self._owner(Session)
        if UserCode != checks.totp(self.secret):
            raise refused("CodeMismatchException")
        if not self.broken.get("forgets_unfinished"):
            self.users[email]["app"] = True
        return {"Status": "SUCCESS", "Session": self._session("verified", email)}


@pytest.fixture(autouse=True)
def no_real_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """The mode moves read back at once, and nothing sleeps unless a test hands in a clock."""
    monkeypatch.setattr(checks, "MODE_READS_IN_A_ROW", 1)
    monkeypatch.setattr(SLEEP, lambda seconds: None)


def rehearse(
    pool: Pool, monkeypatch: pytest.MonkeyPatch, *, session_expiry: bool = False
) -> list[checks.Check]:
    monkeypatch.setattr(checks, "_now", pool.now)
    monkeypatch.setattr(SLEEP, pool.sleep)
    return checks.setup_client_rehearsal(
        pool,
        pool,
        pool_id="pool",
        portal_client_id=PORTAL_CLIENT,
        real_client=REAL_CLIENT,
        tenant_attribute="custom:tenant_id",
        session_expiry=session_expiry,
    )


def failing(found: list[checks.Check]) -> list[str]:
    return [c.check.removeprefix(f"{LABEL}: ") for c in found if not c.ok]


EVERY_RUN = [
    "the pool requires MFA",
    "it allows the plain password flow and nothing else, with user-existence errors prevented",
    "programmatic sign-in with USER_SRP_AUTH",
    "programmatic sign-in with CUSTOM_AUTH",
    "programmatic sign-in with USER_AUTH",
    "an unknown email and a wrong password are answered alike",
    "a new user's temporary password is answered with the new-password challenge",
    "then, with no token, the set-up challenge",
    "the app is set up from the challenge's session and the user is signed in",
    "the token names the set-up client, which the API's verifier does not accept",
    "a user with an app is asked for its code, and given no token without it",
    "a wrong code is refused",
    "the code is verified, and the flow stops there with no token issued",
    "the app is registered all the same: the next sign-in asks for its code",
    "and that user's new password stands",
    "after an abandoned set-up the temporary password is no longer accepted",
    "and the new password resumes at the set-up challenge",
    "from which the set-up is finished",
    "the pool is optional again",
]
ONLY_WITH_THE_WAIT = [
    "a set-up challenge older than the client's 3 minutes is refused",
    "and that user starts again at the set-up challenge and finishes",
]


def test_on_a_pool_that_behaves_as_documented_every_check_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool()
    found = rehearse(pool, monkeypatch)
    assert [c.check.removeprefix(f"{LABEL}: ") for c in found] == EVERY_RUN
    assert len(found) == 19 and failing(found) == []
    # The replica is moved to required for the rehearsal and ends optional, as it began.
    assert pool.moves == ["ON", "OPTIONAL"]


def test_the_replica_alone_also_waits_out_a_session_and_checks_two_things_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool()
    found = rehearse(pool, monkeypatch, session_expiry=True)
    names = [c.check.removeprefix(f"{LABEL}: ") for c in found]
    assert names == [*EVERY_RUN[:-1], *ONLY_WITH_THE_WAIT, EVERY_RUN[-1]]
    assert len(found) == 21 and failing(found) == []
    # One wait, of the client's session time and its margin, and it is said beside the check.
    waited = checks.SETUP_SESSION_MINUTES * 60 + checks.SETUP_EXPIRY_MARGIN_SECONDS
    assert pool.clock == waited == 200.0
    [expired] = [c for c in found if c.check.endswith(ONLY_WITH_THE_WAIT[0])]
    assert expired.note == "waited 200 seconds"


def test_every_sign_in_call_is_the_public_one_and_only_the_fixture_is_made_with_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool()
    rehearse(pool, monkeypatch)
    assert set(pool.signed) == {
        "set_user_pool_mfa_config",
        "create_user_pool_client",
        "admin_create_user",
    }
    assert {call.split(":")[0] for call in pool.unsigned} == {
        "initiate_auth",
        "respond_to_auth_challenge",
        "associate_software_token",
        "verify_software_token",
    }
    # The password flow, and each of the three others once, for a user that does not exist.
    flows = [call.split(":")[1] for call in pool.unsigned if call.startswith("initiate_auth")]
    assert set(flows) == {"USER_PASSWORD_AUTH", *checks.OTHER_FLOWS}
    assert [flows.count(flow) for flow in checks.OTHER_FLOWS] == [1, 1, 1]


def test_the_set_up_client_is_asked_for_as_the_owner_decided(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool()
    rehearse(pool, monkeypatch)
    [client] = pool.clients.values()
    assert client["ExplicitAuthFlows"] == ["ALLOW_USER_PASSWORD_AUTH"] == checks.SETUP_FLOWS
    assert client["PreventUserExistenceErrors"] == "ENABLED"
    assert client["AuthSessionValidity"] == 3
    # No more than the portal's own client may read or write.
    assert (client["ReadAttributes"], client["WriteAttributes"]) == (["email", "name"], ["name"])


@pytest.mark.parametrize(
    ("broken", "fails"),
    [
        (
            {"stores_flows": ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_USER_SRP_AUTH"]},
            [EVERY_RUN[1]],
        ),
        ({"stores_flows": ["ALLOW_USER_SRP_AUTH"]}, [EVERY_RUN[1]]),
        ({"existence": "LEGACY"}, [EVERY_RUN[1]]),
        ({"open_flow": "USER_SRP_AUTH"}, [EVERY_RUN[2]]),
        ({"open_flow": "CUSTOM_AUTH"}, [EVERY_RUN[3]]),
        ({"open_flow": "USER_AUTH"}, [EVERY_RUN[4]]),
        ({"reveals_users": True}, [EVERY_RUN[5]]),
        ({"portal_token": True}, [EVERY_RUN[9]]),
        ({"any_code": True}, [EVERY_RUN[11]]),
        ({"forgets_unfinished": True}, [EVERY_RUN[13]]),
        ({"keeps_temporary": True}, [EVERY_RUN[15]]),
    ],
)
def test_each_check_fails_by_name_when_the_one_thing_it_guards_is_broken(
    broken: dict[str, Any], fails: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert failing(rehearse(Pool(**broken), monkeypatch)) == fails


def test_a_pool_that_signs_a_new_user_in_with_no_app_fails_the_set_up_challenge_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pool's own rule broken: every check that needs the set-up challenge says so."""
    found = rehearse(Pool(lets_in=True), monkeypatch)
    wrong = {c.check.removeprefix(f"{LABEL}: "): c.outcome for c in found if not c.ok}
    assert wrong[EVERY_RUN[7]] == "signed_in"
    assert wrong[EVERY_RUN[8]] == checks.NOT_OFFERED
    assert wrong[EVERY_RUN[16]] == "signed_in"
    # Nothing that depends on a challenge that never came is reported as passed.
    assert EVERY_RUN[10] in wrong and EVERY_RUN[12] in wrong


def test_a_pool_that_asks_no_code_of_a_user_with_an_app_fails_the_rule_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = rehearse(Pool(no_code=True), monkeypatch)
    wrong = {c.check.removeprefix(f"{LABEL}: "): c.outcome for c in found if not c.ok}
    assert wrong[EVERY_RUN[10]] == "signed_in"
    assert wrong[EVERY_RUN[11]] == checks.NOT_OFFERED
    assert wrong[EVERY_RUN[13]] == "signed_in"


def test_an_abandoned_set_up_that_starts_over_fails_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = rehearse(Pool(starts_over=True), monkeypatch)
    wrong = {c.check.removeprefix(f"{LABEL}: "): c.outcome for c in found if not c.ok}
    assert wrong[EVERY_RUN[16]] == "challenge:NEW_PASSWORD_REQUIRED"
    assert wrong[EVERY_RUN[17]] == checks.NOT_OFFERED


def test_a_session_that_never_expires_fails_the_first_of_the_two_waited_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = rehearse(Pool(sessions_last=True), monkeypatch, session_expiry=True)
    assert failing(found) == [ONLY_WITH_THE_WAIT[0]]
    [expired] = [c for c in found if not c.ok]
    assert (expired.expected, expired.outcome) == ("NotAuthorizedException", checks.ALLOWED)


def test_a_client_cognito_will_not_make_fails_by_name_and_the_replica_still_ends_optional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool(refuses_client=True)
    found = rehearse(pool, monkeypatch)
    assert [(c.check.removeprefix(f"{LABEL}: "), c.outcome) for c in found] == [
        ("the pool requires MFA", "accepted"),
        ("it is made with the plain password flow alone", "refused:InvalidParameterException"),
        ("the pool is optional again", "accepted"),
    ]
    assert pool.moves == ["ON", "OPTIONAL"] and pool.unsigned == []


# --- The helpers ------------------------------------------------------------------------------


def test_a_wrong_code_is_never_the_apps_code_now_or_in_the_windows_beside_it() -> None:
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    wrong = checks._wrong_code(secret)
    assert len(wrong) == 6 and wrong.isdigit()
    now = time.time()
    assert wrong not in {checks.totp(secret, now + shift) for shift in (-30, 0, 30)}


def test_which_client_a_token_names_is_read_from_its_claim_and_nothing_else_is_trusted() -> None:
    assert checks._token_client({"AuthenticationResult": {"AccessToken": token_for("c1")}}) == "c1"
    not_tokens: tuple[dict[str, Any], ...] = (
        {},
        {"AuthenticationResult": {}},
        {"AuthenticationResult": {"AccessToken": "one.part"}},
        {"AuthenticationResult": {"AccessToken": "a.!!!not-base64!!!.c"}},
        {"AuthenticationResult": {"AccessToken": token_for("c1").replace(".", "", 1)}},
    )
    for not_a_token in not_tokens:
        assert checks._token_client(not_a_token) is None
    listed = base64.urlsafe_b64encode(json.dumps(["client_id"]).encode()).decode()
    assert checks._token_client({"AuthenticationResult": {"AccessToken": f"a.{listed}.c"}}) is None


def test_a_set_up_refused_at_either_call_names_that_call() -> None:
    class Refusing:
        def __init__(self, at: str) -> None:
            self.at = at

        def associate_software_token(self, *, Session: str) -> dict[str, Any]:
            if self.at == "associate":
                raise refused("NotAuthorizedException")
            return {"SecretCode": "GEZDGNBVGY3TQOJQ", "Session": "associated"}

        def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
            raise refused("CodeMismatchException")

    assert checks._verify_app(Refusing("associate"), "setup") == (
        "refused:NotAuthorizedException at AssociateSoftwareToken",
        "",
        "",
    )
    assert checks._verify_app(Refusing("verify"), "setup") == (
        "refused:CodeMismatchException at VerifySoftwareToken",
        "",
        "",
    )


# --- Where the run makes them, and what it leaves alone ----------------------------------------


def test_the_rehearsal_is_the_replicas_last_and_nothing_deployed_gets_such_a_client() -> None:
    """Read from the source: `replica_attempt` needs Cognito itself."""
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("def replica_attempt(") : source.index("\ndef run(")]
    assert body.index("checks += invited_user_rehearsal(") < body.index(
        "checks += setup_client_rehearsal("
    )
    assert body.index("checks += setup_client_rehearsal(") < body.index(
        "cognito.delete_user_pool(UserPoolId=pool_id)"
    )
    # The rehearsal is called in one place, and only for the replica's own pool.
    assert source.count("setup_client_rehearsal(") == 2
    rehearsal = source[
        source.index("def setup_client_rehearsal(") : source.index("\ndef deployed_trigger(")
    ]
    # Its one client is made in the pool it is handed; it changes and deletes none.
    assert rehearsal.count("create_user_pool_client(") == 1
    for never in ("update_user_pool_client(", "delete_user_pool_client(", "update_user_pool("):
        assert never not in rehearsal
    # No retry of a call anywhere: its wait is one sleep, and the module's loops are still
    # the two named waits.
    assert "while " not in rehearsal and rehearsal.count("time.sleep(") == 1


def test_only_the_set_up_client_allows_the_password_flow() -> None:
    """Until Head B (owner, 2026-12-21) the program gave no client this flow. Now it is
    named once, in one file, as the set-up client's flows; neither portal client's list
    has it, and the run still requires both portal clients to refuse it."""
    named = {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8").count(
            "ALLOW_USER_PASSWORD_AUTH"
        )
        for path in sorted((ROOT / "infra").rglob("*.py"))
        if ".venv" not in path.parts
    }
    assert {k: v for k, v in named.items() if v} == {"infra/assay_infra/auth.py": 1}
    from assay_infra import auth

    assert auth.SETUP_FLOWS == ("ALLOW_USER_PASSWORD_AUTH",)
    for flows in (auth.ROTATED_FLOWS, auth.UNROTATED_FLOWS):
        assert "ALLOW_USER_PASSWORD_AUTH" not in flows
    assert "USER_PASSWORD_AUTH" in checks.PROGRAMMATIC_FLOWS


def test_only_the_replica_alone_waits_out_a_session() -> None:
    script = (ROOT / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    assert script.count("session_expiry=True") == 1
    alone = script[script.index("def run_replica_only(") : script.index("def report_cognito(")]
    assert "session_expiry=True" in alone
    source = Path(checks.__file__).read_text(encoding="utf-8")
    # The full run, which every wake makes, never asks for it.
    whole = source[source.index("\ndef run(") :]
    assert "session_expiry" not in whole
