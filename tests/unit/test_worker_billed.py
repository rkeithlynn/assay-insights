"""The worker's own count of what it was billed (the catalog deploy; owner, 2026-12-04).

One line of numbers for each call the worker was billed for, written where the call's usage
row is written. A metric filter adds up `cost`; one alarm watches the sum over 24 hours.

- The line: `billed call`, a service, an operation, a step and a cost in US dollars as a JSON
  number in plain digits. No content, no tenant, no document.
- **The lines of a document add up to its usage rows**: one line a row, the same cost.
- A call whose row cannot be written is still counted, once.
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError

from assay_infra import pipeline as infra_pipeline
from assay_workers.worker import billed, logs
from assay_workers.worker import run as worker_run
from assay_workers.worker.logs import JsonFormatter, Number
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import FakeOcr, ocr_page
from tests.unit.stage3 import Call, loan_application, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import make, start, unique
from tests.unit.test_worker_stage3 import end_the_grant, package, pdf
from tests.unit.test_worker_step6 import deps_for

REPO_ROOT = Path(__file__).resolve().parents[2]
STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


def line_of(record: logging.LogRecord) -> str:
    return JsonFormatter().format(record)


def billed_lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == billed.BILLED_CALL]


# --- A number in a log line -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "digits"),
    [
        ("0.000001", "0.000001"),
        ("0.0015", "0.0015"),
        ("0.014283", "0.014283"),
        ("1E-7", "0.0000001"),
        ("0", "0"),
        ("12.5", "12.5"),
        ("3", "3"),
    ],
)
def test_a_number_is_written_in_plain_digits_never_with_an_exponent(
    value: str, digits: str
) -> None:
    """Python writes a small float as `1e-06`. A value a metric filter reads is written as
    its digits, and reads back as a JSON number."""
    record = logging.LogRecord("assay.worker", logging.INFO, "", 0, "billed call", None, None)
    record.cost = Number(Decimal(value))
    line = line_of(record)
    assert f'"cost": {digits}' in line and "e-" not in line.lower().split('"cost"')[1]
    read = json.loads(line)
    assert isinstance(read["cost"], (int, float)) and not isinstance(read["cost"], bool)
    assert Decimal(str(read["cost"])) == Decimal(value)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_a_number_that_is_not_one_is_never_logged(value: str) -> None:
    with pytest.raises(ValueError, match="finite"):
        Number(Decimal(value))


def test_every_other_line_is_written_as_it_was() -> None:
    """The formatter treats nothing else differently: a cost given as text stays text."""
    record = logging.LogRecord("assay.worker", logging.ERROR, "", 0, "something", None, None)
    record.cost = "0.000001"
    record.pages = 3
    record.step = "text"
    read = json.loads(line_of(record))
    assert (read["cost"], read["pages"], read["step"]) == ("0.000001", 3, "text")
    assert (read["level"], read["message"]) == ("ERROR", "something")


def test_the_line_is_numbers_and_names_and_nothing_else(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="assay.worker"):
        billed.billed_call(
            service="bedrock", operation="Converse", step="extract", cost=Decimal("0.000123")
        )
    [record] = billed_lines(caplog)
    assert record.levelno == logging.INFO and record.name == "assay.worker"
    assert set(vars(record)) - STANDARD == {"service", "operation", "step", "cost"}
    read = json.loads(line_of(record))
    assert read["message"] == "billed call"
    assert set(read) == {
        "time",
        "level",
        "logger",
        "message",
        "service",
        "operation",
        "step",
        "cost",
    }
    assert (read["service"], read["operation"], read["step"]) == ("bedrock", "Converse", "extract")
    assert read["cost"] == 0.000123 and '"cost": 0.000123' in line_of(record)


def test_the_metric_filter_reads_this_line_and_this_number() -> None:
    """The filter in the Pulumi program matches the worker's message word for word, and
    takes the key the worker writes the cost under."""
    pattern = f'{{ $.message = "{billed.BILLED_CALL}" }}'
    assert pattern == infra_pipeline.BILLED_CALL_LINES
    assert infra_pipeline.BILLED_CALL_COST == "$.cost"
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logs.JsonFormatter())
    logger = logging.getLogger("assay.worker.test-billed")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        logger.info(billed.BILLED_CALL, extra={"cost": Number(Decimal("0.0015"))})
    finally:
        logger.removeHandler(handler)
    read = json.loads(stream.getvalue())
    assert read["message"] == "billed call" and read["cost"] == 0.0015


def test_the_line_is_written_where_each_usage_row_is_written_and_nowhere_else() -> None:
    """Read from the source: one call of `billed_call` beside each place a usage row is
    written (a model call, an embedding, a Textract page; the probe's three; and, since
    Head 42, a Textract page read for a draft package; since Head 43, a model call that
    read a draft package's values)."""
    worker = REPO_ROOT / "workers" / "assay_workers" / "worker"
    counts = {
        path.name: path.read_text(encoding="utf-8").count("billed_call(")
        for path in sorted(worker.glob("*.py"))
        if "billed_call(" in path.read_text(encoding="utf-8")
    }
    assert counts == {
        "ask.py": 1,
        "billed.py": 1,
        "embed.py": 1,
        "package_extract.py": 1,
        "package_read.py": 1,
        "probe.py": 3,
        "text.py": 1,
    }


# --- Through the steps ----------------------------------------------------------------------------


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def usage(w: World, doc_id: uuid.UUID) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT service, operation, COALESCE(step, 'text'), cost FROM assay.ai_usage "
        "WHERE document_id = %s",
        doc_id,
    )


@requires_db
def test_a_documents_lines_add_up_to_its_usage_rows(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """A mixed document: Textract reads two pages, the model is asked, every chunk is
    embedded. One line for each usage row, with the row's service, operation, step and cost;
    so the worker's total is what `ai_usage` says the document cost."""
    body = make.mixed("Package B", "Ray Testperson", "TEST-B", unique())
    doc_id, b, job = start(w, body)
    ocr = FakeOcr(default=lambda: ocr_page("PAYSTUB - Example Employer, Inc."))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=ocr, models=reads_the_package())
    with caplog.at_level(logging.INFO, logger="assay.worker"):
        assert worker_run.run(job, deps) == "continue"
    rows = usage(w, doc_id)
    lines = billed_lines(caplog)
    assert {r[0] for r in rows} == {"textract", "bedrock"} and len(rows) >= 4
    assert len(lines) == len(rows)
    said = sorted(
        (r.service, r.operation, r.step, r.cost.value)  # type: ignore[attr-defined]
        for r in lines
    )
    assert said == sorted((r[0], r[1], r[2], r[3]) for r in rows)
    assert sum(r.cost.value for r in lines) == sum(r[3] for r in rows)  # type: ignore[attr-defined]
    # Every kind of call is among them.
    assert {(r.service, r.operation) for r in lines} == {  # type: ignore[attr-defined]
        ("textract", "DetectDocumentText"),
        ("bedrock", "Converse"),
        ("bedrock", "InvokeModel"),
    }
    for record in lines:
        # No document, no tenant, nothing of a page.
        assert set(vars(record)) - STANDARD == {"service", "operation", "step", "cost"}
        assert str(doc_id) not in line_of(record) and "Testperson" not in line_of(record)


@requires_db
def test_a_call_whose_row_cannot_be_written_is_still_counted_once(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The grant ends while a model call is in flight: the database refuses its usage row,
    and the ERROR line stands in for it. The call was billed all the same, and the worker's
    own total has it: one line for every call that returned, recorded or not."""
    doc_id, b, job = start(w, pdf(package()))

    def ending(call: Call) -> dict[str, Any]:
        end_the_grant(w, doc_id)
        return loan_application(call)

    models = reads_the_package(record_loan_application=ending)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    with caplog.at_level(logging.INFO, logger="assay.worker"), pytest.raises(DBAPIError):
        worker_run.run(job, deps)
    lost = [r for r in caplog.records if r.getMessage() == "a billed call was not recorded"]
    assert lost
    rows = usage(w, doc_id)
    lines = billed_lines(caplog)
    assert len(lines) == len(rows) + len(lost) == len(models.calls)
    assert [r.step for r in lines].count("extract") == len(  # type: ignore[attr-defined]
        [r for r in lost if r.__dict__["step"] == "extract"]
    ) + len([r for r in rows if r[2] == "extract"])
