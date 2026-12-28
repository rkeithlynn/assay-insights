"""Batch housekeeping, every five minutes (EventBridge Scheduler).

For each tenant with work (`pipeline.tenants_with_work`), in that tenant only:

1. **Overdue scans** (condition d). A registered file with no scan result 30 minutes after it
   was registered is looked up by its key (never by listing). If it is in the bucket, its
   scan never came: it becomes `scan_timeout`, its PDF `on_hold`, and an ERROR line raises an
   alarm. If it is not, nothing arrived before its link expired: `not_uploaded`. If the
   file was a companion attached or replaced after ingestion, either ending writes its
   `companion_replace_expired` audit row, with the reason for which.
2. **Batches open 24 hours** (section 10) are closed (owner decision 5): problem files are
   dropped or their PDF fails, and eligible documents are queued.
3. **Eligible documents never started** (a lost message, or a tenant that was suspended) are
   queued again after 15 minutes, but only while the tenant is active (owner decision 19).

Jobs are sent after each tenant's transaction commits.

And for every tenant that has them, whatever its other work (owner, 2026-12-21):

4. **Stale vectors** (`assay_workers.stale_vectors`): the vectors of an attempt that is no
   longer its document's content are counted, and removed only when the stack says so
   (`STALE_VECTOR_REMOVAL`), within a cap a run. Its failure never stops the rest.
5. **Temporary packages** (`assay_workers.cases.sweep`; owner, 2026-12-27): a package
   with no verdict after 30 minutes is refused, a live package whose file period is
   over is expired, and every ended package's files are removed from the tenant's cases
   bucket and the removal proved. Its failure never stops the rest either.
6. **A ready package's read** (`assay_workers.package_reads.sweep`; owner, 2026-12-27): a
   ready package with no record of a read and no live grant gets one job on the ingest
   queue, and one whose read was started three times and never recorded is given up. After
   5, so that a package whose period is over is never started. Its failure never stops the
   rest either.
7. **Commentaries and Envelope summaries of draft packages past their period**
   (`assay_workers.record_retention.sweep`; owner, 2026-12-27): each is removed from the
   tenant's cases bucket, seen gone, and recorded. Its failure never stops the rest either.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from assay_db import audit, batch_audit, batches
from assay_workers import cases, companion_data, package_reads, record_retention, stale_vectors
from assay_workers.package_store import PackageRemoverSource
from assay_workers.runtime import (
    IngestQueue,
    PackageReadQueue,
    Settings,
    StorageSource,
    VectorCleanupSource,
    jobs_for,
    lookup_tx,
    tenant_fields,
    tenant_tx,
)

log = logging.getLogger()
log.setLevel(logging.INFO)

SERVICE = "sweeper"


@dataclass(frozen=True)
class Deps:
    engine: Engine
    storage: StorageSource
    queue: IngestQueue
    # Stale vectors (owner, 2026-12-21): where a session that may remove vectors comes
    # from, and the stack's mode. Without a source, or in mode `count`, nothing is removed.
    cleanup: VectorCleanupSource | None = None
    stale_vectors: str = stale_vectors.MODE_COUNT
    # Temporary packages: where a session that may remove one package's uploaded files
    # comes from. Without one, packages are ended on time and nothing is removed.
    packages: PackageRemoverSource | None = None
    # Where a session that may remove a package's commentary or summary comes from. Without
    # one, none is removed.
    records: record_retention.RecordRemoverSource | None = None
    # Temporary packages: where the job for a ready package's read is sent (the ingest
    # queue). Without one, no read is started.
    package_reads: PackageReadQueue | None = None


@dataclass
class TenantResult:
    timed_out: int = 0
    not_uploaded: int = 0
    closed: int = 0
    queued: int = 0


def sweep_tenant(tenant_id: uuid.UUID, deps: Deps, now: dt.datetime) -> TenantResult:
    result = TenantResult()
    eligible: list[uuid.UUID] = []
    fields = tenant_fields(tenant_id)

    with tenant_tx(deps.engine, tenant_id) as conn:
        overdue = batches.overdue_files(conn, now)
    if overdue:
        storage = deps.storage.pipeline(tenant_id, SERVICE, f"sweep-{now:%Y%m%d%H%M}")
        for file in overdue:
            # A HEAD of the key, never a listing.
            uploaded = storage.objects.head(file.s3_key) is not None
            with tenant_tx(deps.engine, tenant_id) as conn:
                if batches.lock_batch(conn, file.batch_id) is None:
                    continue
                waiting = batches.lock_file(conn, file.id)
                eligible += batches.mark_overdue(conn, file.id, uploaded=uploaded)
                if (
                    waiting is not None
                    and waiting.status == "registered"
                    and waiting.purpose == batches.REPLACEMENT
                    and waiting.document_id is not None
                ):
                    # A companion file attached after ingestion that never got a scan
                    # result: its request expires here, and the audit trail says which way
                    # (it was never scanned, or it never arrived).
                    ended = "scan_timeout" if uploaded else "not_uploaded"
                    companion_data.audit_not_applied(
                        conn, tenant_id=tenant_id, file=waiting, file_status=ended, reason=ended
                    )
            if uploaded:
                result.timed_out += 1
                log.error(
                    "scan result never arrived; file held",
                    extra=fields | {"file_id": str(file.id), "batch_id": str(file.batch_id)},
                )
            else:
                result.not_uploaded += 1

    with tenant_tx(deps.engine, tenant_id) as conn:
        for batch_id in batches.stale_open_batches(conn, now):
            removed: list[batches.Removed] = []
            queued = batches.auto_close(conn, batch_id, removed)
            eligible += queued
            # One audit row a file the system took out, and one for the close (owner,
            # 2026-12-06). The actor is the system: no user, no session.
            system = audit.AuditActor(role="system")
            batch_audit.files_removed(
                conn,
                tenant_id=tenant_id,
                actor=system,
                batch_id=batch_id,
                removed=removed,
                via="system",
            )
            batch_audit.batch_ended(
                conn,
                tenant_id=tenant_id,
                actor=system,
                batch_id=batch_id,
                action=batch_audit.BATCH_CLOSED,
                via="system",
                reason="open_24_hours",
                counts={"files_removed": len(removed), "queued": len(queued)},
            )
            result.closed += 1
            log.info("batch open 24 hours; closed", extra=fields | {"batch_id": str(batch_id)})
        if batches.tenant_is_active(conn, tenant_id):
            again = batches.requeue_candidates(conn, now)
            eligible += again
        else:
            again = []

    if eligible:
        unique = list(dict.fromkeys(eligible))
        try:
            deps.queue.send(jobs_for(tenant_id, unique))
            result.queued = len(unique)
        except Exception:
            # They stay eligible and unstarted, so the next sweep queues them again.
            log.exception("documents not queued", extra=fields | {"documents": len(unique)})
    if again:
        log.info("eligible documents queued again", extra=fields | {"documents": len(again)})
    return result


def handle(deps: Deps, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or dt.datetime.now(dt.UTC)
    with lookup_tx(deps.engine) as conn:
        tenants = batches.tenants_with_work(conn, now)
    totals = TenantResult()
    for tenant_id in tenants:
        try:
            r = sweep_tenant(tenant_id, deps, now)
        except Exception:
            # One tenant's failure never stops the others; the ERROR line raises an alarm.
            log.exception("sweep failed for a tenant", extra=tenant_fields(tenant_id))
            continue
        totals.timed_out += r.timed_out
        totals.not_uploaded += r.not_uploaded
        totals.closed += r.closed
        totals.queued += r.queued
    summary = {"tenants": len(tenants), **vars(totals)}
    log.info("sweep finished", extra=summary)
    try:
        stale = stale_vectors.sweep(deps.engine, deps.cleanup, deps.stale_vectors, now)
    except Exception as exc:
        # Never the sweep's own failure: the ERROR line raises the sweeper's alarm.
        log.error("the stale vectors sweep failed", extra={"error": type(exc).__name__})
    else:
        log.info("stale vectors sweep finished", extra=stale)
    try:
        swept = cases.sweep(deps.engine, deps.packages, now, service=SERVICE)
    except Exception as exc:
        # Never the sweep's own failure: the ERROR line raises the sweeper's alarm.
        log.error("the package sweep failed", extra={"error": type(exc).__name__})
    else:
        log.info("package sweep finished", extra=swept)
    if deps.packages is not None:
        try:
            once_read = cases.sweep_read(deps.engine, deps.packages, now, service=SERVICE)
        except Exception as exc:
            # Never the sweep's own failure: the ERROR line raises the sweeper's alarm.
            log.error("the read files sweep failed", extra={"error": type(exc).__name__})
        else:
            log.info("read files sweep finished", extra=once_read)
    if deps.package_reads is not None:
        try:
            reads = package_reads.sweep(deps.engine, deps.package_reads)
        except Exception as exc:
            # Never the sweep's own failure: the ERROR line raises the sweeper's alarm.
            log.error("the package reads sweep failed", extra={"error": type(exc).__name__})
        else:
            log.info("package reads sweep finished", extra=reads)
    if deps.records is not None:
        try:
            past = record_retention.sweep(deps.engine, deps.records, now, service=SERVICE)
        except Exception as exc:
            # Never the sweep's own failure: the ERROR line raises the sweeper's alarm.
            log.error("the package records sweep failed", extra={"error": type(exc).__name__})
        else:
            log.info("package records sweep finished", extra=past)
    return summary


_deps: Deps | None = None


def _state() -> Deps:
    global _deps
    if _deps is None:
        from assay_workers.package_store import TssPackageRemoverSource
        from assay_workers.runtime import SqsIngestQueue, TssStorageSource, app_tenant_engine

        settings = Settings.from_env()
        storage = TssStorageSource(settings.tss_endpoint_url, region=settings.region)
        queue = SqsIngestQueue(settings.ingest_queue_url, region=settings.region)
        removers = TssPackageRemoverSource(settings.tss_endpoint_url, region=settings.region)
        _deps = Deps(
            engine=app_tenant_engine(),
            storage=storage,
            queue=queue,
            package_reads=queue,
            cleanup=storage,
            # A setting that is neither mode stops the function at its first run, by name.
            stale_vectors=stale_vectors.mode_from(os.environ),
            packages=removers,
            records=removers,
        )
    return _deps


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    return handle(_state())
