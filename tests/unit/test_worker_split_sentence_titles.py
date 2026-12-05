"""A page's own title may be in sentence case (owner, 2026-12-04, night).

A partner's receipt is titled with two words of which only the first has a capital. The
model quoted that title every time (30 of 30 answers on test file 44), and the split did not
count it, because a title had to have every word begin with a capital. So the receipt joined
the page before it whenever the model gave both pages the same type.

The rule: a line a model quotes also counts as the page's own title when it is at most 60
characters with no mark at its end, its first word begins with a capital, every word is
letters only, and it has at most 4 words. **Only for the page's own title**: the evidence a
specific form type needs is untouched.

**Known risk, recorded:** a short plain line that is no title counts if the model quotes it
as one. None did in 184 saved answers.
"""

from __future__ import annotations

from typing import Any

import pytest

from assay_workers.worker import split

G = "general_form"


@pytest.mark.parametrize(
    "line",
    [
        "Payment receipt",
        "Receipt",
        "Notice of late payment",
        "Receipt for original documents",
        "Borrower's statement",
        "Co-borrower consent",
        "  Payment   receipt  ",
    ],
)
def test_a_short_line_in_sentence_case_is_one(line: str) -> None:
    assert split.in_sentence_case(line)


def test_the_most_words_are_four_and_the_most_characters_sixty() -> None:
    assert split.SENTENCE_TITLE_WORDS == 4 and split.SHORT_TITLE_CHARS == 60
    assert split.in_sentence_case("Notice of late payment")
    assert not split.in_sentence_case("Notice of a late payment")
    long_words = "Acknowledgementofreceipt andwaiverofnotice forthedocuments"
    assert len(long_words) <= 60 and split.in_sentence_case(long_words)
    longer = long_words + " listed"
    assert len(longer.split()) == 4 and len(longer) > 60 and not split.in_sentence_case(longer)


@pytest.mark.parametrize(
    ("line", "why"),
    [
        # The owner's four (2026-12-04).
        ("Payment received.", "a line ending in a full stop"),
        ("Receipt 4417", "a line holding a digit"),
        ("Payment 2 of 12", "a line holding a digit"),
        ("Received from: lender", "a line holding a colon"),
        ("Borrower name:", "a line holding a colon"),
        ("Keep this receipt with you", "a line of five words"),
        ("Thank you for your loan application", "a line of six words"),
        ("payment receipt", "a line whose first word begins with a small letter"),
        ("eSign consent", "a line whose first word begins with a small letter"),
        # And every other mark.
        ("Payment receipt?", "a question mark at its end"),
        ("Payment receipt!", "an exclamation mark at its end"),
        ("Payment receipt;", "a semicolon at its end"),
        ("Payment receipt,", "a comma at its end"),
        ("Payment, receipt", "a comma inside"),
        ("Payment (receipt)", "brackets"),
        ("Payment/receipt", "a slash"),
        ("Payment receipt -", "a mark as a word"),
        ("Payment-", "a hyphen at a word's end"),
        ("Payment_receipt", "an underscore"),
        ("$40.00 paid", "an amount"),
        ("TEST-F44-20251219000417", "an identifier"),
        ("", "nothing"),
        ("   ", "nothing but spacing"),
    ],
)
def test_these_are_not(line: str, why: str) -> None:
    assert not split.in_sentence_case(line), why


def test_written_as_a_title_is_not_widened() -> None:
    """The older rule is as it was: every word begins with a capital or a digit."""
    assert not split.written_as_a_title("Payment receipt")
    assert not split.written_as_a_title("Notice of late payment")
    assert split.written_as_a_title("Payment Receipt")
    assert split.written_as_a_title("TEST-F44-20251219000417")


def test_a_quoted_line_in_sentence_case_is_the_pages_own_title() -> None:
    shown = "Payment receipt\nTEST-F44-20251219000417\nReceipt no: 000417-88\n"
    before = "Payment Schedule\n1 2026-01-05 281.00\n"
    assert split.own_title(shown, "Payment receipt", before) == "payment receipt"
    assert split.own_title(shown, "PAYMENT RECEIPT", before) == "payment receipt"
    # Whole words in a row of such a line count, as for any title.
    assert split.own_title(shown, "receipt", before) == "payment receipt"
    # The identifier line still counts, as before.
    assert split.own_title(shown, "TEST-F44-20251219000417", before) is not None
    # A label with a colon and digits does not.
    assert split.own_title(shown, "Receipt no: 000417-88", before) is None


def test_every_other_condition_of_a_pages_own_title_still_holds() -> None:
    # Not a line of the page.
    assert split.own_title("Payment receipt\nAmount paid\n", "Payment record", None) is None
    # Also a line of the page before: a running title begins nothing.
    assert (
        split.own_title("Payment receipt\nx\n", "Payment receipt", "Payment receipt\ny\n") is None
    )
    # Named as a section, or the heading of something attached.
    assert split.own_title("Article iv\nx\n", "Article iv", None) is None
    assert split.own_title("Schedule of payments\nx\n", "Schedule of payments", None) is None
    assert split.attached_heading("Schedule of payments\nx\n", "Schedule of payments", None)
    # Nothing quoted.
    assert split.own_title("Payment receipt\n", "", None) is None


@pytest.mark.parametrize(
    "line",
    [
        "Loan application received",
        "Credit application",
        "Thank you for your loan application",
        "We received your loan application",
        "Your loan application",
    ],
)
def test_the_evidence_a_specific_form_type_needs_is_untouched(line: str) -> None:
    """A line in sentence case gives no page a specific type that it did not give before:
    `kept_type` reads `written_as_a_title`, which is not widened."""
    shown = f"Dear applicant\n{line}\nYours faithfully\n"
    part = line.split()[-2] + " " + line.split()[-1]
    for evidence in (line, part):
        now = split.kept_type(shown, "loan_application", evidence)
        # What the gate gave before the change, worked out from the older rule alone.
        whole = split._folded(evidence) == split._folded(line)
        titled = split.written_as_a_title(line)
        holds_title = any(
            pattern.search(split._folded(line))
            for kind, pattern in split.TITLES
            if kind == "loan_application"
        )
        was = "loan_application" if holds_title and (whole or titled) else G
        assert now == was, (line, evidence)


def placed_of(shown: dict[int, str], answer: dict[int, tuple[str, str]]) -> dict[int, Any]:
    given = {
        "pages": [
            {"page": n, "form_type": answer[n][0], "evidence": answer[n][1], "confidence": 0.9}
            for n in shown
        ]
    }
    before = {n: shown[n - 1] for n in shown if n - 1 in shown}
    return split._check(shown, given, before)


def test_a_page_under_a_sentence_case_title_begins_a_part_after_a_page_of_the_same_type() -> None:
    shown = {
        1: "Payment Schedule\n1 2026-01-05 281.00 250.00 31.00 2,750.00\n",
        2: "Payment receipt\nTEST-F44-20251219000417\nReceived from: Sol Testperson\n",
    }
    placed = placed_of(shown, {1: (G, "Payment Schedule"), 2: (G, "Payment receipt")})
    assert placed[2].title == "payment receipt"
    parts = split.parts_of(placed, 2)
    assert [(p.start_page, p.end_page) for p in parts] == [(1, 1), (2, 2)]
    # A page with no title of its own still goes on in the part before it.
    placed = placed_of(shown, {1: (G, "Payment Schedule"), 2: (G, "")})
    assert [(p.start_page, p.end_page) for p in split.parts_of(placed, 2)] == [(1, 2)]
    # And so does one whose quoted line is a sentence.
    shown[2] = "Keep this receipt with you.\nTEST-F44-20251219000417\n"
    placed = placed_of(shown, {1: (G, "Payment Schedule"), 2: (G, "Keep this receipt with you.")})
    assert [(p.start_page, p.end_page) for p in split.parts_of(placed, 2)] == [(1, 2)]


def test_the_known_risk_a_short_plain_line_counts_if_a_model_quotes_it() -> None:
    """Recorded (owner, 2026-12-04): a short plain line that is no title counts if the model
    quotes it as one. None did in 184 saved answers."""
    shown = {
        1: "Payment Schedule\n1 2026-01-05 281.00\n",
        2: "Keep this receipt\nTEST-F44-20251219000417\n",
    }
    placed = placed_of(shown, {1: (G, "Payment Schedule"), 2: (G, "Keep this receipt")})
    assert [(p.start_page, p.end_page) for p in split.parts_of(placed, 2)] == [(1, 1), (2, 2)]


def test_the_rule_takes_time_in_proportion_to_the_line() -> None:
    """The rule runs over text from uploaded documents: no pattern with unbounded
    backtracking, only a split and passes over each word."""
    import time

    hostile = "A" + "-'" * 200_000 + " " + "b" * 200_000
    started = time.perf_counter()
    split.in_sentence_case(hostile)
    split.in_sentence_case("Aa " * 100_000)
    assert time.perf_counter() - started < 2.0


# --- Only among the first three lines shown (owner, 2026-12-04) -------------------------------


def _page(*lines: str) -> str:
    return "\n".join(lines) + "\n"


BODY = (
    "TEST-F44-20251219000417",
    "Receipt no: 000417-88",
    "Terminal ID: 00418822",
    "Received from: Sol Testperson",
)


@pytest.mark.parametrize("place", [1, 2, 3])
def test_a_sentence_case_line_among_the_first_three_lines_shown_counts(place: int) -> None:
    assert split.SENTENCE_TITLE_LINES == 3
    lines = list(BODY)
    lines.insert(place - 1, "Payment receipt")
    assert split.own_title(_page(*lines), "Payment receipt", None) == "payment receipt"


@pytest.mark.parametrize("place", [4, 5, 7, 12, 20])
def test_a_sentence_case_line_at_the_fourth_line_shown_or_later_does_not_count(
    place: int,
) -> None:
    """The owner's assertion (2026-12-04). On the owner's own copies three such lines stand at
    the 7th, 12th and 20th lines shown of a signing service's disclosure pages."""
    lines = [f"Line {n} of the page's own text, which is no title." for n in range(1, 25)]
    lines.insert(place - 1, "Payment receipt")
    shown = _page(*lines)
    assert shown.splitlines()[place - 1] == "Payment receipt"
    assert split.own_title(shown, "Payment receipt", None) is None
    assert split.own_line(shown, "Payment receipt", None) is None
    # The same line written as a title counts wherever it stands, as it always did.
    titled = shown.replace("Payment receipt", "Payment Receipt")
    assert split.own_title(titled, "Payment Receipt", None) == "payment receipt"


def test_blank_lines_are_not_counted_among_the_lines_shown() -> None:
    shown = "\n\n   \nNotice line that repeats on every page of it\n\nPayment receipt\n\n" + _page(
        *BODY
    )
    assert split.own_title(shown, "Payment receipt", None) == "payment receipt"
    later = _page("One.", "Two.", "Three.", "", "", "Payment receipt", *BODY)
    assert split.own_title(later, "Payment receipt", None) is None


def test_a_page_whose_sentence_case_line_stands_too_late_goes_on_in_the_part_before() -> None:
    shown = {
        1: "Payment Schedule\n1 2026-01-05 281.00 250.00 31.00 2,750.00\n",
        2: _page("First line.", "Second line.", "Third line.", "Payment receipt", *BODY),
    }
    placed = placed_of(shown, {1: (G, "Payment Schedule"), 2: (G, "Payment receipt")})
    assert placed[2].title is None
    assert [(p.start_page, p.end_page) for p in split.parts_of(placed, 2)] == [(1, 2)]
