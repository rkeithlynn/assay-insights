"""The grounding check (owner's decision 4 and question D, 2026-11-28 and 2026-11-29).

Every value a model returns for a form's field carries a short quote. Two things must hold
for the value to count as grounded:

1. **The quote is on the named page.** Both sides are Unicode-normalised (NFKC) and
   case-folded; runs of spacing and line breaks become one space; typographic quotes and
   dashes become plain ones; a hyphen at a line break is tried joined and not joined.
2. **The quote confirms the value.** A text value appears in the quote; a date, an amount or
   a whole number is read from the quote and equals the value; a code matches with spaces,
   hyphens, dots and brackets removed.

A value that fails either is kept, marked not grounded and flagged for review: the check
never changes or drops a value. It is plain code: nothing here calls a model, and nothing
here is logged.

The text-layer flag (decision 5) uses the same normalising: for a page read by OCR that kept
its text layer, whether the quote is in that text layer too.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from assay_schemas.extraction import AMOUNT, CODE, DATE, INTEGER, TEXT

SAME, ABSENT = "same", "absent"

# Typographic characters and their plain forms.
_PLAIN = str.maketrans(
    {
        **dict.fromkeys(map(chr, (0x2018, 0x2019, 0x201A, 0x201B)), "'"),
        **dict.fromkeys(map(chr, (0x201C, 0x201D, 0x201E, 0x201F)), '"'),
        **dict.fromkeys(map(chr, (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212)), "-"),
        chr(0x00AD): "",  # a soft hyphen is not on the page
    }
)
_SPACING = re.compile(r"\s+")
# A hyphen that ends a line: the word may go on in the next one.
_LINE_HYPHEN = re.compile(r"-[ \t]*\r?\n[ \t]*")
_CODE_NOISE = re.compile(r"[\s\-.()\[\]/]")
_NUMBER = re.compile(r"(?<![\w.])[-(]?\$?\s?\d[\d,]*(?:\.\d+)?\)?")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_SLASH_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(?!\d)")
_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_MONTH_FIRST = re.compile(rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b")
_DAY_FIRST = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\.?,?\s+(\d{{4}})\b")


def normalise(text: str) -> str:
    """Rule 1's form of a text: what the page and the quote are compared in."""
    plain = unicodedata.normalize("NFKC", text).translate(_PLAIN)
    return _SPACING.sub(" ", plain.casefold()).strip()


def page_forms(text: str) -> tuple[str, ...]:
    """A page's text in the forms a quote may be found in: with a hyphen at a line break kept
    (the line break becomes a space), kept with no space, and joined."""
    plain = unicodedata.normalize("NFKC", text).translate(_PLAIN)
    forms = [normalise(plain)]
    if _LINE_HYPHEN.search(plain):
        forms.append(normalise(_LINE_HYPHEN.sub("-", plain)))
        forms.append(normalise(_LINE_HYPHEN.sub("", plain)))
    return tuple(dict.fromkeys(forms))


def quote_on_page(quote: str, page_text: str) -> bool:
    wanted = normalise(quote)
    return bool(wanted) and any(wanted in form for form in page_forms(page_text))


def _decimal(text: str) -> Decimal | None:
    cleaned = text.strip().replace("$", "").replace(",", "").replace(" ", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1]
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return -number if negative else number


def _numbers(text: str) -> list[Decimal]:
    found = (_decimal(match.group()) for match in _NUMBER.finditer(text))
    return [number for number in found if number is not None]


def _date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _year(text: str) -> int:
    year = int(text)
    if len(text) == 2:
        # A two-digit year: this century up to thirty years ahead, the last one otherwise.
        year += 2000 if year <= (dt.date.today().year % 100) + 30 else 1900
    return year


@dataclass(frozen=True)
class DateReading:
    """One date as a text writes it, and every date it can be read as."""

    # As the text writes it (case-folded, spacing collapsed).
    written: str
    # Two dates for `03/04/2026`: day first, or month first. Nothing here says which.
    dates: frozenset[dt.date]
    # False for a year of two digits: its century is a guess.
    full_year: bool = True
    # For a date written in numbers alone (03/04/2026): what it is read month first, and
    # day first. None where that reading is no date (13/04/2026 has no month first).
    month_first: dt.date | None = None
    day_first: dt.date | None = None


def date_readings(text: str) -> list[DateReading]:
    """Every date written in a text, in the forms this check knows, each with its readings."""
    lowered = normalise(text)
    found: list[DateReading] = []

    def add(
        written: str,
        dates: list[dt.date | None],
        full_year: bool = True,
        month_first: dt.date | None = None,
        day_first: dt.date | None = None,
    ) -> None:
        real = frozenset(date for date in dates if date is not None)
        if real:
            found.append(
                DateReading(
                    written=written,
                    dates=real,
                    full_year=full_year,
                    month_first=month_first,
                    day_first=day_first,
                )
            )

    for match in _ISO_DATE.finditer(lowered):
        add(match[0], [_date(int(match[1]), int(match[2]), int(match[3]))])
    for match in _SLASH_DATE.finditer(lowered):
        first, second, year = int(match[1]), int(match[2]), _year(match[3])
        month_first, day_first = _date(year, first, second), _date(year, second, first)
        add(
            match[0],
            [month_first, day_first],
            full_year=len(match[3]) == 4,
            month_first=month_first,
            day_first=day_first,
        )
    for match in _MONTH_FIRST.finditer(lowered):
        add(match[0], [_date(int(match[3]), _MONTHS[match[1]], int(match[2]))])
    for match in _DAY_FIRST.finditer(lowered):
        add(match[0], [_date(int(match[3]), _MONTHS[match[2]], int(match[1]))])
    return found


def dates_in(text: str) -> set[dt.date]:
    """Every date a text can be read as. `03/04/2026` is read both ways round: the check asks
    whether the value is one of the readings, not which reading is meant."""
    return {date for reading in date_readings(text) for date in reading.dates}


def number_tokens(text: str) -> list[str]:
    """Every number a text writes, as it writes it (for the stored form's decimals)."""
    return [match.group() for match in _NUMBER.finditer(normalise(text))]


def _code(text: str) -> str:
    return _CODE_NOISE.sub("", normalise(text))


def confirms(kind: str, value: str, quote: str) -> bool:
    """Rule 2: whether `quote` shows `value`, for a value of this kind."""
    if kind == TEXT:
        wanted = normalise(value)
        return bool(wanted) and wanted in normalise(quote)
    if kind == CODE:
        wanted = _code(value)
        return bool(wanted) and wanted in _code(quote)
    if kind == DATE:
        try:
            wanted_date = dt.date.fromisoformat(value.strip())
        except ValueError:
            # Not a date in the form asked for: nothing to compare.
            return False
        return wanted_date in dates_in(quote)
    if kind in (AMOUNT, INTEGER):
        number = _decimal(value)
        if number is None:
            return False
        if kind == INTEGER and number != number.to_integral_value():
            return False
        return any(found == number for found in _numbers(normalise(quote)))
    raise ValueError("unknown kind of value")


def grounded(kind: str, value: str, quote: str, page_text: str) -> bool:
    """Both rules. The value is kept either way: this only says whether it is grounded."""
    return quote_on_page(quote, page_text) and confirms(kind, value, quote)


def text_layer_match(quote: str, text_layer: str | None) -> str | None:
    """`same` or `absent` for a page that kept its text layer beside what OCR read; nothing
    for any other page. Stored and shown; never a reason for review (decision 5)."""
    if text_layer is None:
        return None
    return SAME if quote_on_page(quote, text_layer) else ABSENT
