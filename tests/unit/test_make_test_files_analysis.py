"""Files 51 and 52 (owner, 2026-12-26): made-up documents that raise the findings Contract
Analysis makes in code since Head 28, so that they can be seen in a run.

- `51-trail-other-signers.pdf`: its audit trail names two signers under one email address,
  neither of them the application's applicant, and records the document as completed before
  the second of them signed.
- `52-id-check-digit.pdf`: its passport page has a machine-readable zone that gives another
  birth date than its check digits were worked out for.

What is held here: the files themselves; that the split's rules place every page; and that
the analysis's own code, given the pages as the pipeline reads them and the signers and
events the trail states, makes exactly the findings the files were made for. The signers and
events a real run stores are a model's reading of the trail: these tests stand in for it
with what the page prints.
"""

from __future__ import annotations

import datetime as dt
import re
import tempfile
import uuid
from pathlib import Path
from types import ModuleType

import pytest

from assay_api import analysis, mrz
from assay_schemas.extraction import ID_DOCUMENT, LOAN_APPLICATION
from assay_schemas.quotes import quote_on_page
from assay_workers.worker import split
from assay_workers.worker.pagetext import PageTexts
from tests.unit.test_analysis_engine import fact
from tests.unit.test_make_test_files import page_texts, script  # noqa: F401

TODAY = dt.date(2026, 12, 26)
EST = dt.timezone(dt.timedelta(hours=-5))
TIME = re.compile(r"^(\d\d):(\d\d):(\d\d) (AM|PM) EST$")


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:  # noqa: F811
    files: dict[str, bytes] = script.analysis_files()
    assert tuple(files) == script.ANALYSIS_NAMES
    assert script.ANALYSIS_NAMES == ("51-trail-other-signers.pdf", "52-id-check-digit.pdf")
    return files


def placed_by_rules(texts: list[str]) -> dict[int, tuple[str, str, bool]]:
    with tempfile.TemporaryDirectory() as work:
        pages = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": t} for n, t in enumerate(texts, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            placed = split.by_rules(pages)
        finally:
            pages.close()
    return {n: (p.form_type, p.method, p.starts) for n, p in placed.items()}


def when(script: ModuleType, time: str) -> dt.datetime:  # noqa: F811
    """A row's time, as the trail writes it, on the trail's own day."""
    found = TIME.match(time)
    assert found, time
    hour = int(found[1]) % 12 + (12 if found[4] == "PM" else 0)
    month, day, year = (int(part) for part in script.TRAIL_SIGNERS_DAY.split("/"))
    return dt.datetime(year, month, day, hour, int(found[2]), int(found[3]), tzinfo=EST)


# --- The files themselves -------------------------------------------------------------------------


def test_the_same_bytes_every_time_and_new_ones_with_a_run(script: ModuleType) -> None:  # noqa: F811
    for name in script.ANALYSIS_NAMES:
        plain = script.analysis_files()[name]
        assert plain.startswith(b"%PDF-") and script.analysis_files()[name] == plain
        assert script.analysis_files("run-a")[name] != plain
        assert script.analysis_files("run-a")[name] != script.analysis_files("run-b")[name]


def test_every_page_says_it_is_made_up(script: ModuleType, made: dict[str, bytes]) -> None:  # noqa: F811
    for name, body in made.items():
        texts = page_texts(body)
        assert len(texts) == 3, name
        assert all(text.startswith(script.NOTE) for text in texts), name


def test_the_rules_place_every_page_of_both_files(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    assert placed_by_rules(page_texts(made[script.TRAIL_SIGNERS_NAME])) == {
        1: ("loan_application", "rule", True),
        2: ("paystub", "rule", True),
        3: ("audit_trail", "rule", True),
    }
    assert placed_by_rules(page_texts(made[script.ZONE_NAME])) == {
        1: ("loan_application", "rule", True),
        2: ("id_document", "rule", True),
        3: ("audit_trail", "rule", True),
    }


# --- File 51: what the trail states, and what code finds in it ------------------------------------


def trail_document(script: ModuleType, made: dict[str, bytes]) -> analysis.Doc:  # noqa: F811
    """File 51 as an analysis reads it: the pages as the pipeline reads them, the applicant
    the application names, and the signers and events the trail's rows state."""
    texts = page_texts(made[script.TRAIL_SIGNERS_NAME])
    signed = {
        action.removeprefix("Signed by "): when(script, time)
        for status, time, _ip, _place, action, _more in script.TRAIL_SIGNERS_ROWS
        if status == "Signed"
    }
    names = list(script.TRAIL_SIGNERS)
    events = []
    for _status, time, _ip, _place, action, _more in script.TRAIL_SIGNERS_ROWS:
        about = next((i for i, name in enumerate(names) if name in action), None)
        events.append(analysis.TrailEvent(about, action.rstrip("."), when(script, time)))
    return analysis.Doc(
        seq=1,
        document_id=uuid.uuid4(),
        file_name=script.TRAIL_SIGNERS_NAME,
        pages=dict(enumerate(texts, 1)),
        forms=(LOAN_APPLICATION, "paystub", "audit_trail"),
        facts=[fact(LOAN_APPLICATION, "applicant_name", script.TRAIL_SIGNERS_APPLICANT)],
        signers=[analysis.Signer(name, script.TRAIL_SIGNERS_EMAIL, signed[name]) for name in names],
        events=events,
        trail_pages=(3,),
    )


def test_the_trail_names_two_signers_under_one_address_and_neither_is_the_applicant(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    application, _paystub, trail = page_texts(made[script.TRAIL_SIGNERS_NAME])
    assert f"Borrower: {script.TRAIL_SIGNERS_APPLICANT}" in application
    assert len(set(script.TRAIL_SIGNERS)) == 2
    for name in script.TRAIL_SIGNERS:
        assert f"Sent for signature to {name}" in trail and f"Signed by {name}" in trail
        assert not analysis.names_agree(name, script.TRAIL_SIGNERS_APPLICANT)
        assert name not in application
    assert trail.count(script.TRAIL_SIGNERS_EMAIL) == 2
    # The applicant signs nowhere in the trail.
    assert script.TRAIL_SIGNERS_APPLICANT not in trail
    # The rows are in the order of their times: nothing is out of place as a list. What no
    # trail could have is the document completed before its last signing.
    times = [when(script, row[1]) for row in script.TRAIL_SIGNERS_ROWS]
    assert times == sorted(times)
    completed = next(when(script, r[1]) for r in script.TRAIL_SIGNERS_ROWS if r[0] == "Completed")
    last_signing = max(when(script, r[1]) for r in script.TRAIL_SIGNERS_ROWS if r[0] == "Signed")
    assert completed < last_signing


def test_code_makes_exactly_the_three_trail_findings_each_on_the_trails_page(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    document = trail_document(script, made)
    found = analysis.code_findings([document], TODAY)
    assert [(f.code, f.record.relation) for f in found] == [
        ("signers_share_email", "one_email_a_signer"),
        ("signer_differs_from_applicant", "signer_is_applicant"),
        ("dates_out_of_order", "completed_after_signing"),
    ]
    shared, differs, order = found
    # Every place's quote is on the page it names, by the rule a quote is checked with.
    for finding in found:
        assert finding.places
        for place in finding.places:
            assert quote_on_page(place.quote, document.pages[place.page]), (finding.code, place)
    assert [(p.page, p.quote) for p in shared.places] == [(3, script.TRAIL_SIGNERS_EMAIL)]
    assert all(name in shared.statement for name in script.TRAIL_SIGNERS)
    # The applicant on the application's page, each signer on the trail's.
    assert {(p.page, p.quote) for p in differs.places} == {
        (1, script.TRAIL_SIGNERS_APPLICANT),
        *((3, name) for name in script.TRAIL_SIGNERS),
    }
    # The second signer signed after the document was recorded as completed; the first did not.
    assert script.TRAIL_SIGNERS[1] in order.statement
    assert script.TRAIL_SIGNERS[0] not in order.statement
    assert "2026-11-20 14:20:00 UTC" in order.statement
    assert "2026-11-20 19:33:48 UTC" in order.statement
    # One address for both signers is said as an email address, and no IP address is said.
    for finding in found:
        assert "198.51.100.7" not in finding.statement and "192.0.2.44" not in finding.statement


def test_with_the_applicant_as_a_signer_only_the_shared_address_and_the_order_are_left(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    """The control: the name finding is there because no signer is the applicant."""
    document = trail_document(script, made)
    document.facts = [fact(LOAN_APPLICATION, "applicant_name", script.TRAIL_SIGNERS[0])]
    assert [f.code for f in analysis.code_findings([document], TODAY)] == [
        "signers_share_email",
        "dates_out_of_order",
    ]


# --- File 52: the machine-readable zone and its check digits --------------------------------------


def test_the_scripts_check_digit_is_the_analysis_own(script: ModuleType) -> None:  # noqa: F811
    for characters in ("L898902C3", "740812", "120415", "ZE184226B<<<<<", "<" * 14, "T00052001"):
        assert script.zone_check_digit(characters) == str(mrz.check_digit(characters))


def test_the_zone_is_two_lines_of_44_and_gives_another_birth_date_than_it_was_made_for(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    first, second = script.zone_lines()
    assert len(first) == len(second) == script.ZONE_LINE_CHARS == 44
    assert first.startswith("P<UTOTESTPERSON<<NIA<") and set(first[20:]) == {"<"}
    # One digit of the birth date differs from the one the check digits were worked out for.
    assert sum(a != b for a, b in zip(script.ZONE_BIRTH, script.ZONE_BIRTH_GIVEN, strict=True)) == 1
    assert script.ZONE_BIRTH_GIVEN in second and script.ZONE_BIRTH not in second
    page = page_texts(made[script.ZONE_NAME])[1]
    assert first in page and second in page
    assert "Date of birth: 1980-01-01" in page  # what the page prints in words: the zone's 800101


def test_the_zone_fails_the_birth_dates_check_digit_and_the_whole_zones_and_no_other(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    page = page_texts(made[script.ZONE_NAME])[1]
    [zone] = mrz.zones(page)
    assert list(zone.failed) == [mrz.BIRTH_DATE, mrz.WHOLE_ZONE]
    # The control: with the birth date its check digits were made for, every digit matches.
    [whole] = mrz.zones("\n".join(script.zone_lines(script.ZONE_BIRTH)))
    assert not whole.failed and whole.checked == zone.checked


def test_code_makes_the_check_digit_finding_and_cuts_the_passport_number(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    texts = page_texts(made[script.ZONE_NAME])
    document = analysis.Doc(
        seq=1,
        document_id=uuid.uuid4(),
        file_name=script.ZONE_NAME,
        pages=dict(enumerate(texts, 1)),
        forms=(LOAN_APPLICATION, ID_DOCUMENT, "audit_trail"),
        facts=[
            fact(LOAN_APPLICATION, "applicant_name", "Nia Testperson"),
            fact(ID_DOCUMENT, "full_name", "Nia Testperson", page=2),
            fact(ID_DOCUMENT, "expiry_date", "2032-03-15", page=2),
        ],
        signers=[analysis.Signer("Nia Testperson", "signer@example.test", None)],
        trail_pages=(3,),
        id_pages=(2,),
    )
    [finding] = analysis.code_findings([document], TODAY)
    assert (finding.code, finding.record.relation) == (
        "check_digits_do_not_match",
        "check_digits_match",
    )
    assert "2 check digits that do not match" in finding.statement
    assert mrz.BIRTH_DATE in finding.statement and mrz.WHOLE_ZONE in finding.statement
    # The page has a text layer, so nothing is said of OCR.
    assert "OCR" not in finding.statement
    [place] = finding.places
    assert place.page == 2
    # The passport number is cut to its last four, in the statement and in the quote.
    assert script.ZONE_NUMBER not in finding.statement and script.ZONE_NUMBER not in place.quote
    assert script.ZONE_NUMBER[-4:] in place.quote
