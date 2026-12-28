"""API settings, read from the task's environment (set by infra/assay_infra/api.py).

The API has no route to the internet and Cognito user pools with a domain cannot be reached
through PrivateLink, so each pool's JWKS is read at `pulumi up` and passed in here. A Cognito
signing-key rotation therefore needs a redeploy.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from assay_db.connect import DbTarget

PoolKind = Literal["tenant", "platform"]
POOL_KINDS: tuple[PoolKind, ...] = ("tenant", "platform")


class SettingsError(ValueError):
    """The API cannot start. Raised at startup, so the task never becomes healthy."""


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if not value:
        raise SettingsError(f"{name} is not set")
    return value


def _whole_number(env: Mapping[str, str], name: str) -> int:
    """A whole number of at least one. Anything else stops the API at startup."""
    raw = _required(env, name)
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise SettingsError(f"{name} is not a whole number of at least 1")
    return int(raw)


def _dollars(env: Mapping[str, str], name: str) -> Decimal:
    """An amount of US dollars above zero. Anything else stops the API at startup."""
    raw = _required(env, name)
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise SettingsError(f"{name} is not an amount of US dollars") from None
    if not amount.is_finite() or amount <= 0:
        raise SettingsError(f"{name} is not an amount of US dollars above zero")
    return amount


def _jwks(env: Mapping[str, str], name: str) -> Mapping[str, Any]:
    """A JWKS with at least one key. An empty or missing one stops the API at startup."""
    raw = env.get(name, "")
    try:
        document = json.loads(raw)
    except ValueError:
        raise SettingsError(f"{name} is empty or not JSON") from None
    if not isinstance(document, dict) or not document.get("keys"):
        raise SettingsError(f"{name} holds no keys")
    return document


@dataclass(frozen=True)
class PoolSettings:
    kind: PoolKind
    region: str
    pool_id: str
    client_id: str
    jwks: Mapping[str, Any]

    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.pool_id}"


@dataclass(frozen=True)
class Settings:
    pools: tuple[PoolSettings, ...]
    db: DbTarget
    # The Cognito admin Lambda for the API's user operations (outside the VPC, invoked
    # through the `lambda` endpoint) and the tenant provisioning state machine.
    cognito_admin_function: str
    provisioning_state_machine: str
    # Build step 6: the Tenant Storage Service's private API (upload and view links) and the
    # ingest queue (one job per eligible PDF).
    tss_endpoint_url: str
    ingest_queue_url: str
    # The platform's own page ceiling (stack config `textMaxPages`): the most a master admin
    # may set as a tenant's ceiling. A number from the task's environment, never from code.
    text_max_pages: int
    # The most documents one request may mark as reviewed (stack config
    # `reviewManyMax`; owner, 2026-12-03). A number from the task's environment, never
    # from code.
    review_many_max: int
    # The query (owner, 2026-12-07): the inference profiles the API may call to answer
    # questions (every catalog model with the `query` job), and the size of a tenant's vector
    # index.
    # Both from the task's environment; without them no question can be asked.
    query_profiles: tuple[str, ...] = ()
    vector_dimensions: int | None = None
    # The most one question may cost, in US dollars (stack config `questionCostCap`;
    # owner, 2026-12-13). From the task's environment, never from code.
    question_cost_cap: Decimal | None = None
    # Contract Analysis (owner, 2026-12-25): the one profile allowed until a tenant's
    # admin chooses (stack config `defaultAnalysisModel`), and the most one analysis may
    # cost in US dollars (`analysisCostCap`). Both from the task's environment.
    analysis_default_profile: str | None = None
    analysis_cost_cap: Decimal | None = None
    # The Envelope summary (owner, 2026-12-27): the most one summary may cost in US
    # dollars (stack config `summaryCostCap`). From the task's environment.
    summary_cost_cap: Decimal | None = None
    # The longest a tenant session may last from its sign-in, in seconds (owner,
    # 2026-12-13): the app clients' refresh token lifetime, from the program's one
    # setting for both. A tenant token with an older `auth_time` is refused.
    session_max_age_seconds: int | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        region = env["AWS_REGION"]
        pools = tuple(
            PoolSettings(
                kind=kind,
                region=region,
                pool_id=env[f"COGNITO_{kind.upper()}_POOL_ID"],
                client_id=env[f"COGNITO_{kind.upper()}_CLIENT_ID"],
                jwks=_jwks(env, f"COGNITO_{kind.upper()}_JWKS"),
            )
            for kind in POOL_KINDS
        )
        db = DbTarget(
            host=env["DB_HOST"],
            port=int(env["DB_PORT"]),
            database=env["DB_NAME"],
            region=region,
            ca_bundle=env["DB_CA_BUNDLE"],
        )
        return cls(
            pools=pools,
            db=db,
            cognito_admin_function=_required(env, "COGNITO_ADMIN_FUNCTION"),
            provisioning_state_machine=_required(env, "PROVISIONING_STATE_MACHINE_ARN"),
            tss_endpoint_url=_required(env, "TSS_ENDPOINT_URL"),
            ingest_queue_url=_required(env, "INGEST_QUEUE_URL"),
            text_max_pages=_whole_number(env, "TEXT_MAX_PAGES"),
            review_many_max=_whole_number(env, "REVIEW_MANY_MAX"),
            query_profiles=tuple(p for p in env.get("QUERY_PROFILES", "").split(",") if p),
            vector_dimensions=(
                _whole_number(env, "VECTOR_DIMENSIONS") if env.get("VECTOR_DIMENSIONS") else None
            ),
            question_cost_cap=(
                _dollars(env, "QUESTION_COST_CAP") if env.get("QUESTION_COST_CAP") else None
            ),
            analysis_default_profile=env.get("ANALYSIS_DEFAULT_PROFILE") or None,
            analysis_cost_cap=(
                _dollars(env, "ANALYSIS_COST_CAP") if env.get("ANALYSIS_COST_CAP") else None
            ),
            summary_cost_cap=(
                _dollars(env, "SUMMARY_COST_CAP") if env.get("SUMMARY_COST_CAP") else None
            ),
            session_max_age_seconds=_whole_number(env, "SESSION_MAX_AGE_SECONDS"),
        )
