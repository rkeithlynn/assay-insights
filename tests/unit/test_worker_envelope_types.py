"""A document's envelope type at the worker's last step (owner, 2026-12-22; the demo's
document type before), against a real PostgreSQL, run as the task runs it.

- A required field that no stored field matches makes the document `needs_review` under
  `required_field_missing`.
- A reason the type ignores no longer sends the document to review; it is recorded as
  `ignored` in the step's event. A reason on the never list stays.
- The event says which envelope type and which of its versions was applied: an ID and a
  number, and no word of the tenant's.
- A document with no type ends exactly as before, and its event has no new key.

They replace the demo's `test_worker_document_types.py`, test for test, under the same names.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_schemas import doctypes
from assay_workers.worker import embed as embed_step
from assay_workers.worker import run as worker_run
from tests.unit import envelope_rows as rows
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
    platform_required: tuple[str, ...] = (),
) -> uuid.UUID:
    """An envelope type of one form with these required fields, given to the document."""
    with psycopg.connect(w.db.url) as conn:
        made = rows.a_type(
            conn,
            tenant,
            f"T{uuid.uuid4().hex[:8].upper()}",
            required=required,
            platform_required=platform_required,
            ignore=ignore,
            status=status,
        )
        rows.give(conn, tenant, doc_id, made.envelope)
    return made.envelope


@pytest.fixture(autouse=True)
def clean(step6_db: Db) -> Iterator[None]:
    yield
    with psycopg.connect(step6_db.url) as conn:
        rows.clear(conn)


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
    doc_id, b, job = start(w, pdf(package("Ann Testperson", "TEST-ET1")))
    # One of the tenant's own fields, which the package does not have, and one of the
    # platform's, which it has.
    type_id = assign(
        w, b.tenant_id, doc_id, ["Co-signer name"], [], platform_required=("applicant_name",)
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert result["review"] == [doctypes.REQUIRED_FIELD_MISSING]
    assert (
        result["envelope_type"],
        result["envelope_type_version"],
        result["required_fields"],
        result["required_missing"],
    ) == (str(type_id), 1, 2, 1)
    assert result["ignored"] == []
    assert status(w, doc_id) == "needs_review"
    # The type's wording is in no event, and the demo's key is not written any more.
    assert "Co-signer" not in str(result)
    assert "document_type" not in result


def test_a_platform_field_is_required_by_its_fixed_name(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """A form may use one of the platform's own fields: `loan_amount` is found among the
    stored fields of the built-in loan application; `gross_pay` is not on this package's
    application alone, and `expiry_date` is on no form of it."""
    doc_id, b, job = start(w, pdf(package("Abe Testperson", "TEST-ET6")))
    assign(w, b.tenant_id, doc_id, [], [], platform_required=("loan_amount", "expiry_date"))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert (result["required_fields"], result["required_missing"]) == (2, 1)
    assert result["review"] == [doctypes.REQUIRED_FIELD_MISSING]


def test_a_reason_the_type_ignores_no_longer_sends_the_document_to_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package("Bea Testperson", "TEST-ET2")))
    assign(w, b.tenant_id, doc_id, [], ["ungrounded_value"], platform_required=("applicant_name",))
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
    doc_id, b, job = start(w, pdf(package("Cy Testperson", "TEST-ET3")))
    assign(w, b.tenant_id, doc_id, [], ["ungrounded_value"])
    models = reads_the_package(record_loan_application=lambda call: prose())
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert (result["review"], result["ignored"]) == (["validation_failed"], [])
    assert status(w, doc_id) == "needs_review"
    review = {"validation_failed", "no_text", "low_split_confidence"}
    kind = embed_step.EnvelopeType(
        type_id=uuid.uuid4(), version=4, required=(), ignore=tuple(review)
    )
    said = embed_step.by_type(review, kind, frozenset())
    assert (said["ignored"], said["envelope_type_version"]) == (["low_split_confidence"], 4)
    assert review == {"validation_failed", "no_text"}


def test_a_document_with_no_type_or_a_retired_one_ends_as_before(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, b, job = start(w, pdf(package("Di Testperson", "TEST-ET4")))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "embed")
    assert not {"envelope_type", "envelope_type_version", "required_missing", "ignored"} & set(
        result
    )
    assert result["review"] == [] and status(w, doc_id) == "ready"

    doc2, b2, job2 = start(w, pdf(package("Ed Testperson", "TEST-ET5")))
    assign(w, b2.tenant_id, doc2, ["Co-signer name"], [], status="retired")
    (tmp_path / "2").mkdir()
    deps = deps_for(w, job2, b2.tenant_id, tmp_path / "2", engines, models=reads_the_package())
    assert worker_run.run(job2, deps) == "continue"
    assert "envelope_type" not in detail(w, doc2, "embed")
    assert status(w, doc2) == "ready"


def test_a_cleared_document_has_no_type(w: World, tmp_path: Path, engines: list[Any]) -> None:
    """A document whose type an admin took away is judged with none."""
    doc_id, b, job = start(w, pdf(package("Flo Testperson", "TEST-ET7")))
    w.db.execute(
        "INSERT INTO assay.document_envelopes (tenant_id, document_id, envelope_type_id, origin) "
        "VALUES (%s, %s, NULL, 'cleared')",
        b.tenant_id,
        doc_id,
    )
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    assert "envelope_type" not in detail(w, doc_id, "embed")
    assert status(w, doc_id) == "ready"
