"""Tenant pool pre-token-generation trigger (event version V2_0).

Adds two claims to the access token:

- `tenant_id`, copied from the user's immutable `custom:tenant_id`. The API takes the tenant
  only from this verified claim (BUILD_SPEC.md section 6, rule 4). A user without a valid
  tenant ID gets no token at all.
- `mfa`, true when this session passed MFA. The API refuses a tenant user's requests
  without it. Two things show it, and the pool's own setting is asked first:
  1. **The pool requires MFA** (read from the pool at each token, never from config). Cognito
     then issues no token until the user has entered a code, or has set up an authenticator
     app and entered its first code, in that same sign-in.
  2. **The user has TOTP turned on** (`UserMFASettingList`), where the pool leaves MFA
     optional: Cognito then requires it at every sign-in (remembered devices are off).
  The second alone is not enough (found 2026-12-14): a user who sets up an authenticator app
  on Cognito's own page, because the pool requires MFA, is never listed as having TOTP turned
  on. Only `SetUserMFAPreference` lists it, and that page does not call it. Such a user got
  `mfa: false`, and the portal asked them to set up a second authenticator app.

Runs outside the VPC: it needs Cognito's API, which a user pool with a domain cannot reach
through PrivateLink. It never touches the database. Cognito waits at most 5 seconds for a
trigger, so each Cognito call has short timeouts. A call that fails never makes `mfa` true
(fail closed): if the pool's setting cannot be read the user's own setting decides, and if
that cannot be read `mfa` is false. The sign-in itself still goes ahead.

This module and `claims.py` are the only API files in the trigger image, which uses the
boto3 bundled with the digest-pinned Lambda base image.
"""

from __future__ import annotations

import json
import logging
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

_client: CognitoIdentityProviderClient | None = None


class TenantIdMissing(PermissionError):
    """The user has no valid tenant ID. Cognito refuses to issue tokens."""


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
    """Whether the pool itself requires MFA at every sign-in, as the pool says now. A pool
    that cannot be read does not require it, as far as this trigger knows."""
    try:
        config = (client or cognito()).get_user_pool_mfa_config(UserPoolId=user_pool_id)
    except (BotoCoreError, ClientError) as exc:
        log.error(
            json.dumps(
                {
                    "message": "GetUserPoolMfaConfig failed; the user's own setting decides",
                    "error": str(exc),
                }
            )
        )
        return False
    return config.get("MfaConfiguration") == POOL_REQUIRES_MFA


def has_totp(
    user_pool_id: str, username: str, client: CognitoIdentityProviderClient | None = None
) -> bool:
    try:
        user = (client or cognito()).admin_get_user(UserPoolId=user_pool_id, Username=username)
    except (BotoCoreError, ClientError) as exc:
        log.error(json.dumps({"message": "AdminGetUser failed; mfa=false", "error": str(exc)}))
        return False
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
