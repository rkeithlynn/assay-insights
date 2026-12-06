"""The grounding check (owner's decision 4 and question D, 2026-11-28 and 2026-11-29).

Every value a model returns for a form's field carries a short quote. Two things must hold
for the value to count as grounded:

1. **The quote is on the named page.** Both sides are Unicode-normalised (NFKC) and
   case-folded; runs of spacing and line breaks become one space; typographic quotes and
   dashes become plain ones; a hyphen at a line break is tried joined and not joined.
   **As written, or by its words** (owner, 2026-12-03; `quote_by_words`): the quote's
   words and numbers are, in the same order and with nothing between them, a run of
   the page's. Only punctuation, the style of a quotation mark, a hyphen at a line's
   end and spacing are ignored. **A number is compared exactly as it is written**:
   "1,000.00" is not "1000.00", "9,75" is not "9.75", "$25.00" is not "25.00",
   "9.75%" is not "9.75", and "(500)" is not "500".
2. **The quote confirms the value.** A text value appears in the quote; a date, an amount or
   a whole number is read from the quote and equals the value; a code matches with spaces,
   hyphens, dots and brackets removed.

**A number in brackets** (owner, 2026-12-01) is a negative, as in a table of amounts,
unless the words just before it spell that same number ("twelve (12) months", "twenty-five
thousand dollars ($25,000.00)", "six percent (6%)"): then it says the number again and is
read as the number itself (`restated`). No sign is ever changed: the stored value keeps
the sign the model gave, and a value and a quote that disagree in sign are not confirmed.

A value that fails either is kept, marked not grounded and flagged for review: the check
never changes or drops a value. It is plain code: nothing here calls a model, and nothing
here is logged.

The text-layer flag (decision 5) uses the same normalising: for a page read by OCR that kept
its text layer, whether the quote is in that text layer too.

**The looser check** (owner, 2026-12-01, after two values printed on a real page were
flagged). A value the two rules above refuse is still grounded when the page itself shows
it, within these limits, and then carries a note saying so (never a reason for review):

- **A text value** (a name, an address, a title): the rules are applied to words, not
  characters, so punctuation the page does not have (a comma put between two printed lines)
  does not fail. Or, for a value of `MIN_WORDS_FROM_RUNS` words or more: every word of the
  value is on the named page as at most `MAX_RUNS` unbroken runs, in order, with at most
  `MAX_GAP_WORDS` of the page's words between them (an address printed across two lines,
  with another column's line between).
- **A code** (a reference number, an identifier): **never from parts.** A code of
  `MIN_CODE_CHARS` characters or more is grounded when the whole value is one unbroken run
  of the named page, even where the quote is not (a number in a box whose label is in
  another row).
- **A date, an amount and a whole number keep the two rules above**: a short number is on
  every page.

What it still refuses: a value with a word that is not on the page, words in another order,
a value put together from words scattered over the page, a short code, and a code that is
only part of a longer one.
"""

from __future__ import annotations

import bisect
import datetime as dt
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from assay_schemas.extraction import (
    AMOUNT,
    CODE,
    DATE,
    GROUNDED_BY_PAGE,
    GROUNDED_BY_POSITION,
    GROUNDED_BY_QUOTE,
    INTEGER,
    PERCENT,
    TEXT,
)

SAME, ABSENT = "same", "absent"

# How a grounded value was found (`extracted_fields.grounded_by`): by its quote (the two
# rules), or on the page itself (the looser check).
BY_QUOTE, BY_PAGE = GROUNDED_BY_QUOTE, GROUNDED_BY_PAGE
# Or by its place under its label in a header table (`positions.header_pair`).
BY_POSITION = GROUNDED_BY_POSITION

# The looser check's limits (owner, 2026-12-01). Each is held by a test that states it.
MIN_WORDS_FROM_RUNS = 3
MAX_RUNS = 2
MAX_GAP_WORDS = 25
MIN_CODE_CHARS = 6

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
# What may stand between two characters of a code as a page writes it, other than a space.
_CODE_JOIN = r"[\-.()\[\]/]*"
# A word: letters and digits. Punctuation, spacing and line breaks are not part of one.
_WORD = re.compile(r"[^\W_]+")
_LETTER_OR_DIGIT = r"[^\W_]"
# A percent sign is part of the number only where a closing bracket follows it: "(6%)" is
# one number in brackets, and "6.125%" is read as before.
_NUMBER = re.compile(r"(?<![\w.])[-(]?\$?\s?\d[\d,]*(?:\.\d+)?(?:%(?=\)))?\)?")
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


def quote_as_written(quote: str, page_text: str) -> bool:
    """Rule 1 as it was first built: the quote, character for character, in the form
    both sides are compared in (`normalise`)."""
    wanted = normalise(quote)
    return bool(wanted) and any(wanted in form for form in page_forms(page_text))


# A number as a page or a quote writes it, for the comparison by words: its minus or its
# opening bracket, its currency sign, its digits with their commas and its decimal point,
# its percent sign, its closing bracket. A minus counts only where it touches the number:
# in "Total - 500" the dash is punctuation. No nested repeat: it runs over page text.
_WRITTEN_NUMBER = r"(?<![\w.])[-(]?(?:\$\s?)?\d[\d,]*(?:\.\d+)?%?\)?"
_PIECE = re.compile(f"(?P<number>{_WRITTEN_NUMBER})|(?P<word>{_WORD.pattern})")
_TRAILING_COMMAS = re.compile(r",+(?=%?$)")


def _number_piece(token: str) -> str:
    """A number exactly as it is written, without what is punctuation around it: spacing
    after a currency sign, a comma after its last digit, a bracket on one side only.
    Everything else stays: its digits, the commas and the point inside it, a minus,
    brackets on both sides (a negative), a currency sign and a percent sign. So
    "1,000.00" is not "1000.00", "$25.00" is not "25.00", and "(500)" is not "500"."""
    bare = token.replace(" ", "")
    both = bare.startswith("(") and bare.endswith(")")
    core = _TRAILING_COMMAS.sub("", bare.strip("()"))
    return f"({core})" if both else core


def pieces(text: str) -> list[str]:
    """A text as it is compared by words (owner, 2026-12-03): its words, and each number
    exactly as it is written. Punctuation, spacing, line breaks and the style of a
    quotation mark are none."""
    return [
        _number_piece(match[0]) if match["number"] is not None else match[0]
        for match in _PIECE.finditer(normalise(text))
    ]


def quote_by_words(quote: str, page_text: str) -> bool:
    """The quote's words and numbers are, in the same order and with nothing between
    them, a run of the page's. A quote with no word and no number is on no page.
    A hyphen at a line's end is tried joined and not joined, as rule 1 tries it."""
    said = pieces(quote)
    return any(_is_run(said, pieces(form)) for form in page_forms(page_text))


def quote_on_page(quote: str, page_text: str) -> bool:
    """Rule 1: the quote is on the page as written, or by its words."""
    return quote_as_written(quote, page_text) or quote_by_words(quote, page_text)


def _decimal(text: str) -> Decimal | None:
    cleaned = text.strip().replace("$", "").replace(",", "").replace(" ", "")
    bracketed = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    percent = cleaned.endswith("%")
    if percent:
        cleaned = cleaned[:-1]
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    # Brackets make an amount or a plain number a negative. They do not make a percentage
    # one (owner, 2026-12-02): "Rate (6.000%)" is a rate of 6.
    return -number if bracketed and not percent else number


# --- A number in brackets: a negative, or a restatement (owner, 2026-12-01) ------------------
#
# "(1,000.00)" in a table of amounts is a negative. "twelve (12) months" and "twenty-five
# thousand dollars ($25,000.00)" are not: the brackets say again, in digits, the number the
# words just before them spell. Only then is a bracketed number read as the number itself:
# the words must spell that same number, and nothing may stand between them and the bracket
# but cents as a fraction of a hundred, "dollar(s)", and "percent" or "per cent".
#
# No sign is ever changed. This decides only what a quote says. The stored value keeps the
# sign of the value the model gave (`normal`), and a value and a quote that disagree in sign
# are not confirmed, so the field is flagged.

_UNITS = {
    word: value
    for value, word in enumerate(
        (
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        )
    )
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_HUNDRED = "hundred"
_AND = "and"
_NUMBER_WORDS = {*_UNITS, *_TENS, *_SCALES, _HUNDRED, _AND}
# What may stand between the words and the bracket, and nothing else.
_AFTER_WORDS = re.compile(
    r"(?:\s*(?:&|and)?\s*(?P<cents>\d{1,2}|no|xx)\s*/\s*100)?"
    r"\s*(?:dollars?|percent|per\s+cent)?\s*$"
)
# The last word of a text, with nothing after it but spacing, a comma or a hyphen, and no
# letter or digit just before it (so "often" is not "ten").
_LAST_WORD = re.compile(r"(?<![^\W_])([a-z]+)[\s,-]*$")


def _spelled_before(text: str) -> tuple[int, int | None] | None:
    """The whole number the words at the end of `text` spell, and the cents written after
    them as a fraction of a hundred, if any. None if the text does not end in number words."""
    tail = _AFTER_WORDS.search(text)
    if tail is None:
        return None
    cents = tail["cents"]
    words: list[str] = []
    end = tail.start()
    while True:
        last = _LAST_WORD.search(text, 0, end)
        if last is None or last[1] not in _NUMBER_WORDS:
            break
        words.insert(0, last[1])
        end = last.start(1)
    while words and words[0] == _AND:
        words.pop(0)
    while words and words[-1] == _AND:
        words.pop()
    if not words:
        return None
    total = group = 0
    for word in words:
        if word == _AND:
            continue
        if word in _UNITS:
            group += _UNITS[word]
        elif word in _TENS:
            group += _TENS[word]
        elif word == _HUNDRED:
            group = (group or 1) * 100
        else:
            total += (group or 1) * _SCALES[word]
            group = 0
    return total + group, None if cents is None else (0 if cents in ("no", "xx") else int(cents))


def _bracketed(token: str) -> Decimal | None:
    """The number inside a token that is a number in brackets, or None if it is not one."""
    cleaned = token.strip().replace("$", "").replace(",", "").replace(" ", "")
    if not (cleaned.startswith("(") and cleaned.endswith(")")):
        return None
    try:
        number = Decimal(cleaned.strip("()").removesuffix("%"))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def restated(text: str, start: int, token: str) -> bool:
    """Whether the bracketed number `token`, which begins at `start` in `text`, says again in
    digits the number the words just before it spell. `text` is in the form the two sides
    are compared in (`normalise`)."""
    number = _bracketed(token)
    if number is None:
        return False
    spelled = _spelled_before(text[:start])
    if spelled is None:
        return False
    whole, cents = spelled
    units = number.to_integral_value(rounding="ROUND_DOWN")
    part = (number - units) * 100
    return part == part.to_integral_value() and units == whole and int(part) == (cents or 0)


def _numbers(text: str, *, restatements: bool = True) -> list[Decimal]:
    """Every number `text` writes. An amount or a plain number in brackets is a negative,
    unless it is a restatement and `restatements` is set. A percentage in brackets is not a
    negative (owner, 2026-12-02), unless the words just before it spell another number:
    then it does not say the number it shows, and is read as a negative, as it always was."""
    found = []
    for match in _NUMBER.finditer(text):
        token = match.group()
        number = _decimal(token)
        if number is None:
            continue
        said_again = restated(text, match.start(), token)
        if _percentage_in_brackets(token):
            if not said_again and _spelled_before(text[: match.start()]) is not None:
                number = -number
        elif restatements and said_again:
            number = -number
        found.append(number)
    return found


def _percentage_in_brackets(token: str) -> bool:
    cleaned = token.strip().replace(" ", "")
    return cleaned.startswith("(") and cleaned.endswith("%)")


def confirmed_by_restatement(kind: str, value: str, quote: str) -> bool:
    """Whether `quote` confirms an amount or a whole number only because a number in
    brackets in it is read as a restatement: counted, so that it shows when the rule
    decided."""
    if kind not in (AMOUNT, INTEGER):
        return False
    number = _decimal(value)
    if number is None:
        return False
    text = normalise(quote)
    return number in _numbers(text) and number not in _numbers(text, restatements=False)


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
    """Every number a text writes, as it writes it (for the stored form's decimals). A
    number in brackets that restates the words before it is written without them: it
    is that number, not a negative."""
    plain = normalise(text)
    return [
        match.group().strip("()")
        if restated(plain, match.start(), match.group())
        else match.group()
        for match in _NUMBER.finditer(plain)
    ]


# A number written as a percentage (owner, 2026-12-05): a percent sign after it, or the
# word percent or per cent. A minus may touch it and an opening bracket may stand
# before it. Matched against text in the compared form (`normalise`); no nested
# repeat, because it runs over quotes.
_PERCENTAGE = re.compile(
    r"(?<![\w.])(?P<open>\()?(?P<number>-?\d[\d,]*(?:\.\d+)?) ?(?:%|percent\b|per cent\b)"
)


def percentages(text: str) -> list[tuple[Decimal, str]]:
    """Every number `text` writes as a percentage: the number, and its own writing as
    digits with a point and a leading minus (its decimals as written, no separators).
    `text` is in the compared form (`normalise`).

    **A bare number is none, and neither is an amount of money**: "7.25" under a
    heading that says percent shows no percentage by itself. A percentage in brackets
    after words that spell another number ("five percent (6%)") does not say the
    number it shows, as everywhere else here (`restated`)."""
    found: list[tuple[Decimal, str]] = []
    for match in _PERCENTAGE.finditer(text):
        written = match["number"].replace(",", "")
        try:
            number = Decimal(written)
        except InvalidOperation:
            continue
        if not number.is_finite():
            continue
        if match["open"] is not None:
            before = text[: match.start()]
            token = f"({match['number']}%)"
            if _spelled_before(before) is not None and not restated(text, match.start(), token):
                continue
        found.append((number, written))
    return found


def code(text: str) -> str:
    """A code as it is compared: case-folded, with no spacing, hyphens, dots, brackets or
    slashes."""
    return _CODE_NOISE.sub("", normalise(text))


_code = code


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
    if kind == PERCENT:
        # The quote must show that number as a percentage: with a percent sign, or the
        # word percent or per cent after it (owner, 2026-12-05). A bare number and an
        # amount of money confirm no rate.
        number = _decimal(value)
        if number is None:
            return False
        return any(found == number for found, _written in percentages(normalise(quote)))
    raise ValueError("unknown kind of value")


def grounded(kind: str, value: str, quote: str, page_text: str) -> bool:
    """Both rules. The value is kept either way: this only says whether it is grounded."""
    return quote_on_page(quote, page_text) and confirms(kind, value, quote)


def words(text: str) -> list[str]:
    """A text as its words, in the form the two sides are compared in."""
    return _WORD.findall(normalise(text))


def _starts(
    needle: list[str], haystack: list[str], begin: int = 0, end: int | None = None
) -> Iterator[int]:
    """Every position from `begin` to `end` at which `needle` is an unbroken run of
    `haystack`."""
    last = len(haystack) - len(needle)
    if end is not None:
        last = min(end, last)
    first = needle[0]
    for at in range(begin, last + 1):
        if haystack[at] == first and haystack[at : at + len(needle)] == needle:
            yield at


def _is_run(needle: list[str], haystack: list[str]) -> bool:
    return bool(needle) and next(_starts(needle, haystack), None) is not None


def _in_runs(value: list[str], page: list[str]) -> bool:
    """Every word of the value on the page as one unbroken run, or as two, in order, with at
    most `MAX_GAP_WORDS` of the page's words between them."""
    for cut in range(len(value), 0, -1):
        head, tail = value[:cut], value[cut:]
        for at in _starts(head, page):
            if not tail:
                return True
            after = at + len(head)
            if next(_starts(tail, page, after, after + MAX_GAP_WORDS), None) is not None:
                return True
    return False


def text_by_words(value: str, quote: str, page_text: str) -> bool:
    """The two rules, on words: the value's words are an unbroken run of the quote's, and the
    quote's an unbroken run of the page's."""
    wanted, said = words(value), words(quote)
    if not _is_run(wanted, said):
        return False
    return any(_is_run(said, words(form)) for form in page_forms(page_text))


def text_in_runs(value: str, page_text: str) -> bool:
    """A text value of `MIN_WORDS_FROM_RUNS` words or more whose every word is on the page as
    at most `MAX_RUNS` unbroken runs, in order and close together. The quote plays no part."""
    wanted = words(value)
    if len(wanted) < MIN_WORDS_FROM_RUNS:
        return False
    return any(_in_runs(wanted, words(form)) for form in page_forms(page_text))


def code_on_page(value: str, page_text: str) -> bool:
    """A code of `MIN_CODE_CHARS` characters or more that is, whole, one unbroken run of the
    page: its characters in order, with nothing between them but what a page puts inside a
    code (a hyphen, a dot, a bracket, a slash; a space only where the value has one), and no
    letter or digit before or after it. Never put together from parts."""
    if len(_code(value)) < MIN_CODE_CHARS:
        return False
    pieces: list[str] = []
    spaced = False
    for character in normalise(value):
        if character.isspace():
            spaced = bool(pieces)
            continue
        if _CODE_NOISE.fullmatch(character):
            continue
        if pieces:
            pieces.append(_CODE_JOIN + (r"(?:\s" + _CODE_JOIN + ")?" if spaced else ""))
        pieces.append(re.escape(character))
        spaced = False
    pattern = re.compile(f"(?<!{_LETTER_OR_DIGIT})" + "".join(pieces) + f"(?!{_LETTER_OR_DIGIT})")
    return any(pattern.search(form) is not None for form in page_forms(page_text))


def looser(kind: str, value: str, quote: str, page_text: str) -> bool:
    """The looser check, for a value the two rules refused. Only a text value and a code can
    pass it: a date, an amount, a whole number and a percentage keep the two rules."""
    if kind == TEXT:
        return text_by_words(value, quote, page_text) or text_in_runs(value, page_text)
    if kind == CODE:
        return code_on_page(value, page_text)
    return False


def text_layer_match(quote: str, text_layer: str | None) -> str | None:
    """`same` or `absent` for a page that kept its text layer beside what OCR read; nothing
    for any other page. Stored and shown; never a reason for review (decision 5)."""
    if text_layer is None:
        return None
    # As written, as before the quote was also compared by words: this flag was not
    # part of that decision.
    return SAME if quote_as_written(quote, text_layer) else ABSENT


# --- How a quote that is not on its page differs from it (owner, 2026-12-04) -----------------
#
# For a field that is not grounded, numbers and fixed codes that say how its quote and its
# page differ: never a word of either. `assay_schemas.evidence.FieldEvidence` is the shape.

# Of a very long page, the pieces that are compared: its first so many. A quote has at most
# `MAX_QUOTE_CHARS` characters, so the work for one field is bounded by this.
MAX_EVIDENCE_PIECES = 20_000
_NOT_LETTER_OR_DIGIT = re.compile(r"[\W_]+")
_NOT_DIGIT = re.compile(r"\D+")


def _squashed(text: str) -> str:
    """A text's letters and digits alone, compatibility forms and case folded: what is left
    when every hyphen, apostrophe, ligature and space of any kind is taken out."""
    return _NOT_LETTER_OR_DIGIT.sub("", unicodedata.normalize("NFKD", text).casefold())


def _line_pieces(page_text: str) -> tuple[list[str], list[int]]:
    """The page's pieces in order, and the line each is on (counted from 0)."""
    found: list[str] = []
    lines: list[int] = []
    for index, line in enumerate(page_text.splitlines()):
        for piece in pieces(line):
            found.append(piece)
            lines.append(index)
            if len(found) >= MAX_EVIDENCE_PIECES:
                return found, lines
    return found, lines


def _runs(needle: list[str], haystack: list[str]) -> int:
    """How often `needle` is a run of `haystack`."""
    if not needle:
        return 0
    size = len(needle)
    return sum(
        1
        for at, piece in enumerate(haystack)
        if piece == needle[0] and haystack[at : at + size] == needle
    )


def _longest_run(said: list[str], page: list[str]) -> tuple[int, int]:
    """The longest run of `said` that is a run of `page`: its length, and where in `said`
    it begins (counted from 0). The first such run of `said`, of equals."""
    places: dict[str, list[int]] = {}
    for at, piece in enumerate(said):
        places.setdefault(piece, []).append(at)
    best, start = 0, 0
    before: dict[int, int] = {}
    for piece in page:
        here: dict[int, int] = {}
        for at in places.get(piece, ()):
            length = before.get(at - 1, 0) + 1
            here[at] = length
            first = at - length + 1
            if length > best or (length == best and first < start):
                best, start = length, first
        before = here
    return best, start


def _prefix_at(said: list[str], page: list[str], at: int) -> int:
    """How many of `said`'s first pieces the page has in a row from `at`."""
    length = 0
    while length < len(said) and at + length < len(page) and page[at + length] == said[length]:
        length += 1
    return length


def _two_runs(said: list[str], page: list[str], lines: list[int]) -> tuple[bool, int, int]:
    """Whether the quote is two runs of the page: the longest run from its start, and then
    all the rest of it as one run after that. With the fewest of the page's pieces between
    the two, and the line breaks between them."""
    if len(said) < 2:
        return False, 0, 0
    starts = [at for at, piece in enumerate(page) if piece == said[0]]
    lengths = {at: _prefix_at(said, page, at) for at in starts}
    first = max(lengths.values(), default=0)
    if not 0 < first < len(said):
        return False, 0, 0
    rest = said[first:]
    seconds = [
        at
        for at, piece in enumerate(page)
        if piece == rest[0] and page[at : at + len(rest)] == rest
    ]
    best: tuple[int, int] | None = None
    for at in (at for at, length in lengths.items() if length == first):
        end = at + first
        # The first place at or after the first run's end (`seconds` is in page order).
        nearest = bisect.bisect_left(seconds, end)
        after = seconds[nearest] if nearest < len(seconds) else None
        if after is not None and (best is None or after - end < best[0]):
            best = (after - end, lines[after] - lines[end - 1])
    if best is None:
        return False, 0, 0
    return True, best[0], best[1]


def how_it_differs(quote: str, value: str, page_text: str) -> dict[str, Any]:
    """How a quote that is not on its page differs from the page, and how often the value's
    own writing is on it. Numbers, true or false, and one of `BreakKind`'s codes: the keys of
    `FieldEvidence` that this module can say. Never a word of the quote or the page."""
    page, lines = _line_pieces(page_text)
    said = pieces(quote)
    on_page = set(page)
    out: dict[str, Any] = {
        "value_on_page": _runs(pieces(value), page),
        "quote_pieces": len(said),
        "pieces_on_page": sum(1 for piece in said if piece in on_page),
        "longest_run": 0,
        "run_from": None,
        "break_kind": None,
        "two_runs": False,
        "gap_words": None,
        "gap_lines": None,
    }
    if not said:
        return out
    length, start = _longest_run(said, page)
    out["longest_run"] = length
    out["run_from"] = start + 1 if length else None
    # The piece the run stops at: the one after it, or the one before it at the quote's end.
    after = start + length if length else 0
    stop = said[after] if after < len(said) else said[max(start - 1, 0)]
    squashed = _squashed(quote)
    if squashed and squashed in _squashed(page_text):
        kind = "characters_only"
    elif stop in on_page:
        kind = "piece_elsewhere_on_page"
    elif any(char.isdigit() for char in stop):
        digits = _NOT_DIGIT.sub("", stop)
        same = any(
            _NOT_DIGIT.sub("", piece) == digits
            for piece in on_page
            if any(char.isdigit() for char in piece)
        )
        kind = "number_written_differently" if same else "number_not_on_page"
    else:
        kind = "word_not_on_page"
    out["break_kind"] = kind
    two, words_between, lines_between = _two_runs(said, page, lines)
    if two:
        out["two_runs"], out["gap_words"], out["gap_lines"] = True, words_between, lines_between
    return out
