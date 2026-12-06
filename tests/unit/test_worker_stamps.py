"""The signature stamps on the pages and the envelope stamp, read by rule
(`assay_workers.worker.stamps`; owner, 2026-12-01 and 2026-12-02). Pure code: no database, no
model, no AWS.

Every name, time and ID here is made up. The form of a stamp is the owner's description of
it, in kinds: a name in mixed case, a space, then brackets with the month as a short word, the
day, a comma, a year of four digits, the time in 24-hour form with a leading zero (hours and
minutes only) and the zone as an abbreviation; sometimes after the form's own "X" mark, and
with other text after it on the line.
"""

from __future__ import annotations

import datetime as dt
import re
import time
import uuid

import pytest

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
    is_signing,
)
from assay_workers.worker import stamps
from assay_workers.worker.stamps import Stamp, TrailSigner

STAMP = "Jane Testperson (Nov 2, 2026 09:05 EST)"
AT = dt.datetime(2026, 11, 2, 14, 5, tzinfo=dt.UTC)
ID = "0f0e0d0c-0000-4000-8000-00000000abcd"
# The typographic apostrophe (U+2019), by its code point: a name may be written with it.
TYPOGRAPHIC = chr(0x2019)


def one(text: str) -> Stamp:
    [found] = stamps.signature_stamps(1, text)
    return found


def names(text: str) -> list[str | None]:
    return [found.name for found in stamps.signature_stamps(1, text)]


# --- The form of a signature stamp (Q1) ----------------------------------------------------------


def test_a_stamp_is_a_name_then_brackets_with_the_date_the_time_and_the_zone() -> None:
    found = one(STAMP)
    assert found == Stamp(
        kind=SIGNATURE,
        page=1,
        start=0,
        end=len(STAMP),
        platform=ACROBAT_SIGN,
        name="Jane Testperson",
        time_written="Nov 2, 2026 09:05 EST",
        stamp_time=AT,
    )
    # Read, and compared with nothing yet.
    assert found.comparison is None and found.signer_id is None and found.envelope_id is None


def test_a_stamp_is_a_slice_of_the_pages_text() -> None:
    text = "Loan agreement\nBorrower signature: " + STAMP + "   Date: 11/02/2026\nPage 1 of 3"
    found = one(text)
    assert text[found.start : found.end] == STAMP
    assert found.name == "Jane Testperson"


def test_the_forms_own_x_mark_is_never_part_of_the_name() -> None:
    """On some pages the form's "X" stands before the name on the same line, and other text
    follows the stamp: a date, a seal mark."""
    for line in (
        "X " + STAMP,
        "x " + STAMP,
        "X " + STAMP + "   Date: 11/02/2026",
        "X " + STAMP + "   [SEAL]",
        "Borrower: X " + STAMP + " (Seal)",
        "X   " + STAMP,
    ):
        found = one(line)
        assert found.name == "Jane Testperson", line
        assert line[found.start : found.end] == STAMP, line
        assert found.stamp_time == AT
    # A name that begins with the letter is still whole.
    assert names("Xavier Testperson (Nov 2, 2026 09:05 EST)") == ["Xavier Testperson"]
    assert names("X Xavier X. Testperson (Nov 2, 2026 09:05 EST)") == ["Xavier X. Testperson"]
    # The mark alone names nobody.
    assert names("X (Nov 2, 2026 09:05 EST)") == []


def test_the_stamp_is_found_inside_a_line_and_what_stands_around_it_is_left_out() -> None:
    assert names("Signature: " + STAMP) == ["Jane Testperson"]
    assert names("1. " + STAMP) == ["Jane Testperson"]
    assert names("signed by " + STAMP) == ["Jane Testperson"]
    assert names("e-signed by Ana de la Cruz (Nov 2, 2026 09:05 EST)") == ["Ana de la Cruz"]
    assert names("Unit 4 " + STAMP + " and more text (not a time)") == ["Jane Testperson"]
    assert names("Co-borrower_" + " " + STAMP) == ["Jane Testperson"]
    # Two on one line, and one on each of two lines.
    two = STAMP + "    Sam Testperson (Nov 3, 2026 16:40 PST)"
    assert names(two) == ["Jane Testperson", "Sam Testperson"]
    assert names(STAMP + "\n" + STAMP) == ["Jane Testperson", "Jane Testperson"]


def test_a_name_is_on_the_stamps_own_line_only() -> None:
    assert names("Jane Testperson\n(Nov 2, 2026 09:05 EST)") == []
    assert names("Jane\nTestperson (Nov 2, 2026 09:05 EST)") == ["Testperson"]
    assert names("(Nov 2, 2026 09:05 EST)") == []
    assert names("signed (Nov 2, 2026 09:05 EST)") == []
    assert names("12345 (Nov 2, 2026 09:05 EST)") == []


@pytest.mark.parametrize(
    ("brackets", "written"),
    [
        ("(Nov 2, 2026 09:05 EST)", "Nov 2, 2026 09:05 EST"),
        ("(Nov 12, 2026 23:59 EST)", "Nov 12, 2026 23:59 EST"),
        ("(Jan 1, 2026 00:00 UTC)", "Jan 1, 2026 00:00 UTC"),
        ("(Feb 29, 2028 12:30 PST)", "Feb 29, 2028 12:30 PST"),
        # Spacing as OCR may return it: kept as one space each.
        ("(Nov  2,  2026  09:05  EST)", "Nov 2, 2026 09:05 EST"),
        ("(Nov 2,2026 09:05 EST)", "Nov 2,2026 09:05 EST"),
        ("(NOV 2, 2026 09:05 EST)", "NOV 2, 2026 09:05 EST"),
    ],
)
def test_the_brackets_hold_a_short_month_a_day_a_year_and_a_24_hour_time(
    brackets: str, written: str
) -> None:
    found = one("Jane Testperson " + brackets)
    assert found.time_written == written


@pytest.mark.parametrize(
    "brackets",
    [
        "(November 2, 2026 09:05 EST)",  # the month in full
        "(Nov 2 2026 09:05 EST)",  # no comma
        "(Nov 2, 26 09:05 EST)",  # a year of two digits
        "(Nov 2, 2026 9:05 EST)",  # no leading zero
        "(Nov 2, 2026 09:05:30 EST)",  # seconds
        "(Nov 2, 2026 09:05 AM EST)",  # a 12-hour time
        "(Nov 2, 2026 09:05)",  # no zone
        "(Nov 2, 2026 09:05 est)",  # a zone in small letters
        "(Nov 2, 2026 09:05 E)",  # one letter is no abbreviation
        "(Nov 2, 2026 09:05 EASTERN)",  # nor is a word
        "(2026-11-02 09:05 EST)",  # another form of date
        "(11/02/2026 09:05 EST)",
        "(Nov 31, 2026 09:05 EST)",  # a day that does not exist
        "(Feb 29, 2026 09:05 EST)",
        "(Nov 0, 2026 09:05 EST)",
        "(Nov 2, 2026 24:00 EST)",  # nor does this hour
        "(Nov 2, 2026 09:60 EST)",
        "(Xyz 2, 2026 09:05 EST)",  # nor this month
        "[Nov 2, 2026 09:05 EST]",  # not brackets of this kind
        "Nov 2, 2026 09:05 EST",
        "(Nov 2, 2026 09:05 EST",
        "(Nov 2, 2026\n09:05 EST)",  # broken over two lines
    ],
)
def test_anything_else_in_the_brackets_is_not_a_stamp(brackets: str) -> None:
    assert stamps.signature_stamps(1, "Jane Testperson " + brackets) == []


def test_a_name_is_next_to_its_brackets() -> None:
    for gap in ("", " ", "  ", "   ", "\t"):
        assert names(f"Jane Testperson{gap}(Nov 2, 2026 09:05 EST)") == ["Jane Testperson"], gap
    # More than three spaces: the words before are something else on the line.
    assert names("Jane Testperson    (Nov 2, 2026 09:05 EST)") == []
    assert names("Jane Testperson" + " " * 40 + "(Nov 2, 2026 09:05 EST)") == []


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("Jane Q. Testperson (Nov 2, 2026 09:05 EST)", "Jane Q. Testperson"),
        ("Mary-Jane O'Testperson Jr. (Nov 2, 2026 09:05 EST)", "Mary-Jane O'Testperson Jr."),
        ("Zoë Ñandú (Nov 2, 2026 09:05 EST)", "Zoë Ñandú"),
        ("JANE TESTPERSON (Nov 2, 2026 09:05 EST)", "JANE TESTPERSON"),
        ("Jane (Nov 2, 2026 09:05 EST)", "Jane"),
        # Anything that is not a name's word ends the name: a digit, a comma, a colon, an
        # underscore, a bracket.
        ("Testperson, Jane (Nov 2, 2026 09:05 EST)", "Jane"),
        ("Jane2 Testperson (Nov 2, 2026 09:05 EST)", "Testperson"),
        ("(seal) Jane Testperson (Nov 2, 2026 09:05 EST)", "Jane Testperson"),
        ("jane@example.test Jane Testperson (Nov 2, 2026 09:05 EST)", "Jane Testperson"),
        ("=HYPERLINK Jane Testperson (Nov 2, 2026 09:05 EST)", "Jane Testperson"),
    ],
)
def test_a_names_words_are_letters_with_an_apostrophe_a_hyphen_or_a_full_stop(
    line: str, name: str
) -> None:
    assert names(line) == [name]


def test_a_name_begins_with_a_letter_and_holds_nothing_a_spreadsheet_or_a_shell_reads() -> None:
    """A stamp's name is a value from the page, handled as data (owner, 2026-12-02). By
    construction it can hold only letters, spaces, apostrophes, hyphens and full stops, and it
    begins with a letter: never `=`, `+`, `-`, `@`, a quote mark, a bracket or a control
    character."""
    hostile = (
        "=cmd|' /C calc'!A0 -Jane +Testperson @Sum Jane\x00 Testperson\x1b "
        '"; DROP TABLE x; -- <script> ${x} `id` Jane Testperson (Nov 2, 2026 09:05 EST)'
    )
    allowed = re.compile(r"[^\W\d_](?:[^\W\d_]|[ '" + TYPOGRAPHIC + r".\-])*")
    for line in (
        hostile,
        "-Jane Testperson (Nov 2, 2026 09:05 EST)",
        "+A B (Nov 2, 2026 09:05 EST)",
    ):
        for name in names(line):
            assert name is not None and allowed.fullmatch(name), name
    assert names(hostile) == ["Jane Testperson"]
    assert names("-Jane Testperson (Nov 2, 2026 09:05 EST)") == ["Testperson"]
    assert names("@Jane =Testperson (Nov 2, 2026 09:05 EST)") == []


# --- The bounds of a name ------------------------------------------------------------------------


def test_a_name_has_at_most_six_words_eighty_characters_and_forty_a_word() -> None:
    assert (stamps.MAX_NAME_WORDS, stamps.MAX_NAME_CHARS, stamps.MAX_WORD_CHARS) == (6, 80, 40)
    tail = " (Nov 2, 2026 09:05 EST)"
    # Six words are a name; of seven, the six next to the brackets.
    assert names("Aa Bb Cc Dd Ee Ff" + tail) == ["Aa Bb Cc Dd Ee Ff"]
    assert names("Aa Bb Cc Dd Ee Ff Gg" + tail) == ["Bb Cc Dd Ee Ff Gg"]
    # Eighty characters at most, in whole words.
    long_words = " ".join("A" + "b" * 19 for _ in range(5))  # five words of 20: 104 characters
    [name] = names(long_words + tail)
    assert name is not None and len(name) <= stamps.MAX_NAME_CHARS
    assert name == " ".join("A" + "b" * 19 for _ in range(3))  # three fit: 62; four are 83
    exactly = "A" + "b" * 38 + " " + "C" + "d" * 39  # 39 + 1 + 40
    assert len(exactly) == 80 and names(exactly + tail) == [exactly]
    # A word of over forty characters is no word of a name.
    assert names("A" + "b" * 40 + tail) == []
    assert names("A" + "b" * 40 + " Testperson" + tail) == ["Testperson"]
    for line in ("Aa " * 50 + tail, "A" + "b" * 500 + tail, ("Ab" * 20 + " ") * 9 + tail):
        for name in names(line):
            assert name is not None
            assert len(name) <= stamps.MAX_NAME_CHARS
            assert len(name.split()) <= stamps.MAX_NAME_WORDS


def test_a_name_is_looked_for_in_the_last_160_characters_of_its_line_only() -> None:
    assert stamps.NAME_WINDOW == 160
    tail = " (Nov 2, 2026 09:05 EST)"
    # A line of one enormous word, cut by the window's edge: its end is not a word of the line.
    assert names("A" + "b" * 1000 + tail) == []
    # The words inside the window are read as ever, however long the line before them.
    assert names("0 " * 5000 + "Jane Testperson" + tail) == ["Jane Testperson"]


# --- The zone (the owner's table) ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone", "hours"),
    [
        ("EST", -5),
        ("EDT", -4),
        ("CST", -6),
        ("CDT", -5),
        ("MST", -7),
        ("MDT", -6),
        ("PST", -8),
        ("PDT", -7),
        ("AKST", -9),
        ("AKDT", -8),
        ("HST", -10),
        ("UTC", 0),
        ("GMT", 0),
    ],
)
def test_a_time_is_typed_for_the_owners_zones_read_as_the_united_states_zones(
    zone: str, hours: int
) -> None:
    found = one(f"Jane Testperson (Nov 2, 2026 09:05 {zone})")
    assert found.stamp_time == dt.datetime(2026, 11, 2, 9, 5, tzinfo=dt.UTC) - dt.timedelta(
        hours=hours
    )
    assert found.stamp_time is not None and found.stamp_time.utcoffset() == dt.timedelta(
        hours=hours
    )
    assert found.time_written == f"Nov 2, 2026 09:05 {zone}"


def test_the_zones_that_are_read_are_exactly_the_owners_thirteen() -> None:
    assert set(stamps.ZONES) == {
        "EST", "EDT", "CST", "CDT", "MST", "MDT", "PST", "PDT", "AKST", "AKDT", "HST", "UTC",
        "GMT",
    }  # fmt: skip


@pytest.mark.parametrize("zone", ["CET", "BST", "IST", "ET", "PT", "AEST", "JST", "WET", "Z" * 5])
def test_a_time_in_any_other_zone_is_kept_as_the_page_writes_it(zone: str) -> None:
    found = one(f"Jane Testperson (Nov 2, 2026 15:05 {zone})")
    assert found.stamp_time is None
    assert found.time_written == f"Nov 2, 2026 15:05 {zone}"
    assert found.name == "Jane Testperson"


# --- The envelope stamp --------------------------------------------------------------------------


def envelopes(text: str) -> list[str | None]:
    return [found.envelope_id for found in stamps.envelope_stamps(1, text)]


def test_an_envelope_stamp_is_the_two_words_and_an_identifier_in_a_pages_heading() -> None:
    text = f"Envelope ID: {ID}\nUNIFORM RESIDENTIAL LOAN APPLICATION\nBorrower: Jane Testperson"
    [found] = stamps.envelope_stamps(3, text)
    assert found == Stamp(
        kind=ENVELOPE, page=3, start=0, end=len(f"Envelope ID: {ID}"), envelope_id=ID
    )
    assert text[found.start : found.end] == f"Envelope ID: {ID}"
    # No name, no time, no platform: an identifier and nothing of a signature.
    assert (found.name, found.time_written, found.stamp_time, found.platform) == (None,) * 4


@pytest.mark.parametrize(
    ("text", "identifier"),
    [
        (f"Envelope ID: {ID}", ID),
        (f"ENVELOPE ID: {ID.upper()}", ID.upper()),
        (f"envelope id {ID}", ID),
        (f"Envelope Id:{ID}", ID),
        (f"DocuSign Envelope ID: {ID}", ID),
        (f"Envelope  ID :  {ID}", ID),  # spacing as OCR may return it
        (f"Envelope ID :     {ID}", None),  # more than three spaces: something else
        ("Envelope ID: ABC12345", "ABC12345"),
        ("Envelope ID: ABC-1234-", "ABC-1234"),  # a hyphen at its end is not part of it
        (f"Envelope ID: {ID}.", ID),
        (f"Page 1 of 3   Envelope ID: {ID}   Printed copy", ID),
    ],
)
def test_the_forms_of_an_envelope_stamp(text: str, identifier: str | None) -> None:
    assert envelopes(text) == ([] if identifier is None else [identifier])


@pytest.mark.parametrize(
    "text",
    [
        "Envelope ID: unknown",  # an identifier has a digit in it
        "Envelope ID: pending-review",
        "Envelope ID: A1B2",  # and at least eight characters
        "Envelope ID:",
        "Envelope identifier: 0f0e0d0c-0000",
        "Envelope: 0f0e0d0c-0000",
        "Envelopes ID: 0f0e0d0c-0000",
        "MyEnvelope ID: 0f0e0d0c-0000",
        "Envelope ID: " + "a1" * 51,  # over a hundred characters: not an identifier
        "Envelope ID:\n0f0e0d0c-0000-4000",  # on the next line
    ],
)
def test_what_is_not_an_envelope_stamp(text: str) -> None:
    assert envelopes(text) == []


def test_an_envelope_stamp_counts_only_where_it_begins_in_the_heading() -> None:
    assert stamps.HEADING_CHARS == 600
    line = f"Envelope ID: {ID}"
    assert envelopes("x" * 599 + " " + line) == []  # begins at 600
    assert envelopes("x" * 580 + " " + line) == [ID]  # begins inside, ends past it
    assert envelopes(line + "\n" + "words " * 300 + line) == [ID]  # the body's is not read
    # A sentence of the body that names an envelope is no stamp.
    body = "General terms. " * 60 + f"See envelope ID {ID} for the signed copy."
    assert envelopes(body) == []


# --- Every stamp of a document -------------------------------------------------------------------


def test_every_page_given_is_read_and_a_page_keeps_its_number() -> None:
    pages = [
        (1, f"Envelope ID: {ID}\nLOAN APPLICATION\nX {STAMP}   Date: 11/02/2026"),
        (2, f"Envelope ID: {ID}\nPAYSTUB\nNo signature here."),
        (5, "Sam Testperson (Nov 3, 2026 16:40 CET)"),
    ]
    found, over = stamps.read(pages)
    assert over == 0
    assert [(s.kind, s.page, s.name, s.envelope_id) for s in found] == [
        (ENVELOPE, 1, None, ID),
        (SIGNATURE, 1, "Jane Testperson", None),
        (ENVELOPE, 2, None, ID),
        (SIGNATURE, 5, "Sam Testperson", None),
    ]
    assert stamps.read([]) == ([], 0)
    assert stamps.read([(1, ""), (2, "No stamp of any kind on this page.")]) == ([], 0)


def test_a_document_has_at_most_500_stamps_and_what_is_over_is_counted_not_read() -> None:
    assert stamps.MAX_STAMPS == 500
    page = "\n".join(STAMP for _ in range(120))
    found, over = stamps.read((number, page) for number in range(1, 6))
    assert len(found) == 500 and over == 100
    assert {s.page for s in found} == {1, 2, 3, 4, 5}
    assert sum(1 for s in found if s.page == 5) == 20


# --- Time in proportion to the text (owner, 2026-12-02) ------------------------------------------


def test_every_pattern_run_over_a_pages_text_has_bounded_repeats_only() -> None:
    """The patterns that are run over a page's text try a fixed sequence at each place: none
    has an unbounded repeat, so a try that fails has looked at a bounded number of characters
    and a search is one pass."""
    for pattern in (stamps.BRACKETS, stamps.ENVELOPE_STAMP, stamps.NAME_WORD):
        source = pattern.pattern
        assert "*" not in source and "+" not in source, source
        assert not re.search(r"\{\d*,\}", source), source
        # Every repeat names its most, and none is long.
        for most in re.findall(r"\{(?:\d+,)?(\d+)\}", source):
            assert int(most) <= 100, source


def hostile_lines(size: int) -> dict[str, str]:
    """Texts of about `size` characters, each on one line, made to cost a careless reader
    time: openings that never close, stamps that almost are, names without end, and stamps by
    the thousand."""
    almost = "(Nov 2, 2026 09:05 "
    return {
        "open brackets": "(" * size,
        "almost a stamp": almost * (size // len(almost)),
        "almost a stamp, each after a long name": ("Aa " * 60 + almost) * (size // 199),
        "one name without end": "A" + "b" * size + " (Nov 2, 2026 09:05 EST)",
        "name words without end": "Ab " * (size // 3) + "(Nov 2, 2026 09:05 EST)",
        "stamps by the thousand": ("Jane Testperson (Nov 2, 2026 09:05 EST) ") * (size // 40),
        "stamps with no name": "(Nov 2, 2026 09:05 EST)" * (size // 23),
        "spaces before brackets": (" " * 150 + "(Nov 2, 2026 09:05 EST)") * (size // 173),
        "almost an envelope stamp": "envelope id " * (size // 12),
        "envelope stamps": f"Envelope ID: {ID} " * (size // 50),
        "an identifier without end": "Envelope ID: " + "a1" * (size // 2),
        "digits": "9" * size,
    }


def seconds(text: str) -> float:
    """The quickest of three readings of one page of this text."""
    best = float("inf")
    for _ in range(3):
        began = time.perf_counter()
        stamps.read([(1, text)])
        best = min(best, time.perf_counter() - began)
    return best


def test_a_long_hostile_line_is_read_in_time_in_proportion_to_its_length() -> None:
    """A megabyte on one line, of each hostile kind, is read in well under the time a reader
    that looked back over the line at every stamp would need (that is minutes); and four times
    the text takes about four times as long, not sixteen."""
    small, large = 250_000, 1_000_000
    for kind, text in hostile_lines(large).items():
        assert "\n" not in text
        took = seconds(text)
        assert took < 5.0, (kind, took)
        quarter = seconds(hostile_lines(small)[kind])
        # Four times the text: about four times the time. Sixteen times would be the square.
        # (Under a floor of 20 ms a timing says nothing either way.)
        assert took < max(0.02, quarter) * 10, (kind, quarter, took)


def test_a_hostile_page_gives_bounded_names_and_a_bounded_number_of_stamps() -> None:
    for kind, text in hostile_lines(200_000).items():
        found, over = stamps.read([(1, text)])
        assert len(found) <= stamps.MAX_STAMPS, kind
        for stamp in found:
            if stamp.kind == SIGNATURE:
                assert stamp.name is not None and 0 < len(stamp.name) <= stamps.MAX_NAME_CHARS
                assert stamp.time_written is not None and len(stamp.time_written) <= 64
                assert stamp.end - stamp.start <= stamps.NAME_WINDOW + 64
            else:
                assert stamp.envelope_id is not None
                assert len(stamp.envelope_id) <= stamps.MAX_ENVELOPE_CHARS
        if kind == "stamps by the thousand":
            assert len(found) == stamps.MAX_STAMPS and over == 200_000 // 40 - stamps.MAX_STAMPS
        if kind in ("one name without end", "open brackets", "an identifier without end"):
            assert found == []


# --- Names agree (the owner's rule of 2026-12-01) ------------------------------------------------


@pytest.mark.parametrize(
    ("one_name", "other", "agree"),
    [
        ("Jane Testperson", "Jane Testperson", True),
        ("Jane Testperson", "JANE   TESTPERSON", True),
        ("Jane Testperson", "jane testperson.", True),
        ("Jane Testperson", "Jane Q. Testperson", True),
        ("Jane Q. Testperson", "Jane Testperson", True),
        ("Jane Testperson", "Dr. Jane Q. Testperson Jr.", True),
        ("Mary-Jane O'Testperson", "Mary Jane OTestperson", True),
        ("Jane O" + TYPOGRAPHIC + "Testperson", "Jane O'Testperson", True),
        ("Jane Testperson", "Borrower Jane Testperson", True),
        # The shorter name must have at least two words.
        ("Jane", "Jane Testperson", False),
        ("Testperson", "Jane Testperson", False),
        ("Jane", "Jane", False),
        # In order.
        ("Testperson Jane", "Jane Testperson", False),
        ("Jane Testperson", "Testperson, Jane", False),
        # Every word of the shorter.
        ("Jane Testperson", "Jane Otherperson", False),
        ("Jane Testperson", "Janet Testperson", False),
        ("J. Testperson", "Jane Testperson", False),
        ("Jane Q. Testperson", "Jane R. Testperson", False),
        ("Jane Q Testperson", "Jane Testperson Jr", False),
        ("Jane Testperson", "", False),
        ("Jane Testperson", None, False),
        (None, None, False),
        ("...", "...", False),
    ],
)
def test_names_agree_when_one_names_words_are_all_in_the_others_in_order(
    one_name: str | None, other: str | None, agree: bool
) -> None:
    assert stamps.names_agree(one_name, other) is agree
    assert stamps.names_agree(other, one_name) is agree


# --- The comparison with an audit trail ----------------------------------------------------------


def signer(
    name: str | None = "Jane Testperson",
    at: dt.datetime | None = AT,
    *,
    signed: bool = True,
) -> TrailSigner:
    return TrailSigner(id=uuid.uuid4(), name=name, signed=signed, signed_at=at)


def stamped(line: str = STAMP, page: int = 1) -> Stamp:
    [found] = stamps.signature_stamps(page, line)
    return found


def test_with_no_audit_trail_a_stamp_is_compared_with_nothing() -> None:
    """Stamps only: ordinary, and no reason for review."""
    result = stamps.compare([stamped(), stamped(page=2)], signers=None, envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [None, None]
    assert [s.signer_id for s in result.stamps] == [None, None]
    assert result.review == frozenset() and result.without_stamp == ()


def test_a_stamp_and_the_trail_that_agree_on_who_and_when() -> None:
    jane = signer()
    result = stamps.compare([stamped(), stamped(page=2)], signers=[jane], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(AGREES, jane.id)] * 2
    assert result.review == frozenset() and result.without_stamp == ()


@pytest.mark.parametrize(
    ("apart", "comparison"),
    [
        (dt.timedelta(0), AGREES),
        (dt.timedelta(seconds=40), AGREES),
        (dt.timedelta(minutes=-1, seconds=-59), AGREES),
        (dt.timedelta(minutes=2), AGREES),  # within two minutes: two minutes agree
        (dt.timedelta(minutes=-2), AGREES),
        (dt.timedelta(minutes=2, seconds=1), WHEN),
        (dt.timedelta(minutes=-3), WHEN),
        (dt.timedelta(hours=1), WHEN),
        (dt.timedelta(days=1), WHEN),
    ],
)
def test_times_agree_within_two_minutes_as_instants(apart: dt.timedelta, comparison: str) -> None:
    assert stamps.TIME_TOLERANCE.total_seconds() == 120
    jane = signer(at=AT + apart)
    result = stamps.compare([stamped()], signers=[jane], envelope_ids=[])
    [found] = result.stamps
    assert (found.comparison, found.signer_id) == (comparison, jane.id)
    assert result.review == (
        frozenset({SIGNING_TIMES_DISAGREE}) if comparison == WHEN else frozenset()
    )
    assert result.without_stamp == ()


def test_the_same_instant_written_in_two_zones_agrees() -> None:
    jane = signer(at=dt.datetime(2026, 11, 2, 6, 5, tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    result = stamps.compare([stamped()], signers=[jane], envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [AGREES] and not result.review


def test_a_stamp_that_names_someone_the_trail_does_not_have_as_signed_is_a_reason() -> None:
    jane = signer()
    other = stamped("Rex Otherperson (Nov 2, 2026 09:05 EST)", page=2)
    result = stamps.compare([stamped(), other], signers=[jane], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [
        (AGREES, jane.id),
        (WHO, None),
    ]
    assert result.review == frozenset({SIGNERS_DISAGREE})
    # A signer the trail lists who has not signed is not one it has as signed.
    listed = signer(at=None, signed=False)
    result = stamps.compare([stamped()], signers=[listed], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(WHO, None)]
    assert result.review == frozenset({SIGNERS_DISAGREE})
    # A name of one word agrees with nobody.
    result = stamps.compare(
        [stamped("Jane (Nov 2, 2026 09:05 EST)")], signers=[jane], envelope_ids=[]
    )
    assert [s.comparison for s in result.stamps] == [WHO]


def test_a_trail_that_names_no_signer_leaves_the_stamps_uncompared() -> None:
    """Owner, 2026-12-02: a trail that was read but names no signer must not make every stamp
    a disagreement on who signed. The stamps are then not compared at all, exactly as with no
    trail; the reason raised for the trail itself stands on its own."""
    found = [stamped(), stamped("Rex Otherperson (Nov 2, 2026 09:07 EST)", page=2)]
    result = stamps.compare(found, signers=[], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(None, None), (None, None)]
    assert result.review == frozenset() and result.without_stamp == ()
    # Exactly what no trail at all gives.
    assert result == stamps.compare(found, signers=None, envelope_ids=[])
    # The envelope stamp is still held to the trail's envelope ID: that the trail did give.
    result = stamps.compare([*found, envelope(OTHER_ID)], signers=[], envelope_ids=[ID])
    assert [s.comparison for s in result.stamps] == [None, None, ENVELOPE_DIFFERS]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})
    # A trail that names a signer who has not signed is something to compare with: that rule
    # is unchanged (the owner's decision of 2026-12-01).
    listed = signer(at=None, signed=False)
    result = stamps.compare(found[:1], signers=[listed], envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [WHO]


def test_a_signer_of_the_trail_with_no_stamp_is_a_note_and_never_a_reason() -> None:
    jane, sam = signer(), signer("Sam Testperson", AT + dt.timedelta(minutes=15))
    waiting = signer("Lee Testperson", None, signed=False)
    result = stamps.compare([stamped()], signers=[jane, sam, waiting], envelope_ids=[])
    assert result.review == frozenset()
    # Sam signed and has no stamp: counted. Lee has not signed yet: no stamp, and that agrees.
    assert result.without_stamp == (sam.id,)
    # With no signature stamp on the pages at all there is nothing to hold the trail to.
    result = stamps.compare([], signers=[jane, sam], envelope_ids=[])
    assert result.without_stamp == () and result.review == frozenset()
    envelope_only = stamps.envelope_stamps(1, f"Envelope ID: {ID}")
    result = stamps.compare(envelope_only, signers=[jane], envelope_ids=[ID])
    assert result.without_stamp == () and result.review == frozenset()


def test_a_time_that_cannot_be_compared_is_a_note_on_the_row() -> None:
    jane = signer()
    other_zone = stamped("Jane Testperson (Nov 2, 2026 15:05 CET)")
    result = stamps.compare([other_zone], signers=[jane], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(NOT_COMPARABLE, jane.id)]
    assert result.review == frozenset() and result.without_stamp == ()
    # The trail gives no time for that signer (a signing event with no time).
    no_time = signer(at=None)
    result = stamps.compare([stamped()], signers=[no_time], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(NOT_COMPARABLE, no_time.id)]
    assert result.review == frozenset()


def test_of_two_signers_of_one_name_the_one_whose_time_agrees_is_matched() -> None:
    senior = signer("Jane Testperson", AT + dt.timedelta(hours=3))
    junior = signer("Jane Testperson", AT + dt.timedelta(seconds=30))
    result = stamps.compare([stamped()], signers=[senior, junior], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(AGREES, junior.id)]
    assert result.review == frozenset()
    assert result.without_stamp == (senior.id,)
    # Neither time agrees: a disagreement on when, with the first whose time can be compared.
    late = signer("Jane Testperson", AT + dt.timedelta(hours=5))
    result = stamps.compare([stamped()], signers=[signer(at=None), senior, late], envelope_ids=[])
    assert [(s.comparison, s.signer_id) for s in result.stamps] == [(WHEN, senior.id)]


def test_both_kinds_of_disagreement_are_each_a_reason() -> None:
    jane = signer(at=AT + dt.timedelta(hours=1))
    other = stamped("Rex Otherperson (Nov 2, 2026 09:05 EST)")
    result = stamps.compare([stamped(), other], signers=[jane], envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [WHEN, WHO]
    assert result.review == frozenset({SIGNERS_DISAGREE, SIGNING_TIMES_DISAGREE})


# --- The envelope stamp against the certificate's ------------------------------------------------


def envelope(identifier: str = ID, page: int = 1) -> Stamp:
    [found] = stamps.envelope_stamps(page, f"Envelope ID: {identifier}")
    return found


OTHER_ID = "99999999-0000-4000-8000-00000000ffff"


def test_an_envelope_stamp_that_is_the_certificates_agrees() -> None:
    found = [envelope(page=1), envelope(page=2)]
    result = stamps.compare(found, signers=[], envelope_ids=[ID])
    assert [s.comparison for s in result.stamps] == [AGREES, AGREES]
    assert result.review == frozenset()
    # Whatever its case and its hyphens.
    for written in (ID.upper(), ID.replace("-", ""), ID.upper().replace("-", "")):
        result = stamps.compare([envelope()], signers=[], envelope_ids=[written])
        assert [s.comparison for s in result.stamps] == [AGREES], written
        result = stamps.compare([envelope(written)], signers=[], envelope_ids=[ID])
        assert [s.comparison for s in result.stamps] == [AGREES], written


def test_an_envelope_stamp_that_is_not_the_certificates_is_a_reason() -> None:
    result = stamps.compare([envelope(OTHER_ID)], signers=[], envelope_ids=[ID])
    assert [s.comparison for s in result.stamps] == [ENVELOPE_DIFFERS]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})
    # One page of another envelope among the certificate's own.
    found = [envelope(page=1), envelope(OTHER_ID, page=2), envelope(page=3)]
    result = stamps.compare(found, signers=[], envelope_ids=[ID])
    assert [s.comparison for s in result.stamps] == [AGREES, ENVELOPE_DIFFERS, AGREES]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})


def test_two_different_stamps_in_one_document_are_a_reason_with_or_without_a_certificate() -> None:
    found = [envelope(page=1), envelope(OTHER_ID, page=2)]
    result = stamps.compare(found, signers=None, envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [ENVELOPE_DIFFERS, ENVELOPE_DIFFERS]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})
    # Two certificates of two envelopes, each page stamped with one of them: the pages still
    # carry more than one.
    result = stamps.compare(found, signers=[], envelope_ids=[ID, OTHER_ID])
    assert [s.comparison for s in result.stamps] == [AGREES, AGREES]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})


def test_one_envelope_stamp_and_no_certificate_is_compared_with_nothing() -> None:
    found = [envelope(page=1), envelope(page=2)]
    result = stamps.compare(found, signers=None, envelope_ids=[])
    assert [s.comparison for s in result.stamps] == [None, None]
    assert result.review == frozenset()
    # A certificate that gave no envelope ID (an empty one) is none to compare with.
    result = stamps.compare(found, signers=[], envelope_ids=["", "---"])
    assert [s.comparison for s in result.stamps] == [None, None]
    assert result.review == frozenset()


def test_the_envelope_and_the_signature_comparisons_do_not_touch_each_other() -> None:
    jane = signer()
    found = [envelope(OTHER_ID), stamped()]
    result = stamps.compare(found, signers=[jane], envelope_ids=[ID])
    assert [(s.kind, s.comparison) for s in result.stamps] == [
        (ENVELOPE, ENVELOPE_DIFFERS),
        (SIGNATURE, AGREES),
    ]
    assert result.review == frozenset({ENVELOPE_IDS_DISAGREE})


# --- What a signing event is ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "signing"),
    [
        ("Signed", True),
        ("Document signed", True),
        ("E-signed by the borrower", True),
        ("e-Signed", True),
        ("esigned", True),
        ("Sent for signature", False),
        ("Viewed", False),
        ("Created", False),
        ("Unsigned copy downloaded", False),
        ("Assigned to a reviewer", False),
        ("Signing started", False),
        ("", False),
    ],
)
def test_a_signing_event_is_one_that_says_signed(event: str, signing: bool) -> None:
    assert is_signing(event) is signing


def test_the_reasons_for_review_and_the_comparisons_are_these_codes() -> None:
    assert (SIGNERS_DISAGREE, SIGNING_TIMES_DISAGREE, ENVELOPE_IDS_DISAGREE) == (
        "signers_disagree",
        "signing_times_disagree",
        "envelope_ids_disagree",
    )
    assert (AGREES, WHO, WHEN, NOT_COMPARABLE, ENVELOPE_DIFFERS) == (
        "agrees",
        "who",
        "when",
        "not_comparable",
        "envelope",
    )
    assert (SIGNATURE, ENVELOPE, ACROBAT_SIGN) == ("signature", "envelope_id", "acrobat_sign")
