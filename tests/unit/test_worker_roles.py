"""The defined-term party check (owner, 2026-12-06): a party bound by a defined term to
another role than its label names reads `role_term_differs`, a reason for review of its
own; a term after a blank is counted and judges nothing; a term judges only when a party
label of the form names it. On made-up file 49, file 49 with its blank filled, and made-up
sentences; and through the extract step against a real PostgreSQL with a stand-in model.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import roles
from assay_workers.worker import run as worker_run
from tests.unit import placed_pages as pp
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_pipeline_step6 import World, review_reasons
from tests.unit.test_worker_positions_step import ASSIGN, RECORD, entry, general_pages, rows
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, engines, w  # noqa: F401
from tests.unit.test_worker_step6 import deps_for

ROLES = ("Borrower", "Co-borrower", "Lender")


def texts_of(body: bytes) -> list[str]:
    return [page.text for page in pp.seen(body)]


def file_49(script: ModuleType) -> list[str]:  # noqa: F811
    return texts_of(script.party_roles_files()[script.PARTY_ROLES_NAME])


def file_49_filled(script: ModuleType) -> list[str]:  # noqa: F811
    pages = [list(page) for page in script.party_roles_pages()]
    pages[0] = [line.replace(script.PARTY_BLANK, script.PARTY_BORROWER) for line in pages[0]]
    return texts_of(script.pdf(pages, seed="defined-terms"))


def right(script: ModuleType) -> list[tuple[str | None, str]]:  # noqa: F811
    return [
        ("Borrower", script.PARTY_BORROWER),
        ("Co-borrower", script.PARTY_CO_BORROWER),
        ("Lender", script.PARTY_LENDER),
    ]


def swapped(script: ModuleType) -> list[tuple[str | None, str]]:  # noqa: F811
    """The owner's swap: the lender's name as the borrower, the borrower's as the lender."""
    return [
        ("Borrower", script.PARTY_LENDER),
        ("Co-borrower", script.PARTY_CO_BORROWER),
        ("Lender", script.PARTY_BORROWER),
    ]


def test_file_49_right_labels_pass_and_its_blank_is_counted(script: ModuleType) -> None:  # noqa: F811
    differs, blanks = roles.judged(right(script), file_49(script))
    assert differs == [False, False, False]
    assert blanks == 1  # "____ (the "Borrower")": no name is bound


def test_file_49_the_owners_swap_is_caught_on_the_company_alone(script: ModuleType) -> None:  # noqa: F811
    """The company's name is bound to "Lender" in the opening sentence; the person's name
    stands nowhere before a term (the blank holds its place), so it is not judged."""
    differs, _ = roles.judged(swapped(script), file_49(script))
    assert differs == [True, False, False]


def test_file_49_with_its_blank_filled(script: ModuleType) -> None:  # noqa: F811
    pages = file_49_filled(script)
    assert roles.judged(right(script), pages) == ([False, False, False], 0)
    assert roles.judged(swapped(script), pages)[0] == [True, False, True]


@pytest.mark.parametrize(
    ("sentence", "label", "expected"),
    [
        ('made by Ann Example (the "Borrower") and Bo Example (the "Lender").', "Lender", True),
        ('made by Ann Example (the "Borrower") and Bo Example (the "Lender").', "Borrower", False),
        ('made by Ann Example ("Borrower") and Bo Example ("Lender").', "Lender", True),
        (
            "made by Ann Example, as "
            + chr(0x201C)
            + "Borrower"
            + chr(0x201D)
            + ", and Bo Example, as "
            + chr(0x201C)
            + "Lender"
            + chr(0x201D)
            + ".",
            "Lender",
            True,
        ),
        (
            'made by Ann Example, hereinafter the "Borrower", and Bo Example ("Lender").',
            "Lender",
            True,
        ),
        # A label that names no role is not judged.
        ('made by Ann Example (the "Borrower") and Bo Example (the "Lender").', "Name", False),
    ],
)
def test_each_form_of_a_defined_term_binds_the_name_before_it(
    sentence: str, label: str, expected: bool
) -> None:
    parties = [(label, "Ann Example"), ("Lender", "Bo Example"), ("Borrower", "Cy Example")]
    assert roles.judged(parties, [sentence])[0][0] is expected


def test_a_term_no_party_label_names_judges_nothing() -> None:
    """ "Agreement" and "Party" are defined terms that no party label names."""
    sentence = 'This contract (the "Agreement") is made by Ann Example (the "Party").'
    assert roles.judged([("Lender", "Ann Example"), ("Borrower", "Bo Example")], [sentence]) == (
        [False, False],
        0,
    )


def test_a_term_after_a_blank_is_counted_and_binds_nothing() -> None:
    sentence = 'between ______________ (the "Borrower") and Bo Example (the "Lender").'
    differs, blanks = roles.judged([("Borrower", "Bo Example"), ("Lender", "Ann")], [sentence])
    assert differs == [True, False]  # Bo Example is bound to "Lender"
    assert blanks == 1


def test_the_check_takes_time_in_proportion_to_the_text() -> None:
    hostile = ('(the "' + "A" * 40 + '" , as "' * 3) * 20_000 + "x" * 200_000
    started = time.perf_counter()
    roles.judged([("Borrower", "A" * 40)], [hostile])
    assert time.perf_counter() - started < 5.0


@requires_db
def test_through_the_step_a_party_named_as_another_role_needs_review(
    script: ModuleType,  # noqa: F811
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The lender's name, quoted from the opening sentence where it is bound to "Lender",
    stored under "Borrower": in running text, so the label guard does not judge it; the
    defined term does. The borrower's name under "Lender" is printed by another label on
    the signature page, and stays so; the co-borrower, right, is not changed."""
    lender, co = script.PARTY_LENDER, script.PARTY_CO_BORROWER
    borrower = script.PARTY_BORROWER

    def record(call: Call) -> dict[str, Any]:
        return {
            "fields": [
                entry("party", "Borrower", lender, f'{lender} (the "Lender")', 1),
                entry("party", "Co-borrower", co, co, 2),
                entry("party", "Lender", borrower, borrower, 2),
            ]
        }

    body = script.party_roles_files()[script.PARTY_ROLES_NAME]
    doc_id, b, job = start(w, body)
    models = FakeModels(answers={ASSIGN: general_pages, RECORD: record})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    found = rows(w, doc_id)
    assert found["party: Borrower"][:3] == (True, "quote", "role_term_differs")
    assert found["party: Co-borrower"][:3] == (True, "quote", "label_matches")
    assert found["party: Lender"][:3] == (True, "quote", "another_label")
    event = detail(w, doc_id, "extract")
    assert event["fields_role_term_differs"] == 1
    assert event["terms_after_blank"] == 1
    assert "role_term_differs" in event["review"]
    assert "role_term_differs" in review_reasons(w, doc_id)
    status = w.db.row("SELECT status FROM assay.documents WHERE id = %s", doc_id)
    assert status == ("needs_review",)
