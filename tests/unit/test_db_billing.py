"""Billing's view (owner, 2026-12-07; migration 0027): totals by tenant, day, service, model
and job, for the master roles only, with no document, attempt, chat or text."""

from __future__ import annotations

import uuid
from decimal import Decimal

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, APP_WORKER, PLATFORM_READER, PLATFORM_WRITER
from tests.unit.pgtest import TestDb, as_role, requires_db

pytestmark = requires_db

VIEW = "platform.ai_usage_totals_v"
COLUMNS = [
    "tenant_id",
    "day",
    "service",
    "model_id",
    "job",
    "calls",
    "tokens_in",
    "tokens_out",
    "cost",
]


def _usage(
    db: TestDb, tenant: uuid.UUID, job: str, tokens_in: int, tokens_out: int, cost: str, at: str
) -> uuid.UUID:
    with psycopg.connect(db.url) as conn:
        model = conn.execute(
            "SELECT id FROM assay.ai_models WHERE name = 'Billing test model'"
        ).fetchone()
        if model is None:
            model = conn.execute(
                "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
                "status, strict_tools) VALUES (%s, 'Billing test model', 'us.billing-test', "
                "ARRAY['ingest', 'query'], 1, 5, 'active', true) RETURNING id",
                (uuid.uuid4(),),
            ).fetchone()
        assert model is not None
        row = conn.execute(
            "INSERT INTO assay.ai_usage (tenant_id, job, model_id, input_tokens, output_tokens, "
            "cost, service, at) VALUES (%s, %s, %s, %s, %s, %s, 'bedrock', %s) RETURNING id",
            (tenant, job, model[0], tokens_in, tokens_out, Decimal(cost), at),
        ).fetchone()
        assert row is not None
        return uuid.UUID(str(row[0]))


def _clear(db: TestDb, ids: list[uuid.UUID]) -> None:
    with psycopg.connect(db.url) as conn:
        conn.execute("DELETE FROM assay.ai_usage WHERE id = ANY(%s)", (ids,))


def test_the_view_has_these_columns_and_no_document_attempt_chat_or_text(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        columns = [
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'platform' AND table_name = 'ai_usage_totals_v' "
                "ORDER BY ordinal_position"
            ).fetchall()
        ]
        owner = conn.execute(
            "SELECT viewowner FROM pg_views WHERE schemaname = 'platform' "
            "AND viewname = 'ai_usage_totals_v'"
        ).fetchone()
    assert columns == COLUMNS
    assert owner == ("platform_view_owner",)


def test_the_master_roles_read_totals_by_tenant_day_and_job(db: TestDb) -> None:
    s = db.seed
    ids = [
        _usage(db, s.tenant_a, "query", 100, 10, "0.001000", "2026-12-01T10:00:00Z"),
        _usage(db, s.tenant_a, "query", 200, 20, "0.002000", "2026-12-01T23:00:00Z"),
        _usage(db, s.tenant_a, "ingest", 50, 5, "0.000500", "2026-12-02T01:00:00Z"),
        _usage(db, s.tenant_b, "query", 7, 1, "0.000100", "2026-12-01T12:00:00Z"),
    ]
    try:
        with as_role(db, PLATFORM_READER) as conn:
            rows = conn.execute(
                f"SELECT tenant_id, day::text, job, calls, tokens_in, tokens_out, cost FROM {VIEW} "
                "WHERE day BETWEEN '2026-12-01' AND '2026-12-02' ORDER BY tenant_id, day, job"
            ).fetchall()
        mine = {(r[0], r[1], r[2]): r[3:] for r in rows if r[0] in (s.tenant_a, s.tenant_b)}
        assert mine[(s.tenant_a, "2026-12-01", "query")] == (2, 300, 30, Decimal("0.003000"))
        assert mine[(s.tenant_a, "2026-12-02", "ingest")] == (1, 50, 5, Decimal("0.000500"))
        assert mine[(s.tenant_b, "2026-12-01", "query")] == (1, 7, 1, Decimal("0.000100"))
    finally:
        _clear(db, ids)


@pytest.mark.parametrize("role", [APP_TENANT, APP_WORKER, PLATFORM_WRITER])
def test_no_other_role_reads_the_view(db: TestDb, role: str) -> None:
    tenant = db.seed.tenant_a if role == APP_TENANT else None
    with as_role(db, role, tenant) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT count(*) FROM {VIEW}")


def test_the_view_owner_reads_only_what_it_sums(db: TestDb) -> None:
    # The owner cannot sign in: it is taken on by the superuser for the check.
    for column in ("document_id", "chat_audit_id", "attempt", "page_no", "request_id"):
        with psycopg.connect(db.url) as conn:
            conn.execute("SET ROLE platform_view_owner")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(f"SELECT {column} FROM assay.ai_usage LIMIT 1")
            conn.rollback()
