"""Can a signed-in user rewrite their own email or tenant? (Owner condition 1, build step 5.)

The portal's access tokens carry `aws.cognito.signin.user.admin`, so a user can call
Cognito's `UpdateUserAttributes` on themselves with their own token. That is safe only if
neither app client may write `email` or `custom:tenant_id` (the clients may write `name`
only). Run from the owner's machine by `scripts/run_isolation.py`, because Cognito cannot be
reached from the VPC.

1. **The deployed clients.** Both portal app clients' write attributes are exactly `name`.
2. **The attempt.** The portal clients allow no programmatic sign-in, and a sign-in on the
   real tenant pool would fire its audit trigger for a user the database does not know. So
   the attempt runs against a throwaway replica: a user pool with the tenant pool's immutable
   `custom:tenant_id` and an app client with the deployed portal client's read and write
   attributes (plus admin password sign-in, which only this probe uses). A user signs in,
   and with their own access token tries to change `custom:tenant_id` and `email`. Both must
   be refused and leave the value unchanged. Changing `name` must succeed, so a run in which
   every call fails cannot pass. The replica is deleted afterwards.
3. **Refresh-token rotation and programmatic sign-in** (build step 6, second half; owner
   decision of 2026-11-25, after this run's earlier probe). A portal client with rotation on
   has ALLOW_CUSTOM_AUTH as its only explicit flow: Cognito refuses rotation together with
   the refresh flow, and an empty flow list still accepts an SRP sign-in. Custom auth cannot
   start in a pool without custom-auth triggers, so no programmatic sign-in is left. Checked
   here, against Cognito:
   - each deployed client has the flows and rotation setting the stack says it should;
   - neither deployed pool has a define, create or verify auth-challenge trigger;
   - each deployed client refuses all four programmatic sign-ins (password, SRP, custom,
     `USER_AUTH`) because the flow is not enabled, asked for a user that does not exist, so
     nothing is signed in and no trigger runs;
   - on the replica, whose client follows the tenant client: a refresh returns a new
     refresh token; the old `REFRESH_TOKEN_AUTH` flow answers `UnsupportedOperationException`,
     for a valid token and for one that is not valid alike; the old refresh token, used
     again after the grace period, answers `RefreshTokenReuseException`; and that reuse
     revokes nothing else (the new refresh token and the access token go on working). Each
     answer is required by name: another refusal fails the check;
   - on the replica, the way back: a client with rotation on is changed in one update to
     rotation off with the refresh flow restored, which is what the stack's switch does.
4. **MFA** (owner, 2026-12-13: MFA is required of every tenant user).
   - each deployed pool's MFA setting is what the stack says (the platform pool requires it;
     the tenant pool once `tenantMfaRequired` says so), with the authenticator app as its
     one factor;
   - **the tenant pool's move, rehearsed on the replica** before the stack's switch is
     turned on: a pool made with MFA optional is set to required in place; a user without an
     authenticator app, who was signed in before, is then asked to set one up, does, and is
     signed in; at the next sign-in the code is asked for; and the way back is accepted. Each
     answer is required by name.
5. **A newly invited user, the pool and the pre-token trigger together** (owner, 2026-12-14,
   after such a user was asked to set up an authenticator app twice).
   - on the replica, with MFA required: an invited user signs in with a temporary password,
     sets a new one, sets up an authenticator app from Cognito's challenge and is signed in;
     **the pre-token trigger's own rule, run against that pool and user, must then say the
     session passed MFA**, which is what keeps the portal's set-up screen away;
   - the backstop, with the replica optional again: the rule says a user with no
     authenticator app did not pass MFA, also after that user tries to turn the setting on
     for themselves;
   - **the deployed trigger, asked directly** (no sign-in, no token): its answer for a
     session of the deployed tenant pool is what that pool requires.
6. **A setting that was just made is waited for by name** (owner, 2026-12-14, after one run
   was refused `SoftwareTokenMFANotFoundException` six seconds after the replica's
   authenticator-app setting was first made, and the next run was not). The setting is made
   when the replica is made; before the MFA rehearsals the run waits until Cognito is seen
   to act on it; each move of the MFA mode is read back until it holds. Every wait has a
   limit and says which condition never came. No check's own call is asked twice, and a
   refused set-up names the call that was refused.
7. **The invitation email** (owner, 2026-12-14: the owner's own text in place of Cognito's
   sentence). AWS's API reference says a custom invitation message is "allowed only if
   EmailSendingAccount is DEVELOPER"; the pools use Cognito's built-in sender.
   - **on the replica, which has that sender: Cognito accepts the invitation in place and
     stores it as it was written.** `scripts/run_isolation.py --replica-only` runs the
     replica's checks alone, so this can be seen before a deploy changes a real pool;
   - each deployed pool's stored invitation is the program's, built here from the pool's
     own facts: its client's callback host as the sign-in address, its own
     temporary-password days, and (owner, 2026-12-19) the sign-in host it reports as its
     own, which step 2 of the email names as the authenticator entry. A pool that reports
     no sign-in host fails by name.
   Not shown by any check: that the email Cognito then sends is this text. The replica's
   users are created with no message; only a real invitation shows it.
8. **Our own sign-in addresses** (owner, 2026-12-18: each pool's sign-in pages at a name of
   ours, a Cognito custom domain, beside the prefix domain). Reads only, for each deployed
   pool:
   - its sign-in address is the stack's: the pool itself names it, the domain is this
     pool's, active, under the stack's sign-in certificate, at managed login version 2;
   - **its minimum TLS reads `TLS_V1_2_2021` or stricter.** The program cannot set it (the
     locked provider has no argument for it), so this check is what holds it: AWS refuses
     less for a version 2 domain, and here that is read from the domain itself;
   - the addresses the pool publishes for signing in and for tokens (its OpenID
     configuration, a public page) are on its sign-in address. The portal follows that page,
     so this is where a browser is really sent.
   Not shown by any check: what an authenticator app names its entry after a set-up on
   Cognito's page at that address. Only a real set-up shows it.
9. **A first sign-in outside Cognito's page, rehearsed on the replica** (owner, 2026-12-20:
   the authenticator entry is to read "Assay Insights: <email>", which only a QR code of
   our own can do, while the pool goes on requiring MFA). A second app client, for set-up
   only, allows the plain password flow and nothing else, with user-existence errors
   prevented. **Replica only: no deployed pool or client has such a client.** Every sign-in
   call is the public one, made with no credentials:
   - the client is stored as it was made, refuses the three other programmatic flows, and
     answers an unknown email and a wrong password alike;
   - a new user's temporary password is answered with the new-password challenge, then the
     set-up challenge; the app is set up from the challenge's session and the user is
     signed in; the token names the set-up client, which the API's verifier does not accept;
   - **the pool's rule holds on that flow**: a user with an app is asked for its code, and
     a wrong code is refused; a user without one is never given a token;
   - a flow that stops once the code is verified, with no final answer, has issued no
     token, and the app is registered: the next sign-in asks for its code;
   - a set-up abandoned after the new password resumes at the set-up challenge, the
     temporary password is no longer accepted, and the set-up is finished from there;
   - with `--replica-only` (it waits the client's three minutes, which a wake should not):
     a set-up challenge older than the client's session time is refused, and the user starts
     again at the set-up challenge.
   Each answer is required by name. The answers for an expired session and for a flow that
   stops early are not documented by AWS: if Cognito gives another, the check fails and
   shows it.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import struct
import time
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

TENANT_ATTRIBUTE = "custom:tenant_id"
ALLOWED_WRITES = ["name"]
REFUSED_CODES = frozenset({"NotAuthorizedException", "InvalidParameterException"})
ROTATION_GRACE_SECONDS = 10
ROTATION = {"Feature": "ENABLED", "RetryGracePeriodSeconds": ROTATION_GRACE_SECONDS}
# A portal client's only explicit flow, with rotation on and without (assay_infra.auth).
ROTATED_FLOWS = ["ALLOW_CUSTOM_AUTH"]
UNROTATED_FLOWS = ["ALLOW_REFRESH_TOKEN_AUTH"]
# What keeps ALLOW_CUSTOM_AUTH from being a sign-in: a pool with none of these.
CUSTOM_AUTH_TRIGGERS = ("DefineAuthChallenge", "CreateAuthChallenge", "VerifyAuthChallengeResponse")
PROGRAMMATIC_FLOWS = ("USER_PASSWORD_AUTH", "USER_SRP_AUTH", "CUSTOM_AUTH", "USER_AUTH")
# Cognito's words when a flow cannot be used with a client at all.
FLOW_NOT_AVAILABLE = re.compile(r"not enabled|not configured", re.IGNORECASE)
FLOW_REFUSED = "flow refused"
# Cognito's answers on a client with rotation on, by name. Each is required exactly: any
# other answer, another refusal included, fails its check (owner, 2026-11-27, after the first
# run against a rotated client met both and the checks, written for a guess, failed).
#
# - The old refresh flow (`InitiateAuth` with `REFRESH_TOKEN_AUTH`). AWS: "You can't
#   authenticate with REFRESH_TOKEN_AUTH in app clients with refresh token rotation enabled",
#   and of the exception, "thrown when you attempt to perform an operation that isn't enabled
#   for the user pool client." AWS does not say whether the token is looked at first, so a
#   check asks with a token that is not valid and requires the same answer.
OLD_FLOW_NOT_ENABLED = "UnsupportedOperationException"
# - A refresh token used again after it was rotated out and its grace period is over. AWS:
#   "thrown when your application requests token refresh with a refresh token that has been
#   invalidated by refresh-token rotation." AWS does not say that anything else is revoked,
#   so checks require the new refresh token and the access token to go on working.
ROTATED_OUT = "RefreshTokenReuseException"
ALLOWED = "allowed"


@dataclass(frozen=True)
class Check:
    check: str
    expected: str
    outcome: str
    # What a wait saw on its way (how long, how many early refusals). Printed beside the
    # check; never part of what is judged.
    note: str = field(default="", compare=False)

    @property
    def ok(self) -> bool:
        return self.expected == self.outcome

    def as_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "expected": self.expected,
            "outcome": self.outcome,
            "ok": self.ok,
        }


def _attempt(call: Callable[[], object]) -> str:
    try:
        call()
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        return "refused" if code in REFUSED_CODES else f"error {code}"
    return "allowed"


def _answer(call: Callable[[], object]) -> str:
    """Cognito's answer by name: `allowed`, or the error's code exactly as Cognito gives it."""
    try:
        call()
    except ClientError as exc:
        return str(exc.response.get("Error", {}).get("Code", "")) or "an error with no code"
    return ALLOWED


def _altered(token: str) -> str:
    """A refresh token that is not valid: the real one with one character changed, so it has
    the right shape and length and no longer decrypts."""
    middle = len(token) // 2
    other = "A" if token[middle] != "A" else "B"
    return token[:middle] + other + token[middle + 1 :]


def _flow_answer(call: Callable[[], Any]) -> str:
    """`flow refused` only if Cognito said the flow cannot be used with this client. Any other
    error is reported by its code and fails the check: it is not known to be a refusal of the
    flow itself, which is what a portal client must give."""
    try:
        response = call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        code, message = str(error.get("Code", "")), str(error.get("Message", ""))
        if code == "InvalidParameterException" and FLOW_NOT_AVAILABLE.search(message):
            return FLOW_REFUSED
        return f"not refused as a flow ({code})"
    if "AuthenticationResult" in response:
        return "ALLOWED: tokens issued"
    return f"ALLOWED: challenge {response.get('ChallengeName', 'unknown')}"


def _sign_in(
    client: Any, client_id: str, flow: str, parameters: dict[str, str]
) -> Callable[[], Any]:
    return lambda: client.initiate_auth(
        ClientId=client_id, AuthFlow=flow, AuthParameters=parameters
    )


def sign_in_checks(as_anyone: Any, label: str, client_id: str) -> list[Check]:
    """All four programmatic sign-ins, for a user that does not exist: nobody is signed in
    and no trigger runs, whatever the answer. Each must be refused as a flow."""
    name = f"nobody-{secrets.token_hex(6)}@example.invalid"
    parameters: dict[str, dict[str, str]] = {
        "USER_PASSWORD_AUTH": {"USERNAME": name, "PASSWORD": f"Aa1!{secrets.token_urlsafe(12)}"},
        "USER_SRP_AUTH": {"USERNAME": name, "SRP_A": "a" * 512},
        "CUSTOM_AUTH": {"USERNAME": name},
        "USER_AUTH": {"USERNAME": name},
    }
    return [
        Check(
            f"{label}: programmatic sign-in with {flow}",
            FLOW_REFUSED,
            _flow_answer(_sign_in(as_anyone, client_id, flow, parameters[flow])),
        )
        for flow in PROGRAMMATIC_FLOWS
    ]


def _rotation_text(client: dict[str, Any]) -> str:
    rotation = client.get("RefreshTokenRotation") or {}
    if rotation.get("Feature") == "ENABLED":
        return f"on, {rotation.get('RetryGracePeriodSeconds')} second grace"
    return "off"


def deployed_clients(
    cognito: Any,
    as_anyone: Any,
    clients: dict[str, tuple[str, str]],
    rotated: dict[str, bool],
) -> list[Check]:
    """The two portal app clients as they are deployed. `rotated` says which of them the
    stack means to have refresh-token rotation on."""
    checks = []
    for kind, (pool_id, client_id) in sorted(clients.items()):
        client = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=client_id)[
            "UserPoolClient"
        ]
        label = f"{kind} portal client"
        writes = sorted(client.get("WriteAttributes", []))
        checks.append(
            Check(f"{label} writes only {ALLOWED_WRITES}", str(ALLOWED_WRITES), str(writes))
        )
        on = rotated.get(kind, False)
        checks.append(
            Check(
                f"{label}: explicit flows",
                str(ROTATED_FLOWS if on else UNROTATED_FLOWS),
                str(sorted(client.get("ExplicitAuthFlows", []))),
            )
        )
        checks.append(
            Check(
                f"{label}: refresh-token rotation",
                f"on, {ROTATION_GRACE_SECONDS} second grace" if on else "off",
                _rotation_text(client),
            )
        )
        triggers = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"].get(
            "LambdaConfig", {}
        )
        checks.append(
            Check(
                f"{kind} pool has no custom-auth trigger",
                "[]",
                str(sorted(set(triggers) & set(CUSTOM_AUTH_TRIGGERS))),
            )
        )
        checks += sign_in_checks(as_anyone, label, client_id)
    return checks


def refresh_checks(
    cognito: Any, as_anyone: Any, *, client_id: str, refresh_token: str
) -> list[Check]:
    """On a client with rotation on, in order:

    1. a refresh gives a new refresh token;
    2. the old refresh flow answers `UnsupportedOperationException`, for the user's current
       refresh token and, just the same, for a token that is not valid: so the answer is
       about the client and never about the token;
    3. once the grace period is over, the old refresh token answers
       `RefreshTokenReuseException`;
    4. and that reuse revoked nothing else: the new refresh token still refreshes, and the
       access token issued before the reuse is still accepted. (Two tabs that share one
       refresh token: the tab that refreshes second is sent to sign-in; the first stays
       signed in.)

    Every expected answer is an exact name. Any other answer fails.
    """
    checks = []
    refreshed = as_anyone.get_tokens_from_refresh_token(
        RefreshToken=refresh_token, ClientId=client_id
    )["AuthenticationResult"]
    new_token = refreshed.get("RefreshToken")
    rotated = bool(new_token) and new_token != refresh_token
    checks.append(
        Check(
            "replica: a refresh returns a new refresh token",
            "a new token",
            "a new token" if rotated else "the same token, or none",
        )
    )
    current = new_token if rotated else refresh_token

    def old_flow(token: str) -> str:
        return _answer(
            _sign_in(as_anyone, client_id, "REFRESH_TOKEN_AUTH", {"REFRESH_TOKEN": token})
        )

    checks.append(
        Check(
            "replica: REFRESH_TOKEN_AUTH with the user's current refresh token",
            OLD_FLOW_NOT_ENABLED,
            old_flow(current),
        )
    )
    checks.append(
        Check(
            "replica: REFRESH_TOKEN_AUTH with a token that is not valid gets the same answer",
            OLD_FLOW_NOT_ENABLED,
            old_flow(_altered(current)),
        )
    )
    time.sleep(ROTATION_GRACE_SECONDS + 3)
    checks.append(
        Check(
            "replica: the old refresh token, used again after the grace period",
            ROTATED_OUT,
            _answer(
                lambda: as_anyone.get_tokens_from_refresh_token(
                    RefreshToken=refresh_token, ClientId=client_id
                )
            ),
        )
    )
    if rotated:
        # After the reuse above, on purpose: what it left standing.
        checks.append(
            Check(
                "replica: after that reuse, the new refresh token still refreshes",
                ALLOWED,
                _answer(
                    lambda: as_anyone.get_tokens_from_refresh_token(
                        RefreshToken=new_token, ClientId=client_id
                    )
                ),
            )
        )
        checks.append(
            Check(
                "replica: after that reuse, the access token issued before it is still accepted",
                ALLOWED,
                _answer(lambda: as_anyone.get_user(AccessToken=refreshed["AccessToken"])),
            )
        )
    return checks


def way_back_rehearsal(cognito: Any, *, pool_id: str, real_client: dict[str, Any]) -> Check:
    """The rollback, rehearsed on the replica pool: a client with rotation on and
    ALLOW_CUSTOM_AUTH is changed, in one update, to rotation explicitly off with the refresh
    flow back. That is the update `tenantRefreshTokenRotation: "false"` makes on a real
    client, so if sign-in ever breaks the way back is known to be open."""
    attributes = {
        "ReadAttributes": real_client.get("ReadAttributes", []),
        "WriteAttributes": real_client.get("WriteAttributes", []),
    }
    try:
        client_id = cognito.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName="way-back-rehearsal",
            GenerateSecret=False,
            ExplicitAuthFlows=ROTATED_FLOWS,
            RefreshTokenRotation=ROTATION,
            **attributes,
        )["UserPoolClient"]["ClientId"]
        after = cognito.update_user_pool_client(
            UserPoolId=pool_id,
            ClientId=client_id,
            ClientName="way-back-rehearsal",
            ExplicitAuthFlows=UNROTATED_FLOWS,
            RefreshTokenRotation={"Feature": "DISABLED"},
            **attributes,
        )["UserPoolClient"]
        outcome = f"{sorted(after.get('ExplicitAuthFlows', []))}, rotation {_rotation_text(after)}"
    except ClientError as exc:
        error = exc.response.get("Error", {})
        outcome = f"refused ({error.get('Code', '')}: {str(error.get('Message', ''))[:120]})"
    return Check(
        "replica: the way back (rotation off, the refresh flow restored) is accepted in one update",
        f"{UNROTATED_FLOWS}, rotation off",
        outcome,
    )


# --- MFA: the deployed pools' setting, and the move rehearsed on the replica ----------------------

MFA_ON, MFA_OPTIONAL = "ON", "OPTIONAL"
TOTP_ONLY = {"Enabled": True}
ACCEPTED = "accepted"


def totp(secret: str, at: float | None = None) -> str:
    """The six-digit code an authenticator app shows for this secret now (RFC 6238: SHA-1,
    30 seconds). Only for the made-up user of the replica pool."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((time.time() if at is None else at) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def deployed_mfa(cognito: Any, pools: dict[str, str], tenant_required: bool) -> list[Check]:
    """Each deployed pool's MFA setting is what the stack says: the platform pool requires
    MFA; the tenant pool requires it once the stack says so (stack output
    `tenant_mfa_required`), and is optional until then. The authenticator app is the one
    factor of both."""
    wanted = {"platform": MFA_ON, "tenant": MFA_ON if tenant_required else MFA_OPTIONAL}
    found: list[Check] = []
    for kind, pool_id in sorted(pools.items()):
        config = cognito.get_user_pool_mfa_config(UserPoolId=pool_id)
        found.append(
            Check(
                f"{kind} pool: MFA is as the stack says",
                wanted[kind],
                str(config.get("MfaConfiguration")),
            )
        )
        factors = sorted(
            name
            for name, key in (
                ("authenticator app", "SoftwareTokenMfaConfiguration"),
                ("SMS", "SmsMfaConfiguration"),
                ("email", "EmailMfaConfiguration"),
            )
            if key in config
            and (key != "SoftwareTokenMfaConfiguration" or (config[key] or {}).get("Enabled"))
        )
        found.append(
            Check(
                f"{kind} pool: the authenticator app is its one MFA factor",
                "authenticator app",
                ", ".join(factors) or "none",
            )
        )
    return found


# --- Timing: a pool setting that was just made is not in effect at once ----------------------
#
# Found on 2026-12-14 (CloudTrail, both runs of that evening). In the run that failed,
# `AssociateSoftwareToken` answered `SoftwareTokenMFANotFoundException`, "Software Token MFA
# has not been enabled by the userPool", six seconds after the replica's authenticator-app
# setting was first made, with four changes of the MFA mode in those six seconds. The run
# after it made the same call at the same point and was answered. AWS's pages give that
# exception to the pool's setting, never to a user, and say nothing of a delay. So the answer
# came from a part of Cognito that had not yet learned the setting.
#
# What the run does about it, each by name and with a limit:
# - the setting is made when the replica is made (`replica_attempt`), not seconds before use;
# - before the MFA rehearsals it waits until Cognito is seen to act on the setting
#   (`setting_in_effect`): the very call that was refused, for a signed-in user of the
#   replica, answered several times in a row;
# - each move of the MFA mode is read back until it holds (`_mfa_move`).
# No check's own call is ever asked twice: a refusal inside a rehearsal fails its check.
SETTING_NOT_IN_EFFECT = "SoftwareTokenMFANotFoundException"
IN_EFFECT = "in_effect"
SETTING_WAIT_SECONDS = 60.0
SETTING_ANSWERS_IN_A_ROW = 5
MODE_WAIT_SECONDS = 30.0
MODE_READS_IN_A_ROW = 3
WAIT_STEP_SECONDS = 1.0


def _now() -> float:
    return time.monotonic()


def _mfa_move(cognito: Any, pool_id: str, mode: str) -> str:
    """Sets the replica's MFA mode and reads it back until it holds: `MODE_READS_IN_A_ROW`
    reads in a row that give the mode, within `MODE_WAIT_SECONDS`. A refused move is
    reported at once and never asked again."""
    try:
        cognito.set_user_pool_mfa_config(
            UserPoolId=pool_id, SoftwareTokenMfaConfiguration=TOTP_ONLY, MfaConfiguration=mode
        )
    except ClientError as exc:
        return f"refused:{exc.response.get('Error', {}).get('Code')}"
    started, agreed = _now(), 0
    while True:
        now = cognito.get_user_pool_mfa_config(UserPoolId=pool_id).get("MfaConfiguration")
        agreed = agreed + 1 if now == mode else 0
        if agreed >= MODE_READS_IN_A_ROW:
            return ACCEPTED
        if _now() - started >= MODE_WAIT_SECONDS:
            return (
                f"reads:{now} (the pool did not read {mode} {MODE_READS_IN_A_ROW} times in a "
                f"row within {MODE_WAIT_SECONDS:.0f} seconds of the move)"
            )
        time.sleep(WAIT_STEP_SECONDS)


def setting_in_effect(as_user: Any, access_token: str) -> Check:
    """Waits until Cognito is seen to act on the replica's authenticator-app setting.

    The condition: `AssociateSoftwareToken`, for a user of the replica who is signed in,
    answered `SETTING_ANSWERS_IN_A_ROW` times in a row. Only the pool's own "not enabled"
    answer (`SETTING_NOT_IN_EFFECT`) is waited out, and only for `SETTING_WAIT_SECONDS`;
    any other refusal ends the wait at once and fails it by name. The secrets it is handed
    are never verified, so the user it asks for has no authenticator app afterwards.

    Several answers in a row are evidence, not proof, that every part of Cognito has the
    setting. If a rehearsal is refused all the same, its own check fails and names the call."""
    started, answered, refused = _now(), 0, 0
    while True:
        try:
            as_user.associate_software_token(AccessToken=access_token)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code"))
            if code != SETTING_NOT_IN_EFFECT:
                outcome = f"refused:{code} at AssociateSoftwareToken"
                break
            answered, refused = 0, refused + 1
        else:
            answered += 1
            if answered >= SETTING_ANSWERS_IN_A_ROW:
                outcome = IN_EFFECT
                break
        if _now() - started >= SETTING_WAIT_SECONDS:
            outcome = (
                f"never: AssociateSoftwareToken was not answered {SETTING_ANSWERS_IN_A_ROW} "
                f"times in a row within {SETTING_WAIT_SECONDS:.0f} seconds; Cognito still "
                f"answered {SETTING_NOT_IN_EFFECT}"
            )
            break
        time.sleep(WAIT_STEP_SECONDS)
    return Check(
        "replica: Cognito acts on the authenticator-app setting before it is used",
        IN_EFFECT,
        outcome,
        note=f"waited {_now() - started:.0f} seconds; refused as not enabled {refused} times",
    )


def _set_up_app(
    as_user: Any, session: str, finish: Callable[[str], dict[str, Any]]
) -> tuple[str, dict[str, Any]]:
    """Sets up an authenticator app from an `MFA_SETUP` challenge, as Cognito's own page does:
    a secret is asked for, its first code is verified, and the challenge is answered
    (`finish`, with the session the verification returned). Each call is made once. A
    refusal names the call that was refused."""
    call = "AssociateSoftwareToken"
    try:
        associated = as_user.associate_software_token(Session=session)
        call = "VerifySoftwareToken"
        verified = as_user.verify_software_token(
            Session=associated["Session"], UserCode=totp(associated["SecretCode"])
        )
        call = "RespondToAuthChallenge"
        answer = finish(verified["Session"])
    except ClientError as exc:
        return f"refused:{exc.response.get('Error', {}).get('Code')} at {call}", {}
    if answer.get("AuthenticationResult"):
        return "signed_in", answer
    return f"challenge:{answer.get('ChallengeName')}", answer


def mfa_rehearsal(
    cognito: Any, as_user: Any, *, pool_id: str, client_id: str, tenant_attribute: str
) -> list[Check]:
    """The tenant pool's move from optional to required MFA, rehearsed on the replica pool
    (owner, 2026-12-13): the move is accepted in place; a user who has no authenticator app
    is then asked to set one up at sign-in, can do so, and is signed in; and the way back is
    accepted. The replica starts as the tenant pool was made: optional, the authenticator
    app its one factor. Nothing of a deployed pool is changed."""
    found = [
        Check(
            "replica: starts with MFA optional, as the tenant pool was made",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_OPTIONAL),
        )
    ]
    email = f"no-mfa-{secrets.token_hex(4)}@example.invalid"
    password = f"Aa1!{secrets.token_urlsafe(24)}"
    cognito.admin_create_user(
        UserPoolId=pool_id,
        Username=email,
        MessageAction="SUPPRESS",
        UserAttributes=[
            {"Name": "email", "Value": email},
            {"Name": "email_verified", "Value": "true"},
            {"Name": tenant_attribute, "Value": str(uuid.uuid4())},
        ],
    )
    cognito.admin_set_user_password(
        UserPoolId=pool_id, Username=email, Password=password, Permanent=True
    )

    def sign_in() -> dict[str, Any]:
        answer: dict[str, Any] = cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
        return answer

    def outcome(call: Callable[[], dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        try:
            answer = call()
        except ClientError as exc:
            return f"refused:{exc.response.get('Error', {}).get('Code')}", {}
        if answer.get("AuthenticationResult"):
            return "signed_in", answer
        return f"challenge:{answer.get('ChallengeName')}", answer

    found.append(
        Check(
            "replica: with MFA optional, a user without an authenticator app is signed in",
            "signed_in",
            outcome(sign_in)[0],
        )
    )
    found.append(
        Check(
            "replica: the pool moves from optional to required MFA in place",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_ON),
        )
    )
    asked, challenge = outcome(sign_in)
    found.append(
        Check(
            "replica: with MFA required, that user is asked to set up an authenticator app",
            "challenge:MFA_SETUP",
            asked,
        )
    )

    def finish(session: str) -> dict[str, Any]:
        done: dict[str, Any] = cognito.admin_respond_to_auth_challenge(
            UserPoolId=pool_id,
            ClientId=client_id,
            ChallengeName="MFA_SETUP",
            Session=session,
            ChallengeResponses={"USERNAME": email},
        )
        return done

    found.append(
        Check(
            "replica: the user sets it up from that challenge and is signed in",
            "signed_in",
            _set_up_app(as_user, challenge["Session"], finish)[0]
            if challenge.get("Session")
            else "not_offered",
        )
    )
    found.append(
        Check(
            "replica: at the next sign-in that user is asked for the code",
            "challenge:SOFTWARE_TOKEN_MFA",
            outcome(sign_in)[0],
        )
    )
    found.append(
        Check(
            "replica: the way back (required to optional) is accepted in place",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_OPTIONAL),
        )
    )
    return found


# --- A newly invited user: the pool, and what the pre-token trigger concludes ----------------
#
# Found on 2026-12-14, the day the tenant pool began to require MFA: a newly invited user set
# up an authenticator app on Cognito's own page, the pre-token trigger gave their token
# `mfa: false`, and the portal had them set up a second one. The seven checks above had
# passed: they ask Cognito alone. These ask Cognito and the trigger's rule together.

PASSED, NOT_PASSED = "passed_mfa", "no_mfa"
# The claim the trigger adds (`assay_api.claims.MFA_CLAIM`; a unit test holds the two equal).
# Not imported: this module is also in the isolation Lambda's image, which has no API code.
MFA_CLAIM = "mfa"
# Whether a session of this user in this pool passed MFA, and why: the trigger's own rule.
Rule = Callable[[str, str, Any], tuple[bool, str]]


def trigger_rule() -> Rule:
    """The pre-token trigger's own rule (`assay_api.cognito_pre_token.passed_mfa`), from the
    source its image is built from. Imported here and not at the top: only the run on the
    owner's machine has the API's code. The trigger's module sets the root logger's level for
    its Lambda; that is put back."""
    import logging

    root = logging.getLogger()
    level = root.level
    try:
        from assay_api import cognito_pre_token
    finally:
        root.setLevel(level)
    return cognito_pre_token.passed_mfa


def _verdict(rule: Rule, cognito: Any, pool_id: str, username: str) -> str:
    return PASSED if rule(pool_id, username, cognito)[0] else NOT_PASSED


def _step(call: Callable[[], dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """One step of a sign-in: signed in, the challenge Cognito answered with, or its refusal."""
    try:
        answer = call()
    except ClientError as exc:
        return f"refused:{exc.response.get('Error', {}).get('Code')}", {}
    if answer.get("AuthenticationResult"):
        return "signed_in", answer
    return f"challenge:{answer.get('ChallengeName')}", answer


def invited_user_rehearsal(
    cognito: Any,
    as_user: Any,
    *,
    pool_id: str,
    client_id: str,
    tenant_attribute: str,
    rule: Rule,
) -> list[Check]:
    """A newly invited user's first sign-in to a pool that requires MFA, by the challenges
    managed login walks a user through (a new password, then an authenticator app), and then
    **what the pre-token trigger's rule says of that user**: the session passed MFA, so the
    portal has nothing to set up. Then the backstop, with the pool optional again: a user
    with no authenticator app did not pass MFA, and cannot make the rule say otherwise by
    turning the setting on for themselves. The replica ends optional, as it began."""
    found = [
        Check(
            "replica (invited user): the pool requires MFA",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_ON),
        )
    ]

    def create(prefix: str, **password: str) -> str:
        email = f"{prefix}-{secrets.token_hex(4)}@example.invalid"
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            MessageAction="SUPPRESS",
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
                {"Name": tenant_attribute, "Value": str(uuid.uuid4())},
            ],
            **password,
        )
        return email

    def sign_in(email: str, password: str) -> tuple[str, dict[str, Any]]:
        return _step(
            lambda: cognito.admin_initiate_auth(
                UserPoolId=pool_id,
                ClientId=client_id,
                AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
        )

    def respond(name: str, session: str, **responses: str) -> dict[str, Any]:
        answer: dict[str, Any] = cognito.admin_respond_to_auth_challenge(
            UserPoolId=pool_id,
            ClientId=client_id,
            ChallengeName=name,
            Session=session,
            ChallengeResponses=responses,
        )
        return answer

    # An invitation: a temporary password, as the portal's "Invite user" makes one.
    temporary = f"Tt1!{secrets.token_urlsafe(24)}"
    password = f"Aa1!{secrets.token_urlsafe(24)}"
    invited = create("invited", TemporaryPassword=temporary)
    first, asked = sign_in(invited, temporary)
    found.append(
        Check(
            "replica: a newly invited user is first asked for a new password",
            "challenge:NEW_PASSWORD_REQUIRED",
            first,
        )
    )
    second, setup = (
        _step(
            lambda: respond(
                "NEW_PASSWORD_REQUIRED", asked["Session"], USERNAME=invited, NEW_PASSWORD=password
            )
        )
        if asked.get("Session")
        else ("not_offered", {})
    )
    found.append(
        Check(
            "replica: then, in the same sign-in, to set up an authenticator app",
            "challenge:MFA_SETUP",
            second,
        )
    )

    completed = (
        _set_up_app(
            as_user,
            setup["Session"],
            lambda session: respond("MFA_SETUP", session, USERNAME=invited),
        )[0]
        if setup.get("Session")
        else "not_offered"
    )
    found.append(
        Check(
            "replica: the invited user sets it up once and is signed in",
            "signed_in",
            completed,
        )
    )
    # The check that fails on the trigger as it was: Cognito does not list an authenticator
    # app set up this way among the user's MFA settings, and the trigger read only those.
    # It is about a session that exists: with no completed sign-in there is none to judge,
    # and the rule is not asked (in a pool that requires MFA it would say "passed" of anyone).
    found.append(
        Check(
            "replica: the pre-token trigger's rule says that user's session passed MFA",
            PASSED,
            _verdict(rule, cognito, pool_id, invited)
            if completed == "signed_in"
            else f"not_judged: the set-up did not end in a sign-in ({completed})",
        )
    )

    found.append(
        Check(
            "replica (invited user): the pool is optional again",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_OPTIONAL),
        )
    )
    plain = create("no-app")
    cognito.admin_set_user_password(
        UserPoolId=pool_id, Username=plain, Password=password, Permanent=True
    )
    found.append(
        Check(
            "replica: with MFA optional, the rule says a user without an authenticator app "
            "did not pass MFA",
            NOT_PASSED,
            _verdict(rule, cognito, pool_id, plain),
        )
    )
    entered, tokens = sign_in(plain, password)
    token = (tokens.get("AuthenticationResult") or {}).get("AccessToken")
    if token:
        # What the portal's own set-up screen sends last, here with nothing set up. Whatever
        # Cognito answers, the rule's verdict afterwards is what is judged.
        with contextlib.suppress(ClientError):
            as_user.set_user_mfa_preference(
                AccessToken=token,
                SoftwareTokenMfaSettings={"Enabled": True, "PreferredMfa": True},
            )
    found.append(
        Check(
            "replica: that user cannot make the rule say otherwise by turning the setting "
            "on for themselves",
            NOT_PASSED,
            _verdict(rule, cognito, pool_id, plain) if token else f"not_signed_in:{entered}",
        )
    )
    return found


# --- A first sign-in outside Cognito's page: the set-up client (owner, 2026-12-20) ------------
#
# AWS documents the path. InitiateAuth, on the `MFA_SETUP` challenge: "use the session returned
# in this challenge from `InitiateAuth` or `AdminInitiateAuth` as an input to
# `AssociateSoftwareToken`. Then, use the session returned by `VerifySoftwareToken` as an input
# to `RespondToAuthChallenge` ... to complete sign-in." And the TOTP page: "Amazon Cognito
# doesn't issue one-time tokens to an administrator-created user who signs in with the
# InitiateAuth or AdminInitiateAuth API operations. After your user succeeds in the challenge to
# set their initial password ... Amazon Cognito immediately challenges the user to set up MFA."
#
# What the replica adds: the same through the public calls on a client that allows the plain
# password flow alone, what such a client refuses, and three things AWS's pages do not say
# (a flow that stops after the code is verified, a set-up that is abandoned, a session that
# has expired).
SETUP_FLOWS = ["ALLOW_USER_PASSWORD_AUTH"]
PASSWORD_FLOW = "USER_PASSWORD_AUTH"
OTHER_FLOWS = ("USER_SRP_AUTH", "CUSTOM_AUTH", "USER_AUTH")
EXISTENCE_PREVENTED = "ENABLED"
# The least Cognito allows for a challenge's session, in minutes; and how long past it the
# run waits before it uses a session that should have expired.
SETUP_SESSION_MINUTES = 3
SETUP_EXPIRY_MARGIN_SECONDS = 20.0
WRONG_PASSWORD = "NotAuthorizedException"
WRONG_CODE = "CodeMismatchException"
SESSION_EXPIRED = "NotAuthorizedException"
NOT_OFFERED = "not_offered"
THE_SETUP_CLIENT = "the set-up client"


def _verify_app(as_user: Any, session: str) -> tuple[str, str, str]:
    """The first two calls of a set-up from an `MFA_SETUP` challenge, each made once: a
    secret is asked for with the challenge's session, and its first code is verified.
    Answers what Cognito said (`verified:SUCCESS`, or the refusal with the call it was
    at), the session the verification returned, and the secret."""
    call = "AssociateSoftwareToken"
    try:
        associated = as_user.associate_software_token(Session=session)
        call = "VerifySoftwareToken"
        secret = str(associated["SecretCode"])
        verified = as_user.verify_software_token(
            Session=associated["Session"], UserCode=totp(secret)
        )
    except ClientError as exc:
        return f"refused:{exc.response.get('Error', {}).get('Code')} at {call}", "", ""
    return f"verified:{verified.get('Status')}", str(verified.get("Session") or ""), secret


def _wrong_code(secret: str) -> str:
    """Six digits that are not the app's code now, nor in the window before or after."""
    now = time.time()
    right = {totp(secret, now + shift) for shift in (-30, 0, 30)}
    return next(code for code in ("000000", "111111", "222222", "333333") if code not in right)


def _token_client(tokens: dict[str, Any]) -> str | None:
    """The `client_id` claim of an access token, read and not verified: it is our own
    replica's token, and only which client it names is asked."""
    token = (tokens.get("AuthenticationResult") or {}).get("AccessToken")
    if not isinstance(token, str) or token.count(".") != 2:
        return None
    payload = token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return None
    found = claims.get("client_id") if isinstance(claims, dict) else None
    return found if isinstance(found, str) else None


def _refusal(call: Callable[[], object]) -> tuple[str, str]:
    """Cognito's answer by name, and its words."""
    try:
        call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        return str(error.get("Code", "")) or "an error with no code", str(error.get("Message", ""))
    return ALLOWED, ""


def setup_client_rehearsal(
    cognito: Any,
    as_anyone: Any,
    *,
    pool_id: str,
    portal_client_id: str,
    real_client: dict[str, Any],
    tenant_attribute: str,
    session_expiry: bool = False,
) -> list[Check]:
    """A first sign-in made outside Cognito's page, on a set-up-only client of the replica
    (owner, 2026-12-20). `as_anyone` makes every sign-in call with no credentials, as a
    browser would. `session_expiry`: also wait out the client's session time and use an old
    challenge (three minutes; only `--replica-only` asks for it). The replica ends optional,
    as it began. Nothing of a deployed pool or client is changed."""
    label = "replica (set-up client)"
    found = [
        Check(f"{label}: the pool requires MFA", ACCEPTED, _mfa_move(cognito, pool_id, MFA_ON))
    ]
    made = "made"
    try:
        setup_id = cognito.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName=SETUP_CLIENT_NAME,
            GenerateSecret=False,
            ExplicitAuthFlows=SETUP_FLOWS,
            PreventUserExistenceErrors=EXISTENCE_PREVENTED,
            AuthSessionValidity=SETUP_SESSION_MINUTES,
            # No more than the portal's own client may read or write.
            ReadAttributes=real_client.get("ReadAttributes", []),
            WriteAttributes=real_client.get("WriteAttributes", []),
        )["UserPoolClient"]["ClientId"]
        stored = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=setup_id)[
            "UserPoolClient"
        ]
    except ClientError as exc:
        made = f"refused:{exc.response.get('Error', {}).get('Code')}"
    if made != "made":
        found.append(Check(f"{label}: it is made with the plain password flow alone", "made", made))
        found.append(
            Check(
                f"{label}: the pool is optional again",
                ACCEPTED,
                _mfa_move(cognito, pool_id, MFA_OPTIONAL),
            )
        )
        return found
    found.append(
        Check(
            f"{label}: it allows the plain password flow and nothing else, with "
            "user-existence errors prevented",
            f"{', '.join(SETUP_FLOWS)}; existence errors {EXISTENCE_PREVENTED}; "
            f"session {SETUP_SESSION_MINUTES} minutes",
            f"{', '.join(sorted(stored.get('ExplicitAuthFlows') or [])) or 'no flows'}; "
            f"existence errors {stored.get('PreventUserExistenceErrors')}; "
            f"session {stored.get('AuthSessionValidity')} minutes",
        )
    )
    nobody = f"nobody-{secrets.token_hex(6)}@example.invalid"
    parameters: dict[str, dict[str, str]] = {
        "USER_SRP_AUTH": {"USERNAME": nobody, "SRP_A": "a" * 512},
        "CUSTOM_AUTH": {"USERNAME": nobody},
        "USER_AUTH": {"USERNAME": nobody},
    }
    found += [
        Check(
            f"{label}: programmatic sign-in with {flow}",
            FLOW_REFUSED,
            _flow_answer(_sign_in(as_anyone, setup_id, flow, parameters[flow])),
        )
        for flow in OTHER_FLOWS
    ]

    def create(prefix: str) -> tuple[str, str]:
        """An invited user: an email and its temporary password."""
        email = f"{prefix}-{secrets.token_hex(4)}@example.invalid"
        temporary = f"Tt1!{secrets.token_urlsafe(24)}"
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            MessageAction="SUPPRESS",
            TemporaryPassword=temporary,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
                {"Name": tenant_attribute, "Value": str(uuid.uuid4())},
            ],
        )
        return email, temporary

    def enter(email: str, password: str) -> tuple[str, dict[str, Any]]:
        """The public sign-in: an email and a password, sent as they are."""
        return _step(
            lambda: as_anyone.initiate_auth(
                ClientId=setup_id,
                AuthFlow=PASSWORD_FLOW,
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
        )

    def respond(name: str, session: str, **responses: str) -> dict[str, Any]:
        answer: dict[str, Any] = as_anyone.respond_to_auth_challenge(
            ClientId=setup_id, ChallengeName=name, Session=session, ChallengeResponses=responses
        )
        return answer

    def to_set_up(email: str, temporary: str, password: str) -> tuple[str, str, dict[str, Any]]:
        """A new user's first two steps: the temporary password, then the new one. Answers
        what each step met, and the last answer."""
        first, asked = enter(email, temporary)
        if not asked.get("Session"):
            return first, NOT_OFFERED, {}
        second, setup = _step(
            lambda: respond(
                "NEW_PASSWORD_REQUIRED", asked["Session"], USERNAME=email, NEW_PASSWORD=password
            )
        )
        return first, second, setup

    def offered(step: str, answer: dict[str, Any]) -> str:
        """The session of a set-up challenge, or nothing if the step met anything else."""
        return str(answer.get("Session") or "") if step == "challenge:MFA_SETUP" else ""

    def finish(email: str, session: str) -> tuple[str, dict[str, Any]]:
        """The whole set-up from a set-up challenge's session, to the tokens."""
        verified, after, _ = _verify_app(as_anyone, session)
        if not after:
            return verified, {}
        return _step(lambda: respond("MFA_SETUP", after, USERNAME=email))

    password = f"Aa1!{secrets.token_urlsafe(24)}"

    # The user whose challenge is left to expire begins first, so that the wait at the end
    # is only what is left of the client's session time.
    expiring, began = "", _now()
    expiring_setup: dict[str, Any] = {}
    if session_expiry:
        expiring, temporary = create("expiring")
        _, second, expiring_setup = to_set_up(expiring, temporary, password)
        expiring_setup = expiring_setup if offered(second, expiring_setup) else {}
        began = _now()

    # An unknown email and a wrong password: the same answer in the same words.
    known, _ = create("known")
    unknown_code, unknown_words = _refusal(
        _sign_in(as_anyone, setup_id, PASSWORD_FLOW, {"USERNAME": nobody, "PASSWORD": password})
    )
    wrong_code, wrong_words = _refusal(
        _sign_in(as_anyone, setup_id, PASSWORD_FLOW, {"USERNAME": known, "PASSWORD": password})
    )
    alike = "the same words" if unknown_words == wrong_words else "other words"
    found.append(
        Check(
            f"{label}: an unknown email and a wrong password are answered alike",
            f"{WRONG_PASSWORD}, {WRONG_PASSWORD}, the same words",
            f"{unknown_code}, {wrong_code}, {alike}",
        )
    )

    # 1. A new user, start to finish, by the public calls.
    invited, temporary = create("first")
    first, second, setup = to_set_up(invited, temporary, password)
    found.append(
        Check(
            f"{label}: a new user's temporary password is answered with the new-password challenge",
            "challenge:NEW_PASSWORD_REQUIRED",
            first,
        )
    )
    found.append(
        Check(
            f"{label}: then, with no token, the set-up challenge",
            "challenge:MFA_SETUP",
            second,
        )
    )
    session = offered(second, setup)
    verified, after, secret = _verify_app(as_anyone, session) if session else (NOT_OFFERED, "", "")
    completed, tokens = (
        _step(lambda: respond("MFA_SETUP", after, USERNAME=invited)) if after else (verified, {})
    )
    found.append(
        Check(
            f"{label}: the app is set up from the challenge's session and the user is signed in",
            "signed_in",
            completed,
        )
    )
    named = _token_client(tokens)
    found.append(
        Check(
            f"{label}: the token names the set-up client, which the API's verifier does not accept",
            THE_SETUP_CLIENT,
            THE_SETUP_CLIENT
            if named == setup_id
            else "the portal's client"
            if named == portal_client_id
            else "no token"
            if named is None
            else "another client",
        )
    )

    # 2. The pool's rule on this flow: a user with an app is asked for its code.
    again, asked = enter(invited, password) if completed == "signed_in" else (NOT_OFFERED, {})
    found.append(
        Check(
            f"{label}: a user with an app is asked for its code, and given no token without it",
            "challenge:SOFTWARE_TOKEN_MFA",
            again,
        )
    )
    found.append(
        Check(
            f"{label}: a wrong code is refused",
            f"refused:{WRONG_CODE}",
            _step(
                lambda: respond(
                    "SOFTWARE_TOKEN_MFA",
                    asked["Session"],
                    USERNAME=invited,
                    SOFTWARE_TOKEN_MFA_CODE=_wrong_code(secret),
                )
            )[0]
            if asked.get("Session") and secret
            else NOT_OFFERED,
        )
    )

    # 3. A flow that stops once the code is verified: no final answer is sent.
    stopped, temporary = create("stopped")
    _, second, setup = to_set_up(stopped, temporary, password)
    session = offered(second, setup)
    verified, after, _ = _verify_app(as_anyone, session) if session else (NOT_OFFERED, "", "")
    found.append(
        Check(
            f"{label}: the code is verified, and the flow stops there with no token issued",
            "verified:SUCCESS",
            verified,
        )
    )
    found.append(
        Check(
            f"{label}: the app is registered all the same: the next sign-in asks for its code",
            "challenge:SOFTWARE_TOKEN_MFA",
            enter(stopped, password)[0] if after else NOT_OFFERED,
        )
    )
    found.append(
        Check(
            f"{label}: and that user's new password stands",
            "CONFIRMED",
            str(cognito.admin_get_user(UserPoolId=pool_id, Username=stopped).get("UserStatus")),
        )
    )

    # 4. A set-up abandoned after the new password.
    abandoned, temporary = create("abandoned")
    to_set_up(abandoned, temporary, password)
    found.append(
        Check(
            f"{label}: after an abandoned set-up the temporary password is no longer accepted",
            f"refused:{WRONG_PASSWORD}",
            enter(abandoned, temporary)[0],
        )
    )
    resumed, setup = enter(abandoned, password)
    found.append(
        Check(
            f"{label}: and the new password resumes at the set-up challenge",
            "challenge:MFA_SETUP",
            resumed,
        )
    )
    found.append(
        Check(
            f"{label}: from which the set-up is finished",
            "signed_in",
            finish(abandoned, offered(resumed, setup))[0]
            if offered(resumed, setup)
            else NOT_OFFERED,
        )
    )

    # 5. A challenge older than the client's session time (only when asked: it waits).
    if session_expiry:
        wait = max(0.0, SETUP_SESSION_MINUTES * 60 + SETUP_EXPIRY_MARGIN_SECONDS - (_now() - began))
        time.sleep(wait)
        old = str(expiring_setup.get("Session") or "")
        found.append(
            Check(
                f"{label}: a set-up challenge older than the client's "
                f"{SETUP_SESSION_MINUTES} minutes is refused",
                SESSION_EXPIRED,
                _answer(lambda: as_anyone.associate_software_token(Session=old))
                if old
                else NOT_OFFERED,
                note=f"waited {wait:.0f} seconds",
            )
        )
        restarted, setup = enter(expiring, password)
        found.append(
            Check(
                f"{label}: and that user starts again at the set-up challenge and finishes",
                "signed_in",
                finish(expiring, offered(restarted, setup))[0]
                if offered(restarted, setup)
                else restarted,
            )
        )

    found.append(
        Check(
            f"{label}: the pool is optional again",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_OPTIONAL),
        )
    )
    return found


# --- The deployed set-up client (owner, 2026-12-21) ---------------------------------------------
#
# The tenant pool's second app client, which the portal's set-up page uses. What it must be is
# what the replica's was (above), with the longest challenge session Cognito allows and the
# shortest tokens. The numbers are the program's (assay_infra.auth.SETUP_*); a unit test holds
# the two together, because this module is also in an image that has no infra code.
DEPLOYED_SETUP_SESSION_MINUTES = 15
DEPLOYED_SETUP_TOKENS = "access 5 minutes, id 5 minutes, refresh 60 minutes, revocation on"
NO_MANAGED_LOGIN = "no OAuth flow, no callback address, no sign-out address"
SETUP_LABEL = "tenant set-up client"


def _validity(client: dict[str, Any]) -> str:
    units = client.get("TokenValidityUnits") or {}

    def one(name: str, key: str, unit_key: str, default: str) -> str:
        return f"{name} {client.get(key)} {units.get(unit_key, default)}"

    return (
        f"{one('access', 'AccessTokenValidity', 'AccessToken', 'hours')}, "
        f"{one('id', 'IdTokenValidity', 'IdToken', 'hours')}, "
        f"{one('refresh', 'RefreshTokenValidity', 'RefreshToken', 'days')}, "
        f"revocation {'on' if client.get('EnableTokenRevocation') else 'off'}"
    )


def _managed_login(client: dict[str, Any]) -> str:
    found = []
    if client.get("AllowedOAuthFlowsUserPoolClient") or client.get("AllowedOAuthFlows"):
        found.append(f"OAuth flows {sorted(client.get('AllowedOAuthFlows') or [])}")
    if client.get("CallbackURLs"):
        found.append(f"{len(client['CallbackURLs'])} callback address(es)")
    if client.get("LogoutURLs"):
        found.append(f"{len(client['LogoutURLs'])} sign-out address(es)")
    return "; ".join(found) or NO_MANAGED_LOGIN


def _unknown_user(as_anyone: Any, client_id: str) -> str:
    """The plain password flow for a user that does not exist: nobody is signed in and no
    trigger runs. With user-existence errors prevented, Cognito answers as it answers a wrong
    password."""
    name = f"nobody-{secrets.token_hex(6)}@example.invalid"
    try:
        response = as_anyone.initiate_auth(
            ClientId=client_id,
            AuthFlow=PASSWORD_FLOW,
            AuthParameters={"USERNAME": name, "PASSWORD": f"Aa1!{secrets.token_urlsafe(12)}"},
        )
    except ClientError as exc:
        return str(exc.response.get("Error", {}).get("Code"))
    if "AuthenticationResult" in response:
        return "ALLOWED: tokens issued"
    return f"ALLOWED: challenge {response.get('ChallengeName', 'unknown')}"


def deployed_setup_client(
    cognito: Any,
    as_anyone: Any,
    *,
    pool_id: str,
    portal_client_id: str,
    setup_client_id: str,
) -> list[Check]:
    """The tenant pool's set-up client as it is deployed. Reads, and sign-in calls for a user
    that does not exist: nothing is changed, nobody is signed in, and no trigger runs."""
    label = SETUP_LABEL

    def described(client_id: str) -> dict[str, Any]:
        found: dict[str, Any] = cognito.describe_user_pool_client(
            UserPoolId=pool_id, ClientId=client_id
        )["UserPoolClient"]
        return found

    try:
        setup, portal = described(setup_client_id), described(portal_client_id)
    except ClientError as exc:
        return [
            Check(
                f"{label}: it is one of the tenant pool's app clients",
                "read",
                f"not read:{exc.response.get('Error', {}).get('Code')}",
            )
        ]
    checks = [
        Check(
            f"{label}: it allows the plain password flow and nothing else, with "
            "user-existence errors prevented",
            f"{', '.join(SETUP_FLOWS)}; existence errors {EXISTENCE_PREVENTED}; "
            f"session {DEPLOYED_SETUP_SESSION_MINUTES} minutes",
            f"{', '.join(sorted(setup.get('ExplicitAuthFlows') or [])) or 'no flows'}; "
            f"existence errors {setup.get('PreventUserExistenceErrors')}; "
            f"session {setup.get('AuthSessionValidity')} minutes",
        ),
        Check(f"{label}: managed login cannot use it", NO_MANAGED_LOGIN, _managed_login(setup)),
        Check(
            f"{label}: its tokens last the shortest Cognito allows",
            DEPLOYED_SETUP_TOKENS,
            _validity(setup),
        ),
        Check(
            f"{label}: it has no secret, and reads and writes no more than the portal client",
            "no secret; no more",
            (
                ("a secret" if setup.get("ClientSecret") else "no secret")
                + "; "
                + (
                    "no more"
                    if set(setup.get("ReadAttributes") or [])
                    <= set(portal.get("ReadAttributes") or [])
                    and sorted(setup.get("WriteAttributes") or []) == ALLOWED_WRITES
                    else f"reads {sorted(setup.get('ReadAttributes') or [])}, "
                    f"writes {sorted(setup.get('WriteAttributes') or [])}"
                )
            ),
        ),
    ]
    nobody = f"nobody-{secrets.token_hex(6)}@example.invalid"
    parameters: dict[str, dict[str, str]] = {
        "USER_SRP_AUTH": {"USERNAME": nobody, "SRP_A": "a" * 512},
        "CUSTOM_AUTH": {"USERNAME": nobody},
        "USER_AUTH": {"USERNAME": nobody},
    }
    checks += [
        Check(
            f"{label}: programmatic sign-in with {flow}",
            FLOW_REFUSED,
            _flow_answer(_sign_in(as_anyone, setup_client_id, flow, parameters[flow])),
        )
        for flow in OTHER_FLOWS
    ]
    checks.append(
        Check(
            f"{label}: an email that is no user's is answered as a wrong password is",
            WRONG_PASSWORD,
            _unknown_user(as_anyone, setup_client_id),
        )
    )
    try:
        listed = sorted(
            str(c.get("ClientId"))
            for page in cognito.get_paginator("list_user_pool_clients").paginate(
                UserPoolId=pool_id, MaxResults=60
            )
            for c in page.get("UserPoolClients", [])
        )
        others = len(set(listed) - {portal_client_id, setup_client_id})
        clients = (
            "the portal's and the set-up one"
            if others == 0 and len(listed) == 2
            else (f"{len(listed)} clients, {others} of them neither")
        )
    except ClientError as exc:
        clients = f"not listed:{exc.response.get('Error', {}).get('Code')}"
    checks.append(
        Check(
            "tenant pool: its app clients are the portal's and the set-up one, and no other",
            "the portal's and the set-up one",
            clients,
        )
    )
    return checks


def deployed_trigger(
    lambda_client: Any, *, function_name: str, tenant_pool: str, region: str, tenant_required: bool
) -> list[Check]:
    """The deployed pre-token trigger, asked directly what it would say of a session of the
    deployed tenant pool: its image, its role's permissions and the pool's setting together.
    No sign-in is made and no token is issued: the function is handed an event of the shape
    Cognito sends, for a user that does not exist and a made-up tenant ID, and only reads.
    A pool that requires MFA must be answered `mfa: true`; a pool that does not, `false` for
    a user nobody knows."""
    event = {
        "version": "2",
        "triggerSource": "IsolationRun_NoSignIn",
        "region": region,
        "userPoolId": tenant_pool,
        "userName": f"isolation-{secrets.token_hex(8)}",
        "callerContext": {"awsSdkVersion": "isolation-run", "clientId": "isolation-run"},
        "request": {
            "userAttributes": {TENANT_ATTRIBUTE: str(uuid.uuid4())},
            "groupConfiguration": {},
            "scopes": [],
        },
        "response": {"claimsAndScopeOverrideDetails": None},
    }
    try:
        answer = lambda_client.invoke(
            FunctionName=function_name, Payload=json.dumps(event).encode()
        )
        if answer.get("FunctionError"):
            outcome = "the trigger raised an error"
        else:
            details = json.loads(answer["Payload"].read())["response"][
                "claimsAndScopeOverrideDetails"
            ]
            claims = details["accessTokenGeneration"]["claimsToAddOrOverride"]
            outcome = f"mfa:{json.dumps(claims.get(MFA_CLAIM))}"
    except ClientError as exc:
        outcome = f"not invoked:{exc.response.get('Error', {}).get('Code')}"
    except KeyError, TypeError, ValueError:
        outcome = "an answer that is not the trigger's"
    return [
        Check(
            "deployed: the pre-token trigger's answer for a session of the tenant pool",
            "mfa:true" if tenant_required else "mfa:false",
            outcome,
        )
    ]


# --- The invitation email ---------------------------------------------------------------------

# The invitation for a portal at this address, in a pool whose temporary passwords last this
# many days and whose sign-in pages are at this host, as Cognito's API names its three fields
# (`assay_infra.invitation`, handed in by the run: this module is also in the isolation
# Lambda's image, which has no infra code).
Invitation = Callable[[str, int, str], dict[str, str]]
# One writer for every pool, or one for each kind of pool ("tenant", "platform").
Invitations = Invitation | Mapping[str, Invitation]
AS_WRITTEN = "as_written"
# The invitation names the pool's sign-in host (owner, 2026-12-19): a pool that reports none
# cannot be written one.
NO_SIGN_IN_ADDRESS = "the pool reports no sign-in address"


def _writer(invitation: Invitations, kind: str) -> Invitation:
    """The program's invitation for a pool of this kind: one writer for every pool, or one
    for each kind (since 2026-12-21 the tenant pool's links to the portal's set-up page,
    and the platform pool's does not)."""
    if callable(invitation):
        return invitation
    return invitation[kind]


def _stored_invitation(pool: dict[str, Any]) -> dict[str, str]:
    return dict((pool.get("AdminCreateUserConfig") or {}).get("InviteMessageTemplate") or {})


def _pools_invitation(
    pool: dict[str, Any], client: dict[str, Any], write: Invitation
) -> dict[str, str]:
    """What the program writes for this pool, from the pool's own facts: the host its portal
    client calls back to, its own temporary-password days, and the sign-in host it reports
    as its own (`CustomDomain`)."""
    host = urlsplit((client.get("CallbackURLs") or [""])[0]).netloc
    days = int(pool["Policies"]["PasswordPolicy"]["TemporaryPasswordValidityDays"])
    return write(f"https://{host}/", days, str(pool.get("CustomDomain") or ""))


def _compared(stored: dict[str, str], wanted: dict[str, str]) -> str:
    if stored == wanted:
        return AS_WRITTEN
    if not stored:
        return "no invitation of its own"
    differing = sorted(key for key in {*stored, *wanted} if stored.get(key) != wanted.get(key))
    return "differs in " + ", ".join(differing)


def deployed_invitations(
    cognito: Any, clients: dict[str, tuple[str, str]], write: Invitations
) -> list[Check]:
    """Each deployed pool's invitation is the program's, for that pool's own portal address
    and days. Reads only."""
    found = []
    for kind, (pool_id, client_id) in sorted(clients.items()):
        pool = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"]
        client = cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=client_id)[
            "UserPoolClient"
        ]
        found.append(
            Check(
                f"{kind} pool: the invitation is the program's, with its portal's address "
                "and its own days",
                AS_WRITTEN,
                _compared(
                    _stored_invitation(pool),
                    _pools_invitation(pool, client, _writer(write, kind)),
                )
                if pool.get("CustomDomain")
                else NO_SIGN_IN_ADDRESS,
            )
        )
    return found


# --- Our own sign-in addresses (owner, 2026-12-18) --------------------------------------------

# What a custom domain's security policy must read (`assay_infra.signin.ACCEPTED_TLS`; a unit
# test holds the two alike). Cognito's third value, TLS_V1, permits TLS 1.0.
ACCEPTED_TLS = ("TLS_V1_3_2025", "TLS_V1_2_2021")
MANAGED_LOGIN_VERSION = 2
AS_THE_STACK_SAYS = "as_the_stack_says"
TLS_ACCEPTED = "TLS_V1_2_2021_or_stricter"
ON_ITS_SIGN_IN_ADDRESS = "on_its_sign_in_address"
# The addresses a browser is sent to must each be published, and on the sign-in address.
PUBLISHED = ("authorization_endpoint", "token_endpoint")
PUBLISHED_TIMEOUT_SECONDS = 20


# A pool's published OpenID configuration, by Region and pool ID.
Published = Callable[[str, str], dict[str, Any]]


def published_configuration(region: str, pool_id: str) -> dict[str, Any]:
    """The pool's OpenID configuration as anyone can read it: the page the portal follows to
    learn where to send a browser. A public page: no credentials are sent."""
    url = f"https://cognito-idp.{region}.amazonaws.com/{pool_id}/.well-known/openid-configuration"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=PUBLISHED_TIMEOUT_SECONDS) as response:  # noqa: S310  # nosec B310
        found: dict[str, Any] = json.loads(response.read())
    return found


def _domain_as_the_stack_says(
    pool: dict[str, Any], domain: dict[str, Any], *, pool_id: str, host: str, certificate: str
) -> str:
    """What differs between a pool's sign-in address in AWS and the stack's, or that nothing
    does. `domain` is empty when Cognito knows no domain of that name."""
    differing = []
    if pool.get("CustomDomain") != host:
        differing.append(f"the pool names {pool.get('CustomDomain') or 'no custom domain'}")
    if not domain:
        differing.append("no such domain")
    else:
        if domain.get("UserPoolId") != pool_id:
            differing.append("the domain is another pool's")
        if domain.get("Status") != "ACTIVE":
            differing.append(f"status {domain.get('Status')}")
        if (domain.get("CustomDomainConfig") or {}).get("CertificateArn") != certificate:
            differing.append("another certificate")
        if domain.get("ManagedLoginVersion") != MANAGED_LOGIN_VERSION:
            differing.append(f"managed login version {domain.get('ManagedLoginVersion')}")
    return "; ".join(differing) or AS_THE_STACK_SAYS


def _published_on(configuration: dict[str, Any], host: str) -> str:
    """Whether every sign-in and token address the pool publishes is on its sign-in
    address. The issuer and the key set are the pool's own (not `_endpoint` keys) and stay
    where they are."""
    elsewhere = []
    for key in PUBLISHED:
        if not isinstance(configuration.get(key), str):
            elsewhere.append(f"{key} is not published")
    for key, value in sorted(configuration.items()):
        if key.endswith("_endpoint") and isinstance(value, str):
            parts = urlsplit(value)
            if parts.scheme != "https" or parts.hostname != host:
                elsewhere.append(f"{key} is on {parts.hostname or 'no host'}")
    return "; ".join(elsewhere) or ON_ITS_SIGN_IN_ADDRESS


def deployed_sign_in(
    cognito: Any,
    pools: dict[str, tuple[str, str]],
    *,
    certificate: str,
    region: str,
    published: Published = published_configuration,
) -> list[Check]:
    """Each deployed pool's own sign-in address (`pools`: kind to pool ID and sign-in host,
    from the stack's outputs; `certificate`: the stack's sign-in certificate). Reads only:
    two descriptions and one public page a pool.

    Nothing is waited for here: the provider itself waits, during the update, until Cognito
    reports a new custom domain as active. A domain that is still being made when this runs
    fails its check by name ("status CREATING"), and the run is made again later."""
    found: list[Check] = []
    for kind, (pool_id, host) in sorted(pools.items()):
        pool = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"]
        domain = cognito.describe_user_pool_domain(Domain=host).get("DomainDescription") or {}
        found.append(
            Check(
                f"{kind} pool: its sign-in address is the stack's, active, under the stack's "
                "certificate, at managed login version 2",
                AS_THE_STACK_SAYS,
                _domain_as_the_stack_says(
                    pool, domain, pool_id=pool_id, host=host, certificate=certificate
                ),
            )
        )
        policy = (domain.get("CustomDomainConfig") or {}).get("SecurityPolicy")
        found.append(
            Check(
                f"{kind} pool: its sign-in address has a minimum TLS of TLS_V1_2_2021 or stricter",
                TLS_ACCEPTED,
                TLS_ACCEPTED if policy in ACCEPTED_TLS else f"reads:{policy or 'nothing'}",
                note=f"it reads {policy}" if policy in ACCEPTED_TLS else "",
            )
        )
        try:
            outcome = _published_on(published(region, pool_id), host)
        except (OSError, ValueError) as exc:
            outcome = f"could not be read: {type(exc).__name__}"
        found.append(
            Check(
                f"{kind} pool: the sign-in and token addresses it publishes are on its "
                "sign-in address",
                ON_ITS_SIGN_IN_ADDRESS,
                outcome,
            )
        )
    return found


def invitation_rehearsal(cognito: Any, *, pool_id: str, invitation: dict[str, str]) -> list[Check]:
    """The deploy's change to a pool, rehearsed on the replica, which sends email as the
    deployed pools do (Cognito's built-in sender): the invitation is set in place, on a pool
    that exists, and read back. Made straight after the replica is created and before
    anything else is set on it: `UpdateUserPool` puts every setting it is not given back to
    its default, and at that moment the replica has none of its own."""
    try:
        cognito.update_user_pool(
            UserPoolId=pool_id,
            DeletionProtection="INACTIVE",
            AdminCreateUserConfig={
                "AllowAdminCreateUserOnly": True,
                "InviteMessageTemplate": invitation,
            },
        )
        accepted = ACCEPTED
    except ClientError as exc:
        accepted = f"refused:{exc.response.get('Error', {}).get('Code')}"
    pool = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    sender = str((pool.get("EmailConfiguration") or {}).get("EmailSendingAccount"))
    return [
        Check(
            "replica: sends email with Cognito's built-in sender, as the deployed pools do",
            "COGNITO_DEFAULT",
            sender,
        ),
        Check(
            "replica: Cognito accepts the invitation in place with that sender",
            ACCEPTED,
            accepted,
        ),
        Check(
            "replica: Cognito stores the invitation as it was written",
            AS_WRITTEN,
            _compared(_stored_invitation(pool), invitation),
        ),
    ]


# --- After an admin's reset: the set-up client again (owner, 2026-12-21) -----------------------
#
# The portal's set-up page is also where a user goes after an admin reset their authenticator
# app. The reset is the API's own (assay_api.cognito_admin.reset_mfa): the app's secret is
# deleted and the user is signed out everywhere. The user's password stands.
SETUP_CLIENT_NAME = "replica-of-set-up-client"


def reset_rehearsal(
    cognito: Any, as_anyone: Any, *, pool_id: str, tenant_attribute: str
) -> list[Check]:
    """A user whose authenticator app was reset sets a new one up with their own password, on
    the set-up client the rehearsal before this one made. Every sign-in call is the public
    one. Each call is made once. The replica ends optional, as it began."""
    label = "replica (set-up client)"
    found = [
        Check(
            f"{label}: the pool requires MFA again, for a reset",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_ON),
        )
    ]
    listed = cognito.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)
    setup_id = next(
        (
            str(c.get("ClientId"))
            for c in listed.get("UserPoolClients", [])
            if c.get("ClientName") == SETUP_CLIENT_NAME
        ),
        "",
    )

    def enter(email: str, password: str) -> tuple[str, dict[str, Any]]:
        return _step(
            lambda: as_anyone.initiate_auth(
                ClientId=setup_id,
                AuthFlow=PASSWORD_FLOW,
                AuthParameters={"USERNAME": email, "PASSWORD": password},
            )
        )

    def session_of(step: str, answer: dict[str, Any]) -> str:
        return str(answer.get("Session") or "") if step == "challenge:MFA_SETUP" else ""

    # A user with an app: a first set-up, stopped at the verified code as the page stops.
    email = f"reset-{secrets.token_hex(4)}@example.invalid"
    temporary, password = f"Tt1!{secrets.token_urlsafe(24)}", f"Aa1!{secrets.token_urlsafe(24)}"
    had_app = NOT_OFFERED
    if setup_id:
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            MessageAction="SUPPRESS",
            TemporaryPassword=temporary,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
                {"Name": tenant_attribute, "Value": str(uuid.uuid4())},
            ],
        )
        first, asked = enter(email, temporary)
        if asked.get("Session"):
            second, setup = _step(
                lambda: as_anyone.respond_to_auth_challenge(
                    ClientId=setup_id,
                    ChallengeName="NEW_PASSWORD_REQUIRED",
                    Session=asked["Session"],
                    ChallengeResponses={"USERNAME": email, "NEW_PASSWORD": password},
                )
            )
            session = session_of(second, setup)
            had_app = _verify_app(as_anyone, session)[0] if session else second
        else:
            had_app = first

    def reset() -> None:
        cognito.admin_delete_software_token(UserPoolId=pool_id, Username=email)
        cognito.admin_user_global_sign_out(UserPoolId=pool_id, Username=email)

    found.append(
        Check(
            f"{label}: an admin's reset of a user's app is accepted",
            ALLOWED,
            _answer(reset) if had_app == "verified:SUCCESS" else f"no app to reset ({had_app})",
        )
    )
    ok = found[-1].ok
    after, setup = enter(email, password) if ok else (NOT_OFFERED, {})
    found.append(
        Check(
            f"{label}: after the reset the user's own password is answered with the set-up "
            "challenge",
            "challenge:MFA_SETUP",
            after,
        )
    )
    session = session_of(after, setup)
    verified = _verify_app(as_anyone, session)[0] if session else NOT_OFFERED
    found.append(
        Check(
            f"{label}: a new app is set up from there, as far as its verified code",
            "verified:SUCCESS",
            verified,
        )
    )
    found.append(
        Check(
            f"{label}: and the next sign-in asks for the new app's code",
            "challenge:SOFTWARE_TOKEN_MFA",
            enter(email, password)[0] if verified == "verified:SUCCESS" else NOT_OFFERED,
        )
    )
    found.append(
        Check(
            f"{label}: the pool is optional again, after the reset",
            ACCEPTED,
            _mfa_move(cognito, pool_id, MFA_OPTIONAL),
        )
    )
    return found


def replica_attempt(
    session: boto3.Session,
    cognito: Any,
    *,
    tenant_pool: str,
    tenant_client: str,
    name_prefix: str,
    invitation: Invitation | None = None,
    session_expiry: bool = False,
) -> list[Check]:
    real_pool = cognito.describe_user_pool(UserPoolId=tenant_pool)["UserPool"]
    real_client = cognito.describe_user_pool_client(UserPoolId=tenant_pool, ClientId=tenant_client)[
        "UserPoolClient"
    ]
    # The replica's client follows the deployed tenant client: its flows, and its rotation.
    rotated = (real_client.get("RefreshTokenRotation") or {}).get("Feature") == "ENABLED"
    schema = [a for a in real_pool.get("SchemaAttributes", []) if a["Name"] == TENANT_ATTRIBUTE]
    if not schema or schema[0].get("Mutable", True):
        return [
            Check("tenant pool's custom:tenant_id is immutable", "immutable", "mutable or missing")
        ]
    attribute = schema[0]
    replica = cognito.create_user_pool(
        PoolName=f"{name_prefix}-isolation-replica-{secrets.token_hex(4)}",
        UsernameAttributes=["email"],
        DeletionProtection="INACTIVE",
        AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},
        Schema=[
            {
                "Name": "tenant_id",
                "AttributeDataType": "String",
                "Mutable": False,
                "DeveloperOnlyAttribute": False,
                "StringAttributeConstraints": attribute.get(
                    "StringAttributeConstraints", {"MinLength": "36", "MaxLength": "36"}
                ),
            }
        ],
        UserPoolTags={"app": "assay-insights", "purpose": "isolation-tests"},
    )["UserPool"]
    pool_id = replica["Id"]
    checks: list[Check] = []
    try:
        if invitation is not None and not real_pool.get("CustomDomain"):
            # The invitation names the pool's sign-in host: with none there is nothing to
            # rehearse, and that fails by name.
            checks.append(
                Check(
                    "replica: the tenant pool's invitation can be written",
                    AS_WRITTEN,
                    NO_SIGN_IN_ADDRESS,
                )
            )
        elif invitation is not None:
            # First of all, while the replica has no setting of its own: the tenant pool's
            # invitation, as the program writes it for that pool.
            checks += invitation_rehearsal(
                cognito,
                pool_id=pool_id,
                invitation=_pools_invitation(real_pool, real_client, invitation),
            )
        # The authenticator app is the replica's one factor from its first second, MFA
        # optional, as the tenant pool was made: the rehearsals below then use a setting
        # that is many seconds old, and `setting_in_effect` waits for it by name.
        cognito.set_user_pool_mfa_config(
            UserPoolId=pool_id,
            SoftwareTokenMfaConfiguration=TOTP_ONLY,
            MfaConfiguration=MFA_OPTIONAL,
        )
        client_id = cognito.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName="replica-of-portal-client",
            GenerateSecret=False,
            # The deployed tenant client's flows and rotation, plus admin password sign-in,
            # which only this probe uses.
            ExplicitAuthFlows=["ALLOW_ADMIN_USER_PASSWORD_AUTH", *real_client["ExplicitAuthFlows"]],
            **({"RefreshTokenRotation": ROTATION} if rotated else {}),
            ReadAttributes=real_client.get("ReadAttributes", []),
            WriteAttributes=real_client.get("WriteAttributes", []),
        )["UserPoolClient"]["ClientId"]
        email = f"probe-{secrets.token_hex(4)}@example.invalid"
        tenant_id = str(uuid.uuid4())
        password = f"Aa1!{secrets.token_urlsafe(24)}"
        cognito.admin_create_user(
            UserPoolId=pool_id,
            Username=email,
            MessageAction="SUPPRESS",
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
                {"Name": "name", "Value": "Probe"},
                {"Name": TENANT_ATTRIBUTE, "Value": tenant_id},
            ],
        )
        cognito.admin_set_user_password(
            UserPoolId=pool_id, Username=email, Password=password, Permanent=True
        )
        signed_in = cognito.admin_initiate_auth(
            UserPoolId=pool_id,
            ClientId=client_id,
            AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )["AuthenticationResult"]
        token = signed_in["AccessToken"]
        # The user's own call: authorized by the access token only, never by IAM.
        as_user = session.client("cognito-idp", config=Config(signature_version=UNSIGNED))

        def update(name: str, value: str) -> Callable[[], object]:
            return lambda: as_user.update_user_attributes(
                AccessToken=token, UserAttributes=[{"Name": name, "Value": value}]
            )

        checks.append(
            Check(
                "user changes own custom:tenant_id with own token",
                "refused",
                _attempt(update(TENANT_ATTRIBUTE, str(uuid.uuid4()))),
            )
        )
        checks.append(
            Check(
                "user changes own email with own token",
                "refused",
                _attempt(update("email", f"other-{secrets.token_hex(4)}@example.invalid")),
            )
        )
        checks.append(
            Check(
                "user changes own display name with own token",
                "allowed",
                _attempt(update("name", "Renamed")),
            )
        )
        after = {
            a["Name"]: a["Value"]
            for a in cognito.admin_get_user(UserPoolId=pool_id, Username=email)["UserAttributes"]
        }
        checks.append(
            Check("custom:tenant_id unchanged", tenant_id, after.get(TENANT_ATTRIBUTE, ""))
        )
        checks.append(Check("email unchanged", email, after.get("email", "")))
        checks.append(way_back_rehearsal(cognito, pool_id=pool_id, real_client=real_client))
        if rotated:
            checks += refresh_checks(
                cognito, as_user, client_id=client_id, refresh_token=signed_in["RefreshToken"]
            )
        # Before the rehearsals: Cognito is seen to act on the authenticator-app setting.
        checks.append(setting_in_effect(as_user, token))
        # Last: it changes the replica pool's MFA setting.
        checks += mfa_rehearsal(
            cognito,
            as_user,
            pool_id=pool_id,
            client_id=client_id,
            tenant_attribute=TENANT_ATTRIBUTE,
        )
        # After it: the replica is optional again, and this moves it once more.
        checks += invited_user_rehearsal(
            cognito,
            as_user,
            pool_id=pool_id,
            client_id=client_id,
            tenant_attribute=TENANT_ATTRIBUTE,
            rule=trigger_rule(),
        )
        # Last of all: a first sign-in outside Cognito's page, on a set-up-only client
        # (owner, 2026-12-20). It moves the replica to required and back once more.
        checks += setup_client_rehearsal(
            cognito,
            as_user,
            pool_id=pool_id,
            portal_client_id=client_id,
            real_client=real_client,
            tenant_attribute=TENANT_ATTRIBUTE,
            session_expiry=session_expiry,
        )
        # And the same client after an admin's reset (owner, 2026-12-21).
        checks += reset_rehearsal(
            cognito, as_user, pool_id=pool_id, tenant_attribute=TENANT_ATTRIBUTE
        )
    finally:
        cognito.delete_user_pool(UserPoolId=pool_id)
    return checks


def run(
    session: boto3.Session,
    *,
    tenant: tuple[str, str],
    platform: tuple[str, str],
    name_prefix: str,
    rotated: dict[str, bool],
    tenant_mfa_required: bool = False,
    pre_token_function: str | None = None,
    invitation: Invitations | None = None,
    sign_in: dict[str, str] | None = None,
    sign_in_certificate: str | None = None,
    published: Published = published_configuration,
    setup_client: str | None = None,
) -> list[Check]:
    """`rotated`: which of the two clients the stack means to have refresh-token rotation on
    (stack outputs `tenant_refresh_token_rotation` and `platform_refresh_token_rotation`).
    `tenant_mfa_required`: whether the stack means the tenant pool to require MFA (stack
    output `tenant_mfa_required`). `pre_token_function`: the deployed pre-token trigger's
    name (stack output `pre_token_function_name`); it is asked directly when given.
    `invitation`: the program's invitation text for an address and a number of days
    (`assay_infra.invitation`); the invitation checks run when it is given.
    `sign_in`: each pool's own sign-in host (stack outputs `tenant_sign_in_host` and
    `platform_sign_in_host`), and `sign_in_certificate` the certificate both are under (stack
    output `sign_in_certificate_arn`); the sign-in address checks run when both are given.
    `setup_client`: the tenant pool's set-up client (stack output `tenant_setup_client_id`);
    its checks run when it is given."""
    cognito = session.client("cognito-idp")
    as_anyone = session.client("cognito-idp", config=Config(signature_version=UNSIGNED))
    checks = deployed_clients(cognito, as_anyone, {"tenant": tenant, "platform": platform}, rotated)
    if setup_client:
        checks += deployed_setup_client(
            cognito,
            as_anyone,
            pool_id=tenant[0],
            portal_client_id=tenant[1],
            setup_client_id=setup_client,
        )
    checks += deployed_mfa(
        cognito, {"tenant": tenant[0], "platform": platform[0]}, tenant_mfa_required
    )
    if pre_token_function:
        checks += deployed_trigger(
            session.client("lambda"),
            function_name=pre_token_function,
            tenant_pool=tenant[0],
            region=str(session.region_name),
            tenant_required=tenant_mfa_required,
        )
    if invitation is not None:
        checks += deployed_invitations(
            cognito, {"tenant": tenant, "platform": platform}, invitation
        )
    if sign_in is not None and sign_in_certificate:
        checks += deployed_sign_in(
            cognito,
            {
                "tenant": (tenant[0], sign_in["tenant"]),
                "platform": (platform[0], sign_in["platform"]),
            },
            certificate=sign_in_certificate,
            region=str(session.region_name),
            published=published,
        )
    checks += replica_attempt(
        session,
        cognito,
        tenant_pool=tenant[0],
        tenant_client=tenant[1],
        name_prefix=name_prefix,
        # The replica is of the tenant pool: it rehearses that pool's invitation.
        invitation=None if invitation is None else _writer(invitation, "tenant"),
    )
    return checks
