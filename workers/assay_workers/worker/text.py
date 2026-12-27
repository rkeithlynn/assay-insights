"""Step 5, text (BUILD_SPEC.md section 8; build step 6, second half, stage 2).

For one document's attempt, in the worker task's main process:

1. **The text layer.** Sandbox children read it, 25 pages a child, and send one record a page
   down the page channel (`sandbox.runner.read_text`). Each record is scored as it arrives
   (`quality.score`) and its text goes to a file in the parent's private directory. The
   parent holds one record at a time and a few numbers a page, never the document.
2. **Textract.** Pages whose score is below the threshold are drawn by sandbox children, 8 a
   child (`sandbox.runner.render`). Each picture is written to the private directory as it
   arrives, then sent to Textract, two calls at a time (`ocr`). The parent never opens a
   picture. Every successful call writes its `ai_usage` row at once, so a page that was
   billed is recorded even if the step later fails.
3. **The text object.** `derived/text/{doc}.json`, written to a file page by page and
   uploaded from it with fresh credentials for this one document. Its S3 version ID goes
   into the step's event and into `documents.text_version_id`: readers use that version, so
   a late write by a superseded attempt is never read, and an older attempt's version can be
   found without listing (owner decision, 2026-11-27: every version is kept).
4. **The rows.** One `pages` row a page, for this attempt, in the transaction that writes the
   step's result. **The content pointer is not moved here** (owner's decision 6, 2026-11-28:
   one pointer, moved by the last content step): the version this attempt read is in its
   `text` event and in the task's hands, and `embed` moves the pointer to the attempt's
   text and fields together.
5. **The steps after this one** read the text from the task's own copy (`pagetext`), built
   from the very object that was uploaded.

**A retry reuses the stored text** (owner, question E, 2026-11-29). "Process again" starts a
new attempt from the same upload. If an earlier attempt's text step passed
(`pipeline.worker_text_version()` answers with that attempt's S3 version of the text object,
and nothing else; it reads the version from the text event's own column,
`text_version_id`), the stored object is read at exactly that version, and it is reused only
if it says it is this document's, written from a PDF with this PDF's SHA-256, at today's
quality threshold, **under today's rules for which pages go to Textract**
(`quality.OCR_RULES_VERSION`; owner, 2026-12-01) and in today's schema, with a page for
every page. Then this attempt's
`pages` rows are rebuilt from it, its event names the same version, and nothing is read
again: no sandbox child, no Textract call, no new version of the object. Anything else, and
the text is read afresh. An object written before stage 3b does not say which PDF it came
from, so it is not reused; one read under older rules for which pages go to Textract or
for the order of a page's text (or that names no rules) is not reused either, so
"Process again" reads such a document's text afresh, once, and a scanned page pays
Textract a second time.

**The cost cap** (`budget`): each Textract page is reserved at its price before it is sent.
If the attempt's total would pass the cap, the page is not sent and the document fails
(`attempt_cost_cap`), with every page that was billed recorded.

A page is `native` (its text is the text layer's) or `ocr` (its text is what Textract read on
the page's picture, the typed parts included). When a page goes to Textract although its text
layer reads well (an image covers part of it, or annotations draw on it), the text layer's
text is kept too, as `text_layer`, marked `is_source: false` (owner, addition 1).

**The pieces of a page's text layer that were drawn out of place are put where they are
printed** (owner, 2026-12-04). A page's text is in the order it was drawn. Where pieces
were drawn late, over text already on the page (a form's filled values, a stamp, a notice
line or a header drawn last), the sandbox child sends, beside the drawn text, the moves
that would put each where it is printed (`sandbox.jobs.moves_of`). The page's main text
stays in the order its author drew it; nothing sorts a page into lines.

- The moves are applied here (`placed.applied`), to the text the child sent, and the words
  are listed in the new text's order. A list that does not fit the text leaves the page as
  drawn (`pages_moves_refused`).
- **A page a rule places as an e-signature audit trail keeps its drawn order**
  (`placed.kept_as_drawn`, the split step's own rules, asked once every page's text is in
  hand; `pages_kept_drawn`). The sandbox child does not know that rule.
- A page written with its moves applied says `placed: true` in the text object (an `ocr`
  page says it of its `text_layer`), and the step's event counts the pages whose own text
  was changed (`pages_placed`).
- The score is taken on the drawn text, and is the same either way: the text made has the
  same words, every one, so the same characters.

**Only a page's source text (`text`) is the page's text.** It alone may feed extraction,
search and embedding in the later stages. `text_layer` is there to compare with, and nothing
in this stage reads it.

All text here is content chosen by whoever made the PDF: it is data. It is never logged, and
never becomes a path, a key or SQL. No page text is written to the database at all.

What stops a document here, and its code:

| Case | Status | Code |
| --- | --- | --- |
| More pages than `textMaxPages` | `failed` | `too_many_pages` |
| A sandbox child did not end well | `failed` | `page_unreadable`, error type `sandbox.<ending>` |
| The text object would exceed 128 MB | `failed` | `text_too_large` |
| The next Textract page would pass the attempt's cost cap | `failed` | `attempt_cost_cap` |
| Textract busy for five minutes, or refusing the task | the step fails | `text_failed` |

A failed step's event keeps the error's own name (`ThrottlingException`, for one), never its
message. A page Textract will not take is recorded as unread (`problem` is Textract's error
name) and the document goes on; the step's event counts such pages.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, BinaryIO, TypeGuard

from sqlalchemy import text as sql

from assay_db import batches
from assay_workers.sandbox import runner
from assay_workers.sandbox.runner import (
    PageImage,
    PageRecord,
    SandboxError,
    SandboxLimit,
    SandboxNotStarted,
)
from assay_workers.worker import placed, quality
from assay_workers.worker.billed import billed_call, elapsed_ms
from assay_workers.worker.budget import ATTEMPT_COST_CAP, Budget, CostCapReached
from assay_workers.worker.context import (
    CONTINUE,
    FAILED,
    NOT_ELIGIBLE,
    SANDBOX,
    ChecksumMismatch,
    Deps,
    Document,
    Reads,
    Source,
    checksum_mismatch,
    event,
    finish,
)
from assay_workers.worker.ocr import OPERATION, SERVICE, OcrPage, PageRefused
from assay_workers.worker.pagetext import PageTexts

log = logging.getLogger("assay.worker")

STEP = "text"
TOO_MANY_PAGES = "too_many_pages"
PAGE_UNREADABLE = "page_unreadable"
TEXT_TOO_LARGE = "text_too_large"
# The log line that stands in for a usage row that could not be written (as in `ask.py`).
NOT_RECORDED = "a billed call was not recorded"
STOPPED_AT_A_LIMIT = "reading a page was stopped at a sandbox limit"
ENDED_UNEXPECTEDLY = "reading a page ended unexpectedly"

NATIVE, OCR = "native", "ocr"
SCHEMA_VERSION = 1
CONTENT_TYPE = "application/json"
MAX_TEXT_OBJECT_BYTES = 128 * 1024 * 1024
# Textract calls in flight from one task. The account allows 25 a second for everyone.
OCR_CONCURRENCY = 2
JOB = "ingest"
UNIT = "page"

USAGE = sql(
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
    "document_id, attempt, page_no, input_tokens, output_tokens, units, unit, unit_price, "
    "cost, request_id, duration_ms) VALUES (:tenant, :job, :service, :operation, :version, "
    ":document, :attempt, :page, 0, 0, 1, :unit, :price, :price, :request, :duration)"
)
# No conflict target: naming one needs SELECT, which the worker does not have on `pages`.
PAGE_ROW = sql(
    "INSERT INTO assay.pages (tenant_id, document_id, attempt, page_no, text_source, "
    "quality_score, ocr_confidence, char_count) VALUES (:tenant, :document, :attempt, :page, "
    ":source, :quality, :confidence, :chars) ON CONFLICT DO NOTHING"
)


@dataclass
class PageFacts:
    """Numbers about one page. Its text is in a file, at `layer_at` and `ocr_at`."""

    page: int
    width: float
    height: float
    rotation: int
    image_coverage: float
    annotations: int
    quality: float
    layer_chars: int
    # The text layer reads well by itself; kept beside Textract's text if the page goes there.
    layer_usable: bool
    to_textract: bool
    layer_at: int
    ocr_at: int | None = None
    ocr_chars: int = 0
    confidence: float | None = None
    # Textract's error name, for a page it would not take.
    problem: str | None = None
    # Where the text layer's text is with its moves applied: only for a page that has
    # pieces drawn out of place, and whose moves fit its text.
    moved_at: int | None = None
    # The page had such pieces, and its list of moves did not fit its text.
    moves_refused: bool = False
    # Decided once every page is in hand (`_place`): the text layer's text is written with
    # its moves applied; or it has moves and keeps its drawn order, as an audit trail.
    placed: bool = False
    kept_drawn: bool = False

    @property
    def source(self) -> str:
        return OCR if self.to_textract else NATIVE

    @property
    def unread(self) -> bool:
        return self.problem is not None


class Spool:
    """Lines of JSON in a file of the parent's own: written once, read back by position."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._out: BinaryIO = path.open("wb")
        self._at = 0

    def add(self, value: dict[str, Any]) -> int:
        at = self._at
        line = json.dumps(value, separators=(",", ":")).encode("utf-8") + b"\n"
        self._out.write(line)
        self._at += len(line)
        return at

    def reader(self) -> BinaryIO:
        self._out.flush()
        return self._path.open("rb")

    def close(self) -> None:
        self._out.close()


def _line(reader: BinaryIO, at: int) -> dict[str, Any]:
    reader.seek(at)
    value: dict[str, Any] = json.loads(reader.readline())
    return value


def _chunks(pages: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(pages), size):
        yield pages[start : start + size]


def _usage(deps: Deps, doc: Document, page: int, result: OcrPage) -> None:
    """One Textract call, recorded as soon as it succeeded (owner decision C).

    If the row cannot be written (the database refuses it because the grant ended while the
    call was in flight, or cannot be reached), what it would have held is logged at ERROR in
    its place, and the step fails: a billed page is recorded one way or the other."""
    price = deps.text.price_per_page
    # Counted in the worker's own total, whether or not the row below can be written.
    billed_call(service=SERVICE, operation=OPERATION, step=STEP, cost=price)
    try:
        with deps.engine.begin() as conn:
            conn.execute(
                USAGE,
                {
                    "tenant": doc.tenant_id,
                    "job": JOB,
                    "service": SERVICE,
                    "operation": OPERATION,
                    "version": result.model_version,
                    "document": doc.document_id,
                    "attempt": doc.attempt,
                    "page": page,
                    "unit": UNIT,
                    "price": price,
                    "request": result.request_id,
                    "duration": result.duration_ms,
                },
            )
    except Exception:
        # Numbers, names and Textract's request ID: no content.
        log.error(
            NOT_RECORDED,
            extra=doc.fields
            | {
                "service": SERVICE,
                "operation": OPERATION,
                "model_version": result.model_version,
                "step": STEP,
                "attempt": doc.attempt,
                "page_no": page,
                "units": 1,
                "cost": str(price),
                "request_id": result.request_id,
            },
        )
        raise


def read_one(
    deps: Reads, path: Path, stop: threading.Event, budget: Budget, *, keep: bool = False
) -> OcrPage | PageRefused | None:
    """In a worker thread: one picture to Textract. The bytes are read and passed on; they
    are never decoded here. None: the picture was not sent, because an earlier call had
    already failed the step (`stop`). The picture's file is removed afterwards, unless it is
    its caller's to `keep` (a package's uploaded picture).

    The page's price is reserved before it is sent (`CostCapReached` if the attempt's cap
    has no room for it: the page is then not sent), and counted once Textract has read it. A
    page Textract refused, or never answered for, was not billed."""
    price = deps.text.price_per_page
    try:
        if stop.is_set():
            return None
        held = budget.reserve(price)
        started = time.monotonic()
        try:
            page = deps.ocr.read(path.read_bytes())
        except BaseException:
            budget.release(held)
            raise
        # How long the call took, its own retries included: recorded with its usage row.
        page = replace(page, duration_ms=elapsed_ms(started))
        budget.settle(held, price)
        return page
    except PageRefused as refused:
        return refused
    except BaseException:
        # The step is failing: no further page is sent. A call already under way finishes.
        stop.set()
        raise
    finally:
        if not keep:
            path.unlink(missing_ok=True)


def _send_to_textract(
    deps: Deps,
    doc: Document,
    path: Path,
    pages: Sequence[int],
    facts: dict[int, PageFacts],
    spool: Spool,
    private: Path,
    budget: Budget,
) -> None:
    """A document's pages: each billed page is recorded for the document's attempt."""
    send_to_textract(
        deps,
        path,
        pages,
        facts,
        spool,
        private,
        budget,
        lambda page, result: _usage(deps, doc, page, result),
    )


def send_to_textract(
    deps: Reads,
    path: Path,
    pages: Sequence[int],
    facts: dict[int, PageFacts],
    spool: Spool,
    private: Path,
    budget: Budget,
    record: Callable[[int, OcrPage], None],
) -> None:
    """Draw `pages` in sandbox children, 8 a child, and have Textract read each picture.
    `record(page, result)` writes the usage row of a page that was billed, as soon as it
    was: for a document's attempt (`_usage`) or for a package's read."""
    for chunk in _chunks(pages, runner.RENDER_PAGES_PER_CHILD):
        pictures: dict[int, Path] = {}

        def keep(image: PageImage) -> None:
            target = private / f"page-{image.page}.png"
            target.write_bytes(image.data)
            pictures[image.page] = target  # noqa: B023  (called before the loop moves on)

        deps.pages.render(path, chunk, keep)
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=OCR_CONCURRENCY) as pool:
            calls: list[tuple[int, Future[OcrPage | PageRefused | None]]] = [
                (page, pool.submit(read_one, deps, pictures[page], stop, budget)) for page in chunk
            ]
            failure: Exception | None = None
            try:
                for page, call in calls:
                    # Once a call has failed, no page that was not yet under way is sent
                    # (`stop`). One that was under way is waited for: if it succeeded it was
                    # billed, and a page that was billed is recorded, whatever happened to
                    # its neighbour.
                    try:
                        result = call.result()
                    except Exception as exc:
                        if failure is None:
                            failure = exc
                        continue
                    if result is None:
                        continue
                    fact = facts[page]
                    if isinstance(result, PageRefused):
                        fact.problem = result.code
                        continue
                    try:
                        record(page, result)
                    except Exception as exc:
                        # Its bill is in the log. No further page is sent, and every page
                        # already under way is still waited for and recorded or logged.
                        stop.set()
                        if failure is None:
                            failure = exc
                        continue
                    fact.ocr_at = spool.add({"text": result.text, "words": result.words})
                    fact.ocr_chars = quality.legibility(result.text)[0]
                    fact.confidence = result.confidence
                if failure is not None:
                    raise failure
            finally:
                for _page, call in calls:
                    call.cancel()
                for leftover in pictures.values():
                    leftover.unlink(missing_ok=True)


def _place(facts: dict[int, PageFacts], spool: Spool) -> None:
    """Decide, for each page that has moves, whether its text layer's text is written with
    them applied (owner, 2026-12-04): every such page, but one a rule places as an
    e-signature audit trail. The rules read each page's text as the split step will: what
    Textract read for a page that went there, the text layer's otherwise."""
    candidates = [page for page, fact in facts.items() if fact.moved_at is not None]
    if not candidates:
        return
    with spool.reader() as reader:

        def read(page: int, moved: bool) -> str:
            fact = facts[page]
            if fact.to_textract:
                return "" if fact.ocr_at is None else str(_line(reader, fact.ocr_at)["text"])
            at = fact.moved_at if moved and fact.moved_at is not None else fact.layer_at
            return str(_line(reader, at)["text"])

        kept = placed.kept_as_drawn(
            len(facts), lambda page: read(page, False), lambda page: read(page, True), candidates
        )
    for page in candidates:
        facts[page].kept_drawn = page in kept
        facts[page].placed = page not in kept


def _page_object(fact: PageFacts, reader: BinaryIO) -> dict[str, Any]:
    at = fact.moved_at if fact.placed and fact.moved_at is not None else fact.layer_at
    layer = _line(reader, at)
    page: dict[str, Any] = {
        "page": fact.page,
        "source": fact.source,
        "quality_score": fact.quality,
        "ocr_confidence": fact.confidence,
        "width": fact.width,
        "height": fact.height,
        "rotation": fact.rotation,
        "image_coverage": fact.image_coverage,
        "annotations": fact.annotations,
    }
    # Said only of a page whose text layer's text has its moves applied.
    moved: dict[str, Any] = {"placed": True} if fact.placed else {}
    if not fact.to_textract:
        return (
            page
            | {
                "char_count": fact.layer_chars,
                "text": layer["text"],
                "words": layer["words"],
            }
            | moved
        )
    read = {"text": "", "words": []} if fact.ocr_at is None else _line(reader, fact.ocr_at)
    page |= {"char_count": fact.ocr_chars, "text": read["text"], "words": read["words"]}
    if fact.problem is not None:
        page["problem"] = fact.problem
    if fact.layer_usable:
        # Not the page's text: what the text layer said, kept to compare with (addition 1).
        page["text_layer"] = {"is_source": False, "text": layer["text"]} | moved
    return page


# For a package's read (`package_read`), which places and writes its pages the same way.
place = _place
page_object = _page_object


def write_text_object(
    target: Path,
    *,
    document_id: uuid.UUID,
    attempt: int,
    threshold: float,
    facts: Sequence[PageFacts],
    reader: BinaryIO,
    limit: int = MAX_TEXT_OBJECT_BYTES,
    pdf_sha256: str | None = None,
) -> bool:
    """The text object, written page by page. False if it would exceed `limit`.

    `pdf_sha256` is the SHA-256 of the PDF the text was read from: a later attempt reuses
    the object only if it names that attempt's PDF (stage 3b)."""
    head: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "document_id": str(document_id),
        "attempt": attempt,
        "threshold": threshold,
        # The rules that chose which of these pages went to Textract (owner, 2026-12-01):
        # text read under older rules is not reused.
        "ocr_rules": quality.OCR_RULES_VERSION,
    }
    if pdf_sha256 is not None:
        head["pdf_sha256"] = pdf_sha256
    written = 0
    with target.open("wb") as out:
        opening = json.dumps(head, separators=(",", ":")).encode("utf-8")[:-1] + b',"pages":['
        out.write(opening)
        written += len(opening)
        for index, fact in enumerate(facts):
            page = json.dumps(_page_object(fact, reader), separators=(",", ":")).encode("utf-8")
            piece = (b"," if index else b"") + page
            written += len(piece)
            if written + 2 > limit:
                return False
            out.write(piece)
        out.write(b"]}")
    return True


def text(doc: Document, deps: Deps, source: Source) -> str:
    settings = deps.text
    with deps.engine.begin() as conn:
        row = conn.execute(
            sql("SELECT status, attempt, page_count FROM assay.documents WHERE id = :id"),
            {"id": doc.document_id},
        ).one_or_none()
    if row is None or row.status != "processing" or row.attempt != doc.attempt:
        log.warning("not this attempt's turn; no text read", extra=doc.fields)
        return NOT_ELIGIBLE
    total = row.page_count
    if total is None or total < 1:
        raise RuntimeError("the document has no page count")
    if total > settings.max_pages:
        return finish(deps, doc, step=STEP, status="failed", outcome=FAILED, code=TOO_MANY_PAGES)
    try:
        path = source.fetch()
    except ChecksumMismatch:
        return checksum_mismatch(deps, doc, STEP)
    # The registered hash, which the download above was just checked against.
    pdf = doc.file(batches.PDF)
    pdf_sha256 = None if pdf is None else pdf.sha256

    reused = _reuse(doc, deps, source, total, pdf_sha256)
    if reused is not None:
        return reused

    spool = Spool(source.private / "pages.jsonl")
    facts: dict[int, PageFacts] = {}

    def scored(record: PageRecord) -> None:
        # A page with more text than a record holds is a page whose text layer cannot be
        # used: it has content, and none of it is in hand.
        result = quality.score(
            record.text,
            image_coverage=record.image_coverage,
            annotations=record.annotations,
            objects=max(record.objects, 1) if record.oversize else record.objects,
        )
        layer_at = spool.add({"text": record.text, "words": record.words})
        moved_at: int | None = None
        if record.late:
            # Pieces drawn out of place: the text with each put where it is printed, kept
            # beside the drawn text until every page is in hand (`_place`).
            moved = placed.applied(record.text, record.words, record.moves)
            if moved is not None:
                moved_at = spool.add({"text": moved[0], "words": moved[1]})
        facts[record.page] = PageFacts(
            page=record.page,
            width=record.width,
            height=record.height,
            rotation=record.rotation,
            image_coverage=record.image_coverage,
            annotations=record.annotations,
            quality=result.quality,
            layer_chars=result.chars,
            layer_usable=result.layer_usable(settings.threshold),
            to_textract=result.fails(settings.threshold),
            layer_at=layer_at,
            moved_at=moved_at,
            moves_refused=record.late > 0 and moved_at is None,
        )

    try:
        try:
            for first in range(1, total + 1, runner.TEXT_PAGES_PER_CHILD):
                last = min(first + runner.TEXT_PAGES_PER_CHILD - 1, total)
                deps.pages.read_text(path, first, last, scored)
            failing = [page for page in sorted(facts) if facts[page].to_textract]
            _send_to_textract(deps, doc, path, failing, facts, spool, source.private, source.budget)
        except CostCapReached:
            # A handled outcome: the document stops here, and every page that was billed
            # has its usage row.
            return finish(
                deps,
                doc,
                step=STEP,
                status="failed",
                outcome=FAILED,
                code=ATTEMPT_COST_CAP,
                level=logging.WARNING,
            )
        except SandboxNotStarted:
            # The task could not start the child as the sandbox user. Not the file's fault.
            raise
        except SandboxError as exc:
            at_a_limit = isinstance(exc, SandboxLimit)
            log.error(
                STOPPED_AT_A_LIMIT if at_a_limit else ENDED_UNEXPECTEDLY,
                extra=doc.fields | {"ending": exc.reason, "sandbox_limit": at_a_limit},
            )
            return finish(
                deps,
                doc,
                step=STEP,
                status="failed",
                outcome=FAILED,
                code=PAGE_UNREADABLE,
                error_type=f"{SANDBOX}.{exc.reason}",
            )

        ordered = [facts[page] for page in sorted(facts)]
        if [fact.page for fact in ordered] != list(range(1, total + 1)):
            raise RuntimeError("the text step did not get every page")
        _place(facts, spool)
        target = source.private / "text.json"
        with spool.reader() as reader:
            fits = write_text_object(
                target,
                document_id=doc.document_id,
                attempt=doc.attempt,
                threshold=settings.threshold,
                facts=ordered,
                reader=reader,
                pdf_sha256=pdf_sha256,
            )
        if not fits:
            return finish(
                deps,
                doc,
                step=STEP,
                status="failed",
                outcome=FAILED,
                code=TEXT_TOO_LARGE,
                level=logging.WARNING,
            )
        return _store(doc, deps, source, target, ordered)
    finally:
        spool.close()


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _stored_rows(
    stored: Any, doc: Document, *, threshold: float, pdf_sha256: str | None, total: int
) -> list[dict[str, Any]]:
    """The `pages` rows a stored text object gives this attempt. Raises ValueError unless the
    object says it is this document's text, read from this PDF, at this threshold, under
    today's rules for which pages go to Textract, in this schema, with a page for each of the
    document's pages. An object that names no rules was read under older ones."""
    if not isinstance(stored, dict) or not isinstance(stored.get("pages"), list):
        raise ValueError("not a text object")
    same = (
        stored.get("schema") == SCHEMA_VERSION
        and stored.get("document_id") == str(doc.document_id)
        and _number(stored.get("threshold"))
        and float(stored["threshold"]) == threshold
        and isinstance(pdf_sha256, str)
        and stored.get("pdf_sha256") == pdf_sha256
        # `type(...) is int`: true is not a version.
        and type(stored.get("ocr_rules")) is int
        and stored["ocr_rules"] == quality.OCR_RULES_VERSION
        and len(stored["pages"]) == total
    )
    if not same:
        raise ValueError("not this document's text as it would be read today")
    rows: list[dict[str, Any]] = []
    for number, page in enumerate(stored["pages"], start=1):
        if not isinstance(page, dict) or page.get("page") != number:
            raise ValueError("the pages are not in order")
        source, quality_score = page.get("source"), page.get("quality_score")
        confidence, chars = page.get("ocr_confidence"), page.get("char_count")
        if source not in (NATIVE, OCR):
            raise ValueError("not a page's source")
        if not (_number(quality_score) and 0.0 <= float(quality_score) <= 1.0):
            raise ValueError("not a quality score")
        if confidence is not None and not _number(confidence):
            raise ValueError("not a confidence")
        if not (isinstance(chars, int) and not isinstance(chars, bool) and chars >= 0):
            raise ValueError("not a count of characters")
        problem = page.get("problem")
        if problem is not None and not isinstance(problem, str):
            raise ValueError("not a problem's name")
        rows.append(
            {
                "tenant": doc.tenant_id,
                "document": doc.document_id,
                "attempt": doc.attempt,
                "page": number,
                "source": source,
                "quality": float(quality_score),
                "confidence": None if confidence is None else float(confidence),
                "chars": chars,
                "unread": problem is not None,
                # Only `true` says so, and only of a page whose own text it is.
                "placed": source == NATIVE and page.get("placed") is True,
            }
        )
    return rows


def _reuse(
    doc: Document, deps: Deps, source: Source, total: int, pdf_sha256: str | None
) -> str | None:
    """Reuse an earlier attempt's stored text, if there is one and it is this PDF's as it
    would be read today. None: the text is to be read afresh."""
    with deps.engine.begin() as conn:
        version = conn.execute(
            sql("SELECT version_id FROM pipeline.worker_text_version()")
        ).scalar_one_or_none()
    if not isinstance(version, str) or not version:
        return None
    storage = deps.storage()
    earlier = source.private / "text-earlier.json"
    try:
        storage.objects.download(storage.context.text_key(doc.document_id), version, earlier)
        stored = json.loads(earlier.read_bytes())
        rows = _stored_rows(
            stored, doc, threshold=deps.text.threshold, pdf_sha256=pdf_sha256, total=total
        )
        texts = PageTexts.from_pages(stored["pages"], source.private / "page-texts.jsonl")
    except ValueError:
        # Not JSON, or not this PDF's text as it would be read today.
        log.info("an earlier attempt's text is not reused", extra=doc.fields)
        return None
    finally:
        earlier.unlink(missing_ok=True)

    counts = {
        "pages": len(rows),
        "pages_native": sum(1 for r in rows if r["source"] == NATIVE),
        "pages_ocr": sum(1 for r in rows if r["source"] == OCR and not r["unread"]),
        "pages_unread": sum(1 for r in rows if r["unread"]),
        "pages_placed": sum(1 for r in rows if r["placed"]),
    }
    with deps.engine.begin() as conn:
        current = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt FOR UPDATE"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
        if current is None:
            texts.close()
            log.warning("superseded while reusing text; nothing written", extra=doc.fields)
            return NOT_ELIGIBLE
        conn.execute(
            PAGE_ROW,
            [{k: v for k, v in r.items() if k not in ("unread", "placed")} for r in rows],
        )
        event(
            conn,
            doc,
            STEP,
            CONTINUE,
            counts | {"threshold": deps.text.threshold, "version_id": version, "reused": True},
            # The same version as the earlier attempt's, now this attempt's too.
            text_version_id=version,
        )
    source.texts, source.text_version = texts, version
    log.info("text reused", extra={**doc.fields, **counts})
    return CONTINUE


def _store(
    doc: Document, deps: Deps, source: Source, target: Path, facts: Sequence[PageFacts]
) -> str:
    """Upload the text object, then write the rows and the step's result."""
    with deps.engine.begin() as conn:
        current = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
    if current is None:
        # "Process again" started a newer attempt meanwhile: this one writes nothing.
        log.warning("superseded while reading text; nothing written", extra=doc.fields)
        return NOT_ELIGIBLE
    # Fresh credentials: the ones the PDF was downloaded with may have run out.
    storage = deps.storage()
    version = storage.objects.upload(
        storage.context.text_key(doc.document_id), target, CONTENT_TYPE
    )
    if not version:
        raise RuntimeError("the text object has no version ID")

    counts = {
        "pages": len(facts),
        "pages_native": sum(1 for f in facts if not f.to_textract),
        "pages_ocr": sum(1 for f in facts if f.to_textract and not f.unread),
        "pages_unread": sum(1 for f in facts if f.unread),
        # Numbers, nothing more. Pages whose own text has its pieces drawn out of place put
        # where they are printed; pages that have such pieces and keep their drawn order,
        # as audit trails; pages whose list of moves did not fit their text.
        "pages_placed": sum(1 for f in facts if f.placed and not f.to_textract),
        "pages_kept_drawn": sum(1 for f in facts if f.kept_drawn),
        "pages_moves_refused": sum(1 for f in facts if f.moves_refused),
    }
    rows = [
        {
            "tenant": doc.tenant_id,
            "document": doc.document_id,
            "attempt": doc.attempt,
            "page": f.page,
            "source": f.source,
            "quality": f.quality,
            "confidence": f.confidence,
            "chars": f.ocr_chars if f.to_textract else f.layer_chars,
        }
        for f in facts
    ]
    # What the later steps of this task read: the object that was just uploaded.
    texts = PageTexts.from_text_object(target, source.private / "page-texts.jsonl")
    with deps.engine.begin() as conn:
        # The content pointer stays where it is (decision 6): `embed` moves it. The row is
        # locked so that "Process again" cannot start a newer attempt under this write.
        mine = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt FOR UPDATE"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
        if mine is None:
            texts.close()
            raise RuntimeError("the document is no longer this attempt's to write")
        conn.execute(PAGE_ROW, rows)
        event(
            conn,
            doc,
            STEP,
            CONTINUE,
            counts | {"threshold": deps.text.threshold, "version_id": version},
            # In a column of its own: a later attempt's lookup reads it there, never in
            # `detail` (migration 0015).
            text_version_id=version,
        )
    source.texts, source.text_version = texts, version
    log.info("text read", extra={**doc.fields, **counts})
    return CONTINUE
