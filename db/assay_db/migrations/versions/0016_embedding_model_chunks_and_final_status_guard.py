"""The embedding model, the `chunks` table, the worker's final status, and the master step
view's count of passages (build step 6, second half, stage 4a).

Stage 4a is plumbing: no tenant content goes to the embedding model, and no step writes a
chunk yet. The owner's decisions of 2026-11-30 are in BUILD_SPEC.md section 14.

1. **The job `embed`.** A catalog model may have it (`ai_models.jobs`), and an AI call may be
   recorded under it (`ai_usage.job`). An embedding model has that job alone
   (`ck_ai_models_embed_alone`). It is the platform's, never a tenant's: `tenant_models.job`
   still admits `ingest` and `query` only, so it can be in no tenant's list and no tenant can
   select it.

2. **`pipeline.worker_embed_model()`** (P6), owned by `pipeline_lookup` like its siblings.
   For the live grant the session presented, the catalog's one active embedding model: its
   catalog ID, the model ID Bedrock knows it by, and its price for a million input tokens.
   No row for a session with no live grant, and no row unless exactly one embedding model is
   active: there is no fallback, and a choice between two would be a guess. `app_worker`
   gains EXECUTE on it and still reads no catalog table. `pipeline_lookup` gains nothing: it
   has read the six columns of `ai_models` this needs since 0014.

3. **`ai_usage` rows for an embedding call** (P7). The restrictive policy that holds a
   worker's Bedrock row to its tenant's selected ingest model (0014) gains a second form: job
   `embed`, step `embed`, an operation, and the catalog's embedding model
   (`worker_embed_model()`). A row of either job that names the other's model is refused, and
   a check that comes out NULL refuses, as before.

4. **`chunks`** (P5; owner's decisions 5 and 6). One row for each chunk of a page's text that
   an attempt embedded: which chunk it is, where on its page it lies, the SHA-256 of its
   text, and which chunking made it. **Numbers and a digest: no text.** A chunk's text is in
   the tenant's vector index, under the tenant's key, and nowhere in the database.
   - Forced row-level security, like every tenant table.
   - `app_worker`: INSERT, by column, for its bound tenant, document and attempt only. It
     cannot read the table.
   - `app_tenant`: SELECT only, of its own tenant's rows. **Nothing but a bound worker
     session writes a chunk row**, because the row is what a search hit is checked against:
     the vector index cannot say who wrote a vector (a worker's vector access is
     tenant-wide), so the row, bound to one document and one attempt, is what can.
   - No master role and no view in schema `platform` has it.

5. **The worker's final status** (N3). A document becomes `ready` or `needs_review` at the
   task's last write (stage 4b). A second guard on `documents` refuses either status from
   `app_worker` unless the content pointer then stands at the attempt of its live grant, with
   its text version and its fields version. So a worker can never mark a document finished
   whose content is another attempt's, or nobody's. The pointer's own guard (0012 to 0015) is
   unchanged. Every other role, and every other status, is left alone.

6. **The master step view** (P8). `platform.ingestion_events_v` gains one integer column at
   the end, `chunks`, for an `embed` event only, and its `model_calls` and `model_retries`
   columns now also show an `embed` event's. Counts only, each shown only if the stored
   value is a plain whole number. A read widening for `platform_reader`.

`pages.search_tsv` is untouched and stays empty (owner's decision 4): no grant on it is
added, and whole page text remains only in tenant-encrypted storage.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-30 22:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
OWNER = "pipeline_lookup"
WORKER = "app_worker"
TENANT = "app_tenant"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

# 1. The job.
MODEL_JOBS_0001 = "cardinality(jobs) > 0 AND jobs <@ ARRAY['ingest', 'query']::text[]"
MODEL_JOBS = "cardinality(jobs) > 0 AND jobs <@ ARRAY['ingest', 'query', 'embed']::text[]"
EMBED_ALONE = "NOT ('embed' = ANY (jobs)) OR cardinality(jobs) = 1"
USAGE_JOBS_0001 = "job IN ('ingest', 'query')"
USAGE_JOBS = "job IN ('ingest', 'query', 'embed')"

# 2. The same live-grant lookup as bound_tenant() and its siblings. One row only when exactly
#    one embedding model is active.
WORKER_EMBED_MODEL = """
CREATE FUNCTION pipeline.worker_embed_model()
RETURNS TABLE (model_id uuid, bedrock_model_id text, price_in numeric)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT m.id, m.profile_id, m.price_in
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    CROSS JOIN assay.ai_models m
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt
      AND m.status = 'active'
      AND 'embed' = ANY (m.jobs)
      AND (
          SELECT count(*) FROM assay.ai_models e
          WHERE e.status = 'active' AND 'embed' = ANY (e.jobs)
      ) = 1
$$
"""
FUNCTION = "pipeline.worker_embed_model()"

# 3. The worker's usage rows. The policy of 0014, word for word, and the one that replaces it.
USAGE_POLICY = "app_worker_model_rows"
USAGE_CHECK_0014 = (
    "service = 'textract' OR ("
    "service = 'bedrock' AND job = 'ingest' AND operation IS NOT NULL AND step IS NOT NULL "
    "AND model_id IS NOT NULL "
    "AND model_id = (SELECT m.model_id FROM pipeline.worker_model() m))"
)
# Each value is required outright, and a check that comes out NULL refuses the row: no usable
# model, no Bedrock row. `job = 'embed'` is false for an ingest row and the reverse, so a row
# is judged by its own job's form alone.
USAGE_CHECK = (
    "service = 'textract' OR ("
    "service = 'bedrock' AND operation IS NOT NULL AND step IS NOT NULL "
    "AND model_id IS NOT NULL AND ("
    "(job = 'ingest' AND model_id = (SELECT m.model_id FROM pipeline.worker_model() m)) "
    "OR (job = 'embed' AND step = 'embed' "
    "AND model_id = (SELECT m.model_id FROM pipeline.worker_embed_model() m))))"
)

# 4. chunks.
CHUNKS = "chunks"
CHUNK_WORDS = (
    "(word_start IS NULL AND word_end IS NULL) OR "
    "(word_start IS NOT NULL AND word_end IS NOT NULL "
    "AND word_start >= 0 AND word_end >= word_start)"
)
# app_worker: insert-only, by column, and only for its bound tenant, document and attempt. Not
# `id`: nothing points at a chunk row, so the database makes it.
WORKER_INSERT = (
    "tenant_id, document_id, attempt, chunk_no, page_no, char_start, char_end, word_start, "
    "word_end, text_sha256, chunking"
)
BOUND = (
    "tenant_id = (SELECT pipeline.bound_tenant()) "
    "AND document_id = (SELECT pipeline.bound_document()) "
    "AND attempt = (SELECT pipeline.bound_attempt())"
)
WORKER_POLICY = "app_worker_bound_insert"
TENANT_POLICY = "app_tenant_own_tenant"
OWN = "tenant_id = assay.current_tenant_id()"

# 5. The worker's final status. The message says "the worker's own attempt", not "the bound
#    attempt": the pointer's guard says that, and the two refusals must read apart.
STATUS_GUARD_FUNCTION = "assay.worker_final_status_guard()"
STATUS_GUARD_TRIGGER = "worker_final_status_guard"
STATUS_GUARD = f"""
CREATE FUNCTION assay.worker_final_status_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF current_user = '{WORKER}' THEN
        IF NEW.status IN ('ready', 'needs_review') THEN
            IF NEW.content_attempt IS DISTINCT FROM pipeline.bound_attempt()
               OR NEW.text_version_id IS NULL OR NEW.text_version_id = ''
               OR NEW.fields_version_id IS NULL OR NEW.fields_version_id = ''
            THEN
                RAISE EXCEPTION
                    'a final status needs the content pointer at the worker''s own attempt'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# 6. The view as migration 0015 left it. Fixed text of this module.
VIEW_0015 = """
CREATE VIEW platform.ingestion_events_v WITH (security_barrier = true) AS
SELECT
    e.document_id,
    e.tenant_id,
    e.step,
    e.status,
    e.at,
    e.detail ->> 'error' AS error_code,
    CASE
        WHEN e.detail ->> 'error_type' ~ '^[A-Za-z0-9_.]{1,64}$'
        THEN e.detail ->> 'error_type'
    END AS error_type,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages')::integer END AS pages,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_native' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_native')::integer END AS pages_native,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_ocr' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_ocr')::integer END AS pages_ocr,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_unread' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_unread')::integer END AS pages_unread,
    CASE WHEN e.step = 'inspect' AND e.detail ->> 'page_limit' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'page_limit')::integer END AS page_limit,
    CASE WHEN e.step IN ('split') AND e.detail ->> 'parts' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'parts')::integer END AS parts,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signers' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'signers')::integer END AS signers,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signing_events' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'signing_events')::integer END AS signing_events,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'fields')::integer END AS fields,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields_flagged' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'fields_flagged')::integer END AS fields_flagged,
    CASE WHEN e.step IN ('split', 'signers', 'extract') AND e.detail ->> 'model_calls' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'model_calls')::integer END AS model_calls,
    CASE WHEN e.step IN ('split', 'signers', 'extract') AND e.detail ->> 'model_retries' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'model_retries')::integer END AS model_retries,
    CASE WHEN e.step IN ('split', 'signers', 'extract') AND jsonb_typeof(e.detail -> 'review') = 'array' THEN jsonb_array_length(e.detail -> 'review') END AS review_reasons
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""
CALL_STEPS_0015 = "('split', 'signers', 'extract')"
CALL_STEPS = "('split', 'signers', 'extract', 'embed')"
CHUNKS_COLUMN = (
    "CASE WHEN e.step IN ('embed') AND e.detail ->> 'chunks' ~ '^[0-9]{1,7}$' "
    "THEN (e.detail ->> 'chunks')::integer END AS chunks"
)


def _view_0016() -> str:
    """The view of 0015 with an `embed` event's calls and retries shown in the two columns
    that already count them, and the count of passages added at the end. The count of reasons
    for review stays with steps 6 to 8: an `embed` event records none."""
    view = VIEW_0015
    for column in ("model_calls", "model_retries"):
        old = f"CASE WHEN e.step IN {CALL_STEPS_0015} AND e.detail ->> '{column}'"
        new = f"CASE WHEN e.step IN {CALL_STEPS} AND e.detail ->> '{column}'"
        if view.count(old) != 1:
            raise RuntimeError("the view of 0015 no longer reads as this revision expects")
        view = view.replace(old, new)
    end = "END AS review_reasons\n"
    if view.count(end) != 1:
        raise RuntimeError("the view of 0015 no longer ends as this revision expects")
    return view.replace(end, "END AS review_reasons,\n    " + CHUNKS_COLUMN + "\n")


VIEW_0016 = _view_0016()


def _replace_view(view: str) -> None:
    """As migrations 0009 to 0015 did it: the same owner, the same one SELECT grant, nothing
    for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def _usage_policy(check: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {USAGE_POLICY} ON assay.ai_usage")
    op.execute(
        f"CREATE POLICY {USAGE_POLICY} ON assay.ai_usage AS RESTRICTIVE FOR INSERT TO {WORKER} "
        f"WITH CHECK ({check})"
    )


def upgrade() -> None:
    # 1. The job `embed`.
    op.drop_constraint(op.f("ck_ai_models_jobs"), "ai_models", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_models_jobs"), "ai_models", MODEL_JOBS, schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_models_embed_alone"), "ai_models", EMBED_ALONE, schema="assay"
    )
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS, schema="assay")

    # 2. The worker's embedding model.
    op.execute(WORKER_EMBED_MODEL)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")

    # 3. The worker's usage rows, for either job.
    _usage_policy(USAGE_CHECK)

    # 4. chunks.
    op.create_table(
        CHUNKS,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("word_start", sa.Integer(), nullable=True),
        sa.Column("word_end", sa.Integer(), nullable=True),
        sa.Column("text_sha256", sa.Text(), nullable=False),
        sa.Column("chunking", sa.Integer(), nullable=False),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_chunks_attempt")),
        sa.CheckConstraint("chunk_no >= 0", name=op.f("ck_chunks_chunk_no")),
        sa.CheckConstraint("page_no >= 1", name=op.f("ck_chunks_page_no")),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name=op.f("ck_chunks_chars")
        ),
        sa.CheckConstraint(CHUNK_WORDS, name=op.f("ck_chunks_words")),
        sa.CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_chunks_text_sha256")),
        sa.CheckConstraint("chunking >= 1", name=op.f("ck_chunks_chunking")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["assay.documents.tenant_id", "assay.documents.id"],
            name=op.f("fk_chunks_tenant_id_document_id_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_chunks_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            "attempt",
            "chunk_no",
            name=op.f("uq_chunks_tenant_id_document_id_attempt_chunk_no"),
        ),
        schema="assay",
    )
    op.create_index(
        op.f("ix_chunks_tenant_id"), CHUNKS, ["tenant_id"], unique=False, schema="assay"
    )
    op.execute(f"ALTER TABLE assay.{CHUNKS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{CHUNKS} FORCE ROW LEVEL SECURITY")
    # Read only: nothing but a bound worker session writes a chunk row.
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{CHUNKS} AS PERMISSIVE FOR SELECT "
        f"TO {TENANT} USING ({OWN})"
    )
    op.execute(f"GRANT SELECT ON assay.{CHUNKS} TO {TENANT}")
    op.execute(f"GRANT INSERT ({WORKER_INSERT}) ON assay.{CHUNKS} TO {WORKER}")
    op.execute(
        f"CREATE POLICY {WORKER_POLICY} ON assay.{CHUNKS} AS PERMISSIVE FOR INSERT TO {WORKER} "
        f"WITH CHECK ({BOUND})"
    )

    # 5. The worker's final status.
    op.execute(STATUS_GUARD)
    op.execute(f"REVOKE ALL ON FUNCTION {STATUS_GUARD_FUNCTION} FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER {STATUS_GUARD_TRIGGER} BEFORE UPDATE OF status ON assay.documents "
        f"FOR EACH ROW EXECUTE FUNCTION {STATUS_GUARD_FUNCTION}"
    )

    # 6. The master step view's count of passages.
    _replace_view(VIEW_0016)


def downgrade() -> None:
    _replace_view(VIEW_0015)

    op.execute(f"DROP TRIGGER IF EXISTS {STATUS_GUARD_TRIGGER} ON assay.documents")
    op.execute(f"DROP FUNCTION IF EXISTS {STATUS_GUARD_FUNCTION}")

    # `migrator` sees no rows (forced row-level security), so it cannot tell whether a chunk
    # row exists. The table goes with whatever it holds: numbers and digests, which an attempt
    # of the document writes again.
    op.execute(f"DROP POLICY IF EXISTS {WORKER_POLICY} ON assay.{CHUNKS}")
    op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON assay.{CHUNKS}")
    op.drop_index(op.f("ix_chunks_tenant_id"), table_name=CHUNKS, schema="assay")
    op.drop_table(CHUNKS, schema="assay")

    _usage_policy(USAGE_CHECK_0014)

    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")

    # If an embedding model or an embedding call is recorded, the older checks refuse to come
    # back, and the downgrade stops here: nothing is deleted to make room for them.
    op.drop_constraint(op.f("ck_ai_usage_job"), "ai_usage", schema="assay", type_="check")
    op.create_check_constraint(op.f("ck_ai_usage_job"), "ai_usage", USAGE_JOBS_0001, schema="assay")
    op.drop_constraint(op.f("ck_ai_models_embed_alone"), "ai_models", schema="assay", type_="check")
    op.drop_constraint(op.f("ck_ai_models_jobs"), "ai_models", schema="assay", type_="check")
    op.create_check_constraint(
        op.f("ck_ai_models_jobs"), "ai_models", MODEL_JOBS_0001, schema="assay"
    )
