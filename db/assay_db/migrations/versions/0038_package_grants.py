"""Temporary packages, slice 3, part 1 (owner, 2026-12-27): who may read a ready package.

"Nothing reads an uploaded file before its scan verdict is clean." This revision makes that
a storage control: a session that reads a package's files is issued only against a grant,
and a grant counts only while its package is `ready`, which a package is only when every
one of its files scanned clean.

1. **`package_grants`**: one row for each run of the worker task that reads one package,
   written by the pipeline (as `app_tenant`) just before the task starts. It holds the
   SHA-256 of a random token, never the token. A grant is live while it has not ended and
   has not expired. Forced row-level security. `app_tenant`: SELECT and INSERT, and UPDATE
   of `ended_at` alone: a grant can be ended and never extended.
2. **`pipeline.package_grant(package, token_hash)`**, for the Tenant Storage Service
   (`tss`): the tenant of a live grant for a package that is `ready`. A tenant ID and
   nothing else; nothing for anything else. This is how the storage service learns whose
   the package is: from this row, never from the caller.

**New grants and read paths** (each stated to the owner with the change):
- `app_tenant`: SELECT and INSERT on `package_grants`, its own tenant's rows; UPDATE of
  `ended_at`; no DELETE.
- `pipeline_lookup`: SELECT on five columns of `package_grants` (with a read policy) and
  on `packages.id`.
- `tss`: EXECUTE on `pipeline.package_grant`.
- No master role, no worker role and no view in schema `platform` has the table. The
  worker's database role gets nothing here: it presents its token to the storage service
  only.

Additive, and safe for the code already running: the code before it names none of this.

A downgrade drops the function and the table. A grant is a short-lived permission, so
nothing of record is lost.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-27 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
LOOKUP = "pipeline_lookup"
TSS = "tss"
OWN = "tenant_id = assay.current_tenant_id()"
TABLE = "package_grants"

LOOKUP_GRANT_COLUMNS = "tenant_id, package_id, token_hash, expires_at, ended_at"
LOOKUP_PACKAGE_COLUMNS = "id"

SIGNATURE = "pipeline.package_grant(uuid, text)"
# A live grant, for a package that is ready: every one of its files scanned clean, and it
# has not ended. A package that is uploading, refused, withdrawn or expired has no answer.
PACKAGE_GRANT = """
CREATE FUNCTION pipeline.package_grant(p_package uuid, p_token_hash text) RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT g.tenant_id
      FROM assay.package_grants g
      JOIN assay.packages p ON p.tenant_id = g.tenant_id AND p.id = g.package_id
     WHERE g.package_id = p_package
       AND g.token_hash = p_token_hash
       AND g.ended_at IS NULL
       AND g.expires_at > now()
       AND p.status = 'ready'
$$
"""


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_package_grants_token_hash")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_id"],
            ["assay.packages.tenant_id", "assay.packages.id"],
            name=op.f("fk_package_grants_tenant_id_package_id_packages"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_package_grants_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_package_grants")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_package_grants_token_hash")),
        schema="assay",
    )
    op.create_index(op.f("ix_package_grants_tenant_id"), TABLE, ["tenant_id"], schema="assay")
    op.create_index(
        "ix_package_grants_tenant_id_package_id",
        TABLE,
        ["tenant_id", "package_id"],
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY app_tenant_own_tenant ON assay.{TABLE} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT, INSERT ON assay.{TABLE} TO {TENANT}")
    op.execute(f"GRANT UPDATE (ended_at) ON assay.{TABLE} TO {TENANT}")

    op.execute(
        f"CREATE POLICY pipeline_lookup_read ON assay.{TABLE} AS PERMISSIVE FOR SELECT "
        f"TO {LOOKUP} USING (true)"
    )
    op.execute(f"GRANT SELECT ({LOOKUP_GRANT_COLUMNS}) ON assay.{TABLE} TO {LOOKUP}")
    op.execute(f"GRANT SELECT ({LOOKUP_PACKAGE_COLUMNS}) ON assay.packages TO {LOOKUP}")
    op.execute(PACKAGE_GRANT)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {TSS}")
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO {LOOKUP}")


def downgrade() -> None:
    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE SELECT ({LOOKUP_PACKAGE_COLUMNS}) ON assay.packages FROM {LOOKUP}")  # noqa: S608  # nosec B608
    op.execute(f"DROP POLICY IF EXISTS pipeline_lookup_read ON assay.{TABLE}")
    op.execute(f"DROP POLICY IF EXISTS app_tenant_own_tenant ON assay.{TABLE}")
    op.drop_index("ix_package_grants_tenant_id_package_id", table_name=TABLE, schema="assay")
    op.drop_index(op.f("ix_package_grants_tenant_id"), table_name=TABLE, schema="assay")
    op.drop_table(TABLE, schema="assay")
