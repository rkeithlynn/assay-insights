"""Fixtures for the isolation tests, which run inside the VPC against the real account.

The two tenants come from the runner's event (`ISOLATION_TENANT_A`, `ISOLATION_TENANT_B`).
Every storage context is issued by the real TSS. "The runner" is this Lambda's own role: a
probe whose IAM policy allows what the tenant resources' own policies must refuse.

The tests write only fixture objects, in a test tenant's own bucket, once, with that
tenant's pipeline credentials, all under the reserved document ID
(`assay_tss.keys.RESERVED_DOCUMENT_ID`): `derived/text/{id}.json` and `quarantine/{id}.pdf`
(`ensure_fixture_objects`), and `inbox/{id}/{id}` in two versions (`ensure_inbox_fixture`,
build step 6). Every other write they attempt must be refused, and every database
transaction is rolled back.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import Connection, Engine, text

from assay_db.connect import DbTarget, iam_engine
from assay_tss import keys
from assay_tss.client import TssClient
from assay_tss.models import StorageAccess, StorageContext, source_identity
from tests.isolation import analysis_seed, envelope_seed, package_seed

DB_USER = "app_tenant"  # assay_db.roles.APP_TENANT
# Fail fast: an unreachable endpoint must not look like a refusal.
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 2})
DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "403", "Forbidden"})
# A tag no policy looks at. If a tagging probe ever got through, it would change nothing
# that isolation depends on.
PROBE_TAG = "isolation-probe"
# The two objects the tests write, once per tenant, under the reserved document ID.
FIXTURE_BODY = b'{"isolation-test-fixture": true}\n'
QUARANTINE_FIXTURE_BODY = b"isolation-test-fixture: not a PDF, never scanned or processed\n"
FIXTURES = (
    (keys.isolation_fixture_text_key(), FIXTURE_BODY, "application/json"),
    (keys.isolation_fixture_quarantine_key(), QUARANTINE_FIXTURE_BODY, "application/pdf"),
)
# A pipeline session may not list the bucket (build step 6), so S3 answers 403, not 404,
# for a key that does not exist.
MISSING_CODES = frozenset({"404", "NoSuchKey", "NotFound", "403", "AccessDenied"})
# S3's reason for a refusal by the session policy (same-account requests), for an object
# that exists. A missing key never carries it: S3 then refuses for s3:ListBucket instead,
# to a caller that may not list (seen on 2026-11-24).
SESSION_POLICY_REFUSAL = "because no session policy allows the s3:GetObject action"
VERSION_REFUSAL = "because no session policy allows the s3:GetObjectVersion action"
LIST_REFUSAL = "because no session policy allows the s3:ListBucket action"
# The inbox fixture's first version. The second (current) version names the first's ID,
# because no tenant session may list versions.
INBOX_FIXTURE_FIRST = b'{"isolation-test-fixture": true, "version": 1}\n'
NONCURRENT = "noncurrent_version"


@dataclass(frozen=True)
class Env:
    region: str
    name_prefix: str
    tss_endpoint: str
    service: str
    tenant_role_arn: str
    invite_function: str
    # The API's Cognito admin function (build step 5).
    api_cognito_function: str
    # The inference profile the Bedrock endpoint's refusal is tried with (stage 3a): the
    # stack's default ingest model, from stack config.
    bedrock_probe_profile: str
    tenant_a: uuid.UUID
    tenant_b: uuid.UUID
    # Stage 4a, all from stack config: the embedding model's ID (the call the Bedrock endpoint
    # must refuse), the size of every tenant's vector index, and the resource the S3 Vectors
    # endpoint's policy must refuse (a vector bucket that is no tenant's and does not exist).
    bedrock_embed_model: str = ""
    vector_dimensions: int = 0
    vectors_check_bucket: str = ""
    vectors_check_index: str = ""

    @property
    def account_id(self) -> str:
        return self.tenant_role_arn.split(":")[4]

    @property
    def tenant_role_name(self) -> str:
        return self.tenant_role_arn.rsplit("/", 1)[1]


@dataclass(frozen=True)
class Pair:
    """One direction of the test: `own` credentials against `other`'s resources."""

    own: StorageContext
    other: StorageContext


def assert_denied(call: Callable[[], object]) -> str:
    """The call must fail with an access-denied error, not succeed and not fail otherwise.

    Returns S3's message, for the tests that check why it refused.
    """
    with pytest.raises(ClientError) as raised:
        call()
    error = raised.value.response.get("Error", {})
    code = error.get("Code", "")
    assert code in DENIED_CODES, f"expected access denied, got {code!r}"
    return str(error.get("Message", ""))


def client(session: boto3.Session, service: str, region: str) -> object:
    if service == "sts":
        # The regional endpoint: the only one the VPC's STS endpoint serves.
        return session.client(
            "sts",
            region_name=region,
            endpoint_url=f"https://sts.{region}.amazonaws.com",
            config=CLIENT_CONFIG,
        )
    return session.client(service, region_name=region, config=CLIENT_CONFIG)  # type: ignore[call-overload]


@pytest.fixture(scope="session")
def env() -> Env:
    tenant_a = uuid.UUID(os.environ["ISOLATION_TENANT_A"])
    tenant_b = uuid.UUID(os.environ["ISOLATION_TENANT_B"])
    assert tenant_a != tenant_b, "the two test tenants must differ"
    return Env(
        region=os.environ["AWS_REGION"],
        name_prefix=os.environ["NAME_PREFIX"],
        tss_endpoint=os.environ["TSS_ENDPOINT"],
        service=os.environ["TSS_SERVICE"],
        tenant_role_arn=os.environ["TENANT_ROLE_ARN"],
        invite_function=os.environ["INVITE_FUNCTION"],
        api_cognito_function=os.environ["API_COGNITO_FUNCTION"],
        bedrock_probe_profile=os.environ["BEDROCK_PROBE_PROFILE"],
        tenant_a=tenant_a,
        tenant_b=tenant_b,
        bedrock_embed_model=os.environ["BEDROCK_EMBED_MODEL"],
        vector_dimensions=int(os.environ["VECTOR_DIMENSIONS"]),
        vectors_check_bucket=os.environ["VECTORS_ENDPOINT_CHECK_BUCKET"],
        vectors_check_index=os.environ["VECTORS_ENDPOINT_CHECK_INDEX"],
    )


@pytest.fixture(scope="session")
def tss(env: Env) -> TssClient:
    return TssClient(env.tss_endpoint, region=env.region)


@pytest.fixture(scope="session")
def resolve(env: Env, tss: TssClient) -> Callable[[uuid.UUID, StorageAccess], StorageContext]:
    def _resolve(tenant_id: uuid.UUID, access: StorageAccess) -> StorageContext:
        return tss.resolve(tenant_id, access, source_identity(env.service, "isolation-tests"))

    return _resolve


@pytest.fixture(scope="session")
def context_a(
    env: Env, resolve: Callable[[uuid.UUID, StorageAccess], StorageContext]
) -> StorageContext:
    return resolve(env.tenant_a, StorageAccess.PIPELINE)


@pytest.fixture(scope="session")
def context_b(
    env: Env, resolve: Callable[[uuid.UUID, StorageAccess], StorageContext]
) -> StorageContext:
    return resolve(env.tenant_b, StorageAccess.PIPELINE)


@pytest.fixture(params=["a-against-b", "b-against-a"])
def pair(
    request: pytest.FixtureRequest, context_a: StorageContext, context_b: StorageContext
) -> Pair:
    """Every cross-tenant test runs in both directions."""
    if request.param == "a-against-b":
        return Pair(own=context_a, other=context_b)
    return Pair(own=context_b, other=context_a)


@pytest.fixture(params=["tenant-a", "tenant-b"])
def tenant(request: pytest.FixtureRequest) -> StorageContext:
    """Each tenant in turn, with its full (pipeline) access.

    Only the named tenant's context is resolved, so a failure for one tenant does not hide
    the other tenant's results.
    """
    name = "context_a" if request.param == "tenant-a" else "context_b"
    context: StorageContext = request.getfixturevalue(name)
    return context


def ensure_fixture_objects(context: StorageContext) -> None:
    """Two small objects in the tenant's bucket, written once with the tenant's credentials.

    A refused read proves something only for an object that exists: S3 refuses a missing key
    too, to any caller that may not list the bucket. These are the only things the isolation
    tests write: `derived/text/{reserved}.json` and `quarantine/{reserved}.pdf`. Object Lock
    keeps them, so later runs find them and write nothing. The pipeline never processes the
    reserved ID, and nothing scans or processes `quarantine/`.
    """
    api: Any = context.session().client("s3", region_name=context.region, config=CLIENT_CONFIG)
    for key, body, content_type in FIXTURES:
        try:
            api.head_object(Bucket=context.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in MISSING_CODES:
                raise
            api.put_object(Bucket=context.bucket, Key=key, Body=body, ContentType=content_type)


@pytest.fixture(scope="session")
def object_key() -> Callable[[StorageContext], str]:
    """The key of the tenant's text fixture, given the tenant's pipeline context."""
    known: set[uuid.UUID] = set()

    def _key(context: StorageContext) -> str:
        if context.tenant_id not in known:
            ensure_fixture_objects(context)
            known.add(context.tenant_id)
        return keys.isolation_fixture_text_key()

    return _key


@pytest.fixture(scope="session")
def quarantine_key(
    object_key: Callable[[StorageContext], str],
) -> Callable[[StorageContext], str]:
    """The key of the tenant's quarantine fixture (written with the text fixture)."""

    def _key(context: StorageContext) -> str:
        object_key(context)
        return keys.isolation_fixture_quarantine_key()

    return _key


@dataclass(frozen=True)
class InboxFixture:
    key: str
    current: str  # the current version's ID
    noncurrent: str  # the older version's ID


def ensure_inbox_fixture(context: StorageContext) -> InboxFixture:
    """`inbox/{reserved}/{reserved}` with two versions, written once with the tenant's
    pipeline credentials.

    A refused inbox read proves something only for an object that exists, current or
    noncurrent. The first version is written, then a second whose body names the first's
    version ID; Object Lock keeps both, so later runs read that ID back and write nothing.
    GuardDuty scans each write; the scan Lambda ignores this exact key at INFO, and no
    upload is ever registered under it.
    """
    api: Any = context.session().client("s3", region_name=context.region, config=CLIENT_CONFIG)
    key = keys.isolation_fixture_inbox_key()
    try:
        current = api.get_object(Bucket=context.bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") not in MISSING_CODES:
            raise
        current = None
    if current is not None:
        body = json.loads(current["Body"].read())
        if isinstance(body, dict) and isinstance(body.get(NONCURRENT), str):
            return InboxFixture(key, current["VersionId"], body[NONCURRENT])
        # A run that stopped between the two writes: the first version is the current one.
        first = str(current["VersionId"])
    else:
        first = api.put_object(
            Bucket=context.bucket,
            Key=key,
            Body=INBOX_FIXTURE_FIRST,
            ContentType="application/json",
        )["VersionId"]
    second = json.dumps({"isolation-test-fixture": True, NONCURRENT: first}).encode()
    written = api.put_object(
        Bucket=context.bucket, Key=key, Body=second, ContentType="application/json"
    )
    return InboxFixture(key, written["VersionId"], first)


@pytest.fixture(scope="session")
def inbox_fixture() -> Callable[[StorageContext], InboxFixture]:
    """The tenant's inbox fixture, given the tenant's pipeline context."""
    known: dict[uuid.UUID, InboxFixture] = {}

    def _fixture(context: StorageContext) -> InboxFixture:
        if context.tenant_id not in known:
            known[context.tenant_id] = ensure_inbox_fixture(context)
        return known[context.tenant_id]

    return _fixture


@pytest.fixture(scope="session")
def runner(env: Env) -> boto3.Session:
    """This Lambda's own role: allowed by IAM, to be refused by the resources."""
    return boto3.Session(region_name=env.region)


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    db = iam_engine(DbTarget.from_env(), DB_USER, application_name="assay-isolation-tests")
    try:
        yield db
    finally:
        db.dispose()


@pytest.fixture(scope="session")
def envelope_rows(env: Env, engine: Engine) -> None:
    """Each test tenant has a row in every envelope table (owner, 2026-12-23): written once,
    as `app_tenant`, and left as it is on every later run (`envelope_seed.ensure`)."""
    for tenant_id in (env.tenant_a, env.tenant_b):
        with engine.begin() as conn:
            envelope_seed.ensure(conn, tenant_id)


@pytest.fixture(scope="session")
def analysis_rows(env: Env, engine: Engine) -> None:
    """Each test tenant has a row in every table of Contract Analysis (owner, 2026-12-25):
    written once, as `app_tenant`, and left as it is on every later run
    (`analysis_seed.ensure`)."""
    for tenant_id in (env.tenant_a, env.tenant_b):
        with engine.begin() as conn:
            analysis_seed.ensure(conn, tenant_id)


@pytest.fixture(scope="session")
def package_rows(env: Env, engine: Engine) -> None:
    """Each test tenant has a row in every table of a draft package and of the Envelope
    summary: written once, as `app_tenant`, and left as it is on every later run
    (`package_seed.ensure`)."""
    for tenant_id in (env.tenant_a, env.tenant_b):
        with engine.begin() as conn:
            package_seed.ensure(conn, tenant_id)


@pytest.fixture
def as_tenant(engine: Engine) -> Iterator[Callable[[uuid.UUID | None], Connection]]:
    """A transaction as `app_tenant` scoped to a tenant (or to none). Always rolled back."""
    connections: list[Connection] = []

    def _connect(tenant_id: uuid.UUID | None) -> Connection:
        conn = engine.connect()
        connections.append(conn)
        if tenant_id is not None:
            conn.execute(
                text("SELECT pg_catalog.set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        return conn

    try:
        yield _connect
    finally:
        for conn in connections:
            conn.rollback()
            conn.close()
