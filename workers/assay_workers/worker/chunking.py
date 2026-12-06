"""Chunking a page's text for step 10 (build step 6, second half, stage 4b).

A chunk lies inside one page, never across pages (owner's decision 2, 2026-11-30). It is a
slice of the page's source text, `text[start:end]`, so its place can be told again from two
numbers, and its words are the page's own.

Three sizes, all from stack config (never from code): a **target**, a **most** and an
**overlap**, in characters.

- A page whose text is no longer than `most` is one chunk.
- Otherwise a chunk ends at the first good place at or after `target` characters, and at
  `most` at the latest. A good place is, in this order of preference: the end of a paragraph,
  the end of a line, the end of a sentence, a space. With none in reach the chunk is cut at
  `most`.
- The next chunk begins `overlap` characters before the last one ended, moved forward to the
  start of a word, so the words around a cut are in both.
- A chunk has no spacing at either end, and a page with no text has no chunk.

Every `chunks` row records which chunking made it (`chunks.chunking`): the stack's
`chunkingVersion`, a whole number that is raised whenever a size or a rule here changes, so
a later change can be told from an earlier one. A test pins what these rules give for a
fixed text, and says so when they change.

The text is content chosen by whoever made the PDF: nothing here logs it or looks at what it
says beyond where its spaces and line ends are.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# The most characters a chunk may ever have, whatever the stack says: the embedding model
# reads at most 8,192 tokens, a token is never shorter than a byte, and a character is at
# most four bytes.
MOST_CHARS_EVER = 2_000
SENTENCE_ENDS = (". ", "? ", "! ", ".\t", "?\t", "!\t")


@dataclass(frozen=True)
class Sizes:
    """The three sizes, in characters, and the version the stack gives this chunking, which
    every `chunks` row records."""

    target: int
    most: int
    overlap: int
    version: int

    def __post_init__(self) -> None:
        for value in (self.target, self.most, self.overlap, self.version):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("a chunk size is a whole number")
        if not 0 <= self.overlap < self.target <= self.most <= MOST_CHARS_EVER:
            raise ValueError(
                "chunk sizes: 0 <= overlap < target <= most, and most at most "
                f"{MOST_CHARS_EVER} characters"
            )
        if not 1 <= self.version < 1_000_000:
            raise ValueError("the chunking version is a whole number from 1")


@dataclass(frozen=True)
class Span:
    """One chunk of a page: `text[start:end]`."""

    start: int
    end: int


def _after_space(text: str, at: int, end: int) -> int:
    while at < end and text[at].isspace():
        at += 1
    return at


def _before_space(text: str, start: int, at: int) -> int:
    while at > start and text[at - 1].isspace():
        at -= 1
    return at


def _cut(text: str, low: int, high: int) -> int:
    """Where a chunk that must end between `low` and `high` ends: just after the first good
    place in that stretch, or at `high`."""
    window = text[low:high]
    at = window.find("\n\n")
    if at >= 0:
        return low + at + 2
    at = window.find("\n")
    if at >= 0:
        return low + at + 1
    found = [window.find(end) for end in SENTENCE_ENDS]
    found = [at for at in found if at >= 0]
    if found:
        return low + min(found) + 2
    for at, character in enumerate(window):
        if character.isspace():
            return low + at + 1
    return high


def _word_start(text: str, low: int, end: int) -> int:
    """The first place at or after `low`, and before `end`, where a word begins; `low` if
    there is none."""
    for at in range(low, end):
        if not text[at].isspace() and (at == 0 or text[at - 1].isspace()):
            return at
    return low


def spans(text: str, sizes: Sizes) -> list[Span]:
    """The chunks of one page's text, in order."""
    total = len(text)
    out: list[Span] = []
    start = _after_space(text, 0, total)
    while start < total:
        end = (
            total
            if total - start <= sizes.most
            else _cut(text, start + sizes.target, start + sizes.most)
        )
        last = _before_space(text, start, end)
        if last > start:
            out.append(Span(start, last))
        if end >= total:
            break
        # `overlap < target`, so this is always after `start`: every pass moves on.
        begin = _word_start(text, max(end - sizes.overlap, start + 1), end)
        start = _after_space(text, begin, total)
    return out


def word_places(text: str, words: Sequence[str]) -> list[tuple[int, int]] | None:
    """Where each of the page's words lies in its text, as `(start, end)`, in the words'
    order. None if they cannot all be placed in that order: the chunks of such a page record
    no word positions."""
    places: list[tuple[int, int]] = []
    cursor = 0
    for word in words:
        if not word:
            return None
        at = text.find(word, cursor)
        if at < 0:
            return None
        places.append((at, at + len(word)))
        cursor = at + len(word)
    return places


def words_in(span: Span, places: Sequence[tuple[int, int]] | None) -> tuple[int, int] | None:
    """The first and the last of the page's words that begin inside the chunk, by their
    position in the page's word list; None if no word does, or the words were not placed."""
    if not places:
        return None
    inside = [index for index, (start, _end) in enumerate(places) if span.start <= start < span.end]
    if not inside:
        return None
    return inside[0], inside[-1]
