"""The pieces of a page's text that were drawn out of place: the rule itself (owner,
2026-12-04).

PDFium gives a page's text in the order its pieces were drawn. On a form filled through an
e-signature service every filled value is drawn after the form, so in that order each value
is apart from its label. A model shown such text put values under the wrong labels, and no
check flagged them: the worst fault found so far (owner).

**The page's main text stays in the order its author drew it** (owner, 2026-12-04: no page
is sorted into lines, and no count of steps back up the page decides anything). The sandbox
child's page reader finds only the pieces that were drawn late, over text already on the
page, and says where each is printed, as a list of moves (`jobs.moves_of`).

These tests hold the rule on words given as plain values: `[left, top, width, height,
text]`, in units of a ten-thousandth of the page, as a page record lists them. The tests of
whole made-up pages, read by PDFium, are in `test_placed_text_pages.py`; applying the moves
is in `test_placed_text_apply.py`.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from assay_workers.sandbox import jobs, runner
from assay_workers.worker import placed, quality

Word = list[Any]
HIGH = 100  # a word's height, in units
PITCH = 200  # from one line's top to the next


def word(left: int, top: int, text: str = "w", width: int = 300) -> Word:
    return [left, top, width, HIGH, text]


def line(top: int, count: int, left: int = 500, text: str = "w") -> list[Word]:
    """`count` words on one line, from `left` rightwards."""
    return [word(left + 400 * index, top, text) for index in range(count)]


def column(top: int, lines: int, words: int, left: int = 500) -> list[Word]:
    """Lines one under the other, each of `words` words."""
    return [w for row in range(lines) for w in line(top + PITCH * row, words, left)]


def late(words: list[Word], turned: list[bool] | None = None) -> list[bool]:
    """For each drawn line of the words, whether it is late."""
    return jobs.late_lines(jobs.drawn_lines(words, turned or [False] * len(words)))


def moves(words: list[Word]) -> list[list[int]]:
    found, count = jobs.moves_of(words, [False] * len(words))
    assert count == len(found)
    return found


def text_of(words: list[Word]) -> str:
    """The words as a text, a drawn line a line, with the moves applied to it."""
    lines = jobs.drawn_lines(words, [False] * len(words))
    drawn = "\n".join(" ".join(w[4] for w in words[at.first : at.first + at.words]) for at in lines)
    found = moves(words)
    if not found:
        return drawn
    moved = placed.applied(drawn, words, found)
    assert moved is not None
    return moved[0]


# --- The numbers ----------------------------------------------------------------------------------


def test_the_rules_numbers_are_named_and_no_count_of_steps_decides() -> None:
    """Owner, 2026-12-04: "no count separates the filled form from pages that read
    correctly today." The threshold of three is gone; what is left has a name each."""
    assert (jobs.NEAR_ROWS, jobs.COLUMN_LINES, jobs.COLUMN_WORDS_A_LINE) == (3, 5, 5)
    assert jobs.MAX_MOVES == 2_000 == runner.MAX_MOVES
    assert not hasattr(jobs, "PLACE_FROM_STEPS") and not hasattr(jobs, "is_placed")
    # The five ways a move puts its words, the same numbers on both sides of the sandbox.
    names = ("MOVE_AFTER", "MOVE_BEFORE", "MOVE_LINE_AFTER", "MOVE_LINE_BEFORE", "MOVE_SAME_LINE")
    assert [getattr(jobs, name) for name in names] == [0, 1, 2, 3, 4]
    assert [getattr(runner, name) for name in names] == [0, 1, 2, 3, 4]


def test_a_step_back_up_is_a_word_printed_wholly_above_the_word_before_it() -> None:
    """Counted for the readout, as before. It decides nothing."""
    below = word(500, 2000)
    # Wholly above: its foot is higher than the other's top.
    assert jobs.steps_back_up([below, word(500, 1899)]) == 1
    # Its foot at the other's top, or overlapping it: the same line, or the next. No step.
    assert jobs.steps_back_up([below, word(500, 1900)]) == 0
    assert jobs.steps_back_up([below, word(900, 1950)]) == 0
    assert jobs.steps_back_up([below, word(500, 2150)]) == 0
    assert jobs.steps_back_up([]) == 0 == jobs.steps_back_up([below])
    assert jobs.steps_back_up(column(1000, 40, 8)) == 0


# --- Drawn lines ----------------------------------------------------------------------------------


def test_a_drawn_line_is_consecutive_words_on_one_band_going_left_to_right() -> None:
    words = [
        *line(1000, 3),  # one line
        *line(1200, 2),  # the next: below
        word(4000, 1000),  # back up to the first line's band: a line of its own
        word(4400, 1020),  # goes on from it: its middle is inside the band
        word(500, 1020),  # the same band, but further left: a new line
    ]
    lines = jobs.drawn_lines(words, [False] * len(words))
    assert [(at.first, at.words) for at in lines] == [(0, 3), (3, 2), (5, 2), (7, 1)]
    assert [(at.top, at.foot) for at in lines] == [
        (1000, 1100),
        (1200, 1300),
        (1000, 1120),
        (1020, 1120),
    ]


def test_a_turned_word_is_in_no_line_and_ends_the_line_before_it() -> None:
    words = [word(500, 1000), word(900, 1000), word(1300, 1000), word(1700, 1000)]
    lines = jobs.drawn_lines(words, [False, False, True, False])
    assert [(at.first, at.words) for at in lines] == [(0, 2), (3, 1)]
    assert jobs.drawn_lines(words, [True] * 4) == []


# --- Which lines are late -------------------------------------------------------------------------


def test_a_page_typed_from_top_to_bottom_has_no_late_line() -> None:
    assert late(column(1000, 40, 8)) == [False] * 40
    assert moves(column(1000, 40, 8)) == []


def test_the_first_line_and_every_line_that_goes_on_down_the_page_is_main_text() -> None:
    """Clause 1: a line whose middle is below the foot of the lowest line that went on
    down the page before it."""
    # A footer drawn first, then the page's lines from the top: the first of them goes back
    # up and is near (one line lies below it); the rest go on down from it.
    footer_first = [word(500, 9000, "footer"), *column(1000, 6, 2)]
    assert late(footer_first) == [False] * 7


@pytest.mark.parametrize(("deep", "is_late"), [(2, False), (3, False), (4, False), (5, True)])
def test_a_line_that_goes_back_up_a_little_is_its_authors_order(deep: int, is_late: bool) -> None:
    """Clause 2b: a table drawn cell by cell. After a cell of `deep` lines the next cell
    goes back up to the row's first line: at most `NEAR_ROWS` main lines lie wholly below it
    (a cell of four lines), and it stays where it was drawn. After a cell of five it is
    late."""
    cell = [word(500, 1000 + PITCH * row) for row in range(deep)]
    beside = word(4000, 1000)
    under = word(500, 1000 + PITCH * deep)  # the next row: it goes on down the page
    answer = late([*cell, beside, under])
    assert answer == [False] * deep + [is_late, False]
    assert bool(moves([*cell, beside, under])) is is_late


def test_an_audit_trails_date_time_and_action_stay_as_they_were_drawn() -> None:
    """Each row: the date, the time under it, then the action beside the date. One line
    lies below the action when it is drawn: near, every time."""
    words: list[Word] = []
    for row in range(10):
        top = 1000 + 2 * PITCH * row
        words += [
            word(500, top, "date"),
            word(500, top + PITCH, "time"),
            word(3000, top, "action"),
        ]
    assert late(words) == [False] * 30 and moves(words) == []
    assert jobs.steps_back_up(words) == 10  # and still it "goes back up" ten times


def test_the_lines_that_go_back_up_are_counted_by_what_the_rule_made_of_them() -> None:
    """For the readout: columns, near, late. A page of two columns with a wrapped table
    cell in it and three values drawn after it, each above the one before."""
    page = [
        *column(1000, 12, 6),
        *column(1000, 12, 6, left=5500),
        word(500, 4000),
        word(500, 4200),
        word(3000, 4000),  # the next cell: back up a line
        *[word(9000, top, "value") for top in (3000, 2000, 1500)],
    ]
    lines = jobs.drawn_lines(page, [False] * len(page))
    assert jobs.step_kinds(lines) == (1, 1, 3)
    assert jobs.steps_back_up(page) == 5
    assert jobs.step_kinds(jobs.drawn_lines(column(1000, 40, 8), [False] * 320)) == (0, 0, 0)


def test_a_piece_drawn_far_up_the_page_is_late_and_so_is_what_follows_it() -> None:
    """Clauses 2c and 3: a filled form. The labels from the top down; then the values. The
    first goes far back up; each one after it is beside or above the last label, so it is
    what the one before it was, whether it goes back up or not."""
    labels = [word(500, 1000 + PITCH * row, "Label:") for row in range(8)]
    for order in ((3, 0, 6, 1, 7, 4, 2, 5), tuple(range(8)), (0, 7, 6, 5, 4, 3, 2, 1)):
        values = [word(3000, 1000 + PITCH * row, f"value{row}") for row in order]
        assert late(labels + values) == [False] * 8 + [True] * 8, order
        assert text_of(labels + values) == "\n".join(f"Label: value{row}" for row in range(8))


def test_the_main_text_goes_on_after_a_late_piece() -> None:
    """Clause 1 again: a header drawn after the page's first paragraph, then the page goes
    on below the paragraph. The header is late; what follows is main text."""
    words = [*column(2000, 6, 3), *line(500, 2, text="header"), *column(3400, 4, 3)]
    assert late(words) == [False] * 6 + [True] + [False] * 4
    assert text_of(words).split("\n")[0] == "header header"


def test_known_limit_after_furniture_drawn_first_a_late_piece_makes_what_follows_late() -> None:
    """**A known limit.** A footer drawn before the page's text: nothing after it "goes on
    down the page" from the lowest line, unless it begins a column. Short lines after it
    are near, and main text. But once a piece is late, the short lines drawn after it are
    late too (clause 3), and are put by where they are printed: here that is the order they
    were drawn in, so the text reads the same; they count as moved."""
    footer = word(500, 9000, "footer")
    labels = [word(500, 1000 + PITCH * row, f"L{row}") for row in range(8)]
    stamp = word(5000, 1000, "stamp")
    more = [word(500, 2600 + PITCH * row, f"M{row}") for row in range(3)]
    assert late([footer, *labels]) == [False] * 9
    assert late([footer, *labels, stamp, *more]) == [False] * 9 + [True] * 4
    assert text_of([footer, *labels, stamp, *more]).split("\n") == [
        "footer",
        "L0 stamp",
        *(f"L{row}" for row in range(1, 8)),
        "M0",
        "M1",
        "M2",
    ]
    # Running text drawn after the piece is main text: with the piece, it begins a column
    # (the piece then stays where it was drawn, before the text).
    prose = column(2600, 6, 6)
    assert late([footer, *labels, stamp, *prose]) == [False] * 16
    # After a second late piece the same text is a column of its own, and main text again.
    other = word(5000, 1400, "stamp")
    assert late([footer, *labels, stamp, other, *column(400, 6, 6, left=5500)]) == (
        [False] * 9 + [True, True] + [False] * 6
    )


def test_after_a_late_piece_a_small_step_back_up_is_late_too() -> None:
    """Clause 2b needs the line before to be main text: once values are being drawn, one
    that lands a row above the last is a value too."""
    labels = [word(500, 1000 + PITCH * row, "Label:") for row in range(8)]
    values = [word(3000, 1000 + PITCH * row, f"value{row}") for row in (0, 7, 6)]
    assert late(labels + values) == [False] * 8 + [True] * 3


@pytest.mark.parametrize(
    ("lines", "words", "is_column"),
    [(5, 5, True), (12, 8, True), (4, 9, False), (5, 4, False), (12, 2, False), (1, 30, False)],
)
def test_a_line_that_begins_a_column_of_text_is_main_text(
    lines: int, words: int, is_column: bool
) -> None:
    """Clause 2a: the lines from one that goes back up to the next that does are a column
    when they are on five rows or more, of five words or more a row on average. A stretch
    of short lines (filled values) or of few lines is none."""
    page = column(1000, 20, 8) + column(1000, lines, words, left=5500)
    answer = late(page)
    assert answer[:20] == [False] * 20
    assert answer[20:] == [not is_column] * lines


def test_columns_stay_and_values_drawn_after_them_move() -> None:
    sections = [
        w
        for section in range(3)
        for w in (
            column(1000 + 2500 * section, 12, 6) + column(1000 + 2500 * section, 12, 6, left=5500)
        )
    ]
    assert not any(late(sections))
    values = [word(9000, top, "value") for top in (5000, 3000, 1500)]
    assert late(sections + values)[-3:] == [True] * 3
    # A column that begins after late pieces is still a column.
    again = sections + values + column(1000, 6, 6, left=9300)
    assert late(again)[-6:] == [False] * 6


def test_a_turned_word_is_main_text_and_takes_no_part() -> None:
    labels = [word(500, 1000 + PITCH * row, "Label:") for row in range(8)]
    up_the_margin = [word(100, 6000, "up"), word(100, 5000, "the"), word(100, 4000, "margin")]
    value = word(3000, 1000, "value")
    words = [*labels, *up_the_margin, value]
    turned = [False] * 8 + [True] * 3 + [False]
    found, count = jobs.moves_of(words, turned)
    # Only the value moves; no turned word is moved, and none is moved to.
    assert found == [[11, 1, 0, jobs.MOVE_AFTER]] and count == 1


def test_words_whose_boxes_cannot_be_read_give_no_move() -> None:
    """Every word at one place: nothing goes back up, so nothing is late."""
    nowhere = [[0, 10000, 0, 0, f"w{index}"] for index in range(500)]
    assert jobs.steps_back_up(nowhere) == 0
    assert jobs.moves_of(nowhere, [False] * 500) == ([], 0)


# --- Where a late piece goes ----------------------------------------------------------------------


def form(rows: int = 8) -> list[Word]:
    return [word(500, 1000 + PITCH * row, f"Label{row}:") for row in range(rows)]


def test_a_late_word_goes_after_the_main_word_that_begins_nearest_on_its_left() -> None:
    row = [word(500, 1000, "Name:"), word(5000, 1000, "Date:")]
    rest = [word(500, 1000 + PITCH * n, f"L{n}") for n in range(1, 8)]
    values = [
        word(6000, 1000, "10/02/2026"),
        word(1500, 1000, "Ava"),
        word(1900, 1000, "Testperson"),
    ]
    found = moves([*row, *rest, *values])
    # Each after its own label, on the label's line; the two words of the name are one move.
    assert found == [[10, 2, 0, jobs.MOVE_AFTER], [9, 1, 1, jobs.MOVE_AFTER]]
    assert text_of([*row, *rest, *values]).split("\n")[0] == "Name: Ava Testperson Date: 10/02/2026"


def test_a_late_word_left_of_every_main_word_on_its_row_goes_before_the_rows_first() -> None:
    labels = [word(3000, 1000 + PITCH * n, f"L{n}") for n in range(8)]
    tick = word(500, 1000, "X")
    assert moves([*labels, tick]) == [[8, 1, 0, jobs.MOVE_BEFORE]]
    assert text_of([*labels, tick]).split("\n")[0] == "X L0"


def test_several_late_pieces_on_one_row_keep_left_to_right_order() -> None:
    """Whatever order they were drawn in."""
    labels = form()
    pieces = [word(7000, 1000, "third"), word(3000, 1000, "first"), word(5000, 1000, "second")]
    assert text_of([*labels, *pieces]).split("\n")[0] == "Label0: first second third"
    # Moves to one word are listed in the order they are applied. The two that were drawn
    # one after the other, left to right, are one move.
    assert moves([*labels, *pieces]) == [[9, 2, 0, jobs.MOVE_AFTER], [8, 1, 0, jobs.MOVE_AFTER]]


def test_a_late_piece_with_no_main_word_on_its_band_is_a_line_of_its_own() -> None:
    """Between the lines above and below it: after the last word of the nearest row above."""
    labels = [word(500, 1000 + 2 * PITCH * row, f"Label{row}:") for row in range(8)]
    # Between the first and the second label's rows, and far above the last line drawn.
    between = [
        word(3000, 1000 + PITCH, "on"),
        word(3400, 1000 + PITCH, "its"),
        word(3800, 1000 + PITCH, "own"),
    ]
    assert moves([*labels, *between]) == [[8, 3, 0, jobs.MOVE_LINE_AFTER]]
    assert text_of([*labels, *between]).split("\n")[:3] == ["Label0:", "on its own", "Label1:"]


def test_a_late_piece_above_every_main_line_is_a_line_before_the_top_rows_first_word() -> None:
    body = column(2000, 8, 3)
    header = line(500, 2, text="header")
    assert moves([*body, *header]) == [[24, 2, 0, jobs.MOVE_LINE_BEFORE]]
    assert text_of([*body, *header]).split("\n")[:2] == ["header header", "w w w"]


def test_late_pieces_on_one_band_of_their_own_share_a_line_left_to_right() -> None:
    body = column(2000, 8, 3)
    # Two pieces above the body on one band, the right one drawn first; a third above them.
    pieces = [word(6000, 800, "right"), word(500, 800, "left"), word(500, 400, "top")]
    found = moves([*body, *pieces])
    assert found == [
        [26, 1, 0, jobs.MOVE_LINE_BEFORE],
        [25, 1, 0, jobs.MOVE_LINE_BEFORE],
        [24, 1, 0, jobs.MOVE_SAME_LINE],
    ]
    assert text_of([*body, *pieces]).split("\n")[:3] == ["top", "left right", "w w w"]


def test_a_row_is_the_main_words_whose_middles_are_within_its_first_words_band() -> None:
    words = [
        [500, 1000, 600, 100, "Label:"],
        # In larger type, its baseline a little lower: its middle (1040) is in the band.
        [3000, 970, 600, 140, "larger"],
        # Its middle is under the foot of the row's highest word: the next row.
        [3000, 1070, 600, 100, "under"],
    ]
    assert jobs.rows_of(words, [0, 1, 2]) == [[0, 1], [2]]
    # Rows from the top down, a row's words from left to right, whatever order they came in.
    assert jobs.rows_of(words, [2, 1, 0]) == [[0, 1], [2]]
    assert jobs.rows_of(words, []) == []


@pytest.mark.parametrize(
    ("first", "last", "turned"),
    [
        ((100, 500), (400, 500), False),  # across the page
        ((100, 500), (400, 700), False),  # a slant, less than a diagonal
        ((100, 500), (400, 800), False),  # exactly a diagonal
        ((100, 500), (400, 801), True),  # steeper than a diagonal
        ((100, 500), (100, 100), True),  # up the page
        ((100, 500), (100, 900), True),  # down the page
        ((400, 500), (100, 500), True),  # backwards
        ((100, 500), (100, 500), False),  # every character at one place: nothing to say
    ],
)
def test_a_word_is_turned_when_it_is_not_written_from_left_to_right(
    first: tuple[int, int], last: tuple[int, int], turned: bool
) -> None:
    assert jobs._turned(first, last) is turned


# --- The work is bounded --------------------------------------------------------------------------


def test_a_page_with_more_moves_than_the_list_holds_sends_none_and_says_how_many() -> None:
    labels = [[500, 3 * row, 10, 2, "L"] for row in range(3000)]
    # A value a row, drawn from the foot of the page up.
    values = [[5000, 3 * row, 10, 2, "v"] for row in range(3000)][::-1]
    found, count = jobs.moves_of(labels + values, [False] * 6000)
    assert count > jobs.MAX_MOVES and found == []
    # One fewer than the cap's worth of values: the list is sent.
    few = values[-jobs.MAX_MOVES :]
    found, count = jobs.moves_of(labels + few, [False] * (3000 + len(few)))
    assert count == len(found) <= jobs.MAX_MOVES and found


@pytest.mark.parametrize("shape", ["one row", "a row each", "hostile boxes", "a late word each"])
def test_the_work_grows_with_the_pages_words_and_no_faster(shape: str) -> None:
    """A page record holds at most 256 KB of text: about 130,000 words of one character.
    Whatever their boxes say, finding the moves is two sorts and a pass, and applying them
    is a pass. (A pass that compared every word with every row would take hours here.)"""
    count = 130_000
    if shape == "one row":
        words = [[index % 9000, 5000, 5, HIGH, "w"] for index in range(count)]
    elif shape == "a row each":
        # Every word above the one before it: as many steps back up as words.
        words = [[500, (count - index) % 9900, 5, 0, "w"] for index in range(count)]
    elif shape == "hostile boxes":
        # Tall, short, overlapping, and in no order.
        words = [
            [(index * 7919) % 9000, (index * 104729) % 9000, 5, (index * 31) % 3000, "w"]
            for index in range(count)
        ]
    else:
        # Half the words on one row, five lines under it, then the other half drawn over
        # the row from right to left: every one of them late, each a move of its own.
        half = count // 2
        words = [[index % 9000, 1000, 1, 50, "w"] for index in range(half)]
        words += [[500, 2000 + 200 * row, 1, 50, "w"] for row in range(5)]
        words += [[(half - index) % 9000, 1000, 1, 50, "w"] for index in range(half)]
    began = time.perf_counter()
    steps = jobs.steps_back_up(words)
    found, late_pieces = jobs.moves_of(words, [False] * len(words))
    text = " ".join("w" for _ in words)
    moved = placed.applied(text, words[: jobs.MAX_WORDS], found) if found else None
    took = time.perf_counter() - began
    assert took < 30, took
    assert 0 <= steps < len(words) and late_pieces >= len(found)
    if shape == "a late word each":
        assert late_pieces > jobs.MAX_MOVES and found == []
    if moved is not None:
        assert sorted(moved[0].split()) == sorted(text.split())


# --- What the child sends, and what the parent accepts --------------------------------------------


RECORD: dict[str, Any] = {
    "kind": "page",
    "page": 1,
    "width": 612.0,
    "height": 792.0,
    "rotation": 0,
    "objects": 1,
    "image_coverage": 0.0,
    "annotations": 0,
    "oversize": False,
    "text": "Label: other value",
    "words": [(500, 1000, 600, 100, "Label:"), (500, 1200, 600, 100, "other")],
}


def test_a_page_record_carries_its_moves_as_numbers_only() -> None:
    # A record that names none has none (a stand-in's, a page with no text).
    plain = runner.PageRecord.model_validate(RECORD)
    assert plain.moves == [] and plain.late == 0
    moved = runner.PageRecord.model_validate(RECORD | {"moves": [(2, 1, 0, 0)], "late": 1})
    assert moved.moves == [(2, 1, 0, 0)] and moved.late == 1
    # Through the channel, as the child writes it: lists of numbers.
    line_ = runner.PageRecord.model_validate(RECORD | {"moves": [(2, 1, 0, 0)], "late": 1})
    assert runner.PageRecord.model_validate_json(line_.model_dump_json()) == line_


@pytest.mark.parametrize(
    "bad",
    [
        {"moves": [(2, 1, 0)]},  # three numbers
        {"moves": [(2, 1, 0, 0, 0)]},  # five
        {"moves": [(2, 1, 0, 5)]},  # no such way to put it
        {"moves": [(2, 0, 0, 0)]},  # no words
        {"moves": [(-1, 1, 0, 0)]},
        {"moves": [(2, 1, -1, 0)]},
        {"moves": [("2", 1, 0, 0)]},  # a number as text
        {"moves": [(2.0, 1, 0, 0)]},
        {"moves": [(2, 1, 0, "after")]},  # a word of any kind
        {"moves": [(True, 1, 0, 0)]},
        {"moves": [(2, 1, 0, 0)] * (runner.MAX_MOVES + 1)},
        {"moves": [(runner.MAX_PAGE_TEXT_BYTES, 1, 0, 0)]},
        {"moves": "none"},
        {"late": -1},
        {"late": "many"},
        {"placed": True},  # the child does not decide that
    ],
)
def test_a_record_whose_moves_are_not_numbers_in_range_is_refused(bad: dict[str, Any]) -> None:
    """A malformed record is a child that misbehaved: the record is refused whole, as for
    any other field. (Moves that are well formed and do not fit the page's text leave the
    page as drawn: `test_placed_text_apply.py`.)"""
    with pytest.raises(ValueError):
        runner.PageRecord.model_validate(RECORD | bad)


def test_a_page_sent_without_its_text_has_no_moves() -> None:
    oversize = RECORD | {"oversize": True, "text": "", "words": []}
    assert runner._checked_text(runner.PageRecord.model_validate(oversize)).oversize
    for extra in ({"moves": [(2, 1, 0, 0)]}, {"late": 3}):
        with pytest.raises(runner.RecordRefused):
            runner._checked_text(runner.PageRecord.model_validate(oversize | extra))


def test_the_score_is_the_same_with_the_moves_applied() -> None:
    """The quality score decides which pages go to Textract. It is taken on the drawn text;
    the text with its moves applied has the same words, every one, so the same characters
    and the same legible share: applying the moves cannot send a page to Textract or keep
    one from it, and the legible share cannot fall."""
    drawn = "Name:\nDate of birth:\nAmount requested:\nAva Testperson\n10/02/2026\n$100.00"
    moved = placed.applied(drawn, [], [[6, 2, 0, 0], [8, 1, 3, 0], [9, 1, 5, 0]])
    assert moved is not None
    assert moved[0] == "Name: Ava Testperson\nDate of birth: 10/02/2026\nAmount requested: $100.00"
    for coverage in (0.0, 0.05, 0.4):
        one = quality.score(drawn, image_coverage=coverage, annotations=0, objects=3)
        other = quality.score(moved[0], image_coverage=coverage, annotations=0, objects=3)
        assert one == other
    assert quality.legibility(drawn) == quality.legibility(moved[0])
