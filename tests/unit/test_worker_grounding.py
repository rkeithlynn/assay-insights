"""The grounding check, the text-layer flag and the values' cleaning (stage 3b; owner's
decisions 4 and 5, questions A, B and D)."""

from __future__ import annotations

import pytest

from assay_workers.worker import grounding
from assay_workers.worker.grounding import confirms, grounded, quote_on_page, text_layer_match
from assay_workers.worker.values import clean, json_text, masked

PAGE = (
    "UNIFORM RESIDENTIAL LOAN APPLICATION\n"
    "Borrower: Jane Testperson\n"
    "Date of birth: 1980-01-01   Phone: +1 404 555 0100\n"
    "Loan number: TEST-001   Amount: $250,000.00   Term: 360 months\n"
    "Signed on November 2, 2026 at the lender’s of­fice; pay‑ment by auto-\n"  # noqa: RUF001  (typographic characters on purpose)
    "matic debit. Account 0001-2222-3333.\n"
)


# --- Rule 1: the quote is on the named page ------------------------------------------------------


@pytest.mark.parametrize(
    "quote",
    [
        "Borrower: Jane Testperson",
        "borrower:   JANE   testperson",  # case and spacing
        "Jane Testperson Date of birth",  # across a line break
        "the lender's office",  # a typographic apostrophe and a soft hyphen on the page
        "pay-ment by",  # a non-breaking hyphen on the page is a plain one
        "by automatic debit",  # a hyphen at a line break, joined
        "by auto- matic debit",  # and not joined
        "by auto-matic debit",
    ],
)
def test_a_quote_that_is_on_the_page_is_found(quote: str) -> None:
    assert quote_on_page(quote, PAGE)


@pytest.mark.parametrize(
    "quote",
    [
        "Borrower: John Testperson",
        "Amount: $350,000.00",
        # A hyphen inside a line is part of the word: only "pay-ment" is on the page.
        "payment by",
        "",
        "   ",
    ],
)
def test_a_quote_that_is_not_on_the_page_is_not(quote: str) -> None:
    assert not quote_on_page(quote, PAGE)


def test_normalising_folds_what_the_rule_names() -> None:
    assert (
        grounding.normalise("  “Quoted” —  TEXT\n\twith spaces ") == '"quoted" - text with spaces'  # noqa: RUF001  (typographic characters on purpose)
    )
    # NFKC: a ligature and full-width digits are their plain forms.
    assert grounding.normalise("oﬃce １２") == "office 12"  # noqa: RUF001  (a ligature and full-width digits on purpose)


# --- Rule 2: the quote confirms the value --------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "value", "quote"),
    [
        ("text", "Jane Testperson", "Borrower: JANE TESTPERSON"),
        ("date", "1980-01-01", "Date of birth: 1980-01-01"),
        ("date", "2026-11-02", "Signed on November 2, 2026"),
        ("date", "2026-11-02", "Signed 2 Nov 2026"),
        ("date", "2026-11-02", "Date: 11/02/2026"),
        ("date", "2026-11-02", "Date: 02/11/2026"),  # read both ways round
        ("date", "1999-03-04", "DOB 3/4/99"),
        ("amount", "250000.00", "Amount: $250,000.00"),
        ("amount", "250000", "Amount: $250,000.00"),
        ("amount", "-1000.00", "Deductions: ($1,000.00)"),
        ("amount", "6.125", "Rate 6.125%"),
        ("integer", "360", "Term: 360 months"),
        ("code", "TEST-001", "Loan number: test 001"),
        ("code", "000122223333", "Account 0001-2222-3333"),
        ("code", "+14045550100", "Phone: +1 (404) 555.0100"),
    ],
)
def test_a_value_its_quote_shows_is_confirmed(kind: str, value: str, quote: str) -> None:
    assert confirms(kind, value, quote)


@pytest.mark.parametrize(
    ("kind", "value", "quote"),
    [
        ("text", "John Testperson", "Borrower: Jane Testperson"),
        ("date", "1980-01-02", "Date of birth: 1980-01-01"),
        ("date", "11/02/2026", "Date: 11/02/2026"),  # not the form asked for: nothing to compare
        ("date", "2026-02-30", "Date: 02/30/2026"),  # not a date at all
        ("amount", "350000.00", "Amount: $250,000.00"),
        ("amount", "a lot", "Amount: $250,000.00"),
        ("integer", "360.5", "Term: 360.5 months"),
        ("integer", "36", "Term: 360 months"),
        ("code", "TEST-002", "Loan number: TEST-001"),
        ("code", "", "Loan number: TEST-001"),
        ("text", "", "anything"),
    ],
)
def test_a_value_its_quote_does_not_show_is_not(kind: str, value: str, quote: str) -> None:
    assert not confirms(kind, value, quote)


def test_grounded_needs_both_rules() -> None:
    assert grounded("amount", "250000.00", "Amount: $250,000.00", PAGE)
    # The quote confirms the value and is not on the page: invented with its own evidence.
    assert not grounded("amount", "999.00", "Amount: $999.00", PAGE)
    # The quote is on the page and does not show the value.
    assert not grounded("amount", "999.00", "Amount: $250,000.00", PAGE)


def test_an_unknown_kind_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="unknown kind"):
        confirms("colour", "red", "red")


# --- The text-layer flag (decision 5) ------------------------------------------------------------


def test_the_text_layer_flag_is_same_absent_or_nothing() -> None:
    assert text_layer_match("Borrower: Jane Testperson", PAGE) == "same"
    assert text_layer_match("NAME: JANE TESTPERSON", "a stamped line only") == "absent"
    # A page that kept no text layer has no flag at all.
    assert text_layer_match("Borrower: Jane Testperson", None) is None


# --- Values on their way to the database (questions A and B) -------------------------------------


def test_a_sensitive_value_is_cut_to_its_last_four_characters() -> None:
    assert masked("123-45-6789") == "6789"
    assert masked("D000-1111-2222") == "2222"
    assert masked("AB 12 cd") == "12cd"
    # Too short for four characters to hide anything: nothing is kept.
    assert masked("1234") == "" and masked("12") == "" and masked("") == ""


def test_text_is_cleaned_before_it_is_sent() -> None:
    # PostgreSQL's JSON type refuses a NUL; control characters go, spacing collapses.
    assert clean("Jane\x00 Test\x07person\n\n  Jr.", 100) == "Jane Test person Jr."
    assert clean("x" * 50, 10) == "x" * 10
    assert clean(" \n\t\x00 ", 10) is None
    assert json_text('a "quoted" value') == '"a \\"quoted\\" value"'
