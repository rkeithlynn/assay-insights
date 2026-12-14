"""GET /me: the signed-in user, their role and their tenant (BUILD_SPEC.md section 10)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Connection, text

from assay_api.security import AnySignedIn
from assay_api.settings import PoolKind

router = APIRouter()


class MeUser(BaseModel):
    id: uuid.UUID
    name: str
    email: str


class MeTenant(BaseModel):
    id: uuid.UUID
    # What the portal shows for the organization: a business tenant's display name (its
    # profile; owner, 2026-12-13), which its admin edits. The legal name where there is no
    # profile: the platform tenant.
    name: str


class Me(BaseModel):
    user: MeUser
    role: str
    tenant: MeTenant
    # Which sign-in the portal used: the tenant portal or the admin portal.
    pool: PoolKind
    # True for a tenant user (admin or not; owner, 2026-12-13) who has not set up MFA yet.
    # Every other route refuses them with 403 mfa_required until they have.
    mfa_required: bool


def display_name(conn: Connection, tenant_id: uuid.UUID) -> str | None:
    """The tenant's display name, read as the tenant's own role: only its row exists."""
    name: str | None = conn.execute(
        text("SELECT display_name FROM assay.tenant_profile WHERE tenant_id = :id"),
        {"id": tenant_id},
    ).scalar_one_or_none()
    return name


@router.get("/me", response_model=Me)
def me(caller: AnySignedIn) -> Me:
    account = caller.account
    shown = None
    if account.principal.pool == "tenant":
        shown = display_name(caller.conn, account.tenant_id)
    return Me(
        user=MeUser(id=account.user_id, name=account.name, email=account.email),
        role=account.role,
        tenant=MeTenant(id=account.tenant_id, name=shown or account.tenant_name),
        pool=account.principal.pool,
        mfa_required=account.principal.pool == "tenant" and not account.principal.mfa,
    )
