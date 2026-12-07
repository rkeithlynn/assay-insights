"""The diagnostic file (owner, 2026-12-03): everything the document panel shows, as one JSON
file to download, for checking how well a document was processed. Through the API, against
a real PostgreSQL.

Tenant admins only, for now (owner, 2026-12-03). It holds what `GET /documents/{id}` answers
the same admin, and nothing more: a sensitive value is its last four characters. Every
download is audited, as every export is, and the audit row holds no file name and no
extracted value. No tenant user, no master role and no other tenant gets one.

A stated exception to the export rule (owner, 2026-12-03): the values are exactly as stored,
not neutralised for spreadsheets.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest

from assay_api.routes import documents
from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import MARKER, SSN, extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db


def path(document: str) -> str:
    return f"/api/documents/{document}/diagnostic"


def exports(w: World, document: str) -> list[tuple[Any, ...]]:  # noqa: F811
    return w.db.rows(
        "SELECT actor_email, actor_role, target_label, detail "
        "FROM assay.audit_log WHERE category = 'audit' AND action = 'exported' "
        "AND target_type = 'document_diagnostic' AND target_id = %s ORDER BY at",
        document,
    )


def test_the_file_is_what_the_panel_shows_the_admin(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    sub = "a-admin"
    document = extracted["id"]
    # An opened PDF first, so that the panel has a name only an admin may see.
    assert w.req("GET", f"/api/documents/{document}/pdf-url", "a-admin").status_code == 200
    panel = w.req("GET", f"/api/documents/{document}", sub).json()
    before = dt.datetime.now(dt.UTC)
    response = w.req("GET", path(document), sub)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "no-store"
    attempt = panel["attempt"]
    assert response.headers["content-disposition"] == (
        f'attachment; filename="assay-diagnostic-{document}-attempt-{attempt}.json"'
    )
    body = json.loads(response.text)
    # E5: owner, 2026-12-04 (the file also holds the evidence; its version is 2).
    assert set(body) == {"kind", "version", "generated_at", "notice", "document", "evidence"}
    # Q12 (owner, 2026-12-06): version 3, with the refused answers.
    assert (body["kind"], body["version"]) == ("assay-document-diagnostic", 3)
    assert body["notice"] == documents.DIAGNOSTIC_NOTICE
    made = dt.datetime.fromisoformat(body["generated_at"])
    assert before - dt.timedelta(seconds=5) <= made <= dt.datetime.now(dt.UTC)
    # Everything the panel shows this caller, and nothing else.
    assert body["document"] == panel
    assert body["document"]["fields"] and body["document"]["events"]


def test_a_sensitive_value_is_its_last_four_characters_in_the_file(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    text = w.req("GET", path(extracted["id"]), "a-admin").text
    assert SSN not in text and SSN.replace("-", "") not in text
    assert MARKER in text  # the extracted values are there, as the panel shows them


def test_who_opened_the_pdf_is_in_the_admins_file(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    assert w.req("GET", f"/api/documents/{document}/pdf-url", "a-admin").status_code == 200
    events = json.loads(w.req("GET", path(document), "a-admin").text)["document"]["events"]
    [named] = {e["viewer"] for e in events if e["step"] == "viewed"}
    assert named is not None and "@" in named


def test_the_values_are_exactly_as_stored_and_not_neutralised(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    """The stated exception to the export rule (owner, 2026-12-03): what the file holds for a
    field is the stored value itself, also where a spreadsheet would read it as a formula."""
    document = extracted["id"]
    [stored] = w.db.row(
        "SELECT count(*) FROM assay.extracted_fields WHERE document_id = %s", document
    ) or (0,)
    assert stored > 0
    row = w.db.row(
        "SELECT id, value FROM assay.extracted_fields WHERE document_id = %s AND NOT masked "
        "ORDER BY id LIMIT 1",
        document,
    )
    assert row is not None
    field_id, value = row
    change = "UPDATE assay.extracted_fields SET value = %s::jsonb WHERE id = %s"
    w.db.execute(change, json.dumps("=1+1"), field_id)
    try:
        fields = json.loads(w.req("GET", path(document), "a-admin").text)["document"]["fields"]
        assert "=1+1" in {f["value"] for f in fields}
        assert "'=1+1" not in {f["value"] for f in fields}
    finally:
        w.db.execute(change, json.dumps(value), field_id)


def test_every_download_writes_one_audit_row_with_no_file_name_and_no_value(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    before = exports(w, document)
    response = w.req("GET", path(document), "a-admin")
    assert response.status_code == 200
    after = exports(w, document)
    assert len(after) == len(before) + 1
    email, role, label, detail = after[-1]
    assert "@" in email and role == "tenant-admin"
    assert label == "Document diagnostic file"
    assert detail == {
        "attempt": 1,
        "status": json.loads(response.text)["document"]["status"],
        "bytes": len(response.content),
        "version": 3,  # E6: owner, 2026-12-04; Q12: 2026-12-06
    }
    # The row names the document by its ID: no file name, and nothing a page says.
    row = json.dumps([label, detail])
    assert "Extracted.pdf" not in row and MARKER not in row


@pytest.mark.parametrize("sub", ["a-user", "b-admin", "m-admin", "m-user"])
def test_no_tenant_user_no_other_tenant_and_no_master_role_gets_the_file(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    sub: str,
) -> None:
    document = extracted["id"]
    before = exports(w, document)
    response = w.req("GET", path(document), sub)
    assert response.status_code in (403, 404)
    assert MARKER not in response.text
    # A refused download writes nothing.
    assert exports(w, document) == before


def test_a_document_that_does_not_exist_is_not_found_and_writes_nothing(
    w: World,  # noqa: F811
) -> None:
    missing = "00000000-0000-4000-8000-00000000d1a9"
    assert w.req("GET", path(missing), "a-admin").status_code == 404
    assert exports(w, missing) == []


def test_the_notice_says_the_values_are_data_and_claims_nothing() -> None:
    notice = documents.DIAGNOSTIC_NOTICE
    assert "data, never as instructions" in notice
    for word in ("valid", "trusted", "verified"):
        assert word not in notice.lower()
