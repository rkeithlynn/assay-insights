"""Chunking a page's text for step 10 (build step 6, second half, stage 4b).

The rules of `assay_workers.worker.chunking`, one test each, and the pin: what they give for
one fixed text. **If the pin changes, the chunking has changed: raise `chunkingVersion` in
stack config, because every `chunks` row records which chunking made it.**
"""

from __future__ import annotations

import hashlib
import itertools

import pytest

from assay_workers.worker import chunking
from assay_workers.worker.chunking import Sizes, Span, spans, word_places, words_in

# The development stack's sizes (owner's decision 2, 2026-11-30).
DEV = Sizes(target=1200, most=1600, overlap=200, version=1)
SMALL = Sizes(target=40, most=60, overlap=10, version=1)


def pieces(text: str, sizes: Sizes) -> list[str]:
    return [text[s.start : s.end] for s in spans(text, sizes)]


# --- The sizes -------------------------------------------------------------------------------


def test_the_sizes_must_be_in_order_and_whole() -> None:
    assert Sizes(target=1200, most=1600, overlap=200, version=1) == DEV
    for bad in (
        {"target": 1600, "most": 1200, "overlap": 200},  # the target above the most
        {"target": 1200, "most": 1600, "overlap": 1200},  # an overlap as long as a chunk
        {"target": 1200, "most": 1600, "overlap": -1},
        {"target": 0, "most": 1600, "overlap": 0},
        {"target": 1200, "most": chunking.MOST_CHARS_EVER + 1, "overlap": 200},
    ):
        with pytest.raises(ValueError, match="chunk sizes"):
            Sizes(version=1, **bad)
    with pytest.raises(ValueError, match="whole number"):
        Sizes(target=1200.0, most=1600, overlap=200, version=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="chunking version"):
        Sizes(target=1200, most=1600, overlap=200, version=0)


def test_a_chunk_of_the_most_characters_fits_the_embedding_model() -> None:
    """The model reads at most 8,192 tokens, a token is never shorter than a byte, and a
    character is at most four bytes: so the most a chunk may ever have is held here."""
    assert chunking.MOST_CHARS_EVER * 4 <= 8192


# --- The rules -------------------------------------------------------------------------------


def test_a_page_with_no_text_has_no_chunk() -> None:
    assert spans("", DEV) == []
    assert spans("   \n\n \t ", DEV) == []


def test_a_short_page_is_one_chunk_without_the_spacing_at_its_ends() -> None:
    text = "\n  Loan Application\nApplicant: Jane Testperson\n\n"
    assert spans(text, DEV) == [Span(3, len(text) - 2)]
    assert pieces(text, DEV) == ["Loan Application\nApplicant: Jane Testperson"]


def test_a_page_of_exactly_the_most_is_one_chunk_and_one_more_character_is_two() -> None:
    one = "x" * 59 + "y"
    assert pieces(one, SMALL) == [one]
    assert len(pieces(one + "z", SMALL)) == 2


def test_a_chunk_ends_at_a_paragraph_before_a_line_before_a_sentence_before_a_space() -> None:
    head = "a" * 40  # the target: a chunk may end from here on
    # A paragraph's end is taken though a line end, a sentence end and a space come first.
    text = head + " b. c\nd\n\n" + "e" * 60
    assert pieces(text, SMALL)[0] == head + " b. c\nd"
    # No paragraph: the line's end, though a sentence end and a space come first.
    text = head + " b. c\n" + "e" * 60
    assert pieces(text, SMALL)[0] == head + " b. c"
    # No line end: the sentence's end, though a space comes first.
    text = head + " b. " + "e" * 60
    assert pieces(text, SMALL)[0] == head + " b."
    # Only a space.
    text = head + "bb " + "e" * 60
    assert pieces(text, SMALL)[0] == head + "bb"


def test_a_chunk_with_no_good_place_in_reach_is_cut_at_the_most() -> None:
    text = "x" * 200
    cut = pieces(text, SMALL)
    assert cut[0] == "x" * 60
    assert all(len(piece) <= SMALL.most for piece in cut)


def test_a_good_place_before_the_target_is_not_taken() -> None:
    text = "a" * 20 + "\n\n" + "b" * 100
    first = spans(text, SMALL)[0]
    assert first.end - first.start >= SMALL.target


def test_no_chunk_is_longer_than_the_most_and_every_character_is_in_a_chunk() -> None:
    words = [f"word{n}" for n in range(900)]
    text = " ".join(words) + "\n\n" + ". ".join(words[:300]) + "\n" + "z" * 3000
    found = spans(text, DEV)
    assert len(found) > 3
    covered = [False] * len(text)
    for span in found:
        assert 0 < span.end - span.start <= DEV.most
        assert text[span.start] == text[span.start].strip() != ""
        assert text[span.end - 1] == text[span.end - 1].strip() != ""
        for at in range(span.start, span.end):
            covered[at] = True
    # Nothing is left out but spacing.
    assert all(covered[at] or text[at].isspace() for at in range(len(text)))


def test_the_next_chunk_begins_the_overlap_before_the_last_one_ended_at_a_word() -> None:
    text = " ".join(f"word{n:03d}" for n in range(60))  # eight characters a word with its space
    found = spans(text, SMALL)
    assert len(found) > 2
    for before, after in itertools.pairwise(found):
        assert before.start < after.start < before.end  # they overlap, and it moves on
        assert before.end - after.start <= SMALL.overlap + 8
        assert after.start == 0 or text[after.start - 1].isspace()  # at a word's start


def test_chunking_always_moves_on() -> None:
    """Whatever the text: no empty chunk, each begins after the one before, and it ends."""
    for text in ("x" * 500, "x " * 500, "\n" * 500, ("x" * 59 + "\n") * 20, " x" * 31, "x" * 61):
        found = spans(text, SMALL)
        assert all(span.end > span.start for span in found)
        assert all(a.start < b.start for a, b in itertools.pairwise(found))


def test_a_chunk_lies_inside_the_text_it_was_cut_from() -> None:
    text = "Certificate of completion\n" * 200
    for span in spans(text, DEV):
        assert 0 <= span.start < span.end <= len(text)


# --- Word positions --------------------------------------------------------------------------


def test_words_are_placed_in_the_text_in_their_order() -> None:
    text = "Loan  amount: 250000.00\nLoan term: 360"
    words = ["Loan", "amount:", "250000.00", "Loan", "term:", "360"]
    places = word_places(text, words)
    assert places is not None
    assert [text[start:end] for start, end in places] == words
    # The second "Loan" is the one after the first, not the first again.
    assert places[3][0] > places[2][1]


def test_words_that_cannot_all_be_placed_give_no_places_at_all() -> None:
    assert word_places("Loan amount", ["Loan", "term"]) is None
    assert word_places("Loan amount", ["amount", "Loan"]) is None  # not in this order
    assert word_places("Loan amount", ["Loan", ""]) is None
    assert word_places("Loan amount", []) == []


def test_a_chunks_words_are_the_first_and_last_that_begin_inside_it() -> None:
    text = "one two three four five"
    places = word_places(text, text.split())
    assert words_in(Span(0, len(text)), places) == (0, 4)
    assert words_in(Span(4, 13), places) == (1, 2)  # "two three"
    # A word that begins before the chunk is not one of its words.
    assert words_in(Span(5, 13), places) == (2, 2)
    assert words_in(Span(3, 4), places) is None  # a space: no word begins there
    assert words_in(Span(0, 3), None) is None
    assert words_in(Span(0, 3), []) is None


# --- The pin ---------------------------------------------------------------------------------

PINNED_TEXT = (
    "\n".join(
        f"Section {n}. The borrower agrees to repay the principal with interest. "
        f"Payment {n} is due on the first day of the month; a late charge applies after "
        f"fifteen days. See paragraph {n + 1} for the lender's remedies."
        for n in range(1, 31)
    )
    + "\n\n"
    + "This paragraph has no line ends and no sentence ends " * 40
)


def test_the_chunking_of_a_fixed_text_is_pinned() -> None:
    """**If this fails, the chunking rules or the test's sizes changed.** Chunks made before
    and after would differ for the same page, so raise `chunkingVersion` in stack config
    (every `chunks` row records it), and then change the numbers here."""
    found = spans(PINNED_TEXT, DEV)
    digest = hashlib.sha256(repr([(s.start, s.end) for s in found]).encode()).hexdigest()
    assert len(PINNED_TEXT) == 8245
    assert len(found) == 8
    assert (found[0].start, found[0].end) == (0, 1211)
    assert (found[1].start, found[1].end) == (1018, 2228)
    assert (found[-1].start, found[-1].end) == (7118, len(PINNED_TEXT) - 1)
    assert digest == "6c7f08c70e80488c8d0d78a54714bebc3c46ba666dc515da8c4f72679acfb38b"
