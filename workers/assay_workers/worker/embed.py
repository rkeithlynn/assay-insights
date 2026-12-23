"""Step 10, embed and index (BUILD_SPEC.md section 8; build step 6, second half, stage 4b).

The task's last step. **From here a tenant's page text goes to the embedding model**, and
into the tenant's own vector index.

1. **Chunks.** Each page's source text is cut into chunks inside the page, never across pages
   (`chunking`; the sizes are stack config). Only a page's source text (`text`) is embedded,
   at this attempt's text version: never the text layer kept beside an OCR page, companion
   values, extracted fields, a file name or a tenant's name. A page with no text has no chunk.
2. **One call a chunk** to the platform's embedding model (`embedding`; which model, and its
   price, from `pipeline.worker_embed_model()` for the task's own grant). The request is the
   chunk's text and the size of the index, and nothing else. Before each call its worst case
   is reserved against the attempt's cost cap (`budget`); a call that returned has its
   `ai_usage` row written at once (job and step `embed`, the chunk's page), before anything
   is made of the reply.
3. **Vectors.** Each chunk's vector goes into the tenant's index under
   `{document}/{attempt}/{chunk}` (built only through the storage context), with the
   document, the attempt, the page and the chunk's number as metadata, and **the chunk's text
   whole beside it** under `text`, the index's one non-filterable key (owner's decision 3):
   under the tenant's key, and in no database column. The task's session may put a vector and
   do nothing else with vectors.
4. **The last write**, one transaction (owner's decision 7): a `chunks` row for each chunk
   (its place on the page and its text's SHA-256: numbers and a digest, no text); the content
   pointer, moved to this attempt with the text version it read and the fields version
   `extract` wrote; **the final status**; and the step's result. Until then readers see the
   previous attempt's content, whole.

**The final status** (owner, 2026-11-30): `needs_review` if any step of this attempt recorded
a reason for review, or Textract would not read a page; otherwise `ready`. Notes never make
a document `needs_review`. The reasons that decided are in this step's event (`review`), as
codes. A `needs_review` document is indexed like any other; only `ready` ones are retrieved
(step 7).

**`ready` means search can find the document** (owner, 2026-12-01). A document from which no
text at all was read (blank pages, pictures nobody could read) has no chunk and nothing in
the index: it ends `needs_review`, with a reason of its own (`no_text`).

**What a search hit will be checked against** (a requirement for step 7): the `chunks` row.
A vector with no row, a row of another attempt than the document's content attempt, or a text
that does not match its row's digest is never counted. So a vector this step wrote for an
attempt whose last write did not happen is never returned, and nothing here deletes one
(owner's decision 8: superseded vectors are kept).

**What stops a document here** (owner's decision 9: never final with part of its text
unindexed):

- No usable embedding model in the catalog: the step fails (`embed_failed`, `NoEmbedModel`).
- Bedrock busy for five minutes on a chunk, or refusing the task: the step fails
  (`embed_failed`, Bedrock's error name). Every call that returned is recorded.
- A reply that is not a vector of the index's size: the step fails (`embed_failed`,
  `UnexpectedEmbedding`). The call is recorded.
- The index refuses a vector: the step fails (`embed_failed`, S3 Vectors' error name).
- The cost cap has no room for the next call: the document fails (`attempt_cost_cap`).
- The task was repeated for the same attempt after an earlier step: the step fails
  (`TextNotInHand`).

Calls are made one at a time: the account's quota for this model is requests a minute for
everyone, and a chunk's call is short.

Every chunk is content chosen by whoever made the PDF. None is logged; none becomes a key, a
path or SQL.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import text as sql

from assay_schemas import doctypes
from assay_workers.worker import ask, chunking, embedding
from assay_workers.worker.billed import billed_call, elapsed_ms
from assay_workers.worker.budget import ATTEMPT_COST_CAP, CostCapReached, worst_case
from assay_workers.worker.context import (
    CONTINUE,
    FAILED,
    NOT_ELIGIBLE,
    Deps,
    Document,
    Source,
    event,
    finish,
)
from assay_workers.worker.embedding import EmbeddingFailed, EmbedModel
from assay_workers.worker.pagetext import NotInHand

log = logging.getLogger("assay.worker")

STEP = "embed"
READY, NEEDS_REVIEW = "ready", "needs_review"
# The reason for review this step adds itself: Textract would not read a page, so the page
# has no text (stage 2, decision 7).
PAGES_UNREAD = "pages_unread"
# And: the document has no text at all, so it has no chunk and search cannot find it (owner,
# 2026-12-01). `ready` must mean search can find the document.
NO_TEXT = "no_text"
NO_EMBED_MODEL = "NoEmbedModel"
# Vectors in one `PutVectors` call. S3 Vectors takes 500; a call's body is also limited.
VECTOR_BATCH = 100
# The metadata of a vector. `text` is the index's one non-filterable key: the chunk, whole.
DOCUMENT, ATTEMPT, PAGE, CHUNK, TEXT = "document_id", "attempt", "page", "chunk", "text"

CHUNK_ROW = sql(
    "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
    "char_start, char_end, word_start, word_end, text_sha256, chunking) "
    "VALUES (:tenant, :document, :attempt, :chunk, :page, :char_start, :char_end, "
    ":word_start, :word_end, :sha256, :chunking)"
)


class NoEmbedModel(Exception):
    """The catalog has no usable embedding model (none, or more than one active). There is
    no fallback."""

    error_type = NO_EMBED_MODEL


class VectorsFailed(Exception):
    """The tenant's index refused a write, or did not answer. `error_type` is the service's
    own error name, never its message."""

    def __init__(self, error_type: str) -> None:
        super().__init__(error_type)
        self.error_type = error_type


@dataclass(frozen=True)
class Chunk:
    """One chunk of the attempt: where it lies, and its text's digest. Its text is not kept
    here: it has gone to the model and to the index."""

    number: int
    page: int
    char_start: int
    char_end: int
    word_start: int | None
    word_end: int | None
    sha256: str


def embed_model(deps: Deps) -> EmbedModel:
    """The platform's one embedding model and its price, from `pipeline.worker_embed_model()`
    for the task's own grant. No model ID is written anywhere in the worker."""
    with deps.engine.begin() as conn:
        row = conn.execute(
            sql("SELECT model_id, bedrock_model_id, price_in FROM pipeline.worker_embed_model()")
        ).one_or_none()
    if (
        row is None
        or not isinstance(row.bedrock_model_id, str)
        or not row.bedrock_model_id
        or row.price_in is None
    ):
        raise NoEmbedModel
    return EmbedModel(
        model_id=row.model_id,
        bedrock_model_id=row.bedrock_model_id,
        price_in=Decimal(row.price_in),
    )


@dataclass(frozen=True)
class EnvelopeType:
    """The document's envelope type as its tenant gave it (an admin, or the batch's choice at
    upload): the type's ID and version, the names of the required fields of its forms and the
    reasons it ignores (owner, 2026-12-22; the demo's document type before). The names are
    the tenant's wording: matched in code, never logged or put in an event."""

    type_id: Any
    version: int
    required: tuple[str, ...]
    ignore: tuple[str, ...]


def envelope_type(deps: Deps) -> EnvelopeType | None:
    """The bound document's active envelope type, from `pipeline.worker_envelope_type()`, or
    none. The worker reads none of the tables behind it."""
    with deps.engine.begin() as conn:
        row = conn.execute(
            sql(
                "SELECT envelope_type_id, version, required_fields, ignored_reasons "
                "FROM pipeline.worker_envelope_type()"
            )
        ).one_or_none()
    if row is None:
        return None
    return EnvelopeType(
        type_id=row.envelope_type_id,
        version=int(row.version),
        required=tuple(str(n) for n in row.required_fields or ()),
        ignore=tuple(str(r) for r in row.ignored_reasons or ()),
    )


def by_type(review: set[str], kind: EnvelopeType | None, stored: frozenset[str]) -> dict[str, Any]:
    """What an envelope type changes in the final status, in place on `review`, and what the
    step's event says of it: the type's ID and the version that was applied, the number of
    required fields missing (a reason of its own) and the reasons the type ignored
    (recorded, never sending the document to review). Nothing for a document with no type,
    so the event of such a document is as it was."""
    if kind is None:
        return {}
    absent = doctypes.missing(kind.required, stored)
    if absent:
        review.add(doctypes.REQUIRED_FIELD_MISSING)
    gone = doctypes.ignored(review, kind.ignore)
    review -= gone
    return {
        "envelope_type": str(kind.type_id),
        "envelope_type_version": kind.version,
        "required_fields": len(kind.required),
        "required_missing": len(absent),
        "ignored": sorted(gone),
    }


def digest(text: str) -> str:
    """A chunk's digest, as its `chunks` row holds it: the SHA-256 of its text in UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def final_status(review: set[str]) -> str:
    """`needs_review` if the attempt recorded any reason for review, else `ready`."""
    return NEEDS_REVIEW if review else READY


def _record(
    deps: Deps,
    doc: Document,
    model: EmbedModel,
    page: int,
    *,
    input_tokens: int,
    request_id: str | None,
    duration_ms: int,
) -> None:
    """The call returned: it was billed. Its usage row, before anything is made of the reply."""
    cost = embedding.cost(input_tokens, model)
    row = {
        "tenant": doc.tenant_id,
        "job": embedding.JOB,
        "service": embedding.SERVICE,
        "operation": embedding.OPERATION,
        "model": model.model_id,
        "version": model.bedrock_model_id,
        "step": STEP,
        "document": doc.document_id,
        "attempt": doc.attempt,
        "page": page,
        "tokens_in": input_tokens,
        "tokens_out": 0,
        "cost": cost,
        "request": request_id,
        "duration": duration_ms,
    }
    # Counted in the worker's own total, whether or not the row below can be written.
    billed_call(service=embedding.SERVICE, operation=embedding.OPERATION, step=STEP, cost=cost)
    try:
        with deps.engine.begin() as conn:
            conn.execute(ask.USAGE, row)
    except Exception:
        # The call was billed and its row was refused or could not be sent. The log line is
        # then the record: numbers, names and Bedrock's request ID, no content.
        log.error(
            ask.NOT_RECORDED,
            extra=doc.fields
            | {
                "service": embedding.SERVICE,
                "operation": embedding.OPERATION,
                "model_version": model.bedrock_model_id,
                "step": STEP,
                "attempt": doc.attempt,
                "page_no": page,
                "input_tokens": input_tokens,
                "output_tokens": 0,
                "cost": str(cost),
                "request_id": request_id,
            },
        )
        raise


def _embedded(
    deps: Deps, doc: Document, source: Source, model: EmbedModel, page: int, text: str
) -> tuple[tuple[float, ...], int]:
    """One chunk's vector, and the tokens it cost. Raises `CostCapReached` (nothing sent),
    or `EmbeddingFailed` (after recording the call, if it was billed)."""
    budget = source.budget
    worst = budget.reserve(
        worst_case(
            input_bytes=len(text.encode("utf-8")),
            max_output_tokens=0,
            price_in=model.price_in,
            price_out=Decimal(0),
        )
    )
    started = time.monotonic()
    try:
        got = deps.embedder.embed(
            model_id=model.bedrock_model_id, text=text, dimensions=deps.embed.dimensions
        )
    except EmbeddingFailed as failure:
        if failure.input_tokens:
            # A reply came, so the call was billed, whatever it said.
            budget.settle(worst, embedding.cost(failure.input_tokens, model))
            _record(
                deps,
                doc,
                model,
                page,
                input_tokens=failure.input_tokens,
                request_id=failure.request_id,
                duration_ms=elapsed_ms(started),
            )
        else:
            budget.release(worst)
        raise
    except BaseException:
        budget.release(worst)
        raise
    budget.settle(worst, embedding.cost(got.input_tokens, model))
    _record(
        deps,
        doc,
        model,
        page,
        input_tokens=got.input_tokens,
        request_id=got.request_id,
        duration_ms=elapsed_ms(started),
    )
    return got.vector, got.input_tokens


def _put(deps: Deps, entries: list[Mapping[str, Any]]) -> None:
    """Write a batch of vectors, with fresh credentials: the ones an earlier batch was
    written with may have run out."""
    storage = deps.storage()
    if storage.vectors is None:
        raise RuntimeError("the task's storage has no vector index")
    try:
        storage.vectors.put(entries)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", "")) or type(error).__name__
        raise VectorsFailed(code) from None
    except BotoCoreError as error:
        raise VectorsFailed(type(error).__name__) from None


def _is_current(deps: Deps, doc: Document) -> bool:
    with deps.engine.begin() as conn:
        return (
            conn.execute(
                sql(
                    "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                    "AND attempt = :attempt"
                ),
                {"id": doc.document_id, "attempt": doc.attempt},
            ).first()
            is not None
        )


def embed(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    if source.fields_version is None:
        # `extract` ran in an earlier task of this attempt: its fields version is not here,
        # and the worker can read no pointer back.
        raise NotInHand
    model = embed_model(deps)
    sizes = deps.embed.sizes
    if not _is_current(deps, doc):
        # "Process again" started a newer attempt meanwhile: this one writes nothing.
        log.warning("superseded before indexing; nothing written", extra=doc.fields)
        return NOT_ELIGIBLE
    # The key builder of the document's own storage context; the writes ask for fresh
    # credentials as they go.
    context = deps.storage().context

    chunks: list[Chunk] = []
    waiting: list[Mapping[str, Any]] = []
    pages_indexed = pages_unread = calls = tokens = 0
    for number in range(1, len(texts) + 1):
        page = texts.page(number)
        if page.unread:
            pages_unread += 1
            continue
        found = chunking.spans(page.text, sizes)
        if not found:
            continue
        pages_indexed += 1
        places = chunking.word_places(page.text, page.words) if page.words else None
        for span in found:
            text = page.text[span.start : span.end]
            try:
                vector, used = _embedded(deps, doc, source, model, number, text)
            except CostCapReached:
                # The cap has no room, and a document is never final with part of its text
                # unindexed (owner's decision 9). What was billed is recorded.
                return finish(
                    deps,
                    doc,
                    step=STEP,
                    status="failed",
                    outcome=FAILED,
                    code=ATTEMPT_COST_CAP,
                    level=logging.WARNING,
                )
            calls += 1
            tokens += used
            words = chunking.words_in(span, places)
            chunk = Chunk(
                number=len(chunks),
                page=number,
                char_start=span.start,
                char_end=span.end,
                word_start=None if words is None else words[0],
                word_end=None if words is None else words[1],
                sha256=digest(text),
            )
            chunks.append(chunk)
            waiting.append(
                {
                    "key": context.vector_key(doc.document_id, doc.attempt, chunk.number),
                    "data": {"float32": list(vector)},
                    "metadata": {
                        DOCUMENT: str(doc.document_id),
                        ATTEMPT: doc.attempt,
                        PAGE: number,
                        CHUNK: chunk.number,
                        TEXT: text,
                    },
                }
            )
            if len(waiting) >= VECTOR_BATCH:
                _put(deps, waiting)
                waiting = []
    if waiting:
        _put(deps, waiting)

    review = set(source.review)
    if pages_unread:
        review.add(PAGES_UNREAD)
    if not chunks:
        # Nothing was indexed: the document is never called `ready`.
        review.add(NO_TEXT)
    # The document's envelope type, if it has one (owner, 2026-12-22).
    typed = by_type(review, envelope_type(deps), source.field_names)
    status = final_status(review)
    detail = {
        "chunks": len(chunks),
        "pages": pages_indexed,
        "pages_unread": pages_unread,
        "model_calls": calls,
        "input_tokens": tokens,
        "chunking": sizes.version,
        # Every reason for review of the attempt, as codes: what made the status.
        "review": sorted(review),
        "final_status": status,
        **typed,
    }
    rows = [
        {
            "tenant": doc.tenant_id,
            "document": doc.document_id,
            "attempt": doc.attempt,
            "chunk": chunk.number,
            "page": chunk.page,
            "char_start": chunk.char_start,
            "char_end": chunk.char_end,
            "word_start": chunk.word_start,
            "word_end": chunk.word_end,
            "sha256": chunk.sha256,
            "chunking": sizes.version,
        }
        for chunk in chunks
    ]
    with deps.engine.begin() as conn:
        # The row is locked so that "Process again" cannot start a newer attempt under the
        # task's last write.
        mine = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt FOR UPDATE"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
        if mine is None:
            # Superseded while indexing. The vectors written have no `chunks` row, so no
            # search will ever count them.
            log.warning("superseded while indexing; no chunk recorded", extra=doc.fields)
            return NOT_ELIGIBLE
        if rows:
            conn.execute(CHUNK_ROW, rows)
        # The last content step moves the pointer and sets the final status together
        # (decision 7): this attempt's text, fields and index become the document's content
        # in the statement that calls it finished.
        moved = conn.execute(
            sql(
                "UPDATE assay.documents SET content_attempt = :attempt, "
                "text_version_id = :text, fields_version_id = :fields, status = :status, "
                "completed_at = now() "
                "WHERE id = :id AND status = 'processing' AND attempt = :attempt RETURNING id"
            ),
            {
                "id": doc.document_id,
                "attempt": doc.attempt,
                "text": source.text_version,
                "fields": source.fields_version,
                "status": status,
            },
        ).first()
        if moved is None:
            raise RuntimeError("the document is no longer this attempt's to write")
        event(conn, doc, STEP, CONTINUE, detail)
    numbers = {k: v for k, v in detail.items() if isinstance(v, int) and not isinstance(v, bool)}
    log.info("indexed", extra={**doc.fields, **numbers, "final_status": status})
    return CONTINUE
