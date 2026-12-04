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


def page_of(lines: list[str], number: int) -> str:
    return "\n".join(lines).split("\nPage ")[number]


def test_the_readout_says_for_each_page_whether_it_would_be_changed_and_how_much(
    numbers: ModuleType,
    mixed: Path,
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """Owner, 2026-12-04: "Add a readout to the page-numbers script, numbers only: for each
    page, whether it would be changed, how many words would move, and the legible share of
    the text before and after, which must not fall." That readout, on made-up files."""
    typed = page_of(numbers.report(mixed, 0.90), 1)
    assert (
        "of its lines that go back up the page: 0 begin a column of text, 0 go back up a "
        "little and stay as drawn, 0 are drawn out of place"
    ) in typed
    assert "pieces of its text drawn out of place: 0" in typed
    assert "a rule places it as an e-signature audit trail: no" in typed
    assert "its text would be changed: no; 0 of " in typed
    assert "FALLS" not in typed
    # File 38: both pages would be changed, and each says how many of its words would move.
    path = tmp_path / "filled.pdf"
    path.write_bytes(script.filled_apart_files()[script.FILLED_APART_NAME])
    first, second = "\n".join(numbers.report(path, 0.90)).split("\nPage ")[1:]
    for page, steps, late, moving, words in ((first, 8, 15, 30, 104), (second, 5, 13, 15, 110)):
        assert f"goes back up the page {steps} times" in page
        assert f"pieces of its text drawn out of place: {late}" in page
        assert "a rule places it as an e-signature audit trail: no" in page
        assert f"its text would be changed: yes; {moving} of {words} words would move" in page
        assert "legible share of its text: before 1.0000, after 1.0000" in page
        assert "FALLS" not in page


def test_the_readout_keeps_an_audit_trail_as_drawn(
    numbers: ModuleType,
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A page a rule places as an audit trail is said to be one, and would not be changed,
    whatever pieces of it were drawn out of place. A filled form beside it would be."""
    from tests.unit import placed_pages as pp

    path = tmp_path / "made-up.pdf"
    path.write_bytes(
        pp.document(
            script,
            [pp.form_page(), pp.history_trail_page(notice_last=True), pp.history_second_page()],
        )
    )
    form, trail, second = "\n".join(numbers.report(path, 0.90)).split("\nPage ")[1:]
    assert "its text would be changed: yes; 10 of 41 words would move" in form
    assert "pieces of its text drawn out of place: 1" in trail
    assert "a rule places it as an e-signature audit trail: yes" in trail
    assert (
        "its text would be changed: no, an audit trail keeps the order it was drawn in; "
        "0 of 103 words would move"
    ) in trail
    # The trail's second page has no title: no rule places it. Its rows go back up the
    # page four times, each a little, and nothing of it is out of place.
    assert "goes back up the page 4 times" in second
    assert "0 begin a column of text, 4 go back up a little and stay as drawn, 0 are" in second
    assert "pieces of its text drawn out of place: 0" in second
    assert "a rule places it as an e-signature audit trail: no" in second
    assert "its text would be changed: no; 0 of 55 words would move" in second


def test_the_readout_says_falls_if_the_legible_share_falls(
    numbers: ModuleType,
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It cannot fall: the text made has the same words, every one. The line is there so
    that it would be seen if it ever did. Here the measure is replaced by one that falls
    for any text whose order changed."""
    from tests.unit import placed_pages as pp

    body = script.filled_apart_files()[script.FILLED_APART_NAME]
    path = tmp_path / "filled.pdf"
    path.write_bytes(body)
    assert "FALLS" not in "\n".join(numbers.report(path, 0.90))
    as_drawn = {page.drawn for page in pp.seen(body)}
    real = numbers.quality.legibility

    def falls(text: str) -> tuple[int, float]:
        chars, share = real(text)
        return chars, share if text in as_drawn else share - 0.2

    monkeypatch.setattr(numbers.quality, "legibility", falls)
    lines = numbers.report(path, 0.90)
    wanted = "  legible share of its text: before 1.0000, after 0.8000"
    assert lines.count(wanted) == 2
    assert lines.count("  FALLS: the legible share after is below the share before") == 2


def test_the_readout_is_made_by_the_pipelines_own_functions(
    numbers: ModuleType,
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The script decides nothing itself: the sandbox job's reader finds the moves, the
    worker's function applies them, the worker's function (the split step's rules) says
    which pages keep their drawn order, and the quality score's own measure says how well a
    text reads. Each is called here, and the script's source has no rule of its own."""
    import assay_workers.sandbox.jobs as jobs
    import assay_workers.worker.placed as placed
    import assay_workers.worker.quality as quality

    assert numbers.jobs is jobs and numbers.placed is placed and numbers.quality is quality
    called: list[str] = []
    for module, name in (
        (jobs, "_read_layer"),
        (placed, "applied"),
        (placed, "kept_as_drawn"),
        (placed, "audit_trails"),
        (quality, "legibility"),
    ):
        real = getattr(module, name)

        def spy(*args: object, _real: object = real, _name: str = name, **more: object) -> object:
            called.append(_name)
            return _real(*args, **more)  # type: ignore[operator]

        monkeypatch.setattr(module, name, spy)
    path = tmp_path / "filled.pdf"
    path.write_bytes(script.filled_apart_files()[script.FILLED_APART_NAME])
    numbers.report(path, 0.90)
    assert {"_read_layer", "applied", "kept_as_drawn", "audit_trails", "legibility"} <= set(called)
    assert called.count("_read_layer") == 2 == called.count("applied")
    source = SCRIPT.read_text(encoding="utf-8")
    for own_rule in ("NEAR_ROWS", "COLUMN_LINES", "by_rules", "re.compile", "sorted("):
        assert own_rule not in source
    # Its count of steps back up the page is the pipeline's too.
    words = [[500, 2000, 300, 100, "a"], [500, 1000, 300, 100, "b"]]
    assert numbers.back_up(words) == 1 == jobs.steps_back_up(words)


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
