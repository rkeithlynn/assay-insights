"""Object keys inside a tenant bucket (BUILD_SPEC.md section 6).

This module is the only place that builds an S3 key. Callers reach it through a
`StorageContext`, never by formatting a string themselves.

No key contains a file name. Every part of a key is an ID or fixed text, plus a short
extension for attachments; an upload's own name is kept only in the database. A role that
can list a bucket's keys (the provisioning role can) therefore learns nothing about what
a tenant uploaded.

    inbox/{batch_id}/{file_id}                               uploads, before scanning
    originals/{doc_id}.pdf                                   clean PDFs, under Object Lock
    originals/{doc_id}.companion.json                        the companion file, if any
    originals/{doc_id}/attachments/{attachment_id}.{ext}     stipulations, under Object Lock
    derived/faces/{face_id}.png                              face crops
    quarantine/{doc_id}.pdf                                  infected files
    quarantine/{file_id}.companion.json                      infected companion files
    derived/text/{doc_id}.json                               per-page text
    derived/fields/{doc_id}.json                             extracted fields
    chat/{conversation_id}/{message_id}.json                 question, passages, answer
    chat/analysis/{analysis_id}.json                         a Contract Analysis's commentary

And in a tenant's **cases bucket** (owner, 2026-12-27; temporary packages), which holds what
is uploaded for a draft package and what is made from it, for the tenant's period:

    uploads/{package_id}/{file_id}                           a package's uploaded file
    text/, commentary/, summary/                             built with the slices that write them

A PDF's document ID is its upload's file ID, so `inbox/{batch_id}/{doc_id}` and
`quarantine/{doc_id}.pdf` name the same document. A companion file is paired with its PDF
only when the batch closes, so an infected one is quarantined under its own file ID.

The reserved document ID
------------------------
`RESERVED_DOCUMENT_ID` belongs to the isolation tests (tests/isolation). A test tenant's
bucket keeps fixture objects under it, written by those tests and kept by Object Lock:
`derived/text/{id}.json`, `quarantine/{id}.pdf` and, from build step 6, `inbox/{id}/{id}`
(two versions). It has no `documents` or `batch_files` row and must never get one. So every
key builder below refuses it, the only keys ever built from it are the `isolation_fixture_*`
keys, and the API and the pipeline refuse to create or process a document with it
(`check_not_reserved`).

The inbox fixture is the one fixture GuardDuty scans. No upload can have its key, because
`inbox_key` refuses the reserved ID, so the scan Lambda ignores scan results for exactly
that key (at INFO) and still raises its alarm for every other unregistered inbox key.
"""

from __future__ import annotations

import re
import uuid

INBOX_PREFIX = "inbox/"
ORIGINALS_PREFIX = "originals/"
DERIVED_PREFIX = "derived/"
QUARANTINE_PREFIX = "quarantine/"
CHAT_PREFIX = "chat/"
PREFIXES = (INBOX_PREFIX, ORIGINALS_PREFIX, DERIVED_PREFIX, QUARANTINE_PREFIX, CHAT_PREFIX)

# The cases bucket's own layout (owner, 2026-12-27): what is uploaded for a draft package,
# the text and values read from it, a commentary on a draft and an Envelope summary's
# words. Every part of a key is an ID or fixed text. Nothing writes there before slice 2.
CASES_UPLOADS_PREFIX = "uploads/"
CASES_TEXT_PREFIX = "text/"
CASES_COMMENTARY_PREFIX = "commentary/"
CASES_SUMMARY_PREFIX = "summary/"
CASES_PREFIXES = (
    CASES_UPLOADS_PREFIX,
    CASES_TEXT_PREFIX,
    CASES_COMMENTARY_PREFIX,
    CASES_SUMMARY_PREFIX,
)
# Each prefix's lifecycle rule, in days: **the backstop at each rule's longest limit, never
# the proof.** 31 days where a tenant's limit is 30 (uploaded files, what was read from
# them), 400 where it is 13 months (commentaries, summaries). S3 applies a rule about once a
# day, so a rule is never what keeps a tenant's own, shorter period: the jobs that delete
# on time are.
CASES_BACKSTOP_DAYS = {
    CASES_UPLOADS_PREFIX: 31,
    CASES_TEXT_PREFIX: 31,
    CASES_COMMENTARY_PREFIX: 400,
    CASES_SUMMARY_PREFIX: 400,
}

# GuardDuty writes this one object at the bucket root when a malware protection plan is
# created. Only the scan role may write it.
SCAN_VALIDATION_KEY = "malware-protection-resource-validation-object"

# The isolation tests' fixture document. Defined here and nowhere else.
RESERVED_DOCUMENT_ID = uuid.UUID("00000000-0000-4000-8000-0000000000f1")

_EXTENSION = re.compile(r"^[a-z0-9]{1,8}$")
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_INBOX_KEY = re.compile(rf"^inbox/({_UUID})/({_UUID})$")
_CASES_UPLOAD_KEY = re.compile(rf"^uploads/({_UUID})/({_UUID})$")


class InvalidKeyPart(ValueError):
    """Something that may not go into an object key: not an ID, or not a plain extension."""


class ReservedId(InvalidKeyPart):
    """The isolation tests' reserved document ID. No document may have it."""


def is_reserved(value: uuid.UUID) -> bool:
    return value == RESERVED_DOCUMENT_ID


def check_not_reserved(*values: uuid.UUID) -> None:
    """Raise ReservedId if any of these IDs is the reserved one."""
    for value in values:
        if is_reserved(value):
            raise ReservedId("the reserved isolation-test document ID is never used for a document")


def _id(value: uuid.UUID) -> str:
    if not isinstance(value, uuid.UUID):
        raise InvalidKeyPart(f"expected a UUID, got {type(value).__name__}")
    check_not_reserved(value)
    return str(value)


def inbox_key(batch_id: uuid.UUID, file_id: uuid.UUID) -> str:
    """An upload, under an opaque ID. Its file name lives only in the database."""
    return f"{INBOX_PREFIX}{_id(batch_id)}/{_id(file_id)}"


def inbox_batch_prefix(batch_id: uuid.UUID) -> str:
    return f"{INBOX_PREFIX}{_id(batch_id)}/"


def parse_inbox_key(key: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(batch_id, file_id) of an inbox key, or None if the key is not one.

    Reading a key from a scan event is not building one: this never produces a key, and a
    key with the reserved ID is reported as not an inbox key.
    """
    match = _INBOX_KEY.match(key)
    if match is None:
        return None
    batch_id, file_id = uuid.UUID(match.group(1)), uuid.UUID(match.group(2))
    if is_reserved(batch_id) or is_reserved(file_id):
        return None
    return batch_id, file_id


def cases_upload_key(package_id: uuid.UUID, file_id: uuid.UUID) -> str:
    """A file uploaded for a draft package, **in the tenant's cases bucket**, under two
    opaque IDs. Its file name is in no key and in no row."""
    return f"{CASES_UPLOADS_PREFIX}{_id(package_id)}/{_id(file_id)}"


def cases_text_key(package_id: uuid.UUID) -> str:
    """What was read from a package's files (their text and the values extracted), **in the
    tenant's cases bucket**: one object a package, written by the worker that read it."""
    return f"{CASES_TEXT_PREFIX}{_id(package_id)}.json"


def cases_commentary_key(package_id: uuid.UUID, analysis_id: uuid.UUID) -> str:
    """Contract Analysis's commentary on a draft package, **in the tenant's cases bucket**:
    under the package's ID and the analysis's own. A stored document's commentary is in the
    archive bucket (`analysis_key`)."""
    return f"{CASES_COMMENTARY_PREFIX}{_id(package_id)}/{_id(analysis_id)}.json"


def cases_summary_key(package_id: uuid.UUID, summary_id: uuid.UUID) -> str:
    """An Envelope summary of a draft package, **in the tenant's cases bucket**: under a
    prefix of its own, never beside a commentary."""
    return f"{CASES_SUMMARY_PREFIX}{_id(package_id)}/{_id(summary_id)}.json"


def cases_package_prefix(package_id: uuid.UUID) -> str:
    """`uploads/{package}/`: every file of one package, and nothing else. What a
    session bound to a package may write under, or remove under and see empty."""
    return f"{CASES_UPLOADS_PREFIX}{_id(package_id)}/"


def parse_cases_upload_key(key: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(package_id, file_id) for a key `cases_upload_key` builds; None for anything
    else, the reserved ID included."""
    match = _CASES_UPLOAD_KEY.match(key)
    if match is None:
        return None
    package_id, file_id = uuid.UUID(match.group(1)), uuid.UUID(match.group(2))
    if is_reserved(package_id) or is_reserved(file_id):
        return None
    return package_id, file_id


def original_key(doc_id: uuid.UUID) -> str:
    return f"{ORIGINALS_PREFIX}{_id(doc_id)}.pdf"


def companion_key(doc_id: uuid.UUID) -> str:
    return f"{ORIGINALS_PREFIX}{_id(doc_id)}.companion.json"


def attachment_key(doc_id: uuid.UUID, attachment_id: uuid.UUID, extension: str) -> str:
    if not _EXTENSION.match(extension):
        raise InvalidKeyPart("extension must be 1 to 8 lower-case letters or digits")
    return f"{ORIGINALS_PREFIX}{_id(doc_id)}/attachments/{_id(attachment_id)}.{extension}"


def face_key(face_id: uuid.UUID) -> str:
    return f"{DERIVED_PREFIX}faces/{_id(face_id)}.png"


def quarantine_key(doc_id: uuid.UUID) -> str:
    return f"{QUARANTINE_PREFIX}{_id(doc_id)}.pdf"


def quarantine_companion_key(file_id: uuid.UUID) -> str:
    return f"{QUARANTINE_PREFIX}{_id(file_id)}.companion.json"


def text_key(doc_id: uuid.UUID) -> str:
    return f"{DERIVED_PREFIX}text/{_id(doc_id)}.json"


def fields_key(doc_id: uuid.UUID) -> str:
    return f"{DERIVED_PREFIX}fields/{_id(doc_id)}.json"


def chat_key(conversation_id: uuid.UUID, message_id: uuid.UUID) -> str:
    return f"{CHAT_PREFIX}{_id(conversation_id)}/{_id(message_id)}.json"


# A Contract Analysis's commentary (owner, 2026-12-25): its findings' words, places and
# quoted words. Under chat/, so that it is written with the CHAT access and read with the
# READ access the API already holds: a prefix of its own would be a new access kind and a
# wider read session. "analysis" is no ID, so the key can never be a conversation's.
ANALYSIS_PREFIX = f"{CHAT_PREFIX}analysis/"


def analysis_key(analysis_id: uuid.UUID) -> str:
    return f"{ANALYSIS_PREFIX}{_id(analysis_id)}.json"


# --- Vector keys: the key of one chunk's vector in a tenant's index -------------------------
#
#     {doc_id}/{attempt}/{chunk}        one chunk of one attempt of one document
#
# The attempt is part of the key (owner, 2026-11-30): a second attempt writes a second set of
# vectors and never overwrites the first, which stays until the content pointer moves. IDs and
# numbers only, like an object key: no file name, no text.

MAX_CHUNK_NUMBER = 999_999
_VECTOR_KEY = re.compile(rf"^({_UUID})/([1-9][0-9]{{0,8}})/([0-9]{{6}})$")


def vector_key(doc_id: uuid.UUID, attempt: int, chunk: int) -> str:
    """The key of a chunk's vector. `chunk` counts from 0 within the attempt."""
    if isinstance(attempt, bool) or not isinstance(attempt, int) or not 1 <= attempt < 10**9:
        raise InvalidKeyPart("attempt must be a whole number of at least 1")
    if isinstance(chunk, bool) or not isinstance(chunk, int) or not 0 <= chunk <= MAX_CHUNK_NUMBER:
        raise InvalidKeyPart(f"chunk must be a whole number from 0 to {MAX_CHUNK_NUMBER}")
    return f"{_id(doc_id)}/{attempt}/{chunk:06d}"


def parse_vector_key(key: str) -> tuple[uuid.UUID, int, int] | None:
    """(doc_id, attempt, chunk) of a vector key, or None if the key is not one. Reading a key
    is not building one; a key with the reserved ID is reported as not a chunk's key."""
    match = _VECTOR_KEY.match(key)
    if match is None:
        return None
    doc_id = uuid.UUID(match.group(1))
    if is_reserved(doc_id):
        return None
    return doc_id, int(match.group(2)), int(match.group(3))


# --- The isolation tests' fixture objects: the only keys built from the reserved ID --------


def isolation_fixture_text_key() -> str:
    """`derived/text/{reserved}.json`: read back by the tenant, refused to everyone else."""
    return f"{DERIVED_PREFIX}text/{RESERVED_DOCUMENT_ID}.json"


def isolation_fixture_quarantine_key() -> str:
    """`quarantine/{reserved}.pdf`: shows that only pipeline sessions read quarantine/."""
    return f"{QUARANTINE_PREFIX}{RESERVED_DOCUMENT_ID}.pdf"


def isolation_fixture_inbox_key() -> str:
    """`inbox/{reserved}/{reserved}`: shows that only pipeline sessions read inbox/.

    Not an upload key: `parse_inbox_key` reports it as none, and no upload is ever
    registered under it.
    """
    return f"{INBOX_PREFIX}{RESERVED_DOCUMENT_ID}/{RESERVED_DOCUMENT_ID}"


ISOLATION_FIXTURE_KEYS = (
    isolation_fixture_text_key(),
    isolation_fixture_quarantine_key(),
    isolation_fixture_inbox_key(),
)


def isolation_fixture_chat_key() -> str:
    """`chat/{reserved}/{reserved}.json`: the one object the isolation tests' `chat` session
    writes (owner, 2026-12-07), overwritten on every run. `chat_key` refuses the reserved ID,
    so no conversation of a user can ever have this key."""
    return f"{CHAT_PREFIX}{RESERVED_DOCUMENT_ID}/{RESERVED_DOCUMENT_ID}.json"


def isolation_fixture_vector_key() -> str:
    """`{reserved}/1/000000`: the one vector the isolation tests keep in a test tenant's index
    (stage 4a), written with the tenant's pipeline credentials and read back with its read
    credentials. Not a chunk's key: `parse_vector_key` reports it as none, the reserved ID has
    no `documents` row and no `chunks` row, so no search may ever count it."""
    return f"{RESERVED_DOCUMENT_ID}/1/000000"


def isolation_fixture_cases_prefix() -> str:
    """`uploads/{reserved}/`: where the isolation tests' package-bound sessions write
    and remove their one object (temporary packages, slice 2). No package can have
    the reserved ID (`cases_upload_key` refuses it), so no package's files are here."""
    return f"{CASES_UPLOADS_PREFIX}{RESERVED_DOCUMENT_ID}/"


def cases_session_prefix(package_id: uuid.UUID) -> str:
    """The prefix a session bound to `package_id` is for: that package's own, or, for the
    reserved ID, the isolation tests' (the storage service issues that one to the
    isolation runner alone)."""
    if is_reserved(package_id):
        return isolation_fixture_cases_prefix()
    return cases_package_prefix(package_id)


def isolation_fixture_cases_text_key() -> str:
    """`text/{reserved}.json`: the key the isolation tests' `case_text_remove` session is
    for. No package can have the reserved ID, so no package's text is ever here; nothing
    writes it (no session the tests can hold writes under `text/`), so the tests remove a
    key that is not there, which S3 answers as done, and are refused every other key."""
    return f"{CASES_TEXT_PREFIX}{RESERVED_DOCUMENT_ID}.json"


def cases_session_text_key(package_id: uuid.UUID) -> str:
    """The text object a session bound to `package_id` removes: that package's own, or,
    for the reserved ID, the isolation tests' (issued to the isolation runner alone)."""
    if is_reserved(package_id):
        return isolation_fixture_cases_text_key()
    return cases_text_key(package_id)


def cases_session_commentary_prefix(package_id: uuid.UUID) -> str:
    """The commentaries a session bound to `package_id` reads and writes. For the reserved
    ID, the isolation tests' own (issued to the isolation runner alone)."""
    return f"{CASES_COMMENTARY_PREFIX}{package_id}/"


def cases_session_summary_prefix(package_id: uuid.UUID) -> str:
    """The Envelope summaries a session bound to `package_id` reads and writes; the same."""
    return f"{CASES_SUMMARY_PREFIX}{package_id}/"


def isolation_fixture_commentary_key() -> str:
    """`commentary/{reserved}/{reserved}.json`: the one object the isolation tests write and
    read back as `case_commentary`. No analysis and no package has the reserved ID. Nothing
    removes it (no session of that kind can), so each run writes over it."""
    return f"{cases_session_commentary_prefix(RESERVED_DOCUMENT_ID)}{RESERVED_DOCUMENT_ID}.json"


def isolation_fixture_summary_key() -> str:
    """`summary/{reserved}/{reserved}.json`: the same, as `case_summary`."""
    return f"{cases_session_summary_prefix(RESERVED_DOCUMENT_ID)}{RESERVED_DOCUMENT_ID}.json"


def isolation_fixture_cases_key() -> str:
    """`uploads/{reserved}/{reserved}`: the one object the isolation tests write to a
    test tenant's cases bucket with a `case_upload` session and remove with a
    `case_remove` session, in the same run. Not an upload key:
    `parse_cases_upload_key` reports it as none, and no file is ever registered
    under it. GuardDuty scans it; its verdict is ignored by this exact key."""
    return f"{isolation_fixture_cases_prefix()}{RESERVED_DOCUMENT_ID}"


def isolation_fixture_cleanup_vector_key() -> str:
    """`{reserved}/2/000000`: the vector the isolation tests write and then remove with a
    `vector_cleanup` session (owner, 2026-12-21), to show that the sweeper's kind of session
    removes a vector of its own tenant. A key of its own, so that the fixture vector the
    other tests read is never the one removed. Like it, no chunk's key: the reserved ID has
    no `documents` row and no `chunks` row."""
    return f"{RESERVED_DOCUMENT_ID}/2/000000"
