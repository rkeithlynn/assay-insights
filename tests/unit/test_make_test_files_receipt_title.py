"""Test file 44 (owner, 2026-12-04): a made-up document of the kind a partner sends. Seven
pages under the same notice line, drawn last and printed at the top:

1 to 3. an agreement: a titled first page with numbered sections and filled values, a page
        that continues it, and its signature block;
4.      a titled table of twelve rows of amounts, which belongs to the agreement;
5.      **an unrelated receipt whose title is two words with only the first capitalised**, a
        line that holds only an identifier, then labelled identifiers;
6.      an audit trail, which a split rule places;
7.      a consent form whose first line is a person's name above its title.

As the owner's documents showed and as it was measured on this file on 2026-12-04 (30
answers), the model quotes the receipt's true title every time. Until the owner's decision of
that night the split did not count it, because a title had to have every word begin with a
capital, and the receipt began a part only when the page before it was of another type.
**Since then a short title in sentence case counts as a page's own title**
(`split.in_sentence_case`), and the receipt stands alone whatever the page before it is.

No test calls a model. Every name, number, date and identifier is made up.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import placed, split
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_page_numbers import numbers  # noqa: F401

RUN = "run-44"
G = "general_form"
LOAN = "loan_application"


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.receipt_title_files(RUN)
    assert tuple(made) == ("44-table-then-receipt.pdf",) == (script.RECEIPT_TITLE_NAME,)
    return made[script.RECEIPT_TITLE_NAME]


@pytest.fixture(scope="module")
def pages(body: bytes) -> list[pp.Seen]:
    return pp.seen(body)


@pytest.fixture(scope="module")
def written(pages: list[pp.Seen]) -> list[str]:
    """Each page's text as the pipeline writes it: placed, but for a page a rule places as
    an audit trail, which keeps the order it was drawn in."""
    total = len(pages)
    kept = placed.kept_as_drawn(
        total,
        lambda n: pages[n - 1].drawn,
        lambda n: pages[n - 1].text,
        [n for n, page in enumerate(pages, start=1) if page.read.moves],
    )
    return [page.drawn if n in kept else page.text for n, page in enumerate(pages, start=1)]


def parts(texts: list[str], answer: dict[int, tuple[str, str]]) -> list[tuple[int, int]]:
    """The parts the split's own code makes of the pages: the rules first, then an answer
    that gives each other page a type and a quoted title."""
    total = len(texts)
    by_rule = placed.by_rule(total, lambda n: texts[n - 1])
    left = [n for n in range(1, total + 1) if n not in by_rule]
    assert sorted(left) == sorted(answer)
    shown = {n: texts[n - 1][: split.MODEL_PAGE_CHARS] for n in left}
    before = {n: texts[n - 2][: split.MODEL_PAGE_CHARS] for n in left if n > 1}
    given: dict[str, Any] = {
        "pages": [
            {"page": n, "form_type": answer[n][0], "evidence": answer[n][1], "confidence": 0.9}
            for n in left
        ]
    }
    placed_pages = dict(split.by_rules(placed._Texts(total, lambda n: texts[n - 1])))
    placed_pages.update(split._check(shown, given, before))
    return [(p.start_page, p.end_page) for p in split.parts_of(placed_pages, total)]


def test_the_file_is_the_same_on_every_call_and_a_run_changes_it(
    script: ModuleType,  # noqa: F811
    body: bytes,
) -> None:
    assert script.receipt_title_files(RUN)[script.RECEIPT_TITLE_NAME] == body
    plain = script.receipt_title_files()[script.RECEIPT_TITLE_NAME]
    assert plain == script.receipt_title_files()[script.RECEIPT_TITLE_NAME] != body
    assert body.startswith(b"%PDF-")
    assert script.receipt_title_notice(RUN).endswith(f", run {RUN}")


def test_seven_pages_of_the_kind_each_with_the_notice_drawn_last(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
    written: list[str],
) -> None:
    notice = script.receipt_title_notice(RUN)
    assert len(pages) == 7
    for number, page in enumerate(pages, start=1):
        # Drawn last on every page; written first on every page but the audit trail.
        assert pp.lines_of(page.drawn)[-1] == notice
        first = pp.lines_of(written[number - 1])[0]
        assert (first == notice) is (number != script.RECEIPT_TRAIL_PAGE)
    first_own = [pp.lines_of(page.drawn)[0] for page in pages]
    assert first_own[0] == script.RECEIPT_AGREEMENT_TITLE
    assert first_own[1].startswith("5. Late charge.")
    assert first_own[2].startswith("By signing below")
    assert first_own[3] == script.RECEIPT_TABLE_TITLE
    assert first_own[4] == script.RECEIPT_TITLE
    assert first_own[5].startswith("CERTIFICATE OF COMPLETION")
    assert first_own[6] == script.RECEIPT_SIGNER
    assert pp.lines_of(pages[6].drawn)[1] == script.RECEIPT_CONSENT_TITLE
    # The table: twelve rows of six cells. The receipt: its title, then only an identifier.
    table = pp.lines_of(pages[3].drawn)
    assert [len(line.split()) for line in table[3:15]] == [6] * 12
    receipt = pp.lines_of(pages[4].drawn)
    assert receipt[1] == script.RECEIPT_IDENTIFIER and len(receipt[1].split()) == 1
    # The receipt names another person and another company than the agreement.
    assert "Sol Testperson" in pages[4].drawn and "Sol Testperson" not in pages[0].drawn
    assert "Example Title Services" in pages[4].drawn
    assert "Example Title Services" not in pages[0].drawn


def test_a_rule_places_the_audit_trail_alone_and_the_model_is_shown_the_rest(
    script: ModuleType,  # noqa: F811
    pages: list[pp.Seen],
    written: list[str],
) -> None:
    drawn = [page.drawn for page in pages]
    assert placed.by_rule(len(drawn), lambda n: drawn[n - 1]) == {script.RECEIPT_TRAIL_PAGE}
    assert placed.by_rule(len(written), lambda n: written[n - 1]) == {script.RECEIPT_TRAIL_PAGE}
    # The audit trail keeps the order it was drawn in.
    assert written[script.RECEIPT_TRAIL_PAGE - 1] == pages[script.RECEIPT_TRAIL_PAGE - 1].drawn


def test_the_receipts_title_is_in_sentence_case_and_counts_as_the_pages_own_title(
    script: ModuleType,  # noqa: F811
    written: list[str],
) -> None:
    """The receipt's true title is two words with only the first capitalised: not written
    as a title by the older rule, which is as it was, and a title in sentence case. The
    identifier under it still counts too."""
    assert script.RECEIPT_TITLE == "Payment receipt"
    assert not split.written_as_a_title(script.RECEIPT_TITLE)
    assert split.in_sentence_case(script.RECEIPT_TITLE)
    assert split.written_as_a_title(script.RECEIPT_IDENTIFIER)
    assert split.written_as_a_title(script.RECEIPT_TABLE_TITLE)
    shown, before = written[4][: split.MODEL_PAGE_CHARS], written[3][: split.MODEL_PAGE_CHARS]
    assert split.own_title(shown, script.RECEIPT_TITLE, before) == "payment receipt"
    assert split.own_title(shown, script.RECEIPT_IDENTIFIER, before) is not None


@pytest.mark.parametrize(
    ("page_4", "agreement", "expected"),
    [
        # The three answers measured on 2026-12-04, each with the receipt's true title quoted.
        # The receipt stands alone in each.
        # The table under its own title, which that answer gives it: a part of its own.
        ((G, "Payment Schedule"), LOAN, [(1, 3), (4, 4), (5, 5), (6, 6), (7, 7)]),
        # The table as one more page of the agreement, which the model called an application
        # (made a general form by the evidence gate): the true parts.
        ((LOAN, ""), LOAN, [(1, 4), (5, 5), (6, 6), (7, 7)]),
        # Every page a general form and the table untitled: the true parts.
        ((G, ""), G, [(1, 4), (5, 5), (6, 6), (7, 7)]),
    ],
)
def test_the_parts_when_the_model_quotes_the_receipts_true_title(
    script: ModuleType,  # noqa: F811
    written: list[str],
    page_4: tuple[str, str],
    agreement: str,
    expected: list[tuple[int, int]],
) -> None:
    answer = {
        1: (agreement, script.RECEIPT_AGREEMENT_TITLE),
        2: (agreement, ""),
        3: (agreement, ""),
        4: page_4,
        5: (G, script.RECEIPT_TITLE),
        7: (G, script.RECEIPT_CONSENT_TITLE),
    }
    assert parts(written, answer) == expected


def test_the_receipt_also_stands_alone_if_the_model_quotes_the_identifier_line(
    script: ModuleType,  # noqa: F811
    written: list[str],
) -> None:
    answer = {
        1: (G, script.RECEIPT_AGREEMENT_TITLE),
        2: (G, ""),
        3: (G, ""),
        4: (G, script.RECEIPT_TABLE_TITLE),
        5: (G, script.RECEIPT_IDENTIFIER),
        7: (G, script.RECEIPT_CONSENT_TITLE),
    }
    assert parts(written, answer) == [(1, 3), (4, 4), (5, 5), (6, 6), (7, 7)]


def test_the_readout_counts_the_one_sentence_case_line_that_would_count(
    numbers: ModuleType,  # noqa: F811
    script: ModuleType,  # noqa: F811
    tmp_path: Any,
) -> None:
    """Numbers only: of the seven pages, the receipt's page alone has a line in sentence case
    that would count as its own title, and it is the second line shown."""
    path = tmp_path / "copy.pdf"
    path.write_bytes(script.receipt_title_files()[script.RECEIPT_TITLE_NAME])
    out = "\n".join(numbers.report(path, numbers.DEFAULT_THRESHOLD))
    pages = out.split("\nPage ")[1:]
    assert len(pages) == 7
    line = (
        "lines in sentence case the split would count as the page's own title "
        "if a model quoted them: "
    )
    for number, page in enumerate(pages, start=1):
        expected = "1, the first at line: 2" if number == 5 else "0, the first at line: none"
        assert line + expected in page, number
    assert script.RECEIPT_TITLE not in out and "Testperson" not in out
