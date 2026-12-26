"""The audit row of a list answer (owner, 2026-12-25; migration 0034).

What answered a question, a list answer's plan as codes with no value, its counts, the IDs
of the documents it listed (50 at most), and a refused plan's fixed code. Through the
routes and a real PostgreSQL 17, as the tenant's own role, and as each other role.

Every name, number and date here is made up."""

# ruff: noqa: F811  (the shared fixtures are imported and then named as arguments)
from __future__ import annotations

import importlib.util
import json
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_api import listing
from assay_db import models
from assay_db.roles import APP_TENANT, APP_WORKER, MIGRATOR
from assay_schemas import extraction, listaudit
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_api_chat import (  # noqa: F401
    NOTE_TEXT,
    World,
    ask,
    conversation,
    hit,
    tool_reply,
    w,
)
from tests.unit.test_api_chat_listing import (  # noqa: F401
    AMOUNT,
    EMPLOYER,
    EMPLOYERS,
    READY,
    SIGNED,
    TERM,
    asked,
    loans,
    plan_reply,
)
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

COLUMNS = ("answered_by", "list_plan", "list_counts", "listed_doc_ids", "plan_refused")
REVISION = (
    Path(__file__).resolve().parents[2]
    / "db/assay_db/migrations/versions/0034_list_answer_audit.py"
)
ROW = (
    "SELECT answered_by, list_plan, list_counts, listed_doc_ids, plan_refused "
    "FROM assay.chat_audit WHERE id = %s"
)


def revision() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0034", REVISION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- The lists and the classes ------------------------------------------------------------------


def test_the_fixed_lists_are_one_list_wherever_they_are_written() -> None:
    frozen = revision()
    assert listaudit.COMPARISONS == listing.COMPARISONS
    assert listaudit.REFUSALS == listing.REFUSALS == models.PLAN_REFUSALS == frozen.REFUSALS
    assert listaudit.ANSWERED_BY == models.ANSWERED_BY == frozen.ANSWERED_BY
    assert listaudit.MAX_LISTED == listing.MAX_ROWS == models.MAX_LISTED_DOCS == frozen.MAX_LISTED
    assert listaudit.MAX_CONDITIONS == listing.MAX_CONDITIONS
    assert listaudit.COVERED_FORMS == listing.COVERED_FORMS
    assert frozen.COLUMNS == COLUMNS


def test_a_field_is_named_by_its_forms_type_and_its_own_name_never_its_place_or_label() -> None:
    codes = {listaudit.field_code(f.form, f.name) for f in listing.FIELDS}
    assert codes == listaudit.FIELD_CODES and len(codes) == len(listing.FIELDS) == 34
    assert listaudit.SIGNED_DATE == "audit_trail.signed_date" and listaudit.SIGNED_DATE in codes
    assert "loan_application.loan_amount" in codes and "paystub.net_pay" in codes
    # No masked field has a code, and no general form's.
    for form in listaudit.COVERED_FORMS:
        for name in extraction.FORMS[form].sensitive:
            assert f"{form}.{name}" not in codes
    assert not any(code.startswith(extraction.GENERAL_FORM) for code in codes)
    for f in listing.FIELDS:
        assert f.id not in codes and f.label not in codes


PLAN = {
    "conditions": [
        {"fields": ["loan_application.loan_amount"], "comparison": "above", "kind": "amount"}
    ],
    "sort": {"fields": ["loan_application.loan_term_months"], "direction": "descending"},
    "first": True,
}
COUNTS = {
    "ready": 8,
    "matched": 2,
    "not_matched": 2,
    "no_field": 3,
    "not_compared": 1,
    "not_covered": 2,
    "rows": 2,
}


@pytest.mark.parametrize(
    "change",
    [
        {"value": "300000"},
        {"conditions": [PLAN["conditions"][0] | {"value": "300000"}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"value_to": "2026-11-30"}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"fields": ["F12"]}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"fields": ["Loan application: loan amount"]}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"fields": ["loan_application.applicant_ssn"]}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"fields": ["general_form.amount"]}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"fields": []}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"comparison": "contains"}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0] | {"kind": "name"}]},  # type: ignore[index]
        {"conditions": [PLAN["conditions"][0]] * 4},  # type: ignore[index]
        {"sort": {"fields": ["loan_application.loan_amount"], "direction": "largest first"}},
        {"sort": {"fields": ["loan_application.loan_amount"]}},
        {"first": "yes"},
        {"first": 1},
        {"lead": "The loans over three hundred thousand."},
    ],
)
def test_a_plans_record_holds_codes_and_no_value_text_or_unknown_key(
    change: dict[str, Any],
) -> None:
    assert listaudit.recorded(listaudit.PlanRecord, PLAN) == PLAN
    assert listaudit.recorded(listaudit.PlanRecord, PLAN | change) is None


@pytest.mark.parametrize(
    "change",
    [
        {"matched": "2"},
        {"matched": -1},
        {"matched": 2.0},
        {"rows": 51},
        {"note": "two matched"},
        {"first_shared": "many"},
    ],
)
def test_a_counts_record_holds_whole_numbers_and_nothing_else(change: dict[str, Any]) -> None:
    whole = COUNTS | {"first_shared": None, "no_audit_trail": None}
    assert listaudit.recorded(listaudit.CountsRecord, COUNTS) == whole
    assert listaudit.recorded(listaudit.CountsRecord, COUNTS | change) is None
    for key in COUNTS:
        missing = {k: v for k, v in COUNTS.items() if k != key}
        assert listaudit.recorded(listaudit.CountsRecord, missing) is None


def leaves(node: Any) -> list[Any]:
    if isinstance(node, dict):
        return [x for v in node.values() for x in leaves(v)]
    return [x for v in node for x in leaves(v)] if isinstance(node, list) else [node]


def row(w: World, statement: str, *values: Any) -> tuple[Any, ...]:
    found = w.db.row(statement, *values)
    assert found is not None
    return tuple(found)


# --- The row a question leaves ---------------------------------------------------------------


def test_a_list_answers_row_holds_the_plan_as_codes_its_counts_and_its_documents(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w, "Which loans are over $300,000?", plan_reply([([AMOUNT], "above", "300000", "")])
    )
    answered_by, plan, counts, listed, refused = row(w, ROW, body["id"])
    assert (answered_by, refused) == ("list", None)
    assert plan == {
        "conditions": [
            {"fields": ["loan_application.loan_amount"], "comparison": "above", "kind": "amount"}
        ],
        "sort": None,
        "first": False,
    }
    # The answer's own numbers, which add up to the ready documents.
    assert counts == {
        "ready": READY,
        "matched": 2,
        "not_matched": 2,
        "no_field": 3,
        "not_compared": 1,
        "not_covered": 2,
        "rows": 2,
        "first_shared": None,
        "no_audit_trail": None,
    }
    assert counts["ready"] == sum(
        counts[k] for k in ("matched", "not_matched", "no_field", "not_compared")
    )
    # The documents it listed, in the answer's order: IDs, as the answer's own links have.
    assert listed == [loans["two"], loans["three"]]
    assert [str(d) for d in listed] == [c["document_id"] for c in body["citations"]]


def test_no_value_of_a_plan_is_in_the_row_whatever_the_plan_compares(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    """Distinctive values planted in the plan: a text, two dates and an amount."""
    for conditions, planted in (
        ([(EMPLOYERS, "equal", EMPLOYER, "")], (EMPLOYER, "Example Employer")),
        ([([SIGNED], "between", "2026-11-01", "2026-11-30")], ("2026-11-01", "2026-11-30")),
        ([([AMOUNT], "between", "123456.78", "876543.21")], ("123456", "876543")),
    ):
        body = asked(w, "A list question.", plan_reply(conditions))
        answered_by, plan, counts, listed, _ = row(w, ROW, body["id"])
        assert answered_by == "list"
        written = json.dumps([plan, counts]) + " ".join(str(d) for d in listed)
        for value in planted:
            assert value not in written
        # Every leaf is a number, a true or false, nothing, or one of the fixed codes.
        fixed = {
            *listaudit.FIELD_CODES,
            *listaudit.COMPARISONS,
            "text",
            "date",
            "amount",
            "integer",
            "code",
            "percent",
            "ascending",
            "descending",
        }
        for leaf in leaves([plan, counts]):
            assert leaf is None or isinstance(leaf, (bool, int)) or leaf in fixed, leaf
        # A field is its fixed code: no label and no place in the list.
        for f in listing.FIELDS:
            assert f.label not in written
    two_forms = row(
        w,
        "SELECT list_plan FROM assay.chat_audit WHERE list_plan @> %s::jsonb LIMIT 1",
        json.dumps({"conditions": [{"comparison": "equal", "kind": "text"}]}),
    )[0]
    assert two_forms["conditions"][0]["fields"] == [
        "loan_application.employer_name",
        "paystub.employer_name",
    ]


def test_the_first_of_an_order_and_the_signed_date_keep_their_own_counts(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    body = asked(
        w,
        "Which application has the longest term?",
        plan_reply([], sort=[TERM], direction="descending", rows="first"),
    )
    _, plan, counts, listed, _ = row(w, ROW, body["id"])
    assert plan == {
        "conditions": [],
        "sort": {"fields": ["loan_application.loan_term_months"], "direction": "descending"},
        "first": True,
    }
    assert (counts["first_shared"], counts["rows"], counts["matched"]) == (2, 2, 3)
    assert listed == [loans["one"], loans["three"]]
    signed = asked(w, "Signed on 3 November?", plan_reply([([SIGNED], "equal", "2026-11-03", "")]))
    _, plan, counts, _, _ = row(w, ROW, signed["id"])
    assert plan["conditions"][0]["fields"] == ["audit_trail.signed_date"]
    assert isinstance(counts["no_audit_trail"], int) and counts["first_shared"] is None


def test_an_ordinary_answers_row_says_passages_and_holds_no_plan(w: World) -> None:
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: tool_reply("From the passages.", [])
    body = ask(w, conversation(w), "What does the note say?").json()
    assert w.db.row(ROW, body["id"]) == ("passages", None, None, None, None)
    # The documents of the search's passages stay where they were.
    assert w.db.row("SELECT retrieved_doc_ids FROM assay.chat_audit WHERE id = %s", body["id"]) == (
        [w.docs["note"]],
    )


def test_a_refused_plans_row_holds_its_code_and_the_answer_is_passages(
    w: World, loans: dict[str, uuid.UUID]
) -> None:
    replies = [plan_reply([(["F999"], "above", "1", "")])]
    w.index.hits = [hit(w.docs["note"], 0, 1, NOTE_TEXT)]
    w.bedrock.reply = lambda a: replies.pop() if replies else tool_reply("From the passages.", [])
    body = ask(w, conversation(w), "Which loans are over $1?").json()
    assert w.db.row(ROW, body["id"]) == ("passages", None, None, None, "unknown_field")


def test_no_route_returns_any_of_it(w: World, loans: dict[str, uuid.UUID]) -> None:
    body = asked(
        w, "Which loans are over $300,000?", plan_reply([([AMOUNT], "above", "300000", "")])
    )
    conversation_id = row(
        w, "SELECT conversation_id FROM assay.chat_audit WHERE id = %s", body["id"]
    )[0]
    read = w.req("GET", f"/api/chat/conversations/{conversation_id}/messages", "a-user").text
    for column in (
        "answered_by",
        "list_plan",
        "list_counts",
        "listed_doc_ids",
        "loan_application.",
    ):
        assert column not in json.dumps(body) and column not in read


# --- The database's own checks ---------------------------------------------------------------

QUESTION = (
    "INSERT INTO assay.chat_audit (id, tenant_id, conversation_id, user_id, answered_by, "
    "list_plan, list_counts, listed_doc_ids, plan_refused) "
    "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::uuid[], %s)"
)


def _conversation(conn: psycopg.Connection, db: TestDb) -> uuid.UUID:
    conversation_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO assay.chat_conversations (id, tenant_id, user_id) VALUES (%s, %s, %s)",
        (conversation_id, db.seed.tenant_a, db.seed.user_a),
    )
    return conversation_id


GOOD_PLAN, GOOD_COUNTS = json.dumps(PLAN), json.dumps(COUNTS)


@pytest.mark.parametrize(
    "values",
    [
        ("list", GOOD_PLAN, GOOD_COUNTS, [], None),
        ("passages", None, None, None, None),
        ("passages", None, None, None, "unknown_field"),
        (None, None, None, None, None),
    ],
)
def test_the_rows_the_route_writes_are_accepted(db: TestDb, values: tuple[Any, ...]) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conversation_id = _conversation(conn, db)
        conn.execute(QUESTION, (uuid.uuid4(), s.tenant_a, conversation_id, s.user_a, *values))


@pytest.mark.parametrize(
    "values",
    [
        ("code", None, None, None, None),
        # The three of a list are there together, for a list and for nothing else.
        ("list", None, None, None, None),
        ("list", GOOD_PLAN, None, [], None),
        ("list", GOOD_PLAN, GOOD_COUNTS, None, None),
        ("passages", GOOD_PLAN, GOOD_COUNTS, [], None),
        (None, GOOD_PLAN, GOOD_COUNTS, [], None),
        ("list", '"a sentence"', GOOD_COUNTS, [], None),
        ("list", GOOD_PLAN, "[1, 2]", [], None),
        ("list", GOOD_PLAN, GOOD_COUNTS, [uuid.uuid4() for _ in range(51)], None),
        # A refused plan's code is one of the ten, and its answer is from the passages.
        ("passages", None, None, None, "the model was wrong"),
        ("list", GOOD_PLAN, GOOD_COUNTS, [], "unknown_field"),
        (None, None, None, None, "unknown_field"),
    ],
)
def test_the_database_refuses_any_other_shape(db: TestDb, values: tuple[Any, ...]) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conversation_id = _conversation(conn, db)
        with pytest.raises(errors.CheckViolation):
            conn.execute(QUESTION, (uuid.uuid4(), s.tenant_a, conversation_id, s.user_a, *values))


def test_fifty_listed_documents_fit(db: TestDb) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conversation_id = _conversation(conn, db)
        fifty = [uuid.uuid4() for _ in range(50)]
        start = (uuid.uuid4(), s.tenant_a, conversation_id, s.user_a)
        conn.execute(QUESTION, (*start, "list", GOOD_PLAN, GOOD_COUNTS, fifty, None))


def test_no_master_role_lookup_role_worker_or_view_has_any_of_the_five(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        assert (
            conn.execute(
                "SELECT table_schema, table_name, column_name FROM information_schema.columns "
                "WHERE column_name = ANY(%s) AND table_schema <> 'assay'",
                (list(COLUMNS),),
            ).fetchall()
            == []
        )
        assert (
            conn.execute(
                "SELECT view_name, column_name FROM information_schema.view_column_usage "
                "WHERE table_schema = 'assay' AND table_name = 'chat_audit' "
                "AND column_name = ANY(%s)",
                (list(COLUMNS),),
            ).fetchall()
            == []
        )
        holders = {
            row[0]
            for row in conn.execute(
                "SELECT grantee FROM information_schema.column_privileges WHERE table_schema = "
                "'assay' AND table_name = 'chat_audit' AND column_name = ANY(%s)",
                (list(COLUMNS),),
            )
        }
    assert holders - {"postgres", MIGRATOR} == {APP_TENANT}
    for role in (
        "platform_reader",
        "platform_writer",
        "platform_view_owner",
        "pipeline_lookup",
        "audit_writer",
        "tss",
        APP_WORKER,
    ):
        for column in COLUMNS:
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT {column} FROM assay.chat_audit")


def test_migration_0034_gains_five_columns_and_three_checks_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0033")
        before = state(name)
        _migrate(name, "0034")
        after = state(name)

        new = set(after["shape"]) - set(before["shape"])
        assert new == {("chat_audit", column, "YES", None) for column in COLUMNS}
        assert set(before["shape"]) <= set(after["shape"])
        assert {row[0] for row in set(after["constraints"]) - set(before["constraints"])} == {
            "ck_chat_audit_answered_by",
            "ck_chat_audit_list_answer",
            "ck_chat_audit_plan_refused",
        }
        assert set(before["constraints"]) <= set(after["constraints"])
        # A column of a table whose grant is table-level shows for its holders, and for
        # nobody else. No grant on a table, no policy, no function, no view.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row[1:3] for row in gained} == {("chat_audit", column) for column in COLUMNS}
        assert {row[0] for row in gained} <= {row[0] for row in before["tables"]} | {"postgres"}
        for key in before:
            if key not in ("shape", "columns", "constraints"):
                assert after[key] == before[key], key

        _migrate(name, "0033", down=True)
        assert state(name) == before
        _migrate(name, "0034")
        assert state(name) == after
    finally:
        _drop_database(name)
