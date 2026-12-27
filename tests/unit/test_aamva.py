"""`assay_schemas.aamva`: what the PDF417 barcode on the back of a driver's license says
(owner, 2026-12-27). Made-up payloads only: a fictional issuer number, made-up people.

The barcode's text is content chosen by whoever made the card or the picture. What is held:
the values are read from the standard's form, in each of its ways of writing a name and a
date; a value that is not in its form is left out and named, never guessed; text that is not
a license is refused by one code; and reading takes time in proportion to the text.
"""

from __future__ import annotations

import datetime as dt
import time

import pytest

from assay_api import analysis
from assay_schemas import aamva

ISSUER = "999999"  # no jurisdiction's number


def payload(
    elements: list[str] | None = None,
    *,
    version: str = "10",
    subfile: str = "DL",
    header: str = "ANSI ",
    more: str = "ZX02410007",
    tail: str = "ZXZXASPECIMEN\r",
) -> str:
    """A barcode's text in the standard's form: the header, the designators, the person's
    subfile and one subfile of the issuer's own."""
    elements = elements or [
        "DAQE00055550053",
        "DCSTESTPERSON",
        "DDEN",
        "DACMAE",
        "DDFN",
        "DADNONE",
        "DDGN",
        "DBD02102025",
        "DBB01011980",
        "DBA02102033",
        "DAG100 EXAMPLE STREET",
        "DAIATLANTA",
        "DAJGA",
        "DAK303010000  ",
        "DCF0053SPECIMEN",
        "DCGUSA",
    ]
    counts = "02" if version == "01" else "0002"
    return (
        f"@\n\x1e\r{header}{ISSUER}{version}{counts}{subfile}00410200{more}"
        f"{subfile}" + "\n".join(elements) + "\r" + tail
    )


def test_a_license_is_read_as_its_values() -> None:
    card = aamva.read(payload())
    assert card == aamva.License(
        issuer=ISSUER,
        version=10,
        family_name="TESTPERSON",
        given_names="MAE",
        date_of_birth=dt.date(1980, 1, 1),
        issue_date=dt.date(2025, 2, 10),
        expiry_date=dt.date(2033, 2, 10),
        number="E00055550053",
        jurisdiction="GA",
        country="USA",
        street="100 EXAMPLE STREET",
        city="ATLANTA",
        postal_code="303010000",
    )
    assert card.full_name == "MAE TESTPERSON"
    assert card.unread == () and not card.name_truncated
    # The name agrees with the same name on a form, by Contract Analysis's own rule, and
    # not with another person's.
    assert analysis.names_agree(str(card.full_name), "Mae Testperson")
    assert not analysis.names_agree(str(card.full_name), "Mae Otherperson")


def test_an_id_card_is_read_as_a_license_is() -> None:
    assert aamva.read(payload(subfile="ID")).family_name == "TESTPERSON"
    assert aamva.read(payload(header="AAMVA")).family_name == "TESTPERSON"


@pytest.mark.parametrize(
    ("elements", "given", "family", "full"),
    [
        (["DCSTESTPERSON", "DACMAE", "DADANN"], "MAE ANN", "TESTPERSON", "MAE ANN TESTPERSON"),
        (["DCSTESTPERSON", "DACMAE", "DADNONE"], "MAE", "TESTPERSON", "MAE TESTPERSON"),
        (["DCSTESTPERSON", "DACMAE", "DCUJR"], "MAE", "TESTPERSON", "MAE TESTPERSON JR"),
        # Given names in one element, with a comma or a space between them.
        (["DCSTESTPERSON", "DCTMAE,ANN"], "MAE ANN", "TESTPERSON", "MAE ANN TESTPERSON"),
        (["DCSTESTPERSON", "DCTMAE ANN"], "MAE ANN", "TESTPERSON", "MAE ANN TESTPERSON"),
        # The whole name in one element: family name first.
        (["DAATESTPERSON,MAE,ANN"], "MAE ANN", "TESTPERSON", "MAE ANN TESTPERSON"),
        (["DAATESTPERSON,MAE"], "MAE", "TESTPERSON", "MAE TESTPERSON"),
        (["DCSTESTPERSON"], None, "TESTPERSON", "TESTPERSON"),
        # No family name: there is no full name to compare.
        (["DACMAE"], "MAE", None, None),
    ],
)
def test_a_name_is_read_in_each_way_the_standard_has_written_it(
    elements: list[str], given: str | None, family: str | None, full: str | None
) -> None:
    card = aamva.read(payload([*elements, "DAQE1"]))
    assert (card.given_names, card.family_name, card.full_name) == (given, family, full)


def test_a_name_the_barcode_marks_as_cut_short_says_so() -> None:
    for flag in ("DDET", "DDFT", "DDGT"):
        assert aamva.read(payload(["DCSTESTPERSON", "DACMAE", flag])).name_truncated
    assert not aamva.read(payload(["DCSTESTPERSON", "DACMAE", "DDEN", "DDFU"])).name_truncated


@pytest.mark.parametrize(
    ("country", "written", "read"),
    [
        ("USA", "01021980", dt.date(1980, 1, 2)),  # month first
        ("CAN", "19800102", dt.date(1980, 1, 2)),  # year first
        # The country is not said: a year from 1900 to 2100 tells the two forms apart.
        (None, "01021980", dt.date(1980, 1, 2)),
        (None, "19800102", dt.date(1980, 1, 2)),
        (None, "12311999", dt.date(1999, 12, 31)),
        # Not a date in the country's form, or not a date at all: left out and named.
        ("USA", "19800102", None),
        ("CAN", "01021980", None),
        ("USA", "02301980", None),
        ("USA", "0102198", None),
        ("USA", "JAN 1980", None),
        (None, "00000000", None),
    ],
)
def test_a_date_is_read_in_its_countrys_form_and_never_guessed(
    country: str | None, written: str, read: dt.date | None
) -> None:
    elements = ["DCSTESTPERSON", f"DBB{written}"] + ([f"DCG{country}"] if country else [])
    card = aamva.read(payload(elements))
    assert card.date_of_birth == read
    assert card.unread == (() if read is not None else ("DBB",))


def test_the_standards_first_version_writes_its_dates_year_first() -> None:
    card = aamva.read(payload(["DAATESTPERSON,MAE", "DBB19800102", "DBA20330210"], version="01"))
    assert (card.version, card.date_of_birth, card.expiry_date) == (
        1,
        dt.date(1980, 1, 2),
        dt.date(2033, 2, 10),
    )


def test_a_value_is_cleaned_and_cut_and_an_elements_first_value_stands() -> None:
    card = aamva.read(
        payload(
            [
                "DCSTESTPERSON",
                "DAG  100   EXAMPLE\tSTREET \x07 ",
                "DAI" + "A" * 300,
                "DAJGA",
                "DAJNY",
                "DAQ",
                "DAKunavl",
            ]
        )
    )
    assert card.street == "100 EXAMPLE STREET"
    assert card.city == "A" * aamva.MAX_VALUE_CHARS
    assert card.jurisdiction == "GA"
    # An element that is there with nothing in it, or with the issuer's word for "none",
    # is no value and is not counted as unread.
    assert card.number is None and card.postal_code is None and card.unread == ()


def test_only_the_persons_subfile_is_read() -> None:
    """An element ID in the issuer's own subfile, after the person's, is not the person's."""
    card = aamva.read(payload(["DCSTESTPERSON"], tail="ZXDCSOTHERPERSON\nDAQX9\r"))
    assert card.family_name == "TESTPERSON" and card.number is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello",
        "ANSI 12345",
        "ANSI 99999910",
        # No subfile of a person among the designators.
        "@\n\x1e\rANSI 999999100001ZX00410200ZXQQQ\r",
        # The designators name a license, and what follows them is something else.
        "@\n\x1e\rANSI 999999100001DL00410200ZZDCSTESTPERSON\r",
        # A license with no element at all.
        "@\n\x1e\rANSI 999999100001DL00410200DL\r",
        "x" * (aamva.MAX_TEXT_CHARS + 1),
    ],
)
def test_text_that_is_not_a_license_is_refused_by_one_code(text: str) -> None:
    with pytest.raises(aamva.NotALicense) as refused:
        aamva.read(text)
    assert str(refused.value) == aamva.NOT_A_LICENSE == "not_a_license"
    # Nothing of the text is in the refusal.
    assert refused.value.args == ("not_a_license",)


def test_a_payload_of_the_longest_length_with_the_most_elements_is_read_quickly() -> None:
    elements = [f"DZ{chr(65 + n % 26)}{'9' * 12}" for n in range(aamva.MAX_ELEMENTS * 2)]
    text = payload(["DCSTESTPERSON", *elements])[: aamva.MAX_TEXT_CHARS]
    started = time.perf_counter()
    card = aamva.read(text)
    assert time.perf_counter() - started < 0.5
    assert card.family_name == "TESTPERSON"
    # A hostile line: thousands of separators, and a run of letters with no separator.
    for hostile in ("\n" * 4000, "D" * 4000, "\r" * 4000, " " * 4000):
        started = time.perf_counter()
        aamva.read(payload(["DCSTESTPERSON", hostile])[: aamva.MAX_TEXT_CHARS])
        assert time.perf_counter() - started < 0.5


def test_the_module_reads_text_and_nothing_else() -> None:
    """No model, no library, no file and no network: plain code over a string."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path(str(aamva.__file__)).read_text(encoding="utf-8"))
    imported = {
        (node.module if isinstance(node, ast.ImportFrom) else alias.name)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert imported == {"__future__", "datetime", "re", "dataclasses"}
    # Every pattern has bounded repeats only.
    source = Path(str(aamva.__file__)).read_text(encoding="utf-8")
    patterns = [line for line in source.splitlines() if "re.compile(" in line]
    assert patterns and not any("*" in line or ".+" in line for line in patterns)
