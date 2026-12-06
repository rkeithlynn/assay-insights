"""Why a value is not grounded, as a code (owner, 2026-12-03; migration 0020).

The grounding check has two rules: the quote is on the named page, and the quote confirms
the value. A field that is not grounded now says which of them refused it, as one of three
codes. A code, never text: not the quote, not the value, not a word of the page.
"""

from __future__ import annotations

import inspect
import itertools

import pytest

from assay_schemas import extraction
from assay_schemas.extraction import NOT_GROUNDED_WHYS, not_grounded_why
from assay_workers.worker import extract


def test_the_three_codes() -> None:
    assert NOT_GROUNDED_WHYS == ("quote_not_on_page", "value_not_in_quote", "quote_and_value")
    assert (
        extraction.QUOTE_NOT_ON_PAGE,
        extraction.VALUE_NOT_IN_QUOTE,
        extraction.QUOTE_AND_VALUE,
    ) == NOT_GROUNDED_WHYS


@pytest.mark.parametrize(
    ("grounded", "quote_on_page", "value_in_quote", "why"),
    [
        (False, False, True, "quote_not_on_page"),
        (False, True, False, "value_not_in_quote"),
        (False, False, False, "quote_and_value"),
        # Both rules held and the field is still not grounded: no rule refused it.
        (False, True, True, None),
    ],
)
def test_which_rule_refused_a_value_that_is_not_grounded(
    grounded: bool, quote_on_page: bool, value_in_quote: bool, why: str | None
) -> None:
    assert not_grounded_why(grounded, quote_on_page, value_in_quote) == why


def test_a_grounded_value_has_no_reason_however_it_was_grounded() -> None:
    """Also one the looser check found, whose quote failed a rule: it is grounded."""
    for quote_on_page, value_in_quote in itertools.product((True, False), repeat=2):
        assert not_grounded_why(True, quote_on_page, value_in_quote) is None


def test_the_step_writes_the_code_with_each_field_row() -> None:
    row = str(extract.FIELD_ROW)
    assert "not_grounded_why" in row and ":why" in row
    source = inspect.getsource(extract)
    # From the two rules as the step recorded them for the field, and from nothing else.
    assert '"why": not_grounded_why(f.grounded, f.quote_on_page, f.value_in_quote)' in source
