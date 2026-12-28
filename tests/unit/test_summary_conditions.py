"""Two faults the owner found in a summary (2026-12-28), held here: a number or a date that a
statement's own quoted words do not show, and a condition or a right that they hold and the
statement leaves out. Every page is made up."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest

from assay_api import summary
from assay_schemas import summary as rules

# The form of the owner's document in kind: each row of values stands over its row of labels.
FORM = (
    "AUTOMATIC PAYMENT AUTHORIZATION\n"
    "000000048 000123456048 12\n"
    "Routing number Account number Payment day of month\n"
    "November 11, 2026 December 12, 2026\n"
    "Date of authorization First payment date\n"
    "I authorize the Lender to debit the account above on each payment date until the loan is "
    "paid in full or I revoke this authorization.\n"
)
LABELS = "Routing number Account number Payment day of month"
DEBIT = (
    "I authorize the Lender to debit the account above on each payment date until the loan is "
    "paid in full or I revoke this authorization."
)
NOTE = "PROMISSORY NOTE\nThe Borrower is Mia Testperson. The Lender is Cobalt Harbor Lending.\n"


def given(topic: str, text: str, *quotes: str, page: int = 1) -> Any:
    return rules.StatementIn.model_validate(
        {
            "topic": topic,
            "text": text,
            "places": [{"document": "D1", "page": page, "quote": q} for q in quotes],
        }
    )


def judge(*statements: Any, page: str = FORM) -> summary.Judged:
    doc = summary.Doc(1, uuid.UUID(int=1), "made-up.pdf", {1: page, 2: NOTE})
    return summary.judged(list(statements), [doc])


# --- A number or a date must be in the statement's own quoted words --------------------------


@pytest.mark.parametrize("day", ["12th", "11th"])
def test_a_day_that_only_stands_near_the_quoted_labels_is_not_shown(day: str) -> None:
    """The owner's statement 5. The day stands on the page, a row away from the quoted labels;
    the 11th is another field's, and would have passed as readily."""
    result = judge(given("payments", f"The payment day is the {day} of the month.", LABELS))
    assert result.kept == []
    assert result.dropped == {"number_not_in_quotes": 1}


def test_the_same_day_is_shown_when_a_quote_holds_it() -> None:
    both_rows = "000000048 000123456048 12\n" + LABELS
    assert len(judge(given("payments", "The payment day is the 12th.", both_rows)).kept) == 1
    two_places = given("payments", "The payment day is the 12th.", LABELS, "000123456048 12")
    assert len(judge(two_places).kept) == 1


@pytest.mark.parametrize(
    ("text", "quote", "shown"),
    [
        ("The payment is $462.71.", "payments of $462.71 each", True),
        ("The payment is $462.17.", "payments of $462.71 each", False),
        # A number is one whole: neither half of an amount is a number of its own.
        ("There are 71 payments.", "payments of $462.71 each", False),
        ("The payment is $462.", "payments of $462.71 each", False),
        ("The amount is $18,500.", "the amount of $18,500.00", True),
        ("The amount is $18500.00.", "the amount of $18,500", True),
        ("There are forty-eight payments.", "48 monthly payments", True),
        ("There are 48 payments.", "forty-eight (48) payments", True),
        ("Notice is ten days.", "with 30 days of notice", False),
        ("The fee is for the 1st payment.", "for the first returned payment", True),
        ("It ends December 15, 2026.", "ends on Dec. 15, 2026", True),
        # The day and the year alone do not make the date.
        ("It ends November 15, 2026.", "ends on December 15, 2026", False),
        ("The account ends in 6048.", "account 000123456048", True),
        # The end of a longer number counts only from four digits.
        ("The account ends in 048.", "account 000123456048", False),
        ("One payment is due.", "a payment is due", True),
        ("No number at all.", "", True),
    ],
)
def test_a_number_is_compared_whole_with_the_quoted_words(
    text: str, quote: str, shown: bool
) -> None:
    assert summary.numbers_shown(text, [quote]) is shown


# --- A condition the quoted words hold --------------------------------------------------------


def test_a_term_stated_without_its_end_and_its_right_is_not_shown() -> None:
    """The owner's statement 3."""
    bare = "The lender may debit the account on each payment date."
    result = judge(given("payments", bare, DEBIT))
    assert result.kept == []
    assert result.dropped == {"condition_left_out": 1}


def test_half_of_an_until_a_or_b_is_not_enough() -> None:
    half = "The lender may debit the account on each payment date until the loan is paid in full."
    assert judge(given("payments", half, DEBIT)).dropped == {"condition_left_out": 1}
    whole = half[:-1] + " or the borrower revokes the authorization."
    assert [s.text for s in judge(given("payments", whole, DEBIT)).kept] == [whole]


def test_a_quote_cut_at_the_end_of_a_line_is_read_on_to_its_sentences_end() -> None:
    cut = "I authorize the Lender to debit the account above on each payment date"
    assert summary.to_its_end(cut, FORM) == DEBIT
    bare = given("payments", "The lender may debit the account on each payment date.", cut)
    assert judge(bare).dropped == {"condition_left_out": 1}


def test_a_forms_next_label_is_never_taken_for_more_of_a_quote() -> None:
    assert summary.to_its_end("First payment date", FORM) == "First payment date"
    assert summary.to_its_end("words that are not there", FORM) == "words that are not there"
    assert summary.to_its_end("", FORM) == ""


@pytest.mark.parametrize(
    ("quote", "bare", "whole"),
    [
        (
            "Interest is 9% unless a payment is late.",
            "Interest is 9%.",
            "Interest is 9% unless a payment is late.",
        ),
        (
            "A fee of $20 applies except for the first return.",
            "A fee of $20 applies.",
            "A fee of $20 applies, except for the first return.",
        ),
        (
            "The rate changes only if the index changes.",
            "The rate changes.",
            "The rate changes only if the index changes.",
        ),
        (
            "The rate is never higher than 18%.",
            "The documents set a rate.",
            "The rate is at most 18%.",
        ),
        (
            "The Borrower may cancel within 3 days.",
            "The borrower has a loan.",
            "The borrower may cancel within 3 days.",
        ),
        (
            "The Borrower may repay the loan early at any time.",
            "The borrower repays the loan.",
            "The borrower may repay the loan early.",
        ),
        (
            "Paper copies are sent without charge.",
            "Paper copies are sent.",
            "Paper copies are sent without charge.",
        ),
        ("Insurance is optional.", "The documents name insurance.", "Insurance is optional."),
    ],
)
def test_each_kind_of_condition(quote: str, bare: str, whole: str) -> None:
    assert summary.left_out(bare, [quote])
    assert not summary.left_out(whole, [quote])


def test_a_statement_that_only_names_a_party_may_leave_the_condition_to_another() -> None:
    names = given("parties", "The documents name the lender.", DEBIT)
    whole = given(
        "payments",
        "The lender may debit the account until the loan is paid in full or the borrower "
        "revokes the authorization.",
        DEBIT,
    )
    assert judge(names, whole).dropped == {}
    # With no other statement that says it, or for a term of its own, it is not shown.
    assert judge(names).dropped == {"condition_left_out": 1}
    term = given("payments", "The lender may debit the account.", DEBIT)
    assert judge(term, whole).dropped == {"condition_left_out": 1}


def test_a_role_word_from_another_page_is_no_unknown_name_and_a_name_still_is() -> None:
    text = "The lender may debit the account until the loan is paid or the Borrower revokes it."
    assert len(judge(given("payments", text, DEBIT)).kept) == 1
    # A person's name on another page of the document does not count, as before.
    named = text.replace("the Borrower", "Mia Testperson")
    assert judge(given("payments", named, DEBIT)).dropped == {"name_not_on_page": 1}


@pytest.mark.parametrize(
    "text",
    [
        "The price is good through January 9, 2027.",
        "The offer is Good until December 18, 2026.",
        "The rate lock is good for 30 days.",
        "The rate lock is good for thirty days.",
        "The quote is good for a year.",
        "The quote is good for one week.",
    ],
)
def test_good_that_says_how_long_something_holds_is_no_opinion(text: str) -> None:
    assert rules.forbidden_word(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "The loan is good for the borrower.",
        "This is good for you.",
        "The rate is good for a borrower.",
        "The rate is good for one borrower.",
        "This is a good rate.",
        "The terms are good.",
        # The allowed words do not carry another "good" with them.
        "The price is good through January 9, 2027, which is good for the borrower.",
        "The price is good until May and it is a good price.",
    ],
)
def test_any_other_good_is_still_an_opinion(text: str) -> None:
    assert rules.forbidden_word(text) == "good"


def test_an_end_date_the_page_calls_good_through_is_shown() -> None:
    page = "ORDER FORM\nThe price on this form is good through January 9, 2027.\n"
    text = "The price on the form is good through January 9, 2027."
    quote = "The price on this form is good through January 9, 2027."
    assert [s.text for s in judge(given("dates", text, quote), page=page).kept] == [text]


def test_the_checks_take_time_in_proportion_to_hostile_words() -> None:
    hostile = ("may " * 40_000) + ("until " * 5_000) + ("1," * 40_000) + ("x " * 40_000)
    began = time.monotonic()
    summary.numbers_shown("The payment is $1.00 until 2026.", [hostile])
    summary.left_out("The loan ends until then, cancelled early.", [hostile])
    summary.to_its_end("may may", hostile)
    assert time.monotonic() - began < 5


def test_the_instructions_ask_for_conditions_and_whole_quotes() -> None:
    assert rules.WORDING_VERSION == 2
    for words in (
        "A statement keeps every condition, limit, exception, end date and right",
        "Never state a term and leave its condition out",
        "The quote is the whole sentence the statement rests on",
        "if you cannot tell which value belongs to a label, do not write that statement",
    ):
        assert words in summary.SYSTEM
