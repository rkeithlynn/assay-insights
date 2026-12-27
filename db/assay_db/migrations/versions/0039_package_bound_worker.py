"""Temporary packages, slice 3, part 2a (owner, 2026-12-27): the worker's database session
bound to one package, the usage rows of a package's read, and the record of a read.

The worker task that reads a draft package signs in as `app_worker`, as the task that
processes a document does, and is tied to its one package by the same thing: a token it
was handed, of which the database holds the hash (`package_grants`, migration 0038).

1. **Three functions in schema `pipeline`**, owned by `pipeline_lookup`, each SECURITY
   DEFINER with a fixed search_path, each for `app_worker` alone:
   - `bind_package_worker(package, token)`: checks the grant and ties the session to it,
     or raises. **It unbinds the session from any document**: a session is bound to a
     document or to a package, never to both.
   - `bound_package_tenant()` and `bound_package()`: the tenant and the package of the
     live grant the session presented, or NULL. The grant is checked again on every use,
     **and so is the package's state**: a session whose package is no longer `ready`
     (refused, withdrawn, expired) is bound to nothing. A session that is bound to a
     document is bound to no package, whatever else it presented.
2. **`pipeline.worker_model()` and `pipeline.worker_limits()` also answer a session bound
   to a package**, for that package's tenant: its selected ingest model and its page limit.
   Each function's text for a document is as it was, word for word; a second branch is
   added. Same name, arguments, result columns, owner and grants; **the worker's usage
   policy, which names `worker_model()`, is not touched.**
3. **`ai_usage.package_id`**: the package a call was made for. No foreign key, as for an
   analysis and a summary: a usage row is a cost record and stays whatever becomes of the
   package. A check holds that such a row is the ingest job's and names no document, no
   attempt, no question, no analysis and no summary.
4. **What `app_worker` may write for a package**: INSERT on `ai_usage.package_id`, and one
   more policy on `ai_usage` that admits a row only for the bound package and its tenant,
   with no document. The model rule (`app_worker_model_rows`) applies to it as to every
   row of the worker's: a model call's row must name the tenant's selected ingest model.
5. **`package_reads`**: the record of one read of one package: when, how it ended (`read`
   or `failed`, with a fixed code), and seven counts, each a whole-number column of its
   own. **No text, no value, no file name, and no column that could hold one** but the
   code, which a check holds to a code's form. Insert-only. `app_worker` writes a row for its bound package and reads
   none; `app_tenant` reads its own tenant's and may write one (for a read whose task
   died before it could).

**New grants and read paths** (each stated to the owner with the change):
- `app_worker`: EXECUTE on the three functions; INSERT on `ai_usage.package_id`; INSERT on
  eleven columns of `package_reads`. It reads neither table.
- `app_tenant`: SELECT and INSERT on `package_reads`, its own tenant's rows; no UPDATE, no
  DELETE. `ai_usage.package_id` under the table grants it holds.
- `pipeline_lookup`: nothing new: the columns its functions read were granted by 0037 and
  0038.
- No master role and no view in schema `platform` has `package_reads`. The usage totals
  view is unchanged: a package's calls are counted under the ingest job, as numbers.

Additive, and safe for the code already running: the document worker's two lookups answer
it exactly as before.

A downgrade puts the two functions back as they were, drops the three new ones, the policy,
the table and the column. The record of reads is lost with it. **The database refuses it
while a usage row names a package**: without the column such a row would read as a row for
nothing. `migrator` sees no tenant's rows, so the refusal is a check the downgrade adds
first (no row may name a package), which PostgreSQL validates over every row.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-28 01:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
WORKER = "app_worker"
OWNER = "pipeline_lookup"
OWN = "tenant_id = assay.current_tenant_id()"

# The live grant the session presented in `app.package_grant` (`<package>:<token>`), for a
# package that is ready, in a session that is bound to no document. An unset setting gives
# NULL throughout, and so no row.
BOUND = """
    FROM assay.package_grants g
    JOIN assay.packages p ON p.tenant_id = g.tenant_id AND p.id = g.package_id
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.package_grant', true), ':', 2), 'UTF8')), 'hex')
      AND g.package_id::text = split_part(current_setting('app.package_grant', true), ':', 1)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND p.status = 'ready'
      AND coalesce(current_setting('app.worker_grant', true), '') = ''
"""

BOUND_PACKAGE_TENANT = f"""
CREATE FUNCTION pipeline.bound_package_tenant() RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT g.tenant_id {BOUND}
$$
"""

BOUND_PACKAGE = f"""
CREATE FUNCTION pipeline.bound_package() RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT g.package_id {BOUND}
$$
"""

# Session-level, so it lasts for the connection; the worker commits right after it. The
# document binding is cleared first: bound to a package means bound to no document.
BIND_PACKAGE_WORKER = """
CREATE FUNCTION pipeline.bind_package_worker(p_package uuid, p_token text) RETURNS uuid
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_tenant uuid;
BEGIN
    IF p_package IS NULL OR p_token IS NULL OR position(':' in p_token) > 0 THEN
        RAISE EXCEPTION 'package grant refused' USING ERRCODE = '42501';
    END IF;
    PERFORM set_config('app.worker_grant', '', false);
    PERFORM set_config('app.package_grant', p_package::text || ':' || p_token, false);
    v_tenant := pipeline.bound_package_tenant();
    IF v_tenant IS NULL THEN
        PERFORM set_config('app.package_grant', '', false);
        RAISE EXCEPTION 'package grant refused' USING ERRCODE = '42501';
    END IF;
    RETURN v_tenant;
END
$$
"""

NEW_FUNCTIONS = {
    "pipeline.bound_package_tenant()": BOUND_PACKAGE_TENANT,
    "pipeline.bound_package()": BOUND_PACKAGE,
    "pipeline.bind_package_worker(uuid, text)": BIND_PACKAGE_WORKER,
}

# --- 2. The two lookups. `{also}` is the one place each differs between the revisions: empty
#        as migrations 0028 and 0013 left them, the package's branch from this one.

WORKER_MODEL = """
CREATE OR REPLACE FUNCTION pipeline.worker_model()
RETURNS TABLE (model_id uuid, profile_id text, price_in numeric, price_out numeric, strict_tools boolean, long_prompt_tokens integer, long_price_in numeric, long_price_out numeric)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, m.long_prompt_tokens, m.long_price_in, m.long_price_out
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
      ){also}
$$
"""
ALSO_MODEL = f"""
    UNION ALL
    SELECT m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, m.long_prompt_tokens, m.long_price_in, m.long_price_out
    FROM (SELECT g.tenant_id {BOUND}) b
    JOIN assay.tenants t ON t.id = b.tenant_id
    JOIN assay.ai_models m ON m.id = t.extraction_model
    WHERE m.status = 'active'
      AND 'ingest' = ANY (m.jobs)
      AND EXISTS (
          SELECT 1 FROM assay.tenant_models tm
          WHERE tm.tenant_id = b.tenant_id AND tm.model_id = m.id AND tm.job = 'ingest'
      )"""  # noqa: S608  # nosec B608

WORKER_LIMITS = """
CREATE OR REPLACE FUNCTION pipeline.worker_limits() RETURNS TABLE (max_pages integer)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT LEAST(t.max_pages, t.max_pages_ceiling)
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    JOIN assay.tenants t ON t.id = g.tenant_id
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt{also}
$$
"""
ALSO_LIMITS = f"""
    UNION ALL
    SELECT LEAST(t.max_pages, t.max_pages_ceiling)
    FROM (SELECT g.tenant_id {BOUND}) b
    JOIN assay.tenants t ON t.id = b.tenant_id"""  # noqa: S608  # nosec B608

# --- 3 and 4. A package's usage rows.

PACKAGE_USAGE = (
    "package_id IS NULL OR (job = 'ingest' AND document_id IS NULL AND attempt IS NULL "
    "AND chat_audit_id IS NULL AND analysis_id IS NULL AND summary_id IS NULL)"
)
USAGE_POLICY = "app_worker_bound_package_insert"
# Exists only inside a downgrade, to have the database refuse it.
NO_PACKAGE = "ck_ai_usage_no_package_rows"
USAGE_BOUND = (
    "tenant_id = (SELECT pipeline.bound_package_tenant()) "
    "AND package_id IS NOT NULL AND package_id = (SELECT pipeline.bound_package()) "
    "AND document_id IS NULL"
)

# --- 5. The record of a read.

READS = "package_reads"
OUTCOMES = "outcome IN ('read', 'failed')"
# A read that ended well has no reason; one that failed has a fixed code.
REASON = (
    "(outcome = 'read' AND reason IS NULL) OR "
    "(outcome = 'failed' AND reason IS NOT NULL AND reason ~ '^[a-z][a-z0-9_]{1,39}$')"
)
# What a read counted: files, pages, pages read by OCR, pages that could not be read,
# fields, fields flagged, model calls. Whole numbers, each in a column of its own.
COUNT_COLUMNS = (
    "files",
    "pages",
    "pages_ocr",
    "pages_unread",
    "fields",
    "fields_flagged",
    "model_calls",
)
COUNTS = " AND ".join(f"{column} >= 0" for column in COUNT_COLUMNS)
WORKER_INSERT = ", ".join(("tenant_id", "package_id", "outcome", "reason", *COUNT_COLUMNS))
READ_BOUND = (
    "tenant_id = (SELECT pipeline.bound_package_tenant()) "
    "AND package_id = (SELECT pipeline.bound_package())"
)


def _replace(statement: str) -> None:
    # The functions belong to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(statement)
    op.execute("RESET ROLE")


def upgrade() -> None:
    # 1. The binding.
    for signature, body in NEW_FUNCTIONS.items():
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {WORKER}")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {OWNER}")

    # 2. The model and the page limit, for a package's tenant too.
    _replace(WORKER_MODEL.format(also=ALSO_MODEL))
    _replace(WORKER_LIMITS.format(also=ALSO_LIMITS))

    # 3. Which package a call was for.
    op.add_column("ai_usage", sa.Column("package_id", sa.UUID(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_usage_package"), "ai_usage", PACKAGE_USAGE, schema="assay"
    )
    op.create_index(
        "ix_ai_usage_tenant_id_package_id", "ai_usage", ["tenant_id", "package_id"], schema="assay"
    )

    # 4. The worker's rows for its bound package.
    op.execute(f"GRANT INSERT (package_id) ON assay.ai_usage TO {WORKER}")
    op.execute(
        f"CREATE POLICY {USAGE_POLICY} ON assay.ai_usage AS PERMISSIVE FOR INSERT "
        f"TO {WORKER} WITH CHECK ({USAGE_BOUND})"
    )

    # 5. The record of a read.
    op.create_table(
        READS,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.UUID(), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        *(
            sa.Column(column, sa.Integer(), server_default=sa.text("0"), nullable=False)
            for column in COUNT_COLUMNS
        ),
        sa.CheckConstraint(OUTCOMES, name=op.f("ck_package_reads_outcome")),
        sa.CheckConstraint(REASON, name=op.f("ck_package_reads_reason")),
        sa.CheckConstraint(COUNTS, name=op.f("ck_package_reads_counts")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_id"],
            ["assay.packages.tenant_id", "assay.packages.id"],
            name=op.f("fk_package_reads_tenant_id_package_id_packages"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_package_reads_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_package_reads")),
        schema="assay",
    )
    op.create_index(op.f("ix_package_reads_tenant_id"), READS, ["tenant_id"], schema="assay")
    op.create_index(
        "ix_package_reads_tenant_id_package_id", READS, ["tenant_id", "package_id"], schema="assay"
    )
    op.execute(f"ALTER TABLE assay.{READS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{READS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY app_tenant_own_tenant ON assay.{READS} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT, INSERT ON assay.{READS} TO {TENANT}")
    op.execute(f"GRANT INSERT ({WORKER_INSERT}) ON assay.{READS} TO {WORKER}")
    op.execute(
        f"CREATE POLICY app_worker_bound_insert ON assay.{READS} AS PERMISSIVE FOR INSERT "
        f"TO {WORKER} WITH CHECK ({READ_BOUND})"
    )


def downgrade() -> None:
    # Refused by the database while a usage row names a package: the check is validated
    # over every row, which migrator itself cannot see.
    op.create_check_constraint(NO_PACKAGE, "ai_usage", "package_id IS NULL", schema="assay")
    op.drop_constraint(NO_PACKAGE, "ai_usage", schema="assay", type_="check")

    op.execute(f"DROP POLICY IF EXISTS app_worker_bound_insert ON assay.{READS}")
    op.execute(f"DROP POLICY IF EXISTS app_tenant_own_tenant ON assay.{READS}")
    op.drop_table(READS, schema="assay")

    op.execute(f"DROP POLICY IF EXISTS {USAGE_POLICY} ON assay.ai_usage")
    op.execute(f"REVOKE INSERT (package_id) ON assay.ai_usage FROM {WORKER}")  # nosec B608
    op.drop_index("ix_ai_usage_tenant_id_package_id", table_name="ai_usage", schema="assay")
    op.drop_constraint(op.f("ck_ai_usage_package"), "ai_usage", schema="assay", type_="check")
    op.drop_column("ai_usage", "package_id", schema="assay")

    _replace(WORKER_LIMITS.format(also=""))
    _replace(WORKER_MODEL.format(also=""))
    op.execute(f"SET ROLE {OWNER}")
    for signature in reversed(list(NEW_FUNCTIONS)):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("RESET ROLE")
