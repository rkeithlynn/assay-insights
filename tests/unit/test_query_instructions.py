"""The answer call's two fixed instruction texts (owner, 2026-12-21).

Measured on made-up documents on 2026-12-20 and then approved: the plain-text sentence always,
and the selection sentence only when the data is a selection of the tenant's ready documents.
Two fixed texts, chosen in code: nothing a tenant or a document wrote is in either.
"""

# ruff: noqa: F811  (the shared `w` fixture is imported and then named as an argument)
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from assay_api import query
from tests.unit.pgtest import requires_db
from tests.unit.test_api_chat import (  # noqa: F401
    NOTE_TEXT,
    World,
    ask,
    conversation,
    hit,
    tool_reply,
    w,
)

PLAIN = (
    "Write the answer in plain text. Use no markdown: no asterisks for emphasis, no headings, "
    "no tables. A list is lines that begin with a hyphen. "
)
SELECTION = (
    "The data holds only the documents a search found for this question, which may be a few of "
    "the lender's documents. When the question asks for a list, a count, a total or every "
    "document of a kind, say that the answer covers the documents in the data only, and never "
    "say that no other document matches. "
)
ANCHOR = "If the data does not answer the question"


def test_the_two_sentences_are_the_measured_ones_word_for_word() -> None:
    assert query.PLAIN_TEXT == PLAIN
    assert query.SELECTION == SELECTION


def test_both_texts_are_the_instructions_of_before_with_the_sentences_put_in_one_place() -> None:
    """As measured: just before the sentence on a question the data does not answer."""
    assert query.SYSTEM.count(PLAIN) == 1 and SELECTION not in query.SYSTEM
    assert query.SYSTEM_SELECTION.count(PLAIN + SELECTION + ANCHOR) == 1
    # Take the sentences out of either and the same instructions are left: those of before.
    before = query.SYSTEM.replace(PLAIN, "")
    assert query.SYSTEM_SELECTION.replace(PLAIN + SELECTION, "") == before
    assert before.startswith("You answer a lender's questions about its own loan documents. ")
    assert before.endswith("Never guess, and never use knowledge from outside the data.")
    assert before.count(ANCHOR) == 1 and "  " not in query.SYSTEM_SELECTION


def test_the_text_is_chosen_by_one_boolean_and_nothing_else() -> None:
    assert query.instructions(False) is query.SYSTEM
    assert query.instructions(True) is query.SYSTEM_SELECTION
    for selection in (False, True):
        sent = query.request(
            profile_id="p", strict=False, question="Q?", data="Document D1", selection=selection
        )
        assert sent["system"] == [{"text": query.instructions(selection)}]
        # The question and the data are in the user's message alone.
        assert "Q?" not in sent["system"][0]["text"]
        assert "Document D1" not in sent["system"][0]["text"]
    # A caller that does not say gets the text for all the documents.
    plain = query.request(profile_id="p", strict=False, question="Q?", data="d")
    assert plain["system"] == [{"text": query.SYSTEM}]


@pytest.mark.parametrize("selection", [False, True])
def test_a_requests_size_counts_the_text_it_is_sent_with(selection: bool) -> None:
    question, data = "Which loans?", "Document D1\n  Value: Borrower: Ada Testperson\n"
    sent = query.request(
        profile_id="p", strict=False, question=question, data=data, selection=selection
    )
    spec = sent["toolConfig"]["tools"][0]["toolSpec"]
    size = (
        len(sent["system"][0]["text"].encode())
        + len(spec["name"].encode())
        + len(spec["description"].encode())
        + len(json.dumps(spec["inputSchema"]["json"], separators=(",", ":")).encode())
        + len(sent["messages"][0]["content"][0]["text"].encode())
    )
    assert query.request_bytes(question, data, selection=selection) == size
    # The selection text is the longer by exactly its sentence.
    assert query.request_bytes(question, data, selection=True) - query.request_bytes(
        question, data
    ) == len(SELECTION.encode())


def test_the_data_is_cut_to_leave_room_for_the_longer_text() -> None:
    model = query.QueryModel(
        model_id=None,
        profile_id="p",
        price_in=Decimal("1"),
        price_out=Decimal("5"),
        strict_tools=False,
        long_prompt_tokens=10_000,
        long_price_in=Decimal("5"),
        long_price_out=Decimal("25"),
    )
    data = "x" * 50_000
    for selection in (False, True):
        cut = query.fitted(model, "Q?", data, selection=selection)
        assert query.request_bytes("Q?", cut, selection=selection) == query.ceiling_bytes(model)
    assert len(query.fitted(model, "Q?", data)) - len(
        query.fitted(model, "Q?", data, selection=True)
    ) == len(SELECTION.encode())


def test_nothing_else_in_the_api_writes_instructions_for_the_answer() -> None:
    """One module holds the text; the route only says whether the data is a selection."""
    api = Path(query.__file__).resolve().parent
    route = (api / "routes" / "chat.py").read_text(encoding="utf-8")
    assert "    selection = len(docs) < ready_documents\n" in route
    assert route.count("selection=selection") == 3
    for path in sorted(api.rglob("*.py")):
        if path.name != "query.py":
            assert "no markdown" not in path.read_text(encoding="utf-8"), path


# --- Through the route, against PostgreSQL ----------------------------------------------------


@requires_db
def test_with_every_ready_document_in_the_data_the_answer_is_not_told_it_is_a_selection(
    w: World,
) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    body = ask(w, conversation(w), "How much?").json()
    assert body["drew_on"]["documents"] == body["drew_on"]["ready_documents"]
    # The route's request carries the list tool since 2026-12-22, and so its rules: the
    # same text otherwise (`test_listing.py` holds that).
    assert w.bedrock.sent[-1]["system"] == [{"text": query.SYSTEM_LISTING}]


@requires_db
def test_with_only_the_searchs_documents_in_the_data_the_answer_is_told_so(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case of 2026-12-20 and 2026-12-21: a tenant with more ready documents than are all
    put in play."""
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    body = ask(w, conversation(w), "Which loans?").json()
    assert body["drew_on"]["documents"] < body["drew_on"]["ready_documents"]
    assert w.bedrock.sent[-1]["system"] == [{"text": query.SYSTEM_SELECTION_LISTING}]


@requires_db
def test_a_question_asked_once_more_is_sent_the_same_text(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    replies = [{"stopReason": "end_turn", "output": {"message": {"content": []}}, "usage": {}}]
    w.bedrock.reply = lambda a: replies.pop() if replies else tool_reply("An answer.", [])
    before = len(w.bedrock.sent)
    ask(w, conversation(w), "Which loans?")
    sent = w.bedrock.sent[before:]
    assert len(sent) == 2
    assert [s["system"] for s in sent] == [[{"text": query.SYSTEM_SELECTION_LISTING}]] * 2
