"""Where a value is printed, by the boxes of the page's words (owner, 2026-12-06).

Two checks, both pure code, both from the boxes the text object keeps for each word (left,
top, width and height, in ten-thousandths of the page; `pagetext.PageText.boxes`):

1. **A header table** (`header_pair`). A model's quote that is a label joined to its value,
   where the page prints the label in a row of labels and the value under it in the next
   row, is not on the page as written: other columns' text lies between the two. Such a
   value is grounded *by position* only when all of this holds:
   - the quote is two runs of the page: a label run, then a value run after it;
   - the value run alone shows the value;
   - each run lies in one cell of its row (a cell: words side by side; a gap wider than a
     character and a half of the row's own writing begins another);
   - the value's cell begins below the label's cell, no further down than `MAX_DROP` times
     the taller of the two, and nothing is printed between them in the label's width;
   - **the value's cell overlaps the label's cell across the page more than it overlaps any
     other cell of the label's row, and no other cell of the value's row overlaps the
     label's cell as much.** Left-aligned, centred and right-aligned columns meet that; a
     value in the next column does not.
   Anything else stays flagged as it was, with a code that says why (`PositionCode`).

2. **A value under the wrong label** (`label_check`). For a grounded value whose quote is
   on its page: the label the value is stored under must be the nearest label beside it,
   directly above it, or directly below it. **Where its own label holds none of those
   places and another label of the same form holds one, the field is flagged**
   (`ANOTHER_LABEL`). A place holds a label when most of its words that tell labels apart
   are that label's (`holds`). A place whose every telling word is in the stored label is
   that label's; failing that, one whose every telling word is in another label is that
   one's; failing both, of the labels that hold the nearest place, the one that matches it
   most closely is the value's. A label beside the value decides alone; only a
   value with nothing beside it is judged by the places above and below it. A value inside a
   line of running text is not judged, and neither is one with no label near it.

What the checks read is content chosen by whoever made the PDF and by a model: nothing here
is logged, and what they answer is a code from a fixed list. Every search is bounded: the
work grows with the page's words and the quote's pieces, and no faster.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from assay_workers.worker import grounding

Box = tuple[float, float, float, float]

# The codes of the header-table check (`assay_schemas.evidence.PositionCode`).
UNDER_OWN_LABEL = "under_own_label"
UNDER_ANOTHER_LABEL = "under_another_label"
NOT_BELOW_ITS_LABEL = "not_below_its_label"
NOT_ONE_CELL = "not_one_cell"
NOT_LABEL_THEN_VALUE = "not_label_then_value"
POSITIONS_NOT_KNOWN = "positions_not_known"
# Better first: a pairing that comes nearer to standing under its label is the one reported.
_RANK = (
    NOT_LABEL_THEN_VALUE,
    NOT_ONE_CELL,
    NOT_BELOW_ITS_LABEL,
    UNDER_ANOTHER_LABEL,
    UNDER_OWN_LABEL,
)

# The codes of the label check (`assay_schemas.extraction.LABEL_CHECKS`).
LABEL_MATCHES = "label_matches"
ANOTHER_LABEL = "another_label"
NO_LABEL_NEAR = "no_label_near"
IN_RUNNING_TEXT = "in_running_text"
# The label the value is stored under is printed nowhere on its page (a title, a
# model's own word such as "Signatory", a built-in form's field name): not judged.
OWN_LABEL_NOT_PRINTED = "own_label_not_printed"

# How far below its label a value may begin: this many times the taller of the two cells.
MAX_DROP = 2
# How many places on the page are tried for each run of a quote, at most.
MAX_PLACES = 20
# A value's cell with more words than this beside it is a line of running text.
RUNNING_TEXT_WORDS = 8
# A line of running text: more than `RUNNING_TEXT_WORDS` words in its row, and a cell of
# more than this many (a header table's row is short cells).
RUNNING_CELL_WORDS = 4
# A section heading: a line of one cell, of at most this many words (owner, 2026-12-06).
HEADING_WORDS = 8
_HEADING_CHARS = 60
# What ends a sentence, or a label, at a line's end.
_LINE_ENDS = (".", "!", "?", ":", ";")
# A label beside a value is at most this far to its left, in ten-thousandths of the page.
MAX_BESIDE_GAP = 3000
# Words that say nothing about which label is which.
_PLAIN = frozenset({"the", "and", "for", "with", "from"})
# Words that name a kind of value and not whose it is: "Account number" and "Loan number"
# differ in "account" and "loan", not in "number".
_KIND_WORDS = frozenset({"number", "name", "date", "amount", "address", "code"})
# A list mark that begins a line of a list (owner, 2026-12-07): a bullet, a dash or an asterisk.
_LIST_MARKS = frozenset("\u2022\u25e6\u25aa\u25a0\u25cf\u2023\u2043*-\u2013\u2014")
# A term in a list of definitions is at most this many words, the last ending in a colon.
DEFINITION_TERM_WORDS = 4
_LETTERS = re.compile(r"[a-z]+")
# A hyphen inside a word: "co-borrower" is one word, and not "borrower".
_HYPHEN = re.compile(r"(?<=[a-z])-(?=[a-z])")


@dataclass(frozen=True)
class Layout:
    """A page's words in rows from the top down, each row in cells from the left."""

    words: tuple[str, ...]
    boxes: tuple[Box, ...]
    rows: tuple[tuple[tuple[int, ...], ...], ...]
    # For each word: its row and its cell in that row.
    where: tuple[tuple[int, int], ...]


def layout(words: Sequence[str], boxes: Sequence[Box]) -> Layout | None:
    """The page as rows of cells, or None when its boxes are not one for each word."""
    if not words or len(words) != len(boxes):
        return None
    rows: list[list[int]] = []
    foot = 0.0
    # The rule the sandbox uses for a page's rows (`jobs.rows_of`): a word joins the row
    # before it when its middle is no lower than the foot of that row's first word.
    for index in sorted(
        range(len(words)), key=lambda i: (2 * boxes[i][1] + boxes[i][3], boxes[i][0], i)
    ):
        box = boxes[index]
        if rows and 2 * box[1] + box[3] <= 2 * foot:
            rows[-1].append(index)
        else:
            rows.append([index])
            foot = box[1] + box[3]
    cells: list[tuple[tuple[int, ...], ...]] = []
    where = [(0, 0)] * len(words)
    for r, row in enumerate(rows):
        row.sort(key=lambda i: (boxes[i][0], i))
        made = _cells(words, boxes, row)
        cells.append(tuple(tuple(cell) for cell in made))
        for c, cell in enumerate(made):
            for index in cell:
                where[index] = (r, c)
    return Layout(tuple(words), tuple(boxes), tuple(cells), tuple(where))


def _cells(words: Sequence[str], boxes: Sequence[Box], row: Sequence[int]) -> list[list[int]]:
    chars = sum(len(words[i]) for i in row) or 1
    wide = 1.5 * sum(boxes[i][2] for i in row) / chars
    cells: list[list[int]] = [[row[0]]]
    for before, index in itertools.pairwise(row):
        gap = boxes[index][0] - (boxes[before][0] + boxes[before][2])
        if gap > wide:
            cells.append([index])
        else:
            cells[-1].append(index)
    return cells


def _span(page: Layout, cell: Iterable[int]) -> Box:
    """A cell's box: left, right, top, foot."""
    members = list(cell)
    return (
        min(page.boxes[i][0] for i in members),
        max(page.boxes[i][0] + page.boxes[i][2] for i in members),
        min(page.boxes[i][1] for i in members),
        max(page.boxes[i][1] + page.boxes[i][3] for i in members),
    )


def _overlap(a: Box, b: Box) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def _pieces(page: Layout) -> tuple[list[str], list[int]]:
    """The page's pieces word by word (`grounding.pieces`), and the word each is in. Of a
    very long page, its first `grounding.MAX_EVIDENCE_PIECES` only."""
    found: list[str] = []
    of: list[int] = []
    for index, word in enumerate(page.words):
        for piece in grounding.pieces(word):
            if len(found) >= grounding.MAX_EVIDENCE_PIECES:
                return found, of
            found.append(piece)
            of.append(index)
    return found, of


def _places(page: list[str], run: Sequence[str], starts: dict[str, list[int]]) -> list[int]:
    """Where `run` begins in the page's pieces: at most `MAX_PLACES` places."""
    found = []
    for at in starts.get(run[0], ()):
        if page[at : at + len(run)] == list(run):
            found.append(at)
            if len(found) >= MAX_PLACES:
                break
    return found


def _starts(page: list[str]) -> dict[str, list[int]]:
    starts: dict[str, list[int]] = {}
    for at, piece in enumerate(page):
        starts.setdefault(piece, []).append(at)
    return starts


def _stands_under(page: Layout, label: tuple[int, int], value: tuple[int, int]) -> str:
    lab = _span(page, page.rows[label[0]][label[1]])
    val = _span(page, page.rows[value[0]][value[1]])
    tall = max(lab[3] - lab[2], val[3] - val[2])
    if not (value[0] > label[0] and lab[3] - tall / 4 <= val[2] <= lab[3] + MAX_DROP * tall):
        return NOT_BELOW_ITS_LABEL
    for r in range(label[0] + 1, value[0]):
        if any(_overlap(_span(page, cell), lab) > 0 for cell in page.rows[r]):
            return NOT_BELOW_ITS_LABEL
    mine = _overlap(val, lab)
    if mine <= 0:
        return UNDER_ANOTHER_LABEL
    for c, cell in enumerate(page.rows[label[0]]):
        if c != label[1] and _overlap(val, _span(page, cell)) >= mine:
            return UNDER_ANOTHER_LABEL
    for c, cell in enumerate(page.rows[value[0]]):
        if c != value[1] and _overlap(_span(page, cell), lab) >= mine:
            return UNDER_ANOTHER_LABEL
    return UNDER_OWN_LABEL


def header_pair(
    words: Sequence[str], boxes: Sequence[Box], quote: str, value: str, kind: str
) -> str:
    """The header-table check for a quote that is not on its page, as one code. Only
    `UNDER_OWN_LABEL` grounds a value."""
    return _header(words, boxes, quote, value, kind)[0]


def header_value(
    words: Sequence[str], boxes: Sequence[Box], quote: str, value: str, kind: str
) -> str | None:
    """For a quote the header-table check grounds: the words of the page that print the
    value under its label, as text (the label check then finds the value there). None for
    any other quote."""
    code, shown = _header(words, boxes, quote, value, kind)
    return shown if code == UNDER_OWN_LABEL else None


def _header(
    words: Sequence[str], boxes: Sequence[Box], quote: str, value: str, kind: str
) -> tuple[str, str | None]:
    page = layout(words, boxes)
    if page is None:
        return POSITIONS_NOT_KNOWN, None
    pieces, of = _pieces(page)
    said = grounding.pieces(quote)
    if len(said) < 2:
        return NOT_LABEL_THEN_VALUE, None
    starts = _starts(pieces)
    best = NOT_LABEL_THEN_VALUE
    for cut in range(1, len(said)):
        head, tail = said[:cut], said[cut:]
        heads = _places(pieces, head, starts)
        tails = _places(pieces, tail, starts)
        for i in heads:
            for j in tails:
                if j < i + cut:
                    continue
                label_words = {of[n] for n in range(i, i + cut)}
                value_words = sorted({of[n] for n in range(j, j + len(tail))})
                shown = " ".join(page.words[n] for n in value_words)
                if not grounding.confirms(kind, value, shown):
                    code = NOT_LABEL_THEN_VALUE
                else:
                    label_at = {page.where[n] for n in label_words}
                    value_at = {page.where[n] for n in value_words}
                    if len(label_at) != 1 or len(value_at) != 1:
                        code = NOT_ONE_CELL
                    else:
                        code = _stands_under(page, label_at.pop(), value_at.pop())
                if _RANK.index(code) > _RANK.index(best):
                    best = code
                    if best == UNDER_OWN_LABEL:
                        return best, shown
    return best, None


def significant(label: str) -> frozenset[str]:
    """A label's words that tell it from another: letters, three or more, case-folded, a
    hyphenated word as one ("co-borrower"), and not one of the words every label has
    (`_PLAIN`)."""
    joined = _HYPHEN.sub("", label.casefold())
    return frozenset(
        word for word in _LETTERS.findall(joined) if len(word) >= 3 and word not in _PLAIN
    )


def _value_words(page: Layout, quote: str, value: str, kind: str) -> list[int] | None:
    """The words of the page that print the value: the fewest in a row, inside the quote's
    own place on the page, that show it."""
    pieces, of = _pieces(page)
    said = grounding.pieces(quote)
    if not said:
        return None
    places = _places(pieces, said, _starts(pieces))
    if not places:
        return None

    def words_at(at: int) -> list[int]:
        return sorted({of[n] for n in range(at, at + len(said))})

    # A place where the quote is whole words of the page, not part of a longer one ("12"
    # inside a date): the first such, or else the first place at all.
    whole = [
        at
        for at in places
        if grounding.pieces(" ".join(page.words[n] for n in words_at(at))) == said
    ]
    quoted = words_at((whole or places)[0])
    for size in range(1, len(quoted) + 1):
        for start in range(len(quoted) - size + 1):
            chosen = quoted[start : start + size]
            if grounding.confirms(kind, value, " ".join(page.words[n] for n in chosen)):
                return chosen
    return None


def _near_cells(
    page: Layout, value: tuple[int, int], words: Sequence[int]
) -> tuple[list[list[int]], list[list[int]]]:
    """The places a label may hold for a value: beside it (the words before it in its own
    cell, and the nearest cell to its left on its row), and directly above and directly
    below it (the nearest cell in each direction that overlaps it across the page)."""
    r, c = value
    cell = page.rows[r][c]
    near: list[list[int]] = []
    vertical: list[list[int]] = []
    before = [i for i in cell if i not in words and cell.index(i) < cell.index(words[0])]
    if before:
        near.append(before)
    val = _span(page, words)
    if c > 0 and val[0] - _span(page, page.rows[r][c - 1])[1] <= MAX_BESIDE_GAP:
        near.append(list(page.rows[r][c - 1]))
    elif not before:
        # A value filled in above or below its line (drawn on the blank, a little off the
        # label's baseline) can fall into a row of its own. The nearest cell to its left on
        # the row above or below whose height overlaps the value's is then beside it
        # (owner, 2026-12-06: the six-page document's page 1). Lines of print never overlap
        # in height, so a label on the line above or below is never taken for this.
        aside = _aside(page, r, val)
        if aside is not None:
            near.append(aside)
    tall = val[3] - val[2]
    for step in (-1, 1):
        row = r + step
        while 0 <= row < len(page.rows):
            hits = [
                list(other)
                for other in page.rows[row]
                if _overlap(_span(page, other), (val[0], val[1], 0.0, 0.0)) > 0
            ]
            if hits:
                span = _span(page, hits[0])
                gap = val[2] - span[3] if step < 0 else span[2] - val[3]
                if gap <= MAX_DROP * max(tall, span[3] - span[2]):
                    vertical.append(max(hits, key=lambda h: _overlap(_span(page, h), val)))
                break
            row += step
    return near, vertical


def _aside(page: Layout, r: int, val: Box) -> list[int] | None:
    """The nearest cell wholly to the left of a value, on the row above or below its own,
    within `MAX_BESIDE_GAP`, whose height overlaps the value's; or, on the row below, a
    printed label (it ends in a colon) whose top is less than half the value's height below
    the value's foot: a value written just above the line its label is on (owner,
    2026-12-06: the six-page document's page 2). None if there is neither."""
    best: tuple[float, list[int]] | None = None
    tall = val[3] - val[2]
    for row in (r - 1, r + 1):
        if not 0 <= row < len(page.rows):
            continue
        for cell in page.rows[row]:
            span = _span(page, cell)
            if span[1] > val[0] or val[0] - span[1] > MAX_BESIDE_GAP:
                continue
            overlaps = min(span[3], val[3]) - max(span[2], val[2]) > 0
            just_below = (
                row == r + 1
                and page.words[cell[-1]].endswith(":")
                and 0 <= span[2] - val[3] < tall / 2
            )
            if not (overlaps or just_below):
                continue
            if best is None or span[1] > best[0]:
                best = (span[1], list(cell))
    return None if best is None else best[1]


def label_check(
    words: Sequence[str],
    boxes: Sequence[Box],
    *,
    quote: str,
    value: str,
    kind: str,
    own: str,
    others: Iterable[str],
) -> str:
    """Whether a grounded value is printed by the label it is stored under, as one code
    (`ANOTHER_LABEL` flags the field). `own`: the label it is stored under; `others`: the
    other labels of its form.

    **A value reads `ANOTHER_LABEL` only on evidence of a swap** (owner, 2026-12-06): some
    printed label on the page holds the stored label's own words, its words other than kind
    words ("name", "number", "date", ...). If none does, the stored label is the model's own
    wording for what the page prints, and the value reads `OWN_LABEL_NOT_PRINTED`."""
    code = _label_code(words, boxes, quote=quote, value=value, kind=kind, own=own, others=others)
    if code != ANOTHER_LABEL:
        return code
    page = layout(words, boxes)
    chosen = None if page is None else _value_words(page, quote, value, kind)
    if page is None or chosen is None:
        return OWN_LABEL_NOT_PRINTED
    if _beside_holds_it(page, chosen, _name_words(page, chosen, own)):
        return LABEL_MATCHES
    if not _printed_whole(page, _name_words(page, chosen, own) - _KIND_WORDS):
        return OWN_LABEL_NOT_PRINTED
    return code


def _beside_holds_it(page: Layout, chosen: Sequence[int], mine: frozenset[str]) -> bool:
    """Whether a label beside the value holds all of the stored label's words, one of them
    not a kind word: its own label printed with more words ("Routing number (...):" by a
    value stored as a routing number). The stored label then matches it, for its words are
    in that label as well as the other way round (owner, 2026-12-07). It turns only a flag
    into a match: a value the guard would not flag is left as it is."""
    if not mine - _KIND_WORDS:
        return False
    at = page.where[chosen[0]]
    beside, _ = _near_cells(page, at, chosen)
    return any(mine <= significant(" ".join(page.words[n] for n in cell)) for cell in beside)


def _printed_whole(page: Layout, words: frozenset[str]) -> bool:
    """Whether some printed label on the page holds all of `words`: a cell, or its words up to
    one that ends in a colon. Never for no words (a label of kind words only)."""
    if not words:
        return False
    for r, row in enumerate(page.rows):
        # A section heading never counts as another printed label (owner, 2026-12-06), nor a
        # line of a list of definitions (owner, 2026-12-07).
        if _heading_line(page, r) or _definition_line(page, r):
            continue
        for cell in row:
            parts = [cell] + [
                cell[: i + 1] for i, n in enumerate(cell) if page.words[n].endswith(":")
            ]
            for part in parts:
                if words <= significant(" ".join(page.words[n] for n in part)):
                    return True
    return False


def _label_code(
    words: Sequence[str],
    boxes: Sequence[Box],
    *,
    quote: str,
    value: str,
    kind: str,
    own: str,
    others: Iterable[str],
) -> str:
    """Whether a grounded value is printed by the label it is stored under, as one code
    (`ANOTHER_LABEL` flags the field). `own`: the label it is stored under; `others`: the
    other labels of its form."""
    page = layout(words, boxes)
    if page is None:
        return POSITIONS_NOT_KNOWN
    chosen = _value_words(page, quote, value, kind)
    if chosen is None:
        return POSITIONS_NOT_KNOWN
    cells = {page.where[n] for n in chosen}
    if len(cells) != 1:
        return NO_LABEL_NEAR
    at = cells.pop()
    if len(page.rows[at[0]][at[1]]) - len(chosen) > RUNNING_TEXT_WORDS:
        return IN_RUNNING_TEXT
    # The last words of a sentence that wraps onto a line of its own (owner, 2026-12-06:
    # the five-page document's page 2) are running text too.
    if _continues_a_sentence(page, at, chosen):
        return IN_RUNNING_TEXT
    # Words the stored label shares with the heading of the section the value sits under
    # are context, not the label's name (`_name_words`; owner, 2026-12-06).
    mine = _name_words(page, chosen, own)
    beside, vertical = _near_cells(page, at, chosen)
    # Only a label that the page prints can be found in the wrong place: a value stored
    # under words the page never prints is not judged (owner, 2026-12-06).
    if not _printed(page, mine):
        return OWN_LABEL_NOT_PRINTED
    rivals = [words_of for words_of in map(significant, others) if words_of and words_of != mine]
    # The nearest place decides: a label beside the value, when one is there, and only
    # otherwise the labels directly above and below it. Of the labels that hold a place
    # there, the one that matches it most closely is the value's.
    # A place above or below that is a label with its own value beside it ("Statement
    # number: SN-1" under a title) is that value's label, not this one's.
    vertical = [cell for cell in vertical if not _labels_its_own_value(page, cell)]
    # A section heading above or below is no label (owner, 2026-12-06), nor a line of a list
    # of definitions (owner, 2026-12-07).
    vertical = [
        cell
        for cell in vertical
        if not _heading_line(page, page.where[cell[0]][0])
        and not _definition_line(page, page.where[cell[0]][0])
    ]
    # A line of running text above or below is no label: a paragraph's line, or a heading
    # that runs on into sentence text on its own line (owner, 2026-12-06). One that ends
    # in a colon still is (a long caption over its blank).
    vertical = [
        cell
        for cell in vertical
        if page.words[cell[-1]].endswith(":") or not _running_line(page, page.where[cell[0]][0])
    ]
    for places in (beside, vertical):
        near = [significant(" ".join(page.words[n] for n in cell)) for cell in places]
        # A label that names only a kind ("Date:") is qualified by its row's leading label,
        # unless the value's own label names only a kind too ("Date"): then it is its own.
        if places is beside and mine - _KIND_WORDS:
            near = [_qualified(page, cell, words) for cell, words in zip(places, near, strict=True)]
        # A printed label beside the value (it ends in a colon) that has a telling word its
        # own label lacks, while its own label has one the printed label lacks, is another
        # label, whatever word they share ("Account number:" by a value stored as a loan
        # number; owner, 2026-12-06).
        if places is beside and any(
            words
            and page.words[cell[-1]].endswith(":")
            and (words - mine - _KIND_WORDS)
            and (mine - words - _KIND_WORDS)
            for cell, words in zip(places, near, strict=True)
        ):
            return ANOTHER_LABEL
        # A place whose every telling word is in the value's own label ("Date:" beside a
        # "signature date") is its own label's, whatever else would also fit it.
        if any(cell and cell <= mine for cell in near):
            return LABEL_MATCHES
        if any(cell and cell <= rival for cell in near for rival in rivals):
            return ANOTHER_LABEL
        own_fit = max((_fit(cell, mine) for cell in near if holds(cell, mine)), default=0.0)
        rival_fit = max(
            (_fit(cell, rival) for cell in near for rival in rivals if holds(cell, rival)),
            default=0.0,
        )
        if own_fit == 0.0 and rival_fit == 0.0:
            # A printed label beside the value (its last word ends in a colon) that its own
            # label does not match, and no label of its form holds, is another label: the
            # value is printed by it, and its own label is printed elsewhere on the page.
            if places is beside and any(
                words and page.words[cell[-1]].endswith(":")
                for cell, words in zip(places, near, strict=True)
            ):
                return ANOTHER_LABEL
            continue
        return LABEL_MATCHES if own_fit >= rival_fit else ANOTHER_LABEL
    return NO_LABEL_NEAR


def _qualified(page: Layout, cell: Sequence[int], words: frozenset[str]) -> frozenset[str]:
    """A label beside a value that names only a kind ("Date:") says whose by the printed
    label that leads its row ("Borrower Signature: ____ Date: ____"): the nearest cell to
    its left on the row that ends in a colon and has a telling word, with its words added.
    Any other label is as it is (owner, 2026-12-06: the six-page document's page 2)."""
    if not words or not words <= _KIND_WORDS:
        return words
    r, c = page.where[cell[0]]
    for left in reversed(page.rows[r][:c]):
        if not page.words[left[-1]].endswith(":"):
            continue
        lead = significant(" ".join(page.words[n] for n in left)) - _KIND_WORDS
        if lead:
            return words | lead
    return words


def _heading_line(page: Layout, r: int) -> bool:
    """Whether row `r` is a section heading: one cell of 1 to `HEADING_WORDS` words and at
    most 60 characters, no word that ends in a colon and no digit, and every letter a capital
    ("SIGNATURES"). A line in title case with no colon is often a caption over its value, so
    it is not taken for a heading."""
    row = page.rows[r]
    if len(row) != 1 or not 1 <= len(row[0]) <= HEADING_WORDS:
        return False
    words = [page.words[n] for n in row[0]]
    if len(" ".join(words)) > _HEADING_CHARS or any(w.endswith(":") for w in words):
        return False
    if any(ch.isdigit() for w in words for ch in w):
        return False
    lettered = [w for w in words if w[:1].isalpha()]
    if not lettered:
        return False
    return all(not ch.isalpha() or ch.isupper() for w in words for ch in w)


def _term_row(page: Layout, r: int) -> list[str] | None:
    """The words after the term of a row that begins with a list mark (a bullet, a dash or an
    asterisk, as a word of its own or before the term's first letter) and then a term of 1 to
    `DEFINITION_TERM_WORDS` words whose last ends in a colon, when at least one word follows
    it on the row. None for any other row."""
    words = [page.words[n] for cell in page.rows[r] for n in cell]
    if not words or not words[0] or words[0][0] not in _LIST_MARKS:
        return None
    term_from = 0 if words[0].lstrip("".join(_LIST_MARKS)) else 1
    term = words[term_from : term_from + DEFINITION_TERM_WORDS]
    ends = next((i for i, w in enumerate(term) if w.endswith(":")), None)
    if ends is None:
        return None
    after = words[term_from + ends + 1 :]
    return after or None


def _definition_line(page: Layout, r: int) -> bool:
    """Whether row `r` is a line of a list of definitions ("- Term: what it means"), which is
    never a printed label (owner, 2026-12-07): a row that begins with a list mark and a term
    of 1 to `DEFINITION_TERM_WORDS` words ending in a colon (`_term_row`), followed on the row
    by its meaning, where either
    - the meaning is at least two words, one of them beginning with a small letter (prose,
      not a filled value), or
    - the row directly above or below is such a row too, with a prose meaning: a row of a
      list of definitions whose own meaning is a few capitalised words.
    A list of bulleted filled fields with no prose meaning on any of its rows is none."""

    def prose(row: int) -> bool:
        after = _term_row(page, row) if 0 <= row < len(page.rows) else None
        return (
            after is not None
            and len(after) >= 2
            and any(w[:1].isalpha() and w[:1].islower() for w in after)
        )

    if _term_row(page, r) is None:
        return False
    return prose(r) or prose(r - 1) or prose(r + 1)


def _name_words(page: Layout, chosen: Sequence[int], own: str) -> frozenset[str]:
    """The stored label's words that name it, for every comparison: its words less those it
    shares with the heading of the section the value sits under ("Loan number (Account to
    be charged)" under "ACCOUNT TO BE CHARGED" is a loan number; owner, 2026-12-06). Only
    when what is left still has a word that is not a kind word: a label that is a section's
    word and a kind word ("Loan date" under "TERMS OF THE LOAN") keeps them, for they are its
    name."""
    words = significant(own)
    rest = words - _section_heading(page, chosen)
    return rest if rest - _KIND_WORDS else words


def _section_heading(page: Layout, chosen: Sequence[int]) -> frozenset[str]:
    """The words of the heading of the section the value sits under: the nearest heading
    line above the value's row that begins at or before where the value ends (a heading at
    the margin heads its section's whole width; one that begins right of the value heads
    another column). No words if there is none."""
    val = _span(page, chosen)
    r = page.where[chosen[0]][0]
    for row in range(r - 1, -1, -1):
        if not _heading_line(page, row):
            continue
        span = _span(page, page.rows[row][0])
        if span[0] <= val[1]:
            return significant(" ".join(page.words[n] for n in page.rows[row][0]))
    return frozenset()


def _running_line(page: Layout, r: int) -> bool:
    """Whether row `r` is a line of running text: more than `RUNNING_TEXT_WORDS` words,
    and a cell of more than `RUNNING_CELL_WORDS`."""
    row = page.rows[r]
    return sum(map(len, row)) > RUNNING_TEXT_WORDS and any(
        len(cell) > RUNNING_CELL_WORDS for cell in row
    )


def _continues_a_sentence(page: Layout, at: tuple[int, int], words: Sequence[int]) -> bool:
    """Whether a value is the end of a sentence wrapped from the line above: the value's
    row is its one cell; the row above is a line of running text that ends with no stop,
    colon or semicolon, no further above it than a line's height, and begins where the
    value begins (the paragraph's margin, within two heights)."""
    r, _ = at
    if r == 0 or len(page.rows[r]) != 1 or not _running_line(page, r - 1):
        return False
    above = page.rows[r - 1]
    if page.words[above[-1][-1]].endswith(_LINE_ENDS):
        return False
    val = _span(page, words)
    line = _span(page, [n for cell in above for n in cell])
    tall = val[3] - val[2]
    return val[2] - line[3] <= tall and abs(val[0] - line[0]) <= 2 * tall


def _printed(page: Layout, label: frozenset[str]) -> bool:
    """Whether some cell of the page holds the label (most of the cell's telling words are
    the label's), or is wholly of the label's words. Never a section heading or a line of a list
    of definitions."""
    if not label:
        return False
    for r, row in enumerate(page.rows):
        if _heading_line(page, r) or _definition_line(page, r):
            continue
        for cell in row:
            # The whole cell, and each label part of it: its words up to one that ends in
            # a colon ("Prepared by:" before its value in the same cell).
            parts = [cell] + [
                cell[: i + 1] for i, n in enumerate(cell) if page.words[n].endswith(":")
            ]
            for part in parts:
                words = significant(" ".join(page.words[n] for n in part))
                if words and (words <= label or holds(words, label)):
                    return True
    return False


def _labels_its_own_value(page: Layout, cell: Sequence[int]) -> bool:
    """Whether a cell is a printed label and its own value: a word ending in a colon with
    more words after it."""
    return any(page.words[n].endswith(":") for n in cell[:-1])


def _fit(cell: frozenset[str], label: frozenset[str]) -> float:
    """How closely a place matches a label: the words they share, of all their words."""
    return len(cell & label) / len(cell | label)


def holds(cell: frozenset[str], label: frozenset[str]) -> bool:
    """Whether a place on the page holds a label: most of its words that tell labels apart
    are that label's. A title line that shares one word with a label holds none."""
    if not cell or not label:
        return False
    return len(cell & label) >= max(1, (len(cell) + 1) // 2)
