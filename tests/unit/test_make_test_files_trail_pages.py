"""Files 46 and 47 of `scripts/make_test_files.py` (owner, 2026-12-05).

On a real document the audit trail's last rows are on a page of their own, with no title:
the page went to the model. `split.trail_goes_on` now places such a page by rule.

- **File 46**: a loan application, a paystub, and an audit trail of ten rows whose last
  five are on a second page, as a table drawn cell by cell reads: a date on a line, its
  time on the next, then the row's other cells. The rule places the second trail page, no
  model is asked where any page belongs, and the signers step is shown both pages.
- **File 47**, the counter-example: a page straight after a trail that is mostly dates and
  times and belongs to another form (a log of visits). It is **not** read as trail: no
  rule places it, and it goes to the model.

Read from the files themselves, as the command writes them and the pipeline's own code
reads them. Every name, time, address and ID is made up.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import placed, split
from tests.unit import placed_pages as pp
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage3 import detail
from tests.unit.test_worker_stamps_step import processed

RUN = "20261205-000000-abcdef"
LOAN, PAYSTUB, AUDIT, GENERAL = "loan_application", "paystub", "audit_trail", "general_form"


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:  # noqa: F811
    files: dict[str, bytes] = script.trail_pages_files(RUN)
    assert tuple(files) == ("46-trail-two-pages.pdf", "47-dates-after-trail.pdf")
    assert tuple(files) == script.TRAIL_NAMES
    return files


def written(body: bytes) -> list[str]:
    """Each page's text as the text step writes it."""
    pages = pp.seen(body)
    assert all(not page.read.moves for page in pages)  # typed top down: nothing is moved
    return [page.text for page in pages]


def rules(texts: list[str]) -> dict[int, Any]:
    return split.by_rules(placed._Texts(len(texts), lambda n: texts[n - 1]))


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    found: list[Any] = []
    yield found
    for engine in found:
        engine.dispose()


def test_the_files_are_the_same_bytes_without_a_run_and_new_bytes_with_one(
    script: ModuleType,  # noqa: F811
) -> None:
    plain = script.trail_pages_files()
    assert plain == script.trail_pages_files()
    assert all(body.startswith(b"%PDF-") for body in plain.values())
    for name in script.TRAIL_NAMES:
        assert script.trail_pages_files("run-a")[name] != plain[name]
    for pages in (script.trail_two_pages(), script.dates_after_trail_pages()):
        assert max(len(page) for page in pages) <= script.TYPED_PAGE_LINES
        assert max(len(line) for page in pages for line in page) <= script.TYPED_LINE_CHARS


# --- File 46 ---------------------------------------------------------------------------------


def test_the_trails_second_page_holds_only_its_last_rows(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    texts = written(made[script.TRAIL_PAGES_NAME])
    assert len(texts) == 4
    last = [line for line in texts[3].splitlines() if line.strip()]
    rows = script.HISTORY_ROWS[script.TRAIL_FIRST_PAGE_ROWS :]
    assert len(rows) == 5
    # The note, the run's line, the notice; then the rows, a date and its time first; then
    # the footer. No title, no heading, nothing else.
    assert last[:3] == [script.NOTE, f"Test run: {RUN}", script.HISTORY_NOTICE]
    assert last[-1] == script.trail_footer("TEST-046")
    assert last[3:-1] == script.cell_rows(rows)
    assert last.count(script.HISTORY_DAY) == 5
    for at, line in enumerate(last):
        if line == script.HISTORY_DAY:
            assert last[at + 1] == rows[last[: at + 1].count(script.HISTORY_DAY) - 1][1]
    assert split.title_line_of(split.heading_of(texts[3])) is None
    # The trail's first page has its title and its first five rows.
    assert split.title_line_of(split.heading_of(texts[2])) == (AUDIT, "audit trail")
    assert texts[2].count(script.HISTORY_DAY) == script.TRAIL_FIRST_PAGE_ROWS == 5


def test_the_rules_place_all_four_pages_and_the_trail_is_one_part_of_two_pages(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    texts = written(made[script.TRAIL_PAGES_NAME])
    found = rules(texts)
    assert {n: (p.form_type, p.method, p.rule, p.starts) for n, p in found.items()} == {
        1: (LOAN, "rule", "title", True),
        2: (PAYSTUB, "rule", "title", True),
        3: (AUDIT, "rule", "title", True),
        4: (AUDIT, "rule", "trail_continuation", False),
    }
    parts = split.parts_of(found, 4)
    assert [(p.start_page, p.end_page, p.form_type, p.method) for p in parts] == [
        (1, 1, LOAN, "rule"),
        (2, 2, PAYSTUB, "rule"),
        (3, 4, AUDIT, "rule"),
    ]
    assert [(e["page"], e["rule"], e["joined"]) for e in parts[2].evidence] == [
        (3, "title", "rule_title"),
        (4, "trail_continuation", "rule_continues"),
    ]
    # Without the run's line too: the file as the command writes it by default.
    assert rules(written(script.trail_pages_files()[script.TRAIL_PAGES_NAME]))[4].rule == (
        "trail_continuation"
    )


@requires_db
def test_the_pipeline_asks_no_model_where_a_page_belongs_and_reads_both_trail_pages(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    shown: list[tuple[int, ...]] = []

    def trail(call: Call) -> dict[str, Any]:
        shown.append(tuple(call.pages))
        text = "\n".join(call.pages.values())
        events = [
            {"signer": 0, "event": action, "occurred_at": "", "ip_address": "", "auth_method": ""}
            for _s, _t, _a, _l, action, _m in script.HISTORY_ROWS
            if action in text
        ]
        signers = [{"name": "Kai Testperson", "email": "", "signed_at": ""}]
        return {"envelope_id": "", "signers": signers, "events": events}

    models = reads_the_package(record_signing=trail)
    doc_id, _b, models = processed(
        w, tmp_path, engines, made[script.TRAIL_PAGES_NAME], models=models
    )
    assert models.of("assign_pages_with_evidence") == []
    event = detail(w, doc_id, "split")
    assert (event["parts"], event["pages_by_rule"], event["pages_by_model"]) == (3, 4, 0)
    # One call for the trail, shown both of its pages: every row is in front of the model.
    assert shown == [(3, 4)]
    assert detail(w, doc_id, "signers")["signing_events"] == 10
    stored = w.db.rows(
        "SELECT start_page, end_page, form_type, method, split_evidence FROM "
        "assay.document_parts WHERE document_id = %s ORDER BY start_page",
        doc_id,
    )
    assert [row[:4] for row in stored] == [
        (1, 1, LOAN, "rule"),
        (2, 2, PAYSTUB, "rule"),
        (3, 4, AUDIT, "rule"),
    ]
    assert [entry["rule"] for entry in stored[2][4]] == ["title", "trail_continuation"]


# --- File 47, the counter-example -------------------------------------------------------------


def test_the_page_after_the_trail_is_mostly_dates_and_times_and_is_another_form(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    texts = written(made[script.TRAIL_COUNTER_NAME])
    assert len(texts) == 3
    lines = [line for line in texts[2].splitlines() if line.strip()]
    dates = [line for line in lines if split._DATE_LINE.match(split._folded(line))]
    times = [line for line in lines if split._TIME_LINE.match(split._folded(line))]
    assert (len(dates), len(times)) == (3, 3) == (len(script.SITE_VISITS),) * 2
    # Six of its eleven lines of its own are a date or a time: more than half.
    own = [line for line in lines if line not in texts[1].splitlines()]
    assert len(own) == 11 and len(dates) + len(times) == 6
    assert script.SITE_VISIT_TITLE in lines


def test_the_counter_example_is_not_read_as_trail(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
) -> None:
    texts = written(made[script.TRAIL_COUNTER_NAME])
    found = rules(texts)
    assert {n: (p.form_type, p.rule) for n, p in found.items()} == {
        1: (LOAN, "title"),
        2: (AUDIT, "title"),
    }
    assert not split.trail_goes_on(texts[2], texts[1])
    # Two things each refuse it by themselves. Without its heading: its days are not the
    # trail's. On the trail's own day: its heading stands above its first date.
    lines = texts[2].split("\n")
    headless = "\n".join(
        line
        for line in lines
        if line.strip() not in (script.SITE_VISIT_TITLE, "Property: 100 Example Street")
    )
    assert script.SITE_VISIT_TITLE not in headless
    assert not split.trail_goes_on(headless, texts[1])
    same_day = texts[2]
    for day, _time, _what in script.SITE_VISITS:
        same_day = same_day.replace(day, script.HISTORY_DAY)
    assert not split.trail_goes_on(same_day, texts[1])


@requires_db
def test_the_pipeline_asks_the_model_about_that_page_and_it_is_a_form_of_its_own(
    script: ModuleType,  # noqa: F811
    made: dict[str, bytes],
    w: World,
    tmp_path: Path,
    engines: list[Any],
) -> None:
    def assign(call: Call) -> dict[str, Any]:
        return {
            "pages": [
                {"page": n, "form_type": GENERAL, "confidence": 0.9, "evidence": "SITE VISIT LOG"}
                for n in call.pages
            ]
        }

    def trail(call: Call) -> dict[str, Any]:
        assert tuple(call.pages) == (2,)  # the trail's own page, and not the log
        signers = [{"name": "Kai Testperson", "email": "", "signed_at": ""}]
        event = {
            "signer": 1,
            "event": "Signed",
            "occurred_at": "",
            "ip_address": "",
            "auth_method": "",
        }
        return {"envelope_id": "", "signers": signers, "events": [event]}

    models = reads_the_package(assign_pages_with_evidence=assign, record_signing=trail)
    doc_id, _b, models = processed(
        w, tmp_path, engines, made[script.TRAIL_COUNTER_NAME], models=models
    )
    [asked] = models.of("assign_pages_with_evidence")
    assert tuple(asked.pages) == (3,)
    stored = w.db.rows(
        "SELECT start_page, end_page, form_type, method FROM assay.document_parts "
        "WHERE document_id = %s ORDER BY start_page",
        doc_id,
    )
    assert stored == [(1, 1, LOAN, "rule"), (2, 2, AUDIT, "rule"), (3, 3, GENERAL, "model")]
