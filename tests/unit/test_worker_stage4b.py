"""Step 10, embed and index (build step 6, second half, stage 4b), against a real PostgreSQL.

The worker task's last step, run as the task runs it (`worker_run.run`), signed in as
`app_worker` and bound to its grant, with stand-ins for the embedding model and the tenant's
vector index (`stage3.FakeEmbedder`, `step6.FakeVectors`). What these tests hold:

- only a page's source text is embedded, in chunks inside the page, and nothing else is sent;
- each chunk's vector goes into the tenant's index under the document's own key, with its
  text whole beside it, and a `chunks` row holds its place and its digest, and no text;
- the content pointer and the final status are set together, at the task's last write, and
  `extract` no longer moves the pointer;
- `ready`, or `needs_review` when a step recorded a reason for review or a page is unread,
  and never for a note;
- a document whose indexing fails is never final.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import logging
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from assay_tss import keys, naming
from assay_tss.models import StorageAccess
from assay_workers import progress, runtime, steps
from assay_workers.worker import chunking, embedding
from assay_workers.worker import embed as embed_step
from assay_workers.worker import run as worker_run
from assay_workers.worker.__main__ import embed_settings
from assay_workers.worker.budget import ATTEMPT_COST_CAP, Budget, CostCapReached, worst_case
from assay_workers.worker.chunking import Sizes
from assay_workers.worker.context import EmbedSettings
from assay_workers.worker.embedding import EmbeddingFailed, EmbedModel
from assay_workers.worker.ocr import PageRefused
from assay_workers.worker.pagetext import NotInHand
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import FakeOcr, ocr_page
from tests.unit.stage3 import (
    EMBED,
    EXTRACT,
    FakeEmbedder,
    FakeModels,
    prose,
    reads_the_package,
)
from tests.unit.step6 import (
    PREFIX,
    TEST_DIMENSIONS,
    TEST_EMBED_MODEL,
    TEST_EMBED_MODEL_ID,
    Db,
    FakeQueue,
    FakeStorage,
    context,
    minimal_pdf,
)
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import (
    every_stored_value,
    make,
    page_rows,
    start,
    text_object,
    unique,
)
from tests.unit.test_worker_stage3 import again, detail, package, pdf, pointer
from tests.unit.test_worker_step6 import deps_for, events, step

pytestmark = requires_db

MARKER = "NUMBATLANTERN"


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def chunk_rows(w: World, doc_id: uuid.UUID, attempt: int | None = None) -> list[tuple[Any, ...]]:
    rows = w.db.rows(
        "SELECT attempt, chunk_no, page_no, char_start, char_end, word_start, word_end, "
        "text_sha256, chunking FROM assay.chunks WHERE document_id = %s "
        "ORDER BY attempt, chunk_no",
        doc_id,
    )
    return [r for r in rows if attempt is None or r[0] == attempt]


def vectors_of(w: World, tenant: uuid.UUID, doc_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """What the task put into the tenant's index for this document, by key."""
    where = (naming.vector_bucket_name(PREFIX, tenant), naming.VECTOR_INDEX)
    return {
        key: entry
        for (bucket, index, key), entry in w.storage.buckets.vectors.items()
        if (bucket, index) == where and key.startswith(f"{doc_id}/")
    }


def embed_rows(w: World, doc_id: uuid.UUID) -> list[tuple[Any, ...]]:
    """The document's usage rows for the embedding model, by page and time."""
    return w.db.rows(
        "SELECT step, page_no, model_id, model_version, operation, job, attempt, input_tokens, "
        "output_tokens, cost, units, unit, request_id FROM assay.ai_usage "
        "WHERE document_id = %s AND service = 'bedrock' AND job = 'embed' ORDER BY page_no, at",
        doc_id,
    )


def status_of(w: World, doc_id: uuid.UUID) -> tuple[Any, ...]:
    row = w.db.row(
        "SELECT status, error_code, completed_at IS NOT NULL FROM assay.documents WHERE id = %s",
        doc_id,
    )
    assert row is not None
    return row


def long_page(words: int = 700) -> list[str]:
    """One page of well over a chunk's most characters, in lines, with a marker in it."""
    # A line of this run's own: two tests' pages are never the same file (a duplicate).
    lines = ["Vehicle Storage Terms", f"Reference {MARKER}", f"Test run: {unique()}"]
    for number in range(words // 10):
        lines.append(" ".join(f"clause{number:02d}word{n}" for n in range(10)) + ".")
    return lines


# --- The package, from upload to ready -----------------------------------------------------------


def test_the_package_is_indexed_and_ends_ready(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    embedder = FakeEmbedder()
    deps = deps_for(
        w, job, b.tenant_id, tmp_path, engines, models=reads_the_package(), embedder=embedder
    )
    assert worker_run.run(job, deps) == "continue"

    # The task's steps, in order, and the last one's result is the last event.
    assert progress.WORKER_STEPS[-1] == "embed"
    assert events(w, doc_id)[-2:] == [("embed", "running"), ("embed", "continue")]
    # Final, at the task's last write: no later step has to say so.
    assert status_of(w, doc_id) == ("ready", None, True)

    pages = text_object(w, b, doc_id)["pages"]
    assert len(pages) == 3
    # Three short pages: one chunk each, the whole page without the spacing at its ends.
    rows = chunk_rows(w, doc_id)
    assert [(r[0], r[1], r[2]) for r in rows] == [(1, 0, 1), (1, 1, 2), (1, 2, 3)]
    for row, page in zip(rows, pages, strict=True):
        _attempt, _number, _page, start_at, end_at, word_start, word_end, digest, version = row
        text = page["text"][start_at:end_at]
        assert text == page["text"].strip()
        assert digest == hashlib.sha256(text.encode("utf-8")).hexdigest()
        # Every word of the page begins inside its one chunk.
        assert (word_start, word_end) == (0, len(page["words"]) - 1)
        assert version == EMBED.sizes.version == 1

    # What went to the embedding model: each chunk's text, the catalog's model, the size of
    # the index. Nothing else.
    assert embedder.sent == [
        {
            "model_id": TEST_EMBED_MODEL_ID,
            "text": page["text"].strip(),
            "dimensions": TEST_DIMENSIONS,
        }
        for page in pages
    ]

    # The tenant's index: one vector a chunk, under the document's own key, with the chunk's
    # text whole beside it.
    vectors = vectors_of(w, b.tenant_id, doc_id)
    assert list(vectors) == [keys.vector_key(doc_id, 1, n) for n in range(3)]
    for number, page in enumerate(pages):
        entry = vectors[keys.vector_key(doc_id, 1, number)]
        assert entry["data"] == {"float32": [0.5] * TEST_DIMENSIONS}
        assert entry["metadata"] == {
            "document_id": str(doc_id),
            "attempt": 1,
            "page": number + 1,
            "chunk": number,
            "text": page["text"].strip(),
        }
    # One call for them all, and only this tenant's index was written to.
    assert w.storage.buckets.vector_puts == [list(vectors)]
    assert len(w.storage.buckets.vectors) == 3

    # A usage row for each call, at once: the embedding model, job and step `embed`, the
    # chunk's page, tokens in and none out, and the cost at the catalog's price, rounded up.
    usage = embed_rows(w, doc_id)
    assert [(r[0], r[1], r[2], r[3], r[4], r[5], r[6]) for r in usage] == [
        ("embed", page, TEST_EMBED_MODEL, TEST_EMBED_MODEL_ID, "InvokeModel", "embed", 1)
        for page in (1, 2, 3)
    ]
    for row, call in zip(usage, embedder.sent, strict=True):
        tokens = max(1, len(call["text"].encode()) // 4)
        assert (row[7], row[8]) == (tokens, 0)
        assert row[9] == Decimal("0.000001") * -(-tokens * 2 // 100)  # 0.02 a million, up
        assert row[9] > 0 and (row[10], row[11]) == (None, None)
    assert [r[12] for r in usage] == [f"embed-request-{n}" for n in (1, 2, 3)]

    # The step's result: numbers, the chunking's version, and no reason for review.
    result = detail(w, doc_id, "embed")
    assert result == {
        "chunks": 3,
        "pages": 3,
        "pages_unread": 0,
        "model_calls": 3,
        "input_tokens": sum(r[7] for r in usage),
        "chunking": 1,
        "review": [],
        "final_status": "ready",
    }

    # The pointer was moved in that same write: this attempt, its text and its fields.
    text_version = detail(w, doc_id, "text")["version_id"]
    fields_version = detail(w, doc_id, "extract")["version_id"]
    assert pointer(w, doc_id) == (1, text_version, fields_version)
    # `search_tsv` stays empty (owner's decision 4): page text is in no database column.
    assert all(row[6] is None for row in page_rows(w, doc_id))


def test_the_embed_step_is_a_worker_step_a_failure_can_name() -> None:
    assert progress.WORKER_STEPS == ("inspect", "text", "split", "signers", "extract", "embed")
    assert list(worker_run.STEPS) == list(progress.WORKER_STEPS)
    assert "embed" in steps.PIPELINE_STEPS
    assert steps.failure_code("embed") == "embed_failed"


# --- What is embedded, and what is not -----------------------------------------------------------


def test_only_source_text_is_embedded_and_no_chunk_text_reaches_the_database_or_a_log(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """A scanned page that kept its text layer: what Textract read is the page's text, and the
    text layer beside it is never embedded. A marker in each shows which went where."""
    body = make.mixed("Package M", "Ray Testperson", "TEST-M", unique())
    doc_id, b, job = start(w, body)
    ocr = FakeOcr(default=lambda: ocr_page(f"READ BY TEXTRACT {MARKER} 250000.00"))
    embedder = FakeEmbedder()
    caplog.set_level(logging.DEBUG)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=ocr, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"

    pages = text_object(w, b, doc_id)["pages"]
    sources = [page["text"] for page in pages]
    layers = [page["text_layer"]["text"] for page in pages if "text_layer" in page]
    assert layers, "the mixed file has a scanned page that kept its text layer"
    # Every text sent is a piece of one page's source text.
    assert embedder.texts
    for sent in embedder.texts:
        assert any(sent in source for source in sources)
    # What Textract read was embedded; the text layer kept beside it was not.
    assert any(MARKER in sent for sent in embedder.texts)
    for layer in layers:
        assert layer.strip() not in embedder.texts
    # A request is a model, a text and a size: nothing names the tenant, the document, the
    # file or a key.
    for call in embedder.sent:
        assert set(call) == {"model_id", "text", "dimensions"}
        for secret in (str(b.tenant_id), str(doc_id), b.bucket, "originals/", ".pdf"):
            assert secret not in call["text"]

    # The chunk's text is in the tenant's index, and in no database row and no log line.
    assert any(
        MARKER in entry["metadata"]["text"] for entry in vectors_of(w, b.tenant_id, doc_id).values()
    )
    assert MARKER not in every_stored_value(w)
    assert MARKER not in caplog.text
    for record in caplog.records:
        assert MARKER not in str(record.__dict__)


def test_a_long_page_is_cut_into_overlapping_chunks_inside_the_page(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf([long_page(), ["Notes for the file", "A second page."]]))
    embedder = FakeEmbedder()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"

    pages = text_object(w, b, doc_id)["pages"]
    first = pages[0]["text"]
    assert len(first) > 2 * EMBED.sizes.most
    rows = chunk_rows(w, doc_id)
    on_first = [r for r in rows if r[2] == 1]
    assert len(on_first) >= 3 and [r[2] for r in rows if r not in on_first] == [2]
    # Numbered from 0 through the document, in page order.
    assert [r[1] for r in rows] == list(range(len(rows)))
    # Exactly what the chunking rules give for the page's text.
    assert [(r[3], r[4]) for r in on_first] == [
        (span.start, span.end) for span in chunking.spans(first, EMBED.sizes)
    ]
    vectors = vectors_of(w, b.tenant_id, doc_id)
    for before, after in itertools.pairwise(on_first):
        assert after[3] < before[4]  # the next begins before the last one ended
    for row in rows:
        text = pages[row[2] - 1]["text"][row[3] : row[4]]
        assert 0 < len(text) <= EMBED.sizes.most
        # The row's digest is the digest of the text beside the vector: what step 7 checks.
        stored = vectors[keys.vector_key(doc_id, 1, row[1])]["metadata"]["text"]
        assert stored == text
        assert row[7] == hashlib.sha256(stored.encode("utf-8")).hexdigest()
        # A chunk never crosses a page: its page is the one its text is a piece of.
        assert vectors[keys.vector_key(doc_id, 1, row[1])]["metadata"]["page"] == row[2]
    # The words of a chunk are the page's own, by their position in its word list.
    words = [word[4] for word in pages[0]["words"]]
    for row in on_first:
        assert row[5] is not None and row[6] is not None and row[5] <= row[6]
        assert words[row[5]] == first[row[3] :].split()[0]
    assert embedder.texts == [pages[r[2] - 1]["text"][r[3] : r[4]] for r in rows]


def test_a_page_with_no_text_has_no_chunk_and_the_document_is_still_ready(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf([["Notes for the file", f"One page of text. {unique()}"], []]))
    embedder = FakeEmbedder()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"
    assert [r[2] for r in chunk_rows(w, doc_id)] == [1]
    result = detail(w, doc_id, "embed")
    assert (result["chunks"], result["pages"], result["pages_unread"]) == (1, 1, 0)
    assert status_of(w, doc_id)[0] == "ready"


def test_vectors_are_written_a_batch_at_a_time(
    w: World, tmp_path: Path, engines: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embed_step, "VECTOR_BATCH", 2)
    doc_id, b, job = start(w, pdf([long_page(400)]))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)
    assert worker_run.run(job, deps) == "continue"
    count = len(chunk_rows(w, doc_id))
    assert count >= 3
    puts = w.storage.buckets.vector_puts
    assert [len(put) for put in puts] == [2] * (count // 2) + [1] * (count % 2)
    assert [key for put in puts for key in put] == [
        keys.vector_key(doc_id, 1, n) for n in range(count)
    ]


# --- The final status ----------------------------------------------------------------------------


def test_a_reason_for_review_makes_the_document_needs_review_and_it_is_still_indexed(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """A form whose answer was not usable, twice: `validation_failed`, a reason for review."""
    doc_id, b, job = start(w, pdf(package("Uma Testperson", "TEST-R")))
    models = reads_the_package(record_loan_application=lambda call: prose())
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"

    assert detail(w, doc_id, "extract")["review"] == ["validation_failed"]
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["final_status"]) == (["validation_failed"], "needs_review")
    assert status_of(w, doc_id) == ("needs_review", None, True)
    # Indexed like any other (decision 7 of the second-half plan), and its content is its own.
    assert len(chunk_rows(w, doc_id)) == 3 == len(vectors_of(w, b.tenant_id, doc_id))
    assert pointer(w, doc_id)[0] == 1


def test_the_reasons_of_every_step_decide_together(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """An audit trail from which nothing was read (the signers step's two reasons) and a form
    that could not be read (the extract step's): the last step's list has all three."""
    doc_id, b, job = start(w, pdf(package("Val Testperson", "TEST-S")))
    models = reads_the_package(
        record_signing=lambda call: {"envelope_id": "", "signers": [], "events": []},
        record_paystub=lambda call: prose(),
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert detail(w, doc_id, "signers")["review"] == ["no_signer_read", "no_signing_event_read"]
    assert detail(w, doc_id, "extract")["review"] == ["validation_failed"]
    assert detail(w, doc_id, "embed")["review"] == [
        "no_signer_read",
        "no_signing_event_read",
        "validation_failed",
    ]
    assert status_of(w, doc_id)[0] == "needs_review"


def test_a_note_never_makes_a_document_needs_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """A general form from which nothing was extracted is a note (`empty_form`), and so is a
    low confidence: the document is `ready` (owner, 2026-11-30)."""
    doc_id, b, job = start(
        w, pdf([["Terms and conditions", f"Nothing here is a value. {unique()}"]])
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=FakeModels())
    assert worker_run.run(job, deps) == "continue"
    extracted = detail(w, doc_id, "extract")
    assert extracted["notes"] == ["empty_form"] and extracted["review"] == []
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["final_status"]) == ([], "ready")
    assert status_of(w, doc_id)[0] == "ready"


def test_a_page_textract_would_not_read_makes_the_document_needs_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    body = make.scanned("Package U", "Ann Testperson", "TEST-U", unique())
    doc_id, b, job = start(w, body)
    ocr = FakeOcr(
        answers=[ocr_page("ONE"), PageRefused("UnsupportedDocumentException"), ocr_page("THREE")]
    )
    embedder = FakeEmbedder()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=ocr, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert (result["pages"], result["pages_unread"], result["chunks"]) == (2, 1, 2)
    assert "pages_unread" in result["review"] and result["final_status"] == "needs_review"
    assert status_of(w, doc_id)[0] == "needs_review"
    # The unread page has no text, so nothing of it was embedded. (Which page Textract
    # refused depends on the order two calls in flight were answered in.)
    unread = [p["page"] for p in text_object(w, b, doc_id)["pages"] if "problem" in p]
    assert len(unread) == 1
    assert sorted(embedder.texts) == ["ONE", "THREE"]
    assert [r[2] for r in chunk_rows(w, doc_id)] == [n for n in (1, 2, 3) if n not in unread]
    assert result["review"] == ["pages_unread"]


def test_a_document_with_no_text_at_all_ends_needs_review_with_a_reason_of_its_own(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """`ready` must mean search can find the document (owner, 2026-12-01). Two blank pages:
    nothing to embed, no chunk, no vector, so the document needs review, for `no_text` alone.
    Its content is still this attempt's."""
    doc_id, b, job = start(w, minimal_pdf(text=f"blank-{unique()}"))
    embedder = FakeEmbedder()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"

    assert [page["text"] for page in text_object(w, b, doc_id)["pages"]] == ["", ""]
    assert embedder.sent == [] and embed_rows(w, doc_id) == []
    assert chunk_rows(w, doc_id) == [] and vectors_of(w, b.tenant_id, doc_id) == {}
    result = detail(w, doc_id, "embed")
    assert (result["chunks"], result["pages"], result["pages_unread"]) == (0, 0, 0)
    assert (result["review"], result["final_status"]) == (["no_text"], "needs_review")
    assert status_of(w, doc_id) == ("needs_review", None, True)
    assert pointer(w, doc_id)[0] == 1
    assert embed_step.NO_TEXT == "no_text"


def test_a_document_whose_only_text_is_on_a_page_nobody_could_read_has_both_reasons(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """Every page refused by Textract: no page was read, and no text was found."""
    body = make.scanned("Package N", "Ann Testperson", "TEST-N", unique())
    doc_id, b, job = start(w, body)
    ocr = FakeOcr(answers=[PageRefused("UnsupportedDocumentException") for _ in range(3)])
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=ocr)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert (result["chunks"], result["pages_unread"]) == (0, 3)
    assert result["review"] == ["no_text", "pages_unread"]
    assert status_of(w, doc_id)[0] == "needs_review"


def test_a_failure_after_the_final_status_is_logged_as_that_and_changes_nothing(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The task gave the document its final status, and then something failed (the task's own
    ending, the time limit). The document did not fail: nothing of it changes, and the log does
    not say "document failed" (owner, 2026-12-01). It is still an ERROR line, with its own
    words."""
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}
    before = (status_of(w, doc_id), events(w, doc_id))
    assert before[0] == ("ready", None, True)

    caplog.set_level(logging.INFO)
    caplog.clear()
    answer = step(
        w, "failed", b.tenant_id, doc_id, failed_step="worker", error_type="States.Timeout"
    )
    assert answer == {"outcome": "stopped"}
    assert (status_of(w, doc_id), events(w, doc_id)) == before
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == [steps.ALREADY_FINAL]
    assert steps.ALREADY_FINAL == (
        "a step failed after the document was already final; the document is not changed"
    )
    assert errors[0].__dict__["status"] == "ready"
    assert errors[0].__dict__["error_type"] == "States.Timeout"
    assert "document failed" not in caplog.text


def test_the_final_status_is_made_from_reasons_alone() -> None:
    assert embed_step.final_status(set()) == "ready"
    assert embed_step.final_status({"validation_failed"}) == "needs_review"
    assert embed_step.final_status({"pages_unread"}) == "needs_review"


# --- The pointer, and "Process again" ------------------------------------------------------------


def test_extract_no_longer_moves_the_pointer_and_a_failed_index_leaves_the_document_unfinished(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """Bedrock refuses the second chunk. The step fails by the error's own name; the first
    call, which was billed, is recorded; and the document is not final: no `chunks` row, no
    pointer, though `extract` passed and its fields object is there."""
    doc_id, b, job = start(w, pdf(package()))
    embedder = FakeEmbedder(fail_at=2, failure=EmbeddingFailed("ThrottlingException"))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, embedder=embedder)
    with pytest.raises(EmbeddingFailed) as failure:
        worker_run.run(job, deps)
    assert worker_run.error_name(failure.value) == "ThrottlingException"

    assert events(w, doc_id)[-3:] == [
        ("extract", "continue"),
        ("embed", "running"),
        ("embed", "error"),
    ]
    assert [r[1] for r in embed_rows(w, doc_id)] == [1]  # the call that returned, recorded
    assert chunk_rows(w, doc_id) == []
    assert pointer(w, doc_id) == (None, None, None)
    assert status_of(w, doc_id) == ("processing", None, False)
    # The state machine's catch names the step: the document is `failed`, never final with
    # part of its text unindexed (owner's decision 9).
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}
    assert step(w, "failed", b.tenant_id, doc_id, failed_step="worker") == {
        "outcome": "failed",
        "error": "embed_failed",
    }
    assert status_of(w, doc_id) == ("failed", "embed_failed", True)
    recorded = w.db.row(
        "SELECT detail FROM assay.document_events WHERE document_id = %s AND step = 'failed'",
        doc_id,
    )
    assert recorded == ({"error": "embed_failed", "error_type": "ThrottlingException"},)


def test_a_reply_that_is_no_embedding_is_billed_recorded_and_fails_the_step(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    bad = EmbeddingFailed("UnexpectedEmbedding", input_tokens=55, request_id="odd-reply")
    deps = deps_for(
        w, job, b.tenant_id, tmp_path, engines, embedder=FakeEmbedder(fail_at=1, failure=bad)
    )
    with pytest.raises(EmbeddingFailed):
        worker_run.run(job, deps)
    usage = embed_rows(w, doc_id)
    assert [(r[1], r[7], r[12]) for r in usage] == [(1, 55, "odd-reply")]
    assert usage[0][9] == Decimal("0.000002")  # 55 tokens at 0.02 a million, rounded up
    assert chunk_rows(w, doc_id) == [] and vectors_of(w, b.tenant_id, doc_id) == {}
    assert status_of(w, doc_id)[0] == "processing"


def test_process_again_indexes_the_new_attempt_and_keeps_the_first_ones_vectors(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    assert status_of(w, doc_id)[0] == "ready"
    first = pointer(w, doc_id)
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    second = again(w, b, doc_id, 2)
    work = tmp_path / "again"
    work.mkdir()
    deps = deps_for(w, second, b.tenant_id, work, engines, models=reads_the_package())
    assert worker_run.run(second, deps) == "continue"

    assert status_of(w, doc_id)[0] == "ready"
    # The pointer is the second attempt's: its text (reused, so the same version) and its own
    # fields object.
    moved = pointer(w, doc_id)
    assert moved[0] == 2 and moved[1] == first[1] and moved[2] != first[2]
    # Nothing was deleted or overwritten (owner's decision 8): each attempt has its own rows
    # and its own keys.
    assert [(r[0], r[1]) for r in chunk_rows(w, doc_id)] == [
        (1, 0),
        (1, 1),
        (1, 2),
        (2, 0),
        (2, 1),
        (2, 2),
    ]
    assert list(vectors_of(w, b.tenant_id, doc_id)) == [
        keys.vector_key(doc_id, attempt, n) for attempt in (1, 2) for n in range(3)
    ]
    assert detail(w, doc_id, "embed", attempt=2)["chunks"] == 3


def test_an_attempt_superseded_while_it_indexes_records_no_chunk(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """ "Process again" starts a newer attempt just as the first one writes its vectors. The
    first writes no `chunks` row and moves nothing; its vectors have no row, so no search may
    count them."""
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)

    class Superseding:
        def __init__(self, real: Any) -> None:
            self._real = real

        def put(self, entries: Any) -> None:
            self._real.put(entries)
            w.db.execute("UPDATE assay.documents SET attempt = 2 WHERE id = %s", doc_id)

    def storage() -> Any:
        real = w.storage.worker(b.tenant_id, doc_id)
        return dataclasses.replace(real, vectors=Superseding(real.vectors))

    deps = dataclasses.replace(deps, storage=storage)
    assert worker_run.run(job, deps) == "not_eligible"
    # The vectors were written, and nothing says so: no row, no pointer, no status.
    assert len(vectors_of(w, b.tenant_id, doc_id)) == 3
    assert chunk_rows(w, doc_id) == []
    assert pointer(w, doc_id) == (None, None, None)
    assert status_of(w, doc_id)[0] == "processing"
    assert events(w, doc_id)[-1] == ("embed", "running")


def test_a_task_without_the_fields_version_in_hand_fails_by_name(
    w: World, tmp_path: Path, engines: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker can read no pointer back: if `extract` ran in another task of the attempt,
    its fields version is not here, and the step fails by the name the others use."""
    doc_id, b, job = start(w, pdf(package()))
    real = worker_run.STEPS["extract"]

    def forgetful(document: Any, deps: Any, source: Any) -> str:
        outcome = real(document, deps, source)
        source.fields_version = None
        return outcome

    monkeypatch.setitem(worker_run.STEPS, "extract", forgetful)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)
    with pytest.raises(NotInHand) as failure:
        worker_run.run(job, deps)
    assert worker_run.error_name(failure.value) == "TextNotInHand"
    assert chunk_rows(w, doc_id) == [] and status_of(w, doc_id)[0] == "processing"


# --- What stops a document at this step ----------------------------------------------------------


def test_the_cap_reached_while_indexing_fails_the_document_and_nothing_is_final(
    w: World, tmp_path: Path, engines: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A document is never final with part of its text unindexed (owner's decision 9). From
    the embed step on, the attempt's budget here has room for one more call and no second:
    the first chunk is embedded, billed and recorded; the second is not sent."""
    doc_id, b, job = start(w, pdf([long_page(400)]))
    embedder = FakeEmbedder()
    real = worker_run.STEPS["extract"]

    class RoomForOne(Budget):
        reserved = 0

        def reserve(self, worst: Decimal) -> Decimal:
            if self.reserved:
                raise CostCapReached
            self.reserved += 1
            return super().reserve(worst)

    def then_a_tight_budget(document: Any, deps: Any, source: Any) -> str:
        outcome = real(document, deps, source)
        source._budget = RoomForOne(EXTRACT.cost_cap)
        return outcome

    monkeypatch.setitem(worker_run.STEPS, "extract", then_a_tight_budget)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, embedder=embedder)
    assert worker_run.run(job, deps) == "failed"
    assert status_of(w, doc_id) == ("failed", ATTEMPT_COST_CAP, True)
    assert events(w, doc_id)[-1] == ("embed", "failed")
    # The call that was sent was billed and is recorded; the next was never sent.
    assert len(embedder.sent) == 1 == len(embed_rows(w, doc_id))
    # Nothing of the attempt is the document's content: no row, no vector, no pointer.
    assert chunk_rows(w, doc_id) == []
    assert vectors_of(w, b.tenant_id, doc_id) == {}
    assert pointer(w, doc_id) == (None, None, None)


def test_an_embedding_calls_reservation_is_never_below_what_it_is_billed() -> None:
    """The worst case reserved for a chunk: every byte of its text a token, at the catalog's
    price. A model never counts more tokens than the text has bytes, so no call can be billed
    more than was reserved for it, whatever the text."""
    model = EmbedModel(model_id=TEST_EMBED_MODEL, bedrock_model_id="x", price_in=Decimal("0.02"))
    for text in ("a", "word " * 300, "\u00e9" * 1600, "\U0001f600" * 1600, "x" * 1600):
        size = len(text.encode("utf-8"))
        reserved = worst_case(
            input_bytes=size, max_output_tokens=0, price_in=model.price_in, price_out=Decimal(0)
        )
        for tokens in (1, size // 4, size):
            assert embedding.cost(tokens, model) <= reserved


def test_no_embedding_model_in_the_catalog_fails_the_step_by_name(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)
    w.db.execute("UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", TEST_EMBED_MODEL)
    try:
        with pytest.raises(embed_step.NoEmbedModel) as failure:
            worker_run.run(job, deps)
    finally:
        w.db.execute("UPDATE assay.ai_models SET status = 'active' WHERE id = %s", TEST_EMBED_MODEL)
    assert worker_run.error_name(failure.value) == "NoEmbedModel"
    assert status_of(w, doc_id)[0] == "processing" and chunk_rows(w, doc_id) == []


def test_an_index_that_refuses_a_vector_fails_the_step_by_the_services_own_name(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)

    class Refusing:
        def put(self, entries: Any) -> None:
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": MARKER}}, "PutVectors"
            )

    def storage() -> Any:
        real = w.storage.worker(b.tenant_id, doc_id)
        return dataclasses.replace(real, vectors=Refusing())

    deps = dataclasses.replace(deps, storage=storage)
    with pytest.raises(embed_step.VectorsFailed) as failure:
        worker_run.run(job, deps)
    # The error's name, never its message.
    assert worker_run.error_name(failure.value) == "AccessDeniedException"
    assert MARKER not in str(failure.value)
    assert chunk_rows(w, doc_id) == [] and status_of(w, doc_id)[0] == "processing"
    # The calls were made and billed before the write was refused: each is recorded.
    assert len(embed_rows(w, doc_id)) == 3


# --- Settings, and the vector index's client -----------------------------------------------------


def test_the_embed_steps_settings_come_from_the_task_definition() -> None:
    env = {
        "CHUNK_TARGET_CHARS": "1200",
        "CHUNK_MAX_CHARS": "1600",
        "CHUNK_OVERLAP_CHARS": "200",
        "CHUNKING_VERSION": "1",
        "VECTOR_DIMENSIONS": "1024",
    }
    assert embed_settings(env) == EmbedSettings(
        sizes=Sizes(target=1200, most=1600, overlap=200, version=1), dimensions=1024
    )
    # There is no default: a task without one of them does not run.
    for name in env:
        with pytest.raises(KeyError):
            embed_settings({k: v for k, v in env.items() if k != name})
    with pytest.raises(ValueError, match="chunk sizes"):
        embed_settings(env | {"CHUNK_OVERLAP_CHARS": "1200"})
    with pytest.raises(ValueError, match="not a size"):
        embed_settings(env | {"VECTOR_DIMENSIONS": "0"})


def test_no_chunk_size_is_written_in_the_steps_code() -> None:
    """The three sizes are stack config (owner's decision 2). The step's modules hold the
    rules and the most a chunk may ever be, never the stack's own numbers."""
    root = Path(__file__).resolve().parents[2] / "workers/assay_workers/worker"
    for name in ("chunking.py", "embed.py", "context.py", "__main__.py", "embedding.py"):
        source = (root / name).read_text(encoding="utf-8")
        for size in ("1200", "1_200", "1600", "1_600"):
            assert size not in source, f"{name}: {size}"


def test_only_a_worker_context_writes_vectors_and_only_by_put() -> None:
    tenant = uuid.uuid4()
    with pytest.raises(ValueError, match="only the worker task writes vectors"):
        runtime.S3Vectors(context(tenant, StorageAccess.PIPELINE))
    ctx = context(tenant, StorageAccess.WORKER)
    vectors = runtime.S3Vectors(ctx)
    calls: list[dict[str, Any]] = []

    class Client:
        def put_vectors(self, **arguments: Any) -> dict[str, Any]:
            calls.append(arguments)
            return {}

    vectors._client = Client()
    vectors.put([{"key": "k", "data": {"float32": [1.0]}, "metadata": {"text": "t"}}])
    assert calls == [
        {
            "vectorBucketName": ctx.vector_bucket,
            "indexName": ctx.vector_index,
            "vectors": [{"key": "k", "data": {"float32": [1.0]}, "metadata": {"text": "t"}}],
        }
    ]
    # The interface the task is given has one method: there is nothing to read, query, list
    # or delete with.
    public = [name for name in dir(runtime.S3Vectors) if not name.startswith("_")]
    assert public == ["put"]
