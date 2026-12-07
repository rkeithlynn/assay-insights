"""The stored form of an extracted value (owner, 2026-11-30).

Extracted values are stored as text, with no typed columns. Later reporting will convert that
text, so the form each kind is written in is part of the contract: **a kind's stored form
does not change without a decision** (`assay_schemas.extraction.STORED_FORM`).

| Kind | Stored as | Examples |
| --- | --- | --- |
| date | `YYYY-MM-DD` | `2026-10-15` for "October 15, 2026", "10/15/2026", "20261015" |
| amount | digits, a point, a leading minus | `250000.00` for "$250,000.00", `-1000.00` |
| whole number | digits, a leading minus | `360` |
| percent | digits, a point, a leading minus; never divided by 100 | `7.25` for "7.25%" |
| text, code | as the page writes it | names, addresses, phone and ID numbers |

What is never done:

- **A date written in numbers alone is read in the stack's default order** (owner,
  2026-11-30; stack config `defaultDateOrder`, `month_first` in dev): "03/04/2026" is stored
  as `2026-03-04`, with no flag, whatever order the model chose for it. A date that reads
  only one way ("13/04/2026") is read that way. **Only if no default is set** is nothing
  chosen: the value is then stored as the page writes it and flagged
  (`date_order_unclear`). The tenant's own date order replaces the default in the
  tenant-level phase.
- **A century is never guessed.** A year of two digits ("10/15/26") is stored as written and
  flagged.
- **No precision is invented.** An amount has the decimals the page shows: "$250,000" is
  `250000` even if the model wrote 250000.00. If the page does not show the number at all,
  the model's own decimals stand (and the value is not grounded).
- **A percentage is its number**: "6.125%" is `6.125`, never 0.06125. The field's name says
  that it is a percentage, and since 2026-12-05 so does its kind (`percent`): the page's
  number with the decimals the page shows, where the page writes it as a percentage.
- **A unit is never taken off or converted**: "360 months" is not a whole number, and "30
  years" is not 30 of anything a field called months could hold. Stored as written, flagged.
- **A value that cannot be read as its kind is stored as written and flagged**
  (`value_as_written`): a date in words this module does not know, an amount in another
  currency's notation or with a comma for its decimals, a number with text around it.

Nothing here decides whether a value is grounded: that still compares the value with the
page's own wording (`grounding`). Nothing here is logged.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from assay_schemas.extraction import AMOUNT, DATE, INTEGER, PERCENT, in_stored_form
from assay_workers.worker import grounding
from assay_workers.worker.context import DATE_ORDERS, DAY_FIRST, MONTH_FIRST

# Reasons for review (recorded on the `extract` event, applied in stage 4).
DATE_ORDER_UNCLEAR = "date_order_unclear"
VALUE_AS_WRITTEN = "value_as_written"

# 2026-10-15 with a time after it: the date is its first part.
_TIME_TAIL = re.compile(r"[t ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?: ?z| ?[+-]\d{2}:?\d{2})?")
_EIGHT_DIGITS = re.compile(r"(\d{4})(\d{2})(\d{2})")
# One number and nothing else: an optional minus or opening bracket, an optional dollar
# sign, digits with or without thousands separators (in threes only), an optional decimal
# part, an optional percent sign, an optional closing bracket.
_NUMBER = re.compile(
    r"(?P<open>[-(])? ?\$? ?(?P<minus>-)?(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?P<part>\.\d+)?"
    r" ?(?P<percent>%)?(?P<close>\))?"
)


@dataclass(frozen=True)
class Stored:
    """What is stored for a value, and why if it is not in its kind's form."""

    value: str
    # None: in its kind's stored form, or of a kind that has none.
    reason: str | None = None


def stored(kind: str, value: str, quote: str, date_order: str | None = None) -> Stored:
    """`value` (as a model wrote it, already cleaned) in its kind's stored form, with the
    page's own wording (`quote`) to settle what the model cannot: an amount's decimals, and
    with `date_order` (the stack's default, or none) the order of a date in numbers."""
    if date_order is not None and date_order not in DATE_ORDERS:
        raise ValueError("not a date order")
    if kind == DATE:
        kept = _date(value, quote, date_order)
    elif kind == AMOUNT:
        kept = _amount(value, quote)
    elif kind == INTEGER:
        kept = _whole(value)
    elif kind == PERCENT:
        kept = _percent(value, quote)
    else:
        return Stored(value)
    if kept.reason is None and not in_stored_form(kind, kept.value):
        # Never reached by the rules above; a stored value is never out of form unflagged.
        return Stored(value, VALUE_AS_WRITTEN)
    return kept


# --- Dates ---------------------------------------------------------------------------------------


def _own_reading(value: str) -> grounding.DateReading | None:
    """The one date `value` is, if it is a date and nothing else."""
    text = grounding.normalise(value)
    eight = _EIGHT_DIGITS.fullmatch(text)
    if eight is not None:
        try:
            day = dt.date(int(eight[1]), int(eight[2]), int(eight[3]))
        except ValueError:
            return None
        return grounding.DateReading(written=text, dates=frozenset({day}))
    readings = grounding.date_readings(text)
    if len(readings) != 1:
        return None
    reading = readings[0]
    rest = text.replace(reading.written, "", 1)
    if not text.startswith(reading.written) or (rest and _TIME_TAIL.fullmatch(rest) is None):
        return None
    return reading


def _read(reading: grounding.DateReading, order: str | None) -> dt.date | None:
    """The one date a reading is: its only one, or the one the default order gives. None if
    it reads two ways and nothing says which."""
    if len(reading.dates) == 1:
        (only,) = reading.dates
        return only
    if order == MONTH_FIRST:
        return reading.month_first
    if order == DAY_FIRST:
        return reading.day_first
    return None


def _date(value: str, quote: str, order: str | None) -> Stored:
    own = _own_reading(value)
    if own is None or not own.full_year:
        return Stored(value, VALUE_AS_WRITTEN)
    # The page's own writing of this date decides, not the order the model chose for it.
    on_page = [r for r in grounding.date_readings(quote) if own.dates & r.dates]
    # A writing that reads one way ("March 4, 2026") settles one that reads two beside it.
    on_page.sort(key=lambda r: len(r.dates))
    for reading in (r for r in on_page if r.full_year):
        day = _read(reading, order)
        if day is None:
            # It reads two ways and no default order is set: nothing is chosen.
            return Stored(reading.written, DATE_ORDER_UNCLEAR)
        return Stored(day.isoformat())
    if on_page:
        # The page shows it only with a year of two digits: its century is not guessed.
        return Stored(on_page[0].written, VALUE_AS_WRITTEN)
    # The quote does not show the date at all (so it is not grounded, and that is the
    # grounding check's to say): the model's own value, read the same way.
    day = _read(own, order)
    if day is None:
        return Stored(value, DATE_ORDER_UNCLEAR)
    return Stored(day.isoformat())


# --- Amounts and whole numbers -------------------------------------------------------------------


def _plain(text: str) -> str | None:
    """One number as digits with a point and a leading minus, its decimals as written. None
    if `text` is not one number and nothing else."""
    match = _NUMBER.fullmatch(text.strip())
    if match is None:
        return None
    bracketed = match["open"] == "(" and match["close"] == ")"
    if (match["open"] == "(") != (match["close"] == ")"):
        return None
    # Brackets make an amount or a plain number a negative, not a percentage (owner,
    # 2026-12-02): "(6.000%)" is 6.
    negative = (
        (bracketed and match["percent"] is None) or match["open"] == "-" or match["minus"] == "-"
    )
    digits = match["whole"].replace(",", "") + (match["part"] or "")
    return ("-" if negative else "") + digits


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _amount(value: str, quote: str) -> Stored:
    plain = _plain(value)
    number = None if plain is None else _number(plain)
    if plain is None or number is None:
        return Stored(value, VALUE_AS_WRITTEN)
    # The decimals the page shows, not the model's: the page's own writing of this number.
    for token in grounding.number_tokens(quote):
        written = _plain(token)
        if written is not None and _number(written) == number:
            return Stored(written)
    return Stored(plain)


# The word a model may write where the page has it: "6.5 percent".
_PERCENT_WORD = re.compile(r" ?(?:percent|per cent)$")


def _percent(value: str, quote: str) -> Stored:
    """A rate or percentage (owner, 2026-12-05): the page's number, never divided by a
    hundred. "7.25%", "7.25 percent" and "7.25" are all `7.25`; brackets around a
    percentage do not make it a negative. The decimals are the page's, where the quote
    writes this number as a percentage; else the model's own stand. Anything that is
    not one number ("prime plus 2%") is stored as written, and flagged."""
    text = grounding.normalise(value)
    worded = _PERCENT_WORD.search(text)
    if worded is not None:
        text = text[: worded.start()] + "%"
    plain = _plain(text)
    number = None if plain is None else _number(plain)
    if plain is None or number is None:
        return Stored(value, VALUE_AS_WRITTEN)
    for found, written in grounding.percentages(grounding.normalise(quote)):
        if found == number:
            return Stored(written)
    return Stored(plain)


def _whole(value: str) -> Stored:
    plain = _plain(value)
    number = None if plain is None else _number(plain)
    if plain is None or number is None or number != number.to_integral_value():
        return Stored(value, VALUE_AS_WRITTEN)
    # 360.0 is 360: a whole number has no decimals to keep.
    return Stored(plain.split(".", 1)[0])
