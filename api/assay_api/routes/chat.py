"""AI questions (BUILD_SPEC.md sections 9 and 10; the demo slice of 2026-12-07).

Tenant admins and tenant users. A conversation is visible only to the user who started it:
every route reads it by its ID and the caller's own user ID, and answers 404 for anyone
else's. The answer arrives whole (owner, 2026-12-07: no streaming for the demo).

A question, its passages and its answer are written under `chat/` in the tenant's bucket and
nowhere else; the database holds IDs, the model and the token counts only, and no log line
holds any of it (owner, 2026-12-07). `assay_api.query` has the retrieval rules.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from decimal import Decimal
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import status as http
from pydantic import BaseModel, Field
from sqlalchemy import text

from assay_api import query, timing
from assay_api.bedrock import Bedrock, BedrockFailed
from assay_api.requestinfo import request_info
from assay_api.routes.batches import StorageDep
from assay_api.security import Caller, TenantMember
from assay_db import audit
from assay_tss import keys
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess, StorageContext

router = APIRouter()
log = logging.getLogger(__name__)

# Most conversations listed, and most questions of one conversation shown.
MAX_CONVERSATIONS = 100
MAX_MESSAGES = 50
# The security audit row of a search hit that did not match its chunk row.
SECURITY = "security"
HIT_MISMATCH = "search_hit_mismatch"


# --- Shapes -------------------------------------------------------------------------------


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=query.MAX_QUESTION_CHARS)


class ConversationOut(BaseModel):
    id: uuid.UUID
    created_at: dt.datetime
    questions: int
    last_asked_at: dt.datetime | None


class CitationOut(BaseModel):
    document_id: uuid.UUID
    file_name: str
    page: int


class AnswerUsage(BaseModel):
    """What one question cost, from its `ai_usage` rows (each priced at the catalog's prices
    when it was asked). Tenant admins only (owner, 2026-12-07)."""

    model: str | None
    answer_tokens_in: int
    answer_tokens_out: int
    embedding_tokens_in: int
    embedding_tokens_out: int
    cost: Decimal
    # How long the question took, in whole milliseconds (owner, 2026-12-19; migration
    # 0030). Nothing for a question asked before it was recorded.
    # - total: from the request reaching the API until the answer was stored;
    # - database: the wait for the database at the caller check;
    # - search: the question's embedding call and the vector query;
    # - answer: the answer model's call, or both calls when it was asked once more.
    total_ms: int | None = None
    db_wait_ms: int | None = None
    search_ms: int | None = None
    answer_ms: int | None = None


class AnswerOut(BaseModel):
    id: uuid.UUID
    asked_at: dt.datetime
    question: str
    answered: bool
    answer: str
    citations: list[CitationOut]
    # Tenant admins only; nothing for a tenant user.
    usage: AnswerUsage | None = None


# --- Dependencies and helpers -----------------------------------------------------------------


class ChatLog(Protocol):
    """Where a question, its passages and its answer are kept: `chat/` in the tenant's
    bucket. Written with a CHAT context, read with a READ context."""

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None: ...

    def get(self, ctx: StorageContext, key: str) -> bytes: ...


class S3ChatLog:
    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        if ctx.access is not StorageAccess.CHAT or not key.startswith(keys.CHAT_PREFIX):
            raise ValueError("the chat log is written under chat/ with a CHAT context only")
        ctx.session().client("s3", region_name=ctx.region).put_object(
            Bucket=ctx.bucket, Key=key, Body=body, ContentType="application/json"
        )

    def get(self, ctx: StorageContext, key: str) -> bytes:
        body: bytes = (
            ctx.session()
            .client("s3", region_name=ctx.region)
            .get_object(Bucket=ctx.bucket, Key=key)["Body"]
            .read()
        )
        return body


class Answering:
    """What a question needs besides storage: Bedrock, the vector index, the chat log, the
    profiles the API may call (`QUERY_PROFILES`), the index's size
    (`VECTOR_DIMENSIONS`) and the most one question may cost in US dollars
    (`QUESTION_COST_CAP`; owner, 2026-12-13). No cap given: none is applied."""

    def __init__(
        self,
        *,
        bedrock: Bedrock,
        index: query.VectorIndex,
        profiles: frozenset[str],
        dimensions: int,
        log: ChatLog | None = None,
        question_cost_cap: Decimal | None = None,
    ) -> None:
        self.bedrock = bedrock
        self.index = index
        self.profiles = profiles
        self.dimensions = dimensions
        self.log: ChatLog = log or S3ChatLog()
        self.question_cost_cap = question_cost_cap


def answering(request: Request) -> Answering:
    value: Answering | None = getattr(request.app.state, "answering", None)
    if value is None:
        raise HTTPException(
            status_code=http.HTTP_503_SERVICE_UNAVAILABLE, detail="query_not_available"
        )
    return value


AnsweringDep = Annotated[Answering, Depends(answering)]


def _own(caller: Caller, conversation_id: uuid.UUID) -> None:
    found = caller.conn.execute(
        text("SELECT 1 FROM assay.chat_conversations WHERE id = :id AND user_id = :user"),
        {"id": conversation_id, "user": caller.account.user_id},
    ).first()
    if found is None:
        raise HTTPException(status_code=http.HTTP_404_NOT_FOUND, detail="conversation_not_found")


def _context(store: Any, caller: Caller, access: StorageAccess, job: str) -> StorageContext:
    try:
        ctx: StorageContext = store.context(caller.account.tenant_id, access, job)
    except TssRequestError:
        raise HTTPException(
            status_code=http.HTTP_503_SERVICE_UNAVAILABLE, detail="storage_unavailable"
        ) from None
    return ctx


def _read(chat_log: ChatLog, ctx: StorageContext, key: str | None) -> dict[str, Any] | None:
    if not key or not key.startswith(keys.CHAT_PREFIX):
        return None
    try:
        stored = json.loads(chat_log.get(ctx, key))
    except Exception as exc:
        log.error("a chat log could not be read", extra={"error": type(exc).__name__})
        return None
    return stored if isinstance(stored, dict) else None


def _prior_turns(
    conn: Any, chat_log: ChatLog, ctx: StorageContext, caller: Caller, conversation_id: uuid.UUID
) -> list[tuple[str, str]]:
    rows = conn.execute(
        text(
            "SELECT log_s3_key FROM assay.chat_audit "
            "WHERE conversation_id = :id AND user_id = :user "
            "ORDER BY asked_at DESC LIMIT :most"
        ),
        {"id": conversation_id, "user": caller.account.user_id, "most": query.PRIOR_TURNS},
    ).all()
    turns: list[tuple[str, str]] = []
    for r in reversed(rows):
        stored = _read(chat_log, ctx, r.log_s3_key)
        if (
            stored
            and isinstance(stored.get("question"), str)
            and isinstance(stored.get("answer"), str)
        ):
            turns.append((stored["question"], stored["answer"]))
    return turns


def _answer_out(message_id: uuid.UUID, asked_at: dt.datetime, stored: dict[str, Any]) -> AnswerOut:
    citations = []
    for c in stored.get("citations") or []:
        try:
            citations.append(
                CitationOut(
                    document_id=uuid.UUID(c["document_id"]),
                    file_name=str(c["file_name"]),
                    page=int(c["page"]),
                )
            )
        except KeyError, ValueError, TypeError:
            continue
    return AnswerOut(
        id=message_id,
        asked_at=asked_at,
        question=str(stored.get("question") or ""),
        answered=bool(stored.get("answered")),
        answer=str(stored.get("answer") or ""),
        citations=citations,
    )


USAGE = (
    "SELECT u.chat_audit_id, u.job, u.input_tokens, u.output_tokens, u.cost, u.duration_ms, "
    "m.name FROM assay.ai_usage u LEFT JOIN assay.ai_models m ON m.id = u.model_id "
    "WHERE u.chat_audit_id = ANY(:ids)"
)
# Each question's own timings. Numbers only.
TIMINGS = "SELECT id, db_wait_ms, search_ms, total_ms FROM assay.chat_audit WHERE id = ANY(:ids)"


def _usages(caller: Caller, ids: list[uuid.UUID]) -> dict[uuid.UUID, AnswerUsage]:
    """Each question's model, tokens and cost, read from its own usage rows (the caller's
    tenant's, by row security). For tenant admins only: a tenant user gets nothing."""
    if caller.account.role != "tenant-admin" or not ids:
        return {}
    rows = caller.conn.execute(text(USAGE), {"ids": ids}).all()
    out: dict[uuid.UUID, AnswerUsage] = {}
    for r in rows:
        u = out.setdefault(
            r.chat_audit_id,
            AnswerUsage(
                model=None,
                answer_tokens_in=0,
                answer_tokens_out=0,
                embedding_tokens_in=0,
                embedding_tokens_out=0,
                cost=Decimal(0),
            ),
        )
        if r.job == "query":
            u.model = r.name
            u.answer_tokens_in += int(r.input_tokens or 0)
            u.answer_tokens_out += int(r.output_tokens or 0)
            if r.duration_ms is not None:
                u.answer_ms = (u.answer_ms or 0) + int(r.duration_ms)
        elif r.job == "embed":
            u.embedding_tokens_in += int(r.input_tokens or 0)
            u.embedding_tokens_out += int(r.output_tokens or 0)
        u.cost += Decimal(r.cost or 0)
    # The timings are shown where the cost is: only for a question that has usage rows.
    for t in caller.conn.execute(text(TIMINGS), {"ids": list(out)}).all() if out else ():
        u = out[t.id]
        u.total_ms, u.db_wait_ms, u.search_ms = t.total_ms, t.db_wait_ms, t.search_ms
    return out


def _usage(
    conn: Any,
    caller: Caller,
    chat_audit_id: uuid.UUID,
    job: str,
    model_id: uuid.UUID,
    profile: str,
    operation: str,
    tokens_in: int,
    tokens_out: int,
    cost: Any,
    request_id: str | None,
    duration_ms: int,
) -> None:
    conn.execute(
        text(
            "INSERT INTO assay.ai_usage (tenant_id, job, model_id, chat_audit_id, input_tokens, "
            "output_tokens, cost, request_id, service, operation, model_version, step, "
            "duration_ms) VALUES (:tenant, :job, :model, :chat, :tin, :tout, :cost, :rid, "
            "'bedrock', :op, :profile, :step, :duration)"
        ),
        {
            "tenant": caller.account.tenant_id,
            "job": job,
            "model": model_id,
            "chat": chat_audit_id,
            "tin": tokens_in,
            "tout": tokens_out,
            "cost": cost,
            "rid": request_id,
            "op": operation,
            "profile": profile,
            "step": job,
            "duration": duration_ms,
        },
    )


def _security_notice(
    caller: Caller, request: Request, conversation_id: uuid.UUID, d: query.Dropped
) -> None:
    """A search hit that did not count against its chunk row: an ERROR line and a security
    audit row, IDs and codes only (owner, 2026-12-07)."""
    log.error(
        "a search hit did not match its chunk row",
        extra={"reason": d.reason, "document_id": str(d.document_id) if d.document_id else None},
    )
    a = caller.account
    audit.write(
        caller.conn,
        tenant_id=a.tenant_id,
        actor=audit.AuditActor(role=a.role, user_id=a.user_id, email=a.email),
        category=SECURITY,
        action=HIT_MISMATCH,
        target_type="document" if d.document_id else None,
        target_id=str(d.document_id) if d.document_id else None,
        target_label=None,
        detail={
            "reason": d.reason,
            "attempt": d.attempt,
            "chunk": d.chunk,
            "conversation_id": str(conversation_id),
        },
        request=request_info(request),
    )


# --- Routes ---------------------------------------------------------------------------------


@router.get("/chat/conversations")
def list_conversations(caller: TenantMember) -> list[ConversationOut]:
    rows = caller.conn.execute(
        text(
            "SELECT c.id, c.created_at, count(a.id) AS questions, max(a.asked_at) AS last_asked "
            "FROM assay.chat_conversations c LEFT JOIN assay.chat_audit a "
            "ON a.tenant_id = c.tenant_id AND a.conversation_id = c.id "
            "WHERE c.user_id = :user GROUP BY c.id, c.created_at "
            "ORDER BY coalesce(max(a.asked_at), c.created_at) DESC LIMIT :most"
        ),
        {"user": caller.account.user_id, "most": MAX_CONVERSATIONS},
    ).all()
    return [
        ConversationOut(
            id=r.id, created_at=r.created_at, questions=r.questions, last_asked_at=r.last_asked
        )
        for r in rows
    ]


@router.post("/chat/conversations", status_code=http.HTTP_201_CREATED)
def start_conversation(caller: TenantMember) -> ConversationOut:
    # No title: a title made from the question would put its words in a database row.
    row = caller.conn.execute(
        text(
            "INSERT INTO assay.chat_conversations (tenant_id, user_id) "
            "VALUES (:tenant, :user) RETURNING id, created_at"
        ),
        {"tenant": caller.account.tenant_id, "user": caller.account.user_id},
    ).one()
    return ConversationOut(id=row.id, created_at=row.created_at, questions=0, last_asked_at=None)


@router.get("/chat/conversations/{conversation_id}/messages")
def list_messages(
    conversation_id: uuid.UUID, caller: TenantMember, store: StorageDep, answering: AnsweringDep
) -> list[AnswerOut]:
    _own(caller, conversation_id)
    rows = caller.conn.execute(
        text(
            "SELECT id, asked_at, log_s3_key FROM assay.chat_audit "
            "WHERE conversation_id = :id AND user_id = :user ORDER BY asked_at LIMIT :most"
        ),
        {"id": conversation_id, "user": caller.account.user_id, "most": MAX_MESSAGES},
    ).all()
    if not rows:
        return []
    ctx = _context(store, caller, StorageAccess.READ, "chat_history")
    usages = _usages(caller, [r.id for r in rows])
    out: list[AnswerOut] = []
    for r in rows:
        stored = _read(answering.log, ctx, r.log_s3_key)
        if stored is None:
            continue
        answer = _answer_out(r.id, r.asked_at, stored)
        answer.usage = usages.get(r.id)
        out.append(answer)
    return out


@router.post("/chat/conversations/{conversation_id}/messages")
def ask(
    conversation_id: uuid.UUID,
    body: QuestionIn,
    caller: TenantMember,
    store: StorageDep,
    answering: AnsweringDep,
    request: Request,
) -> AnswerOut:
    _own(caller, conversation_id)
    question = " ".join(body.question.split())
    if not question:
        raise HTTPException(status_code=http.HTTP_422_UNPROCESSABLE_ENTITY, detail="question_empty")
    conn = caller.conn
    selected = conn.execute(
        text(
            "SELECT m.id, m.profile_id, m.price_in, m.price_out, m.strict_tools, "
            "m.long_prompt_tokens, m.long_price_in, m.long_price_out "
            "FROM assay.tenants t JOIN assay.ai_models m ON m.id = t.answer_model "
            "WHERE t.id = :tenant AND m.status = 'active' AND 'query' = ANY(m.jobs)"
        ),
        {"tenant": caller.account.tenant_id},
    ).one_or_none()
    if selected is None or selected.profile_id not in answering.profiles:
        raise HTTPException(status_code=http.HTTP_409_CONFLICT, detail="query_model_not_available")
    model = query.QueryModel(
        model_id=selected.id,
        profile_id=selected.profile_id,
        price_in=Decimal(selected.price_in),
        price_out=Decimal(selected.price_out),
        strict_tools=bool(selected.strict_tools),
        long_prompt_tokens=selected.long_prompt_tokens,
        long_price_in=(None if selected.long_price_in is None else Decimal(selected.long_price_in)),
        long_price_out=(
            None if selected.long_price_out is None else Decimal(selected.long_price_out)
        ),
    )
    embedder = conn.execute(
        text(
            "SELECT id, profile_id, price_in FROM assay.ai_models "
            "WHERE status = 'active' AND 'embed' = ANY(jobs) ORDER BY id LIMIT 2"
        )
    ).all()
    if len(embedder) != 1:
        raise HTTPException(status_code=http.HTTP_409_CONFLICT, detail="query_model_not_available")
    embed_model = embedder[0]

    # The cap per question (owner, 2026-12-13). One call at the model's ceiling, and the
    # question's embedding, each at its worst case: if that could cost more than the cap,
    # the question is refused here, before any model is called.
    cap = answering.question_cost_cap
    embed_worst = query.embedding_worst_case(question, Decimal(embed_model.price_in))
    if cap is not None and (
        embed_worst + query.worst_case(model, query.ceiling_bytes(model)) > cap
    ):
        # Numbers and a profile ID only.
        log.warning(
            "a question was refused: it could cost more than the cap",
            extra={"profile_id": model.profile_id, "cap": str(cap)},
        )
        raise HTTPException(status_code=http.HTTP_409_CONFLICT, detail="question_over_cost_cap")

    read = _context(store, caller, StorageAccess.READ, "chat_query")
    # How long each step takes, in milliseconds (owner, 2026-12-19). Numbers only.
    search_started = timing.clock()
    try:
        embedded = answering.bedrock.embed(
            model_id=embed_model.profile_id, text=question, dimensions=answering.dimensions
        )
        embed_ms = timing.since(search_started)
        raw_hits = answering.index.query(read, embedded.vector, query.TOP_K)
        search_ms = timing.since(search_started)
    except BedrockFailed as exc:
        log.error("a question could not be embedded", extra={"error": exc.code})
        raise HTTPException(status_code=http.HTTP_502_BAD_GATEWAY, detail="answer_failed") from None
    except Exception as exc:  # the index's own error, by its name only
        log.error("the vector index could not be searched", extra={"error": type(exc).__name__})
        raise HTTPException(status_code=http.HTTP_502_BAD_GATEWAY, detail="answer_failed") from None

    hits, dropped = query.counted(conn, raw_hits)
    for d in dropped:
        if d.reason in query.SECURITY_REASONS:
            _security_notice(caller, request, conversation_id, d)
    passages = hits[: query.MAX_PASSAGES]
    docs = query.documents_in_play(conn, passages)
    prior = _prior_turns(conn, answering.log, read, caller, conversation_id)
    try:
        # Within the model's ceiling in bytes: under its long-prompt threshold, if it has one.
        data = query.fitted(model, question, query.data_block(docs, prior))
    except query.NoRoomForData:
        raise HTTPException(
            status_code=http.HTTP_409_CONFLICT, detail="query_model_not_available"
        ) from None
    arguments = query.request(
        profile_id=model.profile_id,
        strict=model.strict_tools,
        question=question,
        data=data,
    )
    call_worst = query.worst_case(model, query.request_bytes(question, data))
    embed_cost = query.cost(embedded.input_tokens, 0, embed_model.price_in, Decimal(0))
    tokens_in = tokens_out = 0
    answer_ms = 0
    answer_cost = Decimal(0)
    reply: query.Reply | None = None
    request_ids: list[str] = []
    # Asked once more if the reply is not one valid call of the tool, and only if what
    # was spent and the second call's worst case stay inside the cap.
    for attempt in range(query.ANSWER_TRIES):
        if attempt and cap is not None and embed_cost + answer_cost + call_worst > cap:
            log.warning(
                "a question was not asked a second time: the cap leaves no room",
                extra={"profile_id": model.profile_id, "cap": str(cap)},
            )
            break
        call_started = timing.clock()
        try:
            reply = query.parse_reply(answering.bedrock.converse(arguments))
        except BedrockFailed as exc:
            log.error("the answer model's call failed", extra={"error": exc.code})
            raise HTTPException(
                status_code=http.HTTP_502_BAD_GATEWAY, detail="answer_failed"
            ) from None
        # The row's duration is its calls' together: one, or two when asked once more.
        answer_ms = min(timing.MAX_MS, answer_ms + timing.since(call_started))
        tokens_in += reply.input_tokens
        tokens_out += reply.output_tokens
        # Each call at the prices its own prompt tokens are charged at.
        answer_cost += query.call_cost(model, reply.input_tokens, reply.output_tokens)
        if model.long_prompt_tokens is not None and reply.input_tokens > model.long_prompt_tokens:
            # Numbers only. It cannot happen by construction (`query.fitted`).
            log.error(
                "a question's call was billed above the model's long-prompt threshold",
                extra={
                    "input_tokens": reply.input_tokens,
                    "long_prompt_tokens": model.long_prompt_tokens,
                },
            )
        if reply.request_id:
            request_ids.append(reply.request_id)
        if reply.answer is not None:
            break
    answer = reply.answer if reply is not None else None
    if answer is None:
        answer = query.AnswerIn(
            answered=False,
            answer="The answer could not be produced. Try asking again.",
            citations=[],
        )
    citations, citations_dropped = query.kept_citations(answer, docs)

    asked_at = dt.datetime.now(dt.UTC)
    message_id = uuid.uuid4()
    key = keys.chat_key(conversation_id, message_id)
    stored = {
        "question": question,
        "asked_at": asked_at.isoformat(),
        "answered": answer.answered,
        "answer": answer.answer,
        "citations": [
            {"document_id": str(c.document_id), "file_name": c.file_name, "page": c.page}
            for c in citations
        ],
        "passages": [
            {
                "document_id": str(h.document_id),
                "attempt": h.attempt,
                "chunk": h.chunk,
                "page": h.page,
                "text": h.text,
            }
            for h in passages
        ],
        "documents_in_play": [str(d.document_id) for d in docs],
        "model": model.profile_id,
    }
    conn.execute(
        text(
            "INSERT INTO assay.chat_audit (id, tenant_id, conversation_id, user_id, asked_at, "
            "retrieved_doc_ids, log_s3_key, model_id, db_wait_ms, search_ms) VALUES (:id, "
            ":tenant, :conversation, :user, :at, :docs, :key, :model, :db_wait, :search)"
        ),
        {
            "id": message_id,
            "tenant": caller.account.tenant_id,
            "conversation": conversation_id,
            "user": caller.account.user_id,
            "at": asked_at,
            "docs": sorted({h.document_id for h in passages}),
            "key": key,
            "model": model.model_id,
            "db_wait": caller.db_wait_ms,
            "search": search_ms,
        },
    )
    _usage(
        conn,
        caller,
        message_id,
        "embed",
        embed_model.id,
        embed_model.profile_id,
        "InvokeModel",
        embedded.input_tokens,
        0,
        embed_cost,
        embedded.request_id,
        embed_ms,
    )
    _usage(
        conn,
        caller,
        message_id,
        "query",
        model.model_id,
        model.profile_id,
        "Converse",
        tokens_in,
        tokens_out,
        answer_cost,
        request_ids[-1] if request_ids else None,
        answer_ms,
    )
    write = _context(store, caller, StorageAccess.CHAT, "chat_log")
    try:
        answering.log.put(write, key, json.dumps(stored, ensure_ascii=False).encode("utf-8"))
    except Exception as exc:
        log.error("the chat log could not be written", extra={"error": type(exc).__name__})
        raise HTTPException(status_code=http.HTTP_502_BAD_GATEWAY, detail="answer_failed") from None
    # The whole of it, once the answer is stored: from the request reaching the caller check.
    total_ms = None if caller.arrived is None else timing.since(caller.arrived)
    conn.execute(
        text(
            "UPDATE assay.chat_audit SET total_ms = :total WHERE tenant_id = :tenant AND id = :id"
        ),
        {"total": total_ms, "tenant": caller.account.tenant_id, "id": message_id},
    )
    # Counts and codes only.
    log.info(
        "question answered",
        extra={
            "passages": len(passages),
            "hits_dropped": len(dropped),
            "documents_in_play": len(docs),
            "fields": sum(len(d.fields) for d in docs),
            "citations": len(citations),
            "citations_dropped": citations_dropped,
            "answered": answer.answered,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "db_wait_ms": caller.db_wait_ms,
            "search_ms": search_ms,
            "embed_ms": embed_ms,
            "answer_ms": answer_ms,
            "total_ms": total_ms,
        },
    )
    out = _answer_out(message_id, asked_at, stored)
    out.usage = _usages(caller, [message_id]).get(message_id)
    return out
