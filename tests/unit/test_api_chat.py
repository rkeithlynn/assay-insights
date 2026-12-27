"""AI questions against a real PostgreSQL 17 (the demo slice of 2026-12-07): the routes, the
chunk-row check, the documents in play, the citations, the chat log and the usage rows.

Bedrock, the vector index and the chat log are stand-ins; the database is real, and the API
runs as `app_tenant` exactly as on Aurora."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from assay_api import accounts, query, security, timing
from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.bedrock import Embedded
from assay_api.database import Databases
from assay_api.routes.chat import Answering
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
    seed_embed_model,
)
from tests.unit.tokens import make_issuer

pytestmark = requires_db

TENANT = make_issuer("tenant")
PLATFORM = make_issuer("platform")
VIEWER = {"CloudFront-Viewer-Address": "198.51.100.7:44321", "User-Agent": "pytest-browser"}
DIMENSIONS = 8
NOTE_TEXT = "The borrower Ann Example promises to pay forty thousand dollars."
SCHEDULE_TEXT = "Payment schedule: twelve payments of 3,500.00 beginning January 2027."


@dataclass
class FakeBedrock:
    reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    sent: list[Mapping[str, Any]] = field(default_factory=list)
    embedded: list[str] = field(default_factory=list)

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedded:
        self.embedded.append(text)
        return Embedded((0.1,) * dimensions, 12, "embed-request")

    def converse(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        self.sent.append(arguments)
        return self.reply(arguments)


@dataclass
class FakeIndex:
    hits: list[Mapping[str, Any]] = field(default_factory=list)
    asked: list[StorageAccess] = field(default_factory=list)

    def query(
        self, ctx: StorageContext, vector: Sequence[float], top_k: int
    ) -> list[Mapping[str, Any]]:
        self.asked.append(ctx.access)
        return list(self.hits)


@dataclass
class FakeLog:
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    writers: list[StorageAccess] = field(default_factory=list)

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        self.writers.append(ctx.access)
        self.objects[(ctx.bucket, key)] = body

    def get(self, ctx: StorageContext, key: str) -> bytes:
        return self.objects[(ctx.bucket, key)]

    def get_many(self, ctx: StorageContext, wanted: Sequence[str]) -> list[bytes | None]:
        return [self.objects.get((ctx.bucket, key)) for key in wanted]


def tool_reply(
    answer: str, citations: list[dict[str, Any]], answered: bool = True
) -> Mapping[str, Any]:
    return {
        "stopReason": "tool_use",
        "usage": {"inputTokens": 1000, "outputTokens": 100},
        "ResponseMetadata": {"RequestId": "answer-request"},
        "output": {
            "message": {
                "content": [
                    {
                        "toolUse": {
                            "name": query.TOOL_NAME,
                            "input": {
                                "answered": answered,
                                "answer": answer,
                                "citations": citations,
                            },
                        }
                    }
                ]
            }
        },
    }


@dataclass
class World:
    db: Db
    client: TestClient
    bedrock: FakeBedrock
    index: FakeIndex
    log: FakeLog
    docs: dict[str, uuid.UUID]

    def req(self, method: str, path: str, sub: str = "a-user", **kwargs: Any) -> Any:
        tenant, role = USERS[sub]
        token = TENANT.mint(sub=sub, groups=[role], tenant_id=self.db.tenants[tenant], mfa=True)
        return self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}", **VIEWER}, **kwargs
        )


def _seed_document(
    db: Db,
    tenant: str,
    file_name: str,
    status: str,
    chunks: list[tuple[int, int, str]],
    content_attempt: int = 1,
) -> uuid.UUID:
    tenant_id = db.tenants[tenant]
    opener = next(db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin")
    batch = uuid.uuid4()
    doc = uuid.uuid4()
    db.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        batch,
        tenant_id,
        opener,
    )
    db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "content_attempt, attempt, page_count) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 3)",
        doc,
        tenant_id,
        batch,
        opener,
        file_name,
        status,
        content_attempt,
        content_attempt,
    )
    for chunk_no, page, content in chunks:
        db.execute(
            "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
            "char_start, char_end, text_sha256, chunking) VALUES (%s, %s, 1, %s, %s, 0, %s, %s, 1)",
            tenant_id,
            doc,
            chunk_no,
            page,
            len(content),
            hashlib.sha256(content.encode()).hexdigest(),
        )
    part = uuid.uuid4()
    db.execute(
        "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, end_page, "
        "form_type, method, attempt) VALUES (%s, %s, %s, 1, 3, 'general_form', 'model', 1)",
        part,
        tenant_id,
        doc,
    )
    for field_name, value, grounded, check, masked in (
        ("amount: Loan amount", "40000.00", True, "label_matches", False),
        ("rate: Annual percentage rate", "31.5", True, None, False),
        ("reference_number: Account number", "1111", True, "label_matches", True),
        ("party: Lender", "A wrong value", True, "another_label", False),
        ("date: Maturity", "2027-12-01", False, None, False),
    ):
        db.execute(
            "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, attempt, field, "
            "value, page_no, confidence, schema_version, grounded, label_check, masked) "
            "VALUES (%s, %s, %s, 1, %s, to_jsonb(%s::text), 2, 0.9, '2', %s, %s, %s)",
            tenant_id,
            part,
            doc,
            field_name,
            value,
            grounded,
            check,
            masked,
        )
    db.execute(
        "INSERT INTO assay.signers (tenant_id, document_id, name, email, signed_at, source, "
        "attempt) "
        "VALUES (%s, %s, 'Ann Example', 'ann@example.test', %s, 'audit_trail', 1)",
        tenant_id,
        doc,
        dt.datetime(2026, 11, 2, 14, 5, tzinfo=dt.UTC),
    )
    return doc


def hit(doc: uuid.UUID, chunk: int, page: int, content: str, attempt: int = 1) -> dict[str, Any]:
    return {
        "key": f"{doc}/{attempt}/{chunk:06d}",
        "distance": 0.1,
        "metadata": {
            "document_id": str(doc),
            "attempt": attempt,
            "page": page,
            "chunk": chunk,
            "text": content,
        },
    }


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    seed_embed_model(step6_db)
    for key in ("a", "b"):
        step6_db.execute(
            "UPDATE assay.tenants SET answer_model = %s WHERE id = %s",
            TEST_INGEST_MODEL,
            step6_db.tenants[key],
        )
    docs = {
        "note": _seed_document(
            step6_db,
            "a",
            "note-secret-name.pdf",
            "ready",
            [(0, 1, NOTE_TEXT), (1, 2, SCHEDULE_TEXT)],
        ),
        "pending": _seed_document(
            step6_db, "a", "pending.pdf", "needs_review", [(0, 1, "Not ready text")]
        ),
        "redone": _seed_document(
            step6_db,
            "a",
            "redone.pdf",
            "ready",
            [(0, 1, "Earlier attempt text")],
            content_attempt=2,
        ),
        "other": _seed_document(
            step6_db, "b", "other-tenant.pdf", "ready", [(0, 1, "Tenant B text")]
        ),
    }
    bedrock = FakeBedrock(reply=lambda a: tool_reply("An answer.", []))
    index, chat_log = FakeIndex(), FakeLog()
    app = create_app(
        verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
        databases=Databases(
            tenant_engine=step6_db.app_tenant,
            platform_engine=step6_db.platform_reader,
            writer_engine=step6_db.platform_writer,
        ),
        cognito=FakeCognito(),
        provisioning=FakeProvisioning(),
        storage=FakeStorage(),
        ingest=FakeQueue(),
        answering=Answering(
            bedrock=bedrock,
            index=index,
            profiles=frozenset({TEST_INGEST_PROFILE}),
            dimensions=DIMENSIONS,
            log=chat_log,
        ),
    )
    with TestClient(app) as client:
        yield World(step6_db, client, bedrock, index, chat_log, docs)


def conversation(w: World, sub: str = "a-user") -> str:
    response = w.req("POST", "/api/chat/conversations", sub)
    assert response.status_code == 201, response.text
    cid: str = response.json()["id"]
    return cid


def ask(w: World, cid: str, question: str, sub: str = "a-user") -> Any:
    return w.req(
        "POST", f"/api/chat/conversations/{cid}/messages", sub, json={"question": question}
    )


def test_a_question_is_answered_from_counted_passages_with_kept_citations(w: World) -> None:
    note = w.docs["note"]
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT), hit(note, 1, 2, SCHEDULE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(
        "Ann Example borrowed 40,000.00.",
        [
            {"document": "D1", "page": 1},
            {"document": "D1", "page": 2},
            {"document": "D1", "page": 9},
            {"document": "D7", "page": 1},
        ],
    )
    cid = conversation(w)
    response = ask(w, cid, "How much did Ann Example borrow?")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answered"] is True and body["answer"] == "Ann Example borrowed 40,000.00."
    # A passage's page and a field's page are kept; a page given for no document, and a
    # document that is not there, are dropped.
    assert [(c["document_id"], c["page"]) for c in body["citations"]] == [
        (str(note), 1),
        (str(note), 2),
    ]
    assert body["citations"][0]["file_name"] == "note-secret-name.pdf"
    assert w.index.asked[-1] is StorageAccess.READ
    assert w.log.writers[-1] is StorageAccess.CHAT


def test_what_the_model_is_sent_is_data_and_names_no_file_or_tenant(w: World) -> None:
    note = w.docs["note"]
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("x", [])
    ask(w, conversation(w), "Which loans are above 30 percent?")
    sent = json.dumps(w.bedrock.sent[-1])
    user = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
    assert "note-secret-name.pdf" not in sent and str(note) not in sent
    assert str(w.db.tenants["a"]) not in sent and "Tenant A" not in sent
    # The passage, the grounded unflagged fields (masked stays masked), the signer without email.
    assert NOTE_TEXT in user
    assert "Loan amount: 40000.00" in user and "Annual percentage rate: 31.5" in user
    assert "(masked, ending 1111)" in user
    assert "A wrong value" not in user  # flagged by the label guard
    assert "2027-12-01" not in user  # not grounded
    assert (
        "Signer: Ann Example, signed 2026-11-02 14:05 UTC" in user
        and "ann@example.test" not in user
    )
    # Another tenant's document and a document that is not ready are not in play.
    assert "Tenant B text" not in user and "Not ready text" not in user
    marker = user.split("\n", 1)[0].removeprefix("BEGIN DATA ")
    assert user.count(marker) == 2 and len(marker) == 32
    assert w.bedrock.sent[-1]["toolConfig"]["toolChoice"] == {"auto": {}}


def test_a_hit_with_no_chunk_row_or_another_text_is_dropped_and_raises_a_security_notice(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    note = w.docs["note"]
    w.index.hits = [
        hit(note, 0, 1, "Planted text that is not the chunk"),
        hit(note, 5, 1, NOTE_TEXT),
    ]
    w.bedrock.reply = lambda a: tool_reply("No.", [], answered=False)
    before = w.db.row("SELECT count(*) FROM assay.audit_log WHERE action = 'search_hit_mismatch'")
    response = ask(w, conversation(w), "Anything?")
    assert response.status_code == 200
    user = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
    assert "Planted text" not in user
    rows = w.db.rows(
        "SELECT category, detail FROM assay.audit_log WHERE action = 'search_hit_mismatch' "
        "ORDER BY at"
    )
    assert before is not None and len(rows) == before[0] + 2
    assert {r[1]["reason"] for r in rows[-2:]} == {query.TEXT_DIFFERS, query.NO_CHUNK_ROW}
    assert all(r[0] == "security" for r in rows)
    assert "Planted text" not in json.dumps([r[1] for r in rows])
    assert any("did not match its chunk row" in r.getMessage() for r in caplog.records)


def test_a_hit_of_a_document_not_ready_or_an_earlier_attempt_is_dropped_quietly(w: World) -> None:
    w.index.hits = [
        hit(w.docs["pending"], 0, 1, "Not ready text"),
        hit(w.docs["redone"], 0, 1, "Earlier attempt text"),
    ]
    before = w.db.row("SELECT count(*) FROM assay.audit_log WHERE action = 'search_hit_mismatch'")
    assert ask(w, conversation(w), "Anything?").status_code == 200
    after = w.db.row("SELECT count(*) FROM assay.audit_log WHERE action = 'search_hit_mismatch'")
    assert before == after
    user = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
    assert "Not ready text" not in user and "Earlier attempt text" not in user


def test_the_log_holds_the_question_and_no_database_row_or_log_line_does(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(
        "The secret answer words.", [{"document": "D1", "page": 1}]
    )
    cid = conversation(w)
    question = "A distinctive question about zebras?"
    body = ask(w, cid, question).json()
    stored = json.loads(next(v for (_, k), v in w.log.objects.items() if body["id"] in k))
    assert stored["question"] == question and stored["answer"] == "The secret answer words."
    dump = json.dumps(w.db.rows("SELECT * FROM assay.chat_audit"), default=str)
    dump += json.dumps(w.db.rows("SELECT * FROM assay.chat_conversations"), default=str)
    dump += json.dumps(
        w.db.rows("SELECT * FROM assay.ai_usage WHERE chat_audit_id IS NOT NULL"), default=str
    )
    assert "zebras" not in dump and "secret answer" not in dump
    assert not any(
        "zebras" in repr(r.__dict__) or "secret answer" in repr(r.__dict__) for r in caplog.records
    )
    usage = w.db.rows(
        "SELECT job, input_tokens, output_tokens FROM assay.ai_usage WHERE chat_audit_id = %s "
        "ORDER BY job",
        body["id"],
    )
    assert usage == [("embed", 12, 0), ("query", 1000, 100)]
    history = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert [m["question"] for m in history] == [question]


def test_another_users_conversation_is_never_served(w: World) -> None:
    cid = conversation(w, "a-user")
    assert w.req("GET", f"/api/chat/conversations/{cid}/messages", "a-admin").status_code == 404
    assert ask(w, cid, "Mine?", "a-admin").status_code == 404
    assert ask(w, cid, "Mine?", "b-admin").status_code == 404
    listed = w.req("GET", "/api/chat/conversations", "a-admin").json()
    assert cid not in [c["id"] for c in listed]


def test_a_reply_that_is_no_tool_call_is_asked_once_more(w: World) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    replies = iter(
        [
            {"stopReason": "end_turn", "output": {"message": {"content": [{"text": "prose"}]}}},
            tool_reply("Second time.", []),
        ]
    )
    w.bedrock.reply = lambda a: next(replies)
    body = ask(w, conversation(w), "Again?").json()
    assert body["answer"] == "Second time."


def test_a_model_the_api_may_not_call_is_refused(w: World) -> None:
    w.db.execute("UPDATE assay.tenants SET answer_model = NULL WHERE id = %s", w.db.tenants["b"])
    cid = conversation(w, "b-admin")
    assert ask(w, cid, "Anything?", "b-admin").json()["detail"] == "query_model_not_available"
    w.db.execute(
        "UPDATE assay.tenants SET answer_model = %s WHERE id = %s",
        TEST_INGEST_MODEL,
        w.db.tenants["b"],
    )


def test_a_tenant_admin_sees_what_each_answer_cost_and_a_tenant_user_does_not(w: World) -> None:
    """Under each answer, for tenant admins only (owner, 2026-12-07): the answer model, the
    tokens of the answer and of the question's embedding, and the cost, from the question's
    own usage rows."""
    note = w.docs["note"]
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    cid = conversation(w, "a-admin")
    body = ask(w, cid, "What did it cost?", "a-admin").json()
    rows = w.db.rows(
        "SELECT u.job, u.cost, m.name FROM assay.ai_usage u JOIN assay.ai_models m "
        "ON m.id = u.model_id WHERE u.chat_audit_id = %s ORDER BY u.job",
        body["id"],
    )
    assert [r[0] for r in rows] == ["embed", "query"]
    expected = {
        "model": rows[1][2],
        "answer_tokens_in": 1000,
        "answer_tokens_out": 100,
        "embedding_tokens_in": 12,
        "embedding_tokens_out": 0,
    }
    for answer in (
        body,
        w.req("GET", f"/api/chat/conversations/{cid}/messages", "a-admin").json()[0],
    ):
        usage = answer["usage"]
        assert {k: usage[k] for k in expected} == expected
        assert Decimal(usage["cost"]) == sum((Decimal(r[1]) for r in rows), Decimal(0)) > 0
    user_cid = conversation(w, "a-user")
    asked = ask(w, user_cid, "And for me?", "a-user").json()
    assert asked["usage"] is None
    listed = w.req("GET", f"/api/chat/conversations/{user_cid}/messages", "a-user").json()
    assert [m["usage"] for m in listed] == [None]


# --- The cap per question, the ceiling and the long-prompt prices (owner, 2026-12-13) --------


def _answering(w: World) -> Answering:
    found: Answering = w.client.app.state.answering  # type: ignore[attr-defined]
    return found


def test_a_question_that_could_cost_more_than_the_cap_is_refused_before_any_model_call(
    w: World,
) -> None:
    """One call at the model's ceiling, at its worst case, against the cap: refused before
    the question is embedded or any model is asked, and nothing is recorded."""
    cid = conversation(w)
    model = query.QueryModel("m", TEST_INGEST_PROFILE, Decimal("1.00"), Decimal("5.00"), True)
    at_ceiling = query.worst_case(model, query.ceiling_bytes(model))
    assert at_ceiling == Decimal("0.140288")
    embedded, sent = len(w.bedrock.embedded), len(w.bedrock.sent)
    usage = w.db.rows("SELECT count(*) FROM assay.ai_usage")[0][0]
    asked = w.db.rows("SELECT count(*) FROM assay.chat_audit")[0][0]
    answering = _answering(w)
    answering.question_cost_cap = Decimal("0.14")
    try:
        refused = ask(w, cid, "What is the loan amount?")
    finally:
        answering.question_cost_cap = None
    assert refused.status_code == 409
    assert refused.json()["detail"] == "question_over_cost_cap"
    assert (len(w.bedrock.embedded), len(w.bedrock.sent)) == (embedded, sent)
    assert w.db.rows("SELECT count(*) FROM assay.ai_usage")[0][0] == usage
    assert w.db.rows("SELECT count(*) FROM assay.chat_audit")[0][0] == asked
    # A cap a call at the ceiling fits under: the question is asked.
    answering.question_cost_cap = Decimal("0.15")
    try:
        w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
        w.bedrock.reply = lambda a: tool_reply("An answer.", [])
        assert ask(w, cid, "What is the loan amount?").status_code == 200
    finally:
        answering.question_cost_cap = None


def test_a_second_try_is_made_only_if_the_cap_has_room_for_it(w: World) -> None:
    """The first reply is no tool call. What it cost, and the second call's own worst case,
    must stay inside the cap, or the model is not asked again."""
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]

    def prose(tokens_in: int) -> Mapping[str, Any]:
        return {
            "stopReason": "end_turn",
            "usage": {"inputTokens": tokens_in, "outputTokens": 10},
            "output": {"message": {"content": [{"text": "prose"}]}},
        }

    answering = _answering(w)
    answering.question_cost_cap = Decimal("0.15")
    try:
        # A dear first call (0.14 of the 0.15): no room for a second, whose own worst case
        # is over a cent.
        replies = iter([prose(140_000), tool_reply("Second time.", [])])
        w.bedrock.reply = lambda a: next(replies)
        sent = len(w.bedrock.sent)
        body = ask(w, conversation(w, "a-admin"), "Once only?", "a-admin").json()
        assert len(w.bedrock.sent) == sent + 1
        assert body["answer"] == "The answer could not be produced. Try asking again."
        assert Decimal(body["usage"]["cost"]) <= Decimal("0.15")
        # A cheap first call: the second is made, as without a cap.
        replies = iter([prose(1_000), tool_reply("Second time.", [])])
        sent = len(w.bedrock.sent)
        body = ask(w, conversation(w, "a-admin"), "Twice?", "a-admin").json()
        assert len(w.bedrock.sent) == sent + 2
        assert body["answer"] == "Second time."
    finally:
        answering.question_cost_cap = None


def test_a_call_reported_above_the_threshold_is_costed_at_the_long_prompt_prices(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    w.db.execute(
        "UPDATE assay.ai_models SET long_prompt_tokens = 10000, long_price_in = 5, "
        "long_price_out = 25 WHERE id = %s",
        TEST_INGEST_MODEL,
    )
    try:
        w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
        under = dict(
            tool_reply("An answer.", []), usage={"inputTokens": 10_000, "outputTokens": 100}
        )
        over = dict(
            tool_reply("An answer.", []), usage={"inputTokens": 10_001, "outputTokens": 100}
        )
        costs: list[Decimal] = []
        for reply in (under, over):

            def answer(
                arguments: Mapping[str, Any], reply: Mapping[str, Any] = reply
            ) -> Mapping[str, Any]:
                return reply

            w.bedrock.reply = answer
            body = ask(w, conversation(w, "a-admin"), "What did it cost?", "a-admin").json()
            [(cost,)] = w.db.rows(
                "SELECT cost FROM assay.ai_usage WHERE chat_audit_id = %s AND job = 'query'",
                body["id"],
            )
            costs.append(Decimal(cost))
            # The request stayed under the model's ceiling in bytes.
            sent = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
            assert len(sent.encode("utf-8")) < 10_000 * 90 // 100 - 2048
        # At the threshold: 10,000 x 1 + 100 x 5. Above it: 10,001 x 5 + 100 x 25. Per million.
        assert costs == [Decimal("0.010500"), Decimal("0.052505")]
        said = [r for r in caplog.records if "above the model's long-prompt threshold" in r.message]
        assert len(said) == 1 and said[0].levelname == "ERROR"
        assert (said[0].input_tokens, said[0].long_prompt_tokens) == (10_001, 10_000)  # type: ignore[attr-defined]
    finally:
        w.db.execute(
            "UPDATE assay.ai_models SET long_prompt_tokens = NULL, long_price_in = NULL, "
            "long_price_out = NULL WHERE id = %s",
            TEST_INGEST_MODEL,
        )


def test_a_tenant_cannot_be_left_on_a_retired_query_model(w: World) -> None:
    """The database refuses retiring the model a tenant asks its questions of (migration
    0028): the Ask page can no longer meet a selected model that is not active."""
    import psycopg

    with pytest.raises(psycopg.errors.ForeignKeyViolation, match="fk_tenants_"):
        w.db.execute(
            "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", TEST_INGEST_MODEL
        )


# --- Question step timings (owner, 2026-12-19; migration 0030) ---------------------------------
#
# A clock the tests move: every step below takes exactly the time it is given, so each
# recorded number can be named. Nothing else moves it.


class Clock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds


# What each step of a question takes, in seconds.
STEPS = {"database": 0.25, "embed": 0.4, "vectors": 0.1, "answer": 3.0, "log": 0.05}


@pytest.fixture
def timed(w: World, monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(timing, "clock", clock)
    load, embed, search, put = (
        accounts.load_account,
        w.bedrock.embed,
        w.index.query,
        w.log.put,
    )

    def slow(step: str, call: Callable[..., Any]) -> Callable[..., Any]:
        def stepped(*args: Any, **kwargs: Any) -> Any:
            clock.tick(STEPS[step])
            return call(*args, **kwargs)

        return stepped

    monkeypatch.setattr(security, "load_account", slow("database", load))
    monkeypatch.setattr(w.bedrock, "embed", slow("embed", embed))
    monkeypatch.setattr(w.index, "query", slow("vectors", search))
    monkeypatch.setattr(w.log, "put", slow("log", put))
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]

    def answered(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        clock.tick(STEPS["answer"])
        return tool_reply("An answer.", [{"document": "D1", "page": 1}])

    w.bedrock.reply = answered
    return clock


def _timings(w: World, message_id: str) -> tuple[Any, ...]:
    [row] = w.db.rows(
        "SELECT db_wait_ms, search_ms, total_ms FROM assay.chat_audit WHERE id = %s", message_id
    )
    return tuple(row)


def _durations(w: World, message_id: str) -> list[tuple[Any, ...]]:
    return [
        tuple(r)
        for r in w.db.rows(
            "SELECT job, duration_ms FROM assay.ai_usage WHERE chat_audit_id = %s ORDER BY job",
            message_id,
        )
    ]


def test_each_step_of_a_question_is_timed_and_stored_with_it(w: World, timed: Clock) -> None:
    """The database wait at the caller check, the search (the embedding call and the vector
    query), each model call's row, and all of it: whole milliseconds, each where it belongs."""
    cid = conversation(w, "a-admin")
    # Opening the conversation was a request of its own, with its own caller check.
    before = timed.now
    body = ask(w, cid, "How long did it take?", "a-admin").json()
    assert round(timed.now - before, 6) == round(sum(STEPS.values()), 6)
    assert _timings(w, body["id"]) == (250, 500, 3800)
    assert _durations(w, body["id"]) == [("embed", 400), ("query", 3000)]


def test_an_admin_sees_the_timings_where_the_cost_is_and_a_user_sees_neither(
    w: World, timed: Clock
) -> None:
    cid = conversation(w, "a-admin")
    body = ask(w, cid, "And who sees it?", "a-admin").json()
    listed = w.req("GET", f"/api/chat/conversations/{cid}/messages", "a-admin").json()[0]
    for answer in (body, listed):
        usage = answer["usage"]
        assert (usage["total_ms"], usage["db_wait_ms"], usage["search_ms"], usage["answer_ms"]) == (
            3800,
            250,
            500,
            3000,
        )
        # Beside the cost, which is as it was.
        assert Decimal(usage["cost"]) > 0 and usage["answer_tokens_in"] == 1000
    user_cid = conversation(w, "a-user")
    asked = ask(w, user_cid, "And for me?", "a-user").json()
    assert asked["usage"] is None
    # Recorded all the same: who may read it does not decide what is kept.
    assert _timings(w, asked["id"]) == (250, 500, 3800)


def test_a_question_asked_once_more_has_one_usage_row_whose_duration_is_both_calls(
    w: World, timed: Clock
) -> None:
    replies = iter(
        [
            (1.25, {"stopReason": "end_turn", "output": {"message": {"content": [{"text": "x"}]}}}),
            (2.5, tool_reply("Second time.", [])),
        ]
    )

    def answered(arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        seconds, reply = next(replies)
        timed.tick(seconds)
        return reply

    w.bedrock.reply = answered
    body = ask(w, conversation(w, "a-admin"), "Twice?", "a-admin").json()
    assert body["answer"] == "Second time."
    assert _durations(w, body["id"]) == [("embed", 400), ("query", 3750)]
    assert body["usage"]["answer_ms"] == 3750
    assert _timings(w, body["id"]) == (250, 500, 250 + 500 + 3750 + 50)


def test_a_question_from_before_the_timings_shows_its_cost_and_no_timing(
    w: World, timed: Clock
) -> None:
    """Rows written before migration 0030 hold nothing in the four columns."""
    cid = conversation(w, "a-admin")
    body = ask(w, cid, "An older question?", "a-admin").json()
    w.db.execute(
        "UPDATE assay.chat_audit SET db_wait_ms = NULL, search_ms = NULL, total_ms = NULL "
        "WHERE id = %s",
        body["id"],
    )
    w.db.execute(
        "UPDATE assay.ai_usage SET duration_ms = NULL WHERE chat_audit_id = %s", body["id"]
    )
    usage = w.req("GET", f"/api/chat/conversations/{cid}/messages", "a-admin").json()[0]["usage"]
    assert Decimal(usage["cost"]) > 0
    assert [usage[k] for k in ("total_ms", "db_wait_ms", "search_ms", "answer_ms")] == [None] * 4


def test_the_timings_are_numbers_and_nothing_of_the_question_is_beside_them(
    w: World, timed: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    """Numbers only (owner, 2026-12-19): no question text, no document content, no name."""
    question = "A distinctive question about quokkas?"
    with caplog.at_level("INFO"):
        body = ask(w, conversation(w, "a-admin"), question, "a-admin").json()
    kinds = w.db.rows(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'assay' AND column_name IN "
        "('db_wait_ms', 'search_ms', 'total_ms', 'duration_ms') ORDER BY 1, 2"
    )
    assert [tuple(r) for r in kinds] == [
        ("ai_usage", "duration_ms", "integer"),
        # A Contract Analysis's own duration (migration 0033).
        ("analyses", "duration_ms", "integer"),
        ("chat_audit", "db_wait_ms", "integer"),
        ("chat_audit", "search_ms", "integer"),
        ("chat_audit", "total_ms", "integer"),
        # An Envelope summary's own duration (migration 0036).
        ("envelope_summaries", "duration_ms", "integer"),
    ]
    for value in (*_timings(w, body["id"]), *(d for _, d in _durations(w, body["id"]))):
        assert type(value) is int and value >= 0
    # The log line has the same numbers, and no word of the question or of a page.
    [said] = [r for r in caplog.records if r.message == "question answered"]
    assert (said.db_wait_ms, said.search_ms, said.embed_ms, said.answer_ms, said.total_ms) == (  # type: ignore[attr-defined]
        250,
        500,
        400,
        3000,
        3800,
    )
    assert "quokkas" not in repr(said.__dict__) and "borrower" not in repr(said.__dict__)


def test_a_duration_is_whole_milliseconds_never_negative_and_fits_its_column() -> None:
    assert timing.ms(0.0) == 0 and timing.ms(0.0004) == 0 and timing.ms(0.0006) == 1
    assert timing.ms(3.2) == 3200 and timing.ms(-1.0) == 0
    assert timing.ms(10.0**12) == timing.MAX_MS == 2**31 - 1


def test_every_caller_check_says_when_the_request_arrived_and_how_long_the_database_took(
    w: World, timed: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read at the route: the caller a route is handed carries both numbers."""
    seen: list[security.Caller] = []
    kept = query.counted

    def looked(conn: Any, hits: Any) -> Any:
        return kept(conn, hits)

    from assay_api.routes import chat as chat_route

    real = chat_route._own

    def own(caller: security.Caller, conversation_id: uuid.UUID) -> None:
        seen.append(caller)
        real(caller, conversation_id)

    monkeypatch.setattr(chat_route, "_own", own)
    monkeypatch.setattr(query, "counted", looked)
    started = timed.now
    ask(w, conversation(w, "a-admin"), "Arrived when?", "a-admin")
    [caller] = seen
    assert caller.db_wait_ms == 250
    # The request reached the check before the database was asked: nothing was waited for
    # in between here, and the conversation's own request came first.
    assert caller.arrived is not None and caller.arrived >= started
