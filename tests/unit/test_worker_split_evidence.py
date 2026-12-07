"""A specific form type needs evidence (owner, 2026-12-03).

On one of the owner's documents a payment authorization was a general form one day and a
"Loan application" the next, and a wrong specific type loses values. The model now gives,
with any type but a general form, the page's own title line; the step keeps the type only if
that evidence is on the page as a title. Measured twice on made-up pages before it was
applied (`scripts/check_extraction_tools.py --split`): a wrong specific type in 54 of 130
answers before, in none after; no true type lost.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import MAX_EVIDENCE_CHARS, PageAssignments
from assay_workers.worker import run as worker_run
from assay_workers.worker import split
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    parts,
    untitled,
    w,
)
from tests.unit.test_worker_step6 import deps_for

TOOL = "assign_pages_with_evidence"
LOAN, STUB, IDENT, GENERAL = "loan_application", "paystub", "id_document", "general_form"
SENTENCE = "Thank you for your loan application."
NO_STOP = "We received your loan application"
EARNINGS = "STATEMENT OF EARNINGS AND DEDUCTIONS"
AUTHORIZATION = "AUTHORIZATION FOR AUTOMATIC LOAN PAYMENTS"


def test_the_tool_and_the_words_are_the_measured_ones() -> None:
    assert split.TOOL.name == TOOL
    assert split.TOOL.description == (
        "Record which kind of form each page belongs to, and the title that shows it."
    )
    fields = split.TOOL.schema["properties"]["pages"]["items"]
    assert set(fields["properties"]) == {"page", "form_type", "confidence", "evidence"}
    assert set(fields["required"]) == {"page", "form_type", "confidence", "evidence"}
    for words in (
        "- loan_application: a form a person fills in to apply for a loan or for credit. A "
        "note, an authorization, a disclosure, an agreement, a notice or a letter about a loan "
        "is not an application.\n",
        "- paystub: a pay statement or earnings statement from an employer. A letter about pay "
        "or employment is not one.\n",
        "- id_document: a driver's licence, passport or other identity document itself.\n",
        "- general_form: any other page, and any page whose own title does not name one of the "
        "forms above.\n",
        "For every type but general_form, also give evidence: the page's own title line that "
        "names the form, copied exactly as the page writes it. A page with no such line is a "
        "general_form, unless it has no title of its own and continues the form on the page "
        "before it: such a page takes that form's type, with an empty evidence.\n",
        "For general_form, give as evidence the page's own title line, copied exactly as the "
        "page writes it, if the page begins a document with a title of its own. Give an empty "
        "evidence for a page that has no title of its own and continues the document on the "
        "page before it.\n",
        "These are not titles: a section, article or clause heading inside a document; the "
        "heading of a schedule, exhibit, table or signature page that belongs to the document "
        "before it; a notice, header or footer line that repeats from page to page; a page "
        "number.\n",
    ):
        assert words in split.INSTRUCTIONS


@pytest.mark.parametrize(
    ("shown", "form_type", "evidence", "kept"),
    [
        # A whole line of the page with the type's own title words.
        ("x\nExample Bank Loan Application\ny", LOAN, "Example Bank Loan Application", LOAN),
        ("Employee Pay Stub", STUB, "employee  pay stub", STUB),
        ("CERTIFICATE OF COMPLETION", "audit_trail", "Certificate of Completion", "audit_trail"),
        # The three title forms the rules do not hold.
        ("MORTGAGE APPLICATION", LOAN, "MORTGAGE APPLICATION", LOAN),
        ("REQUEST FOR A PERSONAL LOAN", LOAN, "REQUEST FOR A PERSONAL LOAN", LOAN),
        (EARNINGS, STUB, EARNINGS, STUB),
        # Part of a short line that is written as a title.
        ("State of Example DRIVER LICENSE", IDENT, "DRIVER LICENSE", IDENT),
        # Not on the page, or no evidence.
        ("Example Bank Loan Application", LOAN, "Loan Application Form", GENERAL),
        ("Example Bank Loan Application", LOAN, "", GENERAL),
        ("Example Bank Loan Application", LOAN, "   ", GENERAL),
        # A line with none of the type's title words, or with another type's.
        ("PROMISSORY NOTE", LOAN, "PROMISSORY NOTE", GENERAL),
        (AUTHORIZATION, LOAN, AUTHORIZATION, GENERAL),
        ("Request for Loan Payoff Statement", LOAN, "Request for Loan Payoff Statement", GENERAL),
        ("Employee Pay Stub", LOAN, "Employee Pay Stub", GENERAL),
        # Part of a sentence about a loan application: with or without its full stop.
        (SENTENCE, LOAN, "loan application", GENERAL),
        (NO_STOP, LOAN, "loan application", GENERAL),
        # Part of a word, or words apart.
        ("State of Example DRIVER LICENSE", IDENT, "RIVER LICENSE", GENERAL),
        ("State of Example DRIVER LICENSE", IDENT, "State LICENSE", GENERAL),
        # A general form stays one.
        ("Example Bank Loan Application", GENERAL, "Example Bank Loan Application", GENERAL),
    ],
)  # fmt: skip
def test_a_specific_type_is_kept_only_with_evidence_that_is_on_the_page_as_a_title(
    shown: str, form_type: str, evidence: str, kept: str
) -> None:
    assert split.kept_type(shown, form_type, evidence) == kept


def test_a_short_line_is_at_most_sixty_characters() -> None:
    assert split.SHORT_TITLE_CHARS == 60
    sixty = "Department of Example Motor Vehicles Official Driver License"
    assert len(sixty) == 60
    assert split.kept_type(sixty, IDENT, "Driver License") == IDENT
    longer = "Department of Example Motor Vehicles Official Drivers License"
    assert len(longer) == 61
    assert split.kept_type(longer, IDENT, "Drivers License") == GENERAL
    # Quoted whole, a long title line still counts.
    assert split.kept_type(longer, IDENT, longer) == IDENT


def test_what_the_gate_still_lets_pass_is_known() -> None:
    """Accepted limits, held here so that they are known: a sentence about a form, quoted
    whole; and a short line in a title's shape that holds the words and names something
    else. In 130 measured answers the model gave neither."""
    for line in (SENTENCE, NO_STOP, "Loan Application Status Notice"):
        assert split.kept_type(line, LOAN, line) == LOAN


def test_the_evidence_words_have_bounded_repeats_only_and_the_rules_place_no_such_page() -> None:
    for pattern in split.EVIDENCE_TITLES.values():
        assert "*" not in pattern.pattern and "+" not in pattern.pattern
        assert ",}" not in pattern.pattern
    for title in ("MORTGAGE APPLICATION", "REQUEST FOR A PERSONAL LOAN", "STATEMENT OF EARNINGS"):
        assert split.title_of(split.heading_of(title)) is None


def test_long_evidence_does_not_refuse_an_answer() -> None:
    entry = {"page": 1, "form_type": LOAN, "confidence": 0.9}
    answer = {"pages": [entry | {"evidence": "x" * MAX_EVIDENCE_CHARS}]}
    assert PageAssignments.model_validate(answer).pages[0].form_type == LOAN
    placed = split._check({1: "MORTGAGE APPLICATION"}, answer)
    assert placed[1].form_type == GENERAL and placed[1].made_general
    assert MAX_EVIDENCE_CHARS == split.MODEL_PAGE_CHARS


@requires_db
def test_a_type_with_no_title_on_the_page_becomes_a_general_form_and_is_counted(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    body = untitled(
        ["AUTHORIZATION FOR AUTOMATIC LOAN PAYMENTS", "Borrower: Gil Testperson"],
        ["MORTGAGE APPLICATION", "Applicant: Ben Testperson"],
        ["State of Example DRIVER LICENSE", "Name: Fay Sampleperson"],
    )
    doc_id, b, job = start(w, body)
    given = {
        1: (LOAN, "AUTHORIZATION FOR AUTOMATIC LOAN PAYMENTS"),  # a line, but no title of one
        2: (LOAN, "MORTGAGE APPLICATION"),
        3: (IDENT, "DRIVER LICENSE"),  # part of its title line
    }

    def assign(call: Call) -> dict[str, Any]:
        return {
            "pages": [
                {"page": n, "form_type": given[n][0], "confidence": 0.9, "evidence": given[n][1]}
                for n in call.pages
            ]
        }

    models = FakeModels(answers={TOOL: assign})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    [call] = models.of(TOOL)
    assert list(call.pages) == [1, 2, 3]
    assert parts(w, doc_id) == [
        (1, 1, 1, GENERAL, "model", 0.9),
        (1, 2, 2, LOAN, "model", 0.9),
        (1, 3, 3, IDENT, "model", 0.9),
    ]
    # Counted, and no reason for review: a general form is the safe reading.
    assert detail(w, doc_id, "split") == {
        "parts": 3,
        "pages_by_rule": 0,
        "pages_by_model": 3,
        "pages_made_general": 1,
        "pages_titled": 3,
        "model_calls": 1,
        "model_retries": 0,
        "answers_refused": {},  # Q7 to Q10 (owner, 2026-12-06)
        "review": [],
    }
    # The authorization is read with the general form's tool, not the loan application's.
    assert len(models.of("record_general_form")) == 1
    assert len(models.of("record_loan_application")) == 1
