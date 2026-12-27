"""A document's stored page text, as the API reads it for a person's request.

The text object the pipeline wrote (`derived/text/{document}.json`), read at the version
its document names, with a READ context. Shared by what reads whole page text for a
request: Contract Analysis and the Envelope summary. Plain code: it knows neither.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

from assay_tss import keys
from assay_tss.models import StorageAccess, StorageContext

# A document's text object larger than this is not read into the API's memory: the request
# is refused for its size.
MAX_TEXT_OBJECT_BYTES = 24_000_000


class TextStore(Protocol):
    """Reads a document's text object at the version its document names."""

    def get(self, ctx: StorageContext, key: str, version_id: str) -> bytes | None: ...


class S3TextStore:
    def get(self, ctx: StorageContext, key: str, version_id: str) -> bytes | None:
        if ctx.access is not StorageAccess.READ or not key.startswith(keys.DERIVED_PREFIX):
            raise ValueError("a text object is read under derived/ with a READ context only")
        client: Any = ctx.session().client("s3", region_name=ctx.region)
        found = client.get_object(Bucket=ctx.bucket, Key=key, VersionId=version_id)
        if int(found.get("ContentLength") or 0) > MAX_TEXT_OBJECT_BYTES:
            return None
        body: bytes = found["Body"].read()
        return body


def pages_of(raw: bytes | None, document_id: uuid.UUID) -> dict[int, str] | None:
    """A text object's pages, each by its number: only its source text."""
    if raw is None:
        return None
    try:
        stored = json.loads(raw)
    except ValueError:
        return None
    if (
        not isinstance(stored, dict)
        or stored.get("document_id") != str(document_id)
        or not isinstance(stored.get("pages"), list)
    ):
        return None
    pages: dict[int, str] = {}
    for number, page in enumerate(stored["pages"], start=1):
        if not isinstance(page, dict) or not isinstance(page.get("text"), str):
            return None
        pages[number] = page["text"]
    return pages
