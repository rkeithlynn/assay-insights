"""Scan verdicts for a tenant's cases bucket, the removal of a package's files and its proof,
and the sweeper's package work (temporary packages, slice 2; owner, 2026-12-27).

Against a real PostgreSQL as `app_tenant`, with a stand-in for the cases bucket: nothing here
reaches AWS. "Nothing reads an uploaded file before its scan verdict is clean": nothing here
reads one at all, and the stand-in has no way to.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import psycopg
import pytest

from assay_db import packages
from assay_tss import keys, naming
from assay_tss.models import StorageAccess
from assay_workers import cases, package_store, sweeper
from assay_workers.runtime import tenant_tx
from tests.unit.pgtest import requires_db
from tests.unit.step6 import PREFIX, Db, FakeQueue, FakeStorage, context, scan_event

pytestmark = requires_db


def sha(n: int) -> str:
    return f"{n:064x}"


# --- A stand-in for the cases bucket -------------------------------------------------------------


@dataclass
class Bucket:
    """What is under each package's prefix, by tenant and package."""

    objects: dict[tuple[uuid.UUID, uuid.UUID], set[str]] = field(default_factory=dict)
    # Keys that arrive straight after the next removal of a package (a link still in use).
    late: dict[uuid.UUID, set[str]] = field(default_factory=dict)
    asked: list[tuple[uuid.UUID, uuid.UUID, str, str]] = field(default_factory=list)
    refuse: set[uuid.UUID] = field(default_factory=set)  # tenants whose session is refused
    # What was read from a package (slice 3): the packages that have a text object, those
    # whose text object cannot be removed, and who asked for the session that removes it.
    texts: set[uuid.UUID] = field(default_factory=set)
    text_stays: set[uuid.UUID] = field(default_factory=set)
    asked_text: list[tuple[uuid.UUID, uuid.UUID, str, str]] = field(default_factory=list)

    def package_text_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> TextRemover:
        self.asked_text.append((tenant_id, package_id, service, job))
        if tenant_id in self.refuse:
            raise RuntimeError("the storage service refused")
        return TextRemover(self, package_id)

    def package_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> Remover:
        self.asked.append((tenant_id, package_id, service, job))
        if tenant_id in self.refuse:
            raise RuntimeError("the storage service refused")
        return Remover(self, (tenant_id, package_id))

    def of(self, tenant_id: uuid.UUID, package_id: uuid.UUID) -> set[str]:
        return self.objects.setdefault((tenant_id, package_id), set())


@dataclass
class Remover:
    bucket: Bucket
    at: tuple[uuid.UUID, uuid.UUID]

    def remove(self) -> int:
        there = self.bucket.objects.setdefault(self.at, set())
        removed = len(there)
        there.clear()
        there |= self.bucket.late.pop(self.at[1], set())
        return removed

    def seen_empty(self) -> bool:
        return not self.bucket.objects.get(self.at)


@dataclass
class TextRemover:
    bucket: Bucket
    package_id: uuid.UUID

    def remove(self) -> int:
        if self.package_id not in self.bucket.texts or self.package_id in self.bucket.text_stays:
            return 0
        self.bucket.texts.discard(self.package_id)
        return 1

    def seen_empty(self) -> bool:
        return self.package_id not in self.bucket.texts


@dataclass
class Notices:
    sent: list[tuple[str, str]] = field(default_factory=list)
    failures: int = 0

    def publish(self, *, subject: str, message: str) -> None:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("SNS is unavailable")
        self.sent.append((subject, message))


@dataclass
class Made:
    tenant: uuid.UUID
    id: uuid.UUID
    files: tuple[packages.Registered, ...]

    @property
    def keys(self) -> list[str]:
        return [f.s3_key for f in self.files]


@dataclass
class World:
    db: Db
    bucket: Bucket
    notices: Notices

    def deps(self, *, notices: bool = True) -> cases.Deps:
        return cases.Deps(
            engine=self.db.app_tenant,
            removers=self.bucket,
            name_prefix=PREFIX,
            notices=self.notices if notices else None,
        )

    def make(self, tenant: str = "a", kinds: tuple[str, ...] = ("envelope", "paystub")) -> Made:
        tenant_id = self.db.tenants[tenant]
        package_id = uuid.uuid4()
        ctx = context(tenant_id, StorageAccess.CASE_UPLOAD).model_copy(
            update={"package_id": package_id}
        )
        with tenant_tx(self.db.app_tenant, tenant_id) as conn:
            made = packages.create(
                conn,
                tenant_id=tenant_id,
                user_id=self.db.users[f"{tenant}-admin"],
                package_id=package_id,
                files=[
                    packages.NewFile(kind, "application/pdf", 100 + n, sha(uuid.uuid4().int >> 8))
                    for n, kind in enumerate(kinds)
                ],
                key_for=ctx.cases_upload_key,
                now=dt.datetime.now(dt.UTC),
            )
        # As if every file had been uploaded.
        self.bucket.of(tenant_id, package_id).update(f.s3_key for f in made.files)
        return Made(tenant_id, package_id, made.files)

    def event(self, made: Made, n: int = 0, result: str = "NO_THREATS_FOUND", **more: Any) -> Any:
        bucket = more.pop("bucket", naming.cases_bucket_name(PREFIX, made.tenant))
        return scan_event(bucket, made.files[n].s3_key, None, result, **more)

    def verdict(self, made: Made, n: int = 0, result: str = "NO_THREATS_FOUND", **more: Any) -> str:
        return cases.handle(self.event(made, n, result, **more), self.deps())

    def package(self, made: Made) -> tuple[Any, ...]:
        row = self.db.row(
            "SELECT status, reason, ended_at IS NOT NULL, emptied_at IS NOT NULL "
            "FROM assay.packages WHERE id = %s",
            made.id,
        )
        assert row is not None
        return row

    def files(self, made: Made) -> list[tuple[Any, ...]]:
        return self.db.rows(
            "SELECT status, scan_result, removed_at IS NOT NULL, seen_gone_at IS NOT NULL "
            "FROM assay.package_files WHERE package_id = %s ORDER BY kind, id",
            made.id,
        )

    def audit(self, action: str) -> list[tuple[Any, ...]]:
        return self.db.rows(
            "SELECT category, actor_role, target_type, target_id, target_label, detail "
            "FROM assay.audit_log WHERE action = %s ORDER BY at",
            action,
        )

    def age(self, made: Made, by: dt.timedelta) -> None:
        """As if the package had been made `by` ago."""
        self.db.execute(
            "UPDATE assay.packages SET created_at = created_at - %s, "
            "links_expire_at = links_expire_at - %s WHERE id = %s",
            by,
            by,
            made.id,
        )

    def sweep(self, *, removers: bool = True, service: str = "sweeper") -> dict[str, Any]:
        return cases.sweep(
            self.db.app_tenant,
            self.bucket if removers else None,
            dt.datetime.now(dt.UTC),
            service=service,
        )


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(step6_db, Bucket(), Notices())
    with psycopg.connect(step6_db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_files")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 1")
        conn.execute("DELETE FROM assay.audit_log WHERE action LIKE 'package%'")


LINKS_OVER = dt.timedelta(minutes=16)


# --- Clean verdicts ------------------------------------------------------------------------------


def test_a_package_is_ready_only_when_every_file_scanned_clean(w: World) -> None:
    made = w.make(kinds=("envelope", "paystub", "id_front"))
    assert w.verdict(made, 0) == "clean"
    assert w.verdict(made, 1) == "clean"
    assert w.package(made) == ("uploading", None, False, False)
    assert w.verdict(made, 2) == "clean"
    assert w.package(made) == ("ready", None, False, False)
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", False, False)] * 3
    # A second delivery of the same result changes nothing.
    assert w.verdict(made, 2) == "already_recorded"
    # A clean verdict asks nothing of storage, removes nothing and notifies nobody.
    assert w.bucket.asked == [] and len(w.bucket.of(made.tenant, made.id)) == 3
    assert w.notices.sent == []
    assert w.audit("package_files_removed") == [] and w.audit("package_threat_found") == []


def test_the_first_verdict_for_a_file_stands(w: World) -> None:
    made = w.make(kinds=("envelope",))
    assert w.verdict(made) == "clean"
    assert w.verdict(made, result="THREATS_FOUND", threat="EICAR-Test-File") == "already_recorded"
    assert w.package(made) == ("ready", None, False, False)
    assert w.notices.sent == [] and w.audit("package_threat_found") == []


# --- A threat ------------------------------------------------------------------------------------


def test_a_threat_refuses_the_package_and_removes_every_file_at_once(w: World) -> None:
    made = w.make(kinds=("envelope", "paystub", "id_front"))
    assert w.verdict(made, 0) == "clean"
    assert w.verdict(made, 1, "THREATS_FOUND", threat="EICAR-Test-File (not a virus)") == "infected"
    assert w.package(made) == ("refused", "threat_found", True, False)
    # Every file went, the clean one and the one not yet scanned too.
    assert w.bucket.of(made.tenant, made.id) == set()
    [(tenant, package, service, _job)] = w.bucket.asked
    assert (tenant, package, service) == (made.tenant, made.id, "cases")
    assert sorted(f[0] for f in w.files(made)) == ["clean", "infected", "registered"]
    # Removed, and not yet proved: its upload links still work.
    assert all(f[2] and not f[3] for f in w.files(made))

    [(category, role, target_type, target_id, label, detail)] = w.audit("package_threat_found")
    assert (category, role, target_type, target_id, label) == (
        "security",
        "system",
        "package",
        str(made.id),
        None,
    )
    assert detail == {
        "threat": "EICAR-Test-File (not a virus)",
        "uploaded_by": {
            "user_id": str(w.db.users["a-admin"]),
            "email": detail["uploaded_by"]["email"],
        },
        "package_id": str(made.id),
        "file_id": str(made.files[1].file_id),
        "kind": "paystub",
    }
    [(_c, _r, _t, _id, _l, removed)] = w.audit("package_files_removed")
    assert removed == {
        "reason": "threat_found",
        "files_marked": 3,
        "objects_removed": 3,
        "seen_empty": True,
        "emptied": False,
        "by": "cases",
    }
    [(subject, message)] = w.notices.sent
    assert subject == cases.NOTICE_SUBJECT
    assert str(made.id) in message and str(made.files[1].file_id) in message
    assert "EICAR-Test-File (not a virus)" in message and "kind: paystub" in message
    # IDs, a threat name and an address: no key, no bucket and nothing of the file.
    assert "uploads/" not in message and PREFIX not in message and ".pdf" not in message

    # A file that arrives later, for the package that has ended: recorded, and removed again.
    w.bucket.of(made.tenant, made.id).add(made.files[2].s3_key)
    assert w.verdict(made, 2) == "clean"
    assert w.package(made) == ("refused", "threat_found", True, False)
    assert w.bucket.of(made.tenant, made.id) == set()
    assert len(w.notices.sent) == 1

    # Once the links have ended the sweeper sees the prefix empty, and that is the proof.
    w.age(made, LINKS_OVER)
    assert w.sweep()["emptied"] == 1
    assert w.package(made) == ("refused", "threat_found", True, True)
    assert all(f[2] and f[3] for f in w.files(made))
    assert w.audit("package_files_removed")[-1][5] == {
        "reason": "threat_found",
        "files_marked": 0,
        "objects_removed": 0,
        "seen_empty": True,
        "emptied": True,
        "by": "sweeper",
    }
    # Proved: nothing more to do, and nothing more is asked or written.
    asked, rows = len(w.bucket.asked), len(w.audit("package_files_removed"))
    assert w.sweep() == {"tenants": 0, "refused": 0, "expired": 0, "emptied": 0, "waiting": 0}
    assert (len(w.bucket.asked), len(w.audit("package_files_removed"))) == (asked, rows)


def test_a_threat_with_no_name_says_so(w: World) -> None:
    made = w.make(kinds=("other",))
    assert w.verdict(made, 0, "THREATS_FOUND") == "infected"
    assert w.audit("package_threat_found")[0][5]["threat"] == "not named in the scan result"


def test_a_notice_that_could_not_be_sent_is_sent_by_the_retry_and_only_once(w: World) -> None:
    made = w.make(kinds=("envelope",))
    w.notices.failures = 1
    event = w.event(made, 0, "THREATS_FOUND", threat="Test.Threat")
    with pytest.raises(RuntimeError):
        cases.handle(event, w.deps())
    # Everything but the notice is done, whatever became of the notice.
    assert w.package(made) == ("refused", "threat_found", True, False)
    assert w.bucket.of(made.tenant, made.id) == set()
    assert len(w.audit("package_threat_found")) == 1 and w.notices.sent == []
    # Lambda delivers the event again.
    assert cases.handle(event, w.deps()) == "already_recorded"
    assert len(w.notices.sent) == 1 and "Test.Threat" in w.notices.sent[0][1]
    assert cases.handle(event, w.deps()) == "already_recorded"
    assert len(w.notices.sent) == 1 and len(w.audit("package_threat_found")) == 1


def test_with_no_notice_topic_the_audit_row_is_still_written(w: World) -> None:
    made = w.make(kinds=("envelope",))
    event = w.event(made, 0, "THREATS_FOUND", threat="Test.Threat")
    assert cases.handle(event, w.deps(notices=False)) == "infected"
    assert len(w.audit("package_threat_found")) == 1 and w.notices.sent == []


# --- A file that could not be scanned ------------------------------------------------------------


@pytest.mark.parametrize("result", ["UNSUPPORTED", "FAILED", "ACCESS_DENIED"])
def test_a_file_that_could_not_be_scanned_refuses_the_package_and_its_files_go(
    w: World, result: str
) -> None:
    made = w.make()
    assert w.verdict(made, 0, result) == "unscanned"
    assert w.package(made) == ("refused", "not_scanned", True, False)
    assert w.bucket.of(made.tenant, made.id) == set()
    assert ("unscanned", result, True, False) in w.files(made)
    # Not a threat: no security row and no notice.
    assert w.audit("package_threat_found") == [] and w.notices.sent == []
    assert w.audit("package_files_removed")[0][5]["reason"] == "not_scanned"


def test_a_scan_superseded_by_a_newer_write_is_waited_for(w: World) -> None:
    made = w.make()
    assert w.verdict(made, 0, "ACCESS_DENIED", reasons=["OBJECT_E_TAG_CHANGED"]) == "superseded"
    assert w.package(made) == ("uploading", None, False, False)
    assert w.bucket.asked == []


# --- Events that are not a package file's --------------------------------------------------------


def test_an_event_that_is_no_registered_files_changes_nothing(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    made = w.make()
    mine = naming.cases_bucket_name(PREFIX, made.tenant)
    other = naming.cases_bucket_name(PREFIX, w.db.tenants["b"])
    archive = naming.bucket_name(PREFIX, made.tenant)
    stray = f"uploads/{uuid.uuid4()}/{uuid.uuid4()}"
    cases_: list[tuple[dict[str, Any], str, int]] = [
        ({"detail-type": "something else"}, "ignored_event", logging.WARNING),
        (
            scan_event(mine, keys.isolation_fixture_cases_key(), None),
            "isolation_fixture",
            logging.INFO,
        ),
        (scan_event(mine, "uploads/not-a-file", None), "not_a_file_key", logging.ERROR),
        (scan_event(mine, f"uploads/{made.id}/report.pdf", None), "not_a_file_key", logging.ERROR),
        (
            scan_event(mine, f"commentary/{uuid.uuid4()}.json", None),
            "outside_uploads",
            logging.INFO,
        ),
        (scan_event(mine, stray, None), "unregistered", logging.ERROR),
        # The file's key in a bucket that is not its tenant's cases bucket.
        (w.event(made, 0, "THREATS_FOUND", bucket=other), "wrong_bucket", logging.ERROR),
        (w.event(made, 0, "THREATS_FOUND", bucket=archive), "wrong_bucket", logging.ERROR),
        (w.event(made, 0, "SOMETHING_NEW"), "unknown_result", logging.ERROR),
    ]
    for event, outcome, level in cases_:
        caplog.clear()
        with caplog.at_level(logging.INFO):
            assert cases.handle(event, w.deps()) == outcome
        assert max(r.levelno for r in caplog.records) == level, outcome
        # No log line holds a key.
        assert all("uploads/" not in str(r.__dict__) for r in caplog.records), outcome
    assert w.package(made) == ("uploading", None, False, False)
    assert w.files(made) == [("registered", None, False, False)] * 2
    assert w.bucket.asked == [] and w.notices.sent == []


def test_a_threat_is_logged_at_info_and_never_as_an_error(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    made = w.make(kinds=("envelope",))
    with caplog.at_level(logging.INFO):
        assert w.verdict(made, 0, "THREATS_FOUND", threat="Test.Threat") == "infected"
    assert max(r.levelno for r in caplog.records) == logging.INFO
    said = " ".join(str(r.__dict__) for r in caplog.records)
    assert "uploads/" not in said and "Test.Threat" not in said


# --- The sweep -----------------------------------------------------------------------------------


def test_a_package_with_no_verdict_after_thirty_minutes_is_refused_and_emptied(w: World) -> None:
    fresh = w.make()
    made = w.make()
    assert w.verdict(made, 0) == "clean"
    w.age(made, dt.timedelta(minutes=31))
    swept = w.sweep()
    assert swept == {"tenants": 1, "refused": 1, "expired": 0, "emptied": 1, "waiting": 0}
    assert w.package(made) == ("refused", "no_verdict", True, True)
    assert sorted(w.files(made)) == [
        ("clean", "NO_THREATS_FOUND", True, True),
        ("no_verdict", None, True, True),
    ]
    assert w.bucket.of(made.tenant, made.id) == set()
    assert w.audit("package_files_removed")[0][5] == {
        "reason": "no_verdict",
        "files_marked": 2,
        "objects_removed": 2,
        "seen_empty": True,
        "emptied": True,
        "by": "sweeper",
    }
    # The fresh package is as it was.
    assert w.package(fresh) == ("uploading", None, False, False)
    assert len(w.bucket.of(fresh.tenant, fresh.id)) == 2


def ready(w: World, tenant: str = "a") -> Made:
    made = w.make(tenant, kinds=("envelope",))
    assert w.verdict(made) == "clean"
    return made


def test_files_are_kept_for_the_shorter_of_the_packages_period_and_the_tenants_of_today(
    w: World,
) -> None:
    day = dt.timedelta(days=1)
    w.db.execute("UPDATE assay.tenants SET package_file_retention_days = 7")
    young, due = ready(w), ready(w)
    w.age(young, 6 * day)
    w.age(due, 7 * day + dt.timedelta(minutes=1))
    assert w.sweep()["expired"] == 1
    assert w.package(due) == ("expired", "period_over", True, True)
    assert w.package(young) == ("ready", None, False, False)
    assert w.bucket.of(due.tenant, due.id) == set() and w.bucket.of(young.tenant, young.id)

    # A shorter period reaches packages made under a longer one, at the next sweep.
    w.db.execute("UPDATE assay.tenants SET package_file_retention_days = 2")
    assert w.sweep()["expired"] == 1
    assert w.package(young) == ("expired", "period_over", True, True)

    # A longer period never extends a package made under a shorter one.
    short = ready(w)
    w.db.execute("UPDATE assay.tenants SET package_file_retention_days = 30")
    w.age(short, 2 * day + dt.timedelta(minutes=1))
    assert w.sweep()["expired"] == 1
    assert w.package(short) == ("expired", "period_over", True, True)


def test_removed_once_read_is_a_day_by_the_clock_alone(w: World) -> None:
    w.db.execute("UPDATE assay.tenants SET package_file_retention_days = 0")
    made = ready(w)
    assert w.db.row("SELECT file_days FROM assay.packages WHERE id = %s", made.id) == (0,)
    w.age(made, dt.timedelta(hours=23))
    assert w.sweep()["expired"] == 0
    w.age(made, dt.timedelta(hours=1, minutes=1))
    assert w.sweep()["expired"] == 1


def test_a_withdrawn_packages_files_go_at_the_next_sweep_and_the_proof_waits_for_the_links(
    w: World,
) -> None:
    made = ready(w)
    with tenant_tx(w.db.app_tenant, made.tenant) as conn:
        assert packages.withdraw(conn, made.id, dt.datetime.now(dt.UTC))
    # Its links still work: the files go now, and nothing is called proved.
    assert w.sweep() == {"tenants": 1, "refused": 0, "expired": 0, "emptied": 0, "waiting": 1}
    assert w.bucket.of(made.tenant, made.id) == set()
    assert w.package(made) == ("withdrawn", "withdrawn", True, False)
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, False)]
    # A sweep that finds nothing new writes nothing.
    assert w.sweep()["waiting"] == 1
    assert len(w.audit("package_files_removed")) == 1
    # Something arrives through a link that had not ended: it goes at the next sweep.
    w.bucket.of(made.tenant, made.id).add(made.keys[0])
    assert w.sweep()["waiting"] == 1
    assert w.bucket.of(made.tenant, made.id) == set()
    assert w.audit("package_files_removed")[-1][5]["objects_removed"] == 1
    w.age(made, LINKS_OVER)
    assert w.sweep()["emptied"] == 1
    assert w.package(made) == ("withdrawn", "withdrawn", True, True)
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, True)]


def test_a_prefix_that_is_not_empty_is_never_called_proved(w: World) -> None:
    made = ready(w)
    with tenant_tx(w.db.app_tenant, made.tenant) as conn:
        packages.withdraw(conn, made.id, dt.datetime.now(dt.UTC))
    w.age(made, LINKS_OVER)
    # An object appears between the removal and the look that follows it.
    w.bucket.late[made.id] = {made.keys[0]}
    assert w.sweep() == {"tenants": 1, "refused": 0, "expired": 0, "emptied": 0, "waiting": 1}
    assert w.package(made) == ("withdrawn", "withdrawn", True, False)
    assert w.audit("package_files_removed")[-1][5]["seen_empty"] is False
    assert w.sweep()["emptied"] == 1
    assert w.bucket.of(made.tenant, made.id) == set()


def test_a_live_packages_files_are_never_removed(w: World) -> None:
    made = ready(w)
    done = cases.remove_and_prove(w.db.app_tenant, w.bucket, made.tenant, made.id, service="cases")
    assert done == {"removed": 0, "emptied": False, "skipped": True}
    assert w.bucket.asked == [] and len(w.bucket.of(made.tenant, made.id)) == 1
    unknown = cases.remove_and_prove(
        w.db.app_tenant, w.bucket, made.tenant, uuid.uuid4(), service="cases"
    )
    assert unknown["skipped"] and w.bucket.asked == []
    # Another tenant's package is no package of this tenant's.
    theirs = w.make("b")
    with tenant_tx(w.db.app_tenant, theirs.tenant) as conn:
        packages.withdraw(conn, theirs.id, dt.datetime.now(dt.UTC))
    crossed = cases.remove_and_prove(
        w.db.app_tenant, w.bucket, made.tenant, theirs.id, service="cases"
    )
    assert crossed["skipped"] and w.bucket.asked == []


def test_one_tenants_failure_does_not_stop_anothers(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    mine, theirs = ready(w, "a"), ready(w, "b")
    for made in (mine, theirs):
        with tenant_tx(w.db.app_tenant, made.tenant) as conn:
            packages.withdraw(conn, made.id, dt.datetime.now(dt.UTC))
        w.age(made, LINKS_OVER)
    w.bucket.refuse = {mine.tenant}
    with caplog.at_level(logging.ERROR):
        swept = w.sweep()
    assert (swept["tenants"], swept["emptied"]) == (2, 1)
    assert w.package(theirs)[3] is True and w.package(mine)[3] is False
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.getMessage() == "package sweep failed for a tenant"
    assert record.__dict__["error"] == "RuntimeError"
    # The next sweep comes back to it.
    w.bucket.refuse = set()
    assert w.sweep()["emptied"] == 1


def test_without_a_way_to_remove_packages_still_end_on_time(w: World) -> None:
    made = w.make()
    w.age(made, dt.timedelta(minutes=31))
    assert w.sweep(removers=False) == {
        "tenants": 1,
        "refused": 1,
        "expired": 0,
        "emptied": 0,
        "waiting": 0,
    }
    assert w.package(made) == ("refused", "no_verdict", True, False)
    assert len(w.bucket.of(made.tenant, made.id)) == 2


def test_the_sweeper_does_the_package_work_and_its_failure_is_never_the_sweeps(
    w: World, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = w.make()
    w.age(made, dt.timedelta(minutes=31))
    deps = sweeper.Deps(
        engine=w.db.app_tenant, storage=FakeStorage(), queue=FakeQueue(), packages=w.bucket
    )
    sweeper.handle(deps, dt.datetime.now(dt.UTC))
    assert w.package(made) == ("refused", "no_verdict", True, True)
    assert w.bucket.asked[0][2] == "sweeper"

    # As every earlier caller builds it: packages end on time and nothing is removed.
    assert (
        sweeper.Deps(engine=w.db.app_tenant, storage=FakeStorage(), queue=FakeQueue()).packages
        is None
    )

    def broken(*args: object, **kwargs: object) -> dict[str, Any]:
        raise RuntimeError("down")

    monkeypatch.setattr(cases, "sweep", broken)
    with caplog.at_level(logging.ERROR):
        summary = sweeper.handle(deps, dt.datetime.now(dt.UTC))
    assert "tenants" in summary
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "the package sweep failed"
    ]


# --- The session that removes --------------------------------------------------------------------


class FakeS3:
    def __init__(self, keys_: list[str]) -> None:
        self.keys = list(keys_)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("list", kwargs))
        page = self.keys[: kwargs["MaxKeys"]]
        return {"Contents": [{"Key": key, "Size": 1} for key in page]} if page else {}

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("delete", kwargs))
        self.keys.remove(kwargs["Key"])
        return {}


def remover(tenant: uuid.UUID, package: uuid.UUID, found: list[str]) -> tuple[Any, FakeS3]:
    ctx = context(tenant, StorageAccess.CASE_REMOVE).model_copy(update={"package_id": package})
    made = package_store.S3PackageRemover(ctx)
    s3 = FakeS3(found)
    made._s3 = s3  # type: ignore[assignment]
    return made, s3


def test_the_remover_lists_one_packages_prefix_and_deletes_what_is_under_it() -> None:
    tenant, package = uuid.uuid4(), uuid.uuid4()
    prefix = f"uploads/{package}/"
    mine = [f"{prefix}{uuid.uuid4()}" for _ in range(3)]
    made, s3 = remover(tenant, package, list(mine))
    assert made.remove() == 3 and s3.keys == [] and made.seen_empty()
    bucket = naming.cases_bucket_of(naming.bucket_name(PREFIX, tenant))
    for call, kwargs in s3.calls:
        assert kwargs["Bucket"] == bucket
        if call == "list":
            assert (kwargs["Prefix"], kwargs["MaxKeys"]) == (prefix, package_store.PASS_KEYS)
        else:
            assert kwargs["Key"] in mine
    # Nothing is read and nothing is written: the stand-in has no such call to make.
    assert {call for call, _ in s3.calls} == {"list", "delete"}


def test_the_remover_never_acts_on_a_key_outside_its_prefix() -> None:
    tenant, package = uuid.uuid4(), uuid.uuid4()
    foreign = [f"uploads/{uuid.uuid4()}/{uuid.uuid4()}", f"commentary/{uuid.uuid4()}.json"]
    made, s3 = remover(tenant, package, list(foreign))
    assert made.remove() == 0 and s3.keys == foreign
    assert made.seen_empty()  # of its own prefix
    assert [call for call, _ in s3.calls if call == "delete"] == []


def test_the_remover_stops_by_count_when_a_prefix_holds_more_than_a_package_can(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(package_store, "PASS_KEYS", 2)
    monkeypatch.setattr(package_store, "MAX_PASSES", 2)
    tenant, package = uuid.uuid4(), uuid.uuid4()
    found = [f"uploads/{package}/{uuid.uuid4()}" for _ in range(5)]
    made, s3 = remover(tenant, package, found)
    with pytest.raises(package_store.TooManyObjects) as raised:
        made.remove()
    assert "uploads/" not in str(raised.value) and len(s3.keys) == 1


@pytest.mark.parametrize("access", [a for a in StorageAccess if a is not StorageAccess.CASE_REMOVE])
def test_no_other_session_is_taken_for_a_remover(access: StorageAccess) -> None:
    ctx = context(uuid.uuid4(), access).model_copy(update={"package_id": uuid.uuid4()})
    with pytest.raises(ValueError, match="CASE_REMOVE"):
        package_store.S3PackageRemover(ctx)


def test_a_remover_needs_its_package() -> None:
    with pytest.raises(ValueError, match="CASE_REMOVE"):
        package_store.S3PackageRemover(context(uuid.uuid4(), StorageAccess.CASE_REMOVE))


def test_a_tenant_that_keeps_files_longer_is_looked_at_and_nothing_is_done(w: World) -> None:
    """The lookup that names the tenants with package work reads nothing of `tenants`: a
    live package a day old is work to look at, and the tenant's own session decides."""
    w.db.execute("UPDATE assay.tenants SET package_file_retention_days = 30")
    made = ready(w)
    w.age(made, dt.timedelta(days=2))
    assert w.sweep() == {"tenants": 1, "refused": 0, "expired": 0, "emptied": 0, "waiting": 0}
    assert w.package(made) == ("ready", None, False, False)
    assert w.bucket.asked == [] and w.audit("package_files_removed") == []
