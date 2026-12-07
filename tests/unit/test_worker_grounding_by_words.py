"""A quote compared by its words (owner, 2026-12-03; `grounding.quote_by_words`).

The rule, in one sentence: **a quote is on its page when its words and numbers are, in the
same order and with nothing between them, a run of the page's words and numbers; only
punctuation, the style of a quotation mark, a hyphen at a line's end and spacing are
ignored, and every number must be written exactly as the page writes it.**

Why: on a real document a value the page prints was flagged because its quote confirmed the
value and was not on the page character for character. How the quote differed could not be
read, so this is not shown to have grounded that value; it grounds the kind of difference
that punctuation makes, and no other.

Rule 2 is untouched: the value must be in the quote as before. Every text here is made up.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import AMOUNT, INTEGER, TEXT
from assay_workers.worker import grounding
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, reads_the_package
from tests.unit.test_pipeline_step6 import World, review_reasons
from tests.unit.test_worker_extract_fixes import grounding_rows, one
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    fields_object,
    package,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

PAGE = (
    "PROMISSORY NOTE\n"
    "Borrower: Example Holdings LLC (the “Borrower”)\n"
    "Principal: $25,000.00 Interest Rate: 9.75%\n"
    "Late charge 1000 Net change (500) Balance -250.00\n"
    "Payment due on the first day of each month, begin-\n"
    "ning May 1, 2026; see the Note's terms.\n"
)


def by_words_only(quote: str, page: str = PAGE) -> bool:
    """On the page by its words, and not as written."""
    return (
        grounding.quote_by_words(quote, page)
        and grounding.quote_on_page(quote, page)
        and not grounding.quote_as_written(quote, page)
    )


def refused(quote: str, page: str = PAGE) -> bool:
    return not (
        grounding.quote_as_written(quote, page)
        or grounding.quote_by_words(quote, page)
        or grounding.quote_on_page(quote, page)
    )


# --- What a text is compared as -------------------------------------------------------------------


def test_a_text_is_its_words_and_each_number_as_it_is_written() -> None:
    assert grounding.pieces("Principal: $25,000.00; Interest Rate - 9.75% (fixed).") == [
        "principal",
        "$25,000.00",
        "interest",
        "rate",
        "9.75%",
        "fixed",
    ]
    assert grounding.pieces("Net change (500), balance -250.00, units 1,000, 3-5 days") == [
        "net",
        "change",
        "(500)",
        "balance",
        "-250.00",
        "units",
        "1,000",
        "3",
        "5",
        "days",
    ]
    # Spacing after a currency sign, a comma after the last digit and a bracket on one side
    # only are punctuation. A dash that does not touch its number is punctuation too.
    assert grounding.pieces("$ 500, (see 12 below) Total - 40") == [
        "$500",
        "see",
        "12",
        "below",
        "total",
        "40",
    ]
    assert grounding.pieces(" ,.-\n“”") == []


# --- What is ignored ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quote",
    [
        # Punctuation the page does not have, or has and the quote does not.
        "Borrower, Example Holdings, LLC",
        "Principal $25,000.00; Interest Rate 9.75%",
        "Payment due on the first day of each month beginning May 1 2026",
        "see the Note s terms",
        # A quotation mark the quote leaves out, or writes in another style with a comma.
        "Example Holdings LLC the Borrower",
        "Example Holdings LLC, the 'Borrower'",
        # Spacing and line breaks.
        "Interest Rate:9.75%\nLate charge   1000",
        # A hyphen at a line's end, joined.
        "each month, beginning; May 1, 2026",
    ],
)
def test_punctuation_quotation_marks_line_end_hyphens_and_spacing_are_ignored(quote: str) -> None:
    assert by_words_only(quote)


def test_a_quote_that_is_on_the_page_as_written_is_not_counted_as_by_words() -> None:
    quote = "Principal: $25,000.00 Interest Rate: 9.75%"
    assert grounding.quote_as_written(quote, PAGE) and grounding.quote_on_page(quote, PAGE)
    assert not by_words_only(quote)
    # The style of a quotation mark alone was never a difference: rule 1 as first built
    # already compares both sides with plain marks.
    assert grounding.quote_as_written('Example Holdings LLC (the "Borrower")', PAGE)


def test_an_apostrophe_parts_two_words_so_a_word_run_together_is_another_word() -> None:
    """Known, and on the safe side: the page's "Note's" is the words "note" and "s". A quote
    that writes "Notes" has another word, and is refused."""
    assert refused("see the Notes terms")
    assert by_words_only("see the Note s terms")


# --- Every number exactly as written --------------------------------------------------------------


@pytest.mark.parametrize(
    ("quote", "why"),
    [
        ("Late charge, 1,000", "a comma inside a number the page prints without one"),
        ("Principal; $25000.00", "the page's comma left out of the number"),
        ("Principal; $25,000", "the page's decimals left out"),
        ("Principal; $25,000.000", "a digit more"),
        ("Interest Rate; 9,75%", "a decimal comma for the page's point"),
        ("Interest Rate; 9.75", "the percent sign left out"),
        ("Interest Rate; 9.750%", "a digit more"),
        ("Principal; 25,000.00", "the currency sign left out"),
        ("Net change; 500", "brackets on both sides are a negative, and are left out"),
        ("Net change; -500", "a minus for the page's brackets"),
        ("Balance; 250.00", "the minus left out"),
        ("Late charge; (1000)", "brackets the page does not have"),
        ("Late charge; $1000", "a currency sign the page does not have"),
        ("beginning May 01; 2026", "a leading zero the page does not have"),
    ],
)
def test_a_number_written_any_other_way_than_the_page_writes_it_is_refused(
    quote: str, why: str
) -> None:
    assert refused(quote), why


def test_the_same_numbers_as_the_page_writes_them_pass() -> None:
    for quote in (
        "Late charge; 1000",
        "Principal; $25,000.00",
        "Interest Rate; 9.75%",
        "Net change; (500)",
        "Balance; -250.00",
        "Principal; $ 25,000.00",  # spacing after the sign is spacing
    ):
        assert by_words_only(quote), quote


# --- The same order, with nothing between ---------------------------------------------------------


@pytest.mark.parametrize(
    "quote",
    [
        "Holdings Example LLC",  # another order
        "Borrower: Example LLC",  # a word of the page left out between two
        "Borrower: Example Holdings Group LLC",  # a word the page does not have
        "Principal: $25,000.00 Late charge 1000",  # two places of the page joined
        "PROMISSORY NOTE Principal",  # two lines that do not follow each other
        "Borrower: Exemple Holdings LLC",  # another spelling
        "Borrower: Example Holding LLC",  # part of a word
        "",
        " ,.- ",
    ],
)
def test_words_in_another_order_left_out_added_or_joined_from_two_places_are_refused(
    quote: str,
) -> None:
    assert refused(quote)


def test_it_takes_time_in_proportion_to_the_text() -> None:
    """It runs over text from uploaded documents: the piece pattern has no nested repeat."""
    assert "+)+" not in grounding._PIECE.pattern and "*)*" not in grounding._PIECE.pattern
    hostile = "(" * 20_000 + "$" * 20_000 + "1," * 20_000 + "-" * 20_000
    assert len(grounding.pieces(hostile)) >= 1
    assert not grounding.quote_by_words("1,1,1 x", hostile)


# --- Rule 2 is untouched --------------------------------------------------------------------------


def test_the_value_must_still_be_in_the_quote() -> None:
    quote = "Principal; $25,000.00"
    assert by_words_only(quote)
    assert grounding.grounded(AMOUNT, "25000.00", quote, PAGE)
    # On the page by its words, and it shows another amount: not grounded.
    assert not grounding.grounded(AMOUNT, "52000.00", quote, PAGE)
    assert not grounding.grounded(
        TEXT, "Sample Holdings LLC", "Borrower, Example Holdings LLC", PAGE
    )
    assert not grounding.grounded(INTEGER, "1001", "Late charge; 1000", PAGE)


def test_the_text_layer_flag_is_as_it_was() -> None:
    """Not part of the decision: the flag for a page read by OCR still compares as written."""
    assert grounding.text_layer_match("Late charge 1000", PAGE) == grounding.SAME
    assert grounding.text_layer_match("Late charge; 1000", PAGE) == grounding.ABSENT
    assert grounding.text_layer_match("Late charge; 1000", None) is None


# --- Through the step -----------------------------------------------------------------------------


def worded_page() -> list[list[str]]:
    pages = package()[:1]
    pages[0] += [
        "Mailing address:",
        "200 Sample Avenue Suite 9",
        "Sampletown, EX 00001",
        "Units ordered 1000",
    ]
    return pages


def three_fields(call: Call) -> dict[str, Any]:
    return {
        "fields": [
            # As written.
            one("applicant_name", "Jane Testperson", "Borrower: Jane Testperson"),
            # The two printed lines joined with a comma the page does not have, in the quote
            # and in the value alike: on the page by its words, and it holds the value.
            one(
                "applicant_address",
                "200 Sample Avenue Suite 9, Sampletown, EX 00001",
                "200 Sample Avenue Suite 9, Sampletown, EX 00001",
            ),
            # A comma inside a number the page prints without one: still refused.
            one("loan_term_months", "1000", "Units ordered 1,000"),
        ]
    }


@requires_db
def test_a_quote_found_by_its_words_grounds_its_value_by_the_quote_and_is_counted(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(worded_page()))
    models = reads_the_package(record_loan_application=three_fields)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"

    # Grounded by its quote: the two rules held, so it carries no "looser check" note.
    assert grounding_rows(w, doc_id) == {
        "applicant_name": ("Jane Testperson", True, "quote", False),
        "applicant_address": (
            "200 Sample Avenue Suite 9, Sampletown, EX 00001",
            True,
            "quote",
            False,
        ),
        "loan_term_months": ("1000", False, None, False),
    }
    stored = {f["name"]: f for f in fields_object(w, b, doc_id)["parts"][0]["fields"]}
    assert {
        name: (f["quote_on_page"], f["quote_by_words"], f["value_in_quote"])
        for name, f in stored.items()
    } == {
        "applicant_name": (True, False, True),
        "applicant_address": (True, True, True),
        "loan_term_months": (False, False, True),
    }
    result = detail(w, doc_id, "extract")
    assert result["fields_quote_by_words"] == 1 and type(result["fields_quote_by_words"]) is int
    assert result["fields_quote_not_on_page"] == 1
    assert result["fields_grounded_loosely"] == 0
    assert (result["review"], result["notes"]) == (["ungrounded_value"], [])
    assert "ungrounded_value" in review_reasons(w, doc_id)
    # The event names no field and holds no quote.
    assert "Sample Avenue" not in repr(result) and "applicant_address" not in repr(result)
