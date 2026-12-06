"""A page's own title starts a new form (owner, 2026-12-03; build step 6).

Forms of one type in a row were one part: only a page a rule placed could start a part, so
three titled general forms were one general form, and a form a model placed by its title
lost its later pages. Now the model quotes each page's own title line, code keeps it only if
it is on the page as a title (`split.own_title`), and a title that differs from the title of
the part before it starts a part (`split.continues`).

Measured on made-up documents before it was applied (CLAUDE.md, "The evening of 2026-12-03":
20 of 45 answers with exactly the true parts as deployed, 43 of 45 proposed). **Known**: a
table under a title-shaped heading of its own became a separate general form in 2 answers of
5, and lost no value; and the joining rule was corrected once after the first judging of the
same answers, so the owner's real documents are the check that counts.

No call is made here: a stand-in answers in the model's place. Every name and number is
made up.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from assay_workers.worker import run as worker_run
from assay_workers.worker import split
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import make, start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    again,
    detail,
    engines,
    parts,
    untitled,
    w,
)
from tests.unit.test_worker_step6 import deps_for

TOOL = "assign_pages_with_evidence"
LOAN, AUDIT, GENERAL = "loan_application", "audit_trail", "general_form"
RULE, MODEL = "rule", "model"

NOTE_PAGE = "PROMISSORY NOTE\nNote No: TEST-T1\nBorrower: Ana Testperson\n"
NOTICE = "Signed electronically through Example Sign. Keep this copy for your records."


# --- The page's own title, as code finds it -------------------------------------------------------


@pytest.mark.parametrize(
    ("shown", "evidence", "before", "title"),
    [
        # A whole line of the page, written as a title.
        (NOTE_PAGE, "PROMISSORY NOTE", None, "promissory note"),
        (NOTE_PAGE, "Promissory Note", None, "promissory note"),
        # Whole words in a row of a short line written as a title.
        ("Example Lending - Promissory Note\nBorrower: Ana", "Promissory Note", None,
         "example lending - promissory note"),
        # Nothing quoted: a page that continues the one before.
        (NOTE_PAGE, "", None, None),
        # A quote that is not on the page (the title of the page before, said again).
        ("payment under this Note is made in lawful money", "PROMISSORY NOTE", None, None),
        # A sentence, or a line too long to be a title, is none.
        ("We received your promissory note.\nThank you.", "We received your promissory note.",
         None, None),
        # A line the page before also has: a running title, or a notice that repeats.
        (f"{NOTICE}\nthe Borrower will pay", NOTICE, f"{NOTICE}\nPROMISSORY NOTE", None),
        ("PROMISSORY NOTE\nthe Borrower will pay", "PROMISSORY NOTE", NOTE_PAGE, None),
        # The same line on a page that is not the page before is a title again.
        ("PROMISSORY NOTE\nNote No: TEST-T2", "PROMISSORY NOTE", "DELIVERY RECEIPT\nNo: 1",
         "promissory note"),
    ],
)  # fmt: skip
def test_a_quoted_line_is_the_pages_own_title_only_as_a_title_that_is_new_on_this_page(
    shown: str, evidence: str, before: str | None, title: str | None
) -> None:
    assert split.own_title(shown, evidence, before) == title


def test_the_pattern_for_numbered_like_a_section_is_exactly_this() -> None:
    assert split.SECTION_LEAD.pattern == (
        r"^(?:\d{1,3}[.)](?:\s|$)"
        r"|\d{1,3}(?:\.\d{1,3}){1,3}[.)]?(?:\s|$)"
        r"|\(?(?:[ivxlc]{1,7}|[a-z])[.)](?:\s|$)"
        r"|(?:section|article|part|clause)\s{1,3}(?:\d{1,4}|[ivxlc]{1,7}|[a-z])\b"
        "|" + chr(92) + "u00a7)"  # the section sign, written as its escape
    )
    # It runs over document text: bounded repeats only.
    for pattern in (split.SECTION_LEAD, split.ATTACHED_LEAD):
        assert re.search(r"(?<!\\)[*+]|\{\d+,\}", pattern.pattern) is None


@pytest.mark.parametrize(
    "line",
    [
        "4. Payments",
        "12) Notices",
        "4.1 Late Charges",
        "4.1. Late Charges",
        "10.2.3 Events of Default",
        "IV. Default",
        "(ii) Remedies",
        "(b) Notices",
        "A. Parties",
        "ARTICLE 3. PRICES AND PAYMENT",
        "SECTION 9 - TERMINATION",
        "Article III",
        "Part A",
        "Clause 12 Governing Law",
        "§ 7 Assignment",
    ],
)
def test_a_line_numbered_like_a_section_is_no_title(line: str) -> None:
    assert split.written_as_a_title(line)  # it is refused for its numbering, not its shape
    assert split.SECTION_LEAD.match(split._folded(line)) is not None
    assert split.own_title(f"{line}\nthe parties agree", line, None) is None
    assert not split.attached_heading(f"{line}\nthe parties agree", line, None)


@pytest.mark.parametrize(
    "line",
    [
        # A form's number or code at the start of its title.
        "1003 Uniform Residential Loan Application",
        "Form 1003 Uniform Residential Loan Application",
        "Form 4506-C Request for Transcript of Tax Return",
        "4506-C IVES Request for Transcript",
        "W-9 Request for Taxpayer Identification Number",
        "1099-INT Interest Income",
        "I-9 Employment Eligibility Verification",
        "SF-424 Application for Federal Assistance",
        "1040 U.S. Individual Income Tax Return",
        "HUD-1 Settlement Statement",
        # Words that begin as a section word does and are none.
        "Part-Time Employment Agreement",
        "Partnership Agreement",
        "Section Leader Agreement",
        "Articles of Organization",
        "Clause-by-Clause Summary",
        # A title that begins with a letter or a roman-looking word and no full stop.
        "A Guide to Your Loan",
        "Civil Cover Sheet",
        "Mix and Match Order Form",
    ],
)
def test_a_title_that_begins_with_a_form_number_or_code_is_not_refused(line: str) -> None:
    assert split.SECTION_LEAD.match(split._folded(line)) is None
    assert split.own_title(f"{line}\nName: Ana Testperson", line, None) == split._folded(line)


def test_a_known_limit_a_programme_named_by_a_section_number_reads_as_a_section() -> None:
    """Known: a title that begins with a section word and a number ("Section 8 Housing
    Assistance Application") is refused as a section's heading. Such a page then goes on in
    the part before it, when the model gave it that page's type."""
    line = "Section 8 Housing Assistance Application"
    assert split.own_title(f"{line}\nName: Ana Testperson", line, None) is None


@pytest.mark.parametrize(
    "line",
    [
        "SCHEDULE A - PAYMENT SCHEDULE",
        "Exhibit B",
        "Appendix 1",
        "Annex II",
        "Attachment C - Fee Table",
        "Addendum to Lease",
        "Rider to Security Instrument",
    ],
)
def test_the_heading_of_something_attached_is_no_title_and_is_said_to_be_attached(
    line: str,
) -> None:
    shown = f"{line}\nPayment 1 Due May 7, 2026"
    assert split.own_title(shown, line, None) is None
    assert split.attached_heading(shown, line, None)
    # Only as a title that is on the page: a sentence that begins with the word is not one.
    assert not split.attached_heading("Schedule a call with us today.", line, None)
    assert not split.attached_heading(shown, "", None)


# --- Which page goes on in the part before it -----------------------------------------------------


def by_model(form: str, said: str | None = None, title: str | None = None, **more: Any) -> Any:
    return split.Placed(form, MODEL, confidence=0.9, said=said or form, title=title, **more)


def by_rule(form: str, *, starts: bool = True, title: str | None = None) -> Any:
    return split.Placed(form, RULE, starts=starts, title=title)


def joined(*pages: Any) -> list[tuple[int, int, str, str]]:
    placed = dict(enumerate(pages, 1))
    return [
        (p.start_page, p.end_page, p.form_type, p.method)
        for p in split.parts_of(placed, len(pages))
    ]


def test_three_general_forms_in_a_row_are_three_parts() -> None:
    """What was seen: three titled forms, two pages, two pages and one, read as one form."""
    assert joined(
        by_model(GENERAL, title="commercial promissory note"),
        by_model(GENERAL),
        by_model(GENERAL, title="disbursement request and authorization"),
        by_model(GENERAL),
        by_model(GENERAL, title="notice of final agreement"),
    ) == [(1, 2, GENERAL, MODEL), (3, 4, GENERAL, MODEL), (5, 5, GENERAL, MODEL)]


def test_a_page_with_no_title_goes_on_when_the_model_gave_it_the_type_of_the_page_before() -> None:
    """The model's own word counts, before the gate: it calls a note a loan application on
    every page of it, the gate makes each a general form, and they are still one form."""
    note = by_model(GENERAL, said=LOAN, title="commercial promissory note", made_general=True)
    later = by_model(GENERAL, said=LOAN, made_general=True)
    assert joined(note, later, by_model(GENERAL, title="delivery receipt")) == [
        (1, 2, GENERAL, MODEL),
        (3, 3, GENERAL, MODEL),
    ]
    # Q6 (J1; owner, 2026-12-06): a page with no title kept as the same type goes on,
    # whatever the model called it.
    assert joined(note, by_model(GENERAL)) == [(1, 2, GENERAL, MODEL)]


def test_a_form_a_model_placed_by_its_title_keeps_its_later_pages() -> None:
    """What the measurement found: an application with a word before its title lost its
    second page to the general form after it."""
    application = by_model(LOAN, title="example bank loan application")
    second = by_model(GENERAL, said=LOAN, made_general=True)  # no title on it: made general
    notice = by_model(GENERAL, title="credit report authorization")
    assert joined(application, second, notice) == [(1, 2, LOAN, MODEL), (3, 3, GENERAL, MODEL)]


def test_the_same_title_on_the_next_page_goes_on_and_a_new_title_does_not() -> None:
    same = by_model(GENERAL, title="service agreement")
    assert joined(same, same) == [(1, 2, GENERAL, MODEL)]
    assert joined(same, by_model(GENERAL, title="service agreement addendum two")) == [
        (1, 1, GENERAL, MODEL),
        (2, 2, GENERAL, MODEL),
    ]


def test_pages_with_no_usable_answer_are_one_general_form_as_before() -> None:
    lost = split.Placed(GENERAL, MODEL, confidence=0.0)
    assert joined(lost, lost, lost) == [(1, 3, GENERAL, MODEL)]


def test_a_page_a_rule_placed_starts_and_goes_on_as_before() -> None:
    assert joined(
        by_rule(LOAN, title="loan application"),
        by_rule(LOAN, starts=False),
        by_rule("paystub"),
        by_rule("paystub"),
    ) == [(1, 2, LOAN, RULE), (3, 3, "paystub", RULE), (4, 4, "paystub", RULE)]


def test_an_attached_heading_after_a_page_a_rule_placed_starts_a_new_form() -> None:
    """Owner, 2026-12-03: a title the word list refuses ("Schedule", "Exhibit" and the rest)
    on a page that follows a page placed by rule, such as an audit trail, starts a new form.
    It never joins the page before it, whatever type the model gave it."""
    trail = by_rule(AUDIT, title="audit trail")
    for said in (GENERAL, AUDIT, LOAN):
        schedule = by_model(GENERAL, said=said, attached=True, made_general=said != GENERAL)
        assert joined(trail, schedule) == [(1, 1, AUDIT, RULE), (2, 2, GENERAL, MODEL)], said
    application = by_rule(LOAN, title="loan application")
    schedule = by_model(GENERAL, said=LOAN, attached=True, made_general=True)
    assert joined(application, schedule) == [(1, 1, LOAN, RULE), (2, 2, GENERAL, MODEL)]


def test_an_attached_heading_after_a_page_a_model_placed_stays_with_its_document() -> None:
    contract = by_model(GENERAL, title="installment sale contract")
    schedule = by_model(GENERAL, attached=True)
    assert joined(contract, by_model(GENERAL), schedule) == [(1, 3, GENERAL, MODEL)]


def test_a_later_page_of_an_audit_trail_goes_on_and_another_kind_of_page_does_not() -> None:
    trail = by_rule(AUDIT, title="audit trail")
    # The trail's second page: the model says audit trail, it has no title, the gate makes
    # it general, and it is still the trail.
    assert joined(trail, by_model(GENERAL, said=AUDIT, made_general=True)) == [(1, 2, AUDIT, MODEL)]
    # A page the model calls a general form, with no title, is not the trail.
    assert joined(trail, by_model(GENERAL)) == [(1, 1, AUDIT, RULE), (2, 2, GENERAL, MODEL)]


# --- Through the step -----------------------------------------------------------------------------


def answers(given: dict[int, tuple[str, str]]) -> Any:
    def assign(call: Call) -> dict[str, Any]:
        return {
            "pages": [
                {"page": n, "form_type": given[n][0], "confidence": 0.9, "evidence": given[n][1]}
                for n in call.pages
            ]
        }

    return assign


THREE_FORMS = (
    ["COMMERCIAL PROMISSORY NOTE", "Note No: TEST-T201", "Borrower: Cal Testperson"],
    ["payment under this Note is made in lawful money", "Guarantor: Dee Testperson"],
    ["DISBURSEMENT REQUEST AND AUTHORIZATION", "Request No: TEST-T203"],
    ["funds are released only when every condition is met", "Wire reference: TEST-W204"],
    ["NOTICE OF FINAL AGREEMENT", "Agreement reference: TEST-T205"],
)
THREE_FORMS_GIVEN = {
    1: (LOAN, "COMMERCIAL PROMISSORY NOTE"),  # the model's own word for a note, as measured
    2: (LOAN, ""),
    3: (GENERAL, "DISBURSEMENT REQUEST AND AUTHORIZATION"),
    4: (GENERAL, ""),
    5: (GENERAL, "NOTICE OF FINAL AGREEMENT"),
}


@requires_db
def test_the_step_finds_three_forms_where_it_found_one_and_counts_the_titles(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, untitled(*THREE_FORMS))
    models = FakeModels(answers={TOOL: answers(THREE_FORMS_GIVEN)})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert parts(w, doc_id) == [
        (1, 1, 2, GENERAL, "model", 0.9),
        (1, 3, 4, GENERAL, "model", 0.9),
        (1, 5, 5, GENERAL, "model", 0.9),
    ]
    assert detail(w, doc_id, "split") == {
        "parts": 3,
        "pages_by_rule": 0,
        "pages_by_model": 5,
        "pages_made_general": 2,
        "pages_titled": 3,
        "model_calls": 1,
        "model_retries": 0,
        "answers_refused": {},  # Q7 to Q10 (owner, 2026-12-06)
        "review": [],
    }
    # Each form is read by its own call, with its own pages.
    read = [tuple(call.pages) for call in models.of("record_general_form")]
    assert sorted(read) == [(1, 2), (3, 4), (5,)]


@requires_db
def test_a_schedule_after_an_audit_trail_is_a_form_of_its_own_through_the_step(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The owner's case: the audit trail is placed by rule, and the page after it is headed
    as a schedule. It must not become part of the trail."""
    package = make._package(make.NOTE, "Package T", "Ana Testperson", "TEST-T")
    schedule = ["SCHEDULE A - PAYMENT SCHEDULE", "Payment 1 Due May 7, 2026 $455.00"]
    doc_id, b, job = start(w, make.pdf([*package, schedule], seed="split-titles-schedule"))
    # The model's worst answer for it: the type of the page before, the trail's own.
    models = FakeModels(answers={TOOL: answers({4: (AUDIT, "SCHEDULE A - PAYMENT SCHEDULE")})})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    [call] = models.of(TOOL)
    assert list(call.pages) == [4]
    assert parts(w, doc_id) == [
        (1, 1, 1, LOAN, "rule", None),
        (1, 2, 2, "paystub", "rule", None),
        (1, 3, 3, AUDIT, "rule", None),
        (1, 4, 4, GENERAL, "model", 0.9),
    ]
    # The trail's call was shown the trail's page and not the schedule.
    [trail] = models.of("record_signing")
    assert list(trail.pages) == [3]


@requires_db
def test_process_again_splits_afresh_and_reuses_no_earlier_split(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """What makes it so: the split step runs in every attempt and asks the model again; its
    rows carry their attempt; and the worker can read no part back, so there is nothing of
    an earlier attempt for it to reuse. Only the text is reused."""
    doc_id, b, job = start(w, untitled(*THREE_FORMS))
    no_titles = {n: (GENERAL, "") for n in THREE_FORMS_GIVEN}
    first = FakeModels(answers={TOOL: answers(no_titles)})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=first)
    assert worker_run.run(job, deps) == "continue"
    assert parts(w, doc_id) == [(1, 1, 5, GENERAL, "model", 0.9)]

    second_job = again(w, b, doc_id, 2)
    second = FakeModels(answers={TOOL: answers(THREE_FORMS_GIVEN)})
    deps = deps_for(w, second_job, b.tenant_id, tmp_path, engines, models=second)
    assert worker_run.run(second_job, deps) == "continue"
    # The text was reused, and the pages were asked about again all the same.
    assert detail(w, doc_id, "text", attempt=2)["reused"] is True
    assert len(second.of(TOOL)) == 1
    assert parts(w, doc_id) == [
        (1, 1, 5, GENERAL, "model", 0.9),  # the first attempt's row, as it was
        (2, 1, 2, GENERAL, "model", 0.9),
        (2, 3, 4, GENERAL, "model", 0.9),
        (2, 5, 5, GENERAL, "model", 0.9),
    ]
    assert detail(w, doc_id, "split", attempt=2)["parts"] == 3


def test_the_worker_has_no_way_to_read_an_earlier_split() -> None:
    """Nothing in the step selects from `document_parts`: it only inserts."""
    source = Path(split.__file__).read_text(encoding="utf-8")
    assert "INSERT INTO assay.document_parts" in source
    assert re.search(r"FROM\s+assay\.document_parts", source) is None
