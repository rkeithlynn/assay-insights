"""The Activity row for "Marked as reviewed" names the user, as the row for an opened PDF
does, and the attempt that was marked (owner, 2026-12-01). Through the API, against a real
PostgreSQL.

A document processed by the worker's own steps ends `needs_review`; a tenant admin marks it.
The event then names who marked it, to tenant admins only (as who opened a PDF is), and
carries the attempt it marked. No master route has the name.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db


@pytest.fixture(scope="module")
def marked(w: World, extracted: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """The document, opened once and then marked as reviewed by tenant A's admin."""
    document = extracted["id"]
    assert w.req("GET", f"/api/documents/{document}", "a-admin").json()["status"] == "needs_review"
    assert w.req("GET", f"/api/documents/{document}/pdf-url", "a-admin").status_code == 200
    assert w.req("POST", f"/api/documents/{document}/reviewed", "a-admin").status_code == 204
    email = w.db.row(
        "SELECT actor_email FROM assay.audit_log WHERE action = 'marked_reviewed' "
        "AND target_id = %s",
        document,
    )
    assert email is not None and "@" in email[0]
    return {"id": document, "email": email[0]}


def activity(w: World, document: str, sub: str) -> dict[str, dict[str, Any]]:  # noqa: F811
    body = w.req("GET", f"/api/documents/{document}", sub).json()
    return {e["step"]: e for e in body["events"] if e["step"] in ("viewed", "review")}


def test_a_tenant_admin_sees_who_marked_the_document_and_which_attempt(
    w: World,  # noqa: F811
    marked: dict[str, Any],
) -> None:
    rows = activity(w, marked["id"], "a-admin")
    review = rows["review"]
    assert (review["status"], review["viewer"], review["attempt"]) == (
        "reviewed",
        marked["email"],
        1,
    )
    # As the row for the opened PDF does.
    assert rows["viewed"]["viewer"] == marked["email"]


def test_a_tenant_user_sees_that_it_was_marked_and_the_attempt_and_no_name(
    w: World,  # noqa: F811
    marked: dict[str, Any],
) -> None:
    response = w.req("GET", f"/api/documents/{marked['id']}", "a-user")
    assert marked["email"] not in response.text
    rows = activity(w, marked["id"], "a-user")
    assert (rows["review"]["viewer"], rows["review"]["attempt"]) == (None, 1)
    assert rows["viewed"]["viewer"] is None


def test_no_other_event_names_anyone(
    w: World,  # noqa: F811
    marked: dict[str, Any],
) -> None:
    body = w.req("GET", f"/api/documents/{marked['id']}", "a-admin").json()
    named = {e["step"] for e in body["events"] if e["viewer"] is not None}
    assert named == {"viewed", "review"}


def test_the_stored_event_names_the_user_by_id_and_by_address(
    w: World,  # noqa: F811
    marked: dict[str, Any],
) -> None:
    [(detail, attempt)] = w.db.rows(
        "SELECT detail, attempt FROM assay.document_events "
        "WHERE document_id = %s AND step = 'review'",
        marked["id"],
    )
    assert set(detail) == {"user_id", "viewer"}
    assert detail["viewer"] == marked["email"] and attempt == 1


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_no_master_route_names_who_marked_it(
    w: World,  # noqa: F811
    marked: dict[str, Any],
    sub: str,
) -> None:
    response = w.req("GET", f"/api/admin/ingestion/{marked['id']}", sub)
    assert response.status_code == 200, response.text
    assert marked["email"] not in response.text
    assert "viewer" not in response.text
