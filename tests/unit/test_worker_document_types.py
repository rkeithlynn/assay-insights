"""A document's type at the worker's last step (owner, 2026-12-07; head 2 of the demo),
against a real PostgreSQL, run as the task runs it.

- A required field that no stored field matches makes the document `needs_review` under
  `required_field_missing`.
- A reason the type ignores no longer sends the document to review; it is recorded as
  `ignored` in the step's event. A reason on the never list stays.
- A document with no type ends exactly as before, and its event has no new key.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from assay_schemas import doctypes
from assay_workers.worker import embed as embed_step
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, prose, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import _field, detail, package, pdf
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def assign(
    w: World,
    tenant: uuid.UUID,
    doc_id: uuid.UUID,
    required: list[str],
    ignore: list[str],
    status: str = "active",
) -> uuid.UUID:
    type_id = uuid.uuid4()
    w.db.execute(
        "INSERT INTO assay.document_types (id, tenant_id, code, title, status) "
        "VALUES (%s, %s, %s, 'Loan packet', %s)",
        type_id,
        tenant,
        f"T{type_id.hex[:8].upper()}",
        status,
    )
    for n, name in enumerate(required):
        w.db.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, required, "
            "position) VALUES (%s, %s, %s, 'text', true, %s)",
            tenant,
            type_id,
            name,
            n,
        )
    for reason in ignore:
        w.db.execute(
            "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason) "
            "VALUES (%s, %s, %s)",
            tenant,
            type_id,
            reason,
        )
    w.db.execute(
        "INSERT INTO assay.document_type_assignments (tenant_id, document_id, type_id) "
        "VALUES (%s, %s, %s)",
        tenant,
        doc_id,
        type_id,
    )
    return type_id


def status(w: World, doc_id: uuid.UUID) -> str:
    row = w.db.row("SELECT status FROM assay.documents WHERE id = %s", doc_id)
    assert row is not None
    return str(row[0])


def invented(call: Call) -> dict[str, Any]:
    """A loan application with one value whose quote is not on the page: `ungrounded_value`,
    a reason a type may ignore."""
    return {
        "fields": [
            _field(),
            _field(name="employer_name", value="Acme Corp", quote="Employer: Acme Corp"),
        ]
    }


def test_a_missing_required_field_is_a_reason_for_review_of_its_own(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package("Ann Testperson", "TEST-DT1")))
    type_id = assign(w, b.tenant_id, doc_id, ["Applicant name", "Co-signer name"], [])
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert result["review"] == [doctypes.REQUIRED_FIELD_MISSING]
    assert (result["document_type"], result["required_fields"], result["required_missing"]) == (
        str(type_id),
        2,
        1,
    )
    assert result["ignored"] == []
    assert status(w, doc_id) == "needs_review"
    # The type's wording is in no event.
    assert "Co-signer" not in str(result)


def test_a_reason_the_type_ignores_no_longer_sends_the_document_to_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package("Bea Testperson", "TEST-DT2")))
    assign(w, b.tenant_id, doc_id, ["Applicant name"], ["ungrounded_value"])
    models = reads_the_package(record_loan_application=invented)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert detail(w, doc_id, "extract")["review"] == ["ungrounded_value"]
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["ignored"], result["final_status"]) == (
        [],
        ["ungrounded_value"],
        "ready",
    )
    assert status(w, doc_id) == "ready"


def test_a_reason_on_the_never_list_stays_whatever_is_stored(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """`validation_failed` cannot be stored as ignored (the database refuses it), and even a
    list handed to the worker that named it would not ignore it."""
    doc_id, b, job = start(w, pdf(package("Cy Testperson", "TEST-DT3")))
    assign(w, b.tenant_id, doc_id, [], ["ungrounded_value"])
    models = reads_the_package(record_loan_application=lambda call: prose())
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["ignored"]) == (["validation_failed"], [])
    assert status(w, doc_id) == "needs_review"
    review = {"validation_failed", "no_text", "low_split_confidence"}
    kind = embed_step.DocumentType(type_id=uuid.uuid4(), required=(), ignore=tuple(review))
    said = embed_step.by_type(review, kind, frozenset())
    assert said["ignored"] == ["low_split_confidence"]
    assert review == {"validation_failed", "no_text"}


def test_a_document_with_no_type_or_a_retired_one_ends_as_before(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package("Di Testperson", "TEST-DT4")))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert not {"document_type", "required_missing", "ignored"} & set(result)
    assert result["review"] == [] and status(w, doc_id) == "ready"

    doc2, b2, job2 = start(w, pdf(package("Ed Testperson", "TEST-DT5")))
    assign(w, b2.tenant_id, doc2, ["Co-signer name"], [], status="retired")
    (tmp_path / "2").mkdir()
    deps = deps_for(w, job2, b2.tenant_id, tmp_path / "2", engines, models=reads_the_package())
    assert worker_run.run(job2, deps) == "continue"
    assert "document_type" not in detail(w, doc2, "embed")
    assert status(w, doc2) == "ready"
