"""The Envelope summary of a draft package (owner, 2026-12-27; migration 0043): the route,
what of a package it reads, what stops it, where its words are kept, and that nothing of
Contract Analysis is in one.

Bedrock and the bucket are stand-ins; the database is real, and the API runs as
`app_tenant` exactly as on Aurora. Every file is made up."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.database import Databases
from assay_api.routes.summaries import Summarising
from assay_schemas import summary as rules
from assay_tss import keys
from assay_tss.models import StorageAccess
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.step6 import Db, FakeQueue
from tests.unit.test_api_analyses import FakeLog
from tests.unit.test_api_package_analysis import FakeObjects
from tests.unit.test_api_package_analysis import World as PackageWorld
from tests.unit.test_api_packages import PLATFORM, TENANT, PackageStorage
from tests.unit.test_api_summaries import (
    ACCOUNT,
    ADVICE,
    BORROWER,
    LATE,
    PAGE_1,
    PAGE_2,
    PAYMENTS,
    PLANTED,
    FakeBedrock,
    FakeTexts,
    tool_reply,
)
from tests.unit.test_db_stage4a import state
from tests.unit.test_package_docs import OTHER, application, back, file, front, page, stub

pytestmark = requires_db

TEXT, SUMMARY = StorageAccess.CASE_TEXT_READ, StorageAccess.CASE_SUMMARY
MODEL = uuid.UUID("11111111-2222-4333-8444-555555555511")
PROFILE = "us.test.package-summary-model-v1"


class World(PackageWorld):
    def make(self, package_id: uuid.UUID, sub: str = "a-admin") -> Any:
        return self.req("POST", "/api/summaries", sub, json={"package_id": str(package_id)})


def envelope(*texts: str) -> dict[str, Any]:
    return file("envelope", [page(text) for text in texts or (PAGE_1, PAGE_2)])


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    db = step6_db
    db.execute(
        "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
        "strict_tools) VALUES (%s, 'Package summary model', %s, ARRAY['summary'], 2.00, 10.00, "
        "'active', false)",
        MODEL,
        PROFILE,
    )
    for tenant in ("a", "b"):
        db.execute(
            "INSERT INTO assay.tenant_models (tenant_id, model_id, job) VALUES (%s, %s, 'summary')",
            db.tenants[tenant],
            MODEL,
        )
        db.execute(
            "UPDATE assay.tenants SET summary_model = %s WHERE id = %s", MODEL, db.tenants[tenant]
        )
    bedrock = FakeBedrock(reply=lambda a: tool_reply([]))
    objects, storage = FakeObjects(), PackageStorage()
    app = create_app(
        verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
        databases=Databases(
            tenant_engine=db.app_tenant,
            platform_engine=db.platform_reader,
            writer_engine=db.platform_writer,
        ),
        cognito=FakeCognito(),
        provisioning=FakeProvisioning(),
        storage=storage,
        ingest=FakeQueue(),
        summarising=Summarising(
            bedrock=bedrock,
            profiles=frozenset({PROFILE}),
            cost_cap=Decimal("1.00"),
            texts=FakeTexts(),
            package_objects=objects,
        ),
    )
    with TestClient(app) as client:
        yield World(db, client, bedrock, FakeLog(), objects, storage)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _as_it_was(w: World) -> Iterator[None]:
    w.bedrock.reply = lambda a: tool_reply([])
    w.bedrock.sent.clear()
    w.objects.asked.clear()
    w.objects.down = False
    w.storage.packages_asked.clear()
    w.storage.asked.clear()
    w.storage.down = False
    yield
    with psycopg.connect(w.db.url, autocommit=True) as conn:
        packaged = "IN (SELECT id FROM assay.envelope_summaries WHERE package_id IS NOT NULL)"
        conn.execute(f"DELETE FROM assay.ai_usage WHERE summary_id {packaged}")
        conn.execute("DELETE FROM assay.envelope_summaries WHERE package_id IS NOT NULL")
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("DELETE FROM assay.audit_log WHERE detail ? 'package_id'")


# --- A summary of a package ------------------------------------------------------------------


def test_a_ready_packages_envelope_is_summarised_and_kept_word_for_word(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER, PAYMENTS, LATE, ACCOUNT, ADVICE])
    package_id = w.package(application(), envelope(), stub())
    answer = w.make(package_id)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["package_id"] == str(package_id) and body["document"] is None
    assert (body["status"], body["statements_given"], body["statements_shown"]) == (
        "complete",
        5,
        4,
    )
    assert body["summary"]["disclaimer"] == rules.DISCLAIMER
    # One envelope file: no place says which file.
    assert all(set(p) == {"page", "quote"} for s in body["sources"] for p in s["places"])

    key = keys.cases_summary_key(package_id, uuid.UUID(body["id"]))
    record = json.loads(w.objects.records[key])
    # What is kept is what was answered, and what a signer would be given is in it alone.
    assert record["summary"] == body["summary"]
    assert "000123456789" not in json.dumps(record)
    tenant = w.db.tenants["a"]
    assert w.storage.packages_asked == [
        (tenant, TEXT, "summary_package", package_id),
        (tenant, SUMMARY, "summary_record", package_id),
    ]
    assert w.storage.asked == []
    # Read again it is the same summary, and no model is asked.
    calls = len(w.bedrock.sent)
    again = w.req("GET", f"/api/summaries/{body['id']}").json()
    assert again == body
    assert len(w.bedrock.sent) == calls
    listed = w.req("GET", "/api/summaries").json()
    assert listed[0]["package_id"] == str(package_id)
    assert "summary" not in listed[0] and "sources" not in listed[0]


def test_only_the_envelope_is_sent_and_nothing_else_of_the_package(w: World) -> None:
    package_id = w.package(
        application("Application Onlyperson"),
        envelope(),
        stub("Stub Onlyperson"),
        front("Front Onlyperson"),
        back("BARCODE ONLYPERSON"),
        file("other", [page("OTHER ONLYPERSON FILE")]),
    )
    assert w.make(package_id).status_code == 200
    text = json.dumps(w.bedrock.sent)
    assert "PROMISSORY NOTE" in text and "LATE CHARGE" in text
    assert "onlyperson" not in text.lower() and str(package_id) not in text
    assert "PAY STUB" not in text and "DRIVER LICENSE" not in text


def test_a_statement_says_which_envelope_file_where_there_are_several(w: World) -> None:
    second = {
        **LATE,
        "places": [{"document": "D2", "page": 1, "quote": LATE["places"][0]["quote"]}],
    }
    w.bedrock.reply = lambda a: tool_reply([BORROWER, second])
    package_id = w.package(envelope(PAGE_1), envelope(PAGE_2))
    body = w.make(package_id).json()
    assert body["pages"] == 2
    assert [p["envelope_file"] for s in body["sources"] for p in s["places"]] == [1, 2]
    assert w.req("GET", f"/api/summaries/{body['id']}").json() == body


def test_each_statement_left_out_is_named_by_its_page_beside_the_summary_and_kept(
    w: World,
) -> None:
    unreadable = {"topic": "verdict", "text": "Sign it.", "places": []}
    w.bedrock.reply = lambda a: tool_reply([BORROWER, ADVICE, unreadable])
    package_id = w.package(envelope())
    body = w.make(package_id).json()
    page = ADVICE["places"][0]["page"]
    assert body["dropped_statements"] == [
        {"reason": "wording", "pages": [{"page": page, "envelope_file": None}]},
        {"reason": "not_valid", "pages": []},
    ]
    assert body["not_shown"] == {"wording": 1, "not_valid": 1}
    # Beside the summary and never in it, and with none of the statement's words anywhere.
    assert set(body["summary"]) == {"sections", "disclaimer"}
    assert ADVICE["text"] not in json.dumps(body) and "Sign it." not in json.dumps(body)
    assert w.req("GET", f"/api/summaries/{body['id']}").json() == body
    assert "dropped_statements" not in w.req("GET", "/api/summaries").json()[0]
    # A summary kept from before has no such list: it reads as not known.
    key = keys.cases_summary_key(package_id, uuid.UUID(body["id"]))
    record = json.loads(w.objects.records[key])
    assert ADVICE["text"] not in json.dumps(record)
    del record["dropped_statements"]
    w.objects.records[key] = json.dumps(record).encode()
    before = w.req("GET", f"/api/summaries/{body['id']}").json()
    assert "dropped_statements" not in before
    assert before["summary"] == body["summary"] and before["not_shown"] == body["not_shown"]


def test_a_statement_left_out_says_which_envelope_file_where_there_are_several(w: World) -> None:
    advice = {**ADVICE, "places": [{**ADVICE["places"][0], "document": "D2", "page": 1}]}
    w.bedrock.reply = lambda a: tool_reply([BORROWER, advice])
    body = w.make(w.package(envelope(PAGE_1), envelope(PAGE_2))).json()
    [dropped] = body["dropped_statements"]
    assert [p["envelope_file"] for p in dropped["pages"]] in ([1], [2])


def test_nothing_of_contract_analysis_is_in_a_summary_or_its_record(w: World) -> None:
    """The pay stub names another person: Contract Analysis would say so. A summary does
    not, and reads nothing that would let it."""
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    package_id = w.package(application(), envelope(), stub(OTHER))
    body = w.make(package_id).json()
    everything = json.dumps(body) + b"".join(w.objects.records.values()).decode()
    for word in ("Otherperson", "finding", "conflict", "concern", "commentary"):
        assert word not in everything, word
    assert w.db.rows("SELECT 1 FROM assay.analyses WHERE package_id = %s", package_id) == []


def test_the_database_keeps_counts_codes_and_ids(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER, PAYMENTS])
    package_id = w.package(envelope())
    body = w.make(package_id).json()
    assert w.db.rows(
        "SELECT package_id, document_id, attempt, pages, result_key FROM assay.envelope_summaries "
        "WHERE id = %s",
        body["id"],
    ) == [(package_id, None, None, 2, f"summary/{package_id}/{body['id']}.json")]
    stored = "\n".join(
        str(r)
        for table in ("envelope_summaries", "ai_usage", "audit_log", "packages")
        for r in w.db.rows(f"SELECT to_jsonb(t) FROM assay.{table} t")
    )
    for word in (*PLANTED, "borrower"):
        assert word not in stored, word
    [(detail,)] = w.db.rows(
        "SELECT detail FROM assay.audit_log WHERE action = 'envelope_summary_made' "
        "AND target_id = %s",
        body["id"],
    )
    assert detail["package_id"] == str(package_id) and "document_id" not in detail
    assert w.db.rows("SELECT job FROM assay.ai_usage WHERE summary_id = %s", body["id"]) == [
        ("summary",)
    ]


# --- What stops one, and who may -------------------------------------------------------------


@pytest.mark.parametrize(
    ("made", "status", "code"),
    [
        ({"status": "uploading", "read": None}, 409, "package_not_ready"),
        ({"status": "withdrawn"}, 409, "package_not_ready"),
        ({"read": None}, 409, "package_not_read"),
        ({"read": "failed"}, 409, "package_read_failed"),
        ({"tenant": "b"}, 404, "package_not_found"),
        ({"head": {"schema": 9}}, 502, "package_text_unavailable"),
    ],
)
def test_a_package_that_cannot_be_summarised_is_refused_before_any_call(
    w: World, made: dict[str, Any], status: int, code: str
) -> None:
    package_id = w.package(envelope(), **made)
    answer = w.make(package_id)
    assert (answer.status_code, answer.json()["detail"]) == (status, code)
    assert w.bedrock.sent == []


def test_a_package_with_no_envelope_has_nothing_to_summarise(w: World) -> None:
    package_id = w.package(application(), stub())
    answer = w.make(package_id)
    assert (answer.status_code, answer.json()["detail"]) == (409, "package_has_no_envelope")
    assert w.bedrock.sent == []


def test_a_document_or_a_package_and_never_both_or_neither(w: World) -> None:
    package_id = str(w.package(envelope()))
    bodies: tuple[dict[str, Any], ...] = (
        {},
        {"package_id": None},
        {"document_id": str(uuid.uuid4()), "package_id": package_id},
    )
    for body in bodies:
        assert w.req("POST", "/api/summaries", json=body).status_code == 422, body


def test_only_the_tenants_own_admins_reach_a_packages_summary(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    package_id = w.package(envelope())
    made = w.make(package_id).json()["id"]
    for sub in ("a-user", "b-user", "m-admin", "m-user"):
        assert w.make(package_id, sub).status_code == 403, sub
        assert w.req("GET", f"/api/summaries/{made}", sub).status_code == 403, sub
    assert w.make(package_id, "b-admin").json()["detail"] == "package_not_found"
    assert w.req("GET", f"/api/summaries/{made}", "b-admin").status_code == 404


def test_a_summary_that_cannot_be_stored_is_not_shown_and_the_call_is_recorded(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    package_id = w.package(envelope())
    w.objects.down = True
    body = w.make(package_id).json()
    assert (body["status"], body["error"]) == ("failed", "record_not_stored")
    assert body["summary"] is None and body["sources"] == [] and body["statements_shown"] == 0
    assert body["usage"]["tokens_in"] == 3000


def test_a_kept_summary_that_is_not_this_ones_is_never_given(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    package_id = w.package(envelope())
    one, two = w.make(package_id).json()["id"], w.make(package_id).json()["id"]
    of = {i: keys.cases_summary_key(package_id, uuid.UUID(i)) for i in (one, two)}
    w.objects.records[of[one]] = w.objects.records[of[two]]
    body = w.req("GET", f"/api/summaries/{one}").json()
    assert body["summary"] is None and body["sources"] == [] and body["status"] == "complete"


# --- The database's own rules (0043) ----------------------------------------------------------


def test_the_database_keeps_each_summary_in_its_own_place(w: World) -> None:
    package_id, other = w.package(envelope()), w.package(envelope())
    of_b = w.package(envelope(), tenant="b")

    def insert(package: uuid.UUID, key: str | None, document: uuid.UUID | None = None) -> None:
        one = uuid.uuid4()
        with psycopg.connect(w.db.url) as conn:
            conn.execute(
                "INSERT INTO assay.envelope_summaries (id, tenant_id, requested_by, status, "
                "model_id, pages, statements_given, statements_shown, wording_version, "
                "error_code, package_id, document_id, attempt, result_key) "
                "VALUES (%s, %s, %s, %s, %s, 1, 1, %s, 1, %s, %s, %s, %s, %s)",
                (
                    one,
                    w.db.tenants["a"],
                    w.db.users["a-admin"],
                    "complete" if key else "failed",
                    MODEL,
                    1 if key else 0,
                    None if key else "record_not_stored",
                    package,
                    document,
                    1 if document else None,
                    None if key is None else key.replace("{id}", str(one)),
                ),
            )
            conn.rollback()

    insert(package_id, f"summary/{package_id}/{{id}}.json")
    insert(package_id, None)
    for key in (
        f"commentary/{package_id}/{{id}}.json",
        f"summary/{other}/{{id}}.json",
        f"summary/{package_id}/{uuid.uuid4()}.json",
        "chat/analysis/{id}.json",
    ):
        with pytest.raises(psycopg.errors.CheckViolation, match="result_key"):
            insert(package_id, key)
    with pytest.raises(psycopg.errors.CheckViolation, match="subject"):
        insert(package_id, f"summary/{package_id}/{{id}}.json", uuid.uuid4())
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        insert(of_b, f"summary/{of_b}/{{id}}.json")


def test_migration_0043_gains_two_columns_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0042")
        before = state(name)
        _migrate(name, "0043")
        after = state(name)
        changed = {key for key in before if before[key] != after[key]}
        assert not changed & {"functions", "routines", "policies"}, changed
        gained = {row for row in set(after["columns"]) - set(before["columns"])}
        assert {(r[0], r[2]) for r in gained if r[0] not in ("migrator", "postgres")} == {
            ("app_tenant", "package_id"),
            ("app_tenant", "result_key"),
        }
        _migrate(name, "0042", down=True)
        assert state(name) == before
        _migrate(name, "0043")
        assert state(name) == after
    finally:
        _drop_database(name)
