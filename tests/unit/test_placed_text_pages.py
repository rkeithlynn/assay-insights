"""The pieces of a page's text that were drawn out of place: made-up pages, read by PDFium
(owner, 2026-12-04).

Each page here is drawn in an order the test chooses (`placed_pages`), written as a PDF and
read by the text step's own reader (`sandbox.jobs._read_layer`), in this process; its
moves are applied by the parent's own function (`placed.applied`). **The page's main text
stays in the order its author drew it**: only the pieces drawn late, over text already on
the page, are put where they are printed.

"Steps" is how often the order of the text goes back up the page (the count of 2026-12-03,
which decides nothing any more). "Late" is the pieces found drawn out of place; "moved", the
words they are, of the page's words.

| Page | Steps | Late | Moved | What comes of it |
| --- | --- | --- | --- | --- |
| A filled form, its values drawn after it out of order | 5 | 8 | 10 of 41 | each beside its label |
| The same, its values drawn from the top down | 1 | 8 | 10 of 41 | the same text |
| A letter, in order | 0 | 0 | 0 | as drawn |
| Its header drawn last | 1 | 1 | 8 of 101 | the header is the first line |
| Its notice line drawn last | 1 | 1 | 11 of 101 | the notice is under the header |
| Its footer drawn last | 0 | 0 | 0 | as drawn |
| Its initials drawn last | 1 | 2 | 2 of 101 | each where it is printed |
| All four drawn last | 1 | 4 | 21 of 101 | the text of the letter drawn in order |
| A table drawn cell by cell, cells wrapped | 5 | 0 | 0 | as drawn, byte for byte |
| A table drawn a row at a time | 0 | 0 | 0 | as drawn |
| A table drawn a column at a time (known limit) | 3 | 21 | 22 of 55 | one line a row |
| An audit trail, rows drawn date, time, the rest | 6 | 0 | 0 | as drawn, byte for byte |
| Its second page, no title | 4 | 0 | 0 | as drawn, byte for byte |
| That page with the notice line drawn last | 5 | 1 | 11 of 66 | notice first; every row as drawn |
| Two columns; three; sections of columns | 1 to 4 | 0 | 0 | as drawn |
| Columns, the running title drawn last | 2 or 3 | 1 | 12 | the title is the first line |
| A filled form with signature stamps drawn last | 6 | 10 | 24 of 62 | the stamps are read |
| A filled form with an envelope stamp drawn last | 6 | 9 | 13 of 123 | the stamp is found |

On every changed page the main text is as it was drawn: only the late pieces moved.

A page a rule places as an audit trail keeps its drawn order whatever moves it has: that is
the parent's to decide (`placed.kept_as_drawn`), and is held here beside the pages it is
about and through the text step in `test_placed_text_step.py`.

Every name, number, date and identifier is made up.
"""

from __future__ import annotations

import uuid
from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs
from assay_workers.worker import chunking, placed, quality, split, stamps
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401


def one(script: ModuleType, page: pp.Page, **options: Any) -> pp.Seen:  # noqa: F811
    [seen] = pp.seen(pp.document(script, [page], **options))
    return seen


def counts(seen: pp.Seen) -> tuple[int, int, int]:
    """(steps back up the page, late pieces, words moved)."""
    return seen.read.steps, seen.read.late, seen.moved


def unchanged(seen: pp.Seen) -> bool:
    return not seen.read.moves and seen.read.late == 0 and seen.text == seen.drawn


def words_lie_in_the_text_in_order(seen: pp.Seen) -> bool:
    """Each word of the list is found in the text, after the word before it: what the
    chunks' and the stamps' word positions need (`chunking.word_places`)."""
    listed = [word[4] for word in seen.words]
    return listed == seen.text.split()[: len(listed)] and (
        chunking.word_places(seen.text, listed) is not None
    )


def kept(texts: list[pp.Seen]) -> set[int]:
    """The pages of a document that keep their drawn order, as the text step decides it."""
    return placed.kept_as_drawn(
        len(texts),
        lambda page: texts[page - 1].drawn,
        lambda page: texts[page - 1].text,
        [number for number, page in enumerate(texts, start=1) if page.changed],
    )


def without(text: str, pieces: list[str]) -> list[str]:
    """A text's words with each of `pieces` taken out once, where it stands whole."""
    words = text.split()
    for piece in pieces:
        wanted = piece.split()
        at = next(i for i in range(len(words)) if words[i : i + len(wanted)] == wanted)
        del words[at : at + len(wanted)]
    return words


# --- A filled form --------------------------------------------------------------------------------

FORM_OWN = "\n".join([pp.NOTE, pp.FORM_TITLE, *(label for label, _value in pp.FORM_ROWS)])
FORM_FILLED = "\n".join([pp.NOTE, pp.FORM_TITLE, *pp.FORM_LINES])


def test_a_filled_forms_text_has_each_value_beside_its_label(script: ModuleType) -> None:  # noqa: F811
    seen = one(script, pp.form_page())
    # As PDFium gives it: the form's lines, then every value, in the order they were drawn.
    values = [pp.FORM_ROWS[index][1] for index in pp.DRAW_ORDER]
    assert seen.drawn == "\n".join([FORM_OWN, *values])
    assert counts(seen) == (5, 8, 10)
    # Each value is beside its label, on the label's line.
    assert seen.text == FORM_FILLED
    # **The form's own text is as it was drawn, byte for byte**: take the values out again.
    stripped = seen.text
    for value in values:
        stripped = stripped.replace(" " + value, "", 1)
    assert stripped == FORM_OWN == seen.drawn[: len(FORM_OWN)]
    # Nothing is lost and nothing added.
    assert sorted(seen.text.split()) == sorted(seen.drawn.split())
    assert words_lie_in_the_text_in_order(seen)


@pytest.mark.parametrize(
    ("order", "steps"),
    [
        (pp.TOP_DOWN, 1),
        (pp.DRAW_ORDER, 5),
        ((0, 7, 6, 5, 4, 3, 2, 1), 7),
        ((2, 3, 0, 1, 6, 7, 4, 5), 3),
    ],
)
def test_the_values_are_placed_whatever_order_they_were_drawn_in(
    script: ModuleType,  # noqa: F811
    order: tuple[int, ...],
    steps: int,
) -> None:
    """**No count of steps decides** (owner, 2026-12-04). Values drawn from the top down go
    back up the page once: under the threshold of 2026-12-03 that form was left as drawn,
    every value apart from its label."""
    seen = one(script, pp.form_page(order))
    assert counts(seen) == (steps, 8, 10)
    assert seen.text == FORM_FILLED


def test_known_limit_a_value_drawn_first_within_three_rows_of_the_forms_last_line_stays(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit, held so that it is seen.** A line that goes back up a little, after
    main text, is its author's order: a table drawn cell by cell, an audit trail's row. A
    form's value drawn first of all the values, one to three rows above the form's last
    line, looks exactly like that, and stays where it was drawn. Every value drawn after a
    piece that went far up is placed."""
    # The routing number (the last row but one) is drawn first; then the rest, top down.
    seen = one(script, pp.form_page((6, 0, 1, 2, 3, 4, 5, 7)))
    assert counts(seen) == (2, 7, 9)
    lines = seen.text.split("\n")
    assert lines[-3:] == ["Routing number:", "Account number: 0000447712", "000000518"]
    assert all(line in lines for line in [*pp.FORM_LINES[:6], pp.FORM_LINES[7]])
    # From the foot of the form up: the last row's value follows its label as drawn; the
    # two above it are near, and stay; from the fourth on, every value is placed.
    seen = one(script, pp.form_page(pp.BOTTOM_UP))
    assert counts(seen) == (7, 5, 7)
    lines = seen.text.split("\n")
    assert lines[-5:] == [
        "First payment date:",
        "Routing number:",
        "Account number: 0000447712",
        "000000518",
        "11/05/2026",
    ]
    assert all(line in lines for line in pp.FORM_LINES[:5])


def test_known_limit_a_form_of_three_rows_filled_from_the_top_down_is_left_as_drawn(
    script: ModuleType,  # noqa: F811
) -> None:
    """**The same limit, on a small form.** Every value of a three-row block is within three
    rows of its last line, so none is told from a table's cell: the text stays as drawn,
    each value apart from its label, as it is today."""
    seen = one(script, pp.short_form_page())
    assert counts(seen) == (1, 0, 0) and unchanged(seen)
    assert seen.text.split("\n")[-6:] == [
        *(label for label, _value in pp.SHORT_ROWS),
        *(value for _label, value in pp.SHORT_ROWS),
    ]


def test_known_limit_five_long_values_drawn_from_the_top_down_read_as_a_column(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit of the column guard.** Lines that begin where the text goes back up
    are a column when they are on five rows or more and have five words or more a row:
    five filled values of five words or more each are that, and stay where they were
    drawn."""
    seen = one(script, pp.long_values_page())
    assert counts(seen) == (1, 0, 0) and unchanged(seen)
    assert seen.text.split("\n")[-5:] == list(pp.LONG_VALUES)


def test_file_38s_pages_have_every_value_beside_its_label_and_the_forms_text_as_drawn(
    script: ModuleType,  # noqa: F811
) -> None:
    """File 38 (`38-filled-values-apart.pdf`): two filled forms whose values were drawn
    after them. Its own tests hold the text as it is drawn, and are untouched. With the
    moves applied each page is a line a row of the form, the row's labels and its values in
    the order they are printed across the page; the form's own words are in the order they
    were drawn."""
    pages = pp.seen(script.filled_apart_files("run-38")[script.FILLED_APART_NAME])
    assert [counts(page) for page in pages] == [(8, 15, 30), (5, 13, 15)]
    for rows, page in zip(script.filled_apart_pages("run-38"), pages, strict=True):
        expected = [
            " ".join(text for _x, text in sorted(labels + values))
            for labels, values, *_ in rows
            if labels or values
        ]
        assert page.text.split("\n") == expected
        assert sorted(page.text.split()) == sorted(page.drawn.split())
        assert words_lie_in_the_text_in_order(page)
        # The form's own text: the words that did not move, in the order they were drawn.
        moved = {
            i for first, count, _to, _how in page.read.moves for i in range(first, first + count)
        }
        drawn = page.drawn.split()
        own = [word for index, word in enumerate(drawn) if index not in moved]
        form = " ".join(text for labels, *_ in rows for _x, text in labels).split()
        assert own == form
        values = [drawn[index] for index in sorted(moved)]
        assert sorted(values) == sorted(
            " ".join(text for _l, filled, *_ in rows for _x, text in filled).split()
        )
    first, second = (page.text.split("\n") for page in pages)
    assert "Applicant name: Nia Testperson" in first
    assert "Phone: +1 404 555 0138 Email: nia@example.test" in first
    assert "City, State, ZIP: Sampletown EX 00038" in first
    assert "Annual income: $84,000.00 Monthly income: $7,000.00" in first
    assert "Routing number: 000000518 Account number: 0000447712" in second
    assert "Loan number: TEST-F39-0071 Loan date: 10/02/2026" in second
    assert "Late fee: $15.00 Returned payment fee: $25.00" in second


# --- 1. A notice line, a header, a footer, initials -----------------------------------------------

HEADER, NOTICE, FOOTER = pp.HEADER, pp.NOTICE, pp.FOOTER
LETTER_PIECES = {
    "header_last": [HEADER],
    "notice_last": [NOTICE],
    "footer_last": [FOOTER],
    "initials_last": [pp.INITIALS, pp.INITIALS],
}


@pytest.mark.parametrize(
    ("last", "steps", "late", "moved"),
    [
        ((), 0, 0, 0),
        (("header_last",), 1, 1, 8),
        (("notice_last",), 1, 1, 11),
        (("footer_last",), 0, 0, 0),
        (("initials_last",), 1, 2, 2),
        (("header_last", "notice_last"), 1, 2, 19),
        (("header_last", "notice_last", "footer_last", "initials_last"), 1, 4, 21),
    ],
)
def test_a_page_that_goes_back_up_only_for_lines_drawn_last_keeps_its_words_in_order(
    script: ModuleType,  # noqa: F811
    last: tuple[str, ...],
    steps: int,
    late: int,
    moved: int,
) -> None:
    """Owner, 2026-12-04: "A text page that goes back up only for a notice line, a header,
    a footer or initials must come out with the same words in the same order apart from
    those lines.\""""
    seen = one(script, pp.letter_page(**dict.fromkeys(last, True)))
    assert counts(seen) == (steps, late, moved)
    # Take those lines out of both texts: what is left is the same words in the same order.
    pieces = [piece for name in last for piece in LETTER_PIECES[name]]
    assert without(seen.text, pieces) == without(seen.drawn, pieces)
    # And every line of the letter itself is as it was drawn, byte for byte.
    body = "\n".join([pp.NOTE, *(line for line in pp.LETTER if line)])
    for text in (seen.drawn, seen.text):
        assert body.replace(pp.LETTER[4], pp.LETTER[4] + " " + pp.INITIALS) in text or body in text
    # More: each line drawn last is where it is printed, so the text is the text of the
    # same letter drawn in order.
    in_order = one(script, pp.letter_page())
    assert seen.text == in_order.drawn == in_order.text
    assert words_lie_in_the_text_in_order(seen)


def test_a_footer_drawn_last_goes_on_down_the_page_and_nothing_moves(script: ModuleType) -> None:  # noqa: F811
    seen = one(script, pp.letter_page(footer_last=True))
    assert unchanged(seen) and seen.text.split("\n")[-1] == FOOTER


def test_a_footer_drawn_first_does_not_make_the_page_late(script: ModuleType) -> None:  # noqa: F811
    """Page furniture drawn before the page: the first line after it goes back up the page.
    A line of running text begins a column; a short line is near (one line lies below it).
    Either way the page's text is main text, as drawn."""
    footer = pp.Piece(pp.LEFT, 40, FOOTER, 8)
    letter = one(script, [footer, *pp.typed([pp.NOTE, *pp.LETTER])])
    assert counts(letter) == (1, 0, 0) and unchanged(letter)
    # A form's short labels after it, then its values: only the values move.
    form = one(script, [footer, *pp.form_page()])
    assert counts(form) == (6, 8, 10)
    assert form.text == "\n".join([FOOTER, FORM_FILLED])


# --- 2. A table -----------------------------------------------------------------------------------


def test_a_table_drawn_a_row_at_a_time_is_unchanged(script: ModuleType) -> None:  # noqa: F811
    seen = one(script, pp.table_page(by="rows"))
    assert counts(seen) == (0, 0, 0) and unchanged(seen)
    assert pp.lines_of(seen.drawn)[3:] == pp.TABLE_LINES


@pytest.mark.parametrize("closing", [True, False])
def test_a_table_drawn_cell_by_cell_with_wrapped_cells_is_unchanged_byte_for_byte(
    script: ModuleType,  # noqa: F811
    closing: bool,
) -> None:
    """Owner, 2026-12-04. Each row is drawn a cell at a time, each cell from its top line
    down: after a cell of two, three or four lines the next cell goes back up the page.
    Five times on this page. Every one is near, so nothing moves, also when the table's
    last row is the last thing on the page."""
    seen = one(script, pp.wrapped_table_page(closing=closing))
    assert counts(seen) == (5, 0, 0)
    assert seen.read.moves == [] and seen.text == seen.drawn
    # As drawn: a cell at a time.
    heading = f"{pp.NOTE} STATEMENT OF CLOSING COSTS Example Title Company - File TEST-T-02"
    assert " ".join(seen.drawn.split()) == " ".join([heading, *pp.cells_in_order(closing=closing)])


def test_known_limit_after_a_cell_of_five_lines_the_next_cell_is_put_on_the_rows_first_line(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit.** Near is at most three main lines below (`NEAR_ROWS`): a cell of
    four lines. After a cell of five the rest of that row is late, and is put where it is
    printed, on the row's first line. The table's other rows are as drawn."""
    seen = one(script, pp.wrapped_table_page(deep=True))
    assert counts(seen) == (6, 1, 2)
    assert "Flood check Flood zone 2026-10-21 $18.00\ndetermination for" in seen.text
    assert "life of loan\n2026-10-21 $18.00\nSurvey" in seen.drawn
    assert without(seen.text, ["2026-10-21 $18.00"]) == without(seen.drawn, ["2026-10-21 $18.00"])


def test_known_limit_a_table_drawn_a_column_at_a_time_is_put_a_line_a_row(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit: its cells look like filled values.** Every item, then every
    reference, then every date, then every amount: each column after the first goes far
    back up the page in short lines, as a form's values do. They are put on their rows, and
    the table reads a line a row. The first column and the page's heading are as drawn."""
    seen = one(script, pp.table_page(by="columns"))
    drawn = pp.lines_of(seen.drawn)[3:]
    assert drawn[:7] == ["Item", *(row[0] for row in pp.TABLE_ROWS)]
    assert drawn[-7:] == ["Amount", *(row[3] for row in pp.TABLE_ROWS)]
    assert counts(seen) == (3, 21, 22)
    assert pp.lines_of(seen.text)[3:] == pp.TABLE_LINES
    assert seen.text.split("\n")[:3] == seen.drawn.split("\n")[:3]
    assert words_lie_in_the_text_in_order(seen)


# --- 3. An audit trail ----------------------------------------------------------------------------


def test_file_37s_audit_trail_has_no_move_and_reads_as_before(script: ModuleType) -> None:  # noqa: F811
    """Its history table is typed a line at a time: the order never goes back up."""
    seen = pp.seen(script.history_trail_files()[script.HISTORY_TRAIL_NAME])
    assert [counts(page) for page in seen] == [(0, 0, 0)] * 3
    assert all(unchanged(page) for page in seen)
    assert placed.audit_trails(3, lambda page: seen[page - 1].drawn) == {3}
    assert kept(seen) == set()


def test_an_audit_trail_whose_rows_are_drawn_date_time_and_the_rest_beside_is_unchanged(
    script: ModuleType,  # noqa: F811
) -> None:
    """Owner, 2026-12-04: "On such a page each row's date and time are drawn together and
    the action beside them; placing by line would part them." Each row goes back up the
    page once, a line: near, so the child finds nothing to move, and the page is a rule's
    audit trail besides."""
    seen = one(script, pp.history_trail_page())
    assert counts(seen) == (6, 0, 0)
    assert seen.read.moves == [] and seen.text == seen.drawn
    # As drawn, and as it stays: the date, the time under it, then the rest of the row.
    assert pp.lines_of(seen.drawn)[5:] == pp.history_lines(pp.TRAIL_ROWS)
    assert placed.audit_trails(1, lambda _page: seen.drawn) == {1}


def test_an_audit_trail_by_rule_keeps_its_drawn_order_whatever_moves_it_has(
    script: ModuleType,  # noqa: F811
) -> None:
    """The service's notice line drawn last on the trail's page: a late piece, and the child
    says where it is printed. The page is an audit trail by rule, so the parent leaves it
    as drawn, the notice at its end, as it reads today."""
    trail = one(script, pp.history_trail_page(notice_last=True))
    assert counts(trail) == (7, 1, 11) and trail.changed
    assert kept([trail]) == {1}
    # Beside a form whose values moved: the form's moves are applied, the trail's are not.
    form = one(script, pp.form_page())
    assert kept([form, trail]) == {2}
    # A trail whose table is drawn a column at a time has moves by the dozen (a table's
    # limit, above). Kept as drawn all the same: it reads as it does today.
    columns = one(script, pp.trail_page())
    assert counts(columns) == (3, 21, 66)
    assert kept([columns]) == {1}


def test_an_audit_trails_second_page_with_no_title_is_unchanged(script: ModuleType) -> None:  # noqa: F811
    """No rule places it (no title, no page marker), so nothing but the rule for late
    pieces stands between it and a change. Its rows go back up the page four times, each a
    line: near. Unchanged, byte for byte."""
    first, second = pp.seen(
        pp.document(script, [pp.history_trail_page(), pp.history_second_page()])
    )
    assert counts(second) == (4, 0, 0)
    assert second.read.moves == [] and second.text == second.drawn
    assert pp.lines_of(second.drawn)[1:] == pp.history_lines(pp.PAGE_TWO_ROWS)
    assert placed.audit_trails(2, lambda page: (first, second)[page - 1].drawn) == {1}


def test_on_that_page_a_notice_drawn_last_moves_and_every_row_stays(script: ModuleType) -> None:  # noqa: F811
    first, second = pp.seen(
        pp.document(
            script,
            [pp.history_trail_page(notice_last=True), pp.history_second_page(notice_last=True)],
        )
    )
    assert counts(second) == (5, 1, 11)
    # The first page is the rule's and keeps its drawn order; the second is changed.
    assert kept([first, second]) == {1}
    lines = pp.lines_of(second.text)
    assert lines[0] == NOTICE and lines[1] == pp.NOTE
    # Every row as it was drawn: the date, the time under it, the rest.
    assert lines[2:] == pp.history_lines(pp.PAGE_TWO_ROWS)
    assert without(second.text, [NOTICE]) == without(second.drawn, [NOTICE])
    assert second.text.split("\n", 1)[1] == second.drawn.rsplit("\n", 1)[0]


# --- 4. Columns -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("columns", "sections", "lines", "steps"),
    [
        (2, 1, 12, 1),
        (3, 1, 12, 2),
        (2, 3, 12, 3),
        (3, 2, 10, 4),
        (2, 4, 6, 4),
        # Columns too short to be told as columns (under five lines) are near, and stay.
        (2, 3, 3, 3),
        (3, 1, 4, 2),
    ],
)
def test_columns_of_text_are_main_text_and_unchanged(
    script: ModuleType,  # noqa: F811
    columns: int,
    sections: int,
    lines: int,
    steps: int,
) -> None:
    seen = one(script, pp.columns_page(script, columns=columns, sections=sections, lines=lines))
    assert counts(seen) == (steps, 0, 0) and unchanged(seen)
    # Each column reads from its top to its foot, the next after it.
    assert pp.lines_of(seen.text)[2].startswith("1.1 ")
    assert len(pp.lines_of(seen.text)) == 1 + sections * (1 + columns * lines)


@pytest.mark.parametrize(("columns", "steps"), [(2, 2), (3, 3)])
def test_columns_with_the_running_title_drawn_last_the_title_goes_to_the_top(
    script: ModuleType,  # noqa: F811
    columns: int,
    steps: int,
) -> None:
    """The title is one late piece: a line of its own before the page's first line. The
    columns are as drawn, byte for byte."""
    seen = one(script, pp.columns_page(script, columns=columns, header_last=True))
    assert counts(seen) == (steps, 1, 12)
    assert seen.drawn.endswith("\n" + pp.NOTE)
    assert seen.text == pp.NOTE + "\n" + seen.drawn[: -len(pp.NOTE) - 1]
    assert seen.read.moves == [[len(seen.drawn.split()) - 12, 12, 0, jobs.MOVE_LINE_BEFORE]]


def test_known_limit_four_narrow_columns_are_not_told_and_their_lines_run_together(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit of the column guard.** A column is told by its lines: five rows or
    more, of five words or more on average. Four columns across a letter page in 9-point
    type have four to five words a line, so none is told: their lines are late, and each is
    put on its row after the first column's."""
    narrow = one(script, pp.columns_page(script, columns=4))
    assert counts(narrow) == (3, 36, 150)
    drawn, read = pp.lines_of(narrow.drawn), pp.lines_of(narrow.text)
    assert len(drawn) == 2 + 4 * 12 and len(read) == 2 + 12
    assert read[2] == " ".join(drawn[2 + 12 * column] for column in range(4))
    words = [len(line.split()) for line in drawn[2:]]
    assert 3.5 < sum(words) / len(words) < 5.0


# --- 5. Signature stamps --------------------------------------------------------------------------


def stamp_names(text: str) -> list[tuple[str | None, str | None]]:
    return [(found.name, found.time_written) for found in stamps.signature_stamps(1, text)]


def test_signature_stamps_drawn_after_a_filled_form_are_still_read(script: ModuleType) -> None:  # noqa: F811
    seen = one(script, pp.stamped_form_page())
    assert counts(seen) == (6, 10, 24)
    ava, ben = ("Ava Testperson", pp.STAMP_TIME), ("Ben Testperson", pp.STAMP_LATER)
    # As drawn, each stamp is a line of its own after the values, the lower one first.
    assert stamp_names(seen.drawn) == [ben, ava]
    # Moved, each is on its row: after its label's colon, and after the form's "X".
    text = seen.text
    assert f"Borrower signature: {pp.stamp('Ava Testperson')}" in text.split("\n")
    assert f"X {pp.stamp('Ben Testperson', pp.STAMP_LATER)}" in text
    assert stamp_names(text) == [ava, ben]
    # Each stamp is a slice of the page's text, and the words it covers are the stamp's own.
    listed = [word[4] for word in seen.words]
    places = chunking.word_places(text, listed)
    assert places is not None
    for found in stamps.signature_stamps(1, text):
        assert text[found.start : found.end] == pp.stamp(found.name or "", found.time_written or "")
        covered = chunking.words_in(chunking.Span(found.start, found.end), places)
        assert covered is not None
        first, last = covered
        assert " ".join(listed[first : last + 1]) == text[found.start : found.end]
    # The filled values are beside their labels on the same page, and the form's own lines
    # are in the order they were drawn.
    assert all(line in text.split("\n") for line in pp.FORM_LINES)
    late = [seen.drawn.split()[i] for f, c, _t, _h in seen.read.moves for i in range(f, f + c)]
    main = [word for index, word in enumerate(seen.drawn.split()) if index < 38]
    assert len(late) == 24 and [w for w in text.split() if w in main][:6] == main[:6]


def test_known_limit_a_label_with_no_punctuation_before_a_stamp_joins_its_name(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit (owner, 2026-12-02), which a moved stamp meets more often.** As
    drawn, a stamp is a line of its own. Put where it is printed, it shares its row's line
    with what the form prints there: a label that ends in a colon, an underscore or a digit
    ends the name, and a label of plain words becomes part of the name shown. The
    comparison with an audit trail still finds the trail's name inside it."""
    seen = one(script, pp.stamped_form_page(bare_label=True))
    assert seen.changed
    assert ("Cal Testperson", pp.STAMP_TIME) in stamp_names(seen.drawn)
    assert ("Witness Cal Testperson", pp.STAMP_TIME) in stamp_names(seen.text)
    assert stamps.names_agree("Witness Cal Testperson", "Cal Testperson")
    # The two stamps after a colon and an "X" are read as they are written.
    assert stamp_names(seen.text)[:2] == [
        ("Ava Testperson", pp.STAMP_TIME),
        ("Ben Testperson", pp.STAMP_LATER),
    ]


# --- 6. An envelope stamp -------------------------------------------------------------------------


def test_an_envelope_stamp_drawn_last_is_put_at_the_top_and_found(script: ModuleType) -> None:  # noqa: F811
    seen = one(script, pp.enveloped_form_page())
    assert counts(seen) == (6, 9, 13)
    # As drawn it is the text's last line, well past the heading: it was not found.
    assert pp.lines_of(seen.drawn)[-1] == pp.ENVELOPE_LINE
    assert seen.drawn.index(pp.ENVELOPE_LINE) > stamps.HEADING_CHARS == 600
    assert stamps.envelope_stamps(1, seen.drawn) == []
    # Moved, it is the page's first line, where it is printed.
    text = seen.text
    assert text.split("\n")[0] == pp.ENVELOPE_LINE
    [found] = stamps.envelope_stamps(1, text)
    assert (found.envelope_id, found.start) == (pp.ENVELOPE_ID, 0)
    assert text[found.start : found.end] == pp.ENVELOPE_LINE
    # The stamp is no title, and the page's heading still begins with the page's own lines.
    heading = split.heading_of(text).split("\n")
    assert heading[:3] == [pp.ENVELOPE_LINE.casefold(), pp.NOTE.casefold(), "payment agreement"]
    assert all(line in text.split("\n") for line in pp.FORM_LINES)
    # The form's terms are as they were drawn, byte for byte.
    assert "\n".join(pp.FORM_TERMS) in text and "\n".join(pp.FORM_TERMS) in seen.drawn
    assert words_lie_in_the_text_in_order(seen)


def test_an_envelope_stamp_drawn_last_on_a_typed_page_is_found_now(script: ModuleType) -> None:  # noqa: F811
    """**A limit of the build of 2026-12-03 that is gone.** A typed page in order, with the
    service's envelope stamp drawn last at its top, goes back up the page once: under a
    threshold of three it was left as drawn, the stamp its last line, past the heading and
    not found. It is one late piece: now the page's first line, and found. The page's own
    text is as drawn, byte for byte."""
    page = [
        *pp.typed([pp.NOTE, pp.FORM_TITLE, *pp.FORM_TERMS, *pp.FORM_TERMS]),
        pp.Piece(pp.LEFT, pp.TOP + 24, pp.ENVELOPE_LINE, 8),
    ]
    seen = one(script, page)
    assert counts(seen) == (1, 1, 3)
    assert seen.drawn.index(pp.ENVELOPE_LINE) > stamps.HEADING_CHARS
    assert stamps.envelope_stamps(1, seen.drawn) == []
    assert seen.text == pp.ENVELOPE_LINE + "\n" + seen.drawn[: -len(pp.ENVELOPE_LINE) - 1]
    [found] = stamps.envelope_stamps(1, seen.text)
    assert found.envelope_id == pp.ENVELOPE_ID


def test_the_heading_of_a_changed_page_is_its_own_first_lines(script: ModuleType) -> None:  # noqa: F811
    """`split.heading_of`: the lines that begin in a page's first 600 characters, the last
    line of a page of five lines or more left out. The form's own lines stay first, and a
    footer under the form stays the text's last line, where a title's words name nothing."""
    page = [*pp.form_labels(), pp.Piece(pp.LEFT, 40, "Loan Application - continued", 8)]
    seen = one(script, [*page, *pp.form_values()])
    assert seen.changed
    lines = seen.text.split("\n")
    assert lines[0] == pp.NOTE and lines[-1] == "Loan Application - continued"
    heading = split.heading_of(seen.text)
    assert heading.split("\n")[:2] == [pp.NOTE.casefold(), "payment agreement"]
    assert "loan application" not in heading
    assert split.title_line_of(heading) is None


def test_a_piece_drawn_under_a_short_column_goes_on_down_the_page(script: ModuleType) -> None:  # noqa: F811
    """The second column ends three lines above the first, and a stamp is drawn under it,
    last. It goes on down the page from the column: main text, at the end of the text,
    which is where it is printed."""
    page = pp.columns_page(script, columns=2, lines=12)[:-3]
    gap = pp.Piece(330, page[-1].y - 22, pp.stamp("Ava Testperson"), 9)
    seen = one(script, [*page, gap])
    assert counts(seen) == (1, 0, 0) and unchanged(seen)
    assert seen.text.split("\n")[-1] == pp.stamp("Ava Testperson")


def test_known_limit_a_late_piece_printed_beside_a_column_goes_into_that_columns_line(
    script: ModuleType,  # noqa: F811
) -> None:
    """**A known limit.** A late piece goes into the main text on its band, however far
    across the page that text is. Here the first column ends three lines above the second;
    the page's title is drawn last, and after it a stamp under the first column: late, as
    what was drawn before it is. It begins the second column's line on its band."""
    page = pp.columns_page(script, columns=2, lines=12, header_last=True)
    heading, first, second, title = page[0], page[1:10], page[13:25], page[25]
    assert title.text == pp.NOTE
    gap = pp.Piece(first[0].x, page[10].y, pp.stamp("Ava Testperson"), 9)
    seen = one(script, [heading, *first, *second, title, gap])
    assert counts(seen)[1:] == (2, 12 + 7)
    [line] = [line for line in seen.text.split("\n") if pp.stamp("Ava Testperson") in line]
    assert line.startswith(pp.stamp("Ava Testperson") + " ") and len(line.split()) > 7
    assert stamp_names(seen.text) == [("Ava Testperson", pp.STAMP_TIME)]


# --- Text that is not written across the page -----------------------------------------------------


def test_a_note_written_up_the_margin_takes_no_part(script: ModuleType) -> None:  # noqa: F811
    """Its seven words read up the page, each above the one before: six steps back up the
    page by the old count. They are main text, in no line: a typed page with such a note has no
    move, and on a filled form only the values move; the note stays where it was drawn."""
    typed = one(script, pp.margin_note_page(pp.typed([pp.NOTE, *pp.LETTER])))
    assert counts(typed) == (6, 0, 0) and unchanged(typed)
    filled = one(script, pp.margin_note_page(pp.form_page()))
    assert counts(filled) == (11, 8, 10)
    assert filled.text == "\n".join([FORM_FILLED, pp.MARGIN_NOTE])
    assert words_lie_in_the_text_in_order(filled)


def test_a_page_displayed_turned_is_judged_as_it_is_displayed(script: ModuleType) -> None:  # noqa: F811
    """The bands are those of the displayed page. A form stored sideways and displayed
    upright is read like any other; a page whose text runs up or down the displayed page
    has no line at all, and no move."""
    upright = one(script, pp.sideways(pp.form_page()), rotate=90)
    assert counts(upright) == (5, 8, 10)
    assert upright.text == FORM_FILLED
    for page, rotate in ((pp.form_page(), 90), (pp.sideways(pp.form_page()), 0)):
        turned = one(script, page, rotate=rotate)
        assert turned.read.late == 0 and turned.read.moves == []
        assert turned.text == turned.drawn


# --- No text is lost, the caps hold, the score does not move --------------------------------------


def test_a_page_with_more_words_than_the_list_holds_keeps_all_its_text(
    script: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The moves count every word of the page, not the list a record carries: a page with
    more words than the list holds loses none of its text, and the words listed are put in
    the new text's order."""
    monkeypatch.setattr(jobs, "MAX_WORDS", 16)
    seen = one(script, pp.form_page())
    assert len(seen.read.words) == 16 and counts(seen) == (5, 8, 10)
    assert seen.text == FORM_FILLED
    # The first sixteen words as drawn (the note, the title, three words of the labels),
    # in the order the new text has them. No value was listed, so none is.
    assert [word[4] for word in seen.words] == seen.drawn.split()[:16]


def test_a_changed_text_is_never_longer_than_the_text_as_drawn(script: ModuleType) -> None:  # noqa: F811
    """A late piece is taken out with the white space that followed it and put in with one
    space or one line end: the caps on a page's text and its record hold as before."""
    for page in (
        pp.form_page(),
        pp.stamped_form_page(),
        pp.table_page(by="columns"),
        pp.trail_page(),
        pp.enveloped_form_page(),
        pp.letter_page(header_last=True, notice_last=True, footer_last=True, initials_last=True),
    ):
        seen = one(script, page)
        assert seen.changed and len(seen.text) <= len(seen.drawn)
        assert sorted(seen.text.split()) == sorted(seen.drawn.split())


def test_the_legible_share_and_the_score_do_not_move(script: ModuleType) -> None:  # noqa: F811
    """The score is taken on the drawn text. The text with its moves applied has the same
    score and the same legible share: which pages go to Textract cannot change."""
    for page in (pp.form_page(), pp.stamped_form_page(), pp.trail_page()):
        seen = one(script, page)
        scores = [
            quality.score(text, image_coverage=0.0, annotations=0, objects=40)
            for text in (seen.drawn, seen.text)
        ]
        assert scores[0] == scores[1] and not scores[0].fails(0.90)
        assert quality.legibility(seen.drawn) == quality.legibility(seen.text)


# --- Every other made-up test file ----------------------------------------------------------------


def test_of_the_commands_test_files_only_files_38_41_43_44_and_48_are_changed(
    script: ModuleType,  # noqa: F811
) -> None:
    """Every PDF the command writes, the hundred-page one and the two signed by the older
    method too. No page of them has a piece drawn out of place but file 38's two, file
    41's five and file 44's seven (the notice drawn last), file 43's three (the stamp
    drawn last) and file 48's one (values over labels under their blanks: H3 with H4,
    owner, 2026-12-06), so every other page's text is PDFium's own, byte for byte, with
    its words in PDFium's order."""
    made: dict[str, bytes] = (
        script.files(uuid.UUID(int=1))
        | script.signed_files()
        | script.restricted_files()
        | script.older_method_files()
        | script.extraction_files()
        | script.printed_files()
        | script.general_files()
        | script.stamped_files()
        | script.split_files()
        | script.review_files()
        | script.stamp_files()
        | script.history_trail_files()
        | script.filled_apart_files()
        | script.notice_last_files()
        | script.long_statement_files()
        | script.stamp_pieces_files()
        | script.receipt_title_files()
        | script.header_table_files()
        | script.trail_pages_files()
        | script.labels_under_files()
        | script.hundred_pages()
    )
    not_a_document = {
        "03-password-protected.pdf",
        "06-not-a-pdf.pdf",
        "07-password-protected-128.pdf",
    }
    assert {"39-signed-older-method.pdf", "40-signed-older-method-changed.pdf"} <= set(made)
    read = 0
    for name, body in made.items():
        if not name.endswith(".pdf") or name in not_a_document:
            continue
        pages = pp.seen(body)
        read += len(pages)
        if name == script.FILLED_APART_NAME:
            assert [counts(page) for page in pages] == [(8, 15, 30), (5, 13, 15)]
            continue
        if name == script.NOTICE_LAST_NAME:
            assert [counts(page)[1:] for page in pages] == [(1, 15)] * 5
            continue
        if name == script.STAMP_PIECES_NAME:
            assert [counts(page) for page in pages] == [(1, 1, 7)] * 3
            continue
        if name == script.RECEIPT_TITLE_NAME:
            assert [counts(page)[1:] for page in pages] == [(1, 15)] * 7
            continue
        if name == script.HEADER_TABLE_NAME:
            # P1 (shown 2026-12-06): one step back up the page on page 2, nothing moved.
            assert [counts(page) for page in pages] == [(0, 0, 0), (1, 0, 0)]
            assert all(unchanged(page) for page in pages)
            continue
        if name == script.LABELS_UNDER_NAME:
            assert [counts(page) for page in pages] == [(3, 13, 15)]
            continue
        for page in pages:
            assert counts(page) == (0, 0, 0), name
            assert unchanged(page), name
    assert len(not_a_document & set(made)) == 3
    assert read >= 211
