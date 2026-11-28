"""A page limit per tenant, and the time of every AI call (owner, 2026-11-28).

1. **The tenant page limit.** `tenants.max_pages` (default 100) is the largest number of pages
   a document of the tenant may have; a tenant admin changes it. `tenants.max_pages_ceiling`
   (default 250) is the most the tenant may choose; the master admin sets it per tenant, and
   the API keeps it at or under the platform's own ceiling (stack config `textMaxPages`). A
   check holds the tenant's value at or under its ceiling, whatever the API does.
2. **Who may change which.** `app_tenant` gets UPDATE on `tenants.max_pages`, on its own row
   (the policy `app_tenant_own_tenant` of 0001). It gets nothing on the ceiling.
   `platform_writer` already has UPDATE on `tenants`. `platform_reader` already reads it.
3. **How the worker learns the limit: `pipeline.worker_limits()`**, owned by
   `pipeline_lookup` like `bound_tenant()` and its siblings. It answers with one number, the
   lesser of the tenant's value and its ceiling, for the tenant of the live grant the session
   presented, and with nothing for a session that has none. `app_worker` may execute it and
   still reads no table but its three. For it, `pipeline_lookup` gets SELECT on three columns
   of `tenants` (`id`, `max_pages`, `max_pages_ceiling`) and a read policy there, as it has on
   the tables its other functions read.
4. **The master step view.** `platform.ingestion_events_v` gains one integer column at the
   end, for an `inspect` event only: `page_limit`, the limit a document was held to when it
   was rejected for its page count. A number, shown only if the stored value is a plain whole
   number. A read widening for `platform_reader`.
5. **`ai_usage.at`: when the call was made.** The table had no time, so a row could never be
   placed in a month. New rows get `now()`; the worker cannot set the column (its INSERT is by
   column, and this one is not granted), so it cannot date a row itself.
   **Rows written before this revision have no true time.** Each gets the best one there is,
   and `at_estimated` says so (true for every such row, false for every row written after):
   the time of its attempt's latest `text` event (a Textract call is made during the text
   step, so this is within minutes); failing that, of its document's latest event; failing
   that, the time of this migration.
   To read and write those rows at all, the migration gives itself a policy on `ai_usage` and
   a read policy on `document_events`, and drops both before it ends. They exist only inside
   this revision's own transaction: no other session ever sees them, and forced row-level
   security is never switched off.

No new role and no new table. No read path to `ai_usage` is added.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-28 15:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
OWNER = "pipeline_lookup"
WORKER = "app_worker"
TENANT = "app_tenant"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

DEFAULT_MAX_PAGES = 100
DEFAULT_CEILING = 250
MAX_PAGES_CHECK = "max_pages >= 1 AND max_pages <= max_pages_ceiling"
CEILING_CHECK = "max_pages_ceiling >= 1"

LOOKUP_COLUMNS = "id, max_pages, max_pages_ceiling"
LOOKUP_POLICY = "pipeline_lookup_read"

# The same live-grant lookup as bound_tenant(), bound_document() and bound_attempt().
WORKER_LIMITS = """
CREATE FUNCTION pipeline.worker_limits() RETURNS TABLE (max_pages integer)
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
      AND d.attempt = g.attempt
$$
"""
FUNCTION = "pipeline.worker_limits()"

# The view as migration 0012 left it. Fixed text of this module.
VIEW_0012 = """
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
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_unread' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_unread')::integer END AS pages_unread
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""
PAGE_LIMIT = (
    "CASE WHEN e.step = 'inspect' AND e.detail ->> 'page_limit' ~ '^[0-9]{1,7}$' "
    "THEN (e.detail ->> 'page_limit')::integer END AS page_limit"
)
# The view of 0012 with the one count added at the end.
VIEW_0013 = VIEW_0012.replace(
    "END AS pages_unread\n", "END AS pages_unread,\n    " + PAGE_LIMIT + "\n"
)
if VIEW_0013 == VIEW_0012:
    raise RuntimeError("the view of 0012 no longer ends as this revision expects")

BACKFILL_POLICY = "usage_time_backfill"
# Every row that exists now: the best time there is for it. `at` already holds this
# migration's time (the column's default), which is the last resort.
BACKFILL = """
UPDATE assay.ai_usage u
   SET at = COALESCE(
       (SELECT max(e.at) FROM assay.document_events e
         WHERE e.tenant_id = u.tenant_id AND e.document_id = u.document_id
           AND e.attempt = u.attempt AND e.step = 'text'),
       (SELECT max(e.at) FROM assay.document_events e
         WHERE e.tenant_id = u.tenant_id AND e.document_id = u.document_id),
       u.at)
"""


def _replace_view(view: str) -> None:
    """As migrations 0009 and 0012 did it: the same owner, the same one SELECT grant, nothing
    for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def upgrade() -> None:
    # 1. The tenant's page limit and its ceiling.
    op.add_column(
        "tenants",
        sa.Column(
            "max_pages",
            sa.Integer(),
            server_default=sa.text(str(DEFAULT_MAX_PAGES)),
            nullable=False,
        ),
        schema="assay",
    )
    op.add_column(
        "tenants",
        sa.Column(
            "max_pages_ceiling",
            sa.Integer(),
            server_default=sa.text(str(DEFAULT_CEILING)),
            nullable=False,
        ),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_tenants_max_pages"), "tenants", MAX_PAGES_CHECK, schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_tenants_max_pages_ceiling"), "tenants", CEILING_CHECK, schema="assay"
    )

    # 2. A tenant admin's change, as app_tenant, on its own row.
    op.execute(f"GRANT UPDATE (max_pages) ON assay.tenants TO {TENANT}")

    # 3. The worker's lookup.
    op.execute(f"GRANT SELECT ({LOOKUP_COLUMNS}) ON assay.tenants TO {OWNER}")
    op.execute(
        f"CREATE POLICY {LOOKUP_POLICY} ON assay.tenants AS PERMISSIVE FOR SELECT "
        f"TO {OWNER} USING (true)"
    )
    op.execute(WORKER_LIMITS)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")

    # 4. The master step view's one more number.
    _replace_view(VIEW_0013)

    # 5. When each AI call was made. Rows that exist get this migration's time and are marked
    #    estimated; then the default changes, so every later row is not.
    op.add_column(
        "ai_usage",
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        schema="assay",
    )
    op.add_column(
        "ai_usage",
        sa.Column("at_estimated", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        schema="assay",
    )
    op.alter_column(
        "ai_usage",
        "at_estimated",
        existing_type=sa.Boolean(),
        server_default=sa.text("false"),
        schema="assay",
    )
    # A better estimate where the document's events give one. The two policies below exist
    # only until the end of this function, inside the migration's own transaction.
    op.execute(
        f"CREATE POLICY {BACKFILL_POLICY} ON assay.ai_usage AS PERMISSIVE FOR ALL "
        "TO CURRENT_USER USING (true) WITH CHECK (true)"
    )
    op.execute(
        f"CREATE POLICY {BACKFILL_POLICY} ON assay.document_events AS PERMISSIVE FOR SELECT "
        "TO CURRENT_USER USING (true)"
    )
    op.execute(BACKFILL)
    op.execute(f"DROP POLICY {BACKFILL_POLICY} ON assay.document_events")
    op.execute(f"DROP POLICY {BACKFILL_POLICY} ON assay.ai_usage")
    op.create_index(
        "ix_ai_usage_tenant_id_at", "ai_usage", ["tenant_id", "at"], unique=False, schema="assay"
    )


def downgrade() -> None:
    op.drop_index("ix_ai_usage_tenant_id_at", table_name="ai_usage", schema="assay")
    op.drop_column("ai_usage", "at_estimated", schema="assay")
    op.drop_column("ai_usage", "at", schema="assay")

    _replace_view(VIEW_0012)

    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")
    op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.tenants")
    op.execute(f"REVOKE SELECT ({LOOKUP_COLUMNS}) ON assay.tenants FROM {OWNER}")  # noqa: S608  # nosec B608

    op.execute(f"REVOKE UPDATE (max_pages) ON assay.tenants FROM {TENANT}")  # nosec B608

    op.drop_constraint(
        op.f("ck_tenants_max_pages_ceiling"), "tenants", schema="assay", type_="check"
    )
    op.drop_constraint(op.f("ck_tenants_max_pages"), "tenants", schema="assay", type_="check")
    op.drop_column("tenants", "max_pages_ceiling", schema="assay")
    op.drop_column("tenants", "max_pages", schema="assay")
