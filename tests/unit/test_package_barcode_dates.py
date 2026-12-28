"""The two dates a license's barcode gives (owner, 2026-12-28): its date of birth compared
with the front of the ID and the application, and its expiry date read by the existing
expiry check. Made-up cards only."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from assay_api import analysis
from assay_api.package_docs import docs_of
from tests.unit.test_package_docs import (
    APPLICANT,
    PACKAGE,
    TODAY,
    application,
    back,
    card,
    field,
    file,
    front,
    page,
    stored,
    stub,
)

BORN, OTHER_DAY = "1980-01-01", "1981-01-01"


def app(born: str | None = BORN) -> dict[str, Any]:
    form = application()
    if born is not None:
        form["fields"] = [*form["fields"], field("applicant_date_of_birth", born, kind="date")]
    return form


def id_front(born: str | None = BORN, expires: str | None = None) -> dict[str, Any]:
    form = front()
    for name, value in (("date_of_birth", born), ("expiry_date", expires)):
        if value is not None:
            form["fields"] = [*form["fields"], field(name, value, kind="date")]
    return form


def behind(**over: Any) -> dict[str, Any]:
    return back() | {"license": card(**over)}


def found(code: str, *files: dict[str, Any], today: dt.date = TODAY) -> list[analysis.Finding]:
    docs = docs_of(stored(*files), PACKAGE)
    return [f for f in analysis.code_findings(docs, today) if f.code == code]


def state(subject: str, *files: dict[str, Any]) -> tuple[list[int], str]:
    docs = docs_of(stored(*files), PACKAGE)
    whole = analysis.overview(docs, analysis.code_findings(docs, TODAY))
    [thing] = [t for t in whole.compared if t.subject == subject]
    return list(thing.documents), thing.state


# --- What becomes a fact -------------------------------------------------------------------------


def test_the_two_dates_are_facts_and_nothing_else_of_the_card_but_the_name() -> None:
    [doc] = docs_of(stored(back()), PACKAGE)

    assert [(f.name, f.value, f.date, f.page) for f in doc.facts] == [
        ("barcode_name", APPLICANT.upper(), None, 1),
        ("barcode_date_of_birth", BORN, dt.date(1980, 1, 1), 1),
        ("barcode_expiry_date", "2033-02-10", dt.date(2033, 2, 10), 1),
    ]


@pytest.mark.parametrize(
    "value",
    [None, "", 7, True, "1980-02-30", "01/01/1980", "19800101", " 1980-01-01", ["1980-01-01"]],
)
def test_a_date_that_is_no_day_in_its_stored_form_is_left_out_singly(value: Any) -> None:
    [doc] = docs_of(stored(behind(date_of_birth=value)), PACKAGE)
    assert [f.name for f in doc.facts] == ["barcode_name", "barcode_expiry_date"]
    [doc] = docs_of(stored(behind(expiry_date=value)), PACKAGE)
    assert [f.name for f in doc.facts] == ["barcode_name", "barcode_date_of_birth"]


@pytest.mark.parametrize(
    "change",
    [
        {"barcode": "no_barcode"},
        {"barcode": "not_a_license"},
        {"barcode": None},
        {"license": None},
        {"license": "1980-01-01"},
        {"kind": "id_front"},
        {"kind": "other"},
        {"pages": []},
    ],
)
def test_no_date_is_taken_where_no_licenses_barcode_was_read(change: dict[str, Any]) -> None:
    [doc] = docs_of(stored(back() | change), PACKAGE)

    assert doc.facts == []


def test_a_name_that_was_cut_short_does_not_take_the_dates_with_it() -> None:
    [doc] = docs_of(stored(behind(name_truncated=True)), PACKAGE)

    assert [f.name for f in doc.facts] == ["barcode_date_of_birth", "barcode_expiry_date"]


# --- The date of birth ---------------------------------------------------------------------------


def test_one_date_of_birth_on_all_three_is_no_finding_and_agrees() -> None:
    assert found("birth_date_differs", app(), id_front(), back()) == []
    assert state("birth_date", app(), stub(), id_front(), back()) == ([1, 3, 4], "agree")


def test_a_barcode_with_another_date_of_birth_is_a_finding_that_names_the_barcode() -> None:
    other = behind(date_of_birth=OTHER_DAY)
    [finding] = found("birth_date_differs", app(), id_front(), other)

    assert finding.source == "code" and finding.kind == "conflict"
    assert finding.statement == (
        "The documents do not give one date of birth: "
        f"{BORN} (D1, page 1); {OTHER_DAY} (D3, the barcode on page 1)."
    )
    assert [(p.seq, p.quote, p.barcode) for p in finding.places] == [
        (1, BORN, False),
        (3, OTHER_DAY, True),
    ]
    assert state("birth_date", app(), id_front(), other) == ([1, 2, 3], "differ")


def test_the_front_and_the_barcode_alone_must_give_one_date() -> None:
    [finding] = found("birth_date_differs", id_front(), behind(date_of_birth=OTHER_DAY))
    assert "(D1, page 1)" in finding.statement
    assert "(D2, the barcode on page 1)" in finding.statement
    [finding] = found("birth_date_differs", app(OTHER_DAY), back())
    assert f"{BORN} (D2, the barcode on page 1)" in finding.statement


def test_a_date_of_birth_the_barcode_did_not_give_is_never_said_to_agree() -> None:
    """Owner, 2026-12-28: one that could not be read is "not compared", never "agree"."""
    unread = file("id_back", [page("BACK OF A LICENSE", "ocr")], barcode="no_barcode")
    for bare in (unread, behind(date_of_birth=None)):
        assert state("birth_date", app(), id_front(), bare) == ([1, 2], "not_compared")
    # And a difference among the ones that were read is still a difference.
    assert state("birth_date", app(OTHER_DAY), id_front(), unread) == ([1, 2], "differ")


# --- The expiry date -----------------------------------------------------------------------------


def test_an_expired_card_is_found_from_its_barcode_and_not_said_to_print_the_date() -> None:
    [finding] = found("document_expired", id_front(), behind(expiry_date="2024-02-10"))

    assert finding.statement == (
        "The identity document D2 gives an expiry date of 2024-02-10 "
        "(D2, the barcode on page 1), which is before the day of this analysis, "
        "2026-12-27 (UTC)."
    )
    [place] = finding.places
    assert (place.seq, place.page, place.quote, place.barcode) == (2, 1, "2024-02-10", True)
    assert finding.record.relation == "not_expired_today"


def test_the_expiry_check_is_the_one_there_was() -> None:
    day = "2026-12-27"
    assert found("document_expired", back()) == []
    # The day itself is not past; the next day it is.
    assert found("document_expired", behind(expiry_date=day)) == []
    tomorrow = TODAY + dt.timedelta(days=1)
    assert len(found("document_expired", behind(expiry_date=day), today=tomorrow)) == 1
    # A front that prints the date reads as it did.
    [printed] = found("document_expired", id_front(expires="2024-02-10"))
    assert printed.statement.startswith("The identity document D1 prints an expiry date of")
    # A card expired on both sides is found on each: they are two files.
    both = found(
        "document_expired", id_front(expires="2024-02-10"), behind(expiry_date="2024-02-10")
    )
    assert [f.places[0].seq for f in both] == [1, 2]


def test_no_date_of_the_barcode_goes_to_a_model() -> None:
    docs = docs_of(stored(app(None), behind(date_of_birth="1971-07-09")), PACKAGE)
    sent = analysis.documents_text(docs, "0" * 32)

    assert "1971-07-09" not in sent and "2033-02-10" not in sent
