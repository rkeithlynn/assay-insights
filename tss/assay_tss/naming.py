"""Names of a tenant's storage resources.

Every name is `<prefix>-t-<8 hex>`, where the 8 hex digits are the start of the tenant ID.
A name never contains the customer's name (section 6, rule 1). Names cannot be changed
after creation, so the tenant role's policy can match on them.

**The cases bucket** (owner, 2026-12-27; temporary packages, slice 1) is `<prefix>-c-<8 hex>`,
with the same 8 hex digits: what is uploaded for a draft package and what is made from it,
kept for the tenant's period and no longer. No pattern for a tenant's other resources
(`<prefix>-t-*`) matches it, and its own pattern (`<prefix>-c-*`) matches none of them.
"""

from __future__ import annotations

import re
import uuid

# The one vector index in a tenant's vector bucket.
VECTOR_INDEX = "documents"
VECTOR_BUCKET_SUFFIX = "-vectors"

_PREFIX = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")


def check_prefix(name_prefix: str) -> str:
    if not _PREFIX.match(name_prefix):
        raise ValueError(f"name prefix {name_prefix!r} must be lower-case letters, digits, hyphens")
    return name_prefix


def tenant_slug(name_prefix: str, tenant_id: uuid.UUID) -> str:
    return f"{check_prefix(name_prefix)}-t-{tenant_id.hex[:8]}"


def bucket_name(name_prefix: str, tenant_id: uuid.UUID) -> str:
    return tenant_slug(name_prefix, tenant_id)


def vector_bucket_name(name_prefix: str, tenant_id: uuid.UUID) -> str:
    return tenant_slug(name_prefix, tenant_id) + VECTOR_BUCKET_SUFFIX


def face_collection_id(name_prefix: str, tenant_id: uuid.UUID) -> str:
    """The Rekognition collection has the bucket's name."""
    return tenant_slug(name_prefix, tenant_id)


def key_alias(name_prefix: str, tenant_id: uuid.UUID) -> str:
    return f"alias/{tenant_slug(name_prefix, tenant_id)}"


def tenant_pattern(name_prefix: str) -> str:
    """Matches every tenant's bucket and collection name, for IAM resource ARNs."""
    return f"{check_prefix(name_prefix)}-t-*"


_ARCHIVE = re.compile(r"^(?P<prefix>[a-z][a-z0-9-]{1,30}[a-z0-9])-t-(?P<hex>[0-9a-f]{8})$")


def cases_bucket_name(name_prefix: str, tenant_id: uuid.UUID) -> str:
    return f"{check_prefix(name_prefix)}-c-{tenant_id.hex[:8]}"


def cases_bucket_of(bucket: str) -> str:
    """The cases bucket that goes with a tenant's bucket, by its name alone: the same prefix
    and the same 8 hex digits. A name that is not a tenant bucket's has none."""
    match = _ARCHIVE.match(bucket)
    if match is None:
        raise ValueError("not a tenant bucket's name")
    return f"{match['prefix']}-c-{match['hex']}"


def cases_pattern(name_prefix: str) -> str:
    """Matches every tenant's cases bucket, and no other bucket, for IAM resource ARNs."""
    return f"{check_prefix(name_prefix)}-c-*"
