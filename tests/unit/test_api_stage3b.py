"""Build step 6, second half, stage 3b, through the API: the tenant's document panel shows
each form's extracted fields, the signers and the signature check's state; no master route
shows an extracted value (owner's decisions 6 and 10).

Against a real PostgreSQL 17. The document is processed by the worker's own steps with a
stand-in model (`tests/unit/stage3.py`) that returns values carrying a marker.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS, InProcessPages, NoOcr
from tests.unit.stage3 import (
    EMBED,
    EXTRACT,
    Call,
    FakeEmbedder,
    FakeModels,
    audit_trail,
    paystub,
)
from tests.unit.step6 import seed_embed_model
from tests.unit.test_api_step6 import World, fresh_batch, register, upload_scan, w  # noqa: F401
from tests.unit.test_worker_stage2 import make, unique

pytestmark = requires_db

MARKER = "OCELOTHARBOR"
SSN = "987-65-4329"


def answers(call: Call) -> dict[str, Any]:
    """A loan application's fields, with a marker in the values, a masked one, an invented
    one and one the model was unsure of."""

    def one(name: str, value: str, quote: str, confidence: float = 0.95) -> dict[str, Any]:
        return {"name": name, "value": value, "page": 1, "confidence": confidence, "quote": quote}

    return {
        "fields": [
            one("applicant_name", f"{MARKER} Testperson", f"Borrower: {MARKER} Testperson"),
            one("applicant_ssn", SSN, f"SSN: {SSN}"),
            one("loan_amount", "250000.00", "Amount: $250,000.00", confidence=0.4),
            one("employer_name", f"{MARKER} Invented Corp", "Employer: nothing on the page"),
        ]
    }


@pytest.fixture(scope="module")
def extracted(w: World, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:  # noqa: F811
    """One document of tenant A, processed through steps 6 to 8."""
    from assay_workers import steps
    from assay_workers.sandbox import jobs
    from assay_workers.sandbox.runner import InspectResult
    from assay_workers.worker import db as worker_db
    from assay_workers.worker import run as worker_run
    from assay_workers.worker.db import Job

    pages = make.package("Package A", f"{MARKER} Testperson", "TEST-API", unique())
    pages[0].append(f"SSN: {SSN}")
    body: bytes = make.pdf(pages)
    batch = fresh_batch(w, "a-admin2", "Extracted")
    [registered] = register(w, batch["id"], [("Extracted.pdf", body)], "a-admin2").json()["files"]
    upload_scan(w, "a", registered, body)
    w.req("POST", f"/api/batches/{batch['id']}/close", "a-admin2")
    tenant, document = w.db.tenants["a"], uuid.UUID(registered["id"])
    deps = steps.Deps(engine=w.db.app_tenant, storage=w.storage)
    event = {"tenant_id": str(tenant), "document_id": str(document)}
    assert steps.handle({"step": "fingerprint", **event}, deps) == {"outcome": "continue"}
    claim = steps.handle({"step": "claim", **event}, deps)
    job = Job(document_id=document, attempt=claim["attempt"], token=claim["token"])
    engine = worker_db.bound_engine(w.db.worker_connection, job)
    # Step 10 (stage 4b) needs the catalog's embedding model.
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
                # Step 10 (stage 4b): a stand-in embedding model.
                embedder=FakeEmbedder(),
                embed=EMBED,
            ),
        )
    finally:
        engine.dispose()
    assert outcome == "continue"
    assert steps.handle({"step": "release", **event}, deps) == {"worker_started": True}
    return {"id": registered["id"], "batch_id": batch["id"], "tenant": tenant}


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_the_tenants_panel_shows_each_forms_fields_with_page_and_confidence(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
    sub: str,
) -> None:
    """Owner's decision 6: tenant admins and tenant users alike."""
    response = w.req("GET", f"/api/documents/{extracted['id']}", sub)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(p["form_type"], p["start_page"], p["method"]) for p in body["parts"]] == [
        ("loan_application", 1, "rule"),
        ("paystub", 2, "rule"),
        ("audit_trail", 3, "rule"),
    ]
    assert body["forms_found"] == 3
    loan = {f["field"]: f for f in body["fields"] if f["part"] == 0}
    assert loan["applicant_name"] == {
        "part": 0,
        "field": "applicant_name",
        "value": f"{MARKER} Testperson",
        "masked": False,
        "page": 1,
        "confidence": 0.95,
        "grounded": True,
        "text_layer_match": None,
        "as_written": False,  # approved by the owner on 2026-11-30 (decision 6)
        # Owner, 2026-12-01: whether the looser grounding check found the value.
        "grounded_loosely": False,
        # Owner, 2026-12-01: whether the parts of a long form gave different values for it.
        "parts_disagreed": False,
        # Owner, 2026-12-03: which rule refused a value that is not grounded. None here.
        "not_grounded_why": None,
        # Owner, 2026-12-04: the quote was found as written, on the page the model cited.
        "quote_by_words": False,
        "page_cited": None,
    }
    # A sensitive value: its last four characters, and marked as such. The whole value is in
    # no response at all.
    assert (loan["applicant_ssn"]["value"], loan["applicant_ssn"]["masked"]) == ("4329", True)
    assert SSN not in response.text and "987654329" not in response.text
    # The flags the panel shows: not grounded, and below the threshold the fields were held to.
    assert loan["employer_name"]["grounded"] is False
    assert loan["loan_amount"]["confidence"] == 0.4 and body["low_confidence_below"] == 0.7
    assert len([f for f in body["fields"] if f["part"] == 1]) == 7  # the paystub's
    # The audit trail: its envelope ID as a field, its signer and signing event.
    [envelope] = [f for f in body["fields"] if f["part"] == 2]
    assert envelope["field"] == "envelope_id" and envelope["grounded"] is True
    assert body["signers"] == [
        {
            "name": f"{MARKER} Testperson",
            "email": "signer@example.test",
            "signed_at": "2026-11-02T14:05:00Z",
            # Owner, 2026-12-01: the pages carry no stamp, so nothing was held to the trail.
            "stamp": None,
            "stamp_time_differs": False,
        }
    ]
    assert body["signing_events"] == [
        {
            "signer": 0,
            "event": "Signed",
            "occurred_at": "2026-11-02T14:05:00Z",
            "ip_address": "198.51.100.7",
            "auth_method": "email",
        }
    ]
    assert dt.datetime.fromisoformat(body["signers"][0]["signed_at"]).tzinfo is not None


def test_the_signature_line_says_no_check_was_made(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
) -> None:
    """Until the signature check's sandbox job exists, the document has no `signature_check`
    row: the API says `not_checked`, never one of the check's own results."""
    body = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()
    # `why` (owner, 2026-12-03): the check's reason as a code, where it gave one.
    assert body["signature"] == {"state": "not_checked", "signatures": 0, "why": None}
    row = w.db.row(
        "SELECT count(*) FROM assay.signature_check WHERE document_id = %s", extracted["id"]
    )
    assert row == (0,)
    # A row that a later check writes is what the line then shows, by its own result.
    for result, intact in (("not_modified", True), ("modified", False), ("none", None)):
        w.db.execute("DELETE FROM assay.signature_check WHERE document_id = %s", extracted["id"])
        w.db.execute(
            "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, result, "
            "signatures) VALUES (%s, %s, 1, %s, %s, 1)",
            extracted["tenant"],
            extracted["id"],
            intact,
            result,
        )
        body = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()
        assert body["signature"] == {"state": result, "signatures": 1, "why": None}
    w.db.execute("DELETE FROM assay.signature_check WHERE document_id = %s", extracted["id"])


def test_a_document_with_no_stage_3b_content_has_no_signature_line_and_no_fields(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
) -> None:
    """A document whose content pointer names no attempt (one still in progress, or one
    processed before stage 3b) shows nothing of steps 7 and 8."""
    saved = w.db.row(
        "SELECT content_attempt, text_version_id, fields_version_id FROM assay.documents "
        "WHERE id = %s",
        extracted["id"],
    )
    assert saved is not None
    w.db.execute(
        "UPDATE assay.documents SET content_attempt = NULL, text_version_id = NULL, "
        "fields_version_id = NULL WHERE id = %s",
        extracted["id"],
    )
    try:
        body = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()
        assert body["signature"] is None and body["low_confidence_below"] is None
        assert body["fields"] == [] and body["signers"] == [] and body["signing_events"] == []
        assert body["parts"] == [] and body["forms_found"] == 0
    finally:
        w.db.execute(
            "UPDATE assay.documents SET content_attempt = %s, text_version_id = %s, "
            "fields_version_id = %s WHERE id = %s",
            *saved,
            extracted["id"],
        )


def test_the_tenants_step_lines_have_counts_and_the_reasons_for_review(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
) -> None:
    events = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()["events"]
    by_step = {e["step"]: e for e in events if e["status"] == "continue"}
    assert by_step["split"]["summary"] == {
        "parts": 3,
        "signers": None,
        "signing_events": None,
        "fields": None,
        "fields_flagged": None,
        "model_calls": 0,
        "model_retries": 0,
        "review_reasons": 0,
        "chunks": None,  # stage 4b: the Search index step's count, on that step alone
        "stamps": None,  # migration 0019: the signers step's count, on that step alone
        "review": [],
        "notes": [],  # E: approved by the owner on 2026-11-30
        "text_reused": False,
    }
    signers = by_step["signers"]["summary"]
    assert (signers["signers"], signers["signing_events"], signers["model_calls"]) == (1, 1, 1)
    extract = by_step["extract"]["summary"]
    # I, J, K: approved by the owner on 2026-11-30. The field of low confidence is a note:
    # not counted as "to check", not a reason for review, and in a list of its own.
    assert (extract["fields"], extract["fields_flagged"], extract["model_calls"]) == (11, 1, 2)
    # The reasons, as codes the portal puts into words; the tenant sees which.
    assert extract["review"] == ["ungrounded_value"]
    assert extract["notes"] == ["low_confidence"]
    assert extract["review_reasons"] == 1
    # A step of an earlier stage has no summary; the Text line says it was not reused.
    assert by_step["inspect"]["summary"] is None and by_step["text"]["summary"] is None
    # Nothing else of an event's detail: no version ID, no threshold.
    text = str(events)
    for hidden in ("version_id", "field_threshold", "pages_by_rule", "values_dropped"):
        assert hidden not in text


def test_another_tenant_cannot_see_the_document(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
) -> None:
    assert w.req("GET", f"/api/documents/{extracted['id']}", "b-admin").status_code == 404


# An ID and a time, as the API writes them: random digits, where four of them can read like
# anything.
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?")


def outside_ids_and_times(text: str) -> str:
    """`text` with every ID and every time taken out (owner, 2026-12-04). Each one that is
    skipped must read as an ID or as a time: nothing else is left out of the search."""
    for found in _ID.findall(text):
        assert str(uuid.UUID(found)) == found.lower(), found
    for found in _TIME.findall(text):
        moment = dt.datetime.fromisoformat(found.replace(" ", "T"))
        assert 2020 <= moment.year <= 2100, found
    return _TIME.sub(" ", _ID.sub(" ", text))


def test_only_an_id_or_a_time_is_left_out_of_the_search() -> None:
    known = str(uuid.uuid4())
    said = f'{{"id": "{known}", "at": "2026-12-04T03:38:31.432967+00:00", "size": 4329}}'
    kept = outside_ids_and_times(said)
    assert known not in kept and "432967" not in kept
    # A number that is neither stays, and is found.
    assert "4329" in kept
    assert outside_ids_and_times("2026-12-04 03:38:31Z,432967") == " ,432967"
    # Something shaped like a time that is no time is not skipped quietly.
    with pytest.raises(ValueError):
        outside_ids_and_times("2026-13-45T03:38:31")


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_no_master_route_shows_an_extracted_value(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
    sub: str,
) -> None:
    """Owner's decisions 6 and 10: master views show counts only. The values, the form types,
    the field names, the signer and the reasons' codes are in no master response; the counts
    are."""
    tenant = extracted["tenant"]
    detail = w.req("GET", f"/api/admin/ingestion/{extracted['id']}", sub)
    assert detail.status_code == 200, detail.text
    by_step = {e["step"]: e for e in detail.json()["events"] if e["status"] == "continue"}
    assert by_step["split"]["counts"] == {
        "parts": 3,
        "signers": None,
        "signing_events": None,
        "fields": None,
        "fields_flagged": None,
        "model_calls": 0,
        "model_retries": 0,
        "review_reasons": 0,
        "chunks": None,  # stage 4b: the Search index step's count, on that step alone
        "stamps": None,  # migration 0019: the signers step's count, on that step alone
    }
    assert by_step["signers"]["counts"]["signers"] == 1
    assert by_step["extract"]["counts"]["fields"] == 11
    # L: approved by the owner on 2026-11-30. The master view counts reasons for review,
    # and a note is not one.
    assert by_step["extract"]["counts"]["review_reasons"] == 1
    assert "review" not in by_step["extract"] and "summary" not in by_step["extract"]

    responses = [
        detail,
        w.req("GET", f"/api/admin/ingestion?tenant_id={tenant}", sub),
        w.req("GET", "/api/admin/ingestion", sub),
        w.req("GET", "/api/admin/ingestion?format=csv", sub),
        w.req("GET", "/api/admin/tenants", sub),
        w.req("GET", f"/api/admin/tenants/{tenant}/admins", sub),
        w.req("GET", f"/api/admin/tenants/{tenant}/models", sub),
        w.req("GET", "/api/me", sub),
        w.req("GET", "/api/admin/audit", sub),
        w.req("GET", "/api/admin/audit?format=csv", sub),
    ]
    for response in responses:
        assert response.status_code == 200, (response.request.url, response.text)
        text = response.text
        # The last four characters of a made-up number: looked for outside IDs and times
        # (owner, 2026-12-04). One run's response held those four digits in an ID or a
        # time, and the test failed by chance. Every other value is looked for everywhere.
        assert "4329" not in outside_ids_and_times(text), (str(response.request.url), "4329")
        for hidden in (
            MARKER,
            "signer@example.test",
            "applicant_name",
            "loan_application",
            "low_confidence",
            "ungrounded_value",
            str(uuid.uuid5(uuid.NAMESPACE_URL, "TEST-API")),
        ):
            assert hidden not in text, (str(response.request.url), hidden)
    # And the tenant's own routes are not theirs to call.
    assert w.req("GET", f"/api/documents/{extracted['id']}", sub).status_code in (403, 404)


def test_review_codes_and_counts_are_shown_only_if_they_are_what_they_should_be(
    w: World,  # noqa: F811
    extracted: dict[str, Any],
) -> None:
    """An event's detail is written by the worker, but the API still shows of it only what
    looks like a count or a code."""
    import json

    w.db.execute(
        "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, attempt) "
        "VALUES (%s, %s, 'extract', 'continue', %s, 1)",
        extracted["tenant"],
        extracted["id"],
        json.dumps(
            {
                "fields": "many",
                "fields_flagged": -3,
                "model_calls": 2.5,
                "review": ["low_confidence", "Not A Code!", 7, {"x": 1}, "x" * 50],
            }
        ),
    )
    try:
        events = w.req("GET", f"/api/documents/{extracted['id']}", "a-user").json()["events"]
        last = [e for e in events if e["step"] == "extract"][-1]["summary"]
        assert (last["fields"], last["fields_flagged"], last["model_calls"]) == (None, None, None)
        assert last["review"] == ["low_confidence"] and last["review_reasons"] == 5
    finally:
        w.db.execute(
            "DELETE FROM assay.document_events WHERE document_id = %s AND step = 'extract' "
            "AND detail ->> 'fields' = 'many'",
            extracted["id"],
        )


def test_a_field_stored_as_the_page_writes_it_is_marked() -> None:
    """Owner, 2026-11-30 (decision 6): the panel marks the field a note applies to. The mark
    is worked out from the stored value and the form's own schema; nothing is stored for it."""
    from assay_api.routes.documents import _as_written

    assert _as_written("loan_application", "application_date", "03/04/2026", False)
    assert _as_written("loan_application", "loan_term_months", "360 months", False)
    assert _as_written("general_form", "date: Agreement date", "mid October", False)
    assert not _as_written("loan_application", "application_date", "2026-03-04", False)
    assert not _as_written("loan_application", "loan_amount", "250000.00", False)
    assert not _as_written("general_form", "amount: Monthly fee", "125.00", False)
    # Text, a code, a masked value, the audit trail's envelope ID, an unknown form or field.
    assert not _as_written("loan_application", "applicant_name", "Jane Testperson", False)
    assert not _as_written("loan_application", "applicant_phone", "+1 404 555 0100", False)
    assert not _as_written("loan_application", "applicant_ssn", "4329", True)
    assert not _as_written("audit_trail", "envelope_id", "abc-123", False)
    assert not _as_written("loan_application", "no_such_field", "x", False)
    assert not _as_written("no_such_form", "loan_amount", "x", False)
    assert not _as_written("loan_application", "loan_amount", None, False)


def test_a_steps_notes_are_in_its_summary_apart_from_its_reasons() -> None:
    """Owner, 2026-11-30: notes have a list of their own. An event written before that has
    all its codes in `review` and no notes, until the document is processed again."""
    from types import SimpleNamespace

    from assay_api import ingestion_read
    from assay_api.routes.documents import _summary

    counts = dict.fromkeys((key for key, _steps in ingestion_read.STEP_COUNTS))

    def row(**given: Any) -> SimpleNamespace:
        base = {"review_reasons": None, "step": "extract", "review": None, "notes": None}
        return SimpleNamespace(**{**counts, **base, "text_reused": False, **given})

    new = _summary(row(fields=3, review=["ungrounded_value"], notes=["low_confidence", "No!", 7]))
    assert new is not None
    assert (new.review, new.notes) == (["ungrounded_value"], ["low_confidence"])
    old = _summary(row(fields=3, review=["empty_form", "low_confidence"]))
    assert old is not None and (old.review, old.notes) == (["empty_form", "low_confidence"], [])
    only = _summary(row(notes=["empty_form"]))
    assert only is not None and only.notes == ["empty_form"]
    assert _summary(row()) is None
    assert " AS notes" in ingestion_read.tenant_summary_sql("detail")
