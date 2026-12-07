"""How a quote that is not on its page differs from it (owner, 2026-12-04; item 4).

A field that is not grounded stored which rule failed, and nothing of how. The quote is only
in the tenant's fields object, so "the quote is not on the page" could not be told apart:
a word the page does not have, a number written another way, a label joined with a value
from the next row, a hyphen.

`grounding.how_it_differs` says it **in numbers and fixed codes, and never in words**: how
many of the quote's pieces are on the page, the longest run of them that is a run of the
page's, the kind of the piece the run stops at, whether the quote is two runs and how far
apart, and how often the value's own writing is on the page.

Made-up pages only. No call is made.
"""

from __future__ import annotations

import time
from typing import Any, get_args

import pytest

from assay_schemas.evidence import BreakKind
from assay_schemas.extraction import MAX_QUOTE_CHARS
from assay_workers.worker import grounding
from assay_workers.worker.grounding import how_it_differs

# A header table (a row of labels, then a row of values), a sentence, and a total.
PAGE = (
    "PAYMENT RECEIPT\n"
    "Borrower   Loan date   Amount\n"
    "Ana Testperson   2026-10-15   $1,250.00\n"
    "Received with thanks. The well-known lender's office.\n"
)


def differs(quote: str, value: str, page: str = PAGE) -> dict[str, Any]:
    return how_it_differs(quote, value, page)


# --- The kind of the piece the quote stops matching at ----------------------------------------


def test_a_word_the_page_does_not_have() -> None:
    assert differs("Borrower: Zed Testperson", "Zed Testperson") == {
        "value_on_page": 0,
        "quote_pieces": 3,
        "pieces_on_page": 2,
        "longest_run": 1,
        "run_from": 1,
        "break_kind": "word_not_on_page",
        "two_runs": False,
        "gap_words": None,
        "gap_lines": None,
    }


def test_a_number_the_page_does_not_have_in_any_writing() -> None:
    got = differs("Amount $9,999.00", "9999.00")
    assert (got["break_kind"], got["pieces_on_page"], got["value_on_page"]) == (
        "number_not_on_page",
        1,
        0,
    )


@pytest.mark.parametrize(
    "quote",
    [
        "Amount 1250.00",  # no currency sign, no comma
        "Amount $1250.00",  # no comma
        "Amount 1,250.00",  # no currency sign
        "Amount (1,250.00)",  # in brackets, as a negative is written
    ],
)
def test_a_number_the_page_writes_another_way(quote: str) -> None:
    """The check holds a number to the page's own writing. Where the quote writes the same
    digits with another sign or other separators, the code says so."""
    got = differs(quote, "1250.00")
    assert got["break_kind"] == "number_written_differently"
    assert got["pieces_on_page"] == 1


def test_a_number_with_other_digits_is_another_number() -> None:
    """Without its cents the quote's number has other digits than the page's: it is not the
    page's number written another way."""
    assert differs("Amount $1,250", "1250")["break_kind"] == "number_not_on_page"


def test_a_piece_that_is_on_the_page_at_another_place() -> None:
    got = differs("Amount Borrower", "Borrower")
    assert (got["break_kind"], got["quote_pieces"], got["pieces_on_page"]) == (
        "piece_elsewhere_on_page",
        2,
        2,
    )
    assert got["longest_run"] == 1 and got["two_runs"] is False


@pytest.mark.parametrize(
    "quote",
    [
        "the wellknown lenders office",  # no hyphen, no apostrophe
        # Another hyphen (U+2011) and another apostrophe (U+2019) than the page has.
        f"The well{chr(0x2011)}known lender{chr(0x2019)}s office",
        "Received with thanks. The well - known lender's office.",
    ],
)
def test_a_difference_in_characters_only(quote: str) -> None:
    """Letter for letter and digit for digit the quote is on the page: only a hyphen, an
    apostrophe or a space differs."""
    assert differs(quote, "office")["break_kind"] == "characters_only"


def test_the_break_is_the_piece_after_the_longest_run_or_before_it_at_the_quotes_end() -> None:
    # The run is the quote's first two pieces; it stops at a word the page does not have.
    got = differs("Ana Testperson Zed", "Zed")
    assert (got["longest_run"], got["run_from"], got["break_kind"]) == (2, 1, "word_not_on_page")
    # The run is the quote's last two pieces: the piece before it is what breaks.
    got = differs("Zed Ana Testperson", "Zed")
    assert (got["longest_run"], got["run_from"], got["break_kind"]) == (2, 2, "word_not_on_page")


# --- Two runs: a label joined with a value from elsewhere --------------------------------------


def test_a_label_joined_with_the_value_in_the_row_under_it_is_two_runs() -> None:
    """The header-table form: the label is in the row of labels, the value in the row of
    values. Three of the page's pieces lie between them, and one line break."""
    assert differs("Borrower Ana Testperson", "Ana Testperson") == {
        "value_on_page": 1,
        "quote_pieces": 3,
        "pieces_on_page": 3,
        "longest_run": 2,
        "run_from": 2,
        "break_kind": "piece_elsewhere_on_page",
        "two_runs": True,
        "gap_words": 3,
        "gap_lines": 1,
    }


def test_the_gap_is_counted_in_the_pages_pieces_and_lines() -> None:
    page = "Label one\nfiller a b c\nfiller d e f\nValue two\n"
    got = differs("Label one Value two", "Value two", page)
    assert (got["two_runs"], got["gap_words"], got["gap_lines"]) == (True, 8, 3)
    # Side by side on one line, with one piece between.
    got = differs("Label one Value two", "Value two", "Label one x Value two")
    assert (got["two_runs"], got["gap_words"], got["gap_lines"]) == (True, 1, 0)


def test_the_nearest_second_run_is_the_one_counted() -> None:
    page = "Rate 1\nx\nTerm 12\ny y y\nTerm 12\n"
    got = differs("Rate 1 Term 12", "12", page)
    assert (got["two_runs"], got["gap_words"], got["gap_lines"]) == (True, 1, 2)


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("Label one Value two", "Value two\nLabel one\n"),  # the second run comes first
        ("Label one Value two more", "Label one\nValue two\nmore\n"),  # three runs
        ("Label one Zed", "Label one\nValue two\n"),  # the rest is not on the page
        ("Zed Label one", "Label one\n"),  # it does not begin on the page
        ("Label", "Label one\n"),  # one piece is one run or none
    ],
)
def test_anything_else_is_not_two_runs(quote: str, page: str) -> None:
    got = differs(quote, "x", page)
    assert (got["two_runs"], got["gap_words"], got["gap_lines"]) == (False, None, None)


# --- How often the value's own writing is on the page -----------------------------------------


@pytest.mark.parametrize(
    ("value", "times"),
    [
        ("Ana Testperson", 1),
        ("ana   testperson", 1),  # case and spacing are not compared
        ("$1,250.00", 1),
        ("1250.00", 0),  # a number is compared as the page writes it
        ("Testperson Ana", 0),  # in order
        ("", 0),
    ],
)
def test_the_values_own_writing_is_counted_whole_and_in_order(value: str, times: int) -> None:
    assert differs("Zed", value)["value_on_page"] == times
    assert differs("Zed", value, PAGE + PAGE)["value_on_page"] == 2 * times


# --- Edges ---------------------------------------------------------------------------------------


def test_a_quote_with_no_word_or_number_in_it_says_only_that() -> None:
    assert differs("--- ...", "x") == {
        "value_on_page": 0,
        "quote_pieces": 0,
        "pieces_on_page": 0,
        "longest_run": 0,
        "run_from": None,
        "break_kind": None,
        "two_runs": False,
        "gap_words": None,
        "gap_lines": None,
    }


def test_a_quote_of_which_nothing_is_on_the_page() -> None:
    got = differs("Zed Yan", "Zed", "Label one\n")
    assert (got["pieces_on_page"], got["longest_run"], got["run_from"]) == (0, 0, None)
    assert got["break_kind"] == "word_not_on_page"
    assert differs("Zed Yan", "Zed", "")["break_kind"] == "word_not_on_page"


def test_only_the_first_pieces_of_a_very_long_page_are_compared() -> None:
    assert grounding.MAX_EVIDENCE_PIECES == 20_000
    filler = "x " * grounding.MAX_EVIDENCE_PIECES
    assert differs("Label one", "one", "Label one\n" + filler)["longest_run"] == 2
    assert differs("Label one", "one", filler + "\nLabel one")["pieces_on_page"] == 0


# --- Never a word: numbers, true or false, and one of the fixed codes --------------------------

QUOTES = [
    "Borrower: Zed Testperson",
    "Amount $9,999.00",
    "Amount 1250.00",
    "Amount Borrower",
    "the wellknown lenders office",
    "Borrower Ana Testperson",
    "Ana Testperson",
    "--- ...",
    "",
    "Zed",
    "Received with thanks",
]


@pytest.mark.parametrize("quote", QUOTES)
def test_what_is_said_is_numbers_true_or_false_and_a_fixed_code(quote: str) -> None:
    got = differs(quote, "Ana Testperson")
    assert set(got) == {
        "value_on_page",
        "quote_pieces",
        "pieces_on_page",
        "longest_run",
        "run_from",
        "break_kind",
        "two_runs",
        "gap_words",
        "gap_lines",
    }
    for key, value in got.items():
        if key == "break_kind":
            assert value is None or value in get_args(BreakKind)
        elif key == "two_runs":
            assert value is True or value is False
        else:
            assert value is None or (type(value) is int and value >= 0), key
    # No word of the quote or the page is in it, whatever the quote.
    said = repr(got).casefold()
    for word in ("testperson", "borrower", "zed", "thanks", "1,250", "9,999", "lender"):
        assert word not in said


# --- Time in proportion to the page, whatever the page and the quote hold -----------------------


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        # One piece, over and over, on both sides: every place of the page begins a run.
        ("a " * 150, "a " * 30_000),
        # A run that begins everywhere and breaks at its last piece.
        ("a " * 148 + "zz", "a " * 30_000),
        # Thousands of first runs, each with a second run after it.
        ("a a b " * 50, "a a b " * 10_000),
        # Long pieces, and a page of one line.
        ("x" * 290, "x" * 250_000),
        ("1,1,1,1 " * 37, "1,1,1,1 " * 30_000),
    ],
)
def test_a_hostile_quote_on_a_hostile_page_is_compared_in_bounded_time(
    quote: str, page: str
) -> None:
    """The quote and the page are chosen by whoever made the PDF. A quote has at most
    `MAX_QUOTE_CHARS` characters and at most `MAX_EVIDENCE_PIECES` of the page are compared,
    so one field's comparison is bounded: here well under the ten seconds allowed."""
    quote = quote[:MAX_QUOTE_CHARS]
    started = time.perf_counter()
    got = how_it_differs(quote, quote, page)
    assert time.perf_counter() - started < 10
    assert got["quote_pieces"] <= MAX_QUOTE_CHARS
