"""Removing a commentary or an Envelope summary of a draft package once the tenant's period
for it is over, and proving it (owner, 2026-12-27; migration 0044).

Run by the sweeper every five minutes. For each tenant with a record past its period:

1. the records are read from the tenant's own rows (`assay_db.records.past_period`), the
   oldest first, at most `MAX_A_RUN` of each kind a run;
2. for each package and kind, a session of the storage service that may remove objects under
   that package's one prefix of that kind (`case_commentary_remove`,
   `case_summary_remove`), and list for one key at a time. **It reads nothing and writes
   nothing, and a commentary's session reaches no summary**;
3. each object is deleted and then looked for. **Only one that is seen gone is recorded**
   (`record_removals`): a removal that did not take is tried again at the next sweep. A
   delete in a cases bucket is final: it has no versions;
4. one audit row a run for a tenant (category `document`, `package_records_removed`), with
   counts and the two periods, and no ID of a person's.

The analysis's and the summary's own rows stay: counts and codes, no word. One tenant's
failure never stops another's: an ERROR line, by the error's name only, raises the
sweeper's alarm, and nothing is recorded that was not seen gone.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections import defaultdict
from typing import Any, Protocol

from sqlalchemy import Engine

from assay_db import audit, records
from assay_workers.runtime import lookup_tx, tenant_fields, tenant_tx

log = logging.getLogger()

# The most records of each kind one run removes for a tenant.
MAX_A_RUN = 100
SYSTEM = "system"
AUDIT_CATEGORY = "document"
REMOVED = "package_records_removed"
TARGET = "package_records"
NOT_REMOVED = "package records not removed for a tenant"


class RecordRemover(Protocol):
    def remove(self, key: str) -> bool:
        """Delete one record's object and look for it. Whether it is seen gone."""
        ...


class RecordRemoverSource(Protocol):
    def record_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, kind: str, service: str, job: str
    ) -> RecordRemover: ...


def sweep_tenant(
    engine: Engine,
    source: RecordRemoverSource,
    tenant_id: uuid.UUID,
    now: dt.datetime,
    *,
    service: str,
) -> dict[str, int]:
    with tenant_tx(engine, tenant_id) as conn:
        due = records.past_period(conn, now, MAX_A_RUN)
        periods = {kind: records.period(conn, tenant_id, kind) for kind in records.KINDS}
    by_session: dict[tuple[uuid.UUID, str], list[records.Record]] = defaultdict(list)
    for record in due:
        by_session[(record.package_id, record.kind)].append(record)
    counts = dict.fromkeys(records.KINDS, 0)
    waiting = 0
    try:
        for (package_id, kind), found in by_session.items():
            remover = source.record_remover(
                tenant_id, package_id, kind, service, f"{kind}-{package_id.hex[:16]}"
            )
            gone = [record for record in found if remover.remove(record.key)]
            waiting += len(found) - len(gone)
            with tenant_tx(engine, tenant_id) as conn:
                counts[kind] += records.mark_removed(conn, tenant_id, gone)
    finally:
        # What was removed and recorded is audited, also when a later one failed.
        if any(counts.values()):
            with tenant_tx(engine, tenant_id) as conn:
                audit.write(
                    conn,
                    tenant_id=tenant_id,
                    actor=audit.AuditActor(role=SYSTEM),
                    category=AUDIT_CATEGORY,
                    action=REMOVED,
                    target_type=TARGET,
                    target_id=str(tenant_id),
                    target_label=None,
                    detail={
                        "reason": "period_over",
                        "commentaries": counts[records.COMMENTARY],
                        "summaries": counts[records.SUMMARY],
                        "commentary_days": periods[records.COMMENTARY],
                        "summary_days": periods[records.SUMMARY],
                        "seen_gone": True,
                        "by": service,
                    },
                )
    return {
        "commentaries": counts[records.COMMENTARY],
        "summaries": counts[records.SUMMARY],
        "waiting": waiting,
    }


def sweep(
    engine: Engine, source: RecordRemoverSource, now: dt.datetime, *, service: str
) -> dict[str, Any]:
    """Every tenant's records past their period. What it did, as numbers."""
    with lookup_tx(engine) as conn:
        tenants = records.tenants_past_period(conn, now)
    totals = {"tenants": len(tenants), "commentaries": 0, "summaries": 0, "waiting": 0}
    for tenant_id in tenants:
        try:
            done = sweep_tenant(engine, source, tenant_id, now, service=service)
        except Exception as exc:
            # By its name only. What was not recorded is tried again at the next sweep.
            log.error(NOT_REMOVED, extra=tenant_fields(tenant_id) | {"error": type(exc).__name__})
            continue
        for name, count in done.items():
            totals[name] += count
        if done["waiting"]:
            log.warning(
                "package records still there after their removal",
                extra=tenant_fields(tenant_id) | {"records": done["waiting"]},
            )
    return totals
