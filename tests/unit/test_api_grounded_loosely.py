"""The tenant's document panel marks a field the looser grounding check found (owner,
2026-12-01), through the API, against a real PostgreSQL.

The value's quote did not pass the two grounding rules and the page itself shows the value:
the field is grounded, and `grounded_loosely` says how. It is a note. No master route has it.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS, InProcessPages, NoOcr
from tests.unit.stage3 import EMBED, EXTRACT, Call, FakeEmbedder, FakeModels, audit_trail, paystub
from tests.unit.step6 import seed_embed_model
from tests.unit.test_api_step6 import World, fresh_batch, register, upload_scan, w  # noqa: F401
from tests.unit.test_worker_stage2 import make, unique

pytestmark = requires_db

ADDRESS = "200 Sample Avenue Suite 9, Sampletown, EX 00001"


def answers(call: Call) -> dict[str, Any]:
    def one(name: str, value: str, quote: str) -> dict[str, Any]:
        return {"name": name, "value": value, "page": 1, "confidence": 0.95, "quote": quote}

    return {
        "fields": [
            one("applicant_name", "Ada Testperson", "Borrower: Ada Testperson"),
            # The value joins two printed lines with a comma: found by the looser check.
            one("applicant_address", ADDRESS, "200 Sample Avenue Suite 9\nSampletown, EX 00001"),
            # Not on the page at all.
            one("employer_name", "Acme Corp", "Employer: Acme Corp"),
        ]
    }


@pytest.fixture(scope="module")
def processed(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    from assay_workers import steps
    from assay_workers.sandbox import jobs
    from assay_workers.sandbox.runner import InspectResult
    from assay_workers.worker import db as worker_db
    from assay_workers.worker import run as worker_run
    from assay_workers.worker.db import Job

    pages = make.package("Package L", "Ada Testperson", "TEST-LOOSE", unique())
    pages[0] += ["Mailing address:", "200 Sample Avenue Suite 9", "Sampletown, EX 00001"]
    body: bytes = make.pdf(pages)
    batch = fresh_batch(w, "a-admin2", "Looser check")
    [registered] = register(w, batch["id"], [("Looser.pdf", body)], "a-admin2").json()["files"]
    upload_scan(w, "a", registered, body)
    w.req("POST", f"/api/batches/{batch['id']}/close", "a-admin2")
    tenant, document = w.db.tenants["a"], uuid.UUID(registered["id"])
    deps = steps.Deps(engine=w.db.app_tenant, storage=w.storage)
    event = {"tenant_id": str(tenant), "document_id": str(document)}
    assert steps.handle({"step": "fingerprint", **event}, deps) == {"outcome": "continue"}
    claim = steps.handle({"step": "claim", **event}, deps)
    job = Job(document_id=document, attempt=claim["attempt"], token=claim["token"])
    engine = worker_db.bound_engine(w.db.worker_connection, job)
    seed_embed_model(w.db)
    models = FakeModels(
        answers={
            "record_loan_application": answers,
            "record_paystub": paystub,
            "record_signing": audit_trail,
        }
    )
    try:
        outcome = worker_run.run(
            job,
            worker_run.Deps(
                engine=engine,
                storage=lambda: w.storage.worker(tenant, document),
                inspect=lambda path: InspectResult.model_validate(jobs.inspect(path)),
                work_dir=tmp_path_factory.mktemp("worker"),
                pages=InProcessPages(),
                ocr=NoOcr(),
                text=SETTINGS,
                models=models,
                extract=EXTRACT,
                embedder=FakeEmbedder(),
                embed=EMBED,
            ),
        )
    finally:
        engine.dispose()
    assert outcome == "continue"
    assert steps.handle({"step": "release", **event}, deps) == {"worker_started": True}
    return str(registered["id"])


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_the_panel_marks_the_field_the_looser_check_found_and_no_other(
    w: World,  # noqa: F811
    processed: str,
    sub: str,
) -> None:
    response = w.req("GET", f"/api/documents/{processed}", sub)
    assert response.status_code == 200, response.text
    body = response.json()
    loan = {f["field"]: f for f in body["fields"] if f["part"] == 0}
    marks = {name: (f["grounded"], f["grounded_loosely"]) for name, f in loan.items()}
    assert marks == {
        # Grounded by its quote: no mark.
        "applicant_name": (True, False),
        # Grounded, by the looser check: marked.
        "applicant_address": (True, True),
        # Not grounded: something to check, and never also "found".
        "employer_name": (False, False),
    }
    # Every field of every form says one or the other.
    assert all(type(f["grounded_loosely"]) is bool for f in body["fields"])
    # The step's summary: a note, in the notes' own list, apart from the reason for review.
    [extract] = [e for e in body["events"] if e["step"] == "extract" and e["status"] == "continue"]
    assert extract["summary"]["notes"] == ["grounded_loosely"]
    assert extract["summary"]["review"] == ["ungrounded_value"]


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_no_master_route_says_which_field_or_how(
    w: World,  # noqa: F811
    processed: str,
    sub: str,
) -> None:
    response = w.req("GET", f"/api/admin/ingestion/{processed}", sub)
    assert response.status_code == 200, response.text
    assert "grounded" not in response.text
    assert "Sample Avenue" not in response.text and "applicant_address" not in response.text
