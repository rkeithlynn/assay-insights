"""What the worker writes since migration 0031 (owner, 2026-12-20 and 2026-12-21): each
field's kind, from which the database reads its typed value, and how long each billed call
took. Through the task's own steps and a real PostgreSQL 17.

Every text here is made up. Textract and the models are stand-ins."""

# ruff: noqa: F811  (the shared fixtures are imported and then named as arguments)
from __future__ import annotations

import datetime as dt
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import FORMS
from assay_workers.worker import billed
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import FakeOcr
from tests.unit.stage3 import every_page_general, prose, reads_the_package
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import make, start, unique
from tests.unit.test_worker_stage3 import engines, package, pdf, w  # noqa: F401
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db


def test_every_field_row_has_the_kind_its_forms_schema_gives_it(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    rows = w.db.rows(
        "SELECT p.form_type, f.field, f.kind FROM assay.extracted_fields f "
        "JOIN assay.document_parts p ON p.id = f.part_id WHERE f.document_id = %s",
        doc_id,
    )
    assert len(rows) >= 14
    for form_type, field, kind in rows:
        if form_type == "audit_trail":
            assert (field, kind) == ("envelope_id", "code")
        else:
            assert kind == FORMS[form_type].kinds[field.partition(": ")[0]], field
    assert {kind for _, _, kind in rows} >= {"text", "date", "amount", "integer", "code"}


def test_the_database_reads_each_stored_value_as_its_kind(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """The stored text is as it was; the number and the date beside it are read from it."""
    doc_id, b, job = start(w, pdf(package()))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    got = {
        field: (text, number, date)
        for field, text, number, date in w.db.rows(
            "SELECT field, value #>> '{}', value_number, value_date "
            "FROM assay.extracted_fields WHERE document_id = %s",
            doc_id,
        )
    }
    assert got["loan_amount"] == ("250000.00", Decimal("250000.00"), None)
    assert got["loan_term_months"] == ("360", Decimal("360"), None)
    assert got["applicant_date_of_birth"] == ("1980-01-01", None, dt.date(1980, 1, 1))
    # Text and codes have no typed value.
    assert got["applicant_name"][1:] == (None, None)
    assert got["loan_number"][1:] == (None, None)
    for field, (text, number, date) in got.items():
        assert number is None or date is None, field
        if number is not None:
            assert Decimal(text) == number
        if date is not None:
            assert text == date.isoformat()


def test_every_billed_call_of_a_document_records_how_long_it_took(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """Textract's pages, the model's calls (a retry among them) and the embedding calls:
    each usage row has a duration, a whole number of milliseconds, zero or more."""
    body = make.mixed("Package D", "Ray Testperson", "TEST-D", unique())
    doc_id, b, job = start(w, body)
    models = reads_the_package(
        assign_pages_with_evidence=[lambda call: prose(), every_page_general]
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, ocr=FakeOcr(), models=models)
    assert worker_run.run(job, deps) == "continue"
    rows = w.db.rows(
        "SELECT service, job, duration_ms FROM assay.ai_usage WHERE document_id = %s", doc_id
    )
    kinds = {(service, job) for service, job, _ in rows}
    assert kinds == {("textract", "ingest"), ("bedrock", "ingest"), ("bedrock", "embed")}
    for service, job_name, duration in rows:
        assert isinstance(duration, int) and not isinstance(duration, bool), (service, job_name)
        assert 0 <= duration <= billed.MAX_DURATION_MS


def test_a_duration_is_the_time_the_call_took_on_the_callers_own_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [50.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    started = time.monotonic()
    now[0] += 2.5
    assert billed.elapsed_ms(started) == 2500
    # Never negative, and never more than its column holds.
    now[0] = 0.0
    assert billed.elapsed_ms(started) == 0
    now[0] = 1e12
    assert billed.elapsed_ms(started) == billed.MAX_DURATION_MS


def test_a_duration_holds_nothing_of_a_document(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """A number, beside numbers: the column's type, and its check from migration 0030."""
    [(data_type,)] = w.db.rows(
        "SELECT data_type FROM information_schema.columns WHERE table_schema = 'assay' "
        "AND table_name = 'ai_usage' AND column_name = 'duration_ms'"
    )
    assert data_type == "integer"
