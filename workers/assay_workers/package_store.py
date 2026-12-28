"""Removing a package's uploaded files from the tenant's cases bucket, and proving it
(temporary packages, slice 2; owner, 2026-12-27).

A `case_remove` session, issued by the storage service for one package: it may delete an
object under `uploads/{package}/` and list the cases bucket for exactly that prefix. **It
reads no object and writes none**, and it reaches nothing of the archive bucket. A delete in
a cases bucket is final: the bucket has no versioning.

**The only listings a tenant session ever makes** (owner, 2026-12-28: "Code may list one
package's prefix in a cases bucket, to remove its files and see them gone"), in three
functions of this module and nowhere else: `S3PackageRemover._listed` lists one package's
uploaded files; `S3PackageTextRemover._listed` and `S3RecordRemover.remove` each ask for
exactly one key of that package. `tests/unit/test_no_listing.py` names the three. A
listing shows keys, which are two IDs, and sizes. The pipeline still works from database
rows and scan events: what a package's files *are* comes from its rows; the listing only
shows what is still there.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Protocol

from assay_db import records
from assay_tss import keys
from assay_tss.client import TssClient
from assay_tss.models import StorageAccess, StorageContext, source_identity
from assay_workers.runtime import AWS_CONFIG

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# The most objects one pass removes, and the most passes one call makes. A package has at
# most a dozen files; more than this under one prefix is not a package's doing.
PASS_KEYS = 1000
MAX_PASSES = 3


class TooManyObjects(RuntimeError):
    """More objects under one package's prefix than a removal takes. By count only."""


class PackageRemover(Protocol):
    def remove(self) -> int:
        """Remove every object under the package's prefix. How many were removed."""
        ...

    def seen_empty(self) -> bool:
        """Whether a listing of the package's prefix shows nothing."""
        ...


class PackageRemoverSource(Protocol):
    def package_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> PackageRemover: ...

    def package_text_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> PackageRemover:
        """What removes the one object that holds what was read from the package."""
        ...


class S3PackageRemover:
    def __init__(self, ctx: StorageContext) -> None:
        if ctx.access is not StorageAccess.CASE_REMOVE or ctx.package_id is None:
            raise ValueError("a package's objects are removed with a CASE_REMOVE context only")
        self._bucket = ctx.cases_bucket
        self._prefix = keys.cases_session_prefix(ctx.package_id)
        self._s3: S3Client = ctx.session().client("s3", region_name=ctx.region, config=AWS_CONFIG)

    def _listed(self) -> list[str]:
        """The keys under the package's prefix, one page: the only listing there is."""
        page = self._s3.list_objects_v2(Bucket=self._bucket, Prefix=self._prefix, MaxKeys=PASS_KEYS)
        found = [str(item["Key"]) for item in page.get("Contents", [])]
        # Never act on a key outside the prefix, whatever the answer holds.
        return [key for key in found if key.startswith(self._prefix)]

    def remove(self) -> int:
        removed = 0
        for _ in range(MAX_PASSES):
            found = self._listed()
            if not found:
                return removed
            for key in found:
                self._s3.delete_object(Bucket=self._bucket, Key=key)
                removed += 1
        if self._listed():
            raise TooManyObjects(f"over {MAX_PASSES * PASS_KEYS} objects under one package")
        return removed

    def seen_empty(self) -> bool:
        return not self._listed()


class S3PackageTextRemover:
    """Removes the one object that holds what was read from a package
    (`text/{package}.json`), with a `case_text_remove` session, and sees it gone. It reads
    nothing and writes nothing, and never acts on any other key, whatever a listing
    answers."""

    def __init__(self, ctx: StorageContext) -> None:
        if ctx.access is not StorageAccess.CASE_TEXT_REMOVE or ctx.package_id is None:
            raise ValueError(
                "what was read from a package is removed with a CASE_TEXT_REMOVE context only"
            )
        self._bucket = ctx.cases_bucket
        self._key = keys.cases_session_text_key(ctx.package_id)
        self._s3: S3Client = ctx.session().client("s3", region_name=ctx.region, config=AWS_CONFIG)

    def _listed(self) -> bool:
        """Whether the object is there: a listing for exactly its key. (A listing by
        prefix also answers with a longer key that begins the same way: only the key
        itself counts.)"""
        page = self._s3.list_objects_v2(Bucket=self._bucket, Prefix=self._key, MaxKeys=PASS_KEYS)
        return any(str(item["Key"]) == self._key for item in page.get("Contents", []))

    def remove(self) -> int:
        if not self._listed():
            return 0
        self._s3.delete_object(Bucket=self._bucket, Key=self._key)
        return 1

    def seen_empty(self) -> bool:
        return not self._listed()


class S3RecordRemover:
    """Removes one commentary or one Envelope summary of a package at a time, and looks for
    it afterwards: a listing for exactly its key. With a session for that kind and that
    package, which reaches nothing else; a key outside its prefix is refused here first."""

    def __init__(self, ctx: StorageContext) -> None:
        prefix_of = RECORD_REMOVAL_PREFIXES.get(ctx.access)
        if prefix_of is None or ctx.package_id is None:
            raise ValueError("a package's record is removed with its own removal context only")
        self._bucket = ctx.cases_bucket
        self._prefix = prefix_of(ctx.package_id)
        self._s3: S3Client = ctx.session().client("s3", region_name=ctx.region, config=AWS_CONFIG)

    def remove(self, key: str) -> bool:
        if not key.startswith(self._prefix):
            raise ValueError("not a record of this context's package and kind")
        self._s3.delete_object(Bucket=self._bucket, Key=key)
        page = self._s3.list_objects_v2(Bucket=self._bucket, Prefix=key, MaxKeys=PASS_KEYS)
        return not any(str(item["Key"]) == key for item in page.get("Contents", []))


RECORD_REMOVAL_PREFIXES = {
    StorageAccess.CASE_COMMENTARY_REMOVE: keys.cases_session_commentary_prefix,
    StorageAccess.CASE_SUMMARY_REMOVE: keys.cases_session_summary_prefix,
}
RECORD_REMOVALS = {
    records.COMMENTARY: StorageAccess.CASE_COMMENTARY_REMOVE,
    records.SUMMARY: StorageAccess.CASE_SUMMARY_REMOVE,
}


class TssPackageRemoverSource:
    def __init__(self, endpoint_url: str, *, region: str) -> None:
        self._client = TssClient(endpoint_url, region=region)

    def package_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> PackageRemover:
        ctx = self._client.resolve(
            tenant_id,
            StorageAccess.CASE_REMOVE,
            source_identity(service, job),
            package_id=package_id,
        )
        return S3PackageRemover(ctx)

    def package_text_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, service: str, job: str
    ) -> PackageRemover:
        ctx = self._client.resolve(
            tenant_id,
            StorageAccess.CASE_TEXT_REMOVE,
            source_identity(service, job),
            package_id=package_id,
        )
        return S3PackageTextRemover(ctx)

    def record_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, kind: str, service: str, job: str
    ) -> S3RecordRemover:
        ctx = self._client.resolve(
            tenant_id,
            RECORD_REMOVALS[kind],
            source_identity(service, job),
            package_id=package_id,
        )
        return S3RecordRemover(ctx)
