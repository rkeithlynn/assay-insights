"""The stored form of an extracted value (owner, 2026-11-30; `assay_workers.worker.normal`).

Values stay text, so the form each kind is written in is what later reporting converts. A
kind's stored form does not change without a decision: if a line of this table has to
change, that is the decision.
"""

from __future__ import annotations

import pytest

from assay_schemas.extraction import (
    AMOUNT,
    CODE,
    DATE,
    INTEGER,
    PERCENT,
    STORED_FORM,
    TEXT,
    in_stored_form,
)
from assay_workers.worker import normal
from assay_workers.worker.context import DAY_FIRST, MONTH_FIRST
from assay_workers.worker.normal import DATE_ORDER_UNCLEAR, VALUE_AS_WRITTEN, stored

# With the stack's default date order set to month first, as dev has it.
# kind, what the model wrote, the page's wording, what is stored, why if not in form.
RULES: list[tuple[str, str, str, str, str | None]] = [
    # --- Dates: YYYY-MM-DD ---------------------------------------------------------------
    (DATE, "2026-10-15", "Pay period: 2026-10-01 to 2026-10-15", "2026-10-15", None),
    (DATE, "October 15, 2026", "dated October 15, 2026", "2026-10-15", None),
    (DATE, "15 October 2026", "on 15 October 2026", "2026-10-15", None),
    (DATE, "Oct. 15, 2026", "Oct. 15, 2026", "2026-10-15", None),
    (DATE, "10/15/2026", "Due 10/15/2026", "2026-10-15", None),  # no 15th month
    (DATE, "15.10.2026", "am 15.10.2026", "2026-10-15", None),
    (DATE, "2026-10-15", "Due 10/15/2026", "2026-10-15", None),
    (DATE, "20261015", "to 2026-10-15", "2026-10-15", None),
    (DATE, "2026-10-15T00:00:00", "to 2026-10-15", "2026-10-15", None),
    (DATE, "2026-10-15 14:05:00+00:00", "to 2026-10-15", "2026-10-15", None),
    (DATE, "2026-5-5", "dated 05/05/2026", "2026-05-05", None),  # both readings are one date
    # The quote does not show the date at all: the stored form is still the form (and the
    # grounding check, not this one, says it is not on the page).
    (DATE, "2026-10-15", "no date here", "2026-10-15", None),
    # --- A date in numbers alone is read in the default order: month first ---------------
    (DATE, "2026-03-04", "dated 03/04/2026", "2026-03-04", None),
    # The model chose day first. The page's wording and the default decide, not the model.
    (DATE, "2026-04-03", "dated 03/04/2026", "2026-03-04", None),
    (DATE, "03/04/2026", "dated 03/04/2026", "2026-03-04", None),
    (DATE, "3.4.2026", "am 3.4.2026", "2026-03-04", None),
    (DATE, "03/04/2026", "no date here", "2026-03-04", None),
    # A date that reads only one way is read that way, whatever the default.
    (DATE, "13/04/2026", "dated 13/04/2026", "2026-04-13", None),
    (DATE, "2026-04-13", "dated 13/04/2026", "2026-04-13", None),
    # And one the page also writes in words is that date.
    (DATE, "2026-04-03", "dated 03/04/2026 (3 April 2026)", "2026-04-03", None),
    # --- A century is never guessed ------------------------------------------------------
    (DATE, "2026-10-15", "Signed 10/15/26", "10/15/26", VALUE_AS_WRITTEN),
    (DATE, "10/15/26", "Signed 10/15/26", "10/15/26", VALUE_AS_WRITTEN),
    # --- Not a date this check can read --------------------------------------------------
    (DATE, "mid October", "mid October", "mid October", VALUE_AS_WRITTEN),
    (DATE, "2026-13-40", "2026-13-40", "2026-13-40", VALUE_AS_WRITTEN),
    (DATE, "2026-10-15 or 2026-10-16", "x", "2026-10-15 or 2026-10-16", VALUE_AS_WRITTEN),
    (DATE, "October 2026", "October 2026", "October 2026", VALUE_AS_WRITTEN),
    # --- Amounts: digits, a point, a leading minus; the decimals the page shows ----------
    (AMOUNT, "250000.00", "Amount: $250,000.00", "250000.00", None),
    (AMOUNT, "$250,000.00", "Amount: $250,000.00", "250000.00", None),
    (AMOUNT, "250,000", "Amount: $250,000.00", "250000.00", None),
    (AMOUNT, "250000", "Amount: $250,000.00", "250000.00", None),
    # No precision is invented: the page shows none.
    (AMOUNT, "250000.00", "Amount: $250,000", "250000", None),
    (AMOUNT, "96000.00", "Her annual salary is $96,000.", "96000", None),
    (AMOUNT, "0.5", "a fee of 0.50", "0.50", None),
    # A negative amount, however the page writes it.
    (AMOUNT, "(1,000.00)", "Deductions: (1,000.00)", "-1000.00", None),
    (AMOUNT, "-1000", "Deductions: (1,000.00)", "-1000.00", None),
    (AMOUNT, "-$1,000.00", "less -$1,000.00", "-1000.00", None),
    # A percentage is its number: never divided by a hundred.
    (AMOUNT, "6.125%", "Rate: 6.125%", "6.125", None),
    (AMOUNT, "6.125", "Rate: 6.125%", "6.125", None),
    (AMOUNT, "6.125 %", "Rate: 6.125 %", "6.125", None),
    # The page does not show the number: the model's own decimals stand.
    (AMOUNT, "999.00", "Amount: $250,000.00", "999.00", None),
    # --- Not an amount this check can read: stored as written ----------------------------
    (AMOUNT, "1.000,00", "Betrag 1.000,00", "1.000,00", VALUE_AS_WRITTEN),
    (AMOUNT, "1,5", "1,5", "1,5", VALUE_AS_WRITTEN),
    (AMOUNT, "EUR 1,000.00", "EUR 1,000.00", "EUR 1,000.00", VALUE_AS_WRITTEN),
    (AMOUNT, "about 5000", "about 5000", "about 5000", VALUE_AS_WRITTEN),
    (AMOUNT, "1000.00-", "1000.00-", "1000.00-", VALUE_AS_WRITTEN),
    (AMOUNT, "(1000.00", "(1000.00", "(1000.00", VALUE_AS_WRITTEN),
    (AMOUNT, "a lot", "a lot", "a lot", VALUE_AS_WRITTEN),
    # --- Whole numbers: digits -----------------------------------------------------------
    (INTEGER, "360", "Term: 360 months", "360", None),
    (INTEGER, "360.0", "Term: 360 months", "360", None),
    (INTEGER, "1,200", "1,200 units", "1200", None),
    (INTEGER, "-3", "-3", "-3", None),
    # A unit is never taken off or converted: "30 years" is not 30 of a field's months.
    (INTEGER, "360 months", "Term: 360 months", "360 months", VALUE_AS_WRITTEN),
    (INTEGER, "30 years", "Term: 30 years", "30 years", VALUE_AS_WRITTEN),
    (INTEGER, "360.5", "360.5", "360.5", VALUE_AS_WRITTEN),
    (INTEGER, "three", "three", "three", VALUE_AS_WRITTEN),
    # --- Text and codes: as the page writes them -----------------------------------------
    (TEXT, "DRIVER LICENSE", "DRIVER LICENSE", "DRIVER LICENSE", None),
    (
        TEXT,
        "100 Example Street, Atlanta, GA 30301",
        "x",
        "100 Example Street, Atlanta, GA 30301",
        None,
    ),
    (CODE, "+1 404 555 0100", "Phone: +1 404 555 0100", "+1 404 555 0100", None),
    (CODE, "D000-1111-2222", "License number: D000-1111-2222", "D000-1111-2222", None),
]


@pytest.mark.parametrize(("kind", "wrote", "page", "kept", "reason"), RULES)
def test_a_value_is_stored_in_its_kinds_form_or_as_written_and_flagged(
    kind: str, wrote: str, page: str, kept: str, reason: str | None
) -> None:
    result = stored(kind, wrote, page, MONTH_FIRST)
    assert (result.value, result.reason) == (kept, reason)


# The same pages under the other default, and under none.
ORDERS: list[tuple[str | None, str, str, str, str | None]] = [
    (DAY_FIRST, "2026-03-04", "dated 03/04/2026", "2026-04-03", None),
    (DAY_FIRST, "03/04/2026", "dated 03/04/2026", "2026-04-03", None),
    (DAY_FIRST, "10/15/2026", "Due 10/15/2026", "2026-10-15", None),  # reads one way only
    # No default set: nothing is chosen. The page's wording is stored, and flagged.
    (None, "2026-03-04", "dated 03/04/2026", "03/04/2026", DATE_ORDER_UNCLEAR),
    (None, "2026-04-03", "dated 03/04/2026", "03/04/2026", DATE_ORDER_UNCLEAR),
    (None, "03/04/2026", "dated 03/04/2026", "03/04/2026", DATE_ORDER_UNCLEAR),
    (None, "3.4.2026", "am 3.4.2026", "3.4.2026", DATE_ORDER_UNCLEAR),
    (None, "03/04/2026", "no date here", "03/04/2026", DATE_ORDER_UNCLEAR),
    # ... but a date that reads one way needs no default.
    (None, "13/04/2026", "dated 13/04/2026", "2026-04-13", None),
    (None, "2026-03-04", "dated 03/04/2026 (March 4, 2026)", "2026-03-04", None),
    (None, "2026-10-15", "Due 10/15/2026", "2026-10-15", None),
    # A two-digit year stays as written under any default.
    (DAY_FIRST, "2026-10-15", "Signed 10/15/26", "10/15/26", VALUE_AS_WRITTEN),
    (None, "2026-10-15", "Signed 10/15/26", "10/15/26", VALUE_AS_WRITTEN),
]


@pytest.mark.parametrize(("order", "wrote", "page", "kept", "reason"), ORDERS)
def test_a_date_in_numbers_is_read_in_the_default_order_and_not_guessed_without_one(
    order: str | None, wrote: str, page: str, kept: str, reason: str | None
) -> None:
    result = stored(DATE, wrote, page, order)
    assert (result.value, result.reason) == (kept, reason)


def test_the_date_order_is_one_of_two_or_none() -> None:
    with pytest.raises(ValueError, match="date order"):
        stored(DATE, "2026-10-15", "x", "year_first")
    assert stored(DATE, "2026-10-15", "x").value == "2026-10-15"  # no order asked: none set


def test_whatever_is_not_flagged_is_in_its_kinds_stored_form() -> None:
    """The guarantee reporting will rest on: for a date, an amount or a whole number, a value
    either matches its kind's form or carries a reason."""
    for kind, wrote, page, _kept, _reason in RULES:
        result = stored(kind, wrote, page, MONTH_FIRST)
        if result.reason is None:
            assert in_stored_form(kind, result.value), (kind, wrote, result.value)
        elif kind in STORED_FORM:
            # Stored as written means exactly that: the page's words or the model's.
            assert (
                result.value in (wrote, *page.casefold().split()) or result.value in page.casefold()
            )


def test_the_three_forms_are_these_and_text_and_codes_have_none() -> None:
    assert {kind: pattern.pattern for kind, pattern in STORED_FORM.items()} == {
        DATE: r"\d{4}-\d{2}-\d{2}",
        AMOUNT: r"-?\d+(?:\.\d+)?",
        INTEGER: r"-?\d+",
        # Q11 (owner, 2026-12-06): a rate or percentage, the page's number.
        PERCENT: r"-?\d+(?:\.\d+)?",
    }
    for value in ("2026-10-15", "250000.00", "-1000.00", "6.125", "360", "-3"):
        assert any(in_stored_form(kind, value) for kind in STORED_FORM)
    for kind, value in (
        (DATE, "10/15/2026"),
        (DATE, "2026-10-15T00:00:00"),
        (DATE, "20261015"),
        (AMOUNT, "$250,000.00"),
        (AMOUNT, "250,000"),
        (AMOUNT, "6.125%"),
        (AMOUNT, "(1000.00)"),
        (INTEGER, "360.0"),
        (INTEGER, "360 months"),
    ):
        assert not in_stored_form(kind, value), (kind, value)
    assert in_stored_form(TEXT, "anything at all") and in_stored_form(CODE, "+1 404 555 0100")


def test_the_two_reasons_are_codes_the_review_list_can_carry() -> None:
    assert (normal.DATE_ORDER_UNCLEAR, normal.VALUE_AS_WRITTEN) == (
        "date_order_unclear",
        "value_as_written",
    )
