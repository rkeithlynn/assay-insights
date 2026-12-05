"""File 37 of `scripts/make_test_files.py` (owner, 2026-12-03): an audit trail written as a
history table, under an e-signature service's notice line.

Two real documents signed through such a service had their audit trail placed by rule and
read. This file is made up from the form alone, so that a trail of this form stays placed by
rule: a page titled as an audit trail; labelled lines for a campaign, a document ID and a
status; a table with a status, a date and time, an IP address, a location and the action
taken, the time on the line under its date. The service's signatures are pictures, so the
pages carry no stamp, and none is read.

What is asserted here is read from the file itself, as the command writes it and as the
pipeline's own code reads it. The rules place the pages, so that part is what dev will show
whatever a model says. Which events the trail's call returns is the model's answer: the
stand-in here reads every row, as a careful model would.

Every name, time, address and ID in the file is made up.
"""

from __future__ import annotations

import datetime as dt
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import split, stamps
from assay_workers.worker.pagetext import PageTexts
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import page_texts, script  # noqa: F401
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage3 import detail
from tests.unit.test_worker_stamps_step import processed, signer_rows, stamp_rows

RUN = "20261203-000000-abcdef"
EST = dt.timezone(dt.timedelta(hours=-5))
TIME = re.compile(r"^ ?(\d\d):(\d\d):(\d\d) (AM|PM) EST\b")


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:  # noqa: F811
    made: dict[str, bytes] = script.history_trail_files(RUN)
    assert tuple(made) == ("37-audit-trail-history.pdf",) == (script.HISTORY_TRAIL_NAME,)
    return made[script.HISTORY_TRAIL_NAME]


@pytest.fixture(scope="module")
def texts(body: bytes) -> list[str]:
    return page_texts(body)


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
    name = script.HISTORY_TRAIL_NAME
    plain = script.history_trail_files()[name]
    assert plain.startswith(b"%PDF-")
    assert script.history_trail_files()[name] == plain
    assert script.history_trail_files("run-a")[name] != plain
    assert script.history_trail_files("run-a")[name] != script.history_trail_files("run-b")[name]


def test_every_page_carries_the_notice_line_at_its_top_and_every_line_fits(
    script: ModuleType,  # noqa: F811
    texts: list[str],
) -> None:
    assert len(texts) == 3
    for text in texts:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        # The synthetic note, the run's line, then the service's notice: the top of the page.
        assert lines[0] == script.NOTE and lines[1] == f"Test run: {RUN}"
        assert lines[2] == script.HISTORY_NOTICE
    assert max(len(line) for page in script.history_trail_pages() for line in page) <= (
        script.TYPED_LINE_CHARS
    )


def test_the_rules_place_every_page_and_the_trail_is_an_audit_trail(texts: list[str]) -> None:
    """The notice line at the top of each page names no form, and the page titled as an audit
    trail is placed as one by rule: no model is asked where a page belongs."""
    with tempfile.TemporaryDirectory() as work:
        pages = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": t} for n, t in enumerate(texts, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            placed = split.by_rules(pages)
        finally:
            pages.close()
    assert {n: (p.form_type, p.method, p.starts) for n, p in placed.items()} == {
        1: ("loan_application", "rule", True),
        2: ("paystub", "rule", True),
        3: ("audit_trail", "rule", True),
    }
    assert split.title_line_of(split.heading_of(texts[2])) == ("audit_trail", "audit trail")


def test_the_trail_is_a_history_table_with_each_time_under_its_date(
    script: ModuleType,  # noqa: F811
    texts: list[str],
) -> None:
    lines = texts[2].splitlines()
    for label in ("Campaign: ", "Document ID: ", "Status: Completed"):
        assert any(line.startswith(label) for line in lines), label
    assert "Status Date/time IP address Location Action taken" in lines
    rows = [at for at, line in enumerate(lines) if f" {script.HISTORY_DAY}" in line]
    assert len(rows) == len(script.HISTORY_ROWS) == 10
    for at, (status, time, address, location, action, more) in zip(
        rows, script.HISTORY_ROWS, strict=True
    ):
        # The row's own line: the status, the date, then what the row has of the rest.
        assert lines[at].startswith(f"{status} {script.HISTORY_DAY}")
        assert address in lines[at] and location in lines[at] and lines[at].endswith(action)
        # The line under it: the time, with AM or PM and a zone, then the action's own
        # second line.
        assert TIME.match(lines[at + 1]) is not None and time in lines[at + 1]
        assert lines[at + 1].rstrip().endswith(more or time)
    said = " ".join(texts[2].split())
    for form in (
        "Sent for signature to Kai Testperson (kai@example.test)",
        "Agreed to a consent agreement by Kai Testperson",
        "Viewed by Kai Testperson",
        "Signed by Lia Testperson",
        "The document has been completed.",
        "Sent completed document to Kai Testperson and Lia Testperson",
    ):
        # Each action reads whole once the time between its two lines is taken out.
        assert form in re.sub(r" \d\d:\d\d:\d\d [AP]M EST", "", said), form


def test_no_page_carries_a_stamp_of_a_kind_that_is_read(texts: list[str]) -> None:
    """The service's signatures are pictures: the pages have no stamp text, and neither the
    notice line nor the table's times read as one."""
    found, over = stamps.read(enumerate(texts, 1))
    assert (found, over) == ([], 0)
    for number, text in enumerate(texts, 1):
        assert stamps.signature_stamps(number, text) == []
        assert stamps.envelope_stamps(number, text) == []


# --- What the pipeline makes of it ----------------------------------------------------------------


def instant(time: str) -> str:
    """A row's time as a careful model writes it: ISO 8601 with the zone's offset."""
    hour, minute, second = (int(part) for part in time[:8].split(":"))
    if time[9:11] == "PM" and hour != 12:
        hour += 12
    return dt.datetime(2026, 11, 20, hour, minute, second, tzinfo=EST).isoformat()


def reads_every_row(script: ModuleType) -> Any:  # noqa: F811
    """A careful model on the history table: the two people it was sent to as signers, each
    with the time of their own "Signed" row, and an event for every row. The location has no
    place in the tool, so it is in no answer."""
    names = ["Kai Testperson", "Lia Testperson"]

    def answer(call: Call) -> dict[str, Any]:
        text = "\n".join(call.pages.values())
        assert "AUDIT TRAIL" in text
        identifier = re.search(r"Document ID: ([0-9a-f-]{36})", text)
        events = []
        signed: dict[str, str] = {}
        for status, time, address, _location, action, more in script.HISTORY_ROWS:
            about = [n for n in names if n in f"{action} {more}"]
            if status == "Signed":
                signed[about[0]] = instant(time)
            events.append(
                {
                    "signer": names.index(about[0]) + 1 if len(about) == 1 else 0,
                    "event": " ".join(f"{action} {more}".split()),
                    "occurred_at": instant(time),
                    "ip_address": address,
                    "auth_method": "",
                }
            )
        return {
            "envelope_id": "" if identifier is None else identifier[1],
            "signers": [
                {"name": n, "email": f"{n.split()[0].lower()}@example.test", "signed_at": signed[n]}
                for n in names
            ],
            "events": events,
        }

    return answer


@requires_db
def test_the_pipeline_reads_two_signers_and_every_row_and_no_stamp(
    script: ModuleType,  # noqa: F811
    body: bytes,
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    models = reads_the_package(record_signing=reads_every_row(script))
    doc_id, _b, models = processed(w, tmp_path, engines, body, models=models)
    # Placed by rule: the model was asked about the trail and the two forms, never where a
    # page belongs.
    assert models.of("assign_pages_with_evidence") == []
    assert len(models.of("record_signing")) == 1
    split_event = detail(w, doc_id, "split")
    assert (split_event["parts"], split_event["pages_by_rule"]) == (3, 3)
    assert split_event["pages_by_model"] == 0

    assert signer_rows(w, doc_id) == [
        ("Kai Testperson", dt.datetime(2026, 11, 20, 14, 17, 5, tzinfo=dt.UTC), "audit_trail"),
        ("Lia Testperson", dt.datetime(2026, 11, 20, 19, 33, 48, tzinfo=dt.UTC), "audit_trail"),
    ]
    events = w.db.rows(
        "SELECT e.event, e.occurred_at, host(e.ip_address), s.name FROM assay.signing_events e "
        "LEFT JOIN assay.signers s ON s.id = e.signer_id WHERE e.document_id = %s "
        "ORDER BY e.occurred_at",
        doc_id,
    )
    assert len(events) == 10
    assert [row[3] for row in events] == [
        "Kai Testperson",
        "Lia Testperson",
        "Kai Testperson",
        "Kai Testperson",
        "Kai Testperson",
        "Lia Testperson",
        "Lia Testperson",
        "Lia Testperson",
        None,  # the document was completed: about no one signer
        None,  # the completed document was sent to both
    ]
    assert events[4][:3] == (
        "Signed by Kai Testperson",
        dt.datetime(2026, 11, 20, 14, 17, 5, tzinfo=dt.UTC),
        "198.51.100.7",
    )
    # The row with no IP address keeps its event and has none.
    assert events[8][:3] == (
        "The document has been completed.",
        dt.datetime(2026, 11, 20, 19, 33, 49, tzinfo=dt.UTC),
        None,
    )
    # A location has nowhere to be stored: no stored event holds one.
    assert not any("GA" in row[0] for row in events)

    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (2, 10)
    assert (result["audit_trail"], result["values_dropped"]) == (True, 0)
    assert (result["stamps"], result["envelope_stamps"]) == (0, 0)
    # Two signers who signed and no stamp anywhere: not even a note, since the pages carry
    # no stamp at all.
    assert result["signers_without_stamp"] == 0
    assert stamp_rows(w, doc_id) == []
    assert result["review"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
