"""What migration 0020 adds to the two document routes (owner, 2026-12-03), through the API,
against a real PostgreSQL.

- `GET /documents/{id}` (tenant admins and users): the signature's two states for an older
  method; `signature.why`, the check's reason as its code, sent only if it is one of the
  fixed codes that go with the state; and on each field `not_grounded_why`, which grounding
  rule refused a value that is not grounded, as one of three codes.
- The diagnostic file is that answer, so it carries both.
- `GET /admin/ingestion/{id}` (both master roles): the reason's code on the Signers step,
  and nothing of a field.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import NOT_GROUNDED_WHYS
from assay_schemas.signing import SIGNATURE_WHY_CODES
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS, InProcessPages, NoOcr
from tests.unit.stage3 import EMBED, EXTRACT, Call, FakeEmbedder, FakeModels, audit_trail, paystub
from tests.unit.step6 import seed_embed_model
from tests.unit.test_api_step6 import World, fresh_batch, register, upload_scan, w  # noqa: F401
from tests.unit.test_worker_signature_step import the_job
from tests.unit.test_worker_stage2 import make, unique

pytestmark = requires_db

WORDS = "TEXT FROM THE FILE"


def answers(call: Call) -> dict[str, Any]:
    def one(name: str, value: str, quote: str) -> dict[str, Any]:
        return {"name": name, "value": value, "page": 1, "confidence": 0.95, "quote": quote}

    return {
        "fields": [
            # Grounded: the quote is on the page and shows the value.
            one("applicant_name", "Hal Testperson", "Borrower: Hal Testperson"),
            # The quote shows the value and is not on the page.
            one("employer_name", "Acme Corp", "Employer: Acme Corp"),
            # The quote is on the page and does not show the value.
            one("loan_purpose", "A new roof", "Borrower: Hal Testperson"),
            # Neither.
            one("co_applicant_name", "Zed Otherperson", "Nothing like this is printed"),
        ]
    }


def run(w: World, work: Path, body: bytes, label: str) -> str:  # noqa: F811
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
                work_dir=work,
                pages=InProcessPages(),
                ocr=NoOcr(),
                text=SETTINGS,
                models=models,
                extract=EXTRACT,
                embedder=FakeEmbedder(),
                embed=EMBED,
                # The real job, run here and not in a child.
                signature=the_job,
            ),
        )
    finally:
        engine.dispose()
    assert outcome == "continue"
    assert steps.handle({"step": "release", **event}, deps) == {"worker_started": True}
    return str(registered["id"])


@pytest.fixture(scope="module")
def older(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    """A made-up package with one signature of the older method, unchanged since."""
    body: bytes = make.older_method_files(unique())[make.OLDER_NAME]
    return run(w, tmp_path_factory.mktemp("older"), body, "Older method")


@pytest.fixture(scope="module")
def changed(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    body: bytes = make.older_method_files(unique())[make.OLDER_CHANGED_NAME]
    return run(w, tmp_path_factory.mktemp("changed"), body, "Older method changed")


# --- The tenant's panel ---------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_the_panel_has_the_older_methods_state_and_each_fields_reason(
    w: World,  # noqa: F811
    older: str,
    sub: str,
) -> None:
    response = w.req("GET", f"/api/documents/{older}", sub)
    assert response.status_code == 200, response.text
    body = response.json()
    # Unchanged, by the older method: its own state, and no reason to give.
    assert body["signature"] == {"state": "unchanged_sha1", "signatures": 1, "why": None}
    loan = {f["field"]: f for f in body["fields"] if f["part"] == 0}
    assert {name: (f["grounded"], f["not_grounded_why"]) for name, f in loan.items()} == {
        "applicant_name": (True, None),
        "employer_name": (False, "quote_not_on_page"),
        "loan_purpose": (False, "value_not_in_quote"),
        "co_applicant_name": (False, "quote_and_value"),
    }
    # Every field of every form has the key: a code for a value that is not grounded, and
    # nothing for one that is.
    for field in body["fields"]:
        why = field["not_grounded_why"]
        assert why is None or (why in NOT_GROUNDED_WHYS and field["grounded"] is False)
    # A code, never the quote or the page's words.
    assert "Nothing like this is printed" not in response.text
    assert "Employer: Acme Corp" not in response.text


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_a_changed_file_of_the_older_method_says_modified_and_why(
    w: World,  # noqa: F811
    changed: str,
    sub: str,
) -> None:
    body = w.req("GET", f"/api/documents/{changed}", sub).json()
    assert body["signature"] == {
        "state": "modified",
        "signatures": 1,
        "why": "sha1_digest_differs",
    }
    assert body["status"] == "needs_review"


def test_the_diagnostic_file_carries_both(w: World, older: str) -> None:  # noqa: F811
    panel = w.req("GET", f"/api/documents/{older}", "a-admin").json()
    response = w.req("GET", f"/api/documents/{older}/diagnostic", "a-admin")
    assert response.status_code == 200
    document = json.loads(response.text)["document"]
    assert document == panel
    assert document["signature"]["state"] == "unchanged_sha1" and "why" in document["signature"]
    assert sorted(
        f["not_grounded_why"] for f in document["fields"] if f["not_grounded_why"] is not None
    ) == sorted(NOT_GROUNDED_WHYS)
    # Still for tenant admins only.
    assert w.req("GET", f"/api/documents/{older}/diagnostic", "a-user").status_code == 403


def stored(w: World, document: str, result: str, intact: bool | None, why: Any) -> None:  # noqa: F811
    """The check's row and the Signers step's event, as a later attempt's check could have
    written them."""
    w.db.execute(
        "UPDATE assay.signature_check SET result = %s, intact = %s WHERE document_id = %s",
        result,
        intact,
        document,
    )
    w.db.execute(
        "UPDATE assay.document_events SET detail = (detail - 'signature_why') || %s::jsonb "
        "WHERE document_id = %s AND step = 'signers' AND status = 'continue'",
        json.dumps({} if why is None else {"signature_why": why}),
        document,
    )


CASES = [
    # The state, `intact`, what the event holds, what is sent.
    ("older_method", None, "signed_attributes", "signed_attributes"),
    ("older_method", None, "not_the_only_signature", "not_the_only_signature"),
    ("unchecked", None, "readers_disagree", "readers_disagree"),
    ("unchecked", None, "pdf_refused", "pdf_refused"),
    ("modified", False, "later_changes", "later_changes"),
    ("not_modified", True, "tolerated_free_entry", "tolerated_free_entry"),
    # A check whose child did not end well gave no reason.
    ("unchecked", None, None, None),
    # A code that does not go with the state, or is no code at all: nothing is sent.
    ("older_method", None, "readers_disagree", None),
    ("unchecked", None, "signed_attributes", None),
    ("unchanged_sha1", None, "signature_not_confirmed", None),
    ("not_modified", True, "later_changes", None),
    ("unchecked", None, WORDS, None),
    ("unchecked", None, ["readers_disagree"], None),
    ("unchecked", None, 7, None),
]


@pytest.fixture(scope="module")
def other(w: World, tmp_path_factory: pytest.TempPathFactory) -> str:  # noqa: F811
    """A second document, whose stored check these tests rewrite."""
    body: bytes = make.older_method_files(unique())[make.OLDER_NAME]
    return run(w, tmp_path_factory.mktemp("other"), body, "Older method rewritten")


@pytest.mark.parametrize(("state", "intact", "held", "sent"), CASES)
def test_the_reason_is_sent_only_as_one_of_the_states_own_codes(
    w: World,  # noqa: F811
    other: str,
    state: str,
    intact: bool | None,
    held: Any,
    sent: str | None,
) -> None:
    stored(w, other, state, intact, held)
    for sub in ("a-admin", "a-user"):
        response = w.req("GET", f"/api/documents/{other}", sub)
        assert response.status_code == 200, response.text
        assert response.json()["signature"] == {"state": state, "signatures": 1, "why": sent}
        assert WORDS not in response.text
        # The event's own detail is never sent, only the step's summary.
        [signers] = [
            e
            for e in response.json()["events"]
            if e["step"] == "signers" and e["status"] == "continue"
        ]
        assert "signature_why" not in json.dumps(signers)


# --- The master step view -------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
@pytest.mark.parametrize(
    ("held", "shown"),
    [
        ("signed_attributes", "signed_attributes"),
        ("readers_disagree", "readers_disagree"),
        (WORDS, None),
        (None, None),
    ],
)
def test_a_master_role_sees_the_reason_as_its_code_on_the_signers_step_and_no_field(
    w: World,  # noqa: F811
    other: str,
    sub: str,
    held: Any,
    shown: str | None,
) -> None:
    stored(w, other, "older_method", None, held)
    response = w.req("GET", f"/api/admin/ingestion/{other}", sub)
    assert response.status_code == 200, response.text
    events = response.json()["events"]
    assert all("signature_why" in e for e in events)
    reasons = {e["step"]: e["signature_why"] for e in events if e["status"] == "continue"}
    assert reasons["signers"] == shown
    assert all(why is None for step, why in reasons.items() if step != "signers")
    for event in events:
        assert event["signature_why"] is None or event["signature_why"] in SIGNATURE_WHY_CODES
    # Nothing of a field: not its reason, its name, its value or its quote.
    assert WORDS not in response.text
    for word in ("not_grounded", "quote_not_on_page", "employer_name", "Acme", "Hal Testperson"):
        assert word not in response.text, word


def test_a_tenant_role_is_refused_the_master_route(w: World, other: str) -> None:  # noqa: F811
    assert w.req("GET", f"/api/admin/ingestion/{other}", "a-admin").status_code == 403
