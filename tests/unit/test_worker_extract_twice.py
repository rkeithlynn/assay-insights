"""A name given twice for a field a form has once (owner, 2026-12-01).

It used to refuse the whole answer: the model was asked once more, and then the form had no
fields and the document needed review. Now it is treated as two windows that disagree: the
same rule picks the value kept (the first read at or above the low-confidence threshold; if
none reaches it, the highest confidence), and the row carries "Read differently elsewhere"
when the values differ. A whole answer is refused only when it cannot be read at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from assay_schemas.extraction import FORMS, NOTE_CODES
from assay_workers.worker import extract
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import reads_the_package
from tests.unit.test_pipeline_step6 import World, doc
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    package,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

LOAN = FORMS["loan_application"]
TOOL = "record_loan_application"
QUOTE = "Borrower: Jane Testperson"


def name(value: str, confidence: float, quote: str = QUOTE) -> dict[str, Any]:
    return {
        "name": "applicant_name",
        "value": value,
        "page": 1,
        "confidence": confidence,
        "quote": quote,
    }


def rows(w: World, doc_id: Any) -> list[tuple[Any, ...]]:  # noqa: F811
    return w.db.rows(
        "SELECT field, value, confidence, grounded, parts_disagreed FROM assay.extracted_fields "
        "WHERE document_id = %s AND attempt = 1 AND field = 'applicant_name'",
        doc_id,
    )


def test_the_check_keeps_both_reads_and_refuses_only_what_cannot_be_read() -> None:
    given = {"fields": [name("Jane Testperson", 0.9), name("Someone Else", 0.9)]}
    for pages in ((1,), (1, 2)):
        checked = extract._check(LOAN, pages, given)
        assert [f.value for f in checked.fields] == ["Jane Testperson", "Someone Else"]
        assert checked.page_not_shown == 0
    # The tool's own class still refuses an answer that cannot be read.
    with pytest.raises(ValidationError):
        extract._check(LOAN, (1,), {"fields": [name("Jane Testperson", 7)]})


CASES = [
    # T1's own case: two different values, each at 0.9. The first read at or above the
    # threshold (0.7) wins, and the row is marked.
    ([("Jane Testperson", 0.9), ("Someone Else", 0.9)], "Jane Testperson", 0.9, True),
    # A doubtful first read does not beat a confident second one.
    ([("Someone Else", 0.4), ("Jane Testperson", 0.95)], "Jane Testperson", 0.95, True),
    # No read reaches the threshold: the highest confidence.
    ([("Someone Else", 0.3), ("Jane Testperson", 0.6)], "Jane Testperson", 0.6, True),
    # The same value twice (case and spacing ignored) agrees: no mark.
    ([("Jane Testperson", 0.9), ("JANE  TESTPERSON", 0.8)], "Jane Testperson", 0.9, False),
]


@requires_db
@pytest.mark.parametrize(("given", "kept", "confidence", "marked"), CASES)
def test_a_name_given_twice_is_two_reads_that_agree_or_disagree(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    given: list[tuple[str, float]],
    kept: str,
    confidence: float,
    marked: bool,
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    answer = {"fields": [name(value, sure) for value, sure in given]}
    models = reads_the_package(record_loan_application=lambda call: answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    # Asked once: the answer is usable, and nothing is `validation_failed`.
    assert len(models.of(TOOL)) == 1
    [row] = rows(w, doc_id)
    assert row[0] == "applicant_name" and row[1] == kept
    assert float(row[2]) == confidence and row[4] is marked
    result = detail(w, doc_id, "extract")
    assert result["model_retries"] == 0 and "validation_failed" not in result["review"]
    assert result["fields_disagreed"] == (1 if marked else 0)
    assert ("parts_disagreed" in result["notes"]) is marked
    assert "parts_disagreed" in NOTE_CODES and "parts_disagreed" not in result["review"]


@requires_db
def test_the_case_that_used_to_refuse_the_answer_now_keeps_one_row_and_is_no_reason_for_review(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """T1, as approved: asked once; one row with the first value, marked; a note and no
    reason for review; no retry. The kept value is on the page, so the document is Ready."""
    doc_id, b, job = start(w, pdf(package()))
    answer = {"fields": [name("Jane Testperson", 0.9), name("Someone Else", 0.9)]}
    models = reads_the_package(record_loan_application=lambda call: answer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert len(models.of(TOOL)) == 1
    assert [(r[1], r[3], r[4]) for r in rows(w, doc_id)] == [("Jane Testperson", True, True)]
    result = detail(w, doc_id, "extract")
    assert result["notes"] == ["parts_disagreed"]
    assert (result["review"], result["model_retries"]) == ([], 0)
    assert doc(w, doc_id)[0] == "ready"
