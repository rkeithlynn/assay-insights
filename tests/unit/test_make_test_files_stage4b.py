"""The two test files of stage 4b (`scripts/make_test_files.py`), and what the pipeline makes
of each, with stand-ins for the models:

- `26-needs-review.pdf` must end Needs review whatever a model says: its second page has
  more text than is read of one page at once, the page is cut there, and that is a reason for
  review. It is decided in code, not by a model.
- `27-hundred-pages.pdf` (`--pages-100`): 100 typed pages, to time one run and see its cost.

What a panel should show for each is read here from the files themselves, as the pipeline's
own code reads them.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pypdfium2
import pytest

from assay_workers.worker import ask, chunking, split
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import EMBED, FakeEmbedder, FakeModels
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import page_texts, script  # noqa: F401
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start, text_object
from tests.unit.test_worker_stage3 import detail
from tests.unit.test_worker_stage4b import chunk_rows, status_of
from tests.unit.test_worker_step6 import deps_for

RUN = "20261201-000000-abcdef"


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


# --- 26: the file that must end Needs review ---------------------------------------------------


def test_the_needs_review_file_has_a_page_with_more_text_than_is_read_at_once(
    script: ModuleType,  # noqa: F811
) -> None:
    [body] = script.review_files(RUN).values()
    cover, fine = page_texts(body)
    assert "Vehicle Storage Agreement - Package 026" in cover and f"Test run: {RUN}" in cover
    assert len(cover) < 1000
    # The fine print: over the 20,000 characters the pipeline reads of one page.
    assert len(fine) > ask.MAX_PAGE_CHARS + 2000
    assert fine.count("\n") >= script.FINE_PRINT_LINES - 1
    # Ordinary words: the page's own text layer is good, so nothing of it goes to Textract.
    assert "The provider shall deliver the services described in schedule" in fine


def test_the_fine_print_is_on_the_page(script: ModuleType) -> None:  # noqa: F811
    """Every character of the fine print lies inside the page: the text a person sees is the
    text the pipeline reads."""
    [body] = script.review_files(None).values()
    document = pypdfium2.PdfDocument(body)
    try:
        page = document[1]
        width, height = page.get_size()
        textpage = page.get_textpage()
        count = textpage.count_chars()
        assert count > 20_000
        boxes = [textpage.get_charbox(index) for index in range(0, count, 97)]
    finally:
        document.close()
    for left, bottom, right, top in boxes:
        assert 0 <= left <= right <= width and 0 <= bottom <= top <= height


def test_no_rule_places_either_page_of_the_needs_review_file(
    script: ModuleType,  # noqa: F811
) -> None:
    [body] = script.review_files(RUN).values()
    for text in page_texts(body):
        assert split.title_of(split.heading_of(text)) is None
        assert split.marker_of(text) is None


def test_the_needs_review_file_is_the_same_without_a_run_and_new_with_one(
    script: ModuleType,  # noqa: F811
) -> None:
    assert script.review_files(None) == script.review_files(None)
    assert list(script.review_files(None)) == [script.REVIEW_NAME] == ["26-needs-review.pdf"]
    assert script.review_files(RUN) != script.review_files("20261201-000001-abcdef")


@requires_db
def test_the_needs_review_file_ends_needs_review_for_its_cut_page_and_is_still_indexed(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,  # noqa: F811
) -> None:
    """Through the worker task as it runs, with a stand-in model that finds nothing: the page
    is cut in code, so the reason does not depend on what a model answers."""
    [body] = script.review_files(RUN).values()
    doc_id, b, job = start(w, body)
    embedder = FakeEmbedder()
    models = FakeModels()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"

    # Both pages from their own text layer: no page went to Textract (the default stand-in
    # for it fails the test if it is asked).
    text = detail(w, doc_id, "text")
    assert (text["pages"], text["pages_native"], text["pages_ocr"]) == (2, 2, 0)
    # The reason for review, and the only one: a page had more text than is read at once.
    assert detail(w, doc_id, "extract")["review"] == ["page_text_truncated"]
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["final_status"]) == (["page_text_truncated"], "needs_review")
    assert status_of(w, doc_id)[0] == "needs_review"

    # What the model was shown of the long page stops at the limit; the index has all of it.
    shown = max(len(page) for call in models.calls for page in call.pages.values())
    assert shown <= ask.MAX_PAGE_CHARS
    pages = text_object(w, b, doc_id)["pages"]
    rows = chunk_rows(w, doc_id)
    fine = [r for r in rows if r[2] == 2]
    assert len(rows) == result["chunks"] == len(embedder.sent)
    assert len(fine) == len(chunking.spans(pages[1]["text"], EMBED.sizes)) >= 17
    # The last chunk reaches the end of the page: nothing of the fine print is left unindexed.
    assert fine[-1][4] == len(pages[1]["text"].rstrip())


# --- 27: the 100-page file -----------------------------------------------------------------------


def test_the_hundred_page_file_is_a_hundred_typed_pages_no_rule_places(
    script: ModuleType,  # noqa: F811
) -> None:
    [body] = script.hundred_pages(RUN).values()
    texts = page_texts(body)
    assert len(texts) == script.LONG_PAGES == 100
    assert "Master Services Agreement - Package 027" in texts[0]
    for number, text in enumerate(texts, start=1):
        # A full typed page (about 2,400 characters), far under what is read of one page at
        # once, and more than one chunk.
        assert 2000 < len(text) < 3200, (number, len(text))
        assert len(text) > 1600
        assert f"Section {number}" in text and f"Test run: {RUN}" in text
        assert split.title_of(split.heading_of(text)) is None
        assert split.marker_of(text) is None
    # No two pages are the same text.
    assert len(set(texts)) == 100
    assert list(script.hundred_pages(None)) == ["27-hundred-pages.pdf"]
    assert script.hundred_pages(None) == script.hundred_pages(None)


def test_the_hundred_page_file_is_written_only_when_asked_for(
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain, asked = tmp_path / "plain", tmp_path / "asked"
    monkeypatch.setattr(sys, "argv", ["make_test_files.py", "--out", str(plain)])
    assert script.main() == 0
    names = {path.name for path in plain.iterdir()}
    assert script.REVIEW_NAME in names and script.LONG_NAME not in names
    monkeypatch.setattr(sys, "argv", ["make_test_files.py", "--out", str(asked), "--pages-100"])
    assert script.main() == 0
    assert {path.name for path in asked.iterdir()} == names | {script.LONG_NAME}


@requires_db
def test_the_hundred_page_file_goes_through_the_whole_task_and_ends_ready(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,  # noqa: F811
) -> None:
    """With stand-ins for the models, so no cost and no timing: this holds that a long typed
    document passes every step, and counts the calls a real run would make."""
    [body] = script.hundred_pages(RUN).values()
    doc_id, b, job = start(w, body)
    embedder = FakeEmbedder()
    models = FakeModels()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models, embedder=embedder)
    assert worker_run.run(job, deps) == "continue"

    text = detail(w, doc_id, "text")
    assert (text["pages"], text["pages_native"], text["pages_ocr"]) == (100, 100, 0)
    # The split asks the model about every page, 40 pages a call.
    assert len(models.of("assign_pages_with_evidence")) == 3
    # One general form of 100 pages, read in windows of whole pages.
    windows = len(models.of("record_general_form"))
    assert 3 <= windows <= 5
    result = detail(w, doc_id, "embed")
    assert (result["pages"], result["pages_unread"], result["final_status"]) == (100, 0, "ready")
    assert status_of(w, doc_id)[0] == "ready"
    # Two chunks a page, one call to the embedding model each.
    assert (
        result["chunks"]
        == result["model_calls"]
        == len(embedder.sent)
        == len(chunk_rows(w, doc_id))
    )
    assert result["chunks"] == 200
    # Vectors go to the index a batch at a time.
    assert max(len(put) for put in w.storage.buckets.vector_puts) == 100
