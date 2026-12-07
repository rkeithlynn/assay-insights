"""The two checks by the words' boxes (owner, 2026-12-06; `worker/positions.py`), on the
made-up test files as the pipeline reads them. No call is made.

1. The header-table check (`header_pair`): a quote that joins a label to the value under it.
2. The label check (`label_check`): the label a grounded value is stored under must be the
   one beside, directly above or directly below it; where another label of its form holds
   that place and its own holds none, the field is flagged.

Files 38 (values beside their labels), 44 (a label and its value in one line), 45 (a header
table), 48 (labels under the blanks) and 49 (names under their party headings). Every value
is made up.
"""

from __future__ import annotations

import time
from types import ModuleType
from typing import Any

import pytest

from assay_workers.worker import positions
from tests.unit import placed_pages as pp
from tests.unit.test_make_test_files import script  # noqa: F401


def words_and_boxes(page: Any) -> tuple[list[str], list[tuple[float, float, float, float]]]:
    """A page's words and their boxes, as the text object lists them."""
    return [w[4] for w in page.words], [(w[0], w[1], w[2], w[3]) for w in page.words]


def page_of(script: ModuleType, files: str, name: str, number: int) -> Any:  # noqa: F811
    return pp.seen(getattr(script, files)()[getattr(script, name)])[number - 1]


def check(
    page: Any, value: str, own: str, others: list[str], kind: str = "text", **more: Any
) -> str:
    words, boxes = words_and_boxes(page)
    return positions.label_check(
        words,
        boxes,
        quote=more.get("quote", value),
        value=more.get("stored", value),
        kind=kind,
        own=own,
        others=others,
    )


# --- 1. The header table -------------------------------------------------------------------


@pytest.fixture(scope="module")
def header(script: ModuleType) -> tuple[list[str], list[Any]]:  # noqa: F811
    return words_and_boxes(page_of(script, "header_table_files", "HEADER_TABLE_NAME", 1))


@pytest.mark.parametrize(
    ("quote", "value", "kind"),
    [
        ("Principal $48,500.00", "48500.00", "amount"),
        ("Loan Date 03-14-2026", "2026-03-14", "date"),
        ("Maturity 03-14-2027", "2027-03-14", "date"),
        ("Loan No TEST-F45-0101", "TEST-F45-0101", "code"),
        ("Branch 0417", "0417", "code"),
    ],
)
def test_a_label_joined_to_its_own_value_stands_under_its_label(
    header: tuple[list[str], list[Any]], quote: str, value: str, kind: str
) -> None:
    assert positions.header_pair(*header, quote, value, kind) == positions.UNDER_OWN_LABEL


@pytest.mark.parametrize(
    ("quote", "value", "kind"),
    [
        ("Principal 03-14-2026", "2026-03-14", "date"),
        ("Loan Date 03-14-2027", "2027-03-14", "date"),
        ("Maturity TEST-F45-0101", "TEST-F45-0101", "code"),
        ("Initials 0417", "0417", "code"),
    ],
)
def test_a_label_joined_to_the_next_columns_value_stands_under_another(
    header: tuple[list[str], list[Any]], quote: str, value: str, kind: str
) -> None:
    assert positions.header_pair(*header, quote, value, kind) == positions.UNDER_ANOTHER_LABEL


def test_what_is_not_a_label_over_its_value_says_why(
    script: ModuleType,  # noqa: F811
    header: tuple[list[str], list[Any]],
) -> None:
    # The value is not what the second run shows.
    assert positions.header_pair(*header, "Principal $48,500.00", "48600.00", "amount") == (
        positions.NOT_LABEL_THEN_VALUE
    )
    # A label far above a value: the title line and a value two rows down.
    title = "COMMERCIAL LOAN SUMMARY $48,500.00"
    assert positions.header_pair(*header, title, "48500.00", "amount") in (
        positions.NOT_BELOW_ITS_LABEL,
        positions.NOT_ONE_CELL,
    )
    # One piece: no label and value.
    assert positions.header_pair(*header, "$48,500.00", "48500.00", "amount") == (
        positions.NOT_LABEL_THEN_VALUE
    )
    # No boxes, or boxes that are not one a word.
    assert positions.header_pair(header[0], [], "Principal $48,500.00", "48500.00", "amount") == (
        positions.POSITIONS_NOT_KNOWN
    )


# --- 2. The label a value is stored under ------------------------------------------------------


def test_file_48_each_value_above_its_label_matches_and_a_swap_is_flagged(
    script: ModuleType,  # noqa: F811
) -> None:
    page = page_of(script, "labels_under_files", "LABELS_UNDER_NAME", 1)
    values = script.labels_under_values()
    labels = [label for label, _value in values]
    for label, value in values:
        others = [other for other in labels if other != label]
        assert check(page, value, label, others) == positions.LABEL_MATCHES, label
    others = [label for label in labels if label != "Co-borrower name"]
    assert check(page, "Uma Testperson", "Co-borrower name", others) == positions.ANOTHER_LABEL
    others = [label for label in labels if label != "Account number"]
    assert check(page, "000000622", "Account number", others, "code") == positions.ANOTHER_LABEL


def test_file_49_names_under_their_headings_and_the_owners_swap(
    script: ModuleType,  # noqa: F811
) -> None:
    page = page_of(script, "party_roles_files", "PARTY_ROLES_NAME", 2)
    roles = ["Borrower", "Co-borrower", "Lender"]

    def others(role: str) -> list[str]:
        return [r for r in roles if r != role]

    for role, name in (
        ("Borrower", script.PARTY_BORROWER),
        ("Co-borrower", script.PARTY_CO_BORROWER),
        ("Lender", script.PARTY_LENDER),
    ):
        assert check(page, name, role, others(role)) == positions.LABEL_MATCHES, role
    # The owner's case: the borrower's label holds the lender's name, and the reverse.
    assert check(page, script.PARTY_LENDER, "Borrower", others("Borrower")) == (
        positions.ANOTHER_LABEL
    )
    assert check(page, script.PARTY_BORROWER, "Lender", others("Lender")) == (
        positions.ANOTHER_LABEL
    )


def test_known_a_name_moved_to_the_heading_directly_below_it_is_not_caught(
    script: ModuleType,  # noqa: F811
) -> None:
    """Held on purpose, as a known limit: in a stack of heading, name, heading, name, the
    heading below a name is as near as its own, so a name stored under it is not flagged."""
    page = page_of(script, "party_roles_files", "PARTY_ROLES_NAME", 2)
    assert check(page, script.PARTY_CO_BORROWER, "Lender", ["Borrower", "Co-borrower"]) == (
        positions.LABEL_MATCHES
    )


def test_a_value_inside_a_sentence_is_not_judged(script: ModuleType) -> None:  # noqa: F811
    page = page_of(script, "party_roles_files", "PARTY_ROLES_NAME", 1)
    quote = 'Example Lending Company (the "Lender")'
    assert check(page, script.PARTY_LENDER, "Borrower", ["Lender"], quote=quote) == (
        positions.IN_RUNNING_TEXT
    )


def test_file_38_values_beside_their_labels(script: ModuleType) -> None:  # noqa: F811
    page = page_of(script, "filled_apart_files", "FILLED_APART_NAME", 2)
    labels = ["Loan number", "Routing number", "Account number", "Late fee", "Payment amount"]

    def others(own: str) -> list[str]:
        return [label for label in labels if label != own]

    assert check(page, "000000518", "Routing number", others("Routing number"), "code") == (
        positions.LABEL_MATCHES
    )
    assert check(page, "0000447712", "Account number", others("Account number"), "code") == (
        positions.LABEL_MATCHES
    )
    # The two side by side, each stored under the other's label.
    assert check(page, "000000518", "Account number", others("Account number"), "code") == (
        positions.ANOTHER_LABEL
    )
    assert check(page, "0000447712", "Routing number", others("Routing number"), "code") == (
        positions.ANOTHER_LABEL
    )
    assert (
        check(page, "$15.00", "Late fee", others("Late fee"), "amount", stored="15.00")
        == positions.LABEL_MATCHES
    )


def test_a_value_beside_a_printed_label_no_field_carries_is_under_another(
    script: ModuleType,  # noqa: F811
) -> None:
    """The shape of the owner's six-page document (2026-12-06): an account number printed
    beside its own label, stored under the loan number's label, where no field of the
    answer carries the account label. The printed label beside it decides."""
    page = page_of(script, "filled_apart_files", "FILLED_APART_NAME", 2)
    others = ["Routing number", "Late fee", "Payment amount"]
    assert check(page, "0000447712", "Loan number", others, "code") == positions.ANOTHER_LABEL


def test_a_caption_with_no_telling_word_and_a_models_own_word_flag_nothing(
    script: ModuleType,  # noqa: F811
) -> None:
    """File 49's "By: Q. Zed, loan officer": "By:" has no telling word and is no label; a
    model's own label for it ("Signatory") is printed nowhere, and is not judged. Stored as
    "Lender signatory", whose word "lender" the page prints, it is not flagged either."""
    page = page_of(script, "party_roles_files", "PARTY_ROLES_NAME", 2)
    roles = ["Borrower", "Co-borrower", "Lender"]
    quote = "By: Q. Zed, loan officer"
    assert check(page, "Q. Zed", "Signatory", roles, quote=quote) == (
        positions.OWN_LABEL_NOT_PRINTED
    )
    assert check(page, "Q. Zed", "Lender signatory", roles, quote=quote) != (
        positions.ANOTHER_LABEL
    )


def test_file_44_a_label_and_its_value_in_one_line(script: ModuleType) -> None:  # noqa: F811
    page = page_of(script, "receipt_title_files", "RECEIPT_TITLE_NAME", 1)
    quote = "Borrower: Rae Testperson"
    assert check(page, "Rae Testperson", "Borrower", ["Lender"], quote=quote) == (
        positions.LABEL_MATCHES
    )
    assert check(page, "Rae Testperson", "Lender", ["Borrower"], quote=quote) == (
        positions.ANOTHER_LABEL
    )


def test_file_45_its_second_page_prints_each_value_after_its_label(
    script: ModuleType,  # noqa: F811
) -> None:
    """A label beside its value decides alone: the lines above and below, which share the
    word "loan", do not let a wrong label pass."""
    page = page_of(script, "header_table_files", "HEADER_TABLE_NAME", 2)
    labels = ["Principal", "Loan Date", "Maturity", "Loan No"]

    def others(own: str) -> list[str]:
        return [label for label in labels if label != own]

    for own, value, kind, stored in (
        ("Principal", "$48,500.00", "amount", "48500.00"),
        ("Maturity", "03-14-2027", "date", "2027-03-14"),
        ("Loan No", "TEST-F45-0101", "code", "TEST-F45-0101"),
    ):
        assert check(page, value, own, others(own), kind, stored=stored) == (
            positions.LABEL_MATCHES
        ), own
        assert check(page, value, "Loan Date", others("Loan Date"), kind, stored=stored) == (
            positions.ANOTHER_LABEL
        ), own


def test_an_unknown_label_beside_the_value_decides_alone(script: ModuleType) -> None:  # noqa: F811
    """The package's "Borrower: Jane Testperson", stored as an applicant's name: the words
    "applicant name" are printed nowhere on the page, so the value is not judged and nothing
    is flagged (the line above, "Date of birth:", is never taken for its label)."""
    body = script.pdf(script.package("Package P", "Jane Testperson", "TEST-POS001"))
    page = pp.seen(body)[0]
    names = ["applicant name", "applicant date of birth", "applicant phone", "loan number"]
    quote = "Borrower: Jane Testperson"
    others = [name for name in names if name != "applicant name"]
    assert check(page, "Jane Testperson", "applicant name", others, quote=quote) == (
        positions.OWN_LABEL_NOT_PRINTED
    )


def test_a_label_above_with_its_own_value_beside_it_is_not_this_values(
    script: ModuleType,  # noqa: F811
) -> None:
    """File 42's title line stands above "Statement number: ...": that label has its own
    value, so the title is not taken for a statement number. Stored as a "Title", whose word
    the page never prints, it is not judged at all; stored under printed words of its own,
    the line below is passed over and nothing else is near."""
    page = pp.seen(next(iter(script.long_statement_files().values())))[0]
    title = "ITEMIZED STATEMENT OF CHARGES"
    others = ["Statement number", "Reference", "Prepared by", "Statement date"]
    assert check(page, title, "Title", others) == positions.OWN_LABEL_NOT_PRINTED
    assert check(page, title, "Itemized statement", others) == positions.NO_LABEL_NEAR


def raised_value_page(value_top: float) -> tuple[list[str], list[positions.Box]]:
    """A made-up form line, "Account number:", with its value filled in on the blank to its
    right and drawn a little above the line's baseline (the kind of layout of the owner's
    six-page document, page 1), and a "Loan Number:" line with its own value further up."""
    words = ["Loan", "Number:", "LN-0001", "Account", "number:", "000012345678", "Bank", "name:"]
    boxes: list[positions.Box] = [
        (590.0, 5000.0, 300.0, 90.0),
        (900.0, 5000.0, 500.0, 90.0),
        (1500.0, 5000.0, 400.0, 90.0),
        (590.0, 6462.0, 600.0, 86.0),
        (1200.0, 6462.0, 650.0, 86.0),
        (2248.0, value_top, 973.0, 84.0),
        (590.0, 6784.0, 300.0, 90.0),
        (900.0, 6784.0, 350.0, 90.0),
    ]
    return words, boxes


def test_a_value_filled_in_above_its_line_is_beside_the_label_on_that_line() -> None:
    """Drawn 70 ten-thousandths above the baseline of "Account number:", the value falls into
    a row of its own; its height still overlaps the label's, so the label is beside it.
    Stored under the loan number's label it is flagged; under its own, it matches."""
    words, boxes = raised_value_page(6392.0)
    page = positions.layout(words, boxes)
    assert page is not None
    assert page.where[5][0] != page.where[3][0]  # a row of its own
    value = "000012345678"
    labels = ["Loan number", "Account number", "Bank name"]

    def code(own: str) -> str:
        return positions.label_check(
            words,
            boxes,
            quote=value,
            value=value,
            kind="code",
            own=own,
            others=[label for label in labels if label != own],
        )

    assert code("Loan number") == positions.ANOTHER_LABEL
    assert code("Account number") == positions.LABEL_MATCHES


def test_a_line_whose_height_does_not_overlap_the_values_is_never_beside_it() -> None:
    """The same value a line higher, its foot above the label's top: the label is on another
    line of print and is not taken as beside it, so nothing is near."""
    words, boxes = raised_value_page(6300.0)
    value = "000012345678"
    assert (
        positions.label_check(
            words,
            boxes,
            quote=value,
            value=value,
            kind="code",
            own="Loan number",
            others=["Account number", "Bank name"],
        )
        == positions.NO_LABEL_NEAR
    )


def wrapped_party_page(above_ends: str = "with") -> tuple[list[str], list[positions.Box]]:
    """A made-up paragraph whose sentence wraps its last words, a company's name, onto a line
    of their own. The line above begins at the margin with two capitalised words that are a
    rival label's ("Lender Name"), set apart by justified spacing; the line below begins with
    a heading that ends in a full stop and runs on into sentence text; "Borrower Name:" with
    its own value is printed further down (the kind of layout of the owner's five-page
    document, page 2)."""
    line1 = [
        "Lender",
        "Name",
        "means",
        "the",
        "company",
        "that",
        "signs",
        "this",
        "Agreement",
        "and",
        "deals",
        above_ends,
    ]
    value = ["Example", "Holdings", "LLC"]
    line3 = [
        "Payment",
        "Terms.",
        "The",
        "Borrower",
        "shall",
        "pay",
        "each",
        "amount",
        "when",
        "due",
        "under",
        "this",
        "Agreement.",
    ]
    line4 = ["Borrower", "Name:", "Uma", "Testperson"]
    words = line1 + value + line3 + line4
    boxes: list[positions.Box] = []

    def put(line: list[str], x: float, top: float, wide_after: tuple[int, ...]) -> None:
        for k, w in enumerate(line):
            width = 90.0 * len(w)
            boxes.append((x, top, width, 60.0))
            x += width + (300.0 if k in wide_after else 60.0)

    put(line1, 1180.0, 4950.0, (1,))
    put(value, 1190.0, 5036.0, ())
    put(line3, 600.0, 5170.0, (1,))
    put(line4, 600.0, 6200.0, ())
    return words, boxes


def wrapped_code(words: list[str], boxes: list[positions.Box], own: str) -> str:
    labels = ["Lender name", "Borrower name"]
    return positions.label_check(
        words,
        boxes,
        quote="Example Holdings LLC",
        value="Example Holdings LLC",
        kind="text",
        own=own,
        others=[label for label in labels if label != own],
    )


def test_a_value_that_ends_a_sentence_wrapped_from_the_line_above_is_running_text() -> None:
    """The owner's case (2026-12-06): stored under a party label, the company's name that ends
    a wrapped sentence is not judged, whatever words of a rival label the line above holds."""
    words, boxes = wrapped_party_page()
    page = positions.layout(words, boxes)
    assert page is not None
    assert len(page.rows[1]) == 1  # the value's own line
    assert len(page.rows[0][0]) == 2  # "Lender Name", a cell of its own
    assert wrapped_code(words, boxes, "Borrower name") == positions.IN_RUNNING_TEXT


def test_a_line_of_running_text_above_or_below_is_no_label() -> None:
    """With the line above ending its sentence (so the value does not continue it), neither
    that line nor the heading that runs on into sentence text below is a label."""
    words, boxes = wrapped_party_page(above_ends="fairly.")
    assert wrapped_code(words, boxes, "Borrower name") == positions.NO_LABEL_NEAR


def test_a_header_rows_short_cells_above_a_value_are_still_its_labels() -> None:
    """A header table's row is short cells: not running text, so a value under the wrong
    label is still flagged (file 45's kind)."""
    words = [
        "Principal",
        "Loan",
        "Date",
        "Maturity",
        "Loan",
        "No",
        "Branch",
        "Initials",
        "Telephone",
        "Rate",
        "TEST-F45-0101",
    ]
    boxes: list[positions.Box] = [
        (600.0, 3000.0, 700.0, 80.0),
        (1600.0, 3000.0, 300.0, 80.0),
        (1950.0, 3000.0, 300.0, 80.0),
        (2600.0, 3000.0, 600.0, 80.0),
        (3500.0, 3000.0, 300.0, 80.0),
        (3850.0, 3000.0, 200.0, 80.0),
        (4400.0, 3000.0, 500.0, 80.0),
        (5200.0, 3000.0, 500.0, 80.0),
        (6000.0, 3000.0, 700.0, 80.0),
        (7000.0, 3000.0, 300.0, 80.0),
        (3500.0, 3120.0, 1200.0, 80.0),
    ]
    page = positions.layout(words, boxes)
    assert page is not None
    assert sum(map(len, page.rows[0])) > positions.RUNNING_TEXT_WORDS
    labels = ["Principal", "Loan date", "Maturity", "Loan no", "Branch"]
    code = positions.label_check(
        words,
        boxes,
        quote="TEST-F45-0101",
        value="TEST-F45-0101",
        kind="code",
        own="Branch",
        others=[label for label in labels if label != "Branch"],
    )
    assert code == positions.ANOTHER_LABEL


def caption_page(last: str) -> tuple[list[str], list[positions.Box]]:
    words = [
        "Full",
        "legal",
        "name",
        "of",
        "the",
        "lender",
        "as",
        "shown",
        "on",
        "its",
        last,
        "Example",
        "Lending",
        "Company",
    ]
    boxes: list[positions.Box] = []
    x = 600.0
    for w in words[:11]:
        boxes.append((x, 3000.0, 80.0 * len(w), 70.0))
        x += 80.0 * len(w) + 50.0
    x = 600.0
    for w in words[11:]:
        boxes.append((x, 3110.0, 80.0 * len(w), 70.0))
        x += 80.0 * len(w) + 50.0
    return words, boxes


def caption_code(last: str) -> str:
    words, boxes = caption_page(last)
    return positions.label_check(
        words,
        boxes,
        quote="Example Lending Company",
        value="Example Lending Company",
        kind="text",
        own="Full legal name of the lender as shown on its licence",
        others=["Borrower name"],
    )


def test_a_long_caption_ending_in_a_colon_over_a_value_is_still_its_label() -> None:
    """A caption of many words over its blank ends in a colon: still a label."""
    assert caption_code("licence:") == positions.LABEL_MATCHES


def test_known_a_long_caption_with_no_colon_over_its_value_reads_as_running_text() -> None:
    """Known limit (2026-12-06): the same caption with no colon reads as a sentence that
    wraps onto the value's line, so the value is not judged. Never a flag."""
    assert caption_code("licence") == positions.IN_RUNNING_TEXT


def signature_date_page(raise_by: float) -> tuple[list[str], list[positions.Box]]:
    """A made-up signature block: "Date of loan:" with an empty blank further up, then
    "Borrower Signature: ____ Date: ____" with a date written on the second blank, drawn
    `raise_by` above the line's top (the kind of layout of the owner's six-page document,
    page 2)."""
    words = [
        "Date",
        "of",
        "loan:",
        "Borrower",
        "Signature:",
        "Date:",
        "03/14/2026",
        "Lender",
        "Signature:",
        "Date:",
    ]
    boxes: list[positions.Box] = [
        (600.0, 6585.0, 300.0, 85.0),
        (950.0, 6585.0, 150.0, 85.0),
        (1150.0, 6585.0, 400.0, 85.0),
        (600.0, 7383.0, 650.0, 85.0),
        (1300.0, 7383.0, 750.0, 85.0),
        (6483.0, 7383.0, 362.0, 85.0),
        (6978.0, 7383.0 - raise_by, 640.0, 86.0),
        (600.0, 7705.0, 550.0, 85.0),
        (1200.0, 7705.0, 750.0, 85.0),
        (6483.0, 7705.0, 362.0, 85.0),
    ]
    return words, boxes


def signature_date_code(raise_by: float, own: str) -> str:
    words, boxes = signature_date_page(raise_by)
    labels = ["Date of loan", "Borrower signature date", "Lender signature date"]
    return positions.label_check(
        words,
        boxes,
        quote="03/14/2026",
        value="2026-03-14",
        kind="date",
        own=own,
        others=[label for label in labels if label != own],
    )


def test_a_date_written_just_above_its_line_is_beside_the_date_label_on_that_line() -> None:
    """Drawn 123 ten-thousandths above the line's top (its foot 37 above it), the date is
    beside "Date:" on the borrower's signature line. Stored under the date of loan it is
    flagged; under the borrower's signature date it matches."""
    assert signature_date_code(123.0, "Date of loan") == positions.ANOTHER_LABEL
    assert signature_date_code(123.0, "Borrower signature date") == positions.LABEL_MATCHES
    assert signature_date_code(123.0, "Lender signature date") == positions.ANOTHER_LABEL


def test_a_kind_word_label_says_whose_by_the_label_that_leads_its_row() -> None:
    """On the line itself, "Date:" alone fits every date label; with the row's leading
    label it is the borrower's signature date."""
    assert signature_date_code(0.0, "Date of loan") == positions.ANOTHER_LABEL
    assert signature_date_code(0.0, "Borrower signature date") == positions.LABEL_MATCHES


def test_a_date_stored_under_a_bare_date_label_beside_date_matches() -> None:
    """Stored under a label that names only a kind ("Date"), the date beside "Date:" is its
    own label's: the row's leading label does not make it another."""
    assert signature_date_code(123.0, "Date") == positions.LABEL_MATCHES
    assert signature_date_code(0.0, "Date") == positions.LABEL_MATCHES


def test_a_value_further_above_a_line_than_half_its_height_is_not_beside_it() -> None:
    """Its foot more than half its height above the line's top: not that line's value."""
    assert signature_date_code(200.0, "Date of loan") == positions.NO_LABEL_NEAR


def test_a_flag_needs_the_stored_labels_own_words_printed_on_the_page() -> None:
    """Owner, 2026-12-06 (the six-page document's page 1): a name written just above "Full
    Name:", stored under the model's own wording ("Account holder name"), whose own words
    no printed label holds, is the model's wording, not a swap: `own_label_not_printed`.
    Under a label whose own words the page prints elsewhere ("Co-borrower name"), it is
    flagged."""
    words = ["Full", "Name:", "Ann", "Example", "Co-borrower", "Name:", "Lender", "Name:"]
    boxes: list[positions.Box] = [
        (600.0, 1344.0, 300.0, 86.0),
        (950.0, 1344.0, 400.0, 86.0),
        (1577.0, 1223.0, 400.0, 85.0),
        (2020.0, 1223.0, 600.0, 85.0),
        (600.0, 2400.0, 800.0, 86.0),
        (1450.0, 2400.0, 400.0, 86.0),
        (600.0, 3400.0, 500.0, 86.0),
        (1150.0, 3400.0, 400.0, 86.0),
    ]
    labels = ["Account holder name", "Co-borrower name", "Lender name"]

    def code(own: str) -> str:
        return positions.label_check(
            words,
            boxes,
            quote="Ann Example",
            value="Ann Example",
            kind="text",
            own=own,
            others=[label for label in labels if label != own],
        )

    assert code("Account holder name") == positions.OWN_LABEL_NOT_PRINTED
    assert code("Co-borrower name") == positions.ANOTHER_LABEL
    assert code("Lender name") == positions.ANOTHER_LABEL


def test_a_label_of_kind_words_only_is_never_evidence_of_a_swap() -> None:
    """A value stored under a label that names only a kind ("Name") is never flagged."""
    words = ["Full", "Name:", "Ann", "Example", "Lender", "Name:"]
    boxes: list[positions.Box] = [
        (600.0, 1344.0, 300.0, 86.0),
        (950.0, 1344.0, 400.0, 86.0),
        (1577.0, 1344.0, 400.0, 86.0),
        (2020.0, 1344.0, 600.0, 86.0),
        (600.0, 3400.0, 500.0, 86.0),
        (1150.0, 3400.0, 400.0, 86.0),
    ]
    assert (
        positions.label_check(
            words,
            boxes,
            quote="Ann Example",
            value="Ann Example",
            kind="text",
            own="Name",
            others=["Lender name"],
        )
        != positions.ANOTHER_LABEL
    )


def put_line(
    words: list[str],
    boxes: list[positions.Box],
    line: list[str],
    x: float,
    top: float,
    wide_after: tuple[int, ...] = (),
) -> None:
    for k, w in enumerate(line):
        width = 90.0 * len(w)
        words.append(w)
        boxes.append((x, top, width, 80.0))
        x += width + (900.0 if k in wide_after else 60.0)


def charged_account_page() -> tuple[list[str], list[positions.Box]]:
    """A made-up form: "Loan Number:" with its own value near the top; further down the
    section heading "ACCOUNT TO BE CHARGED" and under it "Account Number:" with the account's
    number beside it (the kind of layout of the owner's six-page document, page 1)."""
    words: list[str] = []
    boxes: list[positions.Box] = []
    put_line(words, boxes, ["Loan", "Number:", "LN-55501"], 600.0, 1000.0, (1,))
    put_line(words, boxes, ["ACCOUNT", "TO", "BE", "CHARGED"], 600.0, 3000.0)
    put_line(words, boxes, ["Account", "Number:", "000044441111"], 600.0, 3200.0, (1,))
    return words, boxes


def charged_code(own: str) -> str:
    words, boxes = charged_account_page()
    labels = [
        "Loan Number",
        "Account Number (Account to be Charged)",
        "Loan Number (Account to be Charged)",
    ]
    return positions.label_check(
        words,
        boxes,
        quote="000044441111",
        value="000044441111",
        kind="code",
        own=own,
        others=[label for label in labels if label != own],
    )


def test_the_sections_words_in_a_label_are_context_and_the_swap_is_caught() -> None:
    """Owner, 2026-12-06 (a): the account's number stored under the loan number's label
    followed by the section's words is flagged; the deployed guard read it as its own label
    because "account" is in both. Under its own label with the section's words it matches."""
    assert charged_code("Loan Number (Account to be Charged)") == positions.ANOTHER_LABEL
    assert charged_code("Account Number (Account to be Charged)") == positions.LABEL_MATCHES


def signatures_page(stored_top: float = 7383.0) -> tuple[list[str], list[positions.Box]]:
    """A made-up signature block under the section heading "SIGNATURES" at the margin:
    "Date of loan:" with an empty blank above it, then "Borrower Signature: ____ Date:" with
    a date written on the second blank (the six-page document's page 2)."""
    words: list[str] = []
    boxes: list[positions.Box] = []
    put_line(words, boxes, ["Date", "of", "loan:"], 600.0, 6585.0)
    put_line(words, boxes, ["SIGNATURES"], 579.0, 7036.0)
    put_line(words, boxes, ["Borrower", "Signature:"], 600.0, 7383.0)
    words.append("Date:")
    boxes.append((6483.0, 7383.0, 362.0, 85.0))
    words.append("03/14/2026")
    boxes.append((6978.0, stored_top, 640.0, 86.0))
    return words, boxes


def signatures_code(own: str) -> str:
    words, boxes = signatures_page()
    labels = ["Date of loan", "Date (Signatures)", "Borrower signature date"]
    return positions.label_check(
        words,
        boxes,
        quote="03/14/2026",
        value="2026-03-14",
        kind="date",
        own=own,
        others=[label for label in labels if label != own],
    )


def test_a_date_labelled_with_its_sections_heading_is_not_flagged() -> None:
    """Owner, 2026-12-06 (b): the date stored under "Date (Signatures)" in the section headed
    "SIGNATURES" is not flagged: a section heading never counts as another printed label.
    Under the date of loan's label it still is (c)."""
    assert signatures_code("Date (Signatures)") != positions.ANOTHER_LABEL
    assert signatures_code("Date of loan") == positions.ANOTHER_LABEL
    assert signatures_code("Borrower signature date") == positions.LABEL_MATCHES


def test_a_label_that_is_a_sections_word_and_a_kind_word_keeps_its_name() -> None:
    """ "Loan Date" under "TERMS OF THE LOAN" keeps "loan": without it the label would be a
    kind word only, so a value swapped under it is still caught (file 45's page 2 holds the
    same)."""
    words: list[str] = []
    boxes: list[positions.Box] = []
    put_line(words, boxes, ["TERMS", "OF", "THE", "LOAN"], 600.0, 1000.0)
    put_line(words, boxes, ["Principal", "amount:", "$48,500.00"], 600.0, 1200.0)
    put_line(words, boxes, ["Date", "of", "the", "loan:", "03-14-2026"], 600.0, 1400.0)
    labels = ["Principal", "Loan Date"]
    code = positions.label_check(
        words,
        boxes,
        quote="$48,500.00",
        value="48500.00",
        kind="amount",
        own="Loan Date",
        others=["Principal"],
    )
    assert code == positions.ANOTHER_LABEL
    assert labels


def test_a_heading_line_is_all_capitals_one_cell_and_short() -> None:
    words: list[str] = []
    boxes: list[positions.Box] = []
    put_line(words, boxes, ["SIGNATURES"], 600.0, 1000.0)
    put_line(words, boxes, ["Loan", "Information"], 600.0, 1200.0)
    put_line(words, boxes, ["ACCOUNT:"], 600.0, 1400.0)
    put_line(words, boxes, ["SECTION", "4"], 600.0, 1600.0)
    put_line(words, boxes, ["A", "B", "C", "D", "E", "F", "G", "H", "I"], 600.0, 1800.0)
    page = positions.layout(words, boxes)
    assert page is not None
    assert [positions._heading_line(page, r) for r in range(5)] == [
        True,
        False,
        False,
        False,
        False,
    ]


BULLET = "\u2022"


def routing_page() -> tuple[list[str], list[positions.Box]]:
    """A made-up direct-debit form (the kind of the owner's six-page document, page 1): a
    caption "Bank Routing Number", a list of definitions ("- Routing: what it means"), then
    "Routing Number (ABA, nine digits):" with its number beside it, then "Account Number
    (checking or savings):" with the account's."""
    words: list[str] = []
    boxes: list[positions.Box] = []
    put_line(words, boxes, ["Bank", "Routing", "Number"], 600.0, 600.0)
    put_line(
        words, boxes, [BULLET, "Routing:", "the", "number", "of", "your", "bank"], 600.0, 1000.0
    )
    put_line(
        words, boxes, [BULLET, "Account:", "where", "the", "payment", "is", "drawn"], 600.0, 1200.0
    )
    put_line(
        words,
        boxes,
        ["Routing", "Number", "(ABA,", "nine", "digits):", "011000015"],
        600.0,
        2000.0,
        (4,),
    )
    put_line(
        words,
        boxes,
        ["Account", "Number", "(checking", "or", "savings):", "000123456789"],
        600.0,
        2200.0,
        (4,),
    )
    return words, boxes


def routing_code(
    quote: str, own: str, page: tuple[list[str], list[positions.Box]] | None = None
) -> str:
    words, boxes = page or routing_page()
    labels = ["Routing number", "Account number", "Escrow number"]
    return positions.label_check(
        words,
        boxes,
        quote=quote,
        value=quote,
        kind="code",
        own=own,
        others=[label for label in labels if label != own],
    )


def test_a_stored_label_whose_words_are_all_in_the_label_beside_matches() -> None:
    """Owner, 2026-12-07 (the six-page document's attempt 13): a value stored under its
    printed label with the label's bracketed qualifier left off reads `label_matches`. The
    guard before it read the colon label as another label (the stored label holds too few of
    its words), and took the stored label's word printed elsewhere as the swap's evidence."""
    assert routing_code("011000015", "Routing number") == positions.LABEL_MATCHES
    assert routing_code("000123456789", "Account number") == positions.LABEL_MATCHES


def test_a_swap_beside_a_qualified_label_is_still_caught() -> None:
    """The routing number stored under the account's label, and the other way round, are
    flagged: the label beside each holds a word the stored label lacks, and the stored label
    one it lacks, and the stored label's own word is printed elsewhere as a label."""
    assert routing_code("011000015", "Account number") == positions.ANOTHER_LABEL
    assert routing_code("000123456789", "Routing number") == positions.ANOTHER_LABEL


def test_the_rule_only_turns_a_flag_into_a_match() -> None:
    """A value the guard would not flag is left as it is: with the stored label's words
    printed nowhere but in the label beside it with a qualifier, the stored label is not
    counted as printed (`own_label_not_printed`), as before the rule."""
    words, boxes = routing_page()
    words, boxes = words[3:], boxes[3:]
    assert routing_code("011000015", "Routing number", (words, boxes)) == (
        positions.OWN_LABEL_NOT_PRINTED
    )


def test_a_stored_label_of_kind_words_only_is_not_matched_by_a_longer_label() -> None:
    """ "Number" is in every label beside a number: the rule needs a word that is not a kind
    word among the stored label's own."""
    assert routing_code("011000015", "Number") != positions.LABEL_MATCHES


def test_a_label_printed_only_in_a_list_of_definitions_is_no_evidence_of_a_swap() -> None:
    """A value stored under a label whose own word the page prints only as a defined term
    ("- Escrow: ...") is the model's own wording, not a swap: a line of a list of
    definitions is never a printed label (owner, 2026-12-07)."""
    words, boxes = routing_page()
    put_line(words, boxes, [BULLET, "Escrow:", "money", "held", "for", "you"], 600.0, 1400.0)
    assert (
        routing_code("000123456789", "Escrow number", (words, boxes))
        == positions.OWN_LABEL_NOT_PRINTED
    )


def definition(*lines: list[str]) -> list[bool]:
    words: list[str] = []
    boxes: list[positions.Box] = []
    for k, line in enumerate(lines):
        put_line(words, boxes, line, 600.0, 1000.0 + 200.0 * k)
    page = positions.layout(words, boxes)
    assert page is not None
    return [positions._definition_line(page, r) for r in range(len(lines))]


def test_a_definition_line_is_a_list_mark_a_short_term_and_its_meaning() -> None:
    # A definition: a list mark, a term ending in a colon, and a meaning in prose.
    assert definition([BULLET, "Routing:", "the", "number", "of", "your", "bank"]) == [True]
    # The mark may stand before the term's first letter; a dash; a term of three words.
    assert definition([BULLET + "Payee:", "the", "company", "you", "pay"]) == [True]
    assert definition(["-", "Annual", "Percentage", "Rate:", "the", "cost", "of", "credit"]) == [
        True
    ]
    # A filled value or a name, not a meaning; no list mark; a term of five words; no colon.
    assert definition([BULLET, "Loan", "Number:", "TEST-0101"]) == [False]
    assert definition([BULLET, "Borrower:", "Ann", "Example"]) == [False]
    assert definition(["Routing:", "the", "number", "of", "your", "bank"]) == [False]
    assert definition([BULLET, "the", "term", "of", "this", "loan:", "a", "year"]) == [False]
    assert definition([BULLET, "Fees", "are", "set", "out", "below"]) == [False]


def test_a_term_row_whose_meaning_is_capitalised_counts_in_a_list_of_definitions() -> None:
    """Owner, 2026-12-07 (the six-page document's page 1): a row of a list of definitions
    whose meaning is a few capitalised words counts when the row above or below it is a
    definition in prose. A list of bulleted filled fields with no prose on any row is none:
    its labels still count as printed (a known limit the other way: such a list next to a
    prose definition would count)."""
    assert definition(
        [BULLET, "Routing:", "the", "number", "of", "your", "bank"],
        [BULLET, "Payee:", "Example", "Lending", "Company"],
        [BULLET, "Account:", "where", "the", "payment", "is", "drawn"],
    ) == [True, True, True]
    assert definition(
        [BULLET, "Borrower:", "Ann", "Example"],
        [BULLET, "Lender:", "Example", "Lending", "Company"],
    ) == [False, False]


def test_nothing_near_or_no_boxes_is_not_judged(script: ModuleType) -> None:  # noqa: F811
    page = page_of(script, "party_roles_files", "PARTY_ROLES_NAME", 2)
    words, boxes = words_and_boxes(page)
    assert (
        positions.label_check(
            words,
            [],
            quote="Tia Testperson",
            value="Tia Testperson",
            kind="text",
            own="A",
            others=[],
        )
        == positions.POSITIONS_NOT_KNOWN
    )
    assert (
        positions.label_check(
            words, boxes, quote="not on the page", value="x", kind="text", own="A", others=[]
        )
        == positions.POSITIONS_NOT_KNOWN
    )
    # A label the page never prints is not judged (owner, 2026-12-06: a model's own word).
    assert check(page, "Tia Testperson", "Witness", ["Notary"]) == (positions.OWN_LABEL_NOT_PRINTED)


def test_a_place_holds_a_label_only_when_most_of_its_words_are_the_labels() -> None:
    held = positions.holds
    assert held(positions.significant("BORROWER:"), positions.significant("Borrower"))
    assert held(positions.significant("Payment amount"), positions.significant("Payment amount"))
    # A title that shares one word of three holds nothing.
    title = positions.significant("AUTOMATIC PAYMENT AUTHORIZATION")
    assert not held(title, positions.significant("Payment amount"))
    # "Co-borrower" is one word, and not "borrower".
    assert positions.significant("Co-borrower name") == frozenset({"coborrower", "name"})
    assert not held(positions.significant("CO-BORROWER:"), positions.significant("Borrower"))
    assert not held(frozenset(), positions.significant("Borrower"))


def test_the_checks_take_time_in_proportion_to_the_page() -> None:
    """They run over text from uploaded documents and quotes a model wrote: a long hostile
    page and a long quote cost no more than their length."""
    words = ["1"] * 9_000 + ["a"] * 1_000
    boxes = [(float(i % 100) * 90, float(i // 100) * 80, 60.0, 70.0) for i in range(len(words))]
    started = time.perf_counter()
    assert positions.header_pair(words, boxes, " ".join(["1"] * 40 + ["a"] * 10), "1", "code") in (
        positions.NOT_LABEL_THEN_VALUE,
        positions.NOT_ONE_CELL,
        positions.NOT_BELOW_ITS_LABEL,
        positions.UNDER_ANOTHER_LABEL,
        positions.UNDER_OWN_LABEL,
    )
    positions.label_check(
        words, boxes, quote="1 1 1 a", value="1", kind="code", own="a", others=["b"] * 50
    )
    assert time.perf_counter() - started < 20
