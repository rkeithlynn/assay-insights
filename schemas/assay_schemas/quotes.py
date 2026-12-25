"""Whether a quote is on a page (owner's decision 4 and question D, 2026-11-28 and
2026-11-29; by its words since 2026-12-03).

The one implementation of rule 1 of the grounding check. The worker's field extraction
uses it through `assay_workers.worker.grounding`, and the API's Contract Analysis uses it
for a finding's quoted words (owner, 2026-12-25: "checked in code as an extracted value
is"). Moved here unchanged from the worker's grounding module, which states the rules in
full; plain code, and nothing here is logged.

- Both sides are Unicode-normalised (NFKC) and case-folded; runs of spacing and line breaks
  become one space; typographic quotes and dashes become plain ones; a hyphen at a line
  break is tried joined and not joined.
- **As written, or by its words**: the quote's words and numbers are, in the same order and
  with nothing between them, a run of the page's. A number is compared exactly as it is
  written.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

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
# A word: letters and digits. Punctuation, spacing and line breaks are not part of one.
_WORD = re.compile(r"[^\W_]+")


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
