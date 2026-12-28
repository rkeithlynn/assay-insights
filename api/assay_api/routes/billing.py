"""GET /admin/billing: AI usage and its cost, per tenant, model and job (owner, 2026-12-07).

Both master roles. Read in the account check's read-only `platform_reader` transaction,
through `platform.ai_usage_totals_v` (migration 0027), the tenants and the catalog's view:
no document, attempt, page, chat or text. Totals are kept by day (UTC), so a range covers
every day it touches. A row's cost is the cost recorded with each call, at the catalog's
prices of that day. A CSV export writes its own audit row (`audit` / `exported`, target
`billing`) with the actor, the filters and the row count, and neutralises spreadsheet
formulas as every export does.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from assay_api import ingestion_read
from assay_api.audit_read import csv_cell
from assay_api.requestinfo import request_info
from assay_api.routes.audit import Dbs
from assay_api.security import PlatformMember
from assay_db import audit

router = APIRouter(prefix="/admin")

# How a job and a service read on the page and in the export.
JOB_NAMES = {
    "ingest": "Ingest",
    "embed": "Embed",
    "query": "AI query",
    # Contract Analysis (owner, 2026-12-25): a purpose of its own.
    "analysis": "Contract Analysis",
    # The Envelope summary (owner, 2026-12-27): a purpose of its own, and nothing of
    # Contract Analysis's.
    "summary": "Envelope summary",
}
TEXTRACT = "Amazon Textract (pages)"
EXPORT_TARGET = ("billing", "Billing CSV")
CSV_COLUMNS = ("tenant", "model", "job", "calls", "tokens_in", "tokens_out", "cost_usd")

TOTALS = """
SELECT v.tenant_id, t.name AS tenant_name, v.service, v.model_id, m.name AS model_name, v.job,
       sum(v.calls)::bigint AS calls, sum(v.tokens_in)::bigint AS tokens_in,
       sum(v.tokens_out)::bigint AS tokens_out, sum(v.cost) AS cost
FROM platform.ai_usage_totals_v v
JOIN assay.tenants t ON t.id = v.tenant_id
LEFT JOIN platform.ai_models_v m ON m.model_id = v.model_id
WHERE v.day BETWEEN :first AND :last
  AND (CAST(:tenant AS uuid) IS NULL OR v.tenant_id = CAST(:tenant AS uuid))
GROUP BY v.tenant_id, t.name, v.service, v.model_id, m.name, v.job
ORDER BY t.name, m.name NULLS LAST, v.service, v.job
"""


class BillingRow(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str
    model: str
    job: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost: Decimal


class BillingTotals(BaseModel):
    calls: int
    tokens_in: int
    tokens_out: int
    cost: Decimal


class BillingOut(BaseModel):
    rows: list[BillingRow]
    totals: BillingTotals
    # The days the totals cover (UTC), first and last.
    first_day: dt.date
    last_day: dt.date


def _model(r: Any) -> str:
    if r.service == "textract":
        return TEXTRACT
    return str(r.model_name or "Model not in the catalog")


def _rows(
    conn: Any, first: dt.date, last: dt.date, tenant_id: uuid.UUID | None
) -> list[BillingRow]:
    found = conn.execute(
        text(TOTALS),
        {"first": first, "last": last, "tenant": str(tenant_id) if tenant_id else None},
    ).all()
    return [
        BillingRow(
            tenant_id=r.tenant_id,
            tenant_name=r.tenant_name,
            model=_model(r),
            job=JOB_NAMES.get(r.job, r.job),
            calls=int(r.calls),
            tokens_in=int(r.tokens_in),
            tokens_out=int(r.tokens_out),
            cost=Decimal(r.cost),
        )
        for r in found
    ]


def _totals(rows: list[BillingRow]) -> BillingTotals:
    return BillingTotals(
        calls=sum(r.calls for r in rows),
        tokens_in=sum(r.tokens_in for r in rows),
        tokens_out=sum(r.tokens_out for r in rows),
        cost=sum((r.cost for r in rows), Decimal(0)),
    )


def billing_csv(rows: list[BillingRow], totals: BillingTotals) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        writer.writerow(
            [
                csv_cell(v)
                for v in (r.tenant_name, r.model, r.job, r.calls, r.tokens_in, r.tokens_out, r.cost)
            ]
        )
    writer.writerow(
        [
            csv_cell(v)
            for v in (
                "Total",
                "",
                "",
                totals.calls,
                totals.tokens_in,
                totals.tokens_out,
                totals.cost,
            )
        ]
    )
    return out.getvalue()


@router.get(
    "/billing",
    response_model=BillingOut,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def billing(
    caller: PlatformMember,
    dbs: Dbs,
    request: Request,
    start: Annotated[dt.datetime | None, Query(alias="from")] = None,
    end: Annotated[dt.datetime | None, Query(alias="to")] = None,
    tenant_id: uuid.UUID | None = None,
    format: Literal["json", "csv"] = "json",
) -> Any:
    try:
        start_at, end_at = ingestion_read.resolve_range(start, end, dt.datetime.now(dt.UTC))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    first = start_at.astimezone(dt.UTC).date()
    last = end_at.astimezone(dt.UTC).date()
    rows = _rows(caller.conn, first, last, tenant_id)
    totals = _totals(rows)
    if format == "csv":
        account = caller.account
        target_type, target_label = EXPORT_TARGET
        with dbs.platform_writer() as writer:
            audit.write(
                writer,
                tenant_id=account.tenant_id,
                actor=audit.AuditActor(
                    role=account.role, user_id=account.user_id, email=account.email
                ),
                category=ingestion_read.EXPORT_CATEGORY,
                action=ingestion_read.EXPORT_ACTION,
                target_type=target_type,
                target_id=None,
                target_label=target_label,
                detail={
                    "filters": {
                        "from": start_at.isoformat(),
                        "to": end_at.isoformat(),
                        "first_day": first.isoformat(),
                        "last_day": last.isoformat(),
                        "tenant_id": str(tenant_id) if tenant_id else None,
                    },
                    "rows": len(rows),
                },
                request=request_info(request),
            )
        name = f"billing-{first:%Y%m%d}-{last:%Y%m%d}.csv"
        return Response(
            content=billing_csv(rows, totals),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "X-Row-Count": str(len(rows)),
                "Cache-Control": "no-store",
            },
        )
    return BillingOut(rows=rows, totals=totals, first_day=first, last_day=last)
