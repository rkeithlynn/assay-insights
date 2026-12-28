"""Contract Analysis on a draft package (owner, 2026-12-27)

`analyses.package_id`: the draft package an analysis read, or none for an analysis of stored
documents. A foreign key over (tenant, package). An analysis of a package has no
`analysis_documents` row: a package's files are never documents.

**A draft's commentary is never in the archive bucket, and the database holds it** (the
check `ck_analyses_package`): an analysis of a package has its record at exactly
`commentary/{package}/{analysis}.json`, a key of the tenant's cases bucket, or none; and an
analysis of stored documents never has a key there.

**New grants and read paths**: none by a grant. `app_tenant` reads and writes the column by
the table-level SELECT and INSERT it holds on `analyses` since 0033, its own tenant's rows
only, and cannot change it afterwards (it holds no UPDATE there). No master role, no lookup
role, no worker role and no view in schema `platform` has it.

Additive, and safe for the code already running: every existing row and every row the code
before it writes has no package. **The code that comes with it names the column**: until this
revision is in, the Contract Analysis routes fail.

A downgrade drops the column. It loses which package an analysis read, and nothing else.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-28 04:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose.
TABLE = "analyses"
FOREIGN_KEY = "fk_analyses_tenant_id_package_id_packages"
CHECK = "ck_analyses_package"
RECORD_IN_ITS_PLACE = (
    "result_key IS NULL OR CASE WHEN package_id IS NULL "
    "THEN result_key NOT LIKE 'commentary/%' "
    "ELSE result_key = 'commentary/' || package_id::text || '/' || id::text || '.json' END"
)


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("package_id", sa.UUID(), nullable=True), schema="assay")
    # Every existing row has no package, so the key finds nothing to compare: no policy for
    # `migrator` is needed (0028 has why one can be).
    op.create_foreign_key(
        op.f(FOREIGN_KEY),
        TABLE,
        "packages",
        ["tenant_id", "package_id"],
        ["tenant_id", "id"],
        source_schema="assay",
        referent_schema="assay",
    )
    op.create_check_constraint(op.f(CHECK), TABLE, RECORD_IN_ITS_PLACE, schema="assay")
    op.create_index(
        "ix_analyses_tenant_id_package_id", TABLE, ["tenant_id", "package_id"], schema="assay"
    )


def downgrade() -> None:
    op.drop_index("ix_analyses_tenant_id_package_id", table_name=TABLE, schema="assay")
    op.drop_constraint(op.f(CHECK), TABLE, schema="assay", type_="check")
    op.drop_constraint(op.f(FOREIGN_KEY), TABLE, schema="assay", type_="foreignkey")
    op.drop_column(TABLE, "package_id", schema="assay")
