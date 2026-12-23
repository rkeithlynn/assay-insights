"""Rows of envelope types for tests (migration 0032), written in one transaction as the
database's version rules require: a type and its first version's row together."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import psycopg

# Children before parents: the order a test deletes in.
TABLES = (
    "envelope_type_examples",
    "document_envelopes",
    "envelope_type_reasons",
    "envelope_type_forms",
    "envelope_type_versions",
    "envelope_types",
    "form_type_fields",
    "form_type_versions",
    "form_types",
    "field_definitions",
    "type_codes",
)


@dataclass(frozen=True)
class Made:
    form: uuid.UUID
    envelope: uuid.UUID
    definitions: tuple[uuid.UUID, ...]


def clear(conn: psycopg.Connection) -> None:
    """Every row of every table, as a superuser."""
    conn.execute("UPDATE assay.batches SET envelope_type_id = NULL")
    for table in TABLES:
        conn.execute(f"DELETE FROM assay.{table}")


def a_definition(
    conn: psycopg.Connection, tenant: uuid.UUID, name: str, kind: str = "text"
) -> uuid.UUID:
    row = conn.execute(
        "INSERT INTO assay.field_definitions (tenant_id, name, kind) VALUES (%s, %s, %s) "
        "RETURNING id",
        (tenant, name, kind),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def a_form(
    conn: psycopg.Connection,
    tenant: uuid.UUID,
    code: str,
    *,
    title: str = "Made-up form",
    status: str = "active",
) -> uuid.UUID:
    """A form at version 1, with its code and its version's row."""
    conn.execute(
        "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (%s, %s, 'form')",
        (tenant, code),
    )
    row = conn.execute(
        "INSERT INTO assay.form_types (tenant_id, code, status) VALUES (%s, %s, %s) RETURNING id",
        (tenant, code, status),
    ).fetchone()
    assert row is not None
    form = uuid.UUID(str(row[0]))
    conn.execute(
        "INSERT INTO assay.form_type_versions (tenant_id, form_type_id, version, title, "
        "title_hints) VALUES (%s, %s, 1, %s, ARRAY['made-up hint'])",
        (tenant, form, title),
    )
    return form


def an_envelope(
    conn: psycopg.Connection,
    tenant: uuid.UUID,
    code: str,
    *,
    title: str = "Made-up packet",
    status: str = "active",
) -> uuid.UUID:
    """An envelope type at version 1, with its code and its version's row."""
    conn.execute(
        "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (%s, %s, 'envelope')",
        (tenant, code),
    )
    row = conn.execute(
        "INSERT INTO assay.envelope_types (tenant_id, code, status) VALUES (%s, %s, %s) "
        "RETURNING id",
        (tenant, code, status),
    ).fetchone()
    assert row is not None
    envelope = uuid.UUID(str(row[0]))
    conn.execute(
        "INSERT INTO assay.envelope_type_versions (tenant_id, envelope_type_id, version, title) "
        "VALUES (%s, %s, 1, %s)",
        (tenant, envelope, title),
    )
    return envelope


def a_type(
    conn: psycopg.Connection,
    tenant: uuid.UUID,
    code: str,
    *,
    required: Sequence[str] = (),
    optional: Sequence[str] = (),
    platform_required: Sequence[str] = (),
    ignore: Sequence[str] = (),
    status: str = "active",
) -> Made:
    """A form with these fields (a definition each, or one of the platform's own), and an
    envelope type of that form that ignores these reasons. All at version 1."""
    form = a_form(conn, tenant, code)
    definitions = []
    position = 0
    for names, is_required in ((required, True), (optional, False)):
        for name in names:
            definition = a_definition(conn, tenant, name)
            definitions.append(definition)
            conn.execute(
                "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, definition_id, "
                "required, position, version_from) VALUES (%s, %s, %s, %s, %s, 1)",
                (tenant, form, definition, is_required, position),
            )
            position += 1
    for name in platform_required:
        conn.execute(
            "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, platform_field, "
            "required, position, version_from) VALUES (%s, %s, %s, true, %s, 1)",
            (tenant, form, name, position),
        )
        position += 1
    envelope = an_envelope(conn, tenant, f"E{code}"[:10], status=status)
    conn.execute(
        "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
        "form_type_id, form_version, version_from) VALUES (%s, %s, 0, %s, 1, 1)",
        (tenant, envelope, form),
    )
    for reason in ignore:
        conn.execute(
            "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
            "version_from) VALUES (%s, %s, %s, 1)",
            (tenant, envelope, reason),
        )
    return Made(form=form, envelope=envelope, definitions=tuple(definitions))


def give(
    conn: psycopg.Connection,
    tenant: uuid.UUID,
    document: uuid.UUID,
    envelope: uuid.UUID,
    origin: str = "assigned",
) -> None:
    conn.execute(
        "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, origin) "
        "VALUES (%s, %s, %s, %s)",
        (tenant, document, envelope, origin),
    )
