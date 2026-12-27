"""A ready package's files, as the task that reads them reaches them (temporary packages,
slice 3, part 2b).

A `case_read` session, issued by the storage service to the worker task alone, against a
live grant of a package that is `ready`: it reads that package's uploaded files in the
tenant's cases bucket, and reads and writes that package's one text object. **It lists
nothing and removes nothing.** Keys are built through the storage context, from a file's
ID: nothing here writes a key by hand, and no file name exists anywhere.

A file is written to the task's disk as its bytes arrive, and its SHA-256 is taken over
exactly those bytes. Nothing here opens a file: a PDF or a picture is opened only in a
sandbox child.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from assay_tss.models import StorageAccess, StorageContext
from assay_workers.runtime import AWS_CONFIG

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

CHUNK = 1024 * 1024
TEXT_CONTENT_TYPE = "application/json"


class TooLong(Exception):
    """The object holds more bytes than the file was registered with. Nothing is kept."""


class PackageFiles(Protocol):
    def download(self, file_id: uuid.UUID, path: Path, *, limit: int) -> tuple[str, int]:
        """Write the file to `path`; its hex SHA-256 and its size. Raises `TooLong` once
        more than `limit` bytes have arrived, and leaves nothing at `path`."""
        ...

    def put_text(self, path: Path) -> None:
        """Write the package's text object from the file at `path`."""
        ...


class S3PackageFiles:
    def __init__(self, ctx: StorageContext) -> None:
        if ctx.access is not StorageAccess.CASE_READ or ctx.package_id is None:
            raise ValueError("a package's files are read with a CASE_READ context only")
        self._ctx = ctx
        self._bucket = ctx.cases_bucket
        self._s3: S3Client = ctx.session().client("s3", region_name=ctx.region, config=AWS_CONFIG)

    def download(self, file_id: uuid.UUID, path: Path, *, limit: int) -> tuple[str, int]:
        response = self._s3.get_object(Bucket=self._bucket, Key=self._ctx.cases_upload_key(file_id))
        digest, size = hashlib.sha256(), 0
        try:
            with path.open("wb") as out:
                for chunk in response["Body"].iter_chunks(CHUNK):
                    size += len(chunk)
                    if size > limit:
                        raise TooLong
                    digest.update(chunk)
                    out.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return digest.hexdigest(), size

    def put_text(self, path: Path) -> None:
        with path.open("rb") as body:
            self._s3.put_object(
                Bucket=self._bucket,
                Key=self._ctx.cases_text_key(),
                Body=body,
                ContentType=TEXT_CONTENT_TYPE,
            )
