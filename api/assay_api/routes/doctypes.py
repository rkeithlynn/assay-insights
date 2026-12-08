"""Document types, the demo slice (owner, 2026-12-07; head 2; migration 0026).

- `GET /document-types` (tenant members): the tenant's types, each with its expected fields
  and the reasons for review it ignores.
- `POST /document-types` and `PUT /document-types/{id}` (tenant admins): make or change a
  type. A type's code is fixed once made. A field is retired, never removed.
- `PUT /document-types/{id}/ignored-reasons` (tenant admins): the reasons a type ignores.
  Only `assay_schemas.doctypes.IGNORABLE` may be listed; a reason on the never list is
  refused here (`reason_never_ignored`) and by the database's check.
- `GET /documents/{id}/type` (tenant members): the document's type, a suggestion by title
  match (in code: the type's title and hints against the document's form titles and its file
  name; no model is asked), each expected field present or missing in the document's
  current content, and its latest reasons for review with those the type ignored.
- `PUT /documents/{id}/type` (tenant admins): assign a type, or none. It takes effect at the
  document's next attempt ("Process again"): the worker applies it at the final status.
- `POST /documents/{id}/type/apply` (tenant admins): apply the type to a document that needs
  review now, with no model call (owner, 2026-12-07): its latest attempt's recorded reasons,
  less those its type ignores, and a missing required field read from its stored fields.
  When none is left the document is `ready`, with a review event naming the admin and an
  audit row; otherwise it stays as it is and the answer says what is left.

As `app_tenant`, so only the caller's tenant's rows exist for it. No master route. Every
change writes an audit row (category `document`) with IDs, the type's code and reason codes:
never a title, a hint or a field's name, which are the tenant's wording.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import Connection, text

from assay_api.requestinfo import request_info
from assay_api.security import TenantAdmin, TenantMember
from assay_db import audit, batches
from assay_schemas import doctypes

router = APIRouter()

CATEGORY = "document"
TEXT = Annotated[str, StringConstraints(strip_whitespace=True)]


def _checked(value: str, low: int, high: int, what: str) -> str:
    if not low <= len(value) <= high or not doctypes.TEXT_PATTERN.match(value):
        raise ValueError(f"{what}_not_allowed")
    return value


class DocTypeFieldIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: TEXT
    kind: str = "text"
    required: bool = False
    hint: TEXT | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _checked(v, 1, doctypes.FIELD_NAME_MAX, "field_name")

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in doctypes.FIELD_KINDS:
            raise ValueError("field_kind_not_allowed")
        return v

    @field_validator("hint")
    @classmethod
    def _hint(cls, v: str | None) -> str | None:
        return None if not v else _checked(v, 1, doctypes.FIELD_HINT_MAX, "field_hint")


class DocTypeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: TEXT
    title_hints: list[TEXT] = Field(default_factory=list, max_length=doctypes.HINTS_MAX)
    fields: list[DocTypeFieldIn] = Field(default_factory=list, max_length=doctypes.FIELDS_MAX)
    status: str = "active"

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return _checked(v, 1, doctypes.TITLE_MAX, "title")

    @field_validator("title_hints")
    @classmethod
    def _hints(cls, v: list[str]) -> list[str]:
        return [_checked(h, doctypes.HINT_MIN, doctypes.HINT_MAX, "hint") for h in v]

    @field_validator("status")
    @classmethod
    def _status(cls, v: str) -> str:
        if v not in ("active", "retired"):
            raise ValueError("status_not_allowed")
        return v

    @field_validator("fields")
    @classmethod
    def _unique(cls, v: list[DocTypeFieldIn]) -> list[DocTypeFieldIn]:
        names = [doctypes.words(f.name) for f in v]
        if len(set(names)) != len(names):
            raise ValueError("field_named_twice")
        return v


class DocTypeIn(DocTypeChange):
    code: str

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        if not doctypes.CODE_PATTERN.match(v):
            raise ValueError("code_not_allowed")
        return v


class DocTypeReasonsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reasons: list[str] = Field(max_length=len(doctypes.IGNORABLE) + len(doctypes.NEVER_IGNORED))


class DocTypeAssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type_id: uuid.UUID | None


class DocTypeFieldOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    required: bool
    hint: str | None


class DocTypeOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    title_hints: list[str]
    status: str
    fields: list[DocTypeFieldOut]
    ignored_reasons: list[str]


class DocTypeList(BaseModel):
    types: list[DocTypeOut]
    # The platform's ceiling, for the screens: what may be ignored, and what never is.
    ignorable: list[str]
    never_ignored: list[str]


class DocTypeSuggestion(BaseModel):
    type_id: uuid.UUID
    code: str
    title: str
    score: int


class DocTypeExpectedField(BaseModel):
    name: str
    kind: str
    required: bool
    present: bool


class DocumentTypeView(BaseModel):
    document_id: uuid.UUID
    type: DocTypeOut | None
    suggestions: list[DocTypeSuggestion]
    expected: list[DocTypeExpectedField]
    # The latest attempt's reasons for review that still apply, and those its type ignored.
    review: list[str]
    ignored: list[str]
    # Whether the latest finished attempt ran with the type now assigned.
    applied: bool
    ignorable: list[str]
    never_ignored: list[str]


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=code)


def _not_found(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=code)


def _actor(caller: Any) -> audit.AuditActor:
    a = caller.account
    return audit.AuditActor(role=a.role, user_id=a.user_id, email=a.email)


def _audit(
    caller: Any,
    request: Request,
    action: str,
    target_type: str,
    target: Any,
    detail: dict[str, Any],
    label: str | None = None,
) -> None:
    """An audit row. A type's rows name the type by its code (`label`); a document's rows
    name the document by its ID, as every other document row does, and never its file name
    (owner, 2026-12-07)."""
    audit.write(
        caller.conn,
        tenant_id=caller.account.tenant_id,
        actor=_actor(caller),
        category=CATEGORY,
        action=action,
        target_type=target_type,
        target_id=str(target),
        target_label=label,
        detail=detail,
        request=request_info(request),
    )


TYPES = (
    "SELECT id, code, title, title_hints, status FROM assay.document_types ORDER BY status, code"
)
FIELDS = (
    "SELECT id, type_id, name, kind, required, hint FROM assay.document_type_fields "
    "WHERE retired_at IS NULL ORDER BY position, name"
)
REASONS = (
    "SELECT type_id, reason FROM assay.document_type_reasons WHERE retired_at IS NULL "
    "ORDER BY reason"
)


def _types(conn: Connection) -> list[DocTypeOut]:
    fields: dict[Any, list[DocTypeFieldOut]] = {}
    for f in conn.execute(text(FIELDS)).all():
        fields.setdefault(f.type_id, []).append(
            DocTypeFieldOut(id=f.id, name=f.name, kind=f.kind, required=f.required, hint=f.hint)
        )
    reasons: dict[Any, list[str]] = {}
    for r in conn.execute(text(REASONS)).all():
        reasons.setdefault(r.type_id, []).append(r.reason)
    return [
        DocTypeOut(
            id=t.id,
            code=t.code,
            title=t.title,
            title_hints=list(t.title_hints or []),
            status=t.status,
            fields=fields.get(t.id, []),
            ignored_reasons=reasons.get(t.id, []),
        )
        for t in conn.execute(text(TYPES)).all()
    ]


def _insert_fields(caller: Any, type_id: uuid.UUID, fields: list[DocTypeFieldIn]) -> None:
    for position, f in enumerate(fields):
        caller.conn.execute(
            text(
                "INSERT INTO assay.document_type_fields "
                "(tenant_id, type_id, name, kind, required, hint, position) "
                "VALUES (:tenant, :type, :name, :kind, :required, :hint, :position)"
            ),
            {
                "tenant": caller.account.tenant_id,
                "type": type_id,
                "name": f.name,
                "kind": f.kind,
                "required": f.required,
                "hint": f.hint,
                "position": position,
            },
        )


def _set_reasons(caller: Any, type_id: uuid.UUID, wanted: list[str]) -> tuple[list[str], list[str]]:
    """Retire the reasons no longer wanted and add the new ones. Refuses a reason that may
    never be ignored, and one that is no reason the platform knows as ignorable."""
    for reason in wanted:
        if reason in doctypes.NEVER_IGNORED:
            raise _conflict("reason_never_ignored")
        if reason not in doctypes.IGNORABLE:
            raise _conflict("reason_not_ignorable")
    now = {
        r.reason
        for r in caller.conn.execute(
            text(
                "SELECT reason FROM assay.document_type_reasons "
                "WHERE type_id = :type AND retired_at IS NULL"
            ),
            {"type": type_id},
        ).all()
    }
    added = sorted(set(wanted) - now)
    removed = sorted(now - set(wanted))
    if removed:
        caller.conn.execute(
            text(
                "UPDATE assay.document_type_reasons SET retired_at = now() "
                "WHERE type_id = :type AND retired_at IS NULL AND reason = ANY(:reasons)"
            ),
            {"type": type_id, "reasons": removed},
        )
    for reason in added:
        caller.conn.execute(
            text(
                "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason, created_by) "
                "VALUES (:tenant, :type, :reason, :user)"
            ),
            {
                "tenant": caller.account.tenant_id,
                "type": type_id,
                "reason": reason,
                "user": caller.account.user_id,
            },
        )
    return added, removed


TYPE_ROW = "SELECT id, code, status FROM assay.document_types WHERE id = :id"
TYPE_ROW_LOCKED = TYPE_ROW + " FOR UPDATE"


def _type_row(conn: Connection, type_id: uuid.UUID, lock: bool = False) -> Any:
    row = conn.execute(
        text(TYPE_ROW_LOCKED if lock else TYPE_ROW),
        {"id": type_id},
    ).one_or_none()
    if row is None:
        raise _not_found("document_type_not_found")
    return row


def _one(conn: Connection, type_id: uuid.UUID) -> DocTypeOut:
    return next(t for t in _types(conn) if t.id == type_id)


@router.get("/document-types", response_model=DocTypeList)
def list_types(caller: TenantMember) -> DocTypeList:
    return DocTypeList(
        types=_types(caller.conn),
        ignorable=list(doctypes.IGNORABLE),
        never_ignored=list(doctypes.NEVER_IGNORED),
    )


@router.post("/document-types", response_model=DocTypeOut, status_code=status.HTTP_201_CREATED)
def create_type(body: DocTypeIn, caller: TenantAdmin, request: Request) -> DocTypeOut:
    conn = caller.conn
    count = conn.execute(text("SELECT count(*) FROM assay.document_types")).scalar_one()
    if count >= doctypes.TYPES_MAX:
        raise _conflict("too_many_document_types")
    taken = conn.execute(
        text("SELECT 1 FROM assay.document_types WHERE code = :code"), {"code": body.code}
    ).first()
    if taken is not None:
        raise _conflict("document_type_code_taken")
    type_id = conn.execute(
        text(
            "INSERT INTO assay.document_types (tenant_id, code, title, title_hints, status, "
            "created_by) VALUES (:tenant, :code, :title, :hints, :status, :user) RETURNING id"
        ),
        {
            "tenant": caller.account.tenant_id,
            "code": body.code,
            "title": body.title,
            "hints": body.title_hints,
            "status": body.status,
            "user": caller.account.user_id,
        },
    ).scalar_one()
    _insert_fields(caller, type_id, body.fields)
    _audit(
        caller,
        request,
        "document_type_created",
        "document_type",
        type_id,
        {
            "code": body.code,
            "fields": len(body.fields),
            "required": sum(f.required for f in body.fields),
        },
        label=body.code,
    )
    return _one(conn, type_id)


@router.put("/document-types/{type_id}", response_model=DocTypeOut)
def change_type(
    type_id: uuid.UUID, body: DocTypeChange, caller: TenantAdmin, request: Request
) -> DocTypeOut:
    conn = caller.conn
    row = _type_row(conn, type_id, lock=True)
    conn.execute(
        text(
            "UPDATE assay.document_types SET title = :title, title_hints = :hints, "
            "status = :status, updated_at = now() WHERE id = :id"
        ),
        {"id": type_id, "title": body.title, "hints": body.title_hints, "status": body.status},
    )
    conn.execute(
        text(
            "UPDATE assay.document_type_fields SET retired_at = now() "
            "WHERE type_id = :type AND retired_at IS NULL"
        ),
        {"type": type_id},
    )
    _insert_fields(caller, type_id, body.fields)
    _audit(
        caller,
        request,
        "document_type_changed",
        "document_type",
        type_id,
        {
            "code": row.code,
            "status": body.status,
            "fields": len(body.fields),
            "required": sum(f.required for f in body.fields),
        },
        label=row.code,
    )
    return _one(conn, type_id)


@router.put("/document-types/{type_id}/ignored-reasons", response_model=DocTypeOut)
def set_ignored_reasons(
    type_id: uuid.UUID, body: DocTypeReasonsIn, caller: TenantAdmin, request: Request
) -> DocTypeOut:
    row = _type_row(caller.conn, type_id, lock=True)
    added, removed = _set_reasons(caller, type_id, sorted(set(body.reasons)))
    if added or removed:
        _audit(
            caller,
            request,
            "document_type_reasons_changed",
            "document_type",
            type_id,
            {"code": row.code, "added": added, "removed": removed},
            label=row.code,
        )
    return _one(caller.conn, type_id)


# --- A document's type ---------------------------------------------------------------------

DOCUMENT = (
    "SELECT id, file_name, status, attempt, content_attempt FROM assay.documents WHERE id = :id"
)


def _document(conn: Connection, document_id: uuid.UUID) -> Any:
    row = conn.execute(text(DOCUMENT), {"id": document_id}).one_or_none()
    if row is None:
        raise _not_found("document_not_found")
    return row


def _stored_names(conn: Connection, doc: Any) -> tuple[set[str], list[str]]:
    """The stored fields' names and labels of the document's current content, and the
    values of its forms' titles (for the suggestion)."""
    if doc.content_attempt is None:
        return set(), []
    rows = conn.execute(
        text(
            "SELECT field, value FROM assay.extracted_fields "
            "WHERE document_id = :id AND attempt = :attempt"
        ),
        {"id": doc.id, "attempt": doc.content_attempt},
    ).all()
    names: set[str] = set()
    titles: list[str] = []
    for r in rows:
        name, _, label = str(r.field).partition(":")
        names.add(name.strip())
        if label.strip():
            names.add(label.strip())
        if name.strip() == "title" and isinstance(r.value, str):
            titles.append(r.value)
    return names, titles


def _latest_embed(conn: Connection, doc: Any) -> dict[str, Any]:
    row = conn.execute(
        text(
            "SELECT detail FROM assay.document_events WHERE document_id = :id AND step = 'embed' "
            "AND attempt = :attempt ORDER BY at DESC LIMIT 1"
        ),
        {"id": doc.id, "attempt": doc.attempt},
    ).one_or_none()
    detail = row.detail if row is not None and isinstance(row.detail, dict) else {}
    return detail


def _codes(value: Any) -> list[str]:
    return sorted({v for v in value if isinstance(v, str)}) if isinstance(value, list) else []


@router.get("/documents/{document_id}/type", response_model=DocumentTypeView)
def document_type(document_id: uuid.UUID, caller: TenantMember) -> DocumentTypeView:
    conn = caller.conn
    doc = _document(conn, document_id)
    assigned = conn.execute(
        text("SELECT type_id FROM assay.document_type_assignments WHERE document_id = :id"),
        {"id": document_id},
    ).one_or_none()
    types = _types(conn)
    current = next((t for t in types if assigned is not None and t.id == assigned.type_id), None)
    names, titles = _stored_names(conn, doc)
    seen = [*titles, doc.file_name]
    suggestions = sorted(
        (
            DocTypeSuggestion(
                type_id=t.id,
                code=t.code,
                title=t.title,
                score=doctypes.suggestion_score(t.title_hints, t.title, seen),
            )
            for t in types
            if t.status == "active"
        ),
        key=lambda s: (-s.score, s.code),
    )
    expected = []
    if current is not None:
        frozen = frozenset(names)
        expected = [
            DocTypeExpectedField(
                name=f.name,
                kind=f.kind,
                required=f.required,
                present=not doctypes.missing([f.name], frozen),
            )
            for f in current.fields
        ]
    latest = _latest_embed(conn, doc)
    applied_type = latest.get("document_type")
    return DocumentTypeView(
        document_id=document_id,
        type=current,
        suggestions=[s for s in suggestions if s.score > 0][:3],
        expected=expected,
        review=_codes(latest.get("review")),
        ignored=_codes(latest.get("ignored")),
        applied=current is not None and applied_type == str(current.id),
        ignorable=list(doctypes.IGNORABLE),
        never_ignored=list(doctypes.NEVER_IGNORED),
    )


@router.put("/documents/{document_id}/type", response_model=DocumentTypeView)
def assign_type(
    document_id: uuid.UUID, body: DocTypeAssignIn, caller: TenantAdmin, request: Request
) -> DocumentTypeView:
    conn = caller.conn
    _document(conn, document_id)
    if body.type_id is not None and _type_row(conn, body.type_id).status != "active":
        raise _conflict("document_type_retired")
    before = conn.execute(
        text(
            "SELECT type_id FROM assay.document_type_assignments WHERE document_id = :id FOR UPDATE"
        ),
        {"id": document_id},
    ).one_or_none()
    if before is None:
        conn.execute(
            text(
                "INSERT INTO assay.document_type_assignments "
                "(tenant_id, document_id, type_id, assigned_by) "
                "VALUES (:tenant, :doc, :type, :user)"
            ),
            {
                "tenant": caller.account.tenant_id,
                "doc": document_id,
                "type": body.type_id,
                "user": caller.account.user_id,
            },
        )
    elif before.type_id != body.type_id:
        conn.execute(
            text(
                "UPDATE assay.document_type_assignments SET type_id = :type, "
                "assigned_by = :user, assigned_at = now() WHERE document_id = :doc"
            ),
            {"doc": document_id, "type": body.type_id, "user": caller.account.user_id},
        )
    was = None if before is None or before.type_id is None else str(before.type_id)
    now = None if body.type_id is None else str(body.type_id)
    if was != now:
        _audit(
            caller,
            request,
            "document_type_assigned",
            "document",
            document_id,
            {
                "before": {"type_id": was, "code": _code_of(conn, was)},
                "after": {"type_id": now, "code": _code_of(conn, now)},
            },
        )
    return document_type(document_id, caller)


def _code_of(conn: Connection, type_id: str | None) -> str | None:
    if type_id is None:
        return None
    return cast(
        "str | None",
        conn.execute(
            text("SELECT code FROM assay.document_types WHERE id = :id"), {"id": type_id}
        ).scalar_one_or_none(),
    )


class AppliedOut(BaseModel):
    status: str
    remaining: list[str]
    ignored: list[str]


@router.post("/documents/{document_id}/type/apply", response_model=AppliedOut)
def apply_type(document_id: uuid.UUID, caller: TenantAdmin, request: Request) -> AppliedOut:
    conn = caller.conn
    doc = conn.execute(text(DOCUMENT + " FOR UPDATE"), {"id": document_id}).one_or_none()
    if doc is None:
        raise _not_found("document_not_found")
    if doc.status != "needs_review":
        raise _conflict("not_needs_review")
    view = document_type(document_id, caller)
    if view.type is None or view.type.status != "active":
        raise _conflict("no_document_type")
    latest = _latest_embed(conn, doc)
    recorded = set(_codes(latest.get("review"))) | set(_codes(latest.get("ignored")))
    if not recorded:
        # Nothing recorded to judge (a status set otherwise): a person reviews it.
        raise _conflict("no_reasons_recorded")
    if any(f.required and not f.present for f in view.expected):
        recorded.add(doctypes.REQUIRED_FIELD_MISSING)
    gone = doctypes.ignored(recorded, view.type.ignored_reasons)
    remaining = sorted(recorded - gone)
    if remaining:
        return AppliedOut(status=doc.status, remaining=remaining, ignored=sorted(gone))
    conn.execute(
        text(
            "UPDATE assay.documents SET status = 'ready' "
            "WHERE id = :id AND status = 'needs_review' AND attempt = :attempt"
        ),
        {"id": document_id, "attempt": doc.attempt},
    )
    account = caller.account
    batches.document_event(
        conn,
        tenant_id=account.tenant_id,
        document_id=document_id,
        step="review",
        status="reviewed",
        detail={
            "user_id": str(account.user_id),
            **({"viewer": account.email} if account.email else {}),
            "document_type": str(view.type.id),
            "ignored": sorted(gone),
        },
    )
    _audit(
        caller,
        request,
        "document_type_applied",
        "document",
        document_id,
        {
            "attempt": doc.attempt,
            "type_id": str(view.type.id),
            "code": view.type.code,
            "ignored": sorted(gone),
        },
    )
    return AppliedOut(status="ready", remaining=[], ignored=sorted(gone))
