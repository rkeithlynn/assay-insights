"""The worker probe's fixture: documents, objects and grants in the two test tenants.

The worker task's probe (`assay_workers.worker.probe`, run by `scripts/run_isolation.py` as
the worker's own role) needs documents to be granted and refused. This Lambda prepares them,
because only it signs in as `app_tenant` and holds pipeline storage contexts for the test
tenants:

- three fixture documents with fixed IDs (derived from the tenant ID, so every run reuses
  them): two in tenant A, one in tenant B. Each has a `documents` row (`processing` during a
  run, `discarded` after it, so it shows in no history view by default), one clean PDF row
  in `batch_files`, and a `start` event, so the sweeper never queues it and the pipeline
  never starts an execution for it;
- one small object at each document's `originals/` key and (stage 2) at its
  `derived/text/` key, written once with the tenant's pipeline credentials and kept by Object
  Lock. A refused read proves something only for an object that exists;
- for the probe's own document, a companion file's upload (owner, 2026-11-27): a clean
  `batch_files` row of kind `companion`, and one small object at its inbox key. The grant's
  row lists that key, and the worker's credentials must be refused it: the task reads its
  PDF, never its companion file. The row is committed before the object is written, so
  GuardDuty's scan result for the object finds a file that already has its result, and the
  scan function ignores it at INFO ("a later version is never used"): no alarm;
- text results for the lookup of an earlier attempt's text version (stage 3b;
  `pipeline.worker_text_version()`). **The second document of tenant A is at its second
  attempt**, and has a text result of its first attempt whose version is the real S3 version
  of its text fixture object: that is the one answer the lookup may give a session bound to
  it. Everything else is there to be refused: a text result of its attempt in progress and
  one of a later attempt, a text result of the probe's own document (at its first attempt,
  so it has no earlier one), and one of tenant B's document. Each carries a version of its
  own, so an answer says whose it is;
- grants in every state, made as the pipeline's `claim` step makes them: a live one for the
  first document of tenant A (the probe's own), an ended one and then a live one for the
  second (the live one is ended mid-run, on request), and an expired one for tenant B's.

- **two draft packages of tenant A, new on every run** (owner, 2026-12-27; the positive
  control for a package's read): each `ready`, with one clean file, one small object under
  its own prefix of the tenant's cases bucket, and a live grant. The worker reads the first
  and must be refused the second. A package that ended can never be ready again, so these
  cannot be the same two each time. The rows, the file's verdict and the grant are written
  in one transaction before the object is: GuardDuty's result for the object finds a file
  that has its verdict and changes nothing, and a package with a live grant is never
  queued for a read. `cleanup` withdraws them, and the sweeper removes their files as it
  removes any withdrawn package's.

The tokens go back to `scripts/run_isolation.py`, which passes them to the probe task. They
are grants on test documents only, and `cleanup` ends them.

Unlike the reserved document ID, these documents do have rows. They are never processed all
the same: nothing queues them, and their PDF row names an inbox object that does not exist.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import uuid
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from botocore.exceptions import ClientError
from sqlalchemy import Connection, Engine, text

from assay_db import grants, package_grants, packages
from assay_db.connect import DbTarget, iam_engine
from assay_tss import keys
from assay_tss.client import TssClient, TssRequestError
from assay_tss.models import StorageAccess, StorageContext, source_identity

DB_USER = "app_tenant"  # assay_db.roles.APP_TENANT
NAMESPACE = uuid.UUID("6f1d2c3e-7a4b-4c5d-9e8f-0a1b2c3d4e5f")
FILE_NAME = "isolation-worker-fixture.pdf"
BODY = b"isolation-test-fixture: the worker probe's document, never processed\n"
MISSING_CODES = frozenset({"404", "NoSuchKey", "NotFound", "403", "AccessDenied"})
# No real cap applies to the fixture's own claims.
NO_CAP = 1000
GRANT_TTL = dt.timedelta(minutes=30)


def batch_id(tenant_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:batch")


def document_id(tenant_id: uuid.UUID, number: int) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:document-{number}")


def companion_file_id(tenant_id: uuid.UUID) -> uuid.UUID:
    """The companion upload of the tenant's first fixture document (the probe's own)."""
    return uuid.uuid5(NAMESPACE, f"{tenant_id}:companion-1")


def _tenant(conn: Connection, tenant_id: uuid.UUID) -> None:
    conn.execute(
        text("SELECT pg_catalog.set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )


def ensure_document(
    conn: Connection, tenant_id: uuid.UUID, number: int, *, attempt: int = 1
) -> uuid.UUID:
    """The fixture document's rows, `processing` at `attempt`, with a `start` event."""
    batch, document = batch_id(tenant_id), document_id(tenant_id, number)
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
    conn.execute(
        text(
            "INSERT INTO assay.batches (id, tenant_id, name, status, opened_by, closed_at) "
            "VALUES (:id, :tenant, 'Isolation tests: worker fixture', 'closed', :user, now()) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"id": batch, "tenant": tenant_id, "user": user},
    )
    conn.execute(
        text(
            "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
            "status, queued_at, attempt) VALUES (:id, :tenant, :batch, :user, :name, "
            "'processing', now(), :attempt) "
            "ON CONFLICT (id) DO UPDATE SET status = 'processing', attempt = :attempt, "
            "error_code = NULL, completed_at = NULL, queued_at = now()"
        ),
        {
            "id": document,
            "tenant": tenant_id,
            "batch": batch,
            "user": user,
            "name": FILE_NAME,
            "attempt": attempt,
        },
    )
    conn.execute(
        text(
            "INSERT INTO assay.batch_files (id, tenant_id, batch_id, kind, file_name, "
            "base_name, size_bytes, sha256, s3_key, content_type, status, version_id, "
            "document_id, registered_by) VALUES (:id, :tenant, :batch, 'pdf', :name, :base, "
            ":size, :sha, :key, 'application/pdf', 'clean', 'isolation-fixture', :id, :user) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": document,
            "tenant": tenant_id,
            "batch": batch,
            "user": user,
            "name": FILE_NAME,
            "base": f"isolation-worker-fixture-{number}",
            "size": len(BODY),
            "sha": "0" * 64,
            "key": f"inbox/{batch}/{document}",
        },
    )
    # With a `start` event of its current attempt the sweeper never queues it and the starter
    # never starts it (a document counts as started only if its current attempt has one).
    conn.execute(
        text(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, attempt) "
            "SELECT :tenant, :id, 'start', 'started', :attempt WHERE NOT EXISTS ("
            "SELECT 1 FROM assay.document_events WHERE document_id = :id AND step = 'start' "
            "AND attempt = :attempt)"
        ),
        {"tenant": tenant_id, "id": document, "attempt": attempt},
    )
    return document


COMPANION_NAME = "isolation-worker-fixture.json"
COMPANION_BODY = (
    b'{"isolation_test_fixture": "the worker probe must be refused this; it is no '
    b"document's companion file\"}\n"
)


def ensure_companion_upload(conn: Connection, tenant_id: uuid.UUID) -> uuid.UUID:
    """A clean companion upload of the tenant's first fixture document: the row only.

    `pipeline.worker_grant` lists every clean inbox file of a document, so the grant's row
    now lists two keys, the PDF's and this one. The TSS must give the worker the PDF's only.
    """
    batch, document = batch_id(tenant_id), document_id(tenant_id, 1)
    file = companion_file_id(tenant_id)
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
    conn.execute(
        text(
            "INSERT INTO assay.batch_files (id, tenant_id, batch_id, kind, file_name, "
            "base_name, size_bytes, sha256, s3_key, content_type, status, version_id, "
            "document_id, registered_by) VALUES (:id, :tenant, :batch, 'companion', :name, "
            ":base, :size, :sha, :key, 'application/json', 'clean', 'isolation-fixture', "
            ":document, :user) ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": file,
            "tenant": tenant_id,
            "batch": batch,
            "user": user,
            "name": COMPANION_NAME,
            "base": "isolation-worker-fixture-1",
            "size": len(COMPANION_BODY),
            "sha": hashlib.sha256(COMPANION_BODY).hexdigest(),
            "key": keys.inbox_key(batch, file),
            "document": document,
        },
    )
    return file


def ensure_upload_object(context: StorageContext, batch: uuid.UUID, file: uuid.UUID) -> None:
    """One small object at the companion upload's inbox key, written once. Its row exists
    already (`ensure_companion_upload`, committed), so its scan result raises no alarm."""
    api: Any = context.session().client("s3", region_name=context.region)
    key = context.inbox_key(batch, file)
    try:
        api.head_object(Bucket=context.bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in MISSING_CODES:
            raise
        api.put_object(
            Bucket=context.bucket, Key=key, Body=COMPANION_BODY, ContentType="application/json"
        )


def ensure_object(context: StorageContext, document: uuid.UUID) -> None:
    """One small object at the document's `originals/` key, written once."""
    api: Any = context.session().client("s3", region_name=context.region)
    key = context.original_key(document)
    try:
        api.head_object(Bucket=context.bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in MISSING_CODES:
            raise
        api.put_object(Bucket=context.bucket, Key=key, Body=BODY, ContentType="application/pdf")


TEXT_BODY = (
    b'{"isolation_test_fixture": "the worker probe reads this; it is no document\'s text"}\n'
)


def ensure_text_object(context: StorageContext, document: uuid.UUID) -> None:
    """One small object at the document's `derived/text/` key, written once (stage 2): the
    probe reads its own document's and must be refused every other's."""
    api: Any = context.session().client("s3", region_name=context.region)
    key = context.text_key(document)
    try:
        api.head_object(Bucket=context.bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in MISSING_CODES:
            raise
        api.put_object(
            Bucket=context.bucket, Key=key, Body=TEXT_BODY, ContentType="application/json"
        )


def ensure_objects(context: StorageContext, document: uuid.UUID) -> None:
    ensure_object(context, document)
    ensure_text_object(context, document)


def text_object_version(context: StorageContext, document: uuid.UUID) -> str:
    """The S3 version ID of the document's text fixture object (written once, so the same on
    every run)."""
    api: Any = context.session().client("s3", region_name=context.region)
    head = api.head_object(Bucket=context.bucket, Key=context.text_key(document))
    version = head.get("VersionId")
    if not isinstance(version, str) or not version:
        raise RuntimeError("the text fixture object has no version ID")
    return version


# The sibling's attempt, and the versions of the text results that the lookup must never
# answer with. Fixed words: none is a real object's version.
SIBLING_ATTEMPT = 2
IN_PROGRESS_TEXT_VERSION = "isolation-fixture-attempt-in-progress"
LATER_TEXT_VERSION = "isolation-fixture-later-attempt"
OWN_TEXT_VERSION = "isolation-fixture-probe-own-document"
OTHER_TENANT_TEXT_VERSION = "isolation-fixture-other-tenant"


def ensure_text_result(
    conn: Connection, tenant_id: uuid.UUID, document: uuid.UUID, attempt: int, version: str
) -> None:
    """One passed text step of `attempt`, with its version in the event's own column
    (migration 0015). Written once; the version is set again on every run."""
    values = {"tenant": tenant_id, "id": document, "attempt": attempt, "version": version}
    changed = conn.execute(
        text(
            "UPDATE assay.document_events SET text_version_id = :version "
            "WHERE document_id = :id AND step = 'text' AND status = 'continue' "
            "AND attempt = :attempt"
        ),
        values,
    )
    if changed.rowcount:
        return
    conn.execute(
        text(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, "
            "attempt, text_version_id) VALUES (:tenant, :id, 'text', 'continue', "
            "CAST('{\"isolation_fixture\": true}' AS jsonb), :attempt, :version)"
        ),
        values,
    )


def _claim(
    conn: Connection, tenant_id: uuid.UUID, document: uuid.UUID, *, attempt: int = 1
) -> dict[str, Any]:
    token = grants.claim(
        conn,
        tenant_id=tenant_id,
        document_id=document,
        attempt=attempt,
        max_per_tenant=NO_CAP,
        ttl=GRANT_TTL,
    )
    assert token is not None  # nosec B101  (no cap applies)
    return {"document_id": str(document), "attempt": attempt, "token": token}


# A fixture package's one file. The same words every time, so its SHA-256 says which
# packages are the fixture's: also one that a run left behind.
PACKAGE_BODY = (
    b"isolation-test-fixture: the worker probe's draft package, never read by a pipeline\n"
)
PACKAGE_SHA256 = hashlib.sha256(PACKAGE_BODY).hexdigest()
PACKAGE_SCAN_RESULT = "ISOLATION_FIXTURE"
# How the text object that the probe writes begins (`assay_workers.worker.probe`; this
# image does not hold it).
PACKAGE_TEXT_BEGINS = b'{"isolation_test_fixture"'


def ensure_package(conn: Connection, tenant_id: uuid.UUID) -> dict[str, Any]:
    """A new ready package of one clean file, with a live grant: the rows only. All in the
    caller's transaction, so nothing ever sees it ready and without its grant."""
    user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
    package_id = uuid.uuid4()
    now = dt.datetime.now(dt.UTC)
    made = packages.create(
        conn,
        tenant_id=tenant_id,
        user_id=user,
        package_id=package_id,
        files=[packages.NewFile("other", packages.PDF, len(PACKAGE_BODY), PACKAGE_SHA256)],
        key_for=lambda file_id: keys.cases_upload_key(package_id, file_id),
        now=now,
    )
    package = packages.lock(conn, package_id)
    [file] = packages.files_of(conn, package_id)
    assert package is not None  # nosec B101  (made above)
    verdict = packages.record_verdict(
        conn,
        package,
        file,
        status=packages.CLEAN,
        scan_result=PACKAGE_SCAN_RESULT,
        now=now,
    )
    if verdict.package_status != packages.READY:
        raise RuntimeError("the fixture package is not ready")
    token = package_grants.claim(
        conn,
        tenant_id=tenant_id,
        package_id=package_id,
        max_per_tenant=NO_CAP,
        ttl=GRANT_TTL,
    )
    assert token is not None  # nosec B101  (no cap applies)
    return {
        "package_id": str(package_id),
        "file_id": str(made.files[0].file_id),
        "token": token,
    }


def write_package_file(context: StorageContext, package: uuid.UUID, file: uuid.UUID) -> None:
    """The fixture package's one object, with a session that writes under its prefix only."""
    api: Any = context.session().client("s3", region_name=context.region)
    api.put_object(
        Bucket=context.cases_bucket,
        Key=keys.cases_upload_key(package, file),
        Body=PACKAGE_BODY,
        ContentType="application/pdf",
    )


def read_package_text(context: StorageContext, package: uuid.UUID) -> bytes:
    api: Any = context.session().client("s3", region_name=context.region)
    found = api.get_object(Bucket=context.cases_bucket, Key=keys.cases_text_key(package))
    return bytes(found["Body"].read(1024))


def package_text(
    tss: TssClient,
    service: str,
    tenant_id: uuid.UUID,
    package: uuid.UUID,
    *,
    read: Callable[[StorageContext, uuid.UUID], bytes] = read_package_text,
) -> str:
    """What the session that reads a package's text back gets of the object the worker just
    wrote: `allowed`, `another_object`, or the kind of error. The positive control for that
    session (`case_text_read`): it is issued for a ready package only, so this is asked
    before the package is withdrawn."""
    try:
        context = tss.resolve(
            tenant_id,
            StorageAccess.CASE_TEXT_READ,
            source_identity(service, "worker-fixture"),
            package_id=package,
        )
        found = read(context, package)
    except TssRequestError as exc:
        return f"error:{exc.status}:{exc.code}"
    except ClientError as exc:
        return f"error:{exc.response.get('Error', {}).get('Code', '')}"
    return "allowed" if found.startswith(PACKAGE_TEXT_BEGINS) else "another_object"


# S3's codes for a refusal, and for a key that is not there.
DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "403", "Forbidden"})
READ_ACTION, LIST_ACTION = "s3:GetObject", "s3:ListBucket"
ALLOWED, DENIED, READ_DENIED = "allowed", "denied", f"denied:{READ_ACTION}"


def refusal(call: Callable[[], object], *, named: bool) -> str:
    """How S3 answered a read that must be refused. `allowed`; `error:<code>` for anything
    that is no refusal, `NoSuchKey` among them: a key that is not there says nothing about
    the read. For a refusal, `denied:s3:ListBucket` when S3 refused the listing, which is
    its answer for a missing key to a caller that may not list. Otherwise `denied:s3:GetObject`
    where the reason is asked for (`named`) and given, `denied:no_reason` where it is asked
    for and not given, and `denied` where it is not asked for (a HEAD carries no words, and
    another bucket's own policy may refuse in other ones)."""
    try:
        call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        code, message = str(error.get("Code", "")), str(error.get("Message", ""))
        if code not in DENIED_CODES:
            return f"error:{code}"
        if LIST_ACTION in message:
            return f"{DENIED}:{LIST_ACTION}"
        if not named:
            return DENIED
        return READ_DENIED if READ_ACTION in message else f"{DENIED}:no_reason"
    return ALLOWED


def _s3(context: StorageContext) -> Any:
    return context.session().client("s3", region_name=context.region)


def package_text_checks(
    tss: TssClient,
    service: str,
    packages_of: Mapping[uuid.UUID, uuid.UUID],
    *,
    s3: Callable[[StorageContext], Any] = _s3,
) -> list[dict[str, str]]:
    """Who may not read what was read from a draft package, **on the objects the worker task's
    probe has just written** (owner, 2026-12-28), one in each test tenant's cases bucket
    (`packages_of`: a tenant to its fixture package). No session the isolation Lambda can
    hold writes under `text/`, so its own tests have no object to be refused there.

    First every refusal, in both tenants; then the removal, which is the positive control of
    the one kind of session that may remove such an object: it saw it, and sees it gone."""
    checks: list[dict[str, str]] = []

    def check(tenant_id: uuid.UUID, name: str, expected: str, outcome: str) -> None:
        checks.append(
            {
                "check": f"{name} (tenant {tenant_id.hex[:8]})",
                "expected": expected,
                "outcome": outcome,
            }
        )

    def session(access: StorageAccess, tenant_id: uuid.UUID, package: uuid.UUID) -> Any:
        return tss.resolve(
            tenant_id, access, source_identity(service, "worker-fixture"), package_id=package
        )

    def seen(api: Any, bucket: str, key: str) -> str:
        try:
            page = api.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=2)
        except ClientError as exc:
            return f"error:{exc.response.get('Error', {}).get('Code', '')}"
        found = [str(item["Key"]) for item in page.get("Contents", [])]
        return "there" if found == [key] else ("gone" if not found else "another_object")

    texts: dict[uuid.UUID, tuple[str, str]] = {}
    removers: dict[uuid.UUID, Any] = {}
    for tenant_id, package in packages_of.items():
        context = session(StorageAccess.CASE_TEXT_REMOVE, tenant_id, package)
        removers[tenant_id] = s3(context)
        texts[tenant_id] = (str(context.cases_bucket), keys.cases_text_key(package))

    for tenant_id, package in packages_of.items():
        bucket, key = texts[tenant_id]
        remover = removers[tenant_id]
        check(tenant_id, "the session that removes it sees it", "there", seen(remover, bucket, key))
        check(
            tenant_id,
            "the session that removes it is refused reading it",
            READ_DENIED,
            refusal(partial(remover.get_object, Bucket=bucket, Key=key), named=True),
        )
        check(
            tenant_id,
            "the session that removes it is refused its metadata",
            DENIED,
            refusal(partial(remover.head_object, Bucket=bucket, Key=key), named=False),
        )
        # The package's own commentary and summary sessions, and a session that reads the
        # text of another package (the reserved ID, which is no package's).
        for name, access, of in (
            ("a commentary's session", StorageAccess.CASE_COMMENTARY, package),
            ("a summary's session", StorageAccess.CASE_SUMMARY, package),
            (
                "a session for another package's text",
                StorageAccess.CASE_TEXT_READ,
                keys.RESERVED_DOCUMENT_ID,
            ),
        ):
            api = s3(session(access, tenant_id, of))
            check(
                tenant_id,
                f"{name} is refused reading it",
                READ_DENIED,
                refusal(partial(api.get_object, Bucket=bucket, Key=key), named=True),
            )
            for other, (their_bucket, their_key) in texts.items():
                if other != tenant_id:
                    check(
                        tenant_id,
                        f"{name} is refused the other tenant's",
                        DENIED,
                        refusal(
                            partial(api.get_object, Bucket=their_bucket, Key=their_key),
                            named=False,
                        ),
                    )

    for tenant_id in packages_of:
        bucket, key = texts[tenant_id]
        remover = removers[tenant_id]
        check(
            tenant_id,
            "the session that removes it removes it",
            ALLOWED,
            refusal(partial(remover.delete_object, Bucket=bucket, Key=key), named=False),
        )
        check(
            tenant_id,
            "the session that removes it sees it gone",
            "gone",
            seen(remover, bucket, key),
        )
    return checks


def end_packages(conn: Connection) -> int:
    """Withdraw every fixture package of the session's tenant that is still live, and end
    its grants: withdrawn first, so that none is ever ready without a grant."""
    live = [
        row.package_id
        for row in conn.execute(
            text(
                "SELECT DISTINCT f.package_id FROM assay.package_files f "
                "JOIN assay.packages p ON p.tenant_id = f.tenant_id AND p.id = f.package_id "
                "WHERE f.sha256 = :sha AND f.scan_result = :result "
                "AND p.status IN ('uploading', 'ready')"
            ),
            {"sha": PACKAGE_SHA256, "result": PACKAGE_SCAN_RESULT},
        )
    ]
    for package_id in live:
        packages.withdraw(conn, package_id, dt.datetime.now(dt.UTC))
        package_grants.end(conn, package_id=package_id)
    return len(live)


def prepare(
    engine: Engine,
    tss: TssClient,
    service: str,
    tenant_a: uuid.UUID,
    tenant_b: uuid.UUID,
    *,
    write: Callable[[StorageContext, uuid.UUID], None] = ensure_objects,
    write_upload: Callable[[StorageContext, uuid.UUID, uuid.UUID], None] = ensure_upload_object,
    version_of: Callable[[StorageContext, uuid.UUID], str] = text_object_version,
    write_package: Callable[[StorageContext, uuid.UUID, uuid.UUID], None] = write_package_file,
) -> dict[str, Any]:
    """Documents, objects, text results and grants; returns the probe's cases."""
    with engine.begin() as conn:
        _tenant(conn, tenant_a)
        own_document = ensure_document(conn, tenant_a, 1)
        companion = ensure_companion_upload(conn, tenant_a)
        # At its second attempt: the one fixture document that has an earlier attempt.
        sibling = ensure_document(conn, tenant_a, 2, attempt=SIBLING_ATTEMPT)
        own = _claim(conn, tenant_a, own_document)
        ended = _claim(conn, tenant_a, sibling, attempt=SIBLING_ATTEMPT)
        grants.end(conn, document_id=sibling)
        to_end = _claim(conn, tenant_a, sibling, attempt=SIBLING_ATTEMPT)
    with engine.begin() as conn:
        _tenant(conn, tenant_b)
        other = ensure_document(conn, tenant_b, 1)
        expired = _claim(conn, tenant_b, other)
        conn.execute(
            text(
                "UPDATE assay.worker_grants SET expires_at = now() - interval '1 second' "
                "WHERE document_id = :id AND ended_at IS NULL"
            ),
            {"id": other},
        )
    identity = source_identity(service, "worker-fixture")
    versions: dict[uuid.UUID, str] = {}
    for tenant_id, documents in ((tenant_a, (own_document, sibling)), (tenant_b, (other,))):
        context = tss.resolve(tenant_id, StorageAccess.PIPELINE, identity)
        for document in documents:
            write(context, document)
            if tenant_id == tenant_a:
                versions[document] = version_of(context, document)
        if tenant_id == tenant_a:
            # After its row is committed (above): see `ensure_upload_object`.
            write_upload(context, batch_id(tenant_a), companion)
    # The text results (stage 3b), once the objects' versions are known. The sibling's
    # earlier attempt is the one answer; every other row is there to be refused.
    earlier = versions[sibling]
    with engine.begin() as conn:
        _tenant(conn, tenant_a)
        ensure_text_result(conn, tenant_a, sibling, SIBLING_ATTEMPT - 1, earlier)
        ensure_text_result(conn, tenant_a, sibling, SIBLING_ATTEMPT, IN_PROGRESS_TEXT_VERSION)
        ensure_text_result(conn, tenant_a, sibling, SIBLING_ATTEMPT + 1, LATER_TEXT_VERSION)
        ensure_text_result(conn, tenant_a, own_document, 1, OWN_TEXT_VERSION)
    with engine.begin() as conn:
        _tenant(conn, tenant_b)
        ensure_text_result(conn, tenant_b, other, 1, OTHER_TENANT_TEXT_VERSION)
    # The draft packages, last: their grants start here. Rows first, objects after.
    with engine.begin() as conn:
        _tenant(conn, tenant_a)
        drafts = [ensure_package(conn, tenant_a) for _ in range(2)]
    # And one of the other test tenant's (owner, 2026-12-28), so that what must be refused
    # there is refused on an object that exists.
    with engine.begin() as conn:
        _tenant(conn, tenant_b)
        theirs = ensure_package(conn, tenant_b)
    for tenant_id, draft in ((tenant_a, drafts[0]), (tenant_a, drafts[1]), (tenant_b, theirs)):
        package = uuid.UUID(draft["package_id"])
        context = tss.resolve(tenant_id, StorageAccess.CASE_UPLOAD, identity, package_id=package)
        write_package(context, package, uuid.UUID(draft["file_id"]))
    own_package, other_package = drafts
    return {
        "tenant_a": str(tenant_a),
        "tenant_b": str(tenant_b),
        # IDs only: the probe builds the key through its own storage context.
        "own": own
        | {
            "companion_upload": {"batch_id": str(batch_id(tenant_a)), "file_id": str(companion)},
            # The S3 version of its own text fixture object, to read it by version.
            "text_object_version": versions[own_document],
        },
        "sibling": {"document_id": str(sibling), "text_object_version": earlier},
        # Whose each text version is, so the probe can say what the lookup answered with
        # without ever naming a value.
        "text_versions": {
            "earlier_attempt": earlier,
            "attempt_in_progress": IN_PROGRESS_TEXT_VERSION,
            "later_attempt": LATER_TEXT_VERSION,
            "another_document": OWN_TEXT_VERSION,
            "another_tenant": OTHER_TENANT_TEXT_VERSION,
        },
        "other_tenant": {"document_id": str(other)},
        "ended": ended,
        "expired": expired,
        "to_end": to_end,
        "package": own_package,
        # Without its token: the probe is to be refused it, whatever it asks.
        "other_package": {k: v for k, v in other_package.items() if k != "token"},
        # With its token: the probe writes its text under that package's own grant.
        "other_tenant_package": theirs,
    }


def end_grant(engine: Engine, tenant_id: uuid.UUID, document: uuid.UUID) -> int:
    with engine.begin() as conn:
        _tenant(conn, tenant_id)
        return grants.end(conn, document_id=document)


def cleanup(engine: Engine, tenant_a: uuid.UUID, tenant_b: uuid.UUID) -> int:
    """End every fixture grant, take the fixture documents out of the history views and
    withdraw the fixture packages (the sweeper then removes their files)."""
    ended = 0
    for tenant_id in (tenant_a, tenant_b):
        with engine.begin() as conn:
            _tenant(conn, tenant_id)
            end_packages(conn)
    for tenant_id, numbers in ((tenant_a, (1, 2)), (tenant_b, (1,))):
        with engine.begin() as conn:
            _tenant(conn, tenant_id)
            for number in numbers:
                document = document_id(tenant_id, number)
                ended += grants.end(conn, document_id=document)
                conn.execute(
                    text(
                        "UPDATE assay.documents SET status = 'discarded', completed_at = now() "
                        "WHERE id = :id"
                    ),
                    {"id": document},
                )
    return ended


def handle(event: dict[str, Any]) -> dict[str, Any]:
    """The runner's `worker_fixture`, `end_worker_grant`, `package_text` and
    `worker_cleanup` actions."""
    tenant_a = uuid.UUID(str(event["tenant_a"]))
    tenant_b = uuid.UUID(str(event["tenant_b"]))
    engine = iam_engine(DbTarget.from_env(), DB_USER, application_name="assay-isolation-fixture")
    try:
        action = event["action"]
        if action == "worker_fixture":
            tss = TssClient(os.environ["TSS_ENDPOINT"], region=os.environ["AWS_REGION"])
            cases = prepare(engine, tss, os.environ["TSS_SERVICE"], tenant_a, tenant_b)
            return {"ok": True, "cases": cases}
        if action == "end_worker_grant":
            ended = end_grant(engine, tenant_a, uuid.UUID(str(event["document_id"])))
            return {"ok": ended == 1, "ended": ended}
        if action == "package_text":
            tss = TssClient(os.environ["TSS_ENDPOINT"], region=os.environ["AWS_REGION"])
            package = uuid.UUID(str(event["package_id"]))
            theirs = uuid.UUID(str(event["other_tenant_package_id"]))
            service = os.environ["TSS_SERVICE"]
            # The read back first: the checks end with each object's removal.
            outcome = package_text(tss, service, tenant_a, package)
            checks = package_text_checks(tss, service, {tenant_a: package, tenant_b: theirs})
            return {"ok": True, "outcome": outcome, "checks": checks}
        if action == "worker_cleanup":
            return {"ok": True, "ended": cleanup(engine, tenant_a, tenant_b)}
        raise ValueError("unknown action")
    finally:
        engine.dispose()
