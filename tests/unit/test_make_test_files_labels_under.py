"""File 48 of `scripts/make_test_files.py` (owner, 2026-12-05): a filled form whose labels
are printed under its blanks.

On a real form filled through an e-signature service one model stored a filled value under
a neighbouring label. There the labels are printed under the blanks: each value stands just
above its label's row and shares a row with no word of the form. File 38's values share
their labels' rows and did not reproduce it. This page is made up in the real page's form.

**What is held here is today's behaviour, on purpose**: each value is written as part of a
line of its own, above its labels' line and apart from its label, so nothing in the text
but the order across the line says which label a value belongs to. Every value is made up.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs
from assay_workers.sandbox.runner import MOVE_LINE_AFTER, MOVE_LINE_BEFORE, MOVE_SAME_LINE
from assay_workers.worker import split
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401


@pytest.fixture(scope="module")
def page(script: ModuleType) -> Any:  # noqa: F811
    made: dict[str, bytes] = script.labels_under_files()
    assert tuple(made) == ("48-labels-under-blanks.pdf",) == (script.LABELS_UNDER_NAME,)
    [only] = pp.seen(made[script.LABELS_UNDER_NAME])
    return only


def test_the_file_is_the_same_bytes_without_a_run_and_new_bytes_with_one(
    script: ModuleType,  # noqa: F811
) -> None:
    name = script.LABELS_UNDER_NAME
    plain = script.labels_under_files()[name]
    assert plain.startswith(b"%PDF-") and script.labels_under_files()[name] == plain
    assert script.labels_under_files("run-a")[name] != plain
    [with_run] = pp.seen(script.labels_under_files("run-a")[name])
    assert "Test run: run-a" in with_run.text.splitlines()[1]


def test_every_value_is_drawn_late_and_shares_a_row_with_no_word_of_the_form(
    script: ModuleType,  # noqa: F811
    page: Any,
) -> None:
    values = script.labels_under_values()
    assert len(values) == 13
    drawn = list(page.read.words)
    late = {i for first, count, _to, _how in page.read.moves for i in range(first, first + count)}
    # Thirteen values, fifteen words (two names of two words), each a piece of its own.
    assert (len(page.read.moves), len(late), page.moved) == (13, 15, 15)
    assert sorted(drawn[i][4] for i in late) == sorted(w for _l, v in values for w in v.split())
    rows = jobs.rows_of(drawn, range(len(drawn)))
    for row in rows:
        kinds = {index in late for index in row}
        assert len(kinds) == 1  # a row is all values or all the form's own words
    # So each is put on a line of its own, never beside a word of the form.
    assert {how for _f, _c, _t, how in page.read.moves} <= {
        MOVE_LINE_AFTER,
        MOVE_LINE_BEFORE,
        MOVE_SAME_LINE,
    }


def test_as_written_each_band_is_a_line_of_values_over_a_line_of_labels(
    script: ModuleType,  # noqa: F811
    page: Any,
) -> None:
    lines = page.text.splitlines()
    for _y, blanks in script.LABELS_UNDER_BANDS:
        labels = " ".join(label for _x, _w, label, _v in blanks)
        values = " ".join(value for _x, _w, _l, value in blanks)
        at = lines.index(labels)
        # The values of the band, left to right, on the line just above their labels.
        assert lines[at - 1] == values
    # The form's own text is in the order it was drawn, and the page is changed by placement.
    assert page.changed
    own = [line for line in page.drawn.splitlines()[: len(lines) - 5]]
    assert [line for line in lines if line in own] == own
    # As drawn, every value comes after the form's last line.
    drawn = page.drawn.splitlines()
    last = drawn.index("Questions: Example Lending Company, 77 Sample Plaza, Sampletown, EX 00048")
    assert sorted(" ".join(drawn[last + 1 :]).split()) == sorted(
        word for _l, value in script.labels_under_values() for word in value.split()
    )


def test_no_rule_places_the_page_and_no_label_stands_beside_its_value(
    script: ModuleType,  # noqa: F811
    page: Any,
) -> None:
    assert split.title_line_of(split.heading_of(page.text)) is None
    for label, value in script.labels_under_values():
        for line in page.text.splitlines():
            assert not (label in line and value in line), (label, value)
