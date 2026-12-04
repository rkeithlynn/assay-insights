"""A field's cited page, a quote found by its words, and two more reason codes (build step 6;
owner, 2026-12-04).

1. **The page a field was cited to.** `extracted_fields.page_cited`: the page the model
   gave for a field, where code set another. A model that reads a form of several pages
   sometimes cites a value to the wrong one of them; when the value's quote is not on the
   cited page and is on another page of the same form, the worker puts the field on the
   first page that has it (`page_no`) and keeps the cited page here. Empty for every other
   field, and for every row written before this revision. A check holds it to a page
   number that is not the row's own page.

2. **A quote found by its words.** `extracted_fields.quote_by_words`: the value's quote is
   on its page by its words and numbers, in order, and not character for character. False
   for a quote found as written, for one that is not on the page, and for every row
   written before this revision. A check holds it to rows whose quote is on the page (a
   row that says its quote is not on the page cannot also say it was found by its words).

   **One grant for the two:** `app_worker` may INSERT the two new columns, in the rows its
   policy of 0014 already binds to its tenant, document and attempt. It cannot read them.
   `app_tenant` already has table-level SELECT, INSERT and UPDATE on `extracted_fields`,
   which cover both. A true or false and a page number: never a quote, never a value.

3. **The master step view** (`platform.ingestion_events_v`) shows two more reason codes
   of the signature check, both for a signature of the older method:
   `sha1_signature_does_not_hold` (its digest is the file's and the signature over it does
   not hold with the certificate it carries) and `signature_check_failed` (trying that
   signature raised an error). The view is as migration 0020 left it but for those two
   codes in the list `signature_why` is held to: the same 23 columns, the same owner, the
   same one grant. (`byte_range_not_read` and `structure_not_read` were in the list
   already; that they now go with another answer is the worker's and the API's to know,
   not the view's.)

No new role, table, policy or function. Nothing is granted to `platform_reader`,
`platform_writer`, `platform_view_owner`, `pipeline_lookup`, `tss` or `audit_writer`.

Additive, and safe for the code already running: a worker from before this revision does
not name the new columns, and writes none of the new code.

A downgrade puts the view back and drops the two columns with their checks.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-04 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
WORKER = "app_worker"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

# 1 and 2. The two columns of a field's row.
FIELDS = "extracted_fields"
CITED = "page_cited"
BY_WORDS = "quote_by_words"
CITED_CHECK = (
    "page_cited IS NULL OR (page_cited >= 1 AND page_no IS NOT NULL AND page_cited <> page_no)"
)
BY_WORDS_CHECK = (
    "quote_by_words IS FALSE OR not_grounded_why IS NULL OR not_grounded_why = 'value_not_in_quote'"
)

# 3. The view as migration 0020 left it, but for the list of reason codes. Fixed text of this
# module: `{codes}` is the one place the two revisions differ.
VIEW = """
CREATE VIEW platform.ingestion_events_v WITH (security_barrier = true) AS
SELECT
    e.document_id,
    e.tenant_id,
    e.step,
    e.status,
    e.at,
    e.detail ->> 'error' AS error_code,
    CASE
        WHEN e.detail ->> 'error_type' ~ '^[A-Za-z0-9_.]{{1,64}}$'
        THEN e.detail ->> 'error_type'
    END AS error_type,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'pages')::integer END AS pages,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_native' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'pages_native')::integer END AS pages_native,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_ocr' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'pages_ocr')::integer END AS pages_ocr,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_unread' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'pages_unread')::integer END AS pages_unread,
    CASE WHEN e.step = 'inspect' AND e.detail ->> 'page_limit' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'page_limit')::integer END AS page_limit,
    CASE WHEN e.step IN ('split') AND e.detail ->> 'parts' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'parts')::integer END AS parts,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signers' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'signers')::integer END AS signers,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signing_events' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'signing_events')::integer END AS signing_events,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'fields')::integer END AS fields,
    CASE WHEN e.step IN ('extract') AND e.detail ->> 'fields_flagged' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'fields_flagged')::integer END AS fields_flagged,
    CASE WHEN e.step IN ('split', 'signers', 'extract', 'embed') AND e.detail ->> 'model_calls' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'model_calls')::integer END AS model_calls,
    CASE WHEN e.step IN ('split', 'signers', 'extract', 'embed') AND e.detail ->> 'model_retries' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'model_retries')::integer END AS model_retries,
    CASE WHEN e.step IN ('split', 'signers', 'extract') AND jsonb_typeof(e.detail -> 'review') = 'array' THEN jsonb_array_length(e.detail -> 'review') END AS review_reasons,
    CASE WHEN e.step IN ('embed') AND e.detail ->> 'chunks' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'chunks')::integer END AS chunks,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'stamps' ~ '^[0-9]{{1,7}}$' THEN (e.detail ->> 'stamps')::integer END AS stamps,
    CASE WHEN e.step IN ('signers') AND e.detail ->> 'signature_why' IN ({codes}) THEN e.detail ->> 'signature_why' END AS signature_why
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""
# The signature check's reason codes as migration 0020 listed them: 22.
SIGNATURE_WHYS_0020 = (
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
# As of this revision: 25. Three more, each for a signature of the older method: one whose
# signature does not hold, one whose signature could not be tried for an error, and one
# whose signer's digest is of a kind that is not judged. All three were answered as
# `signature_not_confirmed` before; that code stays in the list for the rows that have it,
# and means what it meant (owner, 2026-12-04).
SIGNATURE_WHYS = (
    *SIGNATURE_WHYS_0020,
    "sha1_signature_does_not_hold",
    "signature_check_failed",
    "digest_kind_not_checked",
)


def _view(codes: Sequence[str]) -> str:
    return VIEW.format(codes=", ".join(f"'{code}'" for code in codes))


VIEW_0020 = _view(SIGNATURE_WHYS_0020)
VIEW_0021 = _view(SIGNATURE_WHYS)


def _replace_view(view: str) -> None:
    """As migrations 0009 to 0020 did it: the same owner, the same one SELECT grant, nothing
    for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def upgrade() -> None:
    # 1. The page a field was cited to, where code set another.
    op.add_column(FIELDS, sa.Column(CITED, sa.Integer(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f("ck_extracted_fields_page_cited"), FIELDS, CITED_CHECK, schema="assay"
    )
    # 2. A quote found on its page by its words.
    op.add_column(
        FIELDS,
        sa.Column(BY_WORDS, sa.Boolean(), nullable=False, server_default=sa.text("false")),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_extracted_fields_quote_by_words"), FIELDS, BY_WORDS_CHECK, schema="assay"
    )
    op.execute(f"GRANT INSERT ({CITED}, {BY_WORDS}) ON assay.{FIELDS} TO {WORKER}")

    # 3. The master step view's list of reason codes.
    _replace_view(VIEW_0021)


def downgrade() -> None:
    _replace_view(VIEW_0020)

    op.execute(f"REVOKE INSERT ({CITED}, {BY_WORDS}) ON assay.{FIELDS} FROM {WORKER}")
    op.drop_constraint(
        op.f("ck_extracted_fields_quote_by_words"), FIELDS, schema="assay", type_="check"
    )
    op.drop_column(FIELDS, BY_WORDS, schema="assay")
    op.drop_constraint(
        op.f("ck_extracted_fields_page_cited"), FIELDS, schema="assay", type_="check"
    )
    op.drop_column(FIELDS, CITED, schema="assay")
