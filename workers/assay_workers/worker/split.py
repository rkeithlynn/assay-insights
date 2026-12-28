"""Step 6, split into forms (BUILD_SPEC.md section 8; build step 6, second half, stage 3b).

Every page of the document is assigned to a part: a loan application, a paystub, an identity
document, the e-signature audit trail, or a general form (the fixed set in
`assay_schemas.extraction`).

1. **Rules first, in code.** A page whose heading carries a form's title or an audit trail's
   markers is that form. A page with no title that says "Page 2 of 3" goes on from the page
   before it. A page with no text at all goes on from the page before it too. **A page
   straight after an audit trail that holds only the trail's last rows goes on from it**
   (`trail_goes_on`; owner, 2026-12-05).
2. **The model for the rest.** The pages no rule placed are shown to the tenant's ingest
   model, the first 1,500 characters of each, at most 40 pages a call, and it names one of
   the five form types for each, with a confidence. Its answer must name exactly the pages it
   was shown, each once; anything else is asked once more. Pages that still have no answer
   are general forms, with a reason for review.
   **A specific type needs evidence** (owner, 2026-12-03): the page's own title line that
   names the form, copied from the page. Code keeps the type only if that evidence is on
   the page as a title (`kept_type`); otherwise the page is a general form, which loses
   fewer values than a wrong specific type. Such a page is counted
   (`pages_made_general`), and is no reason for review.
3. **Parts** (`continues`; owner, 2026-12-03). A page a rule placed by its title starts a
   part, so two paystubs in a row are two parts. **A page a model placed starts a part when
   it has a title of its own that differs from the title of the part before it**: the
   model quotes the page's title line, and code keeps it only if it is on the page as a
   title, is not a line the page before also has, is not numbered like a section, and is
   not the heading of a schedule, an exhibit or the like (`own_title`). So three general
   forms in a row are three parts. A page with no title of its own goes on in the part
   before it when the model gave it the type it gave the page before; a page of another
   type starts a part. Every attempt splits afresh: nothing here reads an earlier split.

The step writes one `document_parts` row a part, for this attempt, and its event: counts and
review codes. It hands the parts on to the steps after it in the task's memory: the task can
read no part back.

Reasons for review recorded here (applied in stage 4): `low_split_confidence` (a page the
model assigned with less than `splitConfidenceThreshold`), `validation_failed`.

What stops a document here:

| Case | What happens |
| --- | --- |
| The tenant has no usable ingest model | `split_failed`, `NoIngestModel` (the step fails) |
| Bedrock busy for five minutes, or refusing the task | `split_failed`, Bedrock's error name |
| The attempt's cost cap has no room for a call | The document fails: `attempt_cost_cap` |

Page text is content chosen by whoever made the PDF. It is shown to the model as data
(`ask`), matched against fixed patterns here, and never logged.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text as sql

from assay_schemas.evidence import STARTS_A_PART, PageSplitEvidence
from assay_schemas.extraction import (
    AUDIT_TRAIL,
    GENERAL_FORM,
    ID_DOCUMENT,
    LOAN_APPLICATION,
    MAX_PAGES_PER_CALL,
    PAYSTUB,
    PageAssignments,
    strict_schema,
)
from assay_workers.worker import ask
from assay_workers.worker.budget import ATTEMPT_COST_CAP
from assay_workers.worker.context import (
    CONTINUE,
    FAILED,
    NOT_ELIGIBLE,
    Deps,
    Document,
    Part,
    Source,
    event,
    finish,
)
from assay_workers.worker.model import Tool, WorkerModel
from assay_workers.worker.pagetext import PageTexts

log = logging.getLogger("assay.worker")

STEP = "split"
RULE, MODEL = "rule", "model"
LOW_SPLIT_CONFIDENCE = "low_split_confidence"
VALIDATION_FAILED = "validation_failed"

# How much of a page counts as its heading, and how much of it a model is shown.
HEADING_CHARS = 600
MODEL_PAGE_CHARS = 1_500
MAX_OUTPUT_TOKENS = 8_192

# A form's title, or an audit trail's own titles, in a page's heading. Fixed patterns,
# matched against text that was case-folded and had its spacing collapsed.
#
# **"Envelope ID" is not one of them** (owner, 2026-11-30). An e-signing service stamps its
# envelope ID at the top of every page it signs, so that phrase in a heading says nothing
# about the page: with it in the rule, a stamped loan application and its paystub were both
# placed as audit trails and no field of either was extracted.
TITLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        AUDIT_TRAIL,
        re.compile(
            r"certificate of completion|e-?signature audit trail|signing certificate"
            r"|\baudit trail\b"
        ),
    ),
    (
        LOAN_APPLICATION,
        re.compile(
            r"uniform residential loan application|loan application|credit application"
            r"|application for (?:credit|a loan)"
        ),
    ),
    (PAYSTUB, re.compile(r"\bpay ?stub\b|earnings statement|pay statement|\bpayslip\b")),
    (
        ID_DOCUMENT,
        re.compile(
            r"driver'?s? licen[cs]e|identification card|\bpassport\b|identity card"
            r"|state id\b"
        ),
    ),
)
# Title forms the model's evidence may show beyond the rules' own (owner, 2026-12-03).
# **For evidence only**: the rules still place no page by them, so such a page is still
# asked about. Bounded repeats only: they run over document text. A request for a loan
# must end its line: "Request for Loan Payoff Statement" is none.
EVIDENCE_TITLES: Mapping[str, re.Pattern[str]] = {
    LOAN_APPLICATION: re.compile(
        r"\bmortgage (?:loan )?application\b"
        r"|\brequest for (?:an? )?(?:[a-z]{1,30} ){0,2}loan$"
    ),
    PAYSTUB: re.compile(r"\bstatement of earnings\b"),
}
# A line is short up to this many characters (its spacing collapsed), and no longer.
SHORT_TITLE_CHARS = 60
# The words a title may write without a capital.
TITLE_SMALL_WORDS = frozenset({"a", "an", "and", "for", "in", "of", "on", "or", "the", "to"})
# A page's own title may also be in sentence case, up to this many words (owner, 2026-12-04).
SENTENCE_TITLE_WORDS = 4
# And only where it is one of the first lines a model was shown of the page, blank lines not
# counted (owner, 2026-12-04): a title in sentence case stands at a page's head, and a short
# plain line further down a page is a line of its body.
SENTENCE_TITLE_LINES = 3
# What a word of such a title may hold beside letters: a hyphen, and an apostrophe of either
# style.
_INSIDE_A_WORD = ("-", "'", chr(0x2019))
_WORDS = re.compile(r"[a-z0-9]+")
PAGE_MARKER = re.compile(r"\bpage (\d{1,4}) of (\d{1,4})\b")
_SPACING = re.compile(r"\s+")

# The tool's name, its description and the instructions are the measured ones, word for
# word (owner, 2026-12-03): the name and the description are sent to the model too.
TOOL = Tool(
    name="assign_pages_with_evidence",
    description="Record which kind of form each page belongs to, and the title that shows it.",
    schema=strict_schema(PageAssignments),
)
INSTRUCTIONS = (
    "For each page you are shown, record which kind of form it belongs to. You see only the "
    "beginning of each page. Use exactly one of these form types for each page:\n"
    "- loan_application: a form a person fills in to apply for a loan or for credit. A "
    "note, an authorization, a disclosure, an agreement, a notice or a letter about a loan "
    "is not an application.\n"
    "- paystub: a pay statement or earnings statement from an employer. A letter about pay "
    "or employment is not one.\n"
    "- id_document: a driver's licence, passport or other identity document itself.\n"
    "- audit_trail: an e-signature service's record of who signed and when (a certificate "
    "of completion, an envelope history).\n"
    "- general_form: any other page, and any page whose own title does not name one of the "
    "forms above.\n"
    "For every type but general_form, also give evidence: the page's own title line that "
    "names the form, copied exactly as the page writes it. A page with no such line is a "
    "general_form, unless it has no title of its own and continues the form on the page "
    "before it: such a page takes that form's type, with an empty evidence.\n"
    "For general_form, give as evidence the page's own title line, copied exactly as the "
    "page writes it, if the page begins a document with a title of its own. Give an empty "
    "evidence for a page that has no title of its own and continues the document on the "
    "page before it.\n"
    "These are not titles: a section, article or clause heading inside a document; the "
    "heading of a schedule, exhibit, table or signature page that belongs to the document "
    "before it; a notice, header or footer line that repeats from page to page; a page "
    "number.\n"
    "Record every page you are shown exactly once, with its page number, and no other "
    "page. For each, give your confidence between 0 and 1."
)

# `split_evidence`: how each page of the part came to be in it, in numbers and fixed codes
# (migration 0023).
PART_ROW = sql(
    "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
    "end_page, form_type, method, confidence, split_evidence) VALUES (:id, :tenant, "
    ":document, :attempt, :start, :end, :form, :method, :confidence, "
    "CAST(:evidence AS jsonb))"
)

# The rule that placed a page (`Placed.rule`), and what code made of the title a model
# quoted (`Placed.verdict`): `assay_schemas.evidence.RuleCode` and `TitleCode`.
BY_TITLE, BY_NUMBERED_PAGE, BY_RUNNING_TITLE, BY_NO_TEXT = (
    "title",
    "numbered_page",
    "running_title",
    "no_text",
)
BY_TRAIL_CONTINUATION = "trail_continuation"
COUNTED, NONE_GIVEN = "counted", "none_given"
NOT_ON_PAGE, NOT_WRITTEN_AS_TITLE = "not_on_page", "not_written_as_title"
SENTENCE_CASE_TOO_LATE = "sentence_case_after_first_lines"
LINE_OF_PAGE_BEFORE, SECTION_HEADING = "line_of_page_before", "section_heading"
ATTACHED_HEADING = "attached_heading"
# Why the title-word gate did not keep a specific type (`gate_verdict`):
# `assay_schemas.evidence.KeptWhy`.
NO_EVIDENCE_GIVEN, NO_LINE_NAMES_THE_TYPE = "no_evidence_given", "no_line_names_the_type"
EVIDENCE_NOT_THAT_LINE = "evidence_not_that_line"
PART_OF_A_LINE_NOT_A_TITLE = "part_of_a_line_not_a_title"


@dataclass
class Placed:
    """One page's place: its form, how it was found, and whether it begins a new part."""

    form_type: str
    method: str
    confidence: float | None = None
    starts: bool = False
    # The model gave a specific type and its evidence was not on the page as a title.
    made_general: bool = False
    # The type the model itself gave the page, before any gate. None: a rule placed it.
    said: str | None = None
    # The page's own title line, case-folded: the line a rule placed it by, or the line
    # a model quoted, confirmed on the page (`own_title`). None: it has no title of its own.
    title: str | None = None
    # The line a model quoted is on the page as a title, and begins as a schedule, an
    # exhibit or the like does (`ATTACHED_LEAD`): the heading of something attached.
    attached: bool = False
    # For the page's evidence (owner, 2026-12-04), codes only. Which rule placed it; for a
    # page a model placed, whether it quoted a title and what code made of the quote
    # (`title_verdict`); and that the model gave no answer that could be used.
    rule: str | None = None
    title_given: bool | None = None
    verdict: str | None = None
    no_answer: bool = False
    # Why the gate did not keep the specific type the model gave (`gate_verdict`).
    # None: the type was kept, or the model gave a general form.
    kept_why: str | None = None


def _folded(text: str) -> str:
    return _SPACING.sub(" ", text.casefold()).strip()


# A page with at least this many lines of text has a last line that may be a footer.
FOOTER_FROM_LINES = 5
# What may stand before a title on its line: numbering and punctuation, never a word.
_LINE_LEAD = re.compile(r"^[^a-z]+")


def heading_of(text: str) -> str:
    """A page's heading, a line a line: the lines that begin in the page's first
    `HEADING_CHARS` characters, each case-folded with its spacing collapsed. **The last line
    of a page of `FOOTER_FROM_LINES` lines or more is never part of it**: that is where a
    footer is, and a footer that carries a title's words ("Loan Application - page 4") is no
    title. A shorter page may be little but its title, so its last line still counts."""
    lines: list[tuple[int, str]] = []
    at = 0
    for line in text.split("\n"):
        folded = _folded(line)
        if folded:
            lines.append((at, folded))
        at += len(line) + 1
    if len(lines) >= FOOTER_FROM_LINES:
        lines.pop()
    return "\n".join(folded for start, folded in lines if start < HEADING_CHARS)


def title_line_of(heading: str) -> tuple[str, str] | None:
    """The form a heading names, and the line that names it: the first line that **begins**
    with a title (owner, 2026-11-30). A title's words inside a sentence ("bring your
    passport") name nothing."""
    for line in heading.split("\n"):
        begins = _LINE_LEAD.sub("", line)
        for form_type, pattern in TITLES:
            if pattern.match(begins) is not None:
                return form_type, line
    return None


def title_of(heading: str) -> str | None:
    """The form a page's heading names: the first of its lines that begins with a title."""
    found = title_line_of(heading)
    return None if found is None else found[0]


def marker_of(text: str) -> tuple[int, int] | None:
    """A "Page 2 of 3" marker on the page, if it has exactly one that makes sense."""
    found = {
        (int(m[1]), int(m[2])) for m in PAGE_MARKER.finditer(text) if 1 <= int(m[1]) <= int(m[2])
    }
    return next(iter(found)) if len(found) == 1 else None


# An audit trail's last rows on a page of their own (owner, 2026-12-05). A line that is
# a date and nothing else, and a line that is a time and nothing else, as an e-signing
# service writes a row of its history: the date, the time under it, what happened
# beside them. Matched against a case-folded line with its spacing collapsed; bounded
# repeats only, because they run over document text.
_DATE_LINE = re.compile(
    r"^(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}"
    r"|[a-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9}\.? \d{4})$"
)
_TIME_LINE = re.compile(
    r"^\d{1,2}:\d{2}(?::\d{2})?(?: ?[ap]\.?m\.?)?(?: ?(?:[a-z]{2,5}|z|[+-]\d{2}:?\d{2}))?$"
)
_MONEY = re.compile(r"\$ ?\d")
# How many lines of its own a row may have beside its date and its time.
TRAIL_OWN_LINES_A_ROW = 3


def trail_goes_on(raw: str, before: str) -> bool:
    """Whether a page is the rest of the audit trail on the page before it: its last
    rows and nothing of its own beside them (owner, 2026-12-05). `before`: the text of
    the page before, which a rule placed as an audit trail. All of this:

    - at least one row: a line that is a date and nothing else, with a line that is a
      time and nothing else straight after it;
    - **every date line is also a line of the trail's page before**: a trail's last
      rows are of a day its earlier rows already name. A page of other days is not
      taken for the trail, however much it looks like one;
    - no amount of money anywhere on the page;
    - **no line of its own above its first date**: a page of another form begins with
      its heading. Lines the trail's page also has (a notice, a header) may stand
      anywhere;
    - at most `TRAIL_OWN_LINES_A_ROW` other lines of its own for each row.

    Anything else goes to the model, as before this rule. Known: a trail whose last
    rows are of a later day than every row before them, or that writes a date and its
    time on one line, is not caught here; and a page of another form with no heading
    whose few rows are of the trail's own day is."""
    lines = [folded for line in raw.split("\n") if (folded := _folded(line))]
    trail = {folded for line in before.split("\n") if (folded := _folded(line))}
    rows = own = 0
    dated = after_date = False
    for line in lines:
        if _MONEY.search(line) is not None:
            return False
        if _DATE_LINE.match(line) is not None:
            if line not in trail:
                return False
            dated = after_date = True
            continue
        if after_date and _TIME_LINE.match(line) is not None:
            rows += 1
            after_date = False
            continue
        after_date = False
        if line in trail:
            continue
        if not dated:
            return False
        own += 1
    return rows >= 1 and own <= TRAIL_OWN_LINES_A_ROW * rows


def by_rules(texts: PageTexts) -> dict[int, Placed]:
    """The pages the rules place. A page that is missing here goes to the model."""
    placed: dict[int, Placed] = {}
    markers: dict[int, tuple[int, int] | None] = {}
    title_lines: dict[int, str] = {}
    # The text of the page before, and of no other: each page's text is asked for once.
    previous_raw = ""
    for number in range(1, len(texts) + 1):
        raw = texts.page(number).text
        folded = _folded(raw)
        marker = markers[number] = marker_of(folded)
        before = placed.get(number - 1)
        named = title_line_of(heading_of(raw))
        title = None if named is None else named[0]
        if named is not None:
            title_lines[number] = named[1]
        if title is not None:
            # A titled page begins a part, unless it is the next numbered page of the same
            # form: "Page 2 of 3" after "Page 1 of 3", under a running title.
            previous = markers.get(number - 1)
            numbered_on = (
                before is not None
                and before.form_type == title
                and marker is not None
                and previous is not None
                and marker[0] > 1
                and previous == (marker[0] - 1, marker[1])
            )
            # Or it carries the very title line of the page before it, and neither page is
            # numbered: a running title, on every page of one form (owner, 2026-11-30).
            # Without this a nine-page application was nine applications.
            running = (
                before is not None
                and before.form_type == title
                and marker is None
                and previous is None
                and named is not None
                and title_lines.get(number - 1) == named[1]
            )
            placed[number] = Placed(
                title,
                RULE,
                starts=not (numbered_on or running),
                title=title_lines.get(number),
                rule=(
                    BY_NUMBERED_PAGE if numbered_on else BY_RUNNING_TITLE if running else BY_TITLE
                ),
            )
        elif before is not None and (not folded or (marker is not None and marker[0] > 1)):
            # No title: an empty page, or a later numbered page, goes on from the one before.
            placed[number] = Placed(
                before.form_type, RULE, rule=BY_NO_TEXT if not folded else BY_NUMBERED_PAGE
            )
        elif (
            before is not None
            and before.form_type == AUDIT_TRAIL
            and trail_goes_on(raw, previous_raw)
        ):
            # The trail's last rows, on a page of their own: no model is asked, and the
            # signers step reads the page with the trail (owner, 2026-12-05).
            placed[number] = Placed(AUDIT_TRAIL, RULE, rule=BY_TRAIL_CONTINUATION)
        elif not folded:
            # An empty first page: nothing to ask a model about.
            placed[number] = Placed(GENERAL_FORM, RULE, rule=BY_NO_TEXT)
        previous_raw = raw
    return placed


def written_as_a_title(line: str) -> bool:
    """Whether a line of a page is short and written as a title and not as a sentence: at
    most `SHORT_TITLE_CHARS` characters, no full stop, question mark or exclamation mark at
    its end, and every word beginning with a capital letter or a digit, but for the small
    words a title leaves in lower case. "We received your loan application" is none."""
    words = line.split()
    text = " ".join(words)
    if not text or len(text) > SHORT_TITLE_CHARS or text[-1] in ".?!":
        return False
    return all(
        word.casefold() in TITLE_SMALL_WORDS or not word[0].isalpha() or word[0].isupper()
        for word in words
    )


def _letters_only(word: str) -> bool:
    """Whether a word is letters, with a hyphen or an apostrophe allowed inside it or an
    apostrophe at its end: no digit, no colon, no full stop, no other mark."""
    bare = word
    for mark in _INSIDE_A_WORD:
        bare = bare.replace(mark, "")
    return bare.isalpha() and word[0].isalpha() and not word.endswith("-")


def in_sentence_case(line: str) -> bool:
    """Whether a line of a page is a short title written in sentence case (owner,
    2026-12-04): "Payment receipt". All of this:

    - at most `SHORT_TITLE_CHARS` characters;
    - at most `SENTENCE_TITLE_WORDS` words;
    - its first word begins with a capital;
    - every word is letters only (`_letters_only`), so a line with a digit or a colon
      anywhere, or with a full stop or any other mark at its end, is none.

    For a page's own title only (`own_line`), **and there only among the first
    `SENTENCE_TITLE_LINES` lines shown of the page**. `written_as_a_title` is not widened
    by it, so the evidence a specific form type needs (`kept_type`) is as it was: a short
    sentence about a loan application gives no page a specific type.

    Known: a short plain line that is no title ("Keep this receipt") is such a line. It
    counts only if it is one of the page's first lines and a model quotes it as the page's
    title."""
    words = line.split()
    if not words or len(words) > SENTENCE_TITLE_WORDS:
        return False
    if len(" ".join(words)) > SHORT_TITLE_CHARS or not words[0][0].isupper():
        return False
    return all(_letters_only(word) for word in words)


def _run_of(said: str, line: str) -> bool:
    """Whether a quote's words are whole words of a line, in a row (both case-folded)."""
    short, long = _WORDS.findall(said), _WORDS.findall(line)
    return bool(short) and any(
        long[at : at + len(short)] == short for at in range(len(long) - len(short) + 1)
    )


def kept_type(shown: str, form_type: str, evidence: str) -> str:
    """The type a page keeps when a model named it (owner, 2026-12-03). A specific type is
    kept only with evidence that is on the page as its title:

    - a whole line of the text the model was shown that holds one of the type's own title
      words (the rules' `TITLES`, and `EVIDENCE_TITLES`); or
    - part of such a line (whole words of it, in a row), if the line is short and written
      as a title (`written_as_a_title`).

    Anything else is a general form. **Known limits**, each held by a test: a sentence
    about a form, quoted whole, passes; so does a short line in a title's shape that holds
    the words and names something else ("Loan Application Status Notice")."""
    return form_type if gate_verdict(shown, form_type, evidence) is None else GENERAL_FORM


def gate_verdict(shown: str, form_type: str, evidence: str) -> str | None:
    """Which test of the title-word gate the evidence for a specific type did not pass,
    as one fixed code (`assay_schemas.evidence.KeptWhy`; owner, 2026-12-05), or None:
    the type is kept (`kept_type`), or it is a general form, which needs no evidence.
    For the page's evidence: a code, never the line.

    - `no_evidence_given`: the model quoted nothing;
    - `no_line_names_the_type`: no line shown holds one of the type's title words;
    - `part_of_a_line_not_a_title`: the quote is whole words in a row of a line that
      names the type, and that line is not written as a title;
    - `evidence_not_that_line`: a line names the type, and the quote is neither it nor
      part of it."""
    if form_type == GENERAL_FORM:
        return None
    said = _folded(evidence)
    patterns = [pattern for kind, pattern in TITLES if kind == form_type]
    if form_type in EVIDENCE_TITLES:
        patterns.append(EVIDENCE_TITLES[form_type])
    if not said:
        return NO_EVIDENCE_GIVEN
    named = part = False
    for line in shown.splitlines():
        folded = _folded(line)
        if not any(pattern.search(folded) for pattern in patterns):
            continue
        named = True
        if folded == said or (written_as_a_title(line) and _run_of(said, folded)):
            return None
        part = part or _run_of(said, folded)
    if not named:
        return NO_LINE_NAMES_THE_TYPE
    return PART_OF_A_LINE_NOT_A_TITLE if part else EVIDENCE_NOT_THAT_LINE


# A line that is numbered like a section (owner, 2026-12-03). Matched against the start
# of a case-folded line; bounded repeats only, because it runs over document text.
#
# - a number of one to three digits, then a full stop or a closing bracket: "4. Payments",
#   "12) Notices";
# - a dotted number: "4.1 Late charges", "4.1. Late charges";
# - a roman numeral or a single letter, then a full stop or a closing bracket, with or
#   without an opening bracket: "iv. Default", "(b) Notices";
# - the word section, article, part or clause, then a number, a roman numeral or a
#   single letter: "Section 9 - Termination", "Article III", "Part A";
# - a section sign.
#
# **A title that begins with a form's number or code is none of these**: "1003 Uniform
# Residential Loan Application", "Form 4506-C", "W-9 Request ...", "I-9 Employment
# Eligibility Verification", "Part-Time Employment Agreement" (a test has each).
SECTION_LEAD = re.compile(
    r"^(?:\d{1,3}[.)](?:\s|$)"
    r"|\d{1,3}(?:\.\d{1,3}){1,3}[.)]?(?:\s|$)"
    r"|\(?(?:[ivxlc]{1,7}|[a-z])[.)](?:\s|$)"
    r"|(?:section|article|part|clause)\s{1,3}(?:\d{1,4}|[ivxlc]{1,7}|[a-z])\b"
    r"|\u00a7)"
)
# What begins the heading of something that belongs to the document before it.
ATTACHED_LEAD = re.compile(r"^(?:schedule|exhibit|appendix|annex|attachment|addendum|rider)\b")


def own_line(shown: str, evidence: str, before: str | None) -> str | None:
    """The line of the page a model quoted as its title, case-folded, if code finds it
    there as a title: a whole line of the text the model was shown, or whole words in a
    row of one; short and written as a title (`written_as_a_title`), or a short title in
    sentence case (`in_sentence_case`) that is one of the first `SENTENCE_TITLE_LINES`
    lines shown, blank lines not counted; and not also a line of the page before (a
    running title, or a notice line that repeats from page to page, begins nothing). None
    otherwise."""
    said = _folded(evidence)
    if not said:
        return None
    at = 0  # the line's place among the lines shown that are not blank
    for line in shown.splitlines():
        here = _folded(line)
        if not here:
            continue
        at += 1
        if not (here == said or _run_of(said, here)):
            continue
        if not (
            written_as_a_title(line) or (at <= SENTENCE_TITLE_LINES and in_sentence_case(line))
        ):
            continue
        if before is not None and here in {_folded(other) for other in before.splitlines()}:
            return None
        return here
    return None


def own_title(shown: str, evidence: str, before: str | None) -> str | None:
    """The page's own title, case-folded, or None (owner, 2026-12-03). The line a model
    quoted counts as the page's own title only if code finds all of this:

    - it is a whole line of the text the model was shown, or whole words in a row of a
      line of it;
    - that line is short and written as a title (`written_as_a_title`), or is a short
      title in sentence case among the page's first three lines shown (`in_sentence_case`,
      `SENTENCE_TITLE_LINES`: owner, 2026-12-04);
    - the page before does not have the same line (a running title, or a notice line that
      repeats from page to page, begins nothing);
    - it is not numbered or named as a section, an article, a part or a clause;
    - it does not begin as a schedule, an exhibit, an appendix, an annex, an attachment,
      an addendum or a rider does: those belong to the document before them."""
    here = own_line(shown, evidence, before)
    if here is None or SECTION_LEAD.match(here) or ATTACHED_LEAD.match(here):
        return None
    return here


def title_verdict(shown: str, evidence: str, before: str | None) -> str:
    """What code makes of the line a model quoted as a page's title, as one fixed code
    (owner, 2026-12-04): `COUNTED` exactly when `own_title` finds the page's own title, and
    otherwise the first rule that refuses the quote. For the page's evidence: a code, never
    the line."""
    said = _folded(evidence)
    if not said:
        return NONE_GIVEN
    here = own_line(shown, evidence, before)
    if here is not None:
        if SECTION_LEAD.match(here):
            return SECTION_HEADING
        if ATTACHED_LEAD.match(here):
            return ATTACHED_HEADING
        return COUNTED
    # `own_line` refused it: say which of its rules did, for the first line that is quoted.
    found = late = False
    at = 0
    for line in shown.splitlines():
        folded = _folded(line)
        if not folded:
            continue
        at += 1
        if not (folded == said or _run_of(said, folded)):
            continue
        found = True
        if written_as_a_title(line) or (at <= SENTENCE_TITLE_LINES and in_sentence_case(line)):
            # A title by its form: `own_line` gave it up for the page before.
            return LINE_OF_PAGE_BEFORE
        late = late or in_sentence_case(line)
    if not found:
        return NOT_ON_PAGE
    return SENTENCE_CASE_TOO_LATE if late else NOT_WRITTEN_AS_TITLE


def attached_heading(shown: str, evidence: str, before: str | None) -> bool:
    """Whether the line a model quoted is on the page as a title and is the heading of
    something attached: a schedule, an exhibit, an appendix, an annex, an attachment,
    an addendum or a rider."""
    here = own_line(shown, evidence, before)
    return here is not None and ATTACHED_LEAD.match(here) is not None


def _check(
    shown: Mapping[int, str],
    given: Mapping[str, Any],
    before: Mapping[int, str] | None = None,
) -> dict[int, Placed]:
    """The model's answer for one call: exactly the pages it was shown, each once, a
    specific type only where its evidence is on the page (`kept_type`), and each page's
    own title where code finds one (`own_title`). `before`: the top of the page before
    each page shown."""
    answer = PageAssignments.model_validate(dict(given))
    named = [entry.page for entry in answer.pages]
    if sorted(named) != sorted(shown):
        raise ask.Refused("pages_not_those_shown")
    placed: dict[int, Placed] = {}
    for entry in answer.pages:
        why = gate_verdict(shown[entry.page], entry.form_type, entry.evidence)
        kept = entry.form_type if why is None else GENERAL_FORM
        placed[entry.page] = Placed(
            kept,
            MODEL,
            confidence=entry.confidence,
            made_general=kept != entry.form_type,
            said=entry.form_type,
            title=own_title(shown[entry.page], entry.evidence, (before or {}).get(entry.page)),
            attached=attached_heading(
                shown[entry.page], entry.evidence, (before or {}).get(entry.page)
            ),
            title_given=bool(_folded(entry.evidence)),
            verdict=title_verdict(
                shown[entry.page], entry.evidence, (before or {}).get(entry.page)
            ),
            kept_why=why,
        )
    return placed


def calls_of(
    texts: PageTexts, pages: Sequence[int], room: int | None = None
) -> list[dict[int, str]]:
    """The pages no rule placed, as calls: for each call, what it shows of each of its
    pages. At most `MAX_PAGES_PER_CALL` pages a call, the first `MODEL_PAGE_CHARS`
    characters of each.

    `room` (`ask.text_room`; only for a model with a long-prompt threshold): the most bytes
    a call's framed block may take. A call then also ends before the page that would take
    it past that, and a page that alone does not fit is shown as far as it does, at a whole
    character. With no `room` the calls are exactly what they were: forty pages each, by
    count alone."""
    if room is None:
        return [
            {
                n: texts.page(n).text[:MODEL_PAGE_CHARS]
                for n in pages[start : start + MAX_PAGES_PER_CALL]
            }
            for start in range(0, len(pages), MAX_PAGES_PER_CALL)
        ]
    calls: list[dict[int, str]] = []
    shown: dict[int, str] = {}
    for number in pages:
        body = texts.page(number).text[:MODEL_PAGE_CHARS]
        if ask.framed_bytes([(number, body)]) > room:
            fits = room - ask.framed_bytes([(number, "")])
            if fits < 1:
                raise ask.NoRoomForText
            body = body.encode("utf-8")[:fits].decode("utf-8", errors="ignore")
        if shown and (
            len(shown) >= MAX_PAGES_PER_CALL
            or ask.framed_bytes([*shown.items(), (number, body)]) > room
        ):
            calls.append(shown)
            shown = {}
        shown[number] = body
    if shown:
        calls.append(shown)
    return calls


def _questions(
    texts: PageTexts, pages: Sequence[int], room: int | None = None
) -> list[ask.Question[dict[int, Placed]]]:
    questions: list[ask.Question[dict[int, Placed]]] = []
    for shown in calls_of(texts, pages, room):
        chunk = tuple(shown)
        before = {n: texts.page(n - 1).text[:MODEL_PAGE_CHARS] for n in chunk if n > 1}
        block = ask.frame(list(shown.items()))

        def check(
            given: Mapping[str, Any],
            shown: Mapping[int, str] = shown,
            before: Mapping[int, str] = before,
        ) -> dict[int, Placed]:
            return _check(shown, given, before)

        questions.append(
            ask.Question(
                step=STEP,
                instructions=INSTRUCTIONS,
                block=block,
                tool=TOOL,
                max_tokens=MAX_OUTPUT_TOKENS,
                page=chunk[0],
                check=check,
            )
        )
    return questions


def continues(here: Placed, before: Placed, kind: str, title: str | None, said: str | None) -> bool:
    """Whether a page goes on in the part before it (owner, 2026-12-03). `before`: the
    page before it. `kind`, `title` and `said`: that part's form type, its title, and
    the type the model itself gave its last page.

    - A page a rule placed: as before, the same form and not marked as a start.
    - A page a model placed with a title of its own: only the same form under the very
      same title (a running title). **A different title starts a new part**, so three
      general forms in a row are three parts.
    - A page a model placed with no title of its own: when the model gave it the type
      it gave the page before, whatever a gate then made of that type; **or when the
      type it keeps is the part's, whatever the model called the two pages** (owner,
      2026-12-05: a page the model called an application, kept as a general form, and
      an untitled general page after it are one part). A page of another kept type
      starts a part.
    - **The heading of something attached (a schedule, an exhibit) joins a page a model
      placed, never a page a rule placed**: after an audit trail or a form placed by its
      title it starts a part of its own."""
    return joining(here, before, kind, title, said)[0]


def joining(
    here: Placed, before: Placed, kind: str, title: str | None, said: str | None
) -> tuple[bool, str]:
    """`continues`, with the rule that decided it as one of `JoinedCode`'s codes (owner,
    2026-12-04), for the page's evidence."""
    if here.method == RULE:
        if here.form_type == kind and not here.starts:
            return True, "rule_continues"
        return False, "rule_title" if here.starts else "rule_other_type"
    if here.attached and before.method == RULE:
        return False, "attached_after_rule_page"
    if here.title is not None:
        if here.form_type == kind and here.title == title:
            return True, "same_title"
        return False, "own_title"
    if here.form_type != GENERAL_FORM:
        return (True, "same_type") if here.form_type == kind else (False, "other_type")
    # A page with no answer of a model's (it had none that could be used) is taken at
    # the type it was given.
    if (here.said or here.form_type) == said:
        return True, "attached_heading" if here.attached else "no_title_same_type"
    if here.form_type == kind:
        # The types the model said differ, and the types kept are the same (owner,
        # 2026-12-05).
        return True, "attached_heading" if here.attached else "no_title_same_kept_type"
    return False, "other_type"


def page_evidence(number: int, here: Placed, kept: str, joined: str) -> dict[str, Any]:
    """One page's evidence as plain values, made through `PageSplitEvidence`: numbers, true
    or false and codes from fixed lists. **Never the page's title or any word of it.**
    `kept`: the form type of the part the page is in."""
    by_model = here.method == MODEL
    return PageSplitEvidence.model_validate(
        {
            "page": number,
            "placed_by": "no_answer" if here.no_answer else MODEL if by_model else RULE,
            "rule": None if by_model else here.rule,
            "said": here.said if by_model and not here.no_answer else None,
            "kept": kept,
            "kept_why": here.kept_why if by_model and not here.no_answer else None,
            "confidence": None if here.confidence is None else float(here.confidence),
            "title_given": here.title_given if by_model and not here.no_answer else None,
            "title": here.verdict if by_model and not here.no_answer else None,
            "starts_part": joined in STARTS_A_PART,
            "joined": joined,
        }
    ).model_dump()


def parts_of(placed: Mapping[int, Placed], total: int) -> list[Part]:
    """The pages as parts (`continues`): a page that does not go on in the part before it
    begins the next. A page that goes on takes its part's form. Each part carries its
    pages' evidence (`page_evidence`): which rule put each page in it."""
    parts: list[Part] = []
    first = 1
    kind = title = said = None
    joined: dict[int, str] = {}
    for number in range(1, total + 2):
        here = placed.get(number)
        before = placed[number - 1] if number > 1 else None
        if before is None:
            if here is not None:
                kind, title = here.form_type, here.title
                said = here.said or here.form_type
                joined[number] = "first_page"
            continue
        if here is not None and kind is not None:
            goes_on, why = joining(here, before, kind, title, said)
            joined[number] = why
            if goes_on:
                if here.method == MODEL:
                    said = here.said or here.form_type
                continue
        pages = [placed[n] for n in range(first, number)]
        scores = [p.confidence for p in pages if p.method == MODEL and p.confidence is not None]
        form = kind if kind is not None else before.form_type
        parts.append(
            Part(
                id=uuid.uuid4(),
                start_page=first,
                end_page=number - 1,
                form_type=form,
                method=MODEL if any(p.method == MODEL for p in pages) else RULE,
                confidence=min(scores) if scores else None,
                evidence=tuple(
                    page_evidence(n, placed[n], form, joined[n])
                    for n in range(first, number)
                    if n in joined
                ),
            )
        )
        first = number
        if here is not None:
            kind, title = here.form_type, here.title
            said = here.said or here.form_type
    return parts


@dataclass
class Assigned:
    """Every page's place, as the rules and the model gave it. `skipped`: the cost cap had
    no room for a call, so some pages have no place and nothing may be made of the rest."""

    placed: dict[int, Placed]
    by_rule: int
    answers: list[ask.Answer[dict[int, Placed]]]
    review: set[str]
    skipped: bool = False


def assign(
    texts: PageTexts,
    wm: WorkerModel,
    asker: Callable[
        [Sequence[ask.Question[dict[int, Placed]]]], list[ask.Answer[dict[int, Placed]]]
    ],
    *,
    threshold: float,
) -> Assigned:
    """Each page's place: the rules first, then the model for the pages no rule placed. For a
    document's attempt (`split`) and for a draft package's envelope alike: `asker` asks the
    questions and records every call that was billed. Nothing here writes anything."""
    total = len(texts)
    placed = by_rules(texts)
    by_rule = len(placed)
    left = [number for number in range(1, total + 1) if number not in placed]
    # For a model with a higher price for long prompts, a call is also sized in bytes.
    room = ask.text_room(wm, instructions=INSTRUCTIONS, tool=TOOL)
    answers = asker(_questions(texts, left, room)) if left else []
    if any(answer.skipped for answer in answers):
        return Assigned(placed, by_rule, answers, set(), skipped=True)
    review: set[str] = set()
    for answer in answers:
        if answer.value is not None:
            placed.update(answer.value)
    for number in left:
        if number not in placed:
            # No usable answer, twice: a general form, to be looked at.
            placed[number] = Placed(GENERAL_FORM, MODEL, confidence=0.0, no_answer=True)
            review.add(VALIDATION_FAILED)
    if any(
        p.method == MODEL and p.confidence is not None and p.confidence < threshold
        for p in placed.values()
    ):
        review.add(LOW_SPLIT_CONFIDENCE)
    return Assigned(placed, by_rule, answers, review)


def split(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    total = len(texts)
    # Asked for before anything else, so a tenant with no usable model fails here by name,
    # whether or not this document needs a call.
    wm = ask.worker_model(deps)
    source.model = wm

    assigned = assign(
        texts,
        wm,
        lambda questions: ask.ask(deps, doc, source, questions),
        threshold=deps.extract.split_threshold,
    )
    placed, by_rule, answers = assigned.placed, assigned.by_rule, assigned.answers
    review = assigned.review
    if assigned.skipped:
        # The cap has no room for a call, and a document cannot go on half split.
        return finish(
            deps,
            doc,
            step=STEP,
            status="failed",
            outcome=FAILED,
            code=ATTEMPT_COST_CAP,
            level=logging.WARNING,
        )
    parts = parts_of(placed, total)
    detail = {
        "parts": len(parts),
        "pages_by_rule": by_rule,
        "pages_by_model": total - by_rule,
        "pages_made_general": sum(1 for p in placed.values() if p.made_general),
        # Pages a model placed that have a title of their own, as code found it.
        "pages_titled": sum(
            1 for p in placed.values() if p.method == MODEL and p.title is not None
        ),
        "model_calls": sum(answer.calls for answer in answers),
        "model_retries": sum(answer.retries for answer in answers),
        # Why each answer the step refused was refused: a fixed code to a count, and
        # nothing of an answer (owner, 2026-12-05).
        "answers_refused": ask.refused_counts(answers),
        "review": sorted(review),
    }
    with deps.engine.begin() as conn:
        mine = conn.execute(
            sql(
                "SELECT 1 FROM assay.documents WHERE id = :id AND status = 'processing' "
                "AND attempt = :attempt FOR UPDATE"
            ),
            {"id": doc.document_id, "attempt": doc.attempt},
        ).first()
        if mine is None:
            log.warning("superseded while splitting; nothing written", extra=doc.fields)
            return NOT_ELIGIBLE
        conn.execute(
            PART_ROW,
            [
                {
                    "id": part.id,
                    "tenant": doc.tenant_id,
                    "document": doc.document_id,
                    "attempt": doc.attempt,
                    "start": part.start_page,
                    "end": part.end_page,
                    "form": part.form_type,
                    "method": part.method,
                    "confidence": part.confidence,
                    # How each page came to be in the part: numbers and fixed codes, made
                    # through `PageSplitEvidence`. Never a title, never a word of a page.
                    "evidence": json.dumps(list(part.evidence)),
                }
                for part in parts
            ],
        )
        event(conn, doc, STEP, CONTINUE, detail)
    source.parts = tuple(parts)
    # For `embed`, which makes the final status from every step's reasons for review.
    source.review.update(review)
    log.info("split", extra={**doc.fields, **{k: v for k, v in detail.items() if k != "review"}})
    return CONTINUE
