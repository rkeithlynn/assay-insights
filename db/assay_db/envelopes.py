"""Envelope types, slice 1: what the API writes and reads (owner, 2026-12-22; migration 0032).

A tenant's field definitions, forms and envelope types, and a document's envelope type. Every
function runs in the caller's own transaction, as `app_tenant` with the tenant set, so only
that tenant's rows exist for it.

**Versions.** What a version of a form or of an envelope type says is stored by version: its
title (and a form's title hints, an envelope type's total pages) in the version's own row,
and its fields, forms and ignored reasons as rows that hold from `version_from` until
`version_to`. A save that changes any of it makes the next version; a save that changes
nothing writes nothing. **A new version of a form is a new version of every envelope type
that holds it**, in the same transaction, so an envelope type's version names exactly one
version of each of its forms. The database holds the rules themselves (the triggers of
0032): this module only follows them.

**Outside a version**, and why: a code (never changed), a status (whether the type can be
used now, which is about today and not about what a version said), the pointer to the
current version, and a field definition's name, sensitive mark and status (shared by every
form that uses it; a use names the definition by its ID).

**Locks, always forms before envelope types**: a form's change locks the form and then the
envelope types that hold it; an envelope type's change locks the forms it names (shared)
and then itself. So two saves never wait on each other in a ring, and two saves of one type
never make one version twice.

Nothing here is ever deleted, and nothing is sent to a model.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from assay_schemas import envelopes as rules

FORM = "form"
ENVELOPE = "envelope"
ASSIGNED = "assigned"
UPLOAD = "upload"
CLEARED = "cleared"


class Refused(Exception):
    """A change that is not made. `code` is a short code and repeats nothing that was sent;
    `missing` says the thing named does not exist for this tenant."""

    def __init__(self, code: str, *, missing: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.missing = missing


@dataclass(frozen=True)
class FieldUse:
    """A form's use of a field: a tenant's definition or one of the platform's own."""

    definition_id: uuid.UUID | None
    platform_field: str | None
    required: bool
    hint: str | None


@dataclass(frozen=True)
class FormSpec:
    """What a version of a form says."""

    title: str
    title_hints: tuple[str, ...]
    fields: tuple[FieldUse, ...]


@dataclass(frozen=True)
class FormUse:
    """A form's place in an envelope type: a tenant's form or a built-in one."""

    form_type_id: uuid.UUID | None
    built_in_form: str | None
    expected: bool
    pages_min: int | None
    pages_max: int | None


@dataclass(frozen=True)
class EnvelopeSpec:
    """What a version of an envelope type says, but for the reasons it ignores."""

    title: str
    pages_min: int | None
    pages_max: int | None
    forms: tuple[FormUse, ...]


@dataclass(frozen=True)
class Saved:
    """A save's outcome: the version now current, whether the save made it, whether the
    status changed, and the envelope types a form's new version reached."""

    version: int
    new_version: bool
    status_changed: bool
    reached: tuple[uuid.UUID, ...] = ()

    @property
    def changed(self) -> bool:
        return self.new_version or self.status_changed


# --- Codes --------------------------------------------------------------------------------------


def _take_code(conn: Connection, tenant_id: uuid.UUID, code: str, kind: str) -> None:
    """Take a code for a form or an envelope type. One namespace: a code is taken once, for
    one of the two, and is never freed."""
    if not rules.code_allowed(code):
        raise Refused("code_not_allowed")
    taken = conn.execute(
        text(
            "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (:tenant, :code, :kind) "
            "ON CONFLICT DO NOTHING RETURNING id"
        ),
        {"tenant": tenant_id, "code": code, "kind": kind},
    ).one_or_none()
    if taken is None:
        raise Refused("code_taken")


# --- Field definitions --------------------------------------------------------------------------

DEFINITIONS = (
    "SELECT d.id, d.name, d.kind, d.sensitive, d.status, "
    "(SELECT count(DISTINCT f.form_type_id) FROM assay.form_type_fields f "
    "WHERE f.tenant_id = d.tenant_id AND f.definition_id = d.id AND f.version_to IS NULL) "
    "AS used_by FROM assay.field_definitions d ORDER BY d.status, lower(d.name), d.id"
)


def definitions(conn: Connection) -> list[Row[Any]]:
    """The tenant's definitions, each with how many forms use it now."""
    return list(conn.execute(text(DEFINITIONS)).all())


def _name_free(conn: Connection, name: str, but: uuid.UUID | None = None) -> None:
    key = rules.name_key(name)
    if not key:
        raise Refused("field_name_not_allowed")
    if key in rules.PLATFORM_NAME_KEYS:
        raise Refused("field_name_is_the_platforms")
    rows = conn.execute(
        text("SELECT id, name FROM assay.field_definitions WHERE status = 'active'")
    ).all()
    if any(rules.name_key(r.name) == key and r.id != but for r in rows):
        raise Refused("field_name_taken")


def add_definition(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    name: str,
    kind: str,
    sensitive: bool,
) -> uuid.UUID:
    if kind not in rules.FIELD_KINDS:
        raise Refused("field_kind_not_allowed")
    count = conn.execute(text("SELECT count(*) FROM assay.field_definitions")).scalar_one()
    if count >= rules.DEFINITIONS_MAX:
        raise Refused("too_many_field_definitions")
    _name_free(conn, name)
    made: uuid.UUID = conn.execute(
        text(
            "INSERT INTO assay.field_definitions (tenant_id, name, kind, sensitive, created_by) "
            "VALUES (:tenant, :name, :kind, :sensitive, :user) RETURNING id"
        ),
        {"tenant": tenant_id, "name": name, "kind": kind, "sensitive": sensitive, "user": user_id},
    ).scalar_one()
    return made


@dataclass(frozen=True)
class DefinitionChange:
    kind: str
    before: dict[str, Any]
    after: dict[str, Any]
    renamed: bool

    @property
    def changed(self) -> bool:
        return self.renamed or self.before != self.after


def change_definition(
    conn: Connection, definition_id: uuid.UUID, *, name: str, sensitive: bool, status: str
) -> DefinitionChange:
    """Its name, its sensitive mark (which is never taken back) and its status. Never its
    kind. A definition a form uses now cannot be retired: it is taken out of the form first."""
    row = conn.execute(
        text(
            "SELECT id, name, kind, sensitive, status FROM assay.field_definitions "
            "WHERE id = :id FOR UPDATE"
        ),
        {"id": definition_id},
    ).one_or_none()
    if row is None:
        raise Refused("field_definition_not_found", missing=True)
    if status not in rules.STATUSES:
        raise Refused("status_not_allowed")
    if row.sensitive and not sensitive:
        raise Refused("sensitive_is_not_taken_back")
    renamed = name != row.name
    if status == "active" and (renamed or row.status != "active"):
        _name_free(conn, name, but=row.id)
    if status == "retired" and row.status == "active":
        used = conn.execute(
            text(
                "SELECT 1 FROM assay.form_type_fields WHERE definition_id = :id "
                "AND version_to IS NULL LIMIT 1"
            ),
            {"id": definition_id},
        ).first()
        if used is not None:
            raise Refused("field_definition_in_use")
    change = DefinitionChange(
        kind=row.kind,
        before={"sensitive": row.sensitive, "status": row.status},
        after={"sensitive": sensitive, "status": status},
        renamed=renamed,
    )
    if change.changed:
        conn.execute(
            text(
                "UPDATE assay.field_definitions SET name = :name, sensitive = :sensitive, "
                "status = :status, updated_at = now() WHERE id = :id"
            ),
            {"id": definition_id, "name": name, "sensitive": sensitive, "status": status},
        )
    return change


# --- Forms --------------------------------------------------------------------------------------

FORMS = (
    "SELECT t.id, t.code, t.status, t.version AS current_version, v.version, v.title, "
    "v.title_hints, v.created_at AS version_at FROM assay.form_types t "
    "JOIN assay.form_type_versions v ON v.tenant_id = t.tenant_id AND v.form_type_id = t.id "
    "AND v.version = t.version ORDER BY t.status, t.code"
)
FORM_AT = (
    "SELECT t.id, t.code, t.status, t.version AS current_version, v.version, v.title, "
    "v.title_hints, v.created_at AS version_at FROM assay.form_types t "
    "JOIN assay.form_type_versions v ON v.tenant_id = t.tenant_id AND v.form_type_id = t.id "
    "WHERE t.id = :id AND v.version = COALESCE(:version, t.version)"
)
# A form's uses of fields at each of the versions asked for: a use holds from `version_from`
# until `version_to`.
FORM_FIELDS = (
    "SELECT f.form_type_id, f.definition_id, f.platform_field, f.required, f.hint, f.position, "
    "d.name, d.kind, d.sensitive, d.status AS definition_status "
    "FROM assay.form_type_fields f LEFT JOIN assay.field_definitions d "
    "ON d.tenant_id = f.tenant_id AND d.id = f.definition_id "
    "WHERE f.form_type_id = :id AND f.version_from <= :version "
    "AND (f.version_to IS NULL OR f.version_to > :version) ORDER BY f.position, f.id"
)
VERSIONS_OF_FORM = (
    "SELECT v.version, v.created_at, u.email AS created_by FROM assay.form_type_versions v "
    "LEFT JOIN assay.users u ON u.tenant_id = v.tenant_id AND u.id = v.created_by "
    "WHERE v.form_type_id = :id ORDER BY v.version"
)


def forms(conn: Connection) -> list[Row[Any]]:
    return list(conn.execute(text(FORMS)).all())


def form_at(conn: Connection, form_id: uuid.UUID, version: int | None = None) -> Row[Any]:
    """A form as one of its versions says it (the current one unless another is named)."""
    row = conn.execute(text(FORM_AT), {"id": form_id, "version": version}).one_or_none()
    if row is None:
        raise Refused("form_not_found", missing=True)
    return row


def form_fields(conn: Connection, form_id: uuid.UUID, version: int) -> list[Row[Any]]:
    return list(conn.execute(text(FORM_FIELDS), {"id": form_id, "version": version}).all())


def form_versions(conn: Connection, form_id: uuid.UUID) -> list[Row[Any]]:
    return list(conn.execute(text(VERSIONS_OF_FORM), {"id": form_id}).all())


def _field_key(use: Any) -> tuple[Any, ...]:
    return (use.definition_id, use.platform_field, bool(use.required), use.hint or None)


def _check_fields(conn: Connection, fields: Sequence[FieldUse], held: set[uuid.UUID]) -> None:
    if len(fields) > rules.FORM_FIELDS_MAX:
        raise Refused("too_many_fields")
    seen: set[Any] = set()
    for use in fields:
        if (use.definition_id is None) == (use.platform_field is None):
            raise Refused("field_not_allowed")
        if use.platform_field is not None and use.platform_field not in rules.PLATFORM_FIELDS:
            raise Refused("platform_field_unknown")
        name = use.definition_id or use.platform_field
        if name in seen:
            raise Refused("field_used_twice")
        seen.add(name)
    wanted = [use.definition_id for use in fields if use.definition_id is not None]
    if not wanted:
        return
    found = {
        r.id: r.status
        for r in conn.execute(
            text("SELECT id, status FROM assay.field_definitions WHERE id = ANY(:ids)"),
            {"ids": wanted},
        ).all()
    }
    for definition_id in wanted:
        if definition_id not in found:
            raise Refused("field_definition_not_found", missing=True)
        # A retired definition stays in a form that already uses it; it is not added anew.
        if found[definition_id] != "active" and definition_id not in held:
            raise Refused("field_definition_retired")


def _insert_form_version(
    conn: Connection,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    form_id: uuid.UUID,
    version: int,
    spec: FormSpec,
) -> None:
    conn.execute(
        text(
            "INSERT INTO assay.form_type_versions (tenant_id, form_type_id, version, title, "
            "title_hints, created_by) VALUES (:tenant, :form, :version, :title, :hints, :user)"
        ),
        {
            "tenant": tenant_id,
            "form": form_id,
            "version": version,
            "title": spec.title,
            "hints": list(spec.title_hints),
            "user": user_id,
        },
    )


def _insert_field(
    conn: Connection,
    tenant_id: uuid.UUID,
    form_id: uuid.UUID,
    version: int,
    position: int,
    use: FieldUse,
) -> None:
    conn.execute(
        text(
            "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, definition_id, "
            "platform_field, required, hint, position, version_from) VALUES (:tenant, :form, "
            ":definition, :platform, :required, :hint, :position, :version)"
        ),
        {
            "tenant": tenant_id,
            "form": form_id,
            "definition": use.definition_id,
            "platform": use.platform_field,
            "required": use.required,
            "hint": use.hint,
            "position": position,
            "version": version,
        },
    )


def add_form(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    code: str,
    spec: FormSpec,
    status: str = "active",
) -> uuid.UUID:
    """A form at version 1, under a code that is the form's for good."""
    if status not in rules.STATUSES:
        raise Refused("status_not_allowed")
    count = conn.execute(text("SELECT count(*) FROM assay.form_types")).scalar_one()
    if count >= rules.FORMS_MAX:
        raise Refused("too_many_forms")
    _check_fields(conn, spec.fields, set())
    _take_code(conn, tenant_id, code, FORM)
    form_id: uuid.UUID = conn.execute(
        text(
            "INSERT INTO assay.form_types (tenant_id, code, status, version, created_by) "
            "VALUES (:tenant, :code, :status, 1, :user) RETURNING id"
        ),
        {"tenant": tenant_id, "code": code, "status": status, "user": user_id},
    ).scalar_one()
    _insert_form_version(conn, tenant_id, user_id, form_id, 1, spec)
    for position, use in enumerate(spec.fields):
        _insert_field(conn, tenant_id, form_id, 1, position, use)
    return form_id


OPEN_FIELDS = (
    "SELECT id, definition_id, platform_field, required, hint, position "
    "FROM assay.form_type_fields WHERE form_type_id = :id AND version_to IS NULL "
    "ORDER BY position, id"
)
# The envelope types that hold a form now, locked in one order before anything is read of
# them (so a save of one of them made meanwhile is seen, not written over).
HOLDERS_LOCKED = (
    "SELECT e.id, e.version FROM assay.envelope_types e WHERE e.id IN ("
    "SELECT f.envelope_type_id FROM assay.envelope_type_forms f "
    "WHERE f.form_type_id = :form AND f.version_to IS NULL) ORDER BY e.id FOR UPDATE"
)
HELD_ROWS = (
    "SELECT id, envelope_type_id, position, expected, pages_min, pages_max "
    "FROM assay.envelope_type_forms WHERE form_type_id = :form AND version_to IS NULL "
    "ORDER BY envelope_type_id, position"
)
COPY_ENVELOPE_VERSION = (
    "INSERT INTO assay.envelope_type_versions (tenant_id, envelope_type_id, version, title, "
    "pages_min, pages_max, created_by) SELECT tenant_id, envelope_type_id, :new, title, "
    "pages_min, pages_max, :user FROM assay.envelope_type_versions "
    "WHERE envelope_type_id = :id AND version = :old"
)


def _next_envelope_version(
    conn: Connection, user_id: uuid.UUID, envelope_id: uuid.UUID, old: int
) -> int:
    """The envelope type's next version, saying of the type itself what the last one said."""
    new = old + 1
    conn.execute(
        text("UPDATE assay.envelope_types SET version = :new WHERE id = :id"),
        {"id": envelope_id, "new": new},
    )
    conn.execute(
        text(COPY_ENVELOPE_VERSION), {"id": envelope_id, "old": old, "new": new, "user": user_id}
    )
    return new


def _carry(
    conn: Connection, tenant_id: uuid.UUID, user_id: uuid.UUID, form_id: uuid.UUID, version: int
) -> tuple[uuid.UUID, ...]:
    """A form's new version becomes a new version of every envelope type that holds it."""
    holders = conn.execute(text(HOLDERS_LOCKED), {"form": form_id}).all()
    if not holders:
        return ()
    versions = {h.id: _next_envelope_version(conn, user_id, h.id, h.version) for h in holders}
    for row in conn.execute(text(HELD_ROWS), {"form": form_id}).all():
        new = versions.get(row.envelope_type_id)
        if new is None:  # pragma: no cover - a holder is locked before its rows are read
            continue
        conn.execute(
            text("UPDATE assay.envelope_type_forms SET version_to = :new WHERE id = :id"),
            {"id": row.id, "new": new},
        )
        conn.execute(
            text(
                "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
                "form_type_id, form_version, expected, pages_min, pages_max, version_from) "
                "VALUES (:tenant, :envelope, :position, :form, :form_version, :expected, "
                ":pages_min, :pages_max, :new)"
            ),
            {
                "tenant": tenant_id,
                "envelope": row.envelope_type_id,
                "position": row.position,
                "form": form_id,
                "form_version": version,
                "expected": row.expected,
                "pages_min": row.pages_min,
                "pages_max": row.pages_max,
                "new": new,
            },
        )
    return tuple(versions)


def change_form(
    conn: Connection,
    form_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    spec: FormSpec,
    status: str,
) -> Saved:
    """Save a form. A change to its title, its title hints or its fields makes its next
    version, and the next version of every envelope type that holds it."""
    if status not in rules.STATUSES:
        raise Refused("status_not_allowed")
    row = conn.execute(
        text("SELECT id, status, version FROM assay.form_types WHERE id = :id FOR UPDATE"),
        {"id": form_id},
    ).one_or_none()
    if row is None:
        raise Refused("form_not_found", missing=True)
    said = form_at(conn, form_id)
    open_rows = conn.execute(text(OPEN_FIELDS), {"id": form_id}).all()
    _check_fields(
        conn, spec.fields, {r.definition_id for r in open_rows if r.definition_id is not None}
    )
    now = [_field_key(r) for r in open_rows]
    wanted = [_field_key(use) for use in spec.fields]
    same = (
        said.title == spec.title
        and tuple(said.title_hints or ()) == spec.title_hints
        and now == wanted
    )
    version = row.version
    reached: tuple[uuid.UUID, ...] = ()
    if not same:
        version = row.version + 1
        conn.execute(
            text("UPDATE assay.form_types SET version = :new WHERE id = :id"),
            {"id": form_id, "new": version},
        )
        _insert_form_version(conn, tenant_id, user_id, form_id, version, spec)
        # A use that is as it was, at the place it had, holds on; any other is closed and
        # opened again.
        kept = set()
        for position, use in enumerate(spec.fields):
            match = next(
                (
                    r
                    for r in open_rows
                    if r.id not in kept
                    and r.position == position
                    and _field_key(r) == _field_key(use)
                ),
                None,
            )
            if match is not None:
                kept.add(match.id)
            else:
                _insert_field(conn, tenant_id, form_id, version, position, use)
        closed = [r.id for r in open_rows if r.id not in kept]
        if closed:
            conn.execute(
                text("UPDATE assay.form_type_fields SET version_to = :new WHERE id = ANY(:ids)"),
                {"ids": closed, "new": version},
            )
        reached = _carry(conn, tenant_id, user_id, form_id, version)
    if status != row.status:
        conn.execute(
            text("UPDATE assay.form_types SET status = :status WHERE id = :id"),
            {"id": form_id, "status": status},
        )
    return Saved(
        version=version,
        new_version=not same,
        status_changed=status != row.status,
        reached=reached,
    )


USED_BY = (
    "SELECT e.id, e.code, e.status, v.title FROM assay.envelope_types e "
    "JOIN assay.envelope_type_versions v ON v.tenant_id = e.tenant_id "
    "AND v.envelope_type_id = e.id AND v.version = e.version WHERE e.id IN ("
    "SELECT f.envelope_type_id FROM assay.envelope_type_forms f "
    "WHERE f.form_type_id = :form AND f.version_to IS NULL) ORDER BY e.status, e.code"
)


def form_used_by(conn: Connection, form_id: uuid.UUID) -> list[Row[Any]]:
    """The envelope types a change to this form reaches."""
    form_at(conn, form_id)
    return list(conn.execute(text(USED_BY), {"form": form_id}).all())


# --- Envelope types -----------------------------------------------------------------------------

ENVELOPES = (
    "SELECT e.id, e.code, e.status, e.version AS current_version, v.version, v.title, "
    "v.pages_min, v.pages_max, v.created_at AS version_at FROM assay.envelope_types e "
    "JOIN assay.envelope_type_versions v ON v.tenant_id = e.tenant_id "
    "AND v.envelope_type_id = e.id AND v.version = e.version ORDER BY e.status, e.code"
)
ENVELOPE_AT = (
    "SELECT e.id, e.code, e.status, e.version AS current_version, v.version, v.title, "
    "v.pages_min, v.pages_max, v.created_at AS version_at FROM assay.envelope_types e "
    "JOIN assay.envelope_type_versions v ON v.tenant_id = e.tenant_id "
    "AND v.envelope_type_id = e.id WHERE e.id = :id AND v.version = COALESCE(:version, e.version)"
)
ENVELOPE_FORMS = (
    "SELECT f.envelope_type_id, f.position, f.form_type_id, f.form_version, f.built_in_form, "
    "f.expected, f.pages_min, f.pages_max, t.code, t.status AS form_status, fv.title "
    "FROM assay.envelope_type_forms f LEFT JOIN assay.form_types t "
    "ON t.tenant_id = f.tenant_id AND t.id = f.form_type_id "
    "LEFT JOIN assay.form_type_versions fv ON fv.tenant_id = f.tenant_id "
    "AND fv.form_type_id = f.form_type_id AND fv.version = f.form_version "
    "WHERE f.envelope_type_id = :id AND f.version_from <= :version "
    "AND (f.version_to IS NULL OR f.version_to > :version) ORDER BY f.position, f.id"
)
ENVELOPE_REASONS = (
    "SELECT reason FROM assay.envelope_type_reasons WHERE envelope_type_id = :id "
    "AND version_from <= :version AND (version_to IS NULL OR version_to > :version) "
    "ORDER BY reason"
)
VERSIONS_OF_ENVELOPE = (
    "SELECT v.version, v.created_at, u.email AS created_by "
    "FROM assay.envelope_type_versions v LEFT JOIN assay.users u "
    "ON u.tenant_id = v.tenant_id AND u.id = v.created_by "
    "WHERE v.envelope_type_id = :id ORDER BY v.version"
)


def envelope_types(conn: Connection) -> list[Row[Any]]:
    return list(conn.execute(text(ENVELOPES)).all())


def envelope_at(conn: Connection, envelope_id: uuid.UUID, version: int | None = None) -> Row[Any]:
    row = conn.execute(text(ENVELOPE_AT), {"id": envelope_id, "version": version}).one_or_none()
    if row is None:
        raise Refused("envelope_type_not_found", missing=True)
    return row


def envelope_forms(conn: Connection, envelope_id: uuid.UUID, version: int) -> list[Row[Any]]:
    return list(conn.execute(text(ENVELOPE_FORMS), {"id": envelope_id, "version": version}).all())


def envelope_reasons(conn: Connection, envelope_id: uuid.UUID, version: int) -> list[str]:
    rows = conn.execute(text(ENVELOPE_REASONS), {"id": envelope_id, "version": version})
    return [str(r.reason) for r in rows.all()]


def envelope_versions(conn: Connection, envelope_id: uuid.UUID) -> list[Row[Any]]:
    return list(conn.execute(text(VERSIONS_OF_ENVELOPE), {"id": envelope_id}).all())


def _pages_ok(low: int | None, high: int | None) -> bool:
    return (
        (low is None or 1 <= low <= rules.PAGES_MAX)
        and (high is None or 1 <= high <= rules.PAGES_MAX)
        and (low is None or high is None or low <= high)
    )


def _lock_forms(
    conn: Connection, uses: Sequence[FormUse], held: set[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The current version of each of the tenant's forms named, locked (shared) so that it
    does not move under this save. A form stands once in an envelope type."""
    if not 1 <= len(uses) <= rules.ENVELOPE_FORMS_MAX:
        raise Refused("forms_not_allowed")
    seen: set[Any] = set()
    for use in uses:
        if (use.form_type_id is None) == (use.built_in_form is None):
            raise Refused("form_not_allowed")
        if use.built_in_form is not None and use.built_in_form not in rules.BUILT_IN_FORMS:
            raise Refused("built_in_form_unknown")
        if not _pages_ok(use.pages_min, use.pages_max):
            raise Refused("pages_not_allowed")
        name = use.form_type_id or use.built_in_form
        if name in seen:
            raise Refused("form_used_twice")
        seen.add(name)
    wanted = sorted(use.form_type_id for use in uses if use.form_type_id is not None)
    if not wanted:
        return {}
    found = {
        r.id: r
        for r in conn.execute(
            text(
                "SELECT id, status, version FROM assay.form_types WHERE id = ANY(:ids) "
                "ORDER BY id FOR SHARE"
            ),
            {"ids": wanted},
        ).all()
    }
    for form_id in wanted:
        if form_id not in found:
            raise Refused("form_not_found", missing=True)
        if found[form_id].status != "active" and form_id not in held:
            raise Refused("form_retired")
    return {form_id: int(found[form_id].version) for form_id in wanted}


def _insert_envelope_form(
    conn: Connection,
    tenant_id: uuid.UUID,
    envelope_id: uuid.UUID,
    version: int,
    position: int,
    use: FormUse,
    form_version: int | None,
) -> None:
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
            "form_type_id, form_version, built_in_form, expected, pages_min, pages_max, "
            "version_from) VALUES (:tenant, :envelope, :position, :form, :form_version, "
            ":built_in, :expected, :pages_min, :pages_max, :version)"
        ),
        {
            "tenant": tenant_id,
            "envelope": envelope_id,
            "position": position,
            "form": use.form_type_id,
            "form_version": form_version,
            "built_in": use.built_in_form,
            "expected": use.expected,
            "pages_min": use.pages_min,
            "pages_max": use.pages_max,
            "version": version,
        },
    )


def _insert_envelope_version(
    conn: Connection,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    envelope_id: uuid.UUID,
    version: int,
    spec: EnvelopeSpec,
) -> None:
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_versions (tenant_id, envelope_type_id, version, "
            "title, pages_min, pages_max, created_by) VALUES (:tenant, :envelope, :version, "
            ":title, :pages_min, :pages_max, :user)"
        ),
        {
            "tenant": tenant_id,
            "envelope": envelope_id,
            "version": version,
            "title": spec.title,
            "pages_min": spec.pages_min,
            "pages_max": spec.pages_max,
            "user": user_id,
        },
    )


def add_envelope_type(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    code: str,
    spec: EnvelopeSpec,
    status: str = "active",
) -> uuid.UUID:
    """An envelope type at version 1: each of the tenant's forms at its current version."""
    if status not in rules.STATUSES:
        raise Refused("status_not_allowed")
    if not _pages_ok(spec.pages_min, spec.pages_max):
        raise Refused("pages_not_allowed")
    count = conn.execute(text("SELECT count(*) FROM assay.envelope_types")).scalar_one()
    if count >= rules.ENVELOPE_TYPES_MAX:
        raise Refused("too_many_envelope_types")
    versions = _lock_forms(conn, spec.forms, set())
    _take_code(conn, tenant_id, code, ENVELOPE)
    envelope_id: uuid.UUID = conn.execute(
        text(
            "INSERT INTO assay.envelope_types (tenant_id, code, status, version, created_by) "
            "VALUES (:tenant, :code, :status, 1, :user) RETURNING id"
        ),
        {"tenant": tenant_id, "code": code, "status": status, "user": user_id},
    ).scalar_one()
    _insert_envelope_version(conn, tenant_id, user_id, envelope_id, 1, spec)
    for position, use in enumerate(spec.forms):
        form_version = versions[use.form_type_id] if use.form_type_id is not None else None
        _insert_envelope_form(conn, tenant_id, envelope_id, 1, position, use, form_version)
    return envelope_id


OPEN_ENVELOPE_FORMS = (
    "SELECT id, position, form_type_id, form_version, built_in_form, expected, pages_min, "
    "pages_max FROM assay.envelope_type_forms WHERE envelope_type_id = :id "
    "AND version_to IS NULL ORDER BY position, id"
)
HELD_FORMS = (
    "SELECT form_type_id FROM assay.envelope_type_forms WHERE envelope_type_id = :id "
    "AND version_to IS NULL AND form_type_id IS NOT NULL"
)
ENVELOPE_LOCKED = "SELECT id, status, version FROM assay.envelope_types WHERE id = :id FOR UPDATE"


def _form_key(position: int, use: Any, form_version: int | None) -> tuple[Any, ...]:
    return (
        position,
        use.form_type_id,
        form_version,
        use.built_in_form,
        bool(use.expected),
        use.pages_min,
        use.pages_max,
    )


def change_envelope_type(
    conn: Connection,
    envelope_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    spec: EnvelopeSpec,
    status: str,
) -> Saved:
    """Save an envelope type. A change to its title, its total pages or its forms makes its
    next version. Each of the tenant's forms stands at its current version."""
    if status not in rules.STATUSES:
        raise Refused("status_not_allowed")
    if not _pages_ok(spec.pages_min, spec.pages_max):
        raise Refused("pages_not_allowed")
    # Forms before the envelope type (the module's lock order). What it holds now is read
    # again once it is locked.
    held = {r.form_type_id for r in conn.execute(text(HELD_FORMS), {"id": envelope_id}).all()}
    versions = _lock_forms(conn, spec.forms, held)
    row = conn.execute(text(ENVELOPE_LOCKED), {"id": envelope_id}).one_or_none()
    if row is None:
        raise Refused("envelope_type_not_found", missing=True)
    said = envelope_at(conn, envelope_id)
    open_rows = conn.execute(text(OPEN_ENVELOPE_FORMS), {"id": envelope_id}).all()
    now = [_form_key(r.position, r, r.form_version) for r in open_rows]
    wanted = [
        _form_key(
            position, use, versions[use.form_type_id] if use.form_type_id is not None else None
        )
        for position, use in enumerate(spec.forms)
    ]
    same = (
        said.title == spec.title
        and said.pages_min == spec.pages_min
        and said.pages_max == spec.pages_max
        and now == wanted
    )
    version = row.version
    if not same:
        version = row.version + 1
        conn.execute(
            text("UPDATE assay.envelope_types SET version = :new WHERE id = :id"),
            {"id": envelope_id, "new": version},
        )
        _insert_envelope_version(conn, tenant_id, user_id, envelope_id, version, spec)
        kept = {r.id for r in open_rows if _form_key(r.position, r, r.form_version) in wanted}
        have = {_form_key(r.position, r, r.form_version) for r in open_rows if r.id in kept}
        closed = [r.id for r in open_rows if r.id not in kept]
        if closed:
            conn.execute(
                text("UPDATE assay.envelope_type_forms SET version_to = :new WHERE id = ANY(:ids)"),
                {"ids": closed, "new": version},
            )
        for position, use in enumerate(spec.forms):
            form_version = versions[use.form_type_id] if use.form_type_id is not None else None
            if _form_key(position, use, form_version) not in have:
                _insert_envelope_form(
                    conn, tenant_id, envelope_id, version, position, use, form_version
                )
    if status != row.status:
        conn.execute(
            text("UPDATE assay.envelope_types SET status = :status WHERE id = :id"),
            {"id": envelope_id, "status": status},
        )
    return Saved(version=version, new_version=not same, status_changed=status != row.status)


@dataclass(frozen=True)
class ReasonsSaved:
    version: int
    added: tuple[str, ...]
    removed: tuple[str, ...]


def set_ignored_reasons(
    conn: Connection,
    envelope_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    reasons: Sequence[str],
    ignorable: Sequence[str],
    never_ignored: Sequence[str],
) -> ReasonsSaved:
    """The reasons for review an envelope type ignores: a change makes its next version. A
    reason that may never be ignored, and one the platform does not know as ignorable, is
    refused here and by the database's check."""
    for reason in reasons:
        if reason in never_ignored:
            raise Refused("reason_never_ignored")
        if reason not in ignorable:
            raise Refused("reason_not_ignorable")
    row = conn.execute(text(ENVELOPE_LOCKED), {"id": envelope_id}).one_or_none()
    if row is None:
        raise Refused("envelope_type_not_found", missing=True)
    now = set(envelope_reasons(conn, envelope_id, row.version))
    added = tuple(sorted(set(reasons) - now))
    removed = tuple(sorted(now - set(reasons)))
    if not added and not removed:
        return ReasonsSaved(version=row.version, added=(), removed=())
    version = _next_envelope_version(conn, user_id, envelope_id, row.version)
    if removed:
        conn.execute(
            text(
                "UPDATE assay.envelope_type_reasons SET version_to = :new "
                "WHERE envelope_type_id = :id AND version_to IS NULL AND reason = ANY(:reasons)"
            ),
            {"id": envelope_id, "new": version, "reasons": list(removed)},
        )
    for reason in added:
        conn.execute(
            text(
                "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
                "version_from) VALUES (:tenant, :id, :reason, :new)"
            ),
            {"tenant": tenant_id, "id": envelope_id, "reason": reason, "new": version},
        )
    return ReasonsSaved(version=version, added=added, removed=removed)


# --- A document's envelope type -----------------------------------------------------------------


@dataclass(frozen=True)
class Assigned:
    """A document's envelope type before and after, each with the version the type then had
    (the version is the type's current one at that moment)."""

    before: uuid.UUID | None
    before_version: int | None
    after: uuid.UUID | None
    after_version: int | None
    origin: str

    @property
    def changed(self) -> bool:
        return self.before != self.after

    def as_detail(self) -> dict[str, Any]:
        """For an audit row: IDs, versions and a code from a fixed list."""

        def side(type_id: uuid.UUID | None, version: int | None) -> dict[str, Any]:
            return {
                "envelope_type_id": str(type_id) if type_id is not None else None,
                "version": version,
            }

        return {
            "before": side(self.before, self.before_version),
            "after": side(self.after, self.after_version),
            "origin": self.origin,
        }


def _active_envelope(conn: Connection, envelope_id: uuid.UUID) -> Row[Any]:
    row = conn.execute(
        text("SELECT id, status, version FROM assay.envelope_types WHERE id = :id"),
        {"id": envelope_id},
    ).one_or_none()
    if row is None:
        raise Refused("envelope_type_not_found", missing=True)
    if row.status != "active":
        raise Refused("envelope_type_retired")
    return row


def assign(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    document_id: uuid.UUID,
    envelope_id: uuid.UUID | None,
    origin: str = ASSIGNED,
) -> Assigned:
    """Give a document an envelope type, or take its type away (`envelope_id` none). A type
    a person gave is recorded as an example, which is never changed afterwards: what the
    document's type is now is `document_envelopes` alone."""
    doc = conn.execute(
        text("SELECT id, attempt FROM assay.documents WHERE id = :id"), {"id": document_id}
    ).one_or_none()
    if doc is None:
        raise Refused("document_not_found", missing=True)
    after = _active_envelope(conn, envelope_id) if envelope_id is not None else None
    origin = CLEARED if after is None else origin
    before = conn.execute(
        text(
            "SELECT a.envelope_type_id, e.version FROM assay.document_envelopes a "
            "LEFT JOIN assay.envelope_types e ON e.tenant_id = a.tenant_id "
            "AND e.id = a.envelope_type_id WHERE a.document_id = :id FOR UPDATE OF a"
        ),
        {"id": document_id},
    ).one_or_none()
    result = Assigned(
        before=before.envelope_type_id if before is not None else None,
        before_version=before.version if before is not None else None,
        after=after.id if after is not None else None,
        after_version=after.version if after is not None else None,
        origin=origin,
    )
    params = {
        "tenant": tenant_id,
        "doc": document_id,
        "type": result.after,
        "origin": origin,
        "user": user_id,
    }
    if before is None:
        conn.execute(
            text(
                "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, "
                "origin, assigned_by) VALUES (:tenant, :doc, :type, :origin, :user)"
            ),
            params,
        )
    elif result.changed:
        conn.execute(
            text(
                "UPDATE assay.document_envelopes SET envelope_type_id = :type, origin = :origin, "
                "assigned_by = :user, assigned_at = now() WHERE document_id = :doc"
            ),
            params,
        )
    if result.after is not None and result.changed:
        conn.execute(
            text(
                "INSERT INTO assay.envelope_type_examples (tenant_id, envelope_type_id, "
                "document_id, attempt, origin, added_by) VALUES (:tenant, :type, :doc, "
                ":attempt, :origin, :user)"
            ),
            {**params, "attempt": doc.attempt},
        )
    return result


def assigned(conn: Connection, document_id: uuid.UUID) -> Row[Any] | None:
    """The document's row: its envelope type (or none), how it came to have it, who and when."""
    return conn.execute(
        text(
            "SELECT a.envelope_type_id, a.origin, a.assigned_at, u.email AS assigned_by "
            "FROM assay.document_envelopes a LEFT JOIN assay.users u "
            "ON u.tenant_id = a.tenant_id AND u.id = a.assigned_by WHERE a.document_id = :id"
        ),
        {"id": document_id},
    ).one_or_none()


# --- A batch's envelope type --------------------------------------------------------------------


def batch_type(conn: Connection, batch_id: uuid.UUID) -> uuid.UUID | None:
    chosen: uuid.UUID | None = conn.execute(
        text("SELECT envelope_type_id FROM assay.batches WHERE id = :id"), {"id": batch_id}
    ).scalar_one_or_none()
    return chosen


def choose_for_batch(
    conn: Connection,
    batch_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    envelope_id: uuid.UUID | None,
) -> tuple[uuid.UUID | None, list[tuple[uuid.UUID, Assigned]]]:
    """Choose an envelope type for an open batch, or none. The batch's documents take it:
    those already in it now, the rest as they are registered. A type an admin gave one
    document by hand is left as it is. The caller holds the batch's lock."""
    before = batch_type(conn, batch_id)
    if envelope_id is not None:
        _active_envelope(conn, envelope_id)
    if before == envelope_id:
        return before, []
    conn.execute(
        text("UPDATE assay.batches SET envelope_type_id = :type WHERE id = :id"),
        {"id": batch_id, "type": envelope_id},
    )
    rows = conn.execute(
        text(
            "SELECT d.id, a.origin FROM assay.documents d LEFT JOIN assay.document_envelopes a "
            "ON a.tenant_id = d.tenant_id AND a.document_id = d.id "
            "WHERE d.batch_id = :batch AND d.status = 'uploaded' ORDER BY d.id"
        ),
        {"batch": batch_id},
    ).all()
    changed = []
    for row in rows:
        if row.origin is not None and row.origin != UPLOAD:
            continue
        if row.origin is None and envelope_id is None:
            continue
        result = assign(
            conn,
            tenant_id=tenant_id,
            user_id=user_id,
            document_id=row.id,
            envelope_id=envelope_id,
            origin=UPLOAD,
        )
        if result.changed:
            changed.append((row.id, result))
    return before, changed


def assign_at_upload(
    conn: Connection,
    batch_id: uuid.UUID,
    document_ids: Sequence[uuid.UUID],
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
) -> list[tuple[uuid.UUID, Assigned]]:
    """New documents of a batch take the batch's envelope type, if it has one that is still
    active. A type retired since it was chosen gives them none."""
    chosen = batch_type(conn, batch_id)
    if chosen is None or not document_ids:
        return []
    active = conn.execute(
        text("SELECT 1 FROM assay.envelope_types WHERE id = :id AND status = 'active'"),
        {"id": chosen},
    ).first()
    if active is None:
        return []
    return [
        (
            document_id,
            assign(
                conn,
                tenant_id=tenant_id,
                user_id=user_id,
                document_id=document_id,
                envelope_id=chosen,
                origin=UPLOAD,
            ),
        )
        for document_id in document_ids
    ]
