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
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import status as http
from pydantic import BaseModel, Field, model_serializer
from sqlalchemy import text

from assay_api import listing, query, timing
from assay_api.bedrock import Bedrock, BedrockFailed
from assay_api.requestinfo import request_info
from assay_api.routes.batches import StorageDep
from assay_api.security import Caller, TenantMember
from assay_db import audit
from assay_schemas import listaudit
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
    # When the document was received, so that two documents of one file name can be told
    # apart (owner, 2026-12-20). Nothing for an answer stored before it was kept.
    received_at: dt.datetime | None = None


class DrewOn(BaseModel):
    """What an answer drew on (owner, 2026-12-20), for every user: how many of the tenant's
    ready documents the answer model was sent anything of, and how many ready documents
    there were when it was asked. Two numbers."""

    documents: int
    ready_documents: int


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


class ListingOut(BaseModel):
    """A list answer's own numbers and field names (owner, 2026-12-22), for every user: the
    fields that were treated as the asked thing, and, of the tenant's ready documents when
    it was asked, how many matched, how many had no such field, how many had a value that
    could not be compared, and how many have none of the built-in forms and so are not
    covered at all. Code's counts, never a model's.

    `no_audit_trail` is given only when the plan named the signed date (owner, 2026-12-22):
    how many of `no_field` lack what was asked only because they have no audit trail. The
    page says those as "had no audit trail", never as "no such field".

    `not_matched` makes the numbers add up to the ready documents (owner, 2026-12-22):
    `ready_documents = matched + not_matched + no_field + not_compared`.

    `conditions`, `sorted_by` and `first_only` say what ran, in the code's own words: each
    condition with its field, its comparison and its value. `conditions` is nothing for an
    answer whose stored plan cannot be read; an empty list is a plan with no condition."""

    fields: list[str]
    ready_documents: int
    matched: int
    no_field: int
    not_compared: int
    not_covered: int
    shown: int
    no_audit_trail: int | None = None
    not_matched: int = 0
    conditions: list[str] | None = None
    sorted_by: str | None = None
    first_only: bool = False

    @model_serializer(mode="wrap")
    def _only_a_count_that_was_made(self, handler):  # type: ignore[no-untyped-def]
        """A list that did not name the signed date has no such count: the key is left out,
        so that such an answer reads exactly as it did before the count existed."""
        out = handler(self)
        if out.get("no_audit_trail") is None:
            out.pop("no_audit_trail", None)
        return out


class AnswerOut(BaseModel):
    id: uuid.UUID
    asked_at: dt.datetime
    question: str
    answered: bool
    answer: str
    citations: list[CitationOut]
    # Nothing for an answer stored before it was kept.
    drew_on: DrewOn | None = None
    # Only for a list, a count or a filter that code answered from the extracted fields.
    listing: ListingOut | None = None
    # Tenant admins only; nothing for a tenant user.
    usage: AnswerUsage | None = None


# --- Dependencies and helpers -----------------------------------------------------------------


class ChatLog(Protocol):
    """Where a question, its passages and its answer are kept: `chat/` in the tenant's
    bucket. Written with a CHAT context, read with a READ context."""

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None: ...

    def get_many(self, ctx: StorageContext, wanted: Sequence[str]) -> list[bytes | None]:
        """The objects under those keys, in their order; nothing for one that could not be
        read."""
        ...


# The most objects read at once on one connection pool.
READ_TOGETHER = 8


class S3ChatLog:
    """One S3 client for a request's reads (owner, 2026-12-20): the objects are read
    together on it, where each used to be read after the other on a connection of its
    own. The write has other credentials (a CHAT context) and so its own client."""

    def client(self, ctx: StorageContext) -> Any:
        return ctx.session().client("s3", region_name=ctx.region)

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        if ctx.access is not StorageAccess.CHAT or not key.startswith(keys.CHAT_PREFIX):
            raise ValueError("the chat log is written under chat/ with a CHAT context only")
        self.client(ctx).put_object(
            Bucket=ctx.bucket, Key=key, Body=body, ContentType="application/json"
        )

    def get_many(self, ctx: StorageContext, wanted: Sequence[str]) -> list[bytes | None]:
        if not wanted:
            return []
        client = self.client(ctx)

        def one(key: str) -> bytes | None:
            try:
                body: bytes = client.get_object(Bucket=ctx.bucket, Key=key)["Body"].read()
            except Exception as exc:  # by its name only: a key or a message could hold an ID
                log.error("a chat log could not be read", extra={"error": type(exc).__name__})
                return None
            return body

        if len(wanted) == 1:
            return [one(wanted[0])]
        with ThreadPoolExecutor(max_workers=min(READ_TOGETHER, len(wanted))) as pool:
            return list(pool.map(one, wanted))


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


def _read_all(
    chat_log: ChatLog, ctx: StorageContext, wanted: Sequence[str | None]
) -> list[dict[str, Any] | None]:
    """The stored answers under those keys, in their order, read together; nothing for a key
    that is not a chat key or an object that is not a stored answer."""
    good = [k for k in wanted if k and k.startswith(keys.CHAT_PREFIX)]
    try:
        bodies = dict(zip(good, chat_log.get_many(ctx, good), strict=True))
    except Exception as exc:
        log.error("a chat log could not be read", extra={"error": type(exc).__name__})
        bodies = {}
    out: list[dict[str, Any] | None] = []
    for key in wanted:
        body = bodies.get(key) if key else None
        stored: Any = None
        if body is not None:
            try:
                stored = json.loads(body)
            except ValueError:
                log.error("a chat log could not be read", extra={"error": "ValueError"})
        out.append(stored if isinstance(stored, dict) else None)
    return out


def _ids(values: Any) -> tuple[uuid.UUID, ...]:
    """The document IDs among stored values, in their order; anything else is left out."""
    out: list[uuid.UUID] = []
    for value in values if isinstance(values, list) else ():
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return tuple(out)


def _stored_labels(stored: dict[str, Any]) -> dict[str, uuid.UUID]:
    """Which document each label an answer named was, as stored with it; nothing unless
    every entry is a label and a document ID."""
    raw = stored.get("labels")
    if not isinstance(raw, dict) or not isinstance(stored.get("answer_as_given"), str):
        return {}
    out: dict[str, uuid.UUID] = {}
    for label, document_id in raw.items():
        if not (isinstance(label, str) and query.LABEL_WORD.fullmatch(label)):
            return {}
        try:
            out[label] = uuid.UUID(str(document_id))
        except ValueError:
            return {}
    return out


def _prior_turns(
    conn: Any, chat_log: ChatLog, ctx: StorageContext, caller: Caller, conversation_id: uuid.UUID
) -> list[query.PriorTurn]:
    """The conversation's last questions and their answers, in its order, each with the
    documents its citations name (they are carried into the next question's data)."""
    rows = conn.execute(
        text(
            "SELECT log_s3_key FROM assay.chat_audit "
            "WHERE conversation_id = :id AND user_id = :user "
            "ORDER BY asked_at DESC LIMIT :most"
        ),
        {"id": conversation_id, "user": caller.account.user_id, "most": query.PRIOR_TURNS},
    ).all()
    turns: list[query.PriorTurn] = []
    for stored in _read_all(chat_log, ctx, [r.log_s3_key for r in reversed(rows)]):
        if (
            stored
            and isinstance(stored.get("question"), str)
            and isinstance(stored.get("answer"), str)
        ):
            citations = stored.get("citations")
            cited = _ids(
                [c.get("document_id") for c in citations if isinstance(c, dict)]
                if isinstance(citations, list)
                else []
            )
            labels = _stored_labels(stored)
            turns.append(
                query.PriorTurn(
                    question=stored["question"],
                    answer=stored["answer"],
                    cited=cited,
                    given=stored["answer_as_given"] if labels else None,
                    labels=labels,
                )
            )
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
                    received_at=_time(c.get("received_at")),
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
        drew_on=_drew_on(stored.get("drew_on")),
        listing=_listing(stored.get("listing")),
    )


def _time(value: Any) -> dt.datetime | None:
    """A stored time, or nothing if it is not one."""
    if not isinstance(value, str):
        return None
    try:
        found = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return found if found.tzinfo is not None else None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _drew_on(value: Any) -> DrewOn | None:
    """The two stored numbers, or nothing if they are not two numbers."""
    if not isinstance(value, dict):
        return None
    documents, ready = _count(value.get("documents")), _count(value.get("ready_documents"))
    if documents is None or ready is None:
        return None
    return DrewOn(documents=documents, ready_documents=ready)


def _listing(value: Any) -> ListingOut | None:
    """A stored list answer's numbers and field names, or nothing if they are not that."""
    if not isinstance(value, dict) or not isinstance(value.get("counts"), dict):
        return None
    fields = value.get("fields")
    counts = {
        key: _count(value["counts"].get(key))
        for key in ("ready", "matched", "no_field", "not_compared", "not_covered", "shown")
    }
    if not isinstance(fields, list) or any(v is None for v in counts.values()):
        return None
    trail = _count(value["counts"].get("no_audit_trail"))
    ready, matched = counts["ready"] or 0, counts["matched"] or 0
    lacking, unread = counts["no_field"] or 0, counts["not_compared"] or 0
    said = listing.plan_words(value.get("plan"))
    return ListingOut(
        not_matched=max(0, ready - matched - lacking - unread),
        conditions=None if said is None else list(said.conditions),
        sorted_by=None if said is None else said.sorted_by,
        first_only=said is not None and said.first_only,
        fields=[str(f)[:200] for f in fields[:40]],
        ready_documents=counts["ready"] or 0,
        matched=counts["matched"] or 0,
        no_field=counts["no_field"] or 0,
        not_compared=counts["not_compared"] or 0,
        not_covered=counts["not_covered"] or 0,
        shown=counts["shown"] or 0,
        # Only a list by the signed date has it; never more than `no_field`, which holds it.
        no_audit_trail=(None if trail is None else min(trail, counts["no_field"] or 0)),
    )


def _listed(
    plan: listing.Plan, found: listing.Listing
) -> tuple[str, str, dict[str, uuid.UUID], list[query.Citation]]:
    """A list answer as code writes it: the answer as shown (the conditions and the order
    in the code's words, the count, and a row a document under the document's own name), the same
    answer as the next question's model may see it (labels, no name and no value), which
    document each of those labels is, and a citation a row."""
    rows = [
        query.DocumentData(r.document_id, r.file_name, label=f"D{n}", received_at=r.received_at)
        for n, r in enumerate(found.rows, 1)
    ]
    names = query.shown_names(rows)
    # Code's own words for the conditions and the order, then the code's count. Nothing in
    # a list answer is a model's wording (owner, 2026-12-22).
    head = f"{listing.said_above(plan)} {listing.count_sentence(plan, found)}"
    lines = [
        listing.row_line(names.get(d.label) or "A document with no name", r)
        for d, r in zip(rows, found.rows, strict=True)
    ]
    shown = "\n".join([head, "", *lines]) if lines else head
    # What a later question's model is shown of this answer: the documents by label, as far
    # as they can be carried into it. No file name and no value (owner, 2026-12-07).
    carried = rows[: query.MAX_CARRIED_DOCUMENTS]
    given = head
    if carried:
        more = len(rows) - len(carried)
        given += " The documents listed: " + ", ".join(d.label for d in carried)
        given += f" and {more} more." if more else "."
    labels = {d.label: d.document_id for d in carried}
    citations = [
        query.Citation(r.document_id, r.file_name, r.page, r.received_at) for r in found.rows
    ]
    return shown, given, labels, citations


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
    logs = _read_all(answering.log, ctx, [r.log_s3_key for r in rows])
    for r, stored in zip(rows, logs, strict=True):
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

    # How long each step takes, in milliseconds (owner, 2026-12-19 and 2026-12-20). Numbers
    # only. The credentials, the earlier turns and the stored answer are timed for the log:
    # they are most of what the answer's timing line calls "storage and records".
    credentials_started = timing.clock()
    read = _context(store, caller, StorageAccess.READ, "chat_query")
    credentials_ms = timing.since(credentials_started)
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
    passages = query.merged(hits)
    hits_asked = query.TOP_K
    # Asked once more, for more, when hits were dropped and too few passages are left (an
    # earlier attempt's vectors are kept, and can fill the nearest hits). If the index
    # refuses the larger question, the first answer stands.
    if dropped and len(raw_hits) >= query.TOP_K and len(passages) < query.MAX_PASSAGES:
        more_started = timing.clock()
        try:
            more_hits = answering.index.query(read, embedded.vector, query.TOP_K_MORE)
        except Exception as exc:  # by its name only
            log.warning(
                "the vector index was not searched a second time",
                extra={"error": type(exc).__name__},
            )
        else:
            raw_hits, hits_asked = more_hits, query.TOP_K_MORE
            hits, dropped = query.counted(conn, raw_hits)
            passages = query.merged(hits)
        search_ms = min(timing.MAX_MS, search_ms + timing.since(more_started))
    for d in dropped:
        if d.reason in query.SECURITY_REASONS:
            _security_notice(caller, request, conversation_id, d)
    history_started = timing.clock()
    turns = _prior_turns(conn, answering.log, read, caller, conversation_id)
    history_ms = timing.since(history_started)
    # A follow-up carries the documents the earlier answers cited (owner, 2026-12-21): its
    # own words may find none of them. Each is read as it is now, and only if it is ready.
    carried = query.carried_documents(turns)
    docs = query.documents_in_play(conn, passages, carried)
    in_play = {d.document_id for d in docs}
    documents_carried = [document_id for document_id in carried if document_id in in_play]
    ready_documents = query.ready_documents(conn)
    # An earlier answer is shown with the labels this request's data uses.
    prior = query.prior_for(turns, docs)
    # Whether the data is a selection: fewer documents than the tenant has ready (more than
    # `ALL_IN_PLAY_UP_TO` of them, so only the search's own are in the data). The answer's
    # instructions then say so (owner, 2026-12-21).
    selection = len(docs) < ready_documents
    # The fields a list question may be planned over, with how many ready documents have
    # each (owner, 2026-12-22): the platform's own names and numbers, first in the data.
    fields_listed = listing.field_block(listing.field_counts(conn))

    def built(offered: bool) -> tuple[dict[str, Any], Decimal]:
        """The request and its worst case: with the list tool and the field list when
        `offered`, and as before them when not."""
        ahead = query.today_line(query.today()) + fields_listed if offered else ""
        block = ahead + query.data_block(docs, prior)
        # Within the model's ceiling in bytes: under its long-prompt threshold, if it has one.
        data = query.fitted(model, question, block, selection=selection, listing=offered)
        sent = query.request(
            profile_id=model.profile_id,
            strict=model.strict_tools,
            question=question,
            data=data,
            selection=selection,
            listing=offered,
        )
        size = query.request_bytes(question, data, selection=selection, listing=offered)
        return sent, query.worst_case(model, size)

    try:
        arguments, call_worst = built(True)
    except query.NoRoomForData:
        raise HTTPException(
            status_code=http.HTTP_409_CONFLICT, detail="query_model_not_available"
        ) from None
    # Whether the request carries the list tool. A plan that code refuses is answered as any
    # other question is: asked once more, without it.
    offered = True
    plan: listing.Plan | None = None
    plan_refused: str | None = None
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
            reply = query.parse_reply(answering.bedrock.converse(arguments), listing=offered)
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
        if reply.plan is not None:
            try:
                plan = listing.checked(reply.plan)
            except listing.PlanRefused as exc:
                # A code from a fixed set, and nothing of the plan.
                plan_refused = exc.code
                log.warning("a list plan was refused", extra={"refused": exc.code})
                offered = False
                try:
                    arguments, call_worst = built(False)
                except query.NoRoomForData:
                    break
                continue
            break
        if reply.answer is not None:
            break
    answer = reply.answer if reply is not None else None
    found: listing.Listing | None = None
    if plan is not None:
        # Code runs the plan over every ready document of the tenant, in this transaction,
        # and writes the rows and the counts itself (owner, 2026-12-22).
        found = listing.run(plan, listing.facts(conn, plan))
        shown_answer, as_given, labels_replaced, citations = _listed(plan, found)
        answer = query.AnswerIn(answered=True, answer=as_given or shown_answer, citations=[])
        citations_dropped = 0
    else:
        if answer is None:
            answer = query.AnswerIn(
                answered=False,
                answer="The answer could not be produced. Try asking again.",
                citations=[],
            )
        citations, citations_dropped = query.kept_citations(answer, docs)
        # A label the answer names all the same becomes its document's file name (owner,
        # 2026-12-21). The file name is the tenant's own, shown to the tenant's own user, as
        # on the links; the model is never sent it.
        shown_answer, labels_replaced = query.named(
            answer.answer, docs, query.other_text(question, docs, turns)
        )

    asked_at = dt.datetime.now(dt.UTC)
    message_id = uuid.uuid4()
    key = keys.chat_key(conversation_id, message_id)
    stored = {
        "question": question,
        "asked_at": asked_at.isoformat(),
        "answered": answer.answered,
        "answer": shown_answer,
        "citations": [
            {
                "document_id": str(c.document_id),
                "file_name": c.file_name,
                "page": c.page,
                "received_at": c.received_at.isoformat() if c.received_at else None,
            }
            for c in citations
        ],
        "passages": [
            {
                "document_id": str(h.document_id),
                "attempt": h.attempt,
                "chunk": h.chunks[0],
                "chunks": list(h.chunks),
                "page": h.page,
                "text": h.text,
            }
            for h in passages
        ],
        "documents_in_play": [str(d.document_id) for d in docs],
        # Those of them that an earlier answer's citations brought in.
        "documents_carried": [str(document_id) for document_id in documents_carried],
        # What the answer drew on, as it was when it was asked: two numbers.
        "drew_on": {"documents": len(docs), "ready_documents": ready_documents},
        "model": model.profile_id,
    }
    if labels_replaced:
        # The answer as the model gave it, and which document each label it named was: the
        # next question shows this answer with the labels of its own data.
        stored["answer_as_given"] = answer.answer
        stored["labels"] = {label: str(doc) for label, doc in sorted(labels_replaced.items())}
    if plan is not None and found is not None:
        # A list answer's own record: the plan (field names, comparisons and the values as
        # the plan wrote them), the counts, and each row. In the tenant's bucket only.
        stored["listing"] = {
            "fields": listing.used_fields(plan),
            "plan": listing.stored_plan(plan),
            "counts": {
                "ready": found.ready,
                "matched": found.matched,
                "no_field": found.no_field,
                "not_compared": found.not_compared,
                "not_covered": found.not_covered,
                "shown": len(found.rows),
                **(
                    {} if found.no_audit_trail is None else {"no_audit_trail": found.no_audit_trail}
                ),
                # Only for "the first of an order": how many share the first place, which
                # `shown` is not once the rows are cut.
                **({} if found.first_shared is None else {"first_shared": found.first_shared}),
            },
            "rows": [
                {
                    "document_id": str(r.document_id),
                    "page": r.page,
                    "values": [
                        {"field": name, "value": value, "page": page}
                        for name, value, page in r.values
                    ],
                }
                for r in found.rows
            ],
        }
    audit_list: dict[str, Any] = {
        "answered_by": listaudit.PASSAGES,
        "list_plan": None,
        "list_counts": None,
        "listed": None,
    }
    if plan is not None and found is not None:
        audit_list = {
            "answered_by": listaudit.LIST,
            "list_plan": json.dumps(listing.audit_plan(plan)),
            "list_counts": json.dumps(listing.audit_counts(found)),
            "listed": [r.document_id for r in found.rows],
        }
    conn.execute(
        text(
            "INSERT INTO assay.chat_audit (id, tenant_id, conversation_id, user_id, asked_at, "
            "retrieved_doc_ids, log_s3_key, model_id, db_wait_ms, search_ms, answered_by, "
            "list_plan, list_counts, listed_doc_ids, plan_refused) VALUES (:id, "
            ":tenant, :conversation, :user, :at, :docs, :key, :model, :db_wait, :search, "
            ":answered_by, CAST(:list_plan AS jsonb), CAST(:list_counts AS jsonb), "
            ":listed, :plan_refused)"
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
            # What answered it, and a list answer's own record (migration 0034): the plan as
            # codes with no value, the counts, and the listed documents' IDs in the answer's
            # order. A refused plan leaves its fixed code, and the answer is then passages.
            **audit_list,
            "plan_refused": plan_refused,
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
    credentials_started = timing.clock()
    write = _context(store, caller, StorageAccess.CHAT, "chat_log")
    credentials_ms = min(timing.MAX_MS, credentials_ms + timing.since(credentials_started))
    store_started = timing.clock()
    try:
        answering.log.put(write, key, json.dumps(stored, ensure_ascii=False).encode("utf-8"))
    except Exception as exc:
        log.error("the chat log could not be written", extra={"error": type(exc).__name__})
        raise HTTPException(status_code=http.HTTP_502_BAD_GATEWAY, detail="answer_failed") from None
    store_ms = timing.since(store_started)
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
            "hits_asked": hits_asked,
            "hits": len(raw_hits),
            "hits_counted": len(hits),
            "hits_dropped": len(dropped),
            # Why hits were dropped: a code to a count.
            "hits_dropped_by_reason": query.drop_counts(dropped),
            "documents_in_play": len(docs),
            "documents_carried": len(documents_carried),
            # A label the model named, replaced by its document's name; none for a list.
            "labels_replaced": 0 if plan is not None else len(labels_replaced),
            # A list, a count or a filter answered by code: codes and numbers only.
            "listed": plan is not None,
            "plan_refused": plan_refused,
            **(listing.log_codes(plan) if plan is not None else {}),
            **(
                {
                    "list_matched": found.matched,
                    "list_no_field": found.no_field,
                    "list_not_compared": found.not_compared,
                    "list_not_covered": found.not_covered,
                    "list_no_audit_trail": found.no_audit_trail,
                    "list_rows": len(found.rows),
                    "list_first_shared": found.first_shared,
                }
                if found is not None
                else {}
            ),
            "ready_documents": ready_documents,
            "selection": selection,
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
            # The sub-steps the timing line does not name apart: both requests for storage
            # credentials, the earlier turns read, and the answer's log object written.
            "credentials_ms": credentials_ms,
            "history_ms": history_ms,
            "store_ms": store_ms,
            "total_ms": total_ms,
        },
    )
    out = _answer_out(message_id, asked_at, stored)
    out.usage = _usages(caller, [message_id]).get(message_id)
    return out
