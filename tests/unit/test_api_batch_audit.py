"""Audit rows for taking a tenant's files out of a batch (owner, 2026-12-06): each removal, each
batch close and each discard writes one, with the user, the session, the tenant, the batch and
document IDs, the file's kind, how it was done and a fixed reason code; never a file name."""

from __future__ import annotations

import base64
import json
import uuid
from typing import Any

import pytest

from assay_api.routes.auth_events import session_start_id
from assay_db import batch_audit
from tests.unit.pgtest import requires_db
from tests.unit.step6 import minimal_pdf
from tests.unit.test_api_step6 import VIEWER, World, fresh_batch, register, upload_scan, w  # noqa: F401

pytestmark = requires_db


def rows(w: World, action: str, target: str) -> list[dict[str, Any]]:  # noqa: F811
    found = w.db.rows(
        "SELECT tenant_id, actor_user_id, actor_email, actor_role, category, target_type, "
        "target_label, detail, user_agent FROM assay.audit_log "
        "WHERE action = %s AND target_id = %s ORDER BY at",
        action,
        target,
    )
    keys = (
        "tenant_id",
        "user",
        "email",
        "role",
        "category",
        "target_type",
        "label",
        "detail",
        "browser",
    )
    return [dict(zip(keys, row, strict=True)) for row in found]


def user_of(w: World, sub: str) -> uuid.UUID:  # noqa: F811
    row = w.db.row(
        "SELECT id FROM assay.users WHERE cognito_sub = %s",
        sub,
    )
    assert row is not None
    return uuid.UUID(str(row[0]))


@pytest.mark.parametrize(
    ("via", "reason"),
    [
        ("row_menu", "removed_by_user"),
        ("close_dialog", "pdf_of_rejected_companion"),
        ("upload_script", "removed_by_script"),
        (None, "removed_by_user"),
    ],
)
def test_removing_a_pdf_writes_one_row_with_how_and_why(
    w: World,  # noqa: F811
    via: str | None,
    reason: str,
) -> None:
    batch = fresh_batch(w)
    [pdf] = register(w, batch["id"], [("secret-name.pdf", b"%PDF r")]).json()["files"]
    query = f"?via={via}" if via else ""
    response = w.req("DELETE", f"/api/batches/{batch['id']}/files/{pdf['id']}{query}", "a-admin")
    assert response.status_code == 204
    [row] = rows(w, batch_audit.FILE_REMOVED, pdf["id"])
    assert row["tenant_id"] == w.db.tenants["a"]
    assert row["category"] == "document" and row["target_type"] == "batch_file"
    assert row["label"] is None and row["role"] == "tenant-admin"
    assert row["detail"] == {
        "batch_id": batch["id"],
        "document_id": pdf["id"],
        "kind": "pdf",
        "via": via or "not_stated",
        "reason": reason,
        "session": row["detail"]["session"],
    }
    assert row["detail"]["session"] is not None
    assert "secret-name" not in json.dumps(row, default=str)


def test_a_companions_row_names_its_pdfs_document(w: World) -> None:  # noqa: F811
    batch = fresh_batch(w)
    files = register(w, batch["id"], [("pair.pdf", b"%PDF p"), ("pair.json", b"{}")]).json()[
        "files"
    ]
    pdf, companion = files
    path = f"/api/batches/{batch['id']}/files/{companion['id']}?via=close_dialog"
    assert w.req("DELETE", path, "a-admin").status_code == 204
    [row] = rows(w, batch_audit.FILE_REMOVED, companion["id"])
    assert row["detail"]["kind"] == "companion"
    assert row["detail"]["document_id"] == pdf["id"]
    assert row["detail"]["reason"] == "companion_rejected"


def test_the_session_is_the_sign_ins_session_started_row(w: World) -> None:  # noqa: F811
    """The row's session is the ID of the `session_started` row for the token's sign-in."""
    batch = fresh_batch(w)
    [pdf] = register(w, batch["id"], [("s.pdf", b"%PDF s")]).json()["files"]
    token = w.token("a-admin")
    payload = token.split(".")[1]
    auth_time = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))[
        "auth_time"
    ]
    response = w.client.request(
        "DELETE",
        f"/api/batches/{batch['id']}/files/{pdf['id']}",
        headers={"Authorization": f"Bearer {token}", **VIEWER},
    )
    assert response.status_code == 204
    [row] = rows(w, batch_audit.FILE_REMOVED, pdf["id"])
    assert row["detail"]["session"] == str(session_start_id(user_of(w, "a-admin"), auth_time))


def test_closing_a_batch_writes_one_row_with_its_counts(w: World) -> None:  # noqa: F811
    batch = fresh_batch(w)
    body = minimal_pdf(text="audit close")
    [registered] = register(w, batch["id"], [("c.pdf", body)]).json()["files"]
    assert upload_scan(w, "a", registered, body) == "clean"
    response = w.req("POST", f"/api/batches/{batch['id']}/close?via=portal", "a-admin")
    assert response.status_code == 200
    [row] = rows(w, batch_audit.BATCH_CLOSED, batch["id"])
    assert row["target_type"] == "batch"
    detail = row["detail"]
    assert {k: detail[k] for k in ("files", "queued", "via", "reason")} == {
        "files": 1,
        "queued": 1,
        "via": "portal",
        "reason": "closed_by_user",
    }


def test_a_refused_close_writes_nothing(w: World) -> None:  # noqa: F811
    batch = fresh_batch(w)
    register(w, batch["id"], [("wait.pdf", b"%PDF w")])
    assert w.req("POST", f"/api/batches/{batch['id']}/close", "a-admin").status_code == 409
    assert rows(w, batch_audit.BATCH_CLOSED, batch["id"]) == []


def test_discarding_writes_a_row_for_each_file_and_one_for_the_batch(w: World) -> None:  # noqa: F811
    batch = fresh_batch(w)
    files = register(w, batch["id"], [("d1.pdf", b"%PDF 1"), ("d2.pdf", b"%PDF 2")]).json()["files"]
    assert (
        w.req("DELETE", f"/api/batches/{batch['id']}?via=upload_script", "a-admin").status_code
        == 204
    )
    for f in files:
        [row] = rows(w, batch_audit.FILE_REMOVED, f["id"])
        assert row["detail"]["reason"] == "batch_discarded"
        assert row["detail"]["via"] == "upload_script"
    [row] = rows(w, batch_audit.BATCH_DISCARDED, batch["id"])
    assert row["detail"]["files_removed"] == 2
    assert row["detail"]["documents_discarded"] == 2
    assert row["detail"]["reason"] == "discarded_by_script"


def test_a_via_outside_the_list_is_refused_and_writes_nothing(w: World) -> None:  # noqa: F811
    batch = fresh_batch(w)
    [pdf] = register(w, batch["id"], [("x.pdf", b"%PDF x")]).json()["files"]
    path = f"/api/batches/{batch['id']}/files/{pdf['id']}?via=anything"
    assert w.req("DELETE", path, "a-admin").status_code == 422
    assert rows(w, batch_audit.FILE_REMOVED, pdf["id"]) == []


def test_reasons_and_vias_are_fixed_codes() -> None:
    with pytest.raises(ValueError, match="fixed codes"):
        batch_audit._common("somewhere", "removed_by_user", None)
    with pytest.raises(ValueError, match="fixed codes"):
        batch_audit._common("portal", "because", None)
