"""Two changes to the split (owner, 2026-12-05). Made-up pages; no call is made.

1. **A page with no title whose kept type is the part's goes on**, whatever the model called
   the two pages (`joining`: `no_title_same_kept_type`). Before, the types the model *said*
   were compared, so a page it called an application (kept as a general form by the
   title-word gate) and an untitled general page after it were two parts, both general.
   **And the page's evidence says why the gate did not keep a type** (`kept_why`,
   `split.gate_verdict`): a code of its own, never a word of the page. No existing code
   changed its meaning.
2. **An audit trail's last rows on a page of their own are placed by rule**
   (`split.trail_goes_on`, rule code `trail_continuation`): no model is asked, and the
   signers step reads the page with the trail. A page of another form straight after a
   trail, however much of it is dates and times, is not taken for the trail.
"""

from __future__ import annotations

import time
from typing import Any, get_args

import pytest

from assay_schemas import evidence as shapes
from assay_schemas.evidence import STARTS_A_PART, PageSplitEvidence
from assay_schemas.extraction import FormType
from assay_workers.worker import placed, split

LOAN, AUDIT, GENERAL, PAYSTUB = "loan_application", "audit_trail", "general_form", "paystub"
RULE, MODEL = "rule", "model"


def by_model(form: str, said: str | None = None, title: str | None = None, **more: Any) -> Any:
    return split.Placed(form, MODEL, confidence=0.9, said=said or form, title=title, **more)


def by_rule(form: str, *, starts: bool = True, rule: str = "title") -> Any:
    return split.Placed(form, RULE, starts=starts, rule=rule)


def parts(*pages: Any) -> list[tuple[int, int, str]]:
    found = split.parts_of(dict(enumerate(pages, 1)), len(pages))
    return [(p.start_page, p.end_page, p.form_type) for p in found]


def joined(*pages: Any) -> list[str]:
    found = split.parts_of(dict(enumerate(pages, 1)), len(pages))
    return [entry["joined"] for part in found for entry in part.evidence]


# --- 1. The kept type joins -----------------------------------------------------------------


def test_two_pages_kept_as_the_same_type_are_one_part_whatever_the_model_called_them() -> None:
    """The owner's case: the model called page 1 an application, the gate kept it as a
    general form, and it called the untitled page 2 a general form."""
    pages = (
        by_model(GENERAL, said=LOAN, title="promissory note", made_general=True),
        by_model(GENERAL),
    )
    assert parts(*pages) == [(1, 2, GENERAL)]
    assert joined(*pages) == ["first_page", "no_title_same_kept_type"]
    # And the other way about: called general, then called an application and kept general.
    pages = (by_model(GENERAL, title="a note"), by_model(GENERAL, said=LOAN, made_general=True))
    assert parts(*pages) == [(1, 2, GENERAL)]
    assert joined(*pages)[1] == "no_title_same_kept_type"


def test_a_page_kept_as_another_type_still_begins_a_part() -> None:
    pages = (by_model(PAYSTUB, title="pay stub"), by_model(GENERAL))
    assert parts(*pages) == [(1, 1, PAYSTUB), (2, 2, GENERAL)]
    assert joined(*pages) == ["first_page", "other_type"]
    # After a page a rule placed as a specific form too.
    pages = (by_rule(LOAN), by_model(GENERAL))
    assert parts(*pages) == [(1, 1, LOAN), (2, 2, GENERAL)]
    assert joined(*pages)[1] == "other_type"


def test_a_page_with_its_own_title_still_begins_a_part_whatever_type_it_keeps() -> None:
    pages = (by_model(GENERAL, said=LOAN, title="a note"), by_model(GENERAL, title="a receipt"))
    assert parts(*pages) == [(1, 1, GENERAL), (2, 2, GENERAL)]
    assert joined(*pages)[1] == "own_title"


def test_no_existing_code_changed_its_meaning() -> None:
    """Each code that existed before answers for the case it always answered for."""
    same_said = (by_model(GENERAL, title="a note"), by_model(GENERAL))
    assert joined(*same_said)[1] == "no_title_same_type"
    said_alike = (
        by_model(GENERAL, said=LOAN, title="a note", made_general=True),
        by_model(GENERAL, said=LOAN, made_general=True),
    )
    assert joined(*said_alike)[1] == "no_title_same_type"
    assert joined(by_rule(LOAN), by_rule(LOAN, starts=False, rule="numbered_page"))[1] == (
        "rule_continues"
    )
    assert joined(by_model(PAYSTUB, title="x"), by_model(PAYSTUB))[1] == "same_type"
    assert joined(by_model(GENERAL, title="x"), by_model(GENERAL, title="x"))[1] == "same_title"
    # The new code is one that goes on, and is in the list.
    assert "no_title_same_kept_type" in get_args(shapes.JoinedCode)
    assert "no_title_same_kept_type" not in STARTS_A_PART


def test_the_new_code_never_disagrees_with_the_rule_it_reports() -> None:
    kinds = (GENERAL, LOAN, PAYSTUB)
    for kept_before in kinds:
        for said_before in kinds:
            for kept in kinds:
                for said in kinds:
                    before = by_model(kept_before, said=said_before, title="t")
                    here = by_model(kept, said=said)
                    goes_on, code = split.joining(here, before, kept_before, "t", said_before)
                    assert goes_on is split.continues(here, before, kept_before, "t", said_before)
                    assert goes_on is (code not in STARTS_A_PART)
                    if code == "no_title_same_kept_type":
                        assert kept == kept_before == GENERAL and said != said_before


# --- The gate's own evidence ---------------------------------------------------------------------

PAGE = "\n".join(
    [
        "Example Lending Company",
        "Loan Application Summary",
        "We received your loan application on the date below.",
        "Borrower: Ada Testperson",
    ]
)


@pytest.mark.parametrize(
    ("form", "quote", "why"),
    [
        # Kept: the whole line, or part of a line that is written as a title.
        (LOAN, "Loan Application Summary", None),
        (LOAN, "Loan Application", None),
        # A general form needs no evidence, and has none refused.
        (GENERAL, "", None),
        (GENERAL, "anything at all", None),
        (LOAN, "", "no_evidence_given"),
        (LOAN, "   ", "no_evidence_given"),
        # No line of the page shown names a paystub.
        (PAYSTUB, "Example Lending Company", "no_line_names_the_type"),
        # A line names the type; the quote is another line, or is on no line.
        (LOAN, "Borrower: Ada Testperson", "evidence_not_that_line"),
        (LOAN, "Uniform Residential Loan Application", "evidence_not_that_line"),
        # Part of a sentence about the form: the line is not written as a title.
        (LOAN, "your loan application", "part_of_a_line_not_a_title"),
    ],
)
def test_why_the_gate_did_not_keep_a_type_is_one_fixed_code(
    form: str, quote: str, why: str | None
) -> None:
    assert split.gate_verdict(PAGE, form, quote) == why
    # The code never disagrees with the gate it reports.
    assert (split.kept_type(PAGE, form, quote) == form) is (why is None)
    assert why is None or why in get_args(shapes.KeptWhy)


def test_a_models_answer_carries_why_its_type_was_not_kept_and_the_evidence_shows_it() -> None:
    given = {
        "pages": [
            {"page": 1, "form_type": LOAN, "confidence": 0.9, "evidence": "your loan application"},
            {"page": 2, "form_type": LOAN, "confidence": 0.9, "evidence": "Loan Application"},
            {"page": 3, "form_type": GENERAL, "confidence": 0.9, "evidence": ""},
        ]
    }
    found = split._check({1: PAGE, 2: PAGE, 3: "Terms and conditions"}, given)
    assert [(p.form_type, p.made_general, p.kept_why) for p in found.values()] == [
        (GENERAL, True, "part_of_a_line_not_a_title"),
        (LOAN, False, None),
        (GENERAL, False, None),
    ]
    entries = [e for part in split.parts_of(found, 3) for e in part.evidence]
    assert [(e["said"], e["kept"], e["kept_why"]) for e in entries] == [
        (LOAN, GENERAL, "part_of_a_line_not_a_title"),
        (LOAN, LOAN, None),
        (GENERAL, GENERAL, None),
    ]
    # No word of the page or of the quote is in any entry.
    for entry in entries:
        for value in entry.values():
            assert not isinstance(value, str) or value in ALL_CODES, value


ALL_CODES = frozenset(
    code
    for kind in (
        shapes.PlacedBy,
        shapes.RuleCode,
        shapes.TitleCode,
        shapes.JoinedCode,
        shapes.KeptWhy,
        FormType,
    )
    for code in get_args(kind)
)


def test_the_new_key_holds_a_fixed_code_or_nothing_and_an_older_record_is_still_accepted() -> None:
    base = {"page": 1, "placed_by": "model", "kept": GENERAL, "starts_part": True}
    base["joined"] = "first_page"
    for code in get_args(shapes.KeptWhy):
        assert PageSplitEvidence.model_validate(base | {"kept_why": code}).kept_why == code
    # A record stored before the key existed has none, and reads as nothing.
    assert PageSplitEvidence.model_validate(base).kept_why is None
    assert shapes.split_evidence([base]) == [PageSplitEvidence.model_validate(base).model_dump()]
    for text in ("Loan Application Summary", "", "kept", 3, True):
        with pytest.raises(ValueError):
            PageSplitEvidence.model_validate(base | {"kept_why": text})
    assert set(get_args(shapes.KeptWhy)) == {
        "no_evidence_given",
        "no_line_names_the_type",
        "evidence_not_that_line",
        "part_of_a_line_not_a_title",
    }


def test_a_page_a_rule_placed_or_with_no_answer_has_no_gate_code() -> None:
    no_answer = split.Placed(GENERAL, MODEL, confidence=0.0, no_answer=True, kept_why="x")
    found = split.parts_of({1: by_rule(LOAN), 2: no_answer}, 2)
    assert [e["kept_why"] for part in found for e in part.evidence] == [None, None]


# --- 2. An audit trail's last rows on a page of their own -----------------------------------------

NOTICE = "Signed electronically through Example Sign. Keep this copy for your records."
FOOTER = "Example Sign - document 00000000-0000-0000-0000-000000000046"
TRAIL = "\n".join(
    [
        NOTICE,
        "AUDIT TRAIL",
        "History",
        "11/20/2026",
        "09:01:12 AM EST",
        "Sent",
        "192.0.2.44",
        "Sent for signature to Kai Testperson",
        "11/20/2026",
        "09:17:05 AM EST",
        "Signed",
        "198.51.100.7",
        "Signed by Kai Testperson",
        FOOTER,
    ]
)
LAST_ROWS = "\n".join(
    [
        NOTICE,
        "11/20/2026",
        "02:33:49 PM EST",
        "Completed",
        "The document has been completed.",
        "11/20/2026",
        "02:33:50 PM EST",
        "Sent",
        "192.0.2.44",
        "Sent completed document to Kai Testperson",
        FOOTER,
    ]
)


def rules(*pages: str) -> dict[int, Any]:
    return split.by_rules(placed._Texts(len(pages), lambda n: pages[n - 1]))


def test_the_trails_last_rows_on_their_own_page_go_on_from_the_trail_by_rule() -> None:
    assert split.trail_goes_on(LAST_ROWS, TRAIL)
    found = rules("LOAN APPLICATION\nBorrower: A", TRAIL, LAST_ROWS)
    assert set(found) == {1, 2, 3}  # no page is left for a model
    here = found[3]
    assert (here.form_type, here.method, here.rule, here.starts) == (
        AUDIT,
        RULE,
        "trail_continuation",
        False,
    )
    made = split.parts_of(found, 3)
    assert [(p.start_page, p.end_page, p.form_type, p.method) for p in made] == [
        (1, 1, LOAN, RULE),
        (2, 3, AUDIT, RULE),
    ]
    entry = made[1].evidence[1]
    assert (entry["placed_by"], entry["rule"], entry["joined"], entry["starts_part"]) == (
        "rule",
        "trail_continuation",
        "rule_continues",
        False,
    )
    assert "trail_continuation" in get_args(shapes.RuleCode)


def test_a_third_page_of_rows_goes_on_from_the_second() -> None:
    found = rules(TRAIL, LAST_ROWS, LAST_ROWS)
    assert [found[n].rule for n in (2, 3)] == ["trail_continuation"] * 2


def without(text: str, *lines: str) -> str:
    return "\n".join(line for line in text.split("\n") if line not in lines)


@pytest.mark.parametrize(
    ("page", "why"),
    [
        # Another form, mostly dates and times: its heading stands above its first date.
        (LAST_ROWS.replace(NOTICE, NOTICE + "\nSITE VISIT LOG"), "a heading of its own"),
        # Rows of other days than the trail's.
        (LAST_ROWS.replace("11/20/2026", "11/23/2026"), "dates the trail does not have"),
        # An amount of money anywhere.
        (LAST_ROWS + "\nFee paid: $25.00", "money"),
        # No date with its time under it: the time is on the date's line, or is missing.
        (without(LAST_ROWS, "02:33:49 PM EST", "02:33:50 PM EST"), "no row"),
        (LAST_ROWS.replace("11/20/2026\n02:33:49 PM EST", "Completed at 02:33:49 PM EST"), "no"),
        # More of its own than a row has.
        (
            LAST_ROWS.replace(
                "The document has been completed.",
                "\n".join(f"A line of its own, number {n}" for n in range(8)),
            ),
            "too many lines of its own",
        ),
        # Nothing but lines the trail also has.
        (NOTICE + "\n" + FOOTER, "no row at all"),
        ("", "no text"),
    ],
)
def test_a_page_that_is_not_the_trails_last_rows_is_not_taken_for_it(page: str, why: str) -> None:
    assert not split.trail_goes_on(page, TRAIL), why
    found = rules(TRAIL, page)
    assert found.get(2) is None or found[2].rule != "trail_continuation"


def test_the_counter_example_goes_to_the_model_and_is_a_form_of_its_own() -> None:
    """A page straight after a trail that is mostly dates and times and belongs to another
    form: no rule places it, and the model's answer makes it a part of its own."""
    log = "\n".join(
        [
            NOTICE,
            "SITE VISIT LOG",
            "11/23/2026",
            "10:00 AM EST",
            "Walk-through with the appraiser",
            "11/24/2026",
            "02:30 PM EST",
            "Photographs of the exterior",
            FOOTER,
        ]
    )
    found = rules(TRAIL, log)
    assert set(found) == {1}
    found[2] = by_model(GENERAL, title="site visit log")
    assert [(p.start_page, p.end_page, p.form_type) for p in split.parts_of(found, 2)] == [
        (1, 1, AUDIT),
        (2, 2, GENERAL),
    ]


def test_only_a_page_straight_after_a_trail_a_rule_placed_is_looked_at() -> None:
    # After a loan application the same rows are no trail's.
    assert 2 not in rules("LOAN APPLICATION\n11/20/2026\nBorrower: A", LAST_ROWS)
    # After a page no rule placed, neither.
    assert 2 not in rules("Terms that no rule knows\n11/20/2026", LAST_ROWS)


@pytest.mark.parametrize(
    "date",
    ["11/20/2026", "2026-11-20", "20.11.2026", "Nov 20, 2026", "November 20, 2026", "20 Nov 2026"],
)
@pytest.mark.parametrize(
    "clock", ["14:33", "14:33:49", "02:33 PM", "02:33:49 PM EST", "2:33 p.m.", "14:33:49 UTC"]
)
def test_the_ways_a_row_writes_its_date_and_its_time(date: str, clock: str) -> None:
    trail = f"AUDIT TRAIL\n{date}\n09:00\nSent"
    assert split.trail_goes_on(f"{date}\n{clock}\nCompleted", trail)
    # A date with anything else on its line is not a row's date, and a time neither.
    assert not split.trail_goes_on(f"{date} Completed\n{clock}", trail)
    assert not split.trail_goes_on(f"{date}\n{clock} Completed", trail + f"\n{date} Completed")


def test_known_a_headless_page_of_the_trails_own_day_is_taken_for_it() -> None:
    """Held on purpose, as a known limit: a page of another form with no heading, whose few
    rows are of the trail's own day, cannot be told from the trail's last rows."""
    other = "11/20/2026\n03:00 PM EST\nKeys handed over at the branch"
    assert split.trail_goes_on(other, TRAIL)


def test_the_placement_of_text_does_not_treat_the_page_as_a_trail() -> None:
    """A page a rule places as an audit trail keeps its drawn order. A page that only goes
    on from one is written as every other page is, so no page's text changed with the rule."""
    pages = (TRAIL, LAST_ROWS)
    assert placed.audit_trails(2, lambda n: pages[n - 1]) == {1}
    assert placed.by_rule(2, lambda n: pages[n - 1]) == {1, 2}


def test_the_rule_takes_time_in_proportion_to_the_page() -> None:
    """It runs over text from uploaded documents: a long hostile page costs no more than its
    length."""
    hostile = "\n".join(["11/20/2026", "1" * 50 + ":", "9" * 400, "a " * 300] * 20_000)
    started = time.perf_counter()
    assert not split.trail_goes_on(hostile, TRAIL)
    rows = "\n".join(["11/20/2026", "02:33:49 PM EST", "x"] * 60_000)
    assert split.trail_goes_on(rows, TRAIL)
    assert time.perf_counter() - started < 20
