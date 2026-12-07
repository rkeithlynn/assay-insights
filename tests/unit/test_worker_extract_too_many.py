"""A form that lists more values than one form keeps, and a value read beside an empty blank
(owner, 2026-12-06), through the extract step against a real PostgreSQL with a stand-in
model on made-up file 42 (one page, a general form).

- A list too long is asked once more with one sentence added after the framed block; an
  answer that fits then is kept.
- Too long twice: the form keeps no fields, under the note `too_many_values`, never
  `validation_failed`, and the document is not sent to review by it.
- A value of nothing but a blank's marks is a blank: left out and counted, never flagged. A
  word left beside the marks is stored without them, flagged `value_beside_a_blank`.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

from assay_workers.worker import extract
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_pipeline_step6 import World, review_reasons
from tests.unit.test_worker_positions_step import ASSIGN, RECORD, entry, general_pages, rows
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, engines, w  # noqa: F401
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db

TITLE = "ITEMIZED STATEMENT OF CHARGES"


def too_long(call: Call) -> dict[str, Any]:
    return {
        "fields": [
            entry("amount", f"Fee {n}", "25.00", "Appraisal fee: $25.00", 1) for n in range(61)
        ]
    }


def short(call: Call) -> dict[str, Any]:
    return {"fields": [entry("title", "Title", TITLE, TITLE, 1)]}


def run(
    body: bytes, world: World, path: Path, engs: list[Any], record: Any
) -> tuple[Any, FakeModels]:
    doc_id, b, job = start(world, body)
    models = FakeModels(answers={ASSIGN: general_pages, RECORD: record})
    deps = deps_for(world, job, b.tenant_id, path, engs, models=models)
    assert worker_run.run(job, deps) == "continue"
    return doc_id, models


def statement(script: ModuleType, run_id: str) -> bytes:  # noqa: F811
    body: bytes = script.long_statement_files(run_id)[script.LONG_STATEMENT_NAME]
    return body


def test_a_list_too_long_is_asked_again_with_the_sentence_and_the_fitting_answer_kept(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, models = run(statement(script, "retry"), w, tmp_path, engines, [too_long, short])
    asked = [call for call in models.calls if call.tool.name == RECORD]
    assert len(asked) == 2
    assert extract.TOO_MANY_RETRY not in asked[0].text
    assert asked[1].text == f"{asked[0].text}\n\n{extract.TOO_MANY_RETRY}"
    assert set(rows(w, doc_id)) == {"title: Title"}
    event = detail(w, doc_id, "extract")
    assert event["forms_too_many_values"] == 0
    assert event["answers_refused"] == {"list_too_long": 1}
    assert "too_many_values" not in event["notes"]


def test_too_long_twice_keeps_no_fields_under_its_note_and_never_validation_failed(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, _ = run(statement(script, "twice"), w, tmp_path, engines, [too_long, too_long])
    assert rows(w, doc_id) == {}
    event = detail(w, doc_id, "extract")
    assert event["forms_too_many_values"] == 1
    assert "too_many_values" in event["notes"]
    assert "validation_failed" not in event["review"]
    assert "validation_failed" not in review_reasons(w, doc_id)
    assert "empty_form" not in event["notes"]


def test_blank_marks_a_blank_is_left_out_and_a_word_beside_one_is_flagged(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    def record(call: Call) -> dict[str, Any]:
        return {
            "fields": [
                entry("title", "Title", TITLE, TITLE, 1),
                # A word followed by a blank's marks: the word is on the page.
                entry("party", "Prepared for", "Ivo ______", "Prepared for: Ivo Testperson", 1),
                # Nothing but marks: a blank.
                entry("party", "Witness", "__________", "Prepared by", 1),
            ]
        }

    doc_id, _ = run(statement(script, "blank"), w, tmp_path, engines, record)
    found = rows(w, doc_id)
    assert set(found) == {"title: Title", "party: Prepared for"}
    stored = w.db.row(
        "SELECT value FROM assay.extracted_fields WHERE document_id = %s AND field = %s",
        doc_id,
        "party: Prepared for",
    )
    assert stored == ("Ivo",)
    event = detail(w, doc_id, "extract")
    assert event["fields_blank"] == 1
    assert event["fields_beside_a_blank"] == 1
    assert "value_beside_a_blank" in event["review"]
    assert "value_beside_a_blank" in review_reasons(w, doc_id)
