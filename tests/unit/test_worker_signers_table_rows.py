"""An audit trail written as a history table: one event for each row (owner, 2026-12-03).

On a made-up trail of that form every row came back in 5 answers of 10. With one sentence
more in the instructions it was 19 of 20, with both signers right, and the rows about the
document as a whole (it was completed; the completed document was sent) kept as events with
no signer. The tool is as it was: it always took an event with signer 0.

**A cost to watch** (recorded): on four made-up certificates with no history table, an
answer with its signers and no event at all came 4 times in 20 with the sentence, and 0 in
20 without it in the same hour (5 of 48 on 2026-12-02). Such an answer is asked once more,
so it costs a second call and loses nothing. The step's `model_retries` counts it.
"""

from __future__ import annotations

import uuid

from assay_workers.worker import signers
from assay_workers.worker.context import Part

SENTENCE = (
    "A trail that lists its history as a table has one event for each row of the table: "
    "record every row, in the trail's order, and leave none out. A row about the document "
    "as a whole and not about one signer (the document was completed, the completed "
    "document was sent) is an event too, with signer 0.\n"
)


def test_the_instructions_hold_the_measured_sentence_after_the_events_line() -> None:
    said = signers.INSTRUCTIONS
    assert said.count(SENTENCE) == 1
    assert "signer was authenticated).\n" + SENTENCE in said
    # What was there before it is as it was.
    assert "0 if it names none" in said
    assert "A signer's signed time is one event" in said


def test_a_row_about_the_document_as_a_whole_is_kept_as_an_event_with_no_signer() -> None:
    """The tool takes it, and the step stores it with no signer: as before the sentence."""
    given = {
        "envelope_id": "",
        "signers": [
            {"name": "Kai Testperson", "email": "kai@example.test", "signed_at": ""},
            {"name": "Lia Testperson", "email": "lia@example.test", "signed_at": ""},
        ],
        "events": [
            {
                "signer": 1,
                "event": "Signed by Kai Testperson",
                "occurred_at": "2026-11-20T09:17:05-05:00",
                "ip_address": "198.51.100.7",
                "auth_method": "",
            },
            {
                "signer": 0,
                "event": "The document has been completed.",
                "occurred_at": "2026-11-20T14:33:49-05:00",
                "ip_address": "",
                "auth_method": "",
            },
            {
                "signer": 0,
                "event": "Sent completed document to Kai Testperson and Lia Testperson",
                "occurred_at": "2026-11-20T14:33:50-05:00",
                "ip_address": "192.0.2.44",
                "auth_method": "",
            },
        ],
    }
    trail = signers._check(given)
    part = Part(uuid.uuid4(), 3, 3, "audit_trail", "rule", None)
    read = signers.typed(part, trail)
    assert read.dropped == 0
    assert [event["event"] for event in read.events] == [
        "Signed by Kai Testperson",
        "The document has been completed.",
        "Sent completed document to Kai Testperson and Lia Testperson",
    ]
    first, completed, sent = read.events
    assert first["signer"] == read.signers[0]["id"]
    assert completed["signer"] is None and sent["signer"] is None
    assert completed["occurred_at"] is not None and sent["ip"] == "192.0.2.44"
