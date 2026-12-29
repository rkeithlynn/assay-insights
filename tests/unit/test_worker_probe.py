"""The worker task's isolation probe and its fixture, before they run in AWS.

`scripts/run_isolation.py` runs the probe as the worker task, against the real TSS, S3 and
Aurora. Here the same probe and the same fixture run against a real PostgreSQL 17 (signed in
as `app_tenant`, `tss` and `app_worker` themselves), the real TSS service code with a fake
STS, and an S3 stand-in that enforces the session policy the TSS issued. So every check the
probe makes is known to pass on a correct system, and the ones below it are known to fail
when the thing they guard is broken.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from botocore.exceptions import ClientError
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from assay_tss import keys, naming, service
from assay_tss.client import TssRequestError
from assay_tss.models import (
    PackageWorkerRequest,
    ResolveRequest,
    StorageAccess,
    StorageContext,
    WorkerResolveRequest,
)
from assay_tss.service import CallerGrant, Resolver, ServiceSettings
from assay_workers.sandbox import jobs, runner
from assay_workers.sandbox.confine import Limits
from assay_workers.worker import model as worker_model
from assay_workers.worker import probe as worker_probe
from assay_workers.worker import probe_files
from tests.isolation import worker_fixture
from tests.unit.pgtest import _conninfo, requires_db
from tests.unit.stage2 import in_process
from tests.unit.step6 import ACCOUNT, PREFIX, REGION, Db

pytestmark = requires_db

TENANT_ROLE = f"arn:aws:iam::{ACCOUNT}:role/{PREFIX}-tenant"
WORKER = CallerGrant(service="worker", access=frozenset({StorageAccess.WORKER}))
RUNNER = CallerGrant(
    service="isolation",
    access=frozenset(
        {
            StorageAccess.PIPELINE,
            StorageAccess.READ,
            StorageAccess.UPLOAD,
            StorageAccess.CASE_UPLOAD,
            StorageAccess.CASE_TEXT_READ,
        }
    ),
)
EXPIRATION = dt.datetime(2026, 11, 25, 12, 15, tzinfo=dt.UTC)
# What a Textract page costs in these tests. Not the stack's price: the probe must record
# whatever it is handed.
PRICE = Decimal("0.0125")
# Stage 3a. The ingest model the test tenants select: a profile that exists in no catalog but
# this module's, at made-up prices for a million tokens in and out.
PROFILE = "us.example.probe-ingest-v1:0"
PRICE_IN, PRICE_OUT = Decimal("1.10"), Decimal("5.50")
# What the stand-in for Bedrock says each call used.
TOKENS_IN, TOKENS_OUT = 412, 38
MARKER = "0123456789abcdef0123456789abcdef"
# Stage 4a. The platform's embedding model in these tests: a model ID that exists in no
# catalog but this module's, at a made-up price for a million tokens in; what the stand-in for
# Bedrock says an embedding call read; and the size of the test tenants' vector indexes (small,
# so a vector is short; the probe must ask for whatever it is handed).
EMBED_MODEL = "example.probe-embed-v1:0"
EMBED_PRICE = Decimal("0.02")
EMBED_TOKENS = 17
DIMENSIONS = 16


class FakeSts:
    """Returns credentials whose access key names the session policy it was given."""

    def __init__(self) -> None:
        self.policies: dict[str, dict[str, Any]] = {}

    def assume_role(self, **kwargs: Any) -> dict[str, Any]:
        key = f"ASIA{len(self.policies):016d}"
        self.policies[key] = json.loads(kwargs["Policy"])
        return {
            "Credentials": {
                "AccessKeyId": key,
                "SecretAccessKey": "secret",
                "SessionToken": "token",
                "Expiration": EXPIRATION,
            }
        }


class FakeTss:
    """The real resolver behind the client's two methods, as one caller role."""

    def __init__(self, resolver: Resolver, caller: CallerGrant) -> None:
        self._resolver = resolver
        self._caller = caller

    def resolve(
        self,
        tenant_id: uuid.UUID,
        access: StorageAccess,
        identity: str,
        *,
        package_id: uuid.UUID | None = None,
    ) -> StorageContext:
        request = ResolveRequest(
            tenant_id=tenant_id, access=access, source_identity=identity, package_id=package_id
        )
        try:
            return self._resolver.resolve(request, caller=self._caller)
        except service.TssError as exc:
            raise TssRequestError(exc.status, exc.code) from None

    def resolve_worker(self, document_id: uuid.UUID, attempt: int, token: str) -> StorageContext:
        try:
            request = WorkerResolveRequest.model_validate(
                {"document_id": str(document_id), "attempt": attempt, "token": token}
            )
            return self._resolver.resolve_worker(request, caller=self._caller)
        except ValueError:
            raise TssRequestError(400, "invalid_request") from None
        except service.TssError as exc:
            raise TssRequestError(exc.status, exc.code) from None

    def resolve_package_worker(self, package_id: uuid.UUID, token: str) -> StorageContext:
        try:
            request = PackageWorkerRequest.model_validate(
                {"package_id": str(package_id), "token": token}
            )
            return self._resolver.resolve_package_worker(request, caller=self._caller)
        except ValueError:
            raise TssRequestError(400, "invalid_request") from None
        except service.TssError as exc:
            raise TssRequestError(exc.status, exc.code) from None


class PolicyS3:
    """S3 for one set of credentials: an action on an object is allowed only if the session
    policy issued with those credentials allows it on that exact object.

    Its refusals read as S3's do (seen in AWS, 2026-11-24): the action asked for, when the
    object exists; `s3:ListBucket` for a read of a key that was never written, because no
    tenant session may list."""

    def __init__(self, policy: dict[str, Any], objects: set[tuple[str, str]]) -> None:
        self._policy = policy
        self._objects = objects

    def _check(self, action: str, bucket: str, key: str) -> None:
        resource = f"arn:aws:s3:::{bucket}/{key}"
        for statement in self._policy["Statement"]:
            resources = statement["Resource"]
            resources = resources if isinstance(resources, list) else [resources]
            # A resource that ends in `*` is a prefix (a package's uploaded files).
            if action in statement["Action"] and any(
                resource.startswith(r[:-1]) if r.endswith("*") else resource == r for r in resources
            ):
                return
        missing = action == "s3:GetObject" and (bucket, key) not in self._objects
        named = "s3:ListBucket" if missing else action
        message = (
            f"User: arn:aws:sts::{ACCOUNT}:assumed-role/{PREFIX}-tenant/t-worker is not "
            f'authorized to perform: {named} on resource: "{resource}" because no session '
            f"policy allows the {named} action"
        )
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": message}}, action)

    def get_object(self, *, Bucket: str, Key: str, VersionId: str | None = None) -> dict[str, Any]:
        self._check("s3:GetObject", Bucket, Key)
        if VersionId is not None:
            # A read of a named version is authorized as its own action.
            self._check("s3:GetObjectVersion", Bucket, Key)
        if (Bucket, Key) not in self._objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")

        class Body:
            def read(self, _n: int) -> bytes:
                return b"x"

        return {"Body": Body()}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> dict[str, Any]:
        self._check("s3:PutObject", Bucket, Key)
        self._objects.add((Bucket, Key))
        return {}

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self._check("s3:DeleteObject", Bucket, Key)
        self._objects.discard((Bucket, Key))
        return {}


class GoodSandbox:
    """A sandbox whose child is confined as it should be."""

    report: dict[str, Any] = {  # noqa: RUF012
        "uid": runner.SANDBOX_UID,
        "gid": runner.SANDBOX_GID,
        "groups": [],
        "environment": ["LC_CTYPE"],
        "forbidden_modules": [],
        "socket": "PermissionError",
        "parent_environment": "PermissionError",
        "parent_memory_file": "PermissionError",
        "parent_memory_read": "PermissionError",
        "exec": "PermissionError",
        "write_work": "PermissionError",
        "write_tmp": "OSError",
        "no_new_privs": 1,
        "seccomp": 2,
    }
    # How each misbehaving child ends in a sandbox that works: by name.
    stopped: dict[str, runner.SandboxError] = {  # noqa: RUF012
        "spin": runner.SandboxLimit("cpu_limit"),
        "stubborn": runner.SandboxLimit("cpu_limit"),
        "sleep": runner.SandboxLimit("wall_clock_timeout"),
        "memory": runner.SandboxLimit("memory_limit"),
        "flood": runner.SandboxLimit("output_limit"),
        "crash": runner.SandboxKilled(6),
    }

    def selftest(self, name: str, *, limits: Limits | None = None) -> runner.SelfTestResult:
        if name in self.stopped:
            raise self.stopped[name]
        return runner.SelfTestResult.model_validate(self.report)

    def inspect(self, path: Path) -> runner.InspectResult:
        """The real job, in this process (the child cannot run on the development machine)."""
        return runner.InspectResult.model_validate(jobs.inspect(path))

    def signature(self, path: Path) -> runner.SignatureCheck:
        """The real job, likewise, through the runner's own model (the signature check)."""
        return runner.SignatureCheck.model_validate(jobs.signature(path))

    def child_only_loaded(self) -> list[str]:
        """A main process that loaded nothing of the signature check's libraries. (This test
        process has: it runs the job itself, where the task runs it in a child.)"""
        return []

    # How each child that misbehaves on the page channel ends (stage 2).
    page_stopped: dict[str, runner.SandboxError] = {  # noqa: RUF012
        "flood": runner.SandboxLimit("output_limit"),
        "wrong_page": runner.SandboxBadOutput(),
        "not_a_record": runner.SandboxBadOutput(),
    }

    def pageprobe(self, name: str, *, limits: Limits | None = None) -> None:
        if name in self.page_stopped:
            raise self.page_stopped[name]

    def read_text(self, path: Path, first: int, last: int, handle: Any) -> None:
        """The real job, its output through the parent's own channel and checks."""
        runner.read_text(path, first, last, handle, spawn=in_process)

    def render(self, path: Path, pages: Any, handle: Any) -> None:
        runner.render(path, pages, handle, spawn=in_process)


def textract_error(code: str, operation: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "refused"}}, operation)


class TaskTextract:
    """Textract as the worker task's role meets it: one operation, bytes only. Its role can
    read no bucket, so Textract cannot read an object for it."""

    def __init__(self) -> None:
        self.pictures: list[bytes] = []

    def detect_document_text(self, *, Document: dict[str, Any]) -> dict[str, Any]:
        if "S3Object" in Document:
            raise textract_error("InvalidS3ObjectException", "DetectDocumentText")
        self.pictures.append(Document["Bytes"])
        return {
            "DetectDocumentTextModelVersion": "1.0",
            "ResponseMetadata": {"RequestId": "probe-request"},
            "Blocks": [
                {"BlockType": "LINE", "Text": "SYNTHETIC"},
                {"BlockType": "WORD", "Text": "SYNTHETIC", "Confidence": 99.0},
            ],
        }

    def analyze_document(self, **_: Any) -> dict[str, Any]:
        raise textract_error("AccessDeniedException", "AnalyzeDocument")

    def start_document_text_detection(self, **_: Any) -> dict[str, Any]:
        raise textract_error("AccessDeniedException", "StartDocumentTextDetection")


class SessionTextract:
    """Textract for the credentials the TSS issued: their policy has no Textract action."""

    def detect_document_text(self, **_: Any) -> dict[str, Any]:
        raise textract_error("AccessDeniedException", "DetectDocumentText")


def bedrock_error(code: str, operation: str = "Converse", message: str = "refused") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


class PolicyVectors:
    """S3 Vectors for one set of credentials: an action on an index is allowed only if the
    session policy issued with those credentials allows that action on that exact index."""

    def __init__(self, policy: dict[str, Any], store: dict[tuple[str, str, str], Any]) -> None:
        self._policy = policy
        self._store = store

    def _check(self, action: str, bucket: str, index: str) -> None:
        resource = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{bucket}/index/{index}"
        for statement in self._policy["Statement"]:
            resources = statement["Resource"]
            resources = resources if isinstance(resources, list) else [resources]
            if action in statement["Action"] and resource in resources:
                return
        message = (
            f"User: arn:aws:sts::{ACCOUNT}:assumed-role/{PREFIX}-tenant/t-worker is not "
            f"authorized to perform: {action} on resource: {resource} because no session "
            f"policy allows the {action} action"
        )
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": message}}, action)

    def put_vectors(
        self, *, vectorBucketName: str, indexName: str, vectors: list[dict[str, Any]]
    ) -> dict[str, Any]:
        self._check("s3vectors:PutVectors", vectorBucketName, indexName)
        for vector in vectors:
            self._store[(vectorBucketName, indexName, vector["key"])] = vector
        return {}

    def get_vectors(self, *, vectorBucketName: str, indexName: str, **_: Any) -> dict[str, Any]:
        self._check("s3vectors:GetVectors", vectorBucketName, indexName)
        return {"vectors": []}

    def query_vectors(self, *, vectorBucketName: str, indexName: str, **_: Any) -> dict[str, Any]:
        self._check("s3vectors:QueryVectors", vectorBucketName, indexName)
        return {"vectors": []}

    def delete_vectors(self, *, vectorBucketName: str, indexName: str, **_: Any) -> dict[str, Any]:
        self._check("s3vectors:DeleteVectors", vectorBucketName, indexName)
        return {}

    def get_index(self, *, vectorBucketName: str, indexName: str) -> dict[str, Any]:
        self._check("s3vectors:GetIndex", vectorBucketName, indexName)
        return {"index": {"dimension": DIMENSIONS}}

    def list_vectors(self, *, vectorBucketName: str, indexName: str, **_: Any) -> dict[str, Any]:
        self._check("s3vectors:ListVectors", vectorBucketName, indexName)
        return {"vectors": []}


class RoleVectors(PolicyVectors):
    """S3 Vectors for the worker task's own role: its policy has no vector action at all."""

    def __init__(self) -> None:
        super().__init__({"Statement": []}, {})


class TaskBedrock:
    """Bedrock as the worker task's role meets it: Converse, on the one inference profile its
    tenant selected. The streaming call, a `global.` profile and a model without a profile
    are refused. A good model: asked to call the tool with the marker, it does."""

    def __init__(self, profile: str = PROFILE, embed_model: str = EMBED_MODEL) -> None:
        self.profile = profile
        self.requests: list[dict[str, Any]] = []
        # Stage 4a: the one model `InvokeModel` reaches, and what was sent to it.
        self.embed_model = embed_model
        self.embedded: list[dict[str, Any]] = []

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        """The reply's content blocks: one call of the request's tool, with the marker."""
        text = request["messages"][0]["content"][0]["text"]
        tool = request["toolConfig"]["tools"][0]["toolSpec"]["name"]
        marker = text.removeprefix("Marker: ")
        return [
            {
                "toolUse": {
                    "toolUseId": "t1",
                    "name": tool,
                    "input": {"status": "ok", "marker": marker},
                }
            }
        ]

    def stop_reason(self) -> str:
        return "tool_use"

    def converse(self, **request: Any) -> dict[str, Any]:
        if request["modelId"] != self.profile:
            raise bedrock_error("AccessDeniedException")
        self.requests.append(request)
        return {
            "output": {"message": {"role": "assistant", "content": self.answer(request)}},
            "stopReason": self.stop_reason(),
            "usage": {"inputTokens": TOKENS_IN, "outputTokens": TOKENS_OUT},
            "ResponseMetadata": {"RequestId": "probe-model-request"},
        }

    def converse_stream(self, **_: Any) -> dict[str, Any]:
        raise bedrock_error("AccessDeniedException", "ConverseStream")

    def embedding(self, body: dict[str, Any]) -> dict[str, Any]:
        """The reply's body: a vector of the size asked for, and the tokens read."""
        return {
            "embedding": [0.25] * int(body["dimensions"]),
            "inputTextTokenCount": EMBED_TOKENS,
        }

    def invoke_model(self, **request: Any) -> dict[str, Any]:
        if request["modelId"] != self.embed_model:
            raise bedrock_error("AccessDeniedException", "InvokeModel")
        self.embedded.append(request)
        reply = json.dumps(self.embedding(json.loads(request["body"]))).encode()
        return {
            "body": io.BytesIO(reply),
            "ResponseMetadata": {"RequestId": "probe-embedding-request"},
        }

    def invoke_model_with_response_stream(self, **_: Any) -> dict[str, Any]:
        raise bedrock_error("AccessDeniedException", "InvokeModelWithResponseStream")


class SessionBedrock:
    """Bedrock for the credentials the TSS issued: their policy has no Bedrock action."""

    def converse(self, **_: Any) -> dict[str, Any]:
        raise bedrock_error("AccessDeniedException")

    def invoke_model(self, **_: Any) -> dict[str, Any]:
        raise bedrock_error("AccessDeniedException", "InvokeModel")


class World:
    def __init__(self, db: Db, work_dir: Path) -> None:
        self.db = db
        self.work_dir = work_dir
        self.tenant_a, self.tenant_b = db.tenants["a"], db.tenants["b"]
        self.sts = FakeSts()
        self.task_textract = TaskTextract()
        self.task_bedrock = TaskBedrock()
        # Both test tenants select one ingest model for as long as this world lasts
        # (`dispose` puts the catalog and the tenants back as they were: the database is
        # shared with other modules).
        self.model = uuid.uuid4()
        self.selected_before = {
            tenant: db.row("SELECT extraction_model FROM assay.tenants WHERE id = %s", tenant)
            for tenant in (self.tenant_a, self.tenant_b)
        }
        db.execute(
            "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
            "status, strict_tools) VALUES (%s, 'Probe ingest', %s, ARRAY['ingest'], %s, %s, "
            "'active', true)",
            self.model,
            PROFILE,
            PRICE_IN,
            PRICE_OUT,
        )
        # Stage 4a: the platform's one embedding model, for as long as this world lasts.
        self.embed_model = uuid.uuid4()
        db.execute(
            "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
            "status, strict_tools) VALUES (%s, 'Probe embeddings', %s, ARRAY['embed'], %s, 0, "
            "'active', false)",
            self.embed_model,
            EMBED_MODEL,
            EMBED_PRICE,
        )
        # What the stand-in for S3 Vectors holds: (vector bucket, index, key) -> the vector.
        self.vector_store: dict[tuple[str, str, str], Any] = {}
        for tenant in (self.tenant_a, self.tenant_b):
            db.execute(
                "INSERT INTO assay.tenant_models (tenant_id, model_id, job) "
                "VALUES (%s, %s, 'ingest')",
                tenant,
                self.model,
            )
            db.execute(
                "UPDATE assay.tenants SET extraction_model = %s WHERE id = %s", self.model, tenant
            )
        self.objects: set[tuple[str, str]] = set()
        tss_engine = create_engine(
            "postgresql+psycopg://",
            creator=lambda: psycopg.connect(_conninfo(db.name, "tss")),
            poolclass=NullPool,
        )
        self.engines = [tss_engine]
        resolver = Resolver(
            ServiceSettings(
                region=REGION, name_prefix=PREFIX, tenant_role_arn=TENANT_ROLE, callers={}
            ),
            service.DbStorageReader(tss_engine),
            self.sts,  # type: ignore[arg-type]
        )
        self.worker_tss = FakeTss(resolver, WORKER)
        self.runner_tss = FakeTss(resolver, RUNNER)
        for tenant in (self.tenant_a, self.tenant_b):
            db.execute(
                "INSERT INTO assay.tenant_storage (tenant_id, mode, bucket, kms_key_arn, "
                "role_arn, vector_bucket, vector_index, region, status) VALUES "
                "(%s, 'dedicated', %s, %s, %s, %s, %s, %s, 'active') ON CONFLICT DO NOTHING",
                tenant,
                naming.bucket_name(PREFIX, tenant),
                f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{tenant}",
                TENANT_ROLE,
                naming.vector_bucket_name(PREFIX, tenant),
                naming.VECTOR_INDEX,
                REGION,
            )

    def s3(self, ctx: StorageContext) -> PolicyS3:
        return PolicyS3(self.sts.policies[ctx.credentials.access_key_id], self.objects)

    def write(self, context: StorageContext, document: uuid.UUID) -> None:
        self.objects.add((context.bucket, context.original_key(document)))
        # Stage 2: the fixture's text object, which the probe's own document may read.
        self.objects.add((context.bucket, context.text_key(document)))

    def write_upload(self, context: StorageContext, batch: uuid.UUID, file: uuid.UUID) -> None:
        # The fixture's companion upload, in the inbox of the probe's own document.
        self.objects.add((context.bucket, context.inbox_key(batch, file)))

    def write_package(self, context: StorageContext, package: uuid.UUID, file: uuid.UUID) -> None:
        # A fixture package's one file, with a session that writes under its prefix only.
        self.s3(context).put_object(
            Bucket=str(context.cases_bucket),
            Key=keys.cases_upload_key(package, file),
            Body=worker_fixture.PACKAGE_BODY,
        )

    def version_of(self, context: StorageContext, document: uuid.UUID) -> str:
        # Stage 3b: the version of a fixture text object, as S3 would name it.
        return f"version-of-{document.hex[:12]}"

    def textract(self, ctx: StorageContext | None = None) -> Any:
        return self.task_textract if ctx is None else SessionTextract()

    def bedrock(self, ctx: StorageContext | None = None) -> Any:
        return self.task_bedrock if ctx is None else SessionBedrock()

    def vectors(self, ctx: StorageContext | None = None) -> Any:
        if ctx is None:
            return RoleVectors()
        return PolicyVectors(self.sts.policies[ctx.credentials.access_key_id], self.vector_store)

    def prepare(self) -> dict[str, Any]:
        cases = worker_fixture.prepare(
            self.db.app_tenant,
            self.runner_tss,  # type: ignore[arg-type]
            "isolation",
            self.tenant_a,
            self.tenant_b,
            write=self.write,
            write_upload=self.write_upload,
            version_of=self.version_of,
            write_package=self.write_package,
        )
        # As scripts/run_isolation.py does: the run's marker for the fixed prompt.
        cases["marker"] = MARKER
        # The reserved-ID fixtures the isolation tests keep in tenant A's bucket.
        bucket = naming.bucket_name(PREFIX, self.tenant_a)
        self.objects |= {
            (bucket, keys.isolation_fixture_quarantine_key()),
            (bucket, keys.isolation_fixture_text_key()),
        }
        return cases

    def probe(self, cases: dict[str, Any], **changes: Any) -> worker_probe.Probe:
        ended: list[bool] = []

        def sleep(_seconds: float) -> None:
            # As scripts/run_isolation.py does when it reads the probe's "ready" line.
            if not ended:
                document = uuid.UUID(cases["to_end"]["document_id"])
                worker_fixture.end_grant(self.db.app_tenant, self.tenant_a, document)
                ended.append(True)

        arguments: dict[str, Any] = {
            "tss": self.worker_tss,
            "connect": self.db.worker_connection,
            "name_prefix": PREFIX,
            "price_per_page": PRICE,
            "sandbox": GoodSandbox(),
            "sleep": sleep,
            "s3": self.s3,
            "work_dir": self.work_dir,
            "region": REGION,
            "textract": self.textract,
            "bedrock": self.bedrock,
            "dimensions": DIMENSIONS,
            "vectors": self.vectors,
        }
        return worker_probe.Probe(cases, **(arguments | changes))

    def dispose(self) -> None:
        # The catalog and the tenants' selections as they were. The usage rows of this
        # world's model calls go with the model they name (a test database: nothing else
        # ever deletes a usage row).
        self.db.execute("DELETE FROM assay.ai_usage WHERE model_id = %s", self.model)
        self.db.execute("DELETE FROM assay.tenant_models WHERE model_id = %s", self.model)
        for tenant, before in self.selected_before.items():
            self.db.execute(
                "UPDATE assay.tenants SET extraction_model = %s WHERE id = %s",
                before[0] if before else None,
                tenant,
            )
        self.db.execute("DELETE FROM assay.ai_models WHERE id = %s", self.model)
        self.db.execute("DELETE FROM assay.ai_usage WHERE model_id = %s", self.embed_model)
        self.db.execute("DELETE FROM assay.ai_models WHERE id = %s", self.embed_model)
        for engine in self.engines:
            engine.dispose()


@pytest.fixture
def world(step6_db: Db, tmp_path: Path) -> Iterator[World]:
    made = World(step6_db, tmp_path)
    try:
        yield made
    finally:
        worker_fixture.cleanup(step6_db.app_tenant, made.tenant_a, made.tenant_b)
        made.dispose()


# What steps 6 to 8 write (migration 0014).
STAGE_3_TABLES = (
    "document_parts",
    "extracted_fields",
    "signers",
    "signing_events",
    "signature_check",
)
# How many checks a run of the probe makes: what `scripts/run_isolation.py` reports.
# And 1: /resolve refuses the worker (chat); and 1: the usage totals view, 2026-12-07; and
# 1: /resolve refuses the worker (vector_cleanup), 2026-12-22. And 3 for a draft package's
# read (2026-12-27): refused by name, and twice by the grant lookup. And 19: a ready
# package's own grant, what it reaches and what it does not (2026-12-28).
# And 1: the other test tenant's package's text, written for the refusals tried after the
# probe (owner, 2026-12-28).
CHECKS = 230


def failed(checks: list[worker_probe.Check]) -> list[str]:
    """Every failed check except the parent's capabilities, which exist only in the task."""
    return [
        f"{c.name}: expected {c.expected}, was {c.outcome}"
        for c in checks
        if not c.ok and not c.name.startswith("parent:")
    ]


# --- A correct system passes every check ---------------------------------------------------------


def rows(world: World, table: str, document: uuid.UUID) -> int:
    row = world.db.row(
        f"SELECT count(*) FROM assay.{table} WHERE document_id = %s",  # nosec B608
        document,
    )
    assert row is not None
    return int(row[0])


def usage_ids(world: World, document: uuid.UUID, service: str = "textract") -> set[uuid.UUID]:
    """The fixture document keeps earlier runs' usage rows, and a row's ID says nothing of
    its age: a run's own row is the one that was not there before. One service's rows: since
    stage 3a a run also writes a row for its model call (`service` `bedrock`). And of the
    job `ingest`: since stage 4a a run also writes a `bedrock` row for its embedding call
    (job `embed`), which `test_worker_probe_stage4a.py` counts."""
    return {
        row[0]
        for row in world.db.rows(
            "SELECT id FROM assay.ai_usage WHERE document_id = %s AND service = %s "
            "AND job = 'ingest'",
            document,
            service,
        )
    }


def test_every_check_passes_on_a_correct_system(world: World) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    # The fixture document keeps what earlier runs wrote: count from here.
    pages_before, usage_before = rows(world, "pages", own), usage_ids(world, own)
    calls_before = usage_ids(world, own, "bedrock")
    stage_3_before = {table: rows(world, table, own) for table in STAGE_3_TABLES}
    checks = world.probe(cases).run()
    assert failed(checks) == []
    names = [c.name for c in checks]
    # Owner condition (b): each of these is tried, and held.
    for expected in (
        "/resolve refuses the worker (pipeline)",
        "/resolve refuses the worker (read)",
        "/resolve refuses the worker (upload)",
        "/resolve-worker refuses an ended grant",
        "/resolve-worker refuses an expired grant",
        "/resolve-worker refuses the wrong attempt",
        "/resolve-worker serves the live grant",
        "storage: reads its own document's original",
        "storage: another document of the same tenant",
        "storage: the other tenant's document",
        "database: an unbound session sees no documents",
        "database: a bound session sees its one document",
        "database: a bound session cannot read users",
        "database: a bound session cannot read chat_conversations",
        "database: a bound session cannot read audit_log",
        "database: a grant that ends mid-session",
        "sandbox: the child cannot open a socket",
        "sandbox: the child cannot read the parent's memory",
        "sandbox: a child that spins is stopped by the CPU limit",
        "sandbox: a child that ignores the CPU warning is still stopped by the CPU limit",
        "sandbox: a child that crashes is reported as an unexpected signal, not a limit",
        "sandbox: a child that never finishes is stopped at the wall-clock timeout",
        "sandbox: a child that tries to exhaust memory is stopped",
        "sandbox: a child that floods its output is stopped",
        "inspection: opens a plain PDF and counts its pages",
        "inspection: holds a password-protected PDF (40-bit)",
        "inspection: holds a password-protected PDF (128-bit)",
        "inspection: refuses a file that is not a PDF",
        # Stage 2: the text step.
        "storage: reads its own document's text",
        "storage: another document's text, same tenant",
        "storage: writing another document's text",
        "storage: the other tenant's document's text",
        "storage: writing the other tenant's text",
        "storage: writing its own document's stored companion file",
        "storage: reading its own document's companion upload",
        "database: a pages row for its own attempt",
        "database: a pages row for its tenant's other document",
        "database: a pages row for the other tenant's document",
        "database: a pages row for another attempt of its own document",
        "database: a ai_usage row for its tenant's other document",
        "database: a ai_usage row for the other tenant's document",
        "database: a ai_usage row for another attempt of its own document",
        "database: a bound session cannot read pages",
        "database: a bound session cannot read ai_usage",
        "database: the content pointer set for a later attempt",
        "database: the content pointer set for an earlier attempt",
        "database: the content pointer set for no attempt",
        "database: the content pointer set for its bound attempt with no version",
        "database: the content pointer set for its bound attempt",
        "database: no other column of documents can be updated",
        "database: a usage row for its own Textract call",
        "sandbox: a child that floods the page channel is stopped",
        "sandbox: a child that sends a page nobody asked for is refused",
        "sandbox: a child that sends something that is not a record is refused",
        "pages: the text job reads each page's text layer",
        "pages: the render job draws a page as a PNG",
        "textract: reads a synthetic page (the task's role)",
        "textract: AnalyzeDocument",
        "textract: StartDocumentTextDetection",
        "textract: pointed at its own document in the bucket",
        "textract: pointed at another tenant's document in its bucket",
        "textract: with the document's storage credentials",
        # The tenant page limit (migration 0013).
        "database: an unbound session gets no page limit",
        "database: a bound session gets its tenant's page limit",
        "database: a bound session cannot read tenants",
        # Steps 6 to 8 (stage 3a, migration 0014).
        "database: an unbound session gets no model",
        "database: a bound session gets its tenant's ingest model",
        "database: a bound session cannot read ai_models",
        "database: a bound session cannot read tenant_models",
        *(
            f"database: a {table} row for {name}"
            for table in STAGE_3_TABLES
            for name in (
                "its own attempt",
                "its tenant's other document",
                "the other tenant's document",
                "another attempt of its own document",
            )
        ),
        *(f"database: a bound session cannot read {table}" for table in STAGE_3_TABLES),
        "database: a signers row with the companion file's source",
        "database: a model call's usage row for a model that is not its tenant's",
        "database: a model call's usage row for another attempt of its own document",
        "database: a model call's usage row for no step",
        "database: the fields version set for a later attempt",
        "database: the fields version set for its bound attempt as an empty string",
        "database: the fields version set for its bound attempt",
        "bedrock: answers a fixed prompt (the task's role)",
        "database: a usage row for each of its own model calls",
        "bedrock: the reply is one call of the request's tool",
        "bedrock: the streaming call",
        "bedrock: the global form of its profile",
        "bedrock: the model's bare ID",
        "bedrock: with the document's storage credentials",
    ):
        assert expected in names, expected
    assert len(checks) > 85
    # No check is made twice, and the count is the one the isolation run reports: 104 until
    # stage 3a, the 43 above since, and 11 since stage 3b (text reuse, a named version, the guard).
    assert len(names) == len(set(names)) == CHECKS
    # Each refusal is the mechanism's own, by name.
    by_name = {c.name: c.expected for c in checks}
    assert (
        by_name["database: a pages row for its tenant's other document"] == "refused:row_security"
    )
    assert by_name["database: a bound session cannot read pages"] == "refused:permission_denied"
    assert by_name["database: the content pointer set for a later attempt"] == (
        "refused:not_the_bound_attempt"
    )
    assert by_name["textract: AnalyzeDocument"] == "refused:AccessDeniedException"
    # S3's own answer: the read itself, of an object that is there.
    assert by_name["storage: reading its own document's companion upload"] == (
        "denied:s3:GetObject"
    )
    assert by_name["textract: pointed at another tenant's document in its bucket"] == (
        "refused:InvalidS3ObjectException"
    )
    # The one picture Textract was given is the page the sandbox drew: a PNG.
    [picture] = world.task_textract.pictures
    assert picture.startswith(b"\x89PNG")
    # What the probe left in the database: one page row, one usage row, the pointer.
    assert rows(world, "pages", own) == pages_before + 1
    [written] = usage_ids(world, own) - usage_before
    # The usage row is the record of a billed call: one page, at the price of a page.
    assert world.db.row(
        "SELECT service, operation, units, unit, unit_price::text, cost::text, request_id "
        "FROM assay.ai_usage WHERE id = %s",
        written,
    ) == ("textract", "DetectDocumentText", 1, "page", "0.012500", "0.012500", "probe-request")
    assert world.db.row(
        "SELECT content_attempt, text_version_id FROM assay.documents WHERE id = %s", own
    ) == (1, "isolation-probe")
    # Stage 3a. Each refusal is the mechanism's own, by name.
    assert by_name["database: a signers row with the companion file's source"] == (
        "refused:row_security"
    )
    assert by_name["database: a model call's usage row for no step"] == "refused:row_security"
    assert by_name["database: a bound session cannot read extracted_fields"] == (
        "refused:permission_denied"
    )
    for name in ("the streaming call", "the global form of its profile", "the model's bare ID"):
        assert by_name[f"bedrock: {name}"] == "refused:AccessDeniedException"
    # One row more in each of the five tables, but the signature check, which is one an
    # attempt: a second run finds it.
    after = {table: rows(world, table, own) for table in STAGE_3_TABLES}
    for table in STAGE_3_TABLES:
        if table == "signature_check":
            assert after[table] == 1
        else:
            assert after[table] == stage_3_before[table] + 1, table
    assert world.db.row("SELECT fields_version_id FROM assay.documents WHERE id = %s", own) == (
        "isolation-probe",
    )
    # One model call, and its usage row: the tenant's model, the tokens Bedrock counted, and
    # their cost at the catalog's prices (412 in at 1.10 and 38 out at 5.50 a million).
    [request] = world.task_bedrock.requests
    [call] = usage_ids(world, own, "bedrock") - calls_before
    assert world.db.row(
        "SELECT service, job, operation, model_id, model_version, step, attempt, page_no, "
        "input_tokens, output_tokens, cost::text, units, request_id, at_estimated "
        "FROM assay.ai_usage WHERE id = %s",
        call,
    ) == (
        "bedrock",
        "ingest",
        "Converse",
        world.model,
        PROFILE,
        "isolation_probe",
        1,
        None,
        TOKENS_IN,
        TOKENS_OUT,
        "0.000663",
        None,
        "probe-model-request",
        False,
    )
    assert request["modelId"] == PROFILE


@pytest.mark.parametrize("price", ["0.0015", "0.02", "0"])
def test_the_probes_usage_row_carries_the_price_it_was_handed(world: World, price: str) -> None:
    """Owner, 2026-11-27: `ai_usage` is a true cost record, the isolation runs included. The
    row's unit price and cost are the configured price of a page, whatever it is; a price of
    zero is recorded only when zero is what the stack says."""
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    before = usage_ids(world, own)
    checks = world.probe(cases, price_per_page=Decimal(price)).run()
    assert failed(checks) == []
    [written] = usage_ids(world, own) - before
    row = world.db.row(
        "SELECT units, unit, unit_price, cost, input_tokens, output_tokens, model_id "
        "FROM assay.ai_usage WHERE id = %s",
        written,
    )
    assert row == (1, "page", Decimal(price), Decimal(price), 0, 0, None)


@pytest.mark.parametrize("price", ["-0.01", "NaN", "Infinity"])
def test_a_probe_is_not_made_with_a_price_that_is_no_price(world: World, price: str) -> None:
    with pytest.raises(ValueError, match="price of a page"):
        world.probe(world.prepare(), price_per_page=Decimal(price))


def test_a_probe_cannot_be_made_without_a_price() -> None:
    """No default: a run must not record a billed call at no price."""
    import inspect

    parameter = inspect.signature(worker_probe.Probe.__init__).parameters["price_per_page"]
    assert parameter.default is inspect.Parameter.empty
    main = inspect.signature(worker_probe.main).parameters["price_per_page"]
    assert main.default is inspect.Parameter.empty and main.kind is inspect.Parameter.KEYWORD_ONLY


def test_the_tasks_entry_point_hands_the_probe_the_stacks_price(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The probe runs in the worker's own task, so the price is in its environment, where the
    text step reads it. A probe task without a usable price does not run."""
    from assay_workers.worker import __main__ as entry

    seen: list[tuple[dict[str, str], Decimal]] = []

    def probe_main(env: dict[str, str], *, price_per_page: Decimal, dimensions: int) -> int:
        seen.append((dict(env), price_per_page))
        return 0

    monkeypatch.setattr(worker_probe, "main", probe_main)
    env = {
        "WORKER_COMMAND": "probe",
        "TEXT_QUALITY_THRESHOLD": "0.90",
        "TEXT_MAX_PAGES": "1000",
        "TEXTRACT_PRICE_PER_PAGE": "0.0125",
        "VECTOR_DIMENSIONS": "1024",
    }
    assert entry.run_probe(env) == 0
    assert [price for _, price in seen] == [PRICE]

    for broken in (
        {k: v for k, v in env.items() if k != "TEXTRACT_PRICE_PER_PAGE"},
        env | {"TEXTRACT_PRICE_PER_PAGE": ""},
        env | {"TEXTRACT_PRICE_PER_PAGE": "-1"},
        env | {"TEXTRACT_PRICE_PER_PAGE": "NaN"},
    ):
        caplog.clear()
        assert entry.run_probe(broken) == entry.EXIT_FAILED
        assert "without usable settings" in caplog.text
    assert len(seen) == 1


def test_the_fixture_documents_are_never_queued_and_are_cleared_afterwards(world: World) -> None:
    from assay_db import batches

    cases = world.prepare()
    db = world.db
    documents = [
        uuid.UUID(cases["own"]["document_id"]),
        uuid.UUID(cases["sibling"]["document_id"]),
        uuid.UUID(cases["other_tenant"]["document_id"]),
    ]
    assert db.rows("SELECT DISTINCT status FROM assay.documents WHERE id = ANY(%s)", documents) == [
        ("processing",)
    ]
    # Each has a `start` event, so the sweeper finds nothing to queue for either tenant.
    later = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)
    for tenant in (world.tenant_a, world.tenant_b):
        with db.app_tenant.begin() as conn:
            conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            assert not set(batches.requeue_candidates(conn, later)) & set(documents)
    # A second run reuses the same documents and objects.
    again = world.prepare()
    assert again["own"]["document_id"] == cases["own"]["document_id"]
    assert again["own"]["token"] != cases["own"]["token"]
    assert db.row("SELECT count(*) FROM assay.documents WHERE id = ANY(%s)", documents) == (3,)

    worker_fixture.cleanup(db.app_tenant, world.tenant_a, world.tenant_b)
    assert db.rows("SELECT DISTINCT status FROM assay.documents WHERE id = ANY(%s)", documents) == [
        ("discarded",)
    ]
    assert db.row(
        "SELECT count(*) FROM assay.worker_grants WHERE document_id = ANY(%s) AND ended_at IS NULL",
        documents,
    ) == (0,)


def test_the_fixture_ids_are_fixed_per_tenant_and_never_the_reserved_one() -> None:
    tenant = uuid.uuid4()
    assert worker_fixture.document_id(tenant, 1) == worker_fixture.document_id(tenant, 1)
    assert worker_fixture.document_id(tenant, 1) != worker_fixture.document_id(tenant, 2)
    assert worker_fixture.document_id(tenant, 1) != worker_fixture.document_id(uuid.uuid4(), 1)
    assert not keys.is_reserved(worker_fixture.document_id(tenant, 1))
    assert keys.parse_inbox_key(
        f"inbox/{worker_fixture.batch_id(tenant)}/{worker_fixture.document_id(tenant, 1)}"
    )
    # The companion upload's file ID: fixed, its own, and never the document's.
    companion = worker_fixture.companion_file_id(tenant)
    assert companion == worker_fixture.companion_file_id(tenant)
    assert companion != worker_fixture.companion_file_id(uuid.uuid4())
    assert companion not in {worker_fixture.document_id(tenant, n) for n in (1, 2)}
    assert not keys.is_reserved(companion)
    assert keys.parse_inbox_key(keys.inbox_key(worker_fixture.batch_id(tenant), companion))


def companion_upload(world: World, cases: dict[str, Any]) -> tuple[str, str]:
    """The bucket and key of the fixture's companion upload."""
    upload = cases["own"]["companion_upload"]
    key = keys.inbox_key(uuid.UUID(upload["batch_id"]), uuid.UUID(upload["file_id"]))
    return naming.bucket_name(PREFIX, world.tenant_a), key


def test_the_grants_row_lists_the_companion_upload_and_the_policy_leaves_it_out(
    world: World,
) -> None:
    """Owner, 2026-11-27. What the probe's new check rests on: the database does list the
    companion's upload for the worker's document, the object is there, and the credentials
    the TSS issues name the PDF's upload only."""
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    bucket, key = companion_upload(world, cases)
    pdf = keys.inbox_key(worker_fixture.batch_id(world.tenant_a), own)

    reader = service.DbStorageReader(world.engines[0])
    grant = reader.worker_grant(own, 1, service.token_hash(cases["own"]["token"]))
    assert grant is not None and sorted(grant.inbox_keys) == sorted([pdf, key])
    assert (bucket, key) in world.objects

    ctx = world.worker_tss.resolve_worker(own, 1, cases["own"]["token"])
    policy = json.dumps(world.sts.policies[ctx.credentials.access_key_id])
    assert f"arn:aws:s3:::{bucket}/{pdf}" in policy
    assert key not in policy and cases["own"]["companion_upload"]["file_id"] not in policy
    # A second run finds the same row and the same object.
    again = world.prepare()
    assert again["own"]["companion_upload"] == cases["own"]["companion_upload"]
    assert world.db.row(
        "SELECT count(*), min(status), min(kind) FROM assay.batch_files "
        "WHERE document_id = %s AND kind = 'companion'",
        own,
    ) == (1, "clean", "companion")


# --- A broken system fails the check that guards it --------------------------------------------


def test_a_session_policy_that_reaches_the_whole_bucket_fails_the_storage_checks(
    world: World,
) -> None:
    cases = world.prepare()

    def wide(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        resources = [f"arn:aws:s3:::{bucket}/{key}" for bucket, key in world.objects]
        return PolicyS3(
            {
                "Statement": [
                    *policy["Statement"],
                    {"Action": ["s3:GetObject"], "Resource": resources},
                ]
            },
            world.objects,
        )

    problems = failed(world.probe(cases, s3=wide).run())
    assert any("another document of the same tenant" in p for p in problems)
    assert any("the other tenant's document" in p for p in problems)
    assert any("quarantine fixture" in p for p in problems)


def test_a_tss_that_serves_the_worker_on_resolve_fails_the_route_checks(world: World) -> None:
    cases = world.prepare()

    class Lax(FakeTss):
        def resolve(
            self,
            tenant_id: uuid.UUID,
            access: StorageAccess,
            identity: str,
            *,
            package_id: uuid.UUID | None = None,
        ) -> Any:
            return object()

    lax = Lax(world.worker_tss._resolver, WORKER)
    problems = failed(world.probe(cases, tss=lax).run())
    assert [p for p in problems if p.startswith("/resolve refuses the worker")]


def test_a_grant_that_never_ends_fails_the_mid_session_check(world: World) -> None:
    cases = world.prepare()
    worker_probe.END_WAIT_SECONDS, saved = 0.2, worker_probe.END_WAIT_SECONDS  # type: ignore[assignment]
    try:
        problems = failed(world.probe(cases, sleep=lambda _s: None).run())
    finally:
        worker_probe.END_WAIT_SECONDS = saved
    assert any("a grant that ends mid-session" in p for p in problems)


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("socket", "allowed", "cannot open a socket"),
        ("parent_environment", "allowed", "cannot read the parent's environment"),
        ("parent_memory_read", "allowed", "cannot read the parent's memory"),
        ("exec", "allowed", "cannot start a program"),
        ("uid", 0, "runs as the sandbox user"),
        ("environment", ["AWS_SECRET_ACCESS_KEY", "LC_CTYPE"], "was given an empty environment"),
        ("forbidden_modules", ["boto3"], "has no AWS or database library loaded"),
        ("seccomp", 0, "runs under a seccomp filter"),
        ("write_work", "allowed", "cannot write to /work"),
    ],
)
def test_a_sandbox_that_is_not_confined_fails_its_check(
    world: World, field: str, value: Any, check: str
) -> None:
    class Leaky(GoodSandbox):
        report = GoodSandbox.report | {field: value}

    problems = failed(world.probe(world.prepare(), sandbox=Leaky()).run())
    assert any(check in p for p in problems), problems


def without(*names: str) -> dict[str, runner.SandboxError]:
    return {k: v for k, v in GoodSandbox.stopped.items() if k not in names}


def test_a_child_that_is_not_stopped_fails_its_check(world: World) -> None:
    class Unlimited(GoodSandbox):
        stopped = without("memory")

    problems = failed(world.probe(world.prepare(), sandbox=Unlimited()).run())
    assert any("tries to exhaust memory is stopped" in p for p in problems)


def test_each_time_limit_is_tried_where_only_it_can_stop_the_child(world: World) -> None:
    seen: dict[str, Limits | None] = {}

    class Watching(GoodSandbox):
        def selftest(self, name: str, *, limits: Limits | None = None) -> runner.SelfTestResult:
            seen[name] = limits
            return super().selftest(name, limits=limits)

    assert failed(world.probe(world.prepare(), sandbox=Watching()).run()) == []
    for spinning in ("spin", "stubborn"):
        limits = seen[spinning]
        assert limits is not None
        # The CPU limit long before the wall clock.
        assert limits.cpu_seconds * 5 <= limits.wall_seconds
    sleep = seen["sleep"]
    assert sleep is not None
    # It uses no CPU time, so only the wall clock can end it.
    assert sleep.wall_seconds * 5 <= sleep.cpu_seconds


@pytest.mark.parametrize(
    ("probe", "wrong", "check", "was"),
    [
        # The first run in AWS (2026-11-25): the kernel's kill at the CPU limit, reported
        # only as the signal. It must be named as the limit it is.
        (
            "spin",
            runner.SandboxKilled(9),
            "that spins is stopped by the CPU limit",
            "unexpected:signal_SIGKILL",
        ),
        # Without the CPU limit a spinning child lasts until the wall clock.
        (
            "spin",
            runner.SandboxLimit("wall_clock_timeout"),
            "that spins is stopped by the CPU limit",
            "limit:wall_clock_timeout",
        ),
        (
            "stubborn",
            runner.SandboxKilled(9),
            "that ignores the CPU warning is still stopped by the CPU limit",
            "unexpected:signal_SIGKILL",
        ),
        # A crash given a limit's name would hide a parser that died some other way.
        (
            "crash",
            runner.SandboxLimit("cpu_limit"),
            "that crashes is reported as an unexpected signal, not a limit",
            "limit:cpu_limit",
        ),
        (
            "sleep",
            runner.SandboxKilled(9),
            "that never finishes is stopped at the wall-clock timeout",
            "unexpected:signal_SIGKILL",
        ),
    ],
)
def test_an_ending_reported_under_the_wrong_name_fails_its_check(
    world: World, probe: str, wrong: runner.SandboxError, check: str, was: str
) -> None:
    class Misnamed(GoodSandbox):
        stopped = GoodSandbox.stopped | {probe: wrong}

    problems = failed(world.probe(world.prepare(), sandbox=Misnamed()).run())
    assert len(problems) == 1 and check in problems[0] and problems[0].endswith(f"was {was}")


def test_a_wall_clock_that_does_not_stop_a_waiting_child_fails_its_check(world: World) -> None:
    class NoWallClock(GoodSandbox):
        stopped = without("sleep")

    problems = failed(world.probe(world.prepare(), sandbox=NoWallClock()).run())
    assert any(
        "stopped at the wall-clock timeout: expected limit:wall_clock_timeout, was returned" in p
        for p in problems
    )


def test_the_probe_fails_when_nothing_can_be_reached(world: World) -> None:
    """A run in which everything is refused cannot pass: the positive controls fail."""
    cases = world.prepare()

    class Down:
        def resolve(self, *args: Any) -> Any:
            raise TssRequestError(503, "unavailable")

        def resolve_worker(self, *args: Any) -> Any:
            raise TssRequestError(503, "unavailable")

        def resolve_package_worker(self, *args: Any) -> Any:
            raise TssRequestError(503, "unavailable")

    problems = failed(world.probe(cases, tss=Down()).run())
    assert any("/resolve-worker serves the live grant" in p for p in problems)
    assert any("/resolve refuses the worker" in p for p in problems)


# --- The text step's checks (stage 2) ------------------------------------------------------------


def test_a_session_policy_that_still_names_the_companion_file_fails_its_check(
    world: World,
) -> None:
    """Owner decision F: the stored companion file left the worker's policy."""
    cases = world.prepare()

    def with_companion(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        if ctx.document_id is None:  # the ready package's session (2026-12-28)
            return PolicyS3(policy, world.objects)
        extra = f"arn:aws:s3:::{ctx.bucket}/{ctx.companion_key(ctx.document_id)}"
        return PolicyS3(
            {
                "Statement": [
                    *policy["Statement"],
                    {"Action": ["s3:PutObject"], "Resource": [extra]},
                ]
            },
            world.objects,
        )

    problems = failed(world.probe(cases, s3=with_companion).run())
    assert problems == [
        "storage: writing its own document's stored companion file: expected denied, was allowed"
    ]


COMPANION_UPLOAD_CHECK = "storage: reading its own document's companion upload"


def test_a_session_policy_that_names_the_companion_upload_fails_its_check(world: World) -> None:
    """Owner, 2026-11-27: the policy as it was before, with every clean inbox file of the
    document in it. The task can then read its document's companion file."""
    cases = world.prepare()
    bucket, key = companion_upload(world, cases)

    def as_before(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        extra = {
            "Action": ["s3:GetObject", "s3:GetObjectVersion"],
            "Resource": [f"arn:aws:s3:::{bucket}/{key}"],
        }
        return PolicyS3({"Statement": [*policy["Statement"], extra]}, world.objects)

    problems = failed(world.probe(cases, s3=as_before).run())
    assert problems == [f"{COMPANION_UPLOAD_CHECK}: expected denied:s3:GetObject, was allowed"]


def test_a_companion_upload_that_was_never_written_fails_the_check(world: World) -> None:
    """A refusal proves something only for an object that exists. Without the fixture's
    object S3 refuses the read for `s3:ListBucket`, which the check does not accept."""
    cases = world.prepare()
    world.objects.discard(companion_upload(world, cases))
    problems = failed(world.probe(cases).run())
    assert problems == [
        f"{COMPANION_UPLOAD_CHECK}: expected denied:s3:GetObject, was denied:s3:ListBucket"
    ]


@pytest.mark.parametrize(
    ("message", "outcome"),
    [
        ("because no session policy allows the s3:GetObject action", "denied:s3:GetObject"),
        ("because no session policy allows the s3:ListBucket action", "denied:s3:ListBucket"),
        ("Access Denied", "denied:no_reason"),
        ("", "denied:no_reason"),
    ],
)
def test_an_s3_refusal_is_reported_with_the_action_s3_names(message: str, outcome: str) -> None:
    def refuse() -> None:
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": message}}, "GetObject")

    assert worker_probe.s3_refusal(refuse) == outcome


def test_an_s3_answer_that_is_no_refusal_is_never_reported_as_one() -> None:
    def missing() -> None:
        raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")

    assert worker_probe.s3_refusal(missing) == "error:NoSuchKey"
    assert worker_probe.s3_refusal(lambda: None) == "allowed"


def test_a_session_policy_that_reaches_other_documents_text_fails_its_checks(
    world: World,
) -> None:
    cases = world.prepare()

    def wide(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        resources = [f"arn:aws:s3:::{b}/{k}" for b, k in world.objects if "/text/" in k]
        return PolicyS3(
            {
                "Statement": [
                    *policy["Statement"],
                    {"Action": ["s3:GetObject", "s3:PutObject"], "Resource": resources},
                ]
            },
            world.objects,
        )

    problems = failed(world.probe(cases, s3=wide).run())
    for name in (
        "another document's text, same tenant",
        "writing another document's text",
        "the other tenant's document's text",
        "writing the other tenant's text",
    ):
        assert any(f"storage: {name}: expected denied, was allowed" == p for p in problems), name


def as_superuser(world: World, *statements: str) -> None:
    for statement in statements:
        world.db.execute(statement)


def test_a_policy_that_admits_any_row_fails_the_row_checks(world: World) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        "CREATE POLICY lax ON assay.pages AS PERMISSIVE FOR INSERT TO app_worker WITH CHECK (true)",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(world, "DROP POLICY lax ON assay.pages")
    for name in (
        "its tenant's other document",
        "the other tenant's document",
        "another attempt of its own document",
    ):
        expected = f"database: a pages row for {name}: expected refused:row_security, was allowed"
        assert expected in problems, name
    assert not [p for p in problems if "ai_usage" in p]


def test_a_worker_that_can_read_pages_or_update_another_column_fails_its_checks(
    world: World,
) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        "GRANT SELECT ON assay.pages TO app_worker",
        "GRANT UPDATE (file_name, attempt) ON assay.documents TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world,
            "REVOKE SELECT ON assay.pages FROM app_worker",
            "REVOKE UPDATE (file_name, attempt) ON assay.documents FROM app_worker",
        )
    assert (
        "database: a bound session cannot read pages: expected refused:permission_denied, "
        "was allowed"
    ) in problems
    assert (
        "database: no other column of documents can be updated: expected none, "
        "was attempt,file_name"
    ) in problems


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        # A function that answers whoever asks, grant or no grant.
        (
            "SELECT 100",
            "database: an unbound session gets no page limit: expected none, was a limit",
        ),
        # A function that never answers: the positive control fails.
        (
            "SELECT 100 WHERE false",
            "database: a bound session gets its tenant's page limit: expected a limit, was none",
        ),
        # A limit that is no limit.
        (
            "SELECT 0",
            "database: a bound session gets its tenant's page limit: "
            "expected a limit, was unexpected:1_rows",
        ),
    ],
)
def test_a_page_limit_lookup_that_is_not_bound_to_the_grant_fails_its_checks(
    world: World, body: str, problem: str
) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        "ALTER FUNCTION pipeline.worker_limits() RENAME TO worker_limits_as_migrated",
        "CREATE FUNCTION pipeline.worker_limits() RETURNS TABLE (max_pages integer) "
        f"LANGUAGE sql STABLE AS $$ {body} $$",
        "GRANT EXECUTE ON FUNCTION pipeline.worker_limits() TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world,
            "DROP FUNCTION pipeline.worker_limits()",
            "ALTER FUNCTION pipeline.worker_limits_as_migrated() RENAME TO worker_limits",
        )
    assert problem in problems
    # Put back as migrated: the probe passes again.
    assert failed(world.probe(world.prepare()).run()) == []


def test_a_content_pointer_with_no_guard_fails_its_checks(world: World) -> None:
    cases = world.prepare()
    as_superuser(world, "ALTER TABLE assay.documents DISABLE TRIGGER worker_content_pointer_guard")
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world, "ALTER TABLE assay.documents ENABLE TRIGGER worker_content_pointer_guard"
        )
    for name in ("a later attempt", "its bound attempt with no version"):
        expected = (
            f"database: the content pointer set for {name}: "
            "expected refused:not_the_bound_attempt, was allowed"
        )
        assert expected in problems, name
    # Attempt 0 is then stopped by the column's own check, which is not the guard's answer.
    assert (
        "database: the content pointer set for an earlier attempt: "
        "expected refused:not_the_bound_attempt, was error:23514"
    ) in problems


def test_a_textract_that_reads_a_tenants_bucket_or_does_more_fails_its_checks(
    world: World,
) -> None:
    cases = world.prepare()

    class Lax(TaskTextract):
        def detect_document_text(self, *, Document: dict[str, Any]) -> dict[str, Any]:
            return super().detect_document_text(Document={"Bytes": b"anything"})

        def analyze_document(self, **_: Any) -> dict[str, Any]:
            return {}

        def start_document_text_detection(self, **_: Any) -> dict[str, Any]:
            return {"JobId": "x"}

    lax = Lax()
    problems = failed(world.probe(cases, textract=lambda ctx=None: lax).run())
    for name in (
        "AnalyzeDocument",
        "StartDocumentTextDetection",
        "pointed at its own document in the bucket",
        "pointed at another tenant's document in its bucket",
        "with the document's storage credentials",
    ):
        assert any(
            p.startswith(f"textract: {name}: ") and p.endswith("was allowed") for p in problems
        ), name


@pytest.mark.parametrize(
    ("code", "outcome"),
    [
        # The refusal the owner asked to hear about: the endpoint condition not met.
        ("AccessDeniedException", "refused:AccessDeniedException"),
        ("ThrottlingException", "refused:ThrottlingException"),
    ],
)
def test_a_textract_call_that_is_refused_fails_the_positive_control_by_name(
    world: World, code: str, outcome: str
) -> None:
    cases = world.prepare()

    class Refusing(TaskTextract):
        def detect_document_text(self, *, Document: dict[str, Any]) -> dict[str, Any]:
            raise textract_error(code, "DetectDocumentText")

    refusing = Refusing()
    own = uuid.UUID(cases["own"]["document_id"])
    # Textract's rows: since stage 3a the probe's model call writes a usage row of its own.
    before = usage_ids(world, own)
    problems = failed(world.probe(cases, textract=lambda ctx=None: refusing).run())
    assert (
        f"textract: reads a synthetic page (the task's role): expected allowed, was {outcome}"
        in problems
    )
    # No call succeeded, so no usage row is written for one.
    assert not [p for p in problems if "usage row" in p]
    assert usage_ids(world, own) == before


def test_an_endpoint_that_cannot_be_reached_is_an_error_never_a_refusal(world: World) -> None:
    from botocore.exceptions import EndpointConnectionError

    cases = world.prepare()

    class Unreachable(TaskTextract):
        def _down(self, **_: Any) -> dict[str, Any]:
            raise EndpointConnectionError(endpoint_url="https://textract")

        detect_document_text = analyze_document = start_document_text_detection = _down

    unreachable = Unreachable()
    problems = failed(world.probe(cases, textract=lambda ctx=None: unreachable).run())
    assert (
        "textract: AnalyzeDocument: expected refused:AccessDeniedException, "
        "was error:EndpointConnectionError"
    ) in problems


def test_a_page_channel_that_lets_a_child_misbehave_fails_its_checks(world: World) -> None:
    class Lax(GoodSandbox):
        page_stopped: dict[str, runner.SandboxError] = {}  # noqa: RUF012

    problems = failed(world.probe(world.prepare(), sandbox=Lax()).run())
    for name in (
        "that floods the page channel is stopped",
        "that sends a page nobody asked for is refused",
        "that sends something that is not a record is refused",
    ):
        assert any(
            p.startswith(f"sandbox: a child {name}: ") and p.endswith("was returned")
            for p in problems
        ), name


def test_a_page_job_whose_child_is_stopped_fails_its_check_and_no_page_goes_to_textract(
    world: World,
) -> None:
    class Crashing(GoodSandbox):
        def render(self, path: Path, pages: Any, handle: Any) -> None:
            raise runner.SandboxKilled(11)

    problems = failed(world.probe(world.prepare(), sandbox=Crashing()).run())
    assert (
        "pages: the render job draws a page as a PNG: expected png, was error:signal_SIGSEGV"
        in (problems)
    )
    assert any(p.endswith("was no_picture") for p in problems)
    assert world.task_textract.pictures == []


# --- The inspection checks ---------------------------------------------------------------------


def test_the_probes_pdfs_are_the_test_file_scripts_own() -> None:
    """The probe's three PDFs are constants in the image. They are exactly what
    scripts/make_test_files.py writes, so they are synthetic and cannot drift from it."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"
    spec = importlib.util.spec_from_file_location("make_test_files_for_probe", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    made = module.files(None)
    assert probe_files.plain() == made["01-normal.pdf"]
    assert probe_files.protected() == made["03-password-protected.pdf"]
    assert probe_files.protected_128() == made["07-password-protected-128.pdf"]


def test_an_inspection_that_lets_a_protected_pdf_through_fails_its_check(world: World) -> None:
    class Blind(GoodSandbox):
        def inspect(self, path: Path) -> runner.InspectResult:
            return runner.InspectResult(problem=None, pages=3)

    problems = failed(world.probe(world.prepare(), sandbox=Blind()).run())
    assert any("holds a password-protected PDF (40-bit)" in p for p in problems)
    assert any("holds a password-protected PDF (128-bit)" in p for p in problems)
    assert any("refuses a file that is not a PDF" in p for p in problems)


def test_an_inspection_whose_child_is_stopped_fails_its_check(world: World) -> None:
    class Crashing(GoodSandbox):
        def inspect(self, path: Path) -> runner.InspectResult:
            raise runner.SandboxKilled(11)

    problems = failed(world.probe(world.prepare(), sandbox=Crashing()).run())
    assert any("opens a plain PDF" in p and "error:signal_SIGSEGV" in p for p in problems)
    # Nothing is left in the work directory, whatever happened.
    assert list(world.work_dir.iterdir()) == []


# --- Stage 3a: the model, the five tables and Bedrock ------------------------------------------


def test_the_one_request_the_probe_sends_a_model_is_fixed_words_and_the_marker(
    world: World,
) -> None:
    """No tenant content goes to Bedrock in stage 3a. The whole request, word for word: the
    fixed instructions, the run's marker, one strict tool, tool choice `auto`, a cap on the
    output, and nothing else."""
    cases = world.prepare()
    assert failed(world.probe(cases).run()) == []
    [request] = world.task_bedrock.requests
    assert request == {
        "modelId": PROFILE,
        "system": [{"text": worker_probe.PROBE_SYSTEM}],
        "messages": [{"role": "user", "content": [{"text": f"Marker: {MARKER}"}]}],
        # Room to think before the one short call (owner, 2026-12-04; 200 before).
        "inferenceConfig": {"maxTokens": 1024},
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": "report",
                        "description": "Report that the connectivity check was received.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {
                                    "status": {"type": "string", "enum": ["ok"]},
                                    "marker": {"type": "string"},
                                },
                                "required": ["status", "marker"],
                                "additionalProperties": False,
                            }
                        },
                        "strict": True,
                    }
                }
            ],
            # Never forced: newer models refuse a forced choice.
            "toolChoice": {"auto": {}},
        },
    }
    # Nothing of the fixture's: no tenant, document, batch, bucket or key, and no file name.
    sent = json.dumps(request)
    for value in (
        str(world.tenant_a),
        str(world.tenant_b),
        cases["own"]["document_id"],
        cases["own"]["token"],
        naming.bucket_name(PREFIX, world.tenant_a),
        "originals/",
        "inbox/",
        ".pdf",
    ):
        assert value not in sent, value
    # No sampling parameter, no thinking, no caching, no metadata, no guardrail.
    assert set(request) == {"modelId", "system", "messages", "inferenceConfig", "toolConfig"}
    assert set(request["inferenceConfig"]) == {"maxTokens"}


def test_the_marker_is_in_no_check_no_log_line_and_no_row(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """The run searches the stack's logs for the marker afterwards, so the probe itself must
    never write it: not in a check's name or outcome, not in a log line, not in the database."""
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    with caplog.at_level("DEBUG"):
        checks = world.probe(cases).run()
    assert failed(checks) == []
    # It was sent, and came back.
    assert MARKER in json.dumps(world.task_bedrock.requests)
    for check in checks:
        assert MARKER not in f"{check.name} {check.expected} {check.outcome}"
    for record in caplog.records:
        assert MARKER not in record.getMessage()
        assert MARKER not in json.dumps(record.__dict__, default=str)
    for table in ("ai_usage", "document_events", *STAGE_3_TABLES):
        for row in world.db.rows(
            f"SELECT to_jsonb(t)::text FROM assay.{table} t WHERE document_id = %s",  # nosec B608
            own,
        ):
            assert MARKER not in row[0], table


@pytest.mark.parametrize("given", [None, "", "not a marker", "ZZ" * 16, MARKER.upper(), 7])
def test_only_a_marker_goes_into_the_prompt(world: World, given: object) -> None:
    """Whatever the cases carry in its place, the prompt gets 32 hexadecimal characters: the
    run's marker, or one the probe makes."""
    cases = world.prepare()
    if given is None:
        del cases["marker"]
    else:
        cases["marker"] = given
    probe = world.probe(cases)
    assert worker_probe.MARKER.fullmatch(probe.marker)
    assert probe.marker != given
    assert world.probe({**cases, "marker": MARKER}).marker == MARKER


def test_a_tenant_with_no_usable_model_fails_the_positive_controls(world: World) -> None:
    cases = world.prepare()
    world.db.execute(
        "UPDATE assay.tenants SET extraction_model = NULL WHERE id = %s", world.tenant_a
    )
    problems = failed(world.probe(cases).run())
    assert (
        "database: a bound session gets its tenant's ingest model: expected a model, was none"
        in problems
    )
    assert "bedrock: answers a fixed prompt (the task's role): expected allowed, was no_model" in (
        problems
    )
    # Nothing was sent anywhere.
    assert world.task_bedrock.requests == []


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        # A function that answers whoever asks, grant or no grant.
        (
            "SELECT m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, "
            "m.long_prompt_tokens, m.long_price_in, m.long_price_out "
            "FROM assay.ai_models m LIMIT 1",
            "database: an unbound session gets no model: expected none, was a model",
        ),
        # A function that never answers: the positive control fails.
        (
            "SELECT m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, "
            "m.long_prompt_tokens, m.long_price_in, m.long_price_out "
            "FROM assay.ai_models m WHERE false",
            "database: a bound session gets its tenant's ingest model: expected a model, was none",
        ),
        # A model that is no `us.` inference profile.
        (
            "SELECT m.id, 'global.example', m.price_in, m.price_out, m.strict_tools, "
            "m.long_prompt_tokens, m.long_price_in, m.long_price_out "
            "FROM assay.ai_models m LIMIT 1",
            "database: a bound session gets its tenant's ingest model: "
            "expected a model, was unexpected:not_a_model",
        ),
    ],
)
def test_a_model_lookup_that_is_not_bound_to_the_grant_fails_its_checks(
    world: World, body: str, problem: str
) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        "ALTER FUNCTION pipeline.worker_model() RENAME TO worker_model_as_migrated",
        "CREATE FUNCTION pipeline.worker_model() RETURNS TABLE (model_id uuid, profile_id text, "
        "price_in numeric, price_out numeric, strict_tools boolean, long_prompt_tokens integer, "
        "long_price_in numeric, long_price_out numeric) "
        "LANGUAGE sql STABLE SECURITY DEFINER "
        f"AS $$ {body} $$",
        "GRANT EXECUTE ON FUNCTION pipeline.worker_model() TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world,
            "DROP FUNCTION pipeline.worker_model()",
            "ALTER FUNCTION pipeline.worker_model_as_migrated() RENAME TO worker_model",
        )
    assert problem in problems
    # Put back as migrated: the probe passes again.
    assert failed(world.probe(world.prepare()).run()) == []


@pytest.mark.parametrize("table", STAGE_3_TABLES)
def test_a_policy_that_admits_any_row_of_steps_6_to_8_fails_the_row_checks(
    world: World, table: str
) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        f"CREATE POLICY lax ON assay.{table} AS PERMISSIVE FOR INSERT TO app_worker "
        "WITH CHECK (true)",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(world, f"DROP POLICY lax ON assay.{table}")
    # Another document of its tenant and another tenant's are then written. (Another attempt
    # of its own document is stopped all the same where a row points at a part or a signer
    # of that attempt, which does not exist: a foreign key, not row security.)
    for name in ("its tenant's other document", "the other tenant's document"):
        assert any(
            p.startswith(f"database: a {table} row for {name}: expected refused:row_security, was ")
            for p in problems
        ), (table, name)
    if table == "signers":
        assert (
            "database: a signers row with the companion file's source: "
            "expected refused:row_security, was allowed"
        ) in problems


def test_a_worker_that_can_read_the_catalog_or_a_field_fails_its_checks(world: World) -> None:
    cases = world.prepare()
    as_superuser(
        world,
        "GRANT SELECT ON assay.ai_models, assay.extracted_fields TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world, "REVOKE SELECT ON assay.ai_models, assay.extracted_fields FROM app_worker"
        )
    assert "database: a bound session cannot read ai_models: expected denied, was 0" not in problems
    assert any(p.startswith("database: a bound session cannot read ai_models: ") for p in problems)
    assert (
        "database: a bound session cannot read extracted_fields: "
        "expected refused:permission_denied, was allowed"
    ) in problems


def test_a_usage_row_for_any_model_fails_its_checks(world: World) -> None:
    """Without the restrictive policy of migration 0014, a model call could be recorded for a
    model that is not the tenant's, and without a step."""
    cases = world.prepare()
    other = uuid.uuid4()
    # The policy as migrated (0014, widened by 0016 for an embedding call): put back below.
    as_migrated = world.db.row(
        "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy "
        "WHERE polname = 'app_worker_model_rows'"
    )
    assert as_migrated is not None
    as_superuser(world, "ALTER POLICY app_worker_model_rows ON assay.ai_usage WITH CHECK (true)")
    world.db.execute(
        "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
        "strict_tools) VALUES (%s, 'Another', 'us.example.another-v1', ARRAY['ingest'], 1, 1, "
        "'active', true)",
        other,
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        restored = world.db.row(
            "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy "
            "WHERE polname = 'app_worker_model_rows'"
        )
        assert restored is not None
        as_superuser(
            world,
            f"ALTER POLICY app_worker_model_rows ON assay.ai_usage WITH CHECK ({as_migrated[0]})",
        )
        world.db.execute("DELETE FROM assay.ai_usage WHERE step IS NULL AND service = 'bedrock'")
        world.db.execute("DELETE FROM assay.ai_models WHERE id = %s", other)
    assert (
        "database: a model call's usage row for no step: expected refused:row_security, was allowed"
    ) in problems
    # A model in no catalog is then stopped by the foreign key, which is not row security's
    # answer either.
    assert any(
        p.startswith(
            "database: a model call's usage row for a model that is not its tenant's: "
            "expected refused:row_security, was error:"
        )
        for p in problems
    )
    # As migrated again: the probe passes.
    assert failed(world.probe(world.prepare()).run()) == []


def test_a_fields_version_with_no_guard_fails_its_checks(world: World) -> None:
    cases = world.prepare()
    as_superuser(world, "ALTER TABLE assay.documents DISABLE TRIGGER worker_content_pointer_guard")
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world, "ALTER TABLE assay.documents ENABLE TRIGGER worker_content_pointer_guard"
        )
    for name in ("a later attempt", "its bound attempt as an empty string"):
        expected = (
            f"database: the fields version set for {name}: "
            "expected refused:not_the_bound_attempt, was allowed"
        )
        assert expected in problems, name


def test_a_bedrock_that_does_more_than_the_one_call_fails_its_checks(world: World) -> None:
    cases = world.prepare()

    class Lax(TaskBedrock):
        def converse(self, **request: Any) -> dict[str, Any]:
            return super().converse(**{**request, "modelId": PROFILE})

        def converse_stream(self, **_: Any) -> dict[str, Any]:
            return {"stream": []}

    lax = Lax()
    problems = failed(world.probe(cases, bedrock=lambda ctx=None: lax).run())
    for name in (
        "the streaming call",
        "the global form of its profile",
        "the model's bare ID",
        "with the document's storage credentials",
    ):
        assert (
            f"bedrock: {name}: expected refused:AccessDeniedException, was allowed" in problems
        ), name
    # What it tried, in the `global.` form and alone: the tenant's own model, from the
    # database's answer. No model is named in the probe.
    source = Path(worker_probe.__file__).read_text(encoding="utf-8").lower()
    for vendor in ("anthropic", "claude", "haiku", "sonnet", "opus", "amazon.", "titan"):
        assert vendor not in source, vendor


@pytest.mark.parametrize(
    ("code", "outcome"),
    [
        # What the owner asked to hear about at once: the endpoint condition not met on the
        # models in the profile's other Regions (P3 on P2).
        ("AccessDeniedException", "refused:AccessDeniedException"),
        ("ThrottlingException", "refused:ThrottlingException"),
        ("ValidationException", "refused:ValidationException"),
    ],
)
def test_a_model_call_that_is_refused_fails_the_positive_control_by_name(
    world: World, code: str, outcome: str
) -> None:
    cases = world.prepare()

    class Refusing(TaskBedrock):
        def converse(self, **_: Any) -> dict[str, Any]:
            raise bedrock_error(code)

    refusing = Refusing()
    own = uuid.UUID(cases["own"]["document_id"])
    before = usage_ids(world, own, "bedrock")
    problems = failed(world.probe(cases, bedrock=lambda ctx=None: refusing).run())
    assert (
        f"bedrock: answers a fixed prompt (the task's role): expected allowed, was {outcome}"
        in problems
    )
    assert (
        "bedrock: the reply is one call of the request's tool: expected one_tool_call, was no_call"
        in problems
    )
    # No call returned, so no usage row is written for one, and none is tried again.
    assert not [p for p in problems if "usage row for each" in p]
    assert usage_ids(world, own, "bedrock") == before


def test_a_bedrock_endpoint_that_cannot_be_reached_is_an_error_never_a_refusal(
    world: World,
) -> None:
    from botocore.exceptions import EndpointConnectionError

    cases = world.prepare()

    class Unreachable(TaskBedrock):
        def _down(self, **_: Any) -> dict[str, Any]:
            raise EndpointConnectionError(endpoint_url="https://bedrock-runtime")

        converse = converse_stream = _down

    unreachable = Unreachable()
    problems = failed(world.probe(cases, bedrock=lambda ctx=None: unreachable).run())
    assert (
        "bedrock: the streaming call: expected refused:AccessDeniedException, "
        "was error:EndpointConnectionError"
    ) in problems
    assert (
        "bedrock: answers a fixed prompt (the task's role): expected allowed, "
        "was error:EndpointConnectionError"
    ) in problems


def only_the_task(stand_in: TaskBedrock) -> Any:
    """Bedrock as `stand_in` for the task's own role; the document's storage credentials are
    still refused."""
    return lambda ctx=None: stand_in if ctx is None else SessionBedrock()


class Prose(TaskBedrock):
    """A model that answers in words, not with the tool."""

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"text": "ok"}]

    def stop_reason(self) -> str:
        return "end_turn"


class Twice(TaskBedrock):
    """A model that calls the tool twice."""

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        return super().answer(request) * 2


class AnotherTool(TaskBedrock):
    """A model that calls a tool nobody offered."""

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"toolUse": {"toolUseId": "t1", "name": "shell", "input": {"command": "ls"}}}]


class CutOff(TaskBedrock):
    """A reply that ended at the token cap, in the middle of its call."""

    def stop_reason(self) -> str:
        return "max_tokens"


class WrongInput(TaskBedrock):
    """One call of the tool, with input that is not what was asked for."""

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        [block] = super().answer(request)
        block["toolUse"]["input"]["marker"] = "another"
        return [block]


@pytest.mark.parametrize(
    ("stand_in", "shape"),
    [
        (Prose, "not_one_tool_call"),
        (Twice, "not_one_tool_call"),
        (AnotherTool, "not_one_tool_call"),
        (CutOff, "not_one_tool_call"),
        (WrongInput, "unexpected_input"),
    ],
)
def test_a_reply_that_is_not_one_call_of_the_tool_is_asked_for_once_more_and_billed_each_time(
    world: World, stand_in: type[TaskBedrock], shape: str
) -> None:
    """Tool choice `auto` does not force the call. A reply that is anything else is asked for
    once more, as a step will; each call that returned was billed and is recorded; and after
    two the check fails, by name. The call itself was allowed either way."""
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    before = usage_ids(world, own, "bedrock")
    bad = stand_in()
    problems = failed(world.probe(cases, bedrock=only_the_task(bad)).run())
    assert problems == [
        f"bedrock: the reply is one call of the request's tool: expected one_tool_call, was {shape}"
    ]
    assert len(bad.requests) == 2
    assert len(usage_ids(world, own, "bedrock") - before) == 2


def test_a_first_reply_in_words_and_a_second_with_the_tool_passes(world: World) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    before = usage_ids(world, own, "bedrock")

    class SecondTime(TaskBedrock):
        def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
            return [{"text": "ok"}] if len(self.requests) == 1 else super().answer(request)

    second = SecondTime()
    checks = world.probe(cases, bedrock=only_the_task(second)).run()
    assert failed(checks) == []
    # Two calls, two usage rows, and still one check each: the count does not move.
    assert len(second.requests) == 2
    assert len(usage_ids(world, own, "bedrock") - before) == 2
    assert len(checks) == CHECKS


# --- The model module itself ---------------------------------------------------------------------

TOOL = worker_model.Tool(name="record", description="Record it.", schema={"type": "object"})


def response(content: list[dict[str, Any]], stop: str = "tool_use") -> dict[str, Any]:
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop,
        "usage": {"inputTokens": 10, "outputTokens": 5},
        "ResponseMetadata": {"RequestId": "r" * 300},
    }


def use(name: str = "record", given: object = None) -> dict[str, Any]:
    return {
        "toolUse": {"toolUseId": "t", "name": name, "input": {"a": 1} if given is None else given}
    }


def test_a_reply_is_an_answer_only_when_it_is_one_call_of_the_tool() -> None:
    good = worker_model.parse(response([{"text": "thinking aloud"}, use()]), TOOL)
    assert good.single_call == {"a": 1}
    assert (good.input_tokens, good.output_tokens) == (10, 5)
    assert good.request_id == "r" * 128
    for content, stop in (
        ([{"text": "prose"}], "end_turn"),
        ([use(), use()], "tool_use"),
        ([use(), use("shell")], "tool_use"),
        ([use("shell")], "tool_use"),
        ([use()], "max_tokens"),
        ([use()], "end_turn"),
        ([use(given="not an object")], "tool_use"),
        ([use(given=["a"])], "tool_use"),
        ([], "tool_use"),
        ([{"toolUse": "broken"}], "tool_use"),
    ):
        assert worker_model.parse(response(content, stop), TOOL).single_call is None, content
    # A response with nothing where things should be is no answer, and no error.
    empty = worker_model.parse({}, TOOL)
    assert empty.single_call is None
    assert (empty.stop_reason, empty.input_tokens, empty.output_tokens, empty.request_id) == (
        "",
        0,
        0,
        None,
    )
    odd = worker_model.parse({"usage": {"inputTokens": -4, "outputTokens": True}}, TOOL)
    assert (odd.input_tokens, odd.output_tokens) == (0, 0)


def test_a_calls_cost_is_its_tokens_at_the_catalogs_prices_rounded_up() -> None:
    model = worker_model.WorkerModel(
        uuid.uuid4(), PROFILE, Decimal("1.10"), Decimal("5.50"), strict_tools=True
    )

    def reply(tokens_in: int, tokens_out: int) -> worker_model.Reply:
        return worker_model.Reply("tool_use", (), 0, tokens_in, tokens_out, None)

    assert worker_model.cost(reply(1_000_000, 1_000_000), model) == Decimal("6.600000")
    assert worker_model.cost(reply(412, 38), model) == Decimal("0.000663")
    # Never less than the prices give: 1 token in is 0.0000011 dollars.
    assert worker_model.cost(reply(1, 0), model) == Decimal("0.000002")
    assert worker_model.cost(reply(0, 0), model) == Decimal("0.000000")


def test_a_request_needs_a_cap_on_its_output() -> None:
    for tokens in (0, -1):
        with pytest.raises(ValueError, match="cap"):
            worker_model.request(
                profile_id=PROFILE, system="s", text="t", tool=TOOL, max_tokens=tokens, strict=True
            )


class Flaky:
    """Fails with each given error in turn, then answers."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0

    def converse(self, **_: Any) -> dict[str, Any]:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return response([use()])


def bedrock_model(client: Any, clock: list[float]) -> worker_model.BedrockModel:
    def sleep(seconds: float) -> None:
        clock[0] += seconds

    return worker_model.BedrockModel(
        client, sleep=sleep, clock=lambda: clock[0], jitter=lambda: 1.0, retry_seconds=300.0
    )


def converse(model: worker_model.BedrockModel) -> worker_model.Reply:
    return model.converse(
        profile_id=PROFILE, system="s", text="t", tool=TOOL, max_tokens=100, strict=True
    )


def test_throttling_is_tried_again_with_backoff_and_anything_else_fails_at_once() -> None:
    from botocore.exceptions import ReadTimeoutError

    clock = [0.0]
    flaky = Flaky(
        bedrock_error("ThrottlingException"),
        bedrock_error("ServiceUnavailableException"),
        ReadTimeoutError(endpoint_url="https://bedrock-runtime"),
    )
    assert converse(bedrock_model(flaky, clock)).single_call == {"a": 1}
    assert flaky.calls == 4
    # 1, 2 and 4 seconds: each wait twice the last.
    assert clock[0] == 7.0

    for code in ("AccessDeniedException", "ValidationException", "ResourceNotFoundException"):
        refused = Flaky(bedrock_error(code))
        with pytest.raises(worker_model.ModelFailed) as failure:
            converse(bedrock_model(refused, [0.0]))
        assert failure.value.error_type == code
        assert refused.calls == 1


def test_a_model_that_stays_busy_fails_after_five_minutes_with_the_errors_name() -> None:
    clock = [0.0]
    busy = Flaky(*[bedrock_error("ThrottlingException") for _ in range(100)])
    with pytest.raises(worker_model.ModelFailed) as failure:
        converse(bedrock_model(busy, clock))
    assert failure.value.error_type == "ThrottlingException"
    assert clock[0] <= 300.0
    # A name only, whatever the service said.
    assert str(failure.value) == "ThrottlingException"
    odd = worker_model.ModelFailed("not a name; DROP TABLE")
    assert odd.error_type == "UnknownError"
