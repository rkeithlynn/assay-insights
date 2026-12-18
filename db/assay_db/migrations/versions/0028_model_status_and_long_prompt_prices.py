"""A catalog model's status, a selected model that cannot be retired, and the long-prompt
prices (model selection; owner, 2026-12-13).

1. **`ai_models.status` is `active` or `retired`**, held by a check. It was free text.

2. **A model a tenant has selected cannot be retired, and a retired model cannot be
   selected.** Both by the database itself, for every role:
   - `ai_models.selectable_id`: a generated column, the model's own ID while its status is
     `active` and empty otherwise, with a unique constraint.
   - `tenants.extraction_model` and `tenants.answer_model` each gain a second foreign key, to
     that column. A tenant's selection must then name an active model, and a model's status
     cannot leave `active` while any tenant's row names it: PostgreSQL refuses the update
     of a referenced key.
   - **Foreign keys, where the proposal said two triggers** (as built). A referential check
     is made by PostgreSQL past row-level security, so it sees every tenant's row without
     any role being granted a column; and it takes the row locks that make "select" and
     "retire" wait for each other, which a pair of triggers does not. A trigger that reads
     `tenants` would have needed a definer function and a new column grant
     (`tenants.answer_model`). No function, no grant and no policy is added for this part.
   - The revision stops, and changes nothing, if a tenant's selection is not an active model
     when it runs. PostgreSQL checks a new foreign key against the rows there are **as the
     table's owner, under row-level security**, and `migrator` sees no tenant's row (forced
     row-level security, no policy): unhelped, that first check would pass over every row.
     So the revision gives `migrator` a SELECT policy on `tenants` for the time it adds the
     two keys, and drops it before it ends, as 0013 did for its own work: the policy exists
     only inside this revision's transaction. (The checks made afterwards, on every write,
     are made past row-level security and need nothing.)

3. **`ai_models.long_price_in`, `long_price_out`** (US dollars per million tokens, or
   empty): what AWS charges for a call whose prompt is above the model's long-prompt
   threshold (`long_prompt_tokens`, 0022). Both or neither, and only for a model that has a
   threshold. Stack config's (`aiModels`: `longPromptPriceIn`, `longPromptPriceOut`), loaded
   by `seed_models` as `migrator`. The worker and the API still hold each request under the
   threshold; a call a reply reports above it is costed at these prices.

4. **`pipeline.worker_model()`** answers the two prices after its six columns of 0022. Same
   owner (`pipeline_lookup`), language, volatility, `SECURITY DEFINER`, search path and
   body but for the two columns; EXECUTE for `app_worker` alone. As in 0022 the function is
   dropped and made again in this revision's one transaction, and the worker's restrictive
   usage policy (`app_worker_model_rows` on `ai_usage`), which names it, is dropped first
   and made again last, word for word: the revision reads the policy from the catalog before
   and after and stops if anything differs but the function's own list of result columns.
   - For it, `pipeline_lookup` may read the two new columns of `ai_models` (a column grant,
     beside the eight it holds).

`app_tenant` and `platform_writer` have held SELECT on the whole of `ai_models` since 0001,
which covers the new columns: the API reads the two prices of its tenant's selected query
model as `app_tenant`. No master view shows them. Nothing is granted to `app_worker`, `tss`,
`audit_writer`, `platform_reader` or `platform_view_owner`. No new role, table, policy or
function.

Additive, and safe for the code already running: a worker from before this revision names
the function's first six columns, which are as they were.

A downgrade puts the function and the policy back as 0022 left them and drops the columns,
the foreign keys and the checks. The database refuses nothing.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-13 12:00:00.000000
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
LOOKUP = "pipeline_lookup"
WORKER = "app_worker"

MODELS = "ai_models"
TENANTS = "tenants"
STATUS_CHECK = "status IN ('active', 'retired')"
SELECTABLE = "selectable_id"
SELECTABLE_AS = "CASE WHEN status = 'active' THEN id END"
SELECTABLE_UNIQUE = "uq_ai_models_selectable_id"
# For the time the two keys are added: so that their first check sees every tenant's row.
VALIDATION_POLICY = "migrator_validates_selections_0028"
MIGRATOR = "migrator"
# One a selection: the tenant's row must name an active model.
SELECTIONS = {
    "extraction_model": "fk_tenants_extraction_model_selectable",
    "answer_model": "fk_tenants_answer_model_selectable",
}
LONG_IN = "long_price_in"
LONG_OUT = "long_price_out"
NEW_COLUMNS = f"{LONG_IN}, {LONG_OUT}"
# Both or neither; never negative; only for a model that has a threshold.
LONG_PRICES_CHECK = (
    "(long_price_in IS NULL) = (long_price_out IS NULL) AND (long_price_in IS NULL OR "
    "(long_prompt_tokens IS NOT NULL AND long_price_in >= 0 AND long_price_out >= 0))"
)

# 4. The function. `{returns}` and `{columns}` are the two places the revisions differ; the
#    rest is the text of 0014 and 0022, word for word.
WORKER_MODEL = """
CREATE FUNCTION pipeline.worker_model()
RETURNS TABLE ({returns})
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT {columns}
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
RETURNS_0022 = (
    "model_id uuid, profile_id text, price_in numeric, price_out numeric, "
    "strict_tools boolean, long_prompt_tokens integer"
)
COLUMNS_0022 = "m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, m.long_prompt_tokens"
WORKER_MODEL_0022 = WORKER_MODEL.format(returns=RETURNS_0022, columns=COLUMNS_0022)
WORKER_MODEL_0028 = WORKER_MODEL.format(
    returns=f"{RETURNS_0022}, long_price_in numeric, long_price_out numeric",
    columns=f"{COLUMNS_0022}, m.long_price_in, m.long_price_out",
)
FUNCTION = "pipeline.worker_model()"

# The worker's usage policy as 0016 left it and 0022 made it again, word for word.
USAGE_POLICY = "app_worker_model_rows"
USAGE_CHECK_0016 = (
    "service = 'textract' OR ("
    "service = 'bedrock' AND operation IS NOT NULL AND step IS NOT NULL "
    "AND model_id IS NOT NULL AND ("
    "(job = 'ingest' AND model_id = (SELECT m.model_id FROM pipeline.worker_model() m)) "
    "OR (job = 'embed' AND step = 'embed' "
    "AND model_id = (SELECT m.model_id FROM pipeline.worker_embed_model() m))))"
)
# The function's result columns, as the catalog writes them after its alias in the policy.
_RESULT_COLUMNS = re.compile(r"pipeline\.worker_model\(\) m\([a-z_, ]+\)")
POLICY_AS_STORED = (
    "SELECT p.polpermissive, p.polcmd, "
    "ARRAY(SELECT r.rolname::text FROM pg_roles r WHERE r.oid = ANY (p.polroles) ORDER BY 1), "
    "pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid) "
    "FROM pg_policy p WHERE p.polrelid = 'assay.ai_usage'::regclass "
    "AND p.polname = :policy"
)


def _policy_as_stored() -> tuple[object, ...]:
    """The policy as the catalog holds it, without the function's own list of result
    columns: the one thing this revision changes in its stored text."""
    row = op.get_bind().execute(sa.text(POLICY_AS_STORED), {"policy": USAGE_POLICY}).one_or_none()
    if row is None:
        raise RuntimeError(f"the policy {USAGE_POLICY} is not on ai_usage as 0022 left it")
    return tuple(
        _RESULT_COLUMNS.sub("pipeline.worker_model() m", part) if isinstance(part, str) else part
        for part in row
    )


def _replace_function(function: str) -> None:
    """The function with other result columns: dropped and made again, with the usage policy
    that names it taken off first and put back last, word for word. One transaction."""
    before = _policy_as_stored()
    op.execute(f"DROP POLICY {USAGE_POLICY} ON assay.ai_usage")
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.execute("RESET ROLE")
    op.execute(function)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {LOOKUP}")
    op.execute(
        f"CREATE POLICY {USAGE_POLICY} ON assay.ai_usage AS RESTRICTIVE FOR INSERT TO {WORKER} "
        f"WITH CHECK ({USAGE_CHECK_0016})"
    )
    if _policy_as_stored() != before:
        # Nothing is committed: the revision's transaction ends here.
        raise RuntimeError(f"the policy {USAGE_POLICY} did not come back as it was")


def upgrade() -> None:
    # 1. The status is one of two words.
    op.create_check_constraint(op.f("ck_ai_models_status"), MODELS, STATUS_CHECK, schema="assay")

    # 2. A selected model stays active; a selection names an active model.
    op.execute(
        f"ALTER TABLE assay.{MODELS} ADD COLUMN {SELECTABLE} uuid "
        f"GENERATED ALWAYS AS ({SELECTABLE_AS}) STORED"
    )
    op.create_unique_constraint(SELECTABLE_UNIQUE, MODELS, [SELECTABLE], schema="assay")
    op.execute(
        f"CREATE POLICY {VALIDATION_POLICY} ON assay.{TENANTS} AS PERMISSIVE FOR SELECT "
        f"TO {MIGRATOR} USING (true)"
    )
    for column, name in SELECTIONS.items():
        op.create_foreign_key(
            name,
            TENANTS,
            MODELS,
            [column],
            [SELECTABLE],
            source_schema="assay",
            referent_schema="assay",
        )
    op.execute(f"DROP POLICY {VALIDATION_POLICY} ON assay.{TENANTS}")

    # 3. The long-prompt prices. Empty until the seed loads them.
    op.add_column(MODELS, sa.Column(LONG_IN, sa.Numeric(12, 6), nullable=True), schema="assay")
    op.add_column(MODELS, sa.Column(LONG_OUT, sa.Numeric(12, 6), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_models_long_prices"), MODELS, LONG_PRICES_CHECK, schema="assay"
    )

    # 4. What the worker learns of its tenant's model.
    op.execute(f"GRANT SELECT ({NEW_COLUMNS}) ON assay.{MODELS} TO {LOOKUP}")
    _replace_function(WORKER_MODEL_0028)


def downgrade() -> None:
    _replace_function(WORKER_MODEL_0022)
    op.execute(f"REVOKE SELECT ({NEW_COLUMNS}) ON assay.{MODELS} FROM {LOOKUP}")  # noqa: S608  # nosec B608

    op.drop_constraint(op.f("ck_ai_models_long_prices"), MODELS, schema="assay", type_="check")
    op.drop_column(MODELS, LONG_OUT, schema="assay")
    op.drop_column(MODELS, LONG_IN, schema="assay")

    for name in SELECTIONS.values():
        op.drop_constraint(name, TENANTS, schema="assay", type_="foreignkey")
    op.drop_constraint(SELECTABLE_UNIQUE, MODELS, schema="assay", type_="unique")
    op.drop_column(MODELS, SELECTABLE, schema="assay")

    op.drop_constraint(op.f("ck_ai_models_status"), MODELS, schema="assay", type_="check")
