"""What every pipeline function needs: the database, tenant storage, the ingest queue.

- **Database.** Every function signs in as `app_tenant` (section 7). A tenant's work runs in
  `tenant_tx`, which sets `app.tenant_id` first, so row-level security shows that tenant and
  nothing else. Only the two lookups in schema `pipeline` (migration 0008) run before a
  tenant is known (`lookup_tx`), and they answer with tenant IDs only.
- **Storage.** A PIPELINE context from the TSS for one tenant, and `Objects`, the only S3
  calls the pipeline makes: by key (built through the context) and by version. There is no
  listing call here at all: the pipeline works from database rows and scan events.
- **Queue.** Ingest jobs, one per eligible PDF, sent after the transaction that made them
  eligible has committed.

Each part sits behind a protocol, so the handlers' tests use a real PostgreSQL with fake
storage and a fake queue.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import Connection, Engine, text

from assay_schemas.pipeline import IngestJob, PackageReadJob
from assay_tss.client import TssClient
from assay_tss.models import StorageAccess, StorageContext, source_identity

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_sqs import SQSClient

DB_USER = "app_tenant"  # assay_db.roles.APP_TENANT
AWS_CONFIG = Config(
    connect_timeout=5, read_timeout=60, retries={"max_attempts": 5, "mode": "adaptive"}
)
SQS_BATCH = 10
CHUNK = 1024 * 1024
# S3 refuses a missing key with 403, not 404, to a caller that may not list the bucket.
MISSING = frozenset({"404", "NoSuchKey", "NotFound", "403", "AccessDenied"})


# --- Log fields ---------------------------------------------------------------------------

# The key a log line names its tenant under, where a function's own log shows it. **A
# Lambda function's JSON log format leaves out a field named `tenant_id`**: the runtime
# client keeps that name for itself (`_RESERVED_FIELDS` in its log formatter; seen in
# dev on 2026-12-22, when the sweeper's first counts came with no tenant, and true of
# every pipeline function's lines since they were written).
TENANT_KEY = "tenant"


def tenant_fields(tenant_id: uuid.UUID, **more: Any) -> dict[str, Any]:
    """A log line's fields that name a tenant: under `tenant_id`, as the record has always
    had it, and under `TENANT_KEY`, which is the one a function's log shows (owner,
    2026-12-22). An ID and nothing else of the tenant."""
    return {"tenant_id": str(tenant_id), TENANT_KEY: str(tenant_id), **more}


# --- Database ---------------------------------------------------------------------------


@contextmanager
def tenant_tx(engine: Engine, tenant_id: uuid.UUID) -> Iterator[Connection]:
    """One transaction as app_tenant, scoped to `tenant_id`. Commits on success."""
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_catalog.set_config('app.tenant_id', :tenant_id, true)"),
            {"tenant_id": str(tenant_id)},
        )
        yield conn


@contextmanager
def lookup_tx(engine: Engine) -> Iterator[Connection]:
    """A read-only transaction with no tenant: only the `pipeline` lookups answer in it."""
    with engine.begin() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        yield conn


# --- Storage ----------------------------------------------------------------------------


@dataclass(frozen=True)
class ObjectInfo:
    size_bytes: int
    version_id: str | None
    # Base64 SHA-256 as S3 stores it (the upload link signs it), if the object has one.
    checksum_sha256: str | None


class Objects(Protocol):
    """One tenant's bucket, by key and version. No listing."""

    def head(self, key: str, version_id: str | None = None) -> ObjectInfo | None: ...

    def read(self, key: str, version_id: str, max_bytes: int) -> bytes: ...

    def download(self, key: str, version_id: str, path: Path) -> str: ...

    def copy(
        self, *, source_key: str, source_version: str, target_key: str, content_type: str
    ) -> str | None: ...

    def delete(self, key: str) -> None: ...

    def upload(self, key: str, path: Path, content_type: str) -> str | None: ...


class Vectors(Protocol):
    """One tenant's vector index, written to and nothing else: no reading, no querying, no
    listing and no deleting (stage 4; the worker's session may do none of them)."""

    def put(self, entries: Sequence[Mapping[str, Any]]) -> None: ...


@dataclass(frozen=True)
class TenantStorage:
    """A PIPELINE context (for its key builders) and the objects it reaches."""

    context: StorageContext
    objects: Objects
    # The tenant's vector index, for the worker task's `embed` step alone (stage 4b). None
    # everywhere else: no Lambda writes a vector.
    vectors: Vectors | None = None


class StorageSource(Protocol):
    def pipeline(self, tenant_id: uuid.UUID, service: str, job: str) -> TenantStorage: ...


class S3Objects:
    def __init__(self, ctx: StorageContext) -> None:
        # WORKER: the worker task's context, for one document's keys (build step 6, second
        # half). It may read and copy by key and version, and write its document's text
        # object; it can neither head a key it was not given nor delete anything.
        if ctx.access not in (StorageAccess.PIPELINE, StorageAccess.WORKER):
            raise ValueError("the pipeline works with PIPELINE and WORKER contexts only")
        self._bucket = ctx.bucket
        self._s3: S3Client = ctx.session().client("s3", region_name=ctx.region, config=AWS_CONFIG)

    def head(self, key: str, version_id: str | None = None) -> ObjectInfo | None:
        args: dict[str, Any] = {"Bucket": self._bucket, "Key": key, "ChecksumMode": "ENABLED"}
        if version_id is not None:
            args["VersionId"] = version_id
        try:
            head = self._s3.head_object(**args)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in MISSING:
                return None
            raise
        return ObjectInfo(
            size_bytes=int(head["ContentLength"]),
            version_id=head.get("VersionId"),
            checksum_sha256=head.get("ChecksumSHA256"),
        )

    def read(self, key: str, version_id: str, max_bytes: int) -> bytes:
        """At most `max_bytes` + 1 bytes, so the caller can tell a file is too large."""
        response = self._s3.get_object(
            Bucket=self._bucket, Key=key, VersionId=version_id, Range=f"bytes=0-{max_bytes}"
        )
        data: bytes = response["Body"].read(max_bytes + 1)
        return data

    def download(self, key: str, version_id: str, path: Path) -> str:
        """Write that exact version to `path`; return its hex SHA-256."""
        response = self._s3.get_object(Bucket=self._bucket, Key=key, VersionId=version_id)
        digest = hashlib.sha256()
        with path.open("wb") as out:
            for chunk in response["Body"].iter_chunks(CHUNK):
                digest.update(chunk)
                out.write(chunk)
        return digest.hexdigest()

    def copy(
        self, *, source_key: str, source_version: str, target_key: str, content_type: str
    ) -> str | None:
        """Copy one version, with no tags. Returns the new object's version ID.

        GuardDuty tags every object it scans, and a copy takes the source's tags by default
        (`TaggingDirective` COPY). Copying them needs object-tagging permissions that no
        tenant session has (`s3:GetObjectVersionTagging`, `s3:PutObjectTagging`), so S3
        refused every copy of a scanned upload (build step 6, first browser upload,
        2026-11-24). REPLACE with no tag set reads no tags and writes none. The scan
        result is kept in the database, not in a tag.
        """
        response = self._s3.copy_object(
            Bucket=self._bucket,
            Key=target_key,
            CopySource={"Bucket": self._bucket, "Key": source_key, "VersionId": source_version},
            ContentType=content_type,
            MetadataDirective="REPLACE",
            TaggingDirective="REPLACE",
            ChecksumAlgorithm="SHA256",
        )
        return response.get("VersionId")

    def delete(self, key: str) -> None:
        """A delete marker only: the role never deletes a version (Object Lock keeps it)."""
        self._s3.delete_object(Bucket=self._bucket, Key=key)

    def upload(self, key: str, path: Path, content_type: str) -> str | None:
        """Write a file as a new version of `key`, with no tags; return its version ID.

        One PUT, read from the file as it goes. The bucket's own default encrypts it with
        the tenant's key: nothing here names a key. Used for what the pipeline derives from
        a document (its text), never for an upload or an original.
        """
        with path.open("rb") as body:
            response = self._s3.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentType=content_type,
                ChecksumAlgorithm="SHA256",
            )
        return response.get("VersionId")


class S3Vectors:
    """`PutVectors` on the tenant's index, with the credentials the TSS issued for one
    document's attempt (a WORKER context). The session's policy allows that one action of
    S3 Vectors, on that one index (P4): S3 Vectors has no permission narrower than an index,
    so which document a vector belongs to is held by its key, which is built only through
    the context, and by the document's `chunks` rows.

    The index and the vector bucket are the context's own; nothing here names either."""

    def __init__(self, ctx: StorageContext) -> None:
        if ctx.access is not StorageAccess.WORKER:
            raise ValueError("only the worker task writes vectors")
        self._bucket = ctx.vector_bucket
        self._index = ctx.vector_index
        self._client: Any = ctx.session().client(
            "s3vectors", region_name=ctx.region, config=AWS_CONFIG
        )

    def put(self, entries: Sequence[Mapping[str, Any]]) -> None:
        self._client.put_vectors(
            vectorBucketName=self._bucket, indexName=self._index, vectors=list(entries)
        )


# The most keys one `DeleteVectors` request takes (AWS: 1 to 500 explicit keys).
DELETE_VECTORS_BATCH = 500


class VectorRemover(Protocol):
    def delete(self, keys: Sequence[str]) -> None: ...


class S3VectorRemover:
    """`DeleteVectors` on the tenant's index, by explicit keys, with a `VECTOR_CLEANUP`
    context (owner, 2026-12-21): the sweeper's, and nothing else's. The session's policy
    allows that one action of S3 Vectors on that one index. Removing a key that is not there
    is no error, so the same removal may be made twice.

    The index and the vector bucket are the context's own; nothing here names either, and
    nothing here lists a vector."""

    def __init__(self, ctx: StorageContext) -> None:
        if ctx.access is not StorageAccess.VECTOR_CLEANUP:
            raise ValueError("vectors are removed with a VECTOR_CLEANUP context only")
        self._bucket = ctx.vector_bucket
        self._index = ctx.vector_index
        self._client: Any = ctx.session().client(
            "s3vectors", region_name=ctx.region, config=AWS_CONFIG
        )

    def delete(self, keys: Sequence[str]) -> None:
        for start in range(0, len(keys), DELETE_VECTORS_BATCH):
            self._client.delete_vectors(
                vectorBucketName=self._bucket,
                indexName=self._index,
                keys=list(keys[start : start + DELETE_VECTORS_BATCH]),
            )


class VectorCleanupSource(Protocol):
    def vector_cleanup(self, tenant_id: uuid.UUID, service: str, job: str) -> VectorRemover: ...


class TssStorageSource:
    def __init__(self, endpoint_url: str, *, region: str) -> None:
        self._client = TssClient(endpoint_url, region=region)

    def vector_cleanup(self, tenant_id: uuid.UUID, service: str, job: str) -> VectorRemover:
        """A remover for this tenant's index. Only the sweeper may ask for the access."""
        ctx = self._client.resolve(
            tenant_id, StorageAccess.VECTOR_CLEANUP, source_identity(service, job)
        )
        return S3VectorRemover(ctx)

    def pipeline(self, tenant_id: uuid.UUID, service: str, job: str) -> TenantStorage:
        ctx = self._client.resolve(tenant_id, StorageAccess.PIPELINE, source_identity(service, job))
        return TenantStorage(context=ctx, objects=S3Objects(ctx))


# --- Queue ------------------------------------------------------------------------------


class IngestQueue(Protocol):
    def send(self, jobs: Sequence[IngestJob]) -> None: ...


class PackageReadQueue(Protocol):
    """The same queue, for a ready draft package whose read is due: sent by the sweeper, and by
    the cases function for a package its verdict has just made ready."""

    def send_reads(self, jobs: Sequence[PackageReadJob]) -> None: ...


class SqsIngestQueue:
    def __init__(self, queue_url: str, *, region: str) -> None:
        self._url = queue_url
        self._client: SQSClient = boto3.client("sqs", region_name=region, config=AWS_CONFIG)

    def send(self, jobs: Sequence[IngestJob]) -> None:
        self._send(jobs)

    def send_reads(self, jobs: Sequence[PackageReadJob]) -> None:
        self._send(jobs)

    def _send(self, jobs: Sequence[IngestJob | PackageReadJob]) -> None:
        for start in range(0, len(jobs), SQS_BATCH):
            chunk = jobs[start : start + SQS_BATCH]
            response = self._client.send_message_batch(
                QueueUrl=self._url,
                Entries=[
                    {"Id": str(i), "MessageBody": job.model_dump_json()}
                    for i, job in enumerate(chunk)
                ],
            )
            if response.get("Failed"):
                raise RuntimeError(f"{len(response['Failed'])} ingest jobs were not queued")


def jobs_for(tenant_id: uuid.UUID, document_ids: Sequence[uuid.UUID]) -> list[IngestJob]:
    return [IngestJob(tenant_id=tenant_id, document_id=d) for d in document_ids]


# --- Security notices -------------------------------------------------------------------


class Notices(Protocol):
    """The security-notice topic (owner decision 4, second half): apart from the alarms."""

    def publish(self, *, subject: str, message: str) -> None: ...


class SnsNotices:
    def __init__(self, topic_arn: str, *, region: str) -> None:
        self._arn = topic_arn
        self._client: Any = boto3.client("sns", region_name=region, config=AWS_CONFIG)

    def publish(self, *, subject: str, message: str) -> None:
        self._client.publish(TopicArn=self._arn, Subject=subject, Message=message)


# --- Settings ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    region: str
    name_prefix: str
    tss_endpoint_url: str
    ingest_queue_url: str
    state_machine_arn: str | None = None
    security_topic_arn: str | None = None
    # The state machine that reads a ready draft package (the starter only).
    package_state_machine_arn: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        return cls(
            region=env["AWS_REGION"],
            name_prefix=env["NAME_PREFIX"],
            tss_endpoint_url=env.get("TSS_ENDPOINT_URL", ""),
            ingest_queue_url=env.get("INGEST_QUEUE_URL", ""),
            state_machine_arn=env.get("STATE_MACHINE_ARN") or None,
            security_topic_arn=env.get("SECURITY_TOPIC_ARN") or None,
            package_state_machine_arn=env.get("PACKAGE_STATE_MACHINE_ARN") or None,
        )


def app_tenant_engine() -> Engine:
    from assay_db.connect import DbTarget, iam_engine

    return iam_engine(DbTarget.from_env(), DB_USER, application_name="assay-pipeline", pool_size=1)
