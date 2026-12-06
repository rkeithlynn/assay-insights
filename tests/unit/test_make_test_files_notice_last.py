"""Test file 41 (owner, 2026-12-04): five one-page forms, each under a title of its own, and
on every page the same one-line notice, **drawn last in the page's content and positioned at
the very top of the page**.

A partner's document of this kind used to split a one-page payment table and an unrelated
one-page receipt into two parts; since a page's late pieces are put where they are printed
they have been one part. On that document the notice is likely the first line of every page
once it is placed.

What is held here is what code decides, with no model:

- as drawn the notice is each page's last line; as written it is each page's first line, and
  the rest of the page is byte for byte as drawn;
- no split rule places any page, either way: all five go to the model;
- **what the split makes of the pages depends only on the line a model quotes as each page's
  title**: the page's own title gives five parts either way; the page's first line gives five
  parts as drawn and one part as written; the notice, or nothing, gives one part either way.

Whether the deployed model quotes the first line is not held here: no test calls a model.
Every name, number, date and identifier is made up.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_schemas.signing import ENVELOPE
from assay_workers.worker import split, stamps
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_page_numbers import numbers  # noqa: F401

RUN = "run-41"
TITLES = [
    "AUTOMATIC PAYMENT AUTHORIZATION",
    "INSURANCE ACKNOWLEDGMENT",
    "PAYMENT SCHEDULE",
    "RECEIPT FOR ORIGINAL DOCUMENTS",
    "CONTACT INFORMATION UPDATE",
]


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.notice_last_files(RUN)
    assert tuple(made) == ("41-notice-drawn-last.pdf",) == (script.NOTICE_LAST_NAME,)
    return made[script.NOTICE_LAST_NAME]


@pytest.fixture(scope="module")
def pages(body: bytes) -> list[pp.Seen]:
    return pp.seen(body)


class Texts:
    """Page texts as the split's rules take them."""

    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def __len__(self) -> int:
        return len(self._texts)

    def page(self, number: int) -> Any:
        return type("Page", (), {"text": self._texts[number - 1]})()


def parts(texts: list[str], evidence: dict[int, str]) -> list[tuple[int, int]]:
    """The parts the split's own code makes of an answer that calls every page a general
    form and quotes `evidence` as each page's title."""
    shown = {n: text[: split.MODEL_PAGE_CHARS] for n, text in enumerate(texts, start=1)}
    before = {n: texts[n - 2][: split.MODEL_PAGE_CHARS] for n in shown if n > 1}
    given = {
        "pages": [
            {"page": n, "form_type": "general_form", "evidence": evidence[n], "confidence": 0.9}
            for n in shown
        ]
    }
    placed = split._check(shown, given, before)
    return [(p.start_page, p.end_page) for p in split.parts_of(placed, len(texts))]


def test_the_file_is_the_same_on_every_call_and_a_run_changes_it(
    script: ModuleType,  # noqa: F811
    body: bytes,
) -> None:
    assert script.notice_last_files(RUN)[script.NOTICE_LAST_NAME] == body
    plain = script.notice_last_files()[script.NOTICE_LAST_NAME]
    assert plain == script.notice_last_files()[script.NOTICE_LAST_NAME] != body
    assert body.startswith(b"%PDF-")
    assert script.notice_last_line(RUN).endswith(f", run {RUN}")


def test_five_one_page_forms_each_under_its_own_title_the_third_a_table(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    assert [pp.lines_of(page.drawn)[0] for page in pages] == TITLES
    for title in TITLES:
        assert split.written_as_a_title(title)
    # The third page is a table of twelve rows of six cells; the fourth is a receipt that
    # names another person and another company.
    table = pp.lines_of(pages[2].drawn)
    assert table[2] == "No. Due date Payment Principal Interest Balance"
    assert [len(line.split()) for line in table[3:15]] == [6] * 12
    receipt = pages[3].drawn
    assert "Sol Testperson" in receipt and "Example Title Services" in receipt
    assert "Rae Testperson" not in receipt and "Rae Testperson" in pages[1].drawn


def test_every_page_carries_the_same_notice_drawn_last_and_printed_at_the_top(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    notice = script.notice_last_line(RUN)
    assert not split.written_as_a_title(notice)  # too long for a title
    for page in pages:
        drawn = pp.lines_of(page.drawn)
        # Drawn last: PDFium gives it as the text's last line.
        assert drawn[-1] == notice and drawn.count(notice) == 1
        # Printed above everything else on the page.
        words = page.read.words
        size = len(notice.split())
        top_of_notice = max(word[1] + word[3] for word in words[-size:])
        assert top_of_notice < min(word[1] for word in words[:-size])


def test_as_written_the_notice_is_each_pages_first_line_and_the_rest_is_as_drawn(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    notice = script.notice_last_line(RUN)
    for page in pages:
        assert page.changed and page.moved == len(notice.split())
        drawn, written = pp.lines_of(page.drawn), pp.lines_of(page.text)
        assert written[0] == notice
        assert written[1:] == drawn[:-1]
        # The page's own text is byte for byte what was drawn.
        assert (
            page.text.split("\n", 1)[1].rstrip() == page.drawn[: page.drawn.rindex(notice)].rstrip()
        )


def test_no_split_rule_places_any_page_and_nothing_on_it_reads_as_a_stamp(
    pages: list[pp.Seen],
) -> None:
    for texts in ([page.drawn for page in pages], [page.text for page in pages]):
        assert split.by_rules(Texts(texts)) == {}  # type: ignore[arg-type]
        found, over = stamps.read(enumerate(texts, start=1))
        assert (found, over) == ([], 0)


def test_what_the_split_makes_of_the_pages_depends_only_on_the_line_a_model_quotes(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
) -> None:
    """The merge rules are the same code on the same answer either way. A line that is also
    a line of the page before begins nothing (a running title, or a notice that repeats),
    so a page whose quoted line is the notice has no title of its own and goes on in the
    part before it."""
    notice = script.notice_last_line(RUN)
    drawn, written = [page.drawn for page in pages], [page.text for page in pages]
    every = range(1, len(pages) + 1)
    five = [(n, n) for n in every]
    one = [(1, 5)]

    own_title = dict(zip(every, TITLES, strict=True))
    assert parts(drawn, own_title) == five
    assert parts(written, own_title) == five

    def first_line(texts: list[str]) -> dict[int, str]:
        return {n: pp.lines_of(texts[n - 1])[0] for n in every}

    assert parts(drawn, first_line(drawn)) == five
    # As written, each page's first line is the notice: one part of five pages.
    assert parts(written, first_line(written)) == one

    for nothing_of_its_own in ({n: notice for n in every}, {n: "" for n in every}):
        assert parts(drawn, nothing_of_its_own) == one
        assert parts(written, nothing_of_its_own) == one


def test_the_model_is_shown_every_page_whole_either_way(pages: list[pp.Seen]) -> None:
    """Each page is under the 1,500 characters a model is shown of a page, so the notice is
    in what it is shown either way: last as drawn, first as written."""
    for page in pages:
        assert len(page.drawn) < split.MODEL_PAGE_CHARS and len(page.text) < split.MODEL_PAGE_CHARS


# --- The envelope stamp, and the readout ---------------------------------------------------------


def test_an_envelope_stamp_drawn_last_on_every_page_is_found_on_every_page(
    script: ModuleType,  # noqa: F811
) -> None:
    """Owner, 2026-12-04: whatever is done about a line that repeats from page to page, the
    envelope stamp a signing service draws last at the top of every page is still found on
    every page. As drawn it is each page's last line, outside the page's heading, and is
    not found; as written it is each page's first line."""
    body = pp.document(
        script, [pp.enveloped_form_page()] * 3, seed="an envelope stamp on every page"
    )
    pages = pp.seen(body)
    found, over = stamps.read(enumerate([page.text for page in pages], start=1))
    assert over == 0
    assert [(stamp.page, stamp.kind, stamp.envelope_id) for stamp in found] == [
        (1, ENVELOPE, pp.ENVELOPE_ID),
        (2, ENVELOPE, pp.ENVELOPE_ID),
        (3, ENVELOPE, pp.ENVELOPE_ID),
    ]
    for page in pages:
        assert pp.lines_of(page.text)[0] == pp.ENVELOPE_LINE
        assert pp.lines_of(page.drawn)[-1] == pp.ENVELOPE_LINE
    drawn, _ = stamps.read(enumerate([page.drawn for page in pages], start=1))
    assert drawn == []


def test_the_readout_says_what_the_split_is_shown_of_each_page_in_numbers(
    numbers: ModuleType,  # noqa: F811
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    path = tmp_path / "copy.pdf"
    path.write_bytes(script.notice_last_files()[script.NOTICE_LAST_NAME])
    out = "\n".join(numbers.report(path, numbers.DEFAULT_THRESHOLD))
    pages = out.split("\nPage ")[1:]
    assert len(pages) == 5
    for number, page in enumerate(pages, start=1):
        assert "the split: a rule places it: no; a model would be shown " in page
        # The notice is each page's first line as written: also a line of the page before
        # on every page but the first, and not written as a title.
        repeats = "no" if number == 1 else "yes"
        assert (
            f"its first line is also a line of the page before: {repeats}; that line is "
            "written as a title: no, 15 words, 96 characters"
        ) in page
        # A page's last line is its own, but for the signature line pages 1 and 2 share.
        same = "yes" if number == 2 else "no"
        assert f"its last line is also a line of the page before: {same}; " in page
        # The page's own title is the second line shown, and the split would count it.
        assert "lines shown that are written as a title: " in page
        assert "if a model quoted them: " in page and ", the first at line: 2" in page
    for said in ("SYNTHETIC", "Example", "PAYMENT", "Testperson", "RECEIPT", "Sign"):
        assert said not in out


def test_the_readout_says_when_a_repeated_first_line_is_itself_written_as_a_title(
    numbers: ModuleType,  # noqa: F811
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A repeated line that is short and written as a title is the kind a model may quote
    as a page's title. The split never counts it as one after the first page: it is also a
    line of the page before."""
    running = "Example Sign Envelope TEST-RL-9"
    pages = [
        pp.typed([running, title, "", "Borrower name: Rae Testperson", "Amount: $40.00"])
        for title in ("STORAGE AGREEMENT", "RECEIPT FOR DOCUMENTS", "CONTACT UPDATE")
    ]
    path = tmp_path / "copy.pdf"
    path.write_bytes(pp.document(script, pages, seed="a repeated title-shaped line"))
    out = "\n".join(numbers.report(path, numbers.DEFAULT_THRESHOLD))
    first, second, third = out.split("\nPage ")[1:]
    shape = "that line is written as a title: yes, 4 words, 31 characters"
    assert f"its first line is also a line of the page before: no; {shape}" in first
    for page in (second, third):
        assert f"its first line is also a line of the page before: yes; {shape}" in page
    # On the first page the repeated line is the first the split would count; on the others
    # it is not counted, and the page's own title is line 2.
    assert ", the first at line: 1" in first
    assert ", the first at line: 2" in second and ", the first at line: 2" in third


def test_the_readouts_answers_are_the_splits_own(
    numbers: ModuleType,  # noqa: F811
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The script decides nothing itself: which pages a rule places, what is written as a
    title and what the split would count as a page's own title are the worker's functions."""
    import assay_workers.worker.placed as placed

    called: list[str] = []
    for module, name in ((placed, "by_rule"), (split, "own_title"), (split, "written_as_a_title")):
        real = getattr(module, name)

        def spy(*args: object, _real: object = real, _name: str = name, **more: object) -> object:
            called.append(_name)
            return _real(*args, **more)  # type: ignore[operator]

        monkeypatch.setattr(module, name, spy)
    path = tmp_path / "copy.pdf"
    path.write_bytes(script.notice_last_files()[script.NOTICE_LAST_NAME])
    numbers.report(path, numbers.DEFAULT_THRESHOLD)
    assert {"by_rule", "own_title", "written_as_a_title"} <= set(called)
    assert called.count("by_rule") == 1
