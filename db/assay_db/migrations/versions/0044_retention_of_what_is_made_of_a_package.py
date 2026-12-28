"""How long what is made from a draft package is kept, and the record of its removal
(owner, 2026-12-27)

1. **`tenants.commentary_retention_days`**: how long a tenant keeps the commentary of a
   Contract Analysis of a draft package, set by its admin. 396 days (13 months) unless the
   admin chooses fewer; **never under 1 and never over 396, for every role**: a check on
   the table. The Envelope summary has its own (`summary_retention_days`, 0036).

2. **`record_removals`**: one row for each commentary or summary of a draft package that was
   removed from the tenant's cases bucket **and seen gone**: which kind, whose record, of
   which package, when. IDs, a fixed code and a time. Insert-only: nothing changes or
   deletes one. The analysis's or the summary's own row stays as it is, with its counts and
   codes and no word of either.

3. **`pipeline.tenants_with_records_past_period(as_of)`**: the tenants that have such a
   record older than their own period and not yet removed, as tenant IDs and nothing else,
   so that the sweeper knows where to look. Owned by `pipeline_lookup` like its siblings.

**New grants and read paths** (each stated to the owner with the change):
- `app_tenant`: SELECT and INSERT on `record_removals`, its own tenant's rows; UPDATE of
  `tenants.commentary_retention_days` on its own row; EXECUTE on the function.
- `pipeline_lookup`: SELECT on five columns of `analyses` and of `envelope_summaries`
  (`tenant_id`, `id`, `package_id`, `requested_at`, `result_key`), three of
  `record_removals` (`tenant_id`, `kind`, `record_id`) and the two periods of `tenants`,
  with a read policy on each of the three tables it did not read before. It cannot sign in:
  only its functions read with its rights. A key is IDs only.
- `platform_reader` and `platform_writer`: the new period, under the SELECT on the whole of
  `tenants` they have held since 0001 (as they read the two other periods). A number of days;
  no route or view shows it.
- No other role and no view in schema `platform` has any of it.

Additive, and safe for the code already running: the code before it names none of this.
**The sweeper and the retention routes that come with it do.**

A downgrade drops the function, the table and the column. The record of removals is lost
with it; nothing removed comes back.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-28 05:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
LOOKUP = "pipeline_lookup"
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
LOOKUP_POLICY = "pipeline_lookup_read"

TABLE = "record_removals"
PERIOD = "commentary_retention_days"
MOST = 396
RECORDS = ("analyses", "envelope_summaries")
RECORD_COLUMNS = "tenant_id, id, package_id, requested_at, result_key"
REMOVAL_COLUMNS = "tenant_id, kind, record_id"
PERIOD_COLUMNS = "commentary_retention_days, summary_retention_days"

SIGNATURE = "pipeline.tenants_with_records_past_period(timestamptz)"
TENANTS_WITH_RECORDS = """
CREATE FUNCTION pipeline.tenants_with_records_past_period(as_of timestamptz)
RETURNS SETOF uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT t.id
      FROM assay.tenants t
     WHERE EXISTS (
               SELECT 1 FROM assay.analyses a
                WHERE a.tenant_id = t.id AND a.package_id IS NOT NULL
                  AND a.result_key IS NOT NULL
                  AND a.requested_at
                      + make_interval(days => t.commentary_retention_days) <= as_of
                  AND NOT EXISTS (
                      SELECT 1 FROM assay.record_removals r
                       WHERE r.tenant_id = a.tenant_id AND r.kind = 'commentary'
                         AND r.record_id = a.id))
        OR EXISTS (
               SELECT 1 FROM assay.envelope_summaries s
                WHERE s.tenant_id = t.id AND s.package_id IS NOT NULL
                  AND s.result_key IS NOT NULL
                  AND s.requested_at
                      + make_interval(days => t.summary_retention_days) <= as_of
                  AND NOT EXISTS (
                      SELECT 1 FROM assay.record_removals r
                       WHERE r.tenant_id = s.tenant_id AND r.kind = 'summary'
                         AND r.record_id = s.id))
$$
"""


def upgrade() -> None:
    # 1. The rule and its limits.
    op.add_column(
        "tenants",
        sa.Column(PERIOD, sa.Integer(), server_default=sa.text(str(MOST)), nullable=False),
        schema="assay",
    )
    op.create_check_constraint(
        op.f(f"ck_tenants_{PERIOD}"), "tenants", f"{PERIOD} BETWEEN 1 AND {MOST}", schema="assay"
    )
    op.execute(f"GRANT UPDATE ({PERIOD}) ON assay.tenants TO {TENANT}")

    # 2. The record of a removal.
    op.create_table(
        TABLE,
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.UUID(), nullable=False),
        sa.Column(
            "removed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('commentary', 'summary')", name=op.f(f"ck_{TABLE}_kind")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f(f"fk_{TABLE}_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_id"],
            ["assay.packages.tenant_id", "assay.packages.id"],
            name=op.f(f"fk_{TABLE}_tenant_id_package_id_packages"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "kind", "record_id", name=op.f(f"pk_{TABLE}")),
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{TABLE} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT, INSERT ON assay.{TABLE} TO {TENANT}")

    # 3. Where the sweeper looks.
    for table in (*RECORDS, TABLE):
        op.execute(
            f"CREATE POLICY {LOOKUP_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {LOOKUP} USING (true)"
        )
    for table in RECORDS:
        op.execute(f"GRANT SELECT ({RECORD_COLUMNS}) ON assay.{table} TO {LOOKUP}")
    op.execute(f"GRANT SELECT ({REMOVAL_COLUMNS}) ON assay.{TABLE} TO {LOOKUP}")
    op.execute(f"GRANT SELECT ({PERIOD_COLUMNS}) ON assay.tenants TO {LOOKUP}")
    op.execute(TENANTS_WITH_RECORDS)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {TENANT}")
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO {LOOKUP}")


def downgrade() -> None:
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE SELECT ({PERIOD_COLUMNS}) ON assay.tenants FROM {LOOKUP}")  # noqa: S608  # nosec B608
    for table in RECORDS:
        op.execute(f"REVOKE SELECT ({RECORD_COLUMNS}) ON assay.{table} FROM {LOOKUP}")  # noqa: S608  # nosec B608
        op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.{table}")
    op.drop_table(TABLE, schema="assay")
    op.execute(f"REVOKE UPDATE ({PERIOD}) ON assay.tenants FROM {TENANT}")
    op.drop_constraint(op.f(f"ck_tenants_{PERIOD}"), "tenants", schema="assay", type_="check")
    op.drop_column("tenants", PERIOD, schema="assay")
