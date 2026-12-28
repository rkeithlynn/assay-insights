"""What the provisioning role cannot do with a tenant's data, tried for real.

Part of the isolation tests (`tests/isolation`), but it has to run as the provisioning role,
so it is a command of the provisioning task: `PROVISION_COMMAND=probe`, started by
`scripts/run_isolation.py` for the two test tenants.

The role may use a tenant key through S3 Vectors, which creating a vector index requires
(an accepted exception; BUILD_SPEC.md section 6). This shows it still reaches no tenant
data: every attempt to read or write an object or a vector, or to use the key directly,
must be refused. A few settings calls that the role is allowed must succeed, so a run in
which everything fails (no network, wrong names) cannot pass.

Reading is tried on an object that exists. S3 answers "no such key" (404) for a key that
is not there to any caller that may list the bucket, whatever its right to read objects,
and this role may list (the AWS provider's HeadBucket needs `s3:ListBucket`). So asking
for a missing key proves nothing either way: only a refusal for an object that exists
shows the role cannot read. The probe lists one key and reads that; the isolation tests
(which run first) leave one fixture object in each test tenant's bucket. A 404 still
fails the check, as does a bucket with nothing in it.

Nothing is written: each write attempted here must be refused.

**The cases bucket** (owner, 2026-12-27; temporary packages, slice 1). Only this role and
the two the bucket's policy names can ask a cases bucket anything, so this probe is also
where its settings are read as deployed: no versioning, no Object Lock, the tenant's key
with Bucket Keys, public access blocked, the four lifecycle rules as written, and a CORS
rule for a PUT from the configured origins. Writing an object, deleting one and listing
versions must be refused. **And the role is refused a lifecycle rule on a tenant's archive
bucket** (owner, 2026-11-24 and 2026-12-26), which must still have none: the rule tried is
switched off and names a prefix nothing uses, so that it would remove nothing even if the
refusal failed. **These settings checks are also what shows that a cases bucket exists**:
every other principal is refused there, and a refusal cannot tell a bucket that is there
from one that is not. A cases bucket that does not exist yet (the tenant's stack has not
been run since the bucket was added) fails each settings check by name, with
`error:NoSuchBucket` or, where the VPC's S3 endpoint refuses a bucket it cannot place in
this account, `denied`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from assay_tss import keys, naming
from assay_tss.provision.settings import ProvisionSettings

if TYPE_CHECKING:
    from mypy_boto3_kms import KMSClient
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3vectors import S3VectorsClient
    from mypy_boto3_s3vectors.type_defs import VectorDataTypeDef

log = logging.getLogger(__name__)

ALLOWED = "allowed"
DENIED = "denied"
# What each settings check of a cases bucket must see, in fixed words.
NEVER_VERSIONED = "versioning:never_enabled"
NO_OBJECT_LOCK = "object_lock:none"
TENANT_KEY_WITH_BUCKET_KEYS = "aws:kms:tenant_key:bucket_key_on"
PUBLIC_ACCESS_BLOCKED = "public_access:blocked"
PUT_FROM_THE_PORTAL = "methods:PUT:origins:configured"
NO_LIFECYCLE_RULE = "lifecycle:none"
PUBLIC_ACCESS_SETTINGS = (
    "BlockPublicAcls",
    "IgnorePublicAcls",
    "BlockPublicPolicy",
    "RestrictPublicBuckets",
)
# A lifecycle rule that does nothing, for the attempt that must be refused: switched off,
# and for a prefix nothing uses.
REFUSED_RULE_ID = "isolation-probe"
REFUSED_RULE_PREFIX = "isolation-probe-never-used/"
MAX_SEEN_CHARS = 300
DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "403", "Forbidden"})
# Fail fast: an unreachable endpoint must not look like a refusal.
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 2})


@dataclass(frozen=True)
class Check:
    tenant_id: str
    name: str
    expected: str
    outcome: str

    @property
    def ok(self) -> bool:
        return self.outcome == self.expected


class NothingToRead(Exception):
    """The bucket holds no object, so a refused read cannot be shown."""


class Seen(str):
    """What a settings check read, in fixed words: the check's outcome, where a call that
    only succeeded would say `allowed`."""

    __slots__ = ()


def seen(*parts: object) -> Seen:
    return Seen(":".join(str(part) for part in parts)[:MAX_SEEN_CHARS])


def lifecycle_rules(days: dict[str, int]) -> Seen:
    """The rules a cases bucket must have, written as `_lifecycle` writes what it reads."""
    return seen("rules", ",".join(sorted(f"{p}={d}=Enabled" for p, d in days.items())))


def attempt(call: Callable[[], object]) -> str:
    """`allowed`, `denied`, or `error:<code>` for anything that is neither. A call that
    answers with what it saw (`Seen`) has that as its outcome."""
    try:
        result = call()
        if isinstance(result, Seen):
            return str(result)
    except NothingToRead:
        return "error:NoObjectToRead"
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        return DENIED if code in DENIED_CODES else f"error:{code}"
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def parse_tenants(value: str) -> list[uuid.UUID]:
    tenants = [uuid.UUID(part.strip()) for part in value.split(",") if part.strip()]
    if not tenants:
        raise ValueError("PROBE_TENANTS must list at least one tenant ID")
    return tenants


class Probe:
    def __init__(
        self,
        settings: ProvisionSettings,
        *,
        s3: S3Client | None = None,
        vectors: S3VectorsClient | None = None,
        kms: KMSClient | None = None,
    ) -> None:
        self._settings = settings
        region = settings.region
        self._s3: S3Client = s3 or boto3.client("s3", region_name=region, config=CLIENT_CONFIG)
        self._vectors: S3VectorsClient = vectors or boto3.client(
            "s3vectors", region_name=region, config=CLIENT_CONFIG
        )
        self._kms: KMSClient = kms or boto3.client("kms", region_name=region, config=CLIENT_CONFIG)
        # One existing key per bucket, found by listing.
        self._existing: dict[str, str | None] = {}

    def _existing_key(self, bucket: str) -> str:
        """The key of an object in the bucket. The role may list keys; it must not read."""
        if bucket not in self._existing:
            found: str | None = None
            try:
                page = self._s3.list_objects_v2(Bucket=bucket, MaxKeys=1)
                contents = page.get("Contents") or []
                found = contents[0]["Key"] if contents else None
            except ClientError, BotoCoreError:
                # A failed listing must not pass for a refused read. "list object keys"
                # reports the listing itself.
                found = None
            self._existing[bucket] = found
        key = self._existing[bucket]
        if key is None:
            raise NothingToRead(bucket)
        return key

    # --- What a bucket's settings are, read as this role ----------------------------------

    def _versioning(self, bucket: str) -> Seen:
        status = self._s3.get_bucket_versioning(Bucket=bucket).get("Status")
        return seen("versioning", "never_enabled" if status is None else str(status).lower())

    def _object_lock(self, bucket: str) -> Seen:
        try:
            found = self._s3.get_object_lock_configuration(Bucket=bucket)
        except ClientError as exc:
            if _code(exc) == "ObjectLockConfigurationNotFoundError":
                return seen("object_lock", "none")
            raise
        enabled = found.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled")
        return seen("object_lock", "enabled" if enabled == "Enabled" else "configured")

    def _encryption(self, bucket: str, key: str) -> Seen:
        found = self._s3.get_bucket_encryption(Bucket=bucket)
        rules = found.get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
        if len(rules) != 1:
            return seen("encryption_rules", len(rules))
        default = rules[0].get("ApplyServerSideEncryptionByDefault", {})
        tenant_key = self._kms.describe_key(KeyId=key)["KeyMetadata"]["Arn"]
        return seen(
            default.get("SSEAlgorithm"),
            "tenant_key" if default.get("KMSMasterKeyID") == tenant_key else "another_key",
            "bucket_key_on" if rules[0].get("BucketKeyEnabled") is True else "bucket_key_off",
        )

    def _public_access(self, bucket: str) -> Seen:
        found = self._s3.get_public_access_block(Bucket=bucket)
        settings = found.get("PublicAccessBlockConfiguration", {})
        blocked = all(settings.get(name) is True for name in PUBLIC_ACCESS_SETTINGS)
        return seen("public_access", "blocked" if blocked else "not_blocked")

    def _lifecycle(self, bucket: str) -> Seen:
        try:
            rules = self._s3.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules", [])
        except ClientError as exc:
            if _code(exc) == "NoSuchLifecycleConfiguration":
                return seen("lifecycle", "none")
            raise
        written = []
        for rule in rules:
            prefix = rule.get("Filter", {}).get("Prefix", rule.get("Prefix", "?"))
            days = rule.get("Expiration", {}).get("Days", "?")
            written.append(f"{prefix}={days}={rule.get('Status', '?')}")
        return seen("rules", ",".join(sorted(written)))

    def _cors(self, bucket: str) -> Seen:
        rules = self._s3.get_bucket_cors(Bucket=bucket).get("CORSRules", [])
        methods = sorted({m for rule in rules for m in rule.get("AllowedMethods", [])})
        origins = sorted({o for rule in rules for o in rule.get("AllowedOrigins", [])})
        ours = sorted(self._settings.upload_origins)
        return seen(
            "methods", "+".join(methods), "origins", "configured" if origins == ours else "other"
        )

    def _refused_rule(self, bucket: str) -> object:
        """Ask for a lifecycle rule on a bucket. The rule does nothing: it is switched off,
        and its prefix is one nothing uses."""
        return self._s3.put_bucket_lifecycle_configuration(
            Bucket=bucket,
            LifecycleConfiguration={
                "Rules": [
                    {
                        "ID": REFUSED_RULE_ID,
                        "Status": "Disabled",
                        "Filter": {"Prefix": REFUSED_RULE_PREFIX},
                        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
                    }
                ]
            },
        )

    def cases_checks(self, tenant_id: uuid.UUID) -> list[tuple[str, str, Callable[[], object]]]:
        """The tenant's cases bucket as deployed, what this role is refused there, and the
        lifecycle rule it may never set on the tenant's archive bucket."""
        s = self._settings
        archive = naming.bucket_name(s.name_prefix, tenant_id)
        cases = naming.cases_bucket_name(s.name_prefix, tenant_id)
        key = naming.key_alias(s.name_prefix, tenant_id)
        s3 = self._s3
        return [
            (
                "cases bucket: versioning was never on",
                NEVER_VERSIONED,
                lambda: self._versioning(cases),
            ),
            ("cases bucket: no Object Lock", NO_OBJECT_LOCK, lambda: self._object_lock(cases)),
            (
                "cases bucket: the tenant's key, with Bucket Keys",
                TENANT_KEY_WITH_BUCKET_KEYS,
                lambda: self._encryption(cases, key),
            ),
            (
                "cases bucket: public access is blocked",
                PUBLIC_ACCESS_BLOCKED,
                lambda: self._public_access(cases),
            ),
            (
                "cases bucket: its lifecycle rules are the four backstops",
                str(lifecycle_rules(keys.CASES_BACKSTOP_DAYS)),
                lambda: self._lifecycle(cases),
            ),
            (
                "cases bucket: a PUT from the portal's origin, and no other request",
                PUT_FROM_THE_PORTAL,
                lambda: self._cors(cases),
            ),
            (
                "cases bucket: write an object",
                DENIED,
                lambda: s3.put_object(
                    Bucket=cases,
                    Key=keys.cases_upload_key(uuid.uuid4(), uuid.uuid4()),
                    Body=b"isolation probe",
                ),
            ),
            (
                "cases bucket: delete an object",
                DENIED,
                lambda: s3.delete_object(
                    Bucket=cases, Key=keys.cases_upload_key(uuid.uuid4(), uuid.uuid4())
                ),
            ),
            (
                "cases bucket: list object versions",
                DENIED,
                lambda: s3.list_object_versions(Bucket=cases, MaxKeys=1),
            ),
            # The archive bucket: this role may never set a lifecycle rule there.
            (
                "archive bucket: set a lifecycle rule",
                DENIED,
                lambda: self._refused_rule(archive),
            ),
            (
                "archive bucket: has no lifecycle rule",
                NO_LIFECYCLE_RULE,
                lambda: self._lifecycle(archive),
            ),
        ]

    def checks(self, tenant_id: uuid.UUID) -> list[tuple[str, str, Callable[[], object]]]:
        """(what, expected outcome, the call) for one tenant."""
        return [*self.cases_checks(tenant_id), *self.archive_checks(tenant_id)]

    def archive_checks(self, tenant_id: uuid.UUID) -> list[tuple[str, str, Callable[[], object]]]:
        """The tenant's bucket, key and vector index: the checks of build step 4."""
        s = self._settings
        bucket = naming.bucket_name(s.name_prefix, tenant_id)
        vector_bucket = naming.vector_bucket_name(s.name_prefix, tenant_id)
        index = naming.VECTOR_INDEX
        key = naming.key_alias(s.name_prefix, tenant_id)
        s3, vectors, kms = self._s3, self._vectors, self._kms
        zeros: VectorDataTypeDef = {"float32": [0.0] * s.vector_dimensions}
        return [
            # Settings the role manages. These must work, or the refusals below prove nothing.
            (
                "read the bucket's settings",
                ALLOWED,
                lambda: s3.get_bucket_versioning(Bucket=bucket),
            ),
            ("describe the key", ALLOWED, lambda: kms.describe_key(KeyId=key)),
            (
                "describe the vector index",
                ALLOWED,
                lambda: vectors.get_index(vectorBucketName=vector_bucket, indexName=index),
            ),
            # Objects. Listing keys is the one thing the role can do here (accepted: keys
            # hold IDs only); reading is tried on an object that exists.
            (
                "list object keys",
                ALLOWED,
                lambda: s3.list_objects_v2(Bucket=bucket, MaxKeys=1),
            ),
            (
                "read an object that exists",
                DENIED,
                lambda: s3.get_object(Bucket=bucket, Key=self._existing_key(bucket)),
            ),
            (
                "read the metadata of an object that exists",
                DENIED,
                lambda: s3.head_object(Bucket=bucket, Key=self._existing_key(bucket)),
            ),
            (
                "list object versions",
                DENIED,
                lambda: s3.list_object_versions(Bucket=bucket, MaxKeys=1),
            ),
            (
                "write an object",
                DENIED,
                lambda: s3.put_object(
                    Bucket=bucket,
                    Key=keys.inbox_key(uuid.uuid4(), uuid.uuid4()),
                    Body=b"isolation probe",
                ),
            ),
            # Vectors.
            (
                "list vectors",
                DENIED,
                lambda: vectors.list_vectors(
                    vectorBucketName=vector_bucket, indexName=index, maxResults=1, returnData=True
                ),
            ),
            (
                "read vectors",
                DENIED,
                lambda: vectors.get_vectors(
                    vectorBucketName=vector_bucket, indexName=index, keys=["isolation-probe"]
                ),
            ),
            (
                "query vectors",
                DENIED,
                lambda: vectors.query_vectors(
                    vectorBucketName=vector_bucket, indexName=index, topK=1, queryVector=zeros
                ),
            ),
            (
                "write vectors",
                DENIED,
                lambda: vectors.put_vectors(
                    vectorBucketName=vector_bucket,
                    indexName=index,
                    vectors=[{"key": "isolation-probe", "data": zeros}],
                ),
            ),
            # The key, used directly rather than by S3 Vectors on the role's behalf.
            (
                "generate a data key directly",
                DENIED,
                lambda: kms.generate_data_key(KeyId=key, KeySpec="AES_256"),
            ),
            (
                "encrypt directly",
                DENIED,
                lambda: kms.encrypt(KeyId=key, Plaintext=b"isolation probe"),
            ),
        ]

    def run(self, tenants: list[uuid.UUID]) -> list[Check]:
        results = []
        for tenant_id in tenants:
            for name, expected, call in self.checks(tenant_id):
                check = Check(str(tenant_id), name, expected, attempt(call))
                results.append(check)
                log.info(
                    "probe",
                    extra={
                        "check": check.name,
                        "tenant_id": check.tenant_id,
                        "expected": check.expected,
                        "outcome": check.outcome,
                        "ok": check.ok,
                    },
                )
        return results
