"""File 42 of `scripts/make_test_files.py` (owner, 2026-12-04): a long list.

One typed page, a general form: an itemized statement of 41 values (a title, three parties,
four dates, thirty fee lines each on a line of its own, a total and two numbers). On this
statement the model in use returned everything but the thirty fee lines in 9 answers of 10,
as one finished and accepted tool call, and nothing noted the lines left out; Claude Haiku
5.5 returned all 41 values in 10 of 10. The file is in the made-up set so that a model is
compared on it.

What is asserted here is read from the file itself, as the command writes it and as the
pipeline's own code reads it. How many of the 41 values a form's call returns is the model's
answer: the two stand-ins here are a careful model, and one that leaves the fee lines out as
the model in use did. **The second test states a known gap, not a wish:** every field is
optional, so nothing notes the lines left out and the document ends Ready.

Every name, date, amount and number in the file is made up.
"""

from __future__ import annotations

import re
import tempfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import split, stamps
from assay_workers.worker.pagetext import PageTexts
from tests.unit import placed_pages as pp
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import marker_of, page_texts, script, title_of  # noqa: F401
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import unique
from tests.unit.test_worker_stage3 import detail, field_rows, parts
from tests.unit.test_worker_stamps_step import processed

RUN = "20261204-000000-abcdef"
FEE_LINE = re.compile(r"^(?P<label>[A-Z][A-Za-z ]+ fee): \$(?P<amount>\d+\.\d{2})$")


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.long_statement_files(RUN)
    assert tuple(made) == ("42-long-statement.pdf",) == (script.LONG_STATEMENT_NAME,)
    return made[script.LONG_STATEMENT_NAME]


@pytest.fixture(scope="module")
def text(body: bytes) -> str:
    [page] = page_texts(body)
    return page


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    found: list[Any] = []
    yield found
    for engine in found:
        engine.dispose()


# --- The file itself ------------------------------------------------------------------------------


def test_the_file_is_the_same_bytes_without_a_run_and_new_bytes_with_one(
    script: ModuleType,  # noqa: F811
) -> None:
    name = script.LONG_STATEMENT_NAME
    plain = script.long_statement_files()[name]
    assert plain.startswith(b"%PDF-")
    assert script.long_statement_files()[name] == plain
    assert script.long_statement_files("run-a")[name] != plain
    assert script.long_statement_files("run-a")[name] != script.long_statement_files("run-b")[name]


def test_the_page_prints_41_values_and_each_fee_on_a_line_of_its_own(
    script: ModuleType,  # noqa: F811
    text: str,
) -> None:
    # PDFium gives no line for a blank line.
    lines = [line.strip() for line in text.splitlines()]
    assert lines[0] == script.NOTE and lines[1] == f"Test run: {RUN}"
    assert lines[2] == script.STATEMENT_TITLE and "" not in lines
    assert len(lines) == 42  # the page's 44 lines and the run's, less three blank ones
    printed = script.long_statement_values()
    assert {kind: len(values) for kind, values in printed.items()} == {
        "title": 1,
        "party": 3,
        "date": 4,
        "fee": 30,
        "total": 1,
        "reference_number": 2,
    }
    assert sum(len(values) for values in printed.values()) == 41
    # Every value is on the page as PDFium reads it.
    for kind, values in printed.items():
        for value in values:
            assert value in text, (kind, value)
    # Thirty fee lines, each the whole of its own line, in the order the script gives them.
    fees = [FEE_LINE.match(line) for line in lines]
    found = [(m["label"], m["amount"]) for m in fees if m is not None]
    assert found == [(f"{name} fee", f"{amount}.00") for name, amount in script.statement_fees()]
    assert len(found) == 30
    # No two amounts are the same, and none is the total: each can be told apart in an answer.
    amounts = [amount for _label, amount in found]
    assert len(set(amounts)) == 30
    [total] = printed["total"]
    assert total == f"{sum(amount for _n, amount in script.statement_fees())}.00" == "3795.00"
    assert total not in amounts and f"Total due: ${total}" in lines
    # The head's labelled lines, each whole.
    for line in (
        "Statement number: TEST-LONG-0440",
        "Prepared by: Example Closing Services, LLC",
        "Prepared for: Ivo Testperson",
        "Property owner: Jo Testperson",
        "Statement date: 2026-10-12",
        "Due date: 2026-11-11",
        "Period from 2026-09-01 to 2026-09-30",
        "Reference: TEST-LONG-REF-88",
    ):
        assert line in lines, line
    # It fits a typed page, as the hundred-page file's pages do.
    page = script.long_statement_page()
    assert len(page) == script.TYPED_PAGE_LINES == 44
    assert max(len(line) for line in page) <= script.TYPED_LINE_CHARS


def test_no_rule_places_the_page_and_nothing_on_it_is_a_stamp(text: str) -> None:
    """A general form by the model: no title any rule knows, no page marker, and none of its
    fee lines ("Title search fee", "Notary fee") reads as a form's title."""
    assert title_of(text) is None and marker_of(text) is None
    with tempfile.TemporaryDirectory() as work:
        pages = PageTexts.from_pages(
            [{"page": 1, "source": "native", "text": text}], Path(work) / "pages.jsonl"
        )
        try:
            placed = split.by_rules(pages)
        finally:
            pages.close()
    assert placed == {}
    assert split.title_line_of(split.heading_of(text)) is None
    assert stamps.read([(1, text)]) == ([], 0)


def test_the_page_has_a_text_layer_and_no_piece_drawn_out_of_place(body: bytes) -> None:
    """One page from the text layer, as drawn: nothing goes to Textract and nothing is moved."""
    [page] = pp.seen(body)
    assert not page.read.moves and page.read.late == 0 and page.text == page.drawn


# --- What the pipeline makes of it ----------------------------------------------------------------


def one(name: str, label: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "value": value,
        "page": page,
        "confidence": 0.99,
        "quote": quote,
    }


def reads_the_statement(*, fee_lines: bool) -> Any:
    """A model on the statement: every value of its head and its total, each quoted from its
    own line; and the thirty fee lines, or none of them."""

    def answer(call: Call) -> dict[str, Any]:
        fields: list[dict[str, Any]] = []
        for page, text in call.pages.items():
            for line in (line.strip() for line in text.splitlines()):
                if line == "ITEMIZED STATEMENT OF CHARGES":
                    fields.append(one("title", "Title", line, page, line))
                elif line.startswith(("Statement number: ", "Reference: ")):
                    label, value = line.split(": ", 1)
                    fields.append(one("reference_number", label, value, page, line))
                elif line.startswith(("Prepared by: ", "Prepared for: ", "Property owner: ")):
                    label, value = line.split(": ", 1)
                    fields.append(one("party", label, value, page, line))
                elif line.startswith(("Statement date: ", "Due date: ")):
                    label, value = line.split(": ", 1)
                    fields.append(one("date", label, value, page, line))
                elif line.startswith("Period from "):
                    first, last = re.findall(r"\d{4}-\d{2}-\d{2}", line)
                    fields.append(one("date", "Period from", first, page, line))
                    fields.append(one("date", "Period to", last, page, line))
                elif line.startswith("Total due: $"):
                    fields.append(one("amount", "Total due", line.split("$", 1)[1], page, line))
                elif fee_lines and (fee := FEE_LINE.match(line)) is not None:
                    fields.append(one("amount", fee["label"], fee["amount"], page, line))
        return {"fields": fields}

    return answer


def stored(w: World, doc_id: Any) -> list[tuple[str, str, bool, bool]]:
    """Each stored field: its name with the page's own label, its value, whether it is
    grounded, whether it is masked."""
    return [(r[1], r[2], r[4], r[5]) for r in field_rows(w, doc_id)]


def kind(row: tuple[str, str, bool, bool]) -> str:
    return row[0].split(": ", 1)[0]


HEAD = [
    ("date: Due date", "2026-11-11", True, False),
    ("date: Period from", "2026-09-01", True, False),
    ("date: Period to", "2026-09-30", True, False),
    ("date: Statement date", "2026-10-12", True, False),
    ("party: Prepared by", "Example Closing Services, LLC", True, False),
    ("party: Prepared for", "Ivo Testperson", True, False),
    ("party: Property owner", "Jo Testperson", True, False),
    # A general form's reference number is sensitive: the row holds its last four characters.
    ("reference_number: Reference", "EF88", True, True),
    ("reference_number: Statement number", "0440", True, True),
    ("title: Title", "ITEMIZED STATEMENT OF CHARGES", True, False),
]
TOTAL = ("amount: Total due", "3795.00", True, False)


def a_new_copy(script: ModuleType) -> bytes:  # noqa: F811
    """The file under a run of its own: the same PDF twice in one tenant is a duplicate."""
    made: dict[str, bytes] = script.long_statement_files(unique())
    return made[script.LONG_STATEMENT_NAME]


@requires_db
def test_a_careful_model_gives_41_fields_and_the_document_is_ready(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    models = FakeModels(answers={"record_general_form": reads_the_statement(fee_lines=True)})
    doc_id, _b, models = processed(w, tmp_path, engines, a_new_copy(script), models=models)
    # One page, placed by the model as a general form; one call reads it.
    assert [p[1:5] for p in parts(w, doc_id)] == [(1, 1, "general_form", "model")]
    assert len(models.of("assign_pages_with_evidence")) == 1
    assert len(models.of("record_general_form")) == 1 and models.of("record_signing") == []
    text_event = detail(w, doc_id, "text")
    assert (text_event["pages"], text_event["pages_native"], text_event["pages_ocr"]) == (1, 1, 0)

    rows = stored(w, doc_id)
    assert len(rows) == 41
    assert Counter(kind(row) for row in rows) == {
        "amount": 31,
        "date": 4,
        "party": 3,
        "reference_number": 2,
        "title": 1,
    }
    assert [row for row in rows if kind(row) != "amount"] == HEAD
    # Every fee under its own label, with the decimals the page shows, grounded and whole;
    # and the total.
    assert sorted(row for row in rows if kind(row) == "amount") == sorted(
        [
            (f"amount: {name} fee", f"{amount}.00", True, False)
            for name, amount in script.statement_fees()
        ]
        + [TOTAL]
    )
    result = detail(w, doc_id, "extract")
    assert (result["fields"], result["fields_flagged"], result["model_calls"]) == (41, 0, 1)
    assert result["review"] == [] and result["notes"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


@requires_db
def test_a_model_that_leaves_out_the_fee_lines_is_not_noticed_and_the_document_is_ready(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """The known gap, as measured on 2026-12-04 (the model in use, 9 answers of 10): eleven of
    the 41 values, in one finished tool call the step's check accepts. Every field is
    optional, so there is no note, no reason for review and no count of what is missing."""
    models = FakeModels(answers={"record_general_form": reads_the_statement(fee_lines=False)})
    doc_id, _b, models = processed(w, tmp_path, engines, a_new_copy(script), models=models)
    assert len(models.of("record_general_form")) == 1  # not asked again
    rows = stored(w, doc_id)
    assert len(rows) == 11
    assert [row for row in rows if kind(row) != "amount"] == HEAD
    assert [row for row in rows if kind(row) == "amount"] == [TOTAL]
    result = detail(w, doc_id, "extract")
    assert (result["fields"], result["fields_flagged"], result["model_calls"]) == (11, 0, 1)
    assert result["review"] == [] and result["notes"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
