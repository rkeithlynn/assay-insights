"""One draft package, read into its text object (temporary packages, slice 3, part 2b).

The worker task's parent process, for one package that is `ready` (every file's scan verdict
is clean, and nothing was read before that: the storage service issues the reading session
for a ready package only, and the database binds the session to a ready package only).

1. **The binding.** The session is already bound to the package's grant
   (`db.bound_package_engine`). The read checks that the bound package is the one it was
   handed, and asks the tenant's page limit (`pipeline.worker_limits()`).
2. **The files, one at a time.** Each is fetched by its ID into the task's work directory,
   and must be exactly what was registered: its size and its SHA-256 (`file_mismatch`). Its
   first bytes must be those of the media type it was registered as
   (`media_type_differs`): compared here as bytes, never by opening the file. The file is
   removed from the task's disk before the next is fetched, so a sandbox child is never
   near another file.
3. **A PDF** is read as a document's is (`text`): opened in a sandbox child only; its text
   layer scored page by page; the pages that fail the score drawn and read by Textract.
4. **A picture** (a JPEG or a PNG) is one page. Its bytes go to Textract as they are (the
   measurement of 2026-12-27: no picture was read better for being redrawn). The parent
   never opens it. A picture Textract will not take is a page that could not be read.
5. **The back of an ID**, as a picture: a sandbox child looks for a PDF417 barcode
   (`runner.barcode`), and what it reads is checked here as a license's
   (`assay_schemas.aamva`). The name, the dates and the issuer are kept; **the card's number
   and the address are not.** Whether there was a barcode, or why none was read, is kept
   as a fixed code.
6. **The kind the person chose is checked where code can**: the heading of an application,
   a pay stub or the front of an ID is read by the split step's own title rules, and the
   file says whether it agrees (`agrees`, `differs`, or `not_checked` where no rule names
   the kind or the heading names nothing). A note for whoever shows the package: nothing
   is refused for it.
7. **The values**, where the task was handed a way to read them (`PackageDeps.values`,
   which is `package_extract`): the files whose kind names a built-in form (an
   application, a pay stub, the front of an ID) are read for their values from the text
   that was just read. **This module asks no model and imports nothing that does**: it
   hands over page texts, never a file, and is handed back values. A sensitive value
   comes back as its last four characters.
   **The forms inside the envelope** are told apart the same way, where the task was handed
   a way to (`PackageDeps.envelope`; `package_extract` too): the split step's rules and
   its question over the envelope's own pages, then each form read for its values. The
   envelope's file then has `parts`. A file with no `parts` had its forms not told apart,
   and whoever reads the object must say so rather than take it for an envelope of none.
8. **The text object**, `text/{package}.json` in the tenant's cases bucket, written once,
   whole, with the reading session. Each file by its ID and kind, each page as a
   document's page is written. **No file name exists to write.**
9. **The record.** One `package_reads` row: `read` or `failed` with a fixed code, and
   counts. Each Textract page has its `ai_usage` row (the package's ID, no document),
   written as soon as the page was billed.

**The read writes nothing once its binding is gone.** If the package stopped being ready
while it was read (withdrawn, refused, its period over), no text object is written and no
row: the database would refuse the row in any case.

Limits: the tenant's page limit holds the package as a whole (a picture is one page), and
so does the platform's (`textMaxPages`); the attempt's cost cap holds one read.

All text here is content chosen by whoever made the files: it is data. It is never logged,
and never becomes a path, a key or SQL. No text is written to the database at all.

What ends a read as `failed`, and its code:

| Case | Code |
| --- | --- |
| A file is not the size or the SHA-256 it was registered with, or is not there | `file_mismatch` |
| A file's first bytes are not its media type's | `media_type_differs` |
| A PDF that does not open | `not_a_pdf` |
| A PDF that needs a password | `pdf_encrypted` |
| More pages than the tenant's limit, over the whole package | `over_page_limit` |
| More pages than the platform's | `too_many_pages` |
| A sandbox child did not end well | `page_unreadable` |
| The text object would exceed its size | `text_too_large` |
| The next Textract page would pass the cost cap | `cost_cap` |
| The tenant has no usable ingest model to read values with | `no_ingest_model` |

Anything else (the database, storage, Textract refusing the task) is the task's failure:
it raises, and the entry point records `read_failed` if it still can.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO

from botocore.exceptions import ClientError
from sqlalchemy import Engine
from sqlalchemy import text as sql

from assay_schemas import aamva
from assay_schemas.extraction import ID_DOCUMENT, LOAN_APPLICATION, PAYSTUB
from assay_workers.package_files import PackageFiles, TooLong
from assay_workers.sandbox import runner
from assay_workers.sandbox.runner import (
    BarcodeRecord,
    InspectResult,
    PageRecord,
    SandboxError,
    SandboxLimit,
    SandboxNotStarted,
)
from assay_workers.worker import placed, quality, split
from assay_workers.worker import text as text_step
from assay_workers.worker.billed import billed_call
from assay_workers.worker.budget import Budget, CostCapReached
from assay_workers.worker.context import SANDBOX, Pages, TextSettings
from assay_workers.worker.ocr import OPERATION, SERVICE, Ocr, OcrPage, PageRefused
from assay_workers.worker.package_job import FileSpec, PackageJob
from assay_workers.worker.pagetext import PageTexts
from assay_workers.worker.text import PageFacts, Spool

log = logging.getLogger("assay.worker")

STEP = "package_text"
SCHEMA_VERSION = 1
READ, FAILED, NOT_BOUND = "read", "failed", "not_bound"

FILE_MISMATCH = "file_mismatch"
MEDIA_TYPE_DIFFERS = "media_type_differs"
NOT_A_PDF = "not_a_pdf"
PDF_ENCRYPTED = "pdf_encrypted"
OVER_PAGE_LIMIT = "over_page_limit"
TOO_MANY_PAGES = "too_many_pages"
PAGE_UNREADABLE = "page_unreadable"
TEXT_TOO_LARGE = "text_too_large"
COST_CAP = "cost_cap"
NO_INGEST_MODEL = "no_ingest_model"
# Recorded by the entry point for a read that raised.
READ_FAILED = "read_failed"
REASONS = (
    FILE_MISMATCH,
    MEDIA_TYPE_DIFFERS,
    NOT_A_PDF,
    PDF_ENCRYPTED,
    OVER_PAGE_LIMIT,
    TOO_MANY_PAGES,
    PAGE_UNREADABLE,
    TEXT_TOO_LARGE,
    COST_CAP,
    NO_INGEST_MODEL,
    READ_FAILED,
)

PDF, JPEG, PNG = "application/pdf", "image/jpeg", "image/png"
# What a file of each media type begins with. Compared as bytes; nothing is opened.
FIRST_BYTES = {PDF: b"%PDF-", JPEG: b"\xff\xd8\xff", PNG: b"\x89PNG\r\n\x1a\n"}
SUFFIX = {PDF: ".pdf", JPEG: ".jpg", PNG: ".png"}
ID_BACK = "id_back"
ENVELOPE = "envelope"
# The form the split step's title rules name, for the kinds a rule can check.
KIND_TITLES = {
    "application": LOAN_APPLICATION,
    "paystub": PAYSTUB,
    "id_front": ID_DOCUMENT,
}
AGREES, DIFFERS, NOT_CHECKED = "agrees", "differs", "not_checked"
# Why a file that could carry a barcode has none read. The sandbox's own four, and two of
# this module's: the text is not a license's; the file is a PDF, which is not looked at.
NOT_A_LICENSE = "not_a_license"
NOT_LOOKED_AT = "not_a_picture_file"

NOT_RECORDED = text_step.NOT_RECORDED
STOPPED_AT_A_LIMIT = "reading a package's file was stopped at a sandbox limit"
ENDED_UNEXPECTEDLY = "reading a package's file ended unexpectedly"

BOUND = sql("SELECT pipeline.bound_package_tenant() AS tenant, pipeline.bound_package() AS package")
LIMITS = sql("SELECT max_pages FROM pipeline.worker_limits()")
USAGE = sql(
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
    "package_id, step, page_no, input_tokens, output_tokens, units, unit, unit_price, cost, "
    "request_id, duration_ms) VALUES (:tenant, :job, :service, :operation, :version, "
    ":package, :step, :page, 0, 0, 1, :unit, :price, :price, :request, :duration)"
)
RECORD = sql(
    "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason, files, pages, "
    "pages_ocr, pages_unread, fields, fields_flagged, model_calls) VALUES (:tenant, :package, "
    ":outcome, :reason, :files, :pages, :pages_ocr, :pages_unread, :fields, "
    ":fields_flagged, :model_calls)"
)


class NotBound(Exception):
    """The session is not bound to the package the task was handed. Never retried."""


class ReadStopped(Exception):
    """The package's read ends here as `failed`, with a fixed code. `error_type` is a name
    for the log (how a sandbox child ended), never a message."""

    def __init__(self, code: str, error_type: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.error_type = error_type


@dataclass(frozen=True)
class Bound:
    tenant_id: uuid.UUID
    package_id: uuid.UUID

    @property
    def fields(self) -> dict[str, str]:
        return {"tenant_id": str(self.tenant_id), "package_id": str(self.package_id)}


@dataclass(frozen=True)
class FormFile:
    """One file that is read as a form: which file of the read it is, the form, and its
    pages as the package numbers them (`first` to `last`)."""

    index: int
    form_type: str
    first: int
    last: int


@dataclass
class Extracted:
    """What the files' forms gave. `fields` and `forms` are by file (its index in the
    read). `summary` is what the text object says of the extraction as a whole: codes and
    numbers."""

    fields: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    forms: dict[int, str] = field(default_factory=dict)
    summary: dict[str, Any] | None = None
    count: int = 0
    flagged: int = 0
    model_calls: int = 0


# Reads the form files' values from the package's page texts, against the read's one
# budget, for the bound package. May raise `ReadStopped`.
Values = Callable[[PageTexts, Sequence[FormFile], Budget, Bound], Extracted]


@dataclass
class EnvelopeRead:
    """The forms inside one envelope file. `parts`: each form's fixed type, its pages within
    the file, how it was found, and its values. None: the forms could not be told apart
    (the tenant has no usable ingest model, or the cost cap had no room for the question).
    `summary`: codes and numbers."""

    parts: list[dict[str, Any]] | None = None
    summary: dict[str, Any] | None = None
    count: int = 0
    flagged: int = 0
    model_calls: int = 0


# Tells apart the forms inside one envelope and reads their values. The page texts are the
# envelope's own, numbered from 1; the number is how many pages the package has before it
# (a usage row names the page as the package numbers it).
Envelope = Callable[[PageTexts, int, Budget, Bound], EnvelopeRead]


@dataclass(frozen=True)
class PackageDeps:
    # Bound to the package's grant: it sees nothing, and may write the read's rows.
    engine: Engine
    # The package's files, from the storage service's reading session. Asked for when
    # needed; each call gives fresh credentials (they last 15 minutes).
    files: Callable[[], PackageFiles]
    # Each of these runs one sandbox child; the parent opens no file.
    inspect: Callable[[Path], InspectResult]
    barcode: Callable[[Path], BarcodeRecord]
    pages: Pages
    ocr: Ocr
    # The text step's settings (stack config), and the most one read may cost.
    text: TextSettings
    cost_cap: Decimal
    # The task's writable directory.
    work_dir: Path
    # The values of the files that are forms (`package_extract`), handed in by the entry
    # point. None: the read is of text alone.
    values: Values | None = None
    # The forms inside the envelope (`package_extract` too). None: they are not told apart.
    envelope: Envelope | None = None


@dataclass
class FileRead:
    """What was read of one file. Its pages' text is in the spool."""

    spec: FileSpec
    facts: list[PageFacts] = field(default_factory=list)
    kind_check: str = NOT_CHECKED
    # For the back of an ID: what its barcode said, or why none was read.
    license: dict[str, Any] | None = None
    barcode: str | None = None
    # For a file read as a form: the form, and its values.
    form_type: str | None = None
    fields: list[dict[str, Any]] | None = None
    # For an envelope: the forms inside it, and what telling them apart says of itself.
    parts: list[dict[str, Any]] | None = None
    parts_summary: dict[str, Any] | None = None


@dataclass
class Counts:
    files: int = 0
    pages: int = 0
    pages_ocr: int = 0
    pages_unread: int = 0
    fields: int = 0
    fields_flagged: int = 0
    model_calls: int = 0

    def add(self, read: FileRead) -> None:
        self.files += 1
        self.pages += len(read.facts)
        self.pages_ocr += sum(1 for f in read.facts if f.to_textract and not f.unread)
        self.pages_unread += sum(1 for f in read.facts if f.unread)


def bound(engine: Engine, job: PackageJob) -> Bound | None:
    """The tenant and package this session is bound to now, if it is the job's package."""
    with engine.begin() as conn:
        row = conn.execute(BOUND).one()
    if row.tenant is None or row.package is None or row.package != job.package_id:
        return None
    return Bound(tenant_id=row.tenant, package_id=row.package)


def page_limit(engine: Engine) -> int:
    with engine.begin() as conn:
        row = conn.execute(LIMITS).one_or_none()
    if row is None or row.max_pages is None or row.max_pages < 1:
        raise RuntimeError("no page limit for this package's tenant")
    return int(row.max_pages)


def record(engine: Engine, who: Bound, outcome: str, reason: str | None, counts: Counts) -> None:
    """The read's one row. The database admits it for the bound package only."""
    with engine.begin() as conn:
        conn.execute(
            RECORD,
            {
                "tenant": who.tenant_id,
                "package": who.package_id,
                "outcome": outcome,
                "reason": reason,
                "files": counts.files,
                "pages": counts.pages,
                "pages_ocr": counts.pages_ocr,
                "pages_unread": counts.pages_unread,
                "fields": counts.fields,
                "fields_flagged": counts.fields_flagged,
                "model_calls": counts.model_calls,
            },
        )


def form_files(files: Sequence[tuple[str, int, bool]]) -> list[FormFile]:
    """Which files are read as forms. `files`: for each file of the read, in its order, its
    kind, how many pages it has, and whether any of them has text. A file with no text at
    all is asked nothing."""
    found: list[FormFile] = []
    at = 0
    for index, (kind, pages, has_text) in enumerate(files):
        form = KIND_TITLES.get(kind)
        if form is not None and pages and has_text:
            found.append(FormFile(index=index, form_type=form, first=at + 1, last=at + pages))
        at += pages
    return found


def record_failure(engine: Engine, job: PackageJob) -> None:
    """Best effort, for the entry point: the read raised, and its row says so (`read_failed`)
    if the session is still bound to the package. If the database is what failed, or the
    package is no longer ready, there is no row: the task's own failure is in its log."""
    try:
        who = bound(engine, job)
        if who is not None:
            record(engine, who, FAILED, READ_FAILED, Counts())
    except Exception:  # the task is failing anyway; this must not hide why
        log.warning("could not record the failed read", extra={"package_id": str(job.package_id)})


def _discard(path: Path) -> None:
    """Remove a fetched file from the task's disk. It was made read-only for the sandbox
    user; some systems will not remove a read-only file."""
    try:
        path.chmod(0o600)
    except FileNotFoundError:
        return
    path.unlink(missing_ok=True)


class _Reader:
    """One read: what it holds between its files."""

    def __init__(self, job: PackageJob, deps: PackageDeps, who: Bound, limit: int) -> None:
        self.job, self.deps, self.who, self.limit = job, deps, who, limit
        self.budget = Budget(deps.cost_cap)
        self.counts = Counts()
        self.reads: list[FileRead] = []
        # Pages across the package, in the order they are read: a usage row's page number.
        self.pages = 0

    # --- A billed page ---------------------------------------------------------------------

    def usage(self, page: int, result: OcrPage) -> None:
        """One Textract call, recorded as soon as it succeeded. If the row cannot be
        written, what it would have held is logged at ERROR in its place, and the read
        fails: a billed page is recorded one way or the other."""
        price = self.deps.text.price_per_page
        billed_call(service=SERVICE, operation=OPERATION, step=STEP, cost=price)
        try:
            with self.deps.engine.begin() as conn:
                conn.execute(
                    USAGE,
                    {
                        "tenant": self.who.tenant_id,
                        "job": text_step.JOB,
                        "service": SERVICE,
                        "operation": OPERATION,
                        "version": result.model_version,
                        "package": self.who.package_id,
                        "step": STEP,
                        "page": page,
                        "unit": text_step.UNIT,
                        "price": price,
                        "request": result.request_id,
                        "duration": result.duration_ms,
                    },
                )
        except Exception:
            # Numbers, names and Textract's request ID: no content.
            log.error(
                NOT_RECORDED,
                extra=self.who.fields
                | {
                    "service": SERVICE,
                    "operation": OPERATION,
                    "model_version": result.model_version,
                    "step": STEP,
                    "page_no": page,
                    "units": 1,
                    "cost": str(price),
                    "request_id": result.request_id,
                },
            )
            raise

    # --- One file --------------------------------------------------------------------------

    def fetch(self, spec: FileSpec, shared: Path, index: int) -> Path:
        path = shared / f"file-{index}{SUFFIX[spec.media_type]}"
        try:
            digest, size = self.deps.files().download(spec.file_id, path, limit=spec.size_bytes)
        except TooLong:
            raise ReadStopped(FILE_MISMATCH) from None
        except ClientError as exc:
            # Not there: the file is not what was registered. Anything else is storage
            # failing or refusing the task (a reading session may not list, so S3 answers a
            # refusal for a key it has not got as well): that is the task's failure, and it
            # is loud.
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise ReadStopped(FILE_MISMATCH) from None
            raise
        if size != spec.size_bytes or digest != spec.sha256:
            _discard(path)
            raise ReadStopped(FILE_MISMATCH)
        first = FIRST_BYTES[spec.media_type]
        with path.open("rb") as opened:
            begins = opened.read(len(first))
        if begins != first:
            _discard(path)
            raise ReadStopped(MEDIA_TYPE_DIFFERS)
        path.chmod(0o444)
        return path

    def room_for(self, pages: int) -> None:
        if self.pages + pages > self.limit:
            raise ReadStopped(OVER_PAGE_LIMIT)
        if self.pages + pages > self.deps.text.max_pages:
            raise ReadStopped(TOO_MANY_PAGES)

    def pdf(self, read: FileRead, path: Path, spool: Spool, private: Path) -> None:
        deps, settings = self.deps, self.deps.text
        found = deps.inspect(path)
        if found.problem is not None or found.pages is None:
            raise ReadStopped(PDF_ENCRYPTED if found.problem == PDF_ENCRYPTED else NOT_A_PDF)
        total = found.pages
        self.room_for(total)
        facts: dict[int, PageFacts] = {}

        def scored(page: PageRecord) -> None:
            result = quality.score(
                page.text,
                image_coverage=page.image_coverage,
                annotations=page.annotations,
                objects=max(page.objects, 1) if page.oversize else page.objects,
            )
            layer_at = spool.add({"text": page.text, "words": page.words})
            moved_at: int | None = None
            if page.late:
                moved = placed.applied(page.text, page.words, page.moves)
                if moved is not None:
                    moved_at = spool.add({"text": moved[0], "words": moved[1]})
            facts[page.page] = PageFacts(
                page=page.page,
                width=page.width,
                height=page.height,
                rotation=page.rotation,
                image_coverage=page.image_coverage,
                annotations=page.annotations,
                quality=result.quality,
                layer_chars=result.chars,
                layer_usable=result.layer_usable(settings.threshold),
                to_textract=result.fails(settings.threshold),
                layer_at=layer_at,
                moved_at=moved_at,
                moves_refused=page.late > 0 and moved_at is None,
            )

        for first in range(1, total + 1, runner.TEXT_PAGES_PER_CHILD):
            last = min(first + runner.TEXT_PAGES_PER_CHILD - 1, total)
            deps.pages.read_text(path, first, last, scored)
        ordered = [facts[page] for page in sorted(facts)]
        if [fact.page for fact in ordered] != list(range(1, total + 1)):
            raise RuntimeError("the read did not get every page of a file")
        failing = [fact.page for fact in ordered if fact.to_textract]
        before = self.pages
        text_step.send_to_textract(
            deps,
            path,
            failing,
            facts,
            spool,
            private,
            self.budget,
            lambda page, result: self.usage(before + page, result),
        )
        text_step.place(facts, spool)
        read.facts = ordered
        self.pages += total

    def picture(self, read: FileRead, path: Path, spool: Spool) -> None:
        self.room_for(1)
        if read.spec.kind == ID_BACK:
            self.license(read, path)
        fact = PageFacts(
            page=1,
            width=0.0,
            height=0.0,
            rotation=0,
            image_coverage=1.0,
            annotations=0,
            quality=0.0,
            layer_chars=0,
            layer_usable=False,
            to_textract=True,
            layer_at=spool.add({"text": "", "words": []}),
        )
        # The picture's own bytes, as they were uploaded: the parent reads and passes them
        # on, and never decodes them.
        result = text_step.read_one(self.deps, path, threading.Event(), self.budget, keep=True)
        if isinstance(result, PageRefused):
            fact.problem = result.code
        elif result is not None:
            self.usage(self.pages + 1, result)
            fact.ocr_at = spool.add({"text": result.text, "words": result.words})
            fact.ocr_chars = quality.legibility(result.text)[0]
            fact.confidence = result.confidence
        read.facts = [fact]
        self.pages += 1

    def license(self, read: FileRead, path: Path) -> None:
        """The barcode on the back of an ID: read in a sandbox child, checked here."""
        found = self.deps.barcode(path)
        if found.problem is not None:
            read.barcode = found.problem
            return
        try:
            card = aamva.read(found.text)
        except aamva.NotALicense:
            read.barcode = NOT_A_LICENSE
            return
        read.barcode = READ
        # The name, the dates and the issuer. Not the card's number, and not the address.
        read.license = {
            "family_name": card.family_name,
            "given_names": card.given_names,
            "suffix": card.suffix,
            "full_name": card.full_name,
            "name_truncated": card.name_truncated,
            "date_of_birth": None if card.date_of_birth is None else card.date_of_birth.isoformat(),
            "issue_date": None if card.issue_date is None else card.issue_date.isoformat(),
            "expiry_date": None if card.expiry_date is None else card.expiry_date.isoformat(),
            "jurisdiction": card.jurisdiction,
            "country": card.country,
            "elements_unread": len(card.unread),
        }

    def one(self, spec: FileSpec, index: int, shared: Path, private: Path, spool: Spool) -> None:
        read = FileRead(spec=spec)
        path = self.fetch(spec, shared, index)
        try:
            if spec.media_type == PDF:
                if spec.kind == ID_BACK:
                    read.barcode = NOT_LOOKED_AT
                self.pdf(read, path, spool, private)
            else:
                self.picture(read, path, spool)
        except CostCapReached:
            raise ReadStopped(COST_CAP) from None
        except SandboxNotStarted:
            # The task could not start the child as the sandbox user. Not the file's fault.
            raise
        except SandboxError as exc:
            at_a_limit = isinstance(exc, SandboxLimit)
            log.error(
                STOPPED_AT_A_LIMIT if at_a_limit else ENDED_UNEXPECTEDLY,
                extra=self.who.fields | {"ending": exc.reason, "sandbox_limit": at_a_limit},
            )
            raise ReadStopped(PAGE_UNREADABLE, f"{SANDBOX}.{exc.reason}") from None
        finally:
            _discard(path)
        self.reads.append(read)
        self.counts.add(read)

    def values(self, spool: Spool, private: Path) -> dict[str, Any] | None:
        """The values of the files that are forms, where the task was handed a way to read
        them. The pages go over one at a time, numbered as the package's read numbers
        them; what comes back is put on each file. Returns what the extraction says of
        itself, for the text object."""
        if self.deps.values is None:
            return None
        forms = form_files(
            [
                (read.spec.kind, len(read.facts), any(_has_text(f) for f in read.facts))
                for read in self.reads
            ]
        )
        if not forms:
            return None
        with spool.reader() as lines:

            def pages() -> Iterator[dict[str, Any]]:
                number = 0
                for read in self.reads:
                    for fact in read.facts:
                        number += 1
                        yield text_step.page_object(fact, lines) | {"page": number}

            texts = PageTexts.from_pages(pages(), private / "package-texts.jsonl")
        try:
            got = self.deps.values(texts, forms, self.budget, self.who)
        finally:
            texts.close()
        for index, form_type in got.forms.items():
            self.reads[index].form_type = form_type
            self.reads[index].fields = got.fields.get(index, [])
        self.counts.fields = got.count
        self.counts.fields_flagged = got.flagged
        self.counts.model_calls = got.model_calls
        return got.summary

    def envelopes(self, spool: Spool, private: Path) -> None:
        """The forms inside each envelope, where the task was handed a way to tell them
        apart: over that file's own pages and no other's."""
        before = 0
        for index, read in enumerate(self.reads):
            first, before = before, before + len(read.facts)
            if self.deps.envelope is None or read.spec.kind != ENVELOPE:
                continue
            if not any(_has_text(f) for f in read.facts):
                continue
            with spool.reader() as lines:
                texts = PageTexts.from_pages(
                    (
                        text_step.page_object(fact, lines) | {"page": number}
                        for number, fact in enumerate(read.facts, start=1)
                    ),
                    private / f"envelope-{index}.jsonl",
                )
            try:
                got = self.deps.envelope(texts, first, self.budget, self.who)
            finally:
                texts.close()
            read.parts, read.parts_summary = got.parts, got.summary
            self.counts.fields += got.count
            self.counts.fields_flagged += got.flagged
            self.counts.model_calls += got.model_calls

    def kinds(self, spool: Spool) -> None:
        """Whether each file's heading names the kind the person chose, where a rule can
        say: the first page's text, by the split step's own title rules."""
        with spool.reader() as reader:
            for read in self.reads:
                expected = KIND_TITLES.get(read.spec.kind)
                if expected is None or not read.facts:
                    continue
                page = text_step.page_object(read.facts[0], reader)
                named = split.title_of(split.heading_of(str(page["text"])))
                if named is not None:
                    read.kind_check = AGREES if named == expected else DIFFERS


def _json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def _has_text(fact: PageFacts) -> bool:
    return (fact.ocr_chars if fact.to_textract else fact.layer_chars) > 0


def _file_head(read: FileRead) -> dict[str, Any]:
    head: dict[str, Any] = {
        "file_id": str(read.spec.file_id),
        "kind": read.spec.kind,
        "media_type": read.spec.media_type,
        "sha256": read.spec.sha256,
        "kind_check": read.kind_check,
    }
    if read.barcode is not None:
        head["barcode"] = read.barcode
    if read.license is not None:
        head["license"] = read.license
    if read.form_type is not None:
        head["form_type"] = read.form_type
        head["fields"] = read.fields or []
    if read.parts is not None:
        head["parts"] = read.parts
    if read.parts_summary is not None:
        head["parts_summary"] = read.parts_summary
    return head


def write_text_object(
    target: Path,
    *,
    package_id: uuid.UUID,
    threshold: float,
    reads: list[FileRead],
    reader: BinaryIO,
    limit: int = text_step.MAX_TEXT_OBJECT_BYTES,
    values: dict[str, Any] | None = None,
) -> bool:
    """The package's text object, written file by file and page by page. False if it would
    exceed `limit`. `values`: what the extraction says of itself, where one was made."""
    head: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "package_id": str(package_id),
        "threshold": threshold,
        "ocr_rules": quality.OCR_RULES_VERSION,
    }
    if values is not None:
        head["values"] = values
    written = 0
    with target.open("wb") as out:

        def put(piece: bytes) -> bool:
            nonlocal written
            written += len(piece)
            if written + 4 > limit:
                return False
            out.write(piece)
            return True

        if not put(_json(head)[:-1] + b',"files":['):
            return False
        for index, read in enumerate(reads):
            opening = _json(_file_head(read))[:-1]
            if not put((b"," if index else b"") + opening + b',"pages":['):
                return False
            for number, fact in enumerate(read.facts):
                page = _json(text_step.page_object(fact, reader))
                if not put((b"," if number else b"") + page):
                    return False
            if not put(b"]}"):
                return False
        out.write(b"]}")
    return True


def read(job: PackageJob, deps: PackageDeps) -> str:
    """Read the package. Returns `read`, `failed` (the row says why) or `not_bound` (the
    package stopped being ready while it was read: nothing was written). Raises `NotBound`
    if the session is not bound to this package to begin with, and on a failure that is
    not the package's (the database, storage, the sandbox not starting, Textract)."""
    who = bound(deps.engine, job)
    if who is None:
        raise NotBound
    limit = page_limit(deps.engine)
    reader = _Reader(job, deps, who, limit)
    with tempfile.TemporaryDirectory(dir=deps.work_dir) as work:
        # The sandbox user must be able to reach the file in hand, and only read it. What the
        # parent keeps for itself (pages' text and pictures) is in a directory closed to it.
        shared = Path(work)
        shared.chmod(0o755)  # nosec B103
        private = shared / "parent"
        private.mkdir(mode=0o700)
        spool = Spool(private / "pages.jsonl")
        try:
            try:
                for index, spec in enumerate(job.files, start=1):
                    reader.one(spec, index, shared, private, spool)
                reader.kinds(spool)
                summary = reader.values(spool, private)
                reader.envelopes(spool, private)
                target = private / "text.json"
                with spool.reader() as lines:
                    fits = write_text_object(
                        target,
                        package_id=who.package_id,
                        threshold=deps.text.threshold,
                        reads=reader.reads,
                        reader=lines,
                        values=summary,
                    )
                if not fits:
                    raise ReadStopped(TEXT_TOO_LARGE)
            except ReadStopped as stopped:
                extra = {"error": stopped.code}
                if stopped.error_type is not None:
                    extra["error_type"] = stopped.error_type
                if bound(deps.engine, job) is None:
                    log.warning("the package is no longer ready; nothing written", extra=who.fields)
                    return NOT_BOUND
                record(deps.engine, who, FAILED, stopped.code, reader.counts)
                log.warning("package not read", extra=who.fields | extra)
                return FAILED
            # Nothing is written once the binding is gone: a package that was withdrawn,
            # refused or ended while it was read gets no text object and no row.
            if bound(deps.engine, job) is None:
                log.warning("the package is no longer ready; nothing written", extra=who.fields)
                return NOT_BOUND
            # Fresh credentials: the ones the files were fetched with may have run out.
            deps.files().put_text(target)
            record(deps.engine, who, READ, None, reader.counts)
        finally:
            spool.close()
    counts = reader.counts
    log.info(
        "package read",
        extra=who.fields
        | {
            "files": counts.files,
            "pages": counts.pages,
            "pages_ocr": counts.pages_ocr,
            "pages_unread": counts.pages_unread,
            "fields": counts.fields,
            "fields_flagged": counts.fields_flagged,
            "model_calls": counts.model_calls,
        },
    )
    return READ
