"""The policies that keep tenants apart (BUILD_SPEC.md section 6, rules 1 and 2).

These read the policy documents the way a reviewer would: what each one can ever allow,
and what it always denies. `tests/isolation` proves the same things against real AWS.
"""

from __future__ import annotations

import fnmatch
import json
import uuid
from typing import Any

import pytest

from assay_tss import keys, naming, policies
from assay_tss.models import (
    REQUESTABLE_ACCESS,
    IsolationMode,
    StorageAccess,
    TenantStorageProfile,
)
from assay_tss.policies import Principals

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
CRYPTO = {"kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:ReEncrypt*", "kms:*"}
TAGGING = {"kms:TagResource", "kms:UntagResource"}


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


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def statements(policy: dict[str, Any], effect: str | None = None) -> list[dict[str, Any]]:
    return [s for s in policy["Statement"] if effect is None or s["Effect"] == effect]


def by_sid(policy: dict[str, Any], sid: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = [s for s in policy["Statement"] if s.get("Sid") == sid]
    [statement] = found
    return statement


def actions(statement: dict[str, Any]) -> set[str]:
    return set(as_list(statement.get("Action", [])))


# --- Trust policy: only the TSS ---------------------------------------------------------------


def trust_policy() -> dict[str, Any]:
    return policies.tenant_role_trust_policy(tss_role_arn=f"{ROLE}/tss", name_prefix=PREFIX)


def trust_allows(action: str, context: dict[str, Any]) -> bool:
    """Whether the trust policy allows one STS action, given that action's request context.

    Handles the three operators the trust policy uses, as IAM does: StringLike needs the
    key to be present and to match; StringLikeIfExists holds when the key is absent, and
    needs a match when it is present; ForAllValues is true when the key is absent.
    """
    for statement in trust_policy()["Statement"]:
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


# What STS puts in each action's request context for one AssumeRole call with tags and a
# source identity. The tags are not in the context for sts:SetSourceIdentity.
SESSION_TAGS = {
    "aws:RequestTag/tenant_id": str(TENANT_A),
    "aws:RequestTag/bucket": "assay-dev-t-aaaaaaaa",
    "aws:RequestTag/vector_bucket": "assay-dev-t-aaaaaaaa-vectors",
    "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket"],
}
SOURCE_IDENTITY = {"sts:SourceIdentity": "api.batch-42"}
# The same call since the cases bucket (2026-12-27): a fourth tag rides along.
SESSION_TAGS_WITH_CASES = {
    **SESSION_TAGS,
    "aws:RequestTag/cases_bucket": "assay-dev-c-aaaaaaaa",
    "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket", "cases_bucket"],
}


def test_only_the_tss_role_may_assume_the_tenant_role() -> None:
    trust = trust_policy()
    assert {s["Effect"] for s in trust["Statement"]} == {"Allow"}
    assert all(s["Principal"] == {"AWS": f"{ROLE}/tss"} for s in trust["Statement"])
    # One statement per action, so each carries only the conditions that apply to it.
    assert [s["Action"] for s in trust["Statement"]] == [
        "sts:AssumeRole",
        "sts:TagSession",
        "sts:SetSourceIdentity",
    ]


def test_trust_policy_requires_the_tags_and_a_source_identity() -> None:
    assume = by_sid(trust_policy(), "OnlyTheTenantStorageService")
    required = assume["Condition"]["StringLike"]
    assert required == {
        "aws:RequestTag/tenant_id": "?*",
        "aws:RequestTag/bucket": "assay-dev-t-*",
        "aws:RequestTag/vector_bucket": "assay-dev-t-*-vectors",
        "sts:SourceIdentity": "?*",
    }
    # No other tag may ride along. The fourth is the cases bucket's (owner, 2026-12-27).
    assert assume["Condition"]["ForAllValues:StringEquals"]["aws:TagKeys"] == [
        "tenant_id",
        "bucket",
        "vector_bucket",
        "cases_bucket",
    ]
    # The fourth tag is not required, and when given it must name a cases bucket.
    assert assume["Condition"]["StringLikeIfExists"] == {
        "aws:RequestTag/cases_bucket": "assay-dev-c-*"
    }
    assert set(assume["Condition"]) == {
        "StringLike",
        "StringLikeIfExists",
        "ForAllValues:StringEquals",
    }


def test_each_sts_action_is_allowed_in_its_own_request_context() -> None:
    """Regression: every TSS resolve failed (2026-11-23).

    One statement put the tag conditions on all three actions, and STS refused
    `sts:SetSourceIdentity`: the session tags are not in that action's request context.
    Each action must be allowed with only the keys its own context carries.
    """
    assert trust_allows("sts:AssumeRole", {**SESSION_TAGS, **SOURCE_IDENTITY})
    assert trust_allows("sts:TagSession", SESSION_TAGS)
    assert trust_allows("sts:SetSourceIdentity", SOURCE_IDENTITY)
    tagging = by_sid(trust_policy(), "WithTheThreeSessionTags")
    assert "sts:SourceIdentity" not in json.dumps(tagging)
    identity = by_sid(trust_policy(), "WithASourceIdentity")
    assert "aws:RequestTag" not in json.dumps(identity)
    assert "aws:TagKeys" not in json.dumps(identity)


@pytest.mark.parametrize(
    ("what", "action", "context"),
    [
        ("no session without a source identity", "sts:AssumeRole", SESSION_TAGS),
        ("no session without tags", "sts:AssumeRole", SOURCE_IDENTITY),
        (
            "no session without the tenant tag",
            "sts:AssumeRole",
            {
                **{k: v for k, v in SESSION_TAGS.items() if k != "aws:RequestTag/tenant_id"},
                **SOURCE_IDENTITY,
            },
        ),
        (
            "no session for a bucket that is not a tenant bucket",
            "sts:AssumeRole",
            {
                **SESSION_TAGS,
                **SOURCE_IDENTITY,
                "aws:RequestTag/bucket": "assay-dev-provision-state",
            },
        ),
        (
            "no extra tag key",
            "sts:TagSession",
            {**SESSION_TAGS, "aws:TagKeys": ["tenant_id", "bucket", "vector_bucket", "admin"]},
        ),
        ("no tagging without the three tags", "sts:TagSession", {"aws:TagKeys": ["tenant_id"]}),
        ("no empty source identity", "sts:SetSourceIdentity", {"sts:SourceIdentity": ""}),
        ("no source identity action without one", "sts:SetSourceIdentity", {}),
        ("no other action", "sts:AssumeRoleWithWebIdentity", {**SESSION_TAGS, **SOURCE_IDENTITY}),
    ],
)
def test_trust_policy_refuses(what: str, action: str, context: dict[str, Any]) -> None:
    assert not trust_allows(action, context), what


# --- The one template -------------------------------------------------------------------------


def test_role_policy_resources_all_come_from_the_session_tags() -> None:
    policy = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    for statement in statements(policy, "Allow"):
        resources = as_list(statement["Resource"])
        assert "*" not in resources
        from_tag = all("${aws:PrincipalTag/" in r for r in resources)
        tag_condition = statement.get("Condition", {}).get("StringEquals", {})
        key_by_tag = tag_condition == {"aws:ResourceTag/tenant_id": "${aws:PrincipalTag/tenant_id}"}
        assert from_tag or key_by_tag, statement["Sid"]


def test_role_policy_names_no_tenant() -> None:
    text = json.dumps(policies.tenant_role_policy(region=REGION, account_id=ACCOUNT))
    assert "-t-" not in text
    assert text.count("${aws:PrincipalTag/") >= 5


def test_role_policy_never_allows_tags_sessions_or_object_lock_bypass() -> None:
    policy = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    allowed = set().union(*(actions(s) for s in statements(policy, "Allow")))
    assert not allowed & set(policies.TENANT_DENIED_ACTIONS)
    assert not any(a.endswith("*") for a in allowed)
    [deny] = statements(policy, "Deny")
    assert deny["Resource"] == "*" and "Condition" not in deny
    assert actions(deny) == set(policies.TENANT_DENIED_ACTIONS)
    for action in (
        "kms:TagResource",
        "kms:UntagResource",
        "s3:PutBucketTagging",
        "s3vectors:TagResource",
        "rekognition:TagResource",
        "sts:AssumeRole",
        "s3:BypassGovernanceRetention",
        "s3:DeleteObjectVersion",
    ):
        assert action in actions(deny)


# --- Session policy: the exact bucket, key, index and collection ------------------------------


@pytest.mark.parametrize("access", REQUESTABLE_ACCESS)
def test_session_policy_names_only_this_tenants_resources(access: StorageAccess) -> None:
    a, b = profile(TENANT_A), profile(TENANT_B)
    policy = policies.session_policy(access, a, account_id=ACCOUNT)
    text = json.dumps(policy)
    assert b.bucket not in text and str(TENANT_B) not in text
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        for resource in as_list(statement["Resource"]):
            assert resource != "*"
            assert a.bucket in resource or resource == a.kms_key_arn
            # The only wildcard is "every object in this bucket" or under one fixed prefix.
            trimmed = resource.removesuffix("/*")
            for prefix in (keys.INBOX_PREFIX, *policies.READ_PREFIXES):
                trimmed = trimmed.removesuffix(f"/{prefix}*")
            assert "*" not in trimmed


@pytest.mark.parametrize("access", REQUESTABLE_ACCESS)
def test_session_policy_allows_nothing_the_role_template_does_not(access: StorageAccess) -> None:
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    template_allows = set().union(*(actions(s) for s in statements(template, "Allow")))
    session = policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
    session_allows = set().union(*(actions(s) for s in session["Statement"]))
    assert session_allows <= template_allows
    assert not session_allows & set(policies.TENANT_DENIED_ACTIONS)


def test_upload_access_is_put_into_the_inbox_and_nothing_else() -> None:
    a = profile(TENANT_A)
    policy = policies.session_policy(StorageAccess.UPLOAD, a, account_id=ACCOUNT)
    assert policy["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:PutObject"],
            "Resource": f"arn:aws:s3:::{a.bucket}/inbox/*",
        },
        {"Effect": "Allow", "Action": ["kms:GenerateDataKey"], "Resource": a.kms_key_arn},
    ]


def test_read_access_cannot_write_or_reach_faces() -> None:
    policy = policies.session_policy(StorageAccess.READ, profile(TENANT_A), account_id=ACCOUNT)
    allowed = set().union(*(actions(s) for s in policy["Statement"]))
    assert not allowed & {*policies.OBJECT_WRITE, *policies.VECTOR_WRITE, "kms:GenerateDataKey"}
    assert not any(a.startswith("rekognition:") for a in allowed)


def test_read_access_reads_only_originals_derived_and_chat() -> None:
    """Condition (c), build step 6: unscanned (inbox/) and infected (quarantine/) objects, in any
    version, are readable by pipeline sessions only."""
    a = profile(TENANT_A)
    policy = policies.session_policy(StorageAccess.READ, a, account_id=ACCOUNT)
    object_resources = {
        r
        for s in policy["Statement"]
        if set(actions(s)) & set(policies.OBJECT_READ)
        for r in as_list(s["Resource"])
    }
    bucket = f"arn:aws:s3:::{a.bucket}"
    assert object_resources == {f"{bucket}/originals/*", f"{bucket}/derived/*", f"{bucket}/chat/*"}
    for resource in object_resources:
        assert not resource.startswith((f"{bucket}/inbox", f"{bucket}/quarantine", f"{bucket}/*"))


@pytest.mark.parametrize("access", REQUESTABLE_ACCESS)
def test_no_session_may_list_the_bucket(access: StorageAccess) -> None:
    """The pipeline and the API work from database rows and scan events, never a listing."""
    policy = policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
    allowed = set().union(*(actions(s) for s in policy["Statement"]))
    # ListMultipartUploadParts lists one upload's parts, not the bucket.
    assert not {a for a in allowed if a.startswith("s3:ListBucket")}
    resources = {r for s in policy["Statement"] for r in as_list(s["Resource"])}
    assert f"arn:aws:s3:::{profile(TENANT_A).bucket}" not in resources


def test_only_pipeline_access_reads_inbox_and_quarantine() -> None:
    a = profile(TENANT_A)
    bucket = f"arn:aws:s3:::{a.bucket}"
    for access in REQUESTABLE_ACCESS:
        policy = policies.session_policy(access, a, account_id=ACCOUNT)
        reads = {
            r
            for s in policy["Statement"]
            if set(actions(s)) & {"s3:GetObject", "s3:GetObjectVersion"}
            for r in as_list(s["Resource"])
        }
        if access is StorageAccess.PIPELINE:
            assert reads == {f"{bucket}/*"}
        else:
            assert f"{bucket}/*" not in reads
            assert not any(r.startswith((f"{bucket}/inbox", f"{bucket}/quarantine")) for r in reads)


def test_pipeline_access_reaches_the_exact_index_and_collection() -> None:
    a = profile(TENANT_A)
    policy = policies.session_policy(StorageAccess.PIPELINE, a, account_id=ACCOUNT)
    resources = {r for s in policy["Statement"] for r in as_list(s["Resource"])}
    assert a.vector_index_arn(ACCOUNT) in resources
    assert a.face_collection_arn(ACCOUNT) in resources
    assert a.vector_index_arn(ACCOUNT).endswith(f"bucket/{a.vector_bucket}/index/documents")


@pytest.mark.parametrize("access", REQUESTABLE_ACCESS)
def test_session_policy_fits_the_sts_limit(access: StorageAccess) -> None:
    text = policies.session_policy_json(access, profile(TENANT_A), account_id=ACCOUNT)
    assert len(text) <= policies.SESSION_POLICY_MAX_CHARS
    assert json.loads(text)["Version"] == "2012-10-17"


# --- The worker's session policy: one document's keys ------------------------------------------

DOC_1 = uuid.UUID("d0000000-0000-4000-8000-000000000001")
DOC_2 = uuid.UUID("d0000000-0000-4000-8000-000000000002")
BATCH = uuid.UUID("b0000000-0000-4000-8000-000000000001")
COMPANION_FILE = uuid.UUID("c0000000-0000-4000-8000-000000000001")


REPLACEMENT_FILE = uuid.UUID("c0000000-0000-4000-8000-000000000002")


def grant_row(document: uuid.UUID = DOC_1, companions: int = 1) -> list[str]:
    """What `pipeline.worker_grant` lists for a document: its PDF's upload, and each clean
    companion upload (the first, and any replacement)."""
    return [
        keys.inbox_key(BATCH, document),
        *[keys.inbox_key(BATCH, file) for file in (COMPANION_FILE, REPLACEMENT_FILE)[:companions]],
    ]


def worker_policy_from(
    row: list[str], document: uuid.UUID = DOC_1, tenant: uuid.UUID = TENANT_A
) -> dict[str, Any]:
    """As the service builds it: from the grant's row, through `worker_pdf_upload_keys`."""
    return policies.worker_session_policy(
        profile(tenant),
        document_id=document,
        inbox_keys=policies.worker_pdf_upload_keys(document, row),
        account_id=ACCOUNT,
    )


def worker_policy(
    document: uuid.UUID = DOC_1, tenant: uuid.UUID = TENANT_A, companion: bool = True
) -> dict[str, Any]:
    row = grant_row(document, companions=1 if companion else 0)
    return worker_policy_from(row, document, tenant)


def object_resources(policy: dict[str, Any]) -> set[str]:
    return {
        r
        for s in policy["Statement"]
        for r in as_list(s["Resource"])
        if r.startswith("arn:aws:s3:::")
    }


def test_requestable_access_is_every_access_but_the_workers() -> None:
    # And, since temporary packages (2026-12-27), but the two that are bound to one
    # package: those are asked for with a package (tests/unit/test_package_access.py).
    assert set(REQUESTABLE_ACCESS) == set(StorageAccess) - {
        StorageAccess.WORKER,
        StorageAccess.CASE_UPLOAD,
        StorageAccess.CASE_REMOVE,
        # And a package's read (slice 3): issued only against a package grant.
        StorageAccess.CASE_READ,
        # And the removal of what was read from a package: asked for with its package.
        StorageAccess.CASE_TEXT_REMOVE,
        # And the API's three for a draft package: each asked for with its package.
        StorageAccess.CASE_TEXT_READ,
        StorageAccess.CASE_COMMENTARY,
        StorageAccess.CASE_SUMMARY,
        # And the two that remove what was made of a package: each with its package.
        StorageAccess.CASE_COMMENTARY_REMOVE,
        StorageAccess.CASE_SUMMARY_REMOVE,
    }
    with pytest.raises(ValueError, match="worker_session_policy"):
        policies.session_policy(StorageAccess.WORKER, profile(TENANT_A), account_id=ACCOUNT)


def test_worker_policy_names_exactly_its_documents_keys() -> None:
    a = profile(TENANT_A)
    bucket = f"arn:aws:s3:::{a.bucket}"
    policy = worker_policy()
    # In the inbox: the PDF's upload, and not the companion's, which the grant's row lists
    # beside it (owner, 2026-11-27).
    assert object_resources(policy) == {
        f"{bucket}/inbox/{BATCH}/{DOC_1}",
        f"{bucket}/originals/{DOC_1}.pdf",
        f"{bucket}/derived/text/{DOC_1}.json",
        f"{bucket}/derived/fields/{DOC_1}.json",
    }
    # Owner decision F (2026-11-27): the stored companion file is the companion step's to
    # write, not the task's. It is no longer in the worker's policy at all.
    assert f"{bucket}/originals/{DOC_1}.companion.json" not in object_resources(policy)
    assert ".companion.json" not in json.dumps(policy)
    assert str(COMPANION_FILE) not in json.dumps(policy)
    other = {r for s in policy["Statement"] for r in as_list(s["Resource"])} - object_resources(
        policy
    )
    # Stage 4a (owner, 2026-11-30, P4): and its tenant's vector index, to write to.
    assert other == {a.kms_key_arn, a.vector_index_arn(ACCOUNT)}
    # Not one wildcard, not the bucket itself, nothing under quarantine/ or chat/.
    text = json.dumps(policy)
    assert "*" not in text
    assert bucket not in {r for s in policy["Statement"] for r in as_list(s["Resource"])}
    assert "quarantine/" not in text and "chat/" not in text
    assert "rekognition" not in text


def test_worker_policy_reads_the_inbox_and_writes_only_its_own_objects() -> None:
    policy = worker_policy()
    inbox, own, key, vectors = policy["Statement"]
    assert actions(vectors) == {"s3vectors:PutVectors"}
    assert actions(inbox) == {"s3:GetObject", "s3:GetObjectVersion"}
    assert all("/inbox/" in r for r in as_list(inbox["Resource"]))
    assert actions(own) == {"s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"}
    assert not any("/inbox/" in r for r in as_list(own["Resource"]))
    assert actions(key) == {"kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"}
    allowed = set().union(*(actions(s) for s in policy["Statement"]))
    for action in allowed:
        assert not action.startswith(("s3:List", "s3:Delete")), action
        assert "Tagging" not in action, action


def test_worker_policy_allows_nothing_the_role_template_does_not() -> None:
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    template_allows = set().union(*(actions(s) for s in statements(template, "Allow")))
    allowed = set().union(*(actions(s) for s in worker_policy()["Statement"]))
    assert allowed <= template_allows
    assert not allowed & set(policies.TENANT_DENIED_ACTIONS)


def test_two_documents_worker_policies_share_no_object() -> None:
    same_tenant = object_resources(worker_policy(DOC_1, companion=False)) & object_resources(
        worker_policy(DOC_2, companion=False)
    )
    assert same_tenant == set()
    other_tenant = object_resources(worker_policy(DOC_1)) & object_resources(
        worker_policy(DOC_1, tenant=TENANT_B)
    )
    assert other_tenant == set()


def test_worker_policy_with_no_inbox_file_has_no_inbox_statement() -> None:
    policy = policies.worker_session_policy(
        profile(TENANT_A), document_id=DOC_1, inbox_keys=[], account_id=ACCOUNT
    )
    assert not any("/inbox/" in r for r in object_resources(policy))
    assert len(policy["Statement"]) == 3


@pytest.mark.parametrize(
    "inbox_keys",
    [
        ["inbox/*"],
        ["originals/x.pdf"],
        [f"inbox/{BATCH}/secret-name.pdf"],
        [f"inbox/{BATCH}/{DOC_1}/extra"],
        [f"quarantine/{DOC_1}.pdf"],
        [keys.isolation_fixture_inbox_key()],
        # A companion file's upload, alone and beside the PDF's: an upload key, and not the
        # one registered under the document's own ID.
        [keys.inbox_key(BATCH, COMPANION_FILE)],
        [keys.inbox_key(BATCH, DOC_1), keys.inbox_key(BATCH, COMPANION_FILE)],
        # Another document's PDF.
        [keys.inbox_key(BATCH, DOC_2)],
        # The document's ID in two batches: more than the one upload a PDF has.
        [keys.inbox_key(BATCH, DOC_1), keys.inbox_key(COMPANION_FILE, DOC_1)],
    ],
)
def test_worker_policy_refuses_anything_that_is_not_its_pdfs_upload(inbox_keys: list[str]) -> None:
    with pytest.raises(ValueError):
        policies.worker_session_policy(
            profile(TENANT_A), document_id=DOC_1, inbox_keys=inbox_keys, account_id=ACCOUNT
        )


def test_a_worker_reads_one_inbox_object_at_most() -> None:
    assert policies.WORKER_MAX_INBOX_KEYS == 1
    for companions in (0, 1, 2):
        policy = worker_policy_from(grant_row(companions=companions))
        inbox = [r for r in object_resources(policy) if "/inbox/" in r]
        assert inbox == [f"arn:aws:s3:::{profile(TENANT_A).bucket}/inbox/{BATCH}/{DOC_1}"]


def test_of_a_grants_row_only_the_pdfs_upload_is_kept() -> None:
    pdf = keys.inbox_key(BATCH, DOC_1)
    # The PDF alone, with its companion, and with a replacement companion as well: a row of
    # three keys, which a document has once its companion file was replaced.
    for companions in (0, 1, 2):
        assert policies.worker_pdf_upload_keys(DOC_1, grant_row(companions=companions)) == (pdf,)
    # Listed twice, it is still one key. Listed in any order.
    assert policies.worker_pdf_upload_keys(DOC_1, [pdf, pdf]) == (pdf,)
    backwards = list(reversed(grant_row(companions=2)))
    assert policies.worker_pdf_upload_keys(DOC_1, backwards) == (pdf,)
    # No PDF listed (it never scanned clean): nothing, and so no inbox statement at all.
    assert policies.worker_pdf_upload_keys(DOC_1, [keys.inbox_key(BATCH, COMPANION_FILE)]) == ()
    assert policies.worker_pdf_upload_keys(DOC_1, []) == ()
    # Another document's row gives this document nothing.
    assert policies.worker_pdf_upload_keys(DOC_1, grant_row(DOC_2)) == ()


@pytest.mark.parametrize(
    "listed",
    [
        ["inbox/*"],
        ["originals/x.pdf"],
        [f"inbox/{BATCH}/secret-name.pdf"],
        [f"quarantine/{DOC_1}.pdf"],
        [keys.isolation_fixture_inbox_key()],
        # One bad key refuses the row, whatever else it lists.
        [keys.inbox_key(BATCH, DOC_1), "inbox/*"],
        [keys.inbox_key(BATCH, DOC_1), f"originals/{DOC_1}.pdf"],
    ],
)
def test_a_grants_row_with_a_key_that_is_not_an_upload_key_is_refused(listed: list[str]) -> None:
    with pytest.raises(ValueError, match="not an inbox upload key"):
        policies.worker_pdf_upload_keys(DOC_1, listed)


def test_worker_policy_refuses_the_reserved_document() -> None:
    with pytest.raises(keys.ReservedId):
        policies.worker_session_policy(
            profile(TENANT_A),
            document_id=keys.RESERVED_DOCUMENT_ID,
            inbox_keys=[],
            account_id=ACCOUNT,
        )


def test_worker_policy_fits_the_sts_limit() -> None:
    a = profile(TENANT_A)
    text = policies.worker_session_policy_json(
        a, document_id=DOC_1, inbox_keys=[keys.inbox_key(BATCH, DOC_1)], account_id=ACCOUNT
    )
    assert len(text) <= policies.SESSION_POLICY_MAX_CHARS
    assert json.loads(text) == worker_policy()


def test_session_tags_are_the_four_the_trust_policy_expects() -> None:
    a = profile(TENANT_A)
    assert policies.session_tags(a) == [
        {"Key": "tenant_id", "Value": str(TENANT_A)},
        {"Key": "bucket", "Value": a.bucket},
        {"Key": "vector_bucket", "Value": a.vector_bucket},
        {"Key": "cases_bucket", "Value": naming.cases_bucket_name(PREFIX, TENANT_A)},
    ]
    assert tuple(t["Key"] for t in policies.session_tags(a)) == policies.SESSION_TAG_KEYS


# --- Bucket policy ----------------------------------------------------------------------------


def bucket_policy() -> dict[str, Any]:
    return policies.tenant_bucket_policy(
        bucket=profile(TENANT_A).bucket, tenant_id=str(TENANT_A), principals=PRINCIPALS
    )


def test_bucket_policy_only_denies() -> None:
    policy = bucket_policy()
    assert {s["Effect"] for s in policy["Statement"]} == {"Deny"}
    assert all(s["Principal"] == "*" for s in policy["Statement"])


def test_bucket_policy_refuses_every_principal_but_the_four() -> None:
    statement = by_sid(bucket_policy(), "DenyEveryOtherPrincipal")
    assert statement["Action"] == "s3:*"
    assert set(statement["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]) == {
        PRINCIPALS.tenant_role_arn,
        PRINCIPALS.break_glass_role_arn,
        PRINCIPALS.provisioning_role_arn,
        PRINCIPALS.scan_role_arn,
    }
    bucket = profile(TENANT_A).bucket
    assert statement["Resource"] == [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"]


def test_bucket_policy_refuses_the_tenant_role_tagged_for_another_tenant() -> None:
    statement = by_sid(bucket_policy(), "DenyOtherTenants")
    assert statement["Action"] == "s3:*"
    assert statement["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": PRINCIPALS.tenant_role_arn},
        "StringNotEquals": {"aws:PrincipalTag/tenant_id": str(TENANT_A)},
    }


def test_bucket_policy_keeps_the_provisioning_role_away_from_objects() -> None:
    statement = by_sid(bucket_policy(), "ProvisioningRoleNeverTouchesObjects")
    assert statement["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": PRINCIPALS.provisioning_role_arn}
    }
    denied = actions(statement)
    assert {"s3:GetObject*", "s3:PutObject*", "s3:DeleteObject*", "s3:ListBucketVersions"} <= denied
    # Bucket settings stay possible, or the tenant's stack could never be updated.
    assert not any(a.startswith(("s3:GetBucket", "s3:PutBucket")) for a in denied)


def test_bucket_policy_limits_the_scan_role_to_scanning() -> None:
    policy = bucket_policy()
    statement = by_sid(policy, "ScanRoleScansOnly")
    assert set(statement["NotAction"]) == set(policies.SCAN_BUCKET_ACTIONS)
    assert not {"s3:DeleteObject", "s3:PutBucketPolicy"} & set(statement["NotAction"])
    writes = by_sid(policy, "ScanRoleWritesOnlyItsTestObject")
    bucket = profile(TENANT_A).bucket
    assert writes["Action"] == "s3:PutObject"
    assert writes["NotResource"] == f"arn:aws:s3:::{bucket}/{keys.SCAN_VALIDATION_KEY}"


def test_bucket_policy_limits_the_tenant_role_to_objects() -> None:
    statement = by_sid(bucket_policy(), "TenantRoleObjectsOnly")
    assert set(statement["NotAction"]) == set(policies.TENANT_BUCKET_ACTIONS)
    assert not any(
        "Bucket" in a and a != "s3:ListBucket" and a != "s3:GetBucketLocation"
        for a in statement["NotAction"]
    )


def test_only_the_provisioning_role_may_change_bucket_tags() -> None:
    statement = by_sid(bucket_policy(), "OnlyProvisioningChangesTags")
    assert statement["Action"] == "s3:PutBucketTagging"
    assert statement["Condition"] == {
        "ArnNotEquals": {"aws:PrincipalArn": PRINCIPALS.provisioning_role_arn}
    }


def test_bucket_policy_requires_tls() -> None:
    statement = by_sid(bucket_policy(), "DenyInsecureTransport")
    assert statement["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}


# --- Key policy -------------------------------------------------------------------------------


def key_policy() -> dict[str, Any]:
    return policies.tenant_key_policy(
        region=REGION,
        account_id=ACCOUNT,
        tenant_id=str(TENANT_A),
        vector_bucket=profile(TENANT_A).vector_bucket,
        principals=PRINCIPALS,
    )


def test_key_policy_never_hands_the_key_to_iam_for_use() -> None:
    """Without this, any IAM policy in the account could grant decrypt on a tenant key."""
    policy = key_policy()
    root = by_sid(policy, "AccountReadsMetadataOnly")
    assert root["Principal"] == {"AWS": f"arn:aws:iam::{ACCOUNT}:root"}
    assert actions(root) == set(policies.KEY_METADATA_ACTIONS)
    assert not actions(root) & (CRYPTO | TAGGING | {"kms:PutKeyPolicy", "kms:CreateGrant"})
    for statement in statements(policy, "Allow"):
        assert "kms:*" not in actions(statement)
        assert "kms:CreateGrant" not in actions(statement)


def test_provisioning_role_administers_but_never_decrypts() -> None:
    policy = key_policy()
    admin = by_sid(policy, "ProvisioningAdministers")
    assert admin["Principal"] == {"AWS": PRINCIPALS.provisioning_role_arn}
    assert not actions(admin) & CRYPTO
    assert actions(admin) >= TAGGING
    provisioning = [
        s
        for s in statements(policy, "Allow")
        if s["Principal"] == {"AWS": PRINCIPALS.provisioning_role_arn}
    ]
    granted = set().union(*(actions(s) for s in provisioning))
    assert not granted & {"kms:Encrypt", "kms:ReEncrypt*", "kms:CreateGrant", "kms:*"}
    # Regression (2026-11-23): S3 Vectors needs GenerateDataKey of whoever creates a vector
    # bucket and Decrypt of whoever creates a vector index. Both are granted only for calls
    # S3 Vectors makes on the role's behalf: never directly, and never through S3.
    use = by_sid(policy, "ProvisioningCreatesVectorBucketAndIndex")
    assert actions(use) == {"kms:GenerateDataKey", "kms:Decrypt"}
    assert use["Condition"] == {
        "StringEquals": {"kms:ViaService": f"s3vectors.{REGION}.amazonaws.com"}
    }
    unconditional = [
        s["Sid"] for s in provisioning if actions(s) & CRYPTO and s["Sid"] != use["Sid"]
    ]
    assert unconditional == []


def test_tenant_role_uses_the_key_only_for_its_own_tenant_and_only_through_storage() -> None:
    policy = key_policy()
    use = by_sid(policy, "TenantUsesThroughStorage")
    assert use["Principal"] == {"AWS": PRINCIPALS.tenant_role_arn}
    assert actions(use) == {"kms:Decrypt", "kms:GenerateDataKey"}
    assert use["Condition"]["StringEquals"] == {
        "aws:PrincipalTag/tenant_id": str(TENANT_A),
        "kms:ViaService": [f"s3.{REGION}.amazonaws.com", f"s3vectors.{REGION}.amazonaws.com"],
    }
    describe = by_sid(policy, "TenantDescribes")
    assert describe["Condition"] == {"StringEquals": {"aws:PrincipalTag/tenant_id": str(TENANT_A)}}
    for statement in (use, describe):
        assert not actions(statement) & TAGGING


def test_only_the_provisioning_role_may_tag_or_untag_a_tenant_key() -> None:
    policy = key_policy()
    deny = by_sid(policy, "OnlyProvisioningChangesTags")
    assert deny["Effect"] == "Deny"
    assert deny["Principal"] == {"AWS": "*"}
    assert actions(deny) == TAGGING
    assert deny["Condition"] == {
        "ArnNotEquals": {"aws:PrincipalArn": PRINCIPALS.provisioning_role_arn}
    }
    taggers = [s["Sid"] for s in statements(policy, "Allow") if actions(s) & TAGGING]
    assert taggers == ["ProvisioningAdministers"]


def test_scan_role_and_break_glass_get_only_what_they_need() -> None:
    policy = key_policy()
    scan = by_sid(policy, "MalwareScanReadsObjects")
    assert actions(scan) == {"kms:Decrypt", "kms:GenerateDataKey"}
    assert scan["Condition"] == {"StringEquals": {"kms:ViaService": f"s3.{REGION}.amazonaws.com"}}
    break_glass = by_sid(policy, "BreakGlass")
    assert break_glass["Principal"] == {"AWS": PRINCIPALS.break_glass_role_arn}
    assert "kms:Decrypt" in actions(break_glass)
    assert not actions(break_glass) & (TAGGING | {"kms:ScheduleKeyDeletion", "kms:CreateGrant"})


def test_s3_vectors_indexing_is_limited_to_this_tenants_vector_bucket() -> None:
    statement = by_sid(key_policy(), "S3VectorsIndexing")
    assert statement["Principal"] == {"Service": "indexing.s3vectors.amazonaws.com"}
    assert statement["Action"] == "kms:Decrypt"
    arn = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{profile(TENANT_A).vector_bucket}"
    assert statement["Condition"]["ArnLike"] == {"aws:SourceArn": [arn, f"{arn}/*"]}
    assert statement["Condition"]["StringEquals"] == {"aws:SourceAccount": ACCOUNT}


def vector_bucket_policy() -> dict[str, Any]:
    return policies.tenant_vector_bucket_policy(
        region=REGION,
        account_id=ACCOUNT,
        vector_bucket=profile(TENANT_A).vector_bucket,
        tenant_id=str(TENANT_A),
        principals=PRINCIPALS,
    )


def test_vector_bucket_policy_admits_only_the_tenant_role_and_the_provisioning_role() -> None:
    policy = vector_bucket_policy()
    assert {s["Effect"] for s in policy["Statement"]} == {"Deny"}
    arn = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{profile(TENANT_A).vector_bucket}"
    assert all(s["Resource"] == [arn, f"{arn}/*"] for s in policy["Statement"])
    everyone_else = by_sid(policy, "DenyEveryOtherPrincipal")
    assert everyone_else["Principal"] == "*" and everyone_else["Action"] == "s3vectors:*"
    assert everyone_else["Condition"] == {
        "ArnNotEquals": {
            "aws:PrincipalArn": [PRINCIPALS.tenant_role_arn, PRINCIPALS.provisioning_role_arn]
        },
        # S3 Vectors' own background indexing is not a principal to refuse.
        "Bool": {"aws:PrincipalIsAWSService": "false"},
    }
    # Not even the break-glass role or the scan role.
    admitted = everyone_else["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
    assert PRINCIPALS.break_glass_role_arn not in admitted
    assert PRINCIPALS.scan_role_arn not in admitted


def test_vector_bucket_policy_refuses_other_tenants_and_keeps_provisioning_from_vectors() -> None:
    policy = vector_bucket_policy()
    other_tenants = by_sid(policy, "DenyOtherTenants")
    assert other_tenants["Action"] == "s3vectors:*"
    assert other_tenants["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": PRINCIPALS.tenant_role_arn},
        "StringNotEquals": {"aws:PrincipalTag/tenant_id": str(TENANT_A)},
    }
    provisioning = by_sid(policy, "ProvisioningRoleNeverTouchesVectors")
    assert provisioning["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": PRINCIPALS.provisioning_role_arn}
    }
    assert set(provisioning["Action"]) == {
        "s3vectors:GetVectors",
        "s3vectors:QueryVectors",
        "s3vectors:ListVectors",
        "s3vectors:PutVectors",
        "s3vectors:DeleteVectors",
    }
    # It still manages the bucket, the index and this policy.
    assert not {"s3vectors:CreateIndex", "s3vectors:PutVectorBucketPolicy"} & set(
        provisioning["Action"]
    )


def test_two_tenants_policies_share_no_resource() -> None:
    a = policies.session_policy(StorageAccess.PIPELINE, profile(TENANT_A), account_id=ACCOUNT)
    b = policies.session_policy(StorageAccess.PIPELINE, profile(TENANT_B), account_id=ACCOUNT)
    resources_a = {r for s in a["Statement"] for r in as_list(s["Resource"])}
    resources_b = {r for s in b["Statement"] for r in as_list(s["Resource"])}
    assert not resources_a & resources_b
