"""Audit rows the portal reports (BUILD_SPEC.md section 7a): sign-out, password change,
session start and MFA enrolment.

- `POST /auth/signed-out`: the portal calls it before it sends the user to Cognito's logout.
  Its body says why (`detail.reason`): `user` (the Sign out button; also an empty body) or
  `idle_timeout` (the portal's idle timeout, with `idle_minutes`).
- `POST /auth/password-changed`: the portal changes the password with Cognito itself
  (`ChangePassword`, with the user's access token), so the password never reaches this API,
  and then calls this route to record it. A user who calls Cognito directly, outside the
  portal, leaves no row here; CloudTrail still records `ChangePassword`.

- `POST /auth/session-started`: the portal calls it once, right after a sign-in redirect
  completes, so the trail has the sign-in's origin. Cognito's post-authentication trigger
  sees neither the viewer's IP address nor the browser; this row has both, from the same
  headers as every row the API writes. The trigger's `sign_in` row stays the record of the
  sign-in; this one is the portal's report of the session it started.
  - One row per sign-in: its ID is derived from the user and the token's `auth_time`, and its
    time is `auth_time`, so a second call (or one after a token refresh, which keeps
    `auth_time`) conflicts on the primary key and writes nothing.
  - Only within `SESSION_START_WINDOW` of `auth_time`: later, the request's address may no
    longer be where the user signed in, so the call is refused (`session_not_new`).
  - **It completes a tenant user's first sign-in** (owner, 2026-12-14). A user who is still
    `invited` becomes `active`, with `last_sign_in_at` the token's `auth_time`, and an audit
    row `first_sign_in_completed` says so. A valid token is the proof: Cognito issues none
    before the new password is set and, where the pool requires MFA, an authenticator app
    is set up. Needed because Cognito's post-authentication trigger does not run again
    after an authenticator app is set up in managed login, so in a pool that requires MFA
    the first sign-in sends `temporary_password_accepted` and no `sign_in`: the user worked
    at once and was shown as Invited until the second sign-in. This is not tied to the
    window: a first sign-in can take longer than that (a new app to install). A user who
    abandons the new-password form gets no token, so they stay Invited, as decided on
    2026-11-24 (migration 0007). Platform users are not touched: their first sign-in is
    completed by `temporary_password_accepted` (the same migration).
- `POST /auth/mfa-enabled` (tenant pool only): the MFA setup screen calls it after Cognito
  accepted the code. The row is written only if Cognito confirms, through the Cognito admin
  Lambda's read-only `mfa_status`, that the caller's TOTP MFA is on (`mfa_not_enabled`
  otherwise). Platform-pool users set up MFA in managed login, which no trigger reports.

All four are open to every signed-in user, a tenant-admin before MFA setup included, and
record only the caller's own action. Tenant users' rows are written as `app_tenant` in their
own tenant; platform users' rows as `platform_writer`, in the platform tenant from the
account.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from assay_api.database import Databases
from assay_api.requestinfo import request_info
from assay_api.routes.users import Cognito
from assay_api.security import AnySignedIn, Caller
from assay_api.services import CognitoRefused
from assay_db import audit

router = APIRouter(prefix="/auth")


def databases(request: Request) -> Databases:
    dbs: Databases = request.app.state.databases
    return dbs


Dbs = Annotated[Databases, Depends(databases)]

SESSION_START_WINDOW = dt.timedelta(minutes=5)
# A token's auth_time may be a little ahead of this task's clock.
CLOCK_LEEWAY = dt.timedelta(minutes=1)
# Fixed forever: session-start row IDs are derived from it.
SESSION_START_NAMESPACE = uuid.UUID("5d0f7c1e-3a52-4c8b-9d2e-6b1f0a7c4e93")


def _record(
    caller: Caller,
    dbs: Databases,
    request: Request,
    action: str,
    *,
    detail: dict[str, Any] | None = None,
    row_id: uuid.UUID | None = None,
    at: dt.datetime | None = None,
) -> Response:
    account = caller.account

    def write(conn: Connection) -> None:
        audit.write(
            conn,
            tenant_id=account.tenant_id,
            actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
            category="auth",
            action=action,
            target_type="user",
            target_id=str(account.user_id),
            target_label=account.email,
            detail=detail,
            request=request_info(request),
            row_id=row_id,
            at=at,
        )

    if account.principal.pool == "tenant":
        write(caller.conn)
    else:
        with dbs.platform_writer() as writer:
            write(writer)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def session_start_id(user_id: uuid.UUID, auth_time: int) -> uuid.UUID:
    return uuid.uuid5(SESSION_START_NAMESPACE, f"session_started:{user_id}:{auth_time}")


class SignedOut(BaseModel):
    """Why the portal signed the user out: the Sign out button (`user`), or no activity in
    any of its tabs for the portal's idle timeout (`idle_timeout`, owner decision 2026-11-24).
    The reason is the portal's report, like the rest of this row."""

    model_config = ConfigDict(extra="forbid")

    reason: Literal["user", "idle_timeout"] = "user"
    # The idle timeout in force, in minutes (idle_timeout only).
    idle_minutes: int | None = Field(default=None, ge=1, le=1440)


@router.post("/signed-out", status_code=status.HTTP_204_NO_CONTENT)
def signed_out(
    caller: AnySignedIn, dbs: Dbs, request: Request, body: SignedOut | None = None
) -> Response:
    report = body or SignedOut()
    detail: dict[str, Any] = {"reason": report.reason, "reported_by": "portal"}
    if report.reason == "idle_timeout" and report.idle_minutes is not None:
        detail["idle_minutes"] = report.idle_minutes
    return _record(caller, dbs, request, "sign_out", detail=detail)


@router.post("/password-changed", status_code=status.HTTP_204_NO_CONTENT)
def password_changed(caller: AnySignedIn, dbs: Dbs, request: Request) -> Response:
    return _record(caller, dbs, request, "password_changed")


def complete_first_sign_in(caller: Caller, request: Request, signed_in_at: dt.datetime) -> bool:
    """A tenant user who is still `invited` and holds a valid token has finished their first
    sign-in: `active`, signed in at the token's `auth_time`, with an audit row. In the
    caller's own transaction, as `app_tenant` in their own tenant. Whether anything changed.

    The statement itself asks for `invited` again, so a `sign_in` event recorded in the same
    moment (a pool where MFA is optional sends one) and this make one change between them."""
    account = caller.account
    if account.principal.pool != "tenant" or account.status != "invited":
        return False
    changed = caller.conn.execute(
        text(
            "UPDATE assay.users SET status = 'active', "
            "last_sign_in_at = GREATEST(COALESCE(last_sign_in_at, :at), :at) "
            "WHERE id = :id AND status = 'invited'"
        ),
        {"id": account.user_id, "at": signed_in_at},
    ).rowcount
    if not changed:
        return False
    audit.write(
        caller.conn,
        tenant_id=account.tenant_id,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category="auth",
        action="first_sign_in_completed",
        target_type="user",
        target_id=str(account.user_id),
        target_label=account.email,
        detail={
            "before": {"status": "invited"},
            "after": {"status": "active"},
            "reported_by": "portal",
        },
        request=request_info(request),
    )
    return True


@router.post("/session-started", status_code=status.HTTP_204_NO_CONTENT)
def session_started(caller: AnySignedIn, dbs: Dbs, request: Request) -> Response:
    signed_in_at = dt.datetime.fromtimestamp(caller.principal.auth_time, dt.UTC)
    now = dt.datetime.now(dt.UTC)
    in_window = now - SESSION_START_WINDOW <= signed_in_at <= now + CLOCK_LEEWAY
    # A sign-in from the future is no sign-in to complete; an old one still is.
    completed = signed_in_at <= now + CLOCK_LEEWAY and complete_first_sign_in(
        caller, request, signed_in_at
    )
    if not in_window:
        if completed:
            # Answered, not raised: the first sign-in's completion above is committed, and
            # the refusal of the session row is the same answer as ever.
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT, content={"detail": "session_not_new"}
            )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="session_not_new")
    return _record(
        caller,
        dbs,
        request,
        "session_started",
        detail={"reported_by": "portal"},
        row_id=session_start_id(caller.account.user_id, caller.principal.auth_time),
        at=signed_in_at,
    )


@router.post("/mfa-enabled", status_code=status.HTTP_204_NO_CONTENT)
def mfa_enabled(caller: AnySignedIn, dbs: Dbs, cognito: Cognito, request: Request) -> Response:
    account = caller.account
    if account.principal.pool != "tenant":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant_pool_only")
    try:
        result = cognito.call(
            "mfa_status",
            pool="tenant",
            tenant_id=str(account.tenant_id),
            email=account.email,
            sub=account.principal.sub,
        )
    except CognitoRefused as exc:
        if exc.code == "user_not_found":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.code) from None
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="cognito_failed"
        ) from None
    if result.get("totp") is not True:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="mfa_not_enabled")
    return _record(caller, dbs, request, "mfa_enabled")
