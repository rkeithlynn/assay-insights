"""Rows of Contract Analysis in the two test tenants, written once (owner, 2026-12-25).

The four tables of migration 0033 had no isolation test in AWS: neither test tenant held a
row of any of them, and "sees no other tenant's rows" is true of an empty table whatever
its policy says. This gives each test tenant one row in every one of the four, so that the
checks ask real rows. As `envelope_seed` did for the eleven tables of migration 0032.

- **Written as `app_tenant`, under row-level security, for the tenant the session is set
  to**, with the grants that role already holds (SELECT and INSERT on the four tables, on
  `batches` and on `documents`; SELECT on the catalog). No new access.
- **Once.** A tenant that already has the seed's analysis is left as it is. The rows are
  written in one transaction, so a tenant has all of them or none.
- **Nothing of it is ever offered, run or billed.**
  - The model row says **not allowed** (`allowed` false, no default): the allowed list
    leaves it out, so the tenant's models for Contract Analysis are what they were, and
    "an admin has chosen" stays as it was. A tenant that already has a row for that model
    keeps its own.
  - The analysis is `failed`, with the code `isolation_seed`: no model was called, it has
    no usage row (nothing on Billing), no record in the tenant's bucket and no audit row.
  - Its document is the seed's own and `discarded`: in no history view by default, with
    no `batch_files` row and no event, so nothing scans, queues or starts it.
- **Nothing can remove it**: `app_tenant` has no DELETE, as for every tenant table. The
  rows stay in the two test tenants: their Contract Analysis page lists one analysis that
  was not stored, and the history's batch filter lists the seed's batch.
- Written with SQL of its own, as the checks beside it are: the isolation image holds
  `assay_db` and no `assay_schemas`.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Connection, text

NAMESPACE = uuid.UUID("7d2f5c1a-9e44-4b8d-a3f6-0c5b8e2d7a91")
BATCH_NAME = "Isolation tests: contract analysis seed"
FILE_NAME = "isolation-analysis-seed.pdf"
# A code of the shape the table's check takes for a failed analysis; no code of the API's.
ERROR_CODE = "isolation_seed"
# One of the fixed finding codes and one of the fixed subjects (the checks of migration 0033).
FINDING_CODE = "other_concern"
FINDING_SUBJECT = "other"


class NoCatalogModel(RuntimeError):
    """The catalog has no model to name: the seed cannot be written."""


def analysis_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:analysis")


def batch_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:batch")


def document_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:document")


def seeded(conn: Connection, tenant_id: uuid.UUID) -> bool:
    """Whether the session's tenant has the seed already."""
    found = conn.execute(
        text("SELECT 1 FROM assay.analyses WHERE id = :id"), {"id": analysis_id(tenant_id)}
    ).first()
    return found is not None


def ensure(conn: Connection, tenant_id: uuid.UUID) -> bool:
    """Write the seed for one tenant unless it is there. The caller's transaction commits
    it. Returns whether anything was written."""
    conn.execute(
        text("SELECT pg_catalog.set_config('app.tenant_id', :tenant, true)"),
        {"tenant": str(tenant_id)},
    )
    if seeded(conn, tenant_id):
        return False
    tenant = {"tenant": tenant_id}
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
    # Any catalog model: the row that names it allows nothing, and the analysis called none.
    model = conn.execute(text("SELECT id FROM assay.ai_models ORDER BY id LIMIT 1")).scalar()
    if model is None:
        raise NoCatalogModel("the catalog has no model")

    # 1. A model the tenant does not allow. A row it already has for that model is its own
    # choice and stays as it is.
    conn.execute(
        text(
            "INSERT INTO assay.tenant_analysis_models "
            "(tenant_id, model_id, selectable_id, allowed, is_default) "
            "VALUES (:tenant, :model, NULL, false, false) "
            "ON CONFLICT (tenant_id, model_id) DO NOTHING"
        ),
        tenant | {"model": model},
    )

    # 2. A document of the seed's own, never one of the worker probe's or the envelope
    # seed's: nothing of either changes.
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

    # 3. An analysis that failed before any model was called, with its one document and
    # one finding of code's own.
    analysis = analysis_id(tenant_id)
    conn.execute(
        text(
            "INSERT INTO assay.analyses (id, tenant_id, requested_by, status, model_id, "
            "documents, pages, findings, findings_code, findings_model, checks_run, "
            "check_version, model_answered, error_code) "
            "VALUES (:id, :tenant, :user, 'failed', :model, 1, 0, 1, 1, 0, 0, 1, false, :error)"
        ),
        tenant | {"id": analysis, "user": user, "model": model, "error": ERROR_CODE},
    )
    conn.execute(
        text(
            "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, document_id, "
            "attempt) VALUES (:tenant, :analysis, 1, :document, 1)"
        ),
        tenant | {"analysis": analysis, "document": document},
    )
    conn.execute(
        text(
            "INSERT INTO assay.analysis_findings (tenant_id, analysis_id, seq, code, subject, "
            "kind, source, evidence, check_version) "
            "VALUES (:tenant, :analysis, 1, :code, :subject, 'concern', 'code', "
            "CAST('{}' AS jsonb), 1)"
        ),
        tenant | {"analysis": analysis, "code": FINDING_CODE, "subject": FINDING_SUBJECT},
    )
    return True
