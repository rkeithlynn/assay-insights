"""What the worker records of why a field was flagged and how each page was split (owner,
2026-12-04; migration 0023).

Two things could not be seen from the stored results. Why a field's quote was "not on the
page": the quote is only in the tenant's fields object. And why two pages were one part or
two: nothing stored said what the model quoted as a page's title, or which rule refused it.

The worker now records both, **in numbers and codes from fixed lists and nothing else**:

- with a field that is not grounded, `extracted_fields.not_grounded_evidence` and the same
  in the fields object (`extract.evidence_of`);
- with each part, `document_parts.split_evidence`: one entry a page (`split.page_evidence`).

Held here: each code, on made-up pages; that a code never disagrees with the rule it
reports (`title_verdict` with `own_title`, `joining` with `continues`); and, through the
step against a real PostgreSQL, **that nothing a page, a quote, a value or a title says is
in either column**, with the document's own words planted in all four.

No call is made: a stand-in answers in the model's place. Every name and number is made up.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, get_args

import pytest

from assay_schemas import evidence as shapes
from assay_schemas.evidence import STARTS_A_PART, FieldEvidence, PageSplitEvidence
from assay_schemas.extraction import FORM_TYPES, FORMS
from assay_workers.worker import extract, grounding, split
from assay_workers.worker import run as worker_run
from assay_workers.worker.pagetext import PageTexts
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    engines,
    fields_object,
    note,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

LOAN, AUDIT, GENERAL, PAYSTUB = "loan_application", "audit_trail", "general_form", "paystub"
RULE, MODEL = "rule", "model"
ASSIGN, RECORD = "assign_pages_with_evidence", "record_general_form"

# Every code either record may hold, and every key.
CODES = frozenset(
    code
    for kind in (
        shapes.NotGroundedWhy,
        shapes.PageSource,
        shapes.BreakKind,
        shapes.PlacedBy,
        shapes.RuleCode,
        shapes.TitleCode,
        shapes.JoinedCode,
        # P2 (shown 2026-12-06): why the title-word gate did not keep a type.
        shapes.KeptWhy,
    )
    for code in get_args(kind)
) | frozenset(FORM_TYPES)
KEYS = frozenset(FieldEvidence.model_fields) | frozenset(PageSplitEvidence.model_fields)


def only_numbers_and_codes(value: Any) -> None:
    """The owner's assertion on a stored value: every leaf is a number, a true or false,
    nothing, or one of the fixed codes; every key is a field of one of the two records."""
    if isinstance(value, dict):
        assert set(value) <= KEYS, set(value) - KEYS
        for inner in value.values():
            only_numbers_and_codes(inner)
    elif isinstance(value, list):
        for inner in value:
            only_numbers_and_codes(inner)
    elif isinstance(value, str):
        assert value in CODES, value
    else:
        assert value is None or isinstance(value, (bool, int, float)), value


# --- A field that is not grounded ----------

RECEIPT = (
    "Payment receipt\n"
    "Receipt number   Received from   Amount received\n"
    "TEST-R3   Mara Testperson   $140.00\n"
    "Keep this receipt\n"
)
FORM = FORMS[GENERAL]


def field(name: str, label: str, value: str, quote: str, page: int = 1) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "value": value,
        "page": page,
        "confidence": 0.9,
        "quote": quote,
    }


@pytest.fixture
def texts(tmp_path: Path) -> Iterator[PageTexts]:
    made = PageTexts.from_pages(
        [
            {"page": 1, "source": "native", "text": RECEIPT},
            {"page": 2, "source": "native", "text": RECEIPT, "placed": True},
            {"page": 3, "source": "ocr", "text": RECEIPT},
        ],
        tmp_path / "pages.jsonl",
    )
    try:
        yield made
    finally:
        made.close()


def found(texts: PageTexts, given: dict[str, Any]) -> extract.Found:
    [raw] = extract._check(FORM, (given["page"],), {"fields": [given]}).fields
    made = extract._found(FORM, texts, raw, None, (given["page"],))
    assert made is not None
    return made


def test_a_grounded_field_has_no_evidence(texts: PageTexts) -> None:
    got = found(texts, field("party", "Received from", "Mara Testperson", "Mara Testperson"))
    assert got.grounded and got.evidence is None


def test_a_label_joined_with_its_value_from_the_row_below(texts: PageTexts) -> None:
    """The header-table form: the quote is the label and then the value, which the page
    prints in two rows. The evidence says so in numbers."""
    got = found(
        texts, field("party", "Received from", "Mara Testperson", "Received from Mara Testperson")
    )
    assert not got.grounded
    assert got.evidence == {
        "version": 1,
        "why": "quote_not_on_page",
        "page_source": "native",
        "page_placed": False,
        "value_on_page": 1,
        "quote_pieces": 4,
        "pieces_on_page": 4,
        "longest_run": 2,
        "run_from": 1,
        "break_kind": "piece_elsewhere_on_page",
        "two_runs": True,
        "gap_words": 4,
        "gap_lines": 1,
    }


def test_an_amount_the_page_writes_another_way(texts: PageTexts) -> None:
    got = found(texts, field("amount", "Amount received", "140.00", "Amount received 140.00"))
    assert not got.grounded and got.evidence is not None
    assert (got.evidence["why"], got.evidence["break_kind"]) == (
        "quote_not_on_page",
        "number_written_differently",
    )
    # The value's own writing (140.00) is not the page's ($140.00).
    assert got.evidence["value_on_page"] == 0


def test_a_quote_on_the_page_that_does_not_hold_the_value_has_the_first_facts_only(
    texts: PageTexts,
) -> None:
    got = found(texts, field("date", "Date", "2026-11-02", "Keep this receipt"))
    assert not got.grounded
    assert got.evidence == {
        "version": 1,
        "why": "value_not_in_quote",
        "page_source": "native",
        "page_placed": False,
        "value_on_page": 0,
        "quote_pieces": None,
        "pieces_on_page": None,
        "longest_run": None,
        "run_from": None,
        "break_kind": None,
        "two_runs": None,
        "gap_words": None,
        "gap_lines": None,
    }


def test_neither_rule_holds(texts: PageTexts) -> None:
    got = found(texts, field("date", "Date", "2026-11-02", "Paid on the second"))
    assert got.evidence is not None
    assert (got.evidence["why"], got.evidence["break_kind"]) == (
        "quote_and_value",
        "word_not_on_page",
    )


@pytest.mark.parametrize(
    ("page", "source", "placed"), [(1, "native", False), (2, "native", True), (3, "ocr", False)]
)
def test_the_evidence_says_which_reading_of_the_page_the_quote_was_compared_with(
    texts: PageTexts, page: int, source: str, placed: bool
) -> None:
    got = found(texts, field("party", "Paid by", "Zed Otherperson", "Paid by Zed", page))
    assert got.evidence is not None
    assert (got.evidence["page_source"], got.evidence["page_placed"]) == (source, placed)


def test_a_value_found_by_the_looser_check_is_grounded_and_has_no_evidence(
    texts: PageTexts,
) -> None:
    # A code of six characters or more that the page itself shows, whatever the quote.
    got = found(texts, field("party", "Receipt", "TEST-R3 Mara Testperson", "Receipt TEST-R3"))
    if got.grounded:
        assert got.grounded_by == grounding.BY_PAGE and got.evidence is None
    else:
        assert got.evidence is not None


@pytest.mark.parametrize(
    "quote",
    ["Received from Mara Testperson", "Amount received 140.00", "Paid by Zed", "---", "Zed"],
)
def test_no_word_of_the_quote_the_value_or_the_page_is_in_a_fields_evidence(
    texts: PageTexts, quote: str
) -> None:
    got = found(texts, field("party", "Otherlabel", "Zed Otherperson", quote))
    assert got.evidence is not None
    only_numbers_and_codes(got.evidence)
    assert FieldEvidence.model_validate(got.evidence).model_dump() == got.evidence
    said = json.dumps(got.evidence).casefold()
    for word in ("mara", "testperson", "zed", "otherperson", "otherlabel", "receipt", "140"):
        assert word not in said


# --- What code makes of the title a model quoted ----------

SHOWN = (
    "Example Sign copy\n"
    "Payment receipt\n"
    "REF-2209\n"
    "\n"
    "Keep this receipt\n"
    "ARTICLE IV\n"
    "4. Payments\n"
    "Schedule A - Fees\n"
    "PAYMENT SCHEDULE\n"
    "This line ends as a sentence does.\n"
)
BEFORE = "PAYMENT SCHEDULE\nExample Sign copy\nsomething else\n"


@pytest.mark.parametrize(
    ("quote", "before", "verdict"),
    [
        ("", None, "none_given"),
        ("   ", None, "none_given"),
        # Written as a title, or a short sentence-case line among the first three shown.
        ("PAYMENT SCHEDULE", None, "counted"),
        ("Payment receipt", None, "counted"),
        ("payment receipt", None, "counted"),
        ("REF-2209", None, "counted"),
        # Whole words in a row of a line written as a title.
        ("PAYMENT", None, "counted"),
        # Not a line of the page, nor whole words in a row of one.
        ("Loan Agreement", None, "not_on_page"),
        ("PAY", None, "not_on_page"),
        # A line of the page that is not written as a title.
        ("This line ends as a sentence does.", None, "not_written_as_title"),
        # In sentence case, after the first three lines shown (blank lines not counted).
        ("Keep this receipt", None, "sentence_case_after_first_lines"),
        # Also a line of the page before.
        ("PAYMENT SCHEDULE", BEFORE, "line_of_page_before"),
        ("Example Sign copy", BEFORE, "line_of_page_before"),
        ("Payment receipt", BEFORE, "counted"),
        # A section's heading, and the heading of something attached.
        ("ARTICLE IV", None, "section_heading"),
        ("4. Payments", None, "section_heading"),
        ("Schedule A - Fees", None, "attached_heading"),
    ],
)
def test_the_verdict_on_a_quoted_title_is_one_fixed_code(
    quote: str, before: str | None, verdict: str
) -> None:
    assert split.title_verdict(SHOWN, quote, before) == verdict
    assert verdict in get_args(shapes.TitleCode)


def test_the_verdict_never_disagrees_with_the_rule_it_reports() -> None:
    """`counted` exactly when `own_title` finds the page's own title, for every line of the
    page, every run of two of its words and a few that are not on it, with and without a
    page before."""
    lines = [line for line in SHOWN.splitlines() if line.strip()]
    quotes = [
        *lines,
        *(line.upper() for line in lines),
        *(" ".join(line.split()[:2]) for line in lines),
        "Nothing Like It",
        "",
    ]
    tried = 0
    for before in (None, BEFORE, SHOWN, ""):
        for quote in quotes:
            verdict = split.title_verdict(SHOWN, quote, before)
            assert verdict in get_args(shapes.TitleCode)
            assert (verdict == "counted") == (split.own_title(SHOWN, quote, before) is not None)
            assert (verdict == "none_given") == (not quote.strip())
            if verdict == "attached_heading":
                assert split.attached_heading(SHOWN, quote, before)
            tried += 1
    assert tried == 4 * len(quotes) and tried > 100


def test_a_models_answer_carries_whether_it_quoted_a_title_and_the_verdict() -> None:
    shown = {1: SHOWN, 2: SHOWN}
    placed = split._check(
        shown,
        {
            "pages": [
                {"page": 1, "form_type": GENERAL, "confidence": 0.9, "evidence": "Payment receipt"},
                {"page": 2, "form_type": GENERAL, "confidence": 0.8, "evidence": ""},
            ]
        },
        {2: SHOWN},
    )
    assert (placed[1].title_given, placed[1].verdict) == (True, "counted")
    assert (placed[2].title_given, placed[2].verdict) == (False, "none_given")
    assert placed[1].title == "payment receipt" and placed[2].title is None


# --- Why a page is in its part ----------


def by_model(form: str, said: str | None = None, title: str | None = None, **more: Any) -> Any:
    return split.Placed(form, MODEL, confidence=0.9, said=said or form, title=title, **more)


def by_rule(form: str, *, starts: bool = True, rule: str = "title") -> Any:
    return split.Placed(form, RULE, starts=starts, rule=rule)


NO_ANSWER = split.Placed(GENERAL, MODEL, confidence=0.0, no_answer=True)


def evidence_of(*pages: Any) -> list[list[dict[str, Any]]]:
    placed = dict(enumerate(pages, 1))
    parts = split.parts_of(placed, len(pages))
    # One entry a page of the part, in page order; the first begins the part and no other.
    for part in parts:
        assert [e["page"] for e in part.evidence] == list(range(part.start_page, part.end_page + 1))
        assert [e["starts_part"] for e in part.evidence] == [True] + [False] * (
            part.end_page - part.start_page
        )
        assert {e["kept"] for e in part.evidence} == {part.form_type}
        for entry in part.evidence:
            assert PageSplitEvidence.model_validate(entry).model_dump() == entry
            only_numbers_and_codes(entry)
    return [list(part.evidence) for part in parts]


def joined(*pages: Any) -> list[list[str]]:
    return [[e["joined"] for e in part] for part in evidence_of(*pages)]


def test_three_titled_forms_say_which_page_began_each() -> None:
    assert joined(
        by_model(GENERAL, title="commercial promissory note"),
        by_model(GENERAL),
        by_model(GENERAL, title="disbursement request and authorization"),
        by_model(GENERAL),
        by_model(GENERAL, title="notice of final agreement"),
    ) == [
        ["first_page", "no_title_same_type"],
        ["own_title", "no_title_same_type"],
        ["own_title"],
    ]


def test_the_owners_case_a_receipt_whose_title_was_not_counted_says_why_it_joined() -> None:
    """A table under its own title, then a receipt whose quoted title code refused: the
    receipt's page says it has no title of its own and the type of the page before."""
    table = by_model(GENERAL, title="payment schedule", title_given=True, verdict="counted")
    receipt = by_model(GENERAL, title_given=True, verdict="sentence_case_after_first_lines")
    [[first, second]] = evidence_of(table, receipt)
    assert (first["title"], first["joined"], first["starts_part"]) == (
        "counted",
        "first_page",
        True,
    )
    assert (second["title_given"], second["title"], second["joined"], second["starts_part"]) == (
        True,
        "sentence_case_after_first_lines",
        "no_title_same_type",
        False,
    )


def test_pages_a_rule_placed_say_which_rule_and_how_they_join() -> None:
    parts = evidence_of(
        by_rule(LOAN),
        by_rule(LOAN, starts=False, rule="numbered_page"),
        by_rule(LOAN, starts=False, rule="running_title"),
        by_rule(PAYSTUB),
        by_rule(PAYSTUB),
        by_rule(PAYSTUB, starts=False, rule="no_text"),
    )
    assert [[(e["placed_by"], e["rule"], e["joined"]) for e in part] for part in parts] == [
        [
            ("rule", "title", "first_page"),
            ("rule", "numbered_page", "rule_continues"),
            ("rule", "running_title", "rule_continues"),
        ],
        [("rule", "title", "rule_title")],
        [("rule", "title", "rule_title"), ("rule", "no_text", "rule_continues")],
    ]
    # A page a rule placed has nothing of a model's.
    for part in parts:
        for entry in part:
            assert (entry["said"], entry["confidence"], entry["title_given"], entry["title"]) == (
                None,
                None,
                None,
                None,
            )


def test_a_page_with_no_usable_answer_says_so_and_nothing_of_a_model() -> None:
    [part] = evidence_of(NO_ANSWER, NO_ANSWER, NO_ANSWER)
    assert [(e["placed_by"], e["joined"]) for e in part] == [
        ("no_answer", "first_page"),
        ("no_answer", "no_title_same_type"),
        ("no_answer", "no_title_same_type"),
    ]
    assert {(e["said"], e["title"], e["title_given"], e["rule"]) for e in part} == {
        (None, None, None, None)
    }
    assert {e["confidence"] for e in part} == {0.0}


def test_the_type_the_model_gave_is_kept_beside_the_type_the_page_has() -> None:
    """A note the model calls a loan application on each page, made general by the gate."""
    note_page = by_model(GENERAL, said=LOAN, title="promissory note", made_general=True)
    later = by_model(GENERAL, said=LOAN, made_general=True)
    [part] = evidence_of(note_page, later)
    assert [(e["said"], e["kept"], e["joined"]) for e in part] == [
        (LOAN, GENERAL, "first_page"),
        (LOAN, GENERAL, "no_title_same_type"),
    ]


@pytest.mark.parametrize(
    ("before", "here", "expected"),
    [
        # A page a rule placed.
        (by_rule(LOAN), by_rule(LOAN, starts=False), (True, "rule_continues")),
        (by_rule(LOAN), by_rule(LOAN), (False, "rule_title")),
        (by_rule(LOAN), by_rule(PAYSTUB), (False, "rule_title")),
        (by_rule(LOAN), by_rule(PAYSTUB, starts=False), (False, "rule_other_type")),
        # The heading of something attached.
        (by_rule(AUDIT), by_model(GENERAL, attached=True), (False, "attached_after_rule_page")),
        (
            by_model(GENERAL, title="service agreement"),
            by_model(GENERAL, attached=True),
            (True, "attached_heading"),
        ),
        # A page with its own title.
        (
            by_model(GENERAL, title="service agreement"),
            by_model(GENERAL, title="service agreement"),
            (True, "same_title"),
        ),
        (
            by_model(GENERAL, title="service agreement"),
            by_model(GENERAL, title="delivery receipt"),
            (False, "own_title"),
        ),
        # A specific type with no title of its own.
        (by_model(LOAN, title="bank loan application"), by_model(LOAN), (True, "same_type")),
        (by_model(LOAN, title="bank loan application"), by_model(PAYSTUB), (False, "other_type")),
        # A general form with no title of its own.
        (by_model(GENERAL, title="x"), by_model(GENERAL), (True, "no_title_same_type")),
        # Q4 (J2; owner, 2026-12-06): the types kept are the same.
        (
            by_model(GENERAL, said=LOAN, title="x"),
            by_model(GENERAL),
            (True, "no_title_same_kept_type"),
        ),
        (by_model(GENERAL, title="x"), NO_ANSWER, (True, "no_title_same_type")),
    ],
)
def test_the_rule_that_joins_a_page_or_begins_a_part_with_it(
    before: Any, here: Any, expected: tuple[bool, str]
) -> None:
    kind, title, said = before.form_type, before.title, before.said or before.form_type
    assert split.joining(here, before, kind, title, said) == expected
    # The code never disagrees with the decision: `continues` is the same answer, and a
    # code that begins a part is one of `STARTS_A_PART`.
    assert split.continues(here, before, kind, title, said) is expected[0]
    assert (expected[1] in STARTS_A_PART) is not expected[0]
    assert expected[1] in get_args(shapes.JoinedCode)


def test_the_parts_are_what_they_were_with_or_without_the_evidence() -> None:
    """Recording why changes no part: the same pages give the same parts."""
    pages = (
        by_model(GENERAL, title="a"),
        by_model(GENERAL),
        by_rule(AUDIT),
        by_model(GENERAL, attached=True),
        by_model(LOAN, title="b"),
        by_model(GENERAL, said=LOAN, made_general=True),
        NO_ANSWER,
    )
    parts = split.parts_of(dict(enumerate(pages, 1)), len(pages))
    assert [(p.start_page, p.end_page, p.form_type, p.method) for p in parts] == [
        (1, 2, GENERAL, MODEL),
        (3, 3, AUDIT, RULE),
        (4, 4, GENERAL, MODEL),
        (5, 6, LOAN, MODEL),
        (7, 7, GENERAL, MODEL),
    ]
    assert [[e["joined"] for e in p.evidence] for p in parts] == [
        ["first_page", "no_title_same_type"],
        ["rule_title"],
        ["attached_after_rule_page"],
        ["own_title", "no_title_same_type"],
        ["other_type"],
    ]


# --- Through the step: what is stored, with the document's own words planted ----------

# Words that are in the pages, the quoted titles, the quotes and the values, and in no code.
PLANTED = (
    "mara",
    "testperson",
    "zed",
    "otherperson",
    "receipt",
    "agreement",
    "customer",
    "example",
    "sign",
    "copy",
    "test-r3",
    "140",
    "fees",
    "payments",
    "keep",
    "paid",
)
FOOTER = "EXAMPLE SIGN COPY"
BODIES = (
    # 1: a title written as one.
    ["SERVICE AGREEMENT", "Customer: Mara Testperson", "Monthly fee: $140.00", FOOTER],
    # 2: no title quoted.
    ["the customer agrees to the terms above", "and to pay each month", FOOTER],
    # 3: a title in sentence case, the third line shown (after the two note lines).
    [
        "Payment receipt",
        "Receipt number   Received from   Amount received",
        "TEST-R3   Mara Testperson   $140.00",
        FOOTER,
    ],
    # 4: a sentence-case line quoted as the title, too far down the page.
    ["thank you for your payment", "it was received in full", "Keep this receipt", FOOTER],
    # 5: a quoted title that is not on the page, and another type.
    ["Employer: Example Employer, Inc.", "Employee: Mara Testperson", FOOTER],
    # 6: the footer quoted as the title: it is also a line of the page before.
    ["further terms of employment", FOOTER],
    # 7: a section's heading.
    ["ARTICLE IV", "4. Payments are due monthly", FOOTER],
    # 8: the heading of something attached.
    ["Schedule A - Fees", "Late fee: $14.00", FOOTER],
)
GIVEN = {
    1: (GENERAL, "SERVICE AGREEMENT"),
    2: (GENERAL, ""),
    3: (GENERAL, "Payment receipt"),
    4: (GENERAL, "Keep this receipt"),
    5: (PAYSTUB, "Statement Of Earnings"),
    6: (PAYSTUB, FOOTER),
    7: (PAYSTUB, "ARTICLE IV"),
    8: (PAYSTUB, "Schedule A - Fees"),
}


def assign(call: Call) -> dict[str, Any]:
    return {
        "pages": [
            {"page": n, "form_type": GIVEN[n][0], "confidence": 0.9, "evidence": GIVEN[n][1]}
            for n in call.pages
        ]
    }


def record(call: Call) -> dict[str, Any]:
    """The receipt's part (pages 3 and 4, and since 2026-12-06 the pages after it too)
    gets four fields; every other part none."""
    if 3 not in call.pages:
        return {"fields": []}
    return {
        "fields": [
            # Grounded.
            field("party", "Received from", "Mara Testperson", "Mara Testperson", 3),
            # The label joined with its value from the row below: two runs.
            field("title", "Title", "Mara Testperson", "Received from Mara Testperson", 3),
            # A number the page writes another way.
            field("amount", "Amount received", "140.00", "Amount received 140.00", 3),
            # A quote that is on the page and does not hold the value.
            field("date", "Date", "2026-11-02", "Keep this receipt", 4),
            # A person the page does not name.
            field("reference_number", "Paid by", "Zed Otherperson", "Paid by Zed Otherperson", 3),
        ]
    }


def stored(w: World, doc_id: Any) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:  # noqa: F811
    parts = w.db.rows(
        "SELECT start_page, end_page, form_type, split_evidence FROM assay.document_parts "
        "WHERE document_id = %s AND attempt = 1 ORDER BY start_page",
        doc_id,
    )
    fields = w.db.rows(
        "SELECT field, grounded, not_grounded_why, not_grounded_evidence "
        "FROM assay.extracted_fields WHERE document_id = %s AND attempt = 1 ORDER BY field",
        doc_id,
    )
    return parts, fields


@requires_db
def test_the_step_stores_both_records_and_nothing_a_page_a_quote_or_a_title_says(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf([[*note(), *body] for body in BODIES]))
    models = FakeModels(answers={ASSIGN: assign, RECORD: record})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    parts, fields = stored(w, doc_id)

    # --- How each page was split -----------------------------------------------------------
    assert [p[:3] for p in parts] == [
        # Q5 (J3; owner, 2026-12-06): page 5 is kept as a general form like the part
        # before it, and goes on in it.
        (1, 2, GENERAL),
        (3, 8, GENERAL),
    ]
    seen = {e["page"]: e for part in parts for e in part[3]}
    assert sorted(seen) == list(range(1, 9))
    # (the type the model gave, a title was quoted, what code made of it, begins a part, why)
    assert {
        n: (e["said"], e["title_given"], e["title"], e["starts_part"], e["joined"])
        for n, e in seen.items()
    } == {
        1: (GENERAL, True, "counted", True, "first_page"),
        2: (GENERAL, False, "none_given", False, "no_title_same_type"),
        3: (GENERAL, True, "counted", True, "own_title"),
        4: (GENERAL, True, "sentence_case_after_first_lines", False, "no_title_same_type"),
        5: (PAYSTUB, True, "not_on_page", False, "no_title_same_kept_type"),  # Q5
        6: (PAYSTUB, True, "line_of_page_before", False, "no_title_same_type"),
        7: (PAYSTUB, True, "section_heading", False, "no_title_same_type"),
        8: (PAYSTUB, True, "attached_heading", False, "attached_heading"),
    }
    for entry in seen.values():
        assert (entry["placed_by"], entry["rule"], entry["kept"], entry["confidence"]) == (
            "model",
            None,
            GENERAL,
            0.9,
        )

    # --- Why each field was flagged --------------------------------------------------------
    # A general form's row is named by its name and its label: the name alone here.
    by_name = {row[0].split(":")[0]: row[1:] for row in fields}
    assert len(by_name) == len(fields) == 5
    assert by_name["party"] == (True, None, None)
    assert by_name["title"][:2] == (False, "quote_not_on_page")
    assert by_name["title"][2] == {
        "version": 1,
        "why": "quote_not_on_page",
        "page_source": "native",
        "page_placed": False,
        "value_on_page": 1,
        "quote_pieces": 4,
        "pieces_on_page": 4,
        "longest_run": 2,
        "run_from": 1,
        "break_kind": "piece_elsewhere_on_page",
        "two_runs": True,
        "gap_words": 4,
        "gap_lines": 1,
    }
    assert by_name["amount"][:2] == (False, "quote_not_on_page")
    assert by_name["amount"][2]["break_kind"] == "number_written_differently"
    assert by_name["date"][:2] == (False, "value_not_in_quote")
    assert by_name["date"][2]["quote_pieces"] is None
    assert by_name["reference_number"][:2] == (False, "quote_not_on_page")
    assert by_name["reference_number"][2]["break_kind"] == "word_not_on_page"
    # A row's evidence names the rule the row's own column names.
    for grounded, why, found_ in by_name.values():
        assert (found_ is None) is grounded
        assert found_ is None or found_["why"] == why

    # --- The owner's assertion, on what is stored ------------------------------------------
    for part in parts:
        only_numbers_and_codes(part[3])
        assert shapes.split_evidence(part[3]) == part[3]
    for row in fields:
        only_numbers_and_codes(row[3])
        assert row[3] is None or shapes.field_evidence(row[3]) == row[3]
    text = json.dumps([[p[3] for p in parts], [f[3] for f in fields]]).casefold()
    for word in PLANTED:
        assert word not in text, word

    # --- The fields object has the same evidence for each field ---------------------------
    held = fields_object(w, b, doc_id)
    [receipt] = [p for p in held["parts"] if p["start_page"] == 3]
    assert {f["name"]: f["not_grounded_evidence"] for f in receipt["fields"]} == {
        name: row[2] for name, row in by_name.items()
    }


@requires_db
def test_pages_a_rule_places_store_which_rule(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    pages = [
        [*note(), "LOAN APPLICATION", "Borrower: Mara Testperson", "Page 1 of 2"],
        [*note(), "Section 2", "Employer: Example Employer, Inc.", "Page 2 of 2"],
        [*note(), "PAYSTUB - Example Employer, Inc.", "Employee: Mara Testperson"],
    ]
    doc_id, b, job = start(w, pdf(pages))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=FakeModels())
    assert worker_run.run(job, deps) == "continue"
    parts, _ = stored(w, doc_id)
    assert [
        (p[0], p[1], p[2], [(e["placed_by"], e["rule"], e["joined"]) for e in p[3]]) for p in parts
    ] == [
        (
            1,
            2,
            LOAN,
            [("rule", "title", "first_page"), ("rule", "numbered_page", "rule_continues")],
        ),
        (3, 3, PAYSTUB, [("rule", "title", "rule_title")]),
    ]
    for part in parts:
        only_numbers_and_codes(part[3])


def test_the_step_writes_each_record_with_its_row() -> None:
    assert "not_grounded_why, not_grounded_evidence, " in str(extract.FIELD_ROW)
    assert ":why, CAST(:evidence AS jsonb), " in str(extract.FIELD_ROW)
    assert "split_evidence)" in str(split.PART_ROW)
    assert "CAST(:evidence AS jsonb))" in str(split.PART_ROW)
