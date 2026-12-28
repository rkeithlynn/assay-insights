"""`POST /documents/search` (owner, 2026-12-28), against a real PostgreSQL 17: the tenant's
own ready documents by a part of the file name and by when they were received; who may ask;
and that no word of a search and no file name reaches a log, an address or an audit row."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from assay_api.logs import JsonFormatter
from assay_db import connect
from tests.unit.pgtest import requires_db
from tests.unit.step6 import Db
from tests.unit.test_api_summaries import PAGE_1, FakeTexts, World, _seed
from tests.unit.test_api_summaries import w as w

pytestmark = requires_db

SEARCH = "/api/documents/search"
NOW = dt.datetime.now(dt.UTC)
YEAR = {"from": (NOW - dt.timedelta(days=360)).isoformat(), "to": NOW.isoformat()}


@pytest.fixture(scope="module")
def docs(w: World) -> Iterator[dict[str, uuid.UUID]]:
    db: Db = w.db
    texts = FakeTexts()
    made = {}
    for key, tenant, name, days, status in (
        ("new", "a", "Zebra Loan 100%_final.pdf", 2, "ready"),
        ("old", "a", "zebra loan older.pdf", 40, "ready"),
        ("ancient", "a", "zebra ancient.pdf", 500, "ready"),
        ("review", "a", "zebra review.pdf", 3, "needs_review"),
        ("theirs", "b", "zebra of another tenant.pdf", 2, "ready"),
    ):
        made[key] = _seed(db, texts, tenant, name, [PAGE_1], status=status)
        db.execute(
            "UPDATE assay.documents SET received_at = %s WHERE id = %s",
            NOW - dt.timedelta(days=days),
            made[key],
        )
    yield made


def found(w: World, sub: str = "a-admin", **body: Any) -> list[str]:
    response = w.req("POST", SEARCH, sub, json={**YEAR, **body})
    assert response.status_code == 200, response.text
    return [d["id"] for d in response.json()["documents"]]


def test_it_finds_by_a_part_of_the_name_whatever_its_case_the_newest_first(
    w: World, docs: dict[str, uuid.UUID]
) -> None:
    assert found(w, file_name="  ZEBRA ") == [str(docs["new"]), str(docs["old"])]
    assert found(w, file_name="older") == [str(docs["old"])]
    assert found(w, file_name="no such name") == []
    # The other tenant sees its own only.
    assert found(w, "b-admin", file_name="zebra") == [str(docs["theirs"])]


def test_a_row_has_these_values_and_no_other(w: World, docs: dict[str, uuid.UUID]) -> None:
    body = w.req("POST", SEARCH, json={**YEAR, "file_name": "final"}).json()
    assert {k: body[k] for k in ("total", "page", "page_size")} == {
        "total": 1,
        "page": 1,
        "page_size": 50,
    }
    [row] = body["documents"]
    assert set(row) == {"id", "file_name", "received_at", "page_count"}
    assert (row["file_name"], row["page_count"]) == ("Zebra Loan 100%_final.pdf", 1)


def test_a_wildcard_is_an_ordinary_character(w: World, docs: dict[str, uuid.UUID]) -> None:
    assert found(w, file_name="100%_") == [str(docs["new"])]
    assert found(w, file_name="z%a") == []
    assert found(w, file_name="zebra_loan") == []
    assert found(w, file_name="\\") == []
    assert found(w, file_name="' OR 1=1 --") == []


def test_it_finds_by_when_a_document_was_received(w: World, docs: dict[str, uuid.UUID]) -> None:
    week = {"from": (NOW - dt.timedelta(days=7)).isoformat()}
    assert found(w, file_name="zebra", **week) == [str(docs["new"])]
    # No name at all: every ready document of the range, and none that is not ready.
    every = found(w)
    assert str(docs["new"]) in every and str(docs["old"]) in every
    assert str(docs["review"]) not in every and str(docs["ancient"]) not in every


def test_everything_it_finds_is_in_the_callers_own_history(
    w: World, docs: dict[str, uuid.UUID]
) -> None:
    history = w.req("GET", "/api/documents", params={**YEAR, "status": "ready"}).json()
    assert set(found(w)) <= {d["id"] for d in history["documents"]}


@pytest.mark.parametrize(
    ("sub", "code"), [("a-user", "forbidden"), ("m-admin", "wrong_pool"), ("m-user", "wrong_pool")]
)
def test_only_a_tenant_admin_may_search(w: World, sub: str, code: str) -> None:
    response = w.req("POST", SEARCH, sub, json=YEAR)
    assert (response.status_code, response.json()["detail"]) == (403, code)


@pytest.mark.parametrize(
    "body",
    [
        {"file_name": "x" * 256},
        {"file_name": "a\x00b"},
        {"file_name": "a\nb"},
        {"page": 0},
        {"status": "failed"},
        {"tenant_id": str(uuid.UUID(int=5))},
        {"from": (NOW - dt.timedelta(days=401)).isoformat()},
        {"from": "2026-11-01T00:00:00"},
    ],
)
def test_anything_else_is_refused(w: World, body: dict[str, Any]) -> None:
    assert w.req("POST", SEARCH, json={**YEAR, **body}).status_code == 422


def test_no_word_and_no_file_name_reaches_a_log_or_an_audit_row(
    w: World, docs: dict[str, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    before = w.db.row("SELECT count(*) FROM assay.audit_log")
    with caplog.at_level(logging.DEBUG):
        assert found(w, file_name="Zebra Loan 100%") == [str(docs["new"])]
    # The API's own records, and those of everything it uses but the test's HTTP client.
    logged = " ".join(JsonFormatter().format(r) for r in caplog.records)
    assert "zebra" not in logged.lower()
    assert w.db.row("SELECT count(*) FROM assay.audit_log") == before


def test_a_failed_statement_never_says_the_words_it_was_given(
    monkeypatch: pytest.MonkeyPatch, w: World
) -> None:
    """A statement that fails is logged with its error. The error of an engine made the way
    every service makes one holds no value: not a file name, not a searched word."""
    with w.db.app_tenant.connect() as conn:
        driver = conn.connection.driver_connection
        assert isinstance(driver, psycopg.Connection)
        dsn = driver.info.dsn

    def opened(*_a: Any, **_k: Any) -> Any:
        return psycopg.connect(dsn, connect_timeout=10)

    monkeypatch.setattr(connect, "iam_connection", opened)
    target = connect.DbTarget(host="h", port=1, database="d", region="r", ca_bundle="c")
    for size in (0, 1):
        engine = connect.iam_engine(target, "app_tenant", pool_size=size)
        try:
            with pytest.raises(DBAPIError) as failed, engine.connect() as conn:
                conn.execute(text("SELECT nothing_here(:name)"), {"name": "zebra-secret"})
            assert "zebra-secret" not in str(failed.value)
        finally:
            engine.dispose()
