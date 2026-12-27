"""The check digits of a machine-readable zone (owner, 2026-12-26; `assay_api.mrz`).

The zones here are the specimens of ICAO Doc 9303 (the made-up state "Utopia" and its
holder "Anna Maria Eriksson"), which every reader of such zones is tested with, and made-up
variants of them. No zone of a real document is here.
"""

from __future__ import annotations

import time

import pytest

from assay_api import mrz

# ICAO's specimens: a passport (TD3), a card of two lines (TD2), a card of three (TD1).
TD3 = (
    "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
)
TD2 = (
    "I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<",
    "D231458907UTO7408122F1204159<<<<<<<6",
)
TD1 = (
    "I<UTOD231458907<<<<<<<<<<<<<<<",
    "7408122F1204159UTO<<<<<<<<<<<6",
    "ERIKSSON<<ANNA<MARIA<<<<<<<<<<",
)
# A visa in the passport's size: no check digit over the whole zone.
VISA = (
    "V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L8988901C4XXX4009078F96121096ZE184226B<<<<<<",
)


def page(*lines: str, before: str = "REPUBLIC OF UTOPIA\nPassport", after: str = "") -> str:
    return "\n".join([before, *lines, after])


def changed(line: str, at: int, to: str) -> str:
    assert line[at] != to
    return line[:at] + to + line[at + 1 :]


def test_a_check_digit_is_the_weighted_sum_of_its_characters_modulo_ten() -> None:
    # The specimens' own fields and digits.
    assert mrz.check_digit("L898902C3") == 6
    assert mrz.check_digit("740812") == 2
    assert mrz.check_digit("120415") == 9
    assert mrz.check_digit("ZE184226B<<<<<") == 1
    assert mrz.check_digit("D23145890") == 7
    # A digit counts as itself, A to Z as 10 to 35, the filler as nothing.
    assert mrz.check_digit("<<<<") == 0
    assert mrz.check_digit("1") == 7 and mrz.check_digit("A") == 0 and mrz.check_digit("B") == 7
    assert mrz.check_digit("01") == 3 and mrz.check_digit("001") == 1


@pytest.mark.parametrize(
    ("lines", "checked"),
    [(TD3, 5), (TD2, 4), (TD1, 4), (VISA, 3)],
    ids=["passport", "two-line card", "three-line card", "visa"],
)
def test_each_specimen_is_read_and_every_check_digit_matches(
    lines: tuple[str, ...], checked: int
) -> None:
    [zone] = mrz.zones(page(*lines))
    assert zone.lines == lines
    assert (zone.checked, zone.failed) == (checked, ())


@pytest.mark.parametrize(
    ("lines", "line", "at", "to", "failed"),
    [
        # The passport: a character of each checked field, then a check digit itself.
        (TD3, 1, 3, "7", (mrz.DOCUMENT_NUMBER, mrz.WHOLE_ZONE)),
        (TD3, 1, 15, "5", (mrz.BIRTH_DATE, mrz.WHOLE_ZONE)),
        (TD3, 1, 22, "3", (mrz.EXPIRY_DATE, mrz.WHOLE_ZONE)),
        (TD3, 1, 30, "2", (mrz.OPTIONAL_NUMBER, mrz.WHOLE_ZONE)),
        (TD3, 1, 43, "7", (mrz.WHOLE_ZONE,)),
        (TD3, 1, 19, "3", (mrz.BIRTH_DATE, mrz.WHOLE_ZONE)),
        # A letter where a check digit stands does not match.
        (TD3, 1, 9, "H", (mrz.DOCUMENT_NUMBER, mrz.WHOLE_ZONE)),
        # The two cards.
        (TD2, 1, 14, "5", (mrz.BIRTH_DATE, mrz.WHOLE_ZONE)),
        (TD2, 1, 35, "5", (mrz.WHOLE_ZONE,)),
        (TD1, 0, 7, "4", (mrz.DOCUMENT_NUMBER, mrz.WHOLE_ZONE)),
        (TD1, 1, 9, "3", (mrz.EXPIRY_DATE, mrz.WHOLE_ZONE)),
        (TD1, 1, 29, "5", (mrz.WHOLE_ZONE,)),
        # A visa has no check over the whole zone.
        (VISA, 1, 14, "1", (mrz.BIRTH_DATE,)),
    ],
)
def test_a_changed_character_fails_the_check_of_its_field_and_of_the_whole_zone(
    lines: tuple[str, ...], line: int, at: int, to: str, failed: tuple[str, ...]
) -> None:
    altered = list(lines)
    altered[line] = changed(lines[line], at, to)
    [zone] = mrz.zones(page(*altered))
    assert zone.failed == failed
    assert set(zone.failed) <= set(mrz.FIELDS)


def test_what_is_not_checked_a_name_a_nationality_a_sex() -> None:
    """The names, the issuing state, the nationality and the sex have no check digit: a
    change there is not seen, and the test says so."""
    for line, at, to in ((0, 6, "X"), (1, 11, "X"), (1, 20, "M")):
        altered = list(TD3)
        altered[line] = changed(TD3[line], at, to)
        [zone] = mrz.zones(page(*altered))
        assert zone.failed == (), (line, at)


def test_a_number_that_is_not_there_has_no_check_digit_to_compare() -> None:
    # A passport with no optional number: its field and its check digit are fillers.
    empty = TD3[1][:28] + "<" * 15
    whole = mrz.check_digit(empty[0:10] + empty[13:20] + empty[21:43])
    [zone] = mrz.zones(page(TD3[0], empty + str(whole)))
    assert (zone.checked, zone.failed) == (4, ())
    # A card whose number is longer than its field carries the check digit elsewhere.
    long_number = TD1[0][:14] + "<" + TD1[0][15:]
    [zone] = mrz.zones(page(long_number, TD1[1], TD1[2]))
    assert zone.checked == 3 and mrz.DOCUMENT_NUMBER not in zone.failed


def test_a_zone_is_found_whatever_spacing_and_case_the_page_text_gives_its_lines() -> None:
    spaced = " ".join(TD3[1][i : i + 4] for i in range(0, 44, 4))
    text = page("  " + TD3[0].lower() + "  ", "", spaced, after="Signature of bearer")
    [zone] = mrz.zones(text)
    assert zone.lines == TD3 and zone.failed == ()
    # Two zones on one page are two zones.
    assert len(mrz.zones(page(*TD3, "Card:", *TD1))) == 2


@pytest.mark.parametrize(
    "text",
    [
        "",
        "REPUBLIC OF UTOPIA\nPassport\nSurname: ERIKSSON\nGiven names: ANNA MARIA",
        # One line of a zone alone, and a line cut short.
        TD3[0],
        TD3[0] + "\n" + TD3[1][:40],
        # Lines of a zone's length with no double filler: a reference, a hash.
        "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R8S9T0U1V2\nA1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R8S9T0U1V2",
        # Something between the two lines: not one zone.
        TD3[0] + "\nPage 2\n" + TD3[1],
        # A character no zone has.
        TD3[0] + "\n" + TD3[1].replace("C", "*", 1),
    ],
)
def test_text_that_holds_no_whole_zone_gives_none(text: str) -> None:
    assert mrz.zones(text) == []


def test_the_zone_is_shown_with_its_numbers_cut_to_their_last_four() -> None:
    [zone] = mrz.zones(page(*TD3))
    assert zone.shown == (
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<< / "
        "\u2022\u2022\u2022\u202202C36UTO7408122F1204159\u2022\u2022\u2022\u2022226B10"
    )
    assert "L898902C3" not in zone.shown and "ZE184226B" not in zone.shown
    [card] = mrz.zones(page(*TD1))
    assert "D23145890" not in card.shown and card.shown.startswith(
        "I<UTO\u2022\u2022\u2022\u20225890"
    )
    # A number of four characters or fewer is shown as it is: nothing would be hidden.
    assert mrz._cut("AB12<<<<<") == "AB12<<<<<"


def test_reading_takes_time_in_proportion_to_the_text() -> None:
    """Text from an uploaded document: a hostile page of zone-like lines costs a pass over
    its lines and no more, and at most `MAX_ZONES` zones are read."""
    hostile = "\n".join([TD3[0], TD3[1]] * 20_000 + ["<" * 44] * 20_000 + ["A<" * 5_000])
    started = time.perf_counter()
    found = mrz.zones(hostile)
    assert time.perf_counter() - started < 5.0
    assert len(found) == mrz.MAX_ZONES
    # A line longer than any zone's is passed over whatever it holds.
    assert mrz.zones("<" * 100_000 + "\n" + TD3[0] + "\n" + TD3[1]) != []
