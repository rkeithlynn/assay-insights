"""Rows of a draft package and of the Envelope summary in the two test tenants, written once.

The six tables of migrations 0036 to 0044 had no isolation test on real rows: neither test
tenant held one of any of them, and "sees no other tenant's rows" is true of an empty table
whatever its policy says. This gives each test tenant one row in every one of the six, as
`envelope_seed` and `analysis_seed` did for the tables before them.

- **Written as `app_tenant`, under row-level security, for the tenant the session is set
  to**, with the grants that role already holds (SELECT and INSERT on the six tables;
  SELECT on the catalog). No new access.
- **Once.** A tenant that already has the seed's package is left as it is. The rows are
  written in one transaction, so a tenant has all of them or none.
- **Nothing of it is ever scanned, read, offered or billed.** The package has ended and is
  recorded as emptied, long after its links' end: the sweeper takes no such package up, no
  worker is given one, and the pages offer only a ready one. Its grant has ended, and the
  hash it holds is of no token. Its one file is recorded as removed and seen gone: there
  never was an object. The summary is `failed`, with the code `isolation_seed`: no model was
  asked, no words of it are kept anywhere, it has no usage row and no audit row.
- The removal record names a record that never was, by an ID of the seed's own, so nothing
  shown anywhere is marked removed by it.
- **Nothing can remove it**: `app_tenant` has no DELETE. The two test tenants' Envelope
  summary page lists one summary that was not made.
- Written with SQL of its own: the isolation image holds `assay_db` and no `assay_schemas`.
"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import Connection, text

NAMESPACE = uuid.UUID("2a6c9e04-71bd-4f3a-9d58-e10b7c4f6a32")
# A code of the shape the tables' checks take for a failure; no code of the API's or of
# the worker's.
ERROR_CODE = "isolation_seed"


class NoCatalogModel(RuntimeError):
    """The catalog has no model to name: the seed cannot be written."""


def _id(tenant_id: uuid.UUID, what: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:{what}")


def package_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return _id(tenant_id, "package")


def file_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return _id(tenant_id, "file")


def summary_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return _id(tenant_id, "summary")


def seeded(conn: Connection, tenant_id: uuid.UUID) -> bool:
    """Whether the session's tenant has the seed already."""
    found = conn.execute(
        text("SELECT 1 FROM assay.packages WHERE id = :id"), {"id": package_id(tenant_id)}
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
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
    model = conn.execute(text("SELECT id FROM assay.ai_models ORDER BY id LIMIT 1")).scalar()
    if model is None:
        raise NoCatalogModel("the catalog has no model")
    package, file = package_id(tenant_id), file_id(tenant_id)
    values = {
        "tenant": tenant_id,
        "user": user,
        "model": model,
        "package": package,
        "file": file,
        "summary": summary_id(tenant_id),
        "no_record": _id(tenant_id, "no record"),
        "key": f"uploads/{package}/{file}",
        # Of the ID and no token: nobody holds one that hashes to it.
        "hash": hashlib.sha256(_id(tenant_id, "grant").bytes).hexdigest(),
        "error": ERROR_CODE,
    }
    for statement in (
        "INSERT INTO assay.packages (id, tenant_id, created_by, created_at, status, reason, "
        "file_days, links_expire_at, ended_at, emptied_at) VALUES (:package, :tenant, :user, "
        "now() - interval '3 hours', 'withdrawn', 'withdrawn', 1, now() - interval '2 hours', "
        "now() - interval '1 hour', now())",
        "INSERT INTO assay.package_files (id, tenant_id, package_id, kind, media_type, "
        "size_bytes, sha256, s3_key, status, verdict_at, removed_at, seen_gone_at) "
        "VALUES (:file, :tenant, :package, 'other', 'application/pdf', 1, :hash, :key, "
        "'no_verdict', now(), now(), now())",
        "INSERT INTO assay.package_grants (tenant_id, package_id, token_hash, expires_at, "
        "ended_at) VALUES (:tenant, :package, :hash, now() - interval '1 hour', now())",
        "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason) "
        "VALUES (:tenant, :package, 'failed', :error)",
        "INSERT INTO assay.envelope_summaries (id, tenant_id, package_id, requested_by, "
        "status, model_id, pages, wording_version, error_code) "
        "VALUES (:summary, :tenant, :package, :user, 'failed', :model, 0, 1, :error)",
        "INSERT INTO assay.record_removals (tenant_id, kind, record_id, package_id) "
        "VALUES (:tenant, 'summary', :no_record, :package)",
    ):
        conn.execute(text(statement), values)
    return True
