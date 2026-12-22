"""A follow-up question and an answer that names a label (owner, 2026-12-21), as rules.

1. The documents the earlier answers cited are carried into the next question: the latest
   turn's first, each once, at most `MAX_CARRIED_DOCUMENTS`.
2. A label an answer names is replaced by its document's file name: only a whole word that
   is exactly a label of a document of the request, never a label that also stands elsewhere
   in the request as other text.
3. An earlier answer is shown to the next question with the labels of that question's own
   data, so no file name is ever in what a model is sent.

Every name and text here is made up.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid

import pytest

from assay_api import query
from assay_api.query import DocumentData, Passage, PriorTurn

A, B, C, D = (uuid.UUID(int=n) for n in (1, 2, 3, 4))
DAY = dt.datetime(2026, 12, 12, 9, 30, tzinfo=dt.UTC)


def docs(
    *named_docs: tuple[uuid.UUID, str], received: dt.datetime | None = DAY
) -> list[DocumentData]:
    out = []
    for n, (document_id, name) in enumerate(named_docs, 1):
        out.append(DocumentData(document_id, name, label=f"D{n}", received_at=received))
    return out


# --- Carried documents -----------------------------------------------------------------------


def test_the_latest_turns_cited_documents_come_first_and_each_is_carried_once() -> None:
    turns = [
        PriorTurn("first", "an answer", cited=(A, B)),
        PriorTurn("second", "an answer", cited=(C, A)),
    ]
    assert query.carried_documents(turns) == [C, A, B]


def test_a_turn_that_cited_nothing_carries_nothing() -> None:
    assert query.carried_documents([PriorTurn("q", "a")]) == []
    assert query.carried_documents([]) == []


def test_at_most_twenty_documents_are_carried_and_the_latest_turn_is_kept() -> None:
    old = tuple(uuid.UUID(int=100 + n) for n in range(30))
    new = tuple(uuid.UUID(int=200 + n) for n in range(5))
    carried = query.carried_documents(
        [PriorTurn("q", "a", cited=old), PriorTurn("q", "a", cited=new)]
    )
    assert query.MAX_CARRIED_DOCUMENTS == 20
    assert len(carried) == 20
    assert carried[:5] == list(new)
    assert carried[5:] == list(old[:15])


# --- A label in an answer --------------------------------------------------------------------


def test_each_label_of_the_requests_documents_becomes_its_file_name() -> None:
    in_play = docs((A, "note-one.pdf"), (B, "note-two.pdf"), (C, "deed.pdf"))
    shown, replaced = query.named(
        "The loans of D1, D3 and (D2) are open; D1's is largest.", in_play, []
    )
    assert shown == (
        "The loans of note-one.pdf, deed.pdf and (note-two.pdf) are open; "
        "note-one.pdf's is largest."
    )
    assert replaced == {"D1": A, "D2": B, "D3": C}
    assert not query.LABEL_WORD.search(shown)


@pytest.mark.parametrize(
    "word",
    ["D12a", "AD1", "D0", "D01", "d1", "D1x", "3D1", "D", "D12345", "D-1"],
)
def test_a_word_that_only_looks_like_a_label_stays(word: str) -> None:
    in_play = docs((A, "note-one.pdf"))
    text = f"See {word} for the term."
    # "D-1" holds the whole word "D" and the number 1 apart; neither is a label.
    assert query.named(text, in_play, []) == (text, {})


def test_a_label_of_no_document_of_the_request_stays() -> None:
    in_play = docs((A, "note-one.pdf"))
    assert query.named("D1 and D7 agree.", in_play, []) == ("note-one.pdf and D7 agree.", {"D1": A})


def test_a_label_that_stands_elsewhere_in_the_request_as_other_text_is_left_alone() -> None:
    in_play = docs((A, "note-one.pdf"), (B, "lease.pdf"))
    in_play[1].fields.append(("Property address", "12 Example Road, Unit D2", 1))
    elsewhere = query.other_text("Which is the larger?", in_play, [])
    # "D2" is a unit in an address of the data: an answer's "D2" may mean that.
    assert query.named("D1 is the note; the lease covers Unit D2.", in_play, elsewhere) == (
        "note-one.pdf is the note; the lease covers Unit D2.",
        {"D1": A},
    )


@pytest.mark.parametrize(
    "where", ["question", "signer", "passage", "earlier question", "old answer"]
)
def test_other_text_is_the_question_the_data_and_the_earlier_turns(where: str) -> None:
    in_play = docs((A, "note-one.pdf"))
    question, turns = "What is the term?", []
    if where == "question":
        question = "What does form D1 say?"
    elif where == "signer":
        in_play[0].signers.append(("D1 Holdings LLC", None))
    elif where == "passage":
        in_play[0].passages.append(Passage(A, 1, 2, "Gate D1 is closed.", (0,)))
    elif where == "earlier question":
        turns = [PriorTurn("And gate D1?", "It is closed.")]
    else:
        # An answer stored before labels were replaced: its "D1" was another request's.
        turns = [PriorTurn("Which one?", "D1 is the largest.")]
    elsewhere = query.other_text(question, in_play, turns)
    assert query.named("D1 says twelve months.", in_play, elsewhere) == (
        "D1 says twelve months.",
        {},
    )


def test_an_earlier_answers_own_labels_do_not_stand_as_other_text() -> None:
    """The earlier answer named D2, which was this document; it is shown relabelled, and
    must not stop this answer's own label from being replaced."""
    in_play = docs((A, "note-one.pdf"))
    turns = [PriorTurn("Which?", "note-one.pdf is.", cited=(A,), given="D2 is.", labels={"D2": A})]
    elsewhere = query.other_text("And its term?", in_play, turns)
    assert not any(query.LABEL_WORD.search(part) for part in elsewhere)
    assert query.named("D1 runs twelve months.", in_play, elsewhere)[0] == (
        "note-one.pdf runs twelve months."
    )


def test_a_file_name_that_holds_a_label_is_put_in_once_and_not_looked_at_again() -> None:
    in_play = docs((A, "D2 form.pdf"), (B, "other.pdf"))
    shown, replaced = query.named("D1 is signed.", in_play, [])
    assert shown == "D2 form.pdf is signed."
    assert replaced == {"D1": A}


def test_a_document_with_no_file_name_keeps_its_label() -> None:
    in_play = docs((A, "   "))
    assert query.named("D1 is signed.", in_play, []) == ("D1 is signed.", {})


def test_two_documents_of_one_name_say_when_each_was_received_in_utc() -> None:
    same_day = [
        DocumentData(A, "note.pdf", label="D1", received_at=DAY),
        DocumentData(B, "note.pdf", label="D2", received_at=DAY + dt.timedelta(hours=3)),
        DocumentData(C, "note.pdf", label="D3", received_at=DAY + dt.timedelta(days=2)),
        DocumentData(D, "deed.pdf", label="D4", received_at=DAY),
    ]
    assert query.shown_names(same_day) == {
        "D1": "note.pdf (received 12 Dec 2026, 09:30 UTC)",
        "D2": "note.pdf (received 12 Dec 2026, 12:30 UTC)",
        "D3": "note.pdf (received 14 Dec 2026 UTC)",
        "D4": "deed.pdf",
    }


def test_a_received_time_in_another_zone_is_written_in_utc() -> None:
    east = dt.timezone(dt.timedelta(hours=-5))
    pair = [
        DocumentData(
            A, "note.pdf", label="D1", received_at=dt.datetime(2026, 12, 12, 22, 0, tzinfo=east)
        ),
        DocumentData(B, "note.pdf", label="D2", received_at=DAY),
    ]
    assert query.shown_names(pair)["D1"] == "note.pdf (received 13 Dec 2026 UTC)"


def test_replacing_takes_time_in_proportion_to_the_answer() -> None:
    in_play = docs(*[(uuid.UUID(int=n), f"file-{n}.pdf") for n in range(1, 60)])
    hostile = ("D" * 4000 + " D1D1D1 " + "D9" * 4000 + " ") * 20
    started = time.monotonic()
    query.named(hostile, in_play, [hostile])
    assert time.monotonic() - started < 2.0


# --- An earlier answer, as the next question shows it -----------------------------------------


def test_an_earlier_answer_is_shown_with_the_labels_of_this_requests_data() -> None:
    in_play = docs((C, "deed.pdf"), (A, "note-one.pdf"))
    turns = [
        PriorTurn(
            "Which are open?",
            "note-one.pdf and gone.pdf are open.",
            cited=(A,),
            given="D1 and D2 are open.",
            labels={"D1": A, "D2": B},
        )
    ]
    # A was D1 then and is D2 now; B is not in this request's data.
    assert query.prior_for(turns, in_play) == [
        ("Which are open?", f"D2 and {query.NOT_IN_DATA} are open.")
    ]


def test_no_file_name_is_in_what_the_next_question_shows_of_an_earlier_answer() -> None:
    in_play = docs((A, "secret-name.pdf"))
    turns = [
        PriorTurn("Which?", "secret-name.pdf is.", cited=(A,), given="D4 is.", labels={"D4": A})
    ]
    block = query.data_block(in_play, query.prior_for(turns, in_play))
    assert "secret-name" not in block
    assert "Answer: D1 is." in block


def test_an_answer_that_named_no_label_is_shown_as_it_was_stored() -> None:
    turns = [PriorTurn("Which?", "The promissory note of Ann Example.", cited=(A,))]
    assert query.prior_for(turns, docs((A, "note.pdf"))) == [
        ("Which?", "The promissory note of Ann Example.")
    ]


def test_a_label_the_earlier_answer_did_not_name_as_a_document_is_left_as_it_was() -> None:
    turns = [PriorTurn("q", "shown", given="D1 is in Unit D9.", labels={"D1": A})]
    assert query.prior_for(turns, docs((A, "note.pdf"))) == [("q", "D1 is in Unit D9.")]


# --- An earlier answer's label never points at another document (owner, 2026-12-22) -------------


def test_two_documents_that_changed_places_are_each_replaced_once() -> None:
    """A was D1 and is D2; B was D2 and is D1. One pass: neither is replaced twice."""
    in_play = docs((B, "b.pdf"), (A, "a.pdf"))
    turns = [PriorTurn("q", "shown", given="D1 then D2.", labels={"D1": A, "D2": B})]
    assert query.prior_for(turns, in_play) == [("q", "D2 then D1.")]


def test_an_answer_stored_before_labels_were_recorded_names_no_document_of_this_request() -> None:
    """An answer of before 2026-12-22 has its labels as text and no record of which document
    each was ("D1, D6 and D7"). Shown as stored, each would read as this request's document
    of that label, which is another document."""
    in_play = docs(*[(uuid.UUID(int=n), f"doc-{n}.pdf") for n in range(1, 8)])
    turns = [PriorTurn("Which loans?", "The loans are in D1, D6 and D7.", cited=(A,))]
    [(_, shown)] = query.prior_for(turns, in_play)
    assert shown == (
        f"The loans are in {query.UNPLACED_LABEL}, {query.UNPLACED_LABEL} "
        f"and {query.UNPLACED_LABEL}."
    )
    assert not query.LABEL_WORD.search(shown)


def test_a_word_the_record_does_not_place_is_never_left_as_a_label_of_this_request() -> None:
    """The earlier answer named D1 as a document and wrote "Unit D2" as other text. D2 is a
    document of this request: the word may not read as it."""
    in_play = docs((A, "a.pdf"), (B, "b.pdf"))
    turns = [PriorTurn("q", "shown", given="D1 is in Unit D2.", labels={"D1": A})]
    assert query.prior_for(turns, in_play) == [("q", f"D1 is in Unit {query.UNPLACED_LABEL}.")]
    # A word that is no label of this request names nothing, and stays.
    turns = [PriorTurn("q", "shown", given="D1 is in Unit D9.", labels={"D1": A})]
    assert query.prior_for(turns, in_play) == [("q", "D1 is in Unit D9.")]


@pytest.mark.parametrize("order", [(A, B, C, D), (D, C, B, A), (B, D, A, C), (C, A), (D,), ()])
def test_every_label_left_in_an_earlier_answer_is_the_same_documents_label_of_today(
    order: tuple[uuid.UUID, ...],
) -> None:
    """The rule itself, over several orders of this request's documents: a label that stands
    in what the next question is shown of an earlier answer is today's label of the very
    document the answer's record placed there, at the same place in the text."""
    in_play = docs(*[(document_id, "x.pdf") for document_id in order])
    today = {d.label: d.document_id for d in in_play}
    record = {"D1": A, "D2": B, "D3": C}
    given = "D1 | D2 | D3 | D4 | D5 | D17"
    turns = [
        PriorTurn("q", "shown", given=given, labels=record),
        # The same words with no record at all.
        PriorTurn("q", given),
    ]
    with_record, without = (answer.split(" | ") for _, answer in query.prior_for(turns, in_play))
    for word, now in zip(given.split(" | "), with_record, strict=True):
        if now in today:
            assert word in record and today[now] == record[word], (word, now)
        elif word in record:
            assert now == query.NOT_IN_DATA
        else:
            assert now == (query.UNPLACED_LABEL if word in today else word)
    for word, now in zip(given.split(" | "), without, strict=True):
        assert now not in today
        assert now == (query.UNPLACED_LABEL if word in today else word)
