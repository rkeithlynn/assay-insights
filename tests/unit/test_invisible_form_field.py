"""A form field a person cannot see does not send its page to Textract (owner, 2026-12-01).

A page with an annotation that draws content scores 0.0 and is read from its picture (stage
2, decision 6): what a form field shows is not in the text layer. A field with no area, or
hidden, shows nothing. The field of a digital signature is usually one: every digitally
signed PDF had one page read by OCR for it, and paid for one Textract page. A visible field
still sends its page.

The page reader is the sandbox child's own (`sandbox.jobs._page_record`), called here in
process on the synthetic test files.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pypdfium2
import pypdfium2.raw as pdfium
import pytest

from assay_workers.sandbox import jobs
from assay_workers.worker import quality
from tests.unit.test_make_test_files import script  # noqa: F401

RUN = "20261201-000000-abcdef"
THRESHOLD = 0.90


def pages(body: bytes) -> list[dict[str, Any]]:
    document = pypdfium2.PdfDocument(body)
    try:
        return [
            jobs._page_record(pdfium, document[index], index + 1) for index in range(len(document))
        ]
    finally:
        document.close()


def to_textract(record: dict[str, Any]) -> bool:
    score = quality.score(
        record["text"],
        image_coverage=record["image_coverage"],
        annotations=record["annotations"],
        objects=record["objects"],
    )
    return score.fails(THRESHOLD)


@pytest.fixture(scope="module")
def filled(script: ModuleType) -> bytes:  # noqa: F811
    body: bytes = script.filled_form("Package 010", "Joy Testperson", "TEST-010", RUN)
    return body


@pytest.fixture(scope="module")
def signed(script: ModuleType) -> bytes:  # noqa: F811
    body: bytes = script.signed_files(RUN)[script.SIGNED_NAME]
    return body


def test_a_signature_field_with_no_area_does_not_send_its_page_to_textract(signed: bytes) -> None:
    # The file has the field: a form field on page 1, with a rectangle of no area.
    assert b"/Subtype /Widget /FT /Sig" in signed and b"/Rect [0 0 0 0]" in signed
    records = pages(signed)
    assert [r["annotations"] for r in records] == [0, 0, 0]
    assert [to_textract(r) for r in records] == [False, False, False]
    # The page's text is all there, in its text layer.
    assert "UNIFORM RESIDENTIAL LOAN APPLICATION" in records[0]["text"]


def test_a_visible_form_field_still_sends_its_page_to_textract(filled: bytes) -> None:
    [record] = pages(filled)
    assert record["annotations"] == 3
    assert to_textract(record)


def test_a_hidden_form_field_does_not_count_and_a_visible_one_beside_it_still_does(
    filled: bytes,
) -> None:
    """The three fields are printed (`/F 4`). Hidden is flag 2: `/F 6`, the same length, so
    the file's offsets stay right."""
    assert filled.count(b"/F 4 ") == 3
    one_hidden = filled.replace(b"/F 4 ", b"/F 6 ", 1)
    [record] = pages(one_hidden)
    assert record["annotations"] == 2
    assert to_textract(record)

    all_hidden = filled.replace(b"/F 4 ", b"/F 6 ")
    [record] = pages(all_hidden)
    assert record["annotations"] == 0
    assert not to_textract(record)


def test_a_field_that_is_only_not_shown_on_screen_still_counts(filled: bytes) -> None:
    """NoView (flag 32) is not Hidden: such a field is still printed. `/F 36/DA` is as long
    as `/F 4 /DA`, so the file's offsets stay right."""
    assert filled.count(b"/F 4 /DA") == 3
    no_view = filled.replace(b"/F 4 /DA", b"/F 36/DA")
    assert len(no_view) == len(filled)
    [record] = pages(no_view)
    assert record["annotations"] == 3
    assert to_textract(record)


def test_only_a_form_field_can_be_left_out() -> None:
    """A stamp, free text and ink always draw: the rule is for form fields alone."""
    assert jobs.ANNOTATION_FORM_FIELD == pdfium.FPDF_ANNOT_WIDGET
    assert jobs.ANNOTATION_HIDDEN == pdfium.FPDF_ANNOT_FLAG_HIDDEN
    drawn = {
        pdfium.FPDF_ANNOT_WIDGET,
        pdfium.FPDF_ANNOT_FREETEXT,
        pdfium.FPDF_ANNOT_STAMP,
        pdfium.FPDF_ANNOT_INK,
    }
    assert set(jobs.DRAWN_ANNOTATIONS) == drawn
