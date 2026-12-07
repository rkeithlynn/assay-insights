"""The sweeper's audit rows when it closes a batch open 24 hours (owner, 2026-12-06): one row
for each file it takes out, with its fixed reason, and one for the close; the actor is the
system, with no user and no session; never a file name."""

from __future__ import annotations

import datetime as dt
import json

from assay_db import batch_audit, batches
from assay_workers import sweeper
from tests.unit.pgtest import requires_db
from tests.unit.step6 import minimal_pdf
from tests.unit.test_pipeline_step6 import (  # noqa: F401
    World,
    companion_body,
    open_batch,
    upload_and_scan,
    w,
)

pytestmark = requires_db


def test_the_sweepers_close_writes_a_row_for_each_file_it_takes_out_and_one_for_the_batch(
    w: World,  # noqa: F811
) -> None:
    tenant = w.db.tenants["b"]
    b = open_batch(
        w,
        "b",
        "b-admin",
        [
            ("kept-secret.pdf", minimal_pdf(text="kept audit")),
            ("never-secret.pdf", minimal_pdf(text="never audit")),
            ("orphan-secret.json", companion_body(tenant)),
        ],
    )
    upload_and_scan(w, b, "kept-secret.pdf", "orphan-secret.json")
    later = dt.datetime.now(dt.UTC) + batches.OPEN_LIMIT + dt.timedelta(minutes=1)
    sweeper.sweep_tenant(tenant, w.sweeper_deps(), later)

    found = w.db.rows(
        "SELECT action, target_id, actor_user_id, actor_role, category, target_label, detail "
        "FROM assay.audit_log WHERE tenant_id = %s AND action IN (%s, %s) "
        "AND (target_id = %s OR detail->>'batch_id' = %s)",
        tenant,
        batch_audit.FILE_REMOVED,
        batch_audit.BATCH_CLOSED,
        str(b.id),
        str(b.id),
    )
    by_target = {row[1]: row for row in found}
    never = by_target[str(b.files["never-secret.pdf"].id)]
    orphan = by_target[str(b.files["orphan-secret.json"].id)]
    closed = by_target[str(b.id)]
    assert len(found) == 3
    for row in found:
        assert row[2] is None and row[3] == "system"
        assert row[4] == "document" and row[5] is None
        assert row[6]["via"] == "system" and row[6]["session"] is None
        assert "secret" not in json.dumps(row[6])
    assert never[0] == batch_audit.FILE_REMOVED
    assert never[6] == {
        "batch_id": str(b.id),
        "document_id": str(b.files["never-secret.pdf"].id),
        "kind": "pdf",
        "via": "system",
        "reason": "not_uploaded",
        "session": None,
    }
    assert orphan[6]["kind"] == "companion" and orphan[6]["reason"] == "companion_unmatched"
    assert orphan[6]["document_id"] is None
    assert closed[0] == batch_audit.BATCH_CLOSED
    assert closed[6]["reason"] == "open_24_hours"
    assert closed[6]["files_removed"] == 2 and closed[6]["queued"] == 1
