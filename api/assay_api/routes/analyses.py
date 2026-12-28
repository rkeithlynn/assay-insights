"""Contract Analysis (owner, 2026-12-25): the routes.

- `POST /analyses` (tenant admins and users): several ready documents of the caller's own
  tenant and one of the tenant's allowed models; code's checks, one model call, every
  finding judged in code (`assay_api.analysis`). The answer is the commentary.
  **Or one draft package in place of documents** (owner, 2026-12-27). **A tenant user
  analyses only a package they made, and sees only the analyses of those; another user's
  package, and an analysis of one, answer 404. A tenant admin sees all of the tenant's**
  (owner, 2026-12-28). It is a ready package whose files were read, each file one document of
  the analysis, by the same engine under the same limits. A package's files have no name:
  the kind the person chose stands in its place. An envelope type is held against the
  forms inside the package's envelope, and against nothing added beside it.
- `GET /analyses`, `GET /analyses/{id}`: the tenant's own results.
- `GET /analysis/models`: the models the tenant allows, by name, for the page's picker.
- `GET`, `PUT /settings/analysis-models` (tenant admins): the models the tenant allows for
  Contract Analysis, one or more, with one default. Until an admin chooses, the stack's
  default analysis model alone is allowed.

What is kept where:

- **The database** has counts, IDs and fixed codes: the analysis's row, its documents, one
  row a finding (`assay_schemas.analysis.FindingRecord`), and the call's usage row (job
  `analysis`).
- **The tenant's bucket** has the commentary: each finding's words, its places and their
  quoted words (a sensitive number cut to its last four), under the tenant's key. Written
  with a CHAT context and read back with a READ context, the two the API already holds.
  **A draft package's commentary is in the cases bucket**, under the package's own prefix,
  and never in the archive bucket: written and read with a `case_commentary` context. Only
  tenant admins see one.
- **A model** is sent each document's page text, as data, under labels: no file name, no
  ID, no tenant. Nothing of it is logged.

No master route: a master role sees an analysis only as calls, tokens and cost under its
own job on Billing.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator
from sqlalchemy import text
from starlette import status as http

from assay_api import analysis, query, timing, typecheck
from assay_api.bedrock import Bedrock, BedrockFailed
from assay_api.package_docs import (
    FormsNotToldApart,
    NoEnvelopeFile,
    docs_of,
    envelope_forms,
)
from assay_api.package_objects import (
    PackageObjects,
    S3PackageObjects,
    read_package,
    text_unavailable,
)
from assay_api.package_text import NotAPackageText
from assay_api.requestinfo import request_info
from assay_api.routes.batches import StorageDep
from assay_api.routes.chat import ChatLog, S3ChatLog, _context
from assay_api.routes.packages import StorageDep as PackageStorageDep
from assay_api.routes.packages import made_by_another, only_own
from assay_api.security import Caller, TenantAdmin, TenantMember
from assay_api.storage import PackageStorage
from assay_api.texts import S3TextStore, TextStore
from assay_api.texts import pages_of as _pages
from assay_db import audit, envelopes
from assay_db.models import ANALYSIS_JOB
from assay_schemas import analysis as rules
from assay_schemas.extraction import AUDIT_TRAIL, ID_DOCUMENT, LOAN_APPLICATION, PAYSTUB
from assay_tss import keys
from assay_tss.models import StorageAccess, StorageContext

log = logging.getLogger(__name__)
router = APIRouter()

MAX_LISTED = 50
RECORD_VERSION = 1
READ_TOGETHER = 6
FORMS = (LOAN_APPLICATION, PAYSTUB, ID_DOCUMENT)
ADMIN = "tenant-admin"


class Analysing:
    """What an analysis needs besides storage: Bedrock, the profiles the API may call, the
    profile that alone is allowed until a tenant's admin chooses (`ANALYSIS_DEFAULT_PROFILE`),
    the most one analysis may cost in US dollars (`ANALYSIS_COST_CAP`), and where the
    commentary and the page texts are."""

    def __init__(
        self,
        *,
        bedrock: Bedrock,
        profiles: frozenset[str],
        default_profile: str | None,
        cost_cap: Decimal | None = None,
        log: ChatLog | None = None,
        texts: TextStore | None = None,
        package_objects: PackageObjects | None = None,
    ) -> None:
        self.bedrock = bedrock
        self.profiles = profiles
        self.default_profile = default_profile
        self.cost_cap = cost_cap
        self.log: ChatLog = log or S3ChatLog()
        self.texts: TextStore = texts or S3TextStore()
        self.package_objects: PackageObjects = package_objects or S3PackageObjects()


def analysing(request: Request) -> Analysing:
    value: Analysing | None = getattr(request.app.state, "analysing", None)
    if value is None:
        raise HTTPException(
            status_code=http.HTTP_503_SERVICE_UNAVAILABLE, detail="analysis_not_available"
        )
    return value


AnalysingDep = Annotated[Analysing, Depends(analysing)]


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=http.HTTP_409_CONFLICT, detail=code)


# --- The models a tenant allows -------------------------------------------------------------

ELIGIBLE = (
    "SELECT id, name, profile_id, price_in, price_out, strict_tools, long_prompt_tokens, "
    "long_price_in, long_price_out FROM assay.ai_models "
    "WHERE status = 'active' AND 'query' = ANY(jobs) ORDER BY name, id"
)
ALLOWED = (
    "SELECT model_id, is_default FROM assay.tenant_analysis_models "
    "WHERE tenant_id = :tenant AND allowed ORDER BY model_id"
)


class ModelName(BaseModel):
    id: uuid.UUID
    name: str


class AnalysisModels(BaseModel):
    """The models the caller's tenant allows for Contract Analysis, and its default."""

    models: list[ModelName]
    default: uuid.UUID | None


class ModelPrice(ModelName):
    price_in: Decimal
    price_out: Decimal


class AnalysisModelSettings(BaseModel):
    """For a tenant admin: every model that may be allowed, those that are, the default,
    and whether an admin has chosen yet (`chosen`). Not chosen: the one default alone."""

    catalog: list[ModelPrice]
    allowed: list[uuid.UUID]
    default: uuid.UUID | None
    chosen: bool


class AnalysisModelsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)]
    default: uuid.UUID


def _eligible(caller: Caller, analysing: Analysing) -> list[Any]:
    """Every model a tenant may allow: active, with the query job, and one the API may call."""
    rows = caller.conn.execute(text(ELIGIBLE)).all()
    return [r for r in rows if r.profile_id in analysing.profiles]


def _allowed(caller: Caller, analysing: Analysing) -> tuple[list[Any], uuid.UUID | None, bool]:
    """The tenant's allowed models (as catalog rows), its default, and whether an admin has
    chosen. Until one has: the stack's default analysis model alone, if it is eligible."""
    eligible = {r.id: r for r in _eligible(caller, analysing)}
    rows = caller.conn.execute(text(ALLOWED), {"tenant": caller.account.tenant_id}).all()
    if rows:
        kept = [eligible[r.model_id] for r in rows if r.model_id in eligible]
        default = next((r.model_id for r in rows if r.is_default and r.model_id in eligible), None)
        return sorted(kept, key=lambda m: (m.name, str(m.id))), default, True
    first = next((m for m in eligible.values() if m.profile_id == analysing.default_profile), None)
    return ([first] if first is not None else []), (first.id if first is not None else None), False


@router.get("/analysis/models", response_model=AnalysisModels)
def analysis_models(caller: TenantMember, analysing: AnalysingDep) -> AnalysisModels:
    models, default, _ = _allowed(caller, analysing)
    return AnalysisModels(models=[ModelName(id=m.id, name=m.name) for m in models], default=default)


def _settings(caller: Caller, analysing: Analysing) -> AnalysisModelSettings:
    models, default, chosen = _allowed(caller, analysing)
    return AnalysisModelSettings(
        catalog=[
            ModelPrice(id=m.id, name=m.name, price_in=m.price_in, price_out=m.price_out)
            for m in _eligible(caller, analysing)
        ],
        allowed=[m.id for m in models],
        default=default,
        chosen=chosen,
    )


@router.get("/settings/analysis-models", response_model=AnalysisModelSettings)
def analysis_model_settings(caller: TenantAdmin, analysing: AnalysingDep) -> AnalysisModelSettings:
    return _settings(caller, analysing)


@router.put("/settings/analysis-models", response_model=AnalysisModelSettings)
def set_analysis_models(
    body: AnalysisModelsIn, caller: TenantAdmin, analysing: AnalysingDep, request: Request
) -> AnalysisModelSettings:
    conn = caller.conn
    account = caller.account
    eligible = {m.id: m for m in _eligible(caller, analysing)}
    wanted = list(dict.fromkeys(body.allowed))
    if any(model not in eligible for model in wanted) or body.default not in wanted:
        raise _conflict("model_not_available")
    before = _settings(caller, analysing)
    if before.chosen and set(before.allowed) == set(wanted) and before.default == body.default:
        return before
    tenant = account.tenant_id
    # No default while the rows change: one default a tenant is the table's own rule.
    conn.execute(
        text(
            "UPDATE assay.tenant_analysis_models SET is_default = false, updated_at = now() "
            "WHERE tenant_id = :tenant AND is_default"
        ),
        {"tenant": tenant},
    )
    conn.execute(
        text(
            "UPDATE assay.tenant_analysis_models SET allowed = false, selectable_id = NULL, "
            "updated_at = now() WHERE tenant_id = :tenant AND allowed "
            "AND NOT (model_id = ANY(:wanted))"
        ),
        {"tenant": tenant, "wanted": wanted},
    )
    for model in wanted:
        conn.execute(
            text(
                "INSERT INTO assay.tenant_analysis_models "
                "(tenant_id, model_id, selectable_id, allowed, is_default) "
                "VALUES (:tenant, :model, :model, true, :is_default) "
                "ON CONFLICT (tenant_id, model_id) DO UPDATE SET allowed = true, "
                "selectable_id = EXCLUDED.selectable_id, is_default = EXCLUDED.is_default, "
                "updated_at = now()"
            ),
            {"tenant": tenant, "model": model, "is_default": model == body.default},
        )

    def named(ids: Sequence[uuid.UUID], default: uuid.UUID | None) -> dict[str, Any]:
        return {
            "allowed": sorted(eligible[m].name for m in ids if m in eligible),
            "default": eligible[default].name if default in eligible else None,
        }

    audit.write(
        conn,
        tenant_id=tenant,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category="tenant",
        action="analysis_models_changed",
        target_type="tenant",
        target_id=str(tenant),
        target_label=account.tenant_name,
        detail={
            "before": named(before.allowed, before.default) | {"chosen": before.chosen},
            "after": named(wanted, body.default),
        },
        request=request_info(request),
    )
    return _settings(caller, analysing)


# --- An analysis ----------------------------------------------------------------------------


class AnalysisIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Exactly one of the two: stored documents, or one draft package the caller may reach.
    document_ids: (
        Annotated[list[uuid.UUID], Field(min_length=1, max_length=rules.MAX_DOCUMENTS)] | None
    ) = None
    package_id: uuid.UUID | None = None
    # One of the tenant's allowed models; left out, the tenant's default.
    model_id: uuid.UUID | None = None
    # One of the tenant's active envelope types, chosen by the person running the analysis
    # (owner, 2026-12-27): the group is then also checked against it, by code alone.
    envelope_type_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _documents_or_a_package(self) -> AnalysisIn:
        if (self.document_ids is None) == (self.package_id is None):
            raise ValueError("documents or a package, and not both")
        return self


class AnalysisDocumentOut(BaseModel):
    seq: int
    document_id: uuid.UUID
    file_name: str
    received_at: dt.datetime | None = None


class PlaceOut(BaseModel):
    # The document's place in `documents` (its `seq`), a page of it, and the quoted words.
    document: int
    page: int
    quote: str
    # True: the words are the name a license's barcode gave, not words the page prints.
    barcode: bool | None = None

    @model_serializer(mode="wrap")
    def _only_where_it_is_one(self, handler):  # type: ignore[no-untyped-def]
        """The key is left out for words a page prints, as every place was before packages."""
        out = handler(self)
        if not out.get("barcode"):
            out.pop("barcode", None)
        return out


class FindingOut(BaseModel):
    seq: int
    code: str
    subject: str
    kind: str
    source: str
    statement: str
    places: list[PlaceOut]


class AnalysisUsage(BaseModel):
    """What the analysis's model call cost. For tenant admins only."""

    model: str | None
    tokens_in: int
    tokens_out: int
    cost: Decimal
    duration_ms: int | None = None


class AnalysisSummary(BaseModel):
    id: uuid.UUID
    requested_at: dt.datetime
    status: str
    error: str | None = None
    documents: int
    findings: int
    # Who asked. For tenant admins only.
    requested_by: str | None = None
    # The catalog name of the model the analysis was asked of. For tenant admins only.
    model: str | None = None
    # The draft package it read, in place of stored documents.
    package_id: uuid.UUID | None = None
    # When its commentary was removed because the tenant's period for it was over.
    removed_at: dt.datetime | None = None

    @model_serializer(mode="wrap")
    def _only_for_a_package(self, handler):  # type: ignore[no-untyped-def]
        """The keys are left out for stored documents, as every answer was before packages."""
        out = handler(self)
        for key in ("package_id", "removed_at"):
            if out.get(key) is None:
                out.pop(key, None)
        return out


class AnalysisOut(AnalysisSummary):
    document_list: list[AnalysisDocumentOut]
    finding_list: list[FindingOut]
    findings_code: int
    findings_model: int
    # Findings of the model's that were not shown, by a fixed reason.
    not_shown: dict[str, int]
    checks_run: int
    check_version: int
    # Whether the model's part was produced. False: code's own findings only.
    model_answered: bool
    disclaimer: str
    usage: AnalysisUsage | None = None
    # What code says above the findings (owner, 2026-12-27): what the group holds and what
    # agrees. Codes and places in `document_list`; none for an analysis stored before it.
    overview: rules.Overview | None = None
    # The group checked against the envelope type its person chose, if one was chosen: each
    # form present or not found, each required field filled or not filled. By code alone.
    type_check: rules.TypeCheck | None = None


DOCUMENTS = (
    "SELECT id, file_name, received_at, status, content_attempt, text_version_id, page_count "
    "FROM assay.documents WHERE id = ANY(:ids)"
)
PARTS = (
    "SELECT p.document_id, p.form_type, p.start_page, p.end_page FROM assay.document_parts p "
    "JOIN assay.documents d ON d.tenant_id = p.tenant_id AND d.id = p.document_id "
    "AND p.attempt = d.content_attempt "
    "WHERE p.document_id = ANY(:ids) ORDER BY p.document_id, p.start_page"
)
# The values code may compare: grounded, not masked, not flagged as under another label,
# of the three built-in forms, at each document's content attempt.
FACTS = (
    "SELECT f.document_id, p.form_type, f.field, f.value, f.value_number, f.value_date, "
    "f.page_no FROM assay.extracted_fields f "
    "JOIN assay.documents d ON d.tenant_id = f.tenant_id AND d.id = f.document_id "
    "AND f.attempt = d.content_attempt "
    "JOIN assay.document_parts p ON p.tenant_id = f.tenant_id AND p.id = f.part_id "
    "WHERE f.document_id = ANY(:ids) AND p.form_type = ANY(:forms) AND f.grounded IS TRUE "
    "AND f.masked IS NOT TRUE AND f.value IS NOT NULL AND f.page_no IS NOT NULL "
    "AND (f.label_check IS NULL OR NOT (f.label_check = ANY(:flagged))) "
    "ORDER BY f.document_id, f.page_no, f.id"
)


# What a chosen document's audit trail states (owner, 2026-12-26): its signers and its
# events, as the pipeline stored them at the document's content attempt. Never a signature
# stamp, never the companion file's signers, and **no IP address**: one address for every
# signer is not a finding, so none is read.
SIGNERS = (
    "SELECT s.id, s.document_id, s.name, s.email, s.signed_at FROM assay.signers s "
    "JOIN assay.documents d ON d.tenant_id = s.tenant_id AND d.id = s.document_id "
    "AND s.attempt = d.content_attempt "
    "WHERE s.document_id = ANY(:ids) AND s.source = 'audit_trail' "
    "ORDER BY s.document_id, s.signed_at NULLS LAST, s.name NULLS LAST, s.id"
)
EVENTS = (
    "SELECT e.document_id, e.signer_id, e.event, e.occurred_at FROM assay.signing_events e "
    "JOIN assay.documents d ON d.tenant_id = e.tenant_id AND d.id = e.document_id "
    "AND e.attempt = d.content_attempt "
    "WHERE e.document_id = ANY(:ids) "
    "ORDER BY e.document_id, e.occurred_at NULLS LAST, e.id"
)
# What the check against an envelope type reads of the chosen documents: the name of every
# stored value, its page and the fixed type of its form, at each document's content
# attempt. **No value but a general form's title**, which is what a form is told by.
STORED_NAMES = (
    "SELECT f.document_id, p.form_type, f.field, f.page_no, "
    "CASE WHEN p.form_type = 'general_form' AND btrim(split_part(f.field, ':', 1)) = 'title' "
    "AND f.masked IS NOT TRUE THEN f.value END AS title "
    "FROM assay.extracted_fields f "
    "JOIN assay.documents d ON d.tenant_id = f.tenant_id AND d.id = f.document_id "
    "AND f.attempt = d.content_attempt "
    "JOIN assay.document_parts p ON p.tenant_id = f.tenant_id AND p.id = f.part_id "
    "WHERE f.document_id = ANY(:ids) ORDER BY f.document_id, f.page_no NULLS LAST, f.id"
)
# The most signers and events of one document an analysis reads.
MAX_SIGNERS = 50
MAX_EVENTS = 500


def _chosen_model(caller: Caller, analysing: Analysing, wanted: uuid.UUID | None) -> Any:
    models, default, _ = _allowed(caller, analysing)
    pick = wanted if wanted is not None else default
    found = next((m for m in models if m.id == pick), None)
    if found is None:
        raise _conflict("analysis_model_not_available")
    return found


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


def _documents(caller: Caller, ids: Sequence[uuid.UUID]) -> list[Any]:
    """The chosen documents, in the order they were given: each the caller's own tenant's
    (row security shows no other), ready, with content."""
    if len(set(ids)) != len(ids):
        raise HTTPException(
            status_code=http.HTTP_422_UNPROCESSABLE_ENTITY, detail="document_given_twice"
        )
    rows = {r.id: r for r in caller.conn.execute(text(DOCUMENTS), {"ids": list(ids)}).all()}
    if any(document_id not in rows for document_id in ids):
        raise HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="document_not_found")
    ordered = [rows[document_id] for document_id in ids]
    if any(
        r.status != "ready" or r.content_attempt is None or not r.text_version_id for r in ordered
    ):
        raise _conflict("document_not_ready")
    if sum(int(r.page_count or 0) for r in ordered) > rules.MAX_PAGES:
        raise _conflict("analysis_too_many_pages")
    return ordered


def _ocr_pages(raw: bytes | None) -> frozenset[int]:
    """The numbers of a text object's pages whose text was read by OCR."""
    try:
        stored = json.loads(raw or b"null")
    except ValueError:
        return frozenset()
    pages = stored.get("pages") if isinstance(stored, dict) else None
    return frozenset(
        number
        for number, page in enumerate(pages if isinstance(pages, list) else [], start=1)
        if isinstance(page, dict) and page.get("source") == "ocr"
    )


def _read_docs(
    caller: Caller, analysing: Analysing, ctx: StorageContext, rows: Sequence[Any]
) -> list[analysis.Doc]:
    def one(row: Any) -> tuple[dict[int, str] | None, frozenset[int]]:
        try:
            raw = analysing.texts.get(ctx, keys.text_key(row.id), row.text_version_id)
        except Exception as exc:  # by its name only: a key or a message could hold an ID
            log.error("a text object could not be read", extra={"error": type(exc).__name__})
            return None, frozenset()
        return _pages(raw, row.id), _ocr_pages(raw)

    with ThreadPoolExecutor(max_workers=min(READ_TOGETHER, len(rows))) as pool:
        texts = list(pool.map(one, rows))
    if any(pages is None for pages, _ocr in texts):
        raise HTTPException(
            status_code=http.HTTP_502_BAD_GATEWAY, detail="document_text_unavailable"
        )
    docs = [
        analysis.Doc(
            seq=n,
            document_id=row.id,
            file_name=row.file_name,
            received_at=row.received_at,
            pages=pages or {},
            ocr_pages=ocr,
        )
        for n, (row, (pages, ocr)) in enumerate(zip(rows, texts, strict=True), start=1)
    ]
    by_id = {doc.document_id: doc for doc in docs}
    ids = [doc.document_id for doc in docs]
    forms: dict[uuid.UUID, list[str]] = {}
    where: dict[tuple[uuid.UUID, str], list[int]] = {}
    for part in caller.conn.execute(text(PARTS), {"ids": ids}).all():
        found = forms.setdefault(part.document_id, [])
        if part.form_type not in found:
            found.append(part.form_type)
        if part.form_type in (AUDIT_TRAIL, ID_DOCUMENT):
            # Only pages the document's text has: a part's range is the pipeline's own.
            pages_of = where.setdefault((part.document_id, part.form_type), [])
            pages_of.extend(
                number
                for number in range(int(part.start_page), int(part.end_page) + 1)
                if number in by_id[part.document_id].pages and number not in pages_of
            )
    for document_id, found in forms.items():
        by_id[document_id].forms = tuple(found)
        by_id[document_id].trail_pages = tuple(where.get((document_id, AUDIT_TRAIL), ()))
        by_id[document_id].id_pages = tuple(where.get((document_id, ID_DOCUMENT), ()))
    place: dict[uuid.UUID, int] = {}
    for s in caller.conn.execute(text(SIGNERS), {"ids": ids}).all():
        doc = by_id[s.document_id]
        if len(doc.signers) < MAX_SIGNERS:
            place[s.id] = len(doc.signers)
            doc.signers.append(analysis.Signer(s.name, s.email, s.signed_at))
    for e in caller.conn.execute(text(EVENTS), {"ids": ids}).all():
        doc = by_id[e.document_id]
        # An event of a signer that was not read (a companion file's, or one over the most)
        # is no event of this trail.
        if e.signer_id is not None and e.signer_id not in place:
            continue
        if len(doc.events) < MAX_EVENTS and isinstance(e.event, str):
            doc.events.append(
                analysis.TrailEvent(
                    None if e.signer_id is None else place[e.signer_id], e.event, e.occurred_at
                )
            )
    for r in caller.conn.execute(
        text(FACTS),
        {"ids": ids, "forms": list(FORMS), "flagged": list(query.FLAGGED_LABEL_CHECKS)},
    ).all():
        if not isinstance(r.value, str):
            continue
        by_id[r.document_id].facts.append(
            analysis.Fact(
                form=r.form_type,
                name=r.field,
                value=r.value,
                number=None if r.value_number is None else Decimal(r.value_number),
                date=r.value_date,
                page=int(r.page_no),
            )
        )
    return docs


def _package_docs(
    caller: Caller,
    store: PackageStorage,
    analysing: Analysing,
    package_id: uuid.UUID,
    *,
    typed: bool,
) -> tuple[list[analysis.Doc], tuple[list[typecheck.DocForms], list[typecheck.StoredValue]]]:
    """A draft package's files as the analysis's documents. The package is one the caller
    may reach (their own, or for a tenant admin any of the tenant's), ready, and read;
    anything else is refused before storage is asked. `typed`: an envelope type was chosen,
    so the forms inside the envelope are wanted too; a package with no envelope, or one
    whose forms were not told apart, is then refused by name (every form of the type would
    otherwise read "not found")."""
    raw = read_package(
        caller.conn,
        store,
        analysing.package_objects,
        tenant_id=caller.account.tenant_id,
        package_id=package_id,
        job="analysis_package",
        made_by=only_own(caller),
    )
    try:
        return docs_of(raw, package_id), (envelope_forms(raw, package_id) if typed else ([], []))
    except NoEnvelopeFile:
        raise _conflict("package_has_no_envelope") from None
    except FormsNotToldApart:
        raise _conflict("package_forms_not_told_apart") from None
    except NotAPackageText as exc:  # a fixed code, and nothing of the object
        log.error("a package's text object was refused", extra={"why": exc.code})
        raise text_unavailable() from None


def _type_of(caller: Caller, envelope_type_id: uuid.UUID) -> typecheck.TypeOfEnvelope:
    """The chosen envelope type as its current version says it: its forms in order, and for
    each of the tenant's own forms its title, its title hints and its required fields. Read
    as the caller, in the caller's own transaction: another tenant's type is not found."""
    conn = caller.conn
    try:
        row = envelopes.envelope_at(conn, envelope_type_id)
    except envelopes.Refused as exc:
        raise HTTPException(
            status_code=http.HTTP_404_NOT_FOUND, detail="envelope_type_not_found"
        ) from exc
    if row.status != "active":
        raise _conflict("envelope_type_retired")
    forms: list[typecheck.FormOfType] = []
    # Numbered from 1 in the type's own order, whatever the stored positions are.
    for place, use in enumerate(envelopes.envelope_forms(conn, row.id, row.version), start=1):
        if use.form_type_id is None or use.form_version is None:
            forms.append(
                typecheck.FormOfType(
                    position=place,
                    title="",
                    hints=(),
                    built_in=str(use.built_in_form),
                    expected=bool(use.expected),
                    required=(),
                )
            )
            continue
        form = envelopes.form_at(conn, use.form_type_id, use.form_version)
        hints = form.title_hints if isinstance(form.title_hints, list) else []
        required = [
            str(f.platform_field if f.platform_field is not None else f.name)
            for f in envelopes.form_fields(conn, use.form_type_id, use.form_version)
            if f.required and (f.platform_field is not None or f.name is not None)
        ]
        forms.append(
            typecheck.FormOfType(
                position=place,
                title=str(form.title),
                hints=tuple(str(h) for h in hints if isinstance(h, str)),
                built_in=None,
                expected=bool(use.expected),
                required=tuple(required),
            )
        )
    return typecheck.TypeOfEnvelope(
        envelope_type_id=str(row.id),
        version=int(row.version),
        code=str(row.code),
        title=str(row.title),
        forms=tuple(forms),
    )


def _stored_names(caller: Caller, docs: Sequence[analysis.Doc]) -> list[typecheck.StoredValue]:
    by_id = {doc.document_id: doc.seq for doc in docs}
    out: list[typecheck.StoredValue] = []
    for r in caller.conn.execute(text(STORED_NAMES), {"ids": list(by_id)}).all():
        name, label = typecheck.name_and_label(str(r.field))
        out.append(
            typecheck.StoredValue(
                document=by_id[r.document_id],
                page=None if r.page_no is None else int(r.page_no),
                form_type=str(r.form_type),
                name=name,
                label=label,
                title=r.title if isinstance(r.title, str) else None,
            )
        )
    return out


def _usage(caller: Caller, analysis_id: uuid.UUID) -> AnalysisUsage | None:
    """What the analysis's calls cost, from its own usage rows. For tenant admins only."""
    if caller.account.role != ADMIN:
        return None
    rows = caller.conn.execute(
        text(
            "SELECT u.input_tokens, u.output_tokens, u.cost, u.duration_ms, m.name "
            "FROM assay.ai_usage u LEFT JOIN assay.ai_models m ON m.id = u.model_id "
            "WHERE u.analysis_id = :id AND u.job = :job"
        ),
        {"id": analysis_id, "job": ANALYSIS_JOB},
    ).all()
    if not rows:
        return None
    durations = [int(r.duration_ms) for r in rows if r.duration_ms is not None]
    return AnalysisUsage(
        model=rows[0].name,
        tokens_in=sum(int(r.input_tokens or 0) for r in rows),
        tokens_out=sum(int(r.output_tokens or 0) for r in rows),
        cost=sum((Decimal(r.cost or 0) for r in rows), Decimal(0)),
        duration_ms=sum(durations) if durations else None,
    )


def _out(row: Any, stored: dict[str, Any] | None, caller: Caller) -> AnalysisOut:
    """An analysis as it is answered: its row's counts, and the commentary from the
    tenant's bucket. A record that cannot be read gives the counts and no finding."""
    documents: list[AnalysisDocumentOut] = []
    findings: list[FindingOut] = []
    if stored is not None and stored.get("analysis_id") == str(row.id):
        for doc in stored.get("documents") or []:
            try:
                documents.append(AnalysisDocumentOut.model_validate(doc))
            except ValueError:
                continue
        for seq, finding in enumerate(stored.get("findings") or [], start=1):
            try:
                findings.append(FindingOut.model_validate({"seq": seq, **finding}))
            except ValueError, TypeError:
                continue
    dropped = row.dropped if isinstance(row.dropped, dict) else {}
    admin = caller.account.role == ADMIN
    # The overview names documents by their place in the list: without the list it says nothing.
    seen = {d.seq for d in documents}
    overview = (
        rules.overview_of(stored.get("overview")) if stored is not None and documents else None
    )
    if overview is not None and not all(
        n in seen
        for n in [h.document for h in overview.holds]
        + [n for thing in overview.compared for n in thing.documents]
    ):
        overview = None
    # The check names documents the same way, and is sent whole or not at all.
    checked = (
        rules.type_check_of(stored.get("type_check")) if stored is not None and documents else None
    )
    if checked is not None and not all(
        n in seen
        for n in [n for form in checked.forms for n in form.documents]
        + [p.document for f in checked.fields for p in f.places]
    ):
        checked = None
    return AnalysisOut(
        id=row.id,
        requested_at=row.requested_at,
        status=row.status,
        error=row.error_code,
        documents=row.documents,
        findings=row.findings,
        requested_by=(row.requested_email if admin else None),
        model=(row.model_name if admin else None),
        document_list=documents,
        finding_list=findings,
        findings_code=row.findings_code,
        findings_model=row.findings_model,
        not_shown={str(k): int(v) for k, v in dropped.items() if k in rules.DROP_REASONS and v},
        checks_run=row.checks_run,
        check_version=row.check_version,
        model_answered=bool(row.model_answered),
        disclaimer=analysis.DISCLAIMER,
        usage=_usage(caller, row.id),
        overview=overview,
        type_check=checked,
        package_id=row.package_id,
        removed_at=row.removed_at,
    )


ONE = (
    "SELECT a.id, a.requested_at, a.status, a.error_code, a.documents, a.findings, "
    "a.findings_code, a.findings_model, a.dropped, a.checks_run, a.check_version, "
    "a.model_answered, a.result_key, a.package_id, u.email AS requested_email, "
    "p.created_by AS package_made_by, "
    "m.name AS model_name, x.removed_at "
    "FROM assay.analyses a "
    "LEFT JOIN assay.record_removals x ON x.tenant_id = a.tenant_id AND x.kind = 'commentary' "
    "AND x.record_id = a.id "
    "LEFT JOIN assay.users u ON u.tenant_id = a.tenant_id AND u.id = a.requested_by "
    "LEFT JOIN assay.ai_models m ON m.id = a.model_id "
    "LEFT JOIN assay.packages p ON p.tenant_id = a.tenant_id AND p.id = a.package_id "
)
# With `:own` given: analyses of stored documents, and of that user's own packages.
REACHED = (
    "(a.package_id IS NULL OR CAST(:own AS uuid) IS NULL OR p.created_by = CAST(:own AS uuid)) "
)


@router.get("/analyses", response_model=list[AnalysisSummary])
def list_analyses(caller: TenantMember) -> list[AnalysisSummary]:
    admin = caller.account.role == ADMIN
    # What was made of a draft package is for its maker and for tenant admins.
    rows = caller.conn.execute(
        text(ONE + "WHERE " + REACHED + "ORDER BY a.requested_at DESC, a.id LIMIT :most"),
        {"most": MAX_LISTED, "own": only_own(caller)},
    ).all()
    return [
        AnalysisSummary(
            id=r.id,
            requested_at=r.requested_at,
            status=r.status,
            error=r.error_code,
            documents=r.documents,
            findings=r.findings,
            requested_by=r.requested_email if admin else None,
            model=r.model_name if admin else None,
            package_id=r.package_id,
            removed_at=r.removed_at,
        )
        for r in rows
    ]


def _stored_of_package(
    caller: Caller, store: PackageStorage, analysing: Analysing, row: Any
) -> dict[str, Any] | None:
    """A draft package's commentary, from the cases bucket. The storage service answers for
    a package that has ended too: a commentary's period is its own."""
    try:
        ctx = store.package(
            caller.account.tenant_id,
            StorageAccess.CASE_COMMENTARY,
            "analysis_read",
            row.package_id,
        )
        value = json.loads(analysing.package_objects.get(ctx, row.result_key))
    except Exception as exc:  # by its name only: a key or a message could hold an ID
        log.error("an analysis record could not be read", extra={"error": type(exc).__name__})
        return None
    return value if isinstance(value, dict) else None


def _stored(analysing: Analysing, ctx: StorageContext, key: str | None) -> dict[str, Any] | None:
    if not key or not key.startswith(keys.ANALYSIS_PREFIX):
        return None
    try:
        body = analysing.log.get_many(ctx, [key])[0]
        value = json.loads(body) if body is not None else None
    except Exception as exc:
        log.error("an analysis record could not be read", extra={"error": type(exc).__name__})
        return None
    return value if isinstance(value, dict) else None


@router.get("/analyses/{analysis_id}", response_model=AnalysisOut)
def get_analysis(
    analysis_id: uuid.UUID,
    caller: TenantMember,
    store: StorageDep,
    package_store: PackageStorageDep,
    analysing: AnalysingDep,
) -> AnalysisOut:
    row = caller.conn.execute(
        text(ONE + "WHERE a.id = :id AND " + REACHED), {"id": analysis_id, "own": only_own(caller)}
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="analysis_not_found")
    stored = None
    if row.removed_at is not None:
        pass  # past its period: its counts and codes are what is left
    elif row.result_key and row.package_id is not None:
        stored = _stored_of_package(caller, package_store, analysing, row)
    elif row.result_key:
        ctx = _context(store, caller, StorageAccess.READ, "analysis_read")
        stored = _stored(analysing, ctx, row.result_key)
    return _out(row, stored, caller)


@router.post("/analyses", response_model=AnalysisOut)
def run_analysis(
    body: AnalysisIn,
    caller: TenantMember,
    store: StorageDep,
    package_store: PackageStorageDep,
    analysing: AnalysingDep,
    request: Request,
) -> AnalysisOut:
    started = timing.clock()
    conn = caller.conn
    account = caller.account
    package_id = body.package_id
    model_row = _chosen_model(caller, analysing, body.model_id)
    model = _query_model(model_row)
    # Before any document is read or any call is made: a type that is not the tenant's own,
    # or is retired, stops the analysis.
    of_type = _type_of(caller, body.envelope_type_id) if body.envelope_type_id else None
    rows: list[Any] = []
    held: tuple[list[typecheck.DocForms], list[typecheck.StoredValue]] = ([], [])
    if package_id is not None:
        docs, held = _package_docs(
            caller, package_store, analysing, package_id, typed=of_type is not None
        )
    else:
        rows = _documents(caller, body.document_ids or [])
        read = _context(store, caller, StorageAccess.READ, "analysis_text")
        docs = _read_docs(caller, analysing, read, rows)
    pages = sum(len(doc.pages) for doc in docs)
    if pages > rules.MAX_PAGES:
        raise _conflict("analysis_too_many_pages")
    # Never cut: a commentary on part of the documents would read as one on all of them.
    size = analysis.request_bytes(docs)
    if analysis.text_bytes(docs) > analysis.MAX_TEXT_BYTES or size > analysis.ceiling_bytes(model):
        raise _conflict("analysis_too_large")
    # The cap per analysis: the call's worst case is counted before it is sent.
    cap = analysing.cost_cap
    worst = analysis.worst_case(model, size)
    if cap is not None and worst > cap:
        log.warning(
            "an analysis was refused: it could cost more than the cap",
            extra={"profile_id": model.profile_id, "cap": str(cap)},
        )
        raise _conflict("analysis_over_cost_cap")

    today = dt.datetime.now(dt.UTC).date()
    by_code = analysis.code_findings(docs, today)
    # The group against the chosen envelope type: code alone, from stored names. Nothing of
    # the type is in the model's request.
    # Of a draft package, its envelope alone is held against the type.
    checked = None
    if of_type is not None:
        if package_id is None:
            held = (
                [typecheck.DocForms(doc.seq, doc.forms) for doc in docs],
                _stored_names(caller, docs),
            )
        checked = typecheck.check(of_type, *held)
    arguments = analysis.request(profile_id=model.profile_id, strict=model.strict_tools, docs=docs)
    tokens_in = tokens_out = calls = not_valid = 0
    call_ms = 0
    spent = Decimal(0)
    request_id: str | None = None
    report: rules.ReportIn | None = None
    model_error: str | None = None
    for attempt in range(analysis.TRIES):
        if attempt and cap is not None and spent + worst > cap:
            break
        call_started = timing.clock()
        try:
            reply = analysis.parse_reply(analysing.bedrock.converse(arguments))
        except BedrockFailed as exc:
            # By its name only. Code's own findings stand without the model's part.
            log.error("the analysis model's call failed", extra={"error": exc.code})
            model_error = exc.code
            break
        calls += 1
        call_ms = min(timing.MAX_MS, call_ms + timing.since(call_started))
        tokens_in += reply.input_tokens
        tokens_out += reply.output_tokens
        spent += query.call_cost(model, reply.input_tokens, reply.output_tokens)
        request_id = reply.request_id or request_id
        if reply.report is not None:
            report, not_valid = reply.report, reply.not_valid
            break
    judged = analysis.judged(report, docs, by_code) if report is not None else None
    by_model = judged.kept if judged is not None else []
    dropped = dict(judged.dropped) if judged is not None else {}
    if not_valid:
        dropped["not_valid"] = not_valid
    findings = [*by_code, *by_model]

    analysis_id = uuid.uuid4()
    requested_at = dt.datetime.now(dt.UTC)
    key = (
        keys.analysis_key(analysis_id)
        if package_id is None
        else keys.cases_commentary_key(package_id, analysis_id)
    )
    stored = {
        "kind": "contract_analysis",
        "version": RECORD_VERSION,
        "analysis_id": str(analysis_id),
        "requested_at": requested_at.isoformat(),
        "check_version": rules.CHECK_VERSION,
        "disclaimer": analysis.DISCLAIMER,
        "model": model.profile_id,
        "model_answered": report is not None,
        "documents": [
            {
                "seq": doc.seq,
                "document_id": str(doc.document_id),
                "file_name": doc.file_name,
                "received_at": doc.received_at.isoformat() if doc.received_at else None,
            }
            for doc in docs
        ],
        "findings": [analysis.stored_finding(f) for f in findings],
        "not_shown": dropped,
        # By code alone, from code's own findings: codes and places in the list above.
        "overview": analysis.overview(docs, by_code).model_dump(),
    }
    if checked is not None:
        # The type's titles and field names are the tenant's wording: here, in the tenant's
        # bucket, and in no database row.
        stored["type_check"] = checked.model_dump()
    if package_id is not None:
        stored["package_id"] = str(package_id)
    record = json.dumps(stored, ensure_ascii=False).encode("utf-8")
    error: str | None = None
    try:
        if package_id is None:
            write = _context(store, caller, StorageAccess.CHAT, "analysis_record")
            analysing.log.put(write, key, record)
        else:
            write = package_store.package(
                account.tenant_id, StorageAccess.CASE_COMMENTARY, "analysis_record", package_id
            )
            analysing.package_objects.put(write, key, record)
    except Exception as exc:
        # The call was made and is recorded all the same; the commentary is not shown.
        log.error("an analysis record could not be written", extra={"error": type(exc).__name__})
        error = "record_not_stored"
    complete = error is None
    conn.execute(
        text(
            "INSERT INTO assay.analyses (id, tenant_id, requested_by, requested_at, status, "
            "model_id, documents, pages, findings, findings_code, findings_model, dropped, "
            "checks_run, check_version, model_answered, result_key, error_code, duration_ms, "
            "package_id) "
            "VALUES (:id, :tenant, :by, :at, :status, :model, :documents, :pages, :findings, "
            ":by_code, :by_model, CAST(:dropped AS jsonb), :checks, :version, :answered, :key, "
            ":error, :duration, :package)"
        ),
        {
            "id": analysis_id,
            "package": package_id,
            "tenant": account.tenant_id,
            "by": account.user_id,
            "at": requested_at,
            "status": "complete" if complete else "failed",
            "model": model.model_id,
            "documents": len(docs),
            "pages": pages,
            "findings": len(findings) if complete else 0,
            "by_code": len(by_code) if complete else 0,
            "by_model": len(by_model) if complete else 0,
            "dropped": json.dumps(dropped if complete else {}),
            "checks": analysis.CODE_CHECKS,
            "version": rules.CHECK_VERSION,
            "answered": report is not None,
            "key": key if complete else None,
            "error": error,
            "duration": timing.since(started),
        },
    )
    # A package's files are never documents: they have no row here.
    for doc, row in zip(docs if rows else [], rows, strict=True):
        conn.execute(
            text(
                "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, "
                "document_id, attempt) VALUES (:tenant, :analysis, :seq, :document, :attempt)"
            ),
            {
                "tenant": account.tenant_id,
                "analysis": analysis_id,
                "seq": doc.seq,
                "document": doc.document_id,
                "attempt": row.content_attempt,
            },
        )
    for seq, finding in enumerate(findings if complete else [], start=1):
        conn.execute(
            text(
                "INSERT INTO assay.analysis_findings (tenant_id, analysis_id, seq, code, "
                "subject, kind, source, evidence, check_version) VALUES (:tenant, :analysis, "
                ":seq, :code, :subject, :kind, :source, CAST(:evidence AS jsonb), :version)"
            ),
            {
                "tenant": account.tenant_id,
                "analysis": analysis_id,
                "seq": seq,
                "code": finding.code,
                "subject": finding.subject,
                "kind": finding.kind,
                "source": finding.source,
                "evidence": finding.record.model_dump_json(),
                "version": rules.CHECK_VERSION,
            },
        )
    if calls:
        conn.execute(
            text(
                "INSERT INTO assay.ai_usage (tenant_id, job, model_id, analysis_id, "
                "input_tokens, output_tokens, cost, request_id, service, operation, "
                "model_version, step, duration_ms) VALUES (:tenant, :job, :model, :analysis, "
                ":tin, :tout, :cost, :rid, 'bedrock', 'Converse', :profile, :job, :duration)"
            ),
            {
                "tenant": account.tenant_id,
                "job": ANALYSIS_JOB,
                "model": model.model_id,
                "analysis": analysis_id,
                "tin": tokens_in,
                "tout": tokens_out,
                "cost": spent,
                "rid": request_id,
                "profile": model.profile_id,
                "duration": call_ms,
            },
        )
    row = conn.execute(text(ONE + "WHERE a.id = :id"), {"id": analysis_id}).one()
    # Counts, IDs and the catalog's own name for the model: never a finding's code or words.
    audit.write(
        conn,
        tenant_id=account.tenant_id,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category="document",
        action="contract_analysis_run",
        target_type="analysis",
        target_id=str(analysis_id),
        target_label=None,
        detail={
            "documents": len(docs),
            "pages": pages,
            "findings": len(findings) if complete else 0,
            "model": model_row.name,
            "model_answered": report is not None,
            "status": "complete" if complete else "failed",
            "check_version": rules.CHECK_VERSION,
            **(
                {"package_id": str(package_id), **made_by_another(caller, row.package_made_by)}
                if package_id is not None
                else {}
            ),
            # An ID, a version and two counts: never the type's code, a title or a name.
            **(
                {
                    "envelope_type": checked.envelope_type_id,
                    "envelope_type_version": checked.envelope_type_version,
                    "forms_missing": checked.forms_missing,
                    "fields_missing": checked.fields_missing,
                }
                if checked is not None
                else {}
            ),
        },
        request=request_info(request),
    )
    # Counts and codes only.
    log.info(
        "contract analysis run",
        extra={
            "documents": len(docs),
            "pages": pages,
            "request_bytes": size,
            "findings_code": len(by_code),
            "findings_model": len(by_model),
            "not_shown": dropped,
            "model_calls": calls,
            "model_answered": report is not None,
            "model_error": model_error,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "call_ms": call_ms,
            "total_ms": timing.since(started),
            "stored": complete,
            "type_checked": checked is not None,
            "forms_missing": checked.forms_missing if checked is not None else None,
            "fields_missing": checked.fields_missing if checked is not None else None,
        },
    )
    return _out(row, stored if complete else None, caller)
