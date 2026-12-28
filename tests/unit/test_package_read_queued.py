"""A package's read is queued by the verdict that makes it ready (owner, 2026-12-28: the faster
start of a read, with its three widenings).

The function that records scan verdicts sends the one job the sweeper would have sent, after
its transaction has committed. The sweeper stays as the net, and nothing is read twice: a job
for a package whose read is under way is dropped.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import uuid
from typing import Any

import psycopg
import pytest

from assay_schemas.pipeline import PackageReadJob
from assay_workers import cases, package_reads, starter
from tests.unit.pgtest import TestDb, requires_db
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_migration_0039 import end
from tests.unit.test_infra_packages import MAIN, role_policy
from tests.unit.test_package_grants import claim, ready
from tests.unit.test_package_read_start import (
    PackageExecutions,
    ReadQueue,
    grants_of,
    starter_deps,
)
from tests.unit.test_package_verdicts import World
from tests.unit.test_package_verdicts import w as w


def verdict(w: World, made: Any, n: int, queue: Any, result: str = "NO_THREATS_FOUND") -> str:
    deps = cases.Deps(
        engine=w.db.app_tenant,
        removers=w.bucket,
        name_prefix=w.deps().name_prefix,
        notices=w.notices,
        reads=queue,
    )
    return cases.handle(w.event(made, n, result), deps)


# --- What is sent, and when -----------------------------------------------------------------------


@requires_db
def test_the_last_clean_verdict_queues_the_read_once_and_no_other_does(w: World) -> None:
    queue = ReadQueue()
    made = w.make(kinds=("envelope", "paystub", "id_front"))
    for n in (0, 1):
        assert verdict(w, made, n, queue) == "clean"
        assert queue.sent == []  # not every file is clean yet
    assert verdict(w, made, 2, queue) == "clean"
    # Two IDs, and nothing else: no key, no name, no kind.
    assert queue.sent == [PackageReadJob(tenant_id=made.tenant, package_id=made.id)]
    assert set(json.loads(queue.sent[0].model_dump_json())) == {"kind", "tenant_id", "package_id"}
    # The same event delivered again sends nothing.
    for n in (0, 1, 2):
        assert verdict(w, made, n, queue) == "already_recorded"
    assert len(queue.sent) == 1


@requires_db
@pytest.mark.parametrize("result", ["THREATS_FOUND", "UNSUPPORTED", "FAILED", "ACCESS_DENIED"])
def test_a_package_that_is_refused_is_never_queued(w: World, result: str) -> None:
    queue = ReadQueue()
    made = w.make(kinds=("envelope", "paystub"))
    verdict(w, made, 0, queue, result)
    verdict(w, made, 1, queue)  # clean, and too late: the package has ended
    assert w.package(made)[0] == "refused" and queue.sent == []


@requires_db
def test_the_job_is_sent_only_after_the_verdict_is_committed(w: World) -> None:
    made = w.make(kinds=("envelope",))
    seen: list[str] = []

    class Looks:
        def send_reads(self, jobs: Any) -> None:
            # From another connection: what the starter would find.
            with psycopg.connect(w.db.url) as conn:
                row = conn.execute(
                    "SELECT status FROM assay.packages WHERE id = %s", (jobs[0].package_id,)
                ).fetchone()
            assert row is not None
            seen.append(row[0])

    verdict(w, made, 0, Looks())
    assert seen == ["ready"]


@requires_db
def test_a_queue_that_does_not_answer_leaves_the_verdict_and_the_sweeper_sends_it(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    made = w.make(kinds=("envelope",))
    caplog.set_level(logging.INFO)
    # The event is done: a retry of it would say "already recorded" and send nothing.
    assert verdict(w, made, 0, ReadQueue(fail=True)) == "clean"
    assert w.package(made)[0] == "ready"
    [line] = [r for r in caplog.records if "was not queued" in r.getMessage()]
    assert line.levelno == logging.WARNING and line.__dict__["error"] == "RuntimeError"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    sweeper = ReadQueue()
    package_reads.sweep(w.db.app_tenant, sweeper)
    assert sweeper.sent == [PackageReadJob(tenant_id=made.tenant, package_id=made.id)]


@requires_db
def test_with_no_queue_the_verdict_is_as_it_was(w: World) -> None:
    made = w.make(kinds=("envelope",))
    assert verdict(w, made, 0, None) == "clean" and w.package(made)[0] == "ready"


# --- Nothing is read twice ------------------------------------------------------------------------


@requires_db
def test_a_second_job_for_a_read_under_way_is_dropped(db: TestDb, a: Tenant, clean: None) -> None:
    """The last verdict and a sweep in the same moment each send a job. The first starts the
    read and its claim makes a grant; the second must not start a second try, whose claim
    would end the first one's grant under it."""
    package = ready(a)
    deps, executions, documents = starter_deps(a)
    job = PackageReadJob(tenant_id=a.tenant, package_id=package)
    assert starter.start_package(job, deps) == "started"
    assert claim(a, package)
    assert starter.start_package(job, deps) == "under_way"
    assert executions.started == [(job, 1)] and documents.started == []
    assert grants_of(db, package) == [True]
    # A read whose task died: its grant is over, so the next job is the next try.
    end(a, package, "grant_ended")
    assert starter.start_package(job, deps) == "started"
    assert executions.started[-1] == (job, 2)


@requires_db
def test_two_jobs_before_the_claim_are_one_execution(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a)
    deps, executions, _ = starter_deps(a)
    assert isinstance(executions, PackageExecutions)
    job = PackageReadJob(tenant_id=a.tenant, package_id=package)
    assert [starter.start_package(job, deps) for _ in range(2)] == ["started", "already_started"]
    assert executions.started == [(job, 1)]


# --- The three widenings, and nothing more --------------------------------------------------------


def test_the_cases_function_may_send_to_the_ingest_queue_and_nothing_else_of_it() -> None:
    statements = role_policy("cases")["Statement"]
    [queue] = [s for s in statements if s["Resource"] == "arn:ingest"]
    assert queue == {
        "Sid": "QueueIngestJobs",
        "Effect": "Allow",
        "Action": ["sqs:SendMessage"],
        "Resource": "arn:ingest",
    }
    # The same statement the two older senders have, and nobody else gained one.
    for function in ("scan", "sweeper"):
        assert queue in role_policy(function)["Statement"]
    for function in ("steps", "starter"):
        assert queue not in role_policy(function)["Statement"]


def test_the_program_admits_four_senders_through_the_endpoint() -> None:
    block = MAIN[MAIN.index('"PipelineQueuesIngestJobs"') :]
    block = block[: block.index("]")]
    assert re.findall(r"[\w.]+(?=\.arn)", block) == [
        "pipeline.ingest_queue",
        "api_role",
        "pipeline_role.scan",
        "pipeline_role.sweeper",
        "pipeline_role.cases",
    ]


def test_the_function_builds_its_queue_from_its_own_environment() -> None:
    source = inspect.getsource(cases._state)
    assert "SqsIngestQueue(settings.ingest_queue_url, region=settings.region)" in source
    # Queueing never raises: a verdict is never lost to it.
    assert "raise" not in inspect.getsource(cases.queue_read)


def test_a_package_id_is_all_the_queue_learns() -> None:
    job = PackageReadJob(tenant_id=uuid.uuid4(), package_id=uuid.uuid4())
    assert set(job.model_dump()) == {"kind", "tenant_id", "package_id"}
