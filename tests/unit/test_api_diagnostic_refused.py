"""The refused answers in the document's diagnostic file (owner, 2026-12-05).

Each step that asks a model records how many answers it refused, by a fixed code
(`tests/unit/test_refused_answers.py`). The diagnostic file, for the tenant's admin, shows
it under `evidence.refused`: one entry for each such step of each attempt, in the events'
order. **Only as the fixed list of codes accepts it**: a stored count with anything else in
it is withheld whole, and no other answer carries any of it.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from assay_api.routes import documents
from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db

# Planted in a stored count that must not be sent.
PLANTED = "ZZ-REFUSED-05 Jane Testperson"


@contextmanager
def refused_as(w: World, document: str, step: str, value: object) -> Iterator[None]:  # noqa: F811
    """The step's result event with this stored as its count of refused answers."""
    row = w.db.row(
        "SELECT id, detail FROM assay.document_events WHERE document_id = %s AND step = %s "
        "AND status = 'continue' ORDER BY at DESC LIMIT 1",
        document,
        step,
    )
    assert row is not None
    event_id, was = row
    change = "UPDATE assay.document_events SET detail = %s::jsonb WHERE id = %s"
    w.db.execute(change, json.dumps(was | {"answers_refused": value}), event_id)
    try:
        yield
    finally:
        w.db.execute(change, json.dumps(was), event_id)


def file_of(w: World, document: str) -> dict[str, Any]:  # noqa: F811
    response = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = json.loads(response.text)
    return body


def test_the_file_says_what_each_step_refused_and_the_panel_does_not(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    body = file_of(w, document)
    assert body["version"] == documents.DIAGNOSTIC_VERSION == 3
    assert set(body["evidence"]) == {"fields", "parts", "refused"}
    # The worker wrote the fixture's events: each asking step says it refused nothing.
    assert body["evidence"]["refused"] == [
        {"attempt": 1, "step": step, "refused": []} for step in ("split", "signers", "extract")
    ]
    with refused_as(w, document, "extract", {"list_too_long": 1, "wrong_type": 2}):
        refused = file_of(w, document)["evidence"]["refused"]
        assert refused[-1] == {
            "attempt": 1,
            "step": "extract",
            "refused": [{"code": "list_too_long", "count": 1}, {"code": "wrong_type", "count": 2}],
        }
        # No other answer carries it: not the panel's, to anyone.
        panel = w.req("GET", f"/api/documents/{document}", "a-admin")
        assert "answers_refused" not in panel.text and "list_too_long" not in panel.text
        assert json.loads(panel.text) == file_of(w, document)["document"]
    assert '"refused"' in documents.DIAGNOSTIC_NOTICE


@pytest.mark.parametrize(
    "stored",
    [{PLANTED: 1}, {"wrong_type": PLANTED}, [PLANTED], PLANTED, {"wrong_type": 0}, None],
)
def test_a_stored_count_with_anything_else_in_it_is_withheld_whole(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
    stored: object,
) -> None:
    document = extracted["id"]
    with refused_as(w, document, "extract", stored):
        response = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin")
        assert response.status_code == 200 and PLANTED not in response.text
        steps = [entry["step"] for entry in json.loads(response.text)["evidence"]["refused"]]
        # The step's entry is not sent at all: that is "not recorded", never "none refused".
        assert steps == ["split", "signers"]


def test_only_the_tenants_admin_gets_it(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    with refused_as(w, document, "extract", {"wrong_type": 2}):
        for who in ("a-user", "b-admin", "m-admin", "m-user"):
            for path in (f"/api/documents/{document}/diagnostic", f"/api/documents/{document}"):
                response = w.req("GET", path, who)
                assert "wrong_type" not in response.text, (who, path)
        for path in (f"/api/admin/ingestion/{document}", "/api/admin/ingestion"):
            for who in ("m-admin", "m-user"):
                assert "wrong_type" not in w.req("GET", path, who).text
