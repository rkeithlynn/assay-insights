"""Temporary packages, slice 2 (owner, 2026-12-27): a draft package and its files, and how
long a tenant keeps those files.

A **package** is a draft loan package's files, uploaded to be analysed or summarised before
signing. **Nothing of it is ever a document**: its files live in the tenant's cases bucket
(`uploads/{package}/{file}`), never in the archive bucket, and are removed when the package
ends or the tenant's period is over.

1. **`packages`**: who made it, when, its state, the file period in force when it was made
   (`file_days`), when its last upload link stops working (`links_expire_at`), when it ended
   and why (a fixed code), and when a listing of its prefix was seen empty (`emptied_at`).
   The database holds, for every role: a live package has no end and no reason and an ended
   one has both; and the proof is of an ended package and never earlier than its links' end.
2. **`package_files`**: one row a file: what it is (a kind the person chose from a fixed
   list), its media type (PDF, JPEG or PNG), its size and SHA-256 as registered, its key,
   its scan verdict and when, when its object's removal was accepted (`removed_at`) and when
   its package's prefix was seen empty (`seen_gone_at`). **No file name, in any column.**
   The key's shape is held by a check: `uploads/{package_id}/{id}`.
3. **`tenants.package_file_retention_days`**: how many days the tenant keeps a package's
   uploaded files, photo IDs among them. 1 unless its admin chooses otherwise; 0 to 30, held
   by a check for every role; 0 is "removed once read".
4. **`pipeline.tenant_for_package_upload(key)`**: the tenant whose registered package file
   has that key, so that the function which records scan verdicts for cases buckets knows
   whose it is. A tenant ID and nothing else.
5. **`pipeline.tenants_with_package_work(now)`**: the tenants that have a package the
   sweeper must look at (no verdict after 30 minutes, live and a day old or older, or ended
   and not yet seen empty). Tenant IDs and nothing else. **It reads nothing of `tenants`**:
   whether a day-old package's period is over is decided in the tenant's own session, which
   reads its own period. So a tenant that keeps files longer than a day is looked at on
   every sweep while it has a live package over a day old, and nothing is done for it.

**New grants and read paths** (each stated to the owner with the change):
- `app_tenant`: SELECT and INSERT on both tables, its own tenant's rows; UPDATE by column
  (`packages`: `status`, `reason`, `ended_at`, `emptied_at`; `package_files`: `status`,
  `scan_result`, `verdict_at`, `removed_at`, `seen_gone_at`, `notice_sent_at`); no DELETE.
- `app_tenant`: UPDATE on `tenants.package_file_retention_days`, its own row.
- `app_tenant`: EXECUTE on the two lookup functions.
- `pipeline_lookup`: SELECT on `package_files (tenant_id, s3_key)` and on `packages
  (tenant_id, status, created_at, emptied_at)`, with a read policy on each of the two new
  tables. Nothing new of `tenants`.
- No master role, no worker role and no view in schema `platform` has either table.

Additive, and safe for the code already running: the code before it names none of this.

A downgrade drops the two functions, the two tables and the column. The record of packages
is lost with it; nothing of a package was ever anywhere else in the database.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-27 19:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
LOOKUP = "pipeline_lookup"
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
LOOKUP_POLICY = "pipeline_lookup_read"

PACKAGES = "packages"
FILES = "package_files"

STATUSES = "status IN ('uploading', 'ready', 'refused', 'withdrawn', 'expired')"
REASONS = "reason IN ('threat_found', 'not_scanned', 'no_verdict', 'withdrawn', 'period_over')"
KINDS = "kind IN ('envelope', 'application', 'paystub', 'id_front', 'id_back', 'other')"
MEDIA_TYPES = "media_type IN ('application/pdf', 'image/jpeg', 'image/png')"
FILE_STATUSES = "status IN ('registered', 'clean', 'infected', 'unscanned', 'no_verdict')"

RETENTION = "package_file_retention_days"
FILE_DAYS_DEFAULT = 1
FILE_DAYS_MOST = 30
RETENTION_CHECK = f"{RETENTION} BETWEEN 0 AND {FILE_DAYS_MOST}"

PACKAGE_UPDATES = "status, reason, ended_at, emptied_at"
FILE_UPDATES = "status, scan_result, verdict_at, removed_at, seen_gone_at, notice_sent_at"
LOOKUP_PACKAGE_COLUMNS = "tenant_id, status, created_at, emptied_at"
LOOKUP_FILE_COLUMNS = "tenant_id, s3_key"

FOR_UPLOAD = "pipeline.tenant_for_package_upload(text)"
TENANT_FOR_UPLOAD = """
CREATE FUNCTION pipeline.tenant_for_package_upload(key text) RETURNS uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT f.tenant_id FROM assay.package_files f WHERE f.s3_key = key
$$
"""

WITH_WORK = "pipeline.tenants_with_package_work(timestamptz)"
# A package's files are never removed by the clock under a day ("removed once read", 0, is
# the reader's to do). So a live package under a day old is no work; one a day old or older
# is looked at by its tenant's own session, which knows the tenant's period.
TENANTS_WITH_WORK = """
CREATE FUNCTION pipeline.tenants_with_package_work(as_of timestamptz) RETURNS SETOF uuid
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT DISTINCT p.tenant_id
      FROM assay.packages p
     WHERE (p.status = 'uploading' AND p.created_at < as_of - interval '30 minutes')
        OR (p.status IN ('refused', 'withdrawn', 'expired')
            AND p.emptied_at IS NULL)
        OR (p.status IN ('uploading', 'ready') AND p.created_at + interval '1 day' <= as_of)
$$
"""


def upgrade() -> None:
    # 3. The rule and its limits.
    op.add_column(
        "tenants",
        sa.Column(
            RETENTION, sa.Integer(), server_default=sa.text(str(FILE_DAYS_DEFAULT)), nullable=False
        ),
        schema="assay",
    )
    op.create_check_constraint(
        op.f("ck_tenants_package_file_retention_days"), "tenants", RETENTION_CHECK, schema="assay"
    )
    op.execute(f"GRANT UPDATE ({RETENTION}) ON assay.tenants TO {TENANT}")

    # 1. A package.
    op.create_table(
        PACKAGES,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), server_default="uploading", nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("file_days", sa.Integer(), nullable=False),
        sa.Column("links_expire_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("emptied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(STATUSES, name=op.f("ck_packages_status")),
        sa.CheckConstraint(REASONS, name=op.f("ck_packages_reason")),
        sa.CheckConstraint(
            f"file_days BETWEEN 0 AND {FILE_DAYS_MOST}", name=op.f("ck_packages_file_days")
        ),
        sa.CheckConstraint(
            "(status IN ('uploading', 'ready')) = (ended_at IS NULL) "
            "AND (ended_at IS NULL) = (reason IS NULL)",
            name=op.f("ck_packages_ended"),
        ),
        sa.CheckConstraint(
            "emptied_at IS NULL OR (ended_at IS NOT NULL AND emptied_at >= links_expire_at)",
            name=op.f("ck_packages_emptied"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_packages_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["assay.users.tenant_id", "assay.users.id"],
            name=op.f("fk_packages_tenant_id_created_by_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_packages")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_packages_tenant_id_id")),
        schema="assay",
    )
    op.create_index(op.f("ix_packages_tenant_id"), PACKAGES, ["tenant_id"], schema="assay")
    op.create_index(
        "ix_packages_tenant_id_created_at", PACKAGES, ["tenant_id", "created_at"], schema="assay"
    )

    # 2. Its files.
    op.create_table(
        FILES,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("s3_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="registered", nullable=False),
        sa.Column("scan_result", sa.Text(), nullable=True),
        sa.Column("verdict_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seen_gone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notice_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(KINDS, name=op.f("ck_package_files_kind")),
        sa.CheckConstraint(MEDIA_TYPES, name=op.f("ck_package_files_media_type")),
        sa.CheckConstraint(FILE_STATUSES, name=op.f("ck_package_files_status")),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_package_files_sha256")),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_package_files_size_bytes")),
        sa.CheckConstraint(
            "s3_key = 'uploads/' || package_id::text || '/' || id::text",
            name=op.f("ck_package_files_s3_key"),
        ),
        sa.CheckConstraint(
            "(status = 'registered') = (verdict_at IS NULL)", name=op.f("ck_package_files_verdict")
        ),
        sa.CheckConstraint(
            "scan_result IS NULL OR scan_result ~ '^[A-Z_]{1,40}$'",
            name=op.f("ck_package_files_scan_result"),
        ),
        sa.CheckConstraint(
            "seen_gone_at IS NULL OR removed_at IS NOT NULL",
            name=op.f("ck_package_files_seen_gone"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_package_files_tenant_id_tenants")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "package_id"],
            ["assay.packages.tenant_id", "assay.packages.id"],
            name=op.f("fk_package_files_tenant_id_package_id_packages"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_package_files")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_package_files_tenant_id_id")),
        sa.UniqueConstraint("s3_key", name=op.f("uq_package_files_s3_key")),
        schema="assay",
    )
    op.create_index(op.f("ix_package_files_tenant_id"), FILES, ["tenant_id"], schema="assay")
    op.create_index(
        "ix_package_files_tenant_id_package_id", FILES, ["tenant_id", "package_id"], schema="assay"
    )

    for table, updates in ((PACKAGES, PACKAGE_UPDATES), (FILES, FILE_UPDATES)):
        op.execute(f"ALTER TABLE assay.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE assay.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {TENANT_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
        )
        op.execute(f"GRANT SELECT, INSERT ON assay.{table} TO {TENANT}")
        op.execute(f"GRANT UPDATE ({updates}) ON assay.{table} TO {TENANT}")
        op.execute(
            f"CREATE POLICY {LOOKUP_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {LOOKUP} USING (true)"
        )

    # 4 and 5. Whose a key is, and which tenants have package work: tenant IDs only.
    op.execute(f"GRANT SELECT ({LOOKUP_PACKAGE_COLUMNS}) ON assay.{PACKAGES} TO {LOOKUP}")
    op.execute(f"GRANT SELECT ({LOOKUP_FILE_COLUMNS}) ON assay.{FILES} TO {LOOKUP}")
    for signature, body in ((FOR_UPLOAD, TENANT_FOR_UPLOAD), (WITH_WORK, TENANTS_WITH_WORK)):
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {TENANT}")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {LOOKUP}")


def downgrade() -> None:
    op.execute(f"SET ROLE {LOOKUP}")
    for signature in (WITH_WORK, FOR_UPLOAD):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("RESET ROLE")
    for table in (FILES, PACKAGES):
        op.execute(f"DROP POLICY IF EXISTS {LOOKUP_POLICY} ON assay.{table}")
        op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON assay.{table}")
        op.drop_table(table, schema="assay")
    op.execute(f"REVOKE UPDATE ({RETENTION}) ON assay.tenants FROM {TENANT}")  # nosec B608
    op.drop_constraint(
        op.f("ck_tenants_package_file_retention_days"), "tenants", schema="assay", type_="check"
    )
    op.drop_column("tenants", RETENTION, schema="assay")
