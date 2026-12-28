"""A draft package's text object, read and checked (owner, 2026-12-27).

The worker's read of a ready package writes one object, `text/{package}.json`, in the
tenant's cases bucket: each file's page texts, the values of the files that are forms, and
what the barcode on the back of an ID said. `files_of` reads that object into the package's
files, for whoever makes something of them:

- Contract Analysis (`package_docs`), which reads every file;
- the Envelope summary (`package_envelope`), which reads the envelope and nothing else.

**This module is neither's.** It knows nothing of a finding or of a summary, imports
neither engine, and makes no sentence: the two share the reading of an object and no text.

- **One file is one entry**, in the object's order. A file has no name: what stands where
  a stored document's file name stands is the kind the person chose, in words made here
  ("Pay stub", "ID (back)"; a second of a kind is "Pay stub 2"). Never sent to a model.
- **A page's text is data.** Nothing here reads it for meaning.

**The object is checked, not trusted.** It is written by our own worker, under the
tenant's key; all the same, anything that is not the shape the read writes refuses the
whole object by a fixed code (`NotAPackageText.code`), which says how and never what the
object held.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from assay_db.models import PACKAGE_FILE_KINDS
from assay_db.packages import MAX_FILES

# The read's own schema version (`package_read.SCHEMA_VERSION`): a test holds the two alike.
SCHEMA = 1
ENVELOPE = "envelope"
ID_FRONT, ID_BACK = "id_front", "id_back"
# What stands where a stored document's file name stands. Fixed words: never a tenant's.
KIND_NAMES: Mapping[str, str] = {
    "envelope": "Envelope",
    "application": "Loan application",
    "paystub": "Pay stub",
    "id_front": "ID (front)",
    "id_back": "ID (back)",
    "other": "Other file",
}
OCR = "ocr"

NOT_JSON = "not_json"
NOT_AN_OBJECT = "not_an_object"
SCHEMA_NOT_KNOWN = "schema_not_known"
NOT_THIS_PACKAGE = "not_this_package"
NO_FILES = "no_files"
TOO_MANY_FILES = "too_many_files"
FILE_NOT_VALID = "file_not_valid"
PAGE_NOT_VALID = "page_not_valid"
CODES = frozenset(
    {
        NOT_JSON,
        NOT_AN_OBJECT,
        SCHEMA_NOT_KNOWN,
        NOT_THIS_PACKAGE,
        NO_FILES,
        TOO_MANY_FILES,
        FILE_NOT_VALID,
        PAGE_NOT_VALID,
    }
)


class NotAPackageText(ValueError):
    """The object is not a package's text object as the read writes it. `code` says how,
    from a fixed list; nothing of the object is in it."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PackageFile:
    """One file of a package, as its read wrote it. `seq`: its place in the object, from 1.
    `name`: its kind in fixed words. `pages`: each page's text by its number within the
    file. `head`: what else the read said of the file (its form, its values, its barcode),
    unchecked: whoever uses a value of it checks that value."""

    seq: int
    file_id: uuid.UUID
    kind: str
    name: str
    pages: dict[int, str]
    ocr_pages: frozenset[int]
    head: Mapping[str, Any]


def _pages(file: Mapping[str, Any]) -> tuple[dict[int, str], frozenset[int]]:
    pages = file.get("pages")
    if not isinstance(pages, list):
        raise NotAPackageText(FILE_NOT_VALID)
    texts: dict[int, str] = {}
    ocr: set[int] = set()
    for number, page in enumerate(pages, start=1):
        if not isinstance(page, dict) or not isinstance(page.get("text"), str):
            raise NotAPackageText(PAGE_NOT_VALID)
        texts[number] = page["text"]
        if page.get("source") == OCR:
            ocr.add(number)
    return texts, frozenset(ocr)


def files_of(raw: bytes, package_id: uuid.UUID) -> list[PackageFile]:
    """The package's files, as its text object has them. Raises `NotAPackageText`."""
    try:
        stored = json.loads(raw)
    except ValueError:
        raise NotAPackageText(NOT_JSON) from None
    if not isinstance(stored, dict):
        raise NotAPackageText(NOT_AN_OBJECT)
    if stored.get("schema") != SCHEMA or isinstance(stored.get("schema"), bool):
        raise NotAPackageText(SCHEMA_NOT_KNOWN)
    if stored.get("package_id") != str(package_id):
        raise NotAPackageText(NOT_THIS_PACKAGE)
    files = stored.get("files")
    if not isinstance(files, list) or not files:
        raise NotAPackageText(NO_FILES)
    if len(files) > MAX_FILES:
        raise NotAPackageText(TOO_MANY_FILES)

    found: list[PackageFile] = []
    seen: set[uuid.UUID] = set()
    of_kind: dict[str, int] = {}
    for seq, file in enumerate(files, start=1):
        if not isinstance(file, dict):
            raise NotAPackageText(FILE_NOT_VALID)
        kind = file.get("kind")
        if not isinstance(kind, str) or kind not in PACKAGE_FILE_KINDS:
            raise NotAPackageText(FILE_NOT_VALID)
        try:
            file_id = uuid.UUID(str(file.get("file_id")))
        except ValueError:
            raise NotAPackageText(FILE_NOT_VALID) from None
        if file_id in seen:
            raise NotAPackageText(FILE_NOT_VALID)
        seen.add(file_id)
        texts, ocr = _pages(file)
        of_kind[kind] = of_kind.get(kind, 0) + 1
        name = KIND_NAMES[kind] + ("" if of_kind[kind] == 1 else f" {of_kind[kind]}")
        found.append(
            PackageFile(
                seq=seq,
                file_id=file_id,
                kind=kind,
                name=name,
                pages=texts,
                ocr_pages=ocr,
                head={k: v for k, v in file.items() if k != "pages"},
            )
        )
    return found
