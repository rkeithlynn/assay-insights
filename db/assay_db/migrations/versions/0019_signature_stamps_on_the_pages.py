"""Signature stamps on the pages, and the envelope stamp (build step 6; the owner's plan of
2026-12-01, approved for building on 2026-12-02).

A PDF signed through an e-signing service can carry its signatures only as stamps in the page
text: a name, then brackets with a date and a time. The `signers` step reads them by rule, in
code, never by a model, and it reads the envelope ID an e-signing service stamps in every
page's heading the same way. This revision is where they are kept.

1. **`signature_stamps`**: one row for each stamp found on a page, for one attempt.
   - `kind` is `signature` (a name and a time: the Adobe Acrobat Sign form, the one platform
     whose form is read) or `envelope_id` (an identifier, and no name or time).
   - A signature stamp holds the name and the time as the page writes them, and the time as
     an instant (`stamp_time`) only when its zone is one the owner's table names; otherwise
     that stays empty and the time is kept as written.
   - Every stamp is a slice of its page's source text (`char_start`, `char_end`; the page's
     words by position, as `chunks` has them), and for a page read by OCR that kept its text
     layer, whether the stamp is in that too (`text_layer_match`).
   - `comparison` is what the step found when it held the stamp to the document's audit
     trail: `agrees`, `who` (the trail does not have that name as signed), `when` (the times
     differ), `not_comparable` (a time could not be compared: a note) or, for an envelope
     stamp, `envelope` (it is not the trail's envelope ID, or the pages carry more than one).
     Empty: there was nothing to compare it with. `signer_id` is the trail's signer it was
     matched to, a signer of the same document and attempt.
   - **A stamp is what the page shows, never a signer.** `signers` and its sources are
     untouched (owner's decision D1, 2026-12-02): a stamp's time is never a signer's.
   - Forced row-level security, like every tenant table.
   - `app_worker`: INSERT, by column, for its bound tenant, document and attempt only. It
     cannot read the table (G1).
   - `app_tenant`: SELECT only, of its own tenant's rows (G2). Nothing but a bound worker
     session writes a stamp row.
   - No master role and no view in schema `platform` has a row, a name, a time or an ID.

2. **The master step view** (G3). `platform.ingestion_events_v` gains one integer column at
   the end, `stamps`, for a `signers` event only: how many signature stamps the step read.
   A count, shown only if the stored value is a plain whole number. A read widening for
   `platform_reader`.

Nothing here is for the signature check (`pyHanko`, on or after 2026-12-03): what that writes
has been in place since 0014. Whether a signature is a certifying one is not stored (owner,
2026-12-02).

Additive, and safe for the code already running: a worker that reads no stamp writes no row
here, and nothing that runs today names the table or the view's new column.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-02 22:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
WORKER = "app_worker"
TENANT = "app_tenant"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

STAMPS = "signature_stamps"
KINDS = "kind IN ('signature', 'envelope_id')"
PLATFORMS = "platform IS NULL OR platform IN ('acrobat_sign')"
COMPARISONS = (
    "comparison IS NULL OR comparison IN ('agrees', 'who', 'when', 'not_comparable', 'envelope')"
)
TEXT_LAYER_MATCH = "text_layer_match IS NULL OR text_layer_match IN ('same', 'absent')"
WORDS = (
    "(word_start IS NULL AND word_end IS NULL) OR "
    "(word_start IS NOT NULL AND word_end IS NOT NULL "
    "AND word_start >= 0 AND word_end >= word_start)"
)
# What each kind holds, and what it may not. A signature stamp: a platform, a name and the
# time as written, each of bounded length; no envelope ID. An envelope stamp: the identifier
# and nothing of a signature. Each value is required outright: a check that is NULL passes.
SHAPE = (
    "(kind = 'signature' AND platform IS NOT NULL "
    "AND name IS NOT NULL AND char_length(name) BETWEEN 1 AND 80 "
    "AND time_written IS NOT NULL AND char_length(time_written) BETWEEN 1 AND 64 "
    "AND envelope_id IS NULL "
    "AND (comparison IS NULL OR comparison IN ('agrees', 'who', 'when', 'not_comparable'))) "
    "OR (kind = 'envelope_id' AND platform IS NULL AND name IS NULL AND time_written IS NULL "
    "AND stamp_time IS NULL AND signer_id IS NULL "
    "AND envelope_id IS NOT NULL AND envelope_id ~ '^[0-9A-Za-z][0-9A-Za-z-]{7,99}$' "
    "AND (comparison IS NULL OR comparison IN ('agrees', 'envelope')))"
)
# A stamp points at a signer only when it was matched to one.
MATCHED = (
    "signer_id IS NULL OR (comparison IS NOT NULL "
    "AND comparison IN ('agrees', 'when', 'not_comparable'))"
)
SIGNER_FK = "fk_signature_stamps_signer_of_same_attempt"

# app_worker: insert-only, by column, and only for its bound tenant, document and attempt. Not
# `id`: nothing points at a stamp row, so the database makes it.
WORKER_INSERT = (
    "tenant_id, document_id, attempt, page_no, kind, platform, name, time_written, stamp_time, "
    "envelope_id, char_start, char_end, word_start, word_end, text_layer_match, signer_id, "
    "comparison"
)
BOUND = (
    "tenant_id = (SELECT pipeline.bound_tenant()) "
    "AND document_id = (SELECT pipeline.bound_document()) "
    "AND attempt = (SELECT pipeline.bound_attempt())"
)
WORKER_POLICY = "app_worker_bound_insert"
TENANT_POLICY = "app_tenant_own_tenant"
OWN = "tenant_id = assay.current_tenant_id()"

# The view as migration 0016 left it (0017 and 0018 did not touch it). Fixed text of this
# module.
VIEW_0016 = """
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
    CASE WHEN e.step IN ('embed') AND e.detail ->> 'chunks' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'chunks')::integer END AS chunks
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""
STAMPS_COLUMN = (
    "CASE WHEN e.step IN ('signers') AND e.detail ->> 'stamps' ~ '^[0-9]{1,7}$' "
    "THEN (e.detail ->> 'stamps')::integer END AS stamps"
)


def _view_0019() -> str:
    """The view of 0016 with the count of signature stamps added at the end."""
    end = "END AS chunks\n"
    if VIEW_0016.count(end) != 1:
        raise RuntimeError("the view of 0016 no longer ends as this revision expects")
    return VIEW_0016.replace(end, "END AS chunks,\n    " + STAMPS_COLUMN + "\n")


VIEW_0019 = _view_0019()


def _replace_view(view: str) -> None:
    """As migrations 0009 to 0016 did it: the same owner, the same one SELECT grant, nothing
    for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def upgrade() -> None:
    # 1. signature_stamps.
    op.create_table(
        STAMPS,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("time_written", sa.Text(), nullable=True),
        sa.Column("stamp_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("envelope_id", sa.Text(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("word_start", sa.Integer(), nullable=True),
        sa.Column("word_end", sa.Integer(), nullable=True),
        sa.Column("text_layer_match", sa.Text(), nullable=True),
        sa.Column("signer_id", sa.UUID(), nullable=True),
        sa.Column("comparison", sa.Text(), nullable=True),
        sa.CheckConstraint("attempt >= 1", name=op.f("ck_signature_stamps_attempt")),
        sa.CheckConstraint("page_no >= 1", name=op.f("ck_signature_stamps_page_no")),
        sa.CheckConstraint(KINDS, name=op.f("ck_signature_stamps_kind")),
        sa.CheckConstraint(PLATFORMS, name=op.f("ck_signature_stamps_platform")),
        sa.CheckConstraint(COMPARISONS, name=op.f("ck_signature_stamps_comparison")),
        sa.CheckConstraint(TEXT_LAYER_MATCH, name=op.f("ck_signature_stamps_text_layer_match")),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start", name=op.f("ck_signature_stamps_chars")
        ),
        sa.CheckConstraint(WORDS, name=op.f("ck_signature_stamps_words")),
        sa.CheckConstraint(SHAPE, name=op.f("ck_signature_stamps_shape")),
        sa.CheckConstraint(MATCHED, name=op.f("ck_signature_stamps_matched")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["assay.documents.tenant_id", "assay.documents.id"],
            name=op.f("fk_signature_stamps_tenant_id_document_id_documents"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["assay.tenants.id"],
            name=op.f("fk_signature_stamps_tenant_id_tenants"),
        ),
        # The signer a stamp was matched to is a signer of the same document and attempt.
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id", "attempt", "signer_id"],
            [
                "assay.signers.tenant_id",
                "assay.signers.document_id",
                "assay.signers.attempt",
                "assay.signers.id",
            ],
            name=op.f(SIGNER_FK),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signature_stamps")),
        schema="assay",
    )
    op.create_index(
        op.f("ix_signature_stamps_tenant_id"), STAMPS, ["tenant_id"], unique=False, schema="assay"
    )
    op.create_index(
        "ix_signature_stamps_tenant_id_document_id",
        STAMPS,
        ["tenant_id", "document_id"],
        unique=False,
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{STAMPS} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{STAMPS} FORCE ROW LEVEL SECURITY")
    # Read only: nothing but a bound worker session writes a stamp row.
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{STAMPS} AS PERMISSIVE FOR SELECT "
        f"TO {TENANT} USING ({OWN})"
    )
    op.execute(f"GRANT SELECT ON assay.{STAMPS} TO {TENANT}")
    op.execute(f"GRANT INSERT ({WORKER_INSERT}) ON assay.{STAMPS} TO {WORKER}")
    op.execute(
        f"CREATE POLICY {WORKER_POLICY} ON assay.{STAMPS} AS PERMISSIVE FOR INSERT TO {WORKER} "
        f"WITH CHECK ({BOUND})"
    )

    # 2. The master step view's count of signature stamps.
    _replace_view(VIEW_0019)


def downgrade() -> None:
    _replace_view(VIEW_0016)

    # `migrator` sees no rows (forced row-level security), so it cannot tell whether a stamp
    # row exists. The table goes with whatever it holds: what an attempt of the document reads
    # again from the stored page text.
    op.execute(f"DROP POLICY IF EXISTS {WORKER_POLICY} ON assay.{STAMPS}")
    op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON assay.{STAMPS}")
    op.drop_index("ix_signature_stamps_tenant_id_document_id", table_name=STAMPS, schema="assay")
    op.drop_index(op.f("ix_signature_stamps_tenant_id"), table_name=STAMPS, schema="assay")
    op.drop_table(STAMPS, schema="assay")
