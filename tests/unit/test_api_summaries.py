"""The Envelope summary against a real PostgreSQL 17 (owner, 2026-12-27): the summary
model as a tenant's third designation, the route that makes a summary, what is kept and
what is not, the retention setting, and who may do and see what.

Bedrock and the page texts are stand-ins; the database is real, and the API runs as
`app_tenant` exactly as on Aurora. Every document is made up."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.bedrock import BedrockFailed, Embedded
from assay_api.database import Databases
from assay_api.routes import billing
from assay_api.routes.summaries import Summarising
from assay_schemas import summary as rules
from assay_tss import keys
from assay_tss.models import StorageAccess, StorageContext
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import requires_db
from tests.unit.step6 import (
    TEST_INGEST_MODEL,
    TEST_INGEST_PROFILE,
    USERS,
    Db,
    FakeQueue,
    FakeStorage,
)
from tests.unit.tokens import make_issuer

pytestmark = requires_db

TENANT = make_issuer("tenant")
PLATFORM = make_issuer("platform")
VIEWER = {"CloudFront-Viewer-Address": "198.51.100.7:44321", "User-Agent": "pytest-browser"}
SUMMARY_MODEL = uuid.UUID("11111111-2222-4333-8444-555555555501")
SUMMARY_PROFILE = "us.test.summary-model-v1"
# A catalog model with the summary job that the API's role may not call.
NOT_CALLABLE = uuid.UUID("11111111-2222-4333-8444-555555555502")
# Words that are only in the made-up pages and answers: none may be in a database row.
PLANTED = ("Testperson", "Cobalt Harbor", "462.71", "18,500", "000123456789", "late charge")
FILE_NAME = "a-secret-file-name.pdf"

PAGE_1 = (
    "PROMISSORY NOTE\n"
    "Borrower: Mia Testperson\n"
    "Lender: Cobalt Harbor Lending, LLC (fictional)\n"
    "The Borrower promises to pay the Lender the principal amount of $18,500.00.\n"
    "The Borrower will make 48 monthly payments of $462.71 each.\n"
)
PAGE_2 = (
    "LATE CHARGE\n"
    "If a payment is more than 10 days late, the Borrower will pay a late charge of $25.00.\n"
    "Payments are drawn from the checking account numbered 000123456789.\n"
)


def statement(topic: str, words: str, page: int, quote: str) -> dict[str, Any]:
    return {
        "topic": topic,
        "text": words,
        "places": [{"document": "D1", "page": page, "quote": quote}],
    }


BORROWER = statement("parties", "The borrower is Mia Testperson.", 1, "Borrower: Mia Testperson")
PAYMENTS = statement(
    "payments",
    "The borrower makes 48 monthly payments of $462.71.",
    1,
    "48 monthly payments of $462.71 each",
)
# The model names page 1; the words are on page 2 and nowhere else.
LATE = statement(
    "costs",
    "A payment more than 10 days late adds a late charge of $25.00.",
    1,
    "If a payment is more than 10 days late, the Borrower will pay a late charge of $25.00.",
)
ADVICE = statement("costs", "The borrower should pay early.", 2, "late charge of $25.00")
ACCOUNT = statement(
    "payments",
    "Payments are drawn from checking account 000123456789.",
    2,
    "the checking account numbered 000123456789",
)
NOT_THERE = statement("costs", "There is an origination fee.", 1, "an origination fee of 2%")


@dataclass
class FakeBedrock:
    reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    sent: list[Mapping[str, Any]] = field(default_factory=list)

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedded:
        raise AssertionError("a summary embeds nothing")

    def converse(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        self.sent.append(arguments)
        return self.reply(arguments)


@dataclass
class FakeTexts:
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    readers: list[StorageAccess] = field(default_factory=list)

    def get(self, ctx: StorageContext, key: str, version_id: str) -> bytes | None:
        self.readers.append(ctx.access)
        return self.objects.get((key, version_id))


def tool_reply(statements: list[dict[str, Any]], tokens: tuple[int, int] = (3000, 900)) -> Any:
    return {
        "stopReason": "tool_use",
        "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
        "ResponseMetadata": {"RequestId": "summary-request"},
        "output": {
            "message": {
                "content": [
                    {"toolUse": {"name": rules.TOOL_NAME, "input": {"statements": statements}}}
                ]
            }
        },
    }


def prose() -> Any:
    return {
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1500, "outputTokens": 40},
        "output": {"message": {"content": [{"text": "Sign it. It is a fair loan."}]}},
    }


@dataclass
class World:
    db: Db
    client: TestClient
    bedrock: FakeBedrock
    texts: FakeTexts
    storage: FakeStorage
    summarising: Summarising
    docs: dict[str, uuid.UUID]

    def req(self, method: str, path: str, sub: str = "a-admin", **kwargs: Any) -> Any:
        tenant, role = USERS[sub]
        issuer = PLATFORM if tenant == "platform" else TENANT
        token = issuer.mint(sub=sub, groups=[role], tenant_id=self.db.tenants[tenant], mfa=True)
        return self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}", **VIEWER}, **kwargs
        )

    def make(self, name: str, sub: str = "a-admin") -> Any:
        return self.req("POST", "/api/summaries", sub, json={"document_id": str(self.docs[name])})

    def count(self) -> int:
        row = self.db.row("SELECT count(*) FROM assay.envelope_summaries")
        assert row is not None
        return int(row[0])


def _seed(
    db: Db,
    texts: FakeTexts,
    tenant: str,
    file_name: str,
    pages: list[str],
    *,
    status: str = "ready",
    page_count: int | None = None,
    with_text: bool = True,
) -> uuid.UUID:
    tenant_id = db.tenants[tenant]
    opener = next(db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin")
    batch, doc = uuid.uuid4(), uuid.uuid4()
    version = f"v-{doc.hex[:8]}"
    db.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        batch,
        tenant_id,
        opener,
    )
    db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "content_attempt, attempt, page_count, text_version_id, fields_version_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, 1, 1, %s, %s, 'f1')",
        doc,
        tenant_id,
        batch,
        opener,
        file_name,
        status,
        page_count if page_count is not None else len(pages),
        version,
    )
    if with_text:
        texts.objects[(keys.text_key(doc), version)] = json.dumps(
            {"document_id": str(doc), "pages": [{"text": page} for page in pages]}
        ).encode()
    return doc


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    db = step6_db
    for model, name, profile, jobs in (
        (SUMMARY_MODEL, "Summary test model", SUMMARY_PROFILE, ["query", "summary"]),
        (
            NOT_CALLABLE,
            "A summary model the API may not call",
            "us.test.not-callable-v1",
            ["summary"],
        ),
    ):
        db.execute(
            "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
            "status, strict_tools) VALUES (%s, %s, %s, %s, 2.00, 10.00, 'active', false)",
            model,
            name,
            profile,
            jobs,
        )
    texts = FakeTexts()
    docs = {
        "note": _seed(db, texts, "a", FILE_NAME, [PAGE_1, PAGE_2]),
        "pending": _seed(db, texts, "a", "pending.pdf", [PAGE_1], status="needs_review"),
        "long": _seed(db, texts, "a", "long.pdf", [PAGE_1], page_count=rules.MAX_PAGES + 1),
        "no_text": _seed(db, texts, "a", "no-text.pdf", [PAGE_1], with_text=False),
        "other": _seed(db, texts, "b", "other-tenant.pdf", [PAGE_1, PAGE_2]),
    }
    bedrock = FakeBedrock(reply=lambda a: tool_reply([]))
    storage = FakeStorage()
    summarising = Summarising(
        bedrock=bedrock,
        profiles=frozenset({TEST_INGEST_PROFILE, SUMMARY_PROFILE}),
        cost_cap=Decimal("1.00"),
        texts=texts,
    )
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
        summarising=summarising,
    )
    with TestClient(app) as client:
        yield World(db, client, bedrock, texts, storage, summarising, docs)


@pytest.fixture(autouse=True)
def _as_it_was(w: World) -> Iterator[None]:
    w.bedrock.reply = lambda a: tool_reply([])
    w.bedrock.sent.clear()
    w.texts.readers.clear()
    w.storage.asked.clear()
    w.summarising.cost_cap = Decimal("1.00")
    yield


def audit_rows(w: World, action: str) -> list[dict[str, Any]]:
    return [
        r[0]
        for r in w.db.rows(
            "SELECT detail FROM assay.audit_log WHERE action = %s ORDER BY at", action
        )
    ]


def models_body(summary: list[uuid.UUID] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ingest": [str(TEST_INGEST_MODEL)],
        "query": [str(TEST_INGEST_MODEL)],
    }
    if summary is not None:
        body["summary"] = [str(m) for m in summary]
    return body


def selection(summary: uuid.UUID | None = None) -> dict[str, Any]:
    body = {"ingest_model": str(TEST_INGEST_MODEL), "query_model": str(TEST_INGEST_MODEL)}
    if summary is not None:
        body["summary_model"] = str(summary)
    return body


# --- The designation ---------------------------------------------------------------------------


def test_a_tenant_starts_with_no_summary_model_and_can_make_no_summary(w: World) -> None:
    w.req("PUT", f"/api/admin/tenants/{w.db.tenants['a']}/models", "m-admin", json=models_body())
    settings = w.req("GET", "/api/settings/models").json()
    assert settings["available"]["summary"] == []
    assert settings["selected"]["summary"] is None
    made = w.make("note")
    assert (made.status_code, made.json()["detail"]) == (409, "summary_model_not_selected")
    assert w.bedrock.sent == [] and w.count() == 0
    # There is no fallback: the tenant's other models are not used for a summary.
    assert w.texts.readers == []


def test_only_a_master_admin_makes_summary_models_available_and_only_ones_with_the_job(
    w: World,
) -> None:
    path = f"/api/admin/tenants/{w.db.tenants['a']}/models"
    for sub in ("m-user", "a-admin", "a-user"):
        assert w.req("PUT", path, sub, json=models_body([SUMMARY_MODEL])).status_code == 403
    # The tenant's ingest model has no summary job.
    refused = w.req("PUT", path, "m-admin", json=models_body([TEST_INGEST_MODEL]))
    assert (refused.status_code, refused.json()["detail"]) == (409, "model_not_in_catalog")
    # A tenant keeps at least one once the list is given.
    assert w.req("PUT", path, "m-admin", json=models_body([])).status_code == 422

    changed = w.req("PUT", path, "m-admin", json=models_body([SUMMARY_MODEL, NOT_CALLABLE]))
    assert changed.status_code == 200
    body = changed.json()
    assert set(body["available"]["summary"]) == {str(SUMMARY_MODEL), str(NOT_CALLABLE)}
    # A tenant that had none is given the first of them, in the same change.
    assert body["selected"]["summary"] == str(SUMMARY_MODEL)
    assert audit_rows(w, "models_available_changed")[-1]["after"]["summary"] == [
        "us.test.not-callable-v1",
        SUMMARY_PROFILE,
    ]
    assert audit_rows(w, "model_selected")[-1] == {
        "job": "summary",
        "before": None,
        "after": SUMMARY_PROFILE,
        "reason": "the tenant had no model for this job",
    }
    # Leaving the summary job out of a later request leaves it as it is.
    again = w.req("PUT", path, "m-admin", json=models_body()).json()
    assert set(again["available"]["summary"]) == {str(SUMMARY_MODEL), str(NOT_CALLABLE)}
    # The other tenant has none.
    assert w.req("GET", "/api/settings/models", "b-admin").json()["available"]["summary"] == []


def test_a_tenant_admin_selects_the_summary_model_among_the_available_ones(w: World) -> None:
    assert w.req("PUT", "/api/settings/models", "a-user", json=selection()).status_code == 403
    refused = w.req("PUT", "/api/settings/models", json=selection(TEST_INGEST_MODEL))
    assert (refused.status_code, refused.json()["detail"]) == (409, "model_not_available")
    chosen = w.req("PUT", "/api/settings/models", json=selection(NOT_CALLABLE))
    assert chosen.status_code == 200
    assert chosen.json()["selected"]["summary"] == str(NOT_CALLABLE)
    assert audit_rows(w, "model_selected")[-1] == {
        "job": "summary",
        "before": SUMMARY_PROFILE,
        "after": "us.test.not-callable-v1",
    }
    # A model the API's own role may not call makes no summary, and no call.
    made = w.make("note")
    assert (made.status_code, made.json()["detail"]) == (409, "summary_model_not_available")
    assert w.bedrock.sent == []
    # A request that names no summary model leaves the selection as it is.
    kept = w.req("PUT", "/api/settings/models", json=selection()).json()
    assert kept["selected"]["summary"] == str(NOT_CALLABLE)
    back = w.req("PUT", "/api/settings/models", json=selection(SUMMARY_MODEL)).json()
    assert back["selected"]["summary"] == str(SUMMARY_MODEL)


def test_a_selected_summary_model_cannot_be_retired(w: World) -> None:
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as refused:
        w.db.execute("UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", SUMMARY_MODEL)
    assert "fk_tenants_summary_model_selectable" in str(refused.value)


def test_taking_the_selected_summary_model_away_moves_the_selection(w: World) -> None:
    path = f"/api/admin/tenants/{w.db.tenants['a']}/models"
    moved = w.req("PUT", path, "m-admin", json=models_body([NOT_CALLABLE])).json()
    assert moved["selected"]["summary"] == str(NOT_CALLABLE)
    assert audit_rows(w, "model_selected")[-1] == {
        "job": "summary",
        "before": SUMMARY_PROFILE,
        "after": "us.test.not-callable-v1",
        "reason": "the selected model is no longer available",
    }
    w.req("PUT", path, "m-admin", json=models_body([SUMMARY_MODEL, NOT_CALLABLE]))
    back = w.req("PUT", "/api/settings/models", json=selection(SUMMARY_MODEL)).json()
    assert back["selected"]["summary"] == str(SUMMARY_MODEL)


# --- Making a summary ----------------------------------------------------------------------


def test_a_summary_is_made_grounded_and_answered_with_exactly_what_a_signer_would_be_given(
    w: World,
) -> None:
    w.bedrock.reply = lambda a: tool_reply([LATE, PAYMENTS, ADVICE, BORROWER, ACCOUNT, NOT_THERE])
    made = w.make("note")
    assert made.status_code == 200
    body = made.json()
    assert body["status"] == "complete" and body["error"] is None
    # What a signer would be given: sections in the fixed order under code's headings, the
    # statements that are grounded, and code's closing sentences. Nothing else.
    assert body["summary"] == {
        "sections": [
            {
                "topic": "parties",
                "heading": "Who the documents name",
                "statements": ["The borrower is Mia Testperson."],
            },
            {
                "topic": "payments",
                "heading": "What is paid, and when",
                "statements": [
                    "The borrower makes 48 monthly payments of $462.71.",
                    "Payments are drawn from checking account \u2022\u2022\u2022\u2022 6789.",
                ],
            },
            {
                "topic": "costs",
                "heading": "Interest, fees and other charges",
                "statements": ["A payment more than 10 days late adds a late charge of $25.00."],
            },
        ],
        "disclaimer": rules.DISCLAIMER,
    }
    # Beside it, for the admin's check: where each statement comes from. The late charge's
    # page is the one that holds its words, not the one the model named.
    assert body["sources"] == [
        {
            "topic": "parties",
            "statement": 1,
            "places": [{"page": 1, "quote": "Borrower: Mia Testperson"}],
        },
        {
            "topic": "payments",
            "statement": 1,
            "places": [{"page": 1, "quote": "48 monthly payments of $462.71 each"}],
        },
        {
            "topic": "payments",
            "statement": 2,
            "places": [
                {"page": 2, "quote": "the checking account numbered \u2022\u2022\u2022\u2022 6789"}
            ],
        },
        {
            "topic": "costs",
            "statement": 1,
            "places": [{"page": 2, "quote": LATE["places"][0]["quote"]}],
        },
    ]
    assert (body["statements_given"], body["statements_shown"]) == (6, 4)
    assert body["not_shown"] == {"wording": 1, "not_grounded": 1}
    assert body["places_corrected"] == 1
    assert body["by_topic"] == {"parties": 1, "payments": 2, "costs": 1}
    assert body["document"]["file_name"] == FILE_NAME and body["pages"] == 2
    assert body["model"] == "Summary test model"
    assert body["requested_by"] == "a-admin@example.test"
    assert body["usage"]["tokens_in"] == 3000 and body["usage"]["tokens_out"] == 900
    # A whole sensitive number is nowhere in the answer.
    assert "000123456789" not in made.text

    # One call, to the tenant's selected summary model, with the pages as data and no file
    # name, tenant or ID.
    [sent] = w.bedrock.sent
    assert sent["modelId"] == SUMMARY_PROFILE
    whole = json.dumps(sent)
    assert FILE_NAME not in whole and "Tenant A" not in whole
    assert str(w.docs["note"]) not in whole and str(w.db.tenants["a"]) not in whole
    assert "Borrower: Mia Testperson" in whole
    # The text is read with a READ context and nothing is written to the tenant's bucket.
    assert w.texts.readers == [StorageAccess.READ]
    assert [(access, job) for _, access, job in w.storage.asked] == [
        (StorageAccess.READ, "summary_text")
    ]
    assert w.storage.buckets.objects == {}


def test_a_summarys_words_are_kept_nowhere(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER, PAYMENTS, LATE, ACCOUNT])
    made = w.make("note").json()
    assert made["summary"] is not None
    # Read again, it is its record alone.
    again = w.req("GET", f"/api/summaries/{made['id']}")
    assert again.status_code == 200
    body = again.json()
    assert body["summary"] is None and body["sources"] == []
    assert {k: body[k] for k in ("statements_given", "statements_shown", "status")} == {
        "statements_given": 4,
        "statements_shown": 4,
        "status": "complete",
    }
    listed = w.req("GET", "/api/summaries").json()
    assert made["id"] in [row["id"] for row in listed]
    assert all("summary" not in row and "sources" not in row for row in listed)
    # No row of any table holds a word of a page, a statement or a quote, or the file name
    # outside the document's own row.
    stored = []
    for table in ("envelope_summaries", "ai_usage", "audit_log"):
        stored += [
            json.dumps(row[0], default=str)
            for row in w.db.rows(f"SELECT to_jsonb(t) FROM assay.{table} t")
        ]
    everything = "\n".join(stored)
    for planted in (*PLANTED, FILE_NAME, "borrower"):
        assert planted not in everything, planted
    # The record: numbers and fixed codes.
    [(record, given, shown, version, pages)] = w.db.rows(
        "SELECT record, statements_given, statements_shown, wording_version, pages "
        "FROM assay.envelope_summaries WHERE id = %s",
        uuid.UUID(made["id"]),
    )
    assert rules.recorded(record) is not None
    assert (given, shown, version, pages) == (4, 4, rules.WORDING_VERSION, 2)


def test_each_summary_has_its_usage_row_and_its_audit_row(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER], tokens=(2500, 400))
    made = w.make("note").json()
    [(job, model, tokens_in, tokens_out, cost, document, analysis)] = w.db.rows(
        "SELECT job, model_id, input_tokens, output_tokens, cost, document_id, analysis_id "
        "FROM assay.ai_usage WHERE summary_id = %s",
        uuid.UUID(made["id"]),
    )
    assert (job, model, tokens_in, tokens_out) == ("summary", SUMMARY_MODEL, 2500, 400)
    assert cost == Decimal("0.009")  # 2,500 at $2.00 and 400 at $10.00 a million
    assert document is None and analysis is None
    detail = audit_rows(w, "envelope_summary_made")[-1]
    assert detail == {
        "document_id": str(w.docs["note"]),
        "pages": 2,
        "statements_given": 1,
        "statements_shown": 1,
        "model": "Summary test model",
        "status": "complete",
        "wording_version": rules.WORDING_VERSION,
    }
    [(category, target_type, label)] = w.db.rows(
        "SELECT category, target_type, target_label FROM assay.audit_log "
        "WHERE action = 'envelope_summary_made' AND target_id = %s",
        made["id"],
    )
    assert (category, target_type, label) == ("document", "envelope_summary", None)


def test_billing_shows_the_envelope_summary_under_a_purpose_of_its_own(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    w.make("note")
    assert billing.JOB_NAMES["summary"] == "Envelope summary"
    rows = w.req("GET", "/api/admin/billing", "m-user").json()["rows"]
    mine = [r for r in rows if r["job"] == "Envelope summary"]
    assert mine and all(r["calls"] >= 1 and r["model"] == "Summary test model" for r in mine)
    assert not [r for r in rows if r["job"] == "Contract Analysis"]


def test_a_usage_row_names_a_summary_only_for_the_summary_job(w: World) -> None:
    tenant = w.db.tenants["a"]
    insert = (
        "INSERT INTO assay.ai_usage (tenant_id, job, model_id, input_tokens, output_tokens, "
        "cost, summary_id, document_id) VALUES (%s, %s, %s, 1, 1, 0, %s, %s)"
    )
    for job, summary_id, document in (
        ("summary", None, None),
        ("query", uuid.uuid4(), None),
        ("summary", uuid.uuid4(), w.docs["note"]),
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            w.db.execute(insert, tenant, job, SUMMARY_MODEL, summary_id, document)


def test_with_no_answer_from_the_model_there_is_no_summary_and_the_record_says_so(
    w: World,
) -> None:
    def failing(_: Mapping[str, Any]) -> Mapping[str, Any]:
        raise BedrockFailed("ThrottlingException")

    w.bedrock.reply = failing
    made = w.make("note")
    assert made.status_code == 200
    body = made.json()
    assert (body["status"], body["error"]) == ("failed", "model_not_answered")
    assert body["summary"] is None and body["sources"] == []
    assert body["usage"] is None
    assert not w.db.rows(
        "SELECT 1 FROM assay.ai_usage WHERE summary_id = %s", uuid.UUID(body["id"])
    )


def test_a_reply_in_prose_is_asked_once_more_and_never_shown(w: World) -> None:
    w.bedrock.reply = lambda a: prose()
    body = w.make("note").json()
    assert len(w.bedrock.sent) == 2
    assert (body["status"], body["error"]) == ("failed", "model_not_answered")
    assert body["summary"] is None
    assert "fair loan" not in json.dumps(body)
    # Both calls were billed and are in the one usage row.
    assert body["usage"]["tokens_in"] == 3000 and body["usage"]["tokens_out"] == 80


def test_when_nothing_the_model_gave_is_in_the_document_there_is_no_summary(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([NOT_THERE, ADVICE])
    body = w.make("note").json()
    assert (body["status"], body["error"]) == ("failed", "no_statement_shown")
    assert body["summary"] is None and body["sources"] == []
    assert body["not_shown"] == {"not_grounded": 1, "wording": 1}
    assert (body["statements_given"], body["statements_shown"]) == (2, 0)


def test_the_answer_names_each_statement_left_out_and_a_record_read_again_does_not(
    w: World,
) -> None:
    unreadable = {"topic": "verdict", "text": "Sign it.", "places": []}
    w.bedrock.reply = lambda a: tool_reply([BORROWER, unreadable])
    body = w.make("note").json()
    assert body["dropped_statements"] == [{"reason": "not_valid", "pages": []}]
    again = w.req("GET", f"/api/summaries/{body['id']}").json()
    assert "dropped_statements" not in again and again["not_shown"] == {"not_valid": 1}


def test_a_statement_the_tool_cannot_read_is_left_out_by_itself(w: World) -> None:
    unreadable = {"topic": "verdict", "text": "Sign it.", "places": []}
    w.bedrock.reply = lambda a: tool_reply([BORROWER, unreadable])
    body = w.make("note").json()
    assert body["status"] == "complete"
    assert body["not_shown"] == {"not_valid": 1}
    assert (body["statements_given"], body["statements_shown"]) == (2, 1)
    assert "Sign it." not in json.dumps(body)


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("pending", 409, "document_not_ready"),
        ("other", 404, "document_not_found"),
        ("long", 409, "summary_too_many_pages"),
        ("no_text", 502, "document_text_unavailable"),
    ],
)
def test_a_summary_is_refused_before_any_model_is_called(
    w: World, name: str, status: int, code: str
) -> None:
    before = w.count()
    made = w.make(name)
    assert (made.status_code, made.json()["detail"]) == (status, code)
    assert w.bedrock.sent == [] and w.count() == before


def test_a_summary_that_could_cost_more_than_the_cap_is_refused(w: World) -> None:
    w.summarising.cost_cap = Decimal("0.01")
    before = w.count()
    made = w.make("note")
    assert (made.status_code, made.json()["detail"]) == (409, "summary_over_cost_cap")
    assert w.bedrock.sent == [] and w.count() == before


def test_an_unknown_document_and_a_malformed_request_make_nothing(w: World) -> None:
    unknown = w.req("POST", "/api/summaries", json={"document_id": str(uuid.uuid4())})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "document_not_found")
    for body in ({}, {"document_id": "x"}, {"document_id": str(w.docs["note"]), "model": "any"}):
        assert w.req("POST", "/api/summaries", json=body).status_code == 422
    assert w.bedrock.sent == []


# --- Who may do and see what -----------------------------------------------------------------


def test_only_the_tenants_own_admins_reach_a_summary(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    made = w.make("note").json()
    w.bedrock.sent.clear()
    paths: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/summaries", {"json": {"document_id": str(w.docs["note"])}}),
        ("GET", "/api/summaries", {}),
        ("GET", f"/api/summaries/{made['id']}", {}),
        ("GET", "/api/settings/retention", {}),
        ("GET", "/api/settings/retention/effect?summary_days=30", {}),
        ("PUT", "/api/settings/retention", {"json": {"summary_days": 30}}),
    ]
    for sub in ("a-user", "b-user", "m-admin", "m-user"):
        for method, path, kwargs in paths:
            assert w.req(method, path, sub, **kwargs).status_code == 403, (sub, method, path)
    # A suspended tenant's admin is refused by the account check.
    assert w.req("GET", "/api/summaries", "s-admin").status_code == 403
    # Another tenant's admin sees none of it.
    assert w.req("GET", f"/api/summaries/{made['id']}", "b-admin").status_code == 404
    assert w.req("GET", "/api/summaries", "b-admin").json() == []
    assert w.bedrock.sent == []
    # No token, no answer.
    assert w.client.get("/api/summaries").status_code == 401


def test_no_master_view_and_no_other_role_has_the_summaries_table(w: World) -> None:
    with psycopg.connect(w.db.url) as conn:
        grants = conn.execute(
            "SELECT grantee, privilege_type FROM information_schema.table_privileges "
            "WHERE table_schema = 'assay' AND table_name = 'envelope_summaries' "
            "AND grantee NOT IN ('migrator', 'postgres', 'rds_master_test')"
        ).fetchall()
        views = conn.execute(
            "SELECT viewname FROM pg_views WHERE schemaname = 'platform' "
            "AND definition ILIKE '%envelope_summaries%'"
        ).fetchall()
    assert sorted(grants) == [("app_tenant", "INSERT"), ("app_tenant", "SELECT")]
    assert views == []
    # As the tenant's own role: its rows only, nothing changed, nothing deleted.
    with w.db.app_tenant.connect() as conn:
        conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(w.db.tenants["b"])}
        )
        assert conn.execute(text("SELECT count(*) FROM assay.envelope_summaries")).scalar_one() == 0
        for statement_ in (
            "UPDATE assay.envelope_summaries SET statements_shown = 0",
            "DELETE FROM assay.envelope_summaries",
        ):
            with pytest.raises(Exception, match="permission denied"), conn.begin_nested():
                conn.execute(text(statement_))


def test_nothing_delivers_a_summary(w: World) -> None:
    """Three routes speak of a summary: make one, list the records, read one record. A fourth
    (Head 49) is a count for Settings: how many a shorter period would remove. None sends,
    shares or exports one."""
    paths = w.client.app.openapi()["paths"]  # type: ignore[attr-defined]
    routes = {
        (method.upper(), path)
        for path, methods in paths.items()
        if "summar" in path
        for method in methods
    }
    # No path of the API speaks of delivering, sending or sharing anything.
    assert not [path for path in paths if re.search(r"deliver|share|signer", path)]
    assert routes == {
        ("POST", "/api/summaries"),
        ("GET", "/api/summaries"),
        ("GET", "/api/summaries/{summary_id}"),
        ("GET", "/api/settings/retention/kept-summaries/effect"),
    }


# --- Retention -----------------------------------------------------------------------------


def test_the_summarys_period_is_thirteen_months_unless_the_admin_chooses_fewer(w: World) -> None:
    assert w.req("GET", "/api/settings/retention").json() == {
        "summary_days": 396,
        "summary_days_least": 1,
        "summary_days_most": 396,
    }
    for days in (0, 397, -1, 1.5, "thirty"):
        refused = w.req("PUT", "/api/settings/retention", json={"summary_days": days})
        assert refused.status_code == 422, days
    assert (
        w.req("PUT", "/api/settings/retention", json={"summary_days": 30, "x": 1}).status_code
        == 422
    )
    assert not audit_rows(w, "retention_changed")


def test_the_page_can_ask_what_a_shorter_period_would_remove_before_saving_it(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([BORROWER])
    old = w.make("note").json()["id"]
    w.db.execute(
        "UPDATE assay.envelope_summaries SET requested_at = now() - interval '45 days' "
        "WHERE id = %s",
        uuid.UUID(old),
    )
    effect = w.req("GET", "/api/settings/retention/effect?summary_days=30").json()
    assert effect == {"summary_days": 30, "summaries": 1}
    assert w.req("GET", "/api/settings/retention/effect?summary_days=60").json()["summaries"] == 0
    # Asking changes nothing and writes no audit row.
    assert w.req("GET", "/api/settings/retention").json()["summary_days"] == 396
    assert not audit_rows(w, "retention_changed")
    for bad in ("0", "397", "x"):
        assert w.req("GET", f"/api/settings/retention/effect?summary_days={bad}").status_code == 422
    # The other tenant's count is its own.
    theirs = w.req("GET", "/api/settings/retention/effect?summary_days=1", "b-admin").json()
    assert theirs["summaries"] == 0


def test_a_change_of_period_is_saved_and_audited_and_removes_nothing(w: World) -> None:
    before = w.count()
    saved = w.req("PUT", "/api/settings/retention", json={"summary_days": 30})
    assert saved.status_code == 200 and saved.json()["summary_days"] == 30
    [detail] = audit_rows(w, "retention_changed")
    assert detail == {"rule": "envelope_summary", "before": 396, "after": 30, "records_older": 1}
    [(category, actor, target)] = w.db.rows(
        "SELECT category, actor_email, target_type FROM assay.audit_log "
        "WHERE action = 'retention_changed'"
    )
    assert (category, actor, target) == ("tenant", "a-admin@example.test", "tenant")
    # Saving the same period again writes no second row.
    assert w.req("PUT", "/api/settings/retention", json={"summary_days": 30}).status_code == 200
    assert len(audit_rows(w, "retention_changed")) == 1
    # Nothing is removed: no job removes by this period yet, and the API deletes nothing.
    assert w.count() == before
    # The other tenant's period is its own.
    assert w.req("GET", "/api/settings/retention", "b-admin").json()["summary_days"] == 396
    w.req("PUT", "/api/settings/retention", json={"summary_days": 396})


def test_the_database_holds_the_periods_limits_for_every_role(w: World) -> None:
    tenant = w.db.tenants["a"]
    for days in (0, 397, -5):
        with pytest.raises(psycopg.errors.CheckViolation) as refused:
            w.db.execute(
                "UPDATE assay.tenants SET summary_retention_days = %s WHERE id = %s", days, tenant
            )
        assert "ck_tenants_summary_retention_days" in str(refused.value)
    with pytest.raises(psycopg.errors.NotNullViolation):
        w.db.execute("UPDATE assay.tenants SET summary_retention_days = NULL WHERE id = %s", tenant)
    # As the tenant's own role: the same refusal, and no other tenant's row is reached.
    with w.db.app_tenant.connect() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)})
        with (
            pytest.raises(Exception, match="ck_tenants_summary_retention_days"),
            conn.begin_nested(),
        ):
            conn.execute(text("UPDATE assay.tenants SET summary_retention_days = 0"))
        changed = conn.execute(
            text("UPDATE assay.tenants SET summary_retention_days = 10 WHERE id = :other"),
            {"other": w.db.tenants["b"]},
        )
        assert changed.rowcount == 0
        conn.rollback()
