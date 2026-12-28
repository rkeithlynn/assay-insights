"""The Envelope summary (owner, 2026-12-27): its model designation, its record and its
retention setting.

**"Summary" means the Envelope summary and nothing else**: what a signer would be shown
before signing, in plain words. It is not Contract Analysis and shares no table with it.

1. **A third job for a tenant, `summary`** (the analysis API spec's third designation,
   owner 2026-12-19), under the rules the ingest and AI query designations have:
   - a catalog model may have the job `summary` (`ck_ai_models_jobs`), and only such a model
     is offered for it;
   - a master admin enables models for a tenant for the job (`tenant_models.job`);
   - a tenant admin selects one of them: `tenants.summary_model`. Like the two other
     selections it carries a second foreign key to `ai_models.selectable_id` (0028), so a
     selection names an active model and **a model a tenant has selected for summaries
     cannot be retired**: the database refuses both, for every role.
   - Every existing tenant has no summary model after this revision (the column is new and
     empty). `seed.py` gives each active business tenant the stack's default one, as it
     gives the other two defaults; until then a tenant can make no summary.

2. **`envelope_summaries`: one row for each summary asked for.** Who asked, when, of which
   document at which attempt, with which model, how it ended, and the summary by numbers
   and fixed codes (`record`: `assay_schemas.summary.SummaryRecord`: how many statements a
   model gave, how many are shown under each topic, why each other one is not shown).
   **No word of a summary and no word of a document is in it.** Insert-only for the
   tenant's role, under forced row-level security. No master role, lookup role or view in
   schema `platform` has it.

3. **`tenants.summary_retention_days`: how long a tenant keeps an Envelope summary**, set
   by its admin. 396 days (13 months) unless the admin chooses fewer; **never under 1 and
   never over 396, for every role**: a check on the table.

4. **`ai_usage`: the job `summary`, and `summary_id`.** A summary's model call names its
   summary and nothing else, as a Contract Analysis call names its analysis. No foreign
   key, as there: a usage row is a cost record and stays whatever becomes of the summary.

Grants (each new):

- `app_tenant`: SELECT and INSERT on `envelope_summaries`, its own tenant's rows; no
  UPDATE, no DELETE. UPDATE of `tenants.summary_model` and `tenants.summary_retention_days`,
  on its own row (the row policy of 0001), as it has for its two other selections and its
  page limit.
- `platform_writer` holds table-level UPDATE on `tenants` since 0001, which covers
  `summary_model`: a master admin's change of what is enabled moves a removed selection in
  the same transaction, as for the two other jobs.
- Nothing for `app_worker`, `tss`, `audit_writer`, `pipeline_lookup`, `platform_reader` or
  `platform_view_owner`. No function, no view.

Additive, and safe for the code already running. A downgrade drops the table and the
columns and puts the three checks back; the database refuses it while a catalog model, a
tenant's list or a usage row still has the job `summary`.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-27 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"

SUMMARIES = "envelope_summaries"

MODEL_JOBS_0016 = "cardinality(jobs) > 0 AND jobs <@ ARRAY['ingest', 'query', 'embed']::text[]"
MODEL_JOBS = (
    "cardinality(jobs) > 0 AND jobs <@ ARRAY['ingest', 'query', 'embed', 'summary']::text[]"
)
TENANT_JOBS_0001 = "job IN ('ingest', 'query')"
TENANT_JOBS = "job IN ('ingest', 'query', 'summary')"
USAGE_JOBS_0033 = "job IN ('ingest', 'query', 'embed', 'analysis')"
USAGE_JOBS = "job IN ('ingest', 'query', 'summary', 'embed', 'analysis')"
USAGE_SUMMARY = (
    "(job = 'summary') = (summary_id IS NOT NULL) AND (summary_id IS NULL OR "
    "(document_id IS NULL AND chat_audit_id IS NULL AND analysis_id IS NULL))"
)

SELECTION = "summary_model"
SELECTABLE_FK = "fk_tenants_summary_model_selectable"
RETENTION = "summary_retention_days"
# Thirteen months, in days: the longest a tenant may keep an Envelope summary.
RETENTION_MOST = 396
RETENTION_CHECK = f"{RETENTION} BETWEEN 1 AND {RETENTION_MOST}"


def upgrade() -> None:
    # 1. The job, and a tenant's selection for it.
    op.drop_constraint(op.f("ck_ai_models_jobs"), "ai_models", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_models_jobs"), "ai_models", MODEL_JOBS, schema="assay")
    op.drop_constraint(op.f("ck_tenant_models_job"), "tenant_models", schema="assay", type_="check")
    op.create_check_constraint(
        op.f("ck_tenant_models_job"), "tenant_models", TENANT_JOBS, schema="assay"
    )
    op.add_column("tenants", sa.Column(SELECTION, sa.UUID(), nullable=True), schema="assay")
    op.create_foreign_key(
        op.f("fk_tenants_summary_model_ai_models"),
        "tenants",
        "ai_models",
        [SELECTION],
        ["id"],
        source_schema="assay",
        referent_schema="assay",
    )
    # Every row's value is empty, so the key's first check has nothing to pass over (0028
    # needed a policy for it: its columns held values).
    op.create_foreign_key(
        SELECTABLE_FK,
        "tenants",
        "ai_models",
        [SELECTION],
        ["selectable_id"],
        source_schema="assay",
        referent_schema="assay",
    )
    op.execute(f"GRANT UPDATE ({SELECTION}) ON assay.tenants TO {TENANT}")

    # 3. How long a tenant keeps a summary.
    op.add_column(
        "tenants",
        sa.Column(
            RETENTION, sa.Integer(), server_default=sa.text(str(RETENTION_MOST)), nullable=False
        ),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_tenants_summary_retention_days"), "tenants", RETENTION_CHECK, schema="assay"
    )
    op.execute(f"GRANT UPDATE ({RETENTION}) ON assay.tenants TO {TENANT}")

    # 2. The record.
    op.create_table(
        SUMMARIES,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("model_id", sa.UUID(), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("statements_given", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("statements_shown", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "record", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("wording_version", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('complete', 'failed')", name=op.f("ck_envelope_summaries_status")
        ),
        sa.CheckConstraint(
            "attempt >= 1 AND pages >= 0 AND statements_given >= 0 AND statements_shown >= 0 "
            "AND statements_shown <= statements_given AND wording_version >= 1 "
            "AND (duration_ms IS NULL OR duration_ms >= 0)",
            name=op.f("ck_envelope_summaries_counts"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(record) = 'object'", name=op.f("ck_envelope_summaries_record")
        ),
        # Complete: at least one statement is shown. Failed: a fixed code says why, and
        # nothing is shown.
        sa.CheckConstraint(
            "(status = 'complete' AND error_code IS NULL AND statements_shown >= 1) OR "
            "(status = 'failed' AND error_code IS NOT NULL AND error_code ~ '^[a-z_]{1,40}$' "
            "AND statements_shown = 0)",
            name=op.f("ck_envelope_summaries_outcome"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["assay.tenants.id"],
            name=op.f("fk_envelope_summaries_tenant_id_tenants"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["assay.documents.tenant_id", "assay.documents.id"],
            name=op.f("fk_envelope_summaries_tenant_id_document_id_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requested_by"],
            ["assay.users.tenant_id", "assay.users.id"],
            name=op.f("fk_envelope_summaries_tenant_id_requested_by_users"),
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["assay.ai_models.id"],
            name=op.f("fk_envelope_summaries_model_id_ai_models"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_envelope_summaries")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_envelope_summaries_tenant_id_id")),
        schema="assay",
    )
    op.create_index(
        op.f("ix_envelope_summaries_tenant_id"), SUMMARIES, ["tenant_id"], schema="assay"
    )
    op.create_index(
        "ix_envelope_summaries_tenant_id_requested_at",
        SUMMARIES,
        ["tenant_id", "requested_at"],
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{SUMMARIES} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{SUMMARIES} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{SUMMARIES} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT, INSERT ON assay.{SUMMARIES} TO {TENANT}")

    # 4. The usage job and its summary.
    op.add_column("ai_usage", sa.Column("summary_id", sa.UUID(), nullable=True), schema="assay")
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS, schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_usage_summary"), "ai_usage", USAGE_SUMMARY, schema="assay"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_ai_usage_summary"), "ai_usage", schema="assay", type_="check")
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS_0033, schema="assay")
    op.drop_column("ai_usage", "summary_id", schema="assay")

    op.execute(f"DROP POLICY {TENANT_POLICY} ON assay.{SUMMARIES}")
    op.drop_table(SUMMARIES, schema="assay")

    op.execute(f"REVOKE UPDATE ({RETENTION}) ON assay.tenants FROM {TENANT}")  # nosec B608
    op.drop_constraint(
        op.f("ck_tenants_summary_retention_days"), "tenants", schema="assay", type_="check"
    )
    op.drop_column("tenants", RETENTION, schema="assay")

    op.execute(f"REVOKE UPDATE ({SELECTION}) ON assay.tenants FROM {TENANT}")  # nosec B608
    op.drop_constraint(SELECTABLE_FK, "tenants", schema="assay", type_="foreignkey")
    op.drop_constraint(
        op.f("fk_tenants_summary_model_ai_models"), "tenants", schema="assay", type_="foreignkey"
    )
    op.drop_column("tenants", SELECTION, schema="assay")
    op.drop_constraint(op.f("ck_tenant_models_job"), "tenant_models", schema="assay", type_="check")
    op.create_check_constraint(
        op.f("ck_tenant_models_job"), "tenant_models", TENANT_JOBS_0001, schema="assay"
    )
    op.drop_constraint(op.f("ck_ai_models_jobs"), "ai_models", schema="assay", type_="check")
    op.create_check_constraint(
        op.f("ck_ai_models_jobs"), "ai_models", MODEL_JOBS_0016, schema="assay"
    )
