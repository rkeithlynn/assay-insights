"""A value grounded by its place under its label, and a check of the label a value is
stored under (build step 6; owner, 2026-12-06).

1. **`extracted_fields.grounded_by` may also be `position`**: a value whose quote joins a
   label in a row of labels to the value printed under it in the next row, which the
   worker found under that label by the words' boxes (`positions.header_pair`). The check
   of 0017 is replaced by one that admits the third code and nothing else.

2. **`extracted_fields.label_check`**: for a grounded value whose quote is on its page,
   whether the label it is stored under is the one beside, directly above or directly
   below it (`positions.label_check`), as one fixed code: `label_matches`,
   `another_label` (a reason for review), `no_label_near`, `in_running_text`,
   `positions_not_known`. Empty for every other row and every row written before this
   revision. A check holds it to those codes and to grounded rows.

**One column grant:** `app_worker` may INSERT `label_check`, in the rows its policies of
0014 already bind to its tenant, document and attempt. It can read it no more than any
other column. `app_tenant` already has table-level SELECT, INSERT and UPDATE on the table,
which cover the new column; the API sends it on each field of the document's panel and in
its diagnostic file. No master role and no view in schema `platform` has it.

No new role, table, policy, function or view.

Additive, and safe for the code already running: a worker from before this revision writes
`quote` or `page` and does not name the new column.

A downgrade drops the column and puts the check of 0017 back. The database refuses it while
a row holds `position`.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-06 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKER = "app_worker"
TABLE = "extracted_fields"
GROUNDED_BY = "ck_extracted_fields_grounded_by"
GROUNDED_BY_WAS = "grounded_by IS NULL OR (grounded IS TRUE AND grounded_by IN ('quote', 'page'))"
GROUNDED_BY_NOW = (
    "grounded_by IS NULL OR (grounded IS TRUE AND grounded_by IN ('quote', 'page', 'position'))"
)
LABEL_CHECK = "label_check"
LABEL_CHECKS = (
    "label_matches",
    "another_label",
    "no_label_near",
    "in_running_text",
    "positions_not_known",
    "own_label_not_printed",
)
LABEL_CHECK_CHECK = (
    "label_check IS NULL OR (grounded IS TRUE AND label_check IN ("
    + ", ".join(f"'{code}'" for code in LABEL_CHECKS)
    + "))"
)


def upgrade() -> None:
    # 1. A third way a value is grounded.
    op.drop_constraint(op.f(GROUNDED_BY), TABLE, schema="assay", type_="check")
    op.create_check_constraint(op.f(GROUNDED_BY), TABLE, GROUNDED_BY_NOW, schema="assay")

    # 2. The label a value is stored under, checked by the words' boxes.
    op.add_column(TABLE, sa.Column(LABEL_CHECK, sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_extracted_fields_label_check"), TABLE, LABEL_CHECK_CHECK, schema="assay"
    )
    op.execute(f"GRANT INSERT ({LABEL_CHECK}) ON assay.{TABLE} TO {WORKER}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({LABEL_CHECK}) ON assay.{TABLE} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_extracted_fields_label_check"), TABLE, schema="assay", type_="check"
    )
    op.drop_column(TABLE, LABEL_CHECK, schema="assay")
    op.drop_constraint(op.f(GROUNDED_BY), TABLE, schema="assay", type_="check")
    op.create_check_constraint(op.f(GROUNDED_BY), TABLE, GROUNDED_BY_WAS, schema="assay")
