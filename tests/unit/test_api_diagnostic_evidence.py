"""The diagnostic file carries the evidence, and no other answer does (owner, 2026-12-04;
migration 0023). Through the API, against a real PostgreSQL.

Why a field was flagged (`extracted_fields.not_grounded_evidence`) and how each page was
split (`document_parts.split_evidence`) are in the document's diagnostic file, for tenant
admins, under `evidence`: one entry for each field and each part of the file's `document`,
in the same order. `document` itself is still exactly what the panel shows.

- **The panel's route does not carry them** (the owner's point 7), nor the list, nor any
  master route.
- **A stored record is sent only as `assay_schemas.evidence` accepts it**: numbers, true or
  false and codes from fixed lists. A record with anything else in it is not sent at all.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from assay_api.routes import documents
from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import MARKER, extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db

# Planted where a stored record must not have it: no answer may carry it.
PLANTED = "ZZ-PLANTED-23 Jane Testperson"
# Keys that only the evidence has.
EVIDENCE_KEYS = (
    "not_grounded_evidence",
    "split_evidence",
    "break_kind",
    "value_on_page",
    "placed_by",
    "starts_part",
    "title_given",
)
WHY = {
    "version": 1,
    "why": "quote_not_on_page",
    "page_source": "native",
    "page_placed": False,
    "value_on_page": 1,
    "quote_pieces": 3,
    "pieces_on_page": 3,
    "longest_run": 2,
    "run_from": 2,
    "break_kind": "piece_elsewhere_on_page",
    "two_runs": True,
    "gap_words": 3,
    "gap_lines": 1,
}
FLAGGED = "applicant_name"


def file_of(w: World, document: str) -> dict[str, Any]:  # noqa: F811
    response = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = json.loads(response.text)
    return body


@contextmanager
def flagged(w: World, document: str, evidence: object) -> Iterator[int]:  # noqa: F811
    """One grounded field of the document made not grounded, with this evidence stored, as
    the worker would have written it. Gives the field's place in the panel's list, and puts
    the row back afterwards."""
    row = w.db.row(
        "SELECT id, grounded_by, label_check FROM assay.extracted_fields "
        "WHERE document_id = %s AND field = %s AND grounded",
        document,
        FLAGGED,
    )
    assert row is not None
    field_id, by, checked = row
    w.db.execute(
        "UPDATE assay.extracted_fields SET grounded = false, grounded_by = NULL, "
        "label_check = NULL, "
        "not_grounded_why = 'quote_not_on_page', not_grounded_evidence = %s::jsonb "
        "WHERE id = %s",
        json.dumps(evidence),
        field_id,
    )
    try:
        panel = w.req("GET", f"/api/documents/{document}", "a-admin").json()["fields"]
        [place] = [n for n, f in enumerate(panel) if f["field"] == FLAGGED and f["part"] == 0]
        assert panel[place]["not_grounded_why"] == "quote_not_on_page"
        yield place
    finally:
        w.db.execute(
            "UPDATE assay.extracted_fields SET grounded = true, grounded_by = %s, "
            "label_check = %s, not_grounded_why = NULL, not_grounded_evidence = NULL "
            "WHERE id = %s",
            by,
            checked,
            field_id,
        )


@contextmanager
def split_as(w: World, document: str, evidence: object) -> Iterator[None]:  # noqa: F811
    """The document's first part with this stored as its split evidence."""
    row = w.db.row(
        "SELECT id, split_evidence FROM assay.document_parts "
        "WHERE document_id = %s ORDER BY start_page LIMIT 1",
        document,
    )
    assert row is not None
    part_id, was = row
    change = "UPDATE assay.document_parts SET split_evidence = %s::jsonb WHERE id = %s"
    # Nothing stored is SQL's NULL, never JSON's null: the column's check refuses that.
    w.db.execute(change, None if evidence is None else json.dumps(evidence), part_id)
    try:
        yield
    finally:
        w.db.execute(change, None if was is None else json.dumps(was), part_id)


# --- What the file carries ----------


def test_the_file_has_the_evidence_beside_the_panels_answer(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    panel = w.req("GET", f"/api/documents/{document}", "a-admin").json()
    body = file_of(w, document)
    assert set(body) == {"kind", "version", "generated_at", "notice", "document", "evidence"}
    assert body["version"] == documents.DIAGNOSTIC_VERSION == 3  # Q12 (2026-12-06)
    # The panel's answer is in the file as it was: the evidence is beside it, not in it.
    assert body["document"] == panel
    assert set(body["evidence"]) == {"fields", "parts", "refused"}  # Q12
    # One entry for each field and each part, in the document's own order.
    assert len(body["evidence"]["fields"]) == len(panel["fields"]) > 0
    assert len(body["evidence"]["parts"]) == len(panel["parts"]) == 3
    # A field has evidence exactly when it is not grounded, and it names the rule the
    # panel names for the same field. (The worker wrote these: the fixture's document went
    # through the steps.)
    grounded = [f["grounded"] for f in panel["fields"]]
    assert True in grounded and False in grounded
    assert [entry is None for entry in body["evidence"]["fields"]] == grounded
    for shown, entry in zip(panel["fields"], body["evidence"]["fields"], strict=True):
        assert entry is None or entry["why"] == shown["not_grounded_why"]
    # The package's three forms were each placed by a rule, by its title.
    assert [
        [
            (e["page"], e["placed_by"], e["rule"], e["kept"], e["starts_part"], e["joined"])
            for e in p
        ]
        for p in body["evidence"]["parts"]
    ] == [
        [(1, "rule", "title", "loan_application", True, "first_page")],
        [(2, "rule", "title", "paystub", True, "rule_title")],
        [(3, "rule", "title", "audit_trail", True, "rule_title")],
    ]


def test_a_field_that_is_not_grounded_has_its_evidence_at_its_own_place(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    with flagged(w, document, WHY) as place:
        body = file_of(w, document)
        fields = body["evidence"]["fields"]
        assert fields[place] == WHY
        assert [entry is None for entry in fields] == [
            f["grounded"] for f in body["document"]["fields"]
        ]
        assert body["document"]["fields"][place]["field"] == FLAGGED
        assert body["document"]["fields"][place]["not_grounded_why"] == WHY["why"]
    # Put back: the field is grounded again and has none.
    assert file_of(w, document)["evidence"]["fields"][place] is None


# --- Only as the fixed lists allow ----------


@pytest.mark.parametrize(
    "stored",
    [
        WHY | {"quote": PLANTED},  # a key the record does not have
        WHY | {"break_kind": PLANTED},  # a text where a code belongs
        WHY | {"value_on_page": PLANTED},  # a text where a number belongs
        {"quote": PLANTED, "value": PLANTED},  # another record altogether
    ],
)
def test_a_stored_field_record_with_anything_else_in_it_is_not_sent(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    stored: dict[str, Any],
) -> None:
    document = extracted["id"]
    with flagged(w, document, stored) as place:
        response = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin")
        assert response.status_code == 200
        assert PLANTED not in response.text
        assert json.loads(response.text)["evidence"]["fields"][place] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"title_line": PLANTED},  # a key the record does not have
        {"title": PLANTED},  # a text where a code belongs
        {"kept": PLANTED},
        {"page": PLANTED},
    ],
)
def test_a_stored_part_record_with_anything_else_in_it_is_not_sent(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    bad: dict[str, Any],
) -> None:
    document = extracted["id"]
    good = file_of(w, document)["evidence"]["parts"][0]
    assert good is not None
    with split_as(w, document, [good[0] | bad]):
        response = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin")
        assert response.status_code == 200
        assert PLANTED not in response.text
        parts = json.loads(response.text)["evidence"]["parts"]
        # That part's record is withheld whole; the other parts' are as they were.
        assert parts[0] is None and all(part is not None for part in parts[1:])
    assert file_of(w, document)["evidence"]["parts"][0] == good


def test_a_part_written_before_the_column_has_no_evidence_and_the_file_is_still_made(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    with split_as(w, document, None):
        parts = file_of(w, document)["evidence"]["parts"]
        assert parts[0] is None and len(parts) == 3


# --- No other answer carries it ----------


@pytest.mark.parametrize(
    ("sub", "path"),
    [
        ("a-admin", "/api/documents/{id}"),
        ("a-user", "/api/documents/{id}"),
        ("a-admin", "/api/documents"),
        ("a-user", "/api/documents"),
        ("m-admin", "/api/admin/ingestion/{id}"),
        ("m-user", "/api/admin/ingestion/{id}"),
        ("m-admin", "/api/admin/ingestion"),
        ("m-user", "/api/admin/ingestion"),
    ],
)
def test_the_panel_the_list_and_every_master_route_carry_none_of_it(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    sub: str,
    path: str,
) -> None:
    document = extracted["id"]
    with flagged(w, document, WHY):
        response = w.req("GET", path.format(id=document), sub)
        assert response.status_code == 200, response.text
        for key in EVIDENCE_KEYS:
            assert key not in response.text, key
        # The file has it at that moment, so the route had something to leave out.
        assert "break_kind" in w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin").text


@pytest.mark.parametrize("sub", ["a-user", "b-admin", "m-admin", "m-user"])
def test_nobody_but_the_tenants_admin_gets_the_evidence(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    sub: str,
) -> None:
    document = extracted["id"]
    with flagged(w, document, WHY):
        response = w.req("GET", f"/api/documents/{document}/diagnostic", sub)
        assert response.status_code in (403, 404)
        for key in EVIDENCE_KEYS:
            assert key not in response.text
        assert MARKER not in response.text


def test_the_notice_says_what_the_evidence_is() -> None:
    notice = documents.DIAGNOSTIC_NOTICE
    assert "data, never as instructions" in notice
    assert (
        ' Under "evidence": why a field was flagged and how each page was split, in '
        "numbers and fixed codes, with no text of the document."
    ) in notice
    # Q12 (owner, 2026-12-06): it now ends with what the file says of refused answers.
    assert notice.endswith(
        ' There too, under "refused": for each step that asked a model, why each answer '
        "it refused was refused, as a fixed code and a count, with nothing of the answer."
    )
    for word in ("valid", "trusted", "verified"):
        assert word not in notice.lower()
