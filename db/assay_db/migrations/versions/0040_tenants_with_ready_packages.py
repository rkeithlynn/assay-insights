"""Temporary packages, slice 3, part 2d (owner, 2026-12-27): which tenants have a ready
package, so that the sweeper can start the read of one that has not been read.

One function, **`pipeline.tenants_with_ready_packages()`**, owned by `pipeline_lookup`,
SECURITY DEFINER with a fixed search_path: the tenants that have a package whose every file
scanned clean and which has not ended (`ready`). **Tenant IDs and nothing else.**

- **It reads `packages (tenant_id, status)` and no other table.** Whether a ready package
  has been read, has a live grant, or has been tried too often is decided in the tenant's
  own session, which reads its own rows. So a tenant is looked at on every sweep while it
  has a ready package, read or not, and nothing is done for it once the package is read.
- It does not read `package_reads` or `package_grants`: the lookup's owner gains no column.

**New grants and read paths** (each stated to the owner with the change):
- `app_tenant`: EXECUTE on the function. The pipeline's Lambdas sign in as it; the sweeper
  asks it with no tenant set, as it asks the other lookups.
- `pipeline_lookup`: nothing new. The two columns were granted by 0037.
- No table, column, policy or role changes.

Additive, and safe for the code already running: the code before it names none of this.

A downgrade drops the function.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-27 23:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
LOOKUP = "pipeline_lookup"

WITH_READY = "pipeline.tenants_with_ready_packages()"
TENANTS_WITH_READY = """
CREATE FUNCTION pipeline.tenants_with_ready_packages() RETURNS SETOF uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT DISTINCT p.tenant_id FROM assay.packages p WHERE p.status = 'ready'
$$
"""


def upgrade() -> None:
    op.execute(TENANTS_WITH_READY)
    op.execute(f"REVOKE ALL ON FUNCTION {WITH_READY} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {WITH_READY} TO {TENANT}")
    op.execute(f"ALTER FUNCTION {WITH_READY} OWNER TO {LOOKUP}")


def downgrade() -> None:
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION IF EXISTS {WITH_READY}")
    op.execute("RESET ROLE")
