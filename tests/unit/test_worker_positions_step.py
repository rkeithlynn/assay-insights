"""The extract step with the two checks by position (owner, 2026-12-06), through the task
against a real PostgreSQL, on made-up files 45 and 49. A stand-in answers in the model's
place; no call is made.

- File 45: the header table's values, each quoted as its label joined to it, are grounded by
  their place (`grounded_by = 'position'`, a note); a label joined to the next column's value
  is not, and its evidence says it stands under another label.
- File 49: the party roles as the model gives them right pass; the owner's swap (the
  borrower's label holding the lender's name, and the reverse) is flagged on the row
  (`label_check = 'another_label'`), the value stays grounded, and the document needs review
  for `value_under_another_label`.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_pipeline_step6 import World, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, engines, w  # noqa: F401
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db

ASSIGN, RECORD = "assign_pages_with_evidence", "record_general_form"


def general_pages(call: Call) -> dict[str, Any]:
    return {
        "pages": [
            {"page": n, "form_type": "general_form", "confidence": 0.9, "evidence": ""}
            for n in call.pages
        ]
    }


def entry(name: str, label: str, value: str, quote: str, page: int) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "value": value,
        "page": page,
        "confidence": 0.95,
        "quote": quote,
    }


def rows(w: World, doc_id: Any) -> dict[str, tuple[Any, ...]]:  # noqa: F811
    found = w.db.rows(
        "SELECT field, grounded, grounded_by, label_check, not_grounded_evidence "
        "FROM assay.extracted_fields WHERE document_id = %s AND attempt = 1",
        doc_id,
    )
    return {row[0]: row[1:] for row in found}


def test_file_45s_header_table_values_are_grounded_by_their_place(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    def record(call: Call) -> dict[str, Any]:
        if 1 not in call.pages:
            return {"fields": []}
        return {
            "fields": [
                entry("amount", "Principal", "48500.00", "Principal $48,500.00", 1),
                entry("date", "Maturity", "2027-03-14", "Maturity 03-14-2027", 1),
                entry("reference_number", "Loan No", "TEST-F45-0101", "Loan No TEST-F45-0101", 1),
                # The next column's value joined to the first label.
                entry("date", "Principal", "2026-03-14", "Principal 03-14-2026", 1),
            ]
        }

    body = script.header_table_files()[script.HEADER_TABLE_NAME]
    doc_id, b, job = start(w, body)
    models = FakeModels(answers={ASSIGN: general_pages, RECORD: record})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    found = rows(w, doc_id)
    for field in ("amount: Principal", "date: Maturity"):
        # Grounded by its place, and the label guard ran on it too (owner, 2026-12-06).
        assert found[field][:3] == (True, "position", "label_matches"), field
    # Known (owner, 2026-12-06, recorded, no work now): a reference number of six
    # characters or more is grounded by the looser check first, whatever label it joins.
    assert found["reference_number: Loan No"][:3] == (True, "page", None)
    wrong = found["date: Principal"]
    assert wrong[:3] == (False, None, None)
    # A quote in two runs that is not a label over its value stays flagged, with its whole
    # evidence (owner's condition on X6, 2026-12-06): this path stays tested.
    assert wrong[3] == {
        "version": 1,
        "why": "quote_not_on_page",
        "page_source": "native",
        "page_placed": False,
        "value_on_page": 1,
        "quote_pieces": 4,
        "pieces_on_page": 4,
        "longest_run": 3,
        "run_from": 2,
        "break_kind": "piece_elsewhere_on_page",
        "two_runs": True,
        "gap_words": 8,
        "gap_lines": 1,
        "position": "under_another_label",
    }
    event = detail(w, doc_id, "extract")
    assert event["fields_grounded_by_position"] == 2
    assert "grounded_by_position" in event["notes"]
    assert event["review"] == ["ungrounded_value"]


def test_file_49s_swapped_party_roles_are_flagged_and_right_ones_pass(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    lender, borrower = script.PARTY_LENDER, script.PARTY_BORROWER
    co = script.PARTY_CO_BORROWER

    def record(call: Call) -> dict[str, Any]:
        page = max(call.pages)
        return {
            "fields": [
                # The owner's swap: each name under the other's role.
                entry("party", "Borrower", lender, lender, page),
                entry("party", "Lender", borrower, borrower, page),
                # Right.
                entry("party", "Co-borrower", co, co, page),
            ]
        }

    body = script.party_roles_files()[script.PARTY_ROLES_NAME]
    doc_id, b, job = start(w, body)
    models = FakeModels(answers={ASSIGN: general_pages, RECORD: record})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    found = rows(w, doc_id)
    # On the page and grounded; its label is what is in question.
    assert found["party: Borrower"][:3] == (True, "quote", "another_label")
    assert found["party: Lender"][:3] == (True, "quote", "another_label")
    assert found["party: Co-borrower"][:3] == (True, "quote", "label_matches")
    event = detail(w, doc_id, "extract")
    assert event["fields_under_another_label"] == 2
    assert "value_under_another_label" in event["review"]
    assert "value_under_another_label" in review_reasons(w, doc_id)
    status = w.db.row("SELECT status FROM assay.documents WHERE id = %s", doc_id)
    assert status == ("needs_review",)
