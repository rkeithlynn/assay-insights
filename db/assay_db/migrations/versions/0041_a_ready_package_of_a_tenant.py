"""Draft packages (owner, 2026-12-27): whether a tenant has a ready package with an ID, so
that the storage service hands out what was read from a package only while it is ready.

One function, **`pipeline.package_is_ready(tenant, package)`**, for the Tenant Storage Service
(`tss`), owned by `pipeline_lookup`, SECURITY DEFINER with a fixed search_path. **True or
false and nothing else**: true only for a package of that tenant whose every file scanned
clean and which has not ended. A package that is uploading, refused, withdrawn or expired,
another tenant's package and an unknown one all answer false.

**New grants and read paths** (each stated to the owner with the change):
- `tss`: EXECUTE on the function.
- `pipeline_lookup`: nothing new. It reads `packages (tenant_id, id, status)`, granted by
  0037 and 0038.
- No table, column, policy or role changes.

Additive, and safe for the code already running: the code before it names none of this.

A downgrade drops the function.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-28 03:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TSS = "tss"
LOOKUP = "pipeline_lookup"

SIGNATURE = "pipeline.package_is_ready(uuid, uuid)"
PACKAGE_IS_READY = """
CREATE FUNCTION pipeline.package_is_ready(p_tenant uuid, p_package uuid) RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM assay.packages p
         WHERE p.tenant_id = p_tenant AND p.id = p_package AND p.status = 'ready'
    )
$$
"""


def upgrade() -> None:
    op.execute(PACKAGE_IS_READY)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {TSS}")
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO {LOOKUP}")


def downgrade() -> None:
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("RESET ROLE")
