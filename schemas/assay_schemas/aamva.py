"""What the PDF417 barcode on the back of a driver's license says (owner, 2026-12-27).

North American licenses and ID cards carry a two-dimensional barcode in the form the AAMVA
card design standard sets: a header that names the issuer and the standard's version, and a
list of data elements, each a three-letter ID followed by its value. This module reads that
text, as the sandbox child decoded it from a picture, into the few values that are compared
with a package's other documents. Plain code, with no model and no library.

**The barcode's text is content chosen by whoever made the card or the picture**: data,
never instructions. Everything here is bounded: the text's length, the number of elements,
each value's length; every pattern has bounded repeats, so reading takes time in proportion
to the text. A value that is not in its element's form is left out and named in `unread`;
nothing is guessed. Nothing here says a card is genuine: a barcode is as easy to print as
the words on the front. What it gives is a second statement of the same values, to compare.

No face is located, measured or compared anywhere, and the barcode holds none.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

# The longest text read, the most elements, and the longest value kept.
MAX_TEXT_CHARS = 4096
MAX_ELEMENTS = 200
MAX_VALUE_CHARS = 100

NOT_A_LICENSE = "not_a_license"

# "ANSI " (some issuers write "AAMVA"), the issuer's six digits, the standard's version.
_HEADER = re.compile(r"(?:ANSI |AAMVA)(\d{6})(\d{2})")
# A subfile's designator: its type, its offset and its length.
_DESIGNATOR = re.compile(r"[A-Z]{2}\d{4}\d{4}")
_ELEMENT = re.compile(r"[A-Z]{3}")
_DIGITS8 = re.compile(r"\d{8}")
# The elements' separators: line feed between elements, carriage return after a subfile, and
# the record separator of the header.
_SEPARATORS = re.compile(r"[\n\r\x1e]")
_SPACES = re.compile(r"\s+")
# The subfiles that hold a person's values.
_PERSON_SUBFILES = ("DL", "ID")
# What an issuer writes where a card has no such name.
_NO_VALUE = frozenset({"NONE", "UNAVL", "UNAVAIL", "N/A", ""})
_TRUNCATED = "T"
_YEARS = range(1900, 2101)


@dataclass(frozen=True)
class License:
    """What a license's barcode says. Each value is the card's own, cleaned of control
    characters and cut to its limit; None where the barcode has no such element or its value
    could not be read."""

    issuer: str
    version: int
    family_name: str | None = None
    given_names: str | None = None
    suffix: str | None = None
    # A name the barcode marks as cut short to fit: it cannot be compared word for word.
    name_truncated: bool = False
    date_of_birth: dt.date | None = None
    issue_date: dt.date | None = None
    expiry_date: dt.date | None = None
    # The card's number. Sensitive: whoever stores it shows its last four characters.
    number: str | None = None
    jurisdiction: str | None = None
    country: str | None = None
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    # The elements that were there and could not be read, by their IDs, in order.
    unread: tuple[str, ...] = field(default=())

    @property
    def full_name(self) -> str | None:
        """The name as it is written on a form: given names, family name, suffix."""
        parts = [part for part in (self.given_names, self.family_name, self.suffix) if part]
        return " ".join(parts) if self.family_name else None


class NotALicense(ValueError):
    """The text is not a license's barcode. Its message is the one fixed code."""

    def __init__(self) -> None:
        super().__init__(NOT_A_LICENSE)


def _clean(value: str) -> str | None:
    """A value with its control characters gone and its spacing single, cut to its limit;
    None if nothing is left or the issuer wrote that there is none."""
    kept = "".join(ch if ch.isprintable() else " " for ch in value[: MAX_VALUE_CHARS * 2])
    kept = _SPACES.sub(" ", kept).strip(" ,")[:MAX_VALUE_CHARS].strip()
    return None if kept.upper() in _NO_VALUE else kept


def _date(value: str | None, year_first: bool | None) -> dt.date | None:
    """A date of eight digits. `year_first`: the form the issuer's country writes (the
    United States month first, Canada year first), or None if the country is not said; a
    year from 1900 to 2100 then tells the two apart, since no date reads both ways."""
    if value is None or not _DIGITS8.fullmatch(value):
        return None
    forms = [(value[4:], value[:2], value[2:4]), (value[:4], value[4:6], value[6:])]
    if year_first is not None:
        forms = [forms[1 if year_first else 0]]
    for year, month, day in forms:
        if int(year) in _YEARS:
            try:
                return dt.date(int(year), int(month), int(day))
            except ValueError:
                continue
    return None


def _elements(text: str) -> dict[str, str]:
    """The person's subfile as element IDs and values, each ID's first value. The subfile
    is found after the header's designators, where the standard puts it, never by the
    offsets the designators give (cards get them wrong)."""
    header = _HEADER.search(text)
    if header is None:
        raise NotALicense
    rest = text[header.end() :]
    # The jurisdiction's own version (not in the standard's first version) and the number
    # of subfiles: two or four digits, then one designator a subfile.
    digits = 2 if int(header.group(2)) < 2 else 4
    if not rest[:digits].isdigit():
        raise NotALicense
    at = digits
    types: list[str] = []
    while len(types) < MAX_ELEMENTS and _DESIGNATOR.fullmatch(rest[at : at + 10]):
        types.append(rest[at : at + 2])
        at += 10
    body = rest[at:]
    if body[:2] not in _PERSON_SUBFILES or not any(t in _PERSON_SUBFILES for t in types):
        raise NotALicense
    found: dict[str, str] = {}
    # The person's subfile ends at its carriage return.
    subfile = body[2:].split("\r", 1)[0]
    for piece in _SEPARATORS.split(subfile)[:MAX_ELEMENTS]:
        if len(piece) >= 3 and _ELEMENT.fullmatch(piece[:3]):
            found.setdefault(piece[:3], piece[3:])
    if not found:
        raise NotALicense
    return found


def read(text: str) -> License:
    """The license a barcode's text describes. Raises `NotALicense` if the text is not one
    in the standard's form."""
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        raise NotALicense
    header = _HEADER.search(text)
    found = _elements(text)
    assert header is not None  # noqa: S101  # nosec B101  (`_elements` found it)
    values = {name: _clean(value) for name, value in found.items()}
    unread: list[str] = []

    def value(name: str) -> str | None:
        got = values.get(name)
        if name in found and got is None and found[name].strip().upper() not in _NO_VALUE:
            unread.append(name)
        return got

    family, given, suffix = value("DCS"), value("DAC"), value("DCU")
    middle = value("DAD")
    if given is None and values.get("DCT"):
        # Given names in one element, as the standard's early versions wrote them.
        given = _clean(str(values["DCT"]).replace(",", " "))
    elif given is not None and middle is not None:
        given = f"{given} {middle}"
    if family is None and values.get("DAA"):
        # The whole name in one element: family name, first name, middle names.
        parts = [_clean(part) for part in str(values["DAA"]).split(",")]
        family = parts[0]
        given = " ".join(part for part in parts[1:] if part) or None
    country = value("DCG")
    year_first = {"USA": False, "CAN": True}.get((country or "").upper())
    if int(header.group(2)) < 2:
        year_first = True

    def date(name: str) -> dt.date | None:
        got = _date(values.get(name), year_first)
        if name in found and got is None:
            unread.append(name)
        return got

    return License(
        issuer=header.group(1),
        version=int(header.group(2)),
        family_name=family,
        given_names=given,
        suffix=suffix,
        name_truncated=_TRUNCATED
        in {(values.get(flag) or "").upper() for flag in ("DDE", "DDF", "DDG")},
        date_of_birth=date("DBB"),
        issue_date=date("DBD"),
        expiry_date=date("DBA"),
        number=value("DAQ"),
        jurisdiction=value("DAJ"),
        country=country,
        street=value("DAG"),
        city=value("DAI"),
        postal_code=value("DAK"),
        unread=tuple(unread),
    )
