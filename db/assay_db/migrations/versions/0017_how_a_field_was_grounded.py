"""How a grounded field's value was found on its page (build step 6; owner, 2026-12-01).

`extracted_fields.grounded_by`: `quote` when the two grounding rules held (the quote is on
the named page and confirms the value), `page` when they did not and the looser check found
the value on the page itself. Empty for a field that is not grounded, and for every row
written before this revision.

It is what lets the tenant's panel put a note on exactly the fields the looser check
grounded ("To check / Notes"): nothing else stored for a field says how it was grounded. A
check holds it to those two values, and to grounded fields only.

**One grant:** `app_worker` may INSERT the new column, in the rows its policy of 0014 already
binds to its tenant, document and attempt. It cannot read it. `app_tenant` already has
table-level SELECT, INSERT and UPDATE on `extracted_fields`, which cover it.

No new role, table, policy or function. No view in schema `platform` has the column, and
nothing is granted to `platform_reader`, `platform_writer`, `platform_view_owner`,
`pipeline_lookup`, `tss` or `audit_writer`.

A downgrade drops the column, and with it how each field was grounded; `grounded` itself
stays.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-01 21:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKER = "app_worker"
TABLE = "extracted_fields"
COLUMN = "grounded_by"
CHECK = "grounded_by IS NULL OR (grounded IS TRUE AND grounded_by IN ('quote', 'page'))"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_extracted_fields_grounded_by"), TABLE, CHECK, schema="assay"
    )
    op.execute(f"GRANT INSERT ({COLUMN}) ON assay.{TABLE} TO {WORKER}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({COLUMN}) ON assay.{TABLE} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_extracted_fields_grounded_by"), TABLE, schema="assay", type_="check"
    )
    op.drop_column(TABLE, COLUMN, schema="assay")
