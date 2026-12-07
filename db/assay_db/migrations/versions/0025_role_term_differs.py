"""A party bound to another role by a defined term: one more label-check code.

Revision ID: 0025
Revises: 0024

Owner, 2026-12-06 (build step 6): a general form's party whose value is bound by a defined
term (`NAME (the "Borrower")`) to another role than its label names reads
`role_term_differs` in `extracted_fields.label_check`, a reason for review of its own. The
column, its grant (INSERT for `app_worker`, migration 0024) and its readers are unchanged:
only the check of its values widens by one code. A downgrade is refused by the database
while a row holds the new code.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "extracted_fields"
NAME = "ck_extracted_fields_label_check"
WAS = (
    "label_matches",
    "another_label",
    "no_label_near",
    "in_running_text",
    "positions_not_known",
    "own_label_not_printed",
)
NOW = (*WAS, "role_term_differs")


def check(codes: Sequence[str]) -> str:
    return (
        "label_check IS NULL OR (grounded IS TRUE AND label_check IN ("
        + ", ".join(f"'{code}'" for code in codes)
        + "))"
    )


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), TABLE, schema="assay", type_="check")
    op.create_check_constraint(op.f(NAME), TABLE, check(NOW), schema="assay")


def downgrade() -> None:
    op.drop_constraint(op.f(NAME), TABLE, schema="assay", type_="check")
    op.create_check_constraint(op.f(NAME), TABLE, check(WAS), schema="assay")
