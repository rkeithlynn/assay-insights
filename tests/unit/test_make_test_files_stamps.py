"""The stamp test files of `scripts/make_test_files.py` (28 to 34; owner, 2026-12-01 and
2026-12-02), and what the pipeline makes of each, with stand-ins for the models.

One file for each of the four cases and each kind of disagreement. What a panel should show
for each is read here from the files themselves, as the command writes them with `--fresh`
and as the pipeline's own code reads them: the stamps are read by rule, so what is asserted
here is what dev will show whatever a model says. (Whether the audit trail's signers are read
is the model's answer; the stand-in reads them as a careful model would.)

Every name, time and ID in the files is made up.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import split, stamps
from tests.unit.pgtest import requires_db
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import page_texts, script, title_of  # noqa: F401
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage3 import detail
from tests.unit.test_worker_stamps_step import (
    NINE_FIVE,
    envelope,
    processed,
    signature,
    signer_rows,
    stamp_rows,
)

RUN = "20261202-000000-abcdef"
UTC = dt.UTC


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:  # noqa: F811
    files: dict[str, bytes] = script.stamp_files(RUN)
    return files


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    found: list[Any] = []
    yield found
    for engine in found:
        engine.dispose()


# --- The files themselves -------------------------------------------------------------------------


def test_the_stamp_files_are_these_seven(script: ModuleType, made: dict[str, bytes]) -> None:  # noqa: F811
    assert script.STAMP_NAMES == (
        "28-stamps-and-trail.pdf",
        "29-stamp-other-name.pdf",
        "30-stamp-hour-apart.pdf",
        "31-stamps-only.pdf",
        "32-envelope-differs.pdf",
        "33-signer-without-stamp.pdf",
        "34-stamps-scanned.pdf",
    )
    assert tuple(made) == script.STAMP_NAMES
    assert all(body.startswith(b"%PDF-") for body in made.values())


def test_a_typed_stamp_file_is_the_same_bytes_without_a_run_and_new_bytes_with_one(
    script: ModuleType,  # noqa: F811
) -> None:
    for build in (
        script.stamps_agree_pages,
        script.stamp_other_name_pages,
        script.stamp_hour_apart_pages,
        script.stamps_only_pages,
        script.envelope_differs_pages,
        script.without_stamp_pages,
    ):
        plain = script.pdf(script._with_run(build(), None), seed=f"{build.__name__}:None")
        again = script.pdf(script._with_run(build(), None), seed=f"{build.__name__}:None")
        fresh = script.pdf(script._with_run(build(), RUN), seed=f"{build.__name__}:{RUN}")
        assert plain == again and plain != fresh
        assert all(f"Test run: {RUN}" in text for text in page_texts(fresh))


def test_every_name_and_address_in_the_stamp_files_is_made_up(made: dict[str, bytes]) -> None:
    """No value of a real document: every person is a Testperson, an Otherperson or an
    Example, every address is the documentation's own, and every page says it is synthetic."""
    for name, body in made.items():
        if name == "34-stamps-scanned.pdf":
            continue  # a picture: its source pages are checked below
        for text in page_texts(body):
            assert "SYNTHETIC TEST DOCUMENT" in text, name
            for person in re.findall(r"([A-Z][a-z]+ [A-Z][a-z]+) \((?:Nov)", text):
                assert person.split()[1] in {"Testperson", "Otherperson", "Example"}, (name, person)
            for address in re.findall(r"[\w.]+@[\w.]+", text):
                assert address.endswith("@example.test"), (name, address)
            for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
                assert ip == "198.51.100.7", (name, ip)


def read_by_rule(body: bytes) -> tuple[list[tuple[Any, ...]], list[str | None]]:
    """What the stamp rules read from a typed file's own text, page by page, on the pages
    that are not an audit trail (by the split step's own titles): each stamp as (page, kind,
    name or ID, time as written), and what each page's title says it is."""
    texts = [text.replace("\r\n", "\n") for text in page_texts(body)]
    forms = [title_of(text) for text in texts]
    pages = [
        (n, t) for n, (t, f) in enumerate(zip(texts, forms, strict=True), 1) if f != "audit_trail"
    ]
    found, over = stamps.read(pages)
    assert over == 0
    return (
        [(s.page, s.kind, s.name or s.envelope_id, s.time_written) for s in found],
        forms,
    )


def test_what_the_rules_read_from_each_typed_file(made: dict[str, bytes]) -> None:
    written = "Nov 2, 2026 09:05 EST"
    package: list[str | None] = ["loan_application", "paystub", "audit_trail"]
    expected: dict[str, tuple[list[tuple[Any, ...]], list[str | None]]] = {
        "28-stamps-and-trail.pdf": (
            [
                (1, "signature", "Mia Testperson", written),
                (2, "signature", "Mia Testperson", written),
            ],
            package,
        ),
        "29-stamp-other-name.pdf": (
            [
                (1, "signature", "Ned Testperson", written),
                (2, "signature", "Rex Otherperson", "Nov 2, 2026 09:07 EST"),
            ],
            package,
        ),
        "30-stamp-hour-apart.pdf": (
            [(1, "signature", "Peg Testperson", "Nov 2, 2026 10:05 EST")],
            package,
        ),
        "31-stamps-only.pdf": (
            [
                (1, "signature", "Roy Testperson", written),
                (2, "signature", "Roy Testperson", written),
                (2, "signature", "Kit Example", "Nov 2, 2026 15:05 CET"),
            ],
            package[:2],
        ),
        "33-signer-without-stamp.pdf": (
            [(1, "signature", "Tad Testperson", written)],
            package,
        ),
    }
    for name, (found, forms) in expected.items():
        assert read_by_rule(made[name]) == (found, forms), name
    # 32: the two forms carry one envelope ID, and it is not the certificate's own.
    stamped, placed = read_by_rule(made["32-envelope-differs.pdf"])
    assert placed == package
    assert [(page, kind) for page, kind, _id, _time in stamped] == [
        (1, "envelope_id"),
        (2, "envelope_id"),
    ]
    assert stamped[0][2] == stamped[1][2]
    certificate = page_texts(made["32-envelope-differs.pdf"])[2]
    assert stamped[0][2] not in certificate
    assert len(set(re.findall(r"Envelope ID: ([0-9a-f-]{36})", certificate))) == 1


def test_the_x_mark_and_the_text_after_a_stamp_are_on_the_page_and_not_in_the_name(
    made: dict[str, bytes],
) -> None:
    """File 31's first page: the form's own "X" before the name, and a date after the stamp,
    on the same line. PDFium returns the line with single spaces."""
    first = page_texts(made["31-stamps-only.pdf"])[0].replace("\r\n", "\n")
    [line] = [line for line in first.split("\n") if "Roy Testperson (" in line]
    assert line.startswith("X Roy Testperson (Nov 2, 2026 09:05 EST)")
    assert line.rstrip().endswith("Date: 11/02/2026")
    [found] = stamps.signature_stamps(1, first)
    assert found.name == "Roy Testperson"
    assert first[found.start : found.end] == "Roy Testperson (Nov 2, 2026 09:05 EST)"
    second = page_texts(made["31-stamps-only.pdf"])[1]
    assert "Witness: Kit Example (Nov 2, 2026 15:05 CET)" in " ".join(second.split())
    assert "[seal]" in second


def test_the_scanned_stamp_file_is_three_pictures_of_typed_pages_with_no_text_layer(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    """File 34: every page goes to Textract (three billed pages when it is uploaded). What
    its pictures show is its typed source: the stamps of file 28's kind."""
    body = made["34-stamps-scanned.pdf"]
    assert page_texts(body) == ["", "", ""]
    assert len(body) > 50_000 and body.count(b"/Subtype /Image") == 3
    source = script._with_run(script.stamps_agree_pages("034", "Wes Testperson"), RUN)
    texts = ["\n".join(page) for page in source]
    found, over = stamps.read(list(enumerate(texts[:2], 1)))
    assert over == 0
    assert [(s.page, s.name, s.time_written) for s in found] == [
        (1, "Wes Testperson", "Nov 2, 2026 09:05 EST"),
        (2, "Wes Testperson", "Nov 2, 2026 09:05 EST"),
    ]
    assert "Signer: Wes Testperson <signer@example.test>   Signed: 2026-11-02 14:06 UTC" in texts[2]
    assert [split.heading_of(text)[:20] for text in texts]  # the pages have headings to place


def test_the_scanned_file_differs_from_19_and_from_itself_in_another_run(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    assert made["34-stamps-scanned.pdf"] != script.printed_files(RUN)[script.PRINT_NAME]
    other = script.printed(
        script._with_run(script.stamps_agree_pages("034", "Wes Testperson"), "another-run"),
        ":stamps",
        "another-run",
    )
    assert other != made["34-stamps-scanned.pdf"]


# --- What the pipeline makes of each (the expected panels) ----------------------------------------


@requires_db
@pytest.mark.parametrize(
    ("name", "rows", "status", "reasons", "signers", "counts"),
    [
        (
            "28-stamps-and-trail.pdf",
            [signature(1, "Mia Testperson", "agrees"), signature(2, "Mia Testperson", "agrees")],
            "ready",
            [],
            ["Mia Testperson"],
            {"stamps": 2, "stamp_pages": 2, "stamps_compared": True},
        ),
        (
            "29-stamp-other-name.pdf",
            [
                signature(1, "Ned Testperson", "agrees"),
                signature(
                    2,
                    "Rex Otherperson",
                    "who",
                    written="Nov 2, 2026 09:07 EST",
                    at=dt.datetime(2026, 11, 2, 14, 7, tzinfo=UTC),
                ),
            ],
            "needs_review",
            ["signers_disagree"],
            ["Ned Testperson"],
            {"stamps": 2, "stamp_pages": 2, "stamps_compared": True, "stamps_who_disagree": 1},
        ),
        (
            "30-stamp-hour-apart.pdf",
            [
                signature(
                    1,
                    "Peg Testperson",
                    "when",
                    written="Nov 2, 2026 10:05 EST",
                    at=dt.datetime(2026, 11, 2, 15, 5, tzinfo=UTC),
                )
            ],
            "needs_review",
            ["signing_times_disagree"],
            ["Peg Testperson"],
            {"stamps": 1, "stamp_pages": 1, "stamps_compared": True, "stamps_when_disagree": 1},
        ),
        (
            "31-stamps-only.pdf",
            [
                signature(1, "Roy Testperson", None),
                signature(2, "Roy Testperson", None),
                signature(2, "Kit Example", None, written="Nov 2, 2026 15:05 CET", at=None),
            ],
            "ready",
            [],
            [],
            {"stamps": 3, "stamp_pages": 2},
        ),
        (
            "33-signer-without-stamp.pdf",
            [signature(1, "Tad Testperson", "agrees")],
            "ready",
            [],
            ["Tad Testperson", "Una Testperson"],
            {
                "stamps": 1,
                "stamp_pages": 1,
                "stamps_compared": True,
                "signers_without_stamp": 1,
            },
        ),
    ],
)
def test_what_the_pipeline_makes_of_each_typed_stamp_file(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    made: dict[str, bytes],
    name: str,
    rows: list[tuple[Any, ...]],
    status: str,
    reasons: list[str],
    signers: list[str],
    counts: dict[str, Any],
) -> None:
    doc_id, _b, _models = processed(w, tmp_path, engines, made[name])
    assert stamp_rows(w, doc_id) == rows
    assert doc(w, doc_id)[0] == status
    assert review_reasons(w, doc_id) == reasons
    assert [row[0] for row in signer_rows(w, doc_id)] == signers
    result = detail(w, doc_id, "signers")
    zero = {
        "stamps": 0,
        "stamp_pages": 0,
        "stamps_compared": False,
        "stamps_who_disagree": 0,
        "stamps_when_disagree": 0,
        "stamps_not_comparable": 0,
        "signers_without_stamp": 0,
        "envelope_stamps": 0,
        "stamps_over_limit": 0,
        "stamp_pages_unread": 0,
    }
    assert {key: result[key] for key in zero} == zero | counts
    assert result["review"] == reasons
    # Every typed page has a good text layer: nothing of these files goes to Textract.
    assert detail(w, doc_id, "text")["pages_ocr"] == 0


@requires_db
def test_what_the_pipeline_makes_of_the_envelope_file(
    w: World, tmp_path: Path, engines: list[Any], made: dict[str, bytes]
) -> None:
    body = made["32-envelope-differs.pdf"]
    other = re.findall(r"Envelope ID: ([0-9a-f-]{36})", page_texts(body)[0])[0]
    doc_id, _b, _models = processed(w, tmp_path, engines, body)
    assert stamp_rows(w, doc_id) == [envelope(1, other, "envelope"), envelope(2, other, "envelope")]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["envelope_ids_disagree"]
    result = detail(w, doc_id, "signers")
    assert (result["stamps"], result["envelope_stamps"]) == (0, 2)
    assert [row[0] for row in signer_rows(w, doc_id)] == ["Sue Testperson"]


def test_the_stamps_time_in_file_28_is_a_minute_before_the_certificates(
    made: dict[str, bytes],
) -> None:
    """They agree within two minutes, written in two zones: 09:05 EST is 14:05 UTC, and the
    certificate says 14:06 UTC."""
    first, _second, certificate = page_texts(made["28-stamps-and-trail.pdf"])
    [found] = stamps.signature_stamps(1, first.replace("\r\n", "\n"))
    assert found.stamp_time == NINE_FIVE
    assert "Signed: 2026-11-02 14:06 UTC" in " ".join(certificate.split())
    assert dt.datetime(2026, 11, 2, 14, 6, tzinfo=UTC) - NINE_FIVE == dt.timedelta(minutes=1)
