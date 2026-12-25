"""Contract Analysis: the models a tenant allows, an analysis, its documents and its findings

Owner, 2026-12-25. A person chooses several documents of one applicant and a model, and
gets a commentary on where the documents disagree or raise a concern. Findings only.

1. **`tenant_analysis_models`**: the models a tenant allows for Contract Analysis, one or
   more, with one default; a tenant admin sets them. While a row is `allowed` it references
   the model's `selectable_id` (0028), so that an allowed model is an active one and **a
   model any tenant allows cannot be retired**: the database refuses it, for every role, as
   it does for the two selections. A model a tenant no longer allows keeps its row with
   `allowed` false and no such reference: nothing is deleted. At most one default a tenant
   (a partial unique index). A tenant with no allowed row has made no choice yet.
2. **`analyses`**: one row an analysis: who asked, when, the model, how many documents and
   pages, how many findings (code's and the model's), why findings of the model's were not
   shown (a fixed reason to a count), the check's version, the key of its record in the
   tenant's bucket, and how it ended. **Counts, IDs and codes only.**
3. **`analysis_documents`**: the documents an analysis read, each by its place in the
   analysis's own list and the attempt that was its content.
4. **`analysis_findings`**: one row a finding. **A fixed code for the kind of finding, what
   it concerns, which check made it, evidence as codes and numbers, and the check's
   version. No word of a document, no value, no quote and no sentence**: those are in the
   tenant's bucket only.
5. **`ai_usage`**: the job `analysis`, and `analysis_id`, which a row of that job must
   carry and no other row may. **No foreign key** (the analysis API spec, 8b.10, for a
   case): a usage row is a cost record and stays. `platform.ai_usage_totals_v` (0027)
   sums by job, so Billing shows the new job with no change to the view.

**New grants and read paths** (each stated to the owner with the change):
- `app_tenant`: SELECT and INSERT on the four tables, its own tenant's rows; UPDATE on
  three columns of `tenant_analysis_models` (`allowed`, `is_default`, `selectable_id`) and
  `updated_at`. No DELETE, and no UPDATE on the other three: an analysis, its documents
  and its findings are written once.
- `app_tenant` reads and writes `ai_usage.analysis_id` by the table-level grant it holds.
  `app_worker`'s INSERT on that table is by column and gains none.
- No master role, no lookup role and no view in schema `platform` has any of the four
  tables or the new column. A master role sees an analysis only as calls, tokens and cost
  under the job `analysis` in the usage totals.

Additive, and safe for the code already running: the code before it names none of this.
**The code that comes with it does**: until this revision is in, the Contract Analysis
routes fail. Nothing else changes: no existing route names a new table or column.

A downgrade drops the four tables and the column and puts the job check back. The database
refuses it while a usage row of the job `analysis` exists.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-25 16:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"

ALLOWED = "tenant_analysis_models"
ANALYSES = "analyses"
DOCUMENTS = "analysis_documents"
FINDINGS = "analysis_findings"
TABLES = (ALLOWED, ANALYSES, DOCUMENTS, FINDINGS)

USAGE_JOBS_0016 = "job IN ('ingest', 'query', 'embed')"
USAGE_JOBS = "job IN ('ingest', 'query', 'embed', 'analysis')"
USAGE_ANALYSIS = (
    "(job = 'analysis') = (analysis_id IS NOT NULL) AND (analysis_id IS NULL OR "
    "(document_id IS NULL AND chat_audit_id IS NULL))"
)
CODES = (
    "name_differs",
    "employer_differs",
    "income_differs",
    "amount_differs",
    "birth_date_differs",
    "date_differs",
    "address_differs",
    "identifier_differs",
    "statement_contradicted",
    "figures_do_not_add_up",
    "dates_out_of_order",
    "document_expired",
    "content_missing",
    "other_concern",
)
SUBJECTS = (
    "applicant_name",
    "employer",
    "income",
    "pay",
    "loan_amount",
    "amount",
    "birth_date",
    "date",
    "address",
    "identity_document",
    "identifier",
    "other",
)


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _tenant_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id"], ["assay.tenants.id"], name=op.f(f"fk_{table}_tenant_id_tenants")
    )


def _child_of(table: str, parent: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column],
        [f"assay.{parent}.tenant_id", f"assay.{parent}.id"],
        name=op.f(f"fk_{table}_tenant_id_{column}_{parent}"),
    )


def _now() -> sa.Column[Any]:
    return sa.Column(
        "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    # 1. The models a tenant allows.
    op.create_table(
        ALLOWED,
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("model_id", sa.UUID(), nullable=False),
        sa.Column("selectable_id", sa.UUID(), nullable=True),
        sa.Column("allowed", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _now(),
        sa.CheckConstraint(
            "(allowed AND selectable_id IS NOT NULL AND selectable_id = model_id) OR "
            "(NOT allowed AND selectable_id IS NULL AND NOT is_default)",
            name=op.f("ck_tenant_analysis_models_allowed_is_selectable"),
        ),
        _tenant_fk(ALLOWED),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["assay.ai_models.id"],
            name=op.f("fk_tenant_analysis_models_model_id_ai_models"),
        ),
        sa.ForeignKeyConstraint(
            ["selectable_id"],
            ["assay.ai_models.selectable_id"],
            name="fk_tenant_analysis_models_selectable",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "model_id", name=op.f("pk_tenant_analysis_models")),
        schema="assay",
    )
    op.create_index(
        "uq_tenant_analysis_models_default",
        ALLOWED,
        ["tenant_id"],
        unique=True,
        schema="assay",
        postgresql_where=sa.text("is_default"),
    )

    # 2. An analysis.
    op.create_table(
        ANALYSES,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("model_id", sa.UUID(), nullable=False),
        sa.Column("documents", sa.Integer(), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("findings", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("findings_code", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("findings_model", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "dropped", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("checks_run", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("check_version", sa.Integer(), nullable=False),
        sa.Column("model_answered", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("result_key", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            _one_of("status", ("complete", "failed")), name=op.f("ck_analyses_status")
        ),
        sa.CheckConstraint(
            "documents BETWEEN 1 AND 12 AND pages >= 0", name=op.f("ck_analyses_size")
        ),
        sa.CheckConstraint(
            "findings >= 0 AND findings_code >= 0 AND findings_model >= 0 "
            "AND findings = findings_code + findings_model AND checks_run >= 0 "
            "AND check_version >= 1 AND (duration_ms IS NULL OR duration_ms >= 0)",
            name=op.f("ck_analyses_counts"),
        ),
        sa.CheckConstraint("jsonb_typeof(dropped) = 'object'", name=op.f("ck_analyses_dropped")),
        sa.CheckConstraint(
            "(status = 'complete' AND result_key IS NOT NULL AND error_code IS NULL) OR "
            "(status = 'failed' AND error_code IS NOT NULL AND error_code ~ '^[a-z_]{1,40}$')",
            name=op.f("ck_analyses_outcome"),
        ),
        _tenant_fk(ANALYSES),
        _child_of(ANALYSES, "users", "requested_by"),
        sa.ForeignKeyConstraint(
            ["model_id"], ["assay.ai_models.id"], name=op.f("fk_analyses_model_id_ai_models")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyses")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_analyses_tenant_id_id")),
        schema="assay",
    )
    op.create_index(op.f("ix_analyses_tenant_id"), ANALYSES, ["tenant_id"], schema="assay")
    op.create_index(
        "ix_analyses_tenant_id_requested_at",
        ANALYSES,
        ["tenant_id", "requested_at"],
        schema="assay",
    )

    # 3. Its documents.
    op.create_table(
        DOCUMENTS,
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("analysis_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "seq BETWEEN 1 AND 12 AND attempt >= 1", name=op.f("ck_analysis_documents_place")
        ),
        _tenant_fk(DOCUMENTS),
        _child_of(DOCUMENTS, ANALYSES, "analysis_id"),
        _child_of(DOCUMENTS, "documents", "document_id"),
        sa.PrimaryKeyConstraint(
            "tenant_id", "analysis_id", "seq", name=op.f("pk_analysis_documents")
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "analysis_id",
            "document_id",
            name=op.f("uq_analysis_documents_tenant_id_analysis_id_document_id"),
        ),
        schema="assay",
    )

    # 4. Its findings.
    op.create_table(
        FINDINGS,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("analysis_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=False),
        sa.Column("check_version", sa.Integer(), nullable=False),
        sa.CheckConstraint(_one_of("code", CODES), name=op.f("ck_analysis_findings_code")),
        sa.CheckConstraint(_one_of("subject", SUBJECTS), name=op.f("ck_analysis_findings_subject")),
        sa.CheckConstraint(
            _one_of("kind", ("conflict", "concern")), name=op.f("ck_analysis_findings_kind")
        ),
        sa.CheckConstraint(
            _one_of("source", ("code", "model")), name=op.f("ck_analysis_findings_source")
        ),
        sa.CheckConstraint(
            "seq >= 1 AND check_version >= 1", name=op.f("ck_analysis_findings_place")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(evidence) = 'object'", name=op.f("ck_analysis_findings_evidence")
        ),
        _tenant_fk(FINDINGS),
        _child_of(FINDINGS, ANALYSES, "analysis_id"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_findings")),
        sa.UniqueConstraint(
            "tenant_id",
            "analysis_id",
            "seq",
            name=op.f("uq_analysis_findings_tenant_id_analysis_id_seq"),
        ),
        schema="assay",
    )
    op.create_index(op.f("ix_analysis_findings_tenant_id"), FINDINGS, ["tenant_id"], schema="assay")

    for table in TABLES:
        op.execute(f"ALTER TABLE assay.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE assay.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {TENANT_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
        )
        op.execute(f"GRANT SELECT, INSERT ON assay.{table} TO {TENANT}")
    op.execute(
        f"GRANT UPDATE (allowed, is_default, selectable_id, updated_at) "
        f"ON assay.{ALLOWED} TO {TENANT}"
    )

    # 5. The usage job and its analysis.
    op.add_column("ai_usage", sa.Column("analysis_id", sa.UUID(), nullable=True), schema="assay")
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS, schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_usage_analysis"), "ai_usage", USAGE_ANALYSIS, schema="assay"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_ai_usage_analysis"), "ai_usage", schema="assay", type_="check")
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS_0016, schema="assay")
    op.drop_column("ai_usage", "analysis_id", schema="assay")
    for table in (FINDINGS, DOCUMENTS, ANALYSES, ALLOWED):
        op.drop_table(table, schema="assay")
