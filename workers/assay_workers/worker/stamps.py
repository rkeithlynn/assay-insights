"""Signature stamps on the pages, and the envelope stamp (build step 6; owner, 2026-12-01 and
2026-12-02). Read by rule, in code, never by a model.

A PDF signed through an e-signing service can carry its signatures only as stamps in the page
text, with no audit-trail page. Two kinds are read here:

1. **A signature stamp**: a name, then brackets that hold a date and a time with its zone
   (`Jane Testperson (Nov 2, 2026 09:05 EST)`). The one platform whose form is known is Adobe
   Acrobat Sign; the form is written from the owner's description of it, in kinds, and from no
   value of any real document.
2. **An envelope stamp**: the words "Envelope ID" and an identifier, in a page's heading, as
   an e-signing service stamps every page it signs.

**What a stamp is.** A slice of a page's source text. It says what the page shows. It is never
called a verified signer: anyone can type such a line. Its name is a value from the page, and
is handled as data like every extracted value: never logged, never an instruction, never a
key, a path or SQL, and neutralised like any other value in an export.

**Where stamps are read.** On the pages of forms only, never on an audit-trail page: the
trail must not agree with itself.

**Time in proportion to the text** (owner, 2026-12-02). The text comes from uploaded
documents, so nothing here may take longer than the text is long:

- every pattern is a fixed sequence with bounded repeats, so one try ends within a few dozen
  characters and a search is one pass over the text;
- a name is looked for only in the last `NAME_WINDOW` characters before a stamp's brackets,
  on the same line, word by word from the brackets backwards;
- a name has at most `MAX_NAME_WORDS` words and `MAX_NAME_CHARS` characters;
- a document has at most `MAX_STAMPS` stamps: what is over is counted, and not read.

**The comparison with an audit trail** (when the document has both; in code, from the values
of this attempt; the owner's decisions of 2026-12-01):

- *Who.* A stamp that names someone the audit trail does not have as signed is a
  disagreement, and a reason for review. A signer the trail has as signed for whom no stamp
  was found is counted, and is a note only.
- *When.* For a name on both sides, the stamp's time against the trail's, as instants. They
  agree within `TIME_TOLERANCE`. A time that cannot be compared (the stamp's zone is not in
  the owner's table, or the trail gives no time) is a note, never a reason.
- *Names* agree when one name's words are all in the other's, in order, after normalising
  case, spacing and punctuation, and the shorter has at least two words. Anything else
  disagrees.
- *A trail that names no signer* (owner, 2026-12-02) is nothing to compare with: the
  signature stamps are then not compared at all, exactly as when no trail was read. It never
  makes every stamp a disagreement on who signed. The reason raised for the trail itself
  (no signer read) stands on its own.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from assay_schemas.signing import (
    ACROBAT_SIGN,
    AGREES,
    ENVELOPE,
    ENVELOPE_DIFFERS,
    ENVELOPE_IDS_DISAGREE,
    NOT_COMPARABLE,
    SIGNATURE,
    SIGNERS_DISAGREE,
    SIGNING_TIMES_DISAGREE,
    WHEN,
    WHO,
)

# A name: how much of the line before the brackets is looked at, and what a name may be.
NAME_WINDOW = 160
MAX_NAME_CHARS = 80
MAX_NAME_WORDS = 6
MAX_WORD_CHARS = 40
# Spaces between a name and its brackets.
MAX_GAP = 3
# The most stamps one document may have, of both kinds together.
MAX_STAMPS = 500
# How much of a page counts as its heading (the split step's own number), and how far past it
# a stamp that begins in the heading may run.
HEADING_CHARS = 600
HEADING_REACH = 200
MAX_ENVELOPE_CHARS = 100
MIN_ENVELOPE_CHARS = 8
# Stamp and trail agree on a time within this.
TIME_TOLERANCE = dt.timedelta(minutes=2)

MONTHS = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}
# The zones a stamp's time is typed for (owner, 2026-12-01), read as the United States zones:
# hours from UTC. A time in any other zone is kept as the page writes it.
ZONES = {
    "EST": -5,
    "EDT": -4,
    "CST": -6,
    "CDT": -5,
    "MST": -7,
    "MDT": -6,
    "PST": -8,
    "PDT": -7,
    "AKST": -9,
    "AKDT": -8,
    "HST": -10,
    "UTC": 0,
    "GMT": 0,
}

# The brackets of a signature stamp: a month as a short word, the day, a comma, a year of four
# digits, the time in 24-hour form with hours and minutes of two digits, a zone's abbreviation.
# A fixed sequence with bounded repeats: a try that fails has looked at a few dozen characters
# at most.
BRACKETS = re.compile(
    r"\((?P<month>[A-Za-z]{3})[ \t]{1,3}(?P<day>[0-9]{1,2}),[ \t]{0,3}(?P<year>[0-9]{4})"
    r"[ \t]{1,3}(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})[ \t]{1,3}(?P<zone>[A-Z]{2,5})\)"
)
# One word of a name: letters, with an apostrophe, a hyphen or a full stop inside or after
# them. No digit, no underscore, no other punctuation: any of those ends the name.
# (The second apostrophe is the typographic one, U+2019.)
_APOSTROPHES = "'" + chr(0x2019)
NAME_WORD = re.compile(
    r"[^\W\d_](?:[^\W\d_]|[" + _APOSTROPHES + r".\-]){0," + str(MAX_WORD_CHARS - 1) + "}"
)
_TOKEN = re.compile(r"\S+")
# A form's own mark before a signature: it is never part of the name (owner, 2026-12-02).
MARKS = frozenset({"X", "x"})
# The envelope stamp: the two words, then an identifier of letters, digits and hyphens.
ENVELOPE_STAMP = re.compile(
    r"(?i)\benvelope[ \t]{1,3}id[ \t]{0,3}:?[ \t]{0,3}"
    r"(?P<id>[0-9a-z][0-9a-z\-]{"
    + f"{MIN_ENVELOPE_CHARS - 1},{MAX_ENVELOPE_CHARS - 1}"
    + r"})(?![0-9a-z\-])"
)
_NAME_DROPPED = re.compile("[" + _APOSTROPHES + ".]")
_NOT_WORD = re.compile(r"[\W_]+")
_NOT_ALNUM = re.compile(r"[^0-9a-z]")


@dataclass(frozen=True)
class Stamp:
    """One stamp on one page: `text[start:end]` of the page's source text."""

    kind: str
    page: int
    start: int
    end: int
    platform: str | None = None
    # A signature stamp: the name and the time as the page writes them, and the time as an
    # instant when its zone is one of `ZONES`.
    name: str | None = None
    time_written: str | None = None
    stamp_time: dt.datetime | None = None
    # An envelope stamp: the identifier as the page writes it.
    envelope_id: str | None = None
    # Its comparison with the audit trail, and the trail's signer it was matched to.
    comparison: str | None = None
    signer_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TrailSigner:
    """A signer of the audit trail, as the comparison needs it."""

    id: uuid.UUID
    name: str | None
    # Whether the trail has this signer as signed: a signed time, or a signing event.
    signed: bool
    signed_at: dt.datetime | None


@dataclass(frozen=True)
class Compared:
    stamps: tuple[Stamp, ...]
    # Reasons for review, as codes.
    review: frozenset[str]
    # Signers the trail has as signed for whom no stamp was found: a note, and a count.
    without_stamp: tuple[uuid.UUID, ...]
    # How many more stamps the document had than may be read (`MAX_STAMPS`).
    over: int = 0


def _instant(match: re.Match[str]) -> tuple[bool, dt.datetime | None]:
    """Whether the brackets hold a date and a time that exist, and the instant they name when
    their zone is one of the owner's."""
    month = MONTHS.get(match["month"].casefold())
    if month is None:
        return False, None
    hour, minute = int(match["hour"]), int(match["minute"])
    if hour > 23 or minute > 59:
        return False, None
    try:
        local = dt.datetime(int(match["year"]), month, int(match["day"]), hour, minute)
    except ValueError:
        return False, None
    offset = ZONES.get(match["zone"])
    if offset is None:
        return True, None
    return True, local.replace(tzinfo=dt.timezone(dt.timedelta(hours=offset)))


def _name_before(text: str, bracket: int) -> tuple[int, str] | None:
    """The name that stands before a stamp's brackets, on the same line: where it begins in
    the text, and the name. None if no name stands there.

    Words are taken from the brackets backwards, while each is a name's word and the name stays
    within its bounds. Then what is not the name is left off its front: words in small letters
    ("signed by"), and the form's own "X" mark."""
    low = max(0, bracket - NAME_WINDOW)
    line = text.rfind("\n", low, bracket) + 1
    start = max(low, line)
    segment = text[start:bracket]
    if len(segment) - len(segment.rstrip(" \t")) > MAX_GAP:
        return None
    words: list[tuple[int, str]] = []
    length = 0
    for token in reversed(list(_TOKEN.finditer(segment))):
        word = token.group()
        if NAME_WORD.fullmatch(word) is None:
            break
        if len(words) == MAX_NAME_WORDS or length + len(word) + bool(words) > MAX_NAME_CHARS:
            break
        # A word cut by the window's edge is not a word of the line.
        if token.start() == 0 and start > line:
            break
        words.append((start + token.start(), word))
        length += len(word) + (len(words) > 1)
    words.reverse()
    while words and (words[0][1].islower() or words[0][1] in MARKS):
        words.pop(0)
    if not words:
        return None
    return words[0][0], " ".join(word for _at, word in words)


def signature_stamps(page: int, text: str) -> list[Stamp]:
    """The signature stamps in one page's text, in the order they stand."""
    found: list[Stamp] = []
    for match in BRACKETS.finditer(text):
        exists, instant = _instant(match)
        if not exists:
            continue
        named = _name_before(text, match.start())
        if named is None:
            continue
        begins, name = named
        found.append(
            Stamp(
                kind=SIGNATURE,
                page=page,
                start=begins,
                end=match.end(),
                platform=ACROBAT_SIGN,
                name=name,
                time_written=" ".join(text[match.start() + 1 : match.end() - 1].split()),
                stamp_time=instant,
            )
        )
    return found


def envelope_stamps(page: int, text: str) -> list[Stamp]:
    """The envelope stamps that begin in one page's heading."""
    found: list[Stamp] = []
    for match in ENVELOPE_STAMP.finditer(text[: HEADING_CHARS + HEADING_REACH]):
        if match.start() >= HEADING_CHARS:
            break
        identifier = match["id"].rstrip("-")
        # An identifier has a digit in it: "Envelope ID unknown" names none.
        if len(identifier) < MIN_ENVELOPE_CHARS or not any(c.isdigit() for c in identifier):
            continue
        found.append(
            Stamp(
                kind=ENVELOPE,
                page=page,
                start=match.start(),
                end=match.start("id") + len(identifier),
                envelope_id=identifier,
            )
        )
    return found


def read(pages: Iterable[tuple[int, str]]) -> tuple[list[Stamp], int]:
    """Every stamp on the pages given (each a page number and its source text), and how many
    more there were than a document may have. Those are not read."""
    found: list[Stamp] = []
    over = 0
    for page, text in pages:
        for stamp in (*envelope_stamps(page, text), *signature_stamps(page, text)):
            if len(found) < MAX_STAMPS:
                found.append(stamp)
            else:
                over += 1
    return found, over


def name_words(name: str) -> tuple[str, ...]:
    """A name's words, for comparing: case, spacing and punctuation normalised."""
    folded = unicodedata.normalize("NFKC", name).casefold()
    return tuple(_NOT_WORD.sub(" ", _NAME_DROPPED.sub("", folded)).split())


def _within(short: Sequence[str], long: Sequence[str]) -> bool:
    """Whether every word of `short` is in `long`, in order."""
    rest = iter(long)
    return all(word in rest for word in short)


def names_agree(one: str | None, other: str | None) -> bool:
    """One name's words are all in the other's, in order, and the shorter has at least two
    words (owner, 2026-12-01). Anything else disagrees."""
    if not one or not other:
        return False
    first, second = name_words(one), name_words(other)
    short, long = (first, second) if len(first) <= len(second) else (second, first)
    return len(short) >= 2 and _within(short, long)


def envelope_key(identifier: str) -> str:
    """An envelope ID for comparing: its letters and digits, whatever their case."""
    return _NOT_ALNUM.sub("", identifier.casefold())


def _signature(stamp: Stamp, signed: Sequence[TrailSigner]) -> Stamp:
    matches = [signer for signer in signed if names_agree(stamp.name, signer.name)]
    if not matches:
        return replace(stamp, comparison=WHO)

    def apart(signer: TrailSigner) -> dt.timedelta | None:
        if stamp.stamp_time is None or signer.signed_at is None:
            return None
        return abs(stamp.stamp_time - signer.signed_at)

    # Of several signers of that name, the one whose time agrees; then one whose time can be
    # compared; then the first.
    gaps = [(signer, apart(signer)) for signer in matches]
    for signer, gap in gaps:
        if gap is not None and gap <= TIME_TOLERANCE:
            return replace(stamp, comparison=AGREES, signer_id=signer.id)
    for signer, gap in gaps:
        if gap is not None:
            return replace(stamp, comparison=WHEN, signer_id=signer.id)
    return replace(stamp, comparison=NOT_COMPARABLE, signer_id=matches[0].id)


def compare(
    found: Sequence[Stamp],
    *,
    signers: Sequence[TrailSigner] | None,
    envelope_ids: Sequence[str],
) -> Compared:
    """The stamps with their comparison, the reasons for review, and the trail's signed
    signers for whom no stamp was found.

    `signers`: every signer of every audit trail that was read, as one list; None when no
    audit trail was read. **With no signer at all (None, or a trail that names none) the
    signature stamps are compared with nothing** (owner, 2026-12-02): no stamp is a
    disagreement, and none is matched.
    `envelope_ids`: the envelope IDs the audit trails gave."""
    review: set[str] = set()
    # A trail that names a signer who has not signed is something to compare with: a stamp
    # for that name is then a disagreement on who signed. A trail that names nobody is not.
    comparable = bool(signers)
    signed = [signer for signer in signers or () if signer.signed]
    certificate = {envelope_key(value) for value in envelope_ids if envelope_key(value)}
    stamped = {
        envelope_key(stamp.envelope_id)
        for stamp in found
        if stamp.kind == ENVELOPE and stamp.envelope_id is not None
    }
    out: list[Stamp] = []
    for stamp in found:
        if stamp.kind == ENVELOPE and stamp.envelope_id is not None:
            key = envelope_key(stamp.envelope_id)
            if certificate:
                same = key in certificate
                stamp = replace(stamp, comparison=AGREES if same else ENVELOPE_DIFFERS)
            elif len(stamped) > 1:
                # No certificate to hold them to, and the pages do not agree among themselves.
                stamp = replace(stamp, comparison=ENVELOPE_DIFFERS)
        elif stamp.kind == SIGNATURE and comparable:
            stamp = _signature(stamp, signed)
        out.append(stamp)
    if len(stamped) > 1 or any(s.comparison == ENVELOPE_DIFFERS for s in out):
        review.add(ENVELOPE_IDS_DISAGREE)
    if any(s.comparison == WHO for s in out):
        review.add(SIGNERS_DISAGREE)
    if any(s.comparison == WHEN for s in out):
        review.add(SIGNING_TIMES_DISAGREE)
    matched = {s.signer_id for s in out if s.signer_id is not None}
    has_stamps = any(s.kind == SIGNATURE for s in out)
    without = tuple(signer.id for signer in signed if has_stamps and signer.id not in matched)
    return Compared(stamps=tuple(out), review=frozenset(review), without_stamp=without)
