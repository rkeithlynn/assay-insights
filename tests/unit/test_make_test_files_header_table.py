"""Test file 45 (owner, 2026-12-05): a header table, as a lender's forms have one.

Page 1 has **a row of labels and, on the next row, each label's value under it**. In the
page's text a label and its value are a line apart, with the other columns' text between
them. Page 2 prints the same values once more, each after its own label on its own line.

What was seen on a real document (in kinds): a model quotes a label joined to its value
("Loan Date 03-14-2026"). That quote is not a run of the page's text, so the value is
flagged "not found on the page", although the page prints it and the same value is grounded
elsewhere in the document. Its evidence says: every piece of the quote is on the page, the
quote is two runs, a line apart.

**What is held here is today's behaviour, on purpose**, and what a check by position would
have to work from:

- a label joined to its own value is flagged today, and so is **a label joined to the next
  column's value**, with the same evidence but for the count of words between the two runs:
  the page's text alone cannot tell the right column from the wrong one;
- the words' boxes can: each value begins where its own label begins, on the row right
  after it, and the last column's box is blank.

No test calls a model. Every name, number, date and identifier is made up.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_schemas.extraction import FORMS
from assay_workers.sandbox import jobs
from assay_workers.worker import extract, grounding, placed, split
from assay_workers.worker.pagetext import PageTexts
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401

RUN = "run-45"
FORM = FORMS["general_form"]
MONTH_FIRST = "month_first"

# (the form's name for the value, the label's column, the value in its stored form)
OWN = [
    ("amount", 0, "48500.00"),
    ("date", 1, "2026-03-14"),
    ("date", 2, "2027-03-14"),
    # A reference number of under six characters: too short for the looser check.
    ("reference_number", 4, "0417"),
]


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.header_table_files(RUN)
    assert tuple(made) == ("45-header-table.pdf",) == (script.HEADER_TABLE_NAME,)
    return made[script.HEADER_TABLE_NAME]


@pytest.fixture(scope="module")
def pages(body: bytes) -> list[pp.Seen]:
    return pp.seen(body)


@pytest.fixture
def texts(pages: list[pp.Seen], tmp_path: Path) -> Iterator[PageTexts]:
    made = PageTexts.from_pages(
        [{"page": n, "source": "native", "text": page.text} for n, page in enumerate(pages, 1)],
        tmp_path / "pages.jsonl",
    )
    try:
        yield made
    finally:
        made.close()


def joined(script: ModuleType, label: int, value: int) -> str:  # noqa: F811
    """The quote a model gives for a header table: a label, then a value."""
    return f"{script.HEADER_TABLE_LABELS[label]} {script.HEADER_TABLE_VALUES[value]}"


def found(texts: PageTexts, name: str, value: str, quote: str, page: int = 1) -> extract.Found:
    given = {
        "name": name,
        "label": "As printed",
        "value": value,
        "page": page,
        "confidence": 0.9,
        "quote": quote,
    }
    [raw] = extract._check(FORM, (page,), {"fields": [given]}).fields
    made = extract._found(FORM, texts, raw, MONTH_FIRST, (page,))
    assert made is not None
    return made


# --- The file ------------------------------------------------------------------------------------


def test_the_file_is_the_same_on_every_call_and_a_run_changes_it(
    script: ModuleType,  # noqa: F811
    body: bytes,
) -> None:
    assert script.header_table_files(RUN)[script.HEADER_TABLE_NAME] == body
    plain = script.header_table_files()[script.HEADER_TABLE_NAME]
    assert plain == script.header_table_files()[script.HEADER_TABLE_NAME] != body
    assert body.startswith(b"%PDF-")
    assert script.header_table_note(RUN).endswith(f", run {RUN}")


def test_two_typed_pages_with_nothing_drawn_out_of_place(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    assert len(pages) == 2
    for page in pages:
        assert not page.changed and page.text == page.drawn
        assert pp.lines_of(page.text)[0] == script.header_table_note(RUN)
    assert pp.lines_of(pages[0].text)[1] == script.HEADER_TABLE_TITLE


def test_the_row_of_labels_is_the_line_before_the_row_of_values(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    lines = pp.lines_of(pages[0].text)
    labels = " ".join(script.HEADER_TABLE_LABELS)
    values = " ".join(value for value in script.HEADER_TABLE_VALUES if value)
    at = lines.index(labels)
    assert lines[at + 1] == values
    # Six labels, five values: the last column's box is blank.
    assert len(script.HEADER_TABLE_LABELS) == 6
    assert [bool(value) for value in script.HEADER_TABLE_VALUES] == [True] * 5 + [False]
    # No label is on a line with its value anywhere on this page.
    for label, value in zip(script.HEADER_TABLE_LABELS, script.HEADER_TABLE_VALUES, strict=True):
        assert not any(label in line and value and value in line for line in lines)


def test_no_split_rule_places_either_page(pages: list[pp.Seen]) -> None:
    written = [page.text for page in pages]
    total = len(written)
    assert placed.by_rule(total, lambda n: written[n - 1]) == set()
    assert dict(split.by_rules(placed._Texts(total, lambda n: written[n - 1]))) == {}


def test_the_second_page_prints_each_value_after_its_own_label(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
    texts: PageTexts,
) -> None:
    principal, loan_date, maturity, loan_no = script.HEADER_TABLE_VALUES[:4]
    lines = pp.lines_of(pages[1].text)
    for line in (
        f"Principal amount: {principal}",
        f"Date of the loan: {loan_date}",
        f"Maturity date: {maturity}",
        f"Loan number: {loan_no}",
    ):
        assert line in lines
    # There the same values are grounded by their quotes, as on the document that was seen.
    for name, quote, value in (
        ("amount", f"Principal amount: {principal}", "48500.00"),
        ("date", f"Date of the loan: {loan_date}", "2026-03-14"),
        ("date", f"Maturity date: {maturity}", "2027-03-14"),
        ("reference_number", f"Loan number: {loan_no}", "TEST-F45-0101"),
    ):
        got = found(texts, name, value, quote, page=2)
        assert got.grounded and got.grounded_by == grounding.BY_QUOTE and got.evidence is None


# --- Today: a label joined to a value is flagged, whichever column the value is in ------------


@pytest.mark.parametrize(("name", "column", "value"), OWN)
def test_a_label_joined_to_its_own_value_is_flagged_today_with_this_evidence(
    script: ModuleType,  # noqa: F811
    texts: PageTexts,
    name: str,
    column: int,
    value: str,
) -> None:
    quote = joined(script, column, column)
    got = found(texts, name, value, quote)
    assert not got.grounded and not got.quote_on_page and got.value_in_quote
    seen = got.evidence
    assert seen is not None
    # What the real document's evidence said, in kinds: every piece of the quote is on the
    # page; the quote is two runs, a line apart; the page is its text layer as drawn.
    assert seen["why"] == "quote_not_on_page"
    assert seen["pieces_on_page"] == seen["quote_pieces"] > 0
    assert seen["break_kind"] == "piece_elsewhere_on_page"
    assert (seen["two_runs"], seen["gap_lines"]) == (True, 1)
    assert (seen["page_source"], seen["page_placed"]) == ("native", False)


def test_a_label_joined_to_the_next_columns_value_is_flagged_today_and_reads_the_same(
    script: ModuleType,  # noqa: F811
    texts: PageTexts,
) -> None:
    """The case the owner asked for: the quote pairs "Loan Date" with the value printed
    under "Maturity". Today it is flagged, which is right. **But its evidence is that of the
    right pairing, but for the count of words between the two runs**: nothing in the page's
    text says which column a value is in."""
    right = found(texts, "date", "2026-03-14", joined(script, 1, 1))
    wrong = found(texts, "date", "2027-03-14", joined(script, 1, 2))
    assert joined(script, 1, 2) == "Loan Date 03-14-2027"
    assert not wrong.grounded and not wrong.quote_on_page and wrong.value_in_quote
    assert right.evidence is not None and wrong.evidence is not None
    apart = ("gap_words", "value_on_page")
    same = {key: value for key, value in right.evidence.items() if key not in apart}
    assert {key: value for key, value in wrong.evidence.items() if key not in apart} == same
    # The distance differs, and it says nothing of columns: three words more, which is the
    # three pieces of the date that stands between.
    assert wrong.evidence["gap_words"] == right.evidence["gap_words"] + 3
    # **Known, and no help either:** `value_on_page` counts the stored form (2026-03-14),
    # which this page writes another way (03-14-2026). Here it counts 1 for the right
    # pairing by accident: the year of one date and the month and day of the date after it
    # are a run of the page. For the wrong pairing it counts 0.
    assert (right.evidence["value_on_page"], wrong.evidence["value_on_page"]) == (1, 0)


def test_a_long_reference_number_is_grounded_today_by_the_looser_check_whatever_its_label(
    script: ModuleType,  # noqa: F811
    texts: PageTexts,
) -> None:
    """Today's rule for a code of six characters or more: the page itself shows it whole, so
    it is grounded with the note "Found by a looser check". The quote's label plays no part:
    the same number quoted under another column's label is grounded as well."""
    number = script.HEADER_TABLE_VALUES[3]
    for column in (3, 2):
        quote = f"{script.HEADER_TABLE_LABELS[column]} {number}"
        got = found(texts, "reference_number", number, quote)
        assert got.grounded and got.grounded_by == grounding.BY_PAGE and got.evidence is None


def test_no_text_only_rule_of_two_runs_tells_the_two_apart(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    """Both quotes are a run of the label row and then a run of the value row, in order, a
    line apart. Any rule on the page's text that accepts the one accepts the other."""
    text = pages[0].text
    for column, value in ((1, 1), (1, 2), (0, 2), (2, 1)):
        quote = joined(script, column, value)
        assert not grounding.quote_by_words(quote, text)
        seen = grounding.how_it_differs(quote, "x", text)
        assert (seen["two_runs"], seen["gap_lines"]) == (True, 1), quote


# --- What a check by position would work from: the words' boxes --------------------------------


def columns(script: ModuleType, page: pp.Seen) -> tuple[list[list[Any]], list[list[Any]]]:  # noqa: F811
    """The label row's words and the value row's words, by the rows the words' boxes make."""
    rows = jobs.rows_of(page.words, range(len(page.words)))
    said = [[page.words[i] for i in row] for row in rows]
    labels = " ".join(script.HEADER_TABLE_LABELS).split()
    [at] = [n for n, row in enumerate(said) if [word[4] for word in row] == labels]
    return said[at], said[at + 1]


def test_by_their_boxes_each_value_begins_under_its_own_label_on_the_next_row(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    labels, values = columns(script, pages[0])
    # The row right after the labels holds the five values and nothing else.
    assert [word[4] for word in values] == [v for v in script.HEADER_TABLE_VALUES if v]
    # Where each label's cell begins: the first word of each label.
    starts = [labels[n][0] for n in (0, 1, 3, 4, 6, 7)]
    assert [labels[n][4] for n in (0, 1, 3, 4, 6, 7)] == [
        "Principal",
        "Loan",
        "Maturity",
        "Loan",
        "Branch",
        "Initials",
    ]
    assert starts == sorted(starts)
    for column, value in enumerate(values):
        # A value begins where its label begins (within fifteen ten-thousandths of the
        # page's width), and well before the next label does.
        assert abs(value[0] - starts[column]) <= 15, value[4]
        assert value[0] < starts[column + 1] - 300, value[4]
    # Nothing is printed under the last label: its band is empty.
    assert all(value[0] < starts[5] - 300 for value in values)


def test_the_value_row_is_one_row_below_and_no_higher_than_a_line(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    labels, values = columns(script, pages[0])
    top = max(word[1] + word[3] for word in labels)
    assert all(word[1] > min(w[1] for w in labels) for word in values)
    # One line of the page's own leading lies between the two rows' tops.
    gap = min(word[1] for word in values) - min(word[1] for word in labels)
    assert 150 <= gap <= 300 and min(word[1] for word in values) >= top - 5
