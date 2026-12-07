"""A signature stamp whose name is drawn as two pieces (owner, 2026-12-04).

On a partner's document a stamp whose signer name is drawn as two pieces of text on one row
(the first word, then the rest of the name with the date in brackets) read without its first
word on one page of three. On that page the stamp is in the right half of a row that also
holds a seal label and an underline; on the other two it is at the left margin.

**The cause**, shown here on made-up pages: each late word was put after the main word that
begins nearest on its left. Where a word of the page's own text begins between the stamp's
two pieces, the pieces were parted there, and the name before the brackets was one word.

**The fix** (`jobs.pieces_of`): late words that stand side by side on a row are one piece,
and go together to the place of the piece's first word.

Test file 43 has the same stamp in both positions. **The same stamp reads the same name on
every page.** Every name, number, date and identifier is made up.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs
from assay_workers.worker import stamps
from tests.unit import placed_pages as pp
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import FakeModels
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_page_numbers import numbers  # noqa: F401
from tests.unit.test_pipeline_step6 import World, doc
from tests.unit.test_placed_text_step import (
    by_label_general,
    engines,  # noqa: F401
    processed,
    stamp_rows,
    w,  # noqa: F401
)
from tests.unit.test_worker_stage2 import text_event, text_object, unique
from tests.unit.test_worker_stage3 import detail

RUN = "run-43"
NAME = "Gia Testperson"
P = pp.Piece
WHEN = "Nov 2, 2026 09:05 EST"


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.stamp_pieces_files(RUN)
    assert tuple(made) == ("43-stamp-two-pieces.pdf",) == (script.STAMP_PIECES_NAME,)
    return made[script.STAMP_PIECES_NAME]


@pytest.fixture(scope="module")
def pages(body: bytes) -> list[pp.Seen]:
    return pp.seen(body)


def word(page: pp.Seen, text: str, which: int = -1) -> list[Any]:
    """The last word of a page with this text, in drawn order: the stamp is drawn last."""
    return list([item for item in page.read.words if item[4] == text][which])


# --- The file -------------------------------------------------------------------------------------


def test_the_file_is_the_same_on_every_call_and_a_run_changes_it(
    script: ModuleType,  # noqa: F811
    body: bytes,
) -> None:
    assert script.stamp_pieces_files(RUN)[script.STAMP_PIECES_NAME] == body
    plain = script.stamp_pieces_files()[script.STAMP_PIECES_NAME]
    assert plain == script.stamp_pieces_files()[script.STAMP_PIECES_NAME] != body
    assert body.startswith(b"%PDF-")


def test_it_is_three_pages_each_with_the_stamp_drawn_last_as_two_pieces(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    assert len(pages) == 3
    first, rest = script.STAMP_PIECES_SIGNER
    assert f"{first} {rest}" == NAME and script.STAMP_PIECES_TIME == WHEN
    for page in pages:
        # As drawn the stamp is the text's last line, whole.
        assert pp.lines_of(page.drawn)[-1] == f"{NAME} ({WHEN})"
        # Its two pieces are side by side: the second begins a little after the first ends.
        one, two = word(page, first), word(page, rest)
        assert 0 < two[0] - (one[0] + one[2]) < max(one[3], two[3])


def test_only_on_page_2_does_a_word_of_the_pages_own_text_begin_between_the_pieces(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    """Pages 1 and 3: the stamp at the left margin, after the row's "X" and the start of
    its underline. Page 2: in the right half of its row, and the row's seal label begins
    between the stamp's first word and the rest."""
    first, rest = script.STAMP_PIECES_SIGNER
    between = []
    for page in pages:
        one, two = word(page, first), word(page, rest)
        row = [
            item
            for item in page.read.words[: -len(f"{NAME} ({WHEN})".split())]
            if abs((item[1] + item[3] / 2) - (two[1] + two[3] / 2)) < two[3]
        ]
        between.append(sorted(item[4] for item in row if one[0] < item[0] <= two[0]))
    assert between == [[], ["(Seal)"], []]
    # The stamp is in the left half on pages 1 and 3, in the right half on page 2.
    lefts = [word(page, first)[0] for page in pages]
    assert lefts[0] == lefts[2] < lefts[1]


# --- The owner's assertion ------------------------------------------------------------------------


def test_the_same_stamp_reads_the_same_name_on_every_page(pages: list[pp.Seen]) -> None:
    """As the pages are written (their late pieces put where they are printed), and as they
    were drawn."""
    for texts in ([page.text for page in pages], [page.drawn for page in pages]):
        found, over = stamps.read(enumerate(texts, start=1))
        assert over == 0
        assert [(s.page, s.kind, s.name, s.time_written) for s in found] == [
            (1, "signature", NAME, WHEN),
            (2, "signature", NAME, WHEN),
            (3, "signature", NAME, WHEN),
        ]
    # Every page's text is changed: the stamp is put on its row.
    assert [page.changed for page in pages] == [True, True, True]


def test_the_stamp_is_written_whole_on_its_row_on_every_page(pages: list[pp.Seen]) -> None:
    stamp = f"{NAME} ({WHEN})"
    lines = [next(line for line in pp.lines_of(page.text) if WHEN in line) for page in pages]
    assert lines == [
        f"X {stamp} ______________________________________",
        f"______________________________________ {stamp} (Seal)",
        f"X {stamp} ______________________________________",
    ]
    # The rest of each page is the page's own text in the order it was drawn.
    for page in pages:
        rest = [line for line in pp.lines_of(page.text) if WHEN not in line]
        drawn = pp.lines_of(page.drawn)[:-1]
        assert [line for line in drawn if line not in rest] == [
            line for line in drawn if line.startswith(("X ____", "______"))
        ]


def test_the_piece_kept_whole_is_counted_on_page_2_alone(pages: list[pp.Seen]) -> None:
    assert [page.read.kept_whole for page in pages] == [0, 1, 0]
    assert [page.read.late for page in pages] == [1, 1, 1]


# --- The rule -------------------------------------------------------------------------------------

Y = pp.TOP - 8 * pp.LEADING
FORM = pp.typed(
    [
        "DISBURSEMENT REQUEST",
        "Example Lending Company - Form TEST-S",
        "",
        "Borrower name: Ava Testperson",
        "Amount requested: $4,200.00",
        "Pay to: Example Motors, Inc.",
    ]
)
BELOW = pp.typed(
    [
        "Borrower",
        "",
        "Lender use only",
        "Received by: Example Lending Company, Branch 12",
        "Checked against the loan file by the officer named below.",
        "Officer: Q. Zed",
        "Funds are sent on the next business day after this form is checked.",
        "Questions: Example Lending Company, 77 Sample Plaza, Sampletown, EX 00039",
    ],
    top=Y - pp.LEADING,
)
UNDERLINE = "______________________________________"
SHORT_LINE = "__________________________"


def stamp_at(x: float, *, step: float = 17, rest_first: bool = False) -> pp.Page:
    pieces = [P(x, Y + 1, "Ava", 9), P(x + step, Y + 1, f"Testperson ({WHEN})", 9)]
    return pieces[::-1] if rest_first else pieces


ROWS = {
    "at the left margin": ([P(pp.LEFT, Y, "X"), P(pp.LEFT + 14, Y, UNDERLINE)], stamp_at(80)),
    "a seal label begins between the pieces": (
        [P(pp.LEFT, Y, UNDERLINE), P(306, Y, "(Seal)")],
        stamp_at(290),
    ),
    "the next stretch of an underline begins between the pieces": (
        [P(pp.LEFT, Y, SHORT_LINE), P(250, Y, "(Seal)"), P(300, Y, SHORT_LINE)],
        stamp_at(290),
    ),
    "the rest of the name is drawn before its first word": (
        [P(pp.LEFT, Y, UNDERLINE), P(306, Y, "(Seal)")],
        stamp_at(290, rest_first=True),
    ),
    "nothing begins between the pieces": (
        [P(pp.LEFT, Y, UNDERLINE), P(270, Y, "(Seal)")],
        stamp_at(300),
    ),
}


@pytest.mark.parametrize("case", list(ROWS))
def test_a_stamp_in_two_pieces_reads_its_whole_name_wherever_it_is_on_its_row(
    script: ModuleType,  # noqa: F811
    case: str,
) -> None:
    row, stamp = ROWS[case]
    [page] = pp.seen(pp.document(script, [FORM + row + BELOW + stamp], seed=case))
    assert page.changed, "the stamp is drawn late, and is put on its row"
    for text in (page.text, page.drawn):
        assert [s.name for s in stamps.signature_stamps(1, text)] == ["Ava Testperson"]
    assert f"Ava Testperson ({WHEN})" in next(ln for ln in pp.lines_of(page.text) if WHEN in ln)
    parted = case in (
        "a seal label begins between the pieces",
        "the next stretch of an underline begins between the pieces",
        "the rest of the name is drawn before its first word",
    )
    assert page.read.kept_whole == (1 if parted else 0)


def test_what_the_stamp_read_when_each_late_word_went_by_itself(
    script: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fault, reproduced: with every late word a piece of its own, as it was until this
    change, the seal label parts the stamp and the name is its last word alone."""
    monkeypatch.setattr(jobs, "pieces_of", lambda words, late: {index: index for index in late})
    row, stamp = ROWS["a seal label begins between the pieces"]
    [page] = pp.seen(pp.document(script, [FORM + row + BELOW + stamp], seed="as it was"))
    line = next(ln for ln in pp.lines_of(page.text) if WHEN in ln)
    assert line == f"{UNDERLINE} Ava (Seal) Testperson ({WHEN})"
    assert [s.name for s in stamps.signature_stamps(1, page.text)] == ["Testperson"]
    # At the left margin nothing begins between the pieces, and the name was whole.
    row, stamp = ROWS["at the left margin"]
    [page] = pp.seen(pp.document(script, [FORM + row + BELOW + stamp], seed="as it was 2"))
    assert [s.name for s in stamps.signature_stamps(1, page.text)] == ["Ava Testperson"]


def box(left: int, top: int, width: int, height: int = 100, text: str = "w") -> list[Any]:
    return [left, top, width, height, text]


def test_words_side_by_side_are_one_piece_and_words_far_apart_are_not() -> None:
    words = [
        box(100, 500, 200),  # 0
        box(340, 500, 300),  # 1: begins 40 after 0 ends
        box(740, 500, 200),  # 2: exactly a height after 1 ends
        box(1041, 500, 200),  # 3: more than a height after 2 ends
        box(1200, 500, 50),  # 4: overlaps 3
        box(100, 900, 200),  # 5: another row
    ]
    assert jobs.pieces_of(words, [0, 1, 2, 3, 4, 5]) == {0: 0, 1: 0, 2: 0, 3: 3, 4: 3, 5: 5}
    # Whatever order they were drawn in, a piece begins with its leftmost word.
    assert jobs.pieces_of(words, [4, 3, 2, 1, 0]) == {0: 0, 1: 0, 2: 0, 3: 3, 4: 3}
    assert jobs.pieces_of(words, []) == {}
    # The gap is measured against the tallest late word of the row.
    low = [box(100, 500, 200, 20), box(340, 500, 300, 20)]
    assert jobs.pieces_of(low, [0, 1]) == {0: 0, 1: 1}
    assert jobs.pieces_of([*low, box(900, 450, 100, 120)], [0, 1, 2]) == {0: 0, 1: 0, 2: 2}


def test_two_values_filled_into_two_columns_of_a_row_still_go_to_their_own_labels(
    script: ModuleType,  # noqa: F811
) -> None:
    """File 38's rows that print two values on a line: each value after its own label, as
    before. A piece is words side by side, never a whole drawn line."""
    for page in pp.seen(script.filled_apart_files("run-38")[script.FILLED_APART_NAME]):
        assert page.read.kept_whole == 0
    [_application, authorization] = pp.seen(
        script.filled_apart_files("run-38")[script.FILLED_APART_NAME]
    )
    assert "Loan number: TEST-F39-0071 Loan date: 10/02/2026" in pp.lines_of(authorization.text)


def test_the_work_grows_with_the_words_and_no_faster() -> None:
    """Six thousand late words on one row: one sort and one pass."""
    words = [box(10 * index, 0, 5, 10) for index in range(6000)]
    lead = jobs.pieces_of(words, list(range(6000)))
    assert set(lead.values()) == {0} and len(lead) == 6000


# --- The readout ----------------------------------------------------------------------------------


def test_the_readout_counts_the_pieces_kept_whole_and_prints_no_word_of_the_file(
    numbers: ModuleType,  # noqa: F811
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    path = tmp_path / "copy.pdf"
    path.write_bytes(script.stamp_pieces_files()[script.STAMP_PIECES_NAME])
    out = "\n".join(numbers.report(path, numbers.DEFAULT_THRESHOLD))
    line = "pieces kept whole that a word of the page's own text begins inside: "
    assert [part.split("\n")[0] for part in out.split(line)[1:]] == ["0", "1", "0"]
    for said in ("Gia", "Testperson", "Seal", "Nov", "VEHICLE", "Example", "Borrower"):
        assert said not in out


# --- Through the pipeline -------------------------------------------------------------------------


@requires_db
def test_through_the_pipeline_the_stamp_is_one_name_on_its_three_pages(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    body = script.stamp_pieces_files(unique())[script.STAMP_PIECES_NAME]
    models = FakeModels(answers={"record_general_form": by_label_general})
    doc_id, b, models = processed(w, tmp_path, engines, body, models)
    assert text_event(w, doc_id)["pages_placed"] == 3
    rows = stamp_rows(w, doc_id)
    assert [row[:6] for row in rows] == [
        (1, "signature", NAME, WHEN, None, None),
        (2, "signature", NAME, WHEN, None, None),
        (3, "signature", NAME, WHEN, None, None),
    ]
    # A stamp's slice and its words name the same text of the stored page.
    stored = text_object(w, b, doc_id)
    for number, _kind, name, written, _id, _c, start_at, end_at, first, last in rows:
        page = stored["pages"][number - 1]
        assert page["text"][start_at:end_at] == f"{name} ({written})"
        assert (
            " ".join(word[4] for word in page["words"][first : last + 1]) == f"{name} ({written})"
        )
    signers = detail(w, doc_id, "signers")
    assert (signers["stamps"], signers["stamp_pages"]) == (3, 3)
    assert doc(w, doc_id)[0] in ("ready", "needs_review")
