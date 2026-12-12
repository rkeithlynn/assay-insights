"""Billing through the API (owner, 2026-12-07; head 3), against a real PostgreSQL.

Both master roles read AI usage per tenant, model and job, with totals, from the platform
view of migration 0027; no tenant role can. A CSV export is audited and neutralises
spreadsheet formulas.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest

from tests.unit.pgtest import requires_db
from tests.unit.test_api_step6 import World, w  # noqa: F401

pytestmark = requires_db

RANGE = {"from": "2026-11-30T00:00:00Z", "to": "2026-12-03T00:00:00Z"}
MODEL_NAME = "=Billing test model"  # a name a spreadsheet would read as a formula


@pytest.fixture
def usage(w: World) -> Iterator[dict[str, uuid.UUID]]:  # noqa: F811
    model = uuid.uuid4()
    w.db.execute(
        "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
        "strict_tools) VALUES (%s, %s, %s, ARRAY['ingest', 'query'], 1, 5, 'active', true)",
        model,
        MODEL_NAME,
        f"us.billing-{model.hex[:8]}",
    )
    rows = (
        ("a", "query", 100, 10, "0.001000", "2026-12-01T10:00:00Z"),
        ("a", "query", 200, 20, "0.002000", "2026-12-02T10:00:00Z"),
        ("a", "ingest", 50, 5, "0.000500", "2026-12-01T11:00:00Z"),
        ("b", "query", 7, 1, "0.000100", "2026-12-01T12:00:00Z"),
        ("a", "query", 999, 99, "9.000000", "2026-11-01T12:00:00Z"),  # outside the range
    )
    ids = []
    for tenant, job, tin, tout, cost, at in rows:
        found = w.db.row(
            "INSERT INTO assay.ai_usage (tenant_id, job, model_id, input_tokens, output_tokens, "
            "cost, service, at) VALUES (%s, %s, %s, %s, %s, %s, 'bedrock', %s) RETURNING id",
            w.db.tenants[tenant],
            job,
            model,
            tin,
            tout,
            Decimal(cost),
            at,
        )
        assert found is not None
        ids.append(found[0])
    yield {"model": model}
    w.db.execute("DELETE FROM assay.ai_usage WHERE id = ANY(%s)", ids)
    w.db.execute("DELETE FROM assay.ai_models WHERE id = %s", model)


def mine(rows: list[dict[str, object]]) -> list[tuple[object, ...]]:
    return [
        (r["tenant_id"], r["job"], r["calls"], r["tokens_in"], r["tokens_out"], r["cost"])
        for r in rows
        if r["model"] == MODEL_NAME
    ]


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_both_master_roles_read_usage_per_tenant_model_and_job(
    w: World,  # noqa: F811
    usage: dict[str, uuid.UUID],
    sub: str,
) -> None:
    response = w.req("GET", "/api/admin/billing", sub, params=RANGE)
    assert response.status_code == 200, response.text
    body = response.json()
    a, b = str(w.db.tenants["a"]), str(w.db.tenants["b"])
    assert sorted(mine(body["rows"]), key=str) == sorted(
        [
            (a, "AI query", 2, 300, 30, "0.003000"),
            (a, "Ingest", 1, 50, 5, "0.000500"),
            (b, "AI query", 1, 7, 1, "0.000100"),
        ],
        key=str,
    )
    assert body["first_day"] == "2026-11-30" and body["last_day"] == "2026-12-03"
    totals = body["totals"]
    assert totals["calls"] == sum(r["calls"] for r in body["rows"])
    assert Decimal(totals["cost"]) == sum((Decimal(r["cost"]) for r in body["rows"]), Decimal(0))
    # No document, attempt, chat or text in any row.
    assert set(body["rows"][0]) == {
        "tenant_id",
        "tenant_name",
        "model",
        "job",
        "calls",
        "tokens_in",
        "tokens_out",
        "cost",
    }


def test_one_tenant_only(w: World, usage: dict[str, uuid.UUID]) -> None:  # noqa: F811
    b = str(w.db.tenants["b"])
    body = w.req("GET", "/api/admin/billing", "m-admin", params={**RANGE, "tenant_id": b}).json()
    assert {r["tenant_id"] for r in body["rows"]} <= {b}
    assert mine(body["rows"]) == [(b, "AI query", 1, 7, 1, "0.000100")]


@pytest.mark.parametrize("sub", ["a-admin", "a-user"])
def test_no_tenant_role_reads_billing(w: World, sub: str) -> None:  # noqa: F811
    assert w.req("GET", "/api/admin/billing", sub, params=RANGE).status_code == 403


def test_the_export_is_audited_and_neutralises_formulas(
    w: World,  # noqa: F811
    usage: dict[str, uuid.UUID],
) -> None:
    before = w.db.row("SELECT count(*) FROM assay.audit_log WHERE target_type = 'billing'")
    response = w.req("GET", "/api/admin/billing", "m-admin", params={**RANGE, "format": "csv"})
    assert response.status_code == 200, response.text
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["tenant", "model", "job", "calls", "tokens_in", "tokens_out", "cost_usd"]
    assert any(r[1] == "'" + MODEL_NAME for r in rows[1:])
    assert MODEL_NAME not in [r[1] for r in rows[1:]]
    assert rows[-1][0] == "Total"
    after = w.db.row("SELECT count(*) FROM assay.audit_log WHERE target_type = 'billing'")
    assert before is not None and after is not None and after[0] == before[0] + 1
    row = w.db.row(
        "SELECT category, action, target_label, detail->'rows', detail->'filters'->>'first_day' "
        "FROM assay.audit_log WHERE target_type = 'billing' ORDER BY at DESC LIMIT 1"
    )
    assert row is not None and row[:2] == ("audit", "exported") and row[2] == "Billing CSV"
    assert row[3] == len(rows) - 2 and row[4] == "2026-11-30"
