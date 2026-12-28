"""What is made from a draft package and kept for a tenant's period: a Contract Analysis's
commentary and an Envelope summary, each one object of the tenant's cases bucket (owner,
2026-12-27; migration 0044).

**Two periods, one for each**, set by the tenant's admin: `commentary_retention_days` and
`summary_retention_days`. A record is past its period when it was made longer ago than the
tenant's period of today: a shorter period reaches what is already there, and so does a
longer one, for what has not been removed yet.

Everything here runs in a tenant's own transaction but `tenants_past_period`, which answers
tenant IDs and nothing else. What a record says is in no row: a row has IDs, a kind and
times. A stored document's analysis has its commentary in the archive bucket, where nothing
can delete it, and a stored document's summary is kept nowhere: neither is here.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, text

COMMENTARY, SUMMARY = "commentary", "summary"
KINDS = (COMMENTARY, SUMMARY)
MOST_DAYS = 396
LEAST_DAYS = 1

# Each kind's own table and its tenant's own period. Fixed names: never a caller's text.
_TABLES: Mapping[str, tuple[str, str]] = {
    COMMENTARY: ("analyses", "commentary_retention_days"),
    SUMMARY: ("envelope_summaries", "summary_retention_days"),
}


@dataclass(frozen=True)
class Record:
    kind: str
    id: uuid.UUID
    package_id: uuid.UUID
    key: str


def tenants_past_period(conn: Connection, now: dt.datetime) -> list[uuid.UUID]:
    rows = conn.execute(
        text("SELECT * FROM pipeline.tenants_with_records_past_period(:now)"), {"now": now}
    )
    return [uuid.UUID(str(row[0])) for row in rows]


def _kept(kind: str) -> str:
    """The records of a kind that are kept: a package's, with an object, not yet removed."""
    table, _ = _TABLES[kind]
    return (
        f"FROM assay.{table} r WHERE r.package_id IS NOT NULL "  # noqa: S608  # nosec B608
        "AND r.result_key IS NOT NULL AND NOT EXISTS (SELECT 1 FROM assay.record_removals x "
        f"WHERE x.tenant_id = r.tenant_id AND x.kind = '{kind}' AND x.record_id = r.id)"
    )


def past_period(conn: Connection, now: dt.datetime, most: int) -> list[Record]:
    """The tenant's records past their period, the oldest first, at most `most` of a kind."""
    found: list[Record] = []
    for kind in KINDS:
        _, period = _TABLES[kind]
        rows = conn.execute(
            text(
                f"SELECT r.id, r.package_id, r.result_key {_kept(kind)} "  # noqa: S608  # nosec B608
                "AND r.requested_at + make_interval(days => "
                f"(SELECT t.{period} FROM assay.tenants t WHERE t.id = r.tenant_id)) <= :now "
                "ORDER BY r.requested_at, r.id LIMIT :most"
            ),
            {"now": now, "most": most},
        )
        found.extend(Record(kind, r.id, r.package_id, str(r.result_key)) for r in rows)
    return found


def older_than(conn: Connection, kind: str, days: int, now: dt.datetime) -> int:
    """How many kept records of a kind a period of `days` would remove at the next sweep:
    what the Settings page says before a shorter period is saved."""
    return int(
        conn.execute(
            text(
                f"SELECT count(*) {_kept(kind)} "
                "AND r.requested_at + make_interval(days => :days) <= :now"
            ),
            {"days": days, "now": now},
        ).scalar_one()
    )


def mark_removed(conn: Connection, tenant_id: uuid.UUID, records: Sequence[Record]) -> int:
    """The records were removed and seen gone. How many were newly marked."""
    marked = 0
    for record in records:
        done = conn.execute(
            text(
                "INSERT INTO assay.record_removals (tenant_id, kind, record_id, package_id) "
                "VALUES (:tenant, :kind, :id, :package) "
                "ON CONFLICT (tenant_id, kind, record_id) DO NOTHING"
            ),
            {
                "tenant": tenant_id,
                "kind": record.kind,
                "id": record.id,
                "package": record.package_id,
            },
        )
        marked += int(done.rowcount)
    return marked


def period(conn: Connection, tenant_id: uuid.UUID, kind: str, *, lock: bool = False) -> int:
    """The tenant's period of today for a kind, in days."""
    _, column = _TABLES[kind]
    return int(
        conn.execute(
            text(
                f"SELECT {column} FROM assay.tenants WHERE id = :id"  # noqa: S608  # nosec B608
                + (" FOR UPDATE" if lock else "")
            ),
            {"id": tenant_id},
        ).scalar_one()
    )
