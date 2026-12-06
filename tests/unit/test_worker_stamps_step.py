"""The signers step reads the stamps on the pages and holds them to the audit trail (owner,
2026-12-01 and 2026-12-02): the four cases and each kind of disagreement, on the made-up test
files of `scripts/make_test_files.py` (28 to 33, and 22).

Against a real PostgreSQL 17, signed in as `app_worker` and bound with the grant's token. The
page jobs run in this process; Textract and the model are stand-ins. No test calls a model:
the stamps are read by rule, and the model stand-in is asked only what the steps always ask.

- A stamp is a `signature_stamps` row, a slice of its page's text. **It is never a signer**:
  no stamp becomes a `signers` row, and a stamp's time is no signer's or signing event's.
- Stamps are read on the pages of forms only, never on an audit-trail page.
- Who disagrees, when disagrees and an envelope stamp that is not the certificate's are
  reasons for review, each by its own code. A time that cannot be compared and a signer with
  no stamp are counted, and are never a reason.
- A stamp's name is a value from the page: in the tenant's own table and fields object, and
  in no log, no event and no master view.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_workers.worker import run as worker_run
from assay_workers.worker.ocr import PageRefused
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import FakeOcr, ocr_page
from tests.unit.stage3 import Call, FakeModels, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import make, start, text_object, unique
from tests.unit.test_worker_stage3 import detail, fields_object
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db

UTC = dt.UTC
NINE_FIVE = dt.datetime(2026, 11, 2, 14, 5, tzinfo=UTC)  # 09:05 EST
WRITTEN = "Nov 2, 2026 09:05 EST"


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def typed(pages: list[list[str]]) -> bytes:
    """The pages as a typed PDF that is this run's own (never a duplicate of another test's)."""
    body: bytes = make.pdf(make._with_run(pages, unique()))
    return body


def every_signer(call: Call) -> dict[str, Any]:
    """A careful model on a certificate of completion: every signer it names, each with the
    event of their signing."""
    text = "\n".join(call.pages.values())
    envelope = re.search(r"Envelope ID: ([0-9a-f-]{36})", text)
    signers: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    found = re.finditer(
        r"Signer: ([A-Za-z ]+?) <([^>]+)>\s+Signed: (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) UTC", text
    )
    for number, match in enumerate(found, 1):
        at = f"{match[3]}T{match[4]}:00+00:00"
        signers.append({"name": match[1].strip(), "email": match[2], "signed_at": at})
        events.append(
            {
                "signer": number,
                "event": "Signed",
                "occurred_at": at,
                "ip_address": "198.51.100.7",
                "auth_method": "email",
            }
        )
    return {
        "envelope_id": "" if envelope is None else envelope[1],
        "signers": signers,
        "events": events,
    }


def processed(
    w: World, tmp_path: Path, engines: list[Any], body: bytes, **options: Any
) -> tuple[uuid.UUID, Any, FakeModels]:
    doc_id, b, job = start(w, body)
    models = options.pop("models", None) or reads_the_package(record_signing=every_signer)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models, **options)
    assert worker_run.run(job, deps) == "continue"
    return doc_id, b, models


def stamp_rows(w: World, doc_id: uuid.UUID, attempt: int = 1) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT page_no, kind, platform, name, time_written, stamp_time, envelope_id, "
        "comparison, text_layer_match, signer_id IS NOT NULL FROM assay.signature_stamps "
        "WHERE document_id = %s AND attempt = %s ORDER BY page_no, char_start",
        doc_id,
        attempt,
    )


def signer_rows(w: World, doc_id: uuid.UUID) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT name, signed_at, source FROM assay.signers WHERE document_id = %s "
        "ORDER BY signed_at",
        doc_id,
    )


def signature(page: int, name: str, comparison: str | None, **changes: Any) -> tuple[Any, ...]:
    """A signature stamp's row as `stamp_rows` reads it."""
    row = {
        "written": WRITTEN,
        "at": NINE_FIVE,
        "layer": None,
        "matched": comparison in ("agrees", "when", "not_comparable"),
    } | changes
    return (
        page,
        "signature",
        "acrobat_sign",
        name,
        row["written"],
        row["at"],
        None,
        comparison,
        row["layer"],
        row["matched"],
    )


def envelope(page: int, identifier: str, comparison: str | None) -> tuple[Any, ...]:
    return (page, "envelope_id", None, None, None, None, identifier, comparison, None, False)


# What the signers event says of the stamps when a document has none of any kind.
NO_STAMPS = {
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


def stamps_of(result: dict[str, Any]) -> dict[str, Any]:
    return {key: result[key] for key in NO_STAMPS}


# --- An audit trail and stamps that agree ---------------------------------------------------------


def test_stamps_and_an_audit_trail_that_agree(w: World, tmp_path: Path, engines: list[Any]) -> None:
    """File 28: the same name on both forms, and the certificate's time a minute after the
    stamps', written in another zone. Nothing to review."""
    doc_id, b, _models = processed(w, tmp_path, engines, typed(make.stamps_agree_pages()))
    assert stamp_rows(w, doc_id) == [
        signature(1, "Mia Testperson", "agrees"),
        signature(2, "Mia Testperson", "agrees"),
    ]
    assert detail(w, doc_id, "signers") == {
        "audit_trail": True,
        "signers": 1,
        "signing_events": 1,
        "values_dropped": 0,
        "stamps": 2,
        "stamp_pages": 2,
        "stamps_compared": True,
        "stamps_who_disagree": 0,
        "stamps_when_disagree": 0,
        "stamps_not_comparable": 0,
        "signers_without_stamp": 0,
        "envelope_stamps": 0,
        "stamps_over_limit": 0,
        "stamp_pages_unread": 0,
        "signature_check": "not_available",
        "model_calls": 1,
        "model_retries": 0,
        "answers_refused": {},  # Q7 to Q10 (owner, 2026-12-06)
        "review": [],
    }
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []

    # A stamp is a slice of its page's source text, with the page's words it covers.
    pages = text_object(w, b, doc_id)["pages"]
    slices = w.db.rows(
        "SELECT page_no, char_start, char_end, word_start, word_end "
        "FROM assay.signature_stamps WHERE document_id = %s ORDER BY page_no",
        doc_id,
    )
    for page_no, first, last, word_start, word_end in slices:
        page = pages[page_no - 1]
        assert page["text"][first:last] == f"Mia Testperson ({WRITTEN})"
        if page.get("words"):
            covered = " ".join(str(word[4]) for word in page["words"][word_start : word_end + 1])
            assert "Mia" in covered and "EST)" in covered
        else:
            assert (word_start, word_end) == (None, None)


def test_a_stamp_is_never_a_signer_and_its_time_is_no_signers(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """D1 (owner, 2026-12-02): `signers` holds the audit trail's signers and nothing of a
    stamp. The trail says 14:06; the stamps say 14:05: the signer's time is the trail's, and
    so is the signing event's."""
    doc_id, b, _models = processed(w, tmp_path, engines, typed(make.stamps_agree_pages()))
    assert signer_rows(w, doc_id) == [
        ("Mia Testperson", dt.datetime(2026, 11, 2, 14, 6, tzinfo=UTC), "audit_trail")
    ]
    assert w.db.rows(
        "SELECT event, occurred_at FROM assay.signing_events WHERE document_id = %s", doc_id
    ) == [("Signed", dt.datetime(2026, 11, 2, 14, 6, tzinfo=UTC))]
    row = w.db.row("SELECT count(*) FROM assay.signature_stamps WHERE document_id = %s", doc_id)
    assert row is not None and row[0] == 2
    # The fields object keeps the two apart too: what the trail said, and what the pages show.
    trail = fields_object(w, b, doc_id)["audit_trail"]
    assert [s["signed_at"] for s in trail["trails"][0]["signers"]] == ["2026-11-02T14:06:00+00:00"]
    assert [(s["name"], s["stamp_time"], s["comparison"]) for s in trail["stamps"]] == [
        ("Mia Testperson", "2026-11-02T09:05:00-05:00", "agrees"),
        ("Mia Testperson", "2026-11-02T09:05:00-05:00", "agrees"),
    ]


# --- Each kind of disagreement --------------------------------------------------------------------


def test_a_stamp_that_names_someone_the_trail_does_not_have_needs_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 29."""
    doc_id, _b, _models = processed(w, tmp_path, engines, typed(make.stamp_other_name_pages()))
    assert stamp_rows(w, doc_id) == [
        signature(1, "Ned Testperson", "agrees"),
        signature(
            2,
            "Rex Otherperson",
            "who",
            written="Nov 2, 2026 09:07 EST",
            at=dt.datetime(2026, 11, 2, 14, 7, tzinfo=UTC),
        ),
    ]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {
        "stamps": 2,
        "stamp_pages": 2,
        "stamps_compared": True,
        "stamps_who_disagree": 1,
    }
    assert result["review"] == ["signers_disagree"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signers_disagree"]
    # The other name is on the page: it is not made a signer.
    assert [row[0] for row in signer_rows(w, doc_id)] == ["Ned Testperson"]


def test_a_trail_from_which_no_signer_was_read_leaves_the_stamps_uncompared(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """Owner, 2026-12-02: file 28's pages, and a model that reads no signer from the
    certificate. The stamps are not compared: no stamp is a disagreement on who signed. The
    reasons already raised for the trail stand on their own, and are the only ones."""

    def nobody(call: Call) -> dict[str, Any]:
        return {"envelope_id": "", "signers": [], "events": []}

    doc_id, b, _models = processed(
        w,
        tmp_path,
        engines,
        typed(make.stamps_agree_pages()),
        models=reads_the_package(record_signing=nobody),
    )
    assert stamp_rows(w, doc_id) == [
        signature(1, "Mia Testperson", None),
        signature(2, "Mia Testperson", None),
    ]
    result = detail(w, doc_id, "signers")
    assert (result["audit_trail"], result["signers"], result["signing_events"]) == (True, 0, 0)
    assert stamps_of(result) == NO_STAMPS | {"stamps": 2, "stamp_pages": 2}
    assert result["stamps_compared"] is False
    assert result["review"] == ["no_signer_read", "no_signing_event_read"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["no_signer_read", "no_signing_event_read"]
    assert signer_rows(w, doc_id) == []
    stored = fields_object(w, b, doc_id)["audit_trail"]["stamps"]
    assert [s["comparison"] for s in stored] == [None, None]


def test_a_stamp_an_hour_from_the_trails_time_needs_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 30."""
    doc_id, _b, _models = processed(w, tmp_path, engines, typed(make.stamp_hour_apart_pages()))
    assert stamp_rows(w, doc_id) == [
        signature(
            1,
            "Peg Testperson",
            "when",
            written="Nov 2, 2026 10:05 EST",
            at=dt.datetime(2026, 11, 2, 15, 5, tzinfo=UTC),
        )
    ]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {
        "stamps": 1,
        "stamp_pages": 1,
        "stamps_compared": True,
        "stamps_when_disagree": 1,
    }
    assert result["review"] == ["signing_times_disagree"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signing_times_disagree"]
    # The signer keeps the trail's time: the stamp's is never copied into it.
    assert signer_rows(w, doc_id) == [
        ("Peg Testperson", dt.datetime(2026, 11, 2, 14, 5, tzinfo=UTC), "audit_trail")
    ]


def test_an_envelope_stamp_that_is_not_the_certificates_needs_review(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 32: the two forms carry another envelope's stamp."""
    pages = make.envelope_differs_pages()
    other = pages[0][0].removeprefix("Envelope ID: ")
    own = pages[2][0].removeprefix("Envelope ID: ")
    assert other != own
    doc_id, b, _models = processed(w, tmp_path, engines, typed(pages))
    # The certificate's own page is never read for stamps: only the two forms.
    assert stamp_rows(w, doc_id) == [envelope(1, other, "envelope"), envelope(2, other, "envelope")]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {"envelope_stamps": 2}
    assert result["review"] == ["envelope_ids_disagree"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["envelope_ids_disagree"]
    assert fields_object(w, b, doc_id)["audit_trail"]["trails"][0]["envelope_id"] == own


def test_an_envelope_stamp_that_is_the_certificates_is_no_reason(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 22: every page stamped with the certificate's own envelope ID."""
    pages = make.stamped_pages(unique())
    own = pages[0][0].removeprefix("Envelope ID: ")
    doc_id, _b, _models = processed(w, tmp_path, engines, make.pdf(pages))
    assert stamp_rows(w, doc_id) == [envelope(1, own, "agrees"), envelope(2, own, "agrees")]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {"envelope_stamps": 2}
    assert result["review"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


# --- The other direction: a note only -------------------------------------------------------------


def test_a_signer_of_the_trail_with_no_stamp_is_counted_and_is_no_reason(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 33: two signers in the certificate, a stamp for one."""
    doc_id, _b, _models = processed(w, tmp_path, engines, typed(make.without_stamp_pages()))
    assert stamp_rows(w, doc_id) == [signature(1, "Tad Testperson", "agrees")]
    assert [row[0] for row in signer_rows(w, doc_id)] == ["Tad Testperson", "Una Testperson"]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {
        "stamps": 1,
        "stamp_pages": 1,
        "stamps_compared": True,
        "signers_without_stamp": 1,
    }
    assert result["review"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


# --- Stamps only, and neither ---------------------------------------------------------------------


def test_stamps_with_no_audit_trail_are_ordinary(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """File 31: two forms and no certificate. One name on both pages (once after the form's
    "X" mark, with a date after it on the line) and a stamp whose zone is not read. Compared
    with nothing; no call about signers; no signer; nothing to review."""
    doc_id, _b, models = processed(w, tmp_path, engines, typed(make.stamps_only_pages()))
    assert stamp_rows(w, doc_id) == [
        signature(1, "Roy Testperson", None),
        signature(2, "Roy Testperson", None),
        # A zone that is not one of the owner's: the time is kept as the page writes it.
        signature(2, "Kit Example", None, written="Nov 2, 2026 15:05 CET", at=None),
    ]
    assert models.of("record_signing") == []
    assert signer_rows(w, doc_id) == []
    assert detail(w, doc_id, "signers") == {
        "audit_trail": False,
        "signers": 0,
        "signing_events": 0,
        "values_dropped": 0,
        **NO_STAMPS,
        "stamps": 3,
        "stamp_pages": 2,
        "signature_check": "not_available",
        "model_calls": 0,
        "model_retries": 0,
        "answers_refused": {},  # Q7 to Q10 (owner, 2026-12-06)
        "review": [],
    }
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


def test_a_document_with_neither_has_no_stamp_row_and_says_so_in_counts(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    pages = make._package(make.NOTE, "Package N", "Jane Testperson", "TEST-N")[:2]
    doc_id, _b, _models = processed(w, tmp_path, engines, typed(pages))
    assert stamp_rows(w, doc_id) == []
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS and result["audit_trail"] is False
    assert result["review"] == []
    assert doc(w, doc_id)[0] == "ready"


def test_an_audit_trail_with_no_stamps_is_as_it_always_was(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """01's kind: nothing is missing, and a signer with no stamp is not even counted when
    the pages carry no stamp at all."""
    pages = make.package("Package T", "Jane Testperson", "TEST-T", unique())
    doc_id, _b, _models = processed(w, tmp_path, engines, make.pdf(pages))
    assert stamp_rows(w, doc_id) == []
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS and result["audit_trail"] is True
    assert (result["signers"], result["review"]) == (1, [])
    assert doc(w, doc_id)[0] == "ready"


# --- Where stamps are read ------------------------------------------------------------------------


def test_an_audit_trail_page_is_never_read_for_stamps(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """The trail must not agree, or disagree, with itself: a line of the certificate that
    has the form of a stamp, and its own envelope ID, are not stamps on the pages."""
    pages = make.stamps_agree_pages()
    pages[2] = [
        f"Envelope ID: {uuid.uuid4()}",
        *pages[2],
        "Rex Otherperson (Nov 2, 2026 09:07 EST)",
    ]
    doc_id, _b, _models = processed(w, tmp_path, engines, typed(pages))
    assert stamp_rows(w, doc_id) == [
        signature(1, "Mia Testperson", "agrees"),
        signature(2, "Mia Testperson", "agrees"),
    ]
    assert detail(w, doc_id, "signers")["review"] == []
    assert doc(w, doc_id)[0] == "ready"


def test_a_stamp_on_a_page_read_by_ocr_says_whether_the_text_layer_has_it_too(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """A typed form with a picture pasted on it goes to Textract and keeps its text layer.
    A stamp that is in both is `same`; one only the picture has is `absent`."""
    in_both = f"Ray Testperson ({WRITTEN})"
    builder = make.Pages(f"stamps-ocr:{unique()}")
    builder.page(
        typed=[make.NOTE, f"Test run: {unique()}", "", "PAYSTUB - Example Employer, Inc.", in_both],
        scan=["ATTACHED COPY", "SIGNED ABOVE"],
        scan_box=(0, 60, 612, 316.8),
    )
    read = (
        "PAYSTUB - Example Employer, Inc.\n"
        f"Employee signature: {in_both}\n"
        "Witness: Kit Example (Nov 2, 2026 09:06 EST) [seal]"
    )
    ocr = FakeOcr(default=lambda: ocr_page(read))
    doc_id, b, _models = processed(w, tmp_path, engines, builder.build(), ocr=ocr)
    [page] = text_object(w, b, doc_id)["pages"]
    assert page["source"] == "ocr" and in_both in " ".join(page["text_layer"]["text"].split())
    assert stamp_rows(w, doc_id) == [
        signature(1, "Ray Testperson", None, layer="same"),
        signature(
            1,
            "Kit Example",
            None,
            written="Nov 2, 2026 09:06 EST",
            at=dt.datetime(2026, 11, 2, 14, 6, tzinfo=UTC),
            layer="absent",
        ),
    ]
    # Its words on the page, by their place in the page's word list.
    positions = w.db.rows(
        "SELECT name, word_start, word_end FROM assay.signature_stamps WHERE document_id = %s "
        "ORDER BY char_start",
        doc_id,
    )
    words = [str(word[4]) for word in page["words"]]
    for name, first, last in positions:
        assert " ".join(words[first : last + 1]).startswith(name)
        assert words[last].endswith("EST)")


def test_a_form_page_that_could_not_be_read_is_counted_beside_the_stamps(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """Stamps on a page Textract would not read are not known: the event says how many such
    pages there were, and the panel says it beside the stamps' count."""
    body = make.scanned("Package U", "Ann Testperson", "TEST-U", unique())
    application = (
        "UNIFORM RESIDENTIAL LOAN APPLICATION - PACKAGE U\n"
        "BORROWER: ANN TESTPERSON\n"
        f"ANN TESTPERSON ({WRITTEN})"
    )
    # Two pictures are read at once: the first two answers go to pages 1 and 2 in either
    # order, and the third to page 3, which is therefore the one Textract will not read.
    ocr = FakeOcr(
        answers=[
            ocr_page(application),
            ocr_page("GENERAL TERMS\nNOTHING SIGNED HERE"),
            PageRefused("UnsupportedDocumentException"),
        ]
    )
    doc_id, b, _models = processed(w, tmp_path, engines, body, ocr=ocr, models=FakeModels())
    # The stamp is on the page whose text has it: page 1 or page 2.
    pages = text_object(w, b, doc_id)["pages"]
    [stamped] = [n for n, page in enumerate(pages, 1) if WRITTEN in (page.get("text") or "")]
    # A name in capitals, as a scan's text can be, is a name all the same.
    assert stamp_rows(w, doc_id) == [signature(stamped, "ANN TESTPERSON", None)]
    result = detail(w, doc_id, "signers")
    assert stamps_of(result) == NO_STAMPS | {
        "stamps": 1,
        "stamp_pages": 1,
        "stamp_pages_unread": 1,
    }
    # The unread page is the text step's reason for review; the stamps add none.
    assert result["review"] == []
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["pages_unread"]


# --- A stamp's name is data ----------------------------------------------------------------------

MARKER = "Quokkavelvet"


def test_a_stamps_name_and_time_reach_no_log_no_event_and_no_master_view(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The name is in the tenant's own stamp row and fields object, where what a page says
    belongs, and nowhere else: no log record, no document event, no usage or audit row, no
    signer, and no view in schema `platform` (master roles see a count)."""
    caplog.set_level(logging.DEBUG)
    name = f"{MARKER} Testperson"
    pages = make.stamped_package(
        "M",
        "Jane Testperson",
        [("Jane Testperson", "signer@example.test", "2026-11-02 14:05 UTC")],
        [f"X {make.stamp(name, 'Nov 2, 2026 09:07 EST')}   Date: 11/02/2026"],
        ["Employee signature: on file"],
    )
    doc_id, b, _models = processed(w, tmp_path, engines, typed(pages))
    assert stamp_rows(w, doc_id) == [
        signature(
            1,
            name,
            "who",
            written="Nov 2, 2026 09:07 EST",
            at=dt.datetime(2026, 11, 2, 14, 7, tzinfo=UTC),
        )
    ]
    assert MARKER in json.dumps(fields_object(w, b, doc_id))
    with psycopg.connect(w.db.url) as conn:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'assay'"
            ).fetchall()
        ]
        assert "signature_stamps" in tables
        for table in tables:
            found = conn.execute(
                f'SELECT count(*) FROM assay."{table}" t WHERE t::text LIKE %s',  # nosec B608
                (f"%{MARKER}%",),
            ).fetchone()
            assert found is not None
            assert (found[0] >= 1) is (table == "signature_stamps"), table
        views = conn.execute(
            "SELECT viewname FROM pg_views WHERE schemaname = 'platform'"
        ).fetchall()
        assert views
        for (view,) in views:
            found = conn.execute(
                f'SELECT count(*) FROM platform."{view}" v WHERE v::text LIKE %s',  # nosec B608
                (f"%{MARKER}%",),
            ).fetchone()
            assert found is not None and found[0] == 0, view
        # The master step view has the count, and the reasons as a number.
        shown = conn.execute(
            "SELECT stamps, review_reasons FROM platform.ingestion_events_v "
            "WHERE document_id = %s AND step = 'signers' AND status = 'continue'",
            (doc_id,),
        ).fetchall()
    assert shown == [(1, 1)]
    for record in caplog.records:
        assert MARKER not in record.getMessage() and MARKER not in repr(record.__dict__)
        assert "09:07" not in record.getMessage()
    assert MARKER not in caplog.text


def test_the_stamps_are_read_by_rule_and_ask_no_model_anything_more(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """No call is made for the stamps, so nothing is billed for them: the calls of a document
    with stamps are the calls of the same document without them."""
    with_stamps = make.stamps_agree_pages()
    without = [
        [line for line in page if "signature:" not in line] for page in make.stamps_agree_pages()
    ]
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    _id, _b, stamped = processed(w, tmp_path / "a", engines, typed(with_stamps))
    _id, _b, plain = processed(w, tmp_path / "b", engines, typed(without))
    assert [call.tool.name for call in stamped.calls] == [call.tool.name for call in plain.calls]
    assert sorted(call.tool.name for call in stamped.calls) == [
        "record_loan_application",
        "record_paystub",
        "record_signing",
    ]
    # And no instruction of any call was made from a page's words: the system prompts of the
    # two runs are the same text.
    assert [call.system for call in stamped.calls] == [call.system for call in plain.calls]
