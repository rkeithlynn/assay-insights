"""A condition that stands in another sentence than its term (owner, 2026-12-28): both
sentences are quoted, code checks each on its page, and every number is in one of them. Also
here: "error" and "mistake" only where a quote has the word, and which pages a statement that
was left out was about. Every page is made up."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from assay_api import summary
from assay_schemas import summary as rules

FEES = (
    "FEES\n"
    "A document fee of $60.00 is paid at signing.\n"
    "An application fee of $15.00 is paid at signing. It is paid back if the loan is not made.\n"
    "You may dispute an error on a statement within 60 days.\n"
    "A mistake in the balance is put right at no charge.\n"
)
LATE = "LATE PAYMENTS\nA late charge of $20.00 is added after the 15th day.\n"
WAIVER = "MORE ABOUT CHARGES\nThe late charge is not taken the first time.\n"
APPLICATION = "An application fee of $15.00 is paid at signing."
PAID_BACK = "It is paid back if the loan is not made."
DOCUMENT = "A document fee of $60.00 is paid at signing."
CHARGE = "A late charge of $20.00 is added after the 15th day."
FIRST = "The late charge is not taken the first time."
ERROR = "You may dispute an error on a statement within 60 days."


def given(text: str, *places: tuple[int, str], topic: str = "costs", label: str = "D1") -> Any:
    return rules.StatementIn.model_validate(
        {
            "topic": topic,
            "text": text,
            "places": [{"document": label, "page": p, "quote": q} for p, q in places],
        }
    )


def judge(*statements: Any) -> summary.Judged:
    doc = summary.Doc(1, uuid.UUID(int=1), "made-up.pdf", {1: FEES, 2: LATE, 3: WAIVER})
    return summary.judged(list(statements), [doc])


# --- Both sentences --------------------------------------------------------------------------

JOINED = "An application fee of $15.00 is paid at signing, and it is paid back if no loan is made."


def test_a_term_and_its_condition_from_two_sentences_are_one_statement() -> None:
    [kept] = judge(given(JOINED, (1, APPLICATION), (1, PAID_BACK))).kept
    assert kept.text == JOINED
    assert [(p.page, p.quote) for p in kept.places] == [(1, APPLICATION), (1, PAID_BACK)]


def test_the_condition_may_stand_on_another_page() -> None:
    text = "A late charge of $20.00 is added after the 15th day, but not the first time."
    [kept] = judge(given(text, (2, CHARGE), (3, FIRST))).kept
    assert [p.page for p in kept.places] == [2, 3]


def test_a_number_may_be_in_either_quote_and_must_be_in_one() -> None:
    assert len(judge(given(JOINED, (1, PAID_BACK), (1, APPLICATION))).kept) == 1
    # With the condition's sentence alone nothing shows the amount.
    assert judge(given(JOINED, (1, PAID_BACK))).dropped == {"number_not_in_quotes": 1}
    other = JOINED.replace("$15.00", "$60.00")
    both = judge(given(other, (1, APPLICATION), (1, PAID_BACK)))
    assert both.dropped == {"number_not_in_quotes": 1}


def test_each_quote_is_checked_on_its_page_by_itself() -> None:
    altered = "It is paid back whenever the borrower asks."
    result = judge(given(JOINED, (1, APPLICATION), (1, altered)))
    assert result.kept == [] and result.dropped == {"not_grounded": 1}


def test_a_condition_joined_to_another_term_is_not_caught_by_code() -> None:
    """**A known limit, held here so that nobody takes the check for more than it is.** Both
    sentences are on the page and every number is in one of them, so code shows a statement
    that gives the document fee the application fee's condition. What keeps this from
    happening is the instructions; 0 of 60 in each of the two made-up sets measured."""
    wrong = "The document fee of $60.00 is paid back if the loan is not made."
    assert [s.text for s in judge(given(wrong, (1, DOCUMENT), (1, PAID_BACK))).kept] == [wrong]
    assert "A condition that belongs to another term is never joined" in summary.SYSTEM


def test_the_instructions_ask_for_both_sentences() -> None:
    for words in (
        "write one statement that says both",
        "each as a place of its own with its own quote",
        "Join two sentences only when the second speaks of the same term",
        "Every number, date and name a statement writes is in one of its own quotes.",
    ):
        assert words in summary.SYSTEM


# --- "Error" and "mistake" -------------------------------------------------------------------


@pytest.mark.parametrize("word", ["error", "mistake"])
def test_the_word_may_stand_only_where_a_quote_has_the_same_word(word: str) -> None:
    text = f"The borrower may dispute an {word}."
    assert rules.forbidden_word(text) == word
    assert rules.forbidden_word(text, ["You may dispute a charge."]) == word
    assert rules.forbidden_word(text, [f"You may dispute an {word}."]) is None
    assert rules.forbidden_word(text, ["Nothing.", f"An {word.upper()} is put right."]) is None
    # Another word that holds it is not the same word, nor is the other of the two.
    assert rules.forbidden_word(text, [f"Any {word}s are put right.", f"un{word}"]) == word
    other = {"error": "mistake", "mistake": "error"}[word]
    assert rules.forbidden_word(text, [f"You may dispute an {other}."]) == word


def test_a_quoted_error_carries_no_other_forbidden_word_with_it() -> None:
    quote = ["An error is a concern and a discrepancy."]
    assert rules.forbidden_word("An error is a concern.", quote) == "concern"
    assert rules.forbidden_word("A concern about an error.", quote) == "concern"
    for word in rules.FORBIDDEN_WORDS:
        said = rules.forbidden_word(f"This is {word}.", [f"This is {word}."])
        assert said == (None if word in rules.QUOTED_WORDS else word)
    assert set(rules.QUOTED_WORDS) == {"error", "mistake"}


def test_the_right_to_dispute_an_error_is_shown_and_a_report_of_one_is_not() -> None:
    right = "The borrower may dispute an error on a statement within 60 days."
    report = "There is an error in the late charge."
    result = judge(given(right, (1, ERROR)), given(report, (2, CHARGE)))
    assert [s.text for s in result.kept] == [right]
    assert result.dropped == {"wording": 1}


# --- The pages of a statement that was left out ------------------------------------------------


def test_each_statement_left_out_has_its_reason_and_its_pages_in_page_order() -> None:
    kept = given(JOINED, (1, APPLICATION), (1, PAID_BACK))
    result = judge(
        given("The late charge is $20.00, but not the first time.", (3, FIRST), (2, FIRST)),
        given("A late charge of $20.00 is a fair charge.", (2, CHARGE)),
        kept,
        kept,
        given("Something that is not there.", (2, "words that are on no page")),
    )
    assert [(one.reason, one.pages) for one in result.lost] == [
        ("duplicate", ((1, 1),)),
        ("not_grounded", ((1, 2),)),
        ("wording", ((1, 2),)),
        ("number_not_in_quotes", ((1, 3),)),
    ]
    assert sum(result.dropped.values()) == len(result.lost)


def test_a_condition_left_out_has_its_page() -> None:
    result = judge(given("The borrower may dispute a statement.", (1, ERROR)))
    assert [(one.reason, one.pages) for one in result.lost] == [("condition_left_out", ((1, 1),))]


@pytest.mark.parametrize(("label", "page"), [("D9", 1), ("D1", 9), ("the note", 1)])
def test_a_page_that_is_not_there_is_not_named(label: str, page: int) -> None:
    [lost] = judge(given("The fee is paid.", (page, "no such words"), label=label)).lost
    assert (lost.reason, lost.pages) == ("not_grounded", ())


def test_what_is_kept_of_a_statement_left_out_has_none_of_its_words() -> None:
    result = judge(given("Mia should pay the $60.00 fee.", (1, DOCUMENT)))
    assert set(vars(result.lost[0])) == {"reason", "pages"}
    assert "Mia" not in repr(result.lost) and "fee" not in repr(result.lost)
