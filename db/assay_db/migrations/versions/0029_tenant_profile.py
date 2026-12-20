"""A tenant's profile: its display name, EIN, address, phone and three contact addresses
(owner, 2026-12-13).

1. **One table, `assay.tenant_profile`**, one row a business tenant, with `tenant_id` (its
   key) and forced row-level security. `tenants` itself is not touched: its grants stay as
   they are, so a tenant admin can still change exactly the three columns of `tenants` it
   could (the two model selections and `max_pages`).
   - `display_name`: what the portal shows. It starts as the tenant's legal name
     (`tenants.name`, which only a master admin changes).
   - `ein`: `NN-NNNNNNN`, the form of an employer identification number, or empty. A Social
     Security number's form (`NNN-NN-NNNN`) does not fit the check. `ein_last4` is generated
     from it: the only part of it any role but the tenant's own may read.
   - A United States address (`address_line1`, `address_line2`, `city`, `state`, `zip`,
     `country`, which is `US`), a phone number (`+1` and ten digits) and three email
     addresses (`primary_email`, `billing_email`, `alerts_email`). **Stored only: nothing is
     sent to them.**
   - `updated_at`, `updated_by`.
2. **`app_tenant`**: SELECT on its own row, and UPDATE of the profile's columns, by column:
   never `tenant_id`, `country` or the generated column. **No INSERT and no DELETE**: a
   tenant has one profile, made with the tenant.
3. **`platform_writer`**: INSERT of `tenant_id` and `display_name` (the add-tenant path makes
   the row). It can neither read nor change a profile.
4. **Master roles read `platform.tenant_profiles_v`**: every column **but `ein`**; the last
   four digits instead. Owned by `platform_view_owner`, which is granted SELECT on exactly
   those columns (and a read policy); SELECT on the view for `platform_reader`. **No master
   role, no view's owner, no lookup role and no worker can read the `ein` column.**
5. **A row for each business tenant there is**: its display name is its legal name. `migrator`
   sees no tenant's row (forced row-level security, no policy), so the revision gives itself
   a SELECT policy on `tenants` and an INSERT policy on `tenant_profile` for that one
   statement, and drops both before it ends, as 0013 and 0028 did for their own work.

No change to any grant on `tenants`, to any other table, role or function. Additive, and safe
for the code already running.

A downgrade drops the view and the table with everything of them. The database refuses
nothing; the profiles are lost with it.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-14 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
TENANT = "app_tenant"
WRITER = "platform_writer"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"
MIGRATOR = "migrator"

TABLE = "tenant_profile"
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
WRITER_POLICY = "platform_writer_insert"
VIEW_POLICY = "platform_view_owner_all"
BACKFILL_READ = "migrator_reads_tenants_0029"
BACKFILL_WRITE = "migrator_adds_profiles_0029"

# What a tenant admin may change. Never the key, the country or the generated column.
TENANT_UPDATES = (
    "display_name, ein, address_line1, address_line2, city, state, zip, phone, "
    "primary_email, billing_email, alerts_email, updated_at, updated_by"
)
# What master roles see: everything but `ein`.
VIEW_COLUMNS = (
    "tenant_id, display_name, ein_last4, address_line1, address_line2, city, state, zip, "
    "country, phone, primary_email, billing_email, alerts_email, updated_at"
)
EMAIL = "char_length({0}) <= 254 AND {0} ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'"
CHECKS = {
    "display_name": "char_length(display_name) BETWEEN 1 AND 200",
    "ein": "ein IS NULL OR ein ~ '^[0-9]{2}-[0-9]{7}$'",
    "address_line1": "address_line1 IS NULL OR char_length(address_line1) BETWEEN 1 AND 100",
    "address_line2": "address_line2 IS NULL OR char_length(address_line2) BETWEEN 1 AND 100",
    "city": "city IS NULL OR char_length(city) BETWEEN 1 AND 60",
    "state": "state IS NULL OR state ~ '^[A-Z]{2}$'",
    "zip": "zip IS NULL OR zip ~ '^[0-9]{5}(-[0-9]{4})?$'",
    "country": "country = 'US'",
    "phone": "phone IS NULL OR phone ~ '^[+]1[2-9][0-9]{9}$'",
    "primary_email": "primary_email IS NULL OR (" + EMAIL.format("primary_email") + ")",
    "billing_email": "billing_email IS NULL OR (" + EMAIL.format("billing_email") + ")",
    "alerts_email": "alerts_email IS NULL OR (" + EMAIL.format("alerts_email") + ")",
}

VIEW = f"""
CREATE VIEW platform.tenant_profiles_v WITH (security_barrier = true) AS
SELECT {VIEW_COLUMNS}
FROM assay.tenant_profile
"""  # noqa: S608  # nosec B608


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("ein", sa.Text(), nullable=True),
        sa.Column("ein_last4", sa.Text(), sa.Computed('"right"(ein, 4)', persisted=True)),
        sa.Column("address_line1", sa.Text(), nullable=True),
        sa.Column("address_line2", sa.Text(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("zip", sa.Text(), nullable=True),
        sa.Column("country", sa.Text(), server_default="US", nullable=False),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("primary_email", sa.Text(), nullable=True),
        sa.Column("billing_email", sa.Text(), nullable=True),
        sa.Column("alerts_email", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        *[
            sa.CheckConstraint(check, name=op.f(f"ck_tenant_profile_{name}"))
            for name, check in CHECKS.items()
        ],
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f("fk_tenant_profile_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_tenant_profile")),
        schema="assay",
    )
    op.execute(f"ALTER TABLE assay.{TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE assay.{TABLE} FORCE ROW LEVEL SECURITY")

    # 2. The tenant's own row: read, and changed by column. Nothing added or removed.
    op.execute(
        f"CREATE POLICY {TENANT_POLICY} ON assay.{TABLE} AS PERMISSIVE FOR ALL "
        f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
    )
    op.execute(f"GRANT SELECT ON assay.{TABLE} TO {TENANT}")
    op.execute(f"GRANT UPDATE ({TENANT_UPDATES}) ON assay.{TABLE} TO {TENANT}")

    # 3. The add-tenant path makes the row, and can do nothing else with it.
    op.execute(
        f"CREATE POLICY {WRITER_POLICY} ON assay.{TABLE} AS PERMISSIVE FOR INSERT "
        f"TO {WRITER} WITH CHECK (true)"
    )
    op.execute(f"GRANT INSERT (tenant_id, display_name) ON assay.{TABLE} TO {WRITER}")

    # 4. What master roles see: never the EIN.
    op.execute(f"GRANT SELECT ({VIEW_COLUMNS}) ON assay.{TABLE} TO {VIEW_OWNER}")
    op.execute(
        f"CREATE POLICY {VIEW_POLICY} ON assay.{TABLE} AS PERMISSIVE FOR SELECT "
        f"TO {VIEW_OWNER} USING (true)"
    )
    op.execute(VIEW)
    op.execute("REVOKE ALL ON platform.tenant_profiles_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.tenant_profiles_v TO {READER}")
    op.execute(f"ALTER VIEW platform.tenant_profiles_v OWNER TO {VIEW_OWNER}")

    # 5. A row for each business tenant there is. Two policies of this revision's own, for
    #    this one statement, both gone before it ends.
    op.execute(
        f"CREATE POLICY {BACKFILL_READ} ON assay.tenants AS PERMISSIVE FOR SELECT "
        f"TO {MIGRATOR} USING (true)"
    )
    op.execute(
        f"CREATE POLICY {BACKFILL_WRITE} ON assay.{TABLE} AS PERMISSIVE FOR INSERT "
        f"TO {MIGRATOR} WITH CHECK (true)"
    )
    op.execute(
        f"INSERT INTO assay.{TABLE} (tenant_id, display_name) "  # noqa: S608  # nosec B608
        "SELECT id, name FROM assay.tenants WHERE kind = 'business'"
    )
    op.execute(f"DROP POLICY {BACKFILL_WRITE} ON assay.{TABLE}")
    op.execute(f"DROP POLICY {BACKFILL_READ} ON assay.tenants")


def downgrade() -> None:
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.tenant_profiles_v")
    op.execute("RESET ROLE")
    op.execute(f"DROP POLICY IF EXISTS {VIEW_POLICY} ON assay.{TABLE}")
    op.execute(f"DROP POLICY IF EXISTS {WRITER_POLICY} ON assay.{TABLE}")
    op.execute(f"DROP POLICY IF EXISTS {TENANT_POLICY} ON assay.{TABLE}")
    op.drop_table(TABLE, schema="assay")
