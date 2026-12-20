"""How long a question took, step by step (owner, 2026-12-19).

Nothing timed a question: no column held a duration, and no log line had one.

1. **`chat_audit` gains three whole numbers of milliseconds**, each empty or zero and up:
   - `db_wait_ms`: from the request reaching the API's caller check until the database had
     answered it (a session opened and the account check read). It is where a database that
     was resuming shows.
   - `search_ms`: the question's embedding call and the vector query.
   - `total_ms`: from the request reaching the caller check until the answer was stored and
     ready to send.
2. **`ai_usage` gains `duration_ms`**: how long the call (or the calls) of that row took, as
   the caller measured it. Empty for every row written before this revision, and for a row
   whose writer does not record it.

**Numbers only.** No question, no document content and no name is in any of the four.

**No grant, no policy, no role, no view.**
- `app_tenant` reads and writes the new columns by the table-level grants it holds on both
  tables since 0001: the API writes them for its own tenant's questions.
- **`app_worker` cannot write `ai_usage.duration_ms`**: its INSERT on that table is by
  column (0012, 0014), and this revision adds none. A document's model calls therefore have
  no duration yet. Recording them is one column grant, left for the owner's decision.
- No master role, no lookup role and no view in schema `platform` has any of the four:
  `platform.ai_usage_totals_v` (0027) is as it was.

Additive, and safe for the code already running: the code before it names none of the
columns. **The code that comes with it does**: until this revision is in, asking a question
fails at its audit row.

A downgrade drops the four columns and their two checks. The numbers are lost with it.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-19 21:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose.
QUESTIONS = "chat_audit"
USAGE = "ai_usage"
TIMINGS = ("db_wait_ms", "search_ms", "total_ms")
DURATION = "duration_ms"
TIMINGS_CHECK = " AND ".join(f"({column} IS NULL OR {column} >= 0)" for column in TIMINGS)
DURATION_CHECK = f"{DURATION} IS NULL OR {DURATION} >= 0"


def upgrade() -> None:
    for column in TIMINGS:
        op.add_column(QUESTIONS, sa.Column(column, sa.Integer(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_chat_audit_timings"), QUESTIONS, TIMINGS_CHECK, schema="assay"
    )
    op.add_column(USAGE, sa.Column(DURATION, sa.Integer(), nullable=True), schema="assay")
    op.create_check_constraint(op.f("ck_ai_usage_duration"), USAGE, DURATION_CHECK, schema="assay")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_ai_usage_duration"), USAGE, schema="assay", type_="check")
    op.drop_column(USAGE, DURATION, schema="assay")
    op.drop_constraint(op.f("ck_chat_audit_timings"), QUESTIONS, schema="assay", type_="check")
    for column in reversed(TIMINGS):
        op.drop_column(QUESTIONS, column, schema="assay")
