"""Document types, the demo slice: four tables and the worker's lookup.

Revision ID: 0026
Revises: 0025

Owner, 2026-12-07 (head 2 of the demo; approved as planned):

1. Four tables, each with `tenant_id` and forced row-level security:
   - `document_types`: a tenant's type, with its code, title and title hints;
   - `document_type_fields`: the fields a type expects, each optional unless required;
   - `document_type_reasons`: the reasons for review a type ignores;
   - `document_type_assignments`: a document's type, as its tenant's admin assigned it.
2. `app_tenant` reads, adds and changes them in its own tenant, **and deletes nothing**: a
   field or an ignored reason is retired, never removed. **A type's code never changes**:
   `code` (and `tenant_id`) is not in its UPDATE grant on `document_types`.
3. **The platform's ceiling in the database**: an ignored reason must be one of the reasons
   a type may ignore (`ck_document_type_reasons_reason`), so no reason on the never list
   (assay_schemas.doctypes.NEVER_IGNORED) can be stored.
4. `pipeline.worker_document_type()`: for a bound worker session, its document's active type,
   the names of its required fields and the reasons it ignores. Nothing for an unbound
   session, an ended grant or a document with no type. Owned by `pipeline_lookup`, like its
   siblings, which reads only the columns it needs (with a read policy on each table);
   EXECUTE for `app_worker`. The worker reads none of the four tables.

No master role and no view in schema `platform` has any of it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
OWNER = "pipeline_lookup"
WORKER = "app_worker"
TENANT = "app_tenant"

IGNORABLE = (
    "signature_unchecked",
    "signing_times_disagree",
    "low_split_confidence",
    "ungrounded_value",
    "value_under_another_label",
    "role_term_differs",
    "value_beside_a_blank",
)
KINDS = ("text", "date", "amount", "number", "code", "percent")

TABLES = (
    "document_types",
    "document_type_fields",
    "document_type_reasons",
    "document_type_assignments",
)
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
LOOKUP_POLICY = "pipeline_lookup_read"
# app_tenant's grants: SELECT, INSERT and UPDATE by column only, and no DELETE (owner,
# 2026-12-07). No code, name, kind, reason, document or tenant is ever changed in place:
# a type's code never; a field or an ignored reason is retired and a new row inserted.
TENANT_GRANTS = {
    "document_types": "SELECT, INSERT, UPDATE (title, title_hints, status, updated_at)",
    "document_type_fields": "SELECT, INSERT, UPDATE (retired_at)",
    "document_type_reasons": "SELECT, INSERT, UPDATE (retired_at)",
    "document_type_assignments": "SELECT, INSERT, UPDATE (type_id, assigned_by, assigned_at)",
}
# What worker_document_type() reads.
LOOKUP_COLUMNS = {
    "document_types": "tenant_id, id, status",
    "document_type_fields": "tenant_id, type_id, name, required, position, retired_at",
    "document_type_reasons": "tenant_id, type_id, reason, retired_at",
    "document_type_assignments": "tenant_id, document_id, type_id",
}

FUNCTION = "pipeline.worker_document_type()"
WORKER_DOCUMENT_TYPE = """
CREATE FUNCTION pipeline.worker_document_type()
RETURNS TABLE (type_id uuid, required_fields text[], ignored_reasons text[])
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT t.id,
           ARRAY(
               SELECT f.name FROM assay.document_type_fields f
               WHERE f.tenant_id = t.tenant_id AND f.type_id = t.id
                 AND f.required AND f.retired_at IS NULL
               ORDER BY f.position, f.name
           ),
           ARRAY(
               SELECT r.reason FROM assay.document_type_reasons r
               WHERE r.tenant_id = t.tenant_id AND r.type_id = t.id AND r.retired_at IS NULL
               ORDER BY r.reason
           )
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    JOIN assay.document_type_assignments a
      ON a.tenant_id = g.tenant_id AND a.document_id = g.document_id
    JOIN assay.document_types t ON t.tenant_id = a.tenant_id AND t.id = a.type_id
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt
      AND t.status = 'active'
$$
"""


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _fk(table: str, column: str, parent: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column],
        [f"assay.{parent}.tenant_id", f"assay.{parent}.id"],
        name=op.f(f"fk_{table}_tenant_id_{column}_{parent}"),
    )


def _tenant() -> list[Any]:
    return [
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
    ]


def _tail(table: str) -> list[Any]:
    return [
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "document_types",
        *_tenant(),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "title_hints",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("code ~ '^[A-Z0-9]{1,10}$'", name=op.f("ck_document_types_code")),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 80", name=op.f("ck_document_types_title")
        ),
        sa.CheckConstraint(
            "cardinality(title_hints) <= 5", name=op.f("ck_document_types_title_hints")
        ),
        sa.CheckConstraint(
            _in("status", ("active", "retired")), name=op.f("ck_document_types_status")
        ),
        _fk("document_types", "created_by", "users"),
        *_tail("document_types"),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_document_types_tenant_id_id")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_document_types_tenant_id_code")),
        schema="assay",
    )
    op.create_table(
        "document_type_fields",
        *_tenant(),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("hint", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 60", name=op.f("ck_document_type_fields_name")
        ),
        sa.CheckConstraint(_in("kind", KINDS), name=op.f("ck_document_type_fields_kind")),
        sa.CheckConstraint(
            "hint IS NULL OR char_length(hint) <= 120", name=op.f("ck_document_type_fields_hint")
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_document_type_fields_position")),
        _fk("document_type_fields", "type_id", "document_types"),
        *_tail("document_type_fields"),
        schema="assay",
    )
    op.create_table(
        "document_type_reasons",
        *_tenant(),
        sa.Column("type_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(_in("reason", IGNORABLE), name=op.f("ck_document_type_reasons_reason")),
        _fk("document_type_reasons", "type_id", "document_types"),
        _fk("document_type_reasons", "created_by", "users"),
        *_tail("document_type_reasons"),
        schema="assay",
    )
    op.create_table(
        "document_type_assignments",
        *_tenant(),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("type_id", sa.UUID(), nullable=True),
        sa.Column("assigned_by", sa.UUID(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        _fk("document_type_assignments", "document_id", "documents"),
        _fk("document_type_assignments", "type_id", "document_types"),
        _fk("document_type_assignments", "assigned_by", "users"),
        *_tail("document_type_assignments"),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            name=op.f("uq_document_type_assignments_tenant_id_document_id"),
        ),
        schema="assay",
    )
    for table in TABLES:
        op.create_index(
            op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False, schema="assay"
        )
        op.execute(f"ALTER TABLE assay.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE assay.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {TENANT_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
        )
        op.execute(f"GRANT {TENANT_GRANTS[table]} ON assay.{table} TO {TENANT}")
        op.execute(f"GRANT SELECT ({LOOKUP_COLUMNS[table]}) ON assay.{table} TO {OWNER}")
        op.execute(
            f"CREATE POLICY {LOOKUP_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {OWNER} USING (true)"
        )

    op.execute(WORKER_DOCUMENT_TYPE)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")


def downgrade() -> None:
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")
    # `migrator` sees no rows (forced row-level security). The tables go with what they hold:
    # a tenant's own definitions, which a tenant admin makes again.
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.{table}")
        op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON assay.{table}")
        op.drop_index(op.f(f"ix_{table}_tenant_id"), table_name=table, schema="assay")
        op.drop_table(table, schema="assay")
