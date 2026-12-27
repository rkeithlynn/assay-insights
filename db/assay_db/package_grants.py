"""A grant to read one ready package (migration 0038; temporary packages, slice 3).

The pipeline calls `claim()` as `app_tenant`, in the package's tenant, just before the
worker task that reads the package starts, and passes the returned token to that one task.
Only the token's SHA-256 is stored. The task presents the token to the Tenant Storage
Service, which takes the tenant from the grant's row (`pipeline.package_grant`) and answers
only while the grant is live **and the package is ready**. `end()` runs when the task is
over, whatever its outcome, and the expiry covers a release that never ran.

A live grant is also one of the tenant's worker slots: `claim()` returns None while the
tenant's live grants, a document's attempt or a package's read alike, are `max_per_tenant`.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Connection, text

from assay_db.grants import new_token, token_hash

LIVE = "ended_at IS NULL AND expires_at > now()"


def live_slots(conn: Connection) -> int:
    """The tenant's worker slots in use: its live grants of both kinds."""
    return int(
        conn.execute(
            text(
                f"SELECT (SELECT count(*) FROM assay.worker_grants WHERE {LIVE}) "  # noqa: S608  # nosec B608
                f"+ (SELECT count(*) FROM assay.package_grants WHERE {LIVE})"
            )
        ).scalar_one()
    )


def claim(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    package_id: uuid.UUID,
    max_per_tenant: int,
    ttl: dt.timedelta,
) -> str | None:
    """Take a worker slot for this package's read and return its token, or None if the
    tenant has none free. Any earlier grant for the package ends first, so a repeated claim
    leaves one live grant, and the earlier token is dead."""
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"worker-grants:{tenant_id}"},
    )
    end(conn, package_id=package_id)
    if live_slots(conn) >= max_per_tenant:
        return None
    token = new_token()
    conn.execute(
        text(
            "INSERT INTO assay.package_grants (tenant_id, package_id, token_hash, expires_at) "
            "VALUES (:tenant_id, :package_id, :token_hash, now() + :ttl)"
        ),
        {
            "tenant_id": tenant_id,
            "package_id": package_id,
            "token_hash": token_hash(token),
            "ttl": ttl,
        },
    )
    return token


def end(conn: Connection, *, package_id: uuid.UUID) -> int:
    """End every live grant for the package. Returns how many ended."""
    result = conn.execute(
        text(
            "UPDATE assay.package_grants SET ended_at = now() "
            "WHERE package_id = :package_id AND ended_at IS NULL"
        ),
        {"package_id": package_id},
    )
    return int(result.rowcount)
