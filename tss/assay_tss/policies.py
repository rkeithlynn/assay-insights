"""Every IAM, bucket and key policy that keeps tenants apart (BUILD_SPEC.md section 6).

One module, so the pieces can be read and tested together:

- `tenant_role_trust_policy`: only the TSS Lambda's role may assume the tenant role, and
  only with the three session tags and a source identity.
- `tenant_role_policy`: the one template, built from `${aws:PrincipalTag/...}`. A session
  reaches the bucket, vector bucket and face collection named by its tags, and the KMS key
  whose `tenant_id` tag equals its own.
- `session_policy`: the inline policy passed to AssumeRole. It names the exact bucket, key,
  index and collection, and narrows the actions to what the caller asked for.
- `worker_session_policy`: the same for the pipeline's worker task, narrowed further to one
  document's own object keys. In the inbox that is one object, the PDF's upload
  (`worker_pdf_upload_keys`), never a companion file's. Since stage 4a it also writes vectors
  to its tenant's index, and does nothing else with them: S3 Vectors has no permission
  narrower than an index, so this one is tenant-wide (owner, 2026-11-30).
- `tenant_bucket_policy` and `tenant_key_policy`: the resource side. They deny or withhold
  access from every principal except the four named in `Principals`, each for its own job.
- `tenant_vector_bucket_policy`: the same for the vector bucket, admitting only the tenant
  role and the provisioning role.

Tags are part of the lock: the role policy matches a key by its `tenant_id` tag. So only the
provisioning role may tag or untag a tenant key (or bucket), and the tenant role is denied
every tagging action. Bucket, vector bucket and collection are matched by name, which
cannot change.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from assay_tss import keys
from assay_tss.models import StorageAccess, TenantStorageProfile
from assay_tss.naming import (
    VECTOR_BUCKET_SUFFIX,
    cases_bucket_of,
    cases_pattern,
    tenant_pattern,
)

Policy = dict[str, Any]

VERSION = "2012-10-17"

# Session tags the TSS passes to AssumeRole, and the tag on every tenant resource.
TENANT_TAG = "tenant_id"
BUCKET_TAG = "bucket"
VECTOR_BUCKET_TAG = "vector_bucket"
# The tenant's cases bucket (owner, 2026-12-27): a fourth tag, so that the role's one
# template can name the bucket. A session of today has no statement for it in its own
# policy, so the tag alone gives a session nothing there.
CASES_BUCKET_TAG = "cases_bucket"
SESSION_TAG_KEYS = (TENANT_TAG, BUCKET_TAG, VECTOR_BUCKET_TAG, CASES_BUCKET_TAG)

# AWS limit on the plain text of an inline session policy.
SESSION_POLICY_MAX_CHARS = 2048

# --- Actions --------------------------------------------------------------------------

OBJECT_READ = ("s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectTagging")
# The only prefixes a READ session may read. inbox/ (unscanned) and quarantine/ (infected)
# are for PIPELINE sessions only.
READ_PREFIXES = (keys.ORIGINALS_PREFIX, keys.DERIVED_PREFIX, keys.CHAT_PREFIX)
# DeleteObject only adds a delete marker: the role never gets DeleteObjectVersion.
OBJECT_WRITE = (
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:AbortMultipartUpload",
    "s3:ListMultipartUploadParts",
)
BUCKET_LIST = ("s3:ListBucket", "s3:GetBucketLocation")
KEY_USE = ("kms:Decrypt", "kms:GenerateDataKey")
KEY_DESCRIBE = ("kms:DescribeKey",)
# QueryVectors needs GetVectors as well when it filters or returns metadata.
VECTOR_READ = (
    "s3vectors:GetIndex",
    "s3vectors:GetVectors",
    "s3vectors:QueryVectors",
    "s3vectors:ListVectors",
)
# Writing a vector, and nothing else: what a session's policy carries (owner, 2026-11-30).
VECTOR_PUT = ("s3vectors:PutVectors",)
# The tenant role's own template names deleting too. **One session policy passes it on,
# and only it** (owner, 2026-12-21): `VECTOR_CLEANUP`, the sweeper's, for the vectors of an
# attempt that is no longer its document's content. Every other session's policy is as N2
# of 2026-11-30 left it: none may delete a vector.
VECTOR_DELETE = ("s3vectors:DeleteVectors",)
VECTOR_WRITE = (*VECTOR_PUT, *VECTOR_DELETE)
# The vectors themselves. The provisioning role is denied all of it.
VECTOR_DATA_ACTIONS = (
    "s3vectors:GetVectors",
    "s3vectors:QueryVectors",
    "s3vectors:ListVectors",
    "s3vectors:PutVectors",
    "s3vectors:DeleteVectors",
)
FACE_COLLECTION = (
    "rekognition:DescribeCollection",
    "rekognition:IndexFaces",
    "rekognition:ListFaces",
    "rekognition:SearchFaces",
    "rekognition:SearchFacesByImage",
    "rekognition:DeleteFaces",
)

# What the tenant role may do in its cases bucket: read, write and remove an object, and
# list. The cases bucket has no versions and no Object Lock, so a delete there removes the
# object for good: that is what the bucket is for.
CASES_OBJECT_ACTIONS = ("s3:GetObject", "s3:PutObject", "s3:DeleteObject")
CASES_BUCKET_ACTIONS = (*CASES_OBJECT_ACTIONS, *BUCKET_LIST)
# What the scan role reads and tags, in a cases bucket under uploads/ only.
SCAN_OBJECT_ACTIONS = (
    "s3:GetObject",
    "s3:GetObjectVersion",
    "s3:GetObjectTagging",
    "s3:GetObjectVersionTagging",
    "s3:PutObjectTagging",
    "s3:PutObjectVersionTagging",
)

# Everything the tenant role may do in its bucket. The bucket policy denies it the rest.
TENANT_BUCKET_ACTIONS = (*OBJECT_READ, *OBJECT_WRITE, *BUCKET_LIST)

# Never allowed to a tenant session, whatever else changes: changing the tags and names the
# policies match on, starting another session, and getting around Object Lock.
TENANT_DENIED_ACTIONS = (
    "kms:TagResource",
    "kms:UntagResource",
    "s3:PutBucketTagging",
    "s3vectors:TagResource",
    "s3vectors:UntagResource",
    "rekognition:TagResource",
    "rekognition:UntagResource",
    "sts:AssumeRole",
    "sts:TagSession",
    "sts:SetSourceIdentity",
    "s3:BypassGovernanceRetention",
    "s3:DeleteObjectVersion",
    "s3:PutObjectRetention",
    "s3:PutObjectLegalHold",
)

# Object data. The provisioning role is denied all of it: it manages bucket settings only.
# (It keeps s3:ListBucket, which HeadBucket needs, so it can see key names but no content.)
OBJECT_DATA_ACTIONS = (
    "s3:GetObject*",
    "s3:PutObject*",
    "s3:DeleteObject*",
    "s3:RestoreObject",
    "s3:AbortMultipartUpload",
    "s3:ListMultipartUploadParts",
    "s3:ListBucketVersions",
    "s3:ListBucketMultipartUploads",
    "s3:BypassGovernanceRetention",
    "s3:ReplicateObject",
    "s3:ReplicateDelete",
    "s3:ReplicateTags",
    "s3:InitiateReplication",
)

# What GuardDuty Malware Protection for S3 does with the scan role (AWS's documented role
# policy): read and tag objects, check the bucket, turn on EventBridge notifications and
# write one test object.
SCAN_BUCKET_ACTIONS = (
    "s3:GetObject",
    "s3:GetObjectVersion",
    "s3:GetObjectTagging",
    "s3:GetObjectVersionTagging",
    "s3:PutObjectTagging",
    "s3:PutObjectVersionTagging",
    "s3:PutObject",
    "s3:ListBucket",
    "s3:GetBucketNotification",
    "s3:PutBucketNotification",
)

# What the provisioning role needs of a tenant key to create its vector bucket and index.
# Granted only for calls S3 Vectors makes on the role's behalf (kms:ViaService).
PROVISIONING_KEY_USE = ("kms:GenerateDataKey", "kms:Decrypt")
# Key administration by the provisioning role. No cryptographic operation is in this list.
KEY_ADMIN_ACTIONS = (
    "kms:DescribeKey",
    "kms:GetKeyPolicy",
    "kms:PutKeyPolicy",
    "kms:GetKeyRotationStatus",
    "kms:EnableKeyRotation",
    "kms:ListResourceTags",
    "kms:TagResource",
    "kms:UntagResource",
    "kms:UpdateKeyDescription",
    "kms:EnableKey",
    "kms:DisableKey",
    "kms:ScheduleKeyDeletion",
    "kms:CancelKeyDeletion",
    "kms:CreateAlias",
    "kms:UpdateAlias",
    "kms:DeleteAlias",
)
# Readable through IAM by the account (AWS Config, an auditor): metadata, never data.
KEY_METADATA_ACTIONS = (
    "kms:DescribeKey",
    "kms:GetKeyPolicy",
    "kms:GetKeyRotationStatus",
    "kms:ListResourceTags",
)
BREAK_GLASS_KEY_ACTIONS = (
    "kms:Decrypt",
    "kms:DescribeKey",
    "kms:GetKeyPolicy",
    "kms:PutKeyPolicy",
    "kms:GetKeyRotationStatus",
    "kms:ListResourceTags",
)
KEY_TAG_ACTIONS = ("kms:TagResource", "kms:UntagResource")

S3_VECTORS_INDEXING_SERVICE = "indexing.s3vectors.amazonaws.com"
S3_VECTORS_CONTEXT_KEYS = ("aws:s3vectors:arn", "aws:s3vectors:resource-id")


@dataclass(frozen=True)
class Principals:
    """The four roles a tenant's bucket and key policies know. Everyone else is refused."""

    tenant_role_arn: str  # data, through the TSS, one tenant per session
    break_glass_role_arn: str  # emergency read and policy repair; every use raises an alarm
    provisioning_role_arn: str  # settings, tags and policies; never object data or decrypt
    scan_role_arn: str  # GuardDuty Malware Protection: read and tag objects


def to_json(policy: Policy) -> str:
    return json.dumps(policy, separators=(",", ":"))


def _s3_service(region: str) -> str:
    return f"s3.{region}.amazonaws.com"


def _s3vectors_service(region: str) -> str:
    return f"s3vectors.{region}.amazonaws.com"


# --- The tenant role --------------------------------------------------------------------


def tenant_role_trust_policy(*, tss_role_arn: str, name_prefix: str) -> Policy:
    """Only the TSS Lambda's role, and only with all three tags and a source identity.

    One AssumeRole call with tags and a source identity is authorized as three actions, and
    STS checks each against its own request context: the tags are not in the context for
    `sts:SetSourceIdentity`. A single statement that put every condition on all three
    actions refused that action, and with it every AssumeRole. So there is one statement
    per action, each with only the conditions that apply to it, as AWS's own examples have:

    - `sts:AssumeRole` requires the tags and the source identity, so no session can exist
      without both;
    - `sts:TagSession` requires the tags, and no tag key but the four;
    - `sts:SetSourceIdentity` requires the source identity.

    **The fourth tag, `cases_bucket`** (owner, 2026-12-27), must name a cases bucket
    (`<prefix>-c-*`) **when it is given**. It is not required: a session without it is one of
    before the tag, and the role's template gives such a session nothing in any cases
    bucket (a statement whose resource names a tag the session lacks matches nothing). So
    the storage service of before this change is still admitted while a deploy is under way.
    """
    pattern = tenant_pattern(name_prefix)
    principal = {"AWS": tss_role_arn}
    tags = {
        f"aws:RequestTag/{TENANT_TAG}": "?*",
        f"aws:RequestTag/{BUCKET_TAG}": pattern,
        f"aws:RequestTag/{VECTOR_BUCKET_TAG}": pattern + VECTOR_BUCKET_SUFFIX,
    }
    cases_tag = {
        "StringLikeIfExists": {f"aws:RequestTag/{CASES_BUCKET_TAG}": cases_pattern(name_prefix)}
    }
    source_identity = {"sts:SourceIdentity": "?*"}
    only_these_tags = {"ForAllValues:StringEquals": {"aws:TagKeys": list(SESSION_TAG_KEYS)}}
    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "OnlyTheTenantStorageService",
                "Effect": "Allow",
                "Principal": principal,
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringLike": {**tags, **source_identity},
                    **cases_tag,
                    **only_these_tags,
                },
            },
            {
                "Sid": "WithTheThreeSessionTags",
                "Effect": "Allow",
                "Principal": principal,
                "Action": "sts:TagSession",
                "Condition": {"StringLike": tags, **cases_tag, **only_these_tags},
            },
            {
                "Sid": "WithASourceIdentity",
                "Effect": "Allow",
                "Principal": principal,
                "Action": "sts:SetSourceIdentity",
                "Condition": {"StringLike": source_identity},
            },
        ],
    }


def tenant_role_policy(*, region: str, account_id: str) -> Policy:
    """The one template. Every resource comes from the session's tags."""
    bucket = "arn:aws:s3:::${aws:PrincipalTag/" + BUCKET_TAG + "}"
    vectors = (
        f"arn:aws:s3vectors:{region}:{account_id}:bucket/"
        "${aws:PrincipalTag/" + VECTOR_BUCKET_TAG + "}/index/*"
    )
    collection = (
        f"arn:aws:rekognition:{region}:{account_id}:collection/"
        "${aws:PrincipalTag/" + BUCKET_TAG + "}"
    )
    cases = "arn:aws:s3:::${aws:PrincipalTag/" + CASES_BUCKET_TAG + "}"
    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "TenantObjects",
                "Effect": "Allow",
                "Action": [*OBJECT_READ, *OBJECT_WRITE],
                "Resource": f"{bucket}/*",
            },
            {
                "Sid": "TenantBucket",
                "Effect": "Allow",
                "Action": list(BUCKET_LIST),
                "Resource": bucket,
            },
            {
                # The tenant's cases bucket, by the session's fourth tag (owner, 2026-12-27).
                # A delete there removes the object for good. Every session's own policy
                # narrows this; none of today's names the cases bucket at all.
                "Sid": "CasesObjects",
                "Effect": "Allow",
                "Action": list(CASES_OBJECT_ACTIONS),
                "Resource": f"{cases}/*",
            },
            {
                "Sid": "CasesBucket",
                "Effect": "Allow",
                "Action": list(BUCKET_LIST),
                "Resource": cases,
            },
            {
                # A key ARN cannot be built from a tag, so the key is matched by its own tag.
                "Sid": "TenantKey",
                "Effect": "Allow",
                "Action": [*KEY_USE, *KEY_DESCRIBE],
                "Resource": f"arn:aws:kms:{region}:{account_id}:key/*",
                "Condition": {
                    "StringEquals": {
                        f"aws:ResourceTag/{TENANT_TAG}": "${aws:PrincipalTag/" + TENANT_TAG + "}"
                    }
                },
            },
            {
                "Sid": "TenantVectors",
                "Effect": "Allow",
                "Action": [*VECTOR_READ, *VECTOR_WRITE],
                "Resource": vectors,
            },
            {
                "Sid": "TenantFaces",
                "Effect": "Allow",
                "Action": list(FACE_COLLECTION),
                "Resource": collection,
            },
            {
                "Sid": "NeverTagsSessionsOrObjectLock",
                "Effect": "Deny",
                "Action": list(TENANT_DENIED_ACTIONS),
                "Resource": "*",
            },
        ],
    }


# --- The session ------------------------------------------------------------------------


def session_tags(profile: TenantStorageProfile) -> list[dict[str, str]]:
    return [
        {"Key": TENANT_TAG, "Value": str(profile.tenant_id)},
        {"Key": BUCKET_TAG, "Value": profile.bucket},
        {"Key": VECTOR_BUCKET_TAG, "Value": profile.vector_bucket},
        # By the bucket's own name: the same prefix and the same 8 hex digits.
        {"Key": CASES_BUCKET_TAG, "Value": cases_bucket_of(profile.bucket)},
    ]


def package_session_policy(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> Policy:
    """A session for one package of the tenant's cases bucket (temporary packages,
    slice 2): `uploads/{package}/` there and nothing else. No archive bucket, no
    vector, no face collection, no read of any object.

    - `case_upload`: put an object under the package's prefix, with the key use a
      write needs. For signing the package's upload links.
    - `case_remove`: delete an object under the package's prefix, and list the cases
      bucket **for exactly that prefix**, to see it empty. No key use: neither a
      delete nor a listing reads or writes an object's content.
    - `case_text_remove` (slice 3): delete **the one object that holds what was read
      from the package** (`text/{package}.json`), and list the cases bucket for exactly
      that key. Nothing under `uploads/`, no key use.
    """
    cases = f"arn:aws:s3:::{cases_bucket_of(profile.bucket)}"
    prefix = keys.cases_session_prefix(package_id)
    statements: list[dict[str, Any]]
    match access:
        case StorageAccess.CASE_UPLOAD:
            statements = [
                {"Effect": "Allow", "Action": ["s3:PutObject"], "Resource": f"{cases}/{prefix}*"},
                {
                    "Effect": "Allow",
                    "Action": ["kms:GenerateDataKey"],
                    "Resource": profile.kms_key_arn,
                },
            ]
        case StorageAccess.CASE_REMOVE:
            statements = [
                {
                    "Effect": "Allow",
                    "Action": ["s3:DeleteObject"],
                    "Resource": f"{cases}/{prefix}*",
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket"],
                    "Resource": cases,
                    "Condition": {"StringEquals": {"s3:prefix": prefix}},
                },
            ]
        case StorageAccess.CASE_TEXT_REMOVE:
            text_key = keys.cases_session_text_key(package_id)
            statements = [
                {
                    "Effect": "Allow",
                    "Action": ["s3:DeleteObject"],
                    "Resource": f"{cases}/{text_key}",
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket"],
                    "Resource": cases,
                    "Condition": {"StringEquals": {"s3:prefix": text_key}},
                },
            ]
        case _:
            raise ValueError("only case_upload and case_remove are bound to a package")
    return {"Version": VERSION, "Statement": statements}


def package_session_policy_json(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> str:
    text = to_json(package_session_policy(access, profile, package_id=package_id))
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


def package_record_policy(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> Policy:
    """A session of the API's for what the platform made from one package (owner,
    2026-12-27), in the tenant's cases bucket:

    - `case_text_read`: read that package's one text object. Issued only while the package is
      `ready` (`Resolver.resolve`).
    - `case_commentary`: read and write under `commentary/{package}/`.
    - `case_summary`: read and write under `summary/{package}/`.

    Nothing else: no uploaded file, no other package, no removal, no listing, no archive
    bucket, no vector, no face collection."""
    cases = f"arn:aws:s3:::{cases_bucket_of(profile.bucket)}"
    actions: tuple[str, ...]
    use: tuple[str, ...]
    match access:
        case StorageAccess.CASE_TEXT_READ:
            actions, use = ("s3:GetObject",), ("kms:Decrypt",)
            resource = f"{cases}/{keys.cases_session_text_key(package_id)}"
        case StorageAccess.CASE_COMMENTARY:
            actions, use = ("s3:GetObject", "s3:PutObject"), KEY_USE
            resource = f"{cases}/{keys.cases_session_commentary_prefix(package_id)}*"
        case StorageAccess.CASE_SUMMARY:
            actions, use = ("s3:GetObject", "s3:PutObject"), KEY_USE
            resource = f"{cases}/{keys.cases_session_summary_prefix(package_id)}*"
        case _:
            raise ValueError("only the API's three package sessions have this policy")
    return {
        "Version": VERSION,
        "Statement": [
            {"Effect": "Allow", "Action": list(actions), "Resource": resource},
            {"Effect": "Allow", "Action": list(use), "Resource": profile.kms_key_arn},
        ],
    }


def package_record_policy_json(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> str:
    text = to_json(package_record_policy(access, profile, package_id=package_id))
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


def package_record_removal_policy(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> Policy:
    """A session that removes a package's commentaries (`case_commentary_remove`) or its
    Envelope summaries (`case_summary_remove`) from the tenant's cases bucket when their
    period is over (owner, 2026-12-27), and lists that bucket under that one prefix, to see
    each gone. No key use: neither a delete nor a listing reads or writes an object's
    content. Nothing of the other kind, no uploaded file, no other package."""
    match access:
        case StorageAccess.CASE_COMMENTARY_REMOVE:
            prefix = keys.cases_session_commentary_prefix(package_id)
        case StorageAccess.CASE_SUMMARY_REMOVE:
            prefix = keys.cases_session_summary_prefix(package_id)
        case _:
            raise ValueError("only the two record removals have this policy")
    cases = f"arn:aws:s3:::{cases_bucket_of(profile.bucket)}"
    return {
        "Version": VERSION,
        "Statement": [
            {"Effect": "Allow", "Action": ["s3:DeleteObject"], "Resource": f"{cases}/{prefix}*"},
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket"],
                "Resource": cases,
                "Condition": {"StringLike": {"s3:prefix": f"{prefix}*"}},
            },
        ],
    }


def package_record_removal_policy_json(
    access: StorageAccess, profile: TenantStorageProfile, *, package_id: uuid.UUID
) -> str:
    text = to_json(package_record_removal_policy(access, profile, package_id=package_id))
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


# What a reading session may do with a package's uploaded files: read the object. No
# version by ID (a cases bucket keeps none), no tags, no listing.
PACKAGE_FILE_READ = ("s3:GetObject",)
# And with the package's one text object: read it and write it.
PACKAGE_TEXT_OBJECT = ("s3:GetObject", "s3:PutObject")


def package_read_policy(profile: TenantStorageProfile, *, package_id: uuid.UUID) -> Policy:
    """The worker's session for reading one **ready** package (temporary packages,
    slice 3): the objects under `uploads/{package}/` in the tenant's cases bucket, read;
    `text/{package}.json` there, read and written; the tenant's key, for both. Nothing
    else: no removal, no listing, no other package, no archive bucket, no vector, no
    face collection.

    **By the package's prefix, not by each file's key**: a package has up to twelve files,
    and twelve keys of two IDs each do not fit a session policy's 2,048 characters with
    room to spare. A package is `ready` only when every file under its prefix scanned
    clean, and the storage service issues this for a ready package only.

    The reserved isolation-test ID is no package's: refused here as everywhere a
    package's files are read."""
    if keys.is_reserved(package_id):
        raise ValueError("the reserved isolation-test ID is no package's")
    cases = f"arn:aws:s3:::{cases_bucket_of(profile.bucket)}"
    return {
        "Version": VERSION,
        "Statement": [
            {
                "Effect": "Allow",
                "Action": list(PACKAGE_FILE_READ),
                "Resource": f"{cases}/{keys.cases_package_prefix(package_id)}*",
            },
            {
                "Effect": "Allow",
                "Action": list(PACKAGE_TEXT_OBJECT),
                "Resource": f"{cases}/{keys.cases_text_key(package_id)}",
            },
            {"Effect": "Allow", "Action": list(KEY_USE), "Resource": profile.kms_key_arn},
        ],
    }


def package_read_policy_json(profile: TenantStorageProfile, *, package_id: uuid.UUID) -> str:
    text = to_json(package_read_policy(profile, package_id=package_id))
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


def session_policy(
    access: StorageAccess, profile: TenantStorageProfile, *, account_id: str
) -> Policy:
    """Exact ARNs only: this tenant's bucket, key, index and collection, nothing wider."""
    bucket = f"arn:aws:s3:::{profile.bucket}"
    key = profile.kms_key_arn
    index = profile.vector_index_arn(account_id)
    collection = profile.face_collection_arn(account_id)

    def allow(actions: tuple[str, ...], resource: str) -> dict[str, Any]:
        return {"Effect": "Allow", "Action": list(actions), "Resource": resource}

    statements: list[dict[str, Any]]
    match access:
        case StorageAccess.UPLOAD:
            statements = [
                allow(("s3:PutObject",), f"{bucket}/{keys.INBOX_PREFIX}*"),
                allow(("kms:GenerateDataKey",), key),
            ]
        case StorageAccess.CHAT:
            # A question, its passages and its answer, under chat/ in this tenant's bucket and
            # nowhere else (owner, 2026-12-07). No read, no listing, no other prefix.
            statements = [
                allow(("s3:PutObject",), f"{bucket}/{keys.CHAT_PREFIX}*"),
                allow(("kms:GenerateDataKey",), key),
            ]
        case StorageAccess.READ:
            # Never inbox/ or quarantine/: unscanned and infected files are the pipeline's
            # alone. No listing either.
            statements = [
                {
                    "Effect": "Allow",
                    "Action": list(OBJECT_READ),
                    "Resource": [f"{bucket}/{prefix}*" for prefix in READ_PREFIXES],
                },
                allow(("kms:Decrypt", *KEY_DESCRIBE), key),
                allow(VECTOR_READ, index),
            ]
        case StorageAccess.PIPELINE:
            # Every object, by key, but no listing: the pipeline works from database rows and
            # scan events only. Vectors are read and written, never deleted (N2, 2026-11-30).
            statements = [
                allow((*OBJECT_READ, *OBJECT_WRITE), f"{bucket}/*"),
                allow((*KEY_USE, *KEY_DESCRIBE), key),
                allow((*VECTOR_READ, *VECTOR_PUT), index),
                allow(FACE_COLLECTION, collection),
            ]
        case StorageAccess.VECTOR_CLEANUP:
            # Removing vectors from this tenant's one index, and the key use S3 Vectors
            # needs of its caller for any vector operation. No object, no read of a vector,
            # no write of one, no listing, no face collection.
            # **The key is usable only through S3 Vectors** (owner, 2026-12-22): the
            # tenant key's own policy already holds the tenant role to S3 and S3 Vectors,
            # and this session has no S3 action; the condition says it in the session's
            # own policy too, so it does not rest on the other two.
            statements = [
                allow(VECTOR_DELETE, index),
                {
                    **allow(("kms:Decrypt",), key),
                    "Condition": {
                        "StringEquals": {"kms:ViaService": _s3vectors_service(profile.region)}
                    },
                },
            ]
        case StorageAccess.WORKER:
            raise ValueError("a worker's policy names its document: use worker_session_policy")
        case StorageAccess.CASE_UPLOAD | StorageAccess.CASE_REMOVE | StorageAccess.CASE_TEXT_REMOVE:
            raise ValueError("a package's policy names its package: use package_session_policy")
        case StorageAccess.CASE_READ:
            raise ValueError("a package's read names its package: use package_read_policy")
        case (
            StorageAccess.CASE_TEXT_READ
            | StorageAccess.CASE_COMMENTARY
            | StorageAccess.CASE_SUMMARY
        ):
            raise ValueError("a package's record names its package: use package_record_policy")
        case StorageAccess.CASE_COMMENTARY_REMOVE | StorageAccess.CASE_SUMMARY_REMOVE:
            raise ValueError("a record's removal names its package: package_record_removal_policy")
    return {"Version": VERSION, "Statement": statements}


# What a worker session may do with the one inbox file it was given: read it, by version.
WORKER_INBOX_READ = ("s3:GetObject", "s3:GetObjectVersion")
# And with its document's own stored objects: read them and write new versions. No delete,
# no tagging, no listing.
WORKER_OWN_OBJECTS = (*WORKER_INBOX_READ, "s3:PutObject")
# The PDF's upload, and nothing else in the inbox (owner, 2026-11-27). The task never reads a
# companion file: the pipeline's `companion` step does, with its own PIPELINE context.
WORKER_MAX_INBOX_KEYS = 1
# And with its tenant's vector index: write a vector. Nothing else (owner, 2026-11-30, P4).
WORKER_VECTOR_ACTIONS = VECTOR_PUT


def worker_pdf_upload_keys(document_id: uuid.UUID, listed: Sequence[str]) -> tuple[str, ...]:
    """Of the inbox keys a grant's row lists, the one a worker session may read: its
    document's PDF upload.

    A PDF is registered under its document's own ID (`inbox/{batch}/{document ID}`), so the
    key itself says which upload it is, and nothing else is asked of the database. A companion
    file's upload, first or replacement, has a file ID of its own: the row lists it, and it is
    left out. A listed key that is not an upload key at all is not one the pipeline wrote, and
    is refused outright.
    """
    own: set[str] = set()
    for key in listed:
        parsed = keys.parse_inbox_key(key)
        if parsed is None:
            raise ValueError("not an inbox upload key")
        if parsed[1] == document_id:
            own.add(key)
    return tuple(sorted(own))


def worker_document_keys(document_id: uuid.UUID) -> tuple[str, ...]:
    """The stored objects of one document that the worker task reads or writes: its
    original, its text and its fields.

    Not `originals/{doc}.companion.json`: the pipeline's `companion` step stores that, with
    its own PIPELINE context, and the task has had no use for the key since (owner decision F,
    2026-11-27).
    """
    return (
        keys.original_key(document_id),
        keys.text_key(document_id),
        keys.fields_key(document_id),
    )


def worker_session_policy(
    profile: TenantStorageProfile,
    *,
    document_id: uuid.UUID,
    inbox_keys: Sequence[str],
    account_id: str,
) -> Policy:
    """One document of one tenant: its PDF's upload (read) and its own stored objects; and
    writing vectors to its tenant's index.

    Nothing under quarantine/ or chat/, no other document's keys, no face collection, no
    listing.

    **Vectors: `PutVectors` on the tenant's one index, and nothing else** (owner, 2026-11-30,
    P4). No reading, querying or listing a vector, no deleting one, not even reading the
    index's own settings. This is the one part of a worker's credentials that is not scoped to
    its document: S3 Vectors' only resources are a vector bucket and an index, and it has no
    condition on a vector's key. So a worker session can write any key of its own tenant's
    index, and nothing of another tenant's. What bounds it is in the database: each chunk's
    row, bound to the worker's document and attempt, holds the chunk's digest, and a search
    hit counts only against its row (BUILD_SPEC.md section 14).

    `inbox_keys` is what `worker_pdf_upload_keys` kept of the grant's
    database row. It is checked again here, so that nothing else can be put into a worker's
    policy whoever calls this: at most one key, and that one the upload registered under the
    document's own ID (`inbox/{batch}/{document ID}`). A companion file's upload is refused.
    The reserved isolation-test document ID is refused by the key builders.
    """
    inbox = sorted(set(inbox_keys))
    if len(inbox) > WORKER_MAX_INBOX_KEYS:
        raise ValueError("a worker reads one inbox object: its document's PDF upload")
    for key in inbox:
        parsed = keys.parse_inbox_key(key)
        if parsed is None:
            raise ValueError("not an inbox upload key")
        if parsed[1] != document_id:
            raise ValueError("not the upload of this document's PDF")
    bucket = f"arn:aws:s3:::{profile.bucket}"
    statements: list[dict[str, Any]] = []
    if inbox:
        statements.append(
            {
                "Effect": "Allow",
                "Action": list(WORKER_INBOX_READ),
                "Resource": [f"{bucket}/{key}" for key in inbox],
            }
        )
    statements += [
        {
            "Effect": "Allow",
            "Action": list(WORKER_OWN_OBJECTS),
            "Resource": [f"{bucket}/{key}" for key in worker_document_keys(document_id)],
        },
        {
            "Effect": "Allow",
            "Action": [*KEY_USE, *KEY_DESCRIBE],
            "Resource": profile.kms_key_arn,
        },
        {
            "Effect": "Allow",
            "Action": list(WORKER_VECTOR_ACTIONS),
            "Resource": profile.vector_index_arn(account_id),
        },
    ]
    return {"Version": VERSION, "Statement": statements}


def worker_session_policy_json(
    profile: TenantStorageProfile,
    *,
    document_id: uuid.UUID,
    inbox_keys: Sequence[str],
    account_id: str,
) -> str:
    text = to_json(
        worker_session_policy(
            profile, document_id=document_id, inbox_keys=inbox_keys, account_id=account_id
        )
    )
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


def session_policy_json(
    access: StorageAccess, profile: TenantStorageProfile, *, account_id: str
) -> str:
    text = to_json(session_policy(access, profile, account_id=account_id))
    if len(text) > SESSION_POLICY_MAX_CHARS:
        raise ValueError(f"session policy is {len(text)} characters; the limit is 2048")
    return text


# --- A tenant's bucket ------------------------------------------------------------------


def tenant_bucket_policy(*, bucket: str, tenant_id: str, principals: Principals) -> Policy:
    """Deny everything to everyone, except each of the four roles for its own job.

    A bucket policy cannot grant what an identity policy withholds here: every statement is
    a Deny. The roles' own policies do the allowing.
    """
    bucket_arn = f"arn:aws:s3:::{bucket}"
    both = [bucket_arn, f"{bucket_arn}/*"]
    p = principals

    def is_role(arn: str) -> dict[str, Any]:
        return {"ArnEquals": {"aws:PrincipalArn": arn}}

    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "DenyInsecureTransport",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
            },
            {
                "Sid": "DenyEveryOtherPrincipal",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {
                    "ArnNotEquals": {
                        "aws:PrincipalArn": [
                            p.tenant_role_arn,
                            p.break_glass_role_arn,
                            p.provisioning_role_arn,
                            p.scan_role_arn,
                        ]
                    }
                },
            },
            {
                # The tenant role is shared by every tenant; the session tag says which one.
                "Sid": "DenyOtherTenants",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {
                    **is_role(p.tenant_role_arn),
                    "StringNotEquals": {f"aws:PrincipalTag/{TENANT_TAG}": tenant_id},
                },
            },
            {
                "Sid": "TenantRoleObjectsOnly",
                "Effect": "Deny",
                "Principal": "*",
                "NotAction": list(TENANT_BUCKET_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.tenant_role_arn),
            },
            {
                "Sid": "ProvisioningRoleNeverTouchesObjects",
                "Effect": "Deny",
                "Principal": "*",
                "Action": list(OBJECT_DATA_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.provisioning_role_arn),
            },
            {
                "Sid": "ScanRoleScansOnly",
                "Effect": "Deny",
                "Principal": "*",
                "NotAction": list(SCAN_BUCKET_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.scan_role_arn),
            },
            {
                "Sid": "ScanRoleWritesOnlyItsTestObject",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutObject",
                "NotResource": f"{bucket_arn}/{keys.SCAN_VALIDATION_KEY}",
                "Condition": is_role(p.scan_role_arn),
            },
            {
                "Sid": "OnlyProvisioningChangesTags",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutBucketTagging",
                "Resource": bucket_arn,
                "Condition": {"ArnNotEquals": {"aws:PrincipalArn": p.provisioning_role_arn}},
            },
        ],
    }


# --- A tenant's cases bucket ------------------------------------------------------------


def cases_bucket_policy(*, bucket: str, tenant_id: str, principals: Principals) -> Policy:
    """A tenant's cases bucket (owner, 2026-12-27): every statement a Deny, as the tenant
    bucket's are. Three roles are admitted, each for its own job:

    - the tenant role tagged for this tenant: objects and listing, nothing else;
    - the scan role: reading and tagging under `uploads/` only, and its one test object;
    - the provisioning role: the bucket's settings, never an object.

    **The break-glass role is not admitted**: what is here is temporary, and can be made
    again from the files it was made from.
    """
    bucket_arn = f"arn:aws:s3:::{bucket}"
    both = [bucket_arn, f"{bucket_arn}/*"]
    p = principals

    def is_role(arn: str) -> dict[str, Any]:
        return {"ArnEquals": {"aws:PrincipalArn": arn}}

    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "DenyInsecureTransport",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
            },
            {
                "Sid": "DenyEveryOtherPrincipal",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {
                    "ArnNotEquals": {
                        "aws:PrincipalArn": [
                            p.tenant_role_arn,
                            p.provisioning_role_arn,
                            p.scan_role_arn,
                        ]
                    }
                },
            },
            {
                "Sid": "DenyOtherTenants",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:*",
                "Resource": both,
                "Condition": {
                    **is_role(p.tenant_role_arn),
                    "StringNotEquals": {f"aws:PrincipalTag/{TENANT_TAG}": tenant_id},
                },
            },
            {
                "Sid": "TenantRoleObjectsOnly",
                "Effect": "Deny",
                "Principal": "*",
                "NotAction": list(CASES_BUCKET_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.tenant_role_arn),
            },
            {
                "Sid": "ProvisioningRoleNeverTouchesObjects",
                "Effect": "Deny",
                "Principal": "*",
                "Action": list(OBJECT_DATA_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.provisioning_role_arn),
            },
            {
                "Sid": "ScanRoleScansOnly",
                "Effect": "Deny",
                "Principal": "*",
                "NotAction": list(SCAN_BUCKET_ACTIONS),
                "Resource": both,
                "Condition": is_role(p.scan_role_arn),
            },
            {
                "Sid": "ScanRoleReadsUploadsOnly",
                "Effect": "Deny",
                "Principal": "*",
                "Action": list(SCAN_OBJECT_ACTIONS),
                "NotResource": f"{bucket_arn}/{keys.CASES_UPLOADS_PREFIX}*",
                "Condition": is_role(p.scan_role_arn),
            },
            {
                "Sid": "ScanRoleWritesOnlyItsTestObject",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutObject",
                "NotResource": f"{bucket_arn}/{keys.SCAN_VALIDATION_KEY}",
                "Condition": is_role(p.scan_role_arn),
            },
            {
                "Sid": "OnlyProvisioningChangesTags",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutBucketTagging",
                "Resource": bucket_arn,
                "Condition": {"ArnNotEquals": {"aws:PrincipalArn": p.provisioning_role_arn}},
            },
        ],
    }


# --- A tenant's vector bucket -----------------------------------------------------------


def tenant_vector_bucket_policy(
    *,
    region: str,
    account_id: str,
    vector_bucket: str,
    tenant_id: str,
    principals: Principals,
) -> Policy:
    """Admit only the tenant role (tagged for this tenant) and the provisioning role.

    Every statement is a Deny, as in the bucket policy. The break-glass role is not
    admitted: vectors are derived from the documents and can be rebuilt. AWS services
    acting on their own behalf (S3 Vectors' background indexing) are left alone.
    """
    bucket_arn = f"arn:aws:s3vectors:{region}:{account_id}:bucket/{vector_bucket}"
    # The bucket itself, and every index in it.
    both = [bucket_arn, f"{bucket_arn}/*"]
    p = principals
    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "DenyEveryOtherPrincipal",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3vectors:*",
                "Resource": both,
                "Condition": {
                    "ArnNotEquals": {
                        "aws:PrincipalArn": [p.tenant_role_arn, p.provisioning_role_arn]
                    },
                    "Bool": {"aws:PrincipalIsAWSService": "false"},
                },
            },
            {
                "Sid": "DenyOtherTenants",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3vectors:*",
                "Resource": both,
                "Condition": {
                    "ArnEquals": {"aws:PrincipalArn": p.tenant_role_arn},
                    "StringNotEquals": {f"aws:PrincipalTag/{TENANT_TAG}": tenant_id},
                },
            },
            {
                "Sid": "ProvisioningRoleNeverTouchesVectors",
                "Effect": "Deny",
                "Principal": "*",
                "Action": list(VECTOR_DATA_ACTIONS),
                "Resource": both,
                "Condition": {"ArnEquals": {"aws:PrincipalArn": p.provisioning_role_arn}},
            },
        ],
    }


# --- A tenant's key ---------------------------------------------------------------------


def tenant_key_policy(
    *,
    region: str,
    account_id: str,
    tenant_id: str,
    vector_bucket: str,
    principals: Principals,
) -> Policy:
    """No statement hands the key to the account's IAM policies for use.

    The usual `kms:*` for the account root is absent, so no IAM policy anywhere can grant
    decrypt on a tenant key: only the principals named here can use it.
    """
    p = principals
    s3 = _s3_service(region)
    vectors = _s3vectors_service(region)
    vector_bucket_arn = f"arn:aws:s3vectors:{region}:{account_id}:bucket/{vector_bucket}"
    tenant_tag = {f"aws:PrincipalTag/{TENANT_TAG}": tenant_id}
    return {
        "Version": VERSION,
        "Statement": [
            {
                "Sid": "AccountReadsMetadataOnly",
                "Effect": "Allow",
                "Principal": {"AWS": f"arn:aws:iam::{account_id}:root"},
                "Action": list(KEY_METADATA_ACTIONS),
                "Resource": "*",
            },
            {
                "Sid": "ProvisioningAdministers",
                "Effect": "Allow",
                "Principal": {"AWS": p.provisioning_role_arn},
                "Action": list(KEY_ADMIN_ACTIONS),
                "Resource": "*",
            },
            {
                # S3 Vectors requires both of whoever creates a vector bucket (GenerateDataKey)
                # and a vector index (Decrypt) with this key, and uses the key on the
                # caller's behalf. The condition limits them to exactly that: the role cannot
                # call KMS itself, and cannot use the key through S3, where the documents
                # are. It still cannot read a vector: its own policy has no vector data
                # action and the vector bucket's policy denies it every one.
                "Sid": "ProvisioningCreatesVectorBucketAndIndex",
                "Effect": "Allow",
                "Principal": {"AWS": p.provisioning_role_arn},
                "Action": list(PROVISIONING_KEY_USE),
                "Resource": "*",
                "Condition": {"StringEquals": {"kms:ViaService": vectors}},
            },
            {
                "Sid": "TenantUsesThroughStorage",
                "Effect": "Allow",
                "Principal": {"AWS": p.tenant_role_arn},
                "Action": list(KEY_USE),
                "Resource": "*",
                "Condition": {"StringEquals": {**tenant_tag, "kms:ViaService": [s3, vectors]}},
            },
            {
                "Sid": "TenantDescribes",
                "Effect": "Allow",
                "Principal": {"AWS": p.tenant_role_arn},
                "Action": list(KEY_DESCRIBE),
                "Resource": "*",
                "Condition": {"StringEquals": tenant_tag},
            },
            {
                "Sid": "MalwareScanReadsObjects",
                "Effect": "Allow",
                "Principal": {"AWS": p.scan_role_arn},
                "Action": list(KEY_USE),
                "Resource": "*",
                "Condition": {"StringEquals": {"kms:ViaService": s3}},
            },
            {
                "Sid": "BreakGlass",
                "Effect": "Allow",
                "Principal": {"AWS": p.break_glass_role_arn},
                "Action": list(BREAK_GLASS_KEY_ACTIONS),
                "Resource": "*",
            },
            {
                # S3 Vectors maintains the index in the background (AWS's documented statement,
                # narrowed to this tenant's vector bucket).
                "Sid": "S3VectorsIndexing",
                "Effect": "Allow",
                "Principal": {"Service": S3_VECTORS_INDEXING_SERVICE},
                "Action": "kms:Decrypt",
                "Resource": "*",
                "Condition": {
                    "ArnLike": {"aws:SourceArn": [vector_bucket_arn, f"{vector_bucket_arn}/*"]},
                    "StringEquals": {"aws:SourceAccount": account_id},
                    "ForAnyValue:StringEquals": {
                        "kms:EncryptionContextKeys": list(S3_VECTORS_CONTEXT_KEYS)
                    },
                },
            },
            {
                # The tenant role's policy matches this key by its tenant_id tag.
                "Sid": "OnlyProvisioningChangesTags",
                "Effect": "Deny",
                "Principal": {"AWS": "*"},
                "Action": list(KEY_TAG_ACTIONS),
                "Resource": "*",
                "Condition": {"ArnNotEquals": {"aws:PrincipalArn": p.provisioning_role_arn}},
            },
        ],
    }
