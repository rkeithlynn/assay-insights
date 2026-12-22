"""Stale vectors: an earlier attempt's vectors, removed once a later attempt is the document's
content (owner, 2026-12-21, decision 1c). Part of the sweeper, and of nothing else.

"Process again" writes a new attempt's vectors beside the old ones, and a search hit of an
earlier attempt is dropped (`assay_api.query`). The old vectors still fill the index's
nearest hits: on 2026-12-20, 1,010 of one tenant's 2,570 vectors were such.

The owner's conditions, each held by a test (`tests/unit/test_stale_vectors.py`):

1. **Only the sweeper's kind of storage session removes a vector** (`VECTOR_CLEANUP`), and
   only this module asks for one.
2. **The keys come from the `chunks` table, never from a listing**: a vector's key is its
   document, attempt and chunk number, and each chunk has a row. Chosen are the rows of
   `ready` documents whose attempt is **before** the document's content attempt, with no
   `vector_removals` row. **A content attempt's vectors are never chosen**: the statement
   leaves them out, and `chosen` checks every attempt again before a key is made.
3. **Counting comes first.** In mode `count` (the default, and what a stack that says
   nothing gets) a run only counts and logs the count for each tenant; it asks for no
   storage session and removes nothing. Removal is switched on by stack config
   (`staleVectorRemoval: remove`), after the owner has read the counts.
4. **A cap on removals a run**: `MAX_VECTORS_PER_RUN` vectors, over every tenant. An attempt
   is removed whole or not in that run. An attempt with more vectors than the whole cap is
   taken only as a run's first, so that it is not left for ever: the cap is then passed by
   that one attempt.
5. **Each removal is recorded with counts and IDs only**: a `vector_removals` row (tenant,
   document, attempt, how many, when), written once S3 Vectors has accepted the removal,
   and a log line with the same. No text, no file name, no key.

A removal that fails harms nothing: the old vectors were already ignored, the attempt has no
`vector_removals` row, and the next run tries it again. Removing a key twice is safe. The
attempt's `chunks` rows stay: nothing in the database is deleted.

What it does not reach: a vector with no `chunks` row (the isolation fixtures; an attempt
superseded while it indexed). Finding those needs a listing, which no session may make.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine, text

from assay_db import batches
from assay_tss import keys
from assay_workers.runtime import VectorCleanupSource, lookup_tx, tenant_tx

log = logging.getLogger("assay.pipeline.stale_vectors")

# The two modes, and the stack's environment variable that names one (`staleVectorRemoval`).
MODE_COUNT, MODE_REMOVE = "count", "remove"
MODES = (MODE_COUNT, MODE_REMOVE)
MODE_VARIABLE = "STALE_VECTOR_REMOVAL"
# The most vectors one run removes, over every tenant: four requests to S3 Vectors.
MAX_VECTORS_PER_RUN = 2000
SERVICE = "sweeper"

# The key a log line names its tenant under, where the function's log shows it.
TENANT_KEY = "tenant"
COUNTED = "stale vectors counted"
REMOVED = "stale vectors removed"
NOT_REMOVED = "stale vectors not removed for a tenant"
NOT_AN_EARLIER_ATTEMPT = "an attempt chosen for removal is not before its document's content"

# The attempts of this tenant's ready documents that are before the document's content
# attempt and have no removal recorded, each with its chunk numbers. Run in the tenant's own
# transaction, so row security holds it to the tenant.
STALE = text(
    "SELECT c.document_id, c.attempt, d.content_attempt, "
    "array_agg(c.chunk_no ORDER BY c.chunk_no) AS chunks "
    "FROM assay.chunks c JOIN assay.documents d "
    "ON d.tenant_id = c.tenant_id AND d.id = c.document_id "
    "WHERE d.status = 'ready' AND d.content_attempt IS NOT NULL "
    "AND c.attempt < d.content_attempt "
    "AND NOT EXISTS (SELECT 1 FROM assay.vector_removals r WHERE r.tenant_id = c.tenant_id "
    "AND r.document_id = c.document_id AND r.attempt = c.attempt) "
    "GROUP BY c.document_id, c.attempt, d.content_attempt "
    "ORDER BY c.document_id, c.attempt"
)
RECORD = text(
    "INSERT INTO assay.vector_removals (tenant_id, document_id, attempt, vectors) "
    "VALUES (:tenant, :document, :attempt, :vectors) "
    "ON CONFLICT (tenant_id, document_id, attempt) DO NOTHING"
)


def mode_from(environment: Mapping[str, str]) -> str:
    """The mode the stack set, `count` if it set none. Anything else is refused: a
    misspelt setting must never be read as "remove", nor silently as "count"."""
    value = environment.get(MODE_VARIABLE, "").strip() or MODE_COUNT
    if value not in MODES:
        raise ValueError(f"{MODE_VARIABLE} must be one of {', '.join(MODES)}")
    return value


@dataclass(frozen=True)
class StaleAttempt:
    """One attempt of a document whose vectors may be removed, and its chunk numbers.
    `content_attempt` is the document's own, as read with the row."""

    document_id: uuid.UUID
    attempt: int
    content_attempt: int
    chunks: tuple[int, ...]

    def keys(self) -> list[str]:
        """Its vectors' keys, built by the storage service's own key builder."""
        return [keys.vector_key(self.document_id, self.attempt, chunk) for chunk in self.chunks]


def stale_attempts(conn: Connection) -> list[StaleAttempt]:
    """The tenant's attempts with vectors to remove (the transaction's own tenant)."""
    return [
        StaleAttempt(r.document_id, int(r.attempt), int(r.content_attempt), tuple(r.chunks))
        for r in conn.execute(STALE).all()
    ]


def chosen(attempts: Sequence[StaleAttempt], room: int, *, first: bool) -> list[StaleAttempt]:
    """Those of `attempts` this run removes, in their order, within `room` vectors.

    **Never a content attempt's, or a later one's**: each is checked again here, whatever
    the statement returned, and one that is not before its document's content attempt is
    left out with an ERROR line. An attempt is taken whole or not at all. With `first`
    (nothing was removed in this run yet), an attempt larger than the whole room is taken
    alone."""
    out: list[StaleAttempt] = []
    left = room
    for attempt in attempts:
        if not 1 <= attempt.attempt < attempt.content_attempt or not attempt.chunks:
            log.error(
                NOT_AN_EARLIER_ATTEMPT,
                extra={
                    "document_id": str(attempt.document_id),
                    "attempt": attempt.attempt,
                    "content_attempt": attempt.content_attempt,
                },
            )
            continue
        size = len(attempt.chunks)
        if size <= left:
            out.append(attempt)
            left -= size
        elif first and not out and left == room:
            out.append(attempt)
            break
    return out


def sweep(
    engine: Engine,
    source: VectorCleanupSource | None,
    mode: str,
    now: dt.datetime,
    *,
    most: int = MAX_VECTORS_PER_RUN,
) -> dict[str, Any]:
    """Count every tenant's stale vectors and, in mode `remove`, remove up to `most` of
    them. One tenant's failure never stops the others. What it did, as numbers."""
    if mode not in MODES:
        raise ValueError("not a stale-vector mode")
    with lookup_tx(engine) as conn:
        tenants = batches.stale_vector_tenants(conn)
    counted = removed = attempts_removed = 0
    for tenant_id in tenants:
        # The tenant under two keys. **A Lambda function's own JSON log format leaves out a
        # field named `tenant_id`** (seen in dev on 2026-12-22: the first counts came with
        # no tenant; the steps function's lines have their `document_id` and never their
        # `tenant_id`). The runtime client keeps that name for itself (`_RESERVED_FIELDS`
        # in its log formatter). `TENANT_KEY` is the one that is read in the function's log.
        fields = {"tenant_id": str(tenant_id), TENANT_KEY: str(tenant_id)}
        try:
            with tenant_tx(engine, tenant_id) as conn:
                attempts = stale_attempts(conn)
            vectors = sum(len(a.chunks) for a in attempts)
            counted += vectors
            # The count for each tenant: what the owner reads before removal is switched on.
            log.info(
                COUNTED,
                extra=fields | {"attempts": len(attempts), "vectors": vectors, "mode": mode},
            )
            if mode != MODE_REMOVE or source is None or removed >= most:
                continue
            take = chosen(attempts, most - removed, first=removed == 0)
            if not take:
                continue
            remover = source.vector_cleanup(tenant_id, SERVICE, f"stale-{now:%Y%m%d%H%M}")
            for attempt in take:
                remover.delete(attempt.keys())
                size = len(attempt.chunks)
                # Recorded once S3 Vectors has accepted the removal: counts and IDs only.
                with tenant_tx(engine, tenant_id) as conn:
                    conn.execute(
                        RECORD,
                        {
                            "tenant": tenant_id,
                            "document": attempt.document_id,
                            "attempt": attempt.attempt,
                            "vectors": size,
                        },
                    )
                log.info(
                    REMOVED,
                    extra=fields
                    | {
                        "document_id": str(attempt.document_id),
                        "attempt": attempt.attempt,
                        "vectors": size,
                    },
                )
                removed += size
                attempts_removed += 1
        except Exception as exc:
            # By its name only. The attempt has no removal row, so the next run tries again.
            log.error(NOT_REMOVED, extra=fields | {"error": type(exc).__name__})
    return {
        "mode": mode,
        "tenants": len(tenants),
        "vectors": counted,
        "removed": removed,
        "attempts_removed": attempts_removed,
    }
