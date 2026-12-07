"""Audit rows for taking a tenant's files out of a batch (owner, 2026-12-06; BUILD_SPEC.md
section 7a): each file removed, each batch closed and each batch discarded.

Category `document`. A row holds the actor (user, role, email), the tenant, the batch and the
document IDs, the file's kind, how it was done (`via`) and a fixed reason code; with a user, the
session (the ID of the sign-in's `session_started` row). Never a file name and never document
text: master roles read audit rows.

- `via` is what the caller says it used (`close_dialog`, `row_menu`, `portal`,
  `upload_script`; `not_stated` when it says nothing), or `system` for the sweeper. It is the
  caller's claim, like the browser string, and is recorded as such.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection

from assay_db import audit
from assay_db.batches import Removed

CATEGORY = "document"
FILE_REMOVED, BATCH_CLOSED, BATCH_DISCARDED = "file_removed", "batch_closed", "batch_discarded"
TARGET_FILE, TARGET_BATCH = "batch_file", "batch"
# How it was done.
VIA = ("close_dialog", "row_menu", "portal", "upload_script", "not_stated", "system")
# Why, as a fixed code.
REASONS = (
    "removed_by_user",
    "companion_rejected",
    "pdf_of_rejected_companion",
    "removed_by_script",
    "not_uploaded",
    "companion_unmatched",
    "batch_discarded",
    "closed_by_user",
    "closed_by_script",
    "open_24_hours",
    "discarded_by_user",
    "discarded_by_script",
)


def removal_reason(via: str, kind: str) -> str:
    """The reason a user's removal of one file is recorded under."""
    if via == "close_dialog":
        return "companion_rejected" if kind == "companion" else "pdf_of_rejected_companion"
    if via == "upload_script":
        return "removed_by_script"
    return "removed_by_user"


def _common(via: str, reason: str, session: uuid.UUID | None) -> dict[str, Any]:
    if via not in VIA or reason not in REASONS:
        raise ValueError("an audit row's via and reason are fixed codes")
    return {"via": via, "reason": reason, "session": str(session) if session else None}


def files_removed(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    actor: audit.AuditActor,
    batch_id: uuid.UUID,
    removed: Sequence[Removed],
    via: str,
    reason: str | None = None,
    session: uuid.UUID | None = None,
    request: audit.RequestInfo = audit.NO_REQUEST,
) -> None:
    """One row a file. `reason`: the same for all; None: each file's own code, or the user's
    removal reason for its kind."""
    for f in removed:
        why = reason or f.code or removal_reason(via, f.kind)
        audit.write(
            conn,
            tenant_id=tenant_id,
            actor=actor,
            category=CATEGORY,
            action=FILE_REMOVED,
            target_type=TARGET_FILE,
            target_id=str(f.file_id),
            target_label=None,
            detail={
                "batch_id": str(batch_id),
                "document_id": str(f.document_id) if f.document_id else None,
                "kind": f.kind,
                **_common(via, why, session),
            },
            request=request,
        )


def batch_ended(
    conn: Connection,
    *,
    tenant_id: uuid.UUID,
    actor: audit.AuditActor,
    batch_id: uuid.UUID,
    action: str,
    via: str,
    reason: str,
    counts: dict[str, int],
    session: uuid.UUID | None = None,
    request: audit.RequestInfo = audit.NO_REQUEST,
) -> None:
    """One row for a batch closed or discarded, with its counts."""
    if action not in (BATCH_CLOSED, BATCH_DISCARDED):
        raise ValueError(action)
    audit.write(
        conn,
        tenant_id=tenant_id,
        actor=actor,
        category=CATEGORY,
        action=action,
        target_type=TARGET_BATCH,
        target_id=str(batch_id),
        target_label=None,
        detail={**{k: int(v) for k, v in counts.items()}, **_common(via, reason, session)},
        request=request,
    )
