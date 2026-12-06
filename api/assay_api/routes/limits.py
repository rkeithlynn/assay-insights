"""The tenant page limit (owner, 2026-11-28).

A document with more pages than its tenant's limit is rejected at the inspection, before
anything of it goes to Textract or Bedrock (`over_page_limit`).

- `GET /settings/limits` and `PUT` (tenant admin): the tenant's own limit, `max_pages`, up to
  its ceiling. As `app_tenant`, so only the caller's tenant's row exists for it; the database
  refuses a value above the ceiling whatever this route does.
- `GET /admin/tenants/{id}/limits` (both master roles) and `PUT` (master admin): the ceiling,
  `max_pages_ceiling`, from 1 to the platform's own (`textMaxPages`, from the task's
  environment). Lowering the ceiling below the tenant's value lowers that value in the same
  statement, and both changes are audited.

Every change writes an audit row (category `tenant`, action `limits_changed`) with the
setting's name and its value before and after. A request that changes nothing writes none.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from assay_api.database import Databases
from assay_api.requestinfo import request_info
from assay_api.security import MasterAdmin, PlatformMember, TenantAdmin
from assay_db import audit

router = APIRouter()

ACTION = "limits_changed"
MAX_PAGES = "max_pages"
CEILING = "max_pages_ceiling"
# No request may name a number PostgreSQL's integer cannot hold; the real ceilings are the
# tenant's (for a tenant admin) and the platform's (for the master admin).
INTEGER_MAX = 2_147_483_647


def databases(request: Request) -> Databases:
    dbs: Databases = request.app.state.databases
    return dbs


Dbs = Annotated[Databases, Depends(databases)]


def platform_ceiling(request: Request) -> int:
    """The platform's page ceiling (stack config `textMaxPages`), from the task's settings."""
    value: int | None = getattr(request.app.state, "text_max_pages", None)
    if value is None:
        raise RuntimeError("the platform's page ceiling is not configured")
    return value


PlatformCeiling = Annotated[int, Depends(platform_ceiling)]


class TenantLimits(BaseModel):
    """A tenant's page limit, and the most it may choose."""

    max_pages: int
    max_pages_ceiling: int


class TenantLimitsForAdmins(TenantLimits):
    # The most a tenant's ceiling may be: the platform's own.
    platform_ceiling: int


class LimitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages: int = Field(ge=1, le=INTEGER_MAX)


class CeilingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages_ceiling: int = Field(ge=1, le=INTEGER_MAX)


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=code)


LIMITS = "SELECT name, max_pages, max_pages_ceiling FROM assay.tenants WHERE id = :id"


def _audit(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    tenant_name: str,
    actor: audit.AuditActor,
    request: Request,
    setting: str,
    before: int,
    after: int,
    reason: str | None = None,
) -> None:
    detail: dict[str, Any] = {"setting": setting, "before": before, "after": after}
    if reason is not None:
        detail["reason"] = reason
    audit.write(
        conn,
        tenant_id=tenant_id,
        actor=actor,
        category="tenant",
        action=ACTION,
        target_type="tenant",
        target_id=str(tenant_id),
        target_label=tenant_name,
        detail=detail,
        request=request_info(request),
    )


# --- Tenant admin -------------------------------------------------------------------------------


def _own(caller: TenantAdmin) -> Any:
    return caller.conn.execute(text(LIMITS), {"id": caller.account.tenant_id}).one()


@router.get("/settings/limits", response_model=TenantLimits)
def settings_limits(caller: TenantAdmin) -> TenantLimits:
    row = _own(caller)
    return TenantLimits(max_pages=row.max_pages, max_pages_ceiling=row.max_pages_ceiling)


@router.put("/settings/limits", response_model=TenantLimits)
def set_limit(body: LimitIn, caller: TenantAdmin, request: Request) -> TenantLimits:
    account = caller.account
    row = caller.conn.execute(text(LIMITS + " FOR UPDATE"), {"id": account.tenant_id}).one()
    if body.max_pages > row.max_pages_ceiling:
        raise _conflict("page_limit_over_ceiling")
    if body.max_pages != row.max_pages:
        caller.conn.execute(
            text("UPDATE assay.tenants SET max_pages = :pages WHERE id = :id"),
            {"pages": body.max_pages, "id": account.tenant_id},
        )
        _audit(
            caller.conn,
            tenant_id=account.tenant_id,
            tenant_name=account.tenant_name,
            actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
            request=request,
            setting=MAX_PAGES,
            before=row.max_pages,
            after=body.max_pages,
        )
    return TenantLimits(max_pages=body.max_pages, max_pages_ceiling=row.max_pages_ceiling)


# --- Master roles -------------------------------------------------------------------------------

BUSINESS_LIMITS = LIMITS + " AND kind = 'business'"


def _business_tenant(conn: Connection, tenant_id: uuid.UUID, *, lock: bool = False) -> Any:
    query = BUSINESS_LIMITS + (" FOR UPDATE" if lock else "")
    row = conn.execute(text(query), {"id": tenant_id}).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_not_found")
    return row


@router.get("/admin/tenants/{tenant_id}/limits", response_model=TenantLimitsForAdmins)
def tenant_limits(
    tenant_id: uuid.UUID, caller: PlatformMember, ceiling: PlatformCeiling
) -> TenantLimitsForAdmins:
    row = _business_tenant(caller.conn, tenant_id)
    return TenantLimitsForAdmins(
        max_pages=row.max_pages, max_pages_ceiling=row.max_pages_ceiling, platform_ceiling=ceiling
    )


@router.put("/admin/tenants/{tenant_id}/limits", response_model=TenantLimitsForAdmins)
def set_tenant_ceiling(
    tenant_id: uuid.UUID,
    body: CeilingIn,
    caller: MasterAdmin,
    dbs: Dbs,
    request: Request,
    ceiling: PlatformCeiling,
) -> TenantLimitsForAdmins:
    if body.max_pages_ceiling > ceiling:
        raise _conflict("page_ceiling_over_platform")
    account = caller.account
    actor = audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email)
    with dbs.platform_writer() as writer:
        row = _business_tenant(writer, tenant_id, lock=True)
        new_ceiling = body.max_pages_ceiling
        # A lowered ceiling takes the tenant's own value down with it, in one statement: the
        # two never disagree, even for a moment (the database's check would refuse it).
        new_pages = min(row.max_pages, new_ceiling)
        if (new_ceiling, new_pages) != (row.max_pages_ceiling, row.max_pages):
            writer.execute(
                text(
                    "UPDATE assay.tenants SET max_pages_ceiling = :ceiling, max_pages = :pages "
                    "WHERE id = :id"
                ),
                {"ceiling": new_ceiling, "pages": new_pages, "id": tenant_id},
            )
        if new_ceiling != row.max_pages_ceiling:
            _audit(
                writer,
                tenant_id=tenant_id,
                tenant_name=row.name,
                actor=actor,
                request=request,
                setting=CEILING,
                before=row.max_pages_ceiling,
                after=new_ceiling,
            )
        if new_pages != row.max_pages:
            _audit(
                writer,
                tenant_id=tenant_id,
                tenant_name=row.name,
                actor=actor,
                request=request,
                setting=MAX_PAGES,
                before=row.max_pages,
                after=new_pages,
                reason="the ceiling was lowered below the tenant's limit",
            )
    return TenantLimitsForAdmins(
        max_pages=new_pages, max_pages_ceiling=new_ceiling, platform_ceiling=ceiling
    )
