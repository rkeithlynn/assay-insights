"""How long a tenant keeps what is made from drafts (owner, 2026-12-27). Tenant admins only.

- `GET /settings/retention`: the tenant's periods and the limits each may have.
- `GET /settings/retention/effect?summary_days=N`: what a period of N days would remove,
  as a count. The page shows it before a shorter period is saved.
- `PUT /settings/retention`: sets a period. The limits are the database's own (a check on
  the table, for every role), and this route refuses a value outside them first.

Three rules.

- **The Envelope summary**: 396 days (13 months) unless the admin chooses fewer, never
  under 1 day.
- **A package's uploaded files, photo IDs among them** (temporary packages, slice 2):
  1 day unless the admin chooses otherwise, 30 at most, and 0 for "removed once read".
  Its own three routes, under `/settings/retention/package-files`. A package's files
  are kept for the shorter of the period it was made under and the tenant's period
  of today, so a longer period never keeps an existing package's files longer; a
  shorter one removes at the next sweep, and the effect route says how many files.

- **The commentary of a Contract Analysis of a draft package**: 396 days unless the admin
  chooses fewer, never under 1 day. Its own three routes, under
  `/settings/retention/commentary`. Its effect route says how many commentaries a period
  would remove.
- **What a period of N days would remove of the Envelope summaries that are kept** (a draft
  package's) is `/settings/retention/kept-summaries/effect`. The older
  `/settings/retention/effect` counts every summary's record, a stored document's too,
  whose words were never kept.

Every change writes an audit row (category `tenant`, action `retention_changed`) with the
rule's name, its days before and after, and how many records were older than the new
period. A request that changes nothing writes none.

**No route removes anything.** The sweeper removes a commentary or a kept summary past the
tenant's period of today, within about five minutes, sees it gone and records it
(`assay_workers.record_retention`). The rows with their counts and codes stay.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from assay_api.requestinfo import request_info
from assay_api.security import TenantAdmin
from assay_db import audit, packages, records
from assay_db.models import PACKAGE_FILE_DAYS_MOST, SUMMARY_RETENTION_MOST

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


# --- A package's uploaded files (temporary packages, slice 2) ----------------------------

PACKAGE_FILES = "package_files"
FILE_DAYS_LEAST = 0


class FileRetention(BaseModel):
    """How many days the tenant keeps a package's uploaded files, and the limits.
    0: a package's files are removed once it has been read; the text read from them stays
    until the package ends, a day after it was made or when it is withdrawn."""

    days: int
    days_least: int
    days_most: int


class FileRetentionEffect(BaseModel):
    """What a period would remove at the next sweep, as a count."""

    days: int
    # Files of the tenant's live packages that are older than that; with 0, also those of
    # packages that have been read.
    files: int


class FileRetentionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Annotated[int, Field(ge=FILE_DAYS_LEAST, le=PACKAGE_FILE_DAYS_MOST)]


def _file_out(days: int) -> FileRetention:
    return FileRetention(days=days, days_least=FILE_DAYS_LEAST, days_most=PACKAGE_FILE_DAYS_MOST)


@router.get("/settings/retention/package-files", response_model=FileRetention)
def file_retention(caller: TenantAdmin) -> FileRetention:
    return _file_out(packages.file_days(caller.conn, caller.account.tenant_id))


@router.get("/settings/retention/package-files/effect", response_model=FileRetentionEffect)
def file_retention_effect(
    caller: TenantAdmin,
    days: Annotated[int, Query(ge=FILE_DAYS_LEAST, le=PACKAGE_FILE_DAYS_MOST)],
) -> FileRetentionEffect:
    files = packages.files_kept_longer_than(caller.conn, days, dt.datetime.now(dt.UTC))
    return FileRetentionEffect(days=days, files=files)


@router.put("/settings/retention/package-files", response_model=FileRetention)
def set_file_retention(
    body: FileRetentionIn, caller: TenantAdmin, request: Request
) -> FileRetention:
    account = caller.account
    before = int(
        caller.conn.execute(
            text("SELECT package_file_retention_days FROM assay.tenants WHERE id = :id FOR UPDATE"),
            {"id": account.tenant_id},
        ).scalar_one()
    )
    if body.days != before:
        files = packages.files_kept_longer_than(caller.conn, body.days, dt.datetime.now(dt.UTC))
        changed = caller.conn.execute(
            text("UPDATE assay.tenants SET package_file_retention_days = :days WHERE id = :id"),
            {"days": body.days, "id": account.tenant_id},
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
                "rule": PACKAGE_FILES,
                "before": before,
                "after": body.days,
                "files_older": files,
            },
            request=request_info(request),
        )
    return _file_out(body.days)


# --- What is made from a draft package and kept (migration 0044) --------------------------

COMMENTARY = "commentary"

RecordDays = Annotated[int, Query(ge=records.LEAST_DAYS, le=records.MOST_DAYS)]


class RecordRetention(BaseModel):
    """How many days the tenant keeps the commentary of a draft package, and the limits."""

    days: int
    days_least: int
    days_most: int


class RecordRetentionEffect(BaseModel):
    """What a period would remove at the next sweep, as a count."""

    days: int
    records: int


class RecordRetentionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Annotated[int, Field(ge=records.LEAST_DAYS, le=records.MOST_DAYS)]


def _record_out(days: int) -> RecordRetention:
    return RecordRetention(days=days, days_least=records.LEAST_DAYS, days_most=records.MOST_DAYS)


@router.get("/settings/retention/commentary", response_model=RecordRetention)
def commentary_retention(caller: TenantAdmin) -> RecordRetention:
    return _record_out(records.period(caller.conn, caller.account.tenant_id, records.COMMENTARY))


@router.get("/settings/retention/commentary/effect", response_model=RecordRetentionEffect)
def commentary_retention_effect(caller: TenantAdmin, days: RecordDays) -> RecordRetentionEffect:
    now = dt.datetime.now(dt.UTC)
    count = records.older_than(caller.conn, records.COMMENTARY, days, now)
    return RecordRetentionEffect(days=days, records=count)


@router.get("/settings/retention/kept-summaries/effect", response_model=RecordRetentionEffect)
def kept_summaries_effect(caller: TenantAdmin, days: RecordDays) -> RecordRetentionEffect:
    now = dt.datetime.now(dt.UTC)
    count = records.older_than(caller.conn, records.SUMMARY, days, now)
    return RecordRetentionEffect(days=days, records=count)


@router.put("/settings/retention/commentary", response_model=RecordRetention)
def set_commentary_retention(
    body: RecordRetentionIn, caller: TenantAdmin, request: Request
) -> RecordRetention:
    account = caller.account
    before = records.period(caller.conn, account.tenant_id, records.COMMENTARY, lock=True)
    if body.days != before:
        now = dt.datetime.now(dt.UTC)
        older = records.older_than(caller.conn, records.COMMENTARY, body.days, now)
        changed = caller.conn.execute(
            text("UPDATE assay.tenants SET commentary_retention_days = :days WHERE id = :id"),
            {"days": body.days, "id": account.tenant_id},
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
                "rule": COMMENTARY,
                "before": before,
                "after": body.days,
                "records_older": older,
            },
            request=request_info(request),
        )
    return _record_out(body.days)
