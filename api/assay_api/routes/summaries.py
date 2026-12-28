"""The Envelope summary (owner, 2026-12-27): the routes. Tenant admins only.

- `POST /summaries`: one ready document of the caller's own tenant; one call to the
  tenant's selected summary model; every statement judged in code
  (`assay_api.summary`). The answer is the summary, with where each statement comes from.
  **Or one draft package in place of a document** (a ready package whose files were read):
  its envelope files, and nothing else of the package, by the same engine under the same
  limits.
- `GET /summaries`, `GET /summaries/{id}`: the tenant's own records.

**What an admin is shown of a summary is exactly what a signer would be given**: the
`summary` object of the answer (its sections, each with its fixed heading and its
statements, and the fixed sentences under them) is made in one place
(`assay_api.summary.composed`) and nothing is added to it or taken from it on the way.
Where a statement comes from (`sources`), which statements are not shown, why and of which
pages (`dropped_statements`; owner, 2026-12-28), and the counts are the admin's record,
beside it.

**Nothing delivers a summary to a signer** (owner, 2026-12-27): no route sends one
anywhere, and none is for anyone but the tenant's own admins.

What is kept where:

- **The database** has the record: who asked, when, of which document, with which model,
  and the summary by numbers and fixed codes (`envelope_summaries`), and the call's usage
  row (job `summary`).
- **The words of a stored document's summary are kept nowhere.** They are in the answer to
  the request that made it and in no table, no object and no log line: nothing in the
  archive bucket can be deleted when a tenant's retention period ends.
- **The words of a draft package's summary are kept in the tenant's cases bucket**, where
  they can be: one object, exactly what was answered (`summary/{package}/{summary}.json`),
  under the tenant's key, written and read with a `case_summary` context. Read again, it
  is given back as it was made and never made anew.
- **A model** is sent the document's page text, as data, under a label: no file name, no
  ID, no tenant. Nothing of it is logged.

It shares nothing with Contract Analysis: no table, no record, no route, no text.
No master route: a master role sees a summary only as calls, tokens and cost under its own
job on Billing.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, model_serializer, model_validator
from sqlalchemy import text
from starlette import status as http

from assay_api import query, summary, timing
from assay_api.bedrock import Bedrock, BedrockFailed
from assay_api.package_envelope import NoEnvelope, envelope_docs
from assay_api.package_objects import (
    PackageObjects,
    S3PackageObjects,
    read_package,
    text_unavailable,
)
from assay_api.package_text import NotAPackageText
from assay_api.requestinfo import request_info
from assay_api.routes.batches import StorageDep
from assay_api.routes.chat import _context
from assay_api.routes.packages import StorageDep as PackageStorageDep
from assay_api.security import Caller, TenantAdmin
from assay_api.storage import PackageStorage
from assay_api.texts import S3TextStore, TextStore, pages_of
from assay_db import audit
from assay_db.models import SUMMARY_JOB
from assay_schemas import summary as rules
from assay_tss import keys
from assay_tss.models import StorageAccess

log = logging.getLogger(__name__)
router = APIRouter()

MAX_LISTED = 50
# How a summary that could not be made ended, by a fixed code.
MODEL_NOT_ANSWERED = "model_not_answered"
NO_STATEMENT_SHOWN = "no_statement_shown"
RECORD_NOT_STORED = "record_not_stored"
RECORD_VERSION = 1


class Summarising:
    """What a summary needs besides storage: Bedrock, the profiles the API may call, the
    most one summary may cost in US dollars (`SUMMARY_COST_CAP`), and where the page texts
    are."""

    def __init__(
        self,
        *,
        bedrock: Bedrock,
        profiles: frozenset[str],
        cost_cap: Decimal | None = None,
        texts: TextStore | None = None,
        package_objects: PackageObjects | None = None,
    ) -> None:
        self.bedrock = bedrock
        self.profiles = profiles
        self.cost_cap = cost_cap
        self.texts: TextStore = texts or S3TextStore()
        self.package_objects: PackageObjects = package_objects or S3PackageObjects()


def summarising(request: Request) -> Summarising:
    value: Summarising | None = getattr(request.app.state, "summarising", None)
    if value is None:
        raise HTTPException(
            status_code=http.HTTP_503_SERVICE_UNAVAILABLE, detail="summary_not_available"
        )
    return value


SummarisingDep = Annotated[Summarising, Depends(summarising)]


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=http.HTTP_409_CONFLICT, detail=code)


# --- What is answered -----------------------------------------------------------------------


class SummaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Exactly one of the two: a stored document, or a draft package.
    document_id: uuid.UUID | None = None
    package_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _a_document_or_a_package(self) -> SummaryIn:
        if (self.document_id is None) == (self.package_id is None):
            raise ValueError("a document or a package, and not both")
        return self


class SummaryDocumentOut(BaseModel):
    id: uuid.UUID
    file_name: str | None
    received_at: dt.datetime | None


class SectionOut(BaseModel):
    topic: str
    heading: str
    statements: list[str]


class SummaryTextOut(BaseModel):
    """The summary itself: exactly what a signer would be given."""

    sections: list[SectionOut]
    disclaimer: str


class SourcePlaceOut(BaseModel):
    page: int
    quote: str
    # Which of a package's envelope files, from 1, where it has more than one.
    envelope_file: int | None = None

    @model_serializer(mode="wrap")
    def _only_where_there_are_several(self, handler):  # type: ignore[no-untyped-def]
        """The key is left out where there is one file to be in."""
        out = handler(self)
        if out.get("envelope_file") is None:
            out.pop("envelope_file", None)
        return out


class SourceOut(BaseModel):
    """Where one statement of the summary comes from: the statement by its topic and its
    place among that topic's statements (from 1), and the pages and quoted words."""

    topic: str
    statement: int
    places: list[SourcePlaceOut]


class DroppedPageOut(BaseModel):
    page: int
    # Which of a package's envelope files, from 1, where it has more than one.
    envelope_file: int | None = None


class DroppedOut(BaseModel):
    """A statement the model gave that is not shown: why, by a fixed reason, and the pages
    it was about (none where that is not known). Nothing of what it said."""

    reason: rules.Dropped
    pages: list[DroppedPageOut]


class SummaryUsage(BaseModel):
    model: str | None
    tokens_in: int
    tokens_out: int
    cost: Decimal
    duration_ms: int | None = None


class SummaryRecordOut(BaseModel):
    """A summary's record: counts, codes and IDs. Nothing of its words."""

    id: uuid.UUID
    requested_at: dt.datetime
    status: str
    error: str | None = None
    # The stored document it is of; none for a draft package's.
    document: SummaryDocumentOut | None = None
    package_id: uuid.UUID | None = None
    # When its words were removed because the tenant's period for them was over.
    removed_at: dt.datetime | None = None
    pages: int
    statements_given: int
    statements_shown: int
    # Statements a model gave that are not shown, by a fixed reason.
    not_shown: dict[str, int]
    by_topic: dict[str, int]
    places_corrected: int
    wording_version: int
    model: str | None = None
    requested_by: str | None = None
    usage: SummaryUsage | None = None

    @model_serializer(mode="wrap")
    def _only_for_a_package(self, handler):  # type: ignore[no-untyped-def]
        """The keys are left out for a stored document's, as every answer was before."""
        out = handler(self)
        for key in ("package_id", "removed_at", "dropped_statements"):
            if out.get(key) is None:
                out.pop(key, None)
        return out


class SummaryOut(SummaryRecordOut):
    # The summary. For a stored document's, only in the answer to the request that made it:
    # its words are kept nowhere (the module's docstring). For a draft package's, also when
    # it is read again. None when none could be made, or a kept one could not be read.
    summary: SummaryTextOut | None = None
    sources: list[SourceOut] = []
    # Each statement that is not shown, by its reason and its pages (owner, 2026-12-28). For
    # the admin, beside the summary and never part of it. Left out where it is not known: a
    # stored document's record read again, and a summary kept from before.
    dropped_statements: list[DroppedOut] | None = None


# --- Reading ----------------------------------------------------------------------------------

ONE = (
    "SELECT s.id, s.requested_at, s.status, s.error_code, s.document_id, s.pages, "
    "s.statements_given, s.statements_shown, s.record, s.wording_version, s.package_id, "
    "s.result_key, "
    "d.file_name, d.received_at, u.email AS requested_email, m.name AS model_name, "
    "x.removed_at "
    "FROM assay.envelope_summaries s "
    "LEFT JOIN assay.record_removals x ON x.tenant_id = s.tenant_id AND x.kind = 'summary' "
    "AND x.record_id = s.id "
    "LEFT JOIN assay.documents d ON d.tenant_id = s.tenant_id AND d.id = s.document_id "
    "LEFT JOIN assay.users u ON u.tenant_id = s.tenant_id AND u.id = s.requested_by "
    "LEFT JOIN assay.ai_models m ON m.id = s.model_id "
)


def _usage(caller: Caller, summary_id: uuid.UUID) -> SummaryUsage | None:
    rows = caller.conn.execute(
        text(
            "SELECT u.input_tokens, u.output_tokens, u.cost, u.duration_ms, m.name "
            "FROM assay.ai_usage u LEFT JOIN assay.ai_models m ON m.id = u.model_id "
            "WHERE u.summary_id = :id AND u.job = :job"
        ),
        {"id": summary_id, "job": SUMMARY_JOB},
    ).all()
    if not rows:
        return None
    durations = [int(r.duration_ms) for r in rows if r.duration_ms is not None]
    return SummaryUsage(
        model=rows[0].name,
        tokens_in=sum(int(r.input_tokens or 0) for r in rows),
        tokens_out=sum(int(r.output_tokens or 0) for r in rows),
        cost=sum((Decimal(r.cost or 0) for r in rows), Decimal(0)),
        duration_ms=sum(durations) if durations else None,
    )


def _record(row: Any, caller: Caller, *, usage: bool) -> dict[str, Any]:
    """A summary's row as it is answered. Its stored record is sent only as the shared
    class accepts it: anything else reads as no counts."""
    kept = rules.recorded(row.record)
    return {
        "id": row.id,
        "requested_at": row.requested_at,
        "status": row.status,
        "error": row.error_code,
        "document": (
            None
            if row.document_id is None
            else SummaryDocumentOut(
                id=row.document_id, file_name=row.file_name, received_at=row.received_at
            )
        ),
        "package_id": row.package_id,
        "removed_at": row.removed_at,
        "pages": row.pages,
        "statements_given": row.statements_given,
        "statements_shown": row.statements_shown,
        "not_shown": {} if kept is None else {k: v for k, v in kept.dropped.items() if v},
        "by_topic": {} if kept is None else dict(kept.by_topic),
        "places_corrected": 0 if kept is None else kept.places_corrected,
        "wording_version": row.wording_version,
        "model": row.model_name,
        "requested_by": row.requested_email,
        "usage": _usage(caller, row.id) if usage else None,
    }


@router.get("/summaries", response_model=list[SummaryRecordOut])
def list_summaries(caller: TenantAdmin) -> list[SummaryRecordOut]:
    rows = caller.conn.execute(
        text(ONE + "ORDER BY s.requested_at DESC, s.id LIMIT :most"), {"most": MAX_LISTED}
    ).all()
    return [SummaryRecordOut(**_record(r, caller, usage=False)) for r in rows]


@router.get("/summaries/{summary_id}", response_model=SummaryOut)
def get_summary(
    summary_id: uuid.UUID,
    caller: TenantAdmin,
    package_store: PackageStorageDep,
    summarising: SummarisingDep,
) -> SummaryOut:
    row = caller.conn.execute(text(ONE + "WHERE s.id = :id"), {"id": summary_id}).one_or_none()
    if row is None:
        raise HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="summary_not_found")
    kept, sources, dropped = _kept(caller, package_store, summarising, row)
    return SummaryOut(
        **_record(row, caller, usage=True),
        summary=kept,
        sources=sources,
        dropped_statements=dropped,
    )


def _kept(
    caller: Caller, store: PackageStorage, summarising: Summarising, row: Any
) -> tuple[SummaryTextOut | None, list[SourceOut], list[DroppedOut] | None]:
    """A draft package's summary as it was made, from the cases bucket: whole or not at all.
    The storage service answers for a package that has ended too: a summary's period is
    its own."""
    if row.package_id is None or not row.result_key or row.removed_at is not None:
        return None, [], None
    try:
        ctx = store.package(
            caller.account.tenant_id, StorageAccess.CASE_SUMMARY, "summary_read", row.package_id
        )
        value = json.loads(summarising.package_objects.get(ctx, row.result_key))
        if value["summary_id"] != str(row.id):
            raise ValueError("not this summary's record")
        return (
            SummaryTextOut.model_validate(value["summary"]),
            [SourceOut.model_validate(source) for source in value["sources"]],
            None
            if value.get("dropped_statements") is None
            else [DroppedOut.model_validate(one) for one in value["dropped_statements"]],
        )
    except Exception as exc:  # by its name only: a key or a message could hold an ID
        log.error("a summary's record could not be read", extra={"error": type(exc).__name__})
        return None, [], None


# --- Making one -----------------------------------------------------------------------------

# The tenant's selected summary model, only while it can be used: selected, enabled for the
# tenant for the job, active, and a catalog model that has the job.
MODEL = (
    "SELECT m.id, m.name, m.profile_id, m.price_in, m.price_out, m.strict_tools, "
    "m.long_prompt_tokens, m.long_price_in, m.long_price_out "
    "FROM assay.tenants t JOIN assay.ai_models m ON m.id = t.summary_model "
    "WHERE t.id = :tenant AND m.status = 'active' AND :job = ANY(m.jobs) "
    "AND EXISTS (SELECT 1 FROM assay.tenant_models tm WHERE tm.tenant_id = t.id "
    "AND tm.model_id = m.id AND tm.job = :job)"
)
DOCUMENT = (
    "SELECT id, file_name, received_at, status, content_attempt, text_version_id, page_count "
    "FROM assay.documents WHERE id = :id"
)


def _model(caller: Caller, summarising: Summarising) -> Any:
    """There is no fallback model: a tenant with no usable selection can make no summary."""
    row = caller.conn.execute(
        text(MODEL), {"tenant": caller.account.tenant_id, "job": SUMMARY_JOB}
    ).one_or_none()
    if row is None:
        raise _conflict("summary_model_not_selected")
    if row.profile_id not in summarising.profiles:
        raise _conflict("summary_model_not_available")
    return row


def _query_model(row: Any) -> query.QueryModel:
    return query.QueryModel(
        model_id=row.id,
        profile_id=row.profile_id,
        price_in=Decimal(row.price_in),
        price_out=Decimal(row.price_out),
        strict_tools=bool(row.strict_tools),
        long_prompt_tokens=row.long_prompt_tokens,
        long_price_in=None if row.long_price_in is None else Decimal(row.long_price_in),
        long_price_out=None if row.long_price_out is None else Decimal(row.long_price_out),
    )


def _document_docs(
    caller: Caller, store: Any, summarising: Summarising, document_id: uuid.UUID
) -> tuple[Any, list[summary.Doc]]:
    """One ready document of the caller's own tenant, with its page texts."""
    document = caller.conn.execute(text(DOCUMENT), {"id": document_id}).one_or_none()
    if document is None:
        raise HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="document_not_found")
    if (
        document.status != "ready"
        or document.content_attempt is None
        or not document.text_version_id
    ):
        raise _conflict("document_not_ready")
    if int(document.page_count or 0) > rules.MAX_PAGES:
        raise _conflict("summary_too_many_pages")
    read = _context(store, caller, StorageAccess.READ, "summary_text")
    try:
        raw = summarising.texts.get(read, keys.text_key(document.id), document.text_version_id)
    except Exception as exc:  # by its name only: a key or a message could hold an ID
        log.error("a text object could not be read", extra={"error": type(exc).__name__})
        raw = None
    pages = pages_of(raw, document.id)
    if pages is None:
        raise HTTPException(
            status_code=http.HTTP_502_BAD_GATEWAY, detail="document_text_unavailable"
        )
    return document, [
        summary.Doc(seq=1, document_id=document.id, file_name=document.file_name, pages=pages)
    ]


def _sources(kept: list[summary.Statement], *, several: bool) -> list[SourceOut]:
    """Where each statement comes from, by its topic and its place among that topic's."""
    sources: list[SourceOut] = []
    place_in_topic: dict[str, int] = {}
    for statement in kept:
        place_in_topic[statement.topic] = place_in_topic.get(statement.topic, 0) + 1
        sources.append(
            SourceOut(
                topic=statement.topic,
                statement=place_in_topic[statement.topic],
                places=[
                    SourcePlaceOut(
                        page=p.page, quote=p.quote, envelope_file=p.seq if several else None
                    )
                    for p in statement.places
                ],
            )
        )
    return sources


def _dropped(result: summary.Judged, not_valid: int, *, several: bool) -> list[DroppedOut]:
    """Each statement that is not shown, by its reason and its pages. One the tool's class
    refused was never read, so its page is not known."""
    lost = [*result.lost, *[summary.Lost("not_valid")] * not_valid]
    return [
        DroppedOut.model_validate(
            {
                "reason": one.reason,
                "pages": [
                    {"page": page, "envelope_file": seq if several else None}
                    for seq, page in one.pages
                ],
            }
        )
        for one in lost
    ]


def _package_docs(
    caller: Caller, store: PackageStorage, summarising: Summarising, package_id: uuid.UUID
) -> list[summary.Doc]:
    """A draft package's envelope files, and nothing else of it. The package is the caller's
    own tenant's, ready, and read; anything else is refused before storage is asked."""
    raw = read_package(
        caller.conn,
        store,
        summarising.package_objects,
        tenant_id=caller.account.tenant_id,
        package_id=package_id,
        job="summary_package",
    )
    try:
        return envelope_docs(raw, package_id)
    except NotAPackageText as exc:  # a fixed code, and nothing of the object
        log.error("a package's text object was refused", extra={"why": exc.code})
        raise text_unavailable() from None
    except NoEnvelope:
        raise _conflict("package_has_no_envelope") from None


@router.post("/summaries", response_model=SummaryOut)
def make_summary(
    body: SummaryIn,
    caller: TenantAdmin,
    store: StorageDep,
    package_store: PackageStorageDep,
    summarising: SummarisingDep,
    request: Request,
) -> SummaryOut:
    started = timing.clock()
    conn = caller.conn
    account = caller.account
    model_row = _model(caller, summarising)
    model = _query_model(model_row)
    package_id = body.package_id
    document: Any = None
    if package_id is not None:
        docs = _package_docs(caller, package_store, summarising, package_id)
    elif body.document_id is not None:
        document, docs = _document_docs(caller, store, summarising, body.document_id)
    else:  # refused before it reaches here: the request's own rule is one of the two
        raise HTTPException(status_code=http.HTTP_422_UNPROCESSABLE_ENTITY, detail="no_subject")
    pages = sum(len(doc.pages) for doc in docs)
    if pages > rules.MAX_PAGES:
        raise _conflict("summary_too_many_pages")
    # Never cut: a summary of part of an envelope would read as one of all of it.
    size = summary.request_bytes(docs)
    if summary.text_bytes(docs) > summary.MAX_TEXT_BYTES or size > summary.ceiling_bytes(model):
        raise _conflict("summary_too_large")
    cap = summarising.cost_cap
    worst = summary.worst_case(model, size)
    if cap is not None and worst > cap:
        log.warning(
            "a summary was refused: it could cost more than the cap",
            extra={"profile_id": model.profile_id, "cap": str(cap)},
        )
        raise _conflict("summary_over_cost_cap")

    arguments = summary.request(profile_id=model.profile_id, strict=model.strict_tools, docs=docs)
    tokens_in = tokens_out = calls = not_valid = 0
    call_ms = 0
    spent = Decimal(0)
    request_id: str | None = None
    given: list[rules.StatementIn] | None = None
    model_error: str | None = None
    for attempt in range(summary.TRIES):
        if attempt and cap is not None and spent + worst > cap:
            break
        call_started = timing.clock()
        try:
            reply = summary.parse_reply(summarising.bedrock.converse(arguments))
        except BedrockFailed as exc:
            log.error("the summary model's call failed", extra={"error": exc.code})
            model_error = exc.code
            break
        calls += 1
        call_ms = min(timing.MAX_MS, call_ms + timing.since(call_started))
        tokens_in += reply.input_tokens
        tokens_out += reply.output_tokens
        spent += query.call_cost(model, reply.input_tokens, reply.output_tokens)
        request_id = reply.request_id or request_id
        if reply.given is not None:
            given, not_valid = reply.given, reply.not_valid
            break
    result = summary.judged(given or [], docs)
    kept = summary.ordered(result.kept)
    record = summary.record(len(given or []), not_valid, result)
    if given is None:
        error: str | None = MODEL_NOT_ANSWERED
    elif not kept:
        error = NO_STATEMENT_SHOWN
    else:
        error = None

    summary_id = uuid.uuid4()
    requested_at = dt.datetime.now(dt.UTC)
    composed = summary.composed(kept)
    sources = _sources(kept, several=len(docs) > 1)
    dropped = _dropped(result, not_valid, several=len(docs) > 1)
    result_key: str | None = None
    if package_id is not None and composed is not None:
        # Exactly what is answered, so that reading it again gives the same summary.
        stored = {
            "kind": "envelope_summary",
            "version": RECORD_VERSION,
            "summary_id": str(summary_id),
            "package_id": str(package_id),
            "requested_at": requested_at.isoformat(),
            "wording_version": rules.WORDING_VERSION,
            "summary": composed,
            "sources": [source.model_dump() for source in sources],
            "dropped_statements": [one.model_dump() for one in dropped],
        }
        key = keys.cases_summary_key(package_id, summary_id)
        try:
            write = package_store.package(
                account.tenant_id, StorageAccess.CASE_SUMMARY, "summary_record", package_id
            )
            body_bytes = json.dumps(stored, ensure_ascii=False).encode("utf-8")
            summarising.package_objects.put(write, key, body_bytes)
            result_key = key
        except Exception as exc:
            # The call was made and is recorded all the same; the summary is not shown.
            log.error("a summary could not be stored", extra={"error": type(exc).__name__})
            error, composed, sources = RECORD_NOT_STORED, None, []
    shown = record.shown if error is None else 0
    conn.execute(
        text(
            "INSERT INTO assay.envelope_summaries (id, tenant_id, document_id, attempt, "
            "requested_by, requested_at, status, model_id, pages, statements_given, "
            "statements_shown, record, wording_version, error_code, duration_ms, package_id, "
            "result_key) VALUES (:id, "
            ":tenant, :document, :attempt, :by, :at, :status, :model, :pages, :given, :shown, "
            "CAST(:record AS jsonb), :version, :error, :duration, :package, :key)"
        ),
        {
            "id": summary_id,
            "tenant": account.tenant_id,
            "document": None if document is None else document.id,
            "attempt": None if document is None else document.content_attempt,
            "package": package_id,
            "key": result_key,
            "by": account.user_id,
            "at": requested_at,
            "status": "complete" if error is None else "failed",
            "model": model.model_id,
            "pages": pages,
            "given": record.given,
            "shown": shown,
            "record": record.model_dump_json(),
            "version": rules.WORDING_VERSION,
            "error": error,
            "duration": timing.since(started),
        },
    )
    if calls:
        conn.execute(
            text(
                "INSERT INTO assay.ai_usage (tenant_id, job, model_id, summary_id, "
                "input_tokens, output_tokens, cost, request_id, service, operation, "
                "model_version, step, duration_ms) VALUES (:tenant, :job, :model, :summary, "
                ":tin, :tout, :cost, :rid, 'bedrock', 'Converse', :profile, :job, :duration)"
            ),
            {
                "tenant": account.tenant_id,
                "job": SUMMARY_JOB,
                "model": model.model_id,
                "summary": summary_id,
                "tin": tokens_in,
                "tout": tokens_out,
                "cost": spent,
                "rid": request_id,
                "profile": model.profile_id,
                "duration": call_ms,
            },
        )
    # Counts, IDs and the catalog's own name for the model: never a statement's words.
    audit.write(
        conn,
        tenant_id=account.tenant_id,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category="document",
        action="envelope_summary_made",
        target_type="envelope_summary",
        target_id=str(summary_id),
        target_label=None,
        detail={
            **(
                {"document_id": str(document.id)}
                if document is not None
                else {"package_id": str(package_id)}
            ),
            "pages": pages,
            "statements_given": record.given,
            "statements_shown": shown,
            "model": model_row.name,
            "status": "complete" if error is None else "failed",
            "wording_version": rules.WORDING_VERSION,
        },
        request=request_info(request),
    )
    # Counts and codes only.
    log.info(
        "envelope summary made",
        extra={
            "pages": pages,
            "request_bytes": size,
            "statements_given": record.given,
            "statements_shown": shown,
            "not_shown": dict(record.dropped),
            "places_corrected": record.places_corrected,
            "model_calls": calls,
            "model_error": model_error,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "call_ms": call_ms,
            "total_ms": timing.since(started),
            "status": "complete" if error is None else "failed",
        },
    )
    row = conn.execute(text(ONE + "WHERE s.id = :id"), {"id": summary_id}).one()
    return SummaryOut(
        **_record(row, caller, usage=True),
        summary=None if composed is None else SummaryTextOut.model_validate(composed),
        sources=sources,
        dropped_statements=dropped,
    )
