"""The check digits of a machine-readable zone, from a page's text (owner, 2026-12-26).

An identity document's machine-readable zone is two or three lines of capital letters,
digits and the filler `<`, of a fixed length (ICAO Doc 9303): three lines of 30 for a card
(TD1), two of 36 (TD2), two of 44 for a passport (TD3) or a visa. Some of its characters
are check digits, each worked out from the characters before it. A check digit that does
not match says that the zone, **as this page's text has it**, is not one a document's
issuer would print: a character was changed, or was misread when the page was read.

Plain code over text that came from an uploaded document: every pattern has bounded
repeats, and the work is in proportion to the text's length. It says which checks failed by
a fixed word, never a character of the zone. Nothing here judges the document: Contract
Analysis words the finding (`assay_api.analysis`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# What a check digit covers, in fixed words: these are what a finding names.
DOCUMENT_NUMBER = "the document number"
BIRTH_DATE = "the date of birth"
EXPIRY_DATE = "the expiry date"
OPTIONAL_NUMBER = "the optional number"
WHOLE_ZONE = "the zone as a whole"
FIELDS = (DOCUMENT_NUMBER, BIRTH_DATE, EXPIRY_DATE, OPTIONAL_NUMBER, WHOLE_ZONE)

FILLER = "<"
# A zone's line, once the spacing a reader of the page put into it is taken out.
_LINE = re.compile(r"[A-Z0-9<]{30}|[A-Z0-9<]{36}|[A-Z0-9<]{44}")
# (lines, length) of each layout.
_LAYOUTS = ((3, 30), (2, 36), (2, 44))
_WEIGHTS = (7, 3, 1)
# A line of text longer than this is no zone's line, whatever it holds.
MAX_LINE_CHARS = 200
# The most zones read from one page: a page of nothing but zones is cut here.
MAX_ZONES = 8
KEPT = 4


@dataclass(frozen=True)
class Zone:
    """One machine-readable zone as a page's text has it.

    `checked`: how many check digits were compared. `failed`: what each one that does not
    match covers, in fixed words. `shown`: the zone's lines for showing, with the document
    number and the optional number cut to their last four characters."""

    lines: tuple[str, ...]
    checked: int
    failed: tuple[str, ...]
    shown: str


def _value(char: str) -> int:
    if char.isdigit():
        return int(char)
    if char == FILLER:
        return 0
    return ord(char) - ord("A") + 10


def check_digit(chars: str) -> int:
    """The check digit of a run of a zone's characters: each character's value (a digit's
    own, A to Z as 10 to 35, the filler as 0) times 7, 3, 1 in turn, summed, modulo 10."""
    return sum(_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(chars)) % 10


def _cut(field: str) -> str:
    """A number of the zone for showing: its last four characters, if it has more."""
    plain = field.replace(FILLER, "")
    if len(plain) <= KEPT:
        return field
    return "\u2022\u2022\u2022\u2022" + plain[-KEPT:]


def _shown(lines: tuple[str, ...], numbers: tuple[tuple[int, int, int], ...]) -> str:
    """The lines with each number's span (line, start, end) cut."""
    out = list(lines)
    # From the right, so that a span's place is not moved by a cut before it.
    for line, start, end in sorted(numbers, key=lambda span: (span[0], -span[1])):
        out[line] = out[line][:start] + _cut(out[line][start:end]) + out[line][end:]
    return " / ".join(out)


def _judged(
    lines: tuple[str, ...],
    checks: tuple[tuple[str, str, str, bool], ...],
    numbers: tuple[tuple[int, int, int], ...],
) -> Zone:
    """`checks`: (what it covers, the characters it covers, its check character, whether a
    filler in the check's place means there is nothing to check)."""
    checked = 0
    failed: list[str] = []
    for covers, chars, digit, may_be_empty in checks:
        if digit == FILLER and may_be_empty:
            # A number that is not there has no check digit, and one longer than its
            # field carries its check digit elsewhere: neither is compared.
            continue
        checked += 1
        if not digit.isdigit() or int(digit) != check_digit(chars):
            failed.append(covers)
    return Zone(lines, checked, tuple(failed), _shown(lines, numbers))


def _read(lines: tuple[str, ...]) -> Zone:
    if len(lines) == 3:
        # A card (TD1).
        one, two, _three = lines
        return _judged(
            lines,
            (
                (DOCUMENT_NUMBER, one[5:14], one[14], True),
                (BIRTH_DATE, two[0:6], two[6], False),
                (EXPIRY_DATE, two[8:14], two[14], False),
                (WHOLE_ZONE, one[5:30] + two[0:7] + two[8:15] + two[18:29], two[29], False),
            ),
            ((0, 5, 14), (0, 15, 30), (1, 18, 29)),
        )
    one, two = lines
    visa = one.startswith("V")
    end = len(two)
    checks: list[tuple[str, str, str, bool]] = [
        (DOCUMENT_NUMBER, two[0:9], two[9], True),
        (BIRTH_DATE, two[13:19], two[19], False),
        (EXPIRY_DATE, two[21:27], two[27], False),
    ]
    # Where the optional number ends: a visa's runs to the line's end.
    optional_end = end
    if not visa and end == 44:
        # A passport (TD3): its optional number has a check digit of its own.
        checks.append((OPTIONAL_NUMBER, two[28:42], two[42], True))
        checks.append((WHOLE_ZONE, two[0:10] + two[13:20] + two[21:43], two[43], False))
        optional_end = 42
    elif not visa:
        # TD2.
        checks.append((WHOLE_ZONE, two[0:10] + two[13:20] + two[21:35], two[35], False))
        optional_end = 35
    return _judged(lines, tuple(checks), ((1, 0, 9), (1, 28, optional_end)))


def zones(text: str) -> list[Zone]:
    """Every machine-readable zone in a page's text. A zone is lines of one layout's length
    that follow each other (blank lines between them aside), with the filler twice in a row
    somewhere in it, as every zone has between a holder's names."""
    candidates: list[str | None] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        compact = "".join(raw.split()).upper() if len(raw) <= MAX_LINE_CHARS else ""
        candidates.append(compact if _LINE.fullmatch(compact) else None)
    found: list[Zone] = []
    at = 0
    while at < len(candidates) and len(found) < MAX_ZONES:
        for count, length in _LAYOUTS:
            block = candidates[at : at + count]
            if (
                len(block) == count
                and all(line is not None and len(line) == length for line in block)
                and any(FILLER * 2 in (line or "") for line in block)
            ):
                found.append(_read(tuple(line or "" for line in block)))
                at += count
                break
        else:
            at += 1
    return found
