"""File 38 of `scripts/make_test_files.py` (owner, 2026-12-03): a form filled through an
e-signature service, its values apart from their labels.

What the owner saw on a real form of this kind: the labels are the form's own text, and each
filled value is a separate piece of text drawn after the form. In the page's text all the
filled values come together after the form's last line, not in the labels' order, and two
values printed on one line come out as one text line. Ticked boxes are drawn shapes, and
signatures are small pictures. This file is made up in that form, so that the defect can be
seen and measured without a real document.

What is asserted here is read from the file itself, as the pipeline's own code reads it.
**It holds today's behaviour**: the page's text has the values apart from their labels. The
words' positions, which the same reader returns, have each value on its label's row: that
is what a fix would use.

Every name, number and date in the file is made up.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pypdfium2
import pypdfium2.raw as pdfium
import pytest

from assay_workers.sandbox import jobs
from assay_workers.worker import quality, split, stamps
from assay_workers.worker.pagetext import PageTexts
from tests.unit.test_make_test_files import page_texts, script  # noqa: F401

RUN = "20261203-000000-abcdef"
THRESHOLD = 0.90


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.filled_apart_files(RUN)
    assert tuple(made) == ("38-filled-values-apart.pdf",) == (script.FILLED_APART_NAME,)
    return made[script.FILLED_APART_NAME]


@pytest.fixture(scope="module")
def read(body: bytes) -> list[dict[str, Any]]:
    """Each page as the text step's own reader returns it: its text, its words with their
    boxes, the share of it pictures cover, and its score."""
    document = pypdfium2.PdfDocument(body)
    out = []
    try:
        for index in range(len(document)):
            page = document[index]
            device = jobs._Device(pdfium, page)
            objects, coverage = jobs._objects_and_image_coverage(page, device)
            annotations = jobs._drawn_annotations(pdfium, page)
            textpage = page.get_textpage()
            try:
                text, words = jobs._text_and_words(pdfium, textpage, device)
            finally:
                textpage.close()
            scored = quality.score(
                text, image_coverage=coverage, annotations=annotations, objects=objects
            )
            pictures = [
                device.box(*item.get_bounds())
                for item in page.get_objects(max_depth=jobs.OBJECT_DEPTH)
                if item.type == jobs.PAGE_OBJECT_IMAGE
            ]
            out.append(
                {
                    "text": text,
                    "words": words,
                    "coverage": coverage,
                    "scored": scored,
                    "pictures": pictures,
                    "annotations": annotations,
                }
            )
    finally:
        document.close()
    return out


def rows_of(script: ModuleType) -> list[list[Any]]:  # noqa: F811
    pages: list[list[Any]] = script.filled_apart_pages(RUN)
    return pages


def test_the_file_is_two_filled_pages_and_the_same_bytes_on_every_call(
    script: ModuleType,  # noqa: F811
    body: bytes,
) -> None:
    assert body.startswith(b"%PDF-")
    assert len(page_texts(body)) == 2
    assert script.filled_apart_files(RUN)[script.FILLED_APART_NAME] == body
    plain = script.filled_apart_files()[script.FILLED_APART_NAME]
    assert plain == script.filled_apart_files()[script.FILLED_APART_NAME] != body
    # Made up: the note is on every page, and nothing of a key or a certificate.
    for text in page_texts(body):
        assert text.startswith(script.NOTE) and f"Test run: {RUN}" in text


def test_every_filled_value_comes_after_the_forms_last_line_and_none_beside_its_label(
    script: ModuleType,  # noqa: F811
    read: list[dict[str, Any]],
) -> None:
    """What the owner saw. The form's own lines come first, in order, each label with
    nothing after it; then every filled value."""
    for rows, page in zip(rows_of(script), read, strict=True):
        lines = [" ".join(line.split()) for line in page["text"].splitlines() if line.strip()]
        form = [" ".join(text for _x, text in labels) for labels, *_ in rows if labels]
        filled = [" ".join(text for _x, text in values) for _l, values, *_ in rows if values]
        # The form's own lines, in the form's order, and then the values and nothing else.
        assert lines[: len(form)] == form
        assert sorted(lines[len(form) :]) == sorted(filled)
        # Not in the labels' order.
        assert lines[len(form) :] != filled
        assert lines[len(form) :] == [filled[i] for i in script.filled_draw_order(len(filled))]
        # No label has its value on its line.
        for labels, values, *_ in rows:
            for _x, value in values:
                for _lx, label in labels:
                    assert f"{label} {value}" not in " ".join(lines)


def test_two_values_printed_on_one_line_come_out_as_one_text_line(
    read: list[dict[str, Any]],
) -> None:
    first, second = (page["text"].splitlines() for page in read)
    tidy = [[" ".join(line.split()) for line in page] for page in (first, second)]
    assert "Sampletown EX 00038" in tidy[0]
    assert "$84,000.00 $7,000.00" in tidy[0]
    assert "+1 404 555 0138 nia@example.test" in tidy[0]
    assert "000000518 0000447712" in tidy[1]
    assert "TEST-F39-0071 10/02/2026" in tidy[1]


def test_the_words_positions_have_each_value_on_its_labels_row(
    script: ModuleType,  # noqa: F811
    read: list[dict[str, Any]],
) -> None:
    """What the text's order lost, the positions still hold: every filled value's words are
    on the row of its label, to the right of it."""
    # A row of the form is `FILLED_LEADING` points down from the one above it: far more than
    # this many of the reader's units, which two words on one row never differ by.
    same_row = 40
    for rows, page in zip(rows_of(script), read, strict=True):
        placed: dict[str, list[tuple[int, int]]] = {}
        for left, top, _width, _height, word in page["words"]:
            placed.setdefault(word, []).append((left, top))
        checked = 0
        for labels, values, *_ in rows:
            first_label = labels[0][1].split()[0] if labels else ""
            for _x, value in values:
                first_word = value.split()[0]
                beside = [
                    (label_left, left)
                    for label_left, label_top in placed[first_label]
                    for left, top in placed[first_word]
                    if abs(top - label_top) <= same_row
                ]
                # On its label's row, and to the right of the row's first label.
                assert beside, value
                assert min(left for _at, left in beside) > min(at for at, _left in beside), value
                checked += 1
        assert checked >= 13


def test_both_pages_are_read_from_the_text_layer_and_their_pictures_are_small(
    script: ModuleType,  # noqa: F811
    read: list[dict[str, Any]],
) -> None:
    """A signature picture is about a hundredth of the page or less: no page goes to OCR for
    it, so what the pictures and the ticked boxes show is not in the page's text."""
    for page, signatures in zip(read, (1, 2), strict=True):
        assert not page["scored"].fails(THRESHOLD)
        assert page["annotations"] == 0
        assert len(page["pictures"]) == signatures
        for _left, _top, wide, high in page["pictures"]:
            assert wide * high / jobs.UNITS**2 < 0.01
        assert page["coverage"] < 0.02


def test_a_ticked_box_is_a_drawn_shape_and_leaves_nothing_in_the_text(
    script: ModuleType,  # noqa: F811
    read: list[dict[str, Any]],
) -> None:
    """Known gap (owner, 2026-12-03): a choice made by ticking a box is not read on a page
    with a text layer. Both pages print "Checking" and "Savings"; which one is ticked is a
    shape, and the two pages' texts say the same of it."""
    ticked = [
        [is_ticked for _labels, _values, boxes, _s in rows for _x, is_ticked in boxes]
        for rows in rows_of(script)
    ]
    assert ticked == [[True, False], [False, True]]
    for page in read:
        lines = [" ".join(line.split()) for line in page["text"].splitlines()]
        assert "Account type: Checking Savings" in lines
        for mark in ("[x]", "[X]", "✓", "✔", "☑", "☒"):
            assert mark not in page["text"]


def test_the_application_is_placed_by_rule_and_the_authorization_goes_to_the_model(
    read: list[dict[str, Any]],
) -> None:
    with tempfile.TemporaryDirectory() as work:
        texts = PageTexts.from_pages(
            [
                {"page": number, "source": "native", "text": page["text"]}
                for number, page in enumerate(read, 1)
            ],
            Path(work) / "pages.jsonl",
        )
        try:
            placed = split.by_rules(texts)
        finally:
            texts.close()
    assert {number: (p.form_type, p.method) for number, p in placed.items()} == {
        1: ("loan_application", "rule")
    }
    # No page carries a stamp of a kind that is read: the signatures are pictures.
    for number, page in enumerate(read, 1):
        assert stamps.signature_stamps(number, page["text"]) == []
        assert stamps.envelope_stamps(number, page["text"]) == []
