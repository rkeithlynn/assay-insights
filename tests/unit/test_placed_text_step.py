"""The pieces of a page's text drawn out of place: through the pipeline (owner, 2026-12-04).

Made-up documents go through the worker's own steps, against a real PostgreSQL, with the
sandbox child's page reader run in this process. The models are stand-ins that read
**"Label: value" from the text they are shown and nothing else**: such a stand-in can only be
right if the text has each value beside its label. On the text as PDFium gives it (the
filled values after the form's last line) it finds nothing.

What is held: file 38's values are extracted and grounded; the text object says which pages
were changed and lists their words in the text's order; the step's event counts them; **a
page a rule places as an audit trail keeps its drawn order, whatever moves the child sent
for it**, and is read as it was drawn; a list of moves that does not fit its text leaves the
page as drawn, and is counted; the signature stamps and the envelope stamp of a changed
page are stored with the words they cover; the chunks of a changed page carry word
positions; and stored text read under the older rules is read afresh once.

Every name, number, date and identifier is made up.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_tss import keys
from assay_workers.sandbox import jobs
from assay_workers.sandbox.runner import PageRecord
from assay_workers.worker import chunking, quality
from assay_workers.worker import run as worker_run
from assay_workers.worker import text as text_step
from tests.unit import placed_pages as pp
from tests.unit.pgtest import requires_db
from tests.unit.stage2 import InProcessPages, NoOcr
from tests.unit.stage3 import Call, FakeModels
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start, text_event, text_object, unique
from tests.unit.test_worker_stage3 import NeverRead, again, detail, field_rows, uploads_of
from tests.unit.test_worker_step6 import deps_for, step

UTC = dt.UTC
EST = dt.timezone(dt.timedelta(hours=-5))


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


# --- Stand-ins that read "Label: value" from the text ---------------------------------------------


def _field(name: str, value: str, page: int, quote: str, **more: Any) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": 0.95, "quote": quote} | more


# A loan application's fields, each by the label the form prints before its value.
APPLICATION = (
    ("applicant_name", r"Applicant name: ([A-Za-z]+ [A-Za-z]+)$"),
    ("employer_name", r"Employer: (.+)$"),
    ("loan_purpose", r"Purpose of loan: (.+)$"),
    ("loan_number", r"Loan number: (\S+)$"),
    ("loan_term_months", r"Loan term \(months\): (\d+)\b"),
    ("interest_rate", r"Interest rate: ([0-9.]+)%"),
)
AMOUNTS = (
    ("loan_amount", r"Loan amount requested: \$([0-9,]+\.\d\d)"),
    ("annual_income", r"Annual income: \$([0-9,]+\.\d\d)"),
    ("monthly_income", r"Monthly income: \$([0-9,]+\.\d\d)"),
)


def by_label_application(call: Call) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for page, text in call.pages.items():
        for name, pattern in APPLICATION:
            if (m := re.search(pattern, text, re.MULTILINE)) is not None:
                fields.append(_field(name, m[1], page, m[0]))
        for name, pattern in AMOUNTS:
            if (m := re.search(pattern, text, re.MULTILINE)) is not None:
                fields.append(_field(name, m[1].replace(",", ""), page, m[0]))
    return {"fields": fields}


# A general form's fields: the kind of value, and the label the form prints before it.
GENERAL = (
    ("party", "Borrower name", r"([A-Za-z]+ [A-Za-z]+)$"),
    ("party", "Co-borrower name", r"([A-Za-z]+ [A-Za-z]+)$"),
    ("reference_number", "Loan number", r"(TEST-[A-Z0-9-]+)\b"),
    ("reference_number", "Routing number", r"(\d{9})\b"),
    ("reference_number", "Account number", r"(\d{10})\b"),
    ("amount", "Payment amount", r"\$([0-9,]+\.\d\d)"),
)


def by_label_general(call: Call) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for page, text in call.pages.items():
        for name, label, value in GENERAL:
            found = re.search(rf"(?<![A-Za-z-]){re.escape(label)}: {value}", text, re.MULTILINE)
            if found is not None:
                fields.append(_field(name, found[1], page, found[0], label=label))
    return {"fields": fields}


def by_label() -> FakeModels:
    return FakeModels(
        answers={
            "record_loan_application": by_label_application,
            "record_general_form": by_label_general,
        }
    )


def processed(
    w: World, tmp_path: Path, engines: list[Any], body: bytes, models: FakeModels
) -> tuple[Any, Any, FakeModels]:
    doc_id, b, job = start(w, body)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    return doc_id, b, models


def values(w: World, doc_id: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Each form's fields: (field, value, page, grounded, masked)."""
    out: dict[str, list[tuple[Any, ...]]] = {}
    for form, name, value, page, grounded, masked, _layer, _confidence in field_rows(w, doc_id):
        out.setdefault(form, []).append((name, value, page, grounded, masked))
    return out


# --- File 38 --------------------------------------------------------------------------------------


@requires_db
def test_file_38s_values_are_read_from_beside_their_labels_and_grounded(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    body = script.filled_apart_files(unique())[script.FILLED_APART_NAME]
    doc_id, b, models = processed(w, tmp_path, engines, body, by_label())

    # The text step changed both pages, and says so in numbers.
    event = text_event(w, doc_id)
    assert (event["pages"], event["pages_native"], event["pages_ocr"]) == (2, 2, 0)
    assert (event["pages_placed"], event["pages_kept_drawn"], event["pages_moves_refused"]) == (
        2,
        0,
        0,
    )
    stored = text_object(w, b, doc_id)
    assert stored["ocr_rules"] == quality.OCR_RULES_VERSION == 3
    for page in stored["pages"]:
        assert page["placed"] is True and page["source"] == "native"
        # The words are listed in the text's order, each found after the one before.
        listed = [word[4] for word in page["words"]]
        assert listed == page["text"].split()
        assert chunking.word_places(page["text"], listed) is not None

    # What the model was shown has each value beside its label.
    [application] = models.of("record_loan_application")
    shown = application.pages[1].split("\n")
    for line in (
        "Applicant name: Nia Testperson",
        "Annual income: $84,000.00 Monthly income: $7,000.00",
        "Loan term (months): 48 Interest rate: 7.25%",
        "Loan number: TEST-F38-0044",
    ):
        assert line in shown

    found = values(w, doc_id)
    assert found["loan_application"] == [
        ("annual_income", "84000.00", 1, True, False),
        ("applicant_name", "Nia Testperson", 1, True, False),
        ("employer_name", "Example Freight Lines, Inc.", 1, True, False),
        ("interest_rate", "7.25", 1, True, False),
        ("loan_amount", "18500.00", 1, True, False),
        ("loan_number", "TEST-F38-0044", 1, True, False),
        ("loan_purpose", "Used vehicle purchase", 1, True, False),
        ("loan_term_months", "48", 1, True, False),
        ("monthly_income", "7000.00", 1, True, False),
    ]
    # The authorization, which no rule places: a general form. Its routing and account
    # numbers are each under their own label, and are masked like every reference number of
    # a general form that is not stored whole elsewhere.
    assert found["general_form"] == [
        ("amount: Payment amount", "312.40", 2, True, False),
        ("party: Borrower name", "Oto Testperson", 2, True, False),
        ("party: Co-borrower name", "Pia Testperson", 2, True, False),
        ("reference_number: Account number", "7712", 2, True, True),
        ("reference_number: Loan number", "0071", 2, True, True),
        ("reference_number: Routing number", "0518", 2, True, True),
    ]
    extract = detail(w, doc_id, "extract")
    assert (extract["fields"], extract["fields_flagged"]) == (15, 0)
    assert extract["fields_quote_not_on_page"] == 0 and extract["fields_value_not_in_quote"] == 0
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


def test_the_same_stand_in_finds_nothing_in_the_text_as_it_was_drawn(
    script: ModuleType,  # noqa: F811
) -> None:
    """Why the test above means something: on PDFium's own order no label has its value
    after it, so a model that reads "Label: value" has nothing to read."""
    for page in pp.seen(script.filled_apart_files()[script.FILLED_APART_NAME]):
        for _name, pattern in (*APPLICATION, *AMOUNTS):
            assert re.search(pattern, page.drawn, re.MULTILINE) is None
        for _name, label, value in GENERAL:
            assert re.search(rf"{re.escape(label)}: {value}", page.drawn, re.MULTILINE) is None
        assert page.changed and page.read.text == page.drawn


# --- Signature stamps and an audit trail ----------------------------------------------------------

NAMES = ["Ava Testperson", "Ben Testperson"]
# A row on one line: the status, the day, the time, the address, the action.
ROW_A_LINE = re.compile(
    r"^(Sent|Viewed|Signed|Completed) (\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d) (AM|PM) EST "
    r"(\d+\.\d+\.\d+\.\d+) (.+)$",
    re.MULTILINE,
)
# A row as a signing service draws it: the day, the time under it, then the rest of the row.
ROW_AS_DRAWN = re.compile(
    r"^(\d{4})-(\d\d)-(\d\d)\n(\d\d):(\d\d):(\d\d) (AM|PM) EST\n"
    r"(Sent|Viewed|Signed|Completed) (\d+\.\d+\.\d+\.\d+) (.+)$",
    re.MULTILINE,
)


def _signing(rows: list[tuple[str, tuple[int, ...], str, str, str]]) -> dict[str, Any]:
    """rows: (status, (year, month, day, hour, minute, second), AM or PM, address, action)."""
    signed: dict[str, str] = {}
    events: list[dict[str, Any]] = []
    for status, (year, month, day, hour, minute, second), half, address, action in rows:
        at = dt.datetime(
            year, month, day, hour % 12 + (12 if half == "PM" else 0), minute, second, tzinfo=EST
        ).isoformat()
        about = [name for name in NAMES if name in action]
        if status == "Signed":
            signed[about[0]] = at
        events.append(
            {
                "signer": NAMES.index(about[0]) + 1 if about else 0,
                "event": action,
                "occurred_at": at,
                "ip_address": address,
                "auth_method": "",
            }
        )
    return {
        "envelope_id": "",
        "signers": [
            {"name": name, "email": "", "signed_at": signed[name]}
            for name in NAMES
            if name in signed
        ],
        "events": events,
    }


def reads_a_row_a_line(call: Call) -> dict[str, Any]:
    """A careful model on a history table: it reads a row only where the status, the time,
    the address and the action stand on one line."""
    text = "\n".join(call.pages.values())
    return _signing(
        [
            (m[1], tuple(int(m[i]) for i in (2, 3, 4, 5, 6, 7)), m[8], m[9], m[10])
            for m in ROW_A_LINE.finditer(text)
        ]
    )


def reads_rows_as_drawn(call: Call) -> dict[str, Any]:
    """The same care on a table drawn a row at a time, each row its date, the time under
    it, and the rest of the row: it reads a row only where those three lines follow each
    other. (Text sorted into lines has the time under the row, and it reads nothing.)"""
    text = "\n".join(call.pages.values())
    return _signing(
        [
            (m[8], tuple(int(m[i]) for i in (1, 2, 3, 4, 5, 6)), m[7], m[9], m[10])
            for m in ROW_AS_DRAWN.finditer(text)
        ]
    )


def stamp_rows(w: World, doc_id: Any) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT page_no, kind, name, time_written, envelope_id, comparison, char_start, "
        "char_end, word_start, word_end FROM assay.signature_stamps WHERE document_id = %s "
        "ORDER BY page_no, char_start",
        doc_id,
    )


@requires_db
def test_stamps_put_where_they_are_printed_are_stored_with_their_words_and_agree_with_the_trail(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """A filled, signed form and an audit trail whose rows are drawn date, time under it,
    the rest beside. The form's values and stamps are put where they are printed; the
    trail has nothing to move, and is read as it was drawn."""
    body = pp.document(script, [pp.stamped_form_page(), pp.history_trail_page()], seed=unique())
    models = FakeModels(
        answers={"record_signing": reads_rows_as_drawn, "record_general_form": by_label_general}
    )
    doc_id, b, models = processed(w, tmp_path, engines, body, models)
    event = text_event(w, doc_id)
    assert (event["pages_placed"], event["pages_kept_drawn"]) == (1, 0)
    stored = text_object(w, b, doc_id)
    assert stored["pages"][0]["placed"] is True and "placed" not in stored["pages"][1]
    [trail] = pp.seen(pp.document(script, [pp.history_trail_page()]))
    assert stored["pages"][1]["text"] == trail.drawn

    # The trail is placed by rule: the model is asked where the form's page belongs, never
    # where the trail's does.
    split_event = detail(w, doc_id, "split")
    assert (split_event["pages_by_rule"], split_event["pages_by_model"]) == (1, 1)
    [asked] = models.of("assign_pages_with_evidence")
    assert list(asked.pages) == [1]
    # Every row of the table is read: six events, and the two people who signed.
    signers = detail(w, doc_id, "signers")
    assert (signers["signers"], signers["signing_events"]) == (2, 6)
    assert w.db.rows(
        "SELECT name, signed_at FROM assay.signers WHERE document_id = %s ORDER BY signed_at",
        doc_id,
    ) == [
        ("Ava Testperson", dt.datetime(2026, 11, 2, 14, 5, 20, tzinfo=UTC)),
        ("Ben Testperson", dt.datetime(2026, 11, 2, 14, 7, 10, tzinfo=UTC)),
    ]

    # Both stamps are read from the form's page, each with its name, and agree with the trail.
    rows = stamp_rows(w, doc_id)
    assert [row[:6] for row in rows] == [
        (1, "signature", "Ava Testperson", pp.STAMP_TIME, None, "agrees"),
        (1, "signature", "Ben Testperson", pp.STAMP_LATER, None, "agrees"),
    ]
    assert (signers["stamps"], signers["stamps_compared"]) == (2, True)
    assert signers["stamps_who_disagree"] == signers["stamps_when_disagree"] == 0
    # A stamp's slice and its words name the same text of the stored page.
    page = stored["pages"][0]
    for _page, _kind, name, written, _id, _c, start_at, end_at, first, last in rows:
        assert page["text"][start_at:end_at] == pp.stamp(name, written)
        assert " ".join(word[4] for word in page["words"][first : last + 1]) == pp.stamp(
            name, written
        )
    assert signers["review"] == []
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


@requires_db
def test_an_audit_trail_by_rule_keeps_its_drawn_order_and_is_read_as_before(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """Owner, 2026-12-04: "A page placed by rule as an audit trail keeps its drawn order.
    Its reading was measured in that order." The trail's page has the service's notice
    line drawn last: a late piece, and the child sends a move for it. The parent runs the
    split's own rules, finds the page an audit trail, and writes it as it was drawn."""
    trail_page = pp.history_trail_page(notice_last=True)
    body = pp.document(script, [pp.form_page(), trail_page], seed=unique())
    models = FakeModels(
        answers={"record_signing": reads_rows_as_drawn, "record_general_form": by_label_general}
    )
    doc_id, b, models = processed(w, tmp_path, engines, body, models)
    event = text_event(w, doc_id)
    assert (event["pages_placed"], event["pages_kept_drawn"], event["pages_moves_refused"]) == (
        1,
        1,
        0,
    )
    [form, trail] = pp.seen(pp.document(script, [pp.form_page(), trail_page]))
    assert form.changed and trail.changed and trail.read.late == 1
    stored = text_object(w, b, doc_id)
    first, second = stored["pages"]
    # The form's values are beside their labels. The trail is byte for byte as drawn, the
    # notice at its end, its words in the drawn order, and it does not say `placed`.
    assert first["placed"] is True and first["text"] == form.text
    assert "placed" not in second and second["text"] == trail.drawn != trail.text
    assert second["text"].split("\n")[-1] == pp.NOTICE
    assert [word[4] for word in second["words"]] == trail.drawn.split()
    # The model that reads the trail is shown that text, and reads every row.
    [signing] = models.of("record_signing")
    assert signing.pages == {2: trail.drawn}
    signers = detail(w, doc_id, "signers")
    assert (signers["signers"], signers["signing_events"]) == (2, 6)
    assert detail(w, doc_id, "split")["pages_by_rule"] == 1


@requires_db
def test_an_audit_trail_drawn_a_column_at_a_time_is_left_as_it_reads_today(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """**What the owner's decision costs, held so that it is seen.** A trail whose history
    table is drawn a column at a time (every status, then every time, ...) has moves by the
    dozen, and they would make it a row a line. It is an audit trail by rule, so it keeps
    its drawn order: a model that needs a row on one line reads none of it, as today."""
    body = pp.document(script, [pp.trail_page()], seed=unique())
    models = FakeModels(answers={"record_signing": reads_a_row_a_line})
    doc_id, b, models = processed(w, tmp_path, engines, body, models)
    event = text_event(w, doc_id)
    assert (event["pages_placed"], event["pages_kept_drawn"]) == (0, 1)
    [seen] = pp.seen(pp.document(script, [pp.trail_page()]))
    assert seen.read.late == 21
    page = text_object(w, b, doc_id)["pages"][0]
    assert "placed" not in page and page["text"] == seen.drawn
    signers = detail(w, doc_id, "signers")
    assert (signers["signers"], signers["signing_events"]) == (0, 0)
    assert "no_signer_read" in review_reasons(w, doc_id)
    # With the moves applied the same model would have read all six rows.
    assert len(ROW_A_LINE.findall(seen.text)) == 6 and not ROW_A_LINE.findall(seen.drawn)


@requires_db
def test_a_trails_second_page_with_no_title_keeps_every_row_and_only_its_notice_moves(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """No rule places the second page (no title, no page marker). Each of its rows goes
    back up the page a line: near, so the rows stay as drawn. Its notice line, drawn last,
    is the one late piece: it becomes the page's first line."""
    pages = [pp.history_trail_page(notice_last=True), pp.history_second_page(notice_last=True)]
    body = pp.document(script, pages, seed=unique())
    doc_id, b, _models = processed(w, tmp_path, engines, body, FakeModels())
    event = text_event(w, doc_id)
    assert (event["pages_placed"], event["pages_kept_drawn"]) == (1, 1)
    first, second = text_object(w, b, doc_id)["pages"]
    [drawn_first, drawn_second] = pp.seen(pp.document(script, pages))
    assert "placed" not in first and first["text"] == drawn_first.drawn
    assert second["placed"] is True
    lines = pp.lines_of(second["text"])
    assert lines[0] == pp.NOTICE and lines[2:] == pp.history_lines(pp.PAGE_TWO_ROWS)
    assert second["text"].split("\n", 1)[1] == drawn_second.drawn.rsplit("\n", 1)[0]


# --- A list of moves that does not fit its text ---------------------------------------------------


class Tampered(InProcessPages):
    """The real page reader, with each record's moves changed on their way to the parent:
    a sandbox child that misbehaves within what a record may hold."""

    def __init__(self, change: Callable[[PageRecord], dict[str, Any]]) -> None:
        super().__init__()
        self._change = change

    def read_text(
        self, source: Path, first: int, last: int, handle: Callable[[PageRecord], None]
    ) -> None:
        def changed(record: PageRecord) -> None:
            # Only a page that has late pieces: the others pass as they are.
            handle(record.model_copy(update=self._change(record)) if record.late else record)

        super().read_text(source, first, last, changed)


@requires_db
@pytest.mark.parametrize(
    "change",
    [
        lambda record: {"moves": [(0, 1, 0, 0)]},  # put at itself
        lambda record: {"moves": [(len(record.text), 1, 0, 0)]},  # past the text's end
        lambda record: {"moves": [*record.moves, record.moves[0]]},  # a word taken twice
        lambda record: {"moves": []},  # over the cap: a count and no list
    ],
)
def test_moves_that_do_not_fit_a_pages_text_leave_it_as_drawn_and_are_counted(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
    change: Callable[[PageRecord], dict[str, Any]],
) -> None:
    body = pp.document(script, [pp.form_page(), pp.letter_page()], seed=unique())
    doc_id, b, job = start(w, body)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, pages=Tampered(change))
    assert worker_run.run(job, deps) == "continue"
    event = text_event(w, doc_id)
    # The form's page had late pieces and an unusable list; the letter had none of either.
    assert (event["pages_placed"], event["pages_kept_drawn"], event["pages_moves_refused"]) == (
        0,
        0,
        1,
    )
    [form, letter] = pp.seen(pp.document(script, [pp.form_page(), pp.letter_page()]))
    first, second = text_object(w, b, doc_id)["pages"]
    assert "placed" not in first and first["text"] == form.drawn
    assert [word[4] for word in first["words"]] == form.drawn.split()
    assert second["text"] == letter.drawn


@requires_db
def test_an_envelope_stamp_drawn_last_is_put_at_the_top_and_stored(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    body = pp.document(script, [pp.enveloped_form_page()], seed=unique())
    doc_id, b, _models = processed(w, tmp_path, engines, body, by_label())
    assert text_event(w, doc_id)["pages_placed"] == 1
    signers = detail(w, doc_id, "signers")
    assert (signers["envelope_stamps"], signers["stamps"]) == (1, 0)
    [row] = stamp_rows(w, doc_id)
    page = text_object(w, b, doc_id)["pages"][0]
    assert row[:2] == (1, "envelope_id") and row[4] == pp.ENVELOPE_ID
    assert page["text"][row[6] : row[7]] == pp.ENVELOPE_LINE
    assert [word[4] for word in page["words"][row[8] : row[9] + 1]] == pp.ENVELOPE_LINE.split()
    # The form's values are read on the same page.
    assert ("party: Borrower name", "Ava Testperson", 1, True, False) in values(w, doc_id)[
        "general_form"
    ]


# --- The search index -----------------------------------------------------------------------------


@requires_db
def test_the_chunks_of_a_changed_page_carry_word_positions(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """Step 10 finds each of a page's words in its text, in the words' order. On a changed
    page the words are listed in the new text's order, so every one is found."""
    body = script.filled_apart_files(unique())[script.FILLED_APART_NAME]
    doc_id, b, _models = processed(w, tmp_path, engines, body, by_label())
    stored = text_object(w, b, doc_id)
    chunks = w.db.rows(
        "SELECT page_no, char_start, char_end, word_start, word_end FROM assay.chunks "
        "WHERE document_id = %s ORDER BY chunk_no",
        doc_id,
    )
    assert [row[0] for row in chunks] == [1, 2]
    for page_no, char_start, char_end, word_start, word_end in chunks:
        page = stored["pages"][page_no - 1]
        # One chunk a page: the whole text, and every word of it.
        assert (char_start, char_end) == (0, len(page["text"]))
        assert (word_start, word_end) == (0, len(page["words"]) - 1)


# --- Text reuse -----------------------------------------------------------------------------------


@requires_db
def test_process_again_reuses_the_changed_text_and_counts_its_pages_again(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    body = script.filled_apart_files(unique())[script.FILLED_APART_NAME]
    doc_id, b, job = start(w, body)
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}
    second = again(w, b, doc_id, 2)
    deps = deps_for(w, second, b.tenant_id, tmp_path, engines, pages=NeverRead(), ocr=NoOcr())
    assert worker_run.run(second, deps) == "continue"
    event = text_event(w, doc_id)
    assert event["reused"] is True and event["pages_placed"] == 2
    # A reused object says which pages were changed, and nothing of what was kept or refused.
    assert "pages_kept_drawn" not in event and "pages_moves_refused" not in event
    assert uploads_of(w, b, keys.text_key(doc_id)) == 1


@requires_db
def test_text_stored_in_the_order_it_was_drawn_is_read_afresh_once_and_changed(
    script: ModuleType,  # noqa: F811
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    """A text object of the rules before (2) has a filled form's page as it was drawn. It is
    not reused: "Process again" reads the text afresh, puts the values where they are
    printed, and writes a new version.
    The attempt after that reuses the new one."""
    body = script.filled_apart_files(unique())[script.FILLED_APART_NAME]
    doc_id, b, job = start(w, body)
    assert worker_run.run(job, deps_for(w, job, b.tenant_id, tmp_path, engines)) == "continue"
    text_key = keys.text_key(doc_id)
    [stored] = w.storage.buckets.objects[(b.bucket, text_key)]
    value = json.loads(stored.body)
    # As the deployed worker wrote it: the rules before, the pages in the order drawn.
    value["ocr_rules"] = 2
    for page, seen in zip(value["pages"], pp.seen(body), strict=True):
        del page["placed"]
        page["text"] = seen.drawn
        page["words"] = [[0, 0, 0, 0, word] for word in seen.drawn.split()]
    stored.body = json.dumps(value).encode()
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    second = again(w, b, doc_id, 2)
    pages = InProcessPages()
    deps = deps_for(w, second, b.tenant_id, tmp_path, engines, pages=pages, models=by_label())
    assert worker_run.run(second, deps) == "continue"
    assert pages.text_calls == [(1, 2)]
    assert uploads_of(w, b, text_key) == 2
    event = text_event(w, doc_id)
    assert "reused" not in event and event["pages_placed"] == 2
    fresh = text_object(w, b, doc_id)
    assert fresh["ocr_rules"] == 3 and all(page["placed"] is True for page in fresh["pages"])
    assert "Applicant name: Nia Testperson" in fresh["pages"][0]["text"].split("\n")
    assert ("applicant_name", "Nia Testperson", 1, True, False) in [
        row[1:6] for row in field_rows(w, doc_id, 2)
    ]
    assert step(w, "release", b.tenant_id, doc_id) == {"worker_started": True}

    third = again(w, b, doc_id, 3)
    deps = deps_for(w, third, b.tenant_id, tmp_path, engines, pages=NeverRead(), ocr=NoOcr())
    assert worker_run.run(third, deps) == "continue"
    assert uploads_of(w, b, text_key) == 2 and text_event(w, doc_id)["reused"] is True


# --- What the text object says of a page ----------------------------------------------------------


DRAWN = {"text": "Label:\nvalue", "words": [[1, 2, 3, 4, "Label:"], [5, 6, 7, 8, "value"]]}
MOVED = {"text": "Label: value", "words": [[1, 2, 3, 4, "Label:"], [5, 6, 7, 8, "value"]]}


def _facts(spool: Any, page: int = 1, ocr: str | None = None, moves: bool = True) -> Any:
    """A page whose text layer is `DRAWN`, with `MOVED` beside it when it has moves that
    fit; `ocr`: it went to Textract, which read that."""
    fact = text_step.PageFacts(
        page=page,
        width=612.0,
        height=792.0,
        rotation=0,
        image_coverage=0.0,
        annotations=0,
        quality=1.0,
        layer_chars=11,
        layer_usable=True,
        to_textract=ocr is not None,
        layer_at=spool.add(DRAWN),
        moved_at=spool.add(MOVED) if moves else None,
    )
    if ocr is not None:
        fact.ocr_at = spool.add({"text": ocr, "words": []})
    return fact


def _object_of(tmp_path: Path, **facts: Any) -> dict[str, Any]:
    spool = text_step.Spool(tmp_path / "pages.jsonl")
    try:
        ocr = "LABEL: VALUE" if facts.pop("to_textract", False) else None
        fact = _facts(spool, ocr=ocr, moves=facts.pop("moves", True))
        for name, value in facts.items():
            setattr(fact, name, value)
        with spool.reader() as reader:
            return text_step._page_object(fact, reader)
    finally:
        spool.close()


def test_a_page_says_placed_only_when_its_text_has_its_moves_applied(tmp_path: Path) -> None:
    """`placed: true` on a page whose own text has its moves applied. A page read by OCR
    says it of its kept text layer, which is not the page's text. A page with no move, one
    whose moves did not fit, and one kept as drawn have no such key at all, and the drawn
    text: their object is what it was before this change."""
    plain = _object_of(tmp_path, moves=False)
    assert "placed" not in plain and plain["text"] == DRAWN["text"]
    assert set(plain) == {
        "page",
        "source",
        "quality_score",
        "ocr_confidence",
        "width",
        "height",
        "rotation",
        "image_coverage",
        "annotations",
        "char_count",
        "text",
        "words",
    }
    # Moves that fit, not yet decided or kept as drawn: the drawn text.
    assert _object_of(tmp_path) == plain == _object_of(tmp_path, kept_drawn=True)
    assert _object_of(tmp_path, moves=False, moves_refused=True) == plain
    changed = _object_of(tmp_path, placed=True)
    assert changed == plain | {"placed": True, "text": MOVED["text"], "words": MOVED["words"]}
    by_ocr = _object_of(tmp_path, placed=True, to_textract=True)
    assert "placed" not in by_ocr and by_ocr["text"] == "LABEL: VALUE"
    assert by_ocr["text_layer"] == {"is_source": False, "text": "Label: value", "placed": True}
    kept = _object_of(tmp_path, kept_drawn=True, to_textract=True)
    assert kept["text_layer"] == {"is_source": False, "text": "Label:\nvalue"}


def test_the_rules_judge_a_page_on_the_text_the_split_step_will_read(tmp_path: Path) -> None:
    """Which pages keep their drawn order is decided once every page's text is in hand, on
    each page's own text: what Textract read for a page that went there, its text layer
    otherwise."""
    trail = "AUDIT TRAIL\nDocument ID: 0f6d3c1e\n2026-11-02\n09:02:11 AM EST\nSent 192.0.2.44"
    spool = text_step.Spool(tmp_path / "pages.jsonl")
    try:
        facts = {
            # Its own text has moves: applied.
            1: _facts(spool, 1),
            # Read by OCR as an audit trail: its text layer keeps its drawn order.
            2: _facts(spool, 2, ocr=trail),
            # Read by OCR as something else: its text layer has its moves applied.
            3: _facts(spool, 3, ocr="To whom it may concern,"),
            # No move: nothing to decide.
            4: _facts(spool, 4, moves=False),
            # Textract would not read it: no text, so it goes on from the page before it.
            5: _facts(spool, 5, ocr=""),
        }
        facts[5].ocr_at = None
        text_step._place(facts, spool)
    finally:
        spool.close()
    assert {page: (fact.placed, fact.kept_drawn) for page, fact in facts.items()} == {
        1: (True, False),
        2: (False, True),
        3: (True, False),
        4: (False, False),
        5: (True, False),
    }


def test_the_child_sends_the_drawn_text_and_the_moves_and_decides_nothing(
    script: ModuleType,  # noqa: F811
) -> None:
    """The page record the `text` job writes: the text and the words as the page was drawn,
    the moves beside them, and no word on whether they are applied."""
    import pypdfium2
    import pypdfium2.raw as pdfium

    for page_pieces, late in ((pp.form_page(), 8), (pp.letter_page(), 0)):
        pdf = pypdfium2.PdfDocument(pp.document(script, [page_pieces]))
        try:
            record = jobs._page_record(pdfium, pdf[0], 1)
        finally:
            pdf.close()
        assert "placed" not in record
        assert record["late"] == late == len(record["moves"])
        assert [word[4] for word in record["words"]] == record["text"].split()
        [seen] = pp.seen(pp.document(script, [page_pieces]))
        assert record["text"] == seen.drawn
        # What the parent's model accepts, as it is.
        PageRecord.model_validate_json(json.dumps(record))
