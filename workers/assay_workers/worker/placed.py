"""A page's text with the pieces drawn out of place put where they are printed (owner,
2026-12-04).

A page's text is in the order its pieces were drawn (`sandbox/jobs.py`). A form filled
through an e-signature service has its labels drawn first and each filled value afterwards,
so in that order every value comes after the form's last line, apart from its label.

**The page's main text stays in the order its author drew it.** The sandbox child finds the
pieces that were drawn late, over text already on the page, and says where each is printed,
as a list of moves (`jobs.moves_of`: the rule is stated there, whole). This module, in the
task's main process, applies them to the text the child sent, or does not:

- `applied`: the text with its moves applied. It is the drawn text's own words, every one,
  each once: the main text's words in the order and with the white space they had, and each
  late piece at the word the move names. A list that does not fit the text (a word named
  twice, a word past the text's end, a piece put inside another) is not applied at all.
- `kept_as_drawn`: **a page a rule places as an e-signature audit trail keeps its drawn
  order** (owner, 2026-12-04: its reading was measured in that order; each row's date and
  time are drawn together and the action beside them). The rule is the split step's own
  (`split.by_rules`), asked here of the document's pages as drawn and with their moves
  applied. The sandbox child never learns it.

Pure code: no PDF is opened here, nothing is read or written, and no text is logged. All of
it is content chosen by whoever made the PDF.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import Any

from assay_schemas.extraction import AUDIT_TRAIL
from assay_workers.sandbox.runner import (
    MAX_MOVES,
    MAX_WORD_CHARS,
    MOVE_AFTER,
    MOVE_BEFORE,
    MOVE_LINE_AFTER,
    MOVE_LINE_BEFORE,
    MOVE_SAME_LINE,
)
from assay_workers.worker import split
from assay_workers.worker.pagetext import NATIVE, PageText, PageTexts

# After the pages are judged as drawn and with their moves applied, the document as it
# would then be written is judged again, at most this many times: a page that turns out to
# be an audit trail only in that mix is kept as drawn too. If the answer still moves after
# that, every page keeps its drawn order.
MIX_ROUNDS = 3

_OWN_LINE = (MOVE_LINE_AFTER, MOVE_LINE_BEFORE, MOVE_SAME_LINE)

Move = Sequence[int]


def tokens(text: str) -> list[tuple[int, int]]:
    """Where each word of a text begins and ends: every run of characters between white
    space, as the sandbox child counts them (`str.isspace`)."""
    spans: list[tuple[int, int]] = []
    start = -1
    for index, character in enumerate(text):
        if character.isspace():
            if start >= 0:
                spans.append((start, index))
                start = -1
        elif start < 0:
            start = index
    if start >= 0:
        spans.append((start, len(text)))
    return spans


def _fit(moves: Sequence[Move], count: int) -> bytearray | None:
    """Which of a text's `count` words the moves take out, or None if the list does not fit
    the text: more moves than a page may have, a number out of range, a word taken twice, a
    piece put at a word that is itself taken out, or a move that goes on a line no move
    before it made."""
    if not moves or len(moves) > MAX_MOVES:
        return None
    late = bytearray(count)
    before: Move | None = None
    for move in moves:
        if len(move) != 4 or any(type(number) is not int for number in move):
            return None
        first, length, to, how = move
        if first < 0 or length < 1 or first + length > count or not 0 <= to < count:
            return None
        if how not in (MOVE_AFTER, MOVE_BEFORE, *_OWN_LINE):
            return None
        if how == MOVE_SAME_LINE and (
            before is None or before[2] != to or before[3] not in _OWN_LINE
        ):
            return None
        if any(late[first : first + length]):
            return None
        late[first : first + length] = b"\x01" * length
        before = move
    if any(late[move[2]] for move in moves):
        return None
    return late


def applied(
    text: str, words: Sequence[Sequence[Any]], moves: Sequence[Move]
) -> tuple[str, list[Sequence[Any]]] | None:
    """(the text with its moves applied, its listed words in that text's order), or None if
    the moves do not fit this text: the page is then left as it was drawn.

    `words` are the words the child listed, in drawn order (the first of the text's words,
    at most its cap of them). Each must be the text's own word at its place.

    The text made here has every word of `text`, each once. The main text's words are in
    the order they had, with the white space they had between them; where late words were
    taken out from between two of them, the white space kept is the first of the removed
    stretch that ends a line, or else what followed the earlier word. A late piece's words
    are joined by single spaces."""
    spans = tokens(text)
    late = _fit(moves, len(spans))
    if late is None or len(words) > len(spans):
        return None
    for index, word in enumerate(words):
        start, end = spans[index]
        if word[4] != text[start:end][:MAX_WORD_CHARS]:
            return None

    def piece(move: Move) -> str:
        return " ".join(text[slice(*spans[index])] for index in range(move[0], move[0] + move[1]))

    # For each main word that late pieces go to: what is written before it and after it,
    # the late words in that order, and whether the last piece after it is a line of its own.
    ahead: dict[int, list[str]] = {}
    behind: dict[int, list[str]] = {}
    ahead_words: dict[int, list[int]] = {}
    behind_words: dict[int, list[int]] = {}
    line_ahead: set[int] = set()
    line_behind: dict[int, bool] = {}
    chain = MOVE_LINE_AFTER
    for move in moves:
        first, length, to, how = move
        indexes = range(first, first + length)
        if how == MOVE_SAME_LINE:
            how = chain
            if how == MOVE_LINE_BEFORE:
                # On the line the move before made: before its line end.
                ahead[to][-1] = ahead[to][-1][:-1] + " " + piece(move) + "\n"
            else:
                behind[to].append(" " + piece(move))
            (ahead_words if how == MOVE_LINE_BEFORE else behind_words)[to].extend(indexes)
            continue
        if how == MOVE_LINE_BEFORE:
            ahead.setdefault(to, []).append(piece(move) + "\n")
            line_ahead.add(to)
        elif how == MOVE_BEFORE:
            ahead.setdefault(to, []).append(piece(move) + " ")
        elif how == MOVE_AFTER:
            behind.setdefault(to, []).append(" " + piece(move))
        else:
            behind.setdefault(to, []).append("\n" + piece(move))
        if how in (MOVE_LINE_BEFORE, MOVE_BEFORE):
            ahead_words.setdefault(to, []).extend(indexes)
        else:
            behind_words.setdefault(to, []).extend(indexes)
            # Once a line of its own follows the word, what follows that is on it.
            line_behind[to] = line_behind.get(to, False) or how == MOVE_LINE_AFTER
        chain = how

    out: list[str] = []
    order: list[int] = []
    before_main = -1
    own_line = False  # what was written last is a late line of its own
    for index, (start, end) in enumerate(spans):
        if late[index]:
            continue
        if before_main < 0:
            gap = text[: spans[0][0]]
        else:
            gap = text[spans[before_main][1] : spans[before_main + 1][0]]
            if "\n" not in gap:
                # Late words were taken out in between: the first white space of the
                # stretch that ends a line is kept.
                for removed in range(before_main + 1, index):
                    other = text[spans[removed][1] : spans[removed + 1][0]]
                    if "\n" in other:
                        gap = other
                        break
            if (own_line or index in line_ahead) and "\n" not in gap:
                gap = "\n"
        out.append(gap)
        out.extend(ahead.get(index, ()))
        order.extend(ahead_words.get(index, ()))
        out.append(text[start:end])
        order.append(index)
        out.extend(behind.get(index, ()))
        order.extend(behind_words.get(index, ()))
        own_line = line_behind.get(index, False)
        before_main = index
    out.append(text[spans[-1][1] :])
    return "".join(out), [words[index] for index in order if index < len(words)]


class _Texts(PageTexts):
    """What the split's rules read of a document: how many pages it has, and each page's
    text. Held nowhere: each page's text is asked for when the rules read it."""

    def __init__(self, total: int, text_of: Callable[[int], str]) -> None:
        self._total = total
        self._text_of = text_of

    def __len__(self) -> int:
        return self._total

    def page(self, number: int) -> PageText:
        if not 1 <= number <= self._total:
            raise IndexError("no such page")
        return PageText(
            page=number, source=NATIVE, text=self._text_of(number), text_layer=None, unread=False
        )

    def close(self) -> None:
        return None


def by_rule(total: int, text_of: Callable[[int], str]) -> set[int]:
    """The pages of a document the split's rules place, as any form, given each page's text.
    The other pages go to the model. For the readout of `scripts/page_numbers.py`."""
    return set(split.by_rules(_Texts(total, text_of)))


def audit_trails(total: int, text_of: Callable[[int], str]) -> set[int]:
    """The pages of a document the split's rules place as an e-signature audit trail, given
    each page's text. The rules are `split.by_rules`, as the split step runs them."""
    placed = split.by_rules(_Texts(total, text_of))
    # A page that only goes on from a trail (`split.trail_goes_on`; owner, 2026-12-05)
    # is not one of them: its text is written as every other page's is, so no page's
    # text changed when that rule was added.
    return {
        page
        for page, where in placed.items()
        if where.form_type == AUDIT_TRAIL and where.rule != split.BY_TRAIL_CONTINUATION
    }


def kept_as_drawn(
    total: int,
    drawn: Callable[[int], str],
    moved: Callable[[int], str],
    candidates: Collection[int],
) -> set[int]:
    """Which of the `candidates` (pages whose text has moves that fit) keep their drawn
    order: every one a rule places as an e-signature audit trail.

    `drawn(page)` is a page's text as the split step would read it with nothing moved;
    `moved(page)` the same with the page's moves applied (for a page that has none, or whose
    text is not its text layer's, the two are one text).

    A page is kept as drawn if the rules place it as an audit trail in the document as
    drawn, or in the document with every candidate's moves applied (a title a move brings
    to the top is seen). The document as it would then be written is judged again
    (`MIX_ROUNDS`), and a page that is an audit trail only there is kept as drawn too."""
    pages = set(candidates)
    if not pages:
        return set()
    kept = (audit_trails(total, drawn) | audit_trails(total, moved)) & pages
    if not kept:
        # The document as it would be written is the one just judged.
        return kept
    for _round in range(MIX_ROUNDS):

        def mixed(page: int, kept: frozenset[int] = frozenset(kept)) -> str:
            return drawn(page) if page in kept else moved(page)

        more = (audit_trails(total, mixed) & pages) - kept
        if not more:
            return kept
        kept |= more
    return pages
