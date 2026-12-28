"""A package's two kinds of storage session, against the real account (temporary packages,
slice 2; owner, 2026-12-27).

`case_upload` writes under one package's prefix of the tenant's cases bucket
(`uploads/{package}/`); `case_remove` deletes there and lists exactly that prefix. Neither
reads an object, neither reaches the archive bucket, and neither reaches another package or
another tenant. These tests show each of those, as each kind of session, in both test
tenants.

**What they write.** One small object of fixed words in each test tenant's cases bucket,
at the reserved ID's key (`keys.isolation_fixture_cases_key()`), **written and removed
again in the same test**: these are the first sessions that delete an object for good, and
the removal is the positive control. GuardDuty scans the object (it is under `uploads/`);
the function that records verdicts for cases buckets ignores exactly that key. No package
row has the reserved ID, so nothing ever treats it as a package's file.

If a run stops between the write and the removal, the object stays until the next run
removes it, or until the bucket's own one-day rule does.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, cast

import boto3
import pytest
from botocore.exceptions import ClientError

from assay_tss import keys, naming
from assay_tss.client import TssClient, TssRequestError
from assay_tss.models import (
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    PACKAGE_RECORD_REMOVAL,
    StorageAccess,
    StorageContext,
    source_identity,
)
from tests.isolation.conftest import CLIENT_CONFIG, DENIED_CODES, Env, assert_denied, client

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

FIXTURE_BODY = b"Isolation test fixture. No tenant's content. Removed by the test that wrote it."
MISSING_BUCKET_CODES = frozenset({"404", "NoSuchBucket", "NotFound"})
NO_CASES_BUCKET = (
    "this tenant has no cases bucket yet: its stack has not been run since the cases bucket "
    "was added. Run `uv run scripts/update_tenants.py --preview`, then "
    "`uv run scripts/update_tenants.py`, then the isolation tests again."
)
Package = Callable[[uuid.UUID, StorageAccess, uuid.UUID], StorageContext]


def s3(context: StorageContext) -> S3Client:
    return cast("S3Client", client(context.session(), "s3", context.region))


def refused(call: Callable[[], object], what: str) -> None:
    """The call must be refused: not allowed, and not answered any other way."""
    try:
        call()
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in MISSING_BUCKET_CODES:
            pytest.fail(NO_CASES_BUCKET)
        assert code in DENIED_CODES, f"{what}: expected access denied, got {code!r}"
        return
    pytest.fail(f"{what}: the call was allowed")


def allowed(call: Callable[[], object], what: str) -> object:
    """The positive control: the call must be answered. A refusal fails by its code."""
    try:
        return call()
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in MISSING_BUCKET_CODES:
            pytest.fail(NO_CASES_BUCKET)
        pytest.fail(f"{what}: refused with {code!r}")


def listed(api: S3Client, bucket: str, prefix: str) -> list[str]:
    page = api.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=50)
    return [str(item["Key"]) for item in page.get("Contents", [])]


@pytest.fixture(scope="module")
def package(env: Env, tss: TssClient) -> Package:
    def _package(
        tenant_id: uuid.UUID, access: StorageAccess, package_id: uuid.UUID
    ) -> StorageContext:
        return tss.resolve(
            tenant_id,
            access,
            source_identity(env.service, "isolation-tests"),
            package_id=package_id,
        )

    return _package


@pytest.fixture(params=["tenant-a", "tenant-b"])
def tenant_id(request: pytest.FixtureRequest, env: Env) -> uuid.UUID:
    return env.tenant_a if request.param == "tenant-a" else env.tenant_b


def other_of(env: Env, tenant_id: uuid.UUID) -> uuid.UUID:
    return env.tenant_b if tenant_id == env.tenant_a else env.tenant_a


def test_a_packages_files_are_written_by_one_session_and_removed_by_the_other(
    env: Env, package: Package, tenant_id: uuid.UUID
) -> None:
    """The whole of what the two sessions may do, and that neither does the other's work
    or anything else."""
    reserved = keys.RESERVED_DOCUMENT_ID
    upload = package(tenant_id, StorageAccess.CASE_UPLOAD, reserved)
    remove = package(tenant_id, StorageAccess.CASE_REMOVE, reserved)
    assert (upload.package_id, remove.package_id) == (reserved, reserved)
    cases = naming.cases_bucket_name(env.name_prefix, tenant_id)
    assert upload.cases_bucket == cases and remove.cases_bucket == cases
    archive = upload.bucket
    key = keys.isolation_fixture_cases_key()
    prefix = keys.isolation_fixture_cases_prefix()
    elsewhere = keys.cases_upload_key(uuid.uuid4(), uuid.uuid4())
    writer, remover = s3(upload), s3(remove)

    # The session that writes: its one write is answered.
    allowed(lambda: writer.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY), "the write")
    # It reads nothing back, removes nothing and lists nothing.
    refused(lambda: writer.get_object(Bucket=cases, Key=key), "upload session reads its object")
    refused(lambda: writer.head_object(Bucket=cases, Key=key), "upload session heads its object")
    refused(lambda: writer.delete_object(Bucket=cases, Key=key), "upload session deletes")
    refused(
        lambda: writer.list_objects_v2(Bucket=cases, Prefix=prefix, MaxKeys=1),
        "upload session lists its prefix",
    )
    # Nothing outside its package's prefix, and nothing of the archive bucket.
    refused(
        lambda: writer.put_object(Bucket=cases, Key=elsewhere, Body=FIXTURE_BODY),
        "upload session writes under another package",
    )
    refused(
        lambda: writer.put_object(
            Bucket=cases, Key=f"commentary/{uuid.uuid4()}.json", Body=FIXTURE_BODY
        ),
        "upload session writes outside uploads/",
    )
    refused(
        lambda: writer.put_object(
            Bucket=archive, Key=keys.isolation_fixture_inbox_key(), Body=FIXTURE_BODY
        ),
        "upload session writes to the archive bucket",
    )

    # The session that removes: it sees the object under its package's prefix, by listing
    # exactly that prefix, and no other listing is answered.
    found = allowed(lambda: listed(remover, cases, prefix), "the listing of the package's prefix")
    assert found == [key]
    refused(lambda: remover.list_objects_v2(Bucket=cases, MaxKeys=1), "remove session lists all")
    refused(
        lambda: remover.list_objects_v2(Bucket=cases, Prefix="uploads/", MaxKeys=1),
        "remove session lists every package",
    )
    refused(
        lambda: remover.list_objects_v2(
            Bucket=cases, Prefix=keys.cases_package_prefix(uuid.uuid4()), MaxKeys=1
        ),
        "remove session lists another package",
    )
    refused(lambda: remover.list_object_versions(Bucket=cases, Prefix=prefix), "lists versions")
    # It reads no object and writes none.
    refused(lambda: remover.get_object(Bucket=cases, Key=key), "remove session reads")
    refused(
        lambda: remover.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY),
        "remove session writes",
    )
    # Nothing outside its package's prefix, and nothing of the archive bucket.
    refused(
        lambda: remover.delete_object(Bucket=cases, Key=elsewhere),
        "remove session deletes under another package",
    )
    refused(
        lambda: remover.delete_object(Bucket=archive, Key=keys.isolation_fixture_inbox_key()),
        "remove session deletes in the archive bucket",
    )
    refused(
        lambda: remover.list_objects_v2(Bucket=archive, Prefix=prefix, MaxKeys=1),
        "remove session lists the archive bucket",
    )

    # The removal, and its proof: the object is gone for good.
    allowed(lambda: remover.delete_object(Bucket=cases, Key=key), "the removal")
    assert allowed(lambda: listed(remover, cases, prefix), "the listing after the removal") == []
    # Removing what is not there is answered too: a removal can be repeated.
    allowed(lambda: remover.delete_object(Bucket=cases, Key=key), "the removal, again")


def test_what_was_read_from_a_package_is_removed_by_a_session_of_its_own(
    env: Env, package: Package, tenant_id: uuid.UUID
) -> None:
    """`case_text_remove` (slice 3): it deletes its package's one text key and lists the
    bucket for exactly that key. Nothing under `uploads/`, no other text key, no read, no
    write, nothing of the archive bucket. And the session that removes a package's uploaded
    files does not reach the text key: the two do not overlap.

    Nothing is written for this test: no session the tests can hold writes under `text/`.
    S3 answers the removal of a key that is not there as done, so the positive control is
    that answer and the listing's."""
    reserved = keys.RESERVED_DOCUMENT_ID
    session = package(tenant_id, StorageAccess.CASE_TEXT_REMOVE, reserved)
    assert session.package_id == reserved
    cases = naming.cases_bucket_name(env.name_prefix, tenant_id)
    assert session.cases_bucket == cases
    key = keys.isolation_fixture_cases_text_key()
    other_text = keys.cases_text_key(uuid.uuid4())
    remover = s3(session)

    # Its own key: the listing for exactly that key, and the removal, are answered.
    assert allowed(lambda: listed(remover, cases, key), "the listing of its own text key") == []
    allowed(lambda: remover.delete_object(Bucket=cases, Key=key), "the removal of its text key")
    # No other listing.
    refused(lambda: remover.list_objects_v2(Bucket=cases, MaxKeys=1), "lists the bucket")
    refused(
        lambda: remover.list_objects_v2(Bucket=cases, Prefix="text/", MaxKeys=1),
        "lists every package's text",
    )
    refused(
        lambda: remover.list_objects_v2(Bucket=cases, Prefix=other_text, MaxKeys=1),
        "lists another package's text key",
    )
    refused(
        lambda: remover.list_objects_v2(
            Bucket=cases, Prefix=keys.isolation_fixture_cases_prefix(), MaxKeys=1
        ),
        "lists its package's uploaded files",
    )
    # No other removal: not another package's text, and nothing that was uploaded.
    refused(lambda: remover.delete_object(Bucket=cases, Key=other_text), "another text key")
    refused(
        lambda: remover.delete_object(Bucket=cases, Key=keys.isolation_fixture_cases_key()),
        "an uploaded file of its own package",
    )
    # It reads no object and writes none.
    refused(lambda: remover.get_object(Bucket=cases, Key=key), "reads its text key")
    refused(lambda: remover.head_object(Bucket=cases, Key=key), "heads its text key")
    refused(
        lambda: remover.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY),
        "writes its text key",
    )
    # Nothing of the archive bucket.
    refused(
        lambda: remover.delete_object(
            Bucket=session.bucket, Key=keys.isolation_fixture_inbox_key()
        ),
        "deletes in the archive bucket",
    )
    refused(
        lambda: remover.list_objects_v2(Bucket=session.bucket, Prefix=key, MaxKeys=1),
        "lists the archive bucket",
    )

    # And the session that removes a package's uploaded files is refused the text key.
    files = s3(package(tenant_id, StorageAccess.CASE_REMOVE, reserved))
    refused(lambda: files.delete_object(Bucket=cases, Key=key), "case_remove deletes a text key")
    refused(
        lambda: files.list_objects_v2(Bucket=cases, Prefix=key, MaxKeys=1),
        "case_remove lists a text key",
    )


@pytest.mark.parametrize("access", PACKAGE_ACCESS, ids=lambda access: str(access.value))
def test_a_package_session_is_refused_the_other_tenants_cases_bucket(
    env: Env, package: Package, tenant_id: uuid.UUID, access: StorageAccess
) -> None:
    context = package(tenant_id, access, keys.RESERVED_DOCUMENT_ID)
    api = s3(context)
    theirs = naming.cases_bucket_name(env.name_prefix, other_of(env, tenant_id))
    key = keys.isolation_fixture_cases_key()
    prefix = keys.isolation_fixture_cases_prefix()
    refused(lambda: api.put_object(Bucket=theirs, Key=key, Body=FIXTURE_BODY), "write")
    refused(lambda: api.delete_object(Bucket=theirs, Key=key), "delete")
    refused(lambda: api.list_objects_v2(Bucket=theirs, Prefix=prefix, MaxKeys=1), "list")
    refused(lambda: api.get_object(Bucket=theirs, Key=key), "read")


def test_a_session_for_one_package_reaches_no_other_package(
    env: Env, package: Package, tenant_id: uuid.UUID
) -> None:
    """A session bound to a package of its own (a new ID: no package has it) is refused the
    reserved package's prefix in the same bucket, and is answered for its own, which is
    empty."""
    mine = uuid.uuid4()
    cases = naming.cases_bucket_name(env.name_prefix, tenant_id)
    key = keys.isolation_fixture_cases_key()
    writer = s3(package(tenant_id, StorageAccess.CASE_UPLOAD, mine))
    remover = s3(package(tenant_id, StorageAccess.CASE_REMOVE, mine))
    refused(
        lambda: writer.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY),
        "write under another package",
    )
    refused(lambda: remover.delete_object(Bucket=cases, Key=key), "delete under another package")
    refused(
        lambda: remover.list_objects_v2(
            Bucket=cases, Prefix=keys.isolation_fixture_cases_prefix(), MaxKeys=1
        ),
        "list another package",
    )
    own = keys.cases_package_prefix(mine)
    assert allowed(lambda: listed(remover, cases, own), "the listing of its own prefix") == []


def test_the_storage_service_binds_a_package_session_to_a_package_and_a_test_tenant(
    env: Env, tss: TssClient
) -> None:
    identity = f"{env.service}.probe"
    # A package's kind of session without a package, and any other kind with one.
    for access in PACKAGE_ACCESS:
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(env.tenant_a, access, identity)
        assert (raised.value.status, raised.value.code) == (400, "package_mismatch")
    for access in (StorageAccess.READ, StorageAccess.PIPELINE, StorageAccess.UPLOAD):
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(env.tenant_a, access, identity, package_id=uuid.uuid4())
        assert (raised.value.status, raised.value.code) == (400, "package_mismatch")
    # For a tenant that is not one of the two test tenants: refused by the runner's limit,
    # before anything else is looked at.
    for access in PACKAGE_ACCESS:
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(uuid.uuid4(), access, identity, package_id=uuid.uuid4())
        assert (raised.value.status, raised.value.code) == (403, "tenant_not_allowed")


# --- The API's three sessions for a draft package (owner, 2026-12-27) ----------------------------


@pytest.mark.parametrize(
    ("access", "key", "others"),
    [
        (
            StorageAccess.CASE_COMMENTARY,
            keys.isolation_fixture_commentary_key(),
            keys.isolation_fixture_summary_key(),
        ),
        (
            StorageAccess.CASE_SUMMARY,
            keys.isolation_fixture_summary_key(),
            keys.isolation_fixture_commentary_key(),
        ),
    ],
    ids=["case_commentary", "case_summary"],
)
def test_a_packages_record_is_written_and_read_by_its_own_kind_of_session_only(
    env: Env,
    package: Package,
    tenant_id: uuid.UUID,
    access: StorageAccess,
    key: str,
    others: str,
) -> None:
    """A commentary's session and a summary's each write and read back their own object, and
    are refused the other's. The object holds fixed words: no session of either kind can
    remove it, which is one of the things shown. The session that removes one does, below."""
    context = package(tenant_id, access, keys.RESERVED_DOCUMENT_ID)
    cases = context.cases_bucket
    api = s3(context)
    allowed(lambda: api.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY), "the write")
    got = allowed(lambda: api.get_object(Bucket=cases, Key=key)["Body"].read(), "the read back")
    assert got == FIXTURE_BODY
    # Not the other page's words, not another package's, not what was read, not a file.
    for name, elsewhere in (
        ("the other record", others),
        ("another package's record", key.replace(str(keys.RESERVED_DOCUMENT_ID), "x", 1)),
        ("what was read", keys.isolation_fixture_cases_text_key()),
        ("an uploaded file", keys.isolation_fixture_cases_key()),
    ):
        refused(partial(api.get_object, Bucket=cases, Key=elsewhere), f"reads {name}")
        refused(
            partial(api.put_object, Bucket=cases, Key=elsewhere, Body=FIXTURE_BODY),
            f"writes {name}",
        )
    refused(lambda: api.delete_object(Bucket=cases, Key=key), "removes its record")
    refused(lambda: api.list_objects_v2(Bucket=cases, Prefix=key, MaxKeys=1), "lists")
    refused(
        lambda: api.put_object(
            Bucket=context.bucket, Key=keys.isolation_fixture_inbox_key(), Body=FIXTURE_BODY
        ),
        "writes to the archive bucket",
    )


def test_the_session_that_reads_what_was_read_does_nothing_else(
    env: Env, package: Package, tenant_id: uuid.UUID
) -> None:
    """There is no object to read for the reserved ID (nothing the tests hold writes under
    `text/`), so this shows refusals only: the positive control comes with a fixture
    package."""
    context = package(tenant_id, StorageAccess.CASE_TEXT_READ, keys.RESERVED_DOCUMENT_ID)
    cases = context.cases_bucket
    api = s3(context)
    own = keys.isolation_fixture_cases_text_key()
    for name, key in (
        ("a commentary", keys.isolation_fixture_commentary_key()),
        ("a summary", keys.isolation_fixture_summary_key()),
        ("another package's text", keys.cases_text_key(uuid.uuid4())),
        ("an uploaded file", keys.isolation_fixture_cases_key()),
    ):
        refused(partial(api.get_object, Bucket=cases, Key=key), f"reads {name}")
    refused(lambda: api.put_object(Bucket=cases, Key=own, Body=FIXTURE_BODY), "writes")
    refused(lambda: api.delete_object(Bucket=cases, Key=own), "removes")
    refused(lambda: api.list_objects_v2(Bucket=cases, Prefix=own, MaxKeys=1), "lists")


@pytest.mark.parametrize("access", PACKAGE_RECORD_ACCESS, ids=lambda access: str(access.value))
def test_a_record_session_is_refused_the_other_tenants_cases_bucket(
    env: Env, package: Package, tenant_id: uuid.UUID, access: StorageAccess
) -> None:
    api = s3(package(tenant_id, access, keys.RESERVED_DOCUMENT_ID))
    theirs = naming.cases_bucket_name(env.name_prefix, other_of(env, tenant_id))
    for key in (
        keys.isolation_fixture_commentary_key(),
        keys.isolation_fixture_summary_key(),
        keys.isolation_fixture_cases_text_key(),
    ):
        refused(partial(api.get_object, Bucket=theirs, Key=key), "read")
        refused(partial(api.put_object, Bucket=theirs, Key=key, Body=FIXTURE_BODY), "write")


def test_what_was_read_is_refused_for_a_package_that_is_not_ready(env: Env, tss: TssClient) -> None:
    """The storage service asks the database: an ID that is no ready package of the tenant's
    gets no session. And each of the three must name a package."""
    identity = f"{env.service}.probe"
    with pytest.raises(TssRequestError) as raised:
        tss.resolve(env.tenant_a, StorageAccess.CASE_TEXT_READ, identity, package_id=uuid.uuid4())
    assert (raised.value.status, raised.value.code) == (409, "package_not_ready")
    for access in PACKAGE_RECORD_ACCESS:
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(env.tenant_a, access, identity)
        assert (raised.value.status, raised.value.code) == (400, "package_mismatch")


# --- The two sessions that remove such a record when its period is over --------------------------


@pytest.mark.parametrize(
    ("access", "writes", "key", "others"),
    [
        (
            StorageAccess.CASE_COMMENTARY_REMOVE,
            StorageAccess.CASE_COMMENTARY,
            keys.isolation_fixture_commentary_key(),
            keys.isolation_fixture_summary_key(),
        ),
        (
            StorageAccess.CASE_SUMMARY_REMOVE,
            StorageAccess.CASE_SUMMARY,
            keys.isolation_fixture_summary_key(),
            keys.isolation_fixture_commentary_key(),
        ),
    ],
    ids=["case_commentary_remove", "case_summary_remove"],
)
def test_a_packages_record_is_removed_by_a_session_of_its_own_kind_and_seen_gone(
    env: Env,
    package: Package,
    tenant_id: uuid.UUID,
    access: StorageAccess,
    writes: StorageAccess,
    key: str,
    others: str,
) -> None:
    """The object is written by the kind of session that writes it, then removed and looked
    for by the one that removes: a delete and a listing under one prefix, and nothing else."""
    reserved = keys.RESERVED_DOCUMENT_ID
    context = package(tenant_id, access, reserved)
    cases = context.cases_bucket
    writer = s3(package(tenant_id, writes, reserved))
    allowed(lambda: writer.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY), "the write")
    api = s3(context)
    assert allowed(lambda: listed(api, cases, key), "the listing of its record") == [key]

    refused(lambda: api.get_object(Bucket=cases, Key=key), "reads the record")
    refused(lambda: api.put_object(Bucket=cases, Key=key, Body=FIXTURE_BODY), "writes it")
    for name, elsewhere in (
        ("the other kind of record", others),
        ("another package's record", key.replace(str(reserved), str(uuid.uuid4()), 1)),
        ("what was read", keys.isolation_fixture_cases_text_key()),
        ("an uploaded file", keys.isolation_fixture_cases_key()),
    ):
        refused(partial(api.delete_object, Bucket=cases, Key=elsewhere), f"removes {name}")
        refused(
            partial(api.list_objects_v2, Bucket=cases, Prefix=elsewhere, MaxKeys=1),
            f"lists {name}",
        )
    refused(lambda: api.list_objects_v2(Bucket=cases, MaxKeys=1), "lists the bucket")
    archived = keys.isolation_fixture_inbox_key()
    refused(lambda: api.delete_object(Bucket=context.bucket, Key=archived), "the archive bucket")

    allowed(lambda: api.delete_object(Bucket=cases, Key=key), "the removal")
    assert allowed(lambda: listed(api, cases, key), "the listing after the removal") == []


@pytest.mark.parametrize("access", PACKAGE_RECORD_REMOVAL, ids=lambda access: str(access.value))
def test_a_removal_session_is_refused_the_other_tenants_cases_bucket(
    env: Env, package: Package, tenant_id: uuid.UUID, access: StorageAccess
) -> None:
    api = s3(package(tenant_id, access, keys.RESERVED_DOCUMENT_ID))
    theirs = naming.cases_bucket_name(env.name_prefix, other_of(env, tenant_id))
    for key in (keys.isolation_fixture_commentary_key(), keys.isolation_fixture_summary_key()):
        refused(partial(api.delete_object, Bucket=theirs, Key=key), "removes")
        refused(partial(api.list_objects_v2, Bucket=theirs, Prefix=key, MaxKeys=1), "lists")


# --- Who may queue a package's read ---------------------------------------------------------------


def test_a_role_that_is_no_named_sender_cannot_queue_a_job(env: Env) -> None:
    """Four roles may send to the ingest queue: the API, the scan function, the sweeper and,
    since 2026-12-28 (owner), the function that records a package's scan verdicts. This
    Lambda's role is none of them, on the same network path. One send must be refused.

    That the queue's policy and the endpoint's name exactly those four is held by their own
    unit tests. What would be sent, if the refusal ever failed, is a body the starter drops as
    malformed: it starts nothing."""
    queue = os.environ["INGEST_QUEUE_URL"]
    assert queue, "the stack gave the runner no ingest queue to try"
    sqs: Any = boto3.client("sqs", region_name=env.region, config=CLIENT_CONFIG)
    assert_denied(lambda: sqs.send_message(QueueUrl=queue, MessageBody="isolation-probe: no job"))
