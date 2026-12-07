"""Signatures made by an older method, and two reason codes (build step 6; owner, 2026-12-03).

1. **The signature check's result** gains two values, for a signature made by an older
   method (`adbe.pkcs7.sha1`, `adbe.x509.rsa_sha1`):
   - `older_method`: the signature is of a method that is not checked. Nothing is said of
     the file but that.
   - `unchanged_sha1`: one signature of `adbe.pkcs7.sha1` whose SHA-1 digest of the file
     still matches, and whose signature over that digest holds with the certificate it
     carries. SHA-1 cannot rule out a file prepared in advance to have a twin, so this is
     never said in the words of a signature checked the stronger way.

   **`intact` is empty for both.** That column says a signature was checked the stronger
   way and holds (`not_modified`) or does not (`modified`); nothing that reads `intact IS
   TRUE` may take an older method's answer for that. A file of the older method whose
   digest differs is `modified`, with `intact` false, as every changed file is.

2. **The master step view** (`platform.ingestion_events_v`) gains one text column at the
   end, `signature_why`, for a `signers` event only: the reason code the signature check
   gave for its answer. It is shown only if the stored value is one of the fixed codes
   below; anything else reads as nothing. A code, never text of a document. A read
   widening for `platform_reader`.

3. **Why a field is not grounded.** `extracted_fields.not_grounded_why`: which of the two
   grounding rules refused the value, as one of three codes (`quote_not_on_page`,
   `value_not_in_quote`, `quote_and_value`). Empty for a grounded field, for a field no
   rule was applied to, and for every row written before this revision. A check holds it
   to those codes and to fields that are not grounded.

   **One grant:** `app_worker` may INSERT the new column, in the rows its policy of 0014
   already binds to its tenant, document and attempt. It cannot read it. `app_tenant`
   already has table-level SELECT, INSERT and UPDATE on `extracted_fields`, which cover it.

No new role, table, policy or function. Nothing is granted to `platform_writer`,
`platform_view_owner`, `pipeline_lookup`, `tss` or `audit_writer`; the view's owner already
reads the events' detail.

Additive, and safe for the code already running: a worker from before this revision writes
only the four earlier results and does not name the new column, and nothing that runs
today names the view's new column.

A downgrade puts the view and the two checks back and drops the column. `migrator` sees no
rows (forced row-level security), but a check is validated against every row: if a
`signature_check` row holds one of the two new results, the database refuses the downgrade.
Process such a document again with the earlier worker first, or keep this revision.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-03 23:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
WORKER = "app_worker"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

# 1. The signature check's results.
CHECKS = "signature_check"
RESULTS_0014 = "result IN ('none', 'not_modified', 'modified', 'unchecked')"
SHAPE_0014 = (
    "(result = 'not_modified' AND intact IS TRUE) OR "
    "(result = 'modified' AND intact IS FALSE) OR "
    "(result IN ('none', 'unchecked') AND intact IS NULL)"
)
RESULTS = (
    "result IN ('none', 'not_modified', 'modified', 'unchecked', 'older_method', 'unchanged_sha1')"
)
# `intact` says the same thing as `result` for the two results of the stronger check, and is
# empty for every other, the two older-method results among them.
SHAPE = (
    "(result = 'not_modified' AND intact IS TRUE) OR "
    "(result = 'modified' AND intact IS FALSE) OR "
    "(result IN ('none', 'unchecked', 'older_method', 'unchanged_sha1') AND intact IS NULL)"
)

# 3. Why a field is not grounded.
FIELDS = "extracted_fields"
COLUMN = "not_grounded_why"
WHY_CHECK = (
    "not_grounded_why IS NULL OR (grounded IS FALSE AND not_grounded_why IN "
    "('quote_not_on_page', 'value_not_in_quote', 'quote_and_value'))"
)

# 2. The view as migration 0019 left it. Fixed text of this module.
VIEW_0019 = """
CREATE VIEW platform.ingestion_events_v WITH (security_barrier = true) AS
SELECT
    e.document_id,
    e.tenant_id,
    e.step,
    e.status,
    e.at,
    e.detail ->> 'error' AS error_code,
    CASE
        WHEN e.detail ->> 'error_type' ~ '^[A-Za-z0-9_.]{1,64}$'
        THEN e.detail ->> 'error_type'
    END AS error_type,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages')::integer END AS pages,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_native' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_native')::integer END AS pages_native,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_ocr' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_ocr')::integer END AS pages_ocr,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_unread' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_unread')::integer END AS pages_unread,
    CASE WHEN e.step = 'inspect' AND e.detail ->> 'page_limit' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'page_limit')::integer END AS page_limit,
    CASE WHEN e.step IN ('split') AND e.detail ->> 'parts' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'parts')::integer END AS parts,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signers' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'signers')::integer END AS signers,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signing_events' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'signing_events')::integer END AS signing_events,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'fields')::integer END AS fields,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields_flagged' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'fields_flagged')::integer END AS fields_flagged,
    CASE WHEN e.step IN ('split', 'signers', 'extract', 'embed') AND e.detail ->> 'model_calls' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'model_calls')::integer END AS model_calls,
    CASE WHEN e.step IN ('split', 'signers', 'extract', 'embed') AND e.detail ->> 'model_retries' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'model_retries')::integer END AS model_retries,
    CASE WHEN e.step IN ('split', 'signers', 'extract') AND jsonb_typeof(e.detail -> 'review') = 'array' THEN jsonb_array_length(e.detail -> 'review') END AS review_reasons,
    CASE WHEN e.step IN ('embed') AND e.detail ->> 'chunks' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'chunks')::integer END AS chunks,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'stamps' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'stamps')::integer END AS stamps
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""
# The signature check's reason codes, as of this revision: thirteen from before it; one for
# a changed file of the older method; two for a signature of the older method that does
# not cover the whole file; and six for a signature that is not checked because its method
# is an older one. Fixed text of this module.
SIGNATURE_WHYS = (
    "covered_bytes_changed",
    "signature_does_not_hold",
    "less_than_a_revision",
    "later_changes",
    "sha1_digest_differs",
    "not_opened",
    "too_many_signatures",
    "readers_disagree",
    "weak_digest",
    "unknown_kind",
    "pdf_refused",
    "signature_refused",
    "error",
    "content_after_signed_range",
    "range_leaves_bytes_unsigned",
    "tolerated_free_entry",
    "method_not_checked",
    "not_the_only_signature",
    "byte_range_not_read",
    "signed_attributes",
    "structure_not_read",
    "signature_not_confirmed",
)
WHY_COLUMN = (
    "CASE WHEN e.step IN ('signers') AND e.detail ->> 'signature_why' IN ("
    + ", ".join(f"'{code}'" for code in SIGNATURE_WHYS)
    + ") THEN e.detail ->> 'signature_why' END AS signature_why"
)


def _view_0020() -> str:
    """The view of 0019 with the signature check's reason code added at the end."""
    end = "END AS stamps\n"
    if VIEW_0019.count(end) != 1:
        raise RuntimeError("the view of 0019 no longer ends as this revision expects")
    return VIEW_0019.replace(end, "END AS stamps,\n    " + WHY_COLUMN + "\n")


VIEW_0020 = _view_0020()


def _replace_view(view: str) -> None:
    """As migrations 0009 to 0019 did it: the same owner, the same one SELECT grant, nothing
    for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def _signature_checks(results: str, shape: str) -> None:
    for name in ("result_shape", "result"):
        op.drop_constraint(
            op.f(f"ck_signature_check_{name}"), CHECKS, schema="assay", type_="check"
        )
    op.create_check_constraint(op.f("ck_signature_check_result"), CHECKS, results, schema="assay")
    op.create_check_constraint(
        op.f("ck_signature_check_result_shape"), CHECKS, shape, schema="assay"
    )


def upgrade() -> None:
    # 1. The signature check's two results for an older method.
    _signature_checks(RESULTS, SHAPE)

    # 2. The master step view's reason code.
    _replace_view(VIEW_0020)

    # 3. Why a field is not grounded.
    op.add_column(FIELDS, sa.Column(COLUMN, sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_extracted_fields_not_grounded_why"), FIELDS, WHY_CHECK, schema="assay"
    )
    op.execute(f"GRANT INSERT ({COLUMN}) ON assay.{FIELDS} TO {WORKER}")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({COLUMN}) ON assay.{FIELDS} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_extracted_fields_not_grounded_why"), FIELDS, schema="assay", type_="check"
    )
    op.drop_column(FIELDS, COLUMN, schema="assay")

    _replace_view(VIEW_0019)

    # Refused by the database if a row holds one of the two new results.
    _signature_checks(RESULTS_0014, SHAPE_0014)
