"""Starting the read of a ready package (temporary packages, slice 3, part 2d).

Run by the sweeper, every five minutes, after its other work. **It is the net** (owner,
2026-12-28): the function that records scan verdicts queues a package's read the moment the
last one is clean (`cases.queue_read`), and this queues whatever is still due: a job that
could not be sent, a read whose task died, a tenant that was suspended and is active again.

For each tenant that has a ready package (`pipeline.tenants_with_ready_packages`), in that
tenant only, and only while the tenant is active:

- A ready package with **no record of a read and no live grant** is due.
- If its read was already started `MAX_READ_TRIES` times (a grant was made each time) and
  none of them left a record, it is **given up**: its `package_reads` row says `failed`,
  `read_failed`, with every count 0, and an ERROR line raises the sweeper's alarm. Nothing
  starts it again.
- Otherwise one job is sent to the ingest queue, after the tenant's transaction commits:
  the tenant's ID and the package's ID, and nothing else. The starter turns it into one
  execution of the packages state machine.

A package whose execution is still waiting for a worker slot has no grant yet, so it is
queued again on each sweep; the starter then starts the same execution a second time,
which is a no-op.

Nothing here reads a file, asks for a storage session, or holds a key or a file name.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Engine

from assay_db import batches, packages
from assay_schemas.pipeline import PackageReadJob
from assay_tss import keys
from assay_workers.runtime import PackageReadQueue, lookup_tx, tenant_fields, tenant_tx

log = logging.getLogger()

GIVEN_UP = "a package's read was started and never recorded; given up"


def sweep_tenant(engine: Engine, queue: PackageReadQueue, tenant_id: uuid.UUID) -> dict[str, int]:
    """What was done for one tenant: how many reads were queued, and how many given up."""
    jobs: list[PackageReadJob] = []
    given_up: list[tuple[uuid.UUID, int]] = []
    with tenant_tx(engine, tenant_id) as conn:
        if not batches.tenant_is_active(conn, tenant_id):
            # A suspended tenant's packages wait, as its documents do.
            return {"queued": 0, "given_up": 0, "held": 1}
        for row in packages.to_read(conn):
            if keys.is_reserved(row.id):
                continue
            if row.tries >= packages.MAX_READ_TRIES:
                packages.give_up_read(conn, tenant_id, row.id)
                given_up.append((row.id, int(row.tries)))
            else:
                jobs.append(PackageReadJob(tenant_id=tenant_id, package_id=row.id))
    fields = tenant_fields(tenant_id)
    for package_id, tries in given_up:
        log.error(GIVEN_UP, extra=fields | {"package_id": str(package_id), "tries": tries})
    queued = 0
    if jobs:
        try:
            queue.send_reads(jobs)
            queued = len(jobs)
        except Exception:
            # They stay due, so the next sweep queues them again.
            log.exception("package reads not queued", extra=fields | {"packages": len(jobs)})
    return {"queued": queued, "given_up": len(given_up), "held": 0}


def sweep(engine: Engine, queue: PackageReadQueue) -> dict[str, Any]:
    with lookup_tx(engine) as conn:
        tenants = packages.tenants_with_ready(conn)
    totals = {"tenants": len(tenants), "queued": 0, "given_up": 0, "held": 0, "failed": 0}
    for tenant_id in tenants:
        try:
            done = sweep_tenant(engine, queue, tenant_id)
        except Exception:
            # One tenant's failure never stops the others; the ERROR line raises an alarm.
            log.exception("package reads sweep failed for a tenant", extra=tenant_fields(tenant_id))
            totals["failed"] += 1
            continue
        for key, value in done.items():
            totals[key] += value
    return totals
