"""What migration 0021 adds to the document routes (owner, 2026-12-04), through the API,
against a real PostgreSQL.

- `GET /documents/{id}` (tenant admins and users): on each field `quote_by_words` (the
  quote is on its page by its words, not character for character) and `page_cited` (the
  page the model gave, where code put the field on another page of the same form); the
  note `page_corrected` in the Field extraction step's summary.
- The diagnostic file is that answer, so it carries both, beside `not_grounded_why`.
- The signature's two answers of 2026-12-04: `modified` with `sha1_signature_does_not_hold`,
  and `unchecked` with `byte_range_not_read`.
- `GET /admin/ingestion/{id}` (both master roles): nothing of a field; the signature's
  reason as its code.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS, InProcessPages, NoOcr
from tests.unit.stage3 import EMBED, EXTRACT, Call, FakeEmbedder, FakeModels, audit_trail, paystub
from tests.unit.step6 import seed_embed_model
from tests.unit.test_api_signature_why import run as run_signed
from tests.unit.test_api_step6 import World, fresh_batch, register, upload_scan, w  # noqa: F401
from tests.unit.test_signature_older_review import with_range
from tests.unit.test_worker_signature_step import the_job
from tests.unit.test_worker_stage2 import make, unique

pytestmark = requires_db

Answer = Callable[[Call], dict[str, Any]]


def one(name: str, value: str, page: int, quote: str) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.95, "quote": quote}


def answers(call: Call) -> dict[str, Any]:
    return {
        "fields": [
            # On the page it was cited to, as written.
            one("applicant_name", "Hal Testperson", 1, "Borrower: Hal Testperson"),
            # Printed on page 2, cited to page 1: as written there.
            one("annual_income", "96000.00", 1, "Annual income: $96,000.00"),
            # Printed on page 2, cited to page 1, and on page 2 by its words only (the page
            # has a colon where the quote has a dash).
            one("employer_name", "Example Employer, Inc.", 1, "Employer - Example Employer, Inc."),
            # On its own page by its words only.
            one("loan_number", "TEST-P21", 1, "Loan number - TEST-P21"),
            # On no page of the form.
            one("monthly_income", "8000.00", 1, "Monthly income: $8,000.00"),
        ]
    }


def two_pages() -> bytes:
    first = [*make.package("Package P21", "Hal Testperson", "TEST-P21", unique())[0], "Page 1 of 2"]
    second = [
        "SYNTHETIC TEST DOCUMENT - not a real application.",
        f"Test run: {unique()}",
        "",
        "Section 2",
        "Employer: Example Employer, Inc.",
        "Annual income: $96,000.00",
        "Page 2 of 2",
    ]
    body: bytes = make.pdf([first, second])
    return body


def run(w: World, work: Path, body: bytes, label: str, loan: Answer) -> str:  # noqa: F811
    """One document through the pipeline's steps, as `test_api_signature_why.run` does it,
    with this module's answers for the loan application."""
    from assay_workers import steps
    from assay_workers.sandbox import jobs
    from assay_workers.sandbox.runner import InspectResult
    from assay_workers.worker import db as worker_db
    from assay_workers.worker import run as worker_run
    from assay_workers.worker.db import Job

    batch = fresh_batch(w, "a-admin2", label)
    [registered] = register(w, batch["id"], [(f"{label}.pdf", body)], "a-admin2").json()["files"]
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
            "record_loan_application": loan,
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
                work_dir=work,
                pages=InProcessPages(),
                ocr=NoOcr(),
                text=SETTINGS,
                models=models,
                extract=EXTRACT,
                embedder=FakeEmbedder(),
                embed=EMBED,
                signature=the_job,
            ),
        )
    finally:
        engine.dispose()
    assert outcome == "continue"
    assert steps.handle({"step": "release", **event}, deps) == {"worker_started": True}
    return str(registered["id"])


@pytest.fixture(scope="module")
def cited(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    """A made-up loan application of two pages, with two values of page 2 cited to page 1."""
    return run(w, tmp_path_factory.mktemp("cited"), two_pages(), "Cited to page 1", answers)


# --- The tenant's panel ---------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_the_panel_has_each_fields_cited_page_and_whether_its_quote_was_found_by_words(
    w: World,  # noqa: F811
    cited: str,
    sub: str,
) -> None:
    response = w.req("GET", f"/api/documents/{cited}", sub)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(p["start_page"], p["end_page"], p["form_type"]) for p in body["parts"]] == [
        (1, 2, "loan_application")
    ]
    fields = {f["field"]: f for f in body["fields"]}
    seen = {
        name: (
            f["page"],
            f["page_cited"],
            f["quote_by_words"],
            f["grounded"],
            f["not_grounded_why"],
        )
        for name, f in fields.items()
    }
    assert seen == {
        "applicant_name": (1, None, False, True, None),
        "annual_income": (2, 1, False, True, None),
        "employer_name": (2, 1, True, True, None),
        "loan_number": (1, None, True, True, None),
        "monthly_income": (1, None, False, False, "quote_not_on_page"),
    }
    # The step's summary has the note, as a code: a note, and never a reason for review.
    [extract] = [e for e in body["events"] if e["step"] == "extract" and e["status"] == "continue"]
    assert "page_corrected" in extract["summary"]["notes"]
    assert "page_corrected" not in extract["summary"]["review"]
    assert extract["summary"]["review"] == ["ungrounded_value"]
    # A true or false and a page number: never the quote.
    assert "Employer - Example Employer" not in response.text
    assert "Monthly income: $8,000.00" not in response.text


def test_the_diagnostic_file_carries_both_beside_the_reason(w: World, cited: str) -> None:  # noqa: F811
    panel = w.req("GET", f"/api/documents/{cited}", "a-admin").json()
    response = w.req("GET", f"/api/documents/{cited}/diagnostic", "a-admin")
    assert response.status_code == 200
    document = json.loads(response.text)["document"]
    assert document == panel
    for field in document["fields"]:
        assert {"quote_by_words", "page_cited", "not_grounded_why"} <= set(field)
    assert sorted(f["field"] for f in document["fields"] if f["quote_by_words"]) == [
        "employer_name",
        "loan_number",
    ]
    assert sorted(f["field"] for f in document["fields"] if f["page_cited"] is not None) == [
        "annual_income",
        "employer_name",
    ]
    # Still for tenant admins only.
    assert w.req("GET", f"/api/documents/{cited}/diagnostic", "a-user").status_code == 403


def test_a_stored_cited_page_that_is_the_rows_own_page_is_never_sent(
    w: World,  # noqa: F811
    cited: str,
) -> None:
    """The database refuses such a row; the API does not rely on that alone."""
    from assay_api.routes.documents import FieldOut

    assert FieldOut.model_fields["page_cited"].default is None
    assert FieldOut.model_fields["quote_by_words"].default is False
    with pytest.raises(Exception, match="ck_extracted_fields_page_cited"):
        w.db.execute(
            "UPDATE assay.extracted_fields SET page_cited = page_no WHERE document_id = %s",
            cited,
        )


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_no_master_route_has_either(w: World, cited: str, sub: str) -> None:  # noqa: F811
    response = w.req("GET", f"/api/admin/ingestion/{cited}", sub)
    assert response.status_code == 200, response.text
    assert "page_cited" not in response.text and "quote_by_words" not in response.text
    assert "page_corrected" not in response.text
    assert "Example Employer" not in response.text


# --- The signature's two answers ------------------------------------------------------------------


@pytest.fixture(scope="module")
def forged(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    """The file's true digest under a signature made with a key that is not the
    certificate's."""
    key, certificates = make.older_signers()
    other_key, _other = make.new_signer()
    signed = make.signed_pdf(
        make.package("Package 041", "Ida Testperson", "TEST-041", unique()),
        seed=f"another-key:{unique()}",
        key=key,
        certificate=certificates[0],
        older=certificates,
    )
    body: bytes = make.seal_older(signed, other_key, certificates)
    return run_signed(w, tmp_path_factory.mktemp("forged"), body, "Another key")


@pytest.fixture(scope="module")
def unread(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    sealed: bytes = make.older_method_files(unique())[make.OLDER_NAME]
    before = sealed.index(b"/Contents <") + len(b"/Contents ")
    after = before + 2 * make.SIGNATURE_ROOM + 2
    body = with_range(sealed, (0, before, after, len(sealed)))
    return run_signed(w, tmp_path_factory.mktemp("unread"), body, "Range not read")


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_a_signature_that_does_not_hold_says_modified_and_why(
    w: World,  # noqa: F811
    forged: str,
    sub: str,
) -> None:
    body = w.req("GET", f"/api/documents/{forged}", sub).json()
    assert body["signature"] == {
        "state": "modified",
        "signatures": 1,
        "why": "sha1_signature_does_not_hold",
    }
    assert body["status"] == "needs_review"


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_a_byte_range_that_cannot_be_read_says_could_not_be_checked_and_why(
    w: World,  # noqa: F811
    unread: str,
    sub: str,
) -> None:
    body = w.req("GET", f"/api/documents/{unread}", sub).json()
    assert body["signature"] == {
        "state": "unchecked",
        "signatures": 1,
        "why": "byte_range_not_read",
    }
    assert body["status"] == "needs_review"


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_the_master_step_view_has_each_reason_as_its_code(
    w: World,  # noqa: F811
    forged: str,
    unread: str,
    sub: str,
) -> None:
    for document, code in (
        (forged, "sha1_signature_does_not_hold"),
        (unread, "byte_range_not_read"),
    ):
        response = w.req("GET", f"/api/admin/ingestion/{document}", sub)
        assert response.status_code == 200, response.text
        [signers] = [
            e
            for e in response.json()["events"]
            if e["step"] == "signers" and e["status"] == "continue"
        ]
        assert signers["signature_why"] == code
