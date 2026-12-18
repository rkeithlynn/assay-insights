"""Billing: one platform view of AI usage totals (owner, 2026-12-07; head 3 of the demo).

Revision ID: 0027
Revises: 0026

`platform.ai_usage_totals_v`: `assay.ai_usage` summed by tenant, day (UTC), service, catalog
model and job, with the number of calls, tokens in, tokens out and cost. **No document ID,
attempt, page, chat ID, request ID or text**: those columns are not even readable by its
owner. Owned by `platform_view_owner` (column-level SELECT on the eight columns it sums by,
and a read policy on `ai_usage`); SELECT for `platform_reader` only, which both master roles'
routes read as. No tenant role and no worker can read it: neither has USAGE on schema
`platform`.

A row's cost is what was recorded with the call, priced at the catalog's prices of that day
(`ai_models.price_in`, `price_out`; Textract at the stack's price per page).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER = "platform_view_owner"
READER = "platform_reader"
VIEW = "platform.ai_usage_totals_v"
# Exactly what the view sums by and sums: never a document, attempt, chat, request or page.
COLUMNS = "tenant_id, at, service, model_id, job, input_tokens, output_tokens, cost"
POLICY = "platform_view_owner_all"

DEFINITION = """
CREATE VIEW platform.ai_usage_totals_v WITH (security_barrier = true) AS
SELECT u.tenant_id,
       (u.at AT TIME ZONE 'UTC')::date AS day,
       u.service,
       u.model_id,
       u.job,
       count(*)::bigint AS calls,
       coalesce(sum(u.input_tokens), 0)::bigint AS tokens_in,
       coalesce(sum(u.output_tokens), 0)::bigint AS tokens_out,
       coalesce(sum(u.cost), 0)::numeric(14, 6) AS cost
FROM assay.ai_usage u
GROUP BY u.tenant_id, (u.at AT TIME ZONE 'UTC')::date, u.service, u.model_id, u.job
"""


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({COLUMNS}) ON assay.ai_usage TO {OWNER}")
    op.execute(
        f"CREATE POLICY {POLICY} ON assay.ai_usage AS PERMISSIVE FOR SELECT TO {OWNER} USING (true)"
    )
    op.execute(DEFINITION)
    op.execute(f"REVOKE ALL ON {VIEW} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {VIEW} TO {READER}")
    # Last: the grant above carries over to the new owner.
    op.execute(f"ALTER VIEW {VIEW} OWNER TO {OWNER}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON assay.ai_usage")
    op.execute("REVOKE SELECT (" + COLUMNS + ") ON assay.ai_usage FROM " + OWNER)  # noqa: S608  # nosec B608
