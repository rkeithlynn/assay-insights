"""The narrow list path's own code (owner, 2026-12-22): the fields a plan may name, what
makes a plan one code will run, and running it. No database and no model here: the route's
tests have those. Every value is made up."""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import re
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from assay_api import listing, query
from assay_api.listing import Facts, Found, PlanIn, PlanRefused
from assay_schemas import extraction

BY_LABEL = {f.label: f for f in listing.FIELDS}
AMOUNT = BY_LABEL["Loan application: loan amount"]
TERM = BY_LABEL["Loan application: loan term months"]
DATED = BY_LABEL["Loan application: application date"]
CO = BY_LABEL["Loan application: co applicant name"]
EMPLOYER_A = BY_LABEL["Loan application: employer name"]
EMPLOYER_P = BY_LABEL["Pay stub: employer name"]
SIGNED = BY_LABEL[listing.SIGNED_LABEL]


def given(
    conditions: list[tuple[list[str], str, str, str]] | None = None,
    sort: list[str] | None = None,
    direction: str = "none",
    rows: str = "all",
) -> PlanIn:
    return PlanIn.model_validate(
        {
            "conditions": [
                {"fields": f, "comparison": c, "value": v, "value_to": to}
                for f, c, v, to in conditions or []
            ],
            "sort_fields": sort or [],
            "sort_direction": direction,
            "rows": rows,
        }
    )


# --- The fields ---------------------------------------------------------------------------------


def test_the_fields_are_the_built_in_forms_own_without_a_masked_one_and_the_signed_date() -> None:
    expected = [
        (form, name, kind)
        for form in ("loan_application", "paystub", "id_document")
        for name, kind in extraction.FORMS[form].kinds.items()
        if name not in extraction.FORMS[form].sensitive
    ]
    assert [(f.form, f.name, f.kind) for f in listing.FIELDS[:-1]] == expected
    assert listing.FIELDS[-1] == listing.SearchField(
        f"F{len(expected) + 1}", "audit_trail", "", "date", listing.SIGNED_LABEL
    )
    assert [f.id for f in listing.FIELDS] == [f"F{n}" for n in range(1, len(expected) + 2)]
    # No general form's field, and no field any form masks.
    assert "general_form" not in {f.form for f in listing.FIELDS}
    masked = {name for spec in extraction.FORMS.values() for name in spec.sensitive}
    assert not masked & {f.name for f in listing.FIELDS}
    assert len({f.label for f in listing.FIELDS}) == len(listing.FIELDS)


def test_the_field_list_in_the_data_is_the_platforms_words_and_numbers() -> None:
    counts = {f.id: n for n, f in enumerate(listing.FIELDS)}
    block = listing.field_block(counts)
    lines = block.rstrip("\n").split("\n")
    assert lines[0] == "The lender's fields in use (ID | kind | name | documents):"
    assert lines[1:] == [
        f"  {f.id} | {f.kind} | {f.label} | {n} documents" for n, f in enumerate(listing.FIELDS)
    ]
    assert block.endswith("\n\n")
    # A field nothing was counted for says 0, and is still listed.
    assert f"  F1 | {listing.FIELDS[0].kind} | {listing.FIELDS[0].label} | 0 documents" in (
        listing.field_block({})
    )


def test_the_tools_schema_is_one_a_strict_tool_can_have() -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert sorted(node["required"]) == sorted(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(listing.PLAN_SCHEMA)
    comparison = listing.PLAN_SCHEMA["properties"]["conditions"]["items"]["properties"][
        "comparison"
    ]
    assert comparison["enum"] == list(listing.COMPARISONS)
    # The tool's own words say what "no value" is asked of (owner, 2026-12-22).
    assert comparison["description"] == (
        "has_no_value is asked only of the documents that have the field's form."
    )
    assert "show" not in listing.PLAN_SCHEMA["properties"]


# --- The instructions ---------------------------------------------------------------------------

MEASURED = (
    "A question that asks for a list, a count, a filter, or the largest, smallest, earliest or "
    "latest over the lender's documents is not answered from the passages. For such a question "
    "call the list_documents tool instead, once, with a plan; code then runs the plan over every "
    "document and writes the rows and the count itself. The data lists the fields that can be "
    "searched: each has an ID (F1, F2, ...), a kind, a name and the number of documents that "
    "have it. Only these fields can be searched. If nothing in the list means the thing the "
    "question asks about, do not use a field that means something else: call answer_question "
    "and answer from the data. Where two listed fields mean the same thing in different forms, "
    "give both IDs. A plan has up to three conditions; a question that only asks for the "
    "largest, smallest, earliest or latest has none and gives the field to sort by, a direction "
    "and rows first. Write a date as YYYY-MM-DD and a number plainly, without a currency sign, a "
    "percent sign or separators. Leave value empty for has_value and has_no_value, and value_to "
    "empty unless the comparison is between. For any other question call answer_question. Call "
    "exactly one tool, once. "
)
# What to do with a date the question does not give in full (owner, 2026-12-22; measured).
DATES = (
    "The data begins with today's date, in UTC. Work out every date the question means from "
    "it and write it in full. A day or a month given with no year is the most recent one that "
    "is not in the future. Last month is the calendar month before today's. This year runs "
    "from 1 January of today's year to today. The past 30 days are the 30 days that end "
    "today, and any other such period is worked out the same way. "
)
ADDED = (
    "has_no_value is asked only of the documents that have the field's form, so add no other "
    "condition to say which form is meant. "
)


def test_the_list_rules_are_the_measured_words_and_the_one_sentence_the_owner_added() -> None:
    assert query.PLAN_RULES + query.ONE_TOOL == MEASURED
    assert query.NO_VALUE_RULE == ADDED
    assert query.DATE_RULES == DATES
    rules = query.PLAN_RULES + query.DATE_RULES + query.NO_VALUE_RULE + query.ONE_TOOL
    # No sentence is asked of the model any more (owner, 2026-12-22).
    assert "lead" not in rules and "sentence" not in rules
    # A question no field covers is not a list: the rules say so in so many words.
    assert "do not use a field that means something else: call answer_question" in rules
    for selection in (False, True):
        with_list = query.instructions(selection, True)
        assert with_list.count(rules) == 1
        # Take the rules out and the text is the one a request without the list tool has.
        assert with_list.replace(rules, "") == query.instructions(selection)
        assert with_list.endswith("Never guess, and never use knowledge from outside the data.")
        assert "  " not in with_list
    assert query.instructions(False, True) is query.SYSTEM_LISTING
    assert query.instructions(True, True) is query.SYSTEM_SELECTION_LISTING


def test_a_request_with_the_list_tool_has_two_tools_and_its_size_counts_both() -> None:
    import json

    for strict in (False, True):
        sent = query.request(
            profile_id="p", strict=strict, question="Q?", data="d", selection=True, listing=True
        )
        specs = [t["toolSpec"] for t in sent["toolConfig"]["tools"]]
        assert [s["name"] for s in specs] == ["answer_question", "list_documents"]
        assert [s.get("strict") for s in specs] == ([True, True] if strict else [None, None])
        assert sent["toolConfig"]["toolChoice"] == {"auto": {}}
        assert specs[1]["inputSchema"] == {"json": listing.PLAN_SCHEMA}
        size = (
            len(sent["system"][0]["text"].encode())
            + len(sent["messages"][0]["content"][0]["text"].encode())
            + sum(
                len(part.encode())
                for s in specs
                for part in (
                    s["name"],
                    s["description"],
                    json.dumps(s["inputSchema"]["json"], separators=(",", ":")),
                )
            )
        )
        assert query.request_bytes("Q?", "d", selection=True, listing=True) == size
    # Without it, the request is the one of before: one tool.
    plain = query.request(profile_id="p", strict=False, question="Q?", data="d")
    assert [t["toolSpec"]["name"] for t in plain["toolConfig"]["tools"]] == ["answer_question"]


def reply(name: str, tool_input: Any, stop: str = "tool_use") -> dict[str, Any]:
    return {
        "stopReason": stop,
        "usage": {"inputTokens": 10, "outputTokens": 5},
        "output": {"message": {"content": [{"toolUse": {"name": name, "input": tool_input}}]}},
    }


def test_a_reply_is_an_answer_or_a_plan_and_a_plan_counts_only_where_it_was_offered() -> None:
    plan = given([([AMOUNT.id], "above", "300000", "")]).model_dump()
    got = query.parse_reply(reply("list_documents", plan), listing=True)
    assert got.answer is None and got.plan is not None
    assert got.plan.conditions[0].fields == [AMOUNT.id]
    # Not offered: no answer at all.
    assert query.parse_reply(reply("list_documents", plan)).plan is None
    # An extra key, a missing key, a wrong type: no plan. A sentence of the model's is an
    # extra key now: a plan that still carries one is no plan (owner, 2026-12-22).
    for bad in (
        plan | {"sql": "x"},
        plan | {"lead": "Large loans."},
        {k: v for k, v in plan.items() if k != "rows"},
        "a string",
    ):
        assert query.parse_reply(reply("list_documents", bad), listing=True).plan is None
    # Two calls in one reply are no answer and no plan.
    two = reply("list_documents", plan)
    two["output"]["message"]["content"] *= 2
    both = query.parse_reply(two, listing=True)
    assert both.plan is None and both.answer is None
    answered = {"answered": True, "answer": "An answer.", "citations": []}
    one = query.parse_reply(reply("answer_question", answered), listing=True)
    assert one.answer is not None and one.plan is None


# --- A plan code will run -----------------------------------------------------------------------


def test_a_plan_names_listed_fields_a_fitting_comparison_and_values_of_the_kind() -> None:
    plan = listing.checked(
        given(
            [
                ([AMOUNT.id.lower()], "between", " 200000 ", "300000.50"),
                ([DATED.id], "below", "2028-01-01", ""),
                (
                    [EMPLOYER_A.id, EMPLOYER_P.id, EMPLOYER_A.id],
                    "equal",
                    "  Example   Employer ",
                    "",
                ),
            ],
            sort=[TERM.id],
            direction="descending",
            rows="first",
        )
    )
    one, two, three = plan.conditions
    assert (one.fields, one.low, one.high) == ((AMOUNT,), Decimal("200000"), Decimal("300000.50"))
    assert (two.low, two.high) == (dt.date(2028, 1, 1), None)
    # A field named twice is one field; text is compared without case or spacing.
    assert (three.fields, three.low) == ((EMPLOYER_A, EMPLOYER_P), "example employer")
    assert (plan.sort, plan.descending, plan.first) == ((TERM,), True, True)
    # A sort alone is a plan (owner, 2026-12-22).
    alone = listing.checked(given(sort=[TERM.id], direction="ascending"))
    assert alone.conditions == () and alone.sort == (TERM,) and not alone.descending


@pytest.mark.parametrize(
    ("plan", "code"),
    [
        (given(), "nothing_asked"),
        (given([([AMOUNT.id], "above", "1", "")] * 4), "too_many_conditions"),
        (given([([], "above", "1", "")]), "no_field"),
        (given([(["F999"], "above", "1", "")]), "unknown_field"),
        (given([(["loan_amount"], "above", "1", "")]), "unknown_field"),
        (given([([AMOUNT.id, DATED.id], "above", "1", "")]), "kinds_differ"),
        (given([([AMOUNT.id], "contains", "1", "")]), "unknown_comparison"),
        (given([([AMOUNT.id], "above; DROP TABLE", "1", "")]), "unknown_comparison"),
        (given([([CO.id], "above", "Ann", "")]), "comparison_not_for_kind"),
        (given([([CO.id], "between", "A", "M")]), "comparison_not_for_kind"),
        (given([([AMOUNT.id], "above", "$300,000", "")]), "value_not_read"),
        (given([([AMOUNT.id], "above", "three hundred", "")]), "value_not_read"),
        (given([([AMOUNT.id], "above", "", "")]), "value_not_read"),
        (given([([AMOUNT.id], "between", "1", "")]), "value_not_read"),
        (given([([DATED.id], "below", "01/02/2028", "")]), "value_not_read"),
        (given([([DATED.id], "below", "2028-02-30", "")]), "value_not_read"),
        (given([([CO.id], "equal", "   ", "")]), "value_not_read"),
        (given(sort=[TERM.id]), "sort_incomplete"),
        (given(direction="ascending"), "no_field"),
        (given(sort=[TERM.id], direction="sideways"), "sort_incomplete"),
        (given([([AMOUNT.id], "above", "1", "")], rows="some"), "sort_incomplete"),
        (given([([AMOUNT.id], "above", "1", "")], rows="first"), "first_without_sort"),
    ],
)
def test_a_plan_code_will_not_run_is_refused_by_a_code_and_nothing_of_it(
    plan: PlanIn, code: str
) -> None:
    with pytest.raises(PlanRefused) as refused:
        listing.checked(plan)
    assert refused.value.code == code and code in listing.REFUSALS
    assert str(refused.value) == code


# --- Running a plan -----------------------------------------------------------------------------


def doc(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def world() -> Facts:
    """Nine made-up ready documents.

    1 to 5 have a loan application; 6 a pay stub; 7 and 8 are general forms only; 9 has an
    audit trail and nothing else. Loan amounts: 1: 100000, 2: 350000, 3: 400000 (twice, with
    one value that cannot be compared), 4: a value that cannot be compared, 5: none.
    Co-applicant: only 2 names one; 4 has one that cannot be compared."""
    data = Facts()
    data.documents = [
        (doc(n), f"file-{n}.pdf", dt.datetime(2026, 12, n, tzinfo=dt.UTC)) for n in range(1, 10)
    ]
    for n in range(1, 6):
        data.forms[doc(n)] = {"loan_application": 1}
    data.forms[doc(3)]["audit_trail"] = 4
    data.forms[doc(6)] = {"paystub": 2}
    data.forms[doc(9)] = {"audit_trail": 1}
    amounts = {1: ["100000.00"], 2: ["350000.00"], 3: ["400000.00", "410000.00"]}
    for n, values in amounts.items():
        data.values[(doc(n), AMOUNT.id)] = [Found(v, 1, Decimal(v)) for v in values]
    data.values[(doc(3), AMOUNT.id)].append(Found("about 4", 2, None))
    data.values[(doc(4), AMOUNT.id)] = [Found("see note", 1, None)]
    data.values[(doc(2), CO.id)] = [Found("Bo Testperson", 1, "bo testperson")]
    data.values[(doc(4), CO.id)] = [Found("Cy Testperson", 1, None)]
    for n, months in {1: 360, 2: 120, 3: 360}.items():
        data.values[(doc(n), TERM.id)] = [Found(str(months), 1, Decimal(months))]
    data.values[(doc(3), SIGNED.id)] = [Found("2026-11-03 (UTC)", 4, dt.date(2026, 11, 3))]
    data.values[(doc(1), EMPLOYER_A.id)] = [
        Found("Example Employer, Inc.", 2, "example employer, inc.")
    ]
    data.values[(doc(6), EMPLOYER_P.id)] = [
        Found("EXAMPLE  Employer, Inc.", 2, "example employer, inc.")
    ]
    return data


def ran(plan: PlanIn) -> listing.Listing:
    return listing.run(listing.checked(plan), world())


def ids(found: listing.Listing) -> list[int]:
    return [r.document_id.int for r in found.rows]


def test_the_counts_are_exact_and_add_up_to_the_ready_documents() -> None:
    found = ran(given([([AMOUNT.id], "above", "300000", "")]))
    assert ids(found) == [2, 3]
    # 1 is under the amount; 4 has a value that cannot be compared; 5 to 9 have none.
    assert (found.ready, found.matched, found.not_matched) == (9, 2, 1)
    assert (found.no_field, found.not_compared) == (5, 1)
    assert found.ready == found.matched + found.not_matched + found.no_field + found.not_compared
    # 7 and 8 have no built-in form; 9 has an audit trail alone.
    assert found.not_covered == 3
    # A row shows the values of the fields the plan named, each with its page.
    assert found.rows[1].values == (
        ("loan amount", "400000.00", 1),
        ("loan amount", "410000.00", 1),
        ("loan amount", "about 4", 2),
    )
    assert [r.page for r in found.rows] == [1, 1]


def test_no_value_is_asked_only_of_the_documents_that_have_the_fields_form() -> None:
    """Owner, 2026-12-22. 1, 3 and 5 have a loan application and name no co-applicant; 2
    names one; 4 names one that cannot be compared, which is still a value. 6 to 9 have no
    loan application: they are counted under "no such field", never as a match."""
    found = ran(given([([CO.id], "has_no_value", "", "")]))
    assert ids(found) == [1, 3, 5]
    assert (found.matched, found.not_matched, found.no_field, found.not_compared) == (3, 2, 4, 0)
    # The rows show nothing, and cite the first page of the form that was asked about.
    assert all(r.values == () for r in found.rows) and [r.page for r in found.rows] == [1, 1, 1]
    # "Has a value": 2 has one; 4's cannot be compared; 1, 3 and 5 have the form and none.
    has = ran(given([([CO.id], "has_value", "", "")]))
    assert ids(has) == [2]
    assert (has.not_matched, has.no_field, has.not_compared) == (3, 4, 1)


def test_one_thing_in_two_forms_is_one_condition_over_both_fields() -> None:
    found = ran(given([([EMPLOYER_A.id, EMPLOYER_P.id], "equal", "example employer, INC.", "")]))
    assert ids(found) == [1, 6]
    other = ran(
        given([([EMPLOYER_A.id, EMPLOYER_P.id], "not_equal", "Example Employer, Inc.", "")])
    )
    assert ids(other) == []


def test_every_condition_must_hold_and_a_document_that_fails_one_is_not_counted_as_unknown() -> (
    None
):
    found = ran(given([([AMOUNT.id], "at_least", "100000", ""), ([TERM.id], "equal", "360", "")]))
    assert ids(found) == [1, 3]
    # 2 fails the term; 4 has no term and an amount that cannot be compared: no such field.
    assert (found.not_matched, found.no_field, found.not_compared) == (1, 6, 0)


def test_a_sort_alone_lists_the_documents_that_have_the_value_and_first_keeps_ties() -> None:
    longest = ran(given(sort=[TERM.id], direction="descending", rows="first"))
    # Two documents share the longest term: both are shown, never one of them by chance.
    assert ids(longest) == [1, 3] and longest.matched == 3
    assert (longest.not_matched, longest.no_field, longest.not_compared) == (0, 6, 0)
    shortest = ran(given(sort=[TERM.id], direction="ascending", rows="first"))
    assert ids(shortest) == [2]
    every = ran(given(sort=[AMOUNT.id], direction="descending"))
    # 3 sorts by its largest value; 4's value cannot be compared.
    assert ids(every) == [3, 2, 1] and (every.no_field, every.not_compared) == (5, 1)


def test_a_document_that_matched_and_has_nothing_to_sort_by_is_kept_last() -> None:
    found = ran(given([([CO.id], "has_no_value", "", "")], sort=[TERM.id], direction="ascending"))
    assert ids(found) == [1, 3, 5]
    late = ran(given([([CO.id], "has_no_value", "", "")], sort=[AMOUNT.id], direction="descending"))
    assert ids(late) == [3, 1, 5]


def test_the_signed_date_is_a_date_like_any_other() -> None:
    found = ran(given([([SIGNED.id], "between", "2026-11-01", "2026-11-30")]))
    assert ids(found) == [3]
    assert found.rows[0].values == (("signed", "2026-11-03 (UTC)", 4),) and found.rows[0].page == 4
    # 9 has an audit trail and no signed time: it has the form and no value.
    unsigned = ran(given([([SIGNED.id], "has_no_value", "", "")]))
    assert ids(unsigned) == [9] and unsigned.no_field == 7


def test_at_most_fifty_rows_are_shown_and_the_count_is_still_exact() -> None:
    data = Facts()
    for n in range(1, 61):
        data.documents.append((doc(n), f"f{n}.pdf", None))
        data.forms[doc(n)] = {"loan_application": 1}
        data.values[(doc(n), AMOUNT.id)] = [Found(str(n), 1, Decimal(n))]
    plan = listing.checked(given([([AMOUNT.id], "above", "0", "")]))
    found = listing.run(plan, data)
    assert (found.matched, len(found.rows), found.ready) == (60, 50, 60)
    assert listing.count_sentence(plan, found) == (
        "60 of 60 ready documents match. The first 50 are listed."
    )


def _terms(shared: int, shorter: int) -> Facts:
    """Made-up applications: `shared` with the longest term, `shorter` each with a term of
    its own below it."""
    data = Facts()
    for n in range(1, shared + shorter + 1):
        data.documents.append((doc(n), f"f{n}.pdf", None))
        data.forms[doc(n)] = {"loan_application": 1}
        term = 360 if n <= shared else n
        data.values[(doc(n), TERM.id)] = [Found(str(term), 1, Decimal(term))]
    return data


@pytest.mark.parametrize(
    ("shared", "shorter", "said"),
    [
        # The owner's question of 2026-12-23: the count is how many share the first place,
        # never how many rows are shown.
        (
            73,
            19,
            "Of 92 ready documents that have a value, 73 share the first place. "
            "The first 50 of them are listed.",
        ),
        (
            51,
            0,
            "Of 51 ready documents that have a value, 51 share the first place. "
            "The first 50 of them are listed.",
        ),
        # Exactly as many as are shown: nothing was left out, and nothing says so.
        (50, 42, "Of 92 ready documents that have a value, 50 share the first place."),
        (2, 90, "Of 92 ready documents that have a value, 2 share the first place."),
        (1, 91, "Of 92 ready documents that have a value, 1 is first."),
    ],
)
def test_the_first_places_count_is_how_many_share_it_and_never_the_limit_of_rows(
    shared: int, shorter: int, said: str
) -> None:
    plan = listing.checked(given(sort=[TERM.id], direction="descending", rows="first"))
    found = listing.run(plan, _terms(shared, shorter))
    assert found.first_shared == shared
    assert len(found.rows) == min(shared, listing.MAX_ROWS) and found.matched == shared + shorter
    assert listing.count_sentence(plan, found) == said


def test_only_the_first_of_an_order_has_a_first_places_count() -> None:
    every = listing.checked(given(sort=[TERM.id], direction="descending"))
    assert listing.run(every, _terms(3, 2)).first_shared is None
    filtered = listing.checked(given([([TERM.id], "above", "1", "")]))
    assert listing.run(filtered, _terms(3, 2)).first_shared is None
    # Nothing to compare: nobody is first.
    none = listing.checked(given(sort=[DATED.id], direction="ascending", rows="first"))
    assert listing.run(none, _terms(3, 2)).first_shared == 0


def test_the_count_is_in_the_codes_own_words() -> None:
    def said(plan: PlanIn) -> str:
        checked = listing.checked(plan)
        return listing.count_sentence(checked, listing.run(checked, world()))

    assert said(given([([AMOUNT.id], "above", "300000", "")])) == "2 of 9 ready documents match."
    assert said(given([([AMOUNT.id], "above", "360000", "")])) == "1 of 9 ready documents matches."
    assert said(given([([AMOUNT.id], "above", "900000", "")])) == "0 of 9 ready documents match."
    # The order is said above the rows, before the count (`said_above`).
    assert said(given(sort=[AMOUNT.id], direction="descending")) == (
        "3 of 9 ready documents match."
    )
    assert said(given(sort=[TERM.id], direction="descending", rows="first")) == (
        "Of 3 ready documents that have a value, 2 share the first place."
    )
    assert (
        said(
            given(
                [([AMOUNT.id], "above", "1", "")],
                sort=[SIGNED.id],
                direction="ascending",
                rows="first",
            )
        )
        == "Of 3 matching documents, 1 is first."
    )
    assert said(given(sort=[DATED.id], direction="ascending", rows="first")) == (
        "No ready document has a value to compare for Loan application: application date."
    )


def test_what_is_kept_and_what_is_logged_of_a_plan() -> None:
    plan = listing.checked(
        given(
            [([EMPLOYER_A.id, EMPLOYER_P.id], "equal", "Example Employer, Inc.", "")],
            sort=[AMOUNT.id],
            direction="descending",
        )
    )
    assert listing.used_fields(plan) == [EMPLOYER_A.label, EMPLOYER_P.label, AMOUNT.label]
    assert listing.stored_plan(plan) == {
        "conditions": [
            {
                "fields": [EMPLOYER_A.label, EMPLOYER_P.label],
                "comparison": "equal",
                "value": "Example Employer, Inc.",
                "value_to": "",
            }
        ],
        "sort": {"fields": [AMOUNT.label], "direction": "descending"},
        "first": False,
    }
    logged = listing.log_codes(plan)
    assert logged == {
        "plan_conditions": 1,
        "plan_comparisons": ["equal"],
        "plan_kinds": ["text"],
        "plan_fields": sorted([EMPLOYER_A.id, EMPLOYER_P.id]),
        "plan_sorted": True,
        "plan_first": False,
    }
    # Nothing of the plan's value is in what the log may say.
    assert "Example" not in repr(logged)
    assert listing.row_line("a.pdf", listing.Row(doc(1), "a.pdf", None, (), 1)) == "- a.pdf"
    assert (
        listing.row_line(
            "a.pdf",
            listing.Row(doc(1), "a.pdf", None, (("loan amount", "5", 1), ("signed", "x", 2)), 1),
        )
        == "- a.pdf: loan amount 5; signed x"
    )


# --- No statement is ever built from a plan -----------------------------------------------------


def test_every_statement_is_a_constant_and_a_plan_supplies_parameters_only() -> None:
    """A source test: each `text(...)` in the module has literal strings alone, each is made
    once at module level, and `execute` is only ever handed one of those names."""
    source = Path(listing.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    statements: set[str] = set()
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "text"
        ):
            [target] = node.targets
            assert isinstance(target, ast.Name)
            [argument] = node.value.args
            # Adjacent string literals only: no f-string, no `+`, no `%`, no `.format`.
            assert isinstance(argument, ast.Constant) and isinstance(argument.value, str), target.id
            statements.add(target.id)
    assert statements == {"FIELD_COUNTS", "SIGNED", "DOCUMENTS", "FORMS_OF", "VALUES"}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    made = [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "text"]
    assert len(made) == len(statements)
    executed = [c for c in calls if isinstance(c.func, ast.Attribute) and c.func.attr == "execute"]
    # Five statements; the signed times are read in two places.
    assert len(executed) == 6
    for call in executed:
        assert isinstance(call.args[0], ast.Name) and call.args[0].id in statements
    for word in ('f"SELECT', "f'SELECT", ".format(", "% ("):
        assert word not in source


# --- The documents with no audit trail (owner, 2026-12-22) ---------------------------------------


def test_a_list_by_the_signed_date_counts_the_documents_with_no_audit_trail() -> None:
    """3 was signed in November; 9 has an audit trail and nobody's signing time; the other
    seven have no audit trail, and that is the count the answer's line gives in those
    words."""
    found = ran(given([([SIGNED.id], "between", "2026-11-01", "2026-11-30")]))
    assert ids(found) == [3]
    assert (found.matched, found.not_matched, found.no_field, found.not_compared) == (1, 1, 7, 0)
    assert found.no_audit_trail == 7
    # "Not signed" is asked of the documents that have an audit trail: the same seven.
    unsigned = ran(given([([SIGNED.id], "has_no_value", "", "")]))
    assert ids(unsigned) == [9] and (unsigned.no_field, unsigned.no_audit_trail) == (7, 7)
    signed = ran(given([([SIGNED.id], "has_value", "", "")]))
    assert ids(signed) == [3] and (signed.not_matched, signed.no_audit_trail) == (1, 7)


def test_an_audit_trail_with_no_signing_time_is_never_a_document_with_no_audit_trail() -> None:
    for comparison, value in (
        ("equal", "2026-11-03"),
        ("above", "2026-01-01"),
        ("below", "2030-01-01"),
    ):
        found = ran(given([([SIGNED.id], comparison, value, "")]))
        # 9 does not match, and is not among the seven.
        assert ids(found) == [3] and (found.not_matched, found.no_audit_trail) == (1, 7)
    # A sort alone: 9 has nothing to sort by, and is still not one of them.
    latest = ran(given(sort=[SIGNED.id], direction="descending", rows="first"))
    assert ids(latest) == [3]
    assert (latest.matched, latest.not_matched, latest.no_field, latest.no_audit_trail) == (
        1,
        1,
        7,
        7,
    )


def test_a_signing_time_with_no_audit_trail_part_is_still_a_signed_document() -> None:
    """A document with a value of a field has that field's form, whatever its parts say."""
    data = world()
    data.values[(doc(5), SIGNED.id)] = [Found("2026-10-01 (UTC)", None, dt.date(2026, 10, 1))]
    unsigned = listing.run(listing.checked(given([([SIGNED.id], "has_no_value", "", "")])), data)
    # 5 is signed: it is neither "not signed" nor a document with no audit trail.
    assert ids(unsigned) == [9] and (unsigned.not_matched, unsigned.no_audit_trail) == (2, 6)


def test_a_plan_that_does_not_name_the_signed_date_has_no_such_count() -> None:
    assert ran(given([([AMOUNT.id], "above", "300000", "")])).no_audit_trail is None
    assert ran(given(sort=[TERM.id], direction="descending", rows="first")).no_audit_trail is None
    assert ran(given([([CO.id], "has_no_value", "", "")])).no_audit_trail is None


def test_with_another_field_only_a_document_that_lacks_the_audit_trail_alone_is_counted() -> None:
    """Over 300,000 and signed in November. 3 matches. 2 is over the amount and has no audit
    trail, and 4 has an amount that cannot be compared and no audit trail: both lack the
    audit trail alone. 5 to 8 lack the amount too: they are "no such field". 1 is under the
    amount, and 9 has an audit trail with no signing time: neither matches."""
    found = ran(
        given(
            [
                ([AMOUNT.id], "above", "300000", ""),
                ([SIGNED.id], "between", "2026-11-01", "2026-11-30"),
            ]
        )
    )
    assert ids(found) == [3]
    assert (found.matched, found.not_matched, found.no_field, found.not_compared) == (1, 2, 6, 0)
    assert found.no_audit_trail == 2
    # Sorted by the signed date, the plan names it too.
    by_signed = ran(
        given([([AMOUNT.id], "above", "300000", "")], sort=[SIGNED.id], direction="ascending")
    )
    assert by_signed.no_audit_trail == 0 and by_signed.no_field == 5


def test_the_count_is_part_of_no_such_field_and_the_counts_still_add_up() -> None:
    for plan in (
        given([([SIGNED.id], "has_value", "", "")]),
        given([([SIGNED.id], "has_no_value", "", "")]),
        given([([AMOUNT.id], "at_least", "1", ""), ([SIGNED.id], "has_value", "", "")]),
        given([([CO.id], "has_no_value", "", ""), ([SIGNED.id], "below", "2027-01-01", "")]),
        given(sort=[SIGNED.id], direction="ascending"),
    ):
        found = ran(plan)
        assert found.no_audit_trail is not None and 0 <= found.no_audit_trail <= found.no_field
        assert (
            found.ready == found.matched + found.not_matched + found.no_field + found.not_compared
        )


# --- What ran, in the code's own words (owner, 2026-12-22) ---------------------------------------


def words(plan: PlanIn) -> listing.PlanWords:
    found = listing.plan_words(listing.stored_plan(listing.checked(plan)))
    assert found is not None
    return found


SIGNED_NAME = "Signed date (from the e-signature audit trail)"


@pytest.mark.parametrize(
    ("condition", "said"),
    [
        (([AMOUNT.id], "above", "300000", ""), "Loan application: loan amount is above 300000"),
        (
            ([AMOUNT.id], "at_least", "300000.50", ""),
            "Loan application: loan amount is at least 300000.50",
        ),
        (([AMOUNT.id], "below", "5", ""), "Loan application: loan amount is below 5"),
        (([AMOUNT.id], "at_most", "5", ""), "Loan application: loan amount is at most 5"),
        (([TERM.id], "equal", "360", ""), "Loan application: loan term months is 360"),
        (([TERM.id], "not_equal", "360", ""), "Loan application: loan term months is not 360"),
        (
            ([AMOUNT.id], "between", "100000", "200000"),
            "Loan application: loan amount is between 100000 and 200000, both included",
        ),
        (
            ([SIGNED.id], "between", "2026-11-01", "2026-11-30"),
            f"{SIGNED_NAME} is from 2026-11-01 to 2026-11-30, both days included",
        ),
        (([SIGNED.id], "equal", "2026-11-03", ""), f"{SIGNED_NAME} is 2026-11-03"),
        (
            ([DATED.id], "above", "2026-01-01", ""),
            "Loan application: application date is after 2026-01-01",
        ),
        (
            ([DATED.id], "at_least", "2026-01-01", ""),
            "Loan application: application date is on or after 2026-01-01",
        ),
        (
            ([DATED.id], "below", "2026-01-01", ""),
            "Loan application: application date is before 2026-01-01",
        ),
        (
            ([DATED.id], "at_most", "2026-01-01", ""),
            "Loan application: application date is on or before 2026-01-01",
        ),
        (([SIGNED.id], "has_value", "", ""), f"{SIGNED_NAME} has a value"),
        (([CO.id], "has_no_value", "", ""), "Loan application: co applicant name has no value"),
        (
            ([EMPLOYER_A.id, EMPLOYER_P.id], "equal", "  Example   Employer, Inc. ", ""),
            "Loan application: employer name or Pay stub: employer name is "
            '"Example Employer, Inc." (case and spacing ignored)',
        ),
    ],
)
def test_every_condition_is_said_with_its_field_its_comparison_and_its_value(
    condition: tuple[list[str], str, str, str], said: str
) -> None:
    found = words(given([condition]))
    assert found.conditions == (said,) and found.sorted_by is None and found.first_only is False


def test_every_comparison_a_plan_may_use_has_words() -> None:
    said = set(listing.SAID) | set(listing.SAID_WITHOUT_A_VALUE) | {"between"}
    assert said == set(listing.COMPARISONS)


def test_several_conditions_are_each_said_in_the_plans_order_and_the_order_is_named_in_full() -> (
    None
):
    found = words(
        given(
            [([AMOUNT.id], "above", "200000", ""), ([TERM.id], "equal", "360", "")],
            sort=[SIGNED.id],
            direction="descending",
        )
    )
    assert found.conditions == (
        "Loan application: loan amount is above 200000",
        "Loan application: loan term months is 360",
    )
    assert found.sorted_by == f"{SIGNED_NAME}, latest first" and found.first_only is False
    alone = words(given(sort=[TERM.id], direction="descending", rows="first"))
    assert alone.conditions == () and alone.first_only is True
    assert alone.sorted_by == "Loan application: loan term months, largest first"
    text = words(given(sort=[EMPLOYER_A.id, EMPLOYER_P.id], direction="ascending"))
    assert text.sorted_by == (
        "Loan application: employer name or Pay stub: employer name, first first"
    )


def test_the_words_are_made_from_the_plan_that_ran_and_never_from_the_models_sentence() -> None:
    """The model's sentence may say what the plan does not do. The words say what ran."""
    plan = listing.checked(given([([SIGNED.id], "between", "2026-11-01", "2026-11-30")]))
    stored = listing.stored_plan(plan)
    assert "lead" not in stored and "any year" not in repr(stored)
    found = listing.plan_words(stored)
    assert found is not None and found.conditions == (
        f"{SIGNED_NAME} is from 2026-11-01 to 2026-11-30, both days included",
    )


def test_a_text_value_is_one_line_in_quotation_marks_and_is_cut() -> None:
    found = words(given([([EMPLOYER_A.id], "equal", "A\n\tB " + "x" * 190, "")]))
    [said] = found.conditions
    assert "\n" not in said and "\t" not in said
    assert said == (
        'Loan application: employer name is "A B ' + "x" * 76 + '" (case and spacing ignored)'
    )


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "a plan",
        {},
        {"conditions": "none"},
        {"conditions": [], "sort": None, "first": False},
        {"conditions": [], "sort": None, "first": True},
        {"conditions": ["x"], "sort": None, "first": False},
        {"conditions": [{"fields": [], "comparison": "equal", "value": "1", "value_to": ""}]},
        {
            "conditions": [
                {"fields": ["No such field"], "comparison": "equal", "value": "1", "value_to": ""}
            ]
        },
        {"conditions": [{"fields": [7], "comparison": "equal", "value": "1", "value_to": ""}]},
        {
            "conditions": [
                {"fields": [AMOUNT.label], "comparison": "near", "value": "1", "value_to": ""}
            ]
        },
        {
            "conditions": [
                {"fields": [AMOUNT.label], "comparison": ["equal"], "value": "1", "value_to": ""}
            ]
        },
        {
            "conditions": [
                {
                    "fields": [AMOUNT.label],
                    "comparison": "above",
                    "value": "about 4",
                    "value_to": "",
                }
            ]
        },
        {
            "conditions": [
                {"fields": [AMOUNT.label], "comparison": "above", "value": 4, "value_to": ""}
            ]
        },
        {
            "conditions": [
                {"fields": [AMOUNT.label], "comparison": "between", "value": "1", "value_to": "x"}
            ]
        },
        {
            "conditions": [
                {
                    "fields": [SIGNED_NAME],
                    "comparison": "equal",
                    "value": "3 Nov 2026",
                    "value_to": "",
                }
            ]
        },
        {
            "conditions": [],
            "sort": {"fields": [AMOUNT.label], "direction": "sideways"},
            "first": False,
        },
        {
            "conditions": [],
            "sort": {"fields": ["No such field"], "direction": "ascending"},
            "first": False,
        },
        {"conditions": [], "sort": "amount", "first": False},
    ],
)
def test_a_stored_plan_that_is_not_one_this_code_wrote_has_no_words(stored: object) -> None:
    assert listing.plan_words(stored) is None


def test_a_sort_is_named_in_full_above_the_rows() -> None:
    # Since the model's sentence went, the order is said above the rows (`said_above`).
    by_signed = listing.said_above(
        listing.checked(
            given([([AMOUNT.id], "above", "1", "")], sort=[SIGNED.id], direction="ascending")
        )
    )
    assert by_signed.endswith(f" Sorted by {SIGNED_NAME}, earliest first.")
    assert "Sorted by signed" not in by_signed


# --- Nothing in a list answer is a model's wording; today's date (owner, 2026-12-22) -------------


def test_the_plan_tool_takes_no_sentence_and_no_other_free_text() -> None:
    """A plan is IDs, comparisons from a fixed list, and the values to compare with. Those
    values are the only words of a model's that a list answer can show, and code reads each
    as a number, a date or a text before it runs."""
    assert set(listing.PLAN_SCHEMA["properties"]) == {
        "conditions",
        "sort_fields",
        "sort_direction",
        "rows",
    }
    assert listing.PLAN_SCHEMA["required"] == [
        "conditions",
        "sort_fields",
        "sort_direction",
        "rows",
    ]
    assert set(PlanIn.model_fields) == set(listing.PLAN_SCHEMA["properties"])
    assert [f.name for f in dataclasses.fields(listing.Plan)] == [
        "conditions",
        "sort",
        "descending",
        "first",
    ]
    assert not hasattr(listing, "kept_lead")


@pytest.mark.parametrize(
    ("plan", "above"),
    [
        (
            given([([AMOUNT.id], "above", "300000", "")]),
            "Condition: Loan application: loan amount is above 300000.",
        ),
        (
            given(
                [([AMOUNT.id], "above", "200000", ""), ([TERM.id], "equal", "360", "")],
                sort=[SIGNED.id],
                direction="descending",
            ),
            "Conditions, every one of which a document had to meet: Loan application: loan "
            "amount is above 200000; Loan application: loan term months is 360. "
            f"Sorted by {SIGNED_NAME}, latest first.",
        ),
        (
            given(sort=[TERM.id], direction="descending", rows="first"),
            "No condition. Sorted by Loan application: loan term months, largest first. "
            "Only the first of that order is listed, with the documents that share it, 50 at most.",
        ),
        (
            given(sort=[AMOUNT.id], direction="ascending"),
            "No condition. Sorted by Loan application: loan amount, smallest first.",
        ),
    ],
)
def test_what_stands_above_the_rows_is_the_codes_words_for_the_plan(
    plan: PlanIn, above: str
) -> None:
    checked = listing.checked(plan)
    assert listing.said_above(checked) == above
    # One wording, made from the plan as it is kept with the answer.
    words = listing.plan_words(listing.stored_plan(checked))
    assert words is not None and " ".join(listing.ran_sentences(words)) == above


def test_the_count_no_longer_repeats_the_order() -> None:
    checked = listing.checked(given(sort=[AMOUNT.id], direction="descending"))
    assert "Sorted by" not in listing.count_sentence(checked, listing.run(checked, world()))
    one = listing.checked(given(sort=[AMOUNT.id], direction="descending", rows="first"))
    assert listing.count_sentence(one, listing.run(one, world())) == (
        "Of 3 ready documents that have a value, 1 is first."
    )


def test_today_is_stated_as_a_date_in_utc_and_the_rules_hold_no_date() -> None:
    assert query.today_line(dt.date(2026, 12, 22)) == "Today's date, in UTC: 2026-12-22\n\n"
    assert query.today() in {
        dt.datetime.now(dt.UTC).date(),
        (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)).date(),
    }
    # The instructions are fixed text: they say what to do with today's date and never
    # state one. The date itself is data.
    assert not re.search(r"\d{4}", query.DATE_RULES)
    for text in (query.SYSTEM_LISTING, query.SYSTEM_SELECTION_LISTING):
        assert text.count(query.DATE_RULES) == 1
    for text in (query.SYSTEM, query.SYSTEM_SELECTION):
        assert "today" not in text
