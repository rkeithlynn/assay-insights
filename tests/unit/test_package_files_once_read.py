"""A package's uploaded files removed once they have been read (owner, 2026-12-28; Head 59).

With a file period of 0 the uploaded files go at the first sweep after the read is recorded.
The package stays usable and the text read from it stays until the package ends. Against a
real PostgreSQL, with a stand-in for the cases bucket.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from assay_db import packages
from assay_workers import cases, sweeper
from assay_workers.runtime import tenant_tx
from tests.unit.pgtest import requires_db
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_package_verdicts import LINKS_OVER, Bucket, Made, Notices, World, ready

pytestmark = requires_db

PERIOD = "UPDATE assay.tenants SET package_file_retention_days = %s"
NOTHING = {"tenants": 1, "packages": 0, "files_removed": 0, "files_seen_gone": 0}


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(step6_db, Bucket(), Notices())
    with psycopg.connect(step6_db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.package_files")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 1")
        conn.execute("DELETE FROM assay.audit_log WHERE action LIKE 'package%'")


def sweep_read(w: World) -> dict[str, int]:
    return cases.sweep_read(w.db.app_tenant, w.bucket, dt.datetime.now(dt.UTC), service="sweeper")


def record(w: World, made: Made, outcome: str = "read") -> None:
    """As the task that read it: a record of the read, and the text object if it was read."""
    w.db.execute(
        "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason) "
        "VALUES (%s, %s, %s, %s)",
        made.tenant,
        made.id,
        outcome,
        None if outcome == "read" else "read_failed",
    )
    if outcome == "read":
        w.bucket.texts.add(made.id)


def there(w: World, made: Made) -> set[str]:
    return w.bucket.of(made.tenant, made.id)


@pytest.mark.parametrize("outcome", ["read", "failed"])
def test_the_files_go_at_the_first_sweep_after_the_read_and_the_text_stays(
    w: World, outcome: str
) -> None:
    w.db.execute(PERIOD, 0)
    made = ready(w)
    # Not read yet: nothing goes.
    assert sweep_read(w) == NOTHING and len(there(w, made)) == 1
    record(w, made, outcome)
    assert sweep_read(w) == {
        "tenants": 1,
        "packages": 1,
        "files_removed": 1,
        "files_seen_gone": 0,
    }
    assert there(w, made) == set()
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, False)]
    # The package is still ready, and nobody asked for what removes its text.
    assert w.package(made) == ("ready", None, False, False)
    assert w.bucket.asked_text == [] and (made.id in w.bucket.texts) is (outcome == "read")
    [(category, role, target, target_id, label, detail)] = w.audit("package_files_removed")
    assert (category, role, target, label) == ("document", "system", "package", None)
    assert target_id == str(made.id)
    assert detail == {
        "reason": "read",
        "files_marked": 1,
        "objects_removed": 1,
        "seen_empty": True,
        "files_seen_gone": 0,
        "emptied": False,
        "by": "sweeper",
    }
    # While the links are open there is nothing more to do, and nothing more is written.
    assert sweep_read(w) == NOTHING
    assert len(w.audit("package_files_removed")) == 1


def test_the_proof_waits_for_the_links_and_a_file_put_back_is_removed_again(w: World) -> None:
    w.db.execute(PERIOD, 0)
    made = ready(w)
    record(w, made)
    sweep_read(w)
    # A link that had not ended puts the same file back.
    there(w, made).add(made.keys[0])
    w.age(made, LINKS_OVER)
    assert sweep_read(w)["files_seen_gone"] == 1
    assert there(w, made) == set()
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, True)]
    assert w.audit("package_files_removed")[-1][5]["objects_removed"] == 1
    assert sweep_read(w) == NOTHING


def test_files_are_not_called_gone_while_a_listing_shows_one(w: World) -> None:
    w.db.execute(PERIOD, 0)
    made = ready(w)
    record(w, made)
    w.age(made, LINKS_OVER)
    w.bucket.late[made.id] = {made.keys[0]}
    assert sweep_read(w)["files_seen_gone"] == 0
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, False)]
    assert sweep_read(w)["files_seen_gone"] == 1 and there(w, made) == set()


@pytest.mark.parametrize("days", [1, 30])
def test_with_a_period_of_a_day_or_more_a_read_removes_nothing(w: World, days: int) -> None:
    w.db.execute(PERIOD, days)
    made = ready(w)
    record(w, made)
    assert sweep_read(w) == NOTHING
    assert len(there(w, made)) == 1 and w.bucket.asked == []


def test_a_change_to_0_reaches_packages_already_read_and_a_change_from_0_extends_none(
    w: World,
) -> None:
    w.db.execute(PERIOD, 7)
    made = ready(w)
    record(w, made)
    w.db.execute(PERIOD, 0)
    young = ready(w)
    record(w, young)
    assert sweep_read(w)["packages"] == 2
    assert there(w, made) == set() == there(w, young)
    late = ready(w)
    record(w, late)
    # Made under 0: a longer period of today does not extend it.
    w.db.execute(PERIOD, 30)
    assert sweep_read(w)["packages"] == 1 and there(w, late) == set()


def test_when_the_package_ends_its_text_goes_and_it_is_proved_empty(w: World) -> None:
    w.db.execute(PERIOD, 0)
    made = ready(w)
    record(w, made)
    sweep_read(w)
    w.age(made, dt.timedelta(days=1, minutes=1))
    assert w.sweep()["emptied"] == 1
    assert w.package(made) == ("expired", "period_over", True, True)
    assert made.id not in w.bucket.texts
    assert w.files(made) == [("clean", "NO_THREATS_FOUND", True, True)]
    assert sweep_read(w)["packages"] == 0


def test_the_removal_looks_again_and_never_touches_another_package(w: World) -> None:
    w.db.execute(PERIOD, 0)
    unread, withdrawn, theirs = ready(w), ready(w), ready(w, "b")
    record(w, withdrawn)
    record(w, theirs)
    with tenant_tx(w.db.app_tenant, withdrawn.tenant) as conn:
        packages.withdraw(conn, withdrawn.id, dt.datetime.now(dt.UTC))
    for package_id in (unread.id, withdrawn.id, theirs.id, uuid.uuid4()):
        done = cases.remove_read_files(
            w.db.app_tenant, w.bucket, unread.tenant, package_id, service="sweeper"
        )
        assert done == {"removed": 0, "marked": 0, "seen_gone": 0}
    assert w.bucket.asked == [] and w.audit("package_files_removed") == []


def test_one_tenants_failure_does_not_stop_anothers(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    w.db.execute(PERIOD, 0)
    mine, theirs = ready(w, "a"), ready(w, "b")
    record(w, mine)
    record(w, theirs)
    w.bucket.refuse = {mine.tenant}
    with caplog.at_level(logging.ERROR):
        assert sweep_read(w)["packages"] == 1
    assert there(w, theirs) == set() and len(there(w, mine)) == 1
    [line] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert line.getMessage() == "read files not removed for a tenant"
    assert line.__dict__["error"] == "RuntimeError"
    w.bucket.refuse = set()
    assert sweep_read(w)["packages"] == 1 and there(w, mine) == set()


def test_the_sweeper_does_it_and_its_failure_is_never_the_sweeps(
    w: World, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    w.db.execute(PERIOD, 0)
    made = ready(w)
    record(w, made)
    with_none = sweeper.Deps(engine=w.db.app_tenant, storage=FakeStorage(), queue=FakeQueue())
    sweeper.handle(with_none, dt.datetime.now(dt.UTC))
    assert len(there(w, made)) == 1
    deps = sweeper.Deps(
        engine=w.db.app_tenant, storage=FakeStorage(), queue=FakeQueue(), packages=w.bucket
    )
    sweeper.handle(deps, dt.datetime.now(dt.UTC))
    assert there(w, made) == set() and w.package(made)[0] == "ready"

    def broken(*args: object, **kwargs: object) -> dict[str, Any]:
        raise RuntimeError("down")

    monkeypatch.setattr(cases, "sweep_read", broken)
    with caplog.at_level(logging.ERROR):
        assert "tenants" in sweeper.handle(deps, dt.datetime.now(dt.UTC))
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "the read files sweep failed"
    ]


def test_what_a_period_of_0_would_remove_counts_read_packages_and_no_other_period_does(
    w: World,
) -> None:
    w.db.execute(PERIOD, 7)
    unread, was_read = ready(w), ready(w)
    record(w, was_read)
    with tenant_tx(w.db.app_tenant, unread.tenant) as conn:
        now = dt.datetime.now(dt.UTC)
        assert packages.files_kept_longer_than(conn, 0, now) == 1
        assert packages.files_kept_longer_than(conn, 1, now) == 0


def test_the_list_says_so_of_a_package_still_ready_whose_files_are_gone(w: World) -> None:
    w.db.execute(PERIOD, 0)
    made, unread = ready(w), ready(w)
    record(w, made)
    sweep_read(w)
    with tenant_tx(w.db.app_tenant, made.tenant) as conn:
        rows = {r.id: r.files_removed for r in packages.recent(conn)}
    assert rows[made.id] is True and rows[unread.id] is False
