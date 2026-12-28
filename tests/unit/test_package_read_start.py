"""Temporary packages, slice 3, part 2d: what starts a ready package's read (owner,
2026-12-27; migration 0040).

The sweeper finds a ready package with no record of a read, the starter starts one execution
of the packages state machine for it, and the claim step hands the task its grant's token
and the list of its files by ID. Against a real PostgreSQL, signed in as each role.
"""

from __future__ import annotations

import datetime as dt
import inspect
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_db import grants, package_grants, packages
from assay_db.roles import APP_TENANT, APP_WORKER
from assay_schemas.pipeline import (
    IngestJob,
    PackageReadJob,
    execution_name,
    package_execution_name,
)
from assay_tss import keys
from assay_workers import package_reads, starter, steps, sweeper
from assay_workers.worker import package_job
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_migration_0039 import end
from tests.unit.test_db_stage4a import state
from tests.unit.test_package_grants import asked, claim, ready

pytestmark = requires_db

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKERS = REPO_ROOT / "workers" / "assay_workers"
FUNCTION = "tenants_with_ready_packages"
OTHER_ROLES = (
    APP_WORKER,
    "platform_reader",
    "platform_writer",
    "platform_view_owner",
    "audit_writer",
    "tss",
)
PERMISSION = "permission denied"


@dataclass
class ReadQueue:
    sent: list[PackageReadJob] = field(default_factory=list)
    fail: bool = False

    def send_reads(self, jobs: Sequence[PackageReadJob]) -> None:
        if self.fail:
            raise RuntimeError("queue down")
        self.sent.extend(jobs)


@dataclass
class PackageExecutions:
    started: list[tuple[PackageReadJob, int]] = field(default_factory=list)
    existing: set[str] = field(default_factory=set)

    def start(self, job: PackageReadJob, try_no: int) -> str:
        name = package_execution_name(job.package_id, try_no)
        if name in self.existing:
            return "already_started"
        self.existing.add(name)
        self.started.append((job, try_no))
        return f"arn:execution:{name}"


@dataclass
class DocumentExecutions:
    started: list[IngestJob] = field(default_factory=list)

    def start(self, job: IngestJob, attempt: int) -> str:
        self.started.append(job)
        return f"arn:execution:{execution_name(job.document_id, attempt)}"


class Exploding:
    """An engine that must never be used."""

    def begin(self) -> Any:
        raise AssertionError("the database was used")


def reads(db: TestDb, package: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT outcome, reason, files, pages, pages_ocr, pages_unread, fields, "
            "fields_flagged, model_calls FROM assay.package_reads WHERE package_id = %s",
            (package,),
        ).fetchall()


def grants_of(db: TestDb, package: uuid.UUID) -> list[bool]:
    """Each grant of the package: whether it is live."""
    with psycopg.connect(db.url) as conn:
        return [
            bool(row[0])
            for row in conn.execute(
                "SELECT ended_at IS NULL AND expires_at > now() FROM assay.package_grants "
                "WHERE package_id = %s ORDER BY created_at",
                (package,),
            )
        ]


def tried(t: Tenant, package: uuid.UUID, times: int) -> None:
    """The package's read was started `times` times, and each grant ended with no record."""
    for _ in range(times):
        assert claim(t, package)
        end(t, package, "grant_ended")


def suspended(db: TestDb, tenant: uuid.UUID, status: str = "suspended") -> None:
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("UPDATE assay.tenants SET status = %s WHERE id = %s", (status, tenant))


def step_deps(t: Tenant, *, max_workers: int = 1000) -> steps.Deps:
    return steps.Deps(
        engine=t.engine,
        storage=None,  # type: ignore[arg-type]  # no step of a package's asks for storage
        max_workers=max_workers,
        grant_ttl=dt.timedelta(minutes=70),
    )


def claim_event(t: Tenant, package: uuid.UUID, step: str = "package_claim") -> dict[str, Any]:
    return {"step": step, "tenant_id": str(t.tenant), "package_id": str(package)}


# --- Migration 0040: which tenants have a ready package -------------------------------------------


def lookup(db: TestDb, role: str = APP_TENANT) -> set[uuid.UUID]:
    with psycopg.connect(_conninfo(db.name, role)) as conn:
        rows = conn.execute("SELECT * FROM pipeline.tenants_with_ready_packages()").fetchall()
    assert all(len(row) == 1 for row in rows)
    return {uuid.UUID(str(row[0])) for row in rows}


def test_the_lookup_names_the_tenants_with_a_ready_package_and_nothing_else(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    assert lookup(db) == set()
    a.make("envelope")  # uploading: no verdict yet
    assert lookup(db) == set()
    mine = ready(a)
    assert lookup(db) == {a.tenant}
    theirs = ready(b)
    ready(b)
    assert lookup(db) == {a.tenant, b.tenant}
    # A package that ended is no longer ready, however it ended.
    end(a, mine, "withdrawn")
    assert lookup(db) == {b.tenant}
    # A read package is still ready: whether it was read is its tenant's own to see.
    with b.tx() as conn:
        packages.give_up_read(conn, b.tenant, theirs)
    assert lookup(db) == {b.tenant}


@pytest.mark.parametrize("role", OTHER_ROLES)
def test_only_the_pipelines_own_role_may_ask(db: TestDb, role: str) -> None:
    # Some of these roles cannot sign in: each is taken on from a session that can.
    with psycopg.connect(db.url) as conn:
        conn.execute(f"SET ROLE {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as refused:
            conn.execute("SELECT * FROM pipeline.tenants_with_ready_packages()")
    assert PERMISSION in str(refused.value)


def test_the_lookup_is_locked_down(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        [row] = conn.execute(
            "SELECT pg_get_function_result(p.oid), pg_get_function_arguments(p.oid), "
            "r.rolname, p.prosecdef, p.provolatile::text, p.proconfig::text, p.proacl::text, "
            "p.prosrc FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'pipeline' AND p.proname = %s",
            (FUNCTION,),
        ).fetchall()
    result, arguments, owner, definer, volatility, settings, acl, source = row
    assert (result, arguments, owner, definer, volatility) == (
        "SETOF uuid",
        "",
        "pipeline_lookup",
        True,
        "s",
    )
    assert settings == '{"search_path=pg_catalog, pg_temp"}'
    # For the tenant role and its owner, and not for PUBLIC.
    assert "=X/" not in acl.replace("app_tenant=X/", "").replace("pipeline_lookup=X/", "")
    assert "app_tenant=X/" in acl
    # It reads one table, and of it the tenant and the status.
    assert "assay.packages" in source
    for other in ("package_reads", "package_grants", "package_files", "tenants ", "users"):
        assert other not in source, other


def test_migration_0040_gains_one_function_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0039")
        before = state(name)
        _migrate(name, "0040")
        after = state(name)

        assert set(after["functions"]) - set(before["functions"]) == {("pipeline", FUNCTION)}
        assert set(before["functions"]) <= set(after["functions"])
        gained = set(after["routines"]) - set(before["routines"])
        assert {row for row in gained if row[0] != "postgres"} == {
            (APP_TENANT, FUNCTION, "EXECUTE"),
            ("pipeline_lookup", FUNCTION, "EXECUTE"),
        }
        assert set(before["routines"]) <= set(after["routines"])
        # No table, column, policy, constraint, trigger, membership or grant on one changed:
        # the lookup's owner reads what migration 0037 gave it, and nothing more.
        for key in (
            "policies",
            "columns",
            "tables",
            "members",
            "shape",
            "constraints",
            "triggers",
            "pointer_guard",
            "view",
            "view_meta",
            "forced",
        ):
            assert before[key] == after[key], key

        _migrate(name, "0039", down=True)
        assert state(name) == before
        _migrate(name, "0040")
        assert state(name) == after
    finally:
        _drop_database(name)


# --- Which packages are due, in the tenant's own session ------------------------------------------


def due(t: Tenant) -> list[tuple[uuid.UUID, int]]:
    with t.tx() as conn:
        return [(row.id, int(row.tries)) for row in packages.to_read(conn)]


def test_a_ready_package_with_no_read_and_no_live_grant_is_due(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    a.make("envelope")  # uploading
    mine = ready(a)
    theirs = ready(b)
    assert due(a) == [(mine, 0)]
    # Never another tenant's: row-level security, in the tenant's own session.
    assert due(b) == [(theirs, 0)]

    token = claim(a, mine)
    assert token and due(a) == []  # a live grant: its read is under way
    end(a, mine, "grant_ended")
    assert due(a) == [(mine, 1)]  # the task left no record: due again, one try used

    with a.tx() as conn:
        packages.give_up_read(conn, a.tenant, mine)
        assert packages.read_recorded(conn, mine)
        assert not packages.read_recorded(conn, theirs)  # not its own tenant's to see
    assert due(a) == []
    assert reads(db, mine) == [("failed", "read_failed", 0, 0, 0, 0, 0, 0, 0)]


@pytest.mark.parametrize("how", ["withdrawn", "refused", "expired"])
def test_a_package_that_ended_is_never_due(db: TestDb, a: Tenant, clean: None, how: str) -> None:
    package = ready(a)
    end(a, package, how)
    assert due(a) == []


def test_what_the_task_is_told_of_a_file_has_no_key(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a, files=3)
    with a.tx() as conn:
        rows = packages.files_to_read(conn, package)
    assert len(rows) == 3
    assert all(
        set(row._mapping) == {"id", "kind", "media_type", "size_bytes", "sha256", "status"}
        for row in rows
    )
    assert "s3_key" not in inspect.getsource(packages.files_to_read)


# --- The sweep ----------------------------------------------------------------------------------


def test_the_sweep_queues_one_job_for_each_due_package_with_two_ids_and_nothing_else(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    mine, also_mine, theirs = ready(a), ready(a, files=2), ready(b)
    a.make("envelope")
    queue = ReadQueue()
    done = package_reads.sweep(a.engine, queue)
    assert done == {"tenants": 2, "queued": 3, "given_up": 0, "held": 0, "failed": 0}
    assert {(job.tenant_id, job.package_id) for job in queue.sent} == {
        (a.tenant, mine),
        (a.tenant, also_mine),
        (b.tenant, theirs),
    }
    for job in queue.sent:
        assert json.loads(job.model_dump_json()) == {
            "kind": "package",
            "tenant_id": str(job.tenant_id),
            "package_id": str(job.package_id),
        }
    # The sweep made no grant and no record: it only asks for a start.
    assert grants_of(db, mine) == [] and reads(db, mine) == []


def test_a_package_is_queued_again_until_its_read_is_under_way_or_recorded(
    db: TestDb, a: Tenant, clean: None
) -> None:
    package = ready(a)
    queue = ReadQueue()
    package_reads.sweep(a.engine, queue)
    package_reads.sweep(a.engine, queue)  # its execution may still be waiting for a slot
    assert [job.package_id for job in queue.sent] == [package, package]

    assert claim(a, package)
    package_reads.sweep(a.engine, queue)  # under way: a live grant
    assert len(queue.sent) == 2

    with a.tx() as conn:
        packages.give_up_read(conn, a.tenant, package)
    end(a, package, "grant_ended")
    package_reads.sweep(a.engine, queue)  # recorded: never again
    assert len(queue.sent) == 2


def test_a_read_started_three_times_and_never_recorded_is_given_up(
    db: TestDb, a: Tenant, clean: None, caplog: pytest.LogCaptureFixture
) -> None:
    package = ready(a)
    tried(a, package, packages.MAX_READ_TRIES - 1)
    queue = ReadQueue()
    assert package_reads.sweep(a.engine, queue)["queued"] == 1  # a third try is still due
    tried(a, package, 1)

    caplog.set_level(logging.INFO)
    caplog.clear()
    done = package_reads.sweep(a.engine, queue)
    assert done == {"tenants": 1, "queued": 0, "given_up": 1, "held": 0, "failed": 0}
    assert len(queue.sent) == 1
    assert reads(db, package) == [("failed", "read_failed", 0, 0, 0, 0, 0, 0, 0)]
    [line] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert line.getMessage() == package_reads.GIVEN_UP
    assert line.__dict__["package_id"] == str(package) and line.__dict__["tries"] == 3
    assert line.__dict__["tenant"] == str(a.tenant)

    # Said once: the next sweep finds nothing to do for it.
    caplog.clear()
    again = package_reads.sweep(a.engine, queue)
    assert again["queued"] == 0 and again["given_up"] == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(reads(db, package)) == 1


def test_a_suspended_tenants_package_starts_nothing(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a)
    tried(a, package, packages.MAX_READ_TRIES)  # even one whose tries are used up waits
    fresh = ready(a)
    suspended(db, a.tenant)
    try:
        queue = ReadQueue()
        done = package_reads.sweep(a.engine, queue)
        assert done == {"tenants": 1, "queued": 0, "given_up": 0, "held": 1, "failed": 0}
        assert queue.sent == [] and reads(db, package) == []
        # And a job that was already on the queue starts no execution.
        executions = PackageExecutions()
        deps = starter.Deps(
            engine=a.engine, executions=DocumentExecutions(), package_executions=executions
        )
        job = PackageReadJob(tenant_id=a.tenant, package_id=fresh)
        assert starter.start_package(job, deps) == "held"
        assert executions.started == []
    finally:
        suspended(db, a.tenant, "active")
    done = package_reads.sweep(a.engine, queue)
    assert done["queued"] == 1 and done["given_up"] == 1
    assert [job.package_id for job in queue.sent] == [fresh]


def test_a_queue_that_is_down_loses_nothing(
    db: TestDb, a: Tenant, clean: None, caplog: pytest.LogCaptureFixture
) -> None:
    package = ready(a)
    queue = ReadQueue(fail=True)
    done = package_reads.sweep(a.engine, queue)
    assert done["queued"] == 0 and done["failed"] == 0
    assert any(r.getMessage() == "package reads not queued" for r in caplog.records)
    queue.fail = False
    assert package_reads.sweep(a.engine, queue)["queued"] == 1
    assert [job.package_id for job in queue.sent] == [package]


def test_one_tenants_failure_does_not_stop_anothers(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ready(a)
    theirs = ready(b)
    real = package_reads.sweep_tenant

    def failing(engine: Any, queue: Any, tenant_id: uuid.UUID) -> dict[str, int]:
        if tenant_id == a.tenant:
            raise RuntimeError("boom")
        return real(engine, queue, tenant_id)

    monkeypatch.setattr(package_reads, "sweep_tenant", failing)
    queue = ReadQueue()
    done = package_reads.sweep(a.engine, queue)
    assert done == {"tenants": 2, "queued": 1, "given_up": 0, "held": 0, "failed": 1}
    assert [job.package_id for job in queue.sent] == [theirs]
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_the_sweeper_runs_the_package_reads_sweep_last_and_its_failure_stops_nothing(
    db: TestDb,
    a: Tenant,
    clean: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    package = ready(a)

    @dataclass
    class Queue(ReadQueue):
        documents: list[IngestJob] = field(default_factory=list)

        def send(self, jobs: Sequence[IngestJob]) -> None:
            self.documents.extend(jobs)

    queue = Queue()
    deps = sweeper.Deps(
        engine=a.engine,
        storage=None,  # type: ignore[arg-type]  # no tenant here has an overdue upload
        queue=queue,
        package_reads=queue,
    )
    summary = sweeper.handle(deps)
    assert [job.package_id for job in queue.sent] == [package]
    assert "queued" in summary

    # Without a queue for reads, none is started; with one that raises, the sweep still ends.
    queue.sent.clear()
    sweeper.handle(sweeper.Deps(engine=a.engine, storage=deps.storage, queue=queue))
    assert queue.sent == []

    def broken(engine: Any, reads_queue: Any) -> dict[str, Any]:
        raise RuntimeError("boom")

    monkeypatch.setattr(package_reads, "sweep", broken)
    caplog.clear()
    assert sweeper.handle(deps) is not None
    [line] = [r for r in caplog.records if r.getMessage() == "the package reads sweep failed"]
    assert line.levelno == logging.ERROR and line.__dict__["error"] == "RuntimeError"


# --- The starter --------------------------------------------------------------------------------


def starter_deps(t: Tenant) -> tuple[starter.Deps, PackageExecutions, DocumentExecutions]:
    executions, documents = PackageExecutions(), DocumentExecutions()
    return (
        starter.Deps(engine=t.engine, executions=documents, package_executions=executions),
        executions,
        documents,
    )


def record_of(job: PackageReadJob) -> Any:
    from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord

    return SQSRecord({"messageId": "m-1", "body": job.model_dump_json()})


def test_a_packages_job_starts_one_execution_of_the_packages_state_machine(
    db: TestDb, a: Tenant, clean: None
) -> None:
    package = ready(a)
    deps, executions, documents = starter_deps(a)
    job = PackageReadJob(tenant_id=a.tenant, package_id=package)
    assert starter.handle_record(record_of(job), deps) == "started"
    # The same job again, while its execution waits for a slot: the same name, a no-op.
    assert starter.handle_record(record_of(job), deps) == "already_started"
    assert executions.started == [(job, 1)]
    assert documents.started == []  # never the state machine that ingests a document
    assert package_execution_name(package, 1) == f"pkg-{package}-1"

    # The try's number is the package's own: its grants, never something the job says.
    tried(a, package, 1)
    assert starter.start_package(job, deps) == "started"
    assert executions.started[-1] == (job, 2)
    # The starter made no grant and no record itself.
    assert grants_of(db, package) == [False] and reads(db, package) == []


def test_the_execution_is_handed_two_ids_and_the_try(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a)

    class Client:
        class exceptions:
            ExecutionAlreadyExists = KeyError

        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def start_execution(self, **kwargs: Any) -> dict[str, Any]:
            if any(call["name"] == kwargs["name"] for call in self.calls):
                raise KeyError(kwargs["name"])
            self.calls.append(kwargs)
            return {"executionArn": f"arn:execution:{kwargs['name']}"}

    client = Client()
    executions = starter.StepFunctionsPackageExecutions("arn:packages", client)  # type: ignore[arg-type]
    job = PackageReadJob(tenant_id=a.tenant, package_id=package)
    assert executions.start(job, 1) == f"arn:execution:pkg-{package}-1"
    assert executions.start(job, 1) == "already_started"
    [call] = client.calls
    assert call["stateMachineArn"] == "arn:packages"
    assert json.loads(call["input"]) == {
        "tenant_id": str(a.tenant),
        "package_id": str(package),
        "try_no": 1,
    }


def test_a_job_for_a_package_that_is_not_to_be_read_is_dropped(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    deps, executions, _ = starter_deps(a)
    uploading = a.make("envelope").package_id
    withdrawn, read, used_up, theirs = ready(a), ready(a), ready(a), ready(b)
    end(a, withdrawn, "withdrawn")
    with a.tx() as conn:
        packages.give_up_read(conn, a.tenant, read)
    tried(a, used_up, packages.MAX_READ_TRIES)
    for package in (uploading, withdrawn, read, used_up, uuid.uuid4()):
        job = PackageReadJob(tenant_id=a.tenant, package_id=package)
        assert starter.start_package(job, deps) == "not_eligible", package
    # Another tenant's package, named with this tenant: it is not this tenant's to see.
    wrong = PackageReadJob(tenant_id=a.tenant, package_id=theirs)
    assert starter.start_package(wrong, deps) == "not_eligible"
    assert executions.started == []


def test_the_reserved_id_is_never_started_as_a_package_and_nothing_is_read() -> None:
    executions = PackageExecutions()
    deps = starter.Deps(
        engine=Exploding(),  # type: ignore[arg-type]
        executions=DocumentExecutions(),
        package_executions=executions,
    )
    job = PackageReadJob(tenant_id=uuid.uuid4(), package_id=keys.RESERVED_DOCUMENT_ID)
    assert starter.start_package(job, deps) == "refused_reserved"
    assert executions.started == []


def test_a_starter_with_no_packages_state_machine_fails_the_job(
    db: TestDb, a: Tenant, clean: None
) -> None:
    package = ready(a)
    deps = starter.Deps(engine=a.engine, executions=DocumentExecutions())
    with pytest.raises(starter.NoPackageStateMachine):
        starter.start_package(PackageReadJob(tenant_id=a.tenant, package_id=package), deps)


@pytest.mark.parametrize(
    "more",
    [
        {"s3_key": "uploads/x/y"},
        {"file_name": "application.pdf"},
        {"document_id": str(uuid.uuid4())},
        {"try_no": 7},
        {"tenant_id": "not-a-uuid"},
    ],
)
def test_a_packages_job_with_anything_else_in_it_is_dropped_and_is_never_a_documents(
    db: TestDb, a: Tenant, clean: None, more: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord

    package = ready(a)
    deps, executions, documents = starter_deps(a)
    body = {"kind": "package", "tenant_id": str(a.tenant), "package_id": str(package)} | more
    record = SQSRecord({"messageId": "m-2", "body": json.dumps(body)})
    assert starter.handle_record(record, deps) == "malformed"
    assert executions.started == [] and documents.started == []
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_a_documents_job_is_never_started_on_the_packages_state_machine() -> None:
    """Read from the source: a document's job goes to `start_one`, which names the
    document's executions only; a package's job goes to `start_package`, which names the
    packages' only."""
    document = inspect.getsource(starter.start_one)
    package = inspect.getsource(starter.start_package)
    assert "deps.executions.start(" in document and "package_executions" not in document
    assert "deps.package_executions.start(" in package and "deps.executions" not in package
    handled = inspect.getsource(starter.handle_record)
    assert 'body.get("kind") == PACKAGE' in handled
    # And an execution of a package can never have a document's name.
    one = uuid.uuid4()
    assert package_execution_name(one, 1) not in {execution_name(one, 1), execution_name(one, 2)}


# --- The claim and the release ------------------------------------------------------------------


def test_the_claim_hands_over_a_token_and_the_files_by_id_and_nothing_else(
    db: TestDb, a: Tenant, clean: None, caplog: pytest.LogCaptureFixture
) -> None:
    package = ready(a, files=3)
    caplog.set_level(logging.INFO)
    answer = steps.handle(claim_event(a, package), step_deps(a))
    assert set(answer) == {"outcome", "token", "files"} and answer["outcome"] == "claimed"

    # The token is the live grant's: the storage service is told the package's tenant for it.
    assert asked(db, package, answer["token"]) == a.tenant
    assert grants_of(db, package) == [True]

    # The list is what the task accepts, and is the package's files as registered.
    files = package_job.files_from(answer["files"])
    with psycopg.connect(db.url) as conn:
        registered = {
            (row[0], row[1], row[2], row[3], row[4])
            for row in conn.execute(
                "SELECT id, kind, media_type, size_bytes, sha256 FROM assay.package_files "
                "WHERE package_id = %s",
                (package,),
            )
        }
    assert {(f.file_id, f.kind, f.media_type, f.size_bytes, f.sha256) for f in files} == registered
    assert package_job.listed(files) == answer["files"]
    # No key, no prefix, no file name: five values a file.
    for entry in json.loads(answer["files"]):
        assert set(entry) == {"file_id", "kind", "media_type", "size_bytes", "sha256"}
    assert "uploads/" not in answer["files"] and str(package) not in answer["files"]
    assert len(answer["files"]) <= package_job.MAX_LIST_CHARS

    # Neither the token nor the list is in a log line.
    for record in caplog.records:
        said = record.getMessage() + repr(record.__dict__)
        assert answer["token"] not in said and answer["files"] not in said
        assert grants.token_hash(answer["token"]) not in said


def test_twelve_files_still_fit_what_a_task_is_handed(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a, files=packages.MAX_FILES)
    answer = steps.package_claim(claim_event(a, package), step_deps(a))
    assert len(package_job.files_from(answer["files"])) == packages.MAX_FILES


def test_no_slot_free_answers_wait_and_makes_no_grant(db: TestDb, a: Tenant, clean: None) -> None:
    busy, package = ready(a), ready(a)
    assert claim(a, busy)
    answer = steps.package_claim(claim_event(a, package), step_deps(a, max_workers=1))
    assert answer == {"outcome": "wait"}
    assert grants_of(db, package) == []
    end(a, busy, "grant_ended")
    again = steps.package_claim(claim_event(a, package), step_deps(a, max_workers=1))
    assert again["outcome"] == "claimed"


@pytest.mark.parametrize("why", ["uploading", "withdrawn", "refused", "expired", "read", "gone"])
def test_a_package_that_is_not_to_be_read_is_stopped_and_gets_no_grant(
    db: TestDb, a: Tenant, clean: None, why: str
) -> None:
    if why == "uploading":
        package = a.make("envelope").package_id
    elif why == "gone":
        package = uuid.uuid4()
    else:
        package = ready(a)
        if why == "read":
            with a.tx() as conn:
                packages.give_up_read(conn, a.tenant, package)
        else:
            end(a, package, why)
    assert steps.package_claim(claim_event(a, package), step_deps(a)) == {"outcome": "stopped"}
    assert grants_of(db, package) == []


def test_another_tenants_package_is_stopped_whatever_the_event_says(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    theirs = ready(b)
    # The event names tenant A and tenant B's package: A's session does not see it.
    assert steps.package_claim(claim_event(a, theirs), step_deps(a)) == {"outcome": "stopped"}
    assert steps.package_release(claim_event(a, theirs), step_deps(a)) == {"read_recorded": False}
    assert grants_of(db, theirs) == []


def test_the_reserved_id_is_refused_by_both_steps() -> None:
    deps = steps.Deps(engine=Exploding(), storage=None)  # type: ignore[arg-type]
    for step in ("package_claim", "package_release"):
        event = {
            "step": step,
            "tenant_id": str(uuid.uuid4()),
            "package_id": str(keys.RESERVED_DOCUMENT_ID),
        }
        assert steps.handle(event, deps) == {"outcome": "refused"}


def test_the_release_ends_the_grant_and_says_whether_a_read_was_recorded(
    db: TestDb, a: Tenant, clean: None
) -> None:
    package = ready(a)
    answer = steps.package_claim(claim_event(a, package), step_deps(a))
    released = steps.handle(claim_event(a, package, "package_release"), step_deps(a))
    assert released == {"read_recorded": False}
    assert grants_of(db, package) == [False]
    assert asked(db, package, answer["token"]) is None  # the token is dead
    # A release with nothing to end is harmless, and says what is recorded.
    with a.tx() as conn:
        packages.give_up_read(conn, a.tenant, package)
    assert steps.package_release(claim_event(a, package), step_deps(a)) == {"read_recorded": True}


def test_a_second_claim_leaves_one_live_grant(db: TestDb, a: Tenant, clean: None) -> None:
    package = ready(a)
    first = steps.package_claim(claim_event(a, package), step_deps(a))
    second = steps.package_claim(claim_event(a, package), step_deps(a))
    assert grants_of(db, package) == [False, True]
    assert asked(db, package, first["token"]) is None
    assert asked(db, package, second["token"]) == a.tenant


def test_the_documents_steps_are_as_they_were_and_two_are_new() -> None:
    assert set(steps.STEPS) == {
        "fingerprint",
        "claim",
        "release",
        "companion",
        "failed",
        "package_claim",
        "package_release",
    }
    # A package's step is no step a document's failure can name.
    assert not {"package_claim", "package_release"} & steps.PIPELINE_STEPS


# --- Nothing here reads a file --------------------------------------------------------------------


def test_nothing_that_starts_a_read_reads_a_file_or_asks_for_storage() -> None:
    """Read from the source. The sweep's module and the starter import no storage, and the
    two steps use neither the storage source nor a key builder: a file is read by the task
    alone, with the session its grant gets it."""
    sweep = (WORKERS / "package_reads.py").read_text(encoding="utf-8")
    for word in ("boto3", "StorageSource", "package_store", "s3_key", "get_object", "objects."):
        assert word not in sweep, word
    for part in (starter.start_package, starter.StepFunctionsPackageExecutions):
        code = inspect.getsource(part)
        for word in ("storage", "s3", "_key", "objects.", "files"):
            assert word not in code, word
    for step in (steps.package_claim, steps.package_release, steps._package_ids):
        code = inspect.getsource(step)
        for word in ("deps.storage", "cases_upload_key", "s3_key", "objects.", "download"):
            assert word not in code, word
    # The claim builds the list with the task's own module, and checks it as the task will.
    claim_code = inspect.getsource(steps.package_claim)
    assert "package_job.files_from(" in claim_code and "package_job.listed(" in claim_code


def test_a_ready_package_with_a_file_that_is_not_clean_is_not_read(
    db: TestDb, a: Tenant, clean: None, caplog: pytest.LogCaptureFixture
) -> None:
    """It cannot happen through the code (a package is ready when every file is clean); if
    the rows ever said so, the claim stops and says it loudly."""
    package = ready(a, files=2)
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute(
            "UPDATE assay.package_files SET status = 'unscanned' WHERE id = "
            "(SELECT id FROM assay.package_files WHERE package_id = %s LIMIT 1)",
            (package,),
        )
    assert steps.package_claim(claim_event(a, package), step_deps(a)) == {"outcome": "stopped"}
    assert grants_of(db, package) == []
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_the_tries_cap_is_three_and_the_grant_module_is_the_one_that_counts() -> None:
    assert packages.MAX_READ_TRIES == 3
    assert "package_grants" in inspect.getsource(packages.read_tries)
    assert "package_grants.claim(" in inspect.getsource(steps.package_claim)
    assert "package_grants.end(" in inspect.getsource(steps.package_release)
    # The sweeper's SQL for "live" is the grant module's own rule, word for word.
    assert package_grants.LIVE == "ended_at IS NULL AND expires_at > now()"
    assert "g.ended_at IS NULL AND g.expires_at > now()" in inspect.getsource(packages.to_read)
