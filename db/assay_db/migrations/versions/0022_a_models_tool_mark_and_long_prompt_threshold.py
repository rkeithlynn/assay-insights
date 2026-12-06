"""A catalog model's two request settings: the `strict` mark and the long-prompt threshold
(the catalog deploy; owner, 2026-12-04).

1. **`ai_models.strict_tools`** (true or false, never empty). Whether a request to the model
   marks its one tool `strict`. The catalog's models of before this revision keep the mark
   (true): every request has carried it since stage 3a. A newer model may run without it
   (measured on 2026-12-04: with the mark, two newer models returned broken tool calls; the
   step's own check of every answer is the same either way). The value is stack config's
   (`aiModels`, `strictTools`), loaded by `seed_models` as `migrator`, like every other value
   of the catalog. **The embedding model's row is false**: it is sent no tool at all, and a
   check holds an embedding row to that.

2. **`ai_models.long_prompt_tokens`** (a whole number, or empty). The number of prompt
   tokens above which AWS charges the model's higher price. Empty for a model with one price,
   which is every model of before this revision. Where it is set, the worker holds each
   request to that model under the number (by the request's size in bytes), so the catalog's
   one price a model stays true. A check holds it to empty or at least 10,000, and to empty
   for the embedding model.

3. **`pipeline.worker_model()`** answers both, after its four columns of 0014: the worker
   learns them of its tenant's selected ingest model, for its own live grant, and of no
   other model. Same owner (`pipeline_lookup`), same language, volatility, `SECURITY
   DEFINER` and search path, same body but for the two columns, EXECUTE for `app_worker`
   alone, nothing for PUBLIC.
   - **PostgreSQL does not change a function's result columns in place**, so the function is
     dropped and made again, in this revision's one transaction. The worker's restrictive
     usage policy (`app_worker_model_rows` on `ai_usage`, as 0016 left it) names the function,
     so it is dropped first and made again last, **word for word**: the revision reads the
     policy from the catalog before and after (its kind, command, roles and check) and
     stops if the two differ in anything but the function's own list of result columns,
     which the catalog writes into the check. No
     session ever sees `ai_usage` without it: the change is one transaction, and the table is
     locked for it.
   - For it, `pipeline_lookup` may read the two new columns of `ai_models` (a column grant,
     beside the six of 0014).

4. **The master's catalog view** (`platform.ai_models_v`) shows both, after its seven columns
   of 0005. Same owner (`platform_view_owner`), same one SELECT grant (`platform_reader`),
   nothing for PUBLIC. For it, `platform_view_owner` may read the two new columns of
   `ai_models` (a column grant, beside the seven of 0005).

`app_tenant` and `platform_writer` have held SELECT on the whole of `ai_models` since 0001,
which covers a new column; no route answers either of them with the two values. Nothing is
granted to `app_worker` (it still reads no catalog table), `tss`, `audit_writer` or
`platform_reader` beyond what each had. No new role, table or policy.

Additive, and safe for the code already running: a worker from before this revision names
the function's first four columns, which are as they were, and sends the mark on every
request, which is what every row then says.

A downgrade puts the function, the policy and the view back as they were and drops the two
columns with their checks. The database refuses nothing: a model's two settings are config,
loaded again by the seed.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-04 15:00:00.000000
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
LOOKUP = "pipeline_lookup"
WORKER = "app_worker"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

MODELS = "ai_models"
STRICT = "strict_tools"
LONG_PROMPT = "long_prompt_tokens"
NEW_COLUMNS = f"{STRICT}, {LONG_PROMPT}"
# Empty, or a threshold no smaller than any real one: a small number would leave a request
# no room for its own instructions.
LONG_PROMPT_CHECK = "long_prompt_tokens IS NULL OR long_prompt_tokens >= 10000"
# The embedding model is sent no tool, and has one price.
EMBED_CHECK = "NOT ('embed' = ANY (jobs)) OR (strict_tools IS FALSE AND long_prompt_tokens IS NULL)"

# 3. The function. `{returns}` and `{columns}` are the two places the revisions differ; the
#    rest is the text of 0014, word for word.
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
RETURNS_0014 = "model_id uuid, profile_id text, price_in numeric, price_out numeric"
COLUMNS_0014 = "m.id, m.profile_id, m.price_in, m.price_out"
WORKER_MODEL_0014 = WORKER_MODEL.format(returns=RETURNS_0014, columns=COLUMNS_0014)
WORKER_MODEL_0022 = WORKER_MODEL.format(
    returns=f"{RETURNS_0014}, strict_tools boolean, long_prompt_tokens integer",
    columns=f"{COLUMNS_0014}, m.strict_tools, m.long_prompt_tokens",
)
FUNCTION = "pipeline.worker_model()"

# The worker's usage policy as 0016 left it, word for word. It names the function.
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
# What the catalog says of the policy: its kind, its command, its roles and its check.
POLICY_AS_STORED = (
    "SELECT p.polpermissive, p.polcmd, "
    "ARRAY(SELECT r.rolname::text FROM pg_roles r WHERE r.oid = ANY (p.polroles) ORDER BY 1), "
    "pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid) "
    "FROM pg_policy p WHERE p.polrelid = 'assay.ai_usage'::regclass "
    "AND p.polname = :policy"
)

# 4. The view. `{more}` is the one place the revisions differ; the rest is the text of 0005.
VIEW = """
CREATE VIEW platform.ai_models_v WITH (security_barrier = true) AS
SELECT id AS model_id, name, profile_id, jobs, price_in, price_out, status{more}
FROM assay.ai_models
"""
VIEW_0005 = VIEW.format(more="")
VIEW_0022 = VIEW.format(more=f", {NEW_COLUMNS}")


def _policy_as_stored() -> tuple[object, ...]:
    """The policy as the catalog holds it: its kind, command, roles and two expressions.

    The catalog writes a function's result columns into an expression that reads from it
    (`pipeline.worker_model() m(model_id, ...)`). That list is the one thing this revision
    changes in the policy's stored text, so it is left out of what is compared."""
    row = op.get_bind().execute(sa.text(POLICY_AS_STORED), {"policy": USAGE_POLICY}).one_or_none()
    if row is None:
        raise RuntimeError(f"the policy {USAGE_POLICY} is not on ai_usage as 0016 left it")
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
    # As 0014 made it: created, closed to PUBLIC, granted to the worker, handed to its owner.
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


def _replace_view(view: str) -> None:
    """As migrations 0009 to 0021 replaced a view of this schema: the same owner, the same
    one SELECT grant, nothing for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so
    it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ai_models_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ai_models_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ai_models_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ai_models_v OWNER TO {VIEW_OWNER}")


def upgrade() -> None:
    # 1. The mark. Every model there is keeps it; the embedding model is sent no tool.
    op.add_column(
        MODELS,
        sa.Column(STRICT, sa.Boolean(), nullable=False, server_default=sa.text("true")),
        schema="assay",
    )
    op.execute(f"UPDATE assay.{MODELS} SET {STRICT} = false WHERE 'embed' = ANY (jobs)")  # noqa: S608  # nosec B608
    # No default from here on: a model is loaded with the value its config gives.
    op.alter_column(MODELS, STRICT, server_default=None, schema="assay")
    # 2. The threshold. Empty: one price.
    op.add_column(MODELS, sa.Column(LONG_PROMPT, sa.Integer(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_ai_models_long_prompt_tokens"), MODELS, LONG_PROMPT_CHECK, schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_ai_models_embed_no_tool_settings"), MODELS, EMBED_CHECK, schema="assay"
    )

    # 3. What the worker learns of its tenant's model.
    op.execute(f"GRANT SELECT ({NEW_COLUMNS}) ON assay.{MODELS} TO {LOOKUP}")
    _replace_function(WORKER_MODEL_0022)

    # 4. What both master roles see of the catalog.
    op.execute(f"GRANT SELECT ({NEW_COLUMNS}) ON assay.{MODELS} TO {VIEW_OWNER}")
    _replace_view(VIEW_0022)


def downgrade() -> None:
    _replace_view(VIEW_0005)
    op.execute(f"REVOKE SELECT ({NEW_COLUMNS}) ON assay.{MODELS} FROM {VIEW_OWNER}")  # noqa: S608  # nosec B608

    _replace_function(WORKER_MODEL_0014)
    op.execute(f"REVOKE SELECT ({NEW_COLUMNS}) ON assay.{MODELS} FROM {LOOKUP}")  # noqa: S608  # nosec B608

    op.drop_constraint(
        op.f("ck_ai_models_embed_no_tool_settings"), MODELS, schema="assay", type_="check"
    )
    op.drop_constraint(
        op.f("ck_ai_models_long_prompt_tokens"), MODELS, schema="assay", type_="check"
    )
    op.drop_column(MODELS, LONG_PROMPT, schema="assay")
    op.drop_column(MODELS, STRICT, schema="assay")
