"""The tenant pool's set-up client, its invitation and its checks (owner, 2026-12-21; Head B).

A new tenant user sets up on the portal's own page, so that the authenticator entry is named
"Assay Insights" with their email. The page uses a second app client of the tenant pool, which
allows the plain password flow and nothing else. Held here:

- what the program gives that client, and that the platform pool has none;
- the tenant pool's invitation, word for word, and that the platform pool's is as it was;
- the isolation run's checks for the deployed client, each failing by name when the one
  thing it guards is broken;
- that the three places that must agree do (the program, the portal, the isolation run).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pulumi
import pytest
from botocore.exceptions import ClientError

from assay_infra import auth as auth_module
from assay_infra import invitation
from assay_infra.config import AuthConfig
from assay_infra.edge import portal_config
from tests.isolation import cognito_clients as checks
from tests.unit.conftest import SIGN_IN, after_settled, registered
from tests.unit.test_cognito_invited_user_checks import failing
from tests.unit.test_infra_auth_api import DNS, _auth_only, _one

ROOT = Path(__file__).resolve().parents[2]
CLIENT = "aws:cognito/userPoolClient:UserPoolClient"
URL = "https://portal.example.test/"


# --- The program ------------------------------------------------------------------------------


@pulumi.runtime.test
def test_the_tenant_pool_has_a_set_up_client_and_the_platform_pool_has_none() -> Any:
    auth = _auth_only("sc1", AuthConfig(tenant_mfa_required=True))

    def check(_: list[Any]) -> None:
        setup = _one(CLIENT, "sc1-auth-tenant-setup-client")
        portal = _one(CLIENT, "sc1-auth-tenant-client")
        # The plain password flow and no other; an unknown email is answered as a wrong
        # password; a challenge's session lasts the longest Cognito allows.
        assert setup["explicitAuthFlows"] == ["ALLOW_USER_PASSWORD_AUTH"]
        assert setup["preventUserExistenceErrors"] == "ENABLED"
        assert setup["authSessionValidity"] == 15
        assert setup["generateSecret"] is False
        # Managed login cannot use it: no OAuth flow, no address to come back to.
        assert setup["allowedOauthFlowsUserPoolClient"] is False
        for absent in ("allowedOauthFlows", "allowedOauthScopes", "callbackUrls", "logoutUrls"):
            assert not setup.get(absent), absent
        assert not setup.get("supportedIdentityProviders")
        # Tokens, if a sign-in is ever completed on it through the API: the shortest Cognito
        # allows, and revocable.
        assert (setup["accessTokenValidity"], setup["idTokenValidity"]) == (5, 5)
        assert setup["refreshTokenValidity"] == 60
        assert setup["tokenValidityUnits"] == {
            "accessToken": "minutes",
            "idToken": "minutes",
            "refreshToken": "minutes",
        }
        assert setup["enableTokenRevocation"] is True
        # No more than the portal's own client may read or write.
        assert setup["readAttributes"] == portal["readAttributes"]
        assert setup["writeAttributes"] == portal["writeAttributes"] == ["name"]
        assert setup["userPoolId"] == portal["userPoolId"]
        assert setup["name"] == "sc1-auth-tenant-setup"
        # Three app clients in all, and branding for the two portal clients only.
        names = sorted(n for n, _ in registered(CLIENT) if n.startswith("sc1-"))
        assert names == [
            "sc1-auth-platform-client",
            "sc1-auth-tenant-client",
            "sc1-auth-tenant-setup-client",
        ]
        branded = sorted(
            i["clientId"]
            for n, i in registered("aws:cognito/managedLoginBranding:ManagedLoginBranding")
            if n.startswith("sc1-")
        )
        assert len(branded) == 2 and not any("setup" in client for client in branded)

    return after_settled(
        auth.tenant_setup_client.id, auth.tenant.branding.id, auth.platform.branding.id
    ).apply(check)


@pulumi.runtime.test
def test_the_tenant_invitation_links_to_the_set_up_page_and_the_other_is_as_it_was() -> Any:
    auth = _auth_only("sc2", AuthConfig())

    def check(_: list[Any]) -> None:
        def template(name: str) -> dict[str, str]:
            pool = _one("aws:cognito/userPool:UserPool", name)
            found: dict[str, str] = pool["adminCreateUserConfig"]["inviteMessageTemplate"]
            return found

        tenant = invitation.write_setup(f"https://{DNS.tenant_host}/", 7)
        assert template("sc2-auth-tenant-pool") == {
            "emailMessage": tenant.email_message,
            "emailSubject": tenant.email_subject,
            "smsMessage": tenant.sms_message,
        }
        # Head 4's sentence (owner, 2026-12-19) stays in the platform pool's, whose users set
        # up on Cognito's own page.
        platform = invitation.write(f"https://{DNS.admin_host}/", 7, SIGN_IN.platform_host)
        assert template("sc2-auth-platform-pool")["emailMessage"] == platform.email_message
        assert f'"{SIGN_IN.platform_host}" followed by a long ID' in platform.email_message
        assert "followed by a long ID" not in tenant.email_message

    return after_settled(auth.tenant.pool.id, auth.platform.pool.id).apply(check)


def test_config_json_gives_the_tenant_pool_its_set_up_client_and_the_platform_pool_none() -> None:
    config = json.loads(
        portal_config(
            region="us-east-1",
            tenant_host="t.example.test",
            admin_host="admin.t.example.test",
            tenant_pool="p1",
            tenant_client="c1",
            tenant_setup_client="s1",
            tenant_sign_in="signin.t.example.test",
            platform_pool="p2",
            platform_client="c2",
            platform_sign_in="admin-signin.t.example.test",
            idle_timeout_minutes=30,
        )
    )
    assert config["pools"]["tenant"] == {
        "userPoolId": "p1",
        "clientId": "c1",
        "loginUrl": "https://signin.t.example.test",
        "setupClientId": "s1",
    }
    assert "setupClientId" not in config["pools"]["platform"]


def test_the_stack_says_which_client_it_is() -> None:
    program = (ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert 'pulumi.export("tenant_setup_client_id", auth.tenant_setup_client.id)\n' in program
    script = (ROOT / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    assert (
        'setup_client=pulumi("stack", "output", "tenant_setup_client_id", stack=stack),' in script
    )


# --- The invitation's words -----------------------------------------------------------------


def test_the_tenant_invitation_is_these_words() -> None:
    written = invitation.write_setup(URL, 7)
    assert invitation.as_read(written.email_message).split("\n") == [
        "You have been invited to Assay Insights.",
        "Set up your account here:",
        "https://portal.example.test/setup",
        "Email: {username}",
        "Temporary password: {####}",
        "",
        "What happens on that page:",
        "",
        "You enter your email and the temporary password above, then choose a new password. "
        "The temporary password expires in 7 days.",
        "You set up an authenticator app on your phone (for example Microsoft Authenticator, "
        "Google Authenticator or 1Password). The page shows a QR code to scan. Your app will "
        'list it as "Assay Insights" with your email address.',
        "You type the 6-digit code from that app. That code is not in this email.",
        "",
        "After that, you sign in here:",
        "https://portal.example.test/",
        "Each sign-in asks for your password and a 6-digit code from the app.",
        "If you did not expect this invitation, you can ignore this email.",
    ]
    assert written.email_subject == "Your Assay Insights account is ready"
    assert written.sms_message == invitation.sms_message()


def test_it_keeps_the_invitations_rules() -> None:
    written = invitation.write_setup(URL, 7)
    assert invitation.problems(written) == []
    # Both links, each once as an address and once as its text; the set-up page comes first.
    message = written.email_message
    assert message.count('<a href="https://portal.example.test/setup">') == 1
    assert message.count('<a href="https://portal.example.test/">') == 1
    assert message.index("/setup") < message.index('<a href="https://portal.example.test/">')
    # Nothing follows either placeholder on its line.
    for line in message.split("\n"):
        for placeholder in invitation.PLACEHOLDERS:
            assert placeholder not in line or line.endswith(placeholder), line
    assert invitation.write_setup(URL, 1).email_message.count("expires in 1 day.") == 1


@pytest.mark.parametrize(
    "bad",
    [
        "http://portal.example.test/",
        "https://portal.example.test",
        "https://portal.example.test/setup",
        'https://portal.example.test/"><script>',
        "https://portal.example.test/?next=x",
        "",
    ],
)
def test_an_address_that_is_not_the_portals_root_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="sign-in address"):
        invitation.write_setup(bad, 7)
    with pytest.raises(ValueError, match="sign-in address"):
        invitation.setup_url(bad)


def test_days_under_one_are_refused() -> None:
    with pytest.raises(ValueError, match="at least a day"):
        invitation.write_setup(URL, 0)


# --- The three places that must agree ---------------------------------------------------------


def test_the_invitations_link_is_the_portals_set_up_page() -> None:
    portal = (ROOT / "portal" / "src" / "setup.ts").read_text(encoding="utf-8")
    path = re.search(r'export const SETUP_PATH = "(/[a-z]+)";', portal)
    assert path is not None
    assert invitation.setup_url(URL) == URL.rstrip("/") + path.group(1)


def test_the_invitation_names_the_entry_as_the_portals_page_writes_it() -> None:
    cognito = (ROOT / "portal" / "src" / "cognito.ts").read_text(encoding="utf-8")
    issuer = re.search(r'const issuer = "([^"]+)";', cognito)
    assert issuer is not None and issuer.group(1) == invitation.AUTHENTICATOR_NAME


def test_the_isolation_run_expects_what_the_program_sets() -> None:
    assert list(auth_module.SETUP_FLOWS) == checks.SETUP_FLOWS
    assert auth_module.SETUP_SESSION_MINUTES == checks.DEPLOYED_SETUP_SESSION_MINUTES == 15
    minutes, refresh = auth_module.SETUP_TOKEN_MINUTES, auth_module.SETUP_REFRESH_MINUTES
    assert (
        f"access {minutes} minutes, id {minutes} minutes, refresh {refresh} minutes, revocation on"
    ) == checks.DEPLOYED_SETUP_TOKENS


# --- The isolation run's checks for the deployed client ---------------------------------------

LABEL = "tenant set-up client"
POOL_CLIENTS = "tenant pool: its app clients are the portal's and the set-up one, and no other"


def refused(code: str, message: str = "no") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "Operation")


class Deployed:
    """The tenant pool with its two clients, as the program makes them. `setup` changes the
    set-up client; `extra` adds clients to the pool; `open_flow` is a flow the set-up client
    answers with a challenge; `unknown_user` is how it answers an email that is no user's."""

    def __init__(
        self,
        *,
        setup: dict[str, Any] | None = None,
        extra: tuple[str, ...] = (),
        open_flow: str | None = None,
        unknown_user: str = "NotAuthorizedException",
        unreadable: bool = False,
    ) -> None:
        self.clients: dict[str, dict[str, Any]] = {
            "portal": {
                "ClientId": "portal",
                "ReadAttributes": ["custom:tenant_id", "email", "email_verified", "name"],
                "WriteAttributes": ["name"],
            },
            "setup": {
                "ClientId": "setup",
                "ExplicitAuthFlows": ["ALLOW_USER_PASSWORD_AUTH"],
                "PreventUserExistenceErrors": "ENABLED",
                "AuthSessionValidity": 15,
                "AllowedOAuthFlowsUserPoolClient": False,
                "AccessTokenValidity": 5,
                "IdTokenValidity": 5,
                "RefreshTokenValidity": 60,
                "TokenValidityUnits": {
                    "AccessToken": "minutes",
                    "IdToken": "minutes",
                    "RefreshToken": "minutes",
                },
                "EnableTokenRevocation": True,
                "ReadAttributes": ["custom:tenant_id", "email", "email_verified", "name"],
                "WriteAttributes": ["name"],
            }
            | (setup or {}),
        }
        self.extra, self.open_flow, self.unknown_user = extra, open_flow, unknown_user
        self.unreadable = unreadable
        self.signed: list[str] = []
        self.unsigned: list[tuple[str, str]] = []

    # --- with the owner's credentials: reads only ---
    def describe_user_pool_client(self, *, UserPoolId: str, ClientId: str) -> dict[str, Any]:
        self.signed.append("describe_user_pool_client")
        if self.unreadable:
            raise refused("ResourceNotFoundException")
        return {"UserPoolClient": self.clients[ClientId]}

    def get_paginator(self, name: str) -> Deployed:
        self.signed.append(name)
        return self

    def paginate(self, **request: Any) -> list[dict[str, Any]]:
        ids = [*self.clients, *self.extra]
        return [{"UserPoolClients": [{"ClientId": i} for i in ids[:2]]}] + (
            [{"UserPoolClients": [{"ClientId": i} for i in ids[2:]]}] if ids[2:] else []
        )

    # --- with no credentials ---
    def initiate_auth(
        self, *, ClientId: str, AuthFlow: str, AuthParameters: dict[str, str]
    ) -> dict[str, Any]:
        self.unsigned.append((ClientId, AuthFlow))
        assert AuthParameters["USERNAME"].endswith("@example.invalid")
        if AuthFlow == self.open_flow:
            return {"ChallengeName": "PASSWORD_VERIFIER"}
        if AuthFlow == "USER_PASSWORD_AUTH":
            raise refused(self.unknown_user, "Incorrect username or password.")
        raise refused("InvalidParameterException", f"{AuthFlow} flow not enabled for this client")


def run(pool: Deployed) -> list[checks.Check]:
    return checks.deployed_setup_client(
        pool, pool, pool_id="t-pool", portal_client_id="portal", setup_client_id="setup"
    )


def test_the_client_as_the_program_makes_it_passes_nine_checks_and_changes_nothing() -> None:
    pool = Deployed()
    found = run(pool)
    assert failing(found) == []
    assert [c.check for c in found] == [
        f"{LABEL}: it allows the plain password flow and nothing else, with user-existence "
        "errors prevented",
        f"{LABEL}: managed login cannot use it",
        f"{LABEL}: its tokens last the shortest Cognito allows",
        f"{LABEL}: it has no secret, and reads and writes no more than the portal client",
        f"{LABEL}: programmatic sign-in with USER_SRP_AUTH",
        f"{LABEL}: programmatic sign-in with CUSTOM_AUTH",
        f"{LABEL}: programmatic sign-in with USER_AUTH",
        f"{LABEL}: an email that is no user's is answered as a wrong password is",
        POOL_CLIENTS,
    ]
    # Reads only, with the owner's credentials; and four sign-in calls with none, each for a
    # user that does not exist, each on the set-up client.
    assert set(pool.signed) == {"describe_user_pool_client", "list_user_pool_clients"}
    assert pool.unsigned == [
        ("setup", "USER_SRP_AUTH"),
        ("setup", "CUSTOM_AUTH"),
        ("setup", "USER_AUTH"),
        ("setup", "USER_PASSWORD_AUTH"),
    ]


FLOWS = (
    f"{LABEL}: it allows the plain password flow and nothing else, with user-existence errors "
    "prevented"
)


@pytest.mark.parametrize(
    ("broken", "says"),
    [
        (
            {"setup": {"ExplicitAuthFlows": ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_USER_SRP_AUTH"]}},
            f"{FLOWS}: expected ALLOW_USER_PASSWORD_AUTH; existence errors ENABLED; session 15 "
            "minutes, was ALLOW_USER_PASSWORD_AUTH, ALLOW_USER_SRP_AUTH; existence errors "
            "ENABLED; session 15 minutes",
        ),
        (
            {"setup": {"ExplicitAuthFlows": []}},
            f"{FLOWS}: expected ALLOW_USER_PASSWORD_AUTH; existence errors ENABLED; session 15 "
            "minutes, was no flows; existence errors ENABLED; session 15 minutes",
        ),
        (
            {"setup": {"PreventUserExistenceErrors": "LEGACY"}},
            f"{FLOWS}: expected ALLOW_USER_PASSWORD_AUTH; existence errors ENABLED; session 15 "
            "minutes, was ALLOW_USER_PASSWORD_AUTH; existence errors LEGACY; session 15 minutes",
        ),
        (
            {"setup": {"AuthSessionValidity": 3}},
            f"{FLOWS}: expected ALLOW_USER_PASSWORD_AUTH; existence errors ENABLED; session 15 "
            "minutes, was ALLOW_USER_PASSWORD_AUTH; existence errors ENABLED; session 3 minutes",
        ),
        (
            {
                "setup": {
                    "AllowedOAuthFlowsUserPoolClient": True,
                    "AllowedOAuthFlows": ["code"],
                    "CallbackURLs": ["https://portal.example.test/auth/callback"],
                }
            },
            f"{LABEL}: managed login cannot use it: expected no OAuth flow, no callback address, "
            "no sign-out address, was OAuth flows ['code']; 1 callback address(es)",
        ),
        (
            {
                "setup": {
                    "AccessTokenValidity": 60,
                    "RefreshTokenValidity": 8,
                    "TokenValidityUnits": {
                        "AccessToken": "minutes",
                        "IdToken": "minutes",
                        "RefreshToken": "hours",
                    },
                }
            },
            f"{LABEL}: its tokens last the shortest Cognito allows: expected access 5 minutes, id "
            "5 minutes, refresh 60 minutes, revocation on, was access 60 minutes, id 5 minutes, "
            "refresh 8 hours, revocation on",
        ),
        (
            {"setup": {"EnableTokenRevocation": False}},
            f"{LABEL}: its tokens last the shortest Cognito allows: expected access 5 minutes, id "
            "5 minutes, refresh 60 minutes, revocation on, was access 5 minutes, id 5 minutes, "
            "refresh 60 minutes, revocation off",
        ),
        (
            {"setup": {"ClientSecret": "s"}},
            f"{LABEL}: it has no secret, and reads and writes no more than the portal client: "
            "expected no secret; no more, was a secret; no more",
        ),
        (
            {"setup": {"WriteAttributes": ["email", "name"]}},
            f"{LABEL}: it has no secret, and reads and writes no more than the portal client: "
            "expected no secret; no more, was no secret; reads ['custom:tenant_id', 'email', "
            "'email_verified', 'name'], writes ['email', 'name']",
        ),
        (
            {"setup": {"ReadAttributes": ["email", "phone_number"]}},
            f"{LABEL}: it has no secret, and reads and writes no more than the portal client: "
            "expected no secret; no more, was no secret; reads ['email', 'phone_number'], writes "
            "['name']",
        ),
        (
            {"open_flow": "USER_SRP_AUTH"},
            f"{LABEL}: programmatic sign-in with USER_SRP_AUTH: expected flow refused, was "
            "ALLOWED: challenge PASSWORD_VERIFIER",
        ),
        (
            {"unknown_user": "UserNotFoundException"},
            f"{LABEL}: an email that is no user's is answered as a wrong password is: expected "
            "NotAuthorizedException, was UserNotFoundException",
        ),
        (
            {"open_flow": "USER_PASSWORD_AUTH"},
            f"{LABEL}: an email that is no user's is answered as a wrong password is: expected "
            "NotAuthorizedException, was ALLOWED: challenge PASSWORD_VERIFIER",
        ),
        (
            {"extra": ("a-third-client",)},
            f"{POOL_CLIENTS}: expected the portal's and the set-up one, was 3 clients, 1 of them "
            "neither",
        ),
    ],
)
def test_each_check_fails_by_name_when_what_it_guards_is_broken(
    broken: dict[str, Any], says: str
) -> None:
    assert failing(run(Deployed(**broken))) == [says]


def test_a_client_that_cannot_be_read_fails_by_name_and_nothing_is_signed_in() -> None:
    pool = Deployed(unreadable=True)
    assert failing(run(pool)) == [
        f"{LABEL}: it is one of the tenant pool's app clients: expected read, was not "
        "read:ResourceNotFoundException"
    ]
    assert pool.unsigned == []


def test_the_run_makes_these_checks_only_when_it_is_told_the_client() -> None:
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("\ndef run(") :]
    assert "    if setup_client:\n        checks += deployed_setup_client(" in body
    # No call that changes a pool or a client, and no sign-in for a real user.
    made = source[
        source.index("def deployed_setup_client(") : source.index("\ndef deployed_trigger(")
    ]
    for call in ("update_user_pool", "create_user", "admin_", "respond_to_auth_challenge"):
        assert call not in made, call


# --- An invitation for each kind of pool ------------------------------------------------------


def _platform(sign_in_url: str, days: int, sign_in_host: str) -> dict[str, str]:
    return invitation.write(sign_in_url, days, sign_in_host).as_cognito()


def _tenant(sign_in_url: str, days: int, sign_in_host: str) -> dict[str, str]:
    return invitation.write_setup(sign_in_url, days).as_cognito()


def test_one_writer_serves_every_pool_and_a_mapping_serves_each_kind() -> None:
    assert checks._writer(_platform, "tenant") is _platform
    both = {"tenant": _tenant, "platform": _platform}
    assert checks._writer(both, "tenant") is _tenant
    assert checks._writer(both, "platform") is _platform
    with pytest.raises(KeyError):
        checks._writer({"platform": _platform}, "tenant")


class Pools:
    def __init__(self, stored: dict[str, dict[str, str]]) -> None:
        self.stored = stored

    def describe_user_pool(self, *, UserPoolId: str) -> dict[str, Any]:
        return {
            "UserPool": {
                "AdminCreateUserConfig": {"InviteMessageTemplate": self.stored[UserPoolId]},
                "Policies": {"PasswordPolicy": {"TemporaryPasswordValidityDays": 7}},
                "CustomDomain": f"{UserPoolId}-signin.example.test",
            }
        }

    def describe_user_pool_client(self, *, UserPoolId: str, ClientId: str) -> dict[str, Any]:
        host = {"t": "portal.example.test", "p": "admin.example.test"}[UserPoolId]
        return {"UserPoolClient": {"CallbackURLs": [f"https://{host}/auth/callback"]}}


CLIENTS = {"tenant": ("t", "t-client"), "platform": ("p", "p-client")}
WRITERS = {"tenant": _tenant, "platform": _platform}
TENANT_CHECK = (
    "tenant pool: the invitation is the program's, with its portal's address and its own days"
)


def test_each_deployed_pool_is_compared_with_its_own_kind_of_invitation() -> None:
    stored = {
        "t": _tenant("https://portal.example.test/", 7, ""),
        "p": _platform("https://admin.example.test/", 7, "p-signin.example.test"),
    }
    assert failing(checks.deployed_invitations(Pools(stored), CLIENTS, WRITERS)) == []


def test_a_tenant_pool_that_still_has_the_invitation_of_before_fails_by_the_field() -> None:
    """The tenant pool until the deploy that carries the set-up page."""
    stored = {
        "t": _platform("https://portal.example.test/", 7, "t-signin.example.test"),
        "p": _platform("https://admin.example.test/", 7, "p-signin.example.test"),
    }
    assert failing(checks.deployed_invitations(Pools(stored), CLIENTS, WRITERS)) == [
        f"{TENANT_CHECK}: expected as_written, was differs in EmailMessage"
    ]


def test_the_replica_rehearses_the_tenant_pools_own_invitation() -> None:
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("\ndef run(") :]
    assert 'invitation=None if invitation is None else _writer(invitation, "tenant"),' in body
    script = (ROOT / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    alone = script[script.index("def run_replica_only(") : script.index("def run_api_bedrock(")]
    assert "        invitation=written_setup_invitation,\n" in alone
    assert (
        '        invitation={"tenant": written_setup_invitation, "platform": written_invitation},\n'
        in script
    )
    assert "    return invitation.write_setup(sign_in_url, days).as_cognito()\n" in script
