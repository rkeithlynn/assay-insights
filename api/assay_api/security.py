"""Route dependencies: token, pool, role, MFA, then the account check, in that order.

Every route except the health check must take its caller from one of the dependencies at
the bottom of this module. All of them are built by `require()`, which runs the shared
account check (`assay_api.accounts.load_account`) in the request's database transaction and
hands the route that same transaction. `tests/unit/test_api_routes.py` fails if a route
skips it.

- 401 `invalid_token`: no bearer token, or one that fails verification.
- 403 `wrong_pool`: a tenant-pool token on an admin route, or the reverse.
- 403 `forbidden`: the role may not use this route.
- 403 `mfa_required`: a tenant-admin whose session did not pass MFA. Only `GET /me` lets
  them through, and it reports `mfa_required` so the portal can set MFA up.
- 403 with an `assay_api.accounts.Refusal` code: the account check failed.

Every dependency has `scope="function"`: its transaction commits (or rolls back on an
error) when the route function returns, before the response is sent. With FastAPI's default
scope the commit would run after the response, so a route could report a change that then
failed to commit.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection

from assay_api import timing
from assay_api.accounts import Account, AccountRefused, load_account
from assay_api.auth import LEEWAY_SECONDS, InvalidToken, Principal, TokenVerifier
from assay_api.claims import PLATFORM_GROUPS, TENANT_GROUPS
from assay_api.database import Databases
from assay_api.settings import PoolKind

# Marks the dependencies built by require(); the route test looks for it.
ACCOUNT_CHECK_ATTRIBUTE = "__assay_account_check__"

TENANT_ADMIN = "tenant-admin"

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Caller:
    """A caller that passed every check, and the open transaction the check ran in.

    `arrived` is the clock's reading (`assay_api.timing.clock`) when the request reached
    the check, and `db_wait_ms` how long the database then took to open the session and
    answer the account check. Numbers, for a route that records how long its work took."""

    account: Account
    conn: Connection
    arrived: float | None = None
    db_wait_ms: int | None = None

    @property
    def principal(self) -> Principal:
        return self.account.principal


def _forbidden(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=code)


def _principal(request: Request, credentials: HTTPAuthorizationCredentials | None) -> Principal:
    verifier: TokenVerifier = request.app.state.verifier
    token = None if credentials is None else credentials.credentials
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return verifier.verify(token)
    except InvalidToken:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid_token",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from None


def _now() -> float:
    """The time now, in seconds since the epoch."""
    return time.time()


def _refuse_an_old_session(request: Request, principal: Principal) -> None:
    """A tenant token whose sign-in (`auth_time`) is older than the refresh lifetime is
    refused (owner, 2026-12-13): an access token issued just before a session's last
    refresh would otherwise outlive it by up to its own lifetime. The limit is the task's
    `SESSION_MAX_AGE_SECONDS`, which the program takes from the one setting that also
    sets the app clients' refresh token lifetime. No limit given: none is applied."""
    limit: int | None = getattr(request.app.state, "session_max_age_seconds", None)
    if limit is None or principal.pool != "tenant":
        return
    if _now() - principal.auth_time > limit + LEEWAY_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="session_expired",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )


def require(
    *,
    pools: frozenset[PoolKind],
    roles: frozenset[str],
    allow_without_mfa: bool = False,
) -> Callable[..., Iterator[Caller]]:
    """A dependency that admits only these pools and roles, then checks the account."""

    def dependency(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> Iterator[Caller]:
        arrived = timing.clock()
        principal = _principal(request, credentials)
        _refuse_an_old_session(request, principal)
        if principal.pool not in pools:
            raise _forbidden("wrong_pool")
        if principal.role not in roles:
            raise _forbidden("forbidden")
        # MFA is required of every tenant user (owner, 2026-12-13; of tenant admins
        # since build step 3). The platform pool requires it at sign-in.
        if principal.pool == "tenant" and not principal.mfa and not allow_without_mfa:
            raise _forbidden("mfa_required")

        databases: Databases = request.app.state.databases
        asked = timing.clock()
        if principal.pool == "tenant":
            if principal.tenant_id is None:  # the verifier never allows this
                raise _forbidden("forbidden")
            transaction = databases.tenant(principal.tenant_id)
        else:
            transaction = databases.platform()
        with transaction as conn:
            try:
                account = load_account(conn, principal)
            except AccountRefused as exc:
                raise _forbidden(exc.reason.value) from None
            yield Caller(
                account=account, conn=conn, arrived=arrived, db_wait_ms=timing.since(asked)
            )

    setattr(dependency, ACCOUNT_CHECK_ATTRIBUTE, True)
    return dependency


_TENANT: frozenset[PoolKind] = frozenset({"tenant"})
_PLATFORM: frozenset[PoolKind] = frozenset({"platform"})

# GET /me and POST /auth/signed-out: anyone signed in, a tenant-admin even before MFA setup.
AnySignedIn = Annotated[
    Caller,
    Depends(
        require(
            pools=_TENANT | _PLATFORM,
            roles=frozenset(TENANT_GROUPS + PLATFORM_GROUPS),
            allow_without_mfa=True,
        ),
        scope="function",
    ),
]
TenantMember = Annotated[
    Caller, Depends(require(pools=_TENANT, roles=frozenset(TENANT_GROUPS)), scope="function")
]
TenantAdmin = Annotated[
    Caller, Depends(require(pools=_TENANT, roles=frozenset({TENANT_ADMIN})), scope="function")
]
PlatformMember = Annotated[
    Caller, Depends(require(pools=_PLATFORM, roles=frozenset(PLATFORM_GROUPS)), scope="function")
]
MasterAdmin = Annotated[
    Caller, Depends(require(pools=_PLATFORM, roles=frozenset({"master-admin"})), scope="function")
]
