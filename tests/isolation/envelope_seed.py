"""Rows of envelope types in the two test tenants, written once (owner, 2026-12-23).

The isolation checks on the eleven tables of migration 0032 asked whether a tenant sees
another tenant's rows while neither test tenant held any: true of empty tables whatever the
policies say. This gives each test tenant one row in every one of the eleven, so that
"sees no other tenant's rows" is asked of real rows.

- **Written as `app_tenant`, under row-level security, for the tenant the session is set
  to**, with the grants that role already holds (SELECT and INSERT on the eleven tables,
  and on `batches` and `documents`). No new access.
- **Once.** A tenant that already has the seed's form code is left as it is. The rows are
  written in one transaction, so a tenant has all of them or none.
- **Nothing of it is ever offered or processed.** The field definition, the form and the
  envelope type are `retired`: no screen offers them, the API gives them to no document, and
  the worker's lookup answers only for an active type. The seed's document is `discarded`,
  so it is in no history view by default and nothing queues it. It has no `batch_files` row
  and no object in any bucket.
- **Nothing can remove it**: `app_tenant` has no DELETE, as for every tenant table. The rows
  stay in the two test tenants, and show in their Settings as retired.
- Written with SQL of its own, as the checks beside it are: the isolation image holds
  `assay_db` and no `assay_schemas`, which the API's own write path imports.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

NAMESPACE = uuid.UUID("3c8e2b74-51d6-4f0a-9b7e-6a1d0c4f8e25")
FORM_CODE = "ISOSEEDF"
ENVELOPE_CODE = "ISOSEEDE"
FIELD_NAME = "Isolation seed field"
FORM_TITLE = "Isolation seed form"
ENVELOPE_TITLE = "Isolation seed envelope type"
BATCH_NAME = "Isolation tests: envelope seed"
FILE_NAME = "isolation-envelope-seed.pdf"
# One of the reasons a type may ignore (the check of migration 0032).
REASON = "signature_unchecked"
RETIRED = "retired"


def batch_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:batch")


def document_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:document")


def seeded(conn: Connection) -> bool:
    """Whether the session's tenant has the seed already."""
    found = conn.execute(
        text("SELECT 1 FROM assay.type_codes WHERE code = :code"), {"code": FORM_CODE}
    ).first()
    return found is not None


def ensure(conn: Connection, tenant_id: uuid.UUID) -> bool:
    """Write the seed for one tenant unless it is there. The caller's transaction commits
    it. Returns whether anything was written."""
    conn.execute(
        text("SELECT pg_catalog.set_config('app.tenant_id', :tenant, true)"),
        {"tenant": str(tenant_id)},
    )
    if seeded(conn):
        return False
    tenant = {"tenant": tenant_id}
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()

    definition = conn.execute(
        text(
            "INSERT INTO assay.field_definitions (tenant_id, name, kind, status, created_by) "
            "VALUES (:tenant, :name, 'text', :status, :user) RETURNING id"
        ),
        tenant | {"name": FIELD_NAME, "status": RETIRED, "user": user},
    ).scalar_one()

    # A form at version 1: its code, its row and its version's row together, as the
    # database's version rules require.
    conn.execute(
        text(
            "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (:tenant, :code, 'form')"
        ),
        tenant | {"code": FORM_CODE},
    )
    form = conn.execute(
        text(
            "INSERT INTO assay.form_types (tenant_id, code, status, created_by) "
            "VALUES (:tenant, :code, :status, :user) RETURNING id"
        ),
        tenant | {"code": FORM_CODE, "status": RETIRED, "user": user},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO assay.form_type_versions (tenant_id, form_type_id, version, title, "
            "created_by) VALUES (:tenant, :form, 1, :title, :user)"
        ),
        tenant | {"form": form, "title": FORM_TITLE, "user": user},
    )
    conn.execute(
        text(
            "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, definition_id, "
            "required, position, version_from) VALUES (:tenant, :form, :definition, false, 0, 1)"
        ),
        tenant | {"form": form, "definition": definition},
    )

    # An envelope type at version 1 that holds that form and ignores one reason.
    conn.execute(
        text(
            "INSERT INTO assay.type_codes (tenant_id, code, kind) "
            "VALUES (:tenant, :code, 'envelope')"
        ),
        tenant | {"code": ENVELOPE_CODE},
    )
    envelope = conn.execute(
        text(
            "INSERT INTO assay.envelope_types (tenant_id, code, status, created_by) "
            "VALUES (:tenant, :code, :status, :user) RETURNING id"
        ),
        tenant | {"code": ENVELOPE_CODE, "status": RETIRED, "user": user},
    ).scalar_one()
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_versions (tenant_id, envelope_type_id, version, "
            "title, created_by) VALUES (:tenant, :envelope, 1, :title, :user)"
        ),
        tenant | {"envelope": envelope, "title": ENVELOPE_TITLE, "user": user},
    )
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
            "form_type_id, form_version, version_from) VALUES (:tenant, :envelope, 0, :form, 1, 1)"
        ),
        tenant | {"envelope": envelope, "form": form},
    )
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
            "version_from) VALUES (:tenant, :envelope, :reason, 1)"
        ),
        tenant | {"envelope": envelope, "reason": REASON},
    )

    # A document of its own that has the type, and the example of it. Never the worker
    # probe's fixture documents: nothing of the probe changes.
    batch, document = batch_id(tenant_id), document_id(tenant_id)
    conn.execute(
        text(
            "INSERT INTO assay.batches (id, tenant_id, name, status, opened_by, closed_at) "
            "VALUES (:id, :tenant, :name, 'closed', :user, now())"
        ),
        tenant | {"id": batch, "name": BATCH_NAME, "user": user},
    )
    conn.execute(
        text(
            "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
            "status, completed_at) VALUES (:id, :tenant, :batch, :user, :name, 'discarded', now())"
        ),
        tenant | {"id": document, "batch": batch, "user": user, "name": FILE_NAME},
    )
    conn.execute(
        text(
            "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, "
            "origin, assigned_by) VALUES (:tenant, :document, :envelope, 'assigned', :user)"
        ),
        tenant | {"document": document, "envelope": envelope, "user": user},
    )
    conn.execute(
        text(
            "INSERT INTO assay.envelope_type_examples (tenant_id, envelope_type_id, "
            "document_id, attempt, origin, added_by) "
            "VALUES (:tenant, :envelope, :document, 1, 'assigned', :user)"
        ),
        tenant | {"envelope": envelope, "document": document, "user": user},
    )
    return True
