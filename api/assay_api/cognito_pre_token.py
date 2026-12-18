"""Tenant pool pre-token-generation trigger (event version V2_0).

Adds two claims to the access token:

- `tenant_id`, copied from the user's immutable `custom:tenant_id`. The API takes the tenant
  only from this verified claim (BUILD_SPEC.md section 6, rule 4). A user without a valid
  tenant ID gets no token at all.
- `mfa`, true when this session passed MFA. The API refuses a tenant user's requests
  without it. Two things show it, and the pool's own setting is asked first:
  1. **The pool requires MFA** (read from the pool, never from config, and remembered in
     the running function for `POOL_ANSWER_SECONDS`). Cognito then issues no token until
     the user has entered a code, or has set up an authenticator app and entered its first
     code, in that same sign-in.
  2. **The user has TOTP turned on** (`UserMFASettingList`), where the pool leaves MFA
     optional: Cognito then requires it at every sign-in (remembered devices are off).
  The second alone is not enough (found 2026-12-14): a user who sets up an authenticator app
  on Cognito's own page, because the pool requires MFA, is never listed as having TOTP turned
  on. Only `SetUserMFAPreference` lists it, and that page does not call it. Such a user got
  `mfa: false`, and the portal asked them to set up a second authenticator app.

Runs outside the VPC: it needs Cognito's API, which a user pool with a domain cannot reach
through PrivateLink. It never touches the database. Cognito waits at most 5 seconds for a
trigger, so each Cognito call has short timeouts.

**A lookup that fails never decides anything** (owner, 2026-12-14). `mfa: false` sends a
user to the portal's set-up screen, and a set-up there replaces the authenticator app the
user already has. So a failed lookup may not say `false`, any more than `true`:

- the pool's setting cannot be read, and an answer is remembered: the remembered answer;
- it cannot be read and nothing is remembered: **no token** (`TryAgain`). Cognito shows the
  sign-in as failed and the user tries again; a refresh that fails ends the session on the
  portal's sign-in screen;
- the user's own setting cannot be read (asked only where the pool leaves MFA optional):
  no token either. "No such user" is an answer, not a failure: `false`.

This module and `claims.py` are the only API files in the trigger image, which uses the
boto3 bundled with the digest-pinned Lambda base image.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from assay_api.claims import MFA_CLAIM, TENANT_ID_ATTRIBUTE, TENANT_ID_CLAIM

if TYPE_CHECKING:
    from mypy_boto3_cognito_idp import CognitoIdentityProviderClient

log = logging.getLogger()
log.setLevel(logging.INFO)

EVENT_VERSION = "2"
TOTP = "SOFTWARE_TOKEN_MFA"
# A pool's `MfaConfiguration` when every sign-in must pass MFA ("OPTIONAL" and "OFF" otherwise).
POOL_REQUIRES_MFA = "ON"
# Why `mfa` is what it is, for the log: codes only.
BY_POOL, BY_USER = "pool_requires_mfa", "user_setting"
CLIENT_CONFIG = Config(connect_timeout=1, read_timeout=2, retries={"max_attempts": 2})
# How long a running function goes on with a pool's answer before it asks again. A pool whose
# setting is changed is followed within this time by a function that was already running.
POOL_ANSWER_SECONDS = 300.0
# Cognito shows a trigger's error to the user who was signing in.
TRY_AGAIN = "Sign-in could not be completed just now. Please try again."
NO_SUCH_USER = "UserNotFoundException"

_client: CognitoIdentityProviderClient | None = None
# Pool ID -> (whether it requires MFA, when that was read). One per execution environment.
_pool_answers: dict[str, tuple[bool, float]] = {}


class TenantIdMissing(PermissionError):
    """The user has no valid tenant ID. Cognito refuses to issue tokens."""


class TryAgain(RuntimeError):
    """Something this trigger must know could not be read, and nothing is remembered.
    Cognito issues no token: the user tries again, and is never sent to a set-up screen on
    the strength of a lookup that failed."""


def _now() -> float:
    return time.monotonic()


def cognito() -> CognitoIdentityProviderClient:
    global _client  # one client per execution environment
    if _client is None:
        _client = boto3.client("cognito-idp", config=CLIENT_CONFIG)
    return _client


def tenant_id_of(attributes: dict[str, str]) -> str:
    raw = attributes.get(TENANT_ID_ATTRIBUTE, "")
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise TenantIdMissing("user has no valid tenant ID") from None


def pool_requires_mfa(
    user_pool_id: str, client: CognitoIdentityProviderClient | None = None
) -> bool:
    """Whether the pool itself requires MFA at every sign-in.

    The trigger's own calls (no `client`) remember the answer for `POOL_ANSWER_SECONDS`, so
    the pool is not asked at every token. When the pool cannot be read, an answer that is
    remembered is used, however old; with none remembered, `TryAgain`.

    A caller that brings its own client (the isolation run, which asks a replica pool it has
    just changed) is always answered by the pool itself, and nothing is remembered."""
    remember = client is None
    remembered = _pool_answers.get(user_pool_id) if remember else None
    if remembered is not None and _now() - remembered[1] < POOL_ANSWER_SECONDS:
        return remembered[0]
    try:
        config = (client or cognito()).get_user_pool_mfa_config(UserPoolId=user_pool_id)
    except (BotoCoreError, ClientError) as exc:
        if remembered is None:
            log.error(
                json.dumps(
                    {
                        "message": "GetUserPoolMfaConfig failed and nothing is remembered; "
                        "no token",
                        "error": str(exc),
                    }
                )
            )
            raise TryAgain(TRY_AGAIN) from None
        log.error(
            json.dumps(
                {
                    "message": "GetUserPoolMfaConfig failed; the remembered answer is used",
                    "remembered_seconds_ago": round(_now() - remembered[1]),
                    "error": str(exc),
                }
            )
        )
        return remembered[0]
    answer = config.get("MfaConfiguration") == POOL_REQUIRES_MFA
    if remember:
        _pool_answers[user_pool_id] = (answer, _now())
    return answer


def has_totp(
    user_pool_id: str, username: str, client: CognitoIdentityProviderClient | None = None
) -> bool:
    """Whether the user has TOTP turned on. A user Cognito does not know has not. A read
    that fails is no answer: `TryAgain`."""
    try:
        user = (client or cognito()).admin_get_user(UserPoolId=user_pool_id, Username=username)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == NO_SUCH_USER:
            return False
        log.error(json.dumps({"message": "AdminGetUser failed; no token", "error": str(exc)}))
        raise TryAgain(TRY_AGAIN) from None
    except BotoCoreError as exc:
        log.error(json.dumps({"message": "AdminGetUser failed; no token", "error": str(exc)}))
        raise TryAgain(TRY_AGAIN) from None
    return TOTP in user.get("UserMFASettingList", [])


def passed_mfa(
    user_pool_id: str, username: str, client: CognitoIdentityProviderClient | None = None
) -> tuple[bool, str]:
    """Whether a session of this user in this pool passed MFA, and which of the two showed
    it. The isolation run calls this very function against a replica pool, so that what the
    pool does and what this trigger concludes are checked together."""
    if pool_requires_mfa(user_pool_id, client):
        return True, BY_POOL
    return has_totp(user_pool_id, username, client), BY_USER


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    if event.get("version") != EVENT_VERSION:
        # A V1 response shape would be silently ignored, leaving tokens without tenant_id.
        raise ValueError(f"expected pre-token event version {EVENT_VERSION}")
    tenant_id = tenant_id_of(event["request"]["userAttributes"])
    mfa, basis = passed_mfa(event["userPoolId"], event["userName"])
    event.setdefault("response", {})["claimsAndScopeOverrideDetails"] = {
        "accessTokenGeneration": {
            "claimsToAddOrOverride": {TENANT_ID_CLAIM: tenant_id, MFA_CLAIM: mfa},
        }
    }
    log.info(
        json.dumps(
            {
                "message": "tenant claims added",
                "trigger_source": event.get("triggerSource"),
                "tenant_id": tenant_id,
                MFA_CLAIM: mfa,
                "mfa_basis": basis,
            }
        )
    )
    return event
