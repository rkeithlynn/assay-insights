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
