"""The Ask fixes of 2026-12-20, through the routes and a real PostgreSQL 17: what an answer
drew on, a citation's received date, a page sent once, at most two passages a document, the
second question to the index, the drop counts and the sub-steps' times in the log, and the
earlier turns read together.

Every text here is made up. Bedrock, the index and the chat log are stand-ins."""

# ruff: noqa: F811  (the shared `w` fixture is imported and then named as an argument)
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from assay_api import query
from assay_tss.models import StorageContext
from tests.unit.pgtest import requires_db
from tests.unit.test_api_chat import (  # noqa: F401
    NOTE_TEXT,
    World,
    _answering,
    _seed_document,
    ask,
    conversation,
    hit,
    tool_reply,
    w,
)

pytestmark = requires_db

PAGE_TEXT = (
    "The lender agrees to advance the principal on the closing date named in this note. "
    "The borrower agrees to repay it in equal monthly instalments over the stated term. "
    "Either party may end the agreement by written notice thirty days before a due date."
)


def chunk_row(w: World, doc: uuid.UUID, chunk: int, page: int, start: int, end: int) -> str:
    """A chunk row of tenant A's document at its real place in `PAGE_TEXT`; returns its text."""
    content = PAGE_TEXT[start:end]
    w.db.execute(
        "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
        "char_start, char_end, text_sha256, chunking) VALUES (%s, %s, 1, %s, %s, %s, %s, %s, 1)",
        w.db.tenants["a"],
        doc,
        chunk,
        page,
        start,
        end,
        hashlib.sha256(content.encode()).hexdigest(),
    )
    return content


def sent_to_the_model(w: World) -> str:
    text: str = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
    return text


def ready_in_tenant_a(w: World) -> int:
    row = w.db.row(
        "SELECT count(*) FROM assay.documents WHERE tenant_id = %s AND status = 'ready' "
        "AND content_attempt IS NOT NULL",
        w.db.tenants["a"],
    )
    assert row is not None
    return int(row[0])


def answered_line(caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
    [record] = [r for r in caplog.records if r.getMessage() == "question answered"]
    return record.__dict__


def stored_log(w: World, message_id: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        next(v for (_, k), v in w.log.objects.items() if message_id in k)
    )
    return found


# --- One page is sent once; a document gives two passages -------------------------------------


def test_two_chunks_of_one_page_reach_the_model_as_one_passage(w: World) -> None:
    doc = _seed_document(w.db, "a", "overlap.pdf", "ready", [])
    first = chunk_row(w, doc, 0, 1, 0, 130)
    second = chunk_row(w, doc, 1, 1, 100, len(PAGE_TEXT))
    w.index.hits = [hit(doc, 0, 1, first), hit(doc, 1, 1, second)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    body = ask(w, conversation(w), "What is agreed?").json()
    sent = sent_to_the_model(w)
    assert sent.count("Passage (page 1):") == 1
    assert PAGE_TEXT in sent
    # The thirty characters both chunks hold are there once.
    assert sent.count(PAGE_TEXT[100:130]) == 1
    [passage] = stored_log(w, body["id"])["passages"]
    assert (passage["chunks"], passage["chunk"], passage["page"]) == ([0, 1], 0, 1)
    assert passage["text"] == PAGE_TEXT


def test_a_document_gives_at_most_two_passages_and_another_document_takes_the_third_place(
    w: World,
) -> None:
    long = _seed_document(w.db, "a", "long.pdf", "ready", [])
    texts = [chunk_row(w, long, n, n + 1, n * 50, n * 50 + 50) for n in range(4)]
    note = w.docs["note"]
    w.index.hits = [hit(long, n, n + 1, texts[n]) for n in range(4)]
    w.index.hits.append(hit(note, 0, 1, NOTE_TEXT))
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    body = ask(w, conversation(w), "What is agreed?").json()
    passages = stored_log(w, body["id"])["passages"]
    assert [(p["document_id"], p["page"]) for p in passages] == [
        (str(long), 1),
        (str(long), 2),
        (str(note), 1),
    ]
    sent = sent_to_the_model(w)
    assert texts[0].strip() in sent and texts[1].strip() in sent and NOTE_TEXT in sent
    assert texts[2].strip() not in sent and texts[3].strip() not in sent


# --- What an answer drew on, for every user ---------------------------------------------------


@pytest.mark.parametrize("sub", ["a-user", "a-admin"])
def test_every_answer_says_how_many_ready_documents_it_drew_on(w: World, sub: str) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    cid = conversation(w, sub)
    body = ask(w, cid, "How much?", sub).json()
    ready = ready_in_tenant_a(w)
    # With fifty ready documents or fewer, every one of them is in play.
    assert ready <= query.ALL_IN_PLAY_UP_TO
    assert body["drew_on"] == {"documents": ready, "ready_documents": ready}
    [listed] = w.req("GET", f"/api/chat/conversations/{cid}/messages", sub).json()
    assert listed["drew_on"] == body["drew_on"]
    assert stored_log(w, body["id"])["drew_on"] == body["drew_on"]


def test_with_more_than_fifty_ready_documents_it_says_how_few_it_drew_on(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case of 2026-12-20: only the documents the search returned are in play."""
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    body = ask(w, conversation(w), "Which loans?").json()
    ready = ready_in_tenant_a(w)
    assert ready > 1
    assert body["drew_on"] == {"documents": 1, "ready_documents": ready}


def test_the_numbers_are_the_callers_own_tenants(w: World) -> None:
    w.index.hits = []
    w.bedrock.reply = lambda a: tool_reply("Nothing.", [], answered=False)
    body = ask(w, conversation(w, "b-admin"), "Anything?", "b-admin").json()
    row = w.db.row(
        "SELECT count(*) FROM assay.documents WHERE tenant_id = %s AND status = 'ready' "
        "AND content_attempt IS NOT NULL",
        w.db.tenants["b"],
    )
    assert row is not None and body["drew_on"]["ready_documents"] == row[0]
    assert body["drew_on"]["ready_documents"] != ready_in_tenant_a(w)


def test_an_answer_stored_before_it_was_kept_has_none_and_is_still_served(w: World) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    cid = conversation(w)
    body = ask(w, cid, "An older question?").json()
    key = next(k for k in w.log.objects if body["id"] in k[1])
    stored = json.loads(w.log.objects[key])
    del stored["drew_on"]
    for citation in stored["citations"]:
        del citation["received_at"]
    w.log.objects[key] = json.dumps(stored).encode()
    [listed] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert listed["drew_on"] is None
    assert [c["received_at"] for c in listed["citations"]] == [None]
    assert listed["answer"] == "An answer."


@pytest.mark.parametrize(
    "kept",
    [
        "eight",
        {"documents": "8", "ready_documents": 9},
        {"documents": -1, "ready_documents": 9},
        {"documents": True, "ready_documents": 9},
        {"documents": 8},
    ],
)
def test_a_stored_drew_on_that_is_not_two_numbers_is_not_shown(w: World, kept: Any) -> None:
    w.index.hits = []
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    cid = conversation(w)
    body = ask(w, cid, "Anything?").json()
    key = next(k for k in w.log.objects if body["id"] in k[1])
    stored = json.loads(w.log.objects[key])
    stored["drew_on"] = kept
    w.log.objects[key] = json.dumps(stored).encode()
    [listed] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert listed["drew_on"] is None


# --- A citation says when its document was received -------------------------------------------


def test_two_documents_of_one_file_name_keep_their_own_links_each_with_its_received_time(
    w: World,
) -> None:
    first = _seed_document(w.db, "a", "same-name.pdf", "ready", [(0, 1, "First copy text.")])
    second = _seed_document(w.db, "a", "same-name.pdf", "ready", [(0, 1, "Second copy text.")])
    earlier = dt.datetime(2026, 11, 3, 9, 30, tzinfo=dt.UTC)
    later = dt.datetime(2026, 12, 12, 16, 45, tzinfo=dt.UTC)
    for doc, received in ((first, earlier), (second, later)):
        w.db.execute("UPDATE assay.documents SET received_at = %s WHERE id = %s", received, doc)
    w.index.hits = [hit(first, 0, 1, "First copy text."), hit(second, 0, 1, "Second copy text.")]
    w.bedrock.reply = lambda a: tool_reply(
        "Both.", [{"document": "D1", "page": 1}, {"document": "D2", "page": 1}]
    )
    cid = conversation(w)
    body = ask(w, cid, "Which copies?").json()
    cited = {c["document_id"]: c for c in body["citations"]}
    # Two links, not one: the same name and page, two documents.
    assert set(cited) == {str(first), str(second)}
    assert {c["file_name"] for c in cited.values()} == {"same-name.pdf"}
    assert dt.datetime.fromisoformat(cited[str(first)]["received_at"]) == earlier
    assert dt.datetime.fromisoformat(cited[str(second)]["received_at"]) == later
    [listed] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert listed["citations"] == body["citations"]
    # The model is told neither: no file name and no date of receipt is in what it is sent.
    sent = json.dumps(w.bedrock.sent[-1])
    assert "same-name.pdf" not in sent and "2026-12-12" not in sent


# --- The index is asked once more only when hits were dropped and too few are left ------------


class SteppedIndex:
    """An index that answers by how many hits it is asked for, and remembers the asking."""

    def __init__(
        self, answers: Mapping[int, Sequence[Mapping[str, Any]]], fail_at: int | None = None
    ) -> None:
        self.answers, self.fail_at = answers, fail_at
        self.asked: list[int] = []

    def query(
        self, ctx: StorageContext, vector: Sequence[float], top_k: int
    ) -> list[Mapping[str, Any]]:
        self.asked.append(top_k)
        if top_k == self.fail_at:
            raise RuntimeError("ValidationException: a message that could hold anything")
        return list(self.answers[top_k])


def stale(w: World, count: int) -> list[dict[str, Any]]:
    """Hits of an earlier attempt of a ready document, each with its chunk row: dropped
    quietly, each of them, as the vectors a "Process again" leaves behind are."""
    doc = w.docs["redone"]
    w.db.execute(
        "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
        "char_start, char_end, text_sha256, chunking) "
        "SELECT %s, %s, 1, n, 1, 0, 20, %s, 1 FROM generate_series(0, %s) n "
        "WHERE NOT EXISTS (SELECT 1 FROM assay.chunks c WHERE c.document_id = %s "
        "AND c.attempt = 1 AND c.chunk_no = n)",
        w.db.tenants["a"],
        doc,
        hashlib.sha256(b"Earlier attempt text").hexdigest(),
        count - 1,
        doc,
    )
    return [hit(doc, n, 1, "Earlier attempt text") for n in range(count)]


def test_stale_hits_that_fill_the_first_answer_bring_a_second_larger_question(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    note = w.docs["note"]
    first = stale(w, query.TOP_K)
    index = SteppedIndex(
        {query.TOP_K: first, query.TOP_K_MORE: [*first, hit(note, 0, 1, NOTE_TEXT)]}
    )
    monkeypatch.setattr(_answering(w), "index", index)
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    caplog.set_level(logging.INFO)
    body = ask(w, conversation(w), "How much?").json()
    assert index.asked == [query.TOP_K, query.TOP_K_MORE] == [100, 300]
    assert NOTE_TEXT in sent_to_the_model(w)
    assert [c["page"] for c in body["citations"]] == [1]
    line = answered_line(caplog)
    assert (line["hits_asked"], line["hits"], line["hits_counted"]) == (300, 101, 1)
    assert line["hits_dropped"] == 100
    assert line["hits_dropped_by_reason"] == {query.EARLIER_ATTEMPT: 100}


def test_the_index_is_asked_once_when_nothing_was_dropped(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = _seed_document(w.db, "a", "many-chunks.pdf", "ready", [])
    w.db.execute(
        "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
        "char_start, char_end, text_sha256, chunking) "
        "SELECT %s, %s, 1, n, 1, n * 10, n * 10 + 10, %s, 1 FROM generate_series(0, 99) n",
        w.db.tenants["a"],
        long,
        hashlib.sha256(b"Ten chars.").hexdigest(),
    )
    index = SteppedIndex({query.TOP_K: [hit(long, n, 1, "Ten chars.") for n in range(100)]})
    monkeypatch.setattr(_answering(w), "index", index)
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    assert ask(w, conversation(w), "Anything?").status_code == 200
    # A full first answer and one passage only, but no hit was dropped: more would not help.
    assert index.asked == [query.TOP_K]


def test_the_index_is_asked_once_when_its_first_answer_was_not_full(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = SteppedIndex({query.TOP_K: stale(w, 40)})
    monkeypatch.setattr(_answering(w), "index", index)
    w.bedrock.reply = lambda a: tool_reply("Nothing.", [], answered=False)
    assert ask(w, conversation(w), "Anything?").status_code == 200
    assert index.asked == [query.TOP_K]


def test_an_index_that_refuses_the_larger_question_leaves_the_first_answer_standing(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    note = w.docs["note"]
    first = [hit(note, 0, 1, NOTE_TEXT), *stale(w, query.TOP_K - 1)]
    index = SteppedIndex({query.TOP_K: first}, fail_at=query.TOP_K_MORE)
    monkeypatch.setattr(_answering(w), "index", index)
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    caplog.set_level(logging.INFO)
    response = ask(w, conversation(w), "How much?")
    assert response.status_code == 200
    assert index.asked == [query.TOP_K, query.TOP_K_MORE]
    assert NOTE_TEXT in sent_to_the_model(w)
    [warned] = [r for r in caplog.records if "not searched a second time" in r.getMessage()]
    # By the error's kind only: its message could hold anything.
    assert warned.__dict__["error"] == "RuntimeError"
    assert "could hold anything" not in repr(warned.__dict__)
    assert answered_line(caplog)["hits_asked"] == query.TOP_K


def test_a_hit_that_does_not_match_raises_one_notice_though_the_index_was_asked_twice(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = w.docs["note"]
    planted = hit(note, 0, 1, "Planted text that is not the chunk")
    first = [planted, *stale(w, query.TOP_K - 1)]
    index = SteppedIndex({query.TOP_K: first, query.TOP_K_MORE: first})
    monkeypatch.setattr(_answering(w), "index", index)
    w.bedrock.reply = lambda a: tool_reply("Nothing.", [], answered=False)
    count = "SELECT count(*) FROM assay.audit_log WHERE action = 'search_hit_mismatch'"
    before = w.db.row(count)
    assert ask(w, conversation(w), "Anything?").status_code == 200
    after = w.db.row(count)
    assert index.asked == [query.TOP_K, query.TOP_K_MORE]
    assert before is not None and after is not None and after[0] == before[0] + 1


# --- The log line: why hits were dropped, and the sub-steps' times ----------------------------


def test_the_log_line_counts_the_drops_by_reason_and_times_the_three_sub_steps(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    note = w.docs["note"]
    w.index.hits = [
        hit(note, 0, 1, NOTE_TEXT),
        hit(w.docs["pending"], 0, 1, "Not ready text"),
        hit(w.docs["redone"], 0, 1, "Earlier attempt text"),
        hit(w.docs["redone"], 1, 1, "Earlier attempt text"),
    ]
    w.bedrock.reply = lambda a: tool_reply("A distinctive answer.", [])
    caplog.set_level(logging.INFO)
    assert ask(w, conversation(w), "A distinctive question?").status_code == 200
    line = answered_line(caplog)
    assert line["hits_dropped_by_reason"] == {query.NOT_READY: 1, query.EARLIER_ATTEMPT: 2}
    assert (line["hits"], line["hits_counted"], line["hits_dropped"]) == (4, 1, 3)
    assert line["hits_asked"] == query.TOP_K
    assert line["ready_documents"] == ready_in_tenant_a(w)
    for name in ("credentials_ms", "history_ms", "store_ms", "total_ms"):
        assert isinstance(line[name], int) and line[name] >= 0
    # Codes and numbers: nothing of the question, the answer, a passage or a file name.
    said = repr({k: v for k, v in line.items() if k not in ("args", "msg")})
    for words in ("distinctive", "Not ready text", "Earlier attempt", NOTE_TEXT, ".pdf"):
        assert words not in said


# --- The earlier turns are read together ------------------------------------------------------


def test_a_conversations_earlier_answers_are_asked_for_in_one_reading(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    w.index.hits = []
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    cid = conversation(w)
    for n in range(4):
        assert ask(w, cid, f"Question number {n}?").status_code == 200
    readings: list[list[str]] = []
    real = w.log.get_many

    def counted(ctx: StorageContext, wanted: Sequence[str]) -> list[bytes | None]:
        readings.append(list(wanted))
        return real(ctx, wanted)

    monkeypatch.setattr(w.log, "get_many", counted)
    assert ask(w, cid, "And a fifth?").status_code == 200
    # One reading, of the three turns before this one, oldest first.
    assert [len(keys) for keys in readings] == [query.PRIOR_TURNS]
    sent = sent_to_the_model(w)
    assert [f"Question number {n}?" in sent for n in range(4)] == [False, True, True, True]
    assert sent.index("Question number 1?") < sent.index("Question number 3?")
    readings.clear()
    listed = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert [len(keys) for keys in readings] == [5] and len(listed) == 5
    assert [m["question"] for m in listed][-1] == "And a fifth?"


def test_a_chat_log_that_cannot_be_read_is_left_out_and_the_rest_are_served(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    w.index.hits = []
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    cid = conversation(w)
    first = ask(w, cid, "The first one?").json()
    ask(w, cid, "The second one?")
    key = next(k for k in w.log.objects if first["id"] in k[1])
    w.log.objects[key] = b"not json at all"
    listed = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert [m["question"] for m in listed] == ["The second one?"]
    w.bedrock.sent.clear()
    assert ask(w, cid, "A third?").status_code == 200
    assert "The second one?" in sent_to_the_model(w)
    assert "The first one?" not in sent_to_the_model(w)
