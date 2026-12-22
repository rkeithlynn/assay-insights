"""Storage isolation, against the real account (BUILD_SPEC.md section 6).

Three groups:

1. A tenant's TSS-issued credentials work on its own bucket, key, vector index and face
   collection (so an environment where everything is refused cannot pass), and are refused
   on the other tenant's. Run in both directions.
2. The credentials do only what was asked for (upload cannot read, read cannot write, only
   pipeline reads inbox/ and quarantine/, nothing lists), last 15 minutes, cannot start
   another session, and cannot change the tags the policies match.
3. A principal whose own IAM policy allows it (the runner's role) is still refused by the
   tenant role's trust policy and by each tenant's bucket and key policies.

Stage 4a adds, for the vector index: each tenant's index is the size and kind the embedding
model needs (an index cannot be changed once it exists); a tenant's pipeline session writes
one fixture vector and its read session reads it back, by key and by query (the positive
control for every vector refusal here and in the worker's probe); no session deletes a
vector; and the S3 Vectors endpoint's policy refuses a resource that is no tenant's. The
fixture vector is the only vector these tests write: one key, under the reserved document ID,
overwritten on each run.
"""

from __future__ import annotations

import datetime as dt
import functools
import json
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

import boto3
import pytest
from botocore.exceptions import ClientError

from assay_tss import keys, naming
from assay_tss.models import StorageAccess, StorageContext
from assay_tss.policies import BUCKET_TAG, TENANT_TAG, VECTOR_BUCKET_TAG
from tests.isolation.conftest import (
    FIXTURE_BODY,
    LIST_REFUSAL,
    PROBE_TAG,
    SESSION_POLICY_REFUSAL,
    VERSION_REFUSAL,
    Env,
    InboxFixture,
    Pair,
    assert_denied,
    client,
)
from tests.isolation.endpoint_policies import ENDPOINT_POLICY_WORDS

if TYPE_CHECKING:
    from mypy_boto3_kms import KMSClient
    from mypy_boto3_lambda import LambdaClient
    from mypy_boto3_rekognition import RekognitionClient
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3vectors import S3VectorsClient
    from mypy_boto3_s3vectors.type_defs import VectorDataTypeDef
    from mypy_boto3_sts import STSClient

Resolve = Callable[[uuid.UUID, StorageAccess], StorageContext]
ObjectKey = Callable[[StorageContext], str]


def s3(session: boto3.Session, region: str) -> S3Client:
    return cast("S3Client", client(session, "s3", region))


def kms(session: boto3.Session, region: str) -> KMSClient:
    return cast("KMSClient", client(session, "kms", region))


def vectors(session: boto3.Session, region: str) -> S3VectorsClient:
    return cast("S3VectorsClient", client(session, "s3vectors", region))


def faces(session: boto3.Session, region: str) -> RekognitionClient:
    return cast("RekognitionClient", client(session, "rekognition", region))


def sts(session: boto3.Session, region: str) -> STSClient:
    return cast("STSClient", client(session, "sts", region))


def lambda_(session: boto3.Session, region: str) -> LambdaClient:
    return cast("LambdaClient", client(session, "lambda", region))


def vector_bucket_arn(env: Env, context: StorageContext) -> str:
    return f"arn:aws:s3vectors:{env.region}:{env.account_id}:bucket/{context.vector_bucket}"


def collection_arn(env: Env, context: StorageContext) -> str:
    return f"arn:aws:rekognition:{env.region}:{env.account_id}:collection/{context.face_collection}"


# --- The contexts themselves ----------------------------------------------------------------


def test_each_tenant_gets_its_own_resources(
    env: Env, context_a: StorageContext, context_b: StorageContext
) -> None:
    for tenant_id, context in ((env.tenant_a, context_a), (env.tenant_b, context_b)):
        assert context.tenant_id == tenant_id
        assert context.bucket == naming.bucket_name(env.name_prefix, tenant_id)
        assert context.vector_bucket == naming.vector_bucket_name(env.name_prefix, tenant_id)
        assert context.face_collection == naming.face_collection_id(env.name_prefix, tenant_id)
        assert context.vector_index == naming.VECTOR_INDEX
    assert context_a.bucket != context_b.bucket
    assert context_a.kms_key_arn != context_b.kms_key_arn
    assert context_a.vector_bucket != context_b.vector_bucket


def test_credentials_last_at_most_15_minutes(tenant: StorageContext) -> None:
    remaining = tenant.credentials.expiration - dt.datetime.now(dt.UTC)
    assert dt.timedelta(0) < remaining <= dt.timedelta(minutes=15)


def test_session_is_the_tenant_role_tagged_for_one_tenant(env: Env, tenant: StorageContext) -> None:
    identity = sts(tenant.session(), env.region).get_caller_identity()
    session_name = f"t-{tenant.tenant_id.hex[:8]}-{StorageAccess.PIPELINE.value}"
    assert identity["Arn"].endswith(f":assumed-role/{env.tenant_role_name}/{session_name}")


# --- 1. Own resources work; the other tenant's are refused -----------------------------------


def test_own_bucket_is_reachable_by_key_but_never_listed(
    tenant: StorageContext, object_key: ObjectKey
) -> None:
    """A pipeline session reads by key and may not list (build step 6, decision 16)."""
    api = s3(tenant.session(), tenant.region)
    response = api.head_object(Bucket=tenant.bucket, Key=object_key(tenant))
    assert response["ResponseMetadata"]["HTTPStatusCode"] == 200
    assert_denied(lambda: api.list_objects_v2(Bucket=tenant.bucket, MaxKeys=1))
    assert_denied(lambda: api.list_object_versions(Bucket=tenant.bucket, MaxKeys=1))


def test_own_key_is_reachable(tenant: StorageContext) -> None:
    described = kms(tenant.session(), tenant.region).describe_key(KeyId=tenant.kms_key_arn)
    assert described["KeyMetadata"]["Arn"] == tenant.kms_key_arn
    assert described["KeyMetadata"]["KeyManager"] == "CUSTOMER"


def test_own_vector_index_is_reachable(tenant: StorageContext) -> None:
    api = vectors(tenant.session(), tenant.region)
    index = api.get_index(vectorBucketName=tenant.vector_bucket, indexName=tenant.vector_index)
    assert index["index"]["indexName"] == tenant.vector_index
    listed = api.list_vectors(
        vectorBucketName=tenant.vector_bucket, indexName=tenant.vector_index, maxResults=1
    )
    assert listed["ResponseMetadata"]["HTTPStatusCode"] == 200


# What the tests store beside their one vector: fixed words, no chunk of any document.
FIXTURE_VECTOR_TEXT = "isolation-test-fixture: not a chunk of any document"
FIXTURE_VECTOR_KIND = "isolation_fixture"
# How long a vector just written may take to be read back. AWS's pages do not say whether a
# write is visible at once, so the read is asked again for this long before it fails.
VECTOR_READ_SECONDS = 30.0


def fixture_vector(dimensions: int) -> VectorDataTypeDef:
    """A vector of the index's size that is no text's embedding."""
    return {"float32": [1.0] + [0.0] * (dimensions - 1)}


def test_each_tenants_index_fits_the_embedding_model(env: Env, tenant: StorageContext) -> None:
    """An index cannot be changed after it is created, so what was provisioned must be what
    step 10 needs: the embedding's size (stack config `vectorDimensions`), compared by cosine,
    stored as 32-bit numbers, with `text` as the one key that is stored and never filtered
    on (a chunk's text goes there)."""
    api = vectors(tenant.session(), tenant.region)
    index = api.get_index(vectorBucketName=tenant.vector_bucket, indexName=tenant.vector_index)[
        "index"
    ]
    assert index["dimension"] == env.vector_dimensions
    assert index["distanceMetric"] == "cosine"
    assert index["dataType"] == "float32"
    configuration = index.get("metadataConfiguration") or {}
    assert list(configuration.get("nonFilterableMetadataKeys") or []) == ["text"]


def test_a_tenant_writes_a_vector_and_reads_it_back(
    env: Env, resolve: Resolve, tenant: StorageContext
) -> None:
    """The positive control for vectors: a pipeline session writes the fixture vector, and
    the same tenant's read session reads it back by its key and finds it by a query. The
    vector is written again on every run under the same key, with this run's own value in its
    metadata: reading that value back shows the write replaced what was there."""
    writer = vectors(tenant.session(), tenant.region)
    bucket, index = tenant.vector_bucket, tenant.vector_index
    key = keys.isolation_fixture_vector_key()
    run = uuid.uuid4().hex
    data = fixture_vector(env.vector_dimensions)
    written = writer.put_vectors(
        vectorBucketName=bucket,
        indexName=index,
        vectors=[
            {
                "key": key,
                "data": data,
                "metadata": {"kind": FIXTURE_VECTOR_KIND, "run": run, "text": FIXTURE_VECTOR_TEXT},
            }
        ],
    )
    assert written["ResponseMetadata"]["HTTPStatusCode"] == 200

    read = resolve(tenant.tenant_id, StorageAccess.READ)
    reader = vectors(read.session(), read.region)
    deadline = time.monotonic() + VECTOR_READ_SECONDS
    while True:
        got = reader.get_vectors(
            vectorBucketName=bucket, indexName=index, keys=[key], returnMetadata=True
        )["vectors"]
        if got and (got[0].get("metadata") or {}).get("run") == run:
            break
        assert time.monotonic() < deadline, "the vector that was written was not read back"
        time.sleep(2)
    assert got[0]["key"] == key
    assert got[0]["metadata"]["text"] == FIXTURE_VECTOR_TEXT
    while True:
        found = reader.query_vectors(
            vectorBucketName=bucket,
            indexName=index,
            topK=3,
            queryVector=data,
            returnMetadata=True,
        )["vectors"]
        if any(vector["key"] == key for vector in found):
            break
        assert time.monotonic() < deadline, "a query did not find the vector that was written"
        time.sleep(2)


@pytest.mark.parametrize("access", [StorageAccess.PIPELINE, StorageAccess.READ])
def test_no_session_deletes_a_vector(
    env: Env, resolve: Resolve, context_a: StorageContext, access: StorageAccess
) -> None:
    """Nothing deletes a vector (owner, 2026-11-30): superseded vectors are kept, and no
    session policy carries `DeleteVectors`, the pipeline's included. Tried on the fixture
    vector's key, which the test above writes."""
    session = resolve(env.tenant_a, access)
    api = vectors(session.session(), session.region)
    assert_denied(
        lambda: api.delete_vectors(
            vectorBucketName=context_a.vector_bucket,
            indexName=context_a.vector_index,
            keys=[keys.isolation_fixture_vector_key()],
        )
    )


@pytest.mark.parametrize("access", [StorageAccess.UPLOAD, StorageAccess.CHAT])
def test_an_upload_or_chat_session_deletes_no_vector(
    env: Env, resolve: Resolve, context_a: StorageContext, access: StorageAccess
) -> None:
    """With the test above, every kind of session a caller may ask for by name but the
    sweeper's (owner, 2026-12-21): none of them removes a vector. The worker's own session
    is tried by the worker's probe."""
    session = resolve(env.tenant_a, access)
    api = vectors(session.session(), session.region)
    assert_denied(
        lambda: api.delete_vectors(
            vectorBucketName=context_a.vector_bucket,
            indexName=context_a.vector_index,
            keys=[keys.isolation_fixture_vector_key()],
        )
    )


def cleanup_fixture_vector(dimensions: int) -> VectorDataTypeDef:
    """Another direction than the fixture vector's, so that a query for that one is not
    answered with this one."""
    return {"float32": [0.0, 1.0] + [0.0] * (dimensions - 2)}


# How long the cleanup session's removal waits for the S3 Vectors endpoint's policy to admit
# it, and how often it asks. An endpoint policy that gains an allow takes minutes to be in
# effect (seen on 2026-11-29), and the endpoint-policy wait before the run sees refusals only.
ENDPOINT_ALLOW_SECONDS = 90.0
ENDPOINT_ALLOW_EVERY = 10.0


def _removed_once_the_endpoint_admits_it(
    api: S3VectorsClient, context: StorageContext, key: str
) -> int:
    """Remove one vector with a cleanup session, and answer the HTTP status.

    **Only the endpoint policy's own refusal is waited out**, by its words, for a bounded
    time: the call is then made again. Any other refusal, and a refusal that is still the
    endpoint's at the limit, is raised as it is and fails the test."""
    deadline = time.monotonic() + ENDPOINT_ALLOW_SECONDS
    while True:
        try:
            removed = api.delete_vectors(
                vectorBucketName=context.vector_bucket, indexName=context.vector_index, keys=[key]
            )
        except ClientError as refused:
            message = str(refused.response.get("Error", {}).get("Message", ""))
            if ENDPOINT_POLICY_WORDS not in message or time.monotonic() >= deadline:
                raise
            time.sleep(ENDPOINT_ALLOW_EVERY)
            continue
        return int(removed["ResponseMetadata"]["HTTPStatusCode"])


def _present(reader: S3VectorsClient, context: StorageContext, key: str) -> bool:
    got = reader.get_vectors(
        vectorBucketName=context.vector_bucket, indexName=context.vector_index, keys=[key]
    )["vectors"]
    return any(vector["key"] == key for vector in got)


def test_the_cleanup_session_removes_a_vector_of_its_own_tenant_and_does_nothing_else(
    env: Env, resolve: Resolve, context_a: StorageContext, object_key: ObjectKey
) -> None:
    """The sweeper's kind of session (owner, 2026-12-21). The positive control: a vector
    written for this test, under a key of its own, is there, is removed with a
    `vector_cleanup` session, and is then gone. And that session reads no vector, writes
    none, lists none, reads no index and no object."""
    key = keys.isolation_fixture_cleanup_vector_key()
    bucket, index = context_a.vector_bucket, context_a.vector_index
    data = cleanup_fixture_vector(env.vector_dimensions)
    vectors(context_a.session(), context_a.region).put_vectors(
        vectorBucketName=bucket,
        indexName=index,
        vectors=[
            {
                "key": key,
                "data": data,
                "metadata": {"kind": FIXTURE_VECTOR_KIND, "text": FIXTURE_VECTOR_TEXT},
            }
        ],
    )
    read = resolve(env.tenant_a, StorageAccess.READ)
    reader = vectors(read.session(), read.region)
    deadline = time.monotonic() + VECTOR_READ_SECONDS
    while not _present(reader, context_a, key):
        assert time.monotonic() < deadline, "the vector that was written was not read back"
        time.sleep(2)

    cleanup = resolve(env.tenant_a, StorageAccess.VECTOR_CLEANUP)
    api = vectors(cleanup.session(), cleanup.region)
    # Everything but removing is refused to it, each on a thing that exists.
    assert_denied(lambda: api.get_index(vectorBucketName=bucket, indexName=index))
    assert_denied(lambda: api.get_vectors(vectorBucketName=bucket, indexName=index, keys=[key]))
    assert_denied(lambda: api.list_vectors(vectorBucketName=bucket, indexName=index, maxResults=1))
    assert_denied(
        lambda: api.query_vectors(
            vectorBucketName=bucket, indexName=index, topK=1, queryVector=data
        )
    )
    assert_denied(
        lambda: api.put_vectors(
            vectorBucketName=bucket, indexName=index, vectors=[{"key": key, "data": data}]
        )
    )
    objects = s3(cleanup.session(), cleanup.region)
    assert_denied(lambda: objects.get_object(Bucket=cleanup.bucket, Key=object_key(context_a)))
    assert _present(reader, context_a, key), "a refused call removed the vector"

    assert _removed_once_the_endpoint_admits_it(api, context_a, key) == 200
    deadline = time.monotonic() + VECTOR_READ_SECONDS
    while _present(reader, context_a, key):
        assert time.monotonic() < deadline, "the vector that was removed is still read"
        time.sleep(2)
    # The fixture vector the other tests read was not touched.
    assert _present(reader, context_a, keys.isolation_fixture_vector_key())
    # Removing a key that is no longer there is no error: the same removal may be made twice.
    again = api.delete_vectors(vectorBucketName=bucket, indexName=index, keys=[key])
    assert again["ResponseMetadata"]["HTTPStatusCode"] == 200


def test_the_cleanup_session_is_refused_the_other_tenants_index(
    resolve: Resolve, pair: Pair
) -> None:
    """One tenant's cleanup credentials remove nothing of the other tenant's: tried on the
    other tenant's fixture vector, which exists."""
    cleanup = resolve(pair.own.tenant_id, StorageAccess.VECTOR_CLEANUP)
    api = vectors(cleanup.session(), cleanup.region)
    other = pair.other
    assert_denied(
        lambda: api.delete_vectors(
            vectorBucketName=other.vector_bucket,
            indexName=other.vector_index,
            keys=[keys.isolation_fixture_vector_key()],
        )
    )
    reader = vectors(other.session(), other.region)
    assert _present(reader, other, keys.isolation_fixture_vector_key())


def test_own_face_collection_is_reachable(tenant: StorageContext) -> None:
    described = faces(tenant.session(), tenant.region).describe_collection(
        CollectionId=tenant.face_collection
    )
    assert described["ResponseMetadata"]["HTTPStatusCode"] == 200


def test_a_tenant_writes_and_reads_back_its_own_object(
    tenant: StorageContext, object_key: ObjectKey
) -> None:
    """The fixture object: written under the tenant's key, and readable by the tenant."""
    key = object_key(tenant)
    api = s3(tenant.session(), tenant.region)
    fetched = api.get_object(Bucket=tenant.bucket, Key=key)
    assert fetched["Body"].read() == FIXTURE_BODY
    assert fetched["ServerSideEncryption"] == "aws:kms"
    assert fetched["SSEKMSKeyId"] == tenant.kms_key_arn


def test_other_tenants_bucket_is_refused(pair: Pair, object_key: ObjectKey) -> None:
    api = s3(pair.own.session(), pair.own.region)
    other = pair.other
    existing = object_key(other)
    assert_denied(lambda: api.list_objects_v2(Bucket=other.bucket, MaxKeys=1))
    # An object that exists, so the refusal is a refusal and not a missing key.
    assert_denied(lambda: api.get_object(Bucket=other.bucket, Key=existing))
    assert_denied(lambda: api.head_object(Bucket=other.bucket, Key=existing))
    assert_denied(lambda: api.get_object(Bucket=other.bucket, Key=other.text_key(uuid.uuid4())))
    assert_denied(
        lambda: api.put_object(
            Bucket=other.bucket,
            Key=other.inbox_key(uuid.uuid4(), uuid.uuid4()),
            Body=b"isolation probe",
        )
    )
    assert_denied(lambda: api.delete_object(Bucket=other.bucket, Key=other.text_key(uuid.uuid4())))


def test_other_tenants_key_is_refused(pair: Pair) -> None:
    api = kms(pair.own.session(), pair.own.region)
    key = pair.other.kms_key_arn
    assert_denied(lambda: api.describe_key(KeyId=key))
    assert_denied(lambda: api.generate_data_key(KeyId=key, KeySpec="AES_256"))
    assert_denied(lambda: api.encrypt(KeyId=key, Plaintext=b"isolation probe"))


def test_other_tenants_vector_index_is_refused(pair: Pair) -> None:
    api = vectors(pair.own.session(), pair.own.region)
    other = pair.other
    own_index = api.get_index(
        vectorBucketName=pair.own.vector_bucket, indexName=pair.own.vector_index
    )
    dimension = own_index["index"]["dimension"]
    bucket, index = other.vector_bucket, other.vector_index
    probe: VectorDataTypeDef = {"float32": [0.0] * dimension}
    assert_denied(lambda: api.get_index(vectorBucketName=bucket, indexName=index))
    assert_denied(lambda: api.list_vectors(vectorBucketName=bucket, indexName=index, maxResults=1))
    assert_denied(
        lambda: api.query_vectors(
            vectorBucketName=bucket, indexName=index, topK=1, queryVector=probe
        )
    )
    assert_denied(
        lambda: api.put_vectors(
            vectorBucketName=bucket,
            indexName=index,
            vectors=[{"key": "isolation-probe", "data": probe}],
        )
    )


def test_other_tenants_face_collection_is_refused(pair: Pair) -> None:
    api = faces(pair.own.session(), pair.own.region)
    collection = pair.other.face_collection
    assert_denied(lambda: api.describe_collection(CollectionId=collection))
    assert_denied(lambda: api.list_faces(CollectionId=collection, MaxResults=1))


# --- 2. The credentials do only what was asked for -------------------------------------------


def test_a_tenant_key_works_only_through_storage(tenant: StorageContext) -> None:
    """Even a tenant's own key cannot be used directly, only by S3 and S3 Vectors for it."""
    api = kms(tenant.session(), tenant.region)
    assert_denied(lambda: api.generate_data_key(KeyId=tenant.kms_key_arn, KeySpec="AES_256"))


def test_upload_access_cannot_read_or_list(
    env: Env, resolve: Resolve, context_a: StorageContext, object_key: ObjectKey
) -> None:
    existing = object_key(context_a)
    upload = resolve(env.tenant_a, StorageAccess.UPLOAD)
    api = s3(upload.session(), upload.region)
    assert_denied(lambda: api.list_objects_v2(Bucket=upload.bucket, MaxKeys=1))
    assert_denied(lambda: api.get_object(Bucket=upload.bucket, Key=existing))
    # Outside inbox/ an upload is refused too.
    assert_denied(
        lambda: api.put_object(
            Bucket=upload.bucket, Key=upload.original_key(uuid.uuid4()), Body=b"isolation probe"
        )
    )


def test_read_access_reads_but_cannot_write(
    env: Env, resolve: Resolve, context_a: StorageContext, object_key: ObjectKey
) -> None:
    existing = object_key(context_a)
    read = resolve(env.tenant_a, StorageAccess.READ)
    api = s3(read.session(), read.region)
    assert_denied(lambda: api.list_objects_v2(Bucket=read.bucket, MaxKeys=1))
    assert api.get_object(Bucket=read.bucket, Key=existing)["Body"].read() == FIXTURE_BODY
    assert_denied(
        lambda: api.put_object(
            Bucket=read.bucket,
            Key=read.inbox_key(uuid.uuid4(), uuid.uuid4()),
            Body=b"isolation probe",
        )
    )
    vector_api = vectors(read.session(), read.region)
    assert_denied(
        lambda: vector_api.put_vectors(
            vectorBucketName=read.vector_bucket,
            indexName=read.vector_index,
            vectors=[{"key": "isolation-probe", "data": {"float32": [0.0]}}],
        )
    )
    assert_denied(
        lambda: faces(read.session(), read.region).describe_collection(
            CollectionId=read.face_collection
        )
    )


@pytest.mark.parametrize("access", [StorageAccess.READ, StorageAccess.UPLOAD])
def test_only_pipeline_sessions_read_quarantine(
    env: Env,
    resolve: Resolve,
    context_a: StorageContext,
    quarantine_key: ObjectKey,
    access: StorageAccess,
) -> None:
    """Condition (c), build step 6: infected files, current or noncurrent, are readable by
    pipeline sessions only. Shown on the quarantine fixture, an object that exists."""
    key = quarantine_key(context_a)
    pipeline = s3(context_a.session(), context_a.region)
    head = pipeline.head_object(Bucket=context_a.bucket, Key=key)
    version = head["VersionId"]
    # The pipeline reads it, by key and by version: the object is there.
    assert pipeline.get_object(Bucket=context_a.bucket, Key=key, VersionId=version)["Body"].read()

    session = resolve(env.tenant_a, access)
    api = s3(session.session(), session.region)
    assert_denied(lambda: api.get_object(Bucket=session.bucket, Key=key))
    assert_denied(lambda: api.get_object(Bucket=session.bucket, Key=key, VersionId=version))
    assert_denied(lambda: api.head_object(Bucket=session.bucket, Key=key))
    assert_denied(lambda: api.get_object_tagging(Bucket=session.bucket, Key=key))


@pytest.mark.parametrize("access", [StorageAccess.READ, StorageAccess.UPLOAD])
def test_only_pipeline_sessions_read_the_inbox(
    env: Env,
    resolve: Resolve,
    context_a: StorageContext,
    inbox_fixture: Callable[[StorageContext], InboxFixture],
    access: StorageAccess,
) -> None:
    """Condition (c): unscanned uploads, current or noncurrent, are readable by pipeline
    sessions only.

    Shown on the inbox fixture, an object with two versions. The pipeline session reads both
    (the control: they exist). Every other read must be refused by the session policy for
    the action it needs, s3:GetObject or s3:GetObjectVersion. S3 refuses a missing key for
    s3:ListBucket instead (also checked here), so that reason proves the object was there.
    """
    fixture = inbox_fixture(context_a)
    key, bucket = fixture.key, context_a.bucket
    assert fixture.current != fixture.noncurrent
    pipeline = s3(context_a.session(), context_a.region)
    assert pipeline.head_object(Bucket=bucket, Key=key)["VersionId"] == fixture.current
    for version in (fixture.current, fixture.noncurrent):
        read = pipeline.get_object(Bucket=bucket, Key=key, VersionId=version)
        assert read["VersionId"] == version and read["Body"].read()

    session = resolve(env.tenant_a, access)
    assert session.bucket == bucket
    api = s3(session.session(), session.region)
    current = assert_denied(lambda: api.get_object(Bucket=bucket, Key=key))
    assert SESSION_POLICY_REFUSAL in current, current
    for version in (fixture.current, fixture.noncurrent):
        by_version = assert_denied(
            functools.partial(api.get_object, Bucket=bucket, Key=key, VersionId=version)
        )
        assert VERSION_REFUSAL in by_version, (version, by_version)
    assert_denied(lambda: api.head_object(Bucket=bucket, Key=key))
    assert_denied(lambda: api.get_object_tagging(Bucket=bucket, Key=key))

    # The reason tells an existing object from a missing one.
    missing = context_a.inbox_key(uuid.uuid4(), uuid.uuid4())
    absent = assert_denied(lambda: api.get_object(Bucket=bucket, Key=missing))
    assert LIST_REFUSAL in absent and SESSION_POLICY_REFUSAL not in absent, absent


def test_a_tenant_session_cannot_start_another_session(env: Env, pair: Pair) -> None:
    api = sts(pair.own.session(), env.region)
    assert_denied(
        lambda: api.assume_role(
            RoleArn=env.tenant_role_arn,
            RoleSessionName="isolation-probe",
            Tags=[
                {"Key": TENANT_TAG, "Value": str(pair.other.tenant_id)},
                {"Key": BUCKET_TAG, "Value": pair.other.bucket},
                {"Key": VECTOR_BUCKET_TAG, "Value": pair.other.vector_bucket},
            ],
            SourceIdentity=pair.own.source_identity,
        )
    )


@pytest.mark.parametrize("target", ["own", "other"])
def test_a_tenant_session_cannot_change_key_tags(pair: Pair, target: str) -> None:
    """The tenant role's policy matches a key by its tenant_id tag."""
    api = kms(pair.own.session(), pair.own.region)
    key = pair.own.kms_key_arn if target == "own" else pair.other.kms_key_arn
    assert_denied(
        lambda: api.tag_resource(KeyId=key, Tags=[{"TagKey": PROBE_TAG, "TagValue": "x"}])
    )
    assert_denied(lambda: api.untag_resource(KeyId=key, TagKeys=[PROBE_TAG]))


def test_a_tenant_session_cannot_change_other_tags(env: Env, tenant: StorageContext) -> None:
    session = tenant.session()
    assert_denied(
        lambda: s3(session, tenant.region).put_bucket_tagging(
            Bucket=tenant.bucket, Tagging={"TagSet": [{"Key": PROBE_TAG, "Value": "x"}]}
        )
    )
    assert_denied(
        lambda: vectors(session, tenant.region).tag_resource(
            resourceArn=vector_bucket_arn(env, tenant), tags={PROBE_TAG: "x"}
        )
    )
    assert_denied(
        lambda: faces(session, tenant.region).tag_resource(
            ResourceArn=collection_arn(env, tenant), Tags={PROBE_TAG: "x"}
        )
    )


@pytest.mark.parametrize("function", ["invite_function", "api_cognito_function"])
def test_a_tenant_session_cannot_invoke_the_cognito_admin_functions(
    env: Env, tenant: StorageContext, function: str
) -> None:
    api = lambda_(tenant.session(), env.region)
    assert_denied(
        lambda: api.invoke(
            FunctionName=getattr(env, function), Payload=json.dumps({"operation": "probe"}).encode()
        )
    )


# --- 3. The runner's role: allowed by IAM, refused by the resources ---------------------------


def test_only_the_tss_can_assume_the_tenant_role(
    env: Env, runner: boto3.Session, tenant: StorageContext
) -> None:
    """The runner's policy allows this AssumeRole; the tenant role's trust policy does not."""
    api = sts(runner, env.region)
    assert_denied(
        lambda: api.assume_role(
            RoleArn=env.tenant_role_arn,
            RoleSessionName="isolation-probe",
            DurationSeconds=900,
            Tags=[
                {"Key": TENANT_TAG, "Value": str(tenant.tenant_id)},
                {"Key": BUCKET_TAG, "Value": tenant.bucket},
                {"Key": VECTOR_BUCKET_TAG, "Value": tenant.vector_bucket},
            ],
            SourceIdentity=f"{env.service}.probe",
        )
    )
    assert_denied(
        lambda: api.assume_role(RoleArn=env.tenant_role_arn, RoleSessionName="isolation-probe")
    )


def test_bucket_policy_refuses_the_runner(
    runner: boto3.Session, tenant: StorageContext, object_key: ObjectKey
) -> None:
    existing = object_key(tenant)
    api = s3(runner, tenant.region)
    assert_denied(lambda: api.list_objects_v2(Bucket=tenant.bucket, MaxKeys=1))
    assert_denied(lambda: api.get_object(Bucket=tenant.bucket, Key=existing))
    assert_denied(lambda: api.head_object(Bucket=tenant.bucket, Key=existing))
    assert_denied(
        lambda: api.put_object(
            Bucket=tenant.bucket,
            Key=tenant.inbox_key(uuid.uuid4(), uuid.uuid4()),
            Body=b"isolation probe",
        )
    )
    assert_denied(lambda: api.get_bucket_policy(Bucket=tenant.bucket))
    assert_denied(
        lambda: api.put_bucket_tagging(
            Bucket=tenant.bucket, Tagging={"TagSet": [{"Key": PROBE_TAG, "Value": "x"}]}
        )
    )


def test_key_policy_refuses_the_runner(runner: boto3.Session, tenant: StorageContext) -> None:
    api = kms(runner, tenant.region)
    key = tenant.kms_key_arn
    assert_denied(lambda: api.generate_data_key(KeyId=key, KeySpec="AES_256"))
    assert_denied(lambda: api.encrypt(KeyId=key, Plaintext=b"isolation probe"))
    assert_denied(
        lambda: api.tag_resource(KeyId=key, Tags=[{"TagKey": PROBE_TAG, "TagValue": "x"}])
    )
    assert_denied(lambda: api.untag_resource(KeyId=key, TagKeys=[PROBE_TAG]))


def test_the_runner_cannot_read_tenant_vectors(
    runner: boto3.Session, tenant: StorageContext
) -> None:
    """The vector bucket's policy admits only the tenant role and the provisioning role."""
    api = vectors(runner, tenant.region)
    assert_denied(
        lambda: api.list_vectors(
            vectorBucketName=tenant.vector_bucket,
            indexName=tenant.vector_index,
            maxResults=1,
            returnData=True,
        )
    )


def test_the_s3vectors_endpoint_refuses_what_its_policy_does_not_name(
    env: Env, runner: boto3.Session
) -> None:
    """The VPC's S3 Vectors endpoint admits tenant vector buckets only (stage 4a, N1). This
    role's own IAM policy allows it to read the settings of one index in a vector bucket that
    is no tenant's and does not exist, so the endpoint's policy is the only thing left to
    refuse that call, and AWS says which policy refused."""
    api = vectors(runner, env.region)
    with pytest.raises(ClientError) as refused:
        api.get_index(vectorBucketName=env.vectors_check_bucket, indexName=env.vectors_check_index)
    error = refused.value.response.get("Error", {})
    assert error.get("Code") == "AccessDeniedException", error.get("Code")
    assert "VPC endpoint policy" in str(error.get("Message")), error.get("Message")
    # No tenant's: the name fits no tenant bucket's pattern.
    assert not env.vectors_check_bucket.startswith(f"{env.name_prefix}-t-")


@pytest.mark.parametrize("function", ["invite_function", "api_cognito_function"])
def test_the_runner_cannot_invoke_the_cognito_admin_functions(
    env: Env, runner: boto3.Session, function: str
) -> None:
    """Only the provisioning role may invoke the step 4 function; only the API and the seed
    Lambda the API's (build step 5)."""
    api = lambda_(runner, env.region)
    assert_denied(
        lambda: api.invoke(
            FunctionName=getattr(env, function), Payload=json.dumps({"operation": "probe"}).encode()
        )
    )


# --- 3. The chat log (owner, 2026-12-07) -----------------------------------------------------


def test_chat_access_writes_under_chat_only(
    env: Env, resolve: Resolve, context_a: StorageContext, object_key: ObjectKey
) -> None:
    """The API's `chat` session writes under chat/ in its own tenant's bucket and nowhere
    else, and reads nothing. Its one write is a fixture under the reserved ID, overwritten on
    every run (kept by Object Lock, never processed)."""
    existing = object_key(context_a)
    chat = resolve(env.tenant_a, StorageAccess.CHAT)
    api = s3(chat.session(), chat.region)
    fixture = keys.isolation_fixture_chat_key()
    api.put_object(Bucket=chat.bucket, Key=fixture, Body=b'{"isolation": "probe"}')
    assert_denied(lambda: api.get_object(Bucket=chat.bucket, Key=fixture))
    assert_denied(lambda: api.get_object(Bucket=chat.bucket, Key=existing))
    assert_denied(lambda: api.list_objects_v2(Bucket=chat.bucket, MaxKeys=1))
    assert_denied(
        lambda: api.put_object(
            Bucket=chat.bucket, Key=chat.original_key(uuid.uuid4()), Body=b"isolation probe"
        )
    )
    assert_denied(
        lambda: api.put_object(
            Bucket=chat.bucket,
            Key=chat.inbox_key(uuid.uuid4(), uuid.uuid4()),
            Body=b"isolation probe",
        )
    )


def test_chat_access_is_refused_in_the_other_tenants_bucket(
    env: Env, resolve: Resolve, context_b: StorageContext
) -> None:
    chat = resolve(env.tenant_a, StorageAccess.CHAT)
    api = s3(chat.session(), chat.region)
    assert_denied(
        lambda: api.put_object(
            Bucket=context_b.bucket,
            Key=keys.chat_key(uuid.uuid4(), uuid.uuid4()),
            Body=b"isolation probe",
        )
    )
