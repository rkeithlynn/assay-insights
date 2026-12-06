"""Text reuse and the rules that choose OCR pages (owner, 2026-12-01).

"Process again" reuses the text an earlier attempt stored. Since a form field that draws
nothing no longer sends its page to Textract, a document processed before that change would
have kept its OCR page for ever: the reuse asked whether the stored text was this PDF's, at
today's threshold, and nothing about the rules that chose which pages went to Textract.

Now the text object records the version of those rules (`quality.OCR_RULES_VERSION`), and
text read under older rules is not reused: "Process again" reads the text afresh, once.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from assay_tss import keys
from assay_workers.worker import quality
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import FakeOcr, InProcessPages, NoOcr
from tests.unit.stage3 import FakeModels
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import make, page_rows, start, text_event, text_object, unique
from tests.unit.test_worker_stage3 import (  # noqa: F401
    NeverRead,
    again,
    engines,
    package,
    pdf,
    pointer,
    textract_rows,
    uploads_of,
    w,
)
from tests.unit.test_worker_step6 import deps_for, step

pytestmark = requires_db


def test_the_rules_have_a_version_and_this_is_the_fourth() -> None:
    """1: any form field sent its page to Textract. 2: one that draws nothing does not.
    3 (owner, 2026-12-03 and 2026-12-04): which pages go to Textract is as under 2; the
    pieces of a page's text that were drawn out of place are put where they are printed, so
    stored text that is wholly in the order it was drawn is not reused. 4 (owner,
    2026-12-04): pieces drawn side by side go to their place together, so stored text in
    which a word of the page's own text parts such a piece is not reused. Whoever changes
    what sends a page to Textract, or the order a page's text is written in, raises it, and
    changes this test."""
    assert quality.OCR_RULES_VERSION == 4


def test_a_text_object_records_the_rules_it_was_read_under(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    assert text_object(w, b, doc_id)["ocr_rules"] == quality.OCR_RULES_VERSION


def stored_text(w: World, b: Any, doc_id: Any) -> Any:  # noqa: F811
    [stored] = w.storage.buckets.objects[(b.bucket, keys.text_key(doc_id))]
    return stored


@pytest.mark.parametrize(
    "older",
    [
        "names no rules",  # every object written before this change
        "the rules before",
        "rules that are not a number",
        "true is not a version",
    ],
)
def test_text_read_under_older_rules_is_read_afresh_once_and_then_reused(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    older: str,
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    first = pointer(w, doc_id)
    text_key = keys.text_key(doc_id)
    stored = stored_text(w, b, doc_id)
    value = json.loads(stored.body)
    if older == "names no rules":
        del value["ocr_rules"]
    elif older == "the rules before":
        value["ocr_rules"] = quality.OCR_RULES_VERSION - 1
    elif older == "rules that are not a number":
        value["ocr_rules"] = str(quality.OCR_RULES_VERSION)
    else:
        value["ocr_rules"] = True
    stored.body = json.dumps(value).encode()
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    # "Process again": the text is read afresh, and a new version is written.
    second_job = again(w, b, doc_id, 2)
    pages = InProcessPages()
    deps = deps_for(w, second_job, b.tenant_id, tmp_path, engines, pages=pages)
    assert worker_run.run(second_job, deps) == "continue"
    assert pages.text_calls == [(1, 3)]
    assert uploads_of(w, b, text_key) == 2
    assert "reused" not in text_event(w, doc_id)
    second = pointer(w, doc_id)
    assert second[1] not in (None, first[1])
    assert text_object(w, b, doc_id)["ocr_rules"] == quality.OCR_RULES_VERSION
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    # Once: the attempt after it reuses what was just read, and reads nothing.
    third_job = again(w, b, doc_id, 3)
    deps = deps_for(w, third_job, b.tenant_id, tmp_path, engines, pages=NeverRead(), ocr=NoOcr())
    assert worker_run.run(third_job, deps) == "continue"
    assert uploads_of(w, b, text_key) == 2
    assert text_event(w, doc_id)["reused"] is True
    assert pointer(w, doc_id)[1] == second[1]


def test_a_scanned_document_read_under_older_rules_pays_textract_a_second_time(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The cost of reading afresh, said plainly: every page that still goes to Textract is
    billed again. A typed document pays nothing."""
    body = make.scanned("Package V", "Ann Testperson", "TEST-V", unique())
    doc_id, b, job = start(w, body)
    ocr = FakeOcr()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=ocr, models=FakeModels())
    assert worker_run.run(job, deps) == "continue"
    assert textract_rows(w, doc_id) == 3
    stored = stored_text(w, b, doc_id)
    value = json.loads(stored.body)
    del value["ocr_rules"]
    stored.body = json.dumps(value).encode()
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    second_job = again(w, b, doc_id, 2)
    again_ocr = FakeOcr()
    deps = deps_for(
        w, second_job, b.tenant_id, tmp_path, engines, ocr=again_ocr, models=FakeModels()
    )
    assert worker_run.run(second_job, deps) == "continue"
    assert len(again_ocr.pictures) == 3
    assert textract_rows(w, doc_id) == 6
    assert [r[2] for r in page_rows(w, doc_id) if r[0] == 2] == ["ocr", "ocr", "ocr"]


def test_text_read_under_todays_rules_is_reused_as_before(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    first = pointer(w, doc_id)
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}
    second_job = again(w, b, doc_id, 2)
    deps = deps_for(w, second_job, b.tenant_id, tmp_path, engines, pages=NeverRead(), ocr=NoOcr())
    assert worker_run.run(second_job, deps) == "continue"
    assert uploads_of(w, b, keys.text_key(doc_id)) == 1
    assert text_event(w, doc_id)["reused"] is True
    assert pointer(w, doc_id)[1] == first[1]
