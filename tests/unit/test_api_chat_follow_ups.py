"""A follow-up question and an answer that names a label (owner, 2026-12-21), through the
routes and a real PostgreSQL 17.

- The documents an earlier answer cited are in the next question's data, though its own
  words find none of them: with their values, first, read as they are now.
- A label an answer names is shown and stored as its document's file name; the answer as
  the model gave it is kept beside it, and the next question is shown that, with the labels
  of its own data. **No file name is ever in what the model is sent.**

Every text here is made up. Bedrock, the index and the chat log are stand-ins."""

# ruff: noqa: F811  (the shared `w` fixture is imported and then named as an argument)
from __future__ import annotations

import logging
import re
import uuid
from typing import Any

import pytest

from assay_api import query
from assay_api.routes import chat
from tests.unit.pgtest import requires_db
from tests.unit.test_api_chat import (  # noqa: F401
    NOTE_TEXT,
    World,
    _seed_document,
    ask,
    conversation,
    hit,
    tool_reply,
    w,
)
from tests.unit.test_api_chat_drawn import answered_line, sent_to_the_model, stored_log

pytestmark = requires_db

OTHER_TEXT = "This deed of trust secures the property named in the schedule."
THIRD_TEXT = "The guarantor answers for the borrower's obligations under the note."


def seeded(w: World, name: str, content: str) -> uuid.UUID:
    """A ready document of tenant A with one chunk."""
    return _seed_document(w.db, "a", name, "ready", [(0, 1, content)])


def pair(w: World, first_name: str, second_name: str) -> list[tuple[uuid.UUID, str, str]]:
    """Two ready documents of tenant A, each as (ID, file name, text), the lower ID first:
    the documents of the passages are labelled in the order of their IDs, so the first of
    the pair is D1 and the second D2 when both have a passage."""
    made = [
        (seeded(w, first_name, OTHER_TEXT), first_name, OTHER_TEXT),
        (seeded(w, second_name, THIRD_TEXT), second_name, THIRD_TEXT),
    ]
    return sorted(made)


def section(sent: str, label: str) -> str:
    """What the data says of one document: the indented lines under its heading."""
    found = re.search(rf"^Document {label}\n((?:  .*\n)*)", sent, re.M)
    assert found is not None, f"no Document {label} in the data"
    return found.group(1)


def label_of(sent: str, passage: str) -> str:
    """The label of the document whose passage that is."""
    for found in re.finditer(r"^Document (D\d+)$", sent, re.M):
        if passage in section(sent, found.group(1)):
            return found.group(1)
    raise AssertionError("no document has that passage")


# --- Carried documents -----------------------------------------------------------------------


def test_a_follow_up_is_given_the_documents_the_earlier_answer_cited(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The case of 2026-12-21: "which of those ..." finds other documents, and with more
    ready documents than are all put in play, only the search's own were in the data."""
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    note, other = w.docs["note"], seeded(w, "found-by-the-follow-up.pdf", OTHER_TEXT)
    cid = conversation(w)
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(
        "The promissory note of Ann Example.", [{"document": "D1", "page": 1}]
    )
    first = ask(w, cid, "Which loans did Ann Example take?").json()
    assert [c["document_id"] for c in first["citations"]] == [str(note)]
    assert stored_log(w, first["id"])["documents_carried"] == []

    # The follow-up's own words find another document only.
    w.index.hits = [hit(other, 0, 1, OTHER_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(
        "The first of them.", [{"document": "D1", "page": 2}, {"document": "D2", "page": 1}]
    )
    caplog.set_level(logging.INFO)
    caplog.clear()
    second = ask(w, cid, "Which of those has the longest term?").json()

    sent = sent_to_the_model(w)
    # The carried document stands first, with its values and its signer, and without its
    # earlier passage: only this search's own hits are passages.
    carried, found = section(sent, "D1"), section(sent, "D2")
    assert "Value (page 2): Loan amount: 40000.00" in carried
    assert "Signer: Ann Example" in carried
    assert "Passage" not in carried and NOTE_TEXT not in sent
    assert OTHER_TEXT in found
    # Its page can be cited, and the citation is the carried document's.
    assert [(c["document_id"], c["page"]) for c in second["citations"]] == [
        (str(note), 2),
        (str(other), 1),
    ]
    assert second["drew_on"]["documents"] == 2
    stored = stored_log(w, second["id"])
    assert stored["documents_carried"] == [str(note)]
    assert stored["documents_in_play"] == [str(note), str(other)]
    line = answered_line(caplog)
    assert (line["documents_carried"], line["documents_in_play"]) == (1, 2)
    # The search itself was made on the follow-up's own words, as before.
    assert w.bedrock.embedded[-1] == "Which of those has the longest term?"


def test_a_first_question_and_another_conversation_carry_nothing(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    note, other = w.docs["note"], seeded(w, "another-conversation.pdf", OTHER_TEXT)
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    assert ask(w, conversation(w), "Which loans?").status_code == 200
    # A new conversation of the same user: nothing of the other one is carried.
    w.index.hits = [hit(other, 0, 1, OTHER_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    body = ask(w, conversation(w), "Which of those?").json()
    assert body["drew_on"]["documents"] == 1
    assert stored_log(w, body["id"])["documents_in_play"] == [str(other)]


def test_a_carried_document_that_is_no_longer_ready_is_left_out(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    cited = seeded(w, "later-in-review.pdf", THIRD_TEXT)
    other = seeded(w, "still-ready.pdf", OTHER_TEXT)
    cid = conversation(w)
    w.index.hits = [hit(cited, 0, 1, THIRD_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    assert ask(w, cid, "Who guarantees it?").json()["citations"]
    w.db.execute("UPDATE assay.documents SET status = 'needs_review' WHERE id = %s", cited)
    try:
        w.index.hits = [hit(other, 0, 1, OTHER_TEXT)]
        w.bedrock.reply = lambda a: tool_reply("An answer.", [])
        caplog.set_level(logging.INFO)
        caplog.clear()
        body = ask(w, cid, "And of those?").json()
    finally:
        w.db.execute("UPDATE assay.documents SET status = 'ready' WHERE id = %s", cited)
    stored = stored_log(w, body["id"])
    assert stored["documents_in_play"] == [str(other)]
    assert stored["documents_carried"] == []
    assert answered_line(caplog)["documents_carried"] == 0


def test_a_carried_document_is_read_at_its_content_attempt_as_it_is_now(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Processed again since it was cited: the values sent are the new attempt's."""
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    cited = seeded(w, "processed-again.pdf", THIRD_TEXT)
    other = seeded(w, "found-instead.pdf", OTHER_TEXT)
    cid = conversation(w)
    w.index.hits = [hit(cited, 0, 1, THIRD_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [{"document": "D1", "page": 1}])
    assert ask(w, cid, "Who guarantees it?").status_code == 200
    # A second attempt becomes the content: it has no field rows of its own.
    w.db.execute("UPDATE assay.documents SET content_attempt = 2, attempt = 2 WHERE id = %s", cited)
    w.index.hits = [hit(other, 0, 1, OTHER_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    assert ask(w, cid, "And of those?").status_code == 200
    carried = section(sent_to_the_model(w), "D1")
    assert "Loan amount" not in carried and "Signer" not in carried


def test_with_every_ready_document_in_play_the_cited_ones_stand_first(w: World) -> None:
    """Fifty ready documents or fewer: nothing is added, and the cited documents lead the
    data, so that a request cut at its ceiling keeps them."""
    note, other = w.docs["note"], seeded(w, "leads-the-data.pdf", OTHER_TEXT)
    cid = conversation(w)
    w.index.hits = [hit(other, 0, 1, OTHER_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(
        "An answer.",
        [{"document": label_of(a["messages"][0]["content"][0]["text"], OTHER_TEXT), "page": 1}],
    )
    first = ask(w, cid, "What secures it?").json()
    assert [c["document_id"] for c in first["citations"]] == [str(other)]
    w.index.hits = [hit(note, 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("An answer.", [])
    second = ask(w, cid, "And who borrowed?").json()
    stored = stored_log(w, second["id"])
    assert stored["documents_in_play"][:2] == [str(other), str(note)]
    assert second["drew_on"]["documents"] == second["drew_on"]["ready_documents"]


# --- A label in an answer --------------------------------------------------------------------


def test_a_label_the_answer_names_is_shown_and_stored_as_the_file_name(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    (one, one_name, one_text), (two, two_name, two_text) = pair(
        w, "deed-of-trust.pdf", "pledge.pdf"
    )
    w.index.hits = [hit(two, 0, 1, two_text), hit(one, 0, 1, one_text)]
    w.bedrock.reply = lambda a: tool_reply(
        "D2 is the later one, and D1 the earlier. See D1, D2 and D9.",
        [{"document": "D2", "page": 1}],
    )
    cid = conversation(w)
    caplog.set_level(logging.INFO)
    caplog.clear()
    body = ask(w, cid, "Which documents belong together?").json()
    shown = (
        f"{two_name} is the later one, and {one_name} the earlier. "
        f"See {one_name}, {two_name} and D9."
    )
    assert body["answer"] == shown
    [listed] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert listed["answer"] == shown
    stored = stored_log(w, body["id"])
    assert stored["answer"] == shown
    assert stored["answer_as_given"] == (
        "D2 is the later one, and D1 the earlier. See D1, D2 and D9."
    )
    assert stored["labels"] == {"D1": str(one), "D2": str(two)}
    line = answered_line(caplog)
    assert line["labels_replaced"] == 2
    # A count in the log, and no name.
    said = repr({k: v for k, v in line.items() if k not in ("args", "msg")})
    assert "deed-of-trust" not in said and "pledge" not in said


def test_the_next_question_is_shown_that_answer_with_its_own_labels_and_no_file_name(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    (one, one_name, one_text), (two, two_name, two_text) = pair(w, "security.pdf", "surety.pdf")
    w.index.hits = [hit(one, 0, 1, one_text), hit(two, 0, 1, two_text)]
    # `one` is D1 and `two` D2; only `two` is cited, so only it is carried.
    w.bedrock.reply = lambda a: tool_reply(
        "D2 is the second and D1 the first.", [{"document": "D2", "page": 1}]
    )
    cid = conversation(w)
    first = ask(w, cid, "Which is which?").json()
    assert first["answer"] == f"{two_name} is the second and {one_name} the first."

    found = seeded(w, "guarantee.pdf", "A guarantee of another kind, found by the follow-up.")
    w.index.hits = [hit(found, 0, 1, "A guarantee of another kind, found by the follow-up.")]
    w.bedrock.reply = lambda a: tool_reply("D1 is the larger.", [])
    second = ask(w, cid, "Which of those is larger?").json()
    sent = sent_to_the_model(w)
    # `two` was D2 then; it is carried and is D1 now. `one` is not in this request's data.
    assert f"Answer: D1 is the second and {query.NOT_IN_DATA} the first." in sent
    for name in ("security", "surety", "guarantee.pdf", ".pdf"):
        assert name not in sent
    # And this answer's own label is replaced: the earlier answer's does not stand in its way.
    assert second["answer"] == f"{two_name} is the larger."


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("What does form D1 require?", "Form D1 requires a signature."),
        ("Which is larger?", "The promissory note of Ann Example is larger."),
        ("Which is larger?", "See D9999."),
    ],
)
def test_an_answer_with_nothing_to_replace_is_stored_as_it_was_given(
    w: World, question: str, answer: str
) -> None:
    """A label that stands in the question, no label at all, and a label of no document."""
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply(answer, [])
    body = ask(w, conversation(w), question).json()
    assert body["answer"] == answer
    stored = stored_log(w, body["id"])
    assert "answer_as_given" not in stored and "labels" not in stored


def test_a_label_that_is_other_text_in_the_data_is_left_alone(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query, "ALL_IN_PLAY_UP_TO", 1)
    unit = seeded(w, "lease.pdf", "The lease covers Unit D1 of the building.")
    w.index.hits = [hit(unit, 0, 1, "The lease covers Unit D1 of the building.")]
    w.bedrock.reply = lambda a: tool_reply("The lease covers Unit D1.", [])
    body = ask(w, conversation(w), "What does the lease cover?").json()
    assert body["answer"] == "The lease covers Unit D1."


@pytest.mark.parametrize(
    "labels",
    [None, "D1", ["D1"], {"D1": "not-an-id"}, {"1": str(uuid.UUID(int=1))}, {"D1": 7}],
)
def test_stored_labels_that_are_not_labels_and_documents_are_not_used(labels: Any) -> None:
    stored = {"answer": "shown", "answer_as_given": "D1 is.", "labels": labels}
    assert chat._stored_labels(stored) == {}


def test_stored_labels_count_only_beside_the_answer_as_it_was_given() -> None:
    good = {"D1": str(uuid.UUID(int=1))}
    assert chat._stored_labels({"answer": "shown", "labels": good}) == {}
    assert chat._stored_labels({"answer_as_given": "D1 is.", "labels": good}) == {
        "D1": uuid.UUID(int=1)
    }
