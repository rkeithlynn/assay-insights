"""The looser grounding check (owner, 2026-12-01; `grounding.looser`).

Two values printed on a real page were flagged "Not found on the page": an address printed
across two lines, and a number in a box whose label is in another row. The two grounding
rules stay as they are. A value they refuse is still grounded when the page itself shows it,
within the limits below, each of which a test here states. Every text in these tests is made
up.

The owner's limits:

- Text values: words are compared, not characters, so added punctuation does not fail.
- Text values of three or more words: every word of the value on the named page as at most
  two unbroken runs, in order and close together.
- Codes and reference numbers: never from parts. A code of six or more characters is accepted
  when the whole value is one unbroken run of the named page, even where the quote is not.
- Dates, amounts and whole numbers keep the two rules.
"""

from __future__ import annotations

import pytest

from assay_schemas.extraction import AMOUNT, CODE, DATE, INTEGER, TEXT
from assay_workers.worker import grounding

# An address printed across two lines, and the same beside another column.
LINES = "Borrower: Example Holdings LLC\n100 Example Street Suite 4\nSpringfield, EX 00000\n"
COLUMNS = (
    "Borrower: Lender:\nExample Holdings LLC Example Bank\n100 Example Street Suite 4 "
    "200 Sample Avenue\nSpringfield, EX 00000 Sampletown, EX 00001\n"
)
ADDRESS = "100 Example Street Suite 4, Springfield, EX 00000"
# A box whose labels are one row and whose values are the next.
BOX = (
    "Principal Loan Date Maturity Loan No Call / Coll Account Officer Initials\n"
    "$100,000.00 01-02-2026 01-02-2027 0000012345 4A0 / 00 000000 XYZ\n"
    "References in the boxes above are for Lender's use only.\n"
)


# --- The limits, stated -------------------------------------------------------------------------


def test_the_limits_are_these() -> None:
    """The bounds the owner asked to see in a test. Changing one is a decision."""
    # A text value needs this many words before its words may be looked for on the page.
    assert grounding.MIN_WORDS_FROM_RUNS == 3
    # It may be found as one unbroken run of the page's words, or as two.
    assert grounding.MAX_RUNS == 2
    # "Close together": at most this many of the page's words between the two runs.
    assert grounding.MAX_GAP_WORDS == 25
    # A code needs this many letters and digits before the page alone can ground it.
    assert grounding.MIN_CODE_CHARS == 6


def test_a_word_is_letters_and_digits_and_nothing_else() -> None:
    assert grounding.words("100 Example St., Suite 4-B\n(Springfield)") == [
        "100",
        "example",
        "st",
        "suite",
        "4",
        "b",
        "springfield",
    ]
    assert grounding.words(" ,.-\n") == []


# --- Text: words, not characters ---------------------------------------------------------------


def test_today_two_rules_refuse_a_comma_the_page_does_not_have() -> None:
    """What was seen: the lines of an address joined with a comma.

    W1 (owner, 2026-12-03): a comma between two words is punctuation, and such a quote
    is on the page by its words. **Still refused: a comma inside a number that the page
    prints without one.**"""
    quote = "100 Example Street Suite 4\nSpringfield, EX 00000"
    # In the value: the quote is on the page and does not hold the value.
    assert grounding.quote_on_page(quote, LINES) and not grounding.confirms(TEXT, ADDRESS, quote)
    assert not grounding.grounded(TEXT, ADDRESS, quote, LINES)
    # In the quote: it holds the value, and is on the page by its words and not as written.
    assert grounding.confirms(TEXT, ADDRESS, ADDRESS)
    assert not grounding.quote_as_written(ADDRESS, LINES)
    assert grounding.quote_by_words(ADDRESS, LINES) and grounding.quote_on_page(ADDRESS, LINES)
    assert grounding.grounded(TEXT, ADDRESS, ADDRESS, LINES)
    # The case that is still refused: the page prints the number with no comma, and the
    # quote and the value put one inside it.
    page = "Borrower: Example Holdings LLC\nUnits ordered 1000\nSpringfield, EX 00000\n"
    with_comma = "Units ordered 1,000"
    assert grounding.confirms(INTEGER, "1000", with_comma)
    assert not grounding.quote_as_written(with_comma, page)
    assert not grounding.quote_by_words(with_comma, page)
    assert not grounding.quote_on_page(with_comma, page)
    assert not grounding.grounded(INTEGER, "1000", with_comma, page)
    # As the page writes it, with a comma between words that the page lacks: grounded.
    assert grounding.grounded(INTEGER, "1000", "Units, ordered 1000", page)


@pytest.mark.parametrize(
    "quote",
    [
        "100 Example Street Suite 4\nSpringfield, EX 00000",
        ADDRESS,
        "100 Example Street; Suite 4 - Springfield EX 00000",
    ],
)
def test_added_punctuation_does_not_fail_a_text_value(quote: str) -> None:
    assert grounding.text_by_words(ADDRESS, quote, LINES)
    assert grounding.looser(TEXT, ADDRESS, quote, LINES)


def test_by_words_the_value_must_still_be_in_the_quote_and_the_quote_on_the_page() -> None:
    # A word of the value that the quote does not have.
    assert not grounding.text_by_words(
        "Example Holdings Inc", "Borrower: Example Holdings LLC", LINES
    )
    # A quote whose words are not an unbroken run of the page's.
    assert not grounding.text_by_words("Example Holdings", "Example Holdings of Springfield", LINES)
    # Words in another order.
    assert not grounding.text_by_words("Holdings Example", "Holdings Example", LINES)
    # Nothing at all.
    assert not grounding.text_by_words("", "", LINES)
    assert not grounding.text_by_words(",", "Borrower", LINES)


def test_a_hyphen_at_a_line_break_is_tried_joined_as_the_two_rules_try_it() -> None:
    page = "The borrower is Example Hold-\nings LLC of Springfield."
    assert grounding.text_by_words(
        "Example Holdings LLC", "Example Holdings LLC, of Springfield", page
    )


# --- Text: every word of the value on the page, as at most two runs ----------------------------


def test_an_address_with_another_columns_line_between_its_lines_is_two_runs() -> None:
    # No quote can be one unbroken run of this page and hold the whole address.
    assert not grounding.quote_on_page(ADDRESS, COLUMNS)
    assert not grounding.text_by_words(ADDRESS, ADDRESS, COLUMNS)
    assert grounding.text_in_runs(ADDRESS, COLUMNS)
    # The quote plays no part: whatever it says, the page shows every word of the value.
    assert grounding.looser(TEXT, ADDRESS, "anything at all", COLUMNS)
    assert grounding.looser(TEXT, ADDRESS, "", COLUMNS)


def test_one_run_is_enough() -> None:
    assert grounding.text_in_runs("Example Holdings LLC", LINES)


def test_a_value_of_fewer_than_three_words_is_never_found_by_its_words_alone() -> None:
    assert not grounding.text_in_runs("Example Holdings", LINES)
    assert not grounding.text_in_runs("Springfield", LINES)
    assert not grounding.looser(TEXT, "Example Holdings", "not on the page", LINES)


def test_every_word_must_be_on_the_page() -> None:
    assert not grounding.text_in_runs("100 Example Street Suite 9, Springfield, EX 00000", COLUMNS)
    assert not grounding.text_in_runs("100 Example Street Suite 4, Shelbyville, EX 00000", COLUMNS)


def test_the_runs_must_be_in_the_values_order() -> None:
    assert not grounding.text_in_runs("Springfield, EX 00000, 100 Example Street Suite 4", COLUMNS)


def test_three_runs_are_one_too_many() -> None:
    assert grounding.text_in_runs("Alpha Beta Gamma", "Alpha Beta x Gamma")
    assert not grounding.text_in_runs("Alpha Beta Gamma", "Alpha x Beta x Gamma")
    # Words scattered over a page are not a value.
    assert not grounding.text_in_runs("Loan Suite Lender", COLUMNS + BOX)


def test_close_together_is_at_most_twenty_five_of_the_pages_words_between_the_runs() -> None:
    value = "Alpha Beta Gamma Delta"

    def page(between: int) -> str:
        return "Alpha Beta " + "filler " * between + "Gamma Delta"

    assert grounding.text_in_runs(value, page(0))
    assert grounding.text_in_runs(value, page(25))
    assert not grounding.text_in_runs(value, page(26))
    assert not grounding.text_in_runs(value, page(200))


def test_the_second_run_is_looked_for_after_the_first_and_never_before_it() -> None:
    assert not grounding.text_in_runs("Alpha Beta Gamma Delta", "Gamma Delta filler Alpha Beta")


# --- Codes: never from parts --------------------------------------------------------------------


def test_today_two_rules_refuse_a_number_whose_label_is_in_another_row() -> None:
    """What was seen: a quote that puts the box's label beside its value."""
    for quote in ("Loan No 0000012345", "Loan No: 0000012345"):
        assert grounding.confirms(CODE, "0000012345", quote)
        assert not grounding.quote_on_page(quote, BOX)
        assert not grounding.grounded(CODE, "0000012345", quote, BOX)


def test_a_code_of_six_characters_or_more_that_is_one_run_of_the_page_is_grounded() -> None:
    assert grounding.code_on_page("0000012345", BOX)
    # Even where the quote is not one unbroken run of the page, or says something else.
    assert grounding.looser(CODE, "0000012345", "Loan No 0000012345", BOX)
    assert grounding.looser(CODE, "0000012345", "", BOX)
    # Six exactly.
    assert grounding.code_on_page("000000", BOX)


def test_a_code_of_fewer_than_six_characters_keeps_the_two_rules() -> None:
    assert not grounding.code_on_page("12345", "Loan No 12345 of the lender")
    assert not grounding.code_on_page("4A0", BOX)
    # Its punctuation does not count towards the six.
    assert not grounding.code_on_page("12-3-45", "No. 12-3-45 here")


def test_a_code_is_never_part_of_a_longer_one() -> None:
    # The value's characters are on the page, inside a longer number.
    assert not grounding.code_on_page("000001", BOX)
    assert not grounding.code_on_page("0000123", BOX)
    assert not grounding.code_on_page("123450", "Loan 1234500 was repaid")


def test_a_code_is_never_put_together_from_parts() -> None:
    # Two values that stand side by side in the box.
    assert not grounding.code_on_page("010220260102", BOX)
    assert not grounding.code_on_page("0000123454A0", BOX)
    # A value across a line break.
    assert not grounding.code_on_page("ABC123456", "Reference ABC\n123456 is closed")
    # Its characters, in order, scattered over the page.
    assert not grounding.code_on_page("100200", "Suite 100 of 200 Sample Avenue")


def test_what_a_page_puts_inside_a_code_does_not_break_the_run() -> None:
    # A hyphen, a dot, a bracket, a slash: on the page or in the value.
    assert grounding.code_on_page("1234567", "No. 12-3456-7 was issued")
    assert grounding.code_on_page("12-3456-7", "No. 1234567.")
    assert grounding.code_on_page("AB/123.456", "ref ab-123456, see above")
    # A space counts only where the value itself has one.
    assert grounding.code_on_page("AB 123456", "Reference AB 123456 is closed")
    assert not grounding.code_on_page("AB123456", "Reference AB 123456 is closed")


def test_a_code_is_compared_without_case() -> None:
    assert grounding.code_on_page("vsa-2026-000415", "Agreement number: VSA-2026-000415")


# --- Dates, amounts and whole numbers keep the two rules ----------------------------------------


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        (DATE, "2026-01-02"),
        (AMOUNT, "100000.00"),
        (INTEGER, "000000"),
        (INTEGER, "0000012345"),
    ],
)
def test_a_date_an_amount_and_a_whole_number_are_never_grounded_by_the_looser_check(
    kind: str, value: str
) -> None:
    for quote in ("", "Loan Date 01-02-2026", "Principal $100,000.00", "0000012345"):
        assert not grounding.looser(kind, value, quote, BOX)


def test_the_two_rules_themselves_are_what_they_were() -> None:
    """The looser check is a second look. It changes neither rule."""
    assert grounding.grounded(TEXT, "Example Holdings LLC", "Borrower: Example Holdings LLC", LINES)
    assert grounding.grounded(CODE, "0000012345", "01-02-2027 0000012345 4A0", BOX)
    assert not grounding.grounded(TEXT, ADDRESS, ADDRESS, COLUMNS)
    assert not grounding.grounded(CODE, "0000012345", "Loan No 0000012345", BOX)
    assert grounding.BY_QUOTE == "quote" and grounding.BY_PAGE == "page"
