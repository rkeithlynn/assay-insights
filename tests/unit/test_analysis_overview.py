"""Contract Analysis's overview (owner, 2026-12-27): what code says above the findings.

What the group of documents holds, and for each thing code compares across them, which
documents gave a value and one of three words: agree, differ, not compared.

- It is written by code alone, from the stored values and code's own findings. A model's
  findings are not read for it.
- It says "differ" only where code made the finding that shows it, and "agree" only where
  the check's own comparison found no difference.
- It holds fixed codes and places in the analysis's list of documents: no value, no name
  and no word of a document.
- An analysis stored before it has none, and is answered without one.
- The model an analysis was asked of is in "Earlier analyses" for tenant admins only.

Made-up documents.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from assay_api import analysis
from assay_schemas import analysis as rules
from assay_schemas.extraction import (
    AUDIT_TRAIL,
    GENERAL_FORM,
    ID_DOCUMENT,
    LOAN_APPLICATION,
    PAYSTUB,
)
from assay_tss import keys
from tests.unit.pgtest import requires_db
from tests.unit.test_analysis_engine import TODAY, doc, fact
from tests.unit.test_api_analyses import (  # noqa: F401
    World,
    _as_it_was,
    tool_reply,
    w,
)

APP, STUB, ID = LOAN_APPLICATION, PAYSTUB, ID_DOCUMENT


def states(docs: list[analysis.Doc]) -> dict[str, tuple[list[int], str]]:
    found = analysis.overview(docs, analysis.code_findings(docs, TODAY))
    return {thing.subject: (list(thing.documents), thing.state) for thing in found.compared}


def test_the_things_compared_and_the_three_words_are_exactly_these() -> None:
    assert rules.COMPARED == ("applicant_name", "employer", "birth_date", "income", "signer")
    assert rules.STATES == ("agree", "differ", "not_compared")
    found = analysis.overview([doc(1)], [])
    assert [thing.subject for thing in found.compared] == list(rules.COMPARED)
    # With nothing to compare every thing says so, and no document gave a value.
    assert {(tuple(t.documents), t.state) for t in found.compared} == {((), "not_compared")}


def test_it_says_what_each_document_holds_by_the_forms_fixed_types() -> None:
    one, two = doc(1), doc(2)
    one.forms = (LOAN_APPLICATION, PAYSTUB)
    two.forms = (ID_DOCUMENT, AUDIT_TRAIL)
    held = analysis.overview([one, two], []).holds
    assert [(h.document, h.forms) for h in held] == [
        (1, ["loan_application", "paystub"]),
        (2, ["id_document", "audit_trail"]),
    ]


def test_names_agree_differ_or_are_not_compared() -> None:
    application = doc(1, fact(APP, "applicant_name", "Mara Ann Testperson"))
    same = doc(2, fact(STUB, "employee_name", "Mara Testperson"))
    other = doc(3, fact(STUB, "employee_name", "Rex Otherperson"))
    assert states([application, same])["applicant_name"] == ([1, 2], "agree")
    assert states([application, same, other])["applicant_name"] == ([1, 2, 3], "differ")
    # One document's name alone is compared with nothing.
    assert states([application])["applicant_name"] == ([1], "not_compared")
    # An applicant and a co-applicant are two people: they are not compared with each other.
    two_people = doc(
        1,
        fact(APP, "applicant_name", "Mara Testperson"),
        fact(APP, "co_applicant_name", "Rex Otherperson"),
    )
    assert states([two_people])["applicant_name"] == ([1], "not_compared")
    # With no application, the other documents' names are compared with each other.
    assert states([same, other])["applicant_name"] == ([2, 3], "differ")
    assert states([same, doc(4, fact(ID, "full_name", "MARA TESTPERSON"))])["applicant_name"] == (
        [2, 4],
        "agree",
    )


def held(made: analysis.Doc, *forms: str) -> analysis.Doc:
    made.forms = forms
    return made


def test_a_name_that_could_not_be_read_is_not_compared_and_never_agrees() -> None:
    """Owner, 2026-12-28: "it must be "not compared", never "agree"."""
    application = held(doc(1, fact(APP, "applicant_name", "Mara Testperson")), APP)
    stub = held(doc(2, fact(STUB, "employee_name", "Mara Testperson")), STUB)
    card = held(doc(3, fact(ID, "full_name", "Mara Testperson")), ID)
    unread = held(doc(3, fact(ID, "issuing_authority", "STATE OF EXAMPLE")), ID)
    assert states([application, stub, card])["applicant_name"] == ([1, 2, 3], "agree")
    # The two that were read agree, and the page still does not say so of the three.
    assert states([application, stub, unread])["applicant_name"] == ([1, 2], "not_compared")
    for missing in (held(doc(1), APP), held(doc(2), STUB)):
        rest = [d for d in (application, stub, card) if d.seq != missing.seq]
        givers = [d.seq for d in rest]
        assert states([missing, *rest])["applicant_name"] == (givers, "not_compared")
    # A difference among the ones that were read is still a difference.
    other = held(doc(2, fact(STUB, "employee_name", "Rex Otherperson")), STUB)
    assert states([application, other, unread])["applicant_name"] == ([1, 2], "differ")
    # One document that holds two forms: a name from one does not stand for the other's.
    both = held(doc(4, fact(APP, "applicant_name", "Mara Testperson")), APP, ID)
    assert states([both, stub])["applicant_name"] == ([2, 4], "not_compared")
    # A document that carries nobody's name in a field of its own is not asked for one.
    letter = held(doc(5), GENERAL_FORM)
    assert states([application, stub, letter])["applicant_name"] == ([1, 2], "agree")


def test_a_date_of_birth_that_could_not_be_read_is_the_same() -> None:
    one = held(doc(1, fact(APP, "applicant_date_of_birth", "1980-01-01")), APP)
    two = held(doc(2, fact(APP, "applicant_date_of_birth", "1980-01-01")), APP)
    assert states([one, two])["birth_date"] == ([1, 2], "agree")
    for unread in (doc(3), doc(3, fact(ID, "date_of_birth", "mid January 1980"))):
        assert states([one, two, held(unread, ID)])["birth_date"] == ([1, 2], "not_compared")
    # The back of an ID gives no date that is compared, so it is not asked for one.
    back = held(doc(3), ID)
    back.id_back = True
    assert states([one, two, back])["birth_date"] == ([1, 2], "agree")


def test_employers_and_dates_of_birth() -> None:
    application = doc(
        1,
        fact(APP, "employer_name", "Example Employer, Inc."),
        fact(APP, "applicant_date_of_birth", "1980-01-01"),
    )
    stub = doc(2, fact(STUB, "employer_name", "Example Employer"))
    other_stub = doc(3, fact(STUB, "employer_name", "Example Staffing LLC"))
    card = doc(4, fact(ID, "date_of_birth", "1980-01-01"))
    other_card = doc(5, fact(ID, "date_of_birth", "1980-01-07"))
    assert states([application, stub])["employer"] == ([1, 2], "agree")
    assert states([application, other_stub])["employer"] == ([1, 3], "differ")
    assert states([application])["employer"] == ([1], "not_compared")
    assert states([application, card])["birth_date"] == ([1, 4], "agree")
    assert states([application, other_card])["birth_date"] == ([1, 5], "differ")
    assert states([card])["birth_date"] == ([4], "not_compared")
    # A date that could not be read as a date gives no value to compare.
    unread = doc(6, fact(ID, "date_of_birth", "mid January 1980"))
    assert states([application, unread])["birth_date"] == ([1], "not_compared")


def stub_of(seq: int, gross: str) -> analysis.Doc:
    return doc(
        seq,
        fact(STUB, "gross_pay", gross),
        fact(STUB, "pay_period_start", "2026-10-01"),
        fact(STUB, "pay_period_end", "2026-10-31"),
    )


def test_the_stated_income_against_a_pay_stubs_pay() -> None:
    application = doc(1, fact(APP, "annual_income", "96000.00"))
    assert states([application, stub_of(2, "8100.00")])["income"] == ([1, 2], "agree")
    assert states([application, stub_of(2, "4000.00")])["income"] == ([1, 2], "differ")
    # A stated income with no pay stub, and a pay stub with no period, compare nothing.
    assert states([application])["income"] == ([1], "not_compared")
    no_period = doc(2, fact(STUB, "gross_pay", "8100.00"))
    assert states([application, no_period])["income"] == ([1], "not_compared")
    assert states([stub_of(2, "8100.00")])["income"] == ([], "not_compared")


def trail(seq: int, *names: str, text: str | None = None) -> analysis.Doc:
    made = doc(seq, text=text or ("CERTIFICATE\n" + "\n".join(f"Signer: {n}" for n in names)))
    made.forms = (AUDIT_TRAIL,)
    made.trail_pages = (1,)
    made.signers = [analysis.Signer(name, None, None) for name in names]
    return made


def test_the_trails_signer_against_the_applicant() -> None:
    application = doc(1, fact(APP, "applicant_name", "Mara Testperson"))
    assert states([application, trail(2, "Mara Testperson")])["signer"] == ([1, 2], "agree")
    assert states([application, trail(2, "Rex Otherperson")])["signer"] == ([1, 2], "differ")
    # A lender's own signer beside the applicant is no difference.
    both = trail(2, "Mara Testperson", "Lee Lender")
    assert states([application, both])["signer"] == ([1, 2], "agree")
    assert states([application])["signer"] == ([1], "not_compared")
    assert states([trail(2, "Rex Otherperson")])["signer"] == ([2], "not_compared")


def test_it_never_says_differ_without_the_finding_that_shows_it() -> None:
    """A signer whose name is on no page of the trail gives no finding (a finding must be
    placed), so the overview does not say "differ" for it: it says "not compared"."""
    application = doc(1, fact(APP, "applicant_name", "Mara Testperson"))
    unplaced = trail(2, "Rex Otherperson", text="CERTIFICATE\nNo name is printed here.")
    docs = [application, unplaced]
    findings = analysis.code_findings(docs, TODAY)
    assert not [f for f in findings if f.code == "signer_differs_from_applicant"]
    assert states(docs)["signer"] == ([1, 2], "not_compared")


@pytest.mark.parametrize("name", ["conflicts", "clean", "hostile", "notes"])
def test_on_the_made_up_sets_differ_goes_with_a_finding_and_agree_with_none(name: str) -> None:
    from tests.unit.test_analysis_engine import sets

    docs = sets()[name].docs
    findings = analysis.code_findings(docs, TODAY)
    found = analysis.overview(docs, findings)
    codes = {
        "applicant_name": {"name_differs"},
        "employer": {"employer_differs"},
        "birth_date": {"birth_date_differs"},
        "income": {"income_differs"},
        "signer": {"signer_differs_from_applicant"},
    }
    made = {f.code for f in findings}
    for thing in found.compared:
        assert (thing.state == "differ") == bool(codes[thing.subject] & made), thing.subject
    if name == "clean":
        assert "differ" not in {thing.state for thing in found.compared}
        assert "agree" in {thing.state for thing in found.compared}


def test_a_models_finding_changes_nothing_of_it() -> None:
    application = doc(1, fact(APP, "employer_name", "Example Employer, Inc."))
    stub = doc(2, fact(STUB, "employer_name", "Example Employer"))
    docs = [application, stub]
    by_model = analysis.Finding(
        "employer_differs",
        "employer",
        rules.MODEL,
        "The employer differs.",
        (analysis.Shown(1, 1, "x"),),
        rules.FindingRecord.model_validate(
            {"source": "model", "places": [{"document": 1, "page": 1}], "values": 1, "distinct": 1}
        ),
    )
    assert dict(states(docs))["employer"] == ([1, 2], "agree")
    with_model = analysis.overview(docs, [by_model])
    assert {t.subject: t.state for t in with_model.compared}["employer"] == "agree"


def leaves(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [leaf for v in value.values() for leaf in leaves(v)]
    if isinstance(value, list):
        return [leaf for v in value for leaf in leaves(v)]
    return [value]


def test_it_holds_codes_and_places_and_no_word_of_a_document() -> None:
    application = doc(
        1,
        fact(APP, "applicant_name", "Mara Planted-Name"),
        fact(APP, "employer_name", "Planted Employer, Inc."),
        fact(APP, "applicant_date_of_birth", "1980-01-01"),
    )
    application.file_name = "planted-file-name.pdf"
    stub = doc(2, fact(STUB, "employee_name", "Rex Planted-Other"))
    dumped = analysis.overview(
        [application, stub], analysis.code_findings([application, stub], TODAY)
    ).model_dump()
    fixed = {*rules.COMPARED, *rules.STATES, "loan_application", "paystub"}
    for leaf in leaves(dumped):
        assert isinstance(leaf, int) or leaf in fixed, leaf
    assert "lanted" not in json.dumps(dumped) and "1980" not in json.dumps(dumped)


@pytest.mark.parametrize(
    "bad",
    [
        {"holds": [{"document": 1, "forms": ["a tenant's own form"]}], "compared": []},
        {"holds": [], "compared": [{"subject": "loan_amount", "documents": [1], "state": "agree"}]},
        {"holds": [], "compared": [{"subject": "employer", "documents": [1], "state": "match"}]},
        {"holds": [], "compared": [{"subject": "employer", "documents": ["D1"], "state": "agree"}]},
        {"holds": [], "compared": [], "note": "free text"},
        "an overview in words",
        None,
    ],
)
def test_a_stored_overview_is_sent_only_as_the_class_accepts_it(bad: Any) -> None:
    assert rules.overview_of(bad) is None


def test_the_check_version_did_not_move_for_it() -> None:
    """The overview changes no check and no word sent to a model."""
    assert rules.CHECK_VERSION == 2
    assert analysis.CODE_CHECKS == 13


# --- Through the API ------------------------------------------------------------------------


@requires_db
def test_an_analysis_answers_and_stores_its_overview(w: World) -> None:  # noqa: F811
    response = w.run(["application", "stub", "statement"])
    assert response.status_code == 200, response.text
    body = response.json()
    overview = body["overview"]
    assert [h["document"] for h in overview["holds"]] == [1, 2, 3]
    by_subject = {t["subject"]: t for t in overview["compared"]}
    assert list(by_subject) == list(rules.COMPARED)
    # Code made the name finding for this set: the overview says so, in its own word.
    assert ("code", "name_differs") in [(f["source"], f["code"]) for f in body["finding_list"]]
    assert by_subject["applicant_name"]["state"] == "differ"
    assert set(by_subject["applicant_name"]["documents"]) <= {1, 2, 3}
    # It is in the tenant's bucket with the commentary, and read back the same.
    [spot] = [k for k in w.log.objects if body["id"] in k[1]]
    assert spot[1] == keys.analysis_key(uuid.UUID(body["id"]))
    stored = json.loads(w.log.objects[spot])
    assert stored["overview"] == overview
    again = w.req("GET", f"/api/analyses/{body['id']}", "a-user").json()
    assert again["overview"] == overview
    # No database row holds it: it is with the commentary only.
    assert not w.db.rows(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'assay' "
        "AND table_name LIKE 'analys%%' AND column_name LIKE '%%overview%%'"
    )


@requires_db
def test_an_analysis_stored_before_the_overview_is_answered_without_one(w: World) -> None:  # noqa: F811
    body = w.run(["application", "stub"]).json()
    [spot] = [k for k in w.log.objects if body["id"] in k[1]]
    stored = json.loads(w.log.objects[spot])
    del stored["overview"]
    w.log.objects[spot] = json.dumps(stored).encode()
    old = w.req("GET", f"/api/analyses/{body['id']}", "a-user").json()
    assert old["overview"] is None and old["finding_list"] == body["finding_list"]
    # One that names a document the analysis does not have is not sent in part.
    stored["overview"] = {
        "holds": [{"document": 9, "forms": ["paystub"]}],
        "compared": [],
    }
    w.log.objects[spot] = json.dumps(stored).encode()
    assert w.req("GET", f"/api/analyses/{body['id']}", "a-user").json()["overview"] is None


@requires_db
def test_the_model_of_an_earlier_analysis_shows_to_tenant_admins_only(w: World) -> None:  # noqa: F811
    analysis_id = w.run(["application", "stub"]).json()["id"]
    as_admin = w.req("GET", "/api/analyses", "a-admin").json()[0]
    as_user = w.req("GET", "/api/analyses", "a-user").json()[0]
    assert as_admin["id"] == as_user["id"] == analysis_id
    assert as_admin["model"] == "Test ingest model"
    assert as_user["model"] is None
    assert w.req("GET", f"/api/analyses/{analysis_id}", "a-admin").json()["model"] == (
        "Test ingest model"
    )
    assert w.req("GET", f"/api/analyses/{analysis_id}", "a-user").json()["model"] is None
