"""`scripts/page_numbers.py` (owner, 2026-12-03): what the text step sees of each page of a
file on the owner's machine, in numbers only.

The file it reads may be a real document, so the rule it is held to is strict: **it prints
numbers and its own fixed words, never a word of the file**. No AWS call, nothing written.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.unit.test_make_test_files import page_texts, script  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "page_numbers.py"
WORD = re.compile(r"[A-Za-z]{2,}")


@pytest.fixture(scope="module")
def numbers() -> ModuleType:
    spec = importlib.util.spec_from_file_location("page_numbers", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["page_numbers"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mixed(script: ModuleType, tmp_path: Path) -> Path:  # noqa: F811
    """09's kind: a typed page, a typed page with a picture over two fifths of it, and a
    picture of a whole page with one typed line."""
    path = tmp_path / "made-up-name-that-must-not-be-printed.pdf"
    path.write_bytes(script.mixed("Package N", "Ray Testperson", "TEST-N", "run-n"))
    return path


def test_it_says_what_the_pipeline_does_with_each_page_and_sizes_each_picture(
    numbers: ModuleType, mixed: Path
) -> None:
    lines = numbers.report(mixed, 0.90)
    assert lines[0] == "3 pages. Quality threshold 0.9."
    said = "\n".join(lines)
    first, second, third = said.split("\nPage ")[1:]
    # A typed page: its text layer, and no picture.
    assert first.startswith("1: 8.50 x 11.00 in; text layer ")
    assert "pictures cover 0.0%" in first and "today read from the text layer" in first
    assert first.rstrip().endswith("no picture")
    # A picture over two fifths of a typed page: OCR, and the picture with its size.
    assert "today read by OCR (pictures over too much of the page" in second
    assert "picture 1: 8.50 x 4.40 in, 40.0% of the page, its top 52% down the page" in second
    assert "1700 x 880 px" in second
    # A picture of the whole page.
    assert "picture 1: 8.50 x 11.00 in, 100.0% of the page" in third


def test_it_counts_how_often_the_text_goes_back_up_the_page(
    numbers: ModuleType,
    mixed: Path,
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A page typed from top to bottom: never. A form whose filled values were drawn
    after it (file 38): for the first value, and for each drawn higher than the last."""
    typed = "\n".join(numbers.report(mixed, 0.90)).split("\nPage ")[1]
    assert "the order of its text goes back up the page 0 times, in " in typed
    path = tmp_path / "filled.pdf"
    path.write_bytes(script.filled_apart_files()[script.FILLED_APART_NAME])
    pages = "\n".join(numbers.report(path, 0.90)).split("\nPage ")[1:]
    counts = [int(page.split("goes back up the page ")[1].split(" times")[0]) for page in pages]
    assert len(counts) == 2 and all(count >= 4 for count in counts)


def test_the_threshold_moves_the_line(numbers: ModuleType, mixed: Path) -> None:
    low = "\n".join(numbers.report(mixed, 0.50))
    # Page 2 scores about 0.58: above a threshold of 0.50 it stays with its text layer.
    assert low.split("\nPage ")[2].count("today read from the text layer") == 1


def test_it_prints_numbers_and_its_own_words_and_never_a_word_of_the_file(
    numbers: ModuleType, mixed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every word it prints is a word of its own source. Nothing of the file's text, and
    not the file's name."""
    argv = sys.argv
    sys.argv = ["page_numbers.py", str(mixed)]
    try:
        assert numbers.main() == 0
    finally:
        sys.argv = argv
    printed = capsys.readouterr().out
    assert printed.count("\nPage ") == 3
    own = set(WORD.findall(SCRIPT.read_text(encoding="utf-8")))
    assert set(WORD.findall(printed)) <= own
    # And what the pages say is not among them, whatever the script's own words are.
    on_the_pages = {word for text in page_texts(mixed.read_bytes()) for word in WORD.findall(text)}
    assert {"Testperson", "SYNTHETIC", "Borrower", "PAYSTUB"} <= on_the_pages
    for word in ("Testperson", "SYNTHETIC", "Borrower", "PAYSTUB", "made-up-name"):
        assert word not in printed


def test_it_calls_no_service_and_writes_nothing() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    for forbidden in ("boto3", "write_bytes", "write_text", "open(", "requests", "urllib"):
        assert forbidden not in source
