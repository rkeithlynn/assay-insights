"""A field the windows of a long form gave different values for (build step 6; owner,
2026-12-01).

`extracted_fields.parts_disagreed`: true when a form too long for one call was read in
several windows and they gave different values for a field the form has once. The row holds
the winning window's value. False for every other field, and for every row written before this
revision.

It is what lets the tenant's panel put the note on that field's own row ("To check / Notes"),
so that the step's note and the rows agree: before, the disagreement was said only under the
step, as a low confidence that no row showed.

**One grant:** `app_worker` may INSERT the new column, in the rows its policy of 0014 already
binds to its tenant, document and attempt. It cannot read it. `app_tenant` already has
table-level SELECT, INSERT and UPDATE on `extracted_fields`, which cover it.

No new role, table, policy or function. No view in schema `platform` has the column, and
nothing is granted to `platform_reader`, `platform_writer`, `platform_view_owner`,
`pipeline_lookup`, `tss` or `audit_writer`.

Additive, and safe for the code already running: a worker that does not name the column
writes false.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-01 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKER = "app_worker"
TABLE = "extracted_fields"
COLUMN = "parts_disagreed"


def upgrade() -> None:
    op.add_column(
        TABLE,
        sa.Column(COLUMN, sa.Boolean(), server_default=sa.text("false"), nullable=False),
        schema="assay",
    )
    op.execute(f"GRANT INSERT ({COLUMN}) ON assay.{TABLE} TO {WORKER}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({COLUMN}) ON assay.{TABLE} FROM {WORKER}")
    op.drop_column(TABLE, COLUMN, schema="assay")
