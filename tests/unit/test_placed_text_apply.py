"""Applying a page's moves, and which pages keep their drawn order (owner, 2026-12-04).

The sandbox child sends a page's text as it was drawn and, for the pieces drawn out of
place, a list of moves (`test_placed_text_rule.py`). The task's main process applies them
(`placed.applied`), or leaves the page as drawn: a list that does not fit the text is not
applied at all, and **a page a rule places as an e-signature audit trail keeps its drawn
order** (`placed.kept_as_drawn`).

What is held here:

- the text made is the drawn text's own words, every one, each once; the main text's words
  keep their order and the white space between them;
- a list of moves that does not fit the text leaves the page as drawn;
- the rule that keeps an audit trail as drawn is the split step's own, and the sandbox child
  cannot know it.

Every name, number and date is made up.
"""

from __future__ import annotations

import ast
import random
import tempfile
from pathlib import Path
from typing import Any

import pytest

from assay_workers.sandbox import runner
from assay_workers.worker import placed, quality, split
from assay_workers.worker.pagetext import PageTexts

AFTER, BEFORE = runner.MOVE_AFTER, runner.MOVE_BEFORE
LINE_AFTER, LINE_BEFORE, SAME_LINE = (
    runner.MOVE_LINE_AFTER,
    runner.MOVE_LINE_BEFORE,
    runner.MOVE_SAME_LINE,
)
WORKERS = Path(__file__).resolve().parents[2] / "workers" / "assay_workers"

FORM = "Name:\nDate of birth:\nAmount:\nAva Testperson\n10/02/2026\n$100.00"
# Name:(0) Date(1) of(2) birth:(3) Amount:(4) Ava(5) Testperson(6) 10/02/2026(7) $100.00(8)
FORM_MOVES = [[5, 2, 0, AFTER], [7, 1, 3, AFTER], [8, 1, 4, AFTER]]


def text_of(text: str, moves: list[list[int]]) -> str:
    moved = placed.applied(text, [], moves)
    assert moved is not None
    return moved[0]


# --- The words of a text --------------------------------------------------------------------------


def test_a_word_is_a_run_of_characters_between_white_space_as_the_child_counts_them() -> None:
    assert placed.tokens("") == [] == placed.tokens(" \n\t ")
    assert placed.tokens("one  two\nthree") == [(0, 3), (5, 8), (9, 14)]
    assert placed.tokens(" lead and trail ") == [(1, 5), (6, 9), (10, 15)]
    # Every character `str.isspace` calls white space parts two words, and no other does:
    # the child ends a word at exactly those (`jobs._drawn`).
    for code in range(0x3100):
        character = chr(code)
        parts = len(placed.tokens(f"a{character}b"))
        assert parts == (2 if character.isspace() else 1), hex(code)


# --- Each way a move puts its words ---------------------------------------------------------------


def test_a_filled_forms_values_are_put_beside_their_labels() -> None:
    assert text_of(FORM, FORM_MOVES) == (
        "Name: Ava Testperson\nDate of birth: 10/02/2026\nAmount: $100.00"
    )


def test_after_a_word_and_before_a_word_on_its_line() -> None:
    assert text_of("one two\nthree\nlate", [[3, 1, 0, AFTER]]) == "one late two\nthree"
    assert text_of("one two\nthree\nlate", [[3, 1, 0, BEFORE]]) == "late one two\nthree"
    assert text_of("one two\nthree\nlate", [[3, 1, 2, BEFORE]]) == "one two\nlate three"
    # Several to one word, in the order they are listed.
    assert text_of("one\ntwo\nc\na\nb", [[3, 2, 0, AFTER], [2, 1, 0, AFTER]]) == "one a b c\ntwo"
    assert text_of("one\ntwo\nb\na", [[3, 1, 0, BEFORE], [2, 1, 0, BEFORE]]) == "a b one\ntwo"


def test_as_a_line_of_its_own_after_a_word_or_before_it() -> None:
    drawn = "title\nfirst line\nsecond line\nlate piece"
    assert text_of(drawn, [[5, 2, 2, LINE_AFTER]]) == "title\nfirst line\nlate piece\nsecond line"
    assert text_of(drawn, [[5, 2, 0, LINE_BEFORE]]) == "late piece\ntitle\nfirst line\nsecond line"
    assert text_of(drawn, [[5, 2, 4, LINE_AFTER]]) == drawn
    # A line of its own stays one, whatever white space the drawn text had at that place.
    assert text_of("a b c\nlate", [[3, 1, 0, LINE_AFTER]]) == "a\nlate\nb c"
    assert text_of("a b c\nlate", [[3, 1, 1, LINE_BEFORE]]) == "a\nlate\nb c"


def test_on_the_line_the_move_before_it_made() -> None:
    drawn = "body one\nbody two\nright\nleft\ntop"
    moves = [[6, 1, 0, LINE_BEFORE], [5, 1, 0, LINE_BEFORE], [4, 1, 0, SAME_LINE]]
    assert text_of(drawn, moves) == "top\nleft right\nbody one\nbody two"
    moves = [[5, 1, 1, LINE_AFTER], [4, 1, 1, SAME_LINE], [6, 1, 1, LINE_AFTER]]
    assert text_of(drawn, moves) == "body one\nleft right\ntop\nbody two"


def test_what_goes_to_one_word_is_written_lines_before_then_the_word_then_lines_after() -> None:
    drawn = "label\nnext\nd\nc\nb\na"
    moves = [[5, 1, 0, LINE_BEFORE], [4, 1, 0, BEFORE], [3, 1, 0, AFTER], [2, 1, 0, LINE_AFTER]]
    assert text_of(drawn, moves) == "a\nb label c\nd\nnext"


# --- The main text keeps its order and its white space --------------------------------------------


def test_the_white_space_between_two_main_words_is_what_it_was() -> None:
    drawn = "one  two\t three\n\nfour \n five\nlate"
    assert text_of(drawn, [[5, 1, 2, AFTER]]) == "one  two\t three late\n\nfour \n five"


def test_where_late_words_are_taken_out_the_line_end_between_is_kept() -> None:
    # The late words stood between two lines of the main text.
    assert text_of("one\nlate a\nlate b\ntwo\nthree", [[1, 4, 6, AFTER]]) == (
        "one\ntwo\nthree late a late b"
    )
    # After a main word on its line, the line's end following them.
    assert text_of("one late\ntwo\nthree", [[1, 1, 3, AFTER]]) == "one\ntwo\nthree late"
    # Between two words of one line: a space is all there was.
    assert text_of("one late two\nthree", [[1, 1, 3, AFTER]]) == "one two\nthree late"


def test_the_texts_own_beginning_and_end_stay() -> None:
    assert text_of("\n one two\nlate\n", [[2, 1, 0, AFTER]]) == "\n one late two\n"
    # The first word of the text is late: the text begins with its first main word.
    assert text_of("late\none two", [[0, 1, 2, AFTER]]) == "one two late"


def invariants(text: str, moves: list[list[int]], moved: str) -> None:
    words = [text[start:end] for start, end in placed.tokens(text)]
    late: set[int] = set()
    for first, count, _to, _how in moves:
        late.update(range(first, first + count))
    # Every word, each once.
    assert sorted(moved.split()) == sorted(words)
    # The main text's words in the order they had: with the late words taken out of both,
    # the two texts are the same words in the same order.
    main = [word for index, word in enumerate(words) if index not in late]
    taken = {words[index] for index in late}
    assert [word for word in moved.split() if word not in taken] == main
    # Each late piece is whole: its words follow each other.
    after = moved.split()
    for first, count, _to, _how in moves:
        at = after.index(words[first])
        assert after[at : at + count] == words[first : first + count]
    # Never longer than the text as drawn, and it reads as well.
    assert len(moved) <= len(text)
    assert quality.legibility(moved) == quality.legibility(text)


def test_for_any_moves_that_fit_every_word_is_there_once_and_the_main_text_keeps_its_order() -> (
    None
):
    """Made-up texts and made-up moves, a few hundred of them."""
    rng = random.Random(20261204)  # noqa: S311  (made-up texts, the same every run)
    applied = 0
    for _ in range(400):
        count = rng.randint(2, 60)
        words = [f"w{index}" for index in range(count)]
        text = words[0] + "".join(rng.choice([" ", "\n", "  ", "\n\n"]) + w for w in words[1:])
        late: set[int] = set()
        moves: list[list[int]] = []
        for _move in range(rng.randint(1, 8)):
            first = rng.randrange(count)
            length = rng.randint(1, 4)
            piece = set(range(first, min(first + length, count)))
            if piece & late or len(late | piece) >= count:
                continue
            late |= piece
            moves.append(
                [first, len(piece), -1, rng.choice([AFTER, BEFORE, LINE_AFTER, LINE_BEFORE])]
            )
        main = [index for index in range(count) if index not in late]
        for move in moves:
            move[2] = rng.choice(main)
        if not moves:
            continue
        moved = placed.applied(text, [], moves)
        assert moved is not None
        invariants(text, moves, moved[0])
        applied += 1
    assert applied > 300


# --- The words listed for a page ------------------------------------------------------------------


def listed(text: str) -> list[tuple[int, int, int, int, str]]:
    return [(100 * index, 0, 50, 50, text[a:b]) for index, (a, b) in enumerate(placed.tokens(text))]


def test_the_listed_words_are_put_in_the_new_texts_order() -> None:
    words = listed(FORM)
    moved = placed.applied(FORM, words, FORM_MOVES)
    assert moved is not None
    text, ordered = moved
    assert [word[4] for word in ordered] == text.split()
    # Each keeps its own box.
    assert sorted(tuple(word) for word in ordered) == sorted(words)


def test_a_text_with_more_words_than_the_list_holds_loses_none() -> None:
    """The child lists the first words of a page, up to its cap; the moves count every word
    of the text. The text made has them all; the list has those that were listed."""
    words = listed(FORM)[:6]  # the list stops inside the name
    moved = placed.applied(FORM, words, FORM_MOVES)
    assert moved is not None
    text, ordered = moved
    assert text.split() == text_of(FORM, FORM_MOVES).split()
    assert [word[4] for word in ordered] == ["Name:", "Ava", "Date", "of", "birth:", "Amount:"]
    # No list at all (a record too large for its words): the text is made all the same.
    assert placed.applied(FORM, [], FORM_MOVES) == (text, [])


def test_a_long_word_is_listed_cut_and_still_matches() -> None:
    long = "x" * (runner.MAX_WORD_CHARS + 50)
    drawn = f"label\nnext\n{long}"
    words = [
        (0, 0, 1, 1, "label"),
        (0, 0, 1, 1, "next"),
        (0, 0, 1, 1, long[: runner.MAX_WORD_CHARS]),
    ]
    moved = placed.applied(drawn, words, [[2, 1, 0, AFTER]])
    assert moved is not None and moved[0] == f"label {long}\nnext"


# --- A list that does not fit the text leaves the page as drawn -----------------------------------


@pytest.mark.parametrize(
    ("moves", "why"),
    [
        ([], "no move"),
        ([[9, 1, 0, AFTER]], "a word past the text's end"),
        ([[7, 3, 0, AFTER]], "a piece that runs past the text's end"),
        ([[5, 1, 9, AFTER]], "put at a word past the text's end"),
        ([[5, 2, 0, AFTER], [6, 1, 3, AFTER]], "a word taken twice"),
        ([[5, 2, 6, AFTER]], "put at a word of itself"),
        ([[5, 1, 7, AFTER], [7, 1, 0, AFTER]], "put at a word that is taken out"),
        ([[5, 1, 0, SAME_LINE]], "on a line no move before it made"),
        ([[5, 1, 0, AFTER], [7, 1, 0, SAME_LINE]], "on a line the move before did not make"),
        ([[5, 1, 0, LINE_AFTER], [7, 1, 3, SAME_LINE]], "on another word's line"),
        ([[5, 1, 0, 5]], "no such way"),
        ([[5, 0, 0, AFTER]], "no words"),
        ([[-1, 1, 0, AFTER]], "a negative word"),
        ([[5, 1, -1, AFTER]], "a negative place"),
        ([[5, 1, 0]], "three numbers"),
        ([[5.0, 1, 0, AFTER]], "not a whole number"),
        ([[True, 1, 0, AFTER]], "not a number"),
        ([[8, 1, 0, AFTER]] * (runner.MAX_MOVES + 1), "more than a page may have"),
    ],
)
def test_moves_that_do_not_fit_the_text_are_not_applied_at_all(moves: list[Any], why: str) -> None:
    assert placed.applied(FORM, [], moves) is None, why


def test_a_list_of_words_that_is_not_the_texts_own_is_not_applied() -> None:
    words = listed(FORM)
    assert placed.applied(FORM, words, FORM_MOVES) is not None
    other = [*words[:3], (0, 0, 1, 1, "another"), *words[4:]]
    assert placed.applied(FORM, other, FORM_MOVES) is None
    assert placed.applied(FORM, [*words, (0, 0, 1, 1, "extra")], FORM_MOVES) is None


def test_every_word_of_a_text_may_not_be_taken_out() -> None:
    """A move goes to a main word, so one main word at least stays."""
    assert placed.applied("a b", [], [[0, 1, 1, AFTER]]) == ("b a", [])
    assert placed.applied("a b", [], [[0, 2, 0, AFTER]]) is None
    assert placed.applied("", [], [[0, 1, 0, AFTER]]) is None


# --- A page a rule places as an audit trail keeps its drawn order ---------------------------------

TRAIL = "AUDIT TRAIL\nDocument ID: 0f6d3c1e\n2026-11-02\n09:02:11 AM EST\nSent 192.0.2.44"
LETTER = "To whom it may concern,\nThis letter confirms the employment of Ava Testperson."
FORM_PAGE = "PAYMENT AGREEMENT\nBorrower name:\nLoan number:\nAva Testperson\nTEST-P-0042"
FORM_MOVED = "PAYMENT AGREEMENT\nBorrower name: Ava Testperson\nLoan number: TEST-P-0042"


def judge(drawn: list[str], moved: list[str], candidates: list[int]) -> set[int]:
    return placed.kept_as_drawn(
        len(drawn), lambda page: drawn[page - 1], lambda page: moved[page - 1], candidates
    )


def test_the_rules_are_the_split_steps_own() -> None:
    texts = [FORM_PAGE, TRAIL, LETTER, "", "CERTIFICATE OF COMPLETION\nEnvelope: 4C1D"]
    with tempfile.TemporaryDirectory() as work:
        pages = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": t} for n, t in enumerate(texts, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            by_rules = split.by_rules(pages)
        finally:
            pages.close()
    wanted = {page for page, where in by_rules.items() if where.form_type == "audit_trail"}
    assert wanted == {2, 5}
    assert placed.audit_trails(len(texts), lambda page: texts[page - 1]) == wanted
    # The module that judges calls the split's function, and writes no rule of its own.
    source = (WORKERS / "worker" / "placed.py").read_text(encoding="utf-8")
    assert "split.by_rules(" in source
    for words in ("certificate of completion", "audit trail\\b", "TITLES", "re.compile"):
        assert words not in source


def test_a_page_that_is_an_audit_trail_as_drawn_keeps_its_drawn_order() -> None:
    drawn = [FORM_PAGE, TRAIL]
    moved = [FORM_MOVED, "Sent 192.0.2.44 AUDIT TRAIL\nDocument ID: 0f6d3c1e"]
    # Both have moves. The form's are applied; the trail keeps its drawn order.
    assert judge(drawn, moved, [1, 2]) == {2}
    # Only pages that have moves are ever named.
    assert judge(drawn, moved, [1]) == set()
    assert judge(drawn, moved, []) == set()


def test_a_page_that_is_an_audit_trail_only_with_its_moves_applied_keeps_it_too() -> None:
    """A title drawn last, which a move brings to the top: seen."""
    drawn = "Document ID: 0f6d3c1e\n2026-11-02\n09:02:11 AM EST\nSent 192.0.2.44\nline\nAUDIT TRAIL"
    moved = "AUDIT TRAIL\nDocument ID: 0f6d3c1e\n2026-11-02\n09:02:11 AM EST\nSent 192.0.2.44\nline"
    assert placed.audit_trails(1, lambda _page: drawn) == set()
    assert judge([drawn], [moved], [1]) == {1}


def test_known_effect_a_line_moved_to_the_top_can_push_a_title_out_of_the_heading() -> None:
    """**Known, held so that it is seen.** The split's rules look for a title among the
    lines that begin in a page's first 600 characters. A line moved to the top of a page
    moves every line under it further on: a title that began just inside that reach begins
    outside it. For an audit trail both texts are judged, so it keeps its drawn order and
    is placed by rule as before; another form's page would be asked about, not placed by
    rule."""
    filler = "\n".join(
        f"line {n} of the page's own text, long enough to fill it" for n in range(11)
    )
    notice = "notice line drawn last by the signing service, eighty characters or so long"
    for title in ("AUDIT TRAIL", "LOAN APPLICATION"):
        drawn = f"{filler}\n{title}\nrow\nrow\nrow\n{notice}"
        first = len(placed.tokens(filler)) + len(title.split()) + 3
        moved = text_of(drawn, [[first, len(notice.split()), 0, LINE_BEFORE]])
        assert moved == f"{notice}\n{filler}\n{title}\nrow\nrow\nrow"
        assert drawn.index(title) < split.HEADING_CHARS <= moved.index(title)
        assert split.title_of(split.heading_of(drawn)) is not None
        assert split.title_of(split.heading_of(moved)) is None
    trail = f"{filler}\nAUDIT TRAIL\nrow\nrow\nrow\n{notice}"
    trail_moved = f"{notice}\n{filler}\nAUDIT TRAIL\nrow\nrow\nrow"
    assert judge([trail], [trail_moved], [1]) == {1}


def test_a_page_that_goes_on_from_an_audit_trail_by_its_page_marker_keeps_it_too() -> None:
    """The split's rules place an untitled "Page 2 of 2" after an audit trail as the trail's
    second page. It keeps its drawn order as the first does."""
    second = "Page 2 of 2\n2026-11-02\n10:12:02 AM EST\nViewed 203.0.113.9\nnotice line drawn last"
    second_moved = "notice line drawn last\nPage 2 of 2\n2026-11-02\n10:12:02 AM EST\nViewed"
    first = "Page 1 of 2\n" + TRAIL
    assert judge([first, second], [first, second_moved], [2]) == {2}
    # With no marker it is no audit trail by rule: its moves are applied.
    plain, plain_moved = (
        second.replace("Page 2 of 2\n", ""),
        second_moved.replace("Page 2 of 2\n", ""),
    )
    assert judge([TRAIL, plain], [TRAIL, plain_moved], [2]) == set()


def test_the_document_as_it_would_be_written_is_judged_again() -> None:
    """Page 2 goes on from page 1 by its marker. As drawn, page 1 is no audit trail (its
    title was drawn last); with every page's moves applied, page 2's marker is broken up.
    Only in the document as it would be written (page 1 kept as drawn would lose its
    title) does the answer settle: both pages are judged until nothing changes."""
    first_drawn = "Page 1 of 2\nDocument ID: 0f6d3c1e\nrow\nrow\nrow\nAUDIT TRAIL"
    first_moved = "AUDIT TRAIL\nPage 1 of 2\nDocument ID: 0f6d3c1e\nrow\nrow\nrow"
    second_drawn = "Page 2 of 2\nrow\nrow\nrow\nstamp"
    second_moved = "Page 2 stamp of 2\nrow\nrow\nrow"
    kept = judge([first_drawn, second_drawn], [first_moved, second_moved], [1, 2])
    # Page 1 is an audit trail with its moves applied: kept as drawn. In that mix page 2
    # follows a page that is no audit trail by rule, so its moves are applied.
    assert kept == {1}


def test_if_the_answer_does_not_settle_every_page_keeps_its_drawn_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rules that name another page each time they are asked: after `MIX_ROUNDS` rounds
    nothing is applied anywhere."""
    asked: list[int] = []

    def never_settles(total: int, text_of: Any) -> set[int]:
        asked.append(total)
        return {len(asked)}

    monkeypatch.setattr(placed, "audit_trails", never_settles)
    texts = ["page"] * 9
    assert judge(texts, texts, list(range(1, 10))) == set(range(1, 10))
    # As drawn, with the moves applied, and the mix three times.
    assert len(asked) == 2 + placed.MIX_ROUNDS == 5


def test_a_document_with_no_moves_is_not_judged_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(total: int, text_of: Any) -> set[int]:
        raise AssertionError("the rules were asked")

    monkeypatch.setattr(placed, "audit_trails", never)
    assert judge([TRAIL], [TRAIL], []) == set()


def test_each_pages_text_is_asked_for_when_the_rules_read_it_and_held_nowhere() -> None:
    asked: list[int] = []

    def text_of(page: int) -> str:
        asked.append(page)
        return [FORM_PAGE, TRAIL, LETTER][page - 1]

    assert placed.audit_trails(3, text_of) == {2}
    assert asked == [1, 2, 3]


# --- The sandbox child does not know the rule -----------------------------------------------------


def test_the_sandbox_child_knows_nothing_of_audit_trails_and_the_parent_opens_no_pdf() -> None:
    jobs = (WORKERS / "sandbox" / "jobs.py").read_text(encoding="utf-8")
    code = "\n".join(
        line for line in jobs.splitlines() if not line.lstrip().startswith("#")
    ).casefold()
    tree = ast.parse(jobs)
    strings = [
        node.value.casefold()
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    docstrings = {
        ast.get_docstring(node, clean=False)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
    }
    for value in strings:
        if value in {(doc or "").casefold() for doc in docstrings}:
            continue
        assert "audit" not in value and "certificate of completion" not in value
    assert "by_rules" not in code and "assay_workers.worker" not in code
    # The parent's module applies numbers to text: no PDF library, no file, no log.
    parent = (WORKERS / "worker" / "placed.py").read_text(encoding="utf-8")
    for forbidden in ("pypdfium2", "open(", "logging", "sandbox.jobs", "sandbox import jobs"):
        assert forbidden not in parent
