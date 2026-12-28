"""Temporary packages (owner, 2026-12-27; migration 0037): what the API, the function that
records scan verdicts for cases buckets, and the sweeper share.

A **package** is a draft loan package's files, uploaded to be analysed or summarised before
signing. **Nothing of it is ever a document.** Its files live in the tenant's cases bucket
under `uploads/{package}/` and are removed when the package ends or the tenant's period is
over. No file name reaches this module: the browser keeps the names.

How a package goes:

1. **Made**, with all its files, in one request: `uploading`. Each file has a kind the person
   chose, a media type, a size and a SHA-256; its upload link signs the last three.
2. **A verdict for each file** (`record_verdict`):
   - clean: the file is `clean`; when every file is, the package is `ready`;
   - a threat: the file is `infected` and the package is `refused` (`threat_found`);
   - GuardDuty could not scan it: `unscanned`, and the package is `refused` (`not_scanned`).
3. **No verdict in 30 minutes** (`refuse_overdue`): each waiting file is `no_verdict` and the
   package is `refused` (`no_verdict`). Whether the file never arrived or was never scanned
   is not known: nothing may read a file that has no clean verdict.
4. **Withdrawn** by the person who made it or a tenant admin (`withdraw`), or **its period
   over** (`expire_due`).
5. **Removed, and the removal proved** (`mark_removed`, `mark_emptied`): for every ended
   package. A file's `removed_at` is when S3 accepted its object's removal; the package's
   `emptied_at` and its files' `seen_gone_at` are when a listing of its prefix was seen
   empty **after its upload links had ended**, so nothing can arrive afterwards.

Every function runs in the caller's transaction, as `app_tenant` for one tenant.

**A tenant user reaches only the packages they made** (owner, 2026-12-28): `get`, `lock` and
`recent` take `made_by`, that user's ID, and then answer for no other package, exactly as if
it were not there. The API gives it for every caller who is not a tenant admin.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, text

from assay_db.models import PACKAGE_FILE_KINDS, PACKAGE_MEDIA_TYPES

PDF, JPEG, PNG = PACKAGE_MEDIA_TYPES
ENVELOPE = "envelope"
# What a file of each kind may be. A draft envelope is the signing platform's own PDF; an
# ID's two sides are photographs or a scan; anything else may be any of the three.
MEDIA_FOR_KIND: dict[str, tuple[str, ...]] = {
    "envelope": (PDF,),
    "application": (PDF, JPEG, PNG),
    "paystub": (PDF, JPEG, PNG),
    "id_front": (JPEG, PNG, PDF),
    "id_back": (JPEG, PNG, PDF),
    "other": (PDF, JPEG, PNG),
}
# Limits of one package, each refused by the API before anything is written.
MAX_FILES = 12
MAX_ENVELOPES = 1
MAX_PDF_BYTES = 100 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
# How long an upload link lasts at most: as long as its credentials (15 minutes).
LINK_SECONDS = 900
# A file with no verdict this long after its package was made gets none.
VERDICT_WAIT = dt.timedelta(minutes=30)
# By the clock alone a package lives a day at least, also under a period of 0. What 0 adds
# ("removed once read"; owner, 2026-12-28) is `read_to_remove`: the uploaded files of a
# package whose read is recorded go at the next sweep, and the package, with the text read
# from it, stays until it ends.
LEAST_DAYS_BY_CLOCK = 1
# The reason an audit row gives for files removed because they had been read.
READ_REASON = "read"

UPLOADING, READY, REFUSED, WITHDRAWN, EXPIRED = (
    "uploading",
    "ready",
    "refused",
    "withdrawn",
    "expired",
)
LIVE = (UPLOADING, READY)
THREAT_FOUND, NOT_SCANNED, NO_VERDICT, WITHDRAWN_REASON, PERIOD_OVER = (
    "threat_found",
    "not_scanned",
    "no_verdict",
    "withdrawn",
    "period_over",
)
REGISTERED, CLEAN, INFECTED, UNSCANNED, FILE_NO_VERDICT = (
    "registered",
    "clean",
    "infected",
    "unscanned",
    "no_verdict",
)

# Audit (category `document`): IDs, counts and fixed codes. Never a file name; there is none.
AUDIT_CATEGORY = "document"
CREATED, WITHDRAWN_ACTION, FILES_REMOVED = (
    "package_created",
    "package_withdrawn",
    "package_files_removed",
)
THREAT_ACTION = "package_threat_found"
TARGET = "package"


class PackageError(ValueError):
    """A package that may not be made. `code` is what the API answers."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class NewFile:
    """One file as the browser registers it. No name."""

    kind: str
    media_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class Registered:
    file_id: uuid.UUID
    s3_key: str
    media_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class Created:
    package_id: uuid.UUID
    file_days: int
    links_expire_at: dt.datetime
    files: tuple[Registered, ...]


def check_files(files: Sequence[NewFile]) -> None:
    """Refuse a set of files a package may not have, by a fixed code."""
    if not files:
        raise PackageError("package_has_no_file")
    if len(files) > MAX_FILES:
        raise PackageError("package_too_many_files")
    if sum(f.kind == ENVELOPE for f in files) > MAX_ENVELOPES:
        raise PackageError("package_one_envelope")
    for f in files:
        if f.kind not in PACKAGE_FILE_KINDS:
            raise PackageError("package_file_kind")
        if f.media_type not in PACKAGE_MEDIA_TYPES:
            raise PackageError("package_file_type")
        if f.media_type not in MEDIA_FOR_KIND[f.kind]:
            raise PackageError("package_file_type_for_kind")
        most = MAX_PDF_BYTES if f.media_type == PDF else MAX_IMAGE_BYTES
        if not 0 < f.size_bytes <= most:
            raise PackageError("package_file_size")
        if len(f.sha256) != 64 or any(c not in "0123456789abcdef" for c in f.sha256):
            raise PackageError("package_file_sha256")
    if len({f.sha256 for f in files}) != len(files):
        # The same content twice says nothing more, and is most likely a slip.
        raise PackageError("package_file_twice")


def file_days(conn: Connection, tenant_id: uuid.UUID) -> int:
    """The tenant's file period of today, in days."""
    days = conn.execute(
        text("SELECT package_file_retention_days FROM assay.tenants WHERE id = :id"),
        {"id": tenant_id},
    ).scalar_one()
    return int(days)


def create(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    package_id: uuid.UUID,
    files: Sequence[NewFile],
    key_for: Callable[[uuid.UUID], str],
    now: dt.datetime,
) -> Created:
    """A package and its files, `uploading`. `key_for(file_id)` builds each file's key
    (the storage context's key builder, bound to this package: no key is built
    here)."""
    check_files(files)
    days = file_days(conn, tenant_id)
    expires = now + dt.timedelta(seconds=LINK_SECONDS)
    conn.execute(
        text(
            "INSERT INTO assay.packages (id, tenant_id, created_by, created_at, file_days, "
            "links_expire_at) VALUES (:id, :tenant, :user, :now, :days, :expires)"
        ),
        {
            "id": package_id,
            "tenant": tenant_id,
            "user": user_id,
            "now": now,
            "days": days,
            "expires": expires,
        },
    )
    registered: list[Registered] = []
    for f in files:
        file_id = uuid.uuid4()
        key = key_for(file_id)
        conn.execute(
            text(
                "INSERT INTO assay.package_files (id, tenant_id, package_id, kind, media_type, "
                "size_bytes, sha256, s3_key) VALUES (:id, :tenant, :package, :kind, :media, "
                ":size, :sha, :key)"
            ),
            {
                "id": file_id,
                "tenant": tenant_id,
                "package": package_id,
                "kind": f.kind,
                "media": f.media_type,
                "size": f.size_bytes,
                "sha": f.sha256,
                "key": key,
            },
        )
        registered.append(Registered(file_id, key, f.media_type, f.size_bytes, f.sha256))
    return Created(package_id, days, expires, tuple(registered))


PACKAGE_COLUMNS = (
    "id, tenant_id, created_by, created_at, status, reason, file_days, links_expire_at, "
    "ended_at, emptied_at"
)
FILE_COLUMNS = (
    "id, tenant_id, package_id, kind, media_type, size_bytes, sha256, s3_key, status, "
    "scan_result, verdict_at, removed_at, seen_gone_at, notice_sent_at"
)


# With `:made_by` given, that user's own packages and no other.
MADE_BY = "(CAST(:made_by AS uuid) IS NULL OR created_by = CAST(:made_by AS uuid))"


def get(
    conn: Connection, package_id: uuid.UUID, *, made_by: uuid.UUID | None = None
) -> Row[Any] | None:
    return conn.execute(
        text(
            f"SELECT {PACKAGE_COLUMNS} FROM assay.packages WHERE id = :id AND {MADE_BY}"  # noqa: S608  # nosec B608
        ),
        {"id": package_id, "made_by": made_by},
    ).one_or_none()


def lock(
    conn: Connection, package_id: uuid.UUID, *, made_by: uuid.UUID | None = None
) -> Row[Any] | None:
    """The package, locked for this transaction: a verdict, a withdrawal and the sweeper
    never interleave on one package."""
    return conn.execute(
        text(
            f"SELECT {PACKAGE_COLUMNS} FROM assay.packages "  # noqa: S608  # nosec B608
            f"WHERE id = :id AND {MADE_BY} FOR UPDATE"
        ),
        {"id": package_id, "made_by": made_by},
    ).one_or_none()


def files_of(conn: Connection, package_id: uuid.UUID) -> list[Row[Any]]:
    return list(
        conn.execute(
            text(
                f"SELECT {FILE_COLUMNS} FROM assay.package_files "  # noqa: S608  # nosec B608
                "WHERE package_id = :id ORDER BY kind, id"
            ),
            {"id": package_id},
        )
    )


def recent(
    conn: Connection, limit: int = 50, *, made_by: uuid.UUID | None = None
) -> list[Row[Any]]:
    """The tenant's latest packages, or one user's own, with how many files each has and
    who made it."""
    return list(
        conn.execute(
            text(
                f"SELECT {PACKAGE_COLUMNS}, "  # noqa: S608  # nosec B608
                "(SELECT count(*) FROM assay.package_files f WHERE f.package_id = p.id) AS files, "
                "(SELECT r.outcome FROM assay.package_reads r WHERE r.package_id = p.id "
                "ORDER BY r.at DESC, r.id LIMIT 1) AS read, "
                "(SELECT u.email FROM assay.users u WHERE u.tenant_id = p.tenant_id "
                "AND u.id = p.created_by) AS made_by_email, "
                "NOT EXISTS (SELECT 1 FROM assay.package_files f WHERE f.package_id = p.id "
                "AND f.removed_at IS NULL) AS files_removed "
                f"FROM assay.packages p WHERE {MADE_BY} "
                "ORDER BY created_at DESC, id LIMIT :limit"
            ),
            {"limit": limit, "made_by": made_by},
        )
    )


def _end(
    conn: Connection, package_id: uuid.UUID, status: str, reason: str, at: dt.datetime
) -> bool:
    """End a live package. False if it had already ended."""
    done = conn.execute(
        text(
            "UPDATE assay.packages SET status = :status, reason = :reason, ended_at = :at "
            "WHERE id = :id AND status IN ('uploading', 'ready')"
        ),
        {"id": package_id, "status": status, "reason": reason, "at": at},
    )
    return done.rowcount == 1


def withdraw(conn: Connection, package_id: uuid.UUID, now: dt.datetime) -> bool:
    """A person takes a package back. Its files are removed by the next sweep."""
    return _end(conn, package_id, WITHDRAWN, WITHDRAWN_REASON, now)


@dataclass(frozen=True)
class Verdict:
    """What recording a verdict did. `ended`: the package ended by it, so its files go now."""

    file_status: str
    package_status: str
    ended: bool
    # The verdict was recorded by an earlier delivery of the same event.
    repeat: bool = False


def record_verdict(
    conn: Connection,
    package: Row[Any],
    file: Row[Any],
    *,
    status: str,
    scan_result: str,
    now: dt.datetime,
) -> Verdict:
    """One file's verdict (`clean`, `infected` or `unscanned`), with its package locked.

    The first verdict for a file stands: a later one changes nothing (no versioning in a
    cases bucket, and a link's signature admits one content only)."""
    if status not in (CLEAN, INFECTED, UNSCANNED):
        raise ValueError("a verdict is clean, infected or unscanned")
    if file.status != REGISTERED:
        return Verdict(file.status, package.status, ended=False, repeat=True)
    conn.execute(
        text(
            "UPDATE assay.package_files SET status = :status, scan_result = :result, "
            "verdict_at = :at WHERE id = :id AND status = 'registered'"
        ),
        {"id": file.id, "status": status, "result": scan_result, "at": now},
    )
    if status != CLEAN:
        reason = THREAT_FOUND if status == INFECTED else NOT_SCANNED
        ended = _end(conn, package.id, REFUSED, reason, now)
        return Verdict(status, REFUSED if ended else package.status, ended=ended)
    if package.status == UPLOADING:
        waiting = conn.execute(
            text(
                "SELECT count(*) FROM assay.package_files "
                "WHERE package_id = :id AND status <> 'clean'"
            ),
            {"id": package.id},
        ).scalar_one()
        if waiting == 0:
            conn.execute(
                text(
                    "UPDATE assay.packages SET status = 'ready' "
                    "WHERE id = :id AND status = 'uploading'"
                ),
                {"id": package.id},
            )
            return Verdict(status, READY, ended=False)
    return Verdict(status, package.status, ended=False)


def refuse_overdue(conn: Connection, now: dt.datetime) -> list[uuid.UUID]:
    """Packages still `uploading` 30 minutes after they were made: each waiting file gets no
    verdict, and the package is refused. Their IDs."""
    overdue = [
        row.id
        for row in conn.execute(
            text(
                "SELECT id FROM assay.packages WHERE status = 'uploading' "
                "AND created_at < :before ORDER BY created_at FOR UPDATE"
            ),
            {"before": now - VERDICT_WAIT},
        )
    ]
    for package_id in overdue:
        conn.execute(
            text(
                "UPDATE assay.package_files SET status = 'no_verdict', verdict_at = :at "
                "WHERE package_id = :id AND status = 'registered'"
            ),
            {"id": package_id, "at": now},
        )
        _end(conn, package_id, REFUSED, NO_VERDICT, now)
    return overdue


def expire_due(conn: Connection, tenant_id: uuid.UUID, now: dt.datetime) -> list[uuid.UUID]:
    """Live packages whose period is over: the shorter of the period each was made under and
    the tenant's period of today, a day at least by the clock. Their IDs."""
    today = file_days(conn, tenant_id)
    due = [
        row.id
        for row in conn.execute(
            text(
                "SELECT id FROM assay.packages WHERE status IN ('uploading', 'ready') "
                "AND created_at + make_interval(days => greatest(least(file_days, :today), "
                ":least)) <= :now ORDER BY created_at FOR UPDATE"
            ),
            {"today": today, "least": LEAST_DAYS_BY_CLOCK, "now": now},
        )
    ]
    for package_id in due:
        _end(conn, package_id, EXPIRED, PERIOD_OVER, now)
    return due


def to_empty(conn: Connection) -> list[Row[Any]]:
    """Ended packages whose prefix has not been seen empty, the longest ended first. Their
    files are removed at once; the proof waits until their upload links have ended
    (`mark_emptied`), so the sweeper comes back to each until then."""
    return list(
        conn.execute(
            text(
                f"SELECT {PACKAGE_COLUMNS} FROM assay.packages "  # noqa: S608  # nosec B608
                "WHERE status IN ('refused', 'withdrawn', 'expired') AND emptied_at IS NULL "
                "ORDER BY ended_at"
            )
        )
    )


def mark_removed(conn: Connection, package_id: uuid.UUID, now: dt.datetime) -> int:
    """S3 accepted the removal of whatever was under the package's prefix: each file not yet
    marked is marked. How many were."""
    done = conn.execute(
        text(
            "UPDATE assay.package_files SET removed_at = :at "
            "WHERE package_id = :id AND removed_at IS NULL"
        ),
        {"id": package_id, "at": now},
    )
    return int(done.rowcount)


def mark_emptied(conn: Connection, package_id: uuid.UUID, now: dt.datetime) -> bool:
    """A listing of the package's prefix was seen empty. Recorded only for an ended package
    whose links have ended (the database refuses anything else); False if it was not."""
    done = conn.execute(
        text(
            "UPDATE assay.packages SET emptied_at = :at WHERE id = :id AND emptied_at IS NULL "
            "AND status IN ('refused', 'withdrawn', 'expired') AND links_expire_at <= :at"
        ),
        {"id": package_id, "at": now},
    )
    if done.rowcount != 1:
        return False
    conn.execute(
        text(
            "UPDATE assay.package_files SET seen_gone_at = :at "
            "WHERE package_id = :id AND removed_at IS NOT NULL AND seen_gone_at IS NULL"
        ),
        {"id": package_id, "at": now},
    )
    return True


# A ready package under a period of 0 (the shorter of its own and the tenant's of today)
# whose read ran to its end, well or badly: nothing reads its files again.
_READ_AND_DUE = (
    "p.status = 'ready' AND least(p.file_days, :today) = 0 "
    "AND EXISTS (SELECT 1 FROM assay.package_reads r WHERE r.package_id = p.id)"
)


def read_to_remove(conn: Connection, tenant_id: uuid.UUID, now: dt.datetime) -> list[uuid.UUID]:
    """The tenant's packages whose uploaded files are to go because they have been read:
    those with a file not yet removed, and, once their upload links have ended, those with
    a file not yet seen gone (a link still open could have put it back). Oldest first."""
    return [
        row.id
        for row in conn.execute(
            text(
                f"SELECT p.id FROM assay.packages p WHERE {_READ_AND_DUE} "  # noqa: S608  # nosec B608
                "AND EXISTS (SELECT 1 FROM assay.package_files f WHERE f.package_id = p.id "
                "AND (f.removed_at IS NULL OR (f.seen_gone_at IS NULL "
                "AND p.links_expire_at <= :now))) ORDER BY p.created_at, p.id"
            ),
            {"today": file_days(conn, tenant_id), "now": now},
        )
    ]


def lock_read_to_remove(conn: Connection, tenant_id: uuid.UUID, package_id: uuid.UUID) -> bool:
    """Whether the package still is one whose read files are to go, with its row locked."""
    row = conn.execute(
        text(
            f"SELECT p.id FROM assay.packages p WHERE p.id = :id AND {_READ_AND_DUE} "  # noqa: S608  # nosec B608
            "FOR UPDATE OF p"
        ),
        {"id": package_id, "today": file_days(conn, tenant_id)},
    ).one_or_none()
    return row is not None


def mark_read_files_gone(
    conn: Connection, package_id: uuid.UUID, began: dt.datetime, now: dt.datetime
) -> int:
    """A listing of a package's uploads was seen empty, by a removal that began at `began`.
    If its links had ended by then, its removed files are recorded as seen gone. How many.
    The package itself is not empty: the text read from it is there until it ends."""
    done = conn.execute(
        text(
            "UPDATE assay.package_files f SET seen_gone_at = :at FROM assay.packages p "
            "WHERE f.package_id = :id AND p.id = f.package_id AND p.links_expire_at <= :began "
            "AND f.removed_at IS NOT NULL AND f.seen_gone_at IS NULL"
        ),
        {"id": package_id, "began": began, "at": now},
    )
    return int(done.rowcount)


def files_kept_longer_than(conn: Connection, days: int, now: dt.datetime) -> int:
    """How many files of live packages a period of `days` would remove at the next sweep:
    what the Settings page says before a shorter period is saved. With 0, also those of
    packages that have been read."""
    count = conn.execute(
        text(
            "SELECT count(*) FROM assay.package_files f JOIN assay.packages p "
            "ON p.tenant_id = f.tenant_id AND p.id = f.package_id "
            "WHERE p.status IN ('uploading', 'ready') AND f.removed_at IS NULL "
            "AND (p.created_at + make_interval(days => greatest(least(p.file_days, :days), "
            ":least)) <= :now OR (:days = 0 AND p.status = 'ready' AND EXISTS "
            "(SELECT 1 FROM assay.package_reads r WHERE r.package_id = p.id)))"
        ),
        {"days": days, "least": LEAST_DAYS_BY_CLOCK, "now": now},
    ).scalar_one()
    return int(count)


def tenant_for_upload(conn: Connection, key: str) -> uuid.UUID | None:
    """The tenant of the registered package file with this key
    (`pipeline.tenant_for_package_upload`)."""
    value = conn.execute(
        text("SELECT pipeline.tenant_for_package_upload(:key)"), {"key": key}
    ).scalar_one_or_none()
    return None if value is None else uuid.UUID(str(value))


def tenants_with_work(conn: Connection, now: dt.datetime) -> list[uuid.UUID]:
    """The tenants that have a package the sweeper must look at
    (`pipeline.tenants_with_package_work`)."""
    return [
        uuid.UUID(str(row[0]))
        for row in conn.execute(
            text("SELECT * FROM pipeline.tenants_with_package_work(:now)"), {"now": now}
        )
    ]


# --- Starting a ready package's read (slice 3, part 2d; migration 0040) --------------------

# How often a package's read is started before it is given up. Each start that got a worker
# slot made a grant; a read that ran to its end, well or badly, left a record.
MAX_READ_TRIES = 3
READ_FAILED = "read_failed"
READY = "ready"


def tenants_with_ready(conn: Connection) -> list[uuid.UUID]:
    """The tenants that have a ready package (`pipeline.tenants_with_ready_packages`)."""
    return [
        uuid.UUID(str(row[0]))
        for row in conn.execute(text("SELECT * FROM pipeline.tenants_with_ready_packages()"))
    ]


def read_recorded(conn: Connection, package_id: uuid.UUID) -> bool:
    """Whether a read of the package ran to its end, well or badly."""
    return bool(
        conn.execute(
            text("SELECT EXISTS (SELECT 1 FROM assay.package_reads WHERE package_id = :id)"),
            {"id": package_id},
        ).scalar_one()
    )


def read_outcome(conn: Connection, package_id: uuid.UUID) -> str | None:
    """How the package's latest read ended (`read` or `failed`); nothing if none has."""
    row = conn.execute(
        text(
            "SELECT outcome FROM assay.package_reads WHERE package_id = :id "
            "ORDER BY at DESC, id LIMIT 1"
        ),
        {"id": package_id},
    ).one_or_none()
    return None if row is None else str(row.outcome)


def read_tries(conn: Connection, package_id: uuid.UUID) -> int:
    """How often the package's read was started with a worker slot: its grants, live or not."""
    return int(
        conn.execute(
            text("SELECT count(*) FROM assay.package_grants WHERE package_id = :id"),
            {"id": package_id},
        ).scalar_one()
    )


def read_under_way(conn: Connection, package_id: uuid.UUID) -> bool:
    """Whether a task holds a live grant to read the package now."""
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM assay.package_grants WHERE package_id = :id "
                "AND ended_at IS NULL AND expires_at > now())"
            ),
            {"id": package_id},
        ).scalar_one()
    )


def to_read(conn: Connection) -> list[Row[Any]]:
    """The tenant's ready packages with no record of a read and no live grant, oldest
    first: each with `tries`, how often its read was started."""
    return list(
        conn.execute(
            text(
                "SELECT p.id, (SELECT count(*) FROM assay.package_grants g "
                "               WHERE g.package_id = p.id) AS tries "
                "  FROM assay.packages p "
                " WHERE p.status = :ready "
                "   AND NOT EXISTS (SELECT 1 FROM assay.package_reads r "
                "                    WHERE r.package_id = p.id) "
                "   AND NOT EXISTS (SELECT 1 FROM assay.package_grants g "
                "                    WHERE g.package_id = p.id "
                "                      AND g.ended_at IS NULL AND g.expires_at > now()) "
                " ORDER BY p.created_at, p.id"
            ),
            {"ready": READY},
        )
    )


def give_up_read(conn: Connection, tenant_id: uuid.UUID, package_id: uuid.UUID) -> None:
    """Record that the package's read was started and never recorded: `failed`,
    `read_failed`, every count 0. Nothing starts it again."""
    conn.execute(
        text(
            "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason, files, "
            "pages, pages_ocr, pages_unread, fields, fields_flagged, model_calls) "
            "VALUES (:tenant, :package, 'failed', :reason, 0, 0, 0, 0, 0, 0, 0)"
        ),
        {"tenant": tenant_id, "package": package_id, "reason": READ_FAILED},
    )


def files_to_read(conn: Connection, package_id: uuid.UUID) -> list[Row[Any]]:
    """What the task that reads a package is told of each file: its ID, kind, media type,
    size and SHA-256, and whether it scanned clean. **Never its key**: the task builds a
    key from the ID, through its storage context."""
    return list(
        conn.execute(
            text(
                "SELECT id, kind, media_type, size_bytes, sha256, status "
                "FROM assay.package_files WHERE package_id = :id ORDER BY kind, id"
            ),
            {"id": package_id},
        )
    )
