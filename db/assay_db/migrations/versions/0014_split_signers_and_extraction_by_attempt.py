"""Stage 3's tables by attempt, the worker's model, and what the worker may write for steps
6 to 8 (build step 6, second half, stage 3a).

Stage 3a is plumbing: no step writes these tables yet, and no tenant content goes to a
model. The plan and the permissions (P6 to P11) were approved by the owner on 2026-11-28 and
2026-11-29.

1. **By attempt.** `document_parts`, `signature_check`, `signing_events` and
   `extracted_fields` get `attempt`, as `pages` did in 0012. Rows are read through
   `documents.content_attempt`; nothing is deleted on reprocessing. (`signers` has had one
   since 0011. For source `audit_trail` it is the content's attempt.)
2. **A field belongs to a document.** `extracted_fields.document_id`, so that a field can be
   bound to the worker's one document. A field's part must be a part of the same document and
   attempt (a foreign key over all four columns), and a signing event's signer likewise.
3. **What a field says about itself** (the plan's grounding check, text-layer flag and
   sensitive fields): `grounded` (its quote was found on its page and confirms it),
   `text_layer_match` (`same` or `absent`: whether the quote is also in the page's text
   layer) and `masked` (the row holds the last four characters only; the whole value is in
   the tenant's fields object).
4. **The signature check's result**, as the four lines the panel may show: `none`,
   `not_modified`, `modified`, `unchecked`, with the number of signatures found. `intact`
   stays: true for `not_modified`, false for `modified`, empty otherwise. One row per attempt.
5. **`documents.fields_version_id`**: the S3 version of `derived/fields/{doc}.json` that
   `content_attempt` stands for, as `text_version_id` is for the text object.
6. **`ai_usage.step`**: which step made the call.
7. **`pipeline.worker_model()`** (P8, P9), owned by `pipeline_lookup` like its siblings: for
   the live grant the session presented, the tenant's selected ingest model: its catalog ID,
   its inference profile and its two prices. No row unless the model is selected
   (`tenants.extraction_model`), available to the tenant for `ingest` (`tenant_models`),
   active and an ingest model (`ai_models`). There is no fallback model. `app_worker` still
   reads no catalog table. For it, `pipeline_lookup` reads `tenants.extraction_model`, three
   columns of `tenant_models` (with a read policy, as on every tenant table its functions
   read) and six columns of `ai_models`.
8. **What `app_worker` may write** (P6, P7, P10):
   - INSERT, by column, on `document_parts`, `extracted_fields`, `signing_events`,
     `signature_check` and `signers`, each with a policy that admits only its bound tenant,
     document and attempt. A signer row must have source `audit_trail`: companion signers are
     the companion step's. It can read none of the five, so it makes each row's ID itself.
   - INSERT on `ai_usage.model_id` and `ai_usage.step`. A restrictive policy holds a Bedrock
     row to the tenant's selected ingest model (`worker_model()`), job `ingest`, with its
     operation and step named. A policy check that is NULL refuses, so a tenant with no
     usable model can record no Bedrock row.
   - SELECT and UPDATE on `documents.fields_version_id`. The guard of 0012 now covers it:
     when `app_worker` sets any of the three pointer columns, `content_attempt` must be the
     attempt of its live grant, the text version must not be empty, and the fields version
     must not be an empty string.
   - EXECUTE on `pipeline.worker_model()`.
9. **The master view counts current parts only** (P11). `platform.platform_ingestion_v`'s
   `part_count` counts the parts of the document's current content
   (`p.attempt = d.content_attempt`). For it, `platform_view_owner` reads
   `documents.content_attempt` and `document_parts.attempt`. Same columns, same owner, same
   one SELECT grant.

No new role and no new table. `app_tenant` already has table-level SELECT, INSERT and UPDATE
on every table touched, which cover the new columns.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-29 14:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
OWNER = "pipeline_lookup"
WORKER = "app_worker"
VIEW_OWNER = "platform_view_owner"

BY_ATTEMPT = ("document_parts", "signature_check", "signing_events", "extracted_fields")
# (parent, child, the child's column, the foreign key's name): the child's row must point at
# a parent row of its own document and attempt. Named here: the convention's names would be
# longer than PostgreSQL keeps.
SAME_DOCUMENT = (
    ("document_parts", "extracted_fields", "part_id", "fk_extracted_fields_part_of_same_attempt"),
    ("signers", "signing_events", "signer_id", "fk_signing_events_signer_of_same_attempt"),
)

SIGNATURE_RESULTS = "result IN ('none', 'not_modified', 'modified', 'unchecked')"
# `intact` says the same thing as `result`, for the two results that have an answer.
SIGNATURE_SHAPE = (
    "(result = 'not_modified' AND intact IS TRUE) OR "
    "(result = 'modified' AND intact IS FALSE) OR "
    "(result IN ('none', 'unchecked') AND intact IS NULL)"
)
TEXT_LAYER_MATCH = "text_layer_match IS NULL OR text_layer_match IN ('same', 'absent')"
USAGE_STEP = "step IS NULL OR step ~ '^[a-z_]{1,32}$'"

# The same live-grant lookup as bound_tenant() and its siblings.
WORKER_MODEL = """
CREATE FUNCTION pipeline.worker_model()
RETURNS TABLE (model_id uuid, profile_id text, price_in numeric, price_out numeric)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT m.id, m.profile_id, m.price_in, m.price_out
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    JOIN assay.tenants t ON t.id = g.tenant_id
    JOIN assay.ai_models m ON m.id = t.extraction_model
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt
      AND m.status = 'active'
      AND 'ingest' = ANY (m.jobs)
      AND EXISTS (
          SELECT 1 FROM assay.tenant_models tm
          WHERE tm.tenant_id = g.tenant_id AND tm.model_id = m.id AND tm.job = 'ingest'
      )
$$
"""
FUNCTION = "pipeline.worker_model()"

# What worker_model() reads beyond pipeline_lookup's grants so far (P9).
LOOKUP_COLUMNS = {
    "tenants": "extraction_model",
    "tenant_models": "tenant_id, model_id, job",
    "ai_models": "id, profile_id, price_in, price_out, jobs, status",
}
LOOKUP_POLICY = "pipeline_lookup_read"

# app_worker: insert-only, by column, and only for its bound tenant, document and attempt.
# It reads none of these tables, so `RETURNING id` is not open to it: it makes the IDs of the
# rows other rows point at (a part, a signer) itself.
WORKER_INSERT = {
    "document_parts": (
        "id, tenant_id, document_id, attempt, start_page, end_page, form_type, method, confidence"
    ),
    "extracted_fields": (
        "tenant_id, document_id, attempt, part_id, field, value, page_no, confidence, "
        "schema_version, model_version, grounded, text_layer_match, masked"
    ),
    "signing_events": (
        "tenant_id, document_id, attempt, signer_id, event, occurred_at, ip_address, auth_method"
    ),
    "signature_check": "tenant_id, document_id, attempt, intact, envelope_id, result, signatures",
    "signers": (
        "id, tenant_id, document_id, attempt, name, email, phone, location, signed_at, source"
    ),
}
BOUND = (
    "tenant_id = (SELECT pipeline.bound_tenant()) "
    "AND document_id = (SELECT pipeline.bound_document()) "
    "AND attempt = (SELECT pipeline.bound_attempt())"
)
# Companion signers are the companion step's rows, read through companion_attempt: the
# worker's are the audit trail's only.
WORKER_CHECK = {"signers": f"{BOUND} AND source = 'audit_trail'"}
POLICY = "app_worker_bound_insert"

USAGE_COLUMNS = "model_id, step"
USAGE_POLICY = "app_worker_model_rows"
# Restrictive: it narrows what 0012's policy admits. Each value is required outright, and a
# check that comes out NULL refuses the row (no usable model: no Bedrock row).
USAGE_CHECK = (
    "service = 'textract' OR ("
    "service = 'bedrock' AND job = 'ingest' AND operation IS NOT NULL AND step IS NOT NULL "
    "AND model_id IS NOT NULL "
    "AND model_id = (SELECT m.model_id FROM pipeline.worker_model() m))"
)

POINTER = "fields_version_id"
GUARD_FUNCTION = "assay.worker_content_pointer_guard()"
GUARD_TRIGGER = "worker_content_pointer_guard"
GUARDED_0012 = "content_attempt, text_version_id"
GUARDED = f"{GUARDED_0012}, {POINTER}"
GUARD_0012 = f"""
CREATE OR REPLACE FUNCTION assay.worker_content_pointer_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF current_user = '{WORKER}' THEN
        IF NEW.content_attempt IS DISTINCT FROM pipeline.bound_attempt()
           OR NEW.text_version_id IS NULL OR NEW.text_version_id = ''
        THEN
            RAISE EXCEPTION 'the content pointer may only be set for the bound attempt'
                USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""
GUARD = GUARD_0012.replace(
    "OR NEW.text_version_id IS NULL OR NEW.text_version_id = ''",
    "OR NEW.text_version_id IS NULL OR NEW.text_version_id = ''\n"
    "           OR NEW.fields_version_id = ''",
)
if GUARD == GUARD_0012:
    raise RuntimeError("the guard of 0012 no longer reads as this revision expects")

VIEW_COLUMNS = {"documents": "content_attempt", "document_parts": "attempt"}
# The view of 0001, word for word.
VIEW_0001 = """
CREATE OR REPLACE VIEW platform.platform_ingestion_v WITH (security_barrier = true) AS
SELECT
    d.id AS document_id,
    d.tenant_id,
    t.name AS tenant_name,
    d.batch_id,
    d.status,
    d.error_code,
    d.page_count,
    d.size_bytes,
    d.has_companion,
    (
        SELECT count(*)
        FROM assay.document_parts p
        WHERE p.tenant_id = d.tenant_id AND p.document_id = d.id
    ) AS part_count,
    d.received_at,
    d.completed_at
FROM assay.documents d
JOIN assay.tenants t ON t.id = d.tenant_id
"""
# The same view, counting the parts of the document's current content only.
VIEW_0014 = VIEW_0001.replace(
    "WHERE p.tenant_id = d.tenant_id AND p.document_id = d.id\n",
    "WHERE p.tenant_id = d.tenant_id AND p.document_id = d.id\n"
    "          AND p.attempt = d.content_attempt\n",
)
if VIEW_0014 == VIEW_0001:
    raise RuntimeError("the view of 0001 no longer reads as this revision expects")


def _replace_view(view: str) -> None:
    """In place, as its owner: the columns do not change, so the owner and the one SELECT
    grant stay as they are. `migrator` holds SET, not INHERIT, on the owner."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute(view)
    op.execute("RESET ROLE")


def _guard(function: str, columns: str) -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {GUARD_TRIGGER} ON assay.documents")
    op.execute(function)
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FUNCTION} FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER {GUARD_TRIGGER} BEFORE UPDATE OF {columns} ON assay.documents "
        f"FOR EACH ROW EXECUTE FUNCTION {GUARD_FUNCTION}"
    )


def upgrade() -> None:
    # 1. By attempt.
    for table in BY_ATTEMPT:
        op.add_column(
            table,
            sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
            schema="assay",
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_attempt"), table, "attempt >= 1", schema="assay"
        )

    # 2. A field belongs to a document; a field's part and an event's signer are its own
    #    document's and attempt's.
    op.add_column(
        "extracted_fields", sa.Column("document_id", sa.UUID(), nullable=False), schema="assay"
    )
    op.create_foreign_key(
        op.f("fk_extracted_fields_tenant_id_document_id_documents"),
        "extracted_fields",
        "documents",
        ["tenant_id", "document_id"],
        ["tenant_id", "id"],
        source_schema="assay",
        referent_schema="assay",
    )
    op.create_index(
        "ix_extracted_fields_tenant_id_document_id",
        "extracted_fields",
        ["tenant_id", "document_id"],
        unique=False,
        schema="assay",
    )
    for parent, child, column, name in SAME_DOCUMENT:
        op.create_unique_constraint(
            op.f(f"uq_{parent}_tenant_id_document_id_attempt_id"),
            parent,
            ["tenant_id", "document_id", "attempt", "id"],
            schema="assay",
        )
        op.create_foreign_key(
            op.f(name),
            child,
            parent,
            ["tenant_id", "document_id", "attempt", column],
            ["tenant_id", "document_id", "attempt", "id"],
            source_schema="assay",
            referent_schema="assay",
        )

    # 3. What a field says about itself.
    op.add_column(
        "extracted_fields", sa.Column("grounded", sa.Boolean(), nullable=True), schema="assay"
    )
    op.add_column(
        "extracted_fields", sa.Column("text_layer_match", sa.Text(), nullable=True), schema="assay"
    )
    op.add_column(
        "extracted_fields",
        sa.Column("masked", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_extracted_fields_text_layer_match"),
        "extracted_fields",
        TEXT_LAYER_MATCH,
        schema="assay",
    )

    # 4. The signature check's result.
    op.add_column("signature_check", sa.Column("result", sa.Text(), nullable=False), schema="assay")
    op.add_column(
        "signature_check",
        sa.Column("signatures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_signature_check_result"), "signature_check", SIGNATURE_RESULTS, schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_signature_check_result_shape"), "signature_check", SIGNATURE_SHAPE, schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_signature_check_signatures"), "signature_check", "signatures >= 0", schema="assay"
    )
    op.create_unique_constraint(
        op.f("uq_signature_check_tenant_id_document_id_attempt"),
        "signature_check",
        ["tenant_id", "document_id", "attempt"],
        schema="assay",
    )

    # 5. The fields object's version.
    op.add_column("documents", sa.Column(POINTER, sa.Text(), nullable=True), schema="assay")

    # 6. Which step made an AI call.
    op.add_column("ai_usage", sa.Column("step", sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(op.f("ck_ai_usage_step"), "ai_usage", USAGE_STEP, schema="assay")

    # 7. The worker's model.
    for table, columns in LOOKUP_COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON assay.{table} TO {OWNER}")
    op.execute(
        f"CREATE POLICY {LOOKUP_POLICY} ON assay.tenant_models AS PERMISSIVE FOR SELECT "
        f"TO {OWNER} USING (true)"
    )
    op.execute(WORKER_MODEL)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")

    # 8. What app_worker may write.
    for table, columns in WORKER_INSERT.items():
        op.execute(f"GRANT INSERT ({columns}) ON assay.{table} TO {WORKER}")
        op.execute(
            f"CREATE POLICY {POLICY} ON assay.{table} AS PERMISSIVE FOR INSERT TO {WORKER} "
            f"WITH CHECK ({WORKER_CHECK.get(table, BOUND)})"
        )
    op.execute(f"GRANT INSERT ({USAGE_COLUMNS}) ON assay.ai_usage TO {WORKER}")
    op.execute(
        f"CREATE POLICY {USAGE_POLICY} ON assay.ai_usage AS RESTRICTIVE FOR INSERT TO {WORKER} "
        f"WITH CHECK ({USAGE_CHECK})"
    )
    op.execute(f"GRANT SELECT ({POINTER}), UPDATE ({POINTER}) ON assay.documents TO {WORKER}")
    _guard(GUARD, GUARDED)

    # 9. The master view counts current parts only.
    for table, columns in VIEW_COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON assay.{table} TO {VIEW_OWNER}")
    _replace_view(VIEW_0014)


def downgrade() -> None:
    # `migrator` sees no rows (forced row-level security), so nothing is deleted here: rows
    # written since stay, without the columns this revision added.
    _replace_view(VIEW_0001)
    for table, columns in VIEW_COLUMNS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON assay.{table} FROM {VIEW_OWNER}")  # noqa: S608  # nosec B608

    _guard(GUARD_0012, GUARDED_0012)
    op.execute(f"REVOKE SELECT ({POINTER}), UPDATE ({POINTER}) ON assay.documents FROM {WORKER}")  # noqa: S608  # nosec B608
    op.execute(f"DROP POLICY IF EXISTS {USAGE_POLICY} ON assay.ai_usage")
    op.execute(f"REVOKE INSERT ({USAGE_COLUMNS}) ON assay.ai_usage FROM {WORKER}")  # nosec B608
    for table, columns in WORKER_INSERT.items():
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON assay.{table}")
        op.execute(f"REVOKE INSERT ({columns}) ON assay.{table} FROM {WORKER}")  # nosec B608

    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")
    op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.tenant_models")
    for table, columns in LOOKUP_COLUMNS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON assay.{table} FROM {OWNER}")  # noqa: S608  # nosec B608

    op.drop_constraint(op.f("ck_ai_usage_step"), "ai_usage", schema="assay", type_="check")
    op.drop_column("ai_usage", "step", schema="assay")

    op.drop_column("documents", POINTER, schema="assay")

    op.drop_constraint(
        op.f("uq_signature_check_tenant_id_document_id_attempt"),
        "signature_check",
        schema="assay",
        type_="unique",
    )
    for name in ("signatures", "result_shape", "result"):
        op.drop_constraint(
            op.f(f"ck_signature_check_{name}"), "signature_check", schema="assay", type_="check"
        )
    op.drop_column("signature_check", "signatures", schema="assay")
    op.drop_column("signature_check", "result", schema="assay")

    op.drop_constraint(
        op.f("ck_extracted_fields_text_layer_match"),
        "extracted_fields",
        schema="assay",
        type_="check",
    )
    for name in ("masked", "text_layer_match", "grounded"):
        op.drop_column("extracted_fields", name, schema="assay")

    for parent, child, _column, name in reversed(SAME_DOCUMENT):
        op.drop_constraint(
            op.f(name),
            child,
            schema="assay",
            type_="foreignkey",
        )
        op.drop_constraint(
            op.f(f"uq_{parent}_tenant_id_document_id_attempt_id"),
            parent,
            schema="assay",
            type_="unique",
        )
    op.drop_index(
        "ix_extracted_fields_tenant_id_document_id", table_name="extracted_fields", schema="assay"
    )
    op.drop_constraint(
        op.f("fk_extracted_fields_tenant_id_document_id_documents"),
        "extracted_fields",
        schema="assay",
        type_="foreignkey",
    )
    op.drop_column("extracted_fields", "document_id", schema="assay")

    for table in reversed(BY_ATTEMPT):
        op.drop_constraint(op.f(f"ck_{table}_attempt"), table, schema="assay", type_="check")
        op.drop_column(table, "attempt", schema="assay")
