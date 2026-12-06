"""The tenant's document panel says which sources of signing information were found in a PDF,
and shows the signature stamps on its pages (owner, 2026-12-01 and 2026-12-02), through the
API, against a real PostgreSQL.

- `signing_sources`: the audit trail and the stamps, each with its state. A document processed
  before stamps were read says `not_read`, never `none`.
- `stamps`: what the pages show, one entry for each name and time, with its pages. Never a
  signer: `signers` is the audit trail's alone.
- A signer and a stamp that disagree are marked.
- Master routes see a count of stamps and nothing else of them: no name, no time, no ID. No
  export has a stamp.
"""

from __future__ import annotations

import functools
import json
import uuid
from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.stage2 import SETTINGS, InProcessPages, NoOcr
from tests.unit.stage3 import EMBED, EXTRACT, Call, FakeEmbedder, reads_the_package
from tests.unit.step6 import seed_embed_model
from tests.unit.test_api_step6 import World, fresh_batch, register, upload_scan, w  # noqa: F401
from tests.unit.test_worker_stage2 import make, unique
from tests.unit.test_worker_stamps_step import every_signer

pytestmark = requires_db

WRITTEN = "Nov 2, 2026 09:05 EST"
AT = "2026-11-02T14:05:00Z"
# In a stamp's name on one page: no master route and no export may carry it.
MARKER = "Quollvelvet"
# The batch's own ID, kept beside the documents' by a key no file is named.
BATCH = "__batch__"
# The applicant of the one document from whose audit trail the stand-in model reads no signer.
UNREAD = "Nia Testperson"


def signers_read(call: Call) -> dict[str, Any]:
    """A careful model, but for one certificate: from that one it reads no signer at all."""
    if any(UNREAD in page for page in call.pages.values()):
        return {"envelope_id": "", "signers": [], "events": []}
    return every_signer(call)


def pages_of() -> dict[str, list[list[str]]]:
    plain = make._package(make.NOTE, "Package P", "Jan Testperson", "TEST-P")
    marked = make.stamped_package(
        "K",
        "Jon Testperson",
        None,
        [f"X {make.stamp(MARKER + ' Testperson')}   Date: 11/02/2026"],
        ["Employee signature: on file"],
    )
    return {
        "agree": make.stamps_agree_pages(),
        "other name": make.stamp_other_name_pages(),
        "hour apart": make.stamp_hour_apart_pages(),
        "stamps only": make.stamps_only_pages(),
        "envelope differs": make.envelope_differs_pages(),
        "without stamp": make.without_stamp_pages(),
        # File 28's pages under another name: its trail gives no signer (`signers_read`).
        "no signer read": make.stamps_agree_pages("0NS", UNREAD),
        "trail only": plain,
        "neither": plain[:2],
        # As "trail only", processed "before stamps were read": its event is then made to
        # look like one written before this change.
        "before stamps": make._package(make.NOTE, "Package B", "Bea Testperson", "TEST-B"),
        "marked": marked,
    }


@pytest.fixture(scope="module")
def documents(w: World, tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:  # noqa: F811
    from assay_workers import steps
    from assay_workers.sandbox import jobs
    from assay_workers.sandbox.runner import InspectResult
    from assay_workers.worker import db as worker_db
    from assay_workers.worker import run as worker_run
    from assay_workers.worker.db import Job

    bodies = {name: make.pdf(make._with_run(pages, unique())) for name, pages in pages_of().items()}
    batch = fresh_batch(w, "a-admin2", "Stamps")
    files = [(f"{name}.pdf", body) for name, body in bodies.items()]
    registered = register(w, batch["id"], files, "a-admin2").json()["files"]
    by_name = {entry["name"].removesuffix(".pdf"): entry for entry in registered}
    for name, body in bodies.items():
        upload_scan(w, "a", by_name[name], body)
    w.req("POST", f"/api/batches/{batch['id']}/close", "a-admin2")
    tenant = w.db.tenants["a"]
    deps = steps.Deps(engine=w.db.app_tenant, storage=w.storage)
    seed_embed_model(w.db)
    for name in bodies:
        document = uuid.UUID(by_name[name]["id"])
        event = {"tenant_id": str(tenant), "document_id": str(document)}
        assert steps.handle({"step": "fingerprint", **event}, deps) == {"outcome": "continue"}
        claim = steps.handle({"step": "claim", **event}, deps)
        job = Job(document_id=document, attempt=claim["attempt"], token=claim["token"])
        engine = worker_db.bound_engine(w.db.worker_connection, job)
        try:
            outcome = worker_run.run(
                job,
                worker_run.Deps(
                    engine=engine,
                    storage=functools.partial(w.storage.worker, tenant, document),
                    inspect=lambda path: InspectResult.model_validate(jobs.inspect(path)),
                    work_dir=tmp_path_factory.mktemp("worker"),
                    pages=InProcessPages(),
                    ocr=NoOcr(),
                    text=SETTINGS,
                    models=reads_the_package(record_signing=signers_read),
                    extract=EXTRACT,
                    embedder=FakeEmbedder(),
                    embed=EMBED,
                ),
            )
        finally:
            engine.dispose()
        assert outcome == "continue", name
        assert steps.handle({"step": "release", **event}, deps) == {"worker_started": True}
    # A document processed before stamps were read: its signers event has no count of them.
    w.db.execute(
        "UPDATE assay.document_events SET detail = detail - 'stamps' - 'stamp_pages' "
        "- 'stamps_compared' - 'stamp_pages_unread' - 'envelope_stamps' "
        "WHERE document_id = %s AND step = 'signers'",
        uuid.UUID(by_name["before stamps"]["id"]),
    )
    return {name: str(entry["id"]) for name, entry in by_name.items()} | {BATCH: batch["id"]}


def panel(w: World, documents: dict[str, str], name: str, sub: str = "a-admin") -> dict[str, Any]:  # noqa: F811
    response = w.req("GET", f"/api/documents/{documents[name]}", sub)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def sources(**changes: Any) -> dict[str, Any]:
    return {
        "audit_trail": "not_found",
        "audit_trail_pages": [],
        "stamps": "none",
        "stamp_count": 0,
        "stamp_pages": [],
        "pages_unread": 0,
        "compared": False,
        "envelope": None,
        "envelope_pages": [],
    } | changes


def stamp(name: str, pages: list[int], comparison: str | None, **changes: Any) -> dict[str, Any]:
    return {
        "name": name,
        "time_written": WRITTEN,
        "time": AT,
        "pages": pages,
        "platform": "acrobat_sign",
        "comparison": comparison,
        "text_layer_match": None,
    } | changes


TRAIL = {"audit_trail": "found", "audit_trail_pages": [3]}


# --- The four cases -------------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_an_audit_trail_and_stamps_that_agree(
    w: World,  # noqa: F811
    documents: dict[str, str],
    sub: str,
) -> None:
    body = panel(w, documents, "agree", sub)
    assert body["status"] == "ready"
    assert body["signing_sources"] == sources(
        **TRAIL, stamps="found", stamp_count=2, stamp_pages=[1, 2], compared=True
    )
    # The same name and time on two pages is one entry, with its pages.
    assert body["stamps"] == [stamp("Mia Testperson", [1, 2], "agrees")]
    # The signer is the audit trail's, with the trail's own time (14:06), and a stamp was
    # found for them. A stamp is not a signer: there is one signer, not three.
    assert body["signers"] == [
        {
            "name": "Mia Testperson",
            "email": "signer@example.test",
            "signed_at": "2026-11-02T14:06:00Z",
            "stamp": "found",
            "stamp_time_differs": False,
        }
    ]
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["stamps"] == 2 and signers["summary"]["review"] == []


def test_an_audit_trail_only(w: World, documents: dict[str, str]) -> None:  # noqa: F811
    body = panel(w, documents, "trail only")
    assert body["signing_sources"] == sources(**TRAIL)
    assert body["stamps"] == []
    # Nothing was compared: the signer carries no word about stamps.
    assert [(s["name"], s["stamp"], s["stamp_time_differs"]) for s in body["signers"]] == [
        ("Jan Testperson", None, False)
    ]
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["stamps"] == 0


def test_stamps_only(w: World, documents: dict[str, str]) -> None:  # noqa: F811
    body = panel(w, documents, "stamps only")
    assert body["status"] == "ready"
    assert body["signing_sources"] == sources(stamps="found", stamp_count=3, stamp_pages=[1, 2])
    assert body["stamps"] == [
        stamp("Roy Testperson", [1, 2], None),
        # A zone that is not read: the time as the page writes it, and no instant.
        stamp("Kit Example", [2], None, time_written="Nov 2, 2026 15:05 CET", time=None),
    ]
    # Stamps are never signers.
    assert body["signers"] == [] and body["signing_events"] == []


def test_neither(w: World, documents: dict[str, str]) -> None:  # noqa: F811
    body = panel(w, documents, "neither")
    assert body["signing_sources"] == sources()
    assert body["stamps"] == [] and body["signers"] == []


def test_a_document_processed_before_stamps_were_read_says_not_read_and_never_none(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    body = panel(w, documents, "before stamps")
    assert body["signing_sources"] == sources(**TRAIL, stamps="not_read")
    assert body["stamps"] == []
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["stamps"] is None


# --- Each disagreement, marked on its row ---------------------------------------------------------


def test_a_stamp_that_names_someone_else_is_marked_and_the_document_needs_review(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    body = panel(w, documents, "other name")
    assert body["status"] == "needs_review"
    assert body["signing_sources"] == sources(
        **TRAIL, stamps="found", stamp_count=2, stamp_pages=[1, 2], compared=True
    )
    assert body["stamps"] == [
        stamp("Ned Testperson", [1], "agrees"),
        stamp(
            "Rex Otherperson",
            [2],
            "who",
            time_written="Nov 2, 2026 09:07 EST",
            time="2026-11-02T14:07:00Z",
        ),
    ]
    assert [s["name"] for s in body["signers"]] == ["Ned Testperson"]
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["review"] == ["signers_disagree"]


def test_a_stamp_an_hour_from_the_trail_is_marked_on_the_stamp_and_on_the_signer(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    body = panel(w, documents, "hour apart")
    assert body["status"] == "needs_review"
    assert body["stamps"] == [
        stamp(
            "Peg Testperson",
            [1],
            "when",
            time_written="Nov 2, 2026 10:05 EST",
            time="2026-11-02T15:05:00Z",
        )
    ]
    # The signer keeps the trail's time, and is marked.
    assert body["signers"] == [
        {
            "name": "Peg Testperson",
            "email": "signer@example.test",
            "signed_at": "2026-11-02T14:05:00Z",
            "stamp": "found",
            "stamp_time_differs": True,
        }
    ]
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["review"] == ["signing_times_disagree"]


def test_stamps_beside_a_trail_that_names_no_signer_are_not_compared(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    """Owner, 2026-12-02: no stamp is then a disagreement on who signed. The stamps are said
    as not compared, and the reasons already raised for the trail are the only ones."""
    body = panel(w, documents, "no signer read")
    assert body["signing_sources"] == sources(
        **TRAIL, stamps="found", stamp_count=2, stamp_pages=[1, 2], compared=False
    )
    assert body["stamps"] == [stamp(UNREAD, [1, 2], None)]
    assert body["signers"] == [] and body["signing_events"] == []
    assert body["status"] == "needs_review"
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["review"] == ["no_signer_read", "no_signing_event_read"]
    assert signers["summary"]["stamps"] == 2


def test_a_signer_with_no_stamp_is_marked_as_a_note_and_the_document_is_ready(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    body = panel(w, documents, "without stamp")
    assert body["status"] == "ready"
    assert [(s["name"], s["stamp"], s["stamp_time_differs"]) for s in body["signers"]] == [
        ("Tad Testperson", "found", False),
        ("Una Testperson", "not_found", False),
    ]
    assert body["stamps"] == [stamp("Tad Testperson", [1], "agrees")]
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["review"] == []


def test_an_envelope_stamp_that_is_not_the_certificates(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    body = panel(w, documents, "envelope differs")
    assert body["status"] == "needs_review"
    assert body["signing_sources"] == sources(**TRAIL, envelope="differs", envelope_pages=[1, 2])
    # An envelope stamp is no signature stamp: the stamps' table has none.
    assert body["stamps"] == []
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["summary"]["review"] == ["envelope_ids_disagree"]
    # The identifier itself is not in the panel's answer beyond the audit trail's own field.
    other = make.envelope_differs_pages()[0][0].removeprefix("Envelope ID: ")
    assert other not in json.dumps(body)


# --- Another tenant, and the master roles ---------------------------------------------------------


def test_another_tenant_sees_nothing_of_it(w: World, documents: dict[str, str]) -> None:  # noqa: F811
    for sub in ("b-admin", "b-user"):
        response = w.req("GET", f"/api/documents/{documents['agree']}", sub)
        assert response.status_code == 404


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_a_master_role_sees_a_count_of_stamps_and_no_name_time_or_comparison(
    w: World,  # noqa: F811
    documents: dict[str, str],
    sub: str,
) -> None:
    for name, count in (("marked", 1), ("other name", 2), ("neither", 0)):
        response = w.req("GET", f"/api/admin/ingestion/{documents[name]}", sub)
        assert response.status_code == 200, response.text
        body = response.json()
        [signers] = [
            e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"
        ]
        assert signers["counts"]["stamps"] == count
        said = json.dumps(body)
        for word in (MARKER, "Testperson", "Otherperson", "09:05", "acrobat", "who", "disagree"):
            assert word not in said, (name, word)
        # Counts only: the step's own keys are numbers.
        assert set(signers["counts"]) >= {"signers", "signing_events", "stamps"}
        assert all(value is None or type(value) is int for value in signers["counts"].values())
    # A document processed before stamps were read: no count, not zero.
    body = w.req("GET", f"/api/admin/ingestion/{documents['before stamps']}", sub).json()
    [signers] = [e for e in body["events"] if e["step"] == "signers" and e["status"] == "continue"]
    assert signers["counts"]["stamps"] is None
    # No master route takes the tenant's own.
    assert w.req("GET", f"/api/documents/{documents['marked']}", sub).status_code == 403


def test_no_listing_and_no_export_has_a_stamps_name(
    w: World,  # noqa: F811
    documents: dict[str, str],
) -> None:
    """A stamp's name is a value from the page (owner, 2026-12-02). No export holds it: the
    tenant's history and its CSV, and the master's history and its CSV, are searched for a
    name that is on one page and nowhere else."""
    assert MARKER in json.dumps(panel(w, documents, "marked")["stamps"])
    batch = f"batch_id={documents[BATCH]}"
    # The tenant's views name the file; the master's name the document by its ID.
    for sub, path, has in (
        ("a-admin", f"/api/documents?{batch}", "marked.pdf"),
        ("a-admin", f"/api/documents?format=csv&{batch}", "marked.pdf"),
        ("a-user", f"/api/documents?format=csv&{batch}", "marked.pdf"),
        ("m-user", f"/api/admin/ingestion?{batch}", documents["marked"]),
        ("m-user", f"/api/admin/ingestion?format=csv&{batch}", documents["marked"]),
        ("m-admin", f"/api/admin/ingestion?format=csv&{batch}", documents["marked"]),
    ):
        response = w.req("GET", path, sub)
        assert response.status_code == 200, (path, response.text)
        # The document is in the listing, so the search below is of something.
        assert has in response.text, path
        assert MARKER not in response.text, path
        assert WRITTEN not in response.text, path
