"""The tenant page limit at Inspection (owner, 2026-11-28).

Against a real PostgreSQL 17, the worker signed in as `app_worker` and bound to its grant, as
on Aurora. A document with more pages than its tenant allows fails at the inspection with
`over_page_limit`: before the text step, so nothing of it reaches Textract (or, later,
Bedrock), and before any copy to `originals/`. After the limit is raised, "Process again"
works on the same upload.
"""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS
from tests.unit.test_pipeline_part2 import LATER, now, reprocess
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_step6 import (
    claimed,
    deps_for,
    engines,
    events,
    fingerprinted,
    step,
    w,
)

pytestmark = requires_db
__all__ = ["engines", "w"]  # the fixtures, used by name below


@pytest.fixture(autouse=True)
def limits_restored(w: World) -> Iterator[None]:
    """These tests share one database with every other worker test: each leaves every tenant
    at the defaults again, so a lowered limit never reaches a test that did not ask for it."""
    reset = "UPDATE assay.tenants SET max_pages = 100, max_pages_ceiling = 250"
    w.db.execute(reset)
    yield
    w.db.execute(reset)


def set_limit(w: World, tenant: uuid.UUID, pages: int, ceiling: int = 250) -> None:
    w.db.execute(
        "UPDATE assay.tenants SET max_pages = %s, max_pages_ceiling = %s WHERE id = %s",
        pages,
        ceiling,
        tenant,
    )


def inspect_event(w: World, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        row[0]
        for row in w.db.rows(
            "SELECT detail FROM assay.document_events WHERE document_id = %s AND step = 'inspect' "
            "AND status = 'failed' ORDER BY at",
            doc_id,
        )
    ]


def test_a_document_over_its_tenants_limit_fails_at_inspection_and_nothing_else_happens(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    doc_id, b = fingerprinted(w, "a", "a-admin", "long.pdf")  # two pages
    set_limit(w, b.tenant_id, 1)
    job = claimed(w, b.tenant_id, doc_id)
    copies = len(w.storage.buckets.copies)
    with caplog.at_level(logging.INFO, logger="assay.worker"):
        # The default dependencies refuse any Textract call: none may be made.
        outcome = worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines))
    assert outcome == "failed"

    status, error, s3_key, _, _, _, pages = doc(w, doc_id)
    # Failed with its code, its page count kept, and never copied to `originals/`.
    assert (status, error, s3_key, pages) == ("failed", "over_page_limit", None, 2)
    assert len(w.storage.buckets.copies) == copies
    # The event holds the two numbers the panel shows, and nothing else.
    assert inspect_event(w, doc_id) == [{"error": "over_page_limit", "pages": 2, "page_limit": 1}]
    # The text step never started: no mark, no result, no page row, no usage row.
    assert [e for e in events(w, doc_id) if e[0] == "text"] == []
    assert events(w, doc_id)[-3:] == [
        ("worker", "running"),
        ("inspect", "running"),
        ("inspect", "failed"),
    ]
    for table in ("pages", "ai_usage"):
        assert w.db.row(
            f"SELECT count(*) FROM assay.{table} WHERE document_id = %s",  # nosec B608
            doc_id,
        ) == (0,)
    assert w.db.row(
        "SELECT content_attempt, text_version_id, completed_at IS NOT NULL "
        "FROM assay.documents WHERE id = %s",
        doc_id,
    ) == (None, None, True)
    # A handled outcome: one INFO line with the two numbers, and nothing at ERROR (no alarm).
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    [line] = [r for r in caplog.records if r.getMessage() == "not processed"]
    assert (line.error, line.pages, line.page_limit) == ("over_page_limit", 2, 1)  # type: ignore[attr-defined]


def test_a_document_at_the_limit_exactly_is_processed(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b = fingerprinted(w, "a", "a-admin", "exact.pdf")  # two pages
    set_limit(w, b.tenant_id, 2)
    job = claimed(w, b.tenant_id, doc_id)
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    # The test's PDF is blank pages: no text was found, so search cannot find it, and it is
    # not called `ready` (owner, 2026-12-01).
    assert doc(w, doc_id)[:2] == ("needs_review", None)
    assert review_reasons(w, doc_id) == ["no_text"]
    assert inspect_event(w, doc_id) == []


def test_the_platforms_ceiling_still_holds_at_the_text_step_whatever_the_tenants_numbers_say(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """`textMaxPages` is never exceeded, even with a tenant value above it in the database:
    the inspection passes the document by the tenant's number, and the text step stops it by
    the platform's, with the code it always had."""
    doc_id, b = fingerprinted(w, "a", "a-admin", "ceiling.pdf")  # two pages
    set_limit(w, b.tenant_id, 5000, ceiling=5000)
    job = claimed(w, b.tenant_id, doc_id)
    one = dataclasses.replace(SETTINGS, max_pages=1)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, text=one)
    assert worker_run.page_limit(deps) == 5000
    assert worker_run.run(job, deps) == "failed"
    assert doc(w, doc_id)[:2] == ("failed", "too_many_pages")
    assert inspect_event(w, doc_id) == []


def test_one_tenants_limit_does_not_reach_another_tenants_documents(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_a, a = fingerprinted(w, "a", "a-admin", "mine.pdf")
    doc_b, b = fingerprinted(w, "b", "b-admin", "theirs.pdf")
    set_limit(w, a.tenant_id, 1)
    set_limit(w, b.tenant_id, 100)
    job_a = claimed(w, a.tenant_id, doc_a)
    job_b = claimed(w, b.tenant_id, doc_b)
    assert worker_run.run(job_a, deps_for(w, job_a, a.tenant_id, tmp_path, engines)) == "failed"
    assert worker_run.run(job_b, deps_for(w, job_b, b.tenant_id, tmp_path, engines)) == "continue"
    assert doc(w, doc_a)[:2] == ("failed", "over_page_limit")
    # The test's PDF is blank pages: no text was found, so search cannot find it, and it is
    # not called `ready` (owner, 2026-12-01).
    assert doc(w, doc_b)[:2] == ("needs_review", None)
    assert review_reasons(w, doc_b) == ["no_text"]


def test_process_again_works_after_the_limit_is_raised_with_no_new_upload(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b = fingerprinted(w, "a", "a-admin", "raised.pdf")  # two pages
    tenant = b.tenant_id
    set_limit(w, tenant, 1)
    job = claimed(w, tenant, doc_id)
    assert worker_run.run(job, deps_for(w, job, tenant, tmp_path, engines)) == "failed"
    step(w, "release", tenant, doc_id, attempt=1)
    uploads = w.db.row("SELECT count(*) FROM assay.batch_files WHERE document_id = %s", doc_id)

    # Still over the limit: "Process again" is accepted (a failed document may run again),
    # and the new attempt is held to the same limit.
    assert reprocess(w, tenant, doc_id, now() + LATER) == 2
    assert step(w, "fingerprint", tenant, doc_id, attempt=2) == {"outcome": "continue"}
    second = claimed(w, tenant, doc_id)
    assert worker_run.run(second, deps_for(w, second, tenant, tmp_path, engines)) == "failed"
    assert doc(w, doc_id)[:2] == ("failed", "over_page_limit")
    step(w, "release", tenant, doc_id, attempt=2)

    # The tenant admin raises the limit, and processes it again: the same upload, read afresh.
    set_limit(w, tenant, 2)
    assert reprocess(w, tenant, doc_id, now() + LATER + LATER) == 3
    assert step(w, "fingerprint", tenant, doc_id, attempt=3) == {"outcome": "continue"}
    third = claimed(w, tenant, doc_id)
    assert worker_run.run(third, deps_for(w, third, tenant, tmp_path, engines)) == "continue"
    status, error, s3_key, _, _, _, pages = doc(w, doc_id)
    # The test's PDF is blank pages: no text was found, so search cannot find it, and it is
    # not called `ready` (owner, 2026-12-01).
    assert (status, error, pages) == ("needs_review", None, 2)
    assert review_reasons(w, doc_id) == ["no_text"]
    assert s3_key is not None
    # (Steps 6 to 8 follow the text step since stage 3b, and step 10 since stage 4b.)
    assert events(w, doc_id)[-10:-8] == [("text", "running"), ("text", "continue")]
    assert events(w, doc_id)[-1] == ("embed", "continue")
    # No file was registered in between.
    assert (
        w.db.row("SELECT count(*) FROM assay.batch_files WHERE document_id = %s", doc_id) == uploads
    )
    # Each attempt's rejection kept the limit it was held to.
    assert inspect_event(w, doc_id) == [
        {"error": "over_page_limit", "pages": 2, "page_limit": 1},
        {"error": "over_page_limit", "pages": 2, "page_limit": 1},
    ]


def test_with_no_live_grant_there_is_no_limit_and_the_task_fails_not_the_document(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b = fingerprinted(w, "a", "a-admin", "ended.pdf")
    job = claimed(w, b.tenant_id, doc_id)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines)
    assert worker_run.page_limit(deps) == 100
    w.db.execute("UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", doc_id)
    with pytest.raises(RuntimeError, match="no page limit"):
        worker_run.page_limit(deps)
    # The document is not blamed for it.
    assert doc(w, doc_id)[:2] == ("processing", None)
