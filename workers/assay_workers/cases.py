"""Scan verdicts for a tenant's cases bucket, and the removal of a package's files
(temporary packages, slice 2; owner, 2026-12-27).

**A function of its own, with a role of its own.** EventBridge invokes it for GuardDuty
Malware Protection scan results about cases buckets (`<prefix>-c-...`) and for nothing
else; the function that records verdicts for archive buckets never sees one. For one event:

1. The key must be a package file's key (`uploads/{package}/{file}`). The isolation tests'
   one object there (`keys.isolation_fixture_cases_key()`, exactly that key) is ignored at
   INFO; any other key under `uploads/` that is not a file's key is logged at ERROR (an
   alarm); anything outside `uploads/` is ignored.
2. The tenant is the one whose registered file has that key
   (`pipeline.tenant_for_package_upload`), and the event's bucket must be that tenant's
   cases bucket. A key no file was registered under is logged at ERROR and ignored.
3. In that tenant only, with the package locked, the verdict is recorded on the file's row
   (`assay_db.packages.record_verdict`). The first verdict for a file stands.
   - `NO_THREATS_FOUND`: the file is clean; when every file of the package is, the package
     is ready. **The stored object is not looked at**: this function's sessions read
     nothing, and the upload link's signature already admits only the registered size,
     type and SHA-256. **The verdict that makes a package ready also queues its read**
     (owner, 2026-12-28), once it is committed: one job with two IDs on the ingest queue,
     the same job the sweeper sends. If it cannot be sent, the verdict stands and the
     sweeper queues the read at its next run.
   - `THREATS_FOUND`: the package is refused, an audit row (category `security`,
     `package_threat_found`) is written in the same transaction, **every file of the
     package is removed at once**, and a security notice is sent. There is no quarantine
     copy: a cases bucket keeps nothing.
   - `UNSUPPORTED`, `FAILED` or `ACCESS_DENIED` (except `OBJECT_E_TAG_CHANGED`: a newer
     write is being scanned): the package is refused, and its files removed at once.
4. A verdict for a package that has already ended (a file that arrived late) removes what
   is there again.

**Removal and its proof** (`remove_and_prove`, also the sweeper's). With a `case_remove`
session for that one package: every object under its prefix is deleted, and the prefix is
listed again. Each file's `removed_at` is set; the package's `emptied_at` and its files'
`seen_gone_at` are set only when the listing was empty **and the package's upload links
have ended**, so that nothing can arrive afterwards. Until then the sweeper comes back.

**The sweep** (`sweep`, run by the sweeper every five minutes), for each tenant with
package work: packages with no verdict after 30 minutes are refused; live packages whose
file period is over are expired; and every ended package not yet seen empty is removed, and
proved once its links have ended. A withdrawn package's files are therefore gone within
about five minutes, and the proof follows within about twenty.

**Removed once read** (`sweep_read`, also every five minutes; owner, 2026-12-28), for a
tenant whose file period is 0: once a package's read is recorded, well or badly, its
uploaded files are removed. **The package stays usable, and the text read from it stays
until the package ends** (a day after it was made, or when it is withdrawn): an analysis
and a summary use that text and never an uploaded file. Each file is marked removed when
S3 accepts it, and seen gone only from an empty listing after the upload links have ended.

Nothing here reads an uploaded file, logs a key's content or holds a file name (there is
none). Errors that might pass (the database, the storage service, S3) raise, so Lambda
retries the event and then sends it to this function's dead-letter queue.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine, text

from assay_db import audit, packages
from assay_schemas.pipeline import PackageReadJob
from assay_tss import keys, naming
from assay_workers.package_store import PackageRemoverSource
from assay_workers.runtime import (
    Notices,
    PackageReadQueue,
    Settings,
    lookup_tx,
    tenant_fields,
    tenant_tx,
)
from assay_workers.scan import CLEAN, HELD, SUPERSEDED, THREATS, UNNAMED_THREAT, parse

log = logging.getLogger()
log.setLevel(logging.INFO)

SERVICE = "cases"
SYSTEM = "system"
SECURITY_CATEGORY = "security"
NOTICE_SUBJECT = "Assay Insights security notice: malware in a draft package"


@dataclass(frozen=True)
class Deps:
    engine: Engine
    removers: PackageRemoverSource
    name_prefix: str
    # The security-notice topic. None: no notice is sent (the audit row is still written).
    notices: Notices | None = None
    # The ingest queue, for the read of a package that has just become ready. None: the
    # sweeper alone starts it.
    reads: PackageReadQueue | None = None


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --- Removal and its proof ---------------------------------------------------------------


def remove_and_prove(
    engine: Engine,
    removers: PackageRemoverSource,
    tenant_id: uuid.UUID,
    package_id: uuid.UUID,
    *,
    service: str,
) -> dict[str, Any]:
    """Remove what is under an ended package's prefix, and record it. What it did, as
    numbers. Never for a live package: the caller has ended it, and this looks again."""
    with tenant_tx(engine, tenant_id) as conn:
        package = packages.get(conn, package_id)
    if package is None or package.status in packages.LIVE:
        return {"removed": 0, "emptied": False, "skipped": True}
    remover = removers.package_remover(
        tenant_id, package_id, service, f"package-{package_id.hex[:16]}"
    )
    removed = remover.remove()
    empty = remover.seen_empty()
    # And what was read from it (slice 3): one object, removed by a session of its own.
    # A package is empty only when both are seen gone.
    text = removers.package_text_remover(
        tenant_id, package_id, service, f"package-{package_id.hex[:16]}"
    )
    removed += text.remove()
    empty = text.seen_empty() and empty
    at = _now()
    with tenant_tx(engine, tenant_id) as conn:
        locked = packages.lock(conn, package_id)
        if locked is None or locked.status in packages.LIVE:
            return {"removed": removed, "emptied": False, "skipped": True}
        marked = packages.mark_removed(conn, package_id, at)
        emptied = empty and packages.mark_emptied(conn, package_id, at)
        if marked or emptied or removed:
            audit.write(
                conn,
                tenant_id=tenant_id,
                actor=audit.AuditActor(role=SYSTEM),
                category=packages.AUDIT_CATEGORY,
                action=packages.FILES_REMOVED,
                target_type=packages.TARGET,
                target_id=str(package_id),
                target_label=None,
                detail={
                    "reason": locked.reason,
                    "files_marked": marked,
                    "objects_removed": removed,
                    "seen_empty": empty,
                    "emptied": emptied,
                    "by": service,
                },
            )
    result = {"removed": removed, "emptied": emptied, "skipped": False}
    log.info(
        "package files removed",
        extra=tenant_fields(tenant_id) | {"package_id": str(package_id)} | result,
    )
    return result


def remove_read_files(
    engine: Engine,
    removers: PackageRemoverSource,
    tenant_id: uuid.UUID,
    package_id: uuid.UUID,
    *,
    service: str,
) -> dict[str, int]:
    """Remove the uploaded files of a ready package that has been read, and record it. What
    it did, as numbers. Never the text read from it, and never a package whose read is not
    recorded or whose period is not 0: this looks before it removes and again after."""
    nothing = {"removed": 0, "marked": 0, "seen_gone": 0}
    with tenant_tx(engine, tenant_id) as conn:
        if not packages.lock_read_to_remove(conn, tenant_id, package_id):
            return nothing
    remover = removers.package_remover(
        tenant_id, package_id, service, f"package-{package_id.hex[:16]}"
    )
    # The proof counts only if the links had ended before the files were removed and looked
    # for: a file put back in between would otherwise be missed.
    began = _now()
    removed = remover.remove()
    empty = remover.seen_empty()
    with tenant_tx(engine, tenant_id) as conn:
        if packages.lock(conn, package_id) is None:
            return nothing
        at = _now()
        marked = packages.mark_removed(conn, package_id, at)
        gone = packages.mark_read_files_gone(conn, package_id, began, at) if empty else 0
        if marked or gone or removed:
            audit.write(
                conn,
                tenant_id=tenant_id,
                actor=audit.AuditActor(role=SYSTEM),
                category=packages.AUDIT_CATEGORY,
                action=packages.FILES_REMOVED,
                target_type=packages.TARGET,
                target_id=str(package_id),
                target_label=None,
                detail={
                    "reason": packages.READ_REASON,
                    "files_marked": marked,
                    "objects_removed": removed,
                    "seen_empty": empty,
                    "files_seen_gone": gone,
                    "emptied": False,
                    "by": service,
                },
            )
    result = {"removed": removed, "marked": marked, "seen_gone": gone}
    log.info(
        "package files removed once read",
        extra=tenant_fields(tenant_id) | {"package_id": str(package_id)} | result,
    )
    return result


# --- The security notice -----------------------------------------------------------------


@dataclass(frozen=True)
class Threat:
    """What a notice says. IDs, a threat name and an email address. There is no file name."""

    tenant_id: uuid.UUID
    tenant_name: str | None
    uploader_id: uuid.UUID | None
    uploader_email: str | None
    package_id: uuid.UUID
    file_id: uuid.UUID
    kind: str
    threat: str
    at: dt.datetime

    def message(self) -> str:
        return "\n".join(
            [
                "A file uploaded to Assay Insights as part of a draft package was found to "
                "contain malware. The package was refused and all of its files were removed. "
                "Nothing of it was read or analysed.",
                "",
                f"Threat (GuardDuty): {self.threat}",
                f"Time (UTC): {self.at:%Y-%m-%d %H:%M:%S}",
                f"Tenant: {self.tenant_name or 'unknown'} ({self.tenant_id})",
                f"Uploaded by: {self.uploader_email or 'unknown'} ({self.uploader_id})",
                f"Package ID: {self.package_id}",
                f"File ID: {self.file_id} (kind: {self.kind})",
                "",
                "This is a security notice, not a system failure. The audit history has a "
                "'security' row for it (package_threat_found).",
            ]
        )


def describe(conn: Connection, package: Any, file: Any, threat: str | None) -> Threat:
    tenant = conn.execute(
        text("SELECT name FROM assay.tenants WHERE id = :id"), {"id": package.tenant_id}
    ).scalar_one_or_none()
    user = conn.execute(
        text("SELECT id, email FROM assay.users WHERE id = :id"), {"id": package.created_by}
    ).one_or_none()
    return Threat(
        tenant_id=package.tenant_id,
        tenant_name=tenant,
        uploader_id=user.id if user else None,
        uploader_email=user.email if user else None,
        package_id=package.id,
        file_id=file.id,
        kind=file.kind,
        threat=threat or UNNAMED_THREAT,
        at=_now(),
    )


def audit_threat(conn: Connection, t: Threat) -> None:
    audit.write(
        conn,
        tenant_id=t.tenant_id,
        actor=audit.AuditActor(role=SYSTEM),
        category=SECURITY_CATEGORY,
        action=packages.THREAT_ACTION,
        target_type=packages.TARGET,
        target_id=str(t.package_id),
        target_label=None,
        detail={
            "threat": t.threat,
            "uploaded_by": {
                "user_id": None if t.uploader_id is None else str(t.uploader_id),
                "email": t.uploader_email,
            },
            "package_id": str(t.package_id),
            "file_id": str(t.file_id),
            "kind": t.kind,
        },
    )


def notify(deps: Deps, t: Threat, fields: dict[str, Any]) -> None:
    """Publish the notice and mark the file. A failed publish raises, so Lambda retries the
    event: the retry finds the file infected with no notice sent, and sends it."""
    if deps.notices is None:
        log.warning("no security-notice topic is configured; notice not sent", extra=fields)
        return
    deps.notices.publish(subject=NOTICE_SUBJECT, message=t.message())
    with tenant_tx(deps.engine, t.tenant_id) as conn:
        conn.execute(
            text(
                "UPDATE assay.package_files SET notice_sent_at = now() "
                "WHERE id = :id AND notice_sent_at IS NULL"
            ),
            {"id": t.file_id},
        )
    log.info("security notice sent", extra=fields)


def queue_read(
    deps: Deps, tenant_id: uuid.UUID, package_id: uuid.UUID, fields: dict[str, Any]
) -> None:
    """Ask for the package's read now. Never a failure of the verdict: it is recorded, and
    the package stays due, so the sweeper asks again within five minutes."""
    if deps.reads is None:
        return
    try:
        deps.reads.send_reads([PackageReadJob(tenant_id=tenant_id, package_id=package_id)])
    except Exception as exc:  # by its name only
        log.warning(
            "a ready package's read was not queued; the sweeper will",
            extra=fields | {"error": type(exc).__name__},
        )
        return
    log.info("package read queued", extra=fields)


# --- One verdict -------------------------------------------------------------------------


def handle(event: dict[str, Any], deps: Deps) -> str:
    """Returns what was done, for the log and the tests."""
    scan = parse(event)
    if scan is None:
        log.warning("not a scan result event; ignored")
        return "ignored_event"
    fields: dict[str, Any] = {"event_id": scan.event_id, "result": scan.result}
    if scan.key == keys.isolation_fixture_cases_key():
        # The isolation tests' one object in a cases bucket, written and removed by them.
        # No file can have this key (`cases_upload_key` refuses the reserved ID).
        log.info("scan result for the isolation tests' cases fixture; ignored", extra=fields)
        return "isolation_fixture"
    parsed = keys.parse_cases_upload_key(scan.key)
    if parsed is None:
        if scan.key.startswith(keys.CASES_UPLOADS_PREFIX):
            log.error("scan result for an uploads key no package file can have", extra=fields)
            return "not_a_file_key"
        log.info("scan result outside uploads; ignored", extra=fields)
        return "outside_uploads"
    package_id, file_id = parsed
    fields |= {"package_id": str(package_id), "file_id": str(file_id)}

    with lookup_tx(deps.engine) as conn:
        tenant_id = packages.tenant_for_upload(conn, scan.key)
    if tenant_id is None:
        log.error("scan result for a key no package file was registered under", extra=fields)
        return "unregistered"
    fields |= tenant_fields(tenant_id)
    if scan.bucket != naming.cases_bucket_name(deps.name_prefix, tenant_id):
        log.error("scan result names a bucket that is not the file's tenant's", extra=fields)
        return "wrong_bucket"
    if scan.result not in (CLEAN, THREATS, *HELD):
        log.error("unknown scan result; ignored", extra=fields)
        return "unknown_result"
    if scan.result == "ACCESS_DENIED" and SUPERSEDED in scan.reasons:
        log.info("scan superseded by a newer write; waiting for its result", extra=fields)
        return "superseded"

    status = (
        packages.CLEAN
        if scan.result == CLEAN
        else packages.INFECTED
        if scan.result == THREATS
        else packages.UNSCANNED
    )
    threat: Threat | None = None
    with tenant_tx(deps.engine, tenant_id) as conn:
        package = packages.lock(conn, package_id)
        file = next((f for f in packages.files_of(conn, package_id) if f.id == file_id), None)
        if package is None or file is None or file.s3_key != scan.key:
            log.error("scan result does not match its registration", extra=fields)
            return "unregistered"
        verdict = packages.record_verdict(
            conn, package, file, status=status, scan_result=scan.result, now=_now()
        )
        if verdict.repeat:
            log.info("scan result already recorded", extra=fields | {"file_status": file.status})
            if file.status == packages.INFECTED and file.notice_sent_at is None:
                # Recorded, but its notice was never published: send it now.
                threat = describe(conn, package, file, scan.threat)
        elif status == packages.INFECTED:
            threat = describe(conn, package, file, scan.threat)
            audit_threat(conn, threat)
            # INFO on purpose: a threat is a security notice, not a pipeline error.
            log.info("threat found in a package; its files are removed", extra=fields)
        over = verdict.ended or package.status not in packages.LIVE
        pending = over and package.emptied_at is None
    outcome = "already_recorded" if verdict.repeat else verdict.file_status
    if not verdict.repeat:
        log.info(
            "package verdict recorded",
            extra=fields | {"file_status": verdict.file_status, "package": verdict.package_status},
        )
    if not verdict.repeat and verdict.package_status == packages.READY:
        # After the commit: the starter and the claim look at the package's own rows.
        queue_read(deps, tenant_id, package_id, fields)
    if pending:
        # The package is over: whatever is under its prefix goes now, also a file that
        # arrived after the package had ended.
        remove_and_prove(deps.engine, deps.removers, tenant_id, package_id, service=SERVICE)
    if threat is not None:
        # Last: everything else about the verdict is done, whatever happens to the notice.
        notify(deps, threat, fields)
    return outcome


# --- The sweep ---------------------------------------------------------------------------


def sweep(
    engine: Engine, removers: PackageRemoverSource | None, now: dt.datetime, *, service: str
) -> dict[str, Any]:
    """Every tenant's package work. One tenant's failure never stops the others. What it
    did, as numbers."""
    with lookup_tx(engine) as conn:
        tenants = packages.tenants_with_work(conn, now)
    totals = {"tenants": len(tenants), "refused": 0, "expired": 0, "emptied": 0, "waiting": 0}
    for tenant_id in tenants:
        fields = tenant_fields(tenant_id)
        try:
            with tenant_tx(engine, tenant_id) as conn:
                refused = packages.refuse_overdue(conn, now)
                expired = packages.expire_due(conn, tenant_id, now)
            totals["refused"] += len(refused)
            totals["expired"] += len(expired)
            if refused:
                # A file that was registered and got no verdict: an upload that never came,
                # or a scan that never did. WARNING, with counts only.
                log.warning(
                    "packages refused for want of a verdict",
                    extra=fields | {"packages": len(refused)},
                )
            if removers is None:
                continue
            with tenant_tx(engine, tenant_id) as conn:
                ended = [row.id for row in packages.to_empty(conn)]
            for package_id in ended:
                done = remove_and_prove(engine, removers, tenant_id, package_id, service=service)
                totals["emptied" if done["emptied"] else "waiting"] += 1
        except Exception as exc:
            # By its name only; the ERROR line raises the caller's alarm.
            log.error(
                "package sweep failed for a tenant", extra=fields | {"error": type(exc).__name__}
            )
    return totals


def sweep_read(
    engine: Engine, removers: PackageRemoverSource, now: dt.datetime, *, service: str
) -> dict[str, int]:
    """The uploaded files of every package that has been read, where the period is 0. One
    tenant's failure never stops the others. What it did, as numbers."""
    with lookup_tx(engine) as conn:
        tenants = packages.tenants_with_ready(conn)
    totals = {"tenants": len(tenants), "packages": 0, "files_removed": 0, "files_seen_gone": 0}
    for tenant_id in tenants:
        try:
            with tenant_tx(engine, tenant_id) as conn:
                due = packages.read_to_remove(conn, tenant_id, now)
            for package_id in due:
                done = remove_read_files(engine, removers, tenant_id, package_id, service=service)
                totals["packages"] += 1
                totals["files_removed"] += done["marked"]
                totals["files_seen_gone"] += done["seen_gone"]
        except Exception as exc:
            # By its name only; the ERROR line raises the caller's alarm.
            log.error(
                "read files not removed for a tenant",
                extra=tenant_fields(tenant_id) | {"error": type(exc).__name__},
            )
    return totals


_deps: Deps | None = None


def _state() -> Deps:
    global _deps
    if _deps is None:
        from assay_workers.package_store import TssPackageRemoverSource
        from assay_workers.runtime import SnsNotices, SqsIngestQueue, app_tenant_engine

        settings = Settings.from_env()
        _deps = Deps(
            engine=app_tenant_engine(),
            removers=TssPackageRemoverSource(settings.tss_endpoint_url, region=settings.region),
            name_prefix=settings.name_prefix,
            notices=(
                SnsNotices(settings.security_topic_arn, region=settings.region)
                if settings.security_topic_arn
                else None
            ),
            reads=(
                SqsIngestQueue(settings.ingest_queue_url, region=settings.region)
                if settings.ingest_queue_url
                else None
            ),
        )
    return _deps


def handler(event: dict[str, Any], context: object) -> dict[str, str]:
    return {"outcome": handle(event, _state())}
