"""The audit row of a list answer: what answered the question, the plan as codes, the counts

Owner, 2026-12-22 (asked for), 2026-12-23 (the proposal, `proposals/list-answer-audit-row.md`)
and 2026-12-25 (built: the counts, a refused plan's code, and the listed documents' IDs, at
most 50).

A question that code answered over every ready document (a list, a count or a filter) left
no lasting record in the database that it was answered that way: the plan was with the
answer in the tenant's bucket, beside its values, and its codes were in a log line kept 30
days. Five columns on `chat_audit`, each empty for a question asked before this revision:

1. **`answered_by`**: `passages` (the model's answer from the search) or `list` (code's
   answer from a plan).
2. **`list_plan`**, for a list only: the plan as codes (`assay_schemas.listaudit.PlanRecord`):
   each field by its form's fixed type and its own fixed name, the comparison, the kind,
   the sort, and whether only the first of the order was asked for. **No value.**
3. **`list_counts`**, for a list only: the answer's numbers (`CountsRecord`).
4. **`listed_doc_ids`**, for a list only: the IDs of the documents the answer listed, in
   the answer's order, at most 50. IDs, no name. (`retrieved_doc_ids` keeps the documents
   of the search's passages, which a list answer did not use.)
5. **`plan_refused`**: one of ten fixed codes, when the model's plan was refused and the
   question was asked once more without the list tool. The answer is then `passages`.

**No grant, no policy, no view, no function.** `app_tenant` writes the row under the
table-level grant it has always held. No master role, no lookup role and no view in schema
`platform` has any of the five (a test holds it). No route returns them.

The database checks the shape only: which columns go together, that the two records are
JSON objects, the fixed words, and the 50. What is inside a record is held by the shared
classes, which are the only way the API makes one.

Additive, and safe for the code already running: the code before it names none of the five.
**The code that comes with it does**: until this revision is in, asking a question fails
(its audit row names the new columns), as it did until `0030`.

A downgrade drops the five columns and their checks. What they held is lost with it.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-25 20:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose.
QUESTIONS = "chat_audit"
ANSWERED_BY = ("passages", "list")
REFUSALS = (
    "nothing_asked",
    "too_many_conditions",
    "no_field",
    "unknown_field",
    "kinds_differ",
    "unknown_comparison",
    "comparison_not_for_kind",
    "value_not_read",
    "sort_incomplete",
    "first_without_sort",
)
MAX_LISTED = 50
COLUMNS = ("answered_by", "list_plan", "list_counts", "listed_doc_ids", "plan_refused")


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


ANSWERED_BY_CHECK = _one_of("answered_by", ANSWERED_BY)
# The three of a list answer are there together, for a list and for nothing else.
LIST_CHECK = (
    "(answered_by IS NOT DISTINCT FROM 'list') = (list_plan IS NOT NULL) "
    "AND (list_plan IS NULL) = (list_counts IS NULL) "
    "AND (list_plan IS NULL) = (listed_doc_ids IS NULL) "
    "AND (list_plan IS NULL OR jsonb_typeof(list_plan) = 'object') "
    "AND (list_counts IS NULL OR jsonb_typeof(list_counts) = 'object') "
    f"AND (listed_doc_ids IS NULL OR cardinality(listed_doc_ids) <= {MAX_LISTED})"
)
REFUSED_CHECK = (
    f"plan_refused IS NULL OR ({_one_of('plan_refused', REFUSALS)} "
    "AND answered_by IS NOT DISTINCT FROM 'passages')"
)
CHECKS = {
    "ck_chat_audit_answered_by": ANSWERED_BY_CHECK,
    "ck_chat_audit_list_answer": LIST_CHECK,
    "ck_chat_audit_plan_refused": REFUSED_CHECK,
}


def upgrade() -> None:
    op.add_column(QUESTIONS, sa.Column("answered_by", sa.Text(), nullable=True), schema="assay")
    op.add_column(
        QUESTIONS, sa.Column("list_plan", postgresql.JSONB(), nullable=True), schema="assay"
    )
    op.add_column(
        QUESTIONS, sa.Column("list_counts", postgresql.JSONB(), nullable=True), schema="assay"
    )
    op.add_column(
        QUESTIONS,
        sa.Column("listed_doc_ids", postgresql.ARRAY(sa.UUID()), nullable=True),
        schema="assay",
    )
    op.add_column(QUESTIONS, sa.Column("plan_refused", sa.Text(), nullable=True), schema="assay")
    for name, check in CHECKS.items():
        op.create_check_constraint(op.f(name), QUESTIONS, check, schema="assay")


def downgrade() -> None:
    for name in reversed(CHECKS):
        op.drop_constraint(op.f(name), QUESTIONS, schema="assay", type_="check")
    for column in reversed(COLUMNS):
        op.drop_column(QUESTIONS, column, schema="assay")
