"""Files 53 to 56 (owner, 2026-12-27): a draft package as a person uploads it. An application
as a PDF, and photographs of a pay stub and of the front of an ID as pictures.

The ID is a specimen, made to the fraud brief's decision 9: a fictional issuer, a SPECIMEN
mark that cropping cannot remove, and never a real person's photo. What is held here: the
files themselves; that the mark lies across every typed line of the ID, over its whole
width; that the pictures are PNG files of paper lying on a darker table; and that the
package agrees with itself where it should (one name, one date of birth) and differs where
it was made to (the pay stub in another person's name).
"""

from __future__ import annotations

import itertools
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from types import ModuleType

import pypdfium2
import pytest

from assay_api import analysis
from assay_schemas.extraction import LOAN_APPLICATION
from assay_workers.worker import split
from assay_workers.worker.pagetext import PageTexts
from tests.unit.test_make_test_files import script  # noqa: F401

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def unpacked(body: bytes) -> tuple[int, int, bytes]:
    """A PNG in greys as its width, its height and its pixels, with every chunk's check sum
    verified."""
    assert body[:8] == PNG_SIGNATURE
    at, chunks = 8, []
    while at < len(body):
        (length,) = struct.unpack(">I", body[at : at + 4])
        kind, data = body[at + 4 : at + 8], body[at + 8 : at + 8 + length]
        (crc,) = struct.unpack(">I", body[at + 8 + length : at + 12 + length])
        assert crc == zlib.crc32(kind + data)
        chunks.append((kind, data))
        at += 12 + length
    assert [kind for kind, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    width, height, depth, colour, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    assert (depth, colour, compression, filtering, interlace) == (8, 0, 0, 0, 0)
    rows = zlib.decompress(chunks[1][1])
    assert len(rows) == height * (width + 1)
    assert all(rows[row * (width + 1)] == 0 for row in range(height))
    pixels = b"".join(
        rows[row * (width + 1) + 1 : (row + 1) * (width + 1)] for row in range(height)
    )
    return width, height, pixels


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:  # noqa: F811
    files: dict[str, bytes] = script.draft_files()
    assert tuple(files) == script.DRAFT_NAMES
    assert script.DRAFT_NAMES == (
        "53-draft-application.pdf",
        "54-paystub-photo.png",
        "55-id-front-photo.png",
        "56-paystub-photo-other-name.png",
    )
    return files


def test_a_png_is_a_picture_in_greys_and_refuses_one_that_is_not_whole(
    script: ModuleType,  # noqa: F811
) -> None:
    pixels = bytes(range(12))
    assert unpacked(script.png(pixels, 4, 3)) == (4, 3, pixels)
    with pytest.raises(ValueError, match="width times its height"):
        script.png(pixels, 5, 3)


def test_the_application_is_one_typed_page_a_rule_places(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    document = pypdfium2.PdfDocument(made[script.DRAFT_APPLICATION_NAME])
    try:
        assert len(document) == 1
        text = document[0].get_textpage().get_text_range()
    finally:
        document.close()
    assert script.DRAFT_APPLICANT in text and script.DRAFT_LOAN in text
    assert text.startswith("SYNTHETIC TEST DOCUMENT")
    with tempfile.TemporaryDirectory() as work:
        pages = PageTexts.from_pages(
            [{"page": 1, "source": "native", "text": text}], Path(work) / "pages.jsonl"
        )
        try:
            placed = split.by_rules(pages)
        finally:
            pages.close()
    assert placed[1].form_type == LOAN_APPLICATION
    # The same bytes on every call; another run's are a new document.
    assert (
        script.draft_files()[script.DRAFT_APPLICATION_NAME] == made[script.DRAFT_APPLICATION_NAME]
    )
    fresh = script.draft_files("run-1")[script.DRAFT_APPLICATION_NAME]
    assert fresh != made[script.DRAFT_APPLICATION_NAME]


def test_the_id_is_a_specimen_of_a_fictional_issuer_with_no_photograph_of_anyone(
    script: ModuleType,  # noqa: F811
) -> None:
    application, stub, front, other_stub = script.draft_pages()
    assert front[0] == "STATE OF EXAMPLE - A FICTIONAL ISSUER"
    assert "SPECIMEN" in front[1]
    assert front[-1] == "Photograph: none. This is a specimen."
    assert script.SPECIMEN_MARK == "SPECIMEN"
    # The package agrees with itself: one name on all three, one date of birth on two.
    person = script.DRAFT_APPLICANT
    assert f"Borrower: {person}" in application
    assert f"Name: {person}" in front
    assert any(line.startswith(f"Employee: {person} ") for line in stub)
    birth = "Date of birth: 1980-01-01"
    assert birth in front and any(line.startswith(birth) for line in application)
    # And differs where it was made to: the other pay stub names another person, by the
    # rule Contract Analysis compares names with.
    other = script.DRAFT_OTHER_PERSON
    assert any(line.startswith(f"Employee: {other} ") for line in other_stub)
    assert not analysis.names_agree(person, other)
    assert [line for line in other_stub if "Employee" not in line] == [
        line for line in stub if "Employee" not in line
    ]
    # Every name is made up.
    assert person.endswith("Testperson") and other.endswith("Otherperson")


def test_no_typed_line_lies_clear_of_the_marks_rows(script: ModuleType) -> None:  # noqa: F811
    """By the numbers the mark is drawn with: a row's capitals are about 0.72 of its size
    tall, and the gap between one row's capitals and the next row's is smaller than a typed
    line's own capitals."""
    capitals = 0.72
    gap = script.MARK_LEADING - script.MARK_SIZE * capitals
    assert 0 < gap < 12 * capitals
    for lines in (1, 8, 20):
        rows = script.mark_rows(lines)
        first_line, last_line = script.TYPED_TOP, script.TYPED_TOP - 16 * (lines - 1)
        # The rows begin above the first typed line's top and end below the last one's foot.
        assert rows[0] >= first_line + 12 * capitals
        assert rows[-1] <= last_line
        assert all(
            above - below == script.MARK_LEADING for above, below in itertools.pairwise(rows)
        )


def test_the_mark_lies_across_every_typed_line_of_the_id_over_its_whole_width(
    script: ModuleType,  # noqa: F811
) -> None:
    """Read from the page as it is drawn, before it is photographed: in the band of every
    typed line, in every eighth of the page's written width, there are pixels of the mark's
    grey. So no crop that holds a value is clear of the mark."""
    _application, _stub, front, _other = script.draft_pages()

    def drawn(mark: str | None) -> tuple[bytes, int]:
        source = script.Pages("mark-test")
        source.page(typed=front, mark=mark, mark_grey=script.SPECIMEN_GREY)
        pixels, width, _height = script._drawn(source.build(), script.PRINT_DPI)
        return pixels, width

    marked, width = drawn(script.SPECIMEN_MARK)
    plain, _ = drawn(None)
    scale = script.PRINT_DPI / 72
    left, right = round(72 * scale), round(540 * scale)
    eighth = (right - left) // 8
    grey = round(script.SPECIMEN_GREY * 255)

    def of_the_mark(pixels: bytes, row: int, start: int) -> int:
        line = pixels[row * width + start : row * width + start + eighth]
        return sum(1 for value in line if abs(value - grey) <= 12)

    for index in range(len(front)):
        baseline = 792 - script.TYPED_TOP + 16 * index
        # The band of the line's own capitals: about 9 points above its baseline.
        band = range(round((baseline - 9) * scale), round(baseline * scale))
        for part in range(8):
            start = left + part * eighth
            with_mark = sum(of_the_mark(marked, row, start) for row in band)
            without = sum(of_the_mark(plain, row, start) for row in band)
            assert with_mark >= 20, (index, part, with_mark)
            assert with_mark > without + 15, (index, part, with_mark, without)


def test_each_picture_is_paper_lying_crooked_on_a_darker_table(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    for name in script.DRAFT_NAMES[1:]:
        width, height, pixels = unpacked(made[name])
        assert 1200 <= width <= 1500 and 300 <= height <= 700, (name, width, height)
        # The four corners are the table; the middle is paper, lighter than the table.
        corners = [pixels[0], pixels[width - 1], pixels[-width], pixels[-1]]
        assert corners == [script.PHOTO_TABLE] * 4
        middle = pixels[(height // 2) * width + width - 150]
        assert middle > script.PHOTO_TABLE + 80
        # Ink: the typed letters are much darker than the paper.
        assert min(pixels) < 80
        # No pixel is the empty page's white: the table took its place.
        assert max(pixels) <= script.PHOTO_EMPTY_ABOVE


def test_the_specimens_mark_is_in_its_picture_lighter_than_the_darker_mark(
    script: ModuleType,  # noqa: F811
) -> None:
    """Counted in the upper third of a picture taken straight, where the scanner's shading
    has not yet darkened the paper: pixels between the paper's grey and the ink's."""
    _application, _stub, front, _other = script.draft_pages()
    assert script.MARK_GREY < script.SPECIMEN_GREY < 1

    def between(mark: str | None, mark_grey: float) -> float:
        width, height, pixels = unpacked(
            script.photo(front, "m", mark=mark, mark_grey=mark_grey, degrees=0.0)
        )
        top = pixels[: (height // 3) * width]
        return sum(1 for value in top if 150 <= value <= 225) / len(top)

    none = between(None, script.SPECIMEN_GREY)
    specimen = between(script.SPECIMEN_MARK, script.SPECIMEN_GREY)
    darker = between(script.SPECIMEN_MARK, script.MARK_GREY)
    assert none < 0.04
    assert specimen > none + 0.05 and darker > none + 0.05


def test_a_picture_is_smaller_at_fewer_dots_an_inch_and_wider_the_more_it_is_turned(
    script: ModuleType,  # noqa: F811
) -> None:
    _application, stub, _front, _other = script.draft_pages()
    as_made = unpacked(script.photo(stub, "t"))
    small = unpacked(script.photo(stub, "t", dpi=75))
    straight = unpacked(script.photo(stub, "t", degrees=0.0))
    crooked = unpacked(script.photo(stub, "t", degrees=8.0))
    assert abs(small[0] * 2 - as_made[0]) <= 2 and abs(small[1] * 2 - as_made[1]) <= 2
    assert straight[1] < as_made[1] < crooked[1]
    # The same picture for the same lines and seed; another run's lines give another.
    assert script.photo(stub, "t") == script.photo(stub, "t")
    assert script._photo_lines(stub, "run-1")[1] == "Test run: run-1"
    assert script._photo_lines(stub, None) == stub


def test_the_command_writes_the_four_files_only_when_asked(
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain, asked = tmp_path / "plain", tmp_path / "asked"
    monkeypatch.setattr(sys, "argv", ["make_test_files.py", "--out", str(plain)])
    assert script.main() == 0
    monkeypatch.setattr(sys, "argv", ["make_test_files.py", "--out", str(asked), "--draft-package"])
    assert script.main() == 0
    before = {path.name for path in plain.iterdir()}
    after = {path.name for path in asked.iterdir()}
    # With the back of the specimen ID (files 57 to 59), since the barcode is read.
    drafts = set(script.DRAFT_NAMES) | set(script.DRAFT_BACK_NAMES)
    assert not before & drafts
    assert after - before == drafts
    for name in script.DRAFT_NAMES[1:]:
        unpacked((asked / name).read_bytes())
