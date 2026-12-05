"""A number in brackets: a negative, or a restatement (owner, 2026-12-01).

Seen on a made-up note like the owner's own: "twenty-five thousand dollars ($25,000.00)" did
not confirm 25000.00, and "twelve (12) months" did not confirm 12, because the grounding
check read every number in brackets as an accounting negative. Legal documents write amounts
and periods this way, so a printed amount was flagged "not found on the page".

The rule:

- a number in brackets is a restatement, and not a negative, only where the words just
  before it spell that same number; between them only cents as a fraction of a hundred,
  "dollar(s)", and "percent" or "per cent" may stand;
- a bracketed number with no number words just before it stays a negative, as in a table of
  amounts;
- **a sign is never changed**: the stored value keeps the sign the model gave, and a value
  and a quote that disagree in sign are not confirmed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import AMOUNT, CODE, DATE, FORMS, INTEGER, TEXT
from assay_workers.worker import extract, grounding, normal
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import reads_the_package
from tests.unit.test_pipeline_step6 import World, doc
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    field_rows,
    note,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

AMOUNT_IN_WORDS = "the principal amount of twenty-five thousand dollars ($25,000.00)"

RESTATED = [
    # A period: the words just before the bracket spell the same number.
    (INTEGER, "12", "within the preceding twelve (12) months"),
    (INTEGER, "60", "within sixty (60) days of the notice"),
    (INTEGER, "1", "for one (1) year"),
    (INTEGER, "120", "one hundred twenty (120) monthly payments"),
    (INTEGER, "120", "one hundred and twenty (120) monthly payments"),
    (INTEGER, "45", "forty-five (45) days"),
    # An amount in words, then the same amount in brackets.
    (AMOUNT, "25000.00", AMOUNT_IN_WORDS),
    (AMOUNT, "25000.00", "Twenty-five Thousand & 00/100 Dollars ($25,000.00)"),
    (AMOUNT, "25000.00", "TWENTY-FIVE THOUSAND AND NO/100 DOLLARS ($25,000.00)"),
    (AMOUNT, "1250.50", "one thousand two hundred fifty and 50/100 dollars ($1,250.50)"),
    (AMOUNT, "2500000", "two million five hundred thousand dollars ($2,500,000)"),
    (AMOUNT, "1000", "one thousand dollars (1,000)"),
    # B1 to B3 (owner, 2026-12-02): the three percentages left this list. A percentage in
    # brackets is that number without this rule: `PERCENTAGES`, below, has them.
]


@pytest.mark.parametrize(("kind", "value", "quote"), RESTATED)
def test_a_number_in_brackets_after_the_words_that_spell_it_is_that_number(
    kind: str, value: str, quote: str
) -> None:
    assert grounding.confirms(kind, value, quote)
    # Never its negative: the brackets say the number again, they do not negate it.
    assert not grounding.confirms(kind, f"-{value}", quote)
    # And it is the rule that decided, which is counted.
    assert grounding.confirmed_by_restatement(kind, value, quote)


NEGATIVE = [
    # A table of amounts: no number words before the bracket.
    (AMOUNT, "1000.00", "Deductions: (1,000.00)"),
    (AMOUNT, "2500.00", "Net loss ($2,500.00)"),
    (AMOUNT, "75.00", "Less discount (75.00)"),
    # B4 (owner, 2026-12-02): "Change (6%)" left this list. Brackets around a percentage do
    # not make it a negative: `PERCENTAGES`, below.
    (INTEGER, "12", "(12)"),
    (INTEGER, "40", "Variance (40) units"),
    # Words that spell another number: not a restatement.
    (INTEGER, "13", "within the preceding twelve (13) months"),
    (AMOUNT, "52000.00", "twenty-five thousand dollars ($52,000.00)"),
    (AMOUNT, "25000.50", "twenty-five thousand dollars ($25,000.50)"),
    (AMOUNT, "25000.00", "twenty-five thousand and 50/100 dollars ($25,000.00)"),
    (AMOUNT, "6", "interest at five percent (6%) per year"),
    (AMOUNT, "6.5", "six percent (6.5%)"),
    # Number words that are not just before the bracket.
    (INTEGER, "12", "twelve payments were missed (12)"),
    (AMOUNT, "1000.00", "Section twelve. Adjustments (1,000.00)"),
    (AMOUNT, "1000.00", "one of the following: (1,000.00)"),
    (INTEGER, "30", "thirty calendar (30) days"),
    (AMOUNT, "5.00", "five euros (5.00)"),
    # A number word inside another word is no number word.
    (INTEGER, "10", "often (10)"),
    (INTEGER, "8", "weight (8)"),
    (INTEGER, "1", "someone (1)"),
    # "and" by itself spells nothing.
    (INTEGER, "5", "terms and (5)"),
]


@pytest.mark.parametrize(("kind", "value", "quote"), NEGATIVE)
def test_any_other_number_in_brackets_stays_a_negative(kind: str, value: str, quote: str) -> None:
    assert not grounding.confirms(kind, value, quote)
    assert grounding.confirms(kind, f"-{value}", quote)
    assert not grounding.confirmed_by_restatement(kind, value, quote)
    assert not grounding.confirmed_by_restatement(kind, f"-{value}", quote)


@pytest.mark.parametrize(
    ("kind", "value", "quote"),
    [
        (INTEGER, "12", "twelve 12 months"),
        (INTEGER, "360", "Term: 360 months"),
        (AMOUNT, "25000.00", "Principal $25,000.00"),
        (AMOUNT, "6.125", "Interest rate: 6.125%"),
        (AMOUNT, "-1000.00", "Balance: -1,000.00"),
    ],
)
def test_a_number_with_no_brackets_is_read_as_before_and_is_no_restatement(
    kind: str, value: str, quote: str
) -> None:
    assert grounding.confirms(kind, value, quote)
    assert not grounding.confirmed_by_restatement(kind, value, quote)


def test_only_an_amount_or_a_whole_number_can_be_a_restatement() -> None:
    quote = "twelve (12) months"
    for kind in (TEXT, CODE, DATE):
        assert not grounding.confirmed_by_restatement(kind, "12", quote)
    assert not grounding.confirmed_by_restatement(INTEGER, "twelve", quote)


# --- No sign is ever changed -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "value", "quote", "stored"),
    [
        # A restatement: the value the model gave, with the page's own decimals.
        (AMOUNT, "25000.00", AMOUNT_IN_WORDS, "25000.00"),
        (AMOUNT, "25000", AMOUNT_IN_WORDS, "25000.00"),
        (AMOUNT, "6", "six percent (6%)", "6"),
        (INTEGER, "12", "twelve (12) months", "12"),
        # A negative: as today.
        (AMOUNT, "(1,000.00)", "Deductions: (1,000.00)", "-1000.00"),
        (AMOUNT, "-1000", "Deductions: (1,000.00)", "-1000.00"),
        # B5 (owner, 2026-12-02): the value "(6%)" left this list. It is stored as 6:
        # `test_a_percentage_in_brackets_is_stored_as_the_number_it_shows`.
        # The model's sign and the quote's disagree: the model's own value is stored, in its
        # own sign, and the quote does not confirm it. Nothing is flipped to make them agree.
        (AMOUNT, "1000", "Deductions: (1,000.00)", "1000"),
        (AMOUNT, "-25000", AMOUNT_IN_WORDS, "-25000"),
        (INTEGER, "-12", "twelve (12) months", "-12"),
    ],
)
def test_the_stored_value_keeps_the_sign_the_model_gave(
    kind: str, value: str, quote: str, stored: str
) -> None:
    kept = normal.stored(kind, value, quote, None)
    assert (kept.value, kept.reason) == (stored, None)
    # Its sign is the sign of what the model wrote, whatever the quote says.
    assert kept.value.startswith("-") is (value.startswith(("-", "(")))


def test_a_value_and_a_quote_that_disagree_in_sign_are_not_confirmed() -> None:
    assert not grounding.confirms(AMOUNT, "1000", "Deductions: (1,000.00)")
    assert not grounding.confirms(AMOUNT, "-25000", AMOUNT_IN_WORDS)
    assert not grounding.confirms(INTEGER, "-12", "twelve (12) months")


def test_the_pages_own_decimals_are_read_from_a_restatement_without_its_brackets() -> None:
    def tokens(text: str) -> list[str]:
        return [token.strip() for token in grounding.number_tokens(text)]

    assert tokens(AMOUNT_IN_WORDS) == ["$25,000.00"]
    assert tokens("Deductions: (1,000.00)") == ["(1,000.00)"]
    assert tokens("six percent (6%) and Change (7%)") == ["6%", "(7%)"]
    # A percent sign with no bracket after it is not part of the number, as before.
    assert tokens("Interest rate: 6.125%") == ["6.125"]


# --- The step: counted, and no longer flagged --------------------------------------------------


def field(name: str, value: str, quote: str) -> dict[str, Any]:
    return {"name": name, "value": value, "page": 1, "confidence": 0.9, "quote": quote}


@requires_db
def test_an_amount_restated_in_brackets_is_grounded_counted_and_not_flagged(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    page = [
        *note(),
        "LOAN APPLICATION",
        "Borrower: Pia Testperson",
        "Borrower promises to pay the principal amount of twenty-five thousand dollars "
        "($25,000.00) within twelve (12) months.",
        "Adjustments (1,000.00)",
    ]
    doc_id, b, job = start(w, pdf([page]))
    answer = {
        "fields": [
            field("applicant_name", "Pia Testperson", "Borrower: Pia Testperson"),
            field("loan_amount", "25000.00", "twenty-five thousand dollars ($25,000.00)"),
            field("loan_term_months", "12", "within twelve (12) months"),
            # A table's negative given as a positive: the quote does not confirm it.
            field("monthly_income", "1000.00", "Adjustments (1,000.00)"),
        ]
    }
    models = reads_the_package(record_loan_application=lambda call: answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    rows = {r[1]: (r[2], r[4]) for r in field_rows(w, doc_id)}
    assert rows == {
        "applicant_name": ("Pia Testperson", True),
        "loan_amount": ("25000.00", True),
        "loan_term_months": ("12", True),
        "monthly_income": ("1000.00", False),
    }
    result = detail(w, doc_id, "extract")
    assert result["fields_restated"] == 2
    assert (result["fields_flagged"], result["review"]) == (1, ["ungrounded_value"])
    assert doc(w, doc_id)[0] == "needs_review"


def test_the_count_is_of_fields_the_rule_decided() -> None:
    """`Found.restated` is set only where the quote confirms the value and would not without
    the rule: a plain number beside the bracketed one decides by itself."""
    spec = FORMS["loan_application"]
    assert "restated" in {f.name for f in __import__("dataclasses").fields(extract.Found)}
    assert spec.kinds["loan_amount"] == AMOUNT
    both = "Principal $25,000.00: twenty-five thousand dollars ($25,000.00)"
    assert grounding.confirms(AMOUNT, "25000.00", both)
    assert not grounding.confirmed_by_restatement(AMOUNT, "25000.00", both)


# --- A percentage in brackets is not a negative (owner, 2026-12-02) ----------------------------
#
# Seen on the owner's own document after the deploy of 2026-12-02: a rate printed as a
# percentage in brackets after a label, with no number words before it, was flagged "Not
# found on the page". Reading "(6%)" as a negative was accepted on 2026-12-01 and was wrong.

PERCENTAGES = [
    # After a label, with no number words: the case that was flagged.
    (AMOUNT, "6.000", "Interest Rate (6.000%)"),
    (AMOUNT, "6", "Change (6%)"),
    (AMOUNT, "12.5", "Annual percentage rate: (12.5%)"),
    # After the words that spell it: the same number, as before.
    (AMOUNT, "6", "interest at six percent (6%) per year"),
    (AMOUNT, "6", "interest at six per cent (6%) per year"),
    (AMOUNT, "12", "twelve percent (12.00%)"),
]


@pytest.mark.parametrize(("kind", "value", "quote"), PERCENTAGES)
def test_brackets_around_a_percentage_do_not_make_it_a_negative(
    kind: str, value: str, quote: str
) -> None:
    assert grounding.confirms(kind, value, quote)
    assert not grounding.confirms(kind, f"-{value}", quote)
    # It is that number by itself, so the restatement rule did not decide and is not counted.
    assert not grounding.confirmed_by_restatement(kind, value, quote)


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        ("6", "interest at five percent (6%) per year"),
        ("6.5", "six percent (6.5%)"),
        ("6", "sixty per cent (6%)"),
    ],
)
def test_number_words_that_spell_another_number_still_fail_a_percentage(
    value: str, quote: str
) -> None:
    """The words say one number and the brackets another: the brackets do not confirm theirs."""
    assert not grounding.confirms(AMOUNT, value, quote)
    assert not grounding.confirmed_by_restatement(AMOUNT, value, quote)


@pytest.mark.parametrize(
    ("kind", "value", "quote"),
    [
        (AMOUNT, "1000.00", "Deductions: (1,000.00)"),
        (AMOUNT, "2500.00", "Net loss ($2,500.00)"),
        (INTEGER, "12", "(12)"),
        (INTEGER, "40", "Variance (40) units"),
    ],
)
def test_brackets_around_an_amount_or_a_plain_number_are_a_negative_as_before(
    kind: str, value: str, quote: str
) -> None:
    assert not grounding.confirms(kind, value, quote)
    assert grounding.confirms(kind, f"-{value}", quote)


@pytest.mark.parametrize(
    ("value", "quote", "stored"),
    [
        ("(6%)", "Change (6%)", "6"),
        ("(6.000%)", "Interest Rate (6.000%)", "6.000"),
        ("6", "Interest Rate (6.000%)", "6.000"),
        # A minus sign is still a minus sign, and brackets around an amount still a negative.
        ("-6%", "Change -6%", "-6"),
        ("(1,000.00)", "Deductions: (1,000.00)", "-1000.00"),
    ],
)
def test_a_percentage_in_brackets_is_stored_as_the_number_it_shows(
    value: str, quote: str, stored: str
) -> None:
    kept = normal.stored(AMOUNT, value, quote, None)
    assert (kept.value, kept.reason) == (stored, None)


@requires_db
def test_a_rate_printed_in_brackets_after_a_label_is_grounded_and_not_flagged(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    page = [*note(), "LOAN APPLICATION", "Borrower: Pia Testperson", "Interest Rate (6.000%)"]
    doc_id, b, job = start(w, pdf([page]))
    answer = {
        "fields": [
            field("applicant_name", "Pia Testperson", "Borrower: Pia Testperson"),
            field("interest_rate", "6.000", "Interest Rate (6.000%)"),
        ]
    }
    models = reads_the_package(record_loan_application=lambda call: answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    rows = {r[1]: (r[2], r[4]) for r in field_rows(w, doc_id)}
    assert rows["interest_rate"] == ("6.000", True)
    result = detail(w, doc_id, "extract")
    assert (result["fields_flagged"], result["review"]) == (0, [])
    # Not by the restatement rule: there are no number words here.
    assert result["fields_restated"] == 0
    assert doc(w, doc_id)[0] == "ready"
