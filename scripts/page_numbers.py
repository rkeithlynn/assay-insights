"""What the text step sees of each page of a PDF, in numbers only.

    uv run scripts/page_numbers.py FILE.pdf [--threshold 0.90]

For a file on this machine (the owner's own copy of a document). It makes no AWS call and
writes nothing. **It prints numbers and its own fixed words, never a word of the file**: not
its text, not its name, not a title. A test holds that.

For each page: its size; how much text its text layer has and how well that reads; the share
of the page its pictures cover; the annotations that draw; what the pipeline does with the
page today (its text layer, or OCR, and why); how often the order of its text goes back up
the page; **the readout for putting the pieces drawn out of place where they are printed**
(owner, 2026-12-04; below); and every picture on it with its size and its place. The
numbers are the pipeline's own: the sandbox job's page reader, the moves it finds, the
function that applies them, the split step's rules and the quality score, called here in
this process.

The readout, for each page: how many pieces of its text were drawn out of place; whether a
rule places the page as an e-signature audit trail (such a page keeps the order it was drawn
in); whether its text would be changed; how many of its words would move; and the legible
share of the text before and after, which must not fall (a line says FALLS if it does).
**And how many pieces are kept whole** (owner, 2026-12-04): pieces of two words or more,
drawn side by side, that a word of the page's own text begins inside. Such a piece used to
be parted there (a signature stamp then read without the first word of its name).

**And what the split step is shown of each page** (owner, 2026-12-04, after two forms of a
document were read as one): whether a rule places the page or it goes to the model; how
many lines the model would be shown; whether the page's first line and its last line are
also lines of the page before (a notice or a running title that repeats), and whether such
a line is written as a title; which of the lines shown are written as a title, by their
numbers; and the first of those the split would count as the page's own title if a model
quoted it (never a line that is also a line of the page before).

(Written on 2026-12-03, when the owner asked why a page gave fewer fields from its text layer
than from OCR. The answer for that page was in these numbers: its largest picture covers
about a hundredth of it.)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pypdfium2
import pypdfium2.raw as pdfium

from assay_workers.sandbox import jobs
from assay_workers.worker import placed, quality, split

DEFAULT_THRESHOLD = 0.90


def why_ocr(scored: quality.Score, annotations: int) -> str:
    """Why a page that fails the score goes to OCR, in fixed words."""
    if annotations:
        return "a form field, stamp, free text or ink that draws"
    if scored.chars == 0:
        return "no text layer"
    return "pictures over too much of the page, or text that does not read as language"


def back_up(words: list[list[Any]]) -> int:
    """How often the order of a page's text goes back up the page: a word printed wholly
    above the word before it. A page typed from top to bottom: none. A form whose filled
    values were drawn after it: once for the first value, and again for each value that
    is higher on the page than the one drawn before it. The count is the pipeline's own
    (`jobs.steps_back_up`), so the two can never differ."""
    return jobs.steps_back_up(words)


class Read(NamedTuple):
    """What is kept of a page until every page has been read: the lines already made for
    it, and what the readout needs."""

    lines: list[str]
    # Its pictures, listed last.
    pictures: list[str]
    # The page's text as it was drawn, and with its moves applied (the same text when it
    # has no move, or its moves cannot be applied).
    drawn: str
    moved: str
    # Pieces drawn out of place, and how many words they are.
    late: int
    words_moving: int
    # Pieces of two words or more that the page's own text would have parted, kept whole.
    kept_whole: int
    # Of its lines that go back up the page: those that begin a column of text, those that
    # go back up a little and stay as drawn, those that are late.
    kinds: tuple[int, int, int]
    # Its moves fit its text: the pipeline could apply them.
    fits: bool
    by_ocr: bool


def readout(pages: list[Read]) -> list[list[str]]:
    """For each page, the lines of the readout. The pipeline's own functions decide:
    `placed.kept_as_drawn` (the split step's rules) which pages keep their drawn order, and
    `quality.legibility` how well a text reads."""
    total = len(pages)
    candidates = [number for number, page in enumerate(pages, start=1) if page.fits]
    as_drawn = placed.audit_trails(total, lambda number: pages[number - 1].drawn)
    kept = placed.kept_as_drawn(
        total,
        lambda number: pages[number - 1].drawn,
        lambda number: pages[number - 1].moved,
        candidates,
    )
    written = [
        page.moved if page.fits and number not in kept else page.drawn
        for number, page in enumerate(pages, start=1)
    ]
    shown_to_split = split_view(written)
    out: list[list[str]] = []
    for number, page in enumerate(pages, start=1):
        columns, near, far = page.kinds
        lines = [
            f"  of its lines that go back up the page: {columns} begin a column of text, "
            f"{near} go back up a little and stay as drawn, {far} are drawn out of place",
            f"  pieces of its text drawn out of place: {page.late}",
            f"  pieces kept whole that a word of the page's own text begins inside: "
            f"{page.kept_whole}",
        ]
        if number in as_drawn:
            lines.append("  a rule places it as an e-signature audit trail: yes")
        elif number in kept:
            lines.append(
                "  a rule places it as an e-signature audit trail: yes, with its pieces "
                "put where they are printed"
            )
        else:
            lines.append("  a rule places it as an e-signature audit trail: no")
        changed = page.fits and number not in kept
        after = page.moved if changed else page.drawn
        words = len(placed.tokens(page.drawn))
        if changed:
            lines.append(
                f"  its text would be changed: yes; {page.words_moving} of {words} words would move"
            )
        elif page.fits:
            lines.append(
                f"  its text would be changed: no, an audit trail keeps the order it was "
                f"drawn in; 0 of {words} words would move"
            )
        elif page.late:
            lines.append(
                f"  its text would be changed: no, its pieces are more than a page's list "
                f"holds ({jobs.MAX_MOVES}) or do not fit its text; 0 of {words} words would move"
            )
        else:
            lines.append(f"  its text would be changed: no; 0 of {words} words would move")
        before_share, after_share = quality.legibility(page.drawn)[1], quality.legibility(after)[1]
        lines.append(
            f"  legible share of its text: before {before_share:.4f}, after {after_share:.4f}"
        )
        if after_share < before_share:
            lines.append("  FALLS: the legible share after is below the share before")
        if page.by_ocr and page.late:
            lines.append(
                "  (read by OCR today: the pipeline judges such a page on what OCR reads, "
                "and only the copy of its text layer kept beside that would change; here "
                "the text layer stands in)"
            )
        lines += shown_to_split[number - 1]
        out.append(lines)
    return out


def yes(value: bool) -> str:
    return "yes" if value else "no"


def split_view(texts: list[str]) -> list[list[str]]:
    """For each page as the pipeline writes it, what the split step is shown, in numbers.
    Every answer is the split's own: which pages its rules place (`placed.by_rule`), the
    characters of a page a model is shown, what it takes for a line written as a title, and
    whether it would count a line as the page's own title if a model quoted it
    (`split.own_title`: never a line that is also a line of the page before)."""
    total = len(texts)
    by_rule = placed.by_rule(total, lambda number: texts[number - 1])
    out: list[list[str]] = []
    for number, text in enumerate(texts, start=1):
        shown = text[: split.MODEL_PAGE_CHARS]
        before = None if number == 1 else texts[number - 2][: split.MODEL_PAGE_CHARS]
        on_page_before = (
            set()
            if before is None
            else {" ".join(line.split()).casefold() for line in before.splitlines() if line.strip()}
        )
        raw = [line for line in shown.splitlines() if line.strip()]
        titled = [
            index for index, line in enumerate(raw, start=1) if split.written_as_a_title(line)
        ]
        own = [
            index for index in titled if split.own_title(shown, raw[index - 1], before) is not None
        ]
        lines = [
            f"  the split: a rule places it: {yes(number in by_rule)}; "
            f"a model would be shown {len(raw)} lines of it in {len(shown)} characters"
        ]
        whole = [line for line in text.splitlines() if line.strip()]
        for which, line in (("first", whole[:1]), ("last", whole[-1:])):
            if not line:
                continue
            words = line[0].split()
            repeats = " ".join(words).casefold() in on_page_before
            lines.append(
                f"  its {which} line is also a line of the page before: {yes(repeats)}; that line "
                f"is written as a title: {yes(split.written_as_a_title(line[0]))}, "
                f"{len(words)} words, {len(' '.join(words))} characters"
            )
        numbers = ", ".join(str(index) for index in titled[:20]) or "none"
        lines.append(
            f"  lines shown that are written as a title: {len(titled)}, at lines: {numbers}"
        )
        lines.append(
            f"  of those, lines the split would count as the page's own title if a model quoted "
            f"them: {len(own)}, the first at line: {own[0] if own else 'none'}"
        )
        plain = [
            index
            for index, line in enumerate(raw, start=1)
            if index not in titled
            and split.in_sentence_case(line)
            and split.own_title(shown, line, before) is not None
        ]
        lines.append(
            f"  lines in sentence case the split would count as the page's own title if a model "
            f"quoted them: {len(plain)}, the first at line: {plain[0] if plain else 'none'}"
        )
        out.append(lines)
    return out


def pictures_of(page: Any, device: Any, width: float, height: float) -> list[str]:
    """One line a picture: its size in inches, its share of the page, its place, its pixels."""
    lines: list[str] = []
    for item in page.get_objects(max_depth=jobs.OBJECT_DEPTH):
        if item.type != jobs.PAGE_OBJECT_IMAGE:
            continue
        _left, top, wide, high = device.box(*item.get_bounds())
        if wide <= 0 or high <= 0:
            continue
        try:
            across_px, down_px = item.get_px_size()
            pixels = f"{int(across_px)} x {int(down_px)} px"
        except Exception:
            # A picture PDFium cannot size is still listed.
            pixels = "pixel size not read"
        share = wide * high / jobs.UNITS**2
        across = wide / jobs.UNITS * width / 72
        down = high / jobs.UNITS * height / 72
        nested = f", inside {int(item.level)} nested form(s)" if item.level else ""
        lines.append(
            f"  picture {len(lines) + 1}: {across:.2f} x {down:.2f} in, {share:.1%} of the page, "
            f"its top {top / jobs.UNITS:.0%} down the page, {pixels}{nested}"
        )
    return lines


def report(path: Path, threshold: float) -> list[str]:
    """The lines to print for one file. Numbers and fixed words only."""
    out: list[str] = []
    pages: list[Read] = []
    pdf = pypdfium2.PdfDocument(path)
    try:
        out.append(f"{len(pdf)} pages. Quality threshold {threshold}.")
        for index in range(len(pdf)):
            page = pdf[index]
            width, height = page.get_size()
            device = jobs._Device(pdfium, page)
            objects, coverage = jobs._objects_and_image_coverage(page, device)
            annotations = jobs._drawn_annotations(pdfium, page)
            textpage = page.get_textpage()
            try:
                read = jobs._read_layer(pdfium, textpage, device)
            except OverflowError:
                read = jobs._Read("", [], [], 0, 0, (0, 0, 0))
            finally:
                textpage.close()
            text, words = read.text, read.words
            scored = quality.score(
                text, image_coverage=coverage, annotations=annotations, objects=objects
            )
            # The moves, applied by the function the pipeline applies them with.
            moved = placed.applied(text, words, read.moves) if read.moves else None
            lines: list[str] = []
            lines.append("")
            lines.append(
                f"Page {index + 1}: {width / 72:.2f} x {height / 72:.2f} in; text layer "
                f"{scored.chars} characters, legible {scored.legible:.2f}; pictures cover "
                f"{coverage:.1%}; annotations that draw: {annotations}; objects: {objects}"
            )
            if scored.fails(threshold):
                lines.append(
                    f"  quality {scored.quality:.2f}: today read by OCR "
                    f"({why_ocr(scored, annotations)})"
                )
            else:
                lines.append(f"  quality {scored.quality:.2f}: today read from the text layer")
            lines.append(
                f"  the order of its text goes back up the page {read.steps} times, "
                f"in {len(words)} words"
            )
            pages.append(
                Read(
                    lines=lines,
                    pictures=pictures_of(page, device, float(width), float(height))
                    or ["  no picture"],
                    drawn=text,
                    moved=text if moved is None else moved[0],
                    late=read.late,
                    words_moving=sum(move[1] for move in read.moves),
                    kept_whole=read.kept_whole,
                    kinds=read.kinds,
                    fits=moved is not None,
                    by_ocr=scored.fails(threshold),
                )
            )
    finally:
        pdf.close()
    for kept, more in zip(pages, readout(pages), strict=True):
        out += [*kept.lines, *more, *kept.pictures]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    args = parser.parse_args()
    for line in report(args.file, args.threshold):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
