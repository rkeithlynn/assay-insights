"""What the pipeline hands the task that reads one draft package (temporary packages,
slice 3, part 2b).

The task is given a package's ID, the token of that package's grant, and **the list of the
package's files**: each file's ID, the kind the person chose, its media type, its size and
its SHA-256. The list comes from the pipeline's claim step, which reads the package's rows
as the tenant's role. The task's own database role reads no table of a package, and no
lookup tells it its files: it is told them once, by the step that started it.

**No key and no file name is in the list.** A file's key is built from its ID, through the
task's storage context. The list is checked strictly here: anything but exactly these five
values a file, from the fixed sets, refuses the whole task before a file is fetched.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from assay_db.models import PACKAGE_FILE_KINDS, PACKAGE_MEDIA_TYPES

# As many as a package may hold (`assay_db.packages.MAX_FILES`), and no more text than that
# many entries take.
MAX_FILES = 12
MAX_LIST_CHARS = 4096
# The largest file a package may hold, of any kind (`assay_db.packages.MAX_PDF_BYTES`).
MAX_FILE_BYTES = 100 * 1024 * 1024
KEYS = frozenset({"file_id", "kind", "media_type", "size_bytes", "sha256"})
SHA256 = re.compile(r"[0-9a-f]{64}")
# The order the files are read in: a package's forms first, then what supports them. Within
# a kind, by ID.
KIND_ORDER = {kind: index for index, kind in enumerate(PACKAGE_FILE_KINDS)}


class BadJob(ValueError):
    """The task was not handed a usable package, token and list of files. By kind only: a
    message never repeats what was handed over."""


@dataclass(frozen=True)
class FileSpec:
    file_id: uuid.UUID
    kind: str
    media_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class PackageJob:
    """What Step Functions gave this task. The token never appears in a repr or a log."""

    package_id: uuid.UUID
    token: str = field(repr=False)
    files: tuple[FileSpec, ...] = ()


def _spec(value: Any) -> FileSpec:
    if not isinstance(value, dict) or set(value) != KEYS:
        raise BadJob("a file is not exactly its five values")
    file_id, kind, media_type = value["file_id"], value["kind"], value["media_type"]
    size, digest = value["size_bytes"], value["sha256"]
    if not isinstance(file_id, str) or kind not in PACKAGE_FILE_KINDS:
        raise BadJob("a file's ID or kind is not one")
    if media_type not in PACKAGE_MEDIA_TYPES:
        raise BadJob("a file's media type is not one a package holds")
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= MAX_FILE_BYTES:
        raise BadJob("a file's size is not one a package holds")
    if not isinstance(digest, str) or SHA256.fullmatch(digest) is None:
        raise BadJob("a file's digest is not a SHA-256")
    try:
        parsed = uuid.UUID(file_id)
    except ValueError:
        raise BadJob("a file's ID or kind is not one") from None
    if str(parsed) != file_id:
        raise BadJob("a file's ID or kind is not one")
    return FileSpec(parsed, kind, media_type, size, digest)


def files_from(text: str) -> tuple[FileSpec, ...]:
    """The list of files, from the JSON text the task was handed. Raises `BadJob`."""
    if len(text) > MAX_LIST_CHARS:
        raise BadJob("the list of files is longer than a package's can be")
    try:
        listed = json.loads(text)
    except ValueError:
        raise BadJob("the list of files is not JSON") from None
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_FILES:
        raise BadJob("not a list of one to twelve files")
    specs = [_spec(value) for value in listed]
    if len({spec.file_id for spec in specs}) != len(specs):
        raise BadJob("a file is listed twice")
    return tuple(sorted(specs, key=lambda spec: (KIND_ORDER[spec.kind], str(spec.file_id))))


def listed(files: tuple[FileSpec, ...] | list[FileSpec]) -> str:
    """The same list as the JSON text a task is handed: what the claim step writes."""
    return json.dumps(
        [
            {
                "file_id": str(spec.file_id),
                "kind": spec.kind,
                "media_type": spec.media_type,
                "size_bytes": spec.size_bytes,
                "sha256": spec.sha256,
            }
            for spec in files
        ],
        separators=(",", ":"),
    )


def job_from(package_id: str, token: str, files: str) -> PackageJob:
    """Raises `BadJob` for anything that is not a package's ID, a token and a list."""
    try:
        package = uuid.UUID(package_id)
    except ValueError:
        raise BadJob("not a package's ID") from None
    if not token or ":" in token:
        raise BadJob("not a token")
    return PackageJob(package_id=package, token=token, files=files_from(files))
