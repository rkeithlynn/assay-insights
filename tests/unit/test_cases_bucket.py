"""A tenant's cases bucket: its name, its keys, the tenant role's fourth session tag, the
role's template and the bucket's own policy (temporary packages, slice 1; owner, 2026-12-27).

The cases bucket holds what is uploaded for a draft package and what is made from it, for
the tenant's period and no longer. **In slice 1 nothing uses it**: no kind of storage
session has a statement for it. These tests hold:

- its name is the tenant's, by the same 8 hex digits, and no pattern for a tenant's other
  resources matches it;
- the trust policy admits the fourth tag only when it names a cases bucket, and still admits
  a session without it;
- the role's template gives the cases bucket to the session's fourth tag and to nothing else;
- no session policy of today names a cases bucket;
- the bucket's own policy, evaluated statement by statement for each role.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import sys
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_tss import keys, naming, policies
from assay_tss.models import (
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    PACKAGE_RECORD_REMOVAL,
    REQUESTABLE_ACCESS,
    IsolationMode,
    StorageAccess,
    TenantStorageProfile,
)
from assay_tss.policies import Principals
from assay_tss.provision import program, update
from assay_tss.provision.stack import PlannedChange

REGION = "us-east-1"
ACCOUNT = "000000000000"
PREFIX = "assay-dev"
TENANT_A = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
TENANT_B = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000002")
ROLE = f"arn:aws:iam::{ACCOUNT}:role"
PRINCIPALS = Principals(
    tenant_role_arn=f"{ROLE}/assay-dev-tenant",
    break_glass_role_arn=f"{ROLE}/assay-dev-break-glass",
    provisioning_role_arn=f"{ROLE}/provisioning",
    scan_role_arn=f"{ROLE}/scan",
)
CASES_A = "assay-dev-c-aaaaaaaa"
ARN_A = f"arn:aws:s3:::{CASES_A}"
ROOT = Path(__file__).resolve().parents[2]


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def by_sid(policy: dict[str, Any], sid: str) -> dict[str, Any]:
    [statement] = [s for s in policy["Statement"] if s.get("Sid") == sid]
    found: dict[str, Any] = statement
    return found


def profile(tenant_id: uuid.UUID) -> TenantStorageProfile:
    slug = f"{PREFIX}-t-{tenant_id.hex[:8]}"
    return TenantStorageProfile(
        tenant_id=tenant_id,
        mode=IsolationMode.DEDICATED,
        bucket=slug,
        kms_key_arn=f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{tenant_id}",
        role_arn=PRINCIPALS.tenant_role_arn,
        vector_bucket=f"{slug}-vectors",
        vector_index="documents",
        region=REGION,
    )


# --- The name ---------------------------------------------------------------------------------


def test_a_cases_bucket_is_named_for_its_tenant_by_the_same_eight_hex_digits() -> None:
    assert naming.cases_bucket_name(PREFIX, TENANT_A) == CASES_A
    assert naming.cases_bucket_of(naming.bucket_name(PREFIX, TENANT_A)) == CASES_A
    assert naming.cases_bucket_name(PREFIX, TENANT_A) != naming.cases_bucket_name(PREFIX, TENANT_B)
    # Never the customer's name: the prefix, a letter and hex digits.
    assert f"{PREFIX}-c-{TENANT_A.hex[:8]}" == CASES_A


@pytest.mark.parametrize(
    "not_a_tenant_bucket",
    [
        "assay-dev-t-aaaaaaaa-vectors",
        "assay-dev-c-aaaaaaaa",
        "assay-dev-provision-state",
        "assay-dev-t-AAAAAAAA",
        "assay-dev-t-aaaaaaa",
        "assay-dev-t-aaaaaaaaa",
        "assay-dev-t-aaaaaaaa/x",
        "",
    ],
)
def test_only_a_tenant_buckets_name_has_a_cases_bucket(not_a_tenant_bucket: str) -> None:
    with pytest.raises(ValueError, match="not a tenant bucket"):
        naming.cases_bucket_of(not_a_tenant_bucket)


def test_no_pattern_for_a_tenants_other_resources_matches_a_cases_bucket_and_the_reverse() -> None:
    """Every existing statement that names tenant resources says `<prefix>-t-*`. A cases
    bucket must be in none of them: what reaches it is only what was written for it."""
    tenant, cases = naming.tenant_pattern(PREFIX), naming.cases_pattern(PREFIX)
    assert (tenant, cases) == ("assay-dev-t-*", "assay-dev-c-*")
    for tenant_id in (TENANT_A, TENANT_B):
        name = naming.cases_bucket_name(PREFIX, tenant_id)
        assert fnmatch.fnmatchcase(name, cases)
        assert not fnmatch.fnmatchcase(name, tenant)
        assert not fnmatch.fnmatchcase(name, tenant + naming.VECTOR_BUCKET_SUFFIX)
        for other in (
            naming.bucket_name(PREFIX, tenant_id),
            naming.vector_bucket_name(PREFIX, tenant_id),
            naming.face_collection_id(PREFIX, tenant_id),
        ):
            assert not fnmatch.fnmatchcase(other, cases), other


# --- The keys ---------------------------------------------------------------------------------


def test_an_uploaded_files_key_is_two_ids_and_no_name() -> None:
    package, file = uuid.uuid4(), uuid.uuid4()
    assert keys.cases_upload_key(package, file) == f"uploads/{package}/{file}"
    for reserved in ((keys.RESERVED_DOCUMENT_ID, file), (package, keys.RESERVED_DOCUMENT_ID)):
        with pytest.raises(keys.ReservedId):
            keys.cases_upload_key(*reserved)
    with pytest.raises(keys.InvalidKeyPart):
        keys.cases_upload_key("statement.pdf", file)  # type: ignore[arg-type]


def test_the_cases_buckets_prefixes_and_their_backstops_are_exactly_these() -> None:
    assert keys.CASES_PREFIXES == ("uploads/", "text/", "commentary/", "summary/")
    # No prefix of a tenant's own bucket is one of them, so a key is never ambiguous.
    assert not set(keys.CASES_PREFIXES) & set(keys.PREFIXES)
    assert keys.CASES_BACKSTOP_DAYS == {
        "uploads/": 31,
        "text/": 31,
        "commentary/": 400,
        "summary/": 400,
    }
    assert program.CASES_BACKSTOP_DAYS is keys.CASES_BACKSTOP_DAYS
    assert program.CASES_SCANNED_PREFIXES == (keys.CASES_UPLOADS_PREFIX,)


# --- The trust policy: a fourth tag ------------------------------------------------------------


def trust() -> dict[str, Any]:
    return policies.tenant_role_trust_policy(tss_role_arn=f"{ROLE}/tss", name_prefix=PREFIX)


def trust_allows(action: str, context: dict[str, Any]) -> bool:
    """Whether the trust policy allows one STS action in this request context, as IAM
    evaluates its three operators."""
    for statement in trust()["Statement"]:
        if action not in as_list(statement["Action"]):
            continue
        holds = True
        for operator, tests in statement["Condition"].items():
            for key, expected in tests.items():
                if operator == "StringLike":
                    holds &= key in context and fnmatch.fnmatchcase(str(context[key]), expected)
                elif operator == "StringLikeIfExists":
                    holds &= key not in context or fnmatch.fnmatchcase(str(context[key]), expected)
                elif operator == "ForAllValues:StringEquals":
                    holds &= set(as_list(context.get(key, []))) <= set(expected)
                else:
                    raise AssertionError(f"operator {operator} is not handled by this test")
        if holds:
            return True
    return False


THREE = {
    "aws:RequestTag/tenant_id": str(TENANT_A),
    "aws:RequestTag/bucket": "assay-dev-t-aaaaaaaa",
    "aws:RequestTag/vector_bucket": "assay-dev-t-aaaaaaaa-vectors",
    "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket"],
}
FOUR = {
    **THREE,
    "aws:RequestTag/cases_bucket": CASES_A,
    "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket", "cases_bucket"],
}
IDENTITY = {"sts:SourceIdentity": "api.batch-42"}


def test_a_session_with_the_fourth_tag_is_admitted_and_so_is_one_without_it() -> None:
    """The storage service of before the change sends three tags, and must still be admitted
    while a deploy is under way: the trust policy and the service change in one update, in
    no fixed order."""
    for tags in (THREE, FOUR):
        assert trust_allows("sts:AssumeRole", {**tags, **IDENTITY})
        assert trust_allows("sts:TagSession", tags)
    assert trust_allows("sts:SetSourceIdentity", IDENTITY)


@pytest.mark.parametrize(
    "cases_tag",
    [
        "assay-dev-t-aaaaaaaa",  # a tenant's own bucket
        "assay-dev-t-aaaaaaaa-vectors",
        "assay-dev-provision-state",
        "assay-prod-c-aaaaaaaa",  # another stack's
        "",
        "*",
    ],
)
def test_the_fourth_tag_must_name_a_cases_bucket_when_it_is_given(cases_tag: str) -> None:
    tags = {**FOUR, "aws:RequestTag/cases_bucket": cases_tag}
    assert not trust_allows("sts:AssumeRole", {**tags, **IDENTITY})
    assert not trust_allows("sts:TagSession", tags)


def test_the_fourth_tag_does_not_stand_in_for_any_of_the_three() -> None:
    for missing in ("tenant_id", "bucket", "vector_bucket"):
        tags = {k: v for k, v in FOUR.items() if k != f"aws:RequestTag/{missing}"}
        assert not trust_allows("sts:AssumeRole", {**tags, **IDENTITY}), missing
        assert not trust_allows("sts:TagSession", tags), missing
    # And a fifth tag key is refused, as a fourth was before.
    five = {**FOUR, "aws:TagKeys": [*FOUR["aws:TagKeys"], "admin"]}
    assert not trust_allows("sts:AssumeRole", {**five, **IDENTITY})
    assert not trust_allows("sts:TagSession", five)
    # The source identity is still required.
    assert not trust_allows("sts:AssumeRole", FOUR)


def test_the_trust_policy_changed_in_the_fourth_tag_and_in_nothing_else() -> None:
    document = trust()
    assert [s["Sid"] for s in document["Statement"]] == [
        "OnlyTheTenantStorageService",
        "WithTheThreeSessionTags",
        "WithASourceIdentity",
    ]
    assert all(s["Principal"] == {"AWS": f"{ROLE}/tss"} for s in document["Statement"])
    for sid in ("OnlyTheTenantStorageService", "WithTheThreeSessionTags"):
        condition = by_sid(document, sid)["Condition"]
        assert condition["StringLikeIfExists"] == {"aws:RequestTag/cases_bucket": "assay-dev-c-*"}
        assert condition["ForAllValues:StringEquals"] == {
            "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket", "cases_bucket"]
        }
    assert "cases_bucket" not in json.dumps(by_sid(document, "WithASourceIdentity"))
    assert policies.SESSION_TAG_KEYS == ("tenant_id", "bucket", "vector_bucket", "cases_bucket")


def test_the_storage_service_tags_a_session_with_its_own_tenants_cases_bucket() -> None:
    for tenant_id in (TENANT_A, TENANT_B):
        tags = {t["Key"]: t["Value"] for t in policies.session_tags(profile(tenant_id))}
        assert tags["cases_bucket"] == naming.cases_bucket_name(PREFIX, tenant_id)
        assert tags["cases_bucket"][-8:] == tags["bucket"][-8:] == tenant_id.hex[:8]


# --- The role's template ------------------------------------------------------------------------


def test_the_template_gives_the_cases_bucket_to_the_sessions_fourth_tag_and_nothing_else() -> None:
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    objects = by_sid(template, "CasesObjects")
    assert objects["Effect"] == "Allow"
    assert objects["Action"] == ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    assert objects["Resource"] == "arn:aws:s3:::${aws:PrincipalTag/cases_bucket}/*"
    listing = by_sid(template, "CasesBucket")
    assert listing["Action"] == list(policies.BUCKET_LIST)
    assert listing["Resource"] == "arn:aws:s3:::${aws:PrincipalTag/cases_bucket}"
    # No other statement names the fourth tag, and no statement names a bucket outright.
    named = [
        s["Sid"] for s in template["Statement"] if "PrincipalTag/cases_bucket" in json.dumps(s)
    ]
    assert named == ["CasesObjects", "CasesBucket"]
    assert "-c-" not in json.dumps(template)


def test_the_template_deletes_no_version_anywhere_and_a_cases_delete_is_final() -> None:
    """In a tenant's own bucket a delete leaves a delete marker over versions nothing may
    remove. The cases bucket keeps no versions (the tenant program makes it so), so the same
    action there removes the object for good: that is what the bucket is for. Neither
    statement gives the deletion of a version."""
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    deleting = [
        s["Sid"]
        for s in template["Statement"]
        if s["Effect"] == "Allow"
        and any(fnmatch.fnmatchcase("s3:DeleteObject", a) for a in as_list(s["Action"]))
    ]
    assert deleting == ["TenantObjects", "CasesObjects"]
    for statement in template["Statement"]:
        if statement["Effect"] != "Allow":
            continue
        for action in as_list(statement["Action"]):
            assert not fnmatch.fnmatchcase("s3:DeleteObjectVersion", action), statement["Sid"]
            assert not fnmatch.fnmatchcase("s3:PutLifecycleConfiguration", action)
            assert not fnmatch.fnmatchcase("s3:PutBucketVersioning", action)


# --- No session of today reaches it --------------------------------------------------------------


@pytest.mark.parametrize(
    "access",
    # Every access but the two that are bound to one package of a cases bucket
    # (temporary packages, slice 2; tests/unit/test_package_access.py holds those), and
    # the one that reads one package there (slice 3; tests/unit/test_package_grants.py).
    # And the API's three for a draft package (tests/unit/test_package_records.py), and the
    # sweeper's two that remove what was made of one (tests/unit/test_record_retention.py).
    [
        a
        for a in StorageAccess
        if a
        not in (
            *PACKAGE_ACCESS,
            *PACKAGE_RECORD_ACCESS,
            *PACKAGE_RECORD_REMOVAL,
            StorageAccess.CASE_READ,
        )
    ],
    ids=lambda access: str(access.value),
)
def test_no_session_policy_of_today_names_a_cases_bucket(access: StorageAccess) -> None:
    """A session's own policy is what its credentials are held to, whatever the role's
    template allows. Each names its tenant's bucket by its exact name: nothing of the cases
    bucket, by name or by a pattern that could match it."""
    a = profile(TENANT_A)
    if access is StorageAccess.WORKER:
        document = uuid.uuid4()
        policy = policies.worker_session_policy(
            a,
            document_id=document,
            inbox_keys=[keys.inbox_key(uuid.uuid4(), document)],
            account_id=ACCOUNT,
        )
    else:
        assert access in REQUESTABLE_ACCESS
        policy = policies.session_policy(access, a, account_id=ACCOUNT)
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        for resource in as_list(statement["Resource"]):
            assert resource != "*"
            assert not fnmatch.fnmatchcase(f"{ARN_A}/uploads/x", resource), resource
            assert not fnmatch.fnmatchcase(ARN_A, resource), resource
    assert "-c-" not in json.dumps(policy)


# --- The bucket's own policy ----------------------------------------------------------------------


def bucket_policy() -> dict[str, Any]:
    return policies.cases_bucket_policy(
        bucket=CASES_A, tenant_id=str(TENANT_A), principals=PRINCIPALS
    )


def matches(patterns: Any, value: str) -> bool:
    return any(fnmatch.fnmatchcase(value, p) for p in as_list(patterns))


def denied(
    principal: str, action: str, resource: str, *, tenant_tag: str | None = None, tls: bool = True
) -> list[str]:
    """The statements of the cases bucket's policy that deny this request, by Sid. The policy
    is all Deny statements, so an empty list means it is left to the caller's own policy."""
    context = {"aws:PrincipalArn": principal, "aws:SecureTransport": "true" if tls else "false"}
    if tenant_tag is not None:
        context["aws:PrincipalTag/tenant_id"] = tenant_tag
    hit = []
    for statement in bucket_policy()["Statement"]:
        if "Action" in statement and not matches(statement["Action"], action):
            continue
        if "NotAction" in statement and matches(statement["NotAction"], action):
            continue
        if "Resource" in statement and not matches(statement["Resource"], resource):
            continue
        if "NotResource" in statement and matches(statement["NotResource"], resource):
            continue
        holds = True
        for operator, tests in statement.get("Condition", {}).items():
            for key, expected in tests.items():
                value = context.get(key)
                if operator == "ArnEquals":
                    holds &= value is not None and value in as_list(expected)
                elif operator in ("ArnNotEquals", "StringNotEquals"):
                    holds &= value is None or value not in as_list(expected)
                elif operator == "Bool":
                    holds &= value == expected
                else:
                    raise AssertionError(f"operator {operator} is not handled by this test")
        if holds:
            hit.append(statement["Sid"])
    return hit


UPLOAD = f"{ARN_A}/uploads/{uuid.UUID(int=1)}/{uuid.UUID(int=2)}"
TEXT = f"{ARN_A}/text/{uuid.UUID(int=1)}.json"
TENANT_ROLE, PROVISIONING, SCAN = (
    PRINCIPALS.tenant_role_arn,
    PRINCIPALS.provisioning_role_arn,
    PRINCIPALS.scan_role_arn,
)


def test_the_policy_only_denies_and_names_three_roles() -> None:
    policy = bucket_policy()
    assert {s["Effect"] for s in policy["Statement"]} == {"Deny"}
    assert all(s["Principal"] == "*" for s in policy["Statement"])
    admitted = by_sid(policy, "DenyEveryOtherPrincipal")["Condition"]["ArnNotEquals"]
    assert admitted == {"aws:PrincipalArn": [TENANT_ROLE, PROVISIONING, SCAN]}
    # The break-glass role is not admitted: what is here can be made again.
    assert PRINCIPALS.break_glass_role_arn not in json.dumps(policy)
    assert len(policies.to_json(policy)) < 20_480  # S3's limit for a bucket policy


def test_the_tenant_role_tagged_for_this_tenant_reads_writes_deletes_and_lists() -> None:
    tag = str(TENANT_A)
    for action, resource in (
        ("s3:GetObject", UPLOAD),
        ("s3:PutObject", UPLOAD),
        ("s3:DeleteObject", UPLOAD),
        ("s3:GetObject", TEXT),
        ("s3:ListBucket", ARN_A),
    ):
        assert denied(TENANT_ROLE, action, resource, tenant_tag=tag) == [], action
    # And nothing else: no settings, no tags, no versions, no policy.
    for action, resource in (
        ("s3:GetBucketPolicy", ARN_A),
        ("s3:PutBucketPolicy", ARN_A),
        ("s3:PutLifecycleConfiguration", ARN_A),
        ("s3:PutBucketTagging", ARN_A),
        ("s3:ListBucketVersions", ARN_A),
        ("s3:PutObjectTagging", UPLOAD),
        ("s3:DeleteObjectVersion", UPLOAD),
        ("s3:DeleteBucket", ARN_A),
    ):
        assert "TenantRoleObjectsOnly" in denied(TENANT_ROLE, action, resource, tenant_tag=tag)


@pytest.mark.parametrize("tag", [str(TENANT_B), None, "", "*"])
def test_the_tenant_role_tagged_for_another_tenant_or_for_none_is_refused(tag: str | None) -> None:
    for action, resource in (
        ("s3:GetObject", UPLOAD),
        ("s3:PutObject", UPLOAD),
        ("s3:DeleteObject", UPLOAD),
        ("s3:ListBucket", ARN_A),
    ):
        assert "DenyOtherTenants" in denied(TENANT_ROLE, action, resource, tenant_tag=tag)


@pytest.mark.parametrize(
    "principal",
    [
        PRINCIPALS.break_glass_role_arn,
        f"{ROLE}/assay-dev-tss",
        f"{ROLE}/assay-dev-isolation-tests",
        f"{ROLE}/assay-dev-api-task",
        f"{ROLE}/AWSReservedSSO_AdministratorAccess_0000000000000000",
        f"arn:aws:iam::{ACCOUNT}:root",
    ],
)
def test_every_other_principal_is_refused_everything(principal: str) -> None:
    for action, resource in (
        ("s3:GetObject", UPLOAD),
        ("s3:PutObject", UPLOAD),
        ("s3:DeleteObject", UPLOAD),
        ("s3:ListBucket", ARN_A),
        ("s3:GetBucketPolicy", ARN_A),
        ("s3:GetLifecycleConfiguration", ARN_A),
        ("s3:PutLifecycleConfiguration", ARN_A),
    ):
        assert "DenyEveryOtherPrincipal" in denied(principal, action, resource), action


def test_the_provisioning_role_sets_the_buckets_settings_and_never_touches_an_object() -> None:
    for action in (
        "s3:GetBucketVersioning",
        "s3:GetBucketPolicy",
        "s3:PutBucketPolicy",
        "s3:GetLifecycleConfiguration",
        "s3:PutLifecycleConfiguration",
        "s3:GetEncryptionConfiguration",
        "s3:PutBucketCORS",
        "s3:PutBucketTagging",
        "s3:ListBucket",
    ):
        assert denied(PROVISIONING, action, ARN_A) == [], action
    for action in (
        "s3:GetObject",
        "s3:GetObjectVersion",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:DeleteObjectVersion",
        "s3:PutObjectTagging",
        "s3:AbortMultipartUpload",
    ):
        assert denied(PROVISIONING, action, UPLOAD) == ["ProvisioningRoleNeverTouchesObjects"]
    assert denied(PROVISIONING, "s3:ListBucketVersions", ARN_A) == [
        "ProvisioningRoleNeverTouchesObjects"
    ]


def test_the_scan_role_reads_and_tags_under_uploads_and_nowhere_else() -> None:
    for action in policies.SCAN_OBJECT_ACTIONS:
        assert denied(SCAN, action, UPLOAD) == [], action
        for elsewhere in (TEXT, f"{ARN_A}/commentary/x.json", f"{ARN_A}/summary/x.json", ARN_A):
            assert "ScanRoleReadsUploadsOnly" in denied(SCAN, action, elsewhere), action
    # Its one test object, and no other write.
    assert denied(SCAN, "s3:PutObject", f"{ARN_A}/{keys.SCAN_VALIDATION_KEY}") == []
    assert denied(SCAN, "s3:PutObject", UPLOAD) == ["ScanRoleWritesOnlyItsTestObject"]
    for action in ("s3:ListBucket", "s3:GetBucketNotification", "s3:PutBucketNotification"):
        assert denied(SCAN, action, ARN_A) == [], action
    for action in ("s3:DeleteObject", "s3:PutBucketPolicy", "s3:PutLifecycleConfiguration"):
        assert "ScanRoleScansOnly" in denied(SCAN, action, UPLOAD), action


def test_nothing_is_done_without_tls_and_only_provisioning_changes_the_buckets_tags() -> None:
    assert "DenyInsecureTransport" in denied(
        TENANT_ROLE, "s3:GetObject", UPLOAD, tenant_tag=str(TENANT_A), tls=False
    )
    for principal in (TENANT_ROLE, SCAN):
        assert "OnlyProvisioningChangesTags" in denied(principal, "s3:PutBucketTagging", ARN_A)
    assert denied(PROVISIONING, "s3:PutBucketTagging", ARN_A) == []


# --- The tenant update's guard, and the script that reads the plans --------------------------


def change(name: str, op: str, *diffs: str) -> PlannedChange:
    return PlannedChange(
        urn=f"urn:pulumi:t::assay-tenant::aws:x/y:Z::{name}",
        name=name,
        type="aws:x/y:Z",
        op=op,
        diffs=tuple(diffs),
    )


def test_a_tenant_update_may_create_the_cases_buckets_resources_and_nothing_else_of_them() -> None:
    assert program.CASES_RESOURCES == (
        "cases-bucket",
        "cases-bucket-ownership",
        "cases-bucket-public-access",
        "cases-bucket-encryption",
        "cases-bucket-policy",
        "cases-bucket-lifecycle",
        "cases-bucket-cors",
        "cases-malware-protection",
    )
    creations = [change(name, "create") for name in program.CASES_RESOURCES]
    assert update.unexpected(creations) == []
    for name in program.CASES_RESOURCES:
        for op in ("update", "replace", "delete", "create-replacement", "same"):
            refused = change(name, op, "policy")
            assert update.unexpected([*creations, refused]) == [refused], (name, op)
    # A resource that only looks like one of them is refused.
    for name in ("cases-bucket-versioning", "cases-bucket-object-lock", "cases", "cases-key"):
        refused = change(name, "create")
        assert update.unexpected([refused]) == [refused], name


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "update_tenants_for_cases", ROOT / "scripts" / "update_tenants.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["update_tenants_for_cases"] = module
    spec.loader.exec_module(module)
    return module


class Plans:
    """GuardDuty's plans, by the bucket each protects."""

    def __init__(self, plans: dict[str, tuple[str, list[str]]]) -> None:
        self.plans = plans

    def list_malware_protection_plans(self, **_: Any) -> dict[str, Any]:
        return {"MalwareProtectionPlans": [{"MalwareProtectionPlanId": b} for b in self.plans]}

    def get_malware_protection_plan(self, MalwareProtectionPlanId: str) -> dict[str, Any]:
        status, prefixes = self.plans[MalwareProtectionPlanId]
        return {
            "ProtectedResource": {
                "S3Bucket": {"BucketName": MalwareProtectionPlanId, "ObjectPrefixes": prefixes}
            },
            "Status": status,
            "StatusReasons": [],
        }


def test_the_script_names_a_tenants_cases_bucket_as_the_storage_service_does(
    script: ModuleType,
) -> None:
    for tenant_id in (TENANT_A, TENANT_B):
        bucket = naming.bucket_name(PREFIX, tenant_id)
        assert script.cases_bucket(bucket) == naming.cases_bucket_of(bucket)
    for other in ("someone-else", "assay-dev-t-aaaaaaaa-vectors", CASES_A, "None"):
        assert script.cases_bucket(other) is None
    assert script.CASES_SCANNED_PREFIXES == list(program.CASES_SCANNED_PREFIXES) == ["uploads/"]


def test_after_an_update_the_cases_buckets_plan_must_be_active_on_uploads_only(
    script: ModuleType,
) -> None:
    def check(plans: dict[str, tuple[str, list[str]]]) -> str | None:
        problem: str | None = script.check_plan(
            Plans(plans),
            CASES_A,
            prefixes=script.CASES_SCANNED_PREFIXES,
            settle_seconds=0,
            poll_seconds=1,
            sleep=lambda _: None,
        )
        return problem

    archive = ("ACTIVE", ["inbox/"])
    assert check({"assay-dev-t-aaaaaaaa": archive, CASES_A: ("ACTIVE", ["uploads/"])}) is None
    missing = check({"assay-dev-t-aaaaaaaa": archive})
    assert missing is not None and "no malware protection plan protects" in missing
    for prefixes in ([], ["inbox/"], ["uploads/", "text/"], [""]):
        wrong = check({CASES_A: ("ACTIVE", prefixes)})
        assert wrong is not None and "scans" in wrong, prefixes
    inactive = check({CASES_A: ("ERROR", ["uploads/"])})
    assert inactive is not None and "not ACTIVE" in inactive
    # The tenant bucket's own plan is still held to inbox/, as before.
    assert (
        script.check_plan(
            Plans({"assay-dev-t-aaaaaaaa": ("ACTIVE", ["uploads/"])}),
            "assay-dev-t-aaaaaaaa",
            settle_seconds=0,
            poll_seconds=1,
            sleep=lambda _: None,
        )
        is not None
    )
