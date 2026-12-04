"""What the text step sees of each page of a PDF, in numbers only.

    uv run scripts/page_numbers.py FILE.pdf [--threshold 0.90]

For a file on this machine (the owner's own copy of a document). It makes no AWS call and
writes nothing. **It prints numbers and its own fixed words, never a word of the file**: not
its text, not its name, not a title. A test holds that.

For each page: its size; how much text its text layer has and how well that reads; the share
of the page its pictures cover; the annotations that draw; what the pipeline does with the
page today (its text layer, or OCR, and why); how often the order of its text goes back up
the page; and every picture on it with its size and its place. The numbers are the
pipeline's own: the sandbox job's page reader and the quality score, called here in this
process.

(Written on 2026-12-03, when the owner asked why a page gave fewer fields from its text layer
than from OCR. The answer for that page was in these numbers: its largest picture covers
about a hundredth of it.)
"""

from __future__ import annotations

import argparse
import sys
from itertools import pairwise
from pathlib import Path
from typing import Any

import pypdfium2
import pypdfium2.raw as pdfium

from assay_workers.sandbox import jobs
from assay_workers.worker import quality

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
    is higher on the page than the one drawn before it."""
    return sum(
        1
        for (_l, top, _w, _h, _t), (_nl, next_top, _nw, next_height, _nt) in pairwise(words)
        if next_top + next_height < top
    )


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
                text, words = jobs._text_and_words(pdfium, textpage, device)
            except OverflowError:
                text, words = "", []
            finally:
                textpage.close()
            scored = quality.score(
                text, image_coverage=coverage, annotations=annotations, objects=objects
            )
            out.append("")
            out.append(
                f"Page {index + 1}: {width / 72:.2f} x {height / 72:.2f} in; text layer "
                f"{scored.chars} characters, legible {scored.legible:.2f}; pictures cover "
                f"{coverage:.1%}; annotations that draw: {annotations}; objects: {objects}"
            )
            if scored.fails(threshold):
                out.append(
                    f"  quality {scored.quality:.2f}: today read by OCR "
                    f"({why_ocr(scored, annotations)})"
                )
            else:
                out.append(f"  quality {scored.quality:.2f}: today read from the text layer")
            out.append(
                f"  the order of its text goes back up the page {back_up(words)} times, "
                f"in {len(words)} words"
            )
            out.extend(pictures_of(page, device, float(width), float(height)) or ["  no picture"])
    finally:
        pdf.close()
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
