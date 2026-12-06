"""The catalog models a document's steps called (owner, 2026-12-06): the first read path to
`ai_usage`, on the panel's route and in its diagnostic file.

For the tenant's own document and its current content's attempt: each step, its job and the
model's catalog name, from the attempt's own usage rows. **No cost and no token count**, no
model ID or profile, and nothing of another tenant's or another attempt's rows. No master
route has it.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

from tests.unit.pgtest import requires_db
from tests.unit.test_api_stage3b import extracted  # noqa: F401
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db


def panel(w: World, document: str, who: str = "a-admin") -> dict[str, Any]:  # noqa: F811
    response = w.req("GET", f"/api/documents/{document}", who)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_the_panel_names_the_model_each_step_called_and_no_cost(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    body = panel(w, extracted["id"])
    models = body["models"]
    assert models, "the fixture's document was processed through steps 6 to 8"
    assert {m["step"] for m in models} <= {"split", "signers", "extract", "embed"}
    assert all(set(m) == {"step", "job", "model"} for m in models)
    names = {
        row[0] for row in w.db.rows("SELECT name FROM assay.ai_models WHERE status = 'active'")
    }
    assert {m["model"] for m in models} <= names
    # In the steps' own order.
    order = ["split", "signers", "extract", "embed"]
    assert [m["step"] for m in models] == sorted((m["step"] for m in models), key=order.index)
    text = json.dumps(models)
    for word in ("cost", "token", "price", "profile", "us.", "anthropic."):
        assert word not in text


def test_only_the_content_attempts_rows_are_read(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    before = panel(w, document)["models"]
    found = w.db.row(
        "SELECT tenant_id, content_attempt FROM assay.documents WHERE id = %s", document
    )
    assert found is not None
    tenant, attempt = found
    active = w.db.row("SELECT id FROM assay.ai_models WHERE status = 'active' LIMIT 1")
    assert active is not None
    model = active[0]
    row = uuid.uuid4()
    w.db.execute(
        "INSERT INTO assay.ai_usage (id, tenant_id, job, service, operation, model_id, step, "
        "document_id, attempt, input_tokens, output_tokens, cost) VALUES (%s, %s, 'ingest', "
        "'bedrock', 'Converse', %s, 'zz_other_attempt', %s, %s, 1, 1, %s)",
        row,
        tenant,
        model,
        document,
        attempt + 1,
        Decimal("0.000001"),
    )
    try:
        assert panel(w, document)["models"] == before
    finally:
        w.db.execute("DELETE FROM assay.ai_usage WHERE id = %s", row)


def test_the_diagnostic_file_carries_it_and_no_master_route_does(
    w: World,  # noqa: F811
    extracted: dict[str, Any],  # noqa: F811
) -> None:
    document = extracted["id"]
    body = panel(w, document)
    file = w.req("GET", f"/api/documents/{document}/diagnostic", "a-admin").json()
    assert file["document"]["models"] == body["models"]
    # A tenant user sees it on the panel too.
    assert panel(w, document, "a-user")["models"] == body["models"]
    # Another tenant's admin gets no document; no master route names a model of it.
    assert w.req("GET", f"/api/documents/{document}", "b-admin").status_code == 404
    for who in ("m-admin", "m-user"):
        response = w.req("GET", f"/api/admin/ingestion/{document}", who)
        assert '"models"' not in response.text
