"""Step 10 through the API (build step 6, second half, stage 4b), against a real PostgreSQL.

One document of tenant A is processed by the worker task as it runs, with a stand-in model
that invents one value: a reason for review. What the routes then show:

- the tenant's history and document panel: the final status, the Search index step's count
  (P9), and every reason for review of the attempt, as codes the portal puts into words;
- the master view: the step's counts and no reason's code;
- "Mark as reviewed": a document that really ended `needs_review` becomes `ready`.

Nothing of a chunk (its text, its digest, its place) is in any response: step 7 reads those.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import MARKER, extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db


def embed_event(body: dict[str, Any]) -> dict[str, Any]:
    events: list[dict[str, Any]] = body["events"]
    [event] = [e for e in events if e["step"] == "embed" and e["status"] == "continue"]
    return event


def test_a_processed_document_has_its_final_status_in_the_history_and_the_panel(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    """The stand-in model invented a value, which is a reason for review: the document is
    `needs_review`, at the task's last write, with nothing else to wait for."""
    for sub in ("a-admin", "a-user"):
        page = w.req("GET", f"/api/documents?batch_id={extracted['batch_id']}", sub).json()
        [row] = page["documents"]
        assert row["status"] == "needs_review" and row["completed_at"] is not None
        body = w.req("GET", f"/api/documents/{extracted['id']}", sub).json()
        assert (body["status"], body["error_code"]) == ("needs_review", None)
        assert body["events"][-1]["step"] == "embed"
        assert body["duration_seconds"] is not None


def test_the_tenants_search_index_line_has_its_count_and_every_reason_for_review(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    body = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()
    summary = embed_event(body)["summary"]
    # One chunk a page of the three-page package, and one call to the embedding model each.
    assert (summary["chunks"], summary["model_calls"], summary["model_retries"]) == (3, 3, None)
    # Every reason for review of the attempt, as codes: what made the status. Never a note.
    assert summary["review"] == ["ungrounded_value"]
    assert summary["notes"] == [] and summary["text_reused"] is False
    # The same reason is under the step that found it.
    [extract] = [e for e in body["events"] if e["step"] == "extract" and e["status"] == "continue"]
    assert extract["summary"]["review"] == ["ungrounded_value"]
    assert extract["summary"]["chunks"] is None
    # The step's other counts are its own alone.
    assert (summary["parts"], summary["fields"], summary["review_reasons"]) == (None, None, None)


def test_nothing_of_a_chunk_is_in_the_tenants_response(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    """A chunk's text is in the tenant's index, and its place and digest in `chunks`: no route
    of this stage shows either. The event has no version, size or token count for a reader."""
    digests = [
        row[0]
        for row in w.db.rows(
            "SELECT text_sha256 FROM assay.chunks WHERE document_id = %s", extracted["id"]
        )
    ]
    assert len(digests) == 3
    text = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").text
    for digest in digests:
        assert digest not in text
    for never in ("chunking", "input_tokens", "final_status", "char_start", "text_sha256"):
        assert never not in text


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_the_master_view_shows_the_search_index_steps_counts_and_no_reason(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    sub: str,
) -> None:
    """Owner's decision 10, and P8: counts only. How many chunks and how many calls; never
    which reasons, and nothing of the document."""
    detail = w.req("GET", f"/api/admin/ingestion/{extracted['id']}", sub)
    assert detail.status_code == 200, detail.text
    [event] = [
        e for e in detail.json()["events"] if e["step"] == "embed" and e["status"] == "continue"
    ]
    assert event["counts"] == {
        "parts": None,
        "signers": None,
        "signing_events": None,
        "fields": None,
        "fields_flagged": None,
        "model_calls": 3,
        "model_retries": None,
        "review_reasons": None,
        "chunks": 3,
        "stamps": None,  # migration 0019: the signers step's count, on that step alone
    }
    assert "ungrounded_value" not in detail.text and MARKER not in detail.text
    # The history row has the status, as for any document.
    rows = w.req("GET", f"/api/admin/ingestion?tenant_id={extracted['tenant']}", sub).json()
    [row] = [r for r in rows["documents"] if r["document_id"] == extracted["id"]]
    assert row["status"] == "needs_review"


def test_mark_as_reviewed_makes_a_document_that_ended_needs_review_ready(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    """The first document that reaches `needs_review` by the pipeline itself, not by a test
    setting its status: a tenant user may not mark it, a tenant admin may, once."""
    document = extracted["id"]
    assert w.req("POST", f"/api/documents/{document}/reviewed", "a-user").status_code == 403
    assert w.req("GET", f"/api/documents/{document}", "a-user").json()["status"] == "needs_review"
    assert w.req("POST", f"/api/documents/{document}/reviewed", "a-admin").status_code == 204
    body = w.req("GET", f"/api/documents/{document}", "a-user").json()
    assert body["status"] == "ready"
    assert body["events"][-1]["step"] == "review"
    # Its content is as it was: the reasons are still what the attempt recorded.
    assert embed_event(body)["summary"]["review"] == ["ungrounded_value"]
    again = w.req("POST", f"/api/documents/{document}/reviewed", "a-admin")
    assert (again.status_code, again.json()["detail"]) == (409, "not_needs_review")


def test_process_again_is_refused_through_the_api_while_the_document_is_under_way(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    """The owner's condition of 2026-12-01. A document with a final status is taken at once;
    the same request a moment later, while that attempt is under way, is refused with
    `attempt_running` (409), and nothing is queued. (The portal's words for that code are
    held by `portal/src/errors.test.ts`.)"""
    document = extracted["id"]
    before = w.req("GET", f"/api/documents/{document}", "a-user").json()
    assert before["status"] in ("ready", "needs_review") and before["attempt"] == 1
    queued = len(w.queue.sent)

    first = w.req("POST", f"/api/documents/{document}/reprocess", "a-admin")
    assert first.status_code == 202, first.text
    assert first.json() == {"document_id": document, "attempt": 2}
    assert len(w.queue.sent) == queued + 1

    # Under way now: `processing`, with an event of its attempt a moment old.
    for _ in range(2):
        busy = w.req("POST", f"/api/documents/{document}/reprocess", "a-admin")
        assert (busy.status_code, busy.json()["detail"]) == (409, "attempt_running")
    assert len(w.queue.sent) == queued + 1
    after = w.req("GET", f"/api/documents/{document}", "a-user").json()
    assert (after["status"], after["attempt"]) == ("processing", 2)
