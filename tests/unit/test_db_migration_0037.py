"""Migration 0037: a draft package and its files, the file-retention rule and the two
lookups (temporary packages, slice 2; owner, 2026-12-27). Tried as each role against a real
PostgreSQL, through `assay_db.packages` where a rule lives there.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import create_engine, text

from assay_db import packages
from assay_db.models import PACKAGE_FILE_DAYS_MOST, PACKAGE_FILE_KINDS
from assay_db.roles import APP_TENANT, APP_WORKER
from assay_tss import keys
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

# The run's own time, not a fixed one: a package's files last a day, and the sweeper judges
# by the real clock.
NOW = dt.datetime.now(dt.UTC).replace(microsecond=0)
SHA = "ab" * 32
OTHER_ROLES = ("platform_reader", "platform_writer", "platform_view_owner", "audit_writer", "tss")


def sha(n: int) -> str:
    return f"{n:064x}"


def new_files(*kinds: str) -> list[packages.NewFile]:
    return [
        packages.NewFile(kind=kind, media_type=packages.PDF, size_bytes=1000 + n, sha256=sha(n))
        for n, kind in enumerate(kinds or ("envelope",))
    ]


class Tenant:
    """One tenant's transactions as `app_tenant`, through SQLAlchemy as the code runs."""

    def __init__(self, db: TestDb, tenant: uuid.UUID, user: uuid.UUID) -> None:
        self.engine = create_engine(
            "postgresql+psycopg://", creator=lambda: psycopg.connect(_conninfo(db.name, APP_TENANT))
        )
        self.tenant, self.user = tenant, user

    def tx(self) -> Any:
        conn = self.engine.begin()
        return _Scoped(conn, self.tenant)

    def make(self, *kinds: str, now: dt.datetime = NOW) -> packages.Created:
        package_id = uuid.uuid4()
        with self.tx() as conn:
            return packages.create(
                conn,
                tenant_id=self.tenant,
                user_id=self.user,
                package_id=package_id,
                files=new_files(*kinds),
                key_for=lambda file_id: keys.cases_upload_key(package_id, file_id),
                now=now,
            )


class _Scoped:
    def __init__(self, begun: Any, tenant: uuid.UUID) -> None:
        self._begun, self._tenant = begun, tenant

    def __enter__(self) -> Any:
        conn = self._begun.__enter__()
        conn.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(self._tenant)}
        )
        return conn

    def __exit__(self, *exc: Any) -> Any:
        return self._begun.__exit__(*exc)


@pytest.fixture
def a(db: TestDb) -> Iterator[Tenant]:
    tenant = Tenant(db, db.seed.tenant_a, db.seed.user_a)
    yield tenant
    tenant.engine.dispose()
    _clean(db)


@pytest.fixture
def b(db: TestDb) -> Iterator[Tenant]:
    tenant = Tenant(db, db.seed.tenant_b, db.seed.user_b)
    yield tenant
    tenant.engine.dispose()


def _clean(db: TestDb) -> None:
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_files")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 1")


def status_of(db: TestDb, package_id: uuid.UUID) -> tuple[Any, ...]:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            "SELECT status, reason, ended_at IS NOT NULL, emptied_at FROM assay.packages "
            "WHERE id = %s",
            (package_id,),
        ).fetchone()
    assert row is not None
    return tuple(row)


def files_of(db: TestDb, package_id: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT status, scan_result, verdict_at IS NOT NULL, removed_at, seen_gone_at "
            "FROM assay.package_files WHERE package_id = %s ORDER BY sha256",
            (package_id,),
        ).fetchall()


def verdict(t: Tenant, made: packages.Created, n: int, status: str, at: dt.datetime = NOW) -> Any:
    result = {"clean": "NO_THREATS_FOUND", "infected": "THREATS_FOUND"}.get(status, "UNSUPPORTED")
    with t.tx() as conn:
        package = packages.lock(conn, made.package_id)
        assert package is not None
        file = next(f for f in packages.files_of(conn, made.package_id) if f.sha256 == sha(n))
        return packages.record_verdict(
            conn, package, file, status=status, scan_result=result, now=at
        )


# --- A package and its files ---------------------------------------------------------------------


def test_a_package_is_made_uploading_with_its_files_and_the_tenants_period(
    db: TestDb, a: Tenant
) -> None:
    made = a.make("envelope", "paystub", "id_front")
    assert made.file_days == 1
    assert made.links_expire_at == NOW + dt.timedelta(minutes=15)
    assert status_of(db, made.package_id) == ("uploading", None, False, None)
    assert files_of(db, made.package_id) == [("registered", None, False, None, None)] * 3
    for f in made.files:
        assert f.s3_key == f"uploads/{made.package_id}/{f.file_id}"
    with psycopg.connect(db.url) as conn:
        columns = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'assay' "
                "AND table_name IN ('packages', 'package_files')"
            )
        }
    # No file name, in any column of either table.
    assert not {c for c in columns if "name" in c}


@pytest.mark.parametrize(
    ("files", "code"),
    [
        ([], "package_has_no_file"),
        (new_files(*["other"] * 13), "package_too_many_files"),
        (new_files("envelope", "envelope"), "package_one_envelope"),
        ([packages.NewFile("selfie", packages.PDF, 10, SHA)], "package_file_kind"),
        ([packages.NewFile("other", "image/gif", 10, SHA)], "package_file_type"),
        ([packages.NewFile("envelope", packages.JPEG, 10, SHA)], "package_file_type_for_kind"),
        ([packages.NewFile("other", packages.PDF, 0, SHA)], "package_file_size"),
        (
            [packages.NewFile("id_front", packages.PNG, packages.MAX_IMAGE_BYTES + 1, SHA)],
            "package_file_size",
        ),
        (
            [packages.NewFile("other", packages.PDF, packages.MAX_PDF_BYTES + 1, SHA)],
            "package_file_size",
        ),
        ([packages.NewFile("other", packages.PDF, 10, "AB" * 32)], "package_file_sha256"),
        (
            [
                packages.NewFile("other", packages.PDF, 10, SHA),
                packages.NewFile("paystub", packages.PDF, 10, SHA),
            ],
            "package_file_twice",
        ),
    ],
)
def test_a_set_of_files_a_package_may_not_have_is_refused_by_a_fixed_code(
    files: list[packages.NewFile], code: str
) -> None:
    with pytest.raises(packages.PackageError) as refused:
        packages.check_files(files)
    assert refused.value.code == code


def test_each_kind_takes_the_media_types_it_may_and_an_envelope_is_a_pdf() -> None:
    assert set(packages.MEDIA_FOR_KIND) == set(PACKAGE_FILE_KINDS)
    assert packages.MEDIA_FOR_KIND["envelope"] == (packages.PDF,)
    for kind in ("application", "paystub", "id_front", "id_back", "other"):
        assert set(packages.MEDIA_FOR_KIND[kind]) == {packages.PDF, packages.JPEG, packages.PNG}
        packages.check_files([packages.NewFile(kind, packages.JPEG, 10, SHA)])


def test_the_database_holds_a_rows_shape_for_every_role(db: TestDb, a: Tenant) -> None:
    made = a.make("envelope")
    file_id = made.files[0].file_id
    with psycopg.connect(db.url, autocommit=True) as conn:  # the superuser, past every grant
        for statement, params in (
            # A live package has no end and no reason; an ended one has both.
            ("UPDATE assay.packages SET status = 'refused' WHERE id = %s", (made.package_id,)),
            ("UPDATE assay.packages SET reason = 'withdrawn' WHERE id = %s", (made.package_id,)),
            ("UPDATE assay.packages SET ended_at = now() WHERE id = %s", (made.package_id,)),
            ("UPDATE assay.packages SET status = 'gone' WHERE id = %s", (made.package_id,)),
            ("UPDATE assay.packages SET file_days = 31 WHERE id = %s", (made.package_id,)),
            ("UPDATE assay.packages SET file_days = -1 WHERE id = %s", (made.package_id,)),
            # The proof is of an ended package.
            ("UPDATE assay.packages SET emptied_at = now() WHERE id = %s", (made.package_id,)),
            # A file's key is its package's and its own ID, and nothing else.
            ("UPDATE assay.package_files SET s3_key = 'uploads/x' WHERE id = %s", (file_id,)),
            (
                "UPDATE assay.package_files SET s3_key = 'inbox/' || package_id || '/' || id "
                "WHERE id = %s",
                (file_id,),
            ),
            ("UPDATE assay.package_files SET kind = 'selfie' WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET media_type = 'image/gif' WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET status = 'clean' WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET verdict_at = now() WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET scan_result = 'a name' WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET seen_gone_at = now() WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET size_bytes = 0 WHERE id = %s", (file_id,)),
            ("UPDATE assay.package_files SET sha256 = 'x' WHERE id = %s", (file_id,)),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(statement, params)
        # The proof is never earlier than the end of the package's links.
        conn.execute(
            "UPDATE assay.packages SET status = 'withdrawn', reason = 'withdrawn', "
            "ended_at = now() WHERE id = %s",
            (made.package_id,),
        )
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                "UPDATE assay.packages SET emptied_at = links_expire_at - interval '1 second' "
                "WHERE id = %s",
                (made.package_id,),
            )
        conn.execute(
            "UPDATE assay.packages SET emptied_at = links_expire_at WHERE id = %s",
            (made.package_id,),
        )


# --- Verdicts ------------------------------------------------------------------------------------


def test_a_package_is_ready_only_when_every_file_is_clean(db: TestDb, a: Tenant) -> None:
    made = a.make("envelope", "paystub")
    first = verdict(a, made, 0, "clean")
    assert (first.file_status, first.package_status, first.ended) == ("clean", "uploading", False)
    assert status_of(db, made.package_id)[0] == "uploading"
    second = verdict(a, made, 1, "clean")
    assert (second.package_status, second.ended) == ("ready", False)
    assert status_of(db, made.package_id) == ("ready", None, False, None)
    assert files_of(db, made.package_id) == [("clean", "NO_THREATS_FOUND", True, None, None)] * 2


@pytest.mark.parametrize(
    ("status", "reason"), [("infected", "threat_found"), ("unscanned", "not_scanned")]
)
def test_a_threat_or_a_file_that_was_not_scanned_refuses_the_whole_package(
    db: TestDb, a: Tenant, status: str, reason: str
) -> None:
    made = a.make("envelope", "paystub")
    verdict(a, made, 0, "clean")
    ended = verdict(a, made, 1, status)
    assert (ended.file_status, ended.package_status, ended.ended) == (status, "refused", True)
    assert status_of(db, made.package_id) == ("refused", reason, True, None)
    # A later clean verdict for another file never makes an ended package ready.
    other = a.make("envelope", "paystub")
    verdict(a, other, 1, status)
    late = verdict(a, other, 0, "clean")
    assert (late.package_status, late.ended) == ("refused", False)
    assert status_of(db, other.package_id)[0] == "refused"


def test_the_first_verdict_for_a_file_stands(db: TestDb, a: Tenant) -> None:
    made = a.make("envelope")
    verdict(a, made, 0, "clean")
    again = verdict(a, made, 0, "infected")
    assert again.repeat and again.file_status == "clean" and not again.ended
    assert status_of(db, made.package_id)[0] == "ready"
    with pytest.raises(ValueError, match="clean, infected or unscanned"):
        verdict(a, made, 0, "no_verdict")


def test_a_package_with_no_verdict_after_thirty_minutes_is_refused(db: TestDb, a: Tenant) -> None:
    old = a.make("envelope", "paystub", now=NOW - dt.timedelta(minutes=31))
    verdict(a, old, 0, "clean", NOW - dt.timedelta(minutes=30))
    fresh = a.make("envelope", now=NOW - dt.timedelta(minutes=29))
    with a.tx() as conn:
        assert packages.refuse_overdue(conn, NOW) == [old.package_id]
    assert status_of(db, old.package_id) == ("refused", "no_verdict", True, None)
    assert [f[0] for f in files_of(db, old.package_id)] == ["clean", "no_verdict"]
    assert status_of(db, fresh.package_id)[0] == "uploading"
    with a.tx() as conn:
        assert packages.refuse_overdue(conn, NOW) == []


def test_a_package_is_withdrawn_once_and_only_while_it_is_live(db: TestDb, a: Tenant) -> None:
    made = a.make("envelope")
    with a.tx() as conn:
        assert packages.withdraw(conn, made.package_id, NOW)
        assert not packages.withdraw(conn, made.package_id, NOW)
    assert status_of(db, made.package_id) == ("withdrawn", "withdrawn", True, None)


# --- The period ----------------------------------------------------------------------------------


def set_period(db: TestDb, tenant: uuid.UUID, days: int) -> None:
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute(
            "UPDATE assay.tenants SET package_file_retention_days = %s WHERE id = %s",
            (days, tenant),
        )


def expired(t: Tenant, now: dt.datetime) -> list[uuid.UUID]:
    with t.tx() as conn:
        return packages.expire_due(conn, t.tenant, now)


def test_a_package_keeps_the_period_it_was_made_under_when_the_tenants_grows(
    db: TestDb, a: Tenant
) -> None:
    made = a.make("envelope")  # under 1 day
    set_period(db, a.tenant, 30)
    later = a.make("paystub")  # under 30 days
    assert (made.file_days, later.file_days) == (1, 30)
    assert expired(a, NOW + dt.timedelta(hours=23, minutes=59)) == []
    assert expired(a, NOW + dt.timedelta(days=1)) == [made.package_id]
    assert status_of(db, made.package_id) == ("expired", "period_over", True, None)
    assert expired(a, NOW + dt.timedelta(days=29, hours=23)) == []
    assert expired(a, NOW + dt.timedelta(days=30)) == [later.package_id]


def test_a_shorter_period_reaches_the_packages_there_are(db: TestDb, a: Tenant) -> None:
    set_period(db, a.tenant, 30)
    made = a.make("envelope")
    at = NOW + dt.timedelta(days=3)
    with a.tx() as conn:
        assert packages.files_kept_longer_than(conn, 30, at) == 0
        assert packages.files_kept_longer_than(conn, 2, at) == 1
        # Not counted for another tenant's period.
    set_period(db, a.tenant, 2)
    assert expired(a, at) == [made.package_id]


def test_removed_once_read_keeps_a_file_a_day_at_most_by_the_clock(db: TestDb, a: Tenant) -> None:
    """A period of 0 is the reader's to carry out. Until something reads, and whenever
    nothing does, the clock removes after a day and never sooner."""
    set_period(db, a.tenant, 0)
    made = a.make("envelope")
    assert made.file_days == 0
    assert expired(a, NOW + dt.timedelta(hours=23)) == []
    assert expired(a, NOW + dt.timedelta(days=1)) == [made.package_id]


def test_the_database_holds_the_periods_limits_for_every_role(db: TestDb) -> None:
    s = db.seed
    for days in (-1, PACKAGE_FILE_DAYS_MOST + 1):
        with psycopg.connect(db.url, autocommit=True) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(
                "UPDATE assay.tenants SET package_file_retention_days = %s WHERE id = %s",
                (days, s.tenant_a),
            )
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        for days in (0, 30, 1):
            conn.execute("UPDATE assay.tenants SET package_file_retention_days = %s", (days,))
        with pytest.raises(errors.CheckViolation), conn.transaction():
            conn.execute("UPDATE assay.tenants SET package_file_retention_days = 31")
    with psycopg.connect(db.url) as conn:
        assert conn.execute(
            "SELECT package_file_retention_days FROM assay.tenants WHERE id = %s", (s.tenant_b,)
        ).fetchone() == (1,)


# --- Removal and its proof -----------------------------------------------------------------------


def test_the_proof_is_recorded_only_for_an_ended_package_after_its_links_have_ended(
    db: TestDb, a: Tenant
) -> None:
    made = a.make("envelope", "paystub")
    links_end = made.links_expire_at
    with a.tx() as conn:
        # Live: nothing to empty, and no proof.
        assert packages.to_empty(conn) == []
        assert not packages.mark_emptied(conn, made.package_id, links_end + dt.timedelta(minutes=1))
        packages.withdraw(conn, made.package_id, NOW)
    with a.tx() as conn:
        # Ended, and its links still work: removed now, proved later.
        assert [row.id for row in packages.to_empty(conn)] == [made.package_id]
        assert packages.mark_removed(conn, made.package_id, NOW + dt.timedelta(minutes=5)) == 2
        assert not packages.mark_emptied(conn, made.package_id, NOW + dt.timedelta(minutes=5))
    assert status_of(db, made.package_id)[3] is None
    after = links_end + dt.timedelta(minutes=1)
    with a.tx() as conn:
        assert [row.id for row in packages.to_empty(conn)] == [made.package_id]
        assert packages.mark_removed(conn, made.package_id, after) == 0
        assert packages.mark_emptied(conn, made.package_id, after)
        assert not packages.mark_emptied(conn, made.package_id, after)
        assert packages.to_empty(conn) == []
    assert status_of(db, made.package_id)[3] == after
    assert [(f[3], f[4]) for f in files_of(db, made.package_id)] == [
        (NOW + dt.timedelta(minutes=5), after)
    ] * 2


# --- Grants, row security and the two lookups ----------------------------------------------------


def test_a_tenant_sees_and_changes_its_own_packages_and_never_anothers(
    db: TestDb, a: Tenant, b: Tenant
) -> None:
    mine, theirs = a.make("envelope"), b.make("envelope")
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        assert conn.execute("SELECT id FROM assay.packages").fetchall() == [(mine.package_id,)]
        assert conn.execute("SELECT count(*) FROM assay.package_files").fetchone() == (1,)
        for statement in (
            "UPDATE assay.packages SET status = 'withdrawn', reason = 'withdrawn', "
            "ended_at = now() WHERE id = %s",
            "UPDATE assay.package_files SET removed_at = now() WHERE package_id = %s",
        ):
            assert conn.execute(statement, (theirs.package_id,)).rowcount == 0
        # A row for another tenant, and a file under another tenant's package.
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                "INSERT INTO assay.packages (tenant_id, created_by, file_days, links_expire_at) "
                "VALUES (%s, %s, 1, now())",
                (s.tenant_b, s.user_b),
            )
        file_id = uuid.uuid4()
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            conn.execute(
                "INSERT INTO assay.package_files (id, tenant_id, package_id, kind, media_type, "
                "size_bytes, sha256, s3_key) VALUES (%s, %s, %s, 'other', 'application/pdf', 1, "
                "%s, %s)",
                (
                    file_id,
                    s.tenant_a,
                    theirs.package_id,
                    SHA,
                    f"uploads/{theirs.package_id}/{file_id}",
                ),
            )
        # What it may change is by column: never who made a package, when, its period or
        # its links' end; never a file's kind, type, size, digest or key. Nothing is deleted.
        for statement in (
            "UPDATE assay.packages SET file_days = 30",
            "UPDATE assay.packages SET links_expire_at = now()",
            "UPDATE assay.packages SET created_at = now()",
            "UPDATE assay.packages SET created_by = created_by",
            "UPDATE assay.packages SET tenant_id = tenant_id",
            "UPDATE assay.package_files SET kind = 'other'",
            "UPDATE assay.package_files SET sha256 = sha256",
            "UPDATE assay.package_files SET size_bytes = 1",
            "UPDATE assay.package_files SET s3_key = s3_key",
            "UPDATE assay.package_files SET media_type = 'image/png'",
            "DELETE FROM assay.packages",
            "DELETE FROM assay.package_files",
        ):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement)
    with as_role(db, APP_TENANT) as conn:  # no tenant set: nothing
        assert conn.execute("SELECT count(*) FROM assay.packages").fetchone() == (0,)
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_files WHERE package_id = %s", (theirs.package_id,))
        conn.execute("DELETE FROM assay.packages WHERE id = %s", (theirs.package_id,))


def test_both_tables_are_under_forced_row_level_security_and_no_other_role_has_them(
    db: TestDb,
) -> None:
    with psycopg.connect(db.url) as conn:
        for table in ("packages", "package_files"):
            assert conn.execute(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass",
                (f"assay.{table}",),
            ).fetchone() == (True, True)
        in_views = conn.execute(
            "SELECT table_schema, table_name FROM information_schema.columns "
            "WHERE table_schema <> 'assay' AND table_name LIKE 'package%'"
        ).fetchall()
        depends = conn.execute(
            "SELECT c.relname FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid "
            "JOIN pg_class c ON c.oid = w.ev_class "
            "WHERE d.refobjid IN ('assay.packages'::regclass, 'assay.package_files'::regclass) "
            "AND c.relkind = 'v'"
        ).fetchall()
    assert in_views == [] and depends == []
    for role in (*OTHER_ROLES, APP_WORKER):
        for table in ("packages", "package_files"):
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT id FROM assay.{table}")
    # The lookup owner reads the columns its two functions need, and no other.
    with psycopg.connect(db.url) as conn:
        conn.execute("SET ROLE pipeline_lookup")
        conn.execute("SELECT tenant_id, s3_key FROM assay.package_files")
        for column in ("kind", "size_bytes", "sha256", "status", "media_type", "id"):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(f"SELECT {column} FROM assay.package_files")
        # (`id` is readable since migration 0038: `package_grant()` finds a package by it.)
        for column in ("created_by", "reason", "ended_at"):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(f"SELECT {column} FROM assay.packages")


def test_the_lookup_for_a_key_answers_its_tenant_and_nothing_else(
    db: TestDb, a: Tenant, b: Tenant
) -> None:
    mine, theirs = a.make("envelope"), b.make("envelope")
    try:
        # With no tenant set, as the function that records verdicts asks.
        with as_role(db, APP_TENANT) as conn:

            def owner(key: str) -> Any:
                return conn.execute(
                    "SELECT pipeline.tenant_for_package_upload(%s)", (key,)
                ).fetchone()[0]  # type: ignore[index]

            assert owner(mine.files[0].s3_key) == a.tenant
            assert owner(theirs.files[0].s3_key) == b.tenant
            assert owner(f"uploads/{uuid.uuid4()}/{uuid.uuid4()}") is None
            assert owner(keys.isolation_fixture_cases_key()) is None
    finally:
        with psycopg.connect(db.url, autocommit=True) as conn:
            conn.execute(
                "DELETE FROM assay.package_files WHERE package_id = %s", (theirs.package_id,)
            )
            conn.execute("DELETE FROM assay.packages WHERE id = %s", (theirs.package_id,))


def with_work(db: TestDb, now: dt.datetime) -> set[uuid.UUID]:
    with as_role(db, APP_TENANT) as conn:
        return {
            r[0]
            for r in conn.execute("SELECT * FROM pipeline.tenants_with_package_work(%s)", (now,))
        }


def test_a_tenant_has_package_work_exactly_when_the_sweeper_has_something_to_do(
    db: TestDb, a: Tenant
) -> None:
    assert with_work(db, NOW) == set()
    made = a.make("envelope")
    # A fresh package: nothing to do.
    assert with_work(db, NOW + dt.timedelta(minutes=29)) == set()
    # No verdict after thirty minutes.
    assert with_work(db, NOW + dt.timedelta(minutes=31)) == {a.tenant}
    verdict(a, made, 0, "clean")
    assert with_work(db, NOW + dt.timedelta(minutes=31)) == set()
    # Live and a day old: its tenant's own session decides whether its period is over.
    # The lookup reads nothing of `tenants`, so it answers the same whatever the period.
    assert with_work(db, NOW + dt.timedelta(hours=23)) == set()
    assert with_work(db, NOW + dt.timedelta(days=1)) == {a.tenant}
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 30")
    assert with_work(db, NOW + dt.timedelta(hours=23)) == set()
    assert with_work(db, NOW + dt.timedelta(days=1)) == {a.tenant}
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 1")
    # Ended: work at once (its files go now), until it is seen empty after its links end.
    with a.tx() as conn:
        packages.withdraw(conn, made.package_id, NOW)
    assert with_work(db, NOW + dt.timedelta(minutes=1)) == {a.tenant}
    after = NOW + dt.timedelta(minutes=16)
    assert with_work(db, after) == {a.tenant}
    with a.tx() as conn:
        packages.mark_removed(conn, made.package_id, after)
        packages.mark_emptied(conn, made.package_id, after)
    assert with_work(db, NOW + dt.timedelta(days=40)) == set()
    with a.tx() as conn:
        assert packages.tenants_with_work(conn, after) == []


def test_the_two_lookups_are_locked_down_and_only_the_tenant_role_may_ask(db: TestDb) -> None:
    for name, result in (
        ("tenant_for_package_upload", "uuid"),
        ("tenants_with_package_work", "SETOF uuid"),
    ):
        with psycopg.connect(db.url) as conn:
            row = conn.execute(
                "SELECT pg_get_function_result(p.oid), r.rolname, p.prosecdef, p.proconfig::text "
                "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'pipeline' AND p.proname = %s",
                (name,),
            ).fetchone()
            grantees = {
                r[0]
                for r in conn.execute(
                    "SELECT grantee FROM information_schema.routine_privileges "
                    "WHERE routine_schema = 'pipeline' AND routine_name = %s",
                    (name,),
                )
            }
        assert row == (result, "pipeline_lookup", True, '{"search_path=pg_catalog, pg_temp"}')
        assert grantees == {APP_TENANT, "pipeline_lookup"}
    for role in (*OTHER_ROLES, APP_WORKER):
        for call in (
            "SELECT pipeline.tenant_for_package_upload('uploads/x')",
            "SELECT * FROM pipeline.tenants_with_package_work(now())",
        ):
            if role == "platform_view_owner":
                continue  # it cannot use schema `pipeline` at all; the next line shows it
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(call)


# --- The migration as a whole --------------------------------------------------------------------


def test_migration_0037_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0036")
        before = state(name)
        _migrate(name, "0037")
        after = state(name)

        gained = {row[:2] for row in set(after["shape"]) - set(before["shape"])}
        assert {table for table, _ in gained} == {"tenants", "packages", "package_files"}
        assert {column for table, column in gained if table == "tenants"} == {
            "package_file_retention_days"
        }
        assert {column for table, column in gained if table == "packages"} == {
            "id",
            "tenant_id",
            "created_by",
            "created_at",
            "status",
            "reason",
            "file_days",
            "links_expire_at",
            "ended_at",
            "emptied_at",
        }
        assert {column for table, column in gained if table == "package_files"} == {
            "id",
            "tenant_id",
            "package_id",
            "kind",
            "media_type",
            "size_bytes",
            "sha256",
            "s3_key",
            "status",
            "scan_result",
            "verdict_at",
            "removed_at",
            "seen_gone_at",
            "notice_sent_at",
        }
        assert set(before["shape"]) <= set(after["shape"])
        assert set(before["constraints"]) <= set(after["constraints"])
        assert set(before["policies"]) <= set(after["policies"])
        assert set(after["functions"]) - set(before["functions"]) == {
            ("pipeline", "tenant_for_package_upload"),
            ("pipeline", "tenants_with_package_work"),
        }
        assert {row[:2] for row in set(after["policies"]) - set(before["policies"])} == {
            ("packages", "app_tenant_own_tenant"),
            ("packages", "pipeline_lookup_read"),
            ("package_files", "app_tenant_own_tenant"),
            ("package_files", "pipeline_lookup_read"),
        }
        # By column: what the tenant role may change, and what the lookup role may read.
        by_column = {
            row
            for row in set(after["columns"]) - set(before["columns"])
            if row[0] in (APP_TENANT, "pipeline_lookup") and row[3] != "INSERT"
        }
        tenant_updates = {
            ("packages", c) for c in ("status", "reason", "ended_at", "emptied_at")
        } | {
            ("package_files", c)
            for c in (
                "status",
                "scan_result",
                "verdict_at",
                "removed_at",
                "seen_gone_at",
                "notice_sent_at",
            )
        }
        assert {
            (table, column) for role, table, column, kind in by_column if kind == "UPDATE"
        } == tenant_updates | {("tenants", "package_file_retention_days")}
        assert {
            (table, column)
            for role, table, column, kind in by_column
            if role == "pipeline_lookup" and kind == "SELECT"
        } == {
            ("package_files", "tenant_id"),
            ("package_files", "s3_key"),
            ("packages", "tenant_id"),
            ("packages", "status"),
            ("packages", "created_at"),
            ("packages", "emptied_at"),
        }
        # On a table: the tenant role's read and insert of the two new tables, nothing else.
        assert {
            row for row in set(after["tables"]) - set(before["tables"]) if row[0] != "migrator"
        } == {
            (APP_TENANT, "packages", "INSERT"),
            (APP_TENANT, "packages", "SELECT"),
            (APP_TENANT, "package_files", "INSERT"),
            (APP_TENANT, "package_files", "SELECT"),
        }
        assert {
            row
            for row in set(after["routines"]) - set(before["routines"])
            if row[0] not in ("migrator", "postgres")
        } == {
            (APP_TENANT, "tenant_for_package_upload", "EXECUTE"),
            ("pipeline_lookup", "tenant_for_package_upload", "EXECUTE"),
            (APP_TENANT, "tenants_with_package_work", "EXECUTE"),
            ("pipeline_lookup", "tenants_with_package_work", "EXECUTE"),
        }
        for key in ("members", "triggers", "pointer_guard", "view", "view_meta"):
            assert after[key] == before[key], key

        _migrate(name, "0036", down=True)
        assert state(name) == before
        _migrate(name, "0037")
        assert state(name) == after
    finally:
        _drop_database(name)
