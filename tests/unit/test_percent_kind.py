"""A sixth kind of value: a rate or percentage (owner, 2026-12-05). Made-up values only.

A general form had no name for a rate: one model left every rate out, as its instructions
say for a value no name fits, and another recorded it as an amount of money. Now:

- the kind `percent`: **the page's number as written, never divided by a hundred**, with
  the decimals the page shows (`7.25` for "7.25%");
- a general form has the name `rate`, and a loan application's `interest_rate` is of the
  kind (it was an amount);
- **the quote must show the number as a percentage**: a percent sign after it, or the word
  percent or per cent. A bare number and an amount of money confirm no rate;
- a row written before this (schema version 1, `interest_rate` as an amount) is left as it
  is: its stored form is one the new kind has too.

A kind's stored form does not change without a decision: this one is the owner's.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, get_args

import pytest

from assay_api.routes import documents
from assay_schemas import extraction
from assay_schemas.extraction import (
    AMOUNT,
    FORMS,
    GENERAL_FORM,
    LOAN_APPLICATION,
    PERCENT,
    in_stored_form,
    strict_schema,
)
from assay_workers.worker import extract, grounding, normal
from assay_workers.worker.pagetext import PageTexts


@pytest.mark.parametrize(
    ("value", "quote", "shown"),
    [
        ("7.25", "Interest rate: 7.25%", True),
        ("7.25", "Interest rate: 7.25 %", True),
        ("7.25", "at a rate of 7.25 percent per year", True),
        ("7.25", "at a rate of 7.25 Per Cent per year", True),
        ("6.000", "Interest Rate (6.000%)", True),
        ("6", "Interest Rate (6.000%)", True),
        ("6", "interest at six percent (6%) per year", True),
        ("-2.5", "Change: -2.5%", True),
        ("12", "Late charge 12% of the payment", True),
        # A bare number, an amount of money, another unit: no rate.
        ("7.25", "Interest rate: 7.25", False),
        ("7.25", "Rate (%): 7.25", False),
        ("7.25", "Fee: $7.25", False),
        ("7.25", "7.25 points", False),
        # Another number's percentage.
        ("7.25", "Interest rate: 17.25%", False),
        ("7.25", "Interest rate: 7.255%", False),
        ("7.25", "Interest rate: 1.7.25%", False),
        # Words that spell another number before the brackets: as for every bracketed number.
        ("6", "interest at five percent (6%) per year", False),
        # Not a number at all.
        ("prime plus two", "prime plus two percent", False),
    ],
)
def test_the_quote_must_show_the_number_as_a_percentage(
    value: str, quote: str, shown: bool
) -> None:
    assert grounding.confirms(PERCENT, value, quote) is shown


def test_a_rate_is_never_confirmed_as_an_amount_was() -> None:
    """What changes for `interest_rate`: a quote with the bare number confirmed it as an
    amount, and confirms no rate."""
    assert grounding.confirms(AMOUNT, "7.25", "Interest rate: 7.25")
    assert not grounding.confirms(PERCENT, "7.25", "Interest rate: 7.25")
    # And the looser check does nothing for the kind, as for every number.
    assert not grounding.looser(PERCENT, "7.25", "Interest rate: 7.25", "Interest rate: 7.25")


@pytest.mark.parametrize(
    ("value", "quote", "stored", "reason"),
    [
        ("7.25", "Interest rate: 7.25%", "7.25", None),
        ("7.25%", "Interest rate: 7.25%", "7.25", None),
        ("7.25 percent", "a rate of 7.25 percent", "7.25", None),
        ("7.25 per cent", "a rate of 7.25 per cent", "7.25", None),
        # The decimals are the page's, not the model's.
        ("6", "Interest Rate (6.000%)", "6.000", None),
        ("6.0", "Interest rate: 6%", "6", None),
        ("(6.000%)", "Interest Rate (6.000%)", "6.000", None),
        ("-2.5%", "Change: -2.5%", "-2.5", None),
        # The quote does not show it as a percentage: the model's own writing stands (and
        # the value is not grounded, which is the grounding check's to say).
        ("7.250", "Interest rate: 7.25", "7.250", None),
        # Never divided by a hundred, and never multiplied: what the model wrote, as a number.
        ("0.0725", "Interest rate: 7.25%", "0.0725", None),
        # Not one number: as the page writes it, and flagged.
        ("prime plus 2%", "prime plus 2%", "prime plus 2%", "value_as_written"),
        ("7.25% to 9%", "7.25% to 9%", "7.25% to 9%", "value_as_written"),
        ("seven percent", "seven percent", "seven percent", "value_as_written"),
    ],
)
def test_the_stored_form_is_the_pages_number_and_never_a_fraction(
    value: str, quote: str, stored: str, reason: str | None
) -> None:
    kept = normal.stored(PERCENT, value, quote)
    assert (kept.value, kept.reason) == (stored, reason)
    assert in_stored_form(PERCENT, kept.value) is (reason is None)


def test_the_kinds_stored_form_is_digits_with_a_point_and_no_sign() -> None:
    assert "percent" in get_args(extraction.Kind)
    for good in ("7.25", "6.000", "6", "-2.5", "100"):
        assert in_stored_form(PERCENT, good)
    for bad in ("7.25%", "7.25 percent", "7,25", "", "0.0725%", "1e2"):
        assert not in_stored_form(PERCENT, bad)


def test_the_two_names_of_the_kind_and_no_other() -> None:
    of_kind = {
        (form, name)
        for form, spec in FORMS.items()
        for name, kind in spec.kinds.items()
        if kind == PERCENT
    }
    assert of_kind == {(LOAN_APPLICATION, "interest_rate"), (GENERAL_FORM, "rate")}
    general = FORMS[GENERAL_FORM]
    assert "rate" in general.repeatable and "rate" not in general.sensitive
    # The tool a model is offered names it; an amount of money keeps its own name.
    names = strict_schema(general.model)["properties"]["fields"]["items"]["properties"]["name"]
    assert names["enum"] == ["title", "party", "date", "amount", "rate", "reference_number"]
    # The schemas' version went up with the names.
    assert extraction.SCHEMA_VERSION == "2"


def test_the_instructions_ask_for_the_number_and_a_quote_that_shows_the_sign() -> None:
    for form, name in ((LOAN_APPLICATION, "interest_rate"), (GENERAL_FORM, "rate")):
        note = extract.FIELD_NOTES[form][name]
        assert "the number alone (7.25 for 7.25%)" in note
        assert "a quote that shows its percent sign or the word percent" in note
    assert "Never an amount of money" in extract.FIELD_NOTES[GENERAL_FORM]["rate"]
    assert "- rate: " in extract.instructions(FORMS[GENERAL_FORM])


@pytest.fixture
def texts(tmp_path: Path) -> Iterator[PageTexts]:
    page = "\n".join(
        [
            "PROMISSORY NOTE",
            "Principal: $48,500.00",
            "Interest Rate: 7.250%",
            "Late charge: 5 percent of the payment",
            "Default rate 18.00",
        ]
    )
    store = PageTexts.from_pages(
        [{"page": 1, "source": "native", "text": page}], tmp_path / "page.jsonl"
    )
    yield store
    store.close()


def general(texts: PageTexts, **given: Any) -> extract.Found:
    spec = FORMS[GENERAL_FORM]
    base = {"page": 1, "confidence": 0.9, "label": "Rate"}
    raw = spec.model.model_validate({"fields": [base | given]}).fields[0]  # type: ignore[attr-defined]
    found = extract._found(spec, texts, raw, None, (1,))
    assert found is not None
    return found


def test_a_general_forms_rate_is_stored_as_the_pages_number_and_grounded_by_its_sign(
    texts: PageTexts,
) -> None:
    rate = general(texts, name="rate", value="7.25", quote="Interest Rate: 7.250%")
    assert (rate.value, rate.grounded, rate.as_written) == ("7.250", True, None)
    worded = general(texts, name="rate", value="5", quote="Late charge: 5 percent")
    assert (worded.value, worded.grounded) == ("5", True)
    # A bare number on the page: kept, not grounded, and flagged, with why.
    bare = general(texts, name="rate", value="18.00", quote="Default rate 18.00")
    assert (bare.value, bare.grounded, bare.quote_on_page, bare.value_in_quote) == (
        "18.00",
        False,
        True,
        False,
    )
    assert bare.evidence is not None and bare.evidence["why"] == "value_not_in_quote"
    # An amount of money under its own name is as it always was.
    money = general(texts, name="amount", value="48500.00", quote="Principal: $48,500.00")
    assert (money.value, money.grounded) == ("48500.00", True)


def test_rows_already_stored_under_interest_rate_as_an_amount_read_as_they_did() -> None:
    """The owner's expectation: left as they are. Nothing rewrites a stored value, and the
    API reads an old row exactly as before: a plain number is in the new kind's form too,
    and one that was stored as written still says so."""
    as_written = documents._as_written
    assert as_written(LOAN_APPLICATION, "interest_rate", "6.125", False) is False
    assert as_written(LOAN_APPLICATION, "interest_rate", "6", False) is False
    assert as_written(LOAN_APPLICATION, "interest_rate", "6.125%", False) is True
    assert as_written(GENERAL_FORM, "rate: Annual rate", "7.25", False) is False
    assert as_written(GENERAL_FORM, "rate: Annual rate", "prime plus 2%", False) is True
    # The two kinds have one stored form, which is why.
    assert extraction.STORED_FORM[PERCENT].pattern == extraction.STORED_FORM[AMOUNT].pattern
