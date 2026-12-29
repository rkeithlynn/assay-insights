"""A tenant's cases bucket, against the real account (temporary packages, slice 1; owner,
2026-12-27).

The cases bucket (`<prefix>-c-<8 hex>`) holds what is uploaded for a draft package and what
is made from it. Only the kinds of session bound to one package reach it (`test_packages.py`),
so every other kind must be refused everything there. These tests
show that, as each kind of session the runner may ask for, in both test tenants:

1. a session of any kind is refused reading, writing, deleting and listing in its own
   tenant's cases bucket (its session policy names the tenant's bucket and nothing else);
2. a tenant's session is refused the other tenant's cases bucket;
3. the runner's own role, whose IAM policy allows it, is refused too: by the cases bucket's
   own policy.

**These tests cannot show that a cases bucket exists.** Every principal this Lambda can be is
refused there, and from inside the VPC a request for a bucket that does not exist may be
refused as well (the S3 endpoint's policy admits this account's buckets, and a bucket that
is not there is nobody's). So a refusal here is evidence only together with the
provisioning role's probe (`assay_tss.provision.probe`), which reads each cases bucket's
settings and fails, by name, if the bucket is not there: that is the positive control. If S3
does say that a bucket does not exist, these tests fail and say what to run.

**One object is there while these tests run** (owner, 2026-12-28), in each test tenant's cases
bucket: the read that must be refused is tried on it, because S3 also refuses a key that is
not there, to a caller that may not list, and that says nothing about the read. It is written
and removed by the two package-bound kinds of session (`an_uploaded_file`), which none of the
sessions tried here is. Every write tried here must be refused. What the bucket's settings are
as deployed is read by the same probe: the bucket's policy admits no other role that could
read them.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, cast

import boto3
import pytest
from botocore.exceptions import ClientError

from assay_tss import keys, naming
from assay_tss.client import TssClient
from assay_tss.models import StorageAccess, StorageContext
from tests.isolation.conftest import (
    DENIED_CODES,
    MISSING_BUCKET_CODES,
    NO_CASES_BUCKET,
    Env,
    Pair,
    an_uploaded_file,
    client,
    refused_read,
)

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

Resolve = Callable[[uuid.UUID, StorageAccess], StorageContext]

# Every kind of session the runner may ask the storage service for (infra: RUNNER_ACCESS).
SESSION_KINDS = (
    StorageAccess.PIPELINE,
    StorageAccess.READ,
    StorageAccess.UPLOAD,
    StorageAccess.CHAT,
    StorageAccess.VECTOR_CLEANUP,
)


def s3(session: boto3.Session, region: str) -> S3Client:
    return cast("S3Client", client(session, "s3", region))


def cases_bucket(env: Env, tenant_id: uuid.UUID) -> str:
    return naming.cases_bucket_name(env.name_prefix, tenant_id)


def a_key() -> str:
    """A key no object has: two new IDs under uploads/."""
    return keys.cases_upload_key(uuid.uuid4(), uuid.uuid4())


def refused(call: Callable[[], object]) -> None:
    """The call must be refused: not allowed, and not answered any other way. An answer
    that the bucket does not exist fails with what to run."""
    try:
        call()
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in MISSING_BUCKET_CODES:
            pytest.fail(NO_CASES_BUCKET)
        assert code in DENIED_CODES, f"expected access denied, got {code!r}"
        return
    pytest.fail("the call was allowed in a cases bucket, where nothing of today's may be")


@pytest.fixture(scope="module", autouse=True)
def an_object_is_there(env: Env, tss: TssClient) -> Iterator[None]:
    """One object in each test tenant's cases bucket while these tests run, for the read."""
    with an_uploaded_file(env, tss, env.tenant_a), an_uploaded_file(env, tss, env.tenant_b):
        yield


def refused_everything(api: S3Client, bucket: str, *, named: bool) -> None:
    """Reading, writing, deleting and listing, each refused. The read is of an object that is
    there (`an_object_is_there`); `named`: S3 must say that it refused the read."""
    there = keys.isolation_fixture_cases_key()
    refused_read(lambda: api.get_object(Bucket=bucket, Key=there), "the read", named=named)
    refused(lambda: api.put_object(Bucket=bucket, Key=a_key(), Body=b"isolation probe"))
    refused(lambda: api.delete_object(Bucket=bucket, Key=a_key()))
    refused(lambda: api.list_objects_v2(Bucket=bucket, MaxKeys=1))
    refused(lambda: api.list_object_versions(Bucket=bucket, MaxKeys=1))


@pytest.fixture(params=["tenant-a", "tenant-b"])
def tenant_id(request: pytest.FixtureRequest, env: Env) -> uuid.UUID:
    return env.tenant_a if request.param == "tenant-a" else env.tenant_b


@pytest.mark.parametrize("access", SESSION_KINDS, ids=lambda access: str(access.value))
def test_no_session_of_today_reaches_its_own_tenants_cases_bucket(
    env: Env, resolve: Resolve, tenant_id: uuid.UUID, access: StorageAccess
) -> None:
    """The tenant role's template names the cases bucket by the session's fourth tag, and
    every session's own policy narrows the role to the tenant's bucket: so nothing of the
    cases bucket is left to any of them."""
    context = resolve(tenant_id, access)
    api = s3(context.session(), context.region)
    refused_everything(api, cases_bucket(env, tenant_id), named=True)


def test_a_tenants_session_is_refused_the_other_tenants_cases_bucket(env: Env, pair: Pair) -> None:
    api = s3(pair.own.session(), pair.own.region)
    refused_everything(api, cases_bucket(env, pair.other.tenant_id), named=False)


def test_a_cases_buckets_own_policy_refuses_the_runner(
    env: Env, runner: boto3.Session, tenant_id: uuid.UUID
) -> None:
    """The runner's IAM policy allows these four actions on cases buckets, so the bucket's
    own policy is what refuses them: it admits the tenant role tagged for its tenant, the
    scan role and the provisioning role, and nobody else."""
    refused_everything(s3(runner, env.region), cases_bucket(env, tenant_id), named=False)
