"""How long a tenant keeps what is made from drafts (owner, 2026-12-27). Tenant admins only.

- `GET /settings/retention`: the tenant's periods and the limits each may have.
- `GET /settings/retention/effect?summary_days=N`: what a period of N days would remove,
  as a count. The page shows it before a shorter period is saved.
- `PUT /settings/retention`: sets a period. The limits are the database's own (a check on
  the table, for every role), and this route refuses a value outside them first.

One rule so far: **the Envelope summary**, 396 days (13 months) unless the admin chooses
fewer, never under 1 day. The rules for commentary on drafts and for photo IDs arrive with
the temporary packages they are for.

Every change writes an audit row (category `tenant`, action `retention_changed`) with the
rule's name, its days before and after, and how many records were older than the new
period. A request that changes nothing writes none.

**Nothing is removed yet.** The job that removes what is older than a tenant's period is
built with the cases bucket, where a summary can be deleted and its deletion proved; until
then a summary's words are kept nowhere at all (`assay_api.routes.summaries`), and its
record of counts stays.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from assay_api.requestinfo import request_info
from assay_api.security import TenantAdmin
from assay_db import audit
from assay_db.models import SUMMARY_RETENTION_MOST

router = APIRouter()

ACTION = "retention_changed"
SUMMARY = "envelope_summary"
LEAST_DAYS = 1

Days = Annotated[int, Field(ge=LEAST_DAYS, le=SUMMARY_RETENTION_MOST)]


class Retention(BaseModel):
    """The tenant's periods, in days, and the limits of each."""

    summary_days: int
    summary_days_least: int
    summary_days_most: int


class RetentionEffect(BaseModel):
    """What a period would remove, as counts."""

    summary_days: int
    # The tenant's summary records made longer ago than that.
    summaries: int


class RetentionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary_days: Days


OWN = "SELECT name, summary_retention_days FROM assay.tenants WHERE id = :id"
OLDER = (
    "SELECT count(*) FROM assay.envelope_summaries "
    "WHERE requested_at < now() - make_interval(days => :days)"
)


def _out(days: int) -> Retention:
    return Retention(
        summary_days=days,
        summary_days_least=LEAST_DAYS,
        summary_days_most=SUMMARY_RETENTION_MOST,
    )


@router.get("/settings/retention", response_model=Retention)
def retention(caller: TenantAdmin) -> Retention:
    row = caller.conn.execute(text(OWN), {"id": caller.account.tenant_id}).one()
    return _out(row.summary_retention_days)


@router.get("/settings/retention/effect", response_model=RetentionEffect)
def retention_effect(
    caller: TenantAdmin,
    summary_days: Annotated[int, Query(ge=LEAST_DAYS, le=SUMMARY_RETENTION_MOST)],
) -> RetentionEffect:
    older = caller.conn.execute(text(OLDER), {"days": summary_days}).scalar_one()
    return RetentionEffect(summary_days=summary_days, summaries=int(older))


@router.put("/settings/retention", response_model=Retention)
def set_retention(body: RetentionIn, caller: TenantAdmin, request: Request) -> Retention:
    account = caller.account
    row = caller.conn.execute(text(OWN + " FOR UPDATE"), {"id": account.tenant_id}).one()
    before = int(row.summary_retention_days)
    if body.summary_days != before:
        older = caller.conn.execute(text(OLDER), {"days": body.summary_days}).scalar_one()
        changed = caller.conn.execute(
            text("UPDATE assay.tenants SET summary_retention_days = :days WHERE id = :id"),
            {"days": body.summary_days, "id": account.tenant_id},
        )
        if changed.rowcount != 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="retention_not_changed"
            )
        audit.write(
            caller.conn,
            tenant_id=account.tenant_id,
            actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
            category="tenant",
            action=ACTION,
            target_type="tenant",
            target_id=str(account.tenant_id),
            target_label=account.tenant_name,
            detail={
                "rule": SUMMARY,
                "before": before,
                "after": body.summary_days,
                "records_older": int(older),
            },
            request=request_info(request),
        )
    return _out(body.summary_days)
