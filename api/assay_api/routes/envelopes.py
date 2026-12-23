"""Envelope types, slice 1 (owner, 2026-12-22; migration 0032). They replace the demo's
document types.

- `GET /field-definitions` (tenant members): the tenant's field definitions, and the
  platform's own by name and kind. `POST` and `PUT /field-definitions/{id}` (tenant admins):
  make one; change its name, mark it sensitive, retire it. Never its kind.
- `GET /forms`, `GET /forms/{id}` (tenant members): the forms; one with its history, at its
  current version or at an earlier one (`?version=`). `POST /forms`, `PUT /forms/{id}`
  (tenant admins): make one; change its title, title hints, fields and status. A change to
  what the form says is a new version, of the form and of every envelope type that holds it.
  `GET /forms/{id}/used-by` (tenant admins): the envelope types a change reaches.
- `GET /envelope-types`, `GET /envelope-types/{id}` (tenant members), `POST`, `PUT` and
  `PUT /envelope-types/{id}/ignored-reasons` (tenant admins): the same for envelope types.
- `POST /envelope-types/proposal` (tenant admins): from a document, a proposed definition,
  built in code from what the document's content attempt stores. **It writes nothing and
  calls no model.**
- `GET /documents/{id}/envelope` (tenant members), `PUT` and `POST .../apply` (tenant
  admins): a document's envelope type; assign or clear it; apply it to a document that needs
  review, with no model call.
- `PUT /batches/{id}/envelope-type` (tenant admins): an envelope type for an open batch.

As `app_tenant`, so only the caller's tenant's rows exist for it. No master route.

**Audit rows hold IDs, versions, counts and reason codes, and no word of the tenant's**
(owner, 2026-12-22): no code, no title, no name of a field, and no target label. A type's
code is the tenant's wording too.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import Connection, text

from assay_api.requestinfo import request_info
from assay_api.security import TENANT_ADMIN, TenantAdmin, TenantMember
from assay_db import audit, batches, envelopes
from assay_schemas import doctypes
from assay_schemas import envelopes as rules

router = APIRouter()

CATEGORY = "document"
TEXT = Annotated[str, StringConstraints(strip_whitespace=True)]
VERSION = Annotated[int | None, Query(ge=1)]


def _checked(value: str, low: int, high: int, what: str) -> str:
    if not low <= len(value) <= high or not rules.TEXT_PATTERN.match(value):
        raise ValueError(f"{what}_not_allowed")
    return value


def _status(value: str) -> str:
    if value not in rules.STATUSES:
        raise ValueError("status_not_allowed")
    return value


def _code(value: str) -> str:
    if not rules.code_allowed(value):
        raise ValueError("code_not_allowed")
    return value


def _pages(value: int | None) -> int | None:
    if value is not None and not 1 <= value <= rules.PAGES_MAX:
        raise ValueError("pages_not_allowed")
    return value


# --- What is sent ---------------------------------------------------------------------------


class DefinitionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: TEXT
    kind: str = "text"
    sensitive: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _checked(v, 1, rules.FIELD_NAME_MAX, "field_name")

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in rules.FIELD_KINDS:
            raise ValueError("field_kind_not_allowed")
        return v


class DefinitionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: TEXT
    sensitive: bool
    status: str = "active"

    _name = field_validator("name")(lambda v: _checked(v, 1, rules.FIELD_NAME_MAX, "field_name"))
    _state = field_validator("status")(_status)


class FieldUseIn(BaseModel):
    """A form's use of a field: one of the tenant's definitions, or one of the platform's
    own fields by its fixed name. Exactly one."""

    model_config = ConfigDict(extra="forbid")

    definition_id: uuid.UUID | None = None
    platform_field: str | None = None
    required: bool = False
    hint: TEXT | None = None

    @field_validator("platform_field")
    @classmethod
    def _platform(cls, v: str | None) -> str | None:
        if v is not None and v not in rules.PLATFORM_FIELDS:
            raise ValueError("platform_field_unknown")
        return v

    @field_validator("hint")
    @classmethod
    def _hint(cls, v: str | None) -> str | None:
        return None if not v else _checked(v, 1, rules.FIELD_HINT_MAX, "field_hint")


class FormChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: TEXT
    title_hints: list[TEXT] = Field(default_factory=list, max_length=rules.HINTS_MAX)
    fields: list[FieldUseIn] = Field(default_factory=list, max_length=rules.FORM_FIELDS_MAX)
    status: str = "active"

    _title = field_validator("title")(lambda v: _checked(v, 1, rules.TITLE_MAX, "title"))
    _state = field_validator("status")(_status)

    @field_validator("title_hints")
    @classmethod
    def _hints(cls, v: list[str]) -> list[str]:
        return [_checked(h, rules.HINT_MIN, rules.HINT_MAX, "hint") for h in v]

    def spec(self) -> envelopes.FormSpec:
        return envelopes.FormSpec(
            title=self.title,
            title_hints=tuple(self.title_hints),
            fields=tuple(
                envelopes.FieldUse(
                    definition_id=f.definition_id,
                    platform_field=f.platform_field,
                    required=f.required,
                    hint=f.hint,
                )
                for f in self.fields
            ),
        )


class FormIn(FormChange):
    code: str

    _the_code = field_validator("code")(_code)


class FormUseIn(BaseModel):
    """A form's place in an envelope type: one of the tenant's forms, or a built-in form."""

    model_config = ConfigDict(extra="forbid")

    form_type_id: uuid.UUID | None = None
    built_in_form: str | None = None
    expected: bool = True
    pages_min: int | None = None
    pages_max: int | None = None

    _low = field_validator("pages_min")(_pages)
    _high = field_validator("pages_max")(_pages)

    @field_validator("built_in_form")
    @classmethod
    def _built_in(cls, v: str | None) -> str | None:
        if v is not None and v not in rules.BUILT_IN_FORMS:
            raise ValueError("built_in_form_unknown")
        return v


class EnvelopeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: TEXT
    pages_min: int | None = None
    pages_max: int | None = None
    forms: list[FormUseIn] = Field(min_length=1, max_length=rules.ENVELOPE_FORMS_MAX)
    status: str = "active"

    _title = field_validator("title")(lambda v: _checked(v, 1, rules.TITLE_MAX, "title"))
    _state = field_validator("status")(_status)
    _low = field_validator("pages_min")(_pages)
    _high = field_validator("pages_max")(_pages)

    def spec(self) -> envelopes.EnvelopeSpec:
        return envelopes.EnvelopeSpec(
            title=self.title,
            pages_min=self.pages_min,
            pages_max=self.pages_max,
            forms=tuple(
                envelopes.FormUse(
                    form_type_id=f.form_type_id,
                    built_in_form=f.built_in_form,
                    expected=f.expected,
                    pages_min=f.pages_min,
                    pages_max=f.pages_max,
                )
                for f in self.forms
            ),
        )


class EnvelopeIn(EnvelopeChange):
    code: str

    _the_code = field_validator("code")(_code)


class ReasonsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reasons: list[str] = Field(max_length=len(doctypes.IGNORABLE) + len(doctypes.NEVER_IGNORED))


class AssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    envelope_type_id: uuid.UUID | None


class ProposalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID


# --- What is answered -----------------------------------------------------------------------


class DefinitionOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    sensitive: bool
    status: str
    # How many forms use it now.
    used_by: int


class PlatformFieldOut(BaseModel):
    name: str
    kind: str
    sensitive: bool


class DefinitionList(BaseModel):
    definitions: list[DefinitionOut]
    # The platform's own: a form may use one; nothing of one can be changed.
    platform: list[PlatformFieldOut]
    kinds: list[str]


class FieldUseOut(BaseModel):
    definition_id: uuid.UUID | None
    platform_field: str | None
    name: str
    kind: str
    sensitive: bool
    required: bool
    hint: str | None
    # A definition retired since the form took it: it stays until the form is saved without it.
    retired: bool = False


class VersionOut(BaseModel):
    version: int
    created_at: Any
    # Who made the version: to tenant admins only, as who opened a PDF is.
    created_by: str | None


class FormOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    title_hints: list[str]
    status: str
    # The version these values are of, and the form's current one.
    version: int
    current_version: int
    fields: list[FieldUseOut]


class FormDetail(FormOut):
    versions: list[VersionOut]


class FormList(BaseModel):
    forms: list[FormOut]


class UsedByOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    status: str


class UsedByList(BaseModel):
    envelope_types: list[UsedByOut]


class FormUseOut(BaseModel):
    form_type_id: uuid.UUID | None
    form_version: int | None
    built_in_form: str | None
    # A tenant's form: its code and its title at the version held. A built-in form: neither.
    code: str | None
    title: str | None
    expected: bool
    pages_min: int | None
    pages_max: int | None
    retired: bool = False


class EnvelopeOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    status: str
    version: int
    current_version: int
    pages_min: int | None
    pages_max: int | None
    forms: list[FormUseOut]
    ignored_reasons: list[str]


class EnvelopeDetail(EnvelopeOut):
    versions: list[VersionOut]


class EnvelopeList(BaseModel):
    envelope_types: list[EnvelopeOut]
    # The platform's ceiling, for the screens: what may be ignored, and what never is.
    ignorable: list[str]
    never_ignored: list[str]
    built_in_forms: list[str]


class SuggestionOut(BaseModel):
    envelope_type_id: uuid.UUID
    code: str
    title: str
    score: int


class ExpectedFieldOut(BaseModel):
    name: str
    kind: str
    required: bool
    present: bool
    # One of the platform's own fields: its name is the platform's, which a screen words.
    platform: bool = False


class DocumentEnvelopeView(BaseModel):
    document_id: uuid.UUID
    envelope_type: EnvelopeOut | None
    # How the document came to have it: `assigned`, `upload`, or `cleared` (an admin took it
    # away). None: nobody has given it one.
    origin: str | None
    assigned_at: Any
    # To tenant admins only.
    assigned_by: str | None
    suggestions: list[SuggestionOut]
    expected: list[ExpectedFieldOut]
    # The latest attempt's reasons for review that still apply, and those its type ignored.
    review: list[str]
    ignored: list[str]
    # Whether the latest finished attempt ran with the type now assigned, and at which of
    # the type's versions.
    applied: bool
    applied_version: int | None
    ignorable: list[str]
    never_ignored: list[str]


class AppliedOut(BaseModel):
    status: str
    remaining: list[str]
    ignored: list[str]


class ProposedField(BaseModel):
    name: str
    kind: str
    sensitive: bool
    # An active definition of the tenant with this name and kind, if there is one.
    definition_id: uuid.UUID | None


class ProposedForm(BaseModel):
    built_in_form: str | None
    title: str | None
    pages_min: int
    pages_max: int
    fields: list[ProposedField]


class ProposalOut(BaseModel):
    document_id: uuid.UUID
    title: str | None
    pages_min: int | None
    pages_max: int | None
    forms: list[ProposedForm]


class BatchEnvelopeOut(BaseModel):
    batch_id: uuid.UUID
    envelope_type_id: uuid.UUID | None


# --- Helpers ----------------------------------------------------------------------------------


def _refused(exc: envelopes.Refused) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if exc.missing else status.HTTP_409_CONFLICT
    return HTTPException(status_code=code, detail=exc.code)


def _conflict(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=code)


def _not_found(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=code)


def _audit(
    caller: Any,
    request: Request,
    action: str,
    target_type: str,
    target: Any,
    detail: dict[str, Any],
) -> None:
    """An audit row: IDs, versions, counts and codes from fixed lists. **Never a label, a
    code, a title or a name**: each is the tenant's own wording, and master roles read
    audit rows."""
    a = caller.account
    audit.write(
        caller.conn,
        tenant_id=a.tenant_id,
        actor=audit.AuditActor(role=a.role, user_id=a.user_id, email=a.email),
        category=CATEGORY,
        action=action,
        target_type=target_type,
        target_id=str(target),
        target_label=None,
        detail=detail,
        request=request_info(request),
    )


def _is_admin(caller: Any) -> bool:
    return bool(caller.account.role == TENANT_ADMIN)


def _versions(rows: list[Any], caller: Any) -> list[VersionOut]:
    show = _is_admin(caller)
    return [
        VersionOut(
            version=r.version, created_at=r.created_at, created_by=r.created_by if show else None
        )
        for r in rows
    ]


def _field_out(f: Any) -> FieldUseOut:
    if f.platform_field is not None:
        name = str(f.platform_field)
        return FieldUseOut(
            definition_id=None,
            platform_field=name,
            name=name,
            kind=rules.PLATFORM_FIELDS.get(name, "text"),
            sensitive=name in rules.PLATFORM_SENSITIVE,
            required=f.required,
            hint=f.hint,
        )
    return FieldUseOut(
        definition_id=f.definition_id,
        platform_field=None,
        name=f.name,
        kind=f.kind,
        sensitive=f.sensitive,
        required=f.required,
        hint=f.hint,
        retired=f.definition_status != "active",
    )


def _form_out(conn: Connection, row: Any) -> FormOut:
    return FormOut(
        id=row.id,
        code=row.code,
        title=row.title,
        title_hints=list(row.title_hints or []),
        status=row.status,
        version=row.version,
        current_version=row.current_version,
        fields=[_field_out(f) for f in envelopes.form_fields(conn, row.id, row.version)],
    )


def _envelope_out(conn: Connection, row: Any) -> EnvelopeOut:
    return EnvelopeOut(
        id=row.id,
        code=row.code,
        title=row.title,
        status=row.status,
        version=row.version,
        current_version=row.current_version,
        pages_min=row.pages_min,
        pages_max=row.pages_max,
        forms=[
            FormUseOut(
                form_type_id=f.form_type_id,
                form_version=f.form_version,
                built_in_form=f.built_in_form,
                code=f.code,
                title=f.title,
                expected=f.expected,
                pages_min=f.pages_min,
                pages_max=f.pages_max,
                retired=f.form_type_id is not None and f.form_status != "active",
            )
            for f in envelopes.envelope_forms(conn, row.id, row.version)
        ],
        ignored_reasons=envelopes.envelope_reasons(conn, row.id, row.version),
    )


# --- Field definitions ------------------------------------------------------------------------


def _definitions(conn: Connection) -> list[DefinitionOut]:
    return [
        DefinitionOut(
            id=d.id,
            name=d.name,
            kind=d.kind,
            sensitive=d.sensitive,
            status=d.status,
            used_by=int(d.used_by),
        )
        for d in envelopes.definitions(conn)
    ]


@router.get("/field-definitions", response_model=DefinitionList)
def list_definitions(caller: TenantMember) -> DefinitionList:
    return DefinitionList(
        definitions=_definitions(caller.conn),
        platform=[
            PlatformFieldOut(name=name, kind=kind, sensitive=name in rules.PLATFORM_SENSITIVE)
            for name, kind in rules.PLATFORM_FIELDS.items()
        ],
        kinds=list(rules.FIELD_KINDS),
    )


@router.post(
    "/field-definitions", response_model=DefinitionOut, status_code=status.HTTP_201_CREATED
)
def create_definition(body: DefinitionIn, caller: TenantAdmin, request: Request) -> DefinitionOut:
    try:
        made = envelopes.add_definition(
            caller.conn,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            name=body.name,
            kind=body.kind,
            sensitive=body.sensitive,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    _audit(
        caller,
        request,
        "field_definition_created",
        "field_definition",
        made,
        {"kind": body.kind, "sensitive": body.sensitive, "status": "active"},
    )
    return next(d for d in _definitions(caller.conn) if d.id == made)


@router.put("/field-definitions/{definition_id}", response_model=DefinitionOut)
def change_definition(
    definition_id: uuid.UUID, body: DefinitionChange, caller: TenantAdmin, request: Request
) -> DefinitionOut:
    try:
        change = envelopes.change_definition(
            caller.conn,
            definition_id,
            name=body.name,
            sensitive=body.sensitive,
            status=body.status,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if change.changed:
        _audit(
            caller,
            request,
            "field_definition_changed",
            "field_definition",
            definition_id,
            {
                "kind": change.kind,
                "before": change.before,
                "after": change.after,
                "renamed": change.renamed,
            },
        )
    return next(d for d in _definitions(caller.conn) if d.id == definition_id)


# --- Forms ------------------------------------------------------------------------------------


@router.get("/forms", response_model=FormList)
def list_forms(caller: TenantMember) -> FormList:
    return FormList(forms=[_form_out(caller.conn, row) for row in envelopes.forms(caller.conn)])


def _form_detail(caller: Any, form_id: uuid.UUID, version: int | None = None) -> FormDetail:
    try:
        row = envelopes.form_at(caller.conn, form_id, version)
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    out = _form_out(caller.conn, row)
    return FormDetail(
        **out.model_dump(),
        versions=_versions(envelopes.form_versions(caller.conn, form_id), caller),
    )


@router.get("/forms/{form_id}", response_model=FormDetail)
def get_form(form_id: uuid.UUID, caller: TenantMember, version: VERSION = None) -> FormDetail:
    return _form_detail(caller, form_id, version)


def _form_counts(spec: envelopes.FormSpec) -> dict[str, int]:
    return {"fields": len(spec.fields), "required": sum(f.required for f in spec.fields)}


@router.post("/forms", response_model=FormDetail, status_code=status.HTTP_201_CREATED)
def create_form(body: FormIn, caller: TenantAdmin, request: Request) -> FormDetail:
    spec = body.spec()
    try:
        form_id = envelopes.add_form(
            caller.conn,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            code=body.code,
            spec=spec,
            status=body.status,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    _audit(
        caller,
        request,
        "form_created",
        "form",
        form_id,
        {"version": 1, "status": body.status, **_form_counts(spec)},
    )
    return _form_detail(caller, form_id)


@router.put("/forms/{form_id}", response_model=FormDetail)
def change_form(
    form_id: uuid.UUID, body: FormChange, caller: TenantAdmin, request: Request
) -> FormDetail:
    spec = body.spec()
    try:
        saved = envelopes.change_form(
            caller.conn,
            form_id,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            spec=spec,
            status=body.status,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if saved.changed:
        _audit(
            caller,
            request,
            "form_changed",
            "form",
            form_id,
            {
                "version": saved.version,
                "new_version": saved.new_version,
                "status": body.status,
                **_form_counts(spec),
                "envelope_types_reached": len(saved.reached),
            },
        )
    return _form_detail(caller, form_id)


@router.get("/forms/{form_id}/used-by", response_model=UsedByList)
def form_used_by(form_id: uuid.UUID, caller: TenantAdmin) -> UsedByList:
    try:
        rows = envelopes.form_used_by(caller.conn, form_id)
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    return UsedByList(
        envelope_types=[
            UsedByOut(id=r.id, code=r.code, title=r.title, status=r.status) for r in rows
        ]
    )


# --- Envelope types ---------------------------------------------------------------------------


def _envelope_list(conn: Connection) -> list[EnvelopeOut]:
    return [_envelope_out(conn, row) for row in envelopes.envelope_types(conn)]


@router.get("/envelope-types", response_model=EnvelopeList)
def list_envelope_types(caller: TenantMember) -> EnvelopeList:
    return EnvelopeList(
        envelope_types=_envelope_list(caller.conn),
        ignorable=list(doctypes.IGNORABLE),
        never_ignored=list(doctypes.NEVER_IGNORED),
        built_in_forms=list(rules.BUILT_IN_FORMS),
    )


def _envelope_detail(
    caller: Any, envelope_id: uuid.UUID, version: int | None = None
) -> EnvelopeDetail:
    try:
        row = envelopes.envelope_at(caller.conn, envelope_id, version)
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    out = _envelope_out(caller.conn, row)
    return EnvelopeDetail(
        **out.model_dump(),
        versions=_versions(envelopes.envelope_versions(caller.conn, envelope_id), caller),
    )


# Declared before the route with `{envelope_id}`, which would otherwise take "proposal".
@router.post("/envelope-types/proposal", response_model=ProposalOut)
def propose(body: ProposalIn, caller: TenantAdmin) -> ProposalOut:
    return _proposal(caller.conn, body.document_id)


@router.get("/envelope-types/{envelope_id}", response_model=EnvelopeDetail)
def get_envelope_type(
    envelope_id: uuid.UUID, caller: TenantMember, version: VERSION = None
) -> EnvelopeDetail:
    return _envelope_detail(caller, envelope_id, version)


@router.post("/envelope-types", response_model=EnvelopeDetail, status_code=status.HTTP_201_CREATED)
def create_envelope_type(body: EnvelopeIn, caller: TenantAdmin, request: Request) -> EnvelopeDetail:
    spec = body.spec()
    try:
        envelope_id = envelopes.add_envelope_type(
            caller.conn,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            code=body.code,
            spec=spec,
            status=body.status,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    _audit(
        caller,
        request,
        "envelope_type_created",
        "envelope_type",
        envelope_id,
        {"version": 1, "status": body.status, "forms": len(spec.forms)},
    )
    return _envelope_detail(caller, envelope_id)


@router.put("/envelope-types/{envelope_id}", response_model=EnvelopeDetail)
def change_envelope_type(
    envelope_id: uuid.UUID, body: EnvelopeChange, caller: TenantAdmin, request: Request
) -> EnvelopeDetail:
    spec = body.spec()
    try:
        saved = envelopes.change_envelope_type(
            caller.conn,
            envelope_id,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            spec=spec,
            status=body.status,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if saved.changed:
        _audit(
            caller,
            request,
            "envelope_type_changed",
            "envelope_type",
            envelope_id,
            {
                "version": saved.version,
                "new_version": saved.new_version,
                "status": body.status,
                "forms": len(spec.forms),
            },
        )
    return _envelope_detail(caller, envelope_id)


@router.put("/envelope-types/{envelope_id}/ignored-reasons", response_model=EnvelopeDetail)
def set_ignored_reasons(
    envelope_id: uuid.UUID, body: ReasonsIn, caller: TenantAdmin, request: Request
) -> EnvelopeDetail:
    try:
        saved = envelopes.set_ignored_reasons(
            caller.conn,
            envelope_id,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            reasons=sorted(set(body.reasons)),
            ignorable=doctypes.IGNORABLE,
            never_ignored=doctypes.NEVER_IGNORED,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if saved.added or saved.removed:
        _audit(
            caller,
            request,
            "envelope_type_reasons_changed",
            "envelope_type",
            envelope_id,
            {"version": saved.version, "added": list(saved.added), "removed": list(saved.removed)},
        )
    return _envelope_detail(caller, envelope_id)


# --- A document's envelope type ---------------------------------------------------------------

DOCUMENT = (
    "SELECT id, file_name, status, attempt, content_attempt, page_count "
    "FROM assay.documents WHERE id = :id"
)
STORED_FIELDS = (
    "SELECT f.part_id, f.field, f.value, f.kind, f.masked FROM assay.extracted_fields f "
    "WHERE f.document_id = :id AND f.attempt = :attempt ORDER BY f.page_no, f.field, f.id"
)


def _document(conn: Connection, document_id: uuid.UUID, lock: bool = False) -> Any:
    row = conn.execute(
        text(DOCUMENT + (" FOR UPDATE" if lock else "")), {"id": document_id}
    ).one_or_none()
    if row is None:
        raise _not_found("document_not_found")
    return row


def _name_and_label(field: Any) -> tuple[str, str]:
    name, _, label = str(field).partition(":")
    return name.strip(), label.strip()


def _stored(conn: Connection, doc: Any) -> list[Any]:
    if doc.content_attempt is None:
        return []
    return list(
        conn.execute(text(STORED_FIELDS), {"id": doc.id, "attempt": doc.content_attempt}).all()
    )


def _stored_names(rows: list[Any]) -> tuple[set[str], list[str]]:
    """The stored fields' names and labels of the document's current content, and the values
    of its forms' titles (for the suggestion)."""
    names: set[str] = set()
    titles: list[str] = []
    for r in rows:
        name, label = _name_and_label(r.field)
        names.add(name)
        if label:
            names.add(label)
        if name == "title" and isinstance(r.value, str):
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
    return row.detail if row is not None and isinstance(row.detail, dict) else {}


def _codes(value: Any) -> list[str]:
    return sorted({v for v in value if isinstance(v, str)}) if isinstance(value, list) else []


def _expected(conn: Connection, current: EnvelopeOut, names: set[str]) -> list[ExpectedFieldOut]:
    """Each field of the type's own forms, present or not in the document's stored fields."""
    frozen = frozenset(names)
    out: list[ExpectedFieldOut] = []
    for form in current.forms:
        if form.form_type_id is None or form.form_version is None:
            continue
        for f in envelopes.form_fields(conn, form.form_type_id, form.form_version):
            use = _field_out(f)
            out.append(
                ExpectedFieldOut(
                    name=use.name,
                    kind=use.kind,
                    required=use.required,
                    present=not doctypes.missing([use.name], frozen),
                    platform=use.platform_field is not None,
                )
            )
    return out


def _ran_with(latest: dict[str, Any], current: EnvelopeOut) -> tuple[bool, int | None]:
    """Whether the attempt's last step ran with this envelope type, and at which version.
    An attempt from before envelope types names the form the type was made from."""
    version = latest.get("envelope_type_version")
    if latest.get("envelope_type") == str(current.id):
        return True, version if isinstance(version, int) and not isinstance(version, bool) else None
    held = {str(f.form_type_id) for f in current.forms if f.form_type_id is not None}
    return latest.get("document_type") in held and len(held) == 1, None


@router.get("/documents/{document_id}/envelope", response_model=DocumentEnvelopeView)
def document_envelope(document_id: uuid.UUID, caller: TenantMember) -> DocumentEnvelopeView:
    conn = caller.conn
    doc = _document(conn, document_id)
    row = envelopes.assigned(conn, document_id)
    types = _envelope_list(conn)
    current = next((t for t in types if row is not None and t.id == row.envelope_type_id), None)
    names, titles = _stored_names(_stored(conn, doc))
    seen = [*titles, doc.file_name]
    suggestions = sorted(
        (
            SuggestionOut(
                envelope_type_id=t.id,
                code=t.code,
                title=t.title,
                score=doctypes.suggestion_score(_hints_of(conn, t), t.title, seen),
            )
            for t in types
            if t.status == "active"
        ),
        key=lambda s: (-s.score, s.code),
    )
    latest = _latest_embed(conn, doc)
    applied, applied_version = _ran_with(latest, current) if current is not None else (False, None)
    return DocumentEnvelopeView(
        document_id=document_id,
        envelope_type=current,
        origin=row.origin if row is not None else None,
        assigned_at=row.assigned_at if row is not None else None,
        assigned_by=row.assigned_by if row is not None and _is_admin(caller) else None,
        suggestions=[s for s in suggestions if s.score > 0][:3],
        expected=_expected(conn, current, names) if current is not None else [],
        review=_codes(latest.get("review")),
        ignored=_codes(latest.get("ignored")),
        applied=applied,
        applied_version=applied_version,
        ignorable=list(doctypes.IGNORABLE),
        never_ignored=list(doctypes.NEVER_IGNORED),
    )


HINTS = (
    "SELECT v.title, v.title_hints FROM assay.form_type_versions v "
    "WHERE v.form_type_id = :form AND v.version = :version"
)


def _hints_of(conn: Connection, envelope: EnvelopeOut) -> list[str]:
    """What an envelope type is suggested by, beside its own title: the titles and title
    hints of its forms, at the versions it holds."""
    out: list[str] = []
    for form in envelope.forms:
        if form.form_type_id is None:
            continue
        row = conn.execute(
            text(HINTS), {"form": form.form_type_id, "version": form.form_version}
        ).one_or_none()
        if row is not None:
            out.extend([row.title, *list(row.title_hints or [])])
    return out


@router.put("/documents/{document_id}/envelope", response_model=DocumentEnvelopeView)
def assign_envelope(
    document_id: uuid.UUID, body: AssignIn, caller: TenantAdmin, request: Request
) -> DocumentEnvelopeView:
    try:
        result = envelopes.assign(
            caller.conn,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            document_id=document_id,
            envelope_id=body.envelope_type_id,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if result.changed:
        _audit(caller, request, "envelope_assigned", "document", document_id, result.as_detail())
    return document_envelope(document_id, caller)


@router.post("/documents/{document_id}/envelope/apply", response_model=AppliedOut)
def apply_envelope(document_id: uuid.UUID, caller: TenantAdmin, request: Request) -> AppliedOut:
    """Apply the envelope type to a document that needs review, now and with no model call:
    its latest attempt's recorded reasons, less those the type ignores, and a missing
    required field read from its stored fields."""
    conn = caller.conn
    doc = _document(conn, document_id, lock=True)
    if doc.status != "needs_review":
        raise _conflict("not_needs_review")
    view = document_envelope(document_id, caller)
    current = view.envelope_type
    if current is None or current.status != "active":
        raise _conflict("no_envelope_type")
    latest = _latest_embed(conn, doc)
    recorded = set(_codes(latest.get("review"))) | set(_codes(latest.get("ignored")))
    if not recorded:
        # Nothing recorded to judge (a status set otherwise): a person reviews it.
        raise _conflict("no_reasons_recorded")
    if any(f.required and not f.present for f in view.expected):
        recorded.add(doctypes.REQUIRED_FIELD_MISSING)
    gone = doctypes.ignored(recorded, current.ignored_reasons)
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
            "envelope_type": str(current.id),
            "envelope_type_version": current.version,
            "ignored": sorted(gone),
        },
    )
    _audit(
        caller,
        request,
        "envelope_applied",
        "document",
        document_id,
        {
            "attempt": doc.attempt,
            "envelope_type_id": str(current.id),
            "version": current.version,
            "ignored": sorted(gone),
        },
    )
    return AppliedOut(status="ready", remaining=[], ignored=sorted(gone))


# --- A proposal from a document ---------------------------------------------------------------

PARTS = (
    "SELECT id, form_type, start_page, end_page FROM assay.document_parts "
    "WHERE document_id = :id AND attempt = :attempt ORDER BY start_page, end_page, id"
)
GENERAL_FORM = "general_form"


def _proposed_name(label: str) -> str | None:
    """A stored label as a field's name: the characters a name may have, on one line, cut to
    a name's length. None if nothing a name may hold is left."""
    kept = "".join(c if rules.TEXT_PATTERN.match(c) else " " for c in label)
    name = " ".join(kept.split()).rstrip(" :").strip()[: rules.FIELD_NAME_MAX].strip()
    if not name or not rules.name_key(name) or rules.name_key(name) in rules.PLATFORM_NAME_KEYS:
        return None
    return name


def _proposal(conn: Connection, document_id: uuid.UUID) -> ProposalOut:
    """A proposed envelope type for a document, from what its content attempt stores: its
    parts as forms in order (a built-in form once; a general form as a form of the
    tenant's, with its extracted title and its fields' labels as candidate fields). The
    admin edits it and saves through the other routes. Nothing is written."""
    doc = _document(conn, document_id)
    if doc.content_attempt is None:
        raise _conflict("document_has_no_content")
    parts = conn.execute(text(PARTS), {"id": document_id, "attempt": doc.content_attempt}).all()
    stored = _stored(conn, doc)
    existing = {
        (rules.name_key(d.name), d.kind): d.id
        for d in envelopes.definitions(conn)
        if d.status == "active"
    }
    forms: list[ProposedForm] = []
    seen_built_in: set[str] = set()
    first_title: str | None = None
    for part in parts:
        pages = int(part.end_page) - int(part.start_page) + 1
        if part.form_type != GENERAL_FORM:
            if part.form_type in seen_built_in or part.form_type not in rules.BUILT_IN_FORMS:
                continue
            seen_built_in.add(part.form_type)
            forms.append(
                ProposedForm(
                    built_in_form=part.form_type,
                    title=None,
                    pages_min=pages,
                    pages_max=pages,
                    fields=[],
                )
            )
            continue
        title: str | None = None
        fields: list[ProposedField] = []
        keys: set[str] = set()
        for f in stored:
            if f.part_id != part.id:
                continue
            name, label = _name_and_label(f.field)
            if name == "title":
                if title is None and isinstance(f.value, str):
                    title = _proposed_name(f.value[: rules.TITLE_MAX])
                continue
            proposed = _proposed_name(label) if label else None
            if proposed is None or len(fields) >= rules.FORM_FIELDS_MAX:
                continue
            key = rules.name_key(proposed)
            if key in keys:
                continue
            keys.add(key)
            kind = f.kind if f.kind in rules.FIELD_KINDS else "text"
            fields.append(
                ProposedField(
                    name=proposed,
                    kind=kind,
                    sensitive=bool(f.masked),
                    definition_id=existing.get((key, kind)),
                )
            )
        first_title = first_title or title
        forms.append(
            ProposedForm(
                built_in_form=None, title=title, pages_min=pages, pages_max=pages, fields=fields
            )
        )
    return ProposalOut(
        document_id=document_id,
        title=first_title,
        pages_min=doc.page_count,
        pages_max=doc.page_count,
        forms=forms[: rules.ENVELOPE_FORMS_MAX],
    )


# --- A batch's envelope type ------------------------------------------------------------------


@router.put("/batches/{batch_id}/envelope-type", response_model=BatchEnvelopeOut)
def choose_for_batch(
    batch_id: uuid.UUID, body: AssignIn, caller: TenantAdmin, request: Request
) -> BatchEnvelopeOut:
    """An envelope type for the caller's own open batch, or none: its documents take it."""
    conn = caller.conn
    batch = batches.lock_batch(conn, batch_id)
    if batch is None:
        raise _not_found("batch_not_found")
    if batch.opened_by != caller.account.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="not_batch_owner")
    if batch.status != "open":
        raise _conflict("batch_not_open")
    try:
        before, changed = envelopes.choose_for_batch(
            conn,
            batch_id,
            tenant_id=caller.account.tenant_id,
            user_id=caller.account.user_id,
            envelope_id=body.envelope_type_id,
        )
    except envelopes.Refused as exc:
        raise _refused(exc) from None
    if before != body.envelope_type_id:
        _audit(
            caller,
            request,
            "batch_envelope_chosen",
            "batch",
            batch_id,
            {
                "before": {"envelope_type_id": str(before) if before is not None else None},
                "after": {
                    "envelope_type_id": (
                        str(body.envelope_type_id) if body.envelope_type_id is not None else None
                    )
                },
                "documents": len(changed),
            },
        )
        for document_id, result in changed:
            _audit(
                caller, request, "envelope_assigned", "document", document_id, result.as_detail()
            )
    return BatchEnvelopeOut(batch_id=batch_id, envelope_type_id=body.envelope_type_id)


def assigned_at_upload(
    caller: Any, request: Request, batch_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> None:
    """New documents of a batch take the batch's envelope type (the batch's own route calls
    this in the transaction that registers them), each with its audit row."""
    for document_id, result in envelopes.assign_at_upload(
        caller.conn,
        batch_id,
        document_ids,
        tenant_id=caller.account.tenant_id,
        user_id=caller.account.user_id,
    ):
        _audit(caller, request, "envelope_assigned", "document", document_id, result.as_detail())
