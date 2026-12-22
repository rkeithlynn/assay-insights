"""Typed values beside the stored text, and the record of stale vectors removed (owner,
2026-12-21, decisions 1c and 1d).

**The stored text stays the contract** (owner, 2026-11-30 and 2026-12-21): an extracted
value is stored as text in its kind's form, and nothing here changes one. What is new is
read from that text.

1. **`extracted_fields.kind`**: what kind of value the row holds, one of the six kinds
   (`text`, `date`, `amount`, `integer`, `code`, `percent`), written by the worker with the
   row. Until now the kind was known only from the form's schema in code. Empty for a row
   whose field no list names.
   - **Rows already stored are filled in here**, from their part's form type and their
     field's name, by the lists frozen below (a general form's `amount: ...` is an amount, a
     loan application's `loan_amount` is an amount, and so on). `migrator` sees no tenant's
     rows, so the revision gives itself two policies for that one statement and the count
     after it, and drops both before it ends (as 0013, 0028 and 0029 did). Row-level
     security is never switched off.
2. **Two generated columns**, made by PostgreSQL from the stored text; nothing writes them:
   - `value_number`: for an `amount`, an `integer` or a `percent` whose text is in its
     kind's stored form (`250000.00`, `360`, `7.25`);
   - `value_date`: for a `date` whose text is in the stored form (`2026-10-15`) and is a
     day of the calendar.
   - **A value that cannot be read gives NULL and never refuses a row**: a value kept as
     the page writes it ("30 years", a date with two digits for its year), a date that is
     no day (`2026-02-30`), a masked value (only its last four characters are in the row),
     a value that is not a string. Each expression tests the text before it converts it,
     inside a CASE, which PostgreSQL evaluates in order.
3. **`app_worker` may INSERT `extracted_fields.kind`**, in rows already bound to its
   tenant, document and attempt (0014). It cannot read it. Generated columns need no grant.
4. **`app_worker` may INSERT `ai_usage.duration_ms`** (owner, 2026-12-20): how long its
   model, embedding and Textract calls took, which only a question's rows recorded (0030).
5. **`vector_removals`**: one row for each attempt of a document whose vectors were removed
   from the tenant's index after a later attempt became the document's content (owner,
   2026-12-21, 1c). Numbers and IDs only: the tenant, the document, the attempt, how many
   vectors, when. Insert-only, under forced row-level security: `app_tenant` reads and adds
   its own tenant's rows (the sweeper signs in as it) and can change or remove none. The
   `chunks` rows stay: nothing in the database is deleted.
6. **`pipeline.stale_vector_tenants()`**: the tenants that have vectors to remove, as
   tenant IDs and nothing else, so that the sweeper knows where to look (it works one
   tenant at a time and can see no tenant's rows without naming it). A tenant is listed
   when a `ready` document of its has `chunks` rows of an attempt before its content
   attempt with no `vector_removals` row. Owned by `pipeline_lookup` like its siblings.

**New grants and read paths** (each stated to the owner with the change):
- `app_worker`: INSERT on `extracted_fields.kind` and on `ai_usage.duration_ms`.
- `app_tenant`: SELECT and INSERT on `vector_removals`, its own tenant's rows.
- `app_tenant`: EXECUTE on `pipeline.stale_vector_tenants()`.
- `pipeline_lookup`: SELECT on three columns of `chunks` and of `vector_removals`
  (`tenant_id`, `document_id`, `attempt`) and on `documents.content_attempt`, with a read
  policy on each of the two tables it did not read before.
- `app_tenant` reads the three new columns of `extracted_fields` by the table-level grant
  it holds. No master role, no lookup role and no view in schema `platform` has `kind`,
  `value_number` or `value_date`, and none but `pipeline_lookup` reads `vector_removals`.

Additive, and safe for the code already running: the code before it names none of this.
**The worker that comes with it does**: until this revision is in, its field rows and its
usage rows are refused.

A downgrade drops the function, the table, the two grants and the three columns. The
`kind` of each row and the record of removals are lost with it; no stored value changes.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-21 22:00:00.000000
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger("alembic.runtime.migration")

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
WORKER = "app_worker"
LOOKUP = "pipeline_lookup"
MIGRATOR = "migrator"

FIELDS = "extracted_fields"
REMOVALS = "vector_removals"
KINDS = ("text", "date", "amount", "integer", "code", "percent")
KIND_CHECK = "kind IS NULL OR kind IN (" + ", ".join(f"'{k}'" for k in KINDS) + ")"

# The kind of each field name, by its part's form type, as assay_schemas.extraction has
# them on the day of this revision. A general form's row is stored as "name: label"; the
# audit trail's one field is its envelope ID.
KIND_OF: dict[str, dict[str, str]] = {
    "loan_application": {
        "applicant_name": "text",
        "applicant_date_of_birth": "date",
        "applicant_ssn": "code",
        "applicant_address": "text",
        "applicant_phone": "code",
        "applicant_email": "text",
        "co_applicant_name": "text",
        "employer_name": "text",
        "annual_income": "amount",
        "monthly_income": "amount",
        "loan_number": "code",
        "loan_amount": "amount",
        "loan_term_months": "integer",
        "interest_rate": "percent",
        "loan_purpose": "text",
        "property_address": "text",
        "application_date": "date",
        "bank_account_number": "code",
        "bank_routing_number": "code",
    },
    "paystub": {
        "employee_name": "text",
        "employee_ssn": "code",
        "employer_name": "text",
        "pay_period_start": "date",
        "pay_period_end": "date",
        "pay_date": "date",
        "gross_pay": "amount",
        "deductions": "amount",
        "net_pay": "amount",
        "ytd_gross_pay": "amount",
        "ytd_net_pay": "amount",
        "deposit_account_number": "code",
    },
    "id_document": {
        "full_name": "text",
        "document_type": "text",
        "document_number": "code",
        "date_of_birth": "date",
        "issue_date": "date",
        "expiry_date": "date",
        "issuing_authority": "text",
        "address": "text",
    },
    "general_form": {
        "title": "text",
        "party": "text",
        "date": "date",
        "amount": "amount",
        "rate": "percent",
        "reference_number": "code",
    },
    "audit_trail": {"envelope_id": "code"},
}

# The stored text of a row, whatever its JSON type; a string's own text for a string.
TEXT_OF = "(value #>> '{}')"
READABLE = "kind IN ({kinds}) AND masked IS NOT TRUE AND jsonb_typeof(value) = 'string'"
# `integer`: digits and a leading minus. `amount`, `percent`: also a point and decimals.
VALUE_NUMBER = f"""
CASE
    WHEN {READABLE.format(kinds="'amount', 'percent'")}
         AND {TEXT_OF} ~ '^-?[0-9]+([.][0-9]+)?$' THEN {TEXT_OF}::numeric
    WHEN {READABLE.format(kinds="'integer'")}
         AND {TEXT_OF} ~ '^-?[0-9]+$' THEN {TEXT_OF}::numeric
END
"""
# A date in the stored form, and a day of the calendar: the month's own length, with leap
# years. The outer CASE lets only four digits, a month and a day through; the inner one
# converts them, and `make_date` is given nothing it could refuse.
YEAR = f"substr({TEXT_OF}, 1, 4)::integer"
MONTH = f"substr({TEXT_OF}, 6, 2)::integer"
DAY = f"substr({TEXT_OF}, 9, 2)::integer"
LEAP = f"(({YEAR} % 4 = 0 AND {YEAR} % 100 <> 0) OR {YEAR} % 400 = 0)"
VALUE_DATE = f"""
CASE
    WHEN {READABLE.format(kinds="'date'")}
         AND {TEXT_OF} ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
         AND substr({TEXT_OF}, 1, 4) <> '0000'
    THEN CASE
        WHEN {DAY} <= CASE
                 WHEN {MONTH} IN (4, 6, 9, 11) THEN 30
                 WHEN {MONTH} = 2 THEN CASE WHEN {LEAP} THEN 29 ELSE 28 END
                 ELSE 31
             END
        THEN make_date({YEAR}, {MONTH}, {DAY})
    END
END
"""

FILL_READS_PARTS = "migrator_reads_parts_0031"
FILL_FIELDS = "migrator_fills_kinds_0031"

OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
LOOKUP_POLICY = "pipeline_lookup_read"
STALE_COLUMNS = "tenant_id, document_id, attempt"

SIGNATURE = "pipeline.stale_vector_tenants()"
STALE_VECTOR_TENANTS = """
CREATE FUNCTION pipeline.stale_vector_tenants() RETURNS SETOF uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT DISTINCT c.tenant_id
      FROM assay.chunks c
      JOIN assay.documents d ON d.tenant_id = c.tenant_id AND d.id = c.document_id
     WHERE d.status = 'ready'
       AND d.content_attempt IS NOT NULL
       AND c.attempt < d.content_attempt
       AND NOT EXISTS (
           SELECT 1 FROM assay.vector_removals r
            WHERE r.tenant_id = c.tenant_id AND r.document_id = c.document_id
              AND r.attempt = c.attempt
       )
$$
"""


def _fill_kinds() -> None:
    """Each stored row's kind, from its part's form type and its field's name."""
    for form_type, names in KIND_OF.items():
        cases = " ".join(f"WHEN '{name}' THEN '{kind}'" for name, kind in names.items())
        op.execute(
            f"UPDATE assay.{FIELDS} f SET kind = CASE split_part(f.field, ': ', 1) {cases} END "  # noqa: S608  # nosec B608
            "FROM assay.document_parts p WHERE p.tenant_id = f.tenant_id AND p.id = f.part_id "
            f"AND p.form_type = '{form_type}' AND f.kind IS NULL"
        )


def _report() -> None:
    """How the rows there are read, as numbers in the migration's own log: for each kind,
    the rows, those read as a number or a date, and those that are masked."""
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT coalesce(kind, '(none)') AS kind, count(*) AS n, "  # noqa: S608  # nosec B608
                "count(value_number) AS numbers, count(value_date) AS dates, "
                "count(*) FILTER (WHERE masked IS TRUE) AS masked "
                f"FROM assay.{FIELDS} GROUP BY 1 ORDER BY 1"
            )
        )
        .all()
    )
    for r in rows:
        log.info(
            "0031: stored values of kind %s: %d rows, %d read as a number, %d read as a date, "
            "%d masked",
            r.kind,
            r.n,
            r.numbers,
            r.dates,
            r.masked,
        )
    if not rows:
        log.info("0031: no stored values to read")


def upgrade() -> None:
    # 1. The kind, and the rows there are.
    op.add_column(FIELDS, sa.Column("kind", sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(op.f("ck_extracted_fields_kind"), FIELDS, KIND_CHECK, schema="assay")
    op.execute(
        f"CREATE POLICY {FILL_READS_PARTS} ON assay.document_parts AS PERMISSIVE FOR SELECT "
        f"TO {MIGRATOR} USING (true)"
    )
    op.execute(
        f"CREATE POLICY {FILL_FIELDS} ON assay.{FIELDS} AS PERMISSIVE FOR ALL "
        f"TO {MIGRATOR} USING (true) WITH CHECK (true)"
    )
    _fill_kinds()

    # 2. The typed values, read from the stored text.
    op.add_column(
        FIELDS,
        sa.Column("value_number", sa.Numeric(), sa.Computed(VALUE_NUMBER, persisted=True)),
        schema="assay",
    )
    op.add_column(
        FIELDS,
        sa.Column("value_date", sa.Date(), sa.Computed(VALUE_DATE, persisted=True)),
        schema="assay",
    )
    _report()
    op.execute(f"DROP POLICY {FILL_FIELDS} ON assay.{FIELDS}")
    op.execute(f"DROP POLICY {FILL_READS_PARTS} ON assay.document_parts")

    # 3 and 4. What the worker may now write.
    op.execute(f"GRANT INSERT (kind) ON assay.{FIELDS} TO {WORKER}")
    op.execute(f"GRANT INSERT (duration_ms) ON assay.ai_usage TO {WORKER}")

    # 5. The record of removals.
    op.create_table(
        REMOVALS,
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("vectors", sa.Integer(), nullable=False),
        sa.Column(
            "removed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_vector_removals_attempt")),
        sa.CheckConstraint("vectors >= 1", name=op.f("ck_vector_removals_vectors")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_vector_removals_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["assay.documents.tenant_id", "assay.documents.id"],
            name=op.f("fk_vector_removals_tenant_id_documents"),
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id", "document_id", "attempt", name=op.f("pk_vector_removals")
        ),
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{REMOVALS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{REMOVALS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{REMOVALS} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT, INSERT ON assay.{REMOVALS} TO {TENANT}")

    # 6. Which tenants have vectors to remove: tenant IDs and nothing else.
    op.execute(f"GRANT SELECT ({STALE_COLUMNS}) ON assay.chunks TO {LOOKUP}")
    op.execute(
        f"CREATE POLICY {LOOKUP_POLICY} ON assay.chunks AS PERMISSIVE FOR SELECT "
        f"TO {LOOKUP} USING (true)"
    )
    op.execute(f"GRANT SELECT ({STALE_COLUMNS}) ON assay.{REMOVALS} TO {LOOKUP}")
    op.execute(
        f"CREATE POLICY {LOOKUP_POLICY} ON assay.{REMOVALS} AS PERMISSIVE FOR SELECT "
        f"TO {LOOKUP} USING (true)"
    )
    op.execute(f"GRANT SELECT (content_attempt) ON assay.documents TO {LOOKUP}")
    op.execute(STALE_VECTOR_TENANTS)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {TENANT}")
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO {LOOKUP}")


def downgrade() -> None:
    op.execute(f"SET ROLE {LOOKUP}")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("RESET ROLE")
    op.execute(
        f"REVOKE SELECT (content_attempt) ON assay.documents FROM {LOOKUP}"  # noqa: S608  # nosec B608
    )
    op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.chunks")
    op.execute(
        f"REVOKE SELECT ({STALE_COLUMNS}) ON assay.chunks FROM {LOOKUP}"  # noqa: S608  # nosec B608
    )
    op.drop_table(REMOVALS, schema="assay")
    op.execute(f"REVOKE INSERT (duration_ms) ON assay.ai_usage FROM {WORKER}")
    op.execute(f"REVOKE INSERT (kind) ON assay.{FIELDS} FROM {WORKER}")
    op.drop_column(FIELDS, "value_date", schema="assay")
    op.drop_column(FIELDS, "value_number", schema="assay")
    op.drop_constraint(op.f("ck_extracted_fields_kind"), FIELDS, schema="assay", type_="check")
    op.drop_column(FIELDS, "kind", schema="assay")
