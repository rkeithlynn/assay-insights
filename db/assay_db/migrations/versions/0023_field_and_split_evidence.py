"""Evidence of why a field was flagged and how each page was split (build step 6; owner,
2026-12-04).

Two columns, each one JSON value of numbers and fixed codes, with no text of a document:

1. **`extracted_fields.not_grounded_evidence`.** For a field that is not grounded: which
   rule refused it, which reading of the page its quote was compared with, how often the
   value's own writing is on the page, and how the quote differs from the page (how many
   of its pieces are there, the longest run that matches, the kind of the piece the run
   stops at, whether it is two runs and how far apart). Empty for a grounded field and
   for every row written before this revision. A check holds it to rows that are not
   grounded and to a JSON object.

2. **`document_parts.split_evidence`.** For each page of the part: whether a rule or the
   model placed it and which rule; the type the model gave and the type kept; whether the
   model quoted a title, and whether code counted it or which rule refused it; and which
   rule put the page in its part. Empty for every row written before this revision. A
   check holds it to a JSON array.

   What may be in either is the worker's and the API's to hold, through
   `assay_schemas.evidence`: every value is a number, a true or false, or one of a fixed
   list of codes. The database cannot say that of a JSON value; a test does, with a
   document's own words planted in what the worker reads.

**Two column grants, one for each:** `app_worker` may INSERT each new column, in the rows its
policies of 0014 already bind to its tenant, document and attempt. It can read neither.
`app_tenant` already has table-level SELECT, INSERT and UPDATE on both tables, which cover
the new columns; the API sends them in the document's diagnostic file, to tenant admins,
and in no other answer.

No new role, table, policy, function or view. Nothing is granted to `platform_reader`,
`platform_writer`, `platform_view_owner`, `pipeline_lookup`, `tss` or `audit_writer`: no
master role and no view in schema `platform` has either column.

Additive, and safe for the code already running: a worker from before this revision does
not name the new columns.

A downgrade drops the two columns with their checks.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-04 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
WORKER = "app_worker"

FIELDS = "extracted_fields"
FIELD_EVIDENCE = "not_grounded_evidence"
FIELD_EVIDENCE_CHECK = (
    "not_grounded_evidence IS NULL OR "
    "(grounded IS FALSE AND jsonb_typeof(not_grounded_evidence) = 'object')"
)
PARTS = "document_parts"
SPLIT_EVIDENCE = "split_evidence"
SPLIT_EVIDENCE_CHECK = "split_evidence IS NULL OR jsonb_typeof(split_evidence) = 'array'"


def upgrade() -> None:
    # 1. How a field that is not grounded differs from its page.
    op.add_column(
        FIELDS, sa.Column(FIELD_EVIDENCE, postgresql.JSONB(), nullable=True), schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_extracted_fields_not_grounded_evidence"),
        FIELDS,
        FIELD_EVIDENCE_CHECK,
        schema="assay",
    )
    op.execute(f"GRANT INSERT ({FIELD_EVIDENCE}) ON assay.{FIELDS} TO {WORKER}")

    # 2. How each page of a part came to be in it.
    op.add_column(
        PARTS, sa.Column(SPLIT_EVIDENCE, postgresql.JSONB(), nullable=True), schema="assay"
    )
    op.create_check_constraint(
        op.f("ck_document_parts_split_evidence"), PARTS, SPLIT_EVIDENCE_CHECK, schema="assay"
    )
    op.execute(f"GRANT INSERT ({SPLIT_EVIDENCE}) ON assay.{PARTS} TO {WORKER}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({SPLIT_EVIDENCE}) ON assay.{PARTS} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_document_parts_split_evidence"), PARTS, schema="assay", type_="check"
    )
    op.drop_column(PARTS, SPLIT_EVIDENCE, schema="assay")

    op.execute(f"REVOKE INSERT ({FIELD_EVIDENCE}) ON assay.{FIELDS} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_extracted_fields_not_grounded_evidence"), FIELDS, schema="assay", type_="check"
    )
    op.drop_column(FIELDS, FIELD_EVIDENCE, schema="assay")
