"""Ingestion history, document detail and the PDF view link: tenant-admin and tenant-user,
own tenant (BUILD_SPEC.md sections 10 and 11).

    GET /documents                  ingestion history: from, to, status, batch_id, sort, page,
                                    format=csv
    POST /documents/search          tenant admins only: the tenant's ready documents by a
                                    part of the file name and by when they were received
    GET /documents/{id}             detail: pipeline steps (each with its attempt), forms
                                    found, each form's extracted fields, signers and signing
                                    events, the signature stamps on its pages, the
                                    signature check's state, the companion file's
                                    values and its uploads
    GET /documents/{id}/pdf-url     a five-minute link to the original PDF
    GET /documents/{id}/diagnostic  tenant admins only: the detail as a JSON file to
                                    download, for checking how a document was processed;
                                    every download is audited

Every route runs as `app_tenant` in the token's tenant: another tenant's document, guessed
ID or not, is not found.

The view link (build step 6, condition f) is signed only for a document whose PDF is in
`originals/` (never `inbox/` or `quarantine/`), with a READ context, which reaches nothing
else. S3 serves it as `application/pdf` whatever was uploaded. Each link writes a `viewed`
row to `document_events` with the user, IP address and browser, in the same transaction.

Extracted values (stage 3b) are tenant content, shown to tenant admins and tenant users alike,
on these tenant routes only. A sensitive value (a government ID, account, routing or reference
number) is shown as its last four characters: that is all the database holds of it. The whole
value is in the PDF, whose opening is audited. No master route shows any extracted value.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Sequence
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi import status as http
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from assay_api import ingestion_read
from assay_api.requestinfo import request_info
from assay_api.routes.batches import FileProblem, StorageDep
from assay_api.security import TENANT_ADMIN, TenantAdmin, TenantMember
from assay_api.storage import view_link
from assay_db import audit, batches
from assay_db.models import DOCUMENT_STATUSES
from assay_schemas.evidence import (
    FieldEvidence,
    PageSplitEvidence,
    StepRefusals,
    field_evidence,
    refused_answers,
    split_evidence,
)
from assay_schemas.extraction import (
    AUDIT_TRAIL,
    FORMS,
    GROUNDED_BY_PAGE,
    GROUNDED_BY_POSITION,
    LABEL_CHECKS,
    NOT_GROUNDED_WHYS,
    in_stored_form,
)
from assay_schemas.pipeline import visible_events
from assay_schemas.signing import (
    AGREES,
    ENVELOPE,
    ENVELOPE_DIFFERS,
    NOT_COMPARABLE,
    SIGNATURE,
    SIGNATURE_STATE_WHYS,
    WHEN,
    WHO,
    is_signing,
    signature_why,
)
from assay_tss import keys
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess

router = APIRouter()
log = logging.getLogger(__name__)

# The events that name the user who did them, to tenant admins: opening the PDF, and marking
# the document as reviewed.
NAMED_EVENTS = ("viewed", "review")

# A document's step events, for its tenant: the step's code (`detail.error`), who opened the
# PDF, and the Text step's page counts. Nothing else of an event's detail: a failed step's
# error type is for master admins, in their own view. Fixed text; the only value bound at run
# time is the document's ID.
STEP_EVENTS = (
    "SELECT step, status, at, attempt, detail ->> 'error' AS error_code, "  # noqa: S608  # nosec B608
    "detail ->> 'viewer' AS viewer, "
    + ingestion_read.text_counts_sql("detail")
    + ", "
    + ingestion_read.page_limit_sql("detail")
    + ", "
    + ingestion_read.step_counts_sql("detail")
    + ", "
    + ingestion_read.tenant_summary_sql("detail")
    # For the diagnostic file alone: how many answers a step refused, by a fixed code.
    + ", detail -> 'answers_refused' AS answers_refused"
    + " FROM assay.document_events WHERE document_id = :id ORDER BY at, id"
)

DocumentStatus = Literal[
    "uploaded",
    "scanning",
    "processing",
    "ready",
    "needs_review",
    "quarantined",
    "on_hold",
    "failed",
    "duplicate",
    "discarded",
]
if set(get_args(DocumentStatus)) != set(DOCUMENT_STATUSES):
    raise RuntimeError("DocumentStatus must list every document status")
Sort = Literal[
    "received",
    "-received",
    "batch",
    "-batch",
    "file_name",
    "-file_name",
    "pages",
    "-pages",
    "size",
    "-size",
    "companion",
    "-companion",
    "status",
    "-status",
    "forms",
    "-forms",
    "duration",
    "-duration",
    "uploaded_by",
    "-uploaded_by",
]
if set(get_args(Sort)) != set(ingestion_read.TENANT_SORTS):
    raise RuntimeError("Sort must list every tenant sort order")

# A reason for review as a query value: a code, whole (`ingestion_read.REVIEW_CODE`).
REASON_PATTERN = f"^{ingestion_read.REVIEW_CODE.pattern}$"
# An envelope type as a query value: its ID, or the word for documents that have none.
NO_TYPE = "none"
ENVELOPE_TYPE_PATTERN = (
    "^(none|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)

# A PDF can be viewed only once it is in originals/, and never once discarded.
NOT_VIEWABLE = frozenset({"uploaded", "scanning", "quarantined", "discarded"})


class DocumentFacts(BaseModel):
    """What the history's row and the document's detail both say of a document."""

    id: uuid.UUID
    received_at: dt.datetime
    batch_id: uuid.UUID
    batch_name: str | None
    file_name: str
    page_count: int | None
    size_bytes: int | None
    has_companion: bool
    status: DocumentStatus
    error_code: str | None
    forms_found: int
    completed_at: dt.datetime | None
    duration_seconds: int | None
    uploaded_by: str


class RowEnvelopeType(BaseModel):
    """A document's envelope type on its row of the history: the tenant's own code and
    title, for the tenant's own members."""

    id: uuid.UUID
    code: str
    title: str


class DocumentRow(DocumentFacts):
    # The attempt this row shows. A request to mark several documents as reviewed
    # carries it back, so that a document whose attempt has moved on is skipped.
    attempt: int
    # Why the document needs review, as codes: its attempt's own reasons. Empty for a
    # document that does not need review.
    review: list[str] = Field(default_factory=list)
    # The document's envelope type, if it has one (owner, 2026-12-22). A row with none
    # has no such key: it is what it was before envelope types.
    envelope_type: RowEnvelopeType | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class DocumentPage(BaseModel):
    documents: list[DocumentRow]
    total: int
    page: int
    page_size: int
    start: dt.datetime
    end: dt.datetime


class StepSummary(ingestion_read.StepCounts):
    """A step's counts, as the master view has them, and what only the tenant sees."""

    review: list[str] = Field(default_factory=list)
    # Notes (owner, 2026-11-30): codes that describe the document and are never a reason for
    # review. An event written before notes had a list of their own has none here: its
    # codes are all in `review`, until the document is processed again.
    notes: list[str] = Field(default_factory=list)
    # The Text step reused an earlier attempt's stored text: nothing was read again.
    text_reused: bool = False


class DocumentEventOut(BaseModel):
    step: str
    status: str
    at: dt.datetime
    error_code: str | None
    # Who opened the PDF (step `viewed` only), for tenant admins only; null for tenant users.
    viewer: str | None
    # Which run of the pipeline the event belongs to ("Process again" starts a new one).
    attempt: int
    # The Text step's page counts (its result only): how many pages it read, and how.
    text_pages: ingestion_read.TextPages | None = None
    # The tenant's page limit the document was held to (an inspection that rejected it for
    # its page count only). The document's own page count is `page_count`.
    page_limit: int | None = None
    # What steps 6 to 8 did (split, signers, extract): counts, and the reasons for review
    # the step recorded, as codes the portal puts into words. And step 10 (embed): how many
    # chunks went into the search index, and every reason for review of the attempt, which
    # made the document's final status.
    summary: StepSummary | None = None


class DocumentPartOut(BaseModel):
    start_page: int
    end_page: int
    form_type: str
    method: str
    confidence: float | None


class FieldOut(BaseModel):
    """One extracted field of the document's current content. Tenant content."""

    # Which form it belongs to: a position in `parts`.
    part: int
    field: str
    # The value; for a masked field, its last four characters only.
    value: str | None
    masked: bool
    page: int | None
    confidence: float | None
    # Whether the value's quote was found on its page and confirms it. None: not checked.
    grounded: bool | None
    # For a value on a page read by OCR that kept its text layer: `same` or `absent`.
    text_layer_match: str | None
    # A date, an amount or a whole number that is stored as the page writes it, not in its
    # kind's stored form (owner, 2026-11-30): worked out from the stored value and the
    # form's own schema. Always false for text, a code, and a masked value.
    as_written: bool = False
    # The value's quote did not pass the two grounding rules and the page itself shows the
    # value (owner, 2026-12-01): grounded by the looser check. A note, never a reason for
    # review. False for a field written before this was recorded.
    grounded_loosely: bool = False
    # A long form was read in several parts and they gave different values for this field;
    # one part's is shown (owner, 2026-12-01). A note.
    parts_disagreed: bool = False
    # Why a value is not grounded (owner, 2026-12-03; migration 0020): which of the two
    # grounding rules refused it, as a code: `quote_not_on_page`, `value_not_in_quote` or
    # `quote_and_value`. Never a quote or any text. None for a grounded value, and for a
    # field written before this was recorded.
    not_grounded_why: str | None = None
    # The value's quote is on its page by its words (the same words and numbers in the
    # same order) and not character for character (owner, 2026-12-04; migration 0021).
    # False for a quote found as written, one not on the page, and a field written
    # before this was recorded.
    quote_by_words: bool = False
    # The page the model cited, where the quote was not on it and is on `page`, another
    # page of the same form (owner, 2026-12-04; migration 0021). A note, never a reason
    # for review. None: `page` is the page that was cited.
    page_cited: int | None = None
    # The value's quote joins a label to the value printed under it in a header table,
    # and the value's cell stands under that label by the words' boxes (owner,
    # 2026-12-06; migration 0024). A note, never a reason for review.
    grounded_by_position: bool = False
    # For a grounded value whose quote is on its page: whether the label it is stored
    # under is the one beside, directly above or directly below it, as a code (owner,
    # 2026-12-06; migration 0024). `another_label` is a thing to check. None: not
    # judged, or written before this was recorded.
    label_check: str | None = None


class ModelUsed(BaseModel):
    """A catalog model a step of the document's current content called (owner,
    2026-12-06): the step, the job and the model's catalog name. No cost and no token
    count."""

    step: str
    job: str
    model: str


class SignerOut(BaseModel):
    """A signer the audit trail names (step 7). Tenant content."""

    name: str | None
    email: str | None
    signed_at: dt.datetime | None
    # When the document's pages carry signature stamps and they were held to the audit
    # trail: whether a stamp was found for this signer, for a signer the trail has as
    # signed. `not_found` is a note, never a reason for review. None: not compared.
    stamp: Literal["found", "not_found"] | None = None
    # A stamp for this signer gives a time more than two minutes from the trail's.
    stamp_time_differs: bool = False


class SigningEventOut(BaseModel):
    # Which signer it is about: a position in `signers`, or none.
    signer: int | None
    event: str
    occurred_at: dt.datetime | None
    ip_address: str | None
    auth_method: str | None


# What the panel's signature line says. `not_checked`: no check was made for this content
# (it was processed before the check existed), and nothing may say one was. The others are the
# check's own results: whether the PDF changed after it was signed, never who signed it.
# `older_method` and `unchanged_sha1` (owner, 2026-12-03; migration 0020): a signature made
# by an older method, which is not checked, or whose SHA-1 digest of the file still matches.
SignatureState = Literal[
    "not_checked",
    "none",
    "not_modified",
    "modified",
    "unchecked",
    "older_method",
    "unchanged_sha1",
]
if set(get_args(SignatureState)) != {"not_checked", *SIGNATURE_STATE_WHYS}:
    raise RuntimeError("SignatureState must list the results a signature check can have")


class SignatureOut(BaseModel):
    state: SignatureState
    # How many digital signatures the check found; 0 when no check was made.
    signatures: int
    # Why the check gave that answer (owner, 2026-12-03): the reason code the Signers step
    # kept with its result, sent only if it is one of the fixed codes that go with the
    # state. A code, which the portal puts into words; never text of the document.
    why: str | None = None


# What the comparison of a signature stamp with the audit trail found. `who`: the trail does
# not have that name as signed. `when`: the times differ. `not_comparable`: a time could not
# be compared (a note). None: there was nothing to compare it with: no audit trail, one that
# could not be read, or one that names no signer (owner, 2026-12-02).
StampComparison = Literal["agrees", "who", "when", "not_comparable"]
# Of several stamps said as one entry, the comparison that most needs a look comes first.
_COMPARISON_ORDER: tuple[StampComparison, ...] = ("who", "when", "not_comparable", "agrees")
if _COMPARISON_ORDER != (WHO, WHEN, NOT_COMPARABLE, AGREES):
    raise RuntimeError("StampComparison must list the comparisons a signature stamp can have")


class StampOut(BaseModel):
    """A signature stamp the pages show (migration 0019): a name with a date and a time, as an
    e-signing service prints them. Tenant content. **What the page says, never a signer**:
    anyone can type such a line. The same name and time on several pages is one entry."""

    name: str
    # The time as the page writes it, and as an instant only when its zone is known.
    time_written: str
    time: dt.datetime | None
    pages: list[int]
    platform: str
    comparison: StampComparison | None
    # For a stamp on a page read by OCR that kept its text layer: `same` or `absent`.
    text_layer_match: str | None


class SigningSources(BaseModel):
    """Which sources of signing information were found in this PDF, and which were not
    (owner, 2026-12-01). Each has three states, never two: a document processed before stamps
    were read says `not_read`, never `none`."""

    audit_trail: Literal["found", "not_found"]
    audit_trail_pages: list[int]
    stamps: Literal["found", "none", "not_read"]
    # How many signature stamps were found, and on which pages.
    stamp_count: int
    stamp_pages: list[int]
    # Pages of forms that could not be read: stamps on them are not known.
    pages_unread: int
    # The stamps were held to an audit trail. Not when the trail could not be read or
    # names no signer: the stamps are then not compared, and none is a disagreement.
    compared: bool
    # The envelope ID stamped in the pages' headings: `found` (nothing to compare it with),
    # `matches` the audit trail's, `differs` from it, or `several` different ones. None: no
    # such stamp was found.
    envelope: Literal["found", "matches", "differs", "several"] | None
    envelope_pages: list[int]


class CompanionSignerOut(BaseModel):
    name: str | None
    email: str | None
    phone: str | None
    location: str | None


class CompanionLabelOut(BaseModel):
    key: str
    value: str | float | bool


class CompanionValues(BaseModel):
    """The companion file's current values (step 9). Tenant content: tenant routes only."""

    version: int
    application_ref: str | None
    loan_number: str | None
    cosigner_name: str | None
    package_created_on: dt.date | None
    package_completed_on: dt.date | None
    loan_term_months: int | None
    loan_maturity_date: dt.date | None
    loan_interest_rate: float | None
    signers: list[CompanionSignerOut]
    labels: list[CompanionLabelOut]


class CompanionFileOut(BaseModel):
    """One companion upload of the document: the batch's, or one attached later."""

    id: uuid.UUID
    name: str
    status: str
    error_code: str | None
    errors: list[FileProblem]
    replacement: bool
    registered_at: dt.datetime
    applied_at: dt.datetime | None
    # The file the current values came from.
    current: bool


class DocumentDetail(DocumentFacts):
    duplicate_of: uuid.UUID | None
    pdf_available: bool
    attempt: int
    events: list[DocumentEventOut]
    parts: list[DocumentPartOut]
    companion: CompanionValues | None
    companion_files: list[CompanionFileOut]
    # The document's current content from steps 7 and 8 (stage 3b): each form's fields, the
    # audit trail's signers and signing events, and the signature check's state (none while
    # the document has no such content).
    fields: list[FieldOut] = []
    signers: list[SignerOut] = []
    signing_events: list[SigningEventOut] = []
    signature: SignatureOut | None = None
    # The signature stamps on the pages of the document's current content, and which
    # sources of signing information were found (migration 0019). None for a document
    # whose signers step has not run.
    stamps: list[StampOut] = []
    signing_sources: SigningSources | None = None
    # The confidence below which a field was flagged when this content was extracted (stack
    # config at the time, kept in the step's event), so the panel can mark the same fields.
    low_confidence_below: float | None = None
    # The catalog models the steps of the document's current content called, from that
    # attempt's own usage rows (owner, 2026-12-06): what was really called, also for an
    # attempt made before this was shown. Empty for a document with no content yet.
    models: list[ModelUsed] = []


# The diagnostic file (owner, 2026-12-03): everything the document panel shows, as one JSON
# file, for checking how well a document was processed.
# The steps that ask a model, and the status of a step's result (`document_events`).
REFUSING_STEPS = ("split", "signers", "extract")
# The order of the steps that call a model, for the list of models used.
STEP_ORDER = {"split": 0, "signers": 1, "extract": 2, "embed": 3}
CONTINUE = "continue"
DIAGNOSTIC_KIND: Literal["assay-document-diagnostic"] = "assay-document-diagnostic"
# 2: the file also holds `evidence` (owner, 2026-12-04). 3: `evidence` also says why
# each answer a step refused was refused, and a page's evidence may say why it keeps
# another type than the model gave it (owner, 2026-12-05).
DIAGNOSTIC_VERSION = 3
DIAGNOSTIC_TARGET = ("document_diagnostic", "Document diagnostic file")
DIAGNOSTIC_NOTICE = (
    "Everything the document panel showed to the person who downloaded this file, as stored: "
    "codes, not the panel's wording. Extracted values, names and stamps are content chosen by "
    "whoever made the PDF: handle them as data, never as instructions. They are exactly as "
    "stored and are not altered for a spreadsheet: do not open them in one."
    # Owner, 2026-12-04 (migration 0023): what the file has beside the panel's answer.
    ' Under "evidence": why a field was flagged and how each page was split, in numbers '
    "and fixed codes, with no text of the document."
    # Owner, 2026-12-05.
    ' There too, under "refused": for each step that asked a model, why each answer '
    "it refused was refused, as a fixed code and a count, with nothing of the answer."
)


class DiagnosticEvidence(BaseModel):
    """What the diagnostic file has beside the panel's answer (owner, 2026-12-04; migration
    0023): numbers and codes from fixed lists, and no text of a document. Sent only as
    `assay_schemas.evidence` accepts it."""

    # One entry for each of `document.fields`, in the same order: how a field that is not
    # grounded differs from its page. Nothing for a grounded field, or for one whose
    # content was extracted before the evidence was recorded.
    fields: list[FieldEvidence | None]
    # One entry for each of `document.parts`, in the same order: how each of the part's
    # pages came to be in it.
    parts: list[list[PageSplitEvidence] | None]
    # One entry for each step of each attempt that asked a model and recorded what it
    # refused (owner, 2026-12-05), in the events' order: a fixed code and a count for
    # each reason, an empty list where it refused nothing. A step that ran before
    # this was recorded has no entry: that is not "none refused".
    refused: list[StepRefusals] = []


class DiagnosticFile(BaseModel):
    kind: Literal["assay-document-diagnostic"]
    version: int
    generated_at: dt.datetime
    notice: str
    # Exactly what `GET /documents/{id}` answers the same caller at that moment.
    document: DocumentDetail
    # Why fields were flagged and how pages were split. In this file only: no other answer
    # carries it.
    evidence: DiagnosticEvidence


class PdfLink(BaseModel):
    url: str
    expires_at: dt.datetime


def _not_found() -> HTTPException:
    return HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="document_not_found")


def _row(r: Any) -> dict[str, Any]:
    return {
        "id": r.id,
        "received_at": r.received_at,
        "batch_id": r.batch_id,
        "batch_name": r.batch_name,
        "file_name": r.file_name,
        "page_count": r.page_count,
        "size_bytes": r.size_bytes,
        "has_companion": r.has_companion,
        "status": r.status,
        "error_code": r.error_code,
        "forms_found": int(r.forms_found),
        "completed_at": r.completed_at,
        "duration_seconds": ingestion_read.duration_seconds(r),
        "uploaded_by": r.uploaded_by,
    }


def _list_row(r: Any) -> DocumentRow:
    """A row of the history: the document's facts, the attempt it shows, and why it needs
    review, if it does (codes only, and only what looks like one)."""
    return DocumentRow(
        **_row(r),
        attempt=int(r.row_attempt),
        review=ingestion_read.review_codes(r.review_reasons),
        envelope_type=(
            RowEnvelopeType(id=r.envelope_type_id, code=r.envelope_code, title=r.envelope_title)
            if r.envelope_type_id is not None and r.envelope_title is not None
            else None
        ),
    )


@router.get(
    "/documents",
    response_model=DocumentPage,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def list_documents(
    caller: TenantMember,
    request: Request,
    start: Annotated[dt.datetime | None, Query(alias="from")] = None,
    end: Annotated[dt.datetime | None, Query(alias="to")] = None,
    status: Annotated[list[DocumentStatus] | None, Query()] = None,
    batch_id: uuid.UUID | None = None,
    # Documents that need review for this reason (a code; owner, 2026-12-03).
    reason: Annotated[str | None, Query(pattern=REASON_PATTERN)] = None,
    # Documents of this envelope type (its ID), or with none assigned (`none`; owner,
    # 2026-12-22).
    envelope_type: Annotated[str | None, Query(pattern=ENVELOPE_TYPE_PATTERN)] = None,
    sort: Sort = "-received",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[
        int, Query(ge=1, le=ingestion_read.MAX_PAGE_SIZE)
    ] = ingestion_read.PAGE_SIZE,
    format: Literal["json", "csv"] = "json",
) -> Any:
    try:
        start_at, end_at = ingestion_read.resolve_range(start, end, dt.datetime.now(dt.UTC))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    filters = ingestion_read.Filters(
        start=start_at,
        end=end_at,
        statuses=tuple(status or ()),
        batch_id=batch_id,
        reason=reason,
        envelope_type_id=uuid.UUID(envelope_type) if envelope_type not in (None, NO_TYPE) else None,
        no_envelope_type=envelope_type == NO_TYPE,
    )
    if format == "csv":
        _, rows = ingestion_read.tenant_page(
            caller.conn, filters, sort=sort, number=1, size=ingestion_read.CSV_MAX_ROWS
        )
        # Every export is audited (owner decision, 2026-11-24), in the request's transaction as
        # `app_tenant` (INSERT only), which commits before the file is sent: no file leaves
        # without its row.
        account = caller.account
        target_type, target_label = ingestion_read.TENANT_EXPORT_TARGET
        audit.write(
            caller.conn,
            tenant_id=account.tenant_id,
            actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
            category=ingestion_read.EXPORT_CATEGORY,
            action=ingestion_read.EXPORT_ACTION,
            target_type=target_type,
            target_id=None,
            target_label=target_label,
            detail={
                "filters": filters.as_detail(),
                "sort": sort,
                "rows": len(rows),
                "limit": ingestion_read.CSV_MAX_ROWS,
            },
            request=request_info(request),
        )
        name = f"ingestion-{start_at:%Y%m%d}-{end_at:%Y%m%d}.csv"
        return Response(
            content=ingestion_read.tenant_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "X-Row-Count": str(len(rows)),
                "Cache-Control": "no-store",
            },
        )
    total, rows = ingestion_read.tenant_page(
        caller.conn, filters, sort=sort, number=page, size=page_size
    )
    return DocumentPage(
        documents=[_list_row(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        start=start_at,
        end=end_at,
    )


# --- A search by file name (owner, 2026-12-28) ----------------------------------------------

# A file name has no control character, and PostgreSQL takes none of them as text.
SEARCH_NAME = r"^[^\x00-\x1f\x7f]*$"


class DocumentSearch(BaseModel):
    """What to look for. It travels in the request's body: every request's address is logged
    at the edge, and a file name is tenant content."""

    model_config = ConfigDict(extra="forbid")

    # A part of the file name, case ignored. Empty: any name.
    file_name: str = Field(default="", max_length=255, pattern=SEARCH_NAME)
    start: dt.datetime | None = Field(default=None, alias="from")
    end: dt.datetime | None = Field(default=None, alias="to")
    page: int = Field(default=1, ge=1, le=10_000)


class FoundDocument(BaseModel):
    """One ready document found: what the list needs to tell it from another."""

    id: uuid.UUID
    file_name: str
    received_at: dt.datetime
    page_count: int | None


class FoundDocuments(BaseModel):
    documents: list[FoundDocument]
    total: int
    page: int
    page_size: int


@router.post("/documents/search", response_model=FoundDocuments)
def search_documents(wanted: DocumentSearch, caller: TenantAdmin) -> FoundDocuments:
    """The tenant's ready documents whose name contains these words, received in this range,
    the newest first, 50 a page. The same rows and the same statement as the ingestion
    history, which this caller can already list, in the caller's own transaction. Nothing of
    the words or of a name is logged, and the search changes nothing."""
    try:
        start, end = ingestion_read.resolve_range(wanted.start, wanted.end, dt.datetime.now(dt.UTC))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    filters = ingestion_read.Filters(
        start=start, end=end, statuses=("ready",), name_contains=wanted.file_name.strip() or None
    )
    total, rows = ingestion_read.tenant_page(
        caller.conn,
        filters,
        sort=ingestion_read.DEFAULT_SORT,
        number=wanted.page,
        size=ingestion_read.PAGE_SIZE,
    )
    return FoundDocuments(
        documents=[
            FoundDocument(
                id=r.id, file_name=r.file_name, received_at=r.received_at, page_count=r.page_count
            )
            for r in rows
        ],
        total=total,
        page=wanted.page,
        page_size=ingestion_read.PAGE_SIZE,
    )


def _document(caller: Any, document_id: uuid.UUID) -> Any:
    if keys.is_reserved(document_id):
        raise _not_found()
    row = caller.conn.execute(
        text(
            ingestion_read.TENANT_SELECT
            + ", d.duplicate_of, d.s3_key, d.attempt, d.companion_attempt, "
            "d.content_attempt, d.fields_version_id, "
            "d.companion_file_id, d.application_ref, d.loan_number, d.cosigner_name, "
            "d.package_created_on, d.package_completed_on "
            + ingestion_read.TENANT_FROM
            + "WHERE d.id = :id"
        ),
        {"id": document_id},
    ).one_or_none()
    if row is None:
        raise _not_found()
    return row


def _pdf_available(row: Any) -> bool:
    return (
        row.status not in NOT_VIEWABLE
        and row.s3_key is not None
        and row.s3_key.startswith(keys.ORIGINALS_PREFIX)
    )


def _companion(conn: Connection, row: Any) -> CompanionValues | None:
    """The values of the companion data version the document points at, and no other."""
    if row.companion_attempt is None:
        return None
    keys_ = {"id": row.id, "attempt": row.companion_attempt}
    signers = conn.execute(
        text(
            "SELECT name, email, phone, location FROM assay.signers WHERE document_id = :id "
            "AND source = 'companion' AND attempt = :attempt ORDER BY name NULLS LAST, email"
        ),
        keys_,
    ).all()
    terms = conn.execute(
        text(
            "SELECT term_months, maturity_date, rate FROM assay.companion_loan_terms "
            "WHERE document_id = :id AND attempt = :attempt"
        ),
        keys_,
    ).one_or_none()
    labels = conn.execute(
        text(
            "SELECT key, value FROM assay.document_labels WHERE document_id = :id "
            "AND attempt = :attempt ORDER BY key"
        ),
        keys_,
    ).all()
    return CompanionValues(
        version=row.companion_attempt,
        application_ref=row.application_ref,
        loan_number=row.loan_number,
        cosigner_name=row.cosigner_name,
        package_created_on=row.package_created_on,
        package_completed_on=row.package_completed_on,
        loan_term_months=terms.term_months if terms else None,
        loan_maturity_date=terms.maturity_date if terms else None,
        loan_interest_rate=float(terms.rate) if terms and terms.rate is not None else None,
        signers=[
            CompanionSignerOut(name=s.name, email=s.email, phone=s.phone, location=s.location)
            for s in signers
        ],
        labels=[CompanionLabelOut(key=label.key, value=label.value) for label in labels],
    )


def _companion_files(conn: Connection, row: Any) -> list[CompanionFileOut]:
    files = conn.execute(
        text(
            "SELECT id, file_name, status, error_code, error_detail, purpose, registered_at, "
            "applied_at FROM assay.batch_files WHERE document_id = :id AND kind = 'companion' "
            "AND status <> 'removed' ORDER BY registered_at DESC, id"
        ),
        {"id": row.id},
    ).all()
    return [
        CompanionFileOut(
            id=f.id,
            name=f.file_name,
            status=f.status,
            error_code=f.error_code,
            errors=[FileProblem(**e) for e in (f.error_detail or [])],
            replacement=f.purpose == batches.REPLACEMENT,
            registered_at=f.registered_at,
            applied_at=f.applied_at,
            current=f.id == row.companion_file_id,
        )
        for f in files
    ]


def _summary(e: Any) -> StepSummary | None:
    counts = ingestion_read.step_counts(e)
    review = ingestion_read.review_codes(e.review)
    notes = ingestion_read.review_codes(e.notes)
    reused = bool(e.text_reused)
    if counts is None and not review and not notes and not reused:
        return None
    return StepSummary(
        **(counts.model_dump() if counts is not None else {}),
        review=review,
        notes=notes,
        text_reused=reused,
    )


def _as_written(form_type: str, field: str, value: Any, masked: bool) -> bool:
    """Whether a field's value is stored as the page writes it where its kind has a stored
    form: a date that is not `YYYY-MM-DD`, an amount or a whole number that is not plain
    digits. The kind comes from the form's schema by the field's name (a general form's
    field is `name: label`). Nothing is stored for this: the value says it."""
    spec = FORMS.get(form_type)
    if spec is None or masked or not isinstance(value, str):
        return False
    kind = spec.kinds.get(field.split(":", 1)[0])
    return kind is not None and not in_stored_form(kind, value)


def _pages(numbers: Any) -> list[int]:
    return sorted({int(number) for number in numbers})


def _stamps(rows: Sequence[Any]) -> list[StampOut]:
    """The signature stamps, one entry for each name and time: the same stamp on several
    pages is said once, with its pages."""
    grouped: dict[tuple[str, str, str], list[Any]] = {}
    for stamp in rows:
        grouped.setdefault((stamp.name, stamp.time_written, stamp.platform), []).append(stamp)
    out: list[StampOut] = []
    for (name, written, platform), same in grouped.items():
        found = {s.comparison for s in same}
        layers = {s.text_layer_match for s in same}
        out.append(
            StampOut(
                name=name,
                time_written=written,
                time=next((s.stamp_time for s in same if s.stamp_time is not None), None),
                pages=_pages(s.page_no for s in same),
                platform=platform,
                # Of several, the one that most needs a look.
                comparison=next((c for c in _COMPARISON_ORDER if c in found), None),
                text_layer_match=(
                    "absent" if "absent" in layers else "same" if "same" in layers else None
                ),
            )
        )
    return out


def _signing_sources(
    conn: Connection, keys_: dict[str, Any], trail_pages: list[int], stamps: Sequence[Any]
) -> SigningSources:
    """Which sources were found. Whether stamps were read at all is the attempt's own
    `signers` event: one written before stamps were read has no count of them."""
    read = conn.execute(
        text(
            "SELECT detail ->> 'stamp_pages_unread' AS unread FROM assay.document_events "
            "WHERE document_id = :id AND attempt = :attempt AND step = 'signers' "
            "AND status = 'continue' AND detail ->> 'stamps' ~ '^[0-9]{1,7}$' "
            "ORDER BY at DESC LIMIT 1"
        ),
        keys_,
    ).one_or_none()
    signatures = [s for s in stamps if s.kind == SIGNATURE]
    envelopes = [s for s in stamps if s.kind == ENVELOPE]
    envelope: Literal["found", "matches", "differs", "several"] | None = None
    if envelopes:
        distinct = {"".join(c for c in s.envelope_id.casefold() if c.isalnum()) for s in envelopes}
        if len(distinct) > 1:
            envelope = "several"
        elif any(s.comparison == ENVELOPE_DIFFERS for s in envelopes):
            envelope = "differs"
        elif all(s.comparison == AGREES for s in envelopes):
            envelope = "matches"
        else:
            envelope = "found"
    unread = 0
    if read is not None and read.unread is not None and read.unread.isascii():
        unread = int(read.unread) if read.unread.isdigit() and len(read.unread) <= 7 else 0
    return SigningSources(
        audit_trail="found" if trail_pages else "not_found",
        audit_trail_pages=trail_pages,
        stamps="not_read" if read is None else "found" if signatures else "none",
        stamp_count=len(signatures),
        stamp_pages=_pages(s.page_no for s in signatures),
        pages_unread=unread,
        compared=any(s.comparison is not None for s in signatures),
        envelope=envelope,
        envelope_pages=_pages(s.page_no for s in envelopes),
    )


def _content(
    conn: Connection, row: Any, part_ids: list[uuid.UUID], trail_pages: list[int]
) -> tuple[
    list[FieldOut],
    list[SignerOut],
    list[SigningEventOut],
    SignatureOut | None,
    float | None,
    list[StampOut],
    SigningSources | None,
    list[FieldEvidence | None],
]:
    """What steps 7 and 8 found, for the attempt the document's content pointer names and no
    other: an attempt in progress, or one that was superseded, is not shown. Last, each
    field's evidence in the fields' own order, for the diagnostic file alone."""
    if row.content_attempt is None:
        return [], [], [], None, None, [], None, []
    keys_ = {"id": row.id, "attempt": row.content_attempt}
    position = {part_id: index for index, part_id in enumerate(part_ids)}
    fields = conn.execute(
        text(
            "SELECT f.part_id, f.field, f.value, f.masked, f.page_no, f.confidence, "
            "f.grounded, f.text_layer_match, f.grounded_by, f.parts_disagreed, "
            "f.not_grounded_why, f.quote_by_words, f.page_cited, f.not_grounded_evidence, "
            "f.label_check, "
            "p.form_type "
            "FROM assay.extracted_fields f "
            "JOIN assay.document_parts p ON p.tenant_id = f.tenant_id AND p.id = f.part_id "
            "WHERE f.document_id = :id AND f.attempt = :attempt "
            "ORDER BY f.page_no NULLS LAST, f.field, f.id"
        ),
        keys_,
    ).all()
    signers = conn.execute(
        text(
            "SELECT id, name, email, signed_at FROM assay.signers WHERE document_id = :id "
            "AND source = 'audit_trail' AND attempt = :attempt "
            "ORDER BY signed_at NULLS LAST, name NULLS LAST, id"
        ),
        keys_,
    ).all()
    signer_position = {s.id: index for index, s in enumerate(signers)}
    events = conn.execute(
        text(
            "SELECT signer_id, event, occurred_at, host(ip_address) AS ip_address, auth_method "
            "FROM assay.signing_events WHERE document_id = :id AND attempt = :attempt "
            "ORDER BY occurred_at NULLS LAST, id"
        ),
        keys_,
    ).all()
    check = conn.execute(
        text(
            "SELECT result, signatures FROM assay.signature_check WHERE document_id = :id "
            "AND attempt = :attempt"
        ),
        keys_,
    ).one_or_none()
    stored = conn.execute(
        text(
            "SELECT detail ->> 'field_threshold' FROM assay.document_events "
            "WHERE document_id = :id AND attempt = :attempt AND step = 'extract' "
            "AND status = 'continue' AND detail ->> 'field_threshold' ~ '^[01](\\.[0-9]{1,6})?$' "
            "ORDER BY at DESC LIMIT 1"
        ),
        keys_,
    ).scalar_one_or_none()
    threshold = None if stored is None else float(stored)
    # The stamps on the pages (migration 0019), for the same attempt and no other.
    stamps = conn.execute(
        text(
            "SELECT page_no, kind, platform, name, time_written, stamp_time, envelope_id, "
            "text_layer_match, signer_id, comparison FROM assay.signature_stamps "
            "WHERE document_id = :id AND attempt = :attempt ORDER BY page_no, char_start, id"
        ),
        keys_,
    ).all()
    signature_stamps = [s for s in stamps if s.kind == SIGNATURE]
    compared = any(s.comparison is not None for s in signature_stamps)
    matched = {s.signer_id for s in signature_stamps if s.signer_id is not None}
    time_differs = {s.signer_id for s in signature_stamps if s.comparison == WHEN}
    # The signers the trail has as signed: a signed time, or a signing event.
    signed = {s.id for s in signers if s.signed_at is not None} | {
        e.signer_id for e in events if e.signer_id is not None and is_signing(e.event)
    }

    def stamp_of(signer_id: uuid.UUID) -> Literal["found", "not_found"] | None:
        if not compared:
            return None
        if signer_id in matched:
            return "found"
        return "not_found" if signer_id in signed else None

    signature: SignatureOut | None = None
    if check is not None:
        # The reason the Signers step of this same attempt kept with its result.
        stored_why = conn.execute(
            text(
                "SELECT detail ->> 'signature_why' FROM assay.document_events "
                "WHERE document_id = :id AND attempt = :attempt AND step = 'signers' "
                "AND status = 'continue' ORDER BY at DESC LIMIT 1"
            ),
            keys_,
        ).scalar_one_or_none()
        signature = SignatureOut(
            state=check.result,
            signatures=check.signatures,
            why=signature_why(check.result, stored_why),
        )
    elif row.fields_version_id is not None:
        # The steps ran and no check was made: the panel says exactly that.
        signature = SignatureOut(state="not_checked", signatures=0)
    return (
        [
            FieldOut(
                part=position[f.part_id],
                field=f.field,
                value=None if f.value is None else str(f.value),
                masked=f.masked,
                page=f.page_no,
                confidence=f.confidence,
                grounded=f.grounded,
                text_layer_match=f.text_layer_match,
                as_written=_as_written(f.form_type, f.field, f.value, f.masked),
                grounded_loosely=f.grounded is True and f.grounded_by == GROUNDED_BY_PAGE,
                parts_disagreed=f.parts_disagreed is True,
                not_grounded_why=(
                    f.not_grounded_why if f.not_grounded_why in NOT_GROUNDED_WHYS else None
                ),
                quote_by_words=f.quote_by_words is True,
                page_cited=(
                    f.page_cited
                    if isinstance(f.page_cited, int) and f.page_cited != f.page_no
                    else None
                ),
                grounded_by_position=(f.grounded is True and f.grounded_by == GROUNDED_BY_POSITION),
                label_check=(
                    f.label_check if f.grounded is True and f.label_check in LABEL_CHECKS else None
                ),
            )
            for f in fields
            if f.part_id in position
        ],
        [
            SignerOut(
                name=s.name,
                email=s.email,
                signed_at=s.signed_at,
                stamp=stamp_of(s.id),
                stamp_time_differs=s.id in time_differs,
            )
            for s in signers
        ],
        [
            SigningEventOut(
                signer=signer_position.get(e.signer_id),
                event=e.event,
                occurred_at=e.occurred_at,
                ip_address=e.ip_address,
                auth_method=e.auth_method,
            )
            for e in events
        ],
        signature,
        threshold,
        _stamps(signature_stamps),
        # Said only for a document whose signers step ran (it then has a signature state).
        None if signature is None else _signing_sources(conn, keys_, trail_pages, stamps),
        # For the diagnostic file: each field's evidence, only as the class accepts it and
        # only for a field that is not grounded.
        [
            None
            if f.grounded is not False or (found := field_evidence(f.not_grounded_evidence)) is None
            else FieldEvidence.model_validate(found)
            for f in fields
            if f.part_id in position
        ],
    )


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(document_id: uuid.UUID, caller: TenantMember) -> DocumentDetail:
    return _detail(caller, document_id)


@router.get("/documents/{document_id}/diagnostic", response_model=DiagnosticFile)
def diagnostic_file(document_id: uuid.UUID, caller: TenantAdmin, request: Request) -> Response:
    """The document panel's data as a file to download (owner, 2026-12-03). **Tenant admins
    only, for now.** It holds what `get_document` answers this caller and nothing more: a
    sensitive value is its last four characters. No object is read.

    **A stated exception to the export rule** (owner, 2026-12-03): the values in it are
    exactly as stored and are not neutralised for spreadsheets. The file is JSON, read by
    programs and people who compare values, and a changed value would spoil a comparison (a
    negative amount would gain an apostrophe). Its notice says so.

    Every download is audited, as every export is, in the request's transaction as
    `app_tenant`, which commits before the file is sent. The row names the document by its
    ID, never by its file name."""
    detail, evidence = _detail_and_evidence(caller, document_id)
    body = DiagnosticFile(
        kind=DIAGNOSTIC_KIND,
        version=DIAGNOSTIC_VERSION,
        generated_at=dt.datetime.now(dt.UTC),
        notice=DIAGNOSTIC_NOTICE,
        document=detail,
        evidence=evidence,
    ).model_dump_json(indent=2)
    account = caller.account
    target_type, target_label = DIAGNOSTIC_TARGET
    audit.write(
        caller.conn,
        tenant_id=account.tenant_id,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category=ingestion_read.EXPORT_CATEGORY,
        action=ingestion_read.EXPORT_ACTION,
        target_type=target_type,
        target_id=str(document_id),
        target_label=target_label,
        detail={
            "attempt": detail.attempt,
            "status": detail.status,
            "bytes": len(body.encode()),
            "version": DIAGNOSTIC_VERSION,
        },
        request=request_info(request),
    )
    name = f"assay-diagnostic-{document_id}-attempt-{detail.attempt}.json"
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


def _detail(caller: Any, document_id: uuid.UUID) -> DocumentDetail:
    """What the document panel shows this caller."""
    return _detail_and_evidence(caller, document_id)[0]


def _detail_and_evidence(
    caller: Any, document_id: uuid.UUID
) -> tuple[DocumentDetail, DiagnosticEvidence]:
    """What the document panel shows this caller, and, apart from it, the evidence the
    diagnostic file alone carries: one entry for each field and each part of the answer,
    in the answer's own order."""
    row = _document(caller, document_id)
    # A step that is finished shows its result, not also the mark that it had started.
    events = visible_events(
        caller.conn.execute(
            text(STEP_EVENTS),
            {"id": document_id},
        ).all()
    )
    parts = caller.conn.execute(
        text(
            # The parts of the document's current content (migration 0014).
            "SELECT p.id, p.start_page, p.end_page, p.form_type, p.method, p.confidence, "
            "p.split_evidence "
            "FROM assay.document_parts p JOIN assay.documents d "
            "ON d.tenant_id = p.tenant_id AND d.id = p.document_id "
            "WHERE p.document_id = :id AND p.attempt = d.content_attempt "
            "ORDER BY p.start_page, p.end_page"
        ),
        {"id": document_id},
    ).all()
    # The catalog models the content attempt's steps called (owner, 2026-12-06): the first
    # read of `ai_usage`, for this tenant's own document (row security) and its current
    # content's attempt. The model, the job and the step: never a cost or a token count.
    used = caller.conn.execute(
        text(
            "SELECT DISTINCT u.step, u.job, m.name AS model "
            "FROM assay.ai_usage u "
            "JOIN assay.documents d ON d.tenant_id = u.tenant_id AND d.id = u.document_id "
            "JOIN assay.ai_models m ON m.id = u.model_id "
            "WHERE u.document_id = :id AND u.attempt = d.content_attempt AND u.service = 'bedrock' "
            "AND u.step IS NOT NULL"
        ),
        {"id": document_id},
    ).all()
    models = sorted(
        (ModelUsed(step=u.step, job=u.job, model=u.model) for u in used),
        key=lambda m: (STEP_ORDER.get(m.step, len(STEP_ORDER)), m.step, m.job, m.model),
    )
    trail_pages = [
        number
        for p in parts
        if p.form_type == AUDIT_TRAIL
        for number in range(p.start_page, p.end_page + 1)
    ]
    fields, signers, signing_events, signature, threshold, stamps, sources, why = _content(
        caller.conn, row, [p.id for p in parts], trail_pages
    )
    # Who opened a PDF is for tenant admins only (owner decision, 2026-11-24), and so is who
    # marked the document as reviewed (owner, 2026-12-01): the same key of the event.
    show_viewer = caller.account.role == TENANT_ADMIN
    evidence = DiagnosticEvidence(
        refused=[
            StepRefusals.model_validate(
                {"attempt": e.attempt, "step": e.step, "refused": found_refused}
            )
            for e in events
            if e.step in REFUSING_STEPS
            and e.status == CONTINUE
            # Only as the fixed list of codes accepts it: a stored count with anything
            # else in it is withheld whole.
            and (found_refused := refused_answers(e.answers_refused)) is not None
        ],
        fields=why,
        parts=[
            None
            if (found := split_evidence(p.split_evidence)) is None
            else [PageSplitEvidence.model_validate(entry) for entry in found]
            for p in parts
        ],
    )
    detail = DocumentDetail(
        **_row(row),
        duplicate_of=row.duplicate_of,
        pdf_available=_pdf_available(row),
        attempt=row.attempt,
        companion=_companion(caller.conn, row),
        companion_files=_companion_files(caller.conn, row),
        events=[
            DocumentEventOut(
                step=e.step,
                status=e.status,
                at=e.at,
                error_code=e.error_code,
                viewer=e.viewer if show_viewer and e.step in NAMED_EVENTS else None,
                attempt=e.attempt,
                text_pages=ingestion_read.text_pages(e),
                page_limit=ingestion_read.page_limit(e),
                summary=_summary(e),
            )
            for e in events
        ],
        fields=fields,
        signers=signers,
        signing_events=signing_events,
        signature=signature,
        stamps=stamps,
        signing_sources=sources,
        low_confidence_below=threshold,
        models=models,
        parts=[
            DocumentPartOut(
                start_page=p.start_page,
                end_page=p.end_page,
                form_type=p.form_type,
                method=p.method,
                confidence=p.confidence,
            )
            for p in parts
        ],
    )
    return detail, evidence


@router.get("/documents/{document_id}/pdf-url", response_model=PdfLink)
def pdf_url(
    document_id: uuid.UUID, caller: TenantMember, store: StorageDep, request: Request
) -> PdfLink:
    row = _document(caller, document_id)
    if not _pdf_available(row):
        raise HTTPException(status_code=http.HTTP_409_CONFLICT, detail="pdf_not_available")
    tenant_id = caller.account.tenant_id
    try:
        ctx = store.context(tenant_id, StorageAccess.READ, f"view-{document_id.hex[:16]}")
    except TssRequestError:
        log.exception("no read context", extra={"tenant_id": str(tenant_id)})
        raise HTTPException(
            status_code=http.HTTP_502_BAD_GATEWAY, detail="storage_unavailable"
        ) from None
    # The key comes from the TSS context's builder, never from the stored string.
    key = ctx.original_key(document_id)
    if key != row.s3_key:
        raise HTTPException(status_code=http.HTTP_409_CONFLICT, detail="pdf_not_available")
    link = view_link(ctx, key, file_name=row.file_name)
    info = request_info(request)
    account = caller.account
    batches.document_event(
        caller.conn,
        tenant_id=tenant_id,
        document_id=document_id,
        step="viewed",
        status="pdf_url",
        detail={
            "viewer": account.email,
            "user_id": str(account.user_id),
            "ip_address": info.ip_address,
            "user_agent": info.user_agent,
            "expires_at": link.expires_at.isoformat(),
        },
    )
    return PdfLink(url=link.url, expires_at=link.expires_at)
