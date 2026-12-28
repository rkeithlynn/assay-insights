"""Stale vectors (owner, 2026-12-21, decision 1c): an earlier attempt's vectors are counted,
and removed only when the stack says so. Against a real PostgreSQL 17, as the sweeper's own
database role; S3 Vectors and the storage service are stand-ins.

The owner's conditions, each with its tests here:

1. only the sweeper's kind of session removes a vector, and only its module asks for one;
2. the keys come from the `chunks` table, for attempts before the document's content
   attempt, **and a content attempt's vectors are never chosen**;
3. a run in mode `count` only counts and logs the count for each tenant;
4. a cap on removals a run;
5. each removal is recorded with counts and IDs only.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import inspect
import json
import logging
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from assay_tss import keys, policies
from assay_tss.models import (
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    PACKAGE_RECORD_REMOVAL,
    StorageAccess,
    TenantStorageProfile,
)
from assay_workers import runtime, stale_vectors, sweeper
from assay_workers.stale_vectors import MODE_COUNT, MODE_REMOVE, StaleAttempt
from tests.unit.pgtest import requires_db
from tests.unit.step6 import USERS, Db, FakeQueue, FakeStorage, step6_db  # noqa: F401
from tests.unit.test_tss_service import ACCOUNT, TENANT_A
from tests.unit.test_tss_service import profile as tss_profile

pytestmark = requires_db

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 12, 22, 9, 30, tzinfo=dt.UTC)


class Remover:
    def __init__(self, tenant_id: uuid.UUID, log: list[tuple[uuid.UUID, list[str]]]) -> None:
        self.tenant_id = tenant_id
        self.log = log
        self.fail: Exception | None = None

    def delete(self, wanted: Sequence[str]) -> None:
        if self.fail is not None:
            raise self.fail
        self.log.append((self.tenant_id, list(wanted)))


class Source:
    """Stands in for the storage service: which tenant a remover was asked for, with which
    service and job, and what each remover was told to remove."""

    def __init__(self) -> None:
        self.asked: list[tuple[uuid.UUID, str, str]] = []
        self.removed: list[tuple[uuid.UUID, list[str]]] = []
        self.fail_for: dict[uuid.UUID, Exception] = {}

    def vector_cleanup(self, tenant_id: uuid.UUID, service: str, job: str) -> Remover:
        self.asked.append((tenant_id, service, job))
        remover = Remover(tenant_id, self.removed)
        remover.fail = self.fail_for.get(tenant_id)
        return remover

    def keys_of(self, tenant_id: uuid.UUID) -> list[str]:
        return [key for tenant, wanted in self.removed if tenant == tenant_id for key in wanted]


@pytest.fixture
def db_(step6_db: Db) -> Iterator[Db]:  # noqa: F811
    """The module's database with no chunk, no removal and no document of an earlier test."""
    yield step6_db
    for table in ("vector_removals", "chunks"):
        step6_db.execute(f"DELETE FROM assay.{table}")


def document(
    db: Db,
    tenant: str,
    *,
    status: str = "ready",
    content_attempt: int | None = 2,
    chunks: dict[int, int] | None = None,
) -> uuid.UUID:
    """A document of that tenant with `chunks[attempt]` chunk rows for each attempt."""
    tenant_id = db.tenants[tenant]
    opener = next(db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin")
    batch, doc = uuid.uuid4(), uuid.uuid4()
    db.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        batch,
        tenant_id,
        opener,
    )
    db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "content_attempt, attempt, page_count) "
        "VALUES (%s, %s, %s, %s, 'made-up.pdf', %s, %s, %s, 1)",
        doc,
        tenant_id,
        batch,
        opener,
        status,
        content_attempt,
        max([content_attempt or 1, *(chunks or {1: 0})]),
    )
    for attempt, count in (chunks or {}).items():
        for chunk in range(count):
            db.execute(
                "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
                "char_start, char_end, text_sha256, chunking) "
                "VALUES (%s, %s, %s, %s, 1, 0, 1, %s, 1)",
                tenant_id,
                doc,
                attempt,
                chunk,
                hashlib.sha256(b"made-up").hexdigest(),
            )
    return doc


def removals(db: Db) -> list[tuple[Any, ...]]:
    return db.rows(
        "SELECT tenant_id, document_id, attempt, vectors FROM assay.vector_removals "
        "ORDER BY document_id, attempt"
    )


def lines(caplog: pytest.LogCaptureFixture, message: str) -> list[dict[str, Any]]:
    return [r.__dict__ for r in caplog.records if r.getMessage() == message]


def sweep(db: Db, source: Source | None, mode: str, **kwargs: Any) -> dict[str, Any]:
    return stale_vectors.sweep(db.app_tenant, source, mode, NOW, **kwargs)


# --- 3. Counting comes first ---------------------------------------------------------------------


def test_in_mode_count_a_run_counts_for_each_tenant_and_removes_nothing(
    db_: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db = db_
    document(db, "a", chunks={1: 3, 2: 3})
    document(db, "a", content_attempt=3, chunks={1: 2, 2: 2, 3: 2})
    document(db, "b", chunks={1: 5, 2: 1})
    source = Source()
    caplog.set_level(logging.INFO)
    caplog.clear()
    result = sweep(db, source, MODE_COUNT)
    assert result == {
        "mode": "count",
        "tenants": 2,
        "vectors": 12,
        "removed": 0,
        "attempts_removed": 0,
    }
    counted = {
        line["tenant_id"]: (line["attempts"], line["vectors"])
        for line in lines(caplog, stale_vectors.COUNTED)
    }
    assert counted == {str(db.tenants["a"]): (3, 7), str(db.tenants["b"]): (1, 5)}
    # No storage session was asked for, nothing was removed, nothing was recorded.
    assert source.asked == [] and source.removed == []
    assert removals(db) == []
    assert lines(caplog, stale_vectors.REMOVED) == []


def test_the_mode_is_count_unless_the_stack_says_remove_and_nothing_else_is_a_mode() -> None:
    assert stale_vectors.mode_from({}) == "count"
    assert stale_vectors.mode_from({"STALE_VECTOR_REMOVAL": ""}) == "count"
    assert stale_vectors.mode_from({"STALE_VECTOR_REMOVAL": " count "}) == "count"
    assert stale_vectors.mode_from({"STALE_VECTOR_REMOVAL": "remove"}) == "remove"
    for value in ("true", "yes", "Remove", "REMOVE", "delete", "on", "1", "removal"):
        with pytest.raises(ValueError, match="STALE_VECTOR_REMOVAL"):
            stale_vectors.mode_from({"STALE_VECTOR_REMOVAL": value})
    with pytest.raises(ValueError):
        stale_vectors.sweep(None, None, "delete", NOW)  # type: ignore[arg-type]


def test_a_sweeper_that_was_given_no_mode_only_counts(db_: Db) -> None:
    """`Deps` as every existing caller builds it: no cleanup source, mode `count`."""
    db = db_
    deps = sweeper.Deps(engine=db.app_tenant, storage=FakeStorage(), queue=FakeQueue())
    assert (deps.cleanup, deps.stale_vectors) == (None, "count")
    document(db, "a", chunks={1: 2, 2: 2})
    sweeper.handle(deps, NOW)
    assert removals(db) == []


def test_mode_remove_without_a_source_removes_nothing(db_: Db) -> None:
    db = db_
    document(db, "a", chunks={1: 2, 2: 2})
    assert sweep(db, None, MODE_REMOVE)["removed"] == 0
    assert removals(db) == []


# --- 2. The keys come from the chunks table, and never a content attempt's -------------------


def test_removal_takes_exactly_the_earlier_attempts_keys_from_the_chunk_rows(
    db_: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db = db_
    doc = document(db, "a", content_attempt=3, chunks={1: 2, 2: 3, 3: 4})
    source = Source()
    caplog.set_level(logging.INFO)
    caplog.clear()
    result = sweep(db, source, MODE_REMOVE)
    assert (result["removed"], result["attempts_removed"]) == (5, 2)
    assert source.asked == [(db.tenants["a"], "sweeper", "stale-202612220930")]
    assert source.keys_of(db.tenants["a"]) == [
        f"{doc}/1/000000",
        f"{doc}/1/000001",
        f"{doc}/2/000000",
        f"{doc}/2/000001",
        f"{doc}/2/000002",
    ]
    # Each is the storage service's own key for that chunk row.
    assert source.keys_of(db.tenants["a"])[0] == keys.vector_key(doc, 1, 0)
    assert removals(db) == [(db.tenants["a"], doc, 1, 2), (db.tenants["a"], doc, 2, 3)]


def test_a_content_attempts_vectors_are_never_chosen(db_: Db) -> None:
    """The owner's condition. The document's content is attempt 2: attempt 1 is stale,
    attempt 2 is what search reads, and attempt 3 (a row that should not exist: a chunk row
    is written with the pointer) is not before the content attempt either."""
    db = db_
    doc = document(db, "a", content_attempt=2, chunks={1: 2, 2: 6, 3: 4})
    only_content = document(db, "a", content_attempt=1, chunks={1: 5})
    source = Source()
    sweep(db, source, MODE_REMOVE)
    removed = source.keys_of(db.tenants["a"])
    assert removed == [f"{doc}/1/000000", f"{doc}/1/000001"]
    for key in removed:
        parsed = keys.parse_vector_key(key)
        assert parsed is not None and parsed[1] < 2
    assert not any(str(only_content) in key for key in removed)
    # Run again and again: the content attempt's vectors are still never asked for.
    for _ in range(3):
        sweep(db, source, MODE_REMOVE)
    assert source.keys_of(db.tenants["a"]) == removed


@pytest.mark.parametrize(
    ("attempt", "content"),
    [(2, 2), (3, 2), (1, 1), (5, 1), (0, 2), (-1, 2)],
)
def test_an_attempt_that_is_not_before_the_content_attempt_is_dropped_whatever_was_read(
    caplog: pytest.LogCaptureFixture, attempt: int, content: int
) -> None:
    """The second line: `chosen` checks each attempt again before a key is made, so a
    statement that returned a content attempt would still remove nothing of it."""
    wrong = StaleAttempt(uuid.uuid4(), attempt, content, (0, 1, 2))
    right = StaleAttempt(uuid.uuid4(), 1, 2, (0,))
    caplog.set_level(logging.ERROR)
    caplog.clear()
    assert stale_vectors.chosen([wrong, right], 100, first=True) == [right]
    [line] = lines(caplog, stale_vectors.NOT_AN_EARLIER_ATTEMPT)
    assert (line["attempt"], line["content_attempt"]) == (attempt, content)


@pytest.mark.parametrize("status", ["processing", "needs_review", "failed", "on_hold", "duplicate"])
def test_a_document_that_is_not_ready_has_nothing_removed(db_: Db, status: str) -> None:
    db = db_
    document(db, "a", status=status, chunks={1: 3, 2: 3})
    source = Source()
    assert sweep(db, source, MODE_REMOVE)["vectors"] == 0
    assert source.removed == [] and removals(db) == []


def test_a_document_with_no_content_attempt_has_nothing_removed(db_: Db) -> None:
    db = db_
    document(db, "a", content_attempt=None, chunks={1: 3})
    source = Source()
    assert sweep(db, source, MODE_REMOVE)["vectors"] == 0
    assert source.removed == []


def test_no_listing_and_no_key_from_anywhere_but_a_chunk_row() -> None:
    """The module makes a key in one place, from a chunk row's own numbers, and neither it
    nor the remover names a listing call."""
    source = inspect.getsource(stale_vectors) + inspect.getsource(runtime.S3VectorRemover)
    assert "list_vectors" not in source and "query_vectors" not in source
    assert inspect.getsource(stale_vectors).count("keys.vector_key(") == 1
    assert "FROM assay.chunks" in str(stale_vectors.STALE)
    assert "c.attempt < d.content_attempt" in str(stale_vectors.STALE)
    assert "d.status = 'ready'" in str(stale_vectors.STALE)


# --- 5. Each removal is recorded, with counts and IDs only ----------------------------------


def test_a_removal_is_recorded_once_and_the_next_run_finds_nothing(
    db_: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db = db_
    doc = document(db, "a", chunks={1: 4, 2: 4})
    source = Source()
    caplog.set_level(logging.INFO)
    caplog.clear()
    sweep(db, source, MODE_REMOVE)
    assert removals(db) == [(db.tenants["a"], doc, 1, 4)]
    [line] = lines(caplog, stale_vectors.REMOVED)
    assert (line["tenant_id"], line["document_id"], line["attempt"], line["vectors"]) == (
        str(db.tenants["a"]),
        str(doc),
        1,
        4,
    )
    # A count and IDs: no key, no file name.
    said = json.dumps({k: str(v) for k, v in line.items() if k not in ("args", "msg")})
    assert "/1/0000" not in said and "made-up.pdf" not in said
    again = sweep(db, source, MODE_REMOVE)
    assert (again["tenants"], again["vectors"], again["removed"]) == (0, 0, 0)
    assert len(source.asked) == 1
    # The chunk rows stay: nothing in the database is deleted.
    assert db.row("SELECT count(*) FROM assay.chunks WHERE document_id = %s", doc) == (8,)


def test_a_removal_that_fails_records_nothing_and_is_tried_again(
    db_: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db = db_
    doc = document(db, "a", chunks={1: 2, 2: 2})
    other = document(db, "b", chunks={1: 3, 2: 1})
    source = Source()
    source.fail_for[db.tenants["a"]] = RuntimeError("AccessDenied for key secret-key-name")
    caplog.set_level(logging.INFO)
    caplog.clear()
    result = sweep(db, source, MODE_REMOVE)
    # One tenant's failure does not stop the other's removal.
    assert result["removed"] == 3
    assert removals(db) == [(db.tenants["b"], other, 1, 3)]
    [line] = lines(caplog, stale_vectors.NOT_REMOVED)
    assert (line["tenant_id"], line["error"]) == (str(db.tenants["a"]), "RuntimeError")
    assert line["levelname"] == "ERROR"
    assert "secret-key-name" not in json.dumps({k: str(v) for k, v in line.items()})
    # The next run tries the failed tenant again.
    source.fail_for.clear()
    assert sweep(db, source, MODE_REMOVE)["removed"] == 2
    assert (db.tenants["a"], doc, 1, 2) in removals(db)


def test_each_tenants_vectors_are_removed_with_that_tenants_own_session(db_: Db) -> None:
    db = db_
    in_a = document(db, "a", chunks={1: 2, 2: 1})
    in_b = document(db, "b", chunks={1: 1, 2: 1})
    source = Source()
    sweep(db, source, MODE_REMOVE)
    assert {tenant for tenant, _, _ in source.asked} == {db.tenants["a"], db.tenants["b"]}
    assert all(str(in_a) in key for key in source.keys_of(db.tenants["a"]))
    assert all(str(in_b) in key for key in source.keys_of(db.tenants["b"]))
    assert len(source.keys_of(db.tenants["a"])) == 2 and len(source.keys_of(db.tenants["b"])) == 1


# --- 4. A cap on removals a run -----------------------------------------------------------------


def test_a_run_removes_whole_attempts_within_its_cap_and_the_next_run_goes_on(db_: Db) -> None:
    db = db_
    first = document(db, "a", content_attempt=4, chunks={1: 3, 2: 3, 3: 3, 4: 1})
    source = Source()
    result = sweep(db, source, MODE_REMOVE, most=7)
    # Two attempts of three fit in seven; the third would pass it, and waits.
    assert (result["vectors"], result["removed"], result["attempts_removed"]) == (9, 6, 2)
    assert [r[2] for r in removals(db)] == [1, 2]
    result = sweep(db, source, MODE_REMOVE, most=7)
    assert (result["vectors"], result["removed"]) == (3, 3)
    assert removals(db) == [(db.tenants["a"], first, n, 3) for n in (1, 2, 3)]


def test_the_cap_is_for_every_tenant_together(db_: Db) -> None:
    db = db_
    document(db, "a", chunks={1: 4, 2: 1})
    document(db, "b", chunks={1: 4, 2: 1})
    source = Source()
    result = sweep(db, source, MODE_REMOVE, most=5)
    assert (result["vectors"], result["removed"]) == (8, 4)
    assert len(removals(db)) == 1


def test_an_attempt_larger_than_the_whole_cap_is_taken_alone_as_a_runs_first() -> None:
    big = StaleAttempt(uuid.uuid4(), 1, 2, tuple(range(50)))
    small = StaleAttempt(uuid.uuid4(), 1, 2, (0, 1))
    assert stale_vectors.chosen([big, small], 10, first=True) == [big]
    # Not once something was removed in the run, and not after a smaller one was taken.
    assert stale_vectors.chosen([big, small], 10, first=False) == [small]
    assert stale_vectors.chosen([small, big], 10, first=True) == [small]
    assert stale_vectors.chosen([], 10, first=True) == []
    assert stale_vectors.MAX_VECTORS_PER_RUN == 2000


# --- 1. Only the sweeper's kind of session removes a vector ---------------------------------------


def profile() -> TenantStorageProfile:
    return tss_profile(TENANT_A)


def test_the_cleanup_sessions_policy_is_removing_vectors_of_one_index_and_nothing_else() -> None:
    p = profile()
    policy = policies.session_policy(StorageAccess.VECTOR_CLEANUP, p, account_id=ACCOUNT)
    assert policy["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3vectors:DeleteVectors"],
            "Resource": p.vector_index_arn(ACCOUNT),
        },
        # The key, only through S3 Vectors (owner, 2026-12-22).
        {
            "Effect": "Allow",
            "Action": ["kms:Decrypt"],
            "Resource": p.kms_key_arn,
            "Condition": {
                "StringEquals": {"kms:ViaService": f"s3vectors.{p.region}.amazonaws.com"}
            },
        },
    ]
    text = json.dumps(policy)
    for word in (
        "s3:",
        "rekognition",
        "PutVectors",
        "GetVectors",
        "QueryVectors",
        "ListVectors",
        "*",
    ):
        assert word not in text, word


@pytest.mark.parametrize(
    "access",
    [a for a in StorageAccess if a not in (StorageAccess.VECTOR_CLEANUP, StorageAccess.WORKER)],
)
def test_no_other_kind_of_sessions_policy_removes_a_vector(access: StorageAccess) -> None:
    if access in PACKAGE_ACCESS:
        # Bound to one package of the cases bucket: its policy names the package.
        policy = policies.package_session_policy(access, profile(), package_id=uuid.uuid4())
    elif access in PACKAGE_RECORD_ACCESS:
        policy = policies.package_record_policy(access, profile(), package_id=uuid.uuid4())
    elif access in PACKAGE_RECORD_REMOVAL:
        policy = policies.package_record_removal_policy(access, profile(), package_id=uuid.uuid4())
    elif access is StorageAccess.CASE_READ:
        # A ready package's read (slice 3): its policy names the package too.
        policy = policies.package_read_policy(profile(), package_id=uuid.uuid4())
    else:
        policy = policies.session_policy(access, profile(), account_id=ACCOUNT)
    assert "DeleteVectors" not in json.dumps(policy)


def test_the_workers_policy_removes_no_vector() -> None:
    document_id = uuid.uuid4()
    policy = policies.worker_session_policy(
        profile(), document_id=document_id, inbox_keys=(), account_id=ACCOUNT
    )
    assert "DeleteVectors" not in json.dumps(policy)


def test_the_remover_works_with_a_cleanup_context_only_and_in_requests_of_five_hundred() -> None:
    class Client:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def delete_vectors(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            return {}

    class Session:
        def __init__(self, made: Client) -> None:
            self.made = made

        def client(self, name: str, **kwargs: Any) -> Client:
            assert name == "s3vectors"
            return self.made

    class Context:
        vector_bucket, vector_index, region = "bucket", "documents", "us-east-1"

        def __init__(self, access: StorageAccess, made: Client) -> None:
            self.access = access
            self._made = made

        def session(self) -> Session:
            return Session(self._made)

    for access in StorageAccess:
        if access is not StorageAccess.VECTOR_CLEANUP:
            with pytest.raises(ValueError, match="VECTOR_CLEANUP"):
                runtime.S3VectorRemover(Context(access, Client()))  # type: ignore[arg-type]
    made = Client()
    remover = runtime.S3VectorRemover(Context(StorageAccess.VECTOR_CLEANUP, made))  # type: ignore[arg-type]
    wanted = [f"key-{n}" for n in range(1201)]
    remover.delete(wanted)
    assert [len(call["keys"]) for call in made.calls] == [500, 500, 201]
    assert [key for call in made.calls for key in call["keys"]] == wanted
    assert {(c["vectorBucketName"], c["indexName"]) for c in made.calls} == {
        ("bucket", "documents")
    }
    assert runtime.DELETE_VECTORS_BATCH == 500


def test_only_the_stale_vectors_module_asks_for_a_cleanup_session_or_removes_a_vector() -> None:
    """Across the code that ships: `delete_vectors` is called in the remover alone, a cleanup
    session is asked for by the stale-vectors module alone, and that module is used by the
    sweeper alone."""
    shipped = [
        path
        for tree in ("api", "workers", "tss", "db", "schemas")
        for path in (REPO_ROOT / tree).rglob("*.py")
    ]
    deleting = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in shipped
        if ".delete_vectors(" in p.read_text("utf-8")
    }
    # The worker's isolation probe tries the call too, to show that it is refused.
    assert deleting == {
        "workers/assay_workers/runtime.py",
        "workers/assay_workers/worker/probe.py",
    }
    asking = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in shipped
        if ".vector_cleanup(" in p.read_text("utf-8")
    }
    assert asking == {"workers/assay_workers/stale_vectors.py"}
    using = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in shipped
        if "stale_vectors." in p.read_text("utf-8") and p.name != "stale_vectors.py"
    }
    assert using == {"workers/assay_workers/sweeper.py"}


# --- The sweeper ------------------------------------------------------------------------------


def test_the_sweeper_removes_with_the_mode_and_the_source_it_was_given(db_: Db) -> None:
    db = db_
    doc = document(db, "a", chunks={1: 2, 2: 2})
    source = Source()
    deps = sweeper.Deps(
        engine=db.app_tenant,
        storage=FakeStorage(),
        queue=FakeQueue(),
        cleanup=source,
        stale_vectors=MODE_REMOVE,
    )
    sweeper.handle(deps, NOW)
    assert removals(db) == [(db.tenants["a"], doc, 1, 2)]


def test_a_failure_of_the_stale_vectors_sweep_never_fails_the_sweep(
    db_: Db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = db_

    def boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("a database password")

    monkeypatch.setattr(stale_vectors, "sweep", boom)
    deps = sweeper.Deps(engine=db.app_tenant, storage=FakeStorage(), queue=FakeQueue())
    caplog.set_level(logging.INFO)
    caplog.clear()
    summary = sweeper.handle(deps, NOW)
    # The sweep's own summary is as it always was.
    assert set(summary) == {"tenants", "timed_out", "not_uploaded", "closed", "queued"}
    [line] = lines(caplog, "the stale vectors sweep failed")
    assert (line["levelname"], line["error"]) == ("ERROR", "RuntimeError")
    assert "password" not in json.dumps({k: str(v) for k, v in line.items()})


# --- The tenant in the function's log (seen in dev, 2026-12-22) ---------------------------


def test_every_line_that_is_about_a_tenant_names_it_under_the_key_the_functions_log_shows(
    db_: Db, caplog: pytest.LogCaptureFixture
) -> None:
    """The first deployed run logged each tenant's count with no tenant: a Lambda function's
    JSON log format leaves out a field named `tenant_id`. The owner reads the counts for each
    tenant before removal is switched on, so each line also names its tenant as `tenant`."""
    db = db_
    # `tenant_id` is among the Lambda runtime client's reserved log fields; `tenant` is not.
    assert stale_vectors.TENANT_KEY == "tenant"
    document(db, "a", chunks={1: 2, 2: 2})
    document(db, "b", chunks={1: 1, 2: 1})
    source = Source()
    source.fail_for[db.tenants["b"]] = RuntimeError("refused")
    caplog.set_level(logging.INFO)
    caplog.clear()
    sweep(db, source, MODE_REMOVE)
    seen = 0
    for message in (stale_vectors.COUNTED, stale_vectors.REMOVED, stale_vectors.NOT_REMOVED):
        for line in lines(caplog, message):
            assert line["tenant"] == line["tenant_id"]
            assert uuid.UUID(line["tenant"]) in (db.tenants["a"], db.tenants["b"])
            seen += 1
    # Two counts, one removal, one failure.
    assert seen == 4
