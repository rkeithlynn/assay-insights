"""The extract step's instructions say never to work a value out, and to record a value only
under a name it matches (owner, 2026-12-01).

Seen on the owner's own document: a loan term in months that no page prints, worked out from
two dates. The grounding check flagged it, rightly; the instructions had never said not to.
The wording was measured on made-up pages before it was applied
(`scripts/check_extraction_tools.py --wording`): a term worked out from two dates went from
10 answers of 10 to none, a monthly payment returned as a monthly income from 9 of 10 to
none, and a printed term stayed a plain number.

These tests hold the words. What a model does with them is a measurement, not a test.
"""

from __future__ import annotations

from assay_schemas.extraction import FORMS
from assay_workers.worker import ask, extract, signers, split

NEVER_WORK_OUT = (
    "Record a value only if a page prints that value itself. Never work a value out: do not "
    "calculate one from other values (a length of time from two dates, a total from its "
    "parts, an age from a date of birth), do not convert one into another unit (years into "
    "months, a yearly amount into a monthly one), and do not put one together from pieces "
    "printed in different places."
)
ACROSS_LINES = (
    "A value printed across consecutive lines, such as an address, is one printed value: "
    "record it whole."
)
ONLY_WORKED_OUT = (
    "If the pages print only what a value could be worked out from, leave that name out."
)
UNDER_ITS_NAME = (
    "Record a value only under a name it matches. If no name fits what the page prints, "
    "leave that value out: a monthly payment is not a monthly income."
)
TERM_NOTE = (
    "- loan_term_months: the loan's term in months, as a whole number (360 where the page "
    "says 360 months), only where a page states the term itself. If the page states the term "
    "only in another unit, write it with that unit as the page does (30 years). If no page "
    "states a term, leave it out. A loan date and a maturity date are not a stated term"
)


def test_every_forms_instructions_say_never_to_work_a_value_out() -> None:
    for spec in FORMS.values():
        said = extract.instructions(spec)
        for sentence in (NEVER_WORK_OUT, ACROSS_LINES, ONLY_WORKED_OUT, UNDER_ITS_NAME):
            assert said.count(sentence) == 1, (spec.form_type, sentence[:40])
        # In this order, after "never guess" and before how a value is written.
        places = [
            said.index("Never guess a value"),
            said.index(NEVER_WORK_OUT),
            said.index(ACROSS_LINES),
            said.index(ONLY_WORKED_OUT),
            said.index(UNDER_ITS_NAME),
            said.index("Write a date as YYYY-MM-DD"),
        ]
        assert places == sorted(places)


def test_a_value_printed_across_lines_is_still_one_printed_value() -> None:
    """The owner's condition on the wording: "do not put one together from pieces" must not
    cost an address printed on two lines. Measured: never left out, of 40 answers."""
    said = extract.instructions(FORMS["loan_application"])
    pieces = said.index("do not put one together from pieces printed in different places")
    assert pieces < said.index(ACROSS_LINES) < said.index(ONLY_WORKED_OUT)


def test_the_loan_terms_note_keeps_months_a_number_and_says_what_is_no_term() -> None:
    said = extract.instructions(FORMS["loan_application"]).splitlines()
    assert TERM_NOTE in said
    note = extract.FIELD_NOTES["loan_application"]["loan_term_months"]
    # A term printed in months stays a plain number (an earlier note, "record it as the page
    # writes it", made the model write "360 months" in 12 answers of 30).
    assert "as a whole number (360 where the page says 360 months)" in note
    assert "record it as the page writes it" not in note
    # Another unit is kept as the page writes it: the stored form's own rule, a note.
    assert "write it with that unit as the page does (30 years)" in note
    # Two dates are not a term.
    assert note.endswith("A loan date and a maturity date are not a stated term")
    # No other form has a term, and no other note of this form changed.
    assert extract.FIELD_NOTES["loan_application"]["applicant_name"] == "the borrower or applicant"
    assert "loan_term_months" not in {
        name for form, notes in extract.FIELD_NOTES.items() if form != "loan_application"
        for name in notes
    }  # fmt: skip


def test_the_other_steps_instructions_and_the_fixed_rules_are_as_they_were() -> None:
    """Only the forms' instructions changed: the page-assignment and audit-trail steps have
    their own, and the rules every system prompt begins with are untouched."""
    for other in (split.INSTRUCTIONS, signers.INSTRUCTIONS, ask.DATA_RULES):
        assert "Never work a value out" not in other
        assert "a name it matches" not in other
    assert "never guess or invent one" in ask.DATA_RULES


def test_the_issuing_authority_has_a_note_that_says_what_it_is() -> None:
    """Measured before it was applied (owner, 2026-12-01): on a made-up identity document
    that prints the authority as a bare line, it was returned in 1 answer of 10 without the
    note and in 10 of 10 with it; with a label on the page, 10 of 10 either way. No other
    printed value was left out."""
    note = "the state, country or agency that issued the document"
    assert extract.FIELD_NOTES["id_document"]["issuing_authority"] == note
    said = extract.instructions(FORMS["id_document"]).splitlines()
    assert f"- issuing_authority: {note}" in said
    # The other two notes of the form are as they were.
    assert extract.FIELD_NOTES["id_document"]["document_type"] == (
        "what kind of identity document it is"
    )
    assert extract.FIELD_NOTES["id_document"]["document_number"] == (
        "the licence, passport or ID number"
    )
