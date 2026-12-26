"""A list, a count or a filter answered by code (owner, 2026-12-22: the narrow version),
through the routes and a real PostgreSQL 17, as the tenant's own role.

The model's reply is a stand-in that gives a plan; everything the answer then says is the
code's. Every name, number and date here is made up."""

# ruff: noqa: F811  (the shared `w` fixture is imported and then named as an argument)
from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from collections.abc import Mapping
from typing import Any

import pytest

from assay_api import listing, query
from tests.unit.pgtest import requires_db
from tests.unit.step6 import USERS, Db
from tests.unit.test_api_chat import (  # noqa: F401
    NOTE_TEXT,
    World,
    ask,
    conversation,
    hit,
    tool_reply,
    w,
)

pytestmark = requires_db

F = {f.label: f.id for f in listing.FIELDS}
AMOUNT = F["Loan application: loan amount"]
TERM = F["Loan application: loan term months"]
CO = F["Loan application: co applicant name"]
EMPLOYERS = [F["Loan application: employer name"], F["Pay stub: employer name"]]
SIGNED = F[listing.SIGNED_LABEL]
EMPLOYER = "Example Employer, Inc."


def plan_reply(
    conditions: list[tuple[list[str], str, str, str]],
    *,
    sort: list[str] | None = None,
    direction: str = "none",
    rows: str = "all",
) -> Mapping[str, Any]:
    return {
        "stopReason": "tool_use",
        "usage": {"inputTokens": 2000, "outputTokens": 300},
        "ResponseMetadata": {"RequestId": "plan-request"},
        "output": {
            "message": {
                "content": [
                    {
                        "toolUse": {
                            "name": "list_documents",
                            "input": {
                                "conditions": [
                                    {"fields": f, "comparison": c, "value": v, "value_to": to}
                                    for f, c, v, to in conditions
                                ],
                                "sort_fields": sort or [],
                                "sort_direction": direction,
                                "rows": rows,
                            },
                        }
                    }
                ]
            }
        },
    }


Field = tuple[str, str, str, bool, str | None]


def seeded(
    db: Db,
    tenant: str,
    file_name: str,
    day: int,
    form: str,
    fields: list[Field],
    *,
    status: str = "ready",
    earlier: list[Field] | None = None,
    signed: dt.datetime | None = None,
    trail: bool = False,
) -> uuid.UUID:
    """A document with one part of a built-in form and its fields: (name, value, kind,
    grounded, label check). `earlier`: the fields of a first attempt that a second one
    replaced. `signed`: an audit-trail signer's signing time; `trail`: an audit-trail part."""
    tenant_id = db.tenants[tenant]
    opener = next(db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin")
    batch, doc = uuid.uuid4(), uuid.uuid4()
    attempts = [(1, earlier), (2, fields)] if earlier is not None else [(1, fields)]
    content = attempts[-1][0]
    db.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        batch,
        tenant_id,
        opener,
    )
    db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "content_attempt, attempt, page_count, received_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 4, %s)",
        doc,
        tenant_id,
        batch,
        opener,
        file_name,
        status,
        content,
        content,
        dt.datetime(2026, 12, day, 9, 0, tzinfo=dt.UTC),
    )
    for attempt, rows in attempts:
        part = uuid.uuid4()
        db.execute(
            "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, end_page, "
            "form_type, method, attempt) VALUES (%s, %s, %s, 2, 3, %s, 'rule', %s)",
            part,
            tenant_id,
            doc,
            form,
            attempt,
        )
        for name, value, kind, grounded, check in rows or []:
            db.execute(
                "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, attempt, "
                "field, value, page_no, confidence, schema_version, grounded, label_check, "
                "masked, kind) VALUES (%s, %s, %s, %s, %s, to_jsonb(%s::text), 2, 0.9, '2', %s, "
                "%s, false, %s)",
                tenant_id,
                part,
                doc,
                attempt,
                name,
                value,
                grounded,
                check,
                kind,
            )
    if trail or signed is not None:
        db.execute(
            "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, end_page, "
            "form_type, method, attempt) VALUES (%s, %s, %s, 4, 4, 'audit_trail', 'rule', %s)",
            uuid.uuid4(),
            tenant_id,
            doc,
            content,
        )
        db.execute(
            "INSERT INTO assay.signers (tenant_id, document_id, name, email, signed_at, source, "
            "attempt) VALUES (%s, %s, 'Lee Testperson', 'lee@example.test', %s, 'audit_trail', %s)",
            tenant_id,
            doc,
            signed,
            content,
        )
    return doc


def amount(value: str, grounded: bool = True, check: str | None = None) -> Field:
    return ("loan_amount", value, "amount", grounded, check)


@pytest.fixture(scope="module")
def loans(w: World) -> dict[str, uuid.UUID]:
    """Tenant A's made-up documents with built-in forms, beside the module's two ready
    documents of general forms only (`note`, `redone`). Eight ready documents in all."""
    db = w.db
    late = dt.datetime(2026, 11, 2, 23, 30, tzinfo=dt.timezone(dt.timedelta(hours=-5)))
    return {
        "one": seeded(
            db,
            "a",
            "loan-one.pdf",
            1,
            "loan_application",
            [
                amount("100000.00"),
                ("loan_term_months", "360", "integer", True, None),
                ("employer_name", "EXAMPLE  employer, inc.", "text", True, None),
            ],
            # 23:30 at UTC-5 on 2 November is 3 November in UTC.
            signed=late,
        ),
        "two": seeded(
            db,
            "a",
            "loan-two.pdf",
            2,
            "loan_application",
            [
                amount("350000.00"),
                ("loan_term_months", "120", "integer", True, None),
                ("co_applicant_name", "Bo Testperson", "text", True, None),
            ],
            trail=True,
        ),
        "three": seeded(
            db,
            "a",
            "loan-three.pdf",
            3,
            "loan_application",
            [
                amount("400000.00"),
                # Kept as the page writes it: a value, and not one that can be compared.
                amount("about 4"),
                ("loan_term_months", "360", "integer", True, None),
            ],
        ),
        "four": seeded(
            db,
            "a",
            "loan-four.pdf",
            4,
            "loan_application",
            [
                amount("450000.00", grounded=False),
                ("co_applicant_name", "Cy Testperson", "text", True, "another_label"),
            ],
        ),
        "five": seeded(
            db,
            "a",
            "loan-five.pdf",
            5,
            "loan_application",
            [amount("999999.00")],
            status="needs_review",
        ),
        "six": seeded(
            db,
            "a",
            "loan-six.pdf",
            6,
            "loan_application",
            [amount("50000.00")],
            earlier=[amount("888888.00")],
        ),
        "stub": seeded(
            db,
            "a",
            "stub.pdf",
            7,
            "paystub",
            [
                ("employer_name", EMPLOYER, "text", True, None),
                ("net_pay", "2000.00", "amount", True, None),
            ],
        ),
        "b": seeded(db, "b", "b-loan.pdf", 8, "loan_application", [amount("777777.00")]),
    }


READY = 8  # note, redone, and loans one, two, three, four, six and the pay stub
OVER = [([AMOUNT], "above", "300000", "")]


def asked(w: World, question: str, reply: Mapping[str, Any], sub: str = "a-user") -> dict[str, Any]:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: reply
    response = ask(w, conversation(w, sub), question, sub)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def stored_log(w: World, message_id: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        next(v for (_, k), v in w.log.objects.items() if message_id in k)
    )
    return found


@pytest.mark.parametrize("sub", ["a-user", "a-admin"])
def test_a_list_question_is_answered_by_code_over_every_ready_document(
    w: World, loans: dict[str, uuid.UUID], sub: str
) -> None:
    body = asked(
        w,
        "Which loans are over $300,000?",
        plan_reply(OVER),
        sub,
    )
    assert body["answered"] is True
    # The condition in the code's words, then the code's count and the code's rows.
    assert body["answer"] == (
        "Condition: Loan application: loan amount is above 300000. "
        "2 of 8 ready documents match.\n\n"
        "- loan-two.pdf: loan amount 350000.00\n"
        "- loan-three.pdf: loan amount 400000.00; loan amount about 4"
    )
    assert [(c["file_name"], c["page"], c["document_id"]) for c in body["citations"]] == [
        ("loan-two.pdf", 2, str(loans["two"])),
        ("loan-three.pdf", 2, str(loans["three"])),
    ]
    # One is under the amount and six's current value is 50,000: not matched. Four's value
    # is not grounded: not compared. The two general forms and the pay stub have no such
    # field. The two general forms are the documents the list does not cover.
    assert body["listing"] == {
        "fields": ["Loan application: loan amount"],
        "ready_documents": READY,
        "matched": 2,
        "no_field": 3,
        "not_compared": 1,
        "not_covered": 2,
        "shown": 2,
        "not_matched": 2,
        "conditions": ["Loan application: loan amount is above 300000"],
        "sorted_by": None,
        "first_only": False,
    }


def test_the_model_gets_the_field_list_and_two_tools_and_never_a_file_name(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    asked(w, "Which loans are over $300,000?", plan_reply(OVER))
    sent = w.bedrock.sent[-1]
    assert [t["toolSpec"]["name"] for t in sent["toolConfig"]["tools"]] == [
        "answer_question",
        "list_documents",
    ]
    assert sent["system"] == [{"text": query.SYSTEM_LISTING}]
    body = sent["messages"][0]["content"][0]["text"]
    data = body.split("\n", 1)[1]
    # Today's date, in UTC and said to be, is the first thing in the data (owner,
    # 2026-12-22); then the field list, with the code's own counts: four ready documents
    # have a loan amount that can be compared, two a signing time.
    today = dt.datetime.now(dt.UTC).date()
    days = [(today - dt.timedelta(days=n)).isoformat() for n in (0, 1)]
    assert any(
        data.startswith(
            f"Today's date, in UTC: {day}\n\n"
            "The lender's fields in use (ID | kind | name | documents):\n"
        )
        for day in days
    )
    assert f"  {AMOUNT} | amount | Loan application: loan amount | 4 documents\n" in data
    assert f"  {CO} | text | Loan application: co applicant name | 1 documents\n" in data
    assert f"  {SIGNED} | date | {listing.SIGNED_LABEL} | 2 documents\n" in data
    whole = json.dumps(sent)
    for name in ("loan-one.pdf", "loan-two.pdf", "loan-three.pdf", "stub.pdf", "note-secret-name"):
        assert name not in whole
    # One call, one usage row for it, as for any question.
    assert len([s for s in w.bedrock.sent if s is sent]) == 1


def test_no_value_is_asked_only_of_the_documents_that_have_the_form(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which applications name no co-applicant?",
        plan_reply([([CO], "has_no_value", "", "")]),
    )
    # Two names one; four names one that the label guard flagged, which is still a value.
    assert body["answer"] == (
        "Condition: Loan application: co applicant name has no value. "
        "3 of 8 ready documents match.\n\n"
        "- loan-one.pdf\n- loan-three.pdf\n- loan-six.pdf"
    )
    # The two general forms and the pay stub have no loan application: never a match.
    counts = body["listing"]
    assert (counts["matched"], counts["no_field"], counts["not_compared"]) == (3, 3, 0)
    # Each row cites the first page of the form that was asked about.
    assert [c["page"] for c in body["citations"]] == [2, 2, 2]


def test_another_tenants_document_is_never_listed_or_counted(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    over = plan_reply([([AMOUNT], "above", "700000", "")])
    mine = asked(w, "Which loans are over $700,000?", over)
    assert mine["answer"] == (
        "Condition: Loan application: loan amount is above 700000. 0 of 8 ready documents match."
    )
    assert mine["citations"] == [] and mine["listing"]["ready_documents"] == READY
    theirs = asked(w, "Which loans are over $700,000?", over, "b-user")
    assert theirs["answer"].endswith("\n\n- b-loan.pdf: loan amount 777777.00")
    assert [c["document_id"] for c in theirs["citations"]] == [str(loans["b"])]
    assert theirs["listing"]["matched"] == 1
    assert "loan-" not in theirs["answer"].replace("b-loan.pdf", "")


def test_a_document_that_is_not_ready_and_an_earlier_attempts_value_are_never_used(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    """Five needs review (999,999). Six was processed again: 888,888 is its first attempt's
    value, and its content attempt says 50,000."""
    body = asked(
        w, "Which loans are over $800,000?", plan_reply([([AMOUNT], "above", "800000", "")])
    )
    assert body["answer"] == (
        "Condition: Loan application: loan amount is above 800000. 0 of 8 ready documents match."
    )
    low = asked(w, "Which loans are under $60,000?", plan_reply([([AMOUNT], "below", "60000", "")]))
    assert low["answer"].endswith("- loan-six.pdf: loan amount 50000.00")
    assert low["listing"]["matched"] == 1


def test_one_thing_in_two_forms_and_text_without_case_or_spacing(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        f"Which documents name {EMPLOYER} as the employer?",
        plan_reply([(EMPLOYERS, "equal", EMPLOYER, "")]),
    )
    assert body["answer"] == (
        "Condition: Loan application: employer name or Pay stub: employer name is "
        f'"{EMPLOYER}" (case and spacing ignored). 2 of 8 ready documents match.\n\n'
        "- loan-one.pdf: employer name EXAMPLE employer, inc.\n"
        f"- stub.pdf: employer name {EMPLOYER}"
    )
    assert body["listing"]["fields"] == [
        "Loan application: employer name",
        "Pay stub: employer name",
    ]


def test_the_signed_date_is_the_audit_trails_latest_signing_time_in_utc(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which documents were signed on 3 November 2026?",
        plan_reply([([SIGNED], "equal", "2026-11-03", "")]),
    )
    # Signed at 23:30 on 2 November at UTC-5, which is 3 November in UTC, and said so.
    assert body["answer"] == (
        f"Condition: {listing.SIGNED_LABEL} is 2026-11-03. "
        "1 of 8 ready documents matches.\n\n- loan-one.pdf: signed 2026-11-03 (UTC)"
    )
    # The row cites the audit trail's own page.
    assert [(c["file_name"], c["page"]) for c in body["citations"]] == [("loan-one.pdf", 4)]
    # Two has an audit trail and nobody's signing time: it has the form and no value.
    unsigned = asked(
        w, "Which documents are not signed?", plan_reply([([SIGNED], "has_no_value", "", "")])
    )
    assert unsigned["answer"].endswith("\n\n- loan-two.pdf")


def test_a_sort_alone_gives_the_first_of_the_order_with_every_tie(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which application has the longest term?",
        plan_reply([], sort=[TERM], direction="descending", rows="first"),
    )
    assert body["answer"] == (
        "No condition. Sorted by Loan application: loan term months, largest first. "
        "Only the first of that order is listed, with the documents that share it, 50 at most. "
        "Of 3 ready documents that have a value, 2 share the first place.\n\n"
        "- loan-one.pdf: loan term months 360\n- loan-three.pdf: loan term months 360"
    )
    assert body["listing"]["shown"] == 2 and body["listing"]["matched"] == 3


def test_the_first_places_count_is_kept_with_the_answer_and_logged_as_a_number(
    w: World, loans: dict[str, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    """How many share the first place is its own number (owner, 2026-12-23): `shown` and
    `list_rows` are the rows, which stop at the limit."""
    caplog.set_level(logging.INFO, logger="assay_api.routes.chat")
    body = asked(
        w,
        "Which application has the longest term?",
        plan_reply([], sort=[TERM], direction="descending", rows="first"),
    )
    counts = stored_log(w, body["id"])["listing"]["counts"]
    assert (counts["first_shared"], counts["shown"]) == (2, 2)
    said = [r for r in caplog.records if r.getMessage() == "question answered"][-1].__dict__
    assert (said["list_first_shared"], said["list_rows"]) == (2, 2)
    # A list that is not "the first of an order" has no such count.
    over = plan_reply([([AMOUNT], "above", "300000", "")])
    other = asked(w, "Which loans are over 300000?", over)
    assert "first_shared" not in stored_log(w, other["id"])["listing"]["counts"]
    said = [r for r in caplog.records if r.getMessage() == "question answered"][-1].__dict__
    assert said["list_first_shared"] is None


def test_a_plan_code_will_not_run_is_asked_once_more_without_the_list_tool(
    w: World, loans: dict[str, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    replies = [plan_reply([(["F999"], "above", "1", "")])]
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: replies.pop() if replies else tool_reply("From the passages.", [])
    before = len(w.bedrock.sent)
    with caplog.at_level(logging.INFO):
        body = ask(w, conversation(w), "Which loans are over $1?").json()
    first, second = w.bedrock.sent[before:]
    assert len(first["toolConfig"]["tools"]) == 2 and first["system"] == [
        {"text": query.SYSTEM_LISTING}
    ]
    # The second request is the one of before the list path: one tool, no field list.
    assert [t["toolSpec"]["name"] for t in second["toolConfig"]["tools"]] == ["answer_question"]
    assert second["system"] == [{"text": query.SYSTEM}]
    assert "The lender's fields in use" not in second["messages"][0]["content"][0]["text"]
    assert body["answer"] == "From the passages." and body["listing"] is None
    [line] = [r for r in caplog.records if r.getMessage() == "question answered"]
    assert (line.__dict__["listed"], line.__dict__["plan_refused"]) == (False, "unknown_field")
    # Both calls are in the question's one usage row.
    usage = w.db.rows(
        "SELECT job, input_tokens, output_tokens FROM assay.ai_usage WHERE chat_audit_id = %s "
        "ORDER BY job",
        body["id"],
    )
    assert usage == [("embed", 12, 0), ("query", 3000, 400)]


def test_the_plan_and_the_rows_are_kept_with_the_answer_and_in_no_row_or_log_line(
    w: World, loans: dict[str, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    reply = plan_reply([(EMPLOYERS, "equal", EMPLOYER, "")])
    with caplog.at_level(logging.INFO):
        body = asked(w, f"Which documents name {EMPLOYER} as the employer?", reply)
    stored = stored_log(w, body["id"])
    assert stored["listing"]["plan"] == {
        "conditions": [
            {
                "fields": ["Loan application: employer name", "Pay stub: employer name"],
                "comparison": "equal",
                "value": EMPLOYER,
                "value_to": "",
            }
        ],
        "sort": None,
        "first": False,
    }
    assert stored["listing"]["counts"] == {
        "ready": READY,
        "matched": 2,
        # The two general forms, and the four loan applications that name no employer.
        "no_field": 6,
        "not_compared": 0,
        "not_covered": 2,
        "shown": 2,
    }
    assert [r["document_id"] for r in stored["listing"]["rows"]] == [
        str(loans["one"]),
        str(loans["stub"]),
    ]
    assert stored["listing"]["rows"][1]["values"] == [
        {"field": "employer name", "value": EMPLOYER, "page": 2}
    ]
    # The log line: codes and numbers.
    [line] = [r for r in caplog.records if r.getMessage() == "question answered"]
    said = line.__dict__
    assert (said["listed"], said["plan_refused"], said["labels_replaced"]) == (True, None, 0)
    assert (said["plan_comparisons"], said["plan_kinds"]) == (["equal"], ["text"])
    assert said["plan_fields"] == sorted(EMPLOYERS)
    assert (said["list_matched"], said["list_no_field"], said["list_rows"]) == (2, 6, 2)
    # Nothing of the plan's value, a row's value or a file name is in a log line or a row.
    dump = json.dumps(w.db.rows("SELECT * FROM assay.chat_audit"), default=str)
    dump += json.dumps(
        w.db.rows("SELECT * FROM assay.ai_usage WHERE chat_audit_id IS NOT NULL"), default=str
    )
    for word in ("Example Employer", "EXAMPLE", "stub.pdf", "loan-one.pdf", "By employer"):
        assert word not in dump
        assert not any(word in repr(r.__dict__) for r in caplog.records)


def test_the_conversation_reads_a_list_answer_back_as_it_was_given(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: plan_reply(OVER)
    cid = conversation(w)
    body = ask(w, cid, "Which loans are over $300,000?").json()
    [read] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    for key in ("answer", "answered", "citations", "listing", "drew_on"):
        assert read[key] == body[key]


def test_the_next_question_is_shown_the_list_by_labels_and_carries_its_documents(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: plan_reply(OVER)
    cid = conversation(w)
    first = ask(w, cid, "Which loans are over $300,000?").json()
    stored = stored_log(w, first["id"])
    # Kept beside the answer as shown: the same answer with labels, no name and no value.
    assert stored["answer_as_given"] == (
        "Condition: Loan application: loan amount is above 300000. "
        "2 of 8 ready documents match. The documents listed: D1, D2."
    )
    assert stored["labels"] == {"D1": str(loans["two"]), "D2": str(loans["three"])}
    w.bedrock.reply = lambda a: tool_reply("The second of them.", [])
    ask(w, cid, "Which of those has the longer term?")
    sent = w.bedrock.sent[-1]["messages"][0]["content"][0]["text"]
    # The listed documents are carried into the next question's data and stand first, so
    # the earlier answer's labels are today's labels of the same two documents.
    assert (
        "Answer: Condition: Loan application: loan amount is above 300000. "
        "2 of 8 ready documents match. The documents listed: D1, D2.\n"
    ) in sent
    blocks = {b.split("\n", 1)[0]: b for b in sent.split("\n\n") if b.startswith("Document D")}
    assert "  Value (page 2): loan amount: 350000.00" in blocks["Document D1"]
    assert "  Value (page 2): co applicant name: Bo Testperson" in blocks["Document D1"]
    assert "  Value (page 2): loan amount: 400000.00" in blocks["Document D2"]
    assert "loan-two.pdf" not in sent and "loan-three.pdf" not in sent


# --- The documents with no audit trail, and what a row may show (owner, 2026-12-22) --------------


def test_a_list_by_the_signed_date_says_how_many_documents_have_no_audit_trail(
    w: World, loans: dict[str, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="assay_api.routes.chat")
    body = asked(
        w,
        "Which documents were signed on 3 November 2026?",
        plan_reply([([SIGNED], "equal", "2026-11-03", "")]),
    )
    # One was signed that day. Two has an audit trail and nobody's signing time, and the
    # module's note was signed on another day: neither matches. The other five ready
    # documents have no audit trail.
    assert body["listing"] == {
        "fields": [listing.SIGNED_LABEL],
        "ready_documents": READY,
        "matched": 1,
        "no_field": 5,
        "not_compared": 0,
        "not_covered": 2,
        "shown": 1,
        "no_audit_trail": 5,
        "not_matched": 2,
        "conditions": [f"{listing.SIGNED_LABEL} is 2026-11-03"],
        "sorted_by": None,
        "first_only": False,
    }
    assert stored_log(w, body["id"])["listing"]["counts"]["no_audit_trail"] == 5
    said = next(r for r in caplog.records if r.getMessage() == "question answered")
    assert said.__dict__["list_no_audit_trail"] == 5
    # Read back, the answer says the same.
    cid = conversation(w)
    w.bedrock.reply = lambda a: plan_reply([([SIGNED], "has_no_value", "", "")])
    unsigned = ask(w, cid, "Which documents are not signed?").json()
    assert (unsigned["listing"]["matched"], unsigned["listing"]["no_audit_trail"]) == (1, 5)
    [read] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert read["listing"] == unsigned["listing"]


def test_a_list_that_does_not_name_the_signed_date_has_no_such_count(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(w, "Which loans are over $300,000?", plan_reply(OVER))
    assert "no_audit_trail" not in body["listing"]
    assert "no_audit_trail" not in stored_log(w, body["id"])["listing"]["counts"]


def test_with_another_field_the_two_counts_are_told_apart(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which loans over $300,000 are signed?",
        plan_reply([*OVER, ([SIGNED], "has_value", "", "")]),
    )
    # Three is over the amount and four's amount cannot be compared: each lacks the audit
    # trail alone. The pay stub and the two general forms lack the amount too. One and six
    # are under the amount; two has an audit trail and nobody's signing time.
    counts = body["listing"]
    assert (counts["matched"], counts["no_field"], counts["no_audit_trail"]) == (0, 5, 2)


@pytest.mark.parametrize("sub", ["a-user", "a-admin"])
def test_a_list_row_shows_no_value_the_same_user_cannot_read_in_the_documents_own_pane(
    w: World, loans: dict[str, uuid.UUID], sub: str
) -> None:
    """The owner's condition on a list answer (2026-12-22). Every value a row shows is a
    value the same user reads in that document's own pane: a stored field's value as the
    pane has it, or the day in UTC of a signing time the pane shows."""
    plans = [
        plan_reply([([AMOUNT], "at_least", "1", "")], sort=[TERM], direction="descending"),
        plan_reply([(EMPLOYERS, "has_value", "", "")]),
        plan_reply([([CO], "has_value", "", "")]),
        plan_reply([([SIGNED], "has_value", "", "")]),
    ]
    shown = 0
    for reply in plans:
        body = asked(w, "A made-up list question.", reply, sub)
        for row in stored_log(w, body["id"])["listing"]["rows"]:
            pane = w.req("GET", f"/api/documents/{row['document_id']}", sub)
            assert pane.status_code == 200, pane.text
            detail = pane.json()
            readable = {" ".join(str(f["value"]).split()) for f in detail["fields"]}
            for s in detail["signers"]:
                if s["signed_at"] is not None:
                    at = dt.datetime.fromisoformat(s["signed_at"]).astimezone(dt.UTC)
                    readable.add(f"{at.date().isoformat()} (UTC)")
            for value in row["values"]:
                assert value["value"] in readable, (row["document_id"], value["field"])
                shown += 1
    assert shown >= 8


# --- What ran, and numbers that add up (owner, 2026-12-22) ---------------------------------------


def test_the_answer_says_what_ran_in_the_codes_words_and_no_sentence_of_a_model(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    """Seen on 2026-12-22: a sentence that read "signed in November (any year)" above a list
    for one November. The sentence is the model's and is still shown; the answer's own
    numbers come with every condition that ran, in the code's words."""
    body = asked(
        w,
        "Which documents were signed in November?",
        plan_reply(
            [([SIGNED], "between", "2026-11-01", "2026-11-30")],
            sort=[SIGNED],
            direction="descending",
        ),
    )
    assert body["answer"].startswith(
        f"Condition: {listing.SIGNED_LABEL} is from 2026-11-01 to 2026-11-30, both days "
        f"included. Sorted by {listing.SIGNED_LABEL}, latest first. "
        "2 of 8 ready documents match.\n\n"
    )
    said = body["listing"]
    assert said["conditions"] == [
        f"{listing.SIGNED_LABEL} is from 2026-11-01 to 2026-11-30, both days included"
    ]
    assert said["sorted_by"] == f"{listing.SIGNED_LABEL}, latest first"
    assert said["first_only"] is False
    assert "any year" not in json.dumps(said)


@pytest.mark.parametrize(
    "reply",
    [
        plan_reply(OVER),
        plan_reply([([SIGNED], "has_value", "", "")]),
        plan_reply([([SIGNED], "has_no_value", "", "")]),
        plan_reply([([CO], "has_no_value", "", "")]),
        plan_reply([(EMPLOYERS, "equal", EMPLOYER, "")]),
        plan_reply([*OVER, ([SIGNED], "has_value", "", "")]),
        plan_reply([], sort=[TERM], direction="descending", rows="first"),
        plan_reply([], sort=[SIGNED], direction="ascending"),
    ],
)
def test_the_numbers_of_a_list_answer_add_up_to_the_ready_documents(
    w: World, loans: dict[str, uuid.UUID], reply: Mapping[str, Any]
) -> None:
    counts = asked(w, "A made-up list question.", reply)["listing"]
    assert counts["ready_documents"] == READY
    assert (
        counts["matched"] + counts["not_matched"] + counts["no_field"] + counts["not_compared"]
    ) == READY
    assert counts["not_matched"] >= 0 and counts["conditions"] is not None


def test_a_sort_alone_is_said_as_no_condition_an_order_and_its_first(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which application has the longest term?",
        plan_reply([], sort=[TERM], direction="descending", rows="first"),
    )
    said = body["listing"]
    assert (said["conditions"], said["first_only"]) == ([], True)
    assert said["sorted_by"] == "Loan application: loan term months, largest first"
    # Read back, the answer says the same: the words are made from the plan kept with it.
    cid = conversation(w)
    w.bedrock.reply = lambda a: plan_reply([(EMPLOYERS, "equal", EMPLOYER, "")])
    asked_again = ask(w, cid, "Which documents name the employer?").json()
    [read] = w.req("GET", f"/api/chat/conversations/{cid}/messages").json()
    assert read["listing"] == asked_again["listing"]
    assert read["listing"]["conditions"] == [
        "Loan application: employer name or Pay stub: employer name is "
        f'"{EMPLOYER}" (case and spacing ignored)'
    ]


def test_a_stored_answer_whose_plan_cannot_be_read_says_no_condition_and_keeps_its_numbers() -> (
    None
):
    from assay_api.routes.chat import _listing

    counts = {
        "ready": 9,
        "matched": 2,
        "no_field": 5,
        "not_compared": 1,
        "not_covered": 3,
        "shown": 2,
    }
    out = _listing(
        {"fields": ["Loan application: loan amount"], "counts": counts, "plan": {"x": 1}}
    )
    assert out is not None and out.conditions is None and out.sorted_by is None
    assert (out.not_matched, out.first_only) == (1, False)
    # Numbers that do not add up never give a negative count.
    broken = _listing({"fields": [], "counts": counts | {"matched": 9}, "plan": None})
    assert broken is not None and broken.not_matched == 0


# --- Today's date, and no sentence of a model's (owner, 2026-12-22) ------------------------------


def test_the_data_states_todays_date_where_the_list_tool_is_offered_and_only_there(
    w: World, loans: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(query, "today", lambda: dt.date(2031, 2, 3))
    replies = [plan_reply([(["F999"], "above", "1", "")])]
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: replies.pop() if replies else tool_reply("From the passages.", [])
    before = len(w.bedrock.sent)
    ask(w, conversation(w), "Which loans were signed last month?")
    first, second = (s["messages"][0]["content"][0]["text"] for s in w.bedrock.sent[before:])
    # First in the data, before the field list; a date and fixed words.
    assert first.split("\n", 1)[1].startswith(
        "Today's date, in UTC: 2031-02-03\n\nThe lender's fields in use"
    )
    assert first.count("Today's date") == 1
    # The request without the list tool is the one of before the list path.
    assert "Today's date" not in second
    # The instructions never hold the date: it is data.
    for sent in w.bedrock.sent[before:]:
        assert "2031" not in sent["system"][0]["text"]


def test_a_plan_that_still_carries_a_sentence_is_no_plan_and_no_word_of_it_is_shown(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    with_sentence = plan_reply(OVER)
    plan_input = with_sentence["output"]["message"]["content"][0]["toolUse"]["input"]
    plan_input["lead"] = "The 14 largest loans on file."
    replies = [with_sentence]
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: replies.pop() if replies else plan_reply(OVER)
    body = ask(w, conversation(w), "Which loans are over $300,000?").json()
    # Asked once more; the answer is the code's words and the code's count.
    assert body["answer"].startswith(
        "Condition: Loan application: loan amount is above 300000. 2 of 8 ready documents match."
    )
    assert "largest" not in body["answer"] and "14" not in body["answer"]
    stored = stored_log(w, body["id"])
    assert "largest loans" not in json.dumps(stored)
