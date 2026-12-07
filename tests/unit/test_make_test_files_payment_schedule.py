"""File 50 (owner, 2026-12-06): a one-page payment schedule of twenty rows, more values than one
form keeps, made up in the shape of the real sample's payment table."""

from __future__ import annotations

from types import ModuleType

from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401


def test_the_same_bytes_every_time_and_new_ones_with_a_run(script: ModuleType) -> None:  # noqa: F811
    name = script.PAYMENT_SCHEDULE_NAME
    assert script.payment_schedule_files()[name] == script.payment_schedule_files()[name]
    assert script.payment_schedule_files("r1")[name] != script.payment_schedule_files()[name]


def test_one_page_with_its_head_twenty_rows_and_the_totals(script: ModuleType) -> None:  # noqa: F811
    [page] = pp.seen(script.payment_schedule_files()[script.PAYMENT_SCHEDULE_NAME])
    text = page.text
    rows = script.schedule_rows()
    assert len(rows) == 20
    for date, *_ in rows:
        assert date in text
    assert script.SCHEDULE_TITLE in text and script.SCHEDULE_LOAN in text
    assert "Total principal:" in text and "Total interest:" in text
    amounts = [cents for _date, *money in rows for cents in money]
    assert len(set(amounts)) == len(amounts) == 60  # every amount differs
    # With its head and its totals the page prints more than one form keeps.
    assert 4 * len(rows) + 6 > script_max_fields()


def script_max_fields() -> int:
    from assay_schemas.extraction import MAX_FIELDS

    return MAX_FIELDS
