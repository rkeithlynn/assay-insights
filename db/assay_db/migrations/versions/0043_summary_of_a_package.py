"""The Envelope summary of a draft package (owner, 2026-12-27)

A summary is of one stored document, or of one draft package's envelope, and never of both:

- `envelope_summaries.package_id`: the package. `document_id` and `attempt` may be empty,
  and are for exactly the summaries of a package (`ck_envelope_summaries_subject`).
- `envelope_summaries.result_key`: where a package's summary is kept, word for word as a
  signer would be given it: `summary/{package}/{summary}.json` in the tenant's cases
  bucket, and nowhere else (`ck_envelope_summaries_result_key`). **A stored document's
  summary has none: its words are kept nowhere, as before.** A complete summary of a
  package always has one.

**No word of a summary is in the database**: a key is IDs only.

**New grants and read paths**: none by a grant. `app_tenant` reads and writes the two
columns by the table-level SELECT and INSERT it holds since 0036, its own tenant's rows
only, and changes neither afterwards. No other role and no view has them.

Additive for the code already running: every row it writes names a document and its
attempt. **The code that comes with it names the columns**: until this revision is in, the
Envelope summary's routes fail.

A downgrade drops the two columns and makes the two others required again; the database
refuses it while a summary of a package exists.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-28 05:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose.
TABLE = "envelope_summaries"
FOREIGN_KEY = "fk_envelope_summaries_tenant_id_package_id_packages"
SUBJECT = "ck_envelope_summaries_subject"
RESULT_KEY = "ck_envelope_summaries_result_key"
INDEX = "ix_envelope_summaries_tenant_id_package_id"
ONE_SUBJECT = (
    "(package_id IS NULL) = (document_id IS NOT NULL) AND (document_id IS NULL) = (attempt IS NULL)"
)
RECORD_IN_ITS_PLACE = (
    "CASE WHEN package_id IS NULL THEN result_key IS NULL "
    "WHEN result_key IS NULL THEN status = 'failed' "
    "ELSE result_key = 'summary/' || package_id::text || '/' || id::text || '.json' END"
)


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("package_id", sa.UUID(), nullable=True), schema="assay")
    op.add_column(TABLE, sa.Column("result_key", sa.Text(), nullable=True), schema="assay")
    op.alter_column(TABLE, "document_id", nullable=True, schema="assay")
    op.alter_column(TABLE, "attempt", nullable=True, schema="assay")
    op.create_foreign_key(
        op.f(FOREIGN_KEY),
        TABLE,
        "packages",
        ["tenant_id", "package_id"],
        ["tenant_id", "id"],
        source_schema="assay",
        referent_schema="assay",
    )
    op.create_check_constraint(op.f(SUBJECT), TABLE, ONE_SUBJECT, schema="assay")
    op.create_check_constraint(op.f(RESULT_KEY), TABLE, RECORD_IN_ITS_PLACE, schema="assay")
    op.create_index(INDEX, TABLE, ["tenant_id", "package_id"], schema="assay")


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE, schema="assay")
    op.drop_constraint(op.f(RESULT_KEY), TABLE, schema="assay", type_="check")
    op.drop_constraint(op.f(SUBJECT), TABLE, schema="assay", type_="check")
    op.drop_constraint(op.f(FOREIGN_KEY), TABLE, schema="assay", type_="foreignkey")
    op.alter_column(TABLE, "attempt", nullable=False, schema="assay")
    op.alter_column(TABLE, "document_id", nullable=False, schema="assay")
    op.drop_column(TABLE, "result_key", schema="assay")
    op.drop_column(TABLE, "package_id", schema="assay")
