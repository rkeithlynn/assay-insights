"""A long form read in several windows (owner, 2026-12-01).

Seen on the 100-page test file: its title cited page 99 at 100%, because every page's footer
repeats the agreement's name and the higher confidence won; and the step said "low
confidence" though no row was under the threshold, because a disagreement between windows
was recorded as one.

The rule now:

- For a field a form has once, the first window whose confidence is at or above the
  low-confidence threshold wins. If no window reaches the threshold, the highest confidence
  wins. So a doubtful early read does not beat a confident later one.
- Whether two values are the same is decided as a repeatable field's values are: case and
  spacing ignored. Windows that give the same value agree, and no note is raised.
- A note is raised only when the values differ, on that field's own row
  (`parts_disagreed`), and it is a note, not a reason for review.
- The low-confidence note is raised only for a field under the threshold.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import FORMS, NOTE_CODES
from assay_workers.worker import ask, extract
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    fields_object,
    note,
    parts,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for


def found(name: str, value: str, confidence: float, page: int = 1) -> extract.Found:
    return extract.Found(
        name=name,
        label=None,
        value=value,
        page=page,
        confidence=confidence,
        quote="q",
        grounded=True,
        text_layer_match=None,
        sensitive=False,
    )


# --- The merge, by itself ------------------------------------------------------------------------

LOAN = FORMS["loan_application"]
GENERAL = FORMS["general_form"]
# The low-confidence threshold the fields are held to (`fieldConfidenceThreshold` in dev).
THRESHOLD = 0.7


def merge(spec: Any, windows: list[list[extract.Found]]) -> tuple[list[extract.Found], int]:
    return extract.merged(spec, windows, threshold=THRESHOLD)


def kept(fields: list[extract.Found]) -> list[tuple[str, int, float, bool]]:
    return [(f.value, f.page, f.confidence, f.disagreed) for f in fields]


def test_the_threshold_these_tests_use_is_the_one_the_step_is_given() -> None:
    from tests.unit.stage3 import EXTRACT

    assert EXTRACT.field_threshold == THRESHOLD


# Branch 1: a window reaches the threshold.


def test_the_first_window_at_or_above_the_threshold_wins_over_a_surer_later_one() -> None:
    """A title on page 1, and a footer that repeats part of it on a later page with a higher
    confidence: page 1's is kept. Exactly at the threshold counts as reaching it."""
    for first in (0.95, THRESHOLD):
        fields, disagreed = merge(
            LOAN,
            [
                [found("applicant_name", "Jane Testperson", first, page=1)],
                [found("applicant_name", "J. Testperson", 1.0, page=9)],
            ],
        )
        assert kept(fields) == [("Jane Testperson", 1, first, True)]
        assert disagreed == 1


def test_a_doubtful_early_read_does_not_beat_a_confident_later_one() -> None:
    """The first window is under the threshold, a later one reaches it: the later one wins,
    with its own page and confidence. The first to reach it, not the surest."""
    fields, disagreed = merge(
        LOAN,
        [
            [found("applicant_name", "J. Testpers", 0.4, page=1)],
            [found("applicant_name", "Jane Testperson", 0.8, page=5)],
            [found("applicant_name", "Jane Q. Testperson", 0.99, page=9)],
        ],
    )
    assert kept(fields) == [("Jane Testperson", 5, 0.8, True)]
    assert disagreed == 1


# Branch 2: no window reaches the threshold.


def test_when_no_window_reaches_the_threshold_the_highest_confidence_wins() -> None:
    fields, disagreed = merge(
        LOAN,
        [
            [found("applicant_name", "J. Testpers", 0.4, page=1)],
            [found("applicant_name", "Jane Testperson", 0.6, page=5)],
            [found("applicant_name", "Jane T.", 0.5, page=9)],
        ],
    )
    assert kept(fields) == [("Jane Testperson", 5, 0.6, True)]
    assert disagreed == 1


def test_of_equals_under_the_threshold_the_first_wins() -> None:
    fields, disagreed = merge(
        LOAN,
        [
            [found("applicant_name", "Jane Testperson", 0.5, page=1)],
            [found("applicant_name", "J. Testperson", 0.5, page=9)],
        ],
    )
    assert kept(fields) == [("Jane Testperson", 1, 0.5, True)]
    assert disagreed == 1


def test_just_under_the_threshold_does_not_reach_it() -> None:
    fields, _ = merge(
        LOAN,
        [
            [found("applicant_name", "J. Testperson", 0.69, page=1)],
            [found("applicant_name", "Jane Testperson", 0.7, page=9)],
        ],
    )
    assert kept(fields) == [("Jane Testperson", 9, 0.7, True)]


# Whether two values are the same.


def test_values_that_differ_only_in_case_and_spacing_agree_and_raise_no_note() -> None:
    """Decided the way a repeatable name's values are: case and spacing ignored. The first
    page is kept."""
    fields, disagreed = merge(
        GENERAL,
        [
            [found("title", "Master Services Agreement", 0.95, page=1)],
            [found("title", "MASTER  SERVICES AGREEMENT", 1.0, page=99)],
            [found("title", " master services agreement ", 0.99, page=100)],
        ],
    )
    assert kept(fields) == [("Master Services Agreement", 1, 0.95, False)]
    assert disagreed == 0


def test_the_same_value_under_the_threshold_first_and_over_it_later_is_no_disagreement() -> None:
    """The rule picks the read that reached the threshold; the values agree, so nothing is
    noted, and the row is not a low-confidence one."""
    fields, disagreed = merge(
        GENERAL,
        [
            [found("title", "Master Services Agreement", 0.5, page=1)],
            [found("title", "Master Services Agreement", 0.9, page=99)],
        ],
    )
    assert kept(fields) == [("Master Services Agreement", 99, 0.9, False)]
    assert disagreed == 0


def test_only_the_field_whose_values_differ_is_marked() -> None:
    fields, disagreed = merge(
        LOAN,
        [
            [found("applicant_name", "Jane Testperson", 0.9), found("loan_amount", "100.00", 0.9)],
            [found("applicant_name", "Jane Testperson", 0.6), found("loan_amount", "250.00", 0.99)],
            [found("loan_amount", "300.00", 0.99)],
        ],
    )
    assert {f.name: (f.value, f.disagreed) for f in fields} == {
        "applicant_name": ("Jane Testperson", False),
        "loan_amount": ("100.00", True),
    }
    # One field the windows disagreed on, however many windows disagreed about it.
    assert disagreed == 1


def test_a_repeatable_name_keeps_each_value_once_the_first_time_and_never_disagrees() -> None:
    fields, disagreed = merge(
        GENERAL,
        [
            [found("party", "Example Services, LLC", 0.8, page=1), found("party", "B Corp", 0.9)],
            [found("party", "example services, llc", 0.99, page=40)],
        ],
    )
    assert kept(fields) == [("B Corp", 1, 0.9, False), ("Example Services, LLC", 1, 0.8, False)]
    assert disagreed == 0


def test_one_window_is_never_a_disagreement() -> None:
    fields, disagreed = merge(LOAN, [[found("applicant_name", "Jane Testperson", 0.2)]])
    assert kept(fields) == [("Jane Testperson", 1, 0.2, False)]
    assert disagreed == 0


# --- Through the step ----------------------------------------------------------------------------

pytestmark_db = requires_db


def long_agreement() -> bytes:
    """Three pages of one general form. The agreement's name is the title of page 1, and
    every page's footer repeats it."""
    pages = []
    for number in (1, 2, 3):
        lines = [*note()]
        if number == 1:
            lines += ["Master Services Agreement - Package 900", "Agreement number: MSA-2026-0900"]
        lines += [
            f"Section {number}",
            *[f"Clause {number}.{n}: nothing to add here." for n in range(8)],
        ]
        lines += [f"Master Services Agreement - page {number}"]
        pages.append(lines)
    return pdf(pages)


def title(value: str, page: int, quote: str, confidence: float) -> dict[str, Any]:
    return {
        "name": "title",
        "label": "Form Title",
        "value": value,
        "page": page,
        "confidence": confidence,
        "quote": quote,
    }


def rows(w: World, doc_id: uuid.UUID) -> list[tuple[Any, ...]]:  # noqa: F811
    return w.db.rows(
        "SELECT field, value, page_no, confidence, parts_disagreed FROM assay.extracted_fields "
        "WHERE document_id = %s ORDER BY field",
        doc_id,
    )


@pytestmark_db
def test_windows_that_give_different_titles_keep_the_first_and_note_it_on_that_row(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ask, "MAX_CALL_CHARS", 900)
    doc_id, b, job = start(w, long_agreement())

    def general(call: Call) -> dict[str, Any]:
        if 1 in call.pages:
            return {
                "fields": [
                    title(
                        "Master Services Agreement - Package 900",
                        1,
                        "Master Services Agreement - Package 900",
                        0.95,
                    )
                ]
            }
        # A later window sees only the footer, and is surer of it.
        last = max(call.pages)
        return {
            "fields": [
                title(
                    "Master Services Agreement",
                    last,
                    f"Master Services Agreement - page {last}",
                    1.0,
                )
            ]
        }

    models = FakeModels(answers={"record_general_form": general})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert [p[1:4] for p in parts(w, doc_id)] == [(1, 3, "general_form")]
    assert len(models.of("record_general_form")) >= 2

    # The title is page 1's, at its own confidence, and the row is marked.
    assert rows(w, doc_id) == [
        ("title: Form Title", "Master Services Agreement - Package 900", 1, 0.95, True)
    ]
    result = detail(w, doc_id, "extract")
    assert (result["fields_disagreed"], result["fields_low_confidence"]) == (1, 0)
    # A note of its own, and not "low confidence": no field is under the threshold.
    assert (result["review"], result["notes"]) == ([], ["parts_disagreed"])
    assert "parts_disagreed" in NOTE_CODES
    [stored] = fields_object(w, b, doc_id)["parts"][0]["fields"]
    assert (stored["page"], stored["parts_disagreed"]) == (1, True)
    # A note is never a reason for review.
    assert doc(w, doc_id)[0] == "ready"
    assert review_reasons(w, doc_id) == []


@pytestmark_db
def test_windows_that_give_the_same_title_from_different_pages_raise_no_note(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ask, "MAX_CALL_CHARS", 900)
    doc_id, b, job = start(w, long_agreement())

    def general(call: Call) -> dict[str, Any]:
        page = min(call.pages)
        quote = "Master Services Agreement"
        return {
            "fields": [title("Master Services Agreement", page, quote, 1.0 if page > 1 else 0.9)]
        }

    models = FakeModels(answers={"record_general_form": general})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert len(models.of("record_general_form")) >= 2
    # The first page is kept, with its own confidence, and nothing is marked or noted.
    assert rows(w, doc_id) == [("title: Form Title", "Master Services Agreement", 1, 0.9, False)]
    result = detail(w, doc_id, "extract")
    assert (result["fields_disagreed"], result["notes"], result["review"]) == (0, [], [])


@pytestmark_db
def test_the_low_confidence_note_is_for_a_field_under_the_threshold_and_nothing_else(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both notes, each for its own field: one the windows disagreed on, one under the
    threshold. The step's notes and the rows' marks agree."""
    monkeypatch.setattr(ask, "MAX_CALL_CHARS", 900)
    doc_id, b, job = start(w, long_agreement())

    def general(call: Call) -> dict[str, Any]:
        if 1 in call.pages:
            return {
                "fields": [
                    title(
                        "Master Services Agreement - Package 900",
                        1,
                        "Master Services Agreement - Package 900",
                        0.95,
                    ),
                    {
                        "name": "reference_number",
                        "label": "Agreement number",
                        "value": "MSA-2026-0900",
                        "page": 1,
                        "confidence": 0.3,
                        "quote": "Agreement number: MSA-2026-0900",
                    },
                ]
            }
        last = max(call.pages)
        return {
            "fields": [
                title(
                    "Master Services Agreement",
                    last,
                    f"Master Services Agreement - page {last}",
                    1.0,
                )
            ]
        }

    models = FakeModels(answers={"record_general_form": general})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    by_field = {row[0]: (row[3], row[4]) for row in rows(w, doc_id)}
    assert by_field == {
        "reference_number: Agreement number": (0.3, False),
        "title: Form Title": (0.95, True),
    }
    result = detail(w, doc_id, "extract")
    assert result["notes"] == ["low_confidence", "parts_disagreed"]
    assert (result["fields_low_confidence"], result["fields_disagreed"]) == (1, 1)
