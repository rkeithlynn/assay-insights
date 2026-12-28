"""A draft package's own objects in the tenant's cases bucket, as the API reads and writes
them (owner, 2026-12-27): what was read from the package, and the record made of it.

- `text`: the package's text object (`text/{package}.json`), with a `case_text_read`
  context, which the storage service issues only while the package is `ready`.
- `put`, `get`: one record under the package's own prefix: a Contract Analysis commentary
  with a `case_commentary` context, an Envelope summary with a `case_summary` one. **Each
  context reaches its own prefix and not the other's**, here and in the storage service.

**This module is neither page's**: it moves bytes, and makes nothing of them. Nothing here
reaches an uploaded file, the archive bucket or another package, and nothing is removed.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from typing import Any, Protocol

from fastapi import HTTPException
from fastapi import status as http
from sqlalchemy import Connection

from assay_api.storage import PackageStorage
from assay_api.texts import MAX_TEXT_OBJECT_BYTES
from assay_db import packages
from assay_tss import keys
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess, StorageContext

log = logging.getLogger(__name__)

# The prefix each record's context may write and read, and no other.
RECORD_PREFIXES: Mapping[StorageAccess, str] = {
    StorageAccess.CASE_COMMENTARY: keys.CASES_COMMENTARY_PREFIX,
    StorageAccess.CASE_SUMMARY: keys.CASES_SUMMARY_PREFIX,
}


class PackageObjects(Protocol):
    def text(self, ctx: StorageContext) -> bytes | None: ...

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None: ...

    def get(self, ctx: StorageContext, key: str) -> bytes: ...


def check_record_key(ctx: StorageContext, key: str) -> None:
    """A record's key is under its own context's prefix and its own package's."""
    prefix = RECORD_PREFIXES.get(ctx.access)
    if prefix is None or ctx.package_id is None or not key.startswith(f"{prefix}{ctx.package_id}/"):
        raise ValueError("a package's record is under its own prefix, with its own context only")


class S3PackageObjects:
    def _client(self, ctx: StorageContext) -> Any:
        return ctx.session().client("s3", region_name=ctx.region)

    def text(self, ctx: StorageContext) -> bytes | None:
        """None for an object too large to read into the API's memory."""
        if ctx.access is not StorageAccess.CASE_TEXT_READ:
            raise ValueError("what was read from a package needs a CASE_TEXT_READ context")
        found = self._client(ctx).get_object(Bucket=ctx.cases_bucket, Key=ctx.cases_text_key())
        if int(found.get("ContentLength") or 0) > MAX_TEXT_OBJECT_BYTES:
            return None
        body: bytes = found["Body"].read()
        return body

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        check_record_key(ctx, key)
        self._client(ctx).put_object(
            Bucket=ctx.cases_bucket, Key=key, Body=body, ContentType="application/json"
        )

    def get(self, ctx: StorageContext, key: str) -> bytes:
        check_record_key(ctx, key)
        body: bytes = self._client(ctx).get_object(Bucket=ctx.cases_bucket, Key=key)["Body"].read()
        return body


def _refused(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail=code)


def read_package(
    conn: Connection,
    store: PackageStorage,
    objects: PackageObjects,
    *,
    tenant_id: uuid.UUID,
    package_id: uuid.UUID,
    job: str,
    made_by: uuid.UUID | None = None,
) -> bytes:
    """The text object of a package that is ready and was read. `conn` is the caller's own
    transaction, so another tenant's package is not found; with `made_by`, neither is one
    that user did not make. Refused by a fixed code before
    anything is asked of storage: not found, not ready, not read yet, or its read failed.
    The storage service asks the database again, for itself, whether it is ready."""
    package = packages.get(conn, package_id, made_by=made_by)
    if package is None:
        raise _refused(http.HTTP_404_NOT_FOUND, "package_not_found")
    if package.status != packages.READY:
        raise _refused(http.HTTP_409_CONFLICT, "package_not_ready")
    outcome = packages.read_outcome(conn, package_id)
    if outcome is None:
        raise _refused(http.HTTP_409_CONFLICT, "package_not_read")
    if outcome != "read":
        raise _refused(http.HTTP_409_CONFLICT, "package_read_failed")
    try:
        ctx = store.package(tenant_id, StorageAccess.CASE_TEXT_READ, job, package_id)
    except TssRequestError as exc:
        if exc.code == "package_not_ready":  # it ended between the two questions
            raise _refused(http.HTTP_409_CONFLICT, "package_not_ready") from None
        raise _refused(http.HTTP_503_SERVICE_UNAVAILABLE, "storage_unavailable") from None
    try:
        raw = objects.text(ctx)
    except Exception as exc:  # by its name only: a key or a message could hold an ID
        log.error("a package's text object could not be read", extra={"error": type(exc).__name__})
        raw = None
    if raw is None:
        raise text_unavailable()
    return raw


def text_unavailable() -> HTTPException:
    return _refused(http.HTTP_502_BAD_GATEWAY, "package_text_unavailable")
