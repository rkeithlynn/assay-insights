"""Measure how a draft package's photographs are read: Textract on made-up pictures of a pay
stub and of an ID's front, then the extract step's own tools on what Textract read (owner,
2026-12-27).

Usage (PowerShell, from the repository root):

    uv run scripts/check_package_reading.py --max-cost 2.00
    uv run scripts/check_package_reading.py --max-cost 2.00 --repeat 10 --show-values
    uv run scripts/check_package_reading.py --max-cost 0.10 --photos-only
    uv run scripts/check_package_reading.py --max-cost 0.50 --only "ID front, darker mark"

What it is for. Contract Analysis and the Envelope summary are to read a draft package: an
application as a PDF, and pictures of a pay stub and of an ID taken with a phone. Before the
worker's path for that is built, this says what reading such pictures gives.

1. **Reading the photographs.** Each made-up picture (`scripts/make_test_files.py`: the pay
   stub, the specimen ID front with SPECIMEN across every line, and the same front with
   the mark printed darker, to tell what a mark across the values costs a reading) is made
   five ways: as
   the test-file command writes it, straight, more crooked, and at two smaller sizes. Each
   goes to Textract's `DetectDocumentText` as its bytes, as the worker's text step sends a
   page. Counted: of the values the picture prints, how many are in what Textract read,
   exactly as printed; and Textract's own confidence.
2. **Extraction on what was read.** The extract step's own request (the pay stub's tool, the
   identity document's, the loan application's; the same instructions, the text as data in
   its own block) on each reading, N times, and the step's own checks on each answer.
   Counted: of the printed values, how many came back right, under a wrong value, or not at
   all; how many returned fields were not found on the page; answers that were not usable.
3. **The name across the package**, in code, with the rule Contract Analysis compares names
   by: the application's applicant, the pay stub's employee and the ID's name must agree,
   and a pay stub in another person's name must not.
4. **The kind, where code can say it**: the split's own title rule on each reading.

- **Made-up pictures and a specimen only.** No tenant content, no real person, no real
  document's layout. **No picture goes to a Claude model**: Textract reads a picture, and a
  model is sent text.
- **Billed calls, with your credentials from this machine** (not the worker task's role, not
  through the VPC's endpoint): one Textract page a reading (16), at the stack's
  `textractPricePerPage`; and 17 x N calls to the stack's `defaultIngestModel`, at the
  catalog's prices. No model ID and no price is in this file. With `--repeat 10`: about 2
  cents of Textract and about 10 cents of model calls. **`--max-cost` is required**: the
  run stops before a call that could take the whole cost over it.
- **Every call is tried once**: a call that is throttled, meets a service error or gets no
  answer ends the run and is said. (A call that got no answer may still have been billed:
  that one call is the most a run can cost beyond what it counted.)
- It writes no file and nothing in AWS. Without `--show-values` it prints names and numbers
  only; with it, what was read and returned (made-up text only).

Exit status 0 if every call was answered; 1 if one was refused or the limit stopped the run.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import boto3

from assay_api import analysis
from assay_schemas.extraction import FORMS, ID_DOCUMENT, LOAN_APPLICATION, PAYSTUB
from assay_workers.worker import extract, model, ocr, split
from assay_workers.worker.pagetext import PageTexts

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STACK = "pilartech/assay-platform/dev"
DEFAULT_PROFILE = "pilar-dev"
REGION = "us-east-1"

# The five ways a picture is taken: what to call it, how far the paper is turned (degrees),
# and its dots an inch. The first is the picture the test-file command writes.
AS_MADE = "as made"
WAYS: tuple[tuple[str, float, int], ...] = (
    (AS_MADE, 3.0, 150),
    ("straight", 0.0, 150),
    ("more crooked", 8.0, 150),
    ("smaller", 3.0, 100),
    ("smallest", 3.0, 75),
)
STUB, FRONT, OTHER_STUB, APPLICATION = "pay stub", "ID front", "pay stub, other name", "application"
# The same ID front with its mark printed darker, to tell what a mark across the values costs
# a reading.
DARK_FRONT = "ID front, darker mark"
# The field of each form that holds the person's name.
NAME_FIELD = {
    LOAN_APPLICATION: "applicant_name",
    PAYSTUB: "employee_name",
    ID_DOCUMENT: "full_name",
}
# A text value the page prints in other letters or with more words than its stored form: it
# is right when the answer holds these words (case ignored).
HOLDS = frozenset({"document_type", "issuing_authority"})


def scripts_module(name: str) -> ModuleType:
    """Another script of this folder, loaded: its made-up pages or its request are its own."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"scripts/{name}.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True)
class Subject:
    """One made-up page of the package: its typed lines, the form its tool reads, each value
    it prints (a field's name, the value in its stored form, and the value as printed), and
    the word printed across it, if one is."""

    label: str
    form_type: str
    lines: tuple[str, ...]
    values: tuple[tuple[str, str, str], ...]
    mark: str | None = None
    # The mark's grey, 0 black to 1 white.
    mark_grey: float = 1.0

    @property
    def name(self) -> str:
        wanted = NAME_FIELD[self.form_type]
        return next(stored for field_name, stored, _ in self.values if field_name == wanted)


def subjects(make: ModuleType) -> dict[str, Subject]:
    """The draft package's pages, from the test-file script's own lines."""
    application, stub, front, other_stub = make.draft_pages()
    person, other = make.DRAFT_APPLICANT, make.DRAFT_OTHER_PERSON

    def stub_values(name: str) -> tuple[tuple[str, str, str], ...]:
        return (
            ("employer_name", "Example Employer, Inc.", "Example Employer, Inc."),
            ("employee_name", name, name),
            ("pay_period_start", "2026-10-01", "2026-10-01"),
            ("pay_period_end", "2026-10-15", "2026-10-15"),
            ("gross_pay", "4000.00", "$4,000.00"),
            ("deductions", "1000.00", "$1,000.00"),
            ("net_pay", "3000.00", "$3,000.00"),
        )

    front_subject = Subject(
        FRONT,
        ID_DOCUMENT,
        tuple(front),
        (
            ("document_type", "Driver License", "DRIVER LICENSE"),
            ("issuing_authority", "State of Example", "STATE OF EXAMPLE"),
            ("full_name", person, person),
            ("document_number", "E000-5555-0053", "E000-5555-0053"),
            ("date_of_birth", "1980-01-01", "1980-01-01"),
            ("issue_date", "2025-02-10", "2025-02-10"),
            ("expiry_date", "2033-02-10", "2033-02-10"),
            ("address", "100 Example Street, Atlanta, GA 30301", "100 Example Street"),
        ),
        mark=make.SPECIMEN_MARK,
        mark_grey=make.SPECIMEN_GREY,
    )
    return {
        APPLICATION: Subject(
            APPLICATION,
            LOAN_APPLICATION,
            tuple(application),
            (
                ("applicant_name", person, person),
                ("applicant_date_of_birth", "1980-01-01", "1980-01-01"),
                ("applicant_phone", "+1 404 555 0100", "+1 404 555 0100"),
                ("loan_number", make.DRAFT_LOAN, make.DRAFT_LOAN),
                ("loan_amount", "250000.00", "$250,000.00"),
                ("loan_term_months", "360", "360 months"),
                ("property_address", "100 Example Street, Atlanta, GA 30301", "100 Example Street"),
            ),
        ),
        STUB: Subject(STUB, PAYSTUB, tuple(stub), stub_values(person)),
        OTHER_STUB: Subject(OTHER_STUB, PAYSTUB, tuple(other_stub), stub_values(other)),
        FRONT: front_subject,
        DARK_FRONT: replace(front_subject, label=DARK_FRONT, mark_grey=make.MARK_GREY),
    }


def _spaced(text: str) -> str:
    return " ".join(text.split())


def printed_read(text: str, subject: Subject) -> list[str]:
    """The fields whose value, exactly as the page prints it, is in what was read (spacing
    apart)."""
    read = _spaced(text)
    return [name for name, _stored, as_printed in subject.values if _spaced(as_printed) in read]


def kind_by_rule(text: str) -> str | None:
    """The form the split's own title rule gives this page, or None if no rule places it."""
    return split.title_of(split.heading_of(text))


def right(name: str, stored: str, given: str) -> bool:
    """Whether a returned value is the page's: its stored form (case and spacing ignored),
    or for a text the page prints with more words, a value that holds those words."""
    want, got = _spaced(stored).casefold(), _spaced(given).casefold()
    return want in got if name in HOLDS else want == got


@dataclass
class Tally:
    """What N answers made of one page's printed values."""

    answers: int = 0
    not_usable: int = 0
    right: Counter[str] = field(default_factory=Counter)
    other_value: Counter[str] = field(default_factory=Counter)
    left_out: Counter[str] = field(default_factory=Counter)
    fields: int = 0
    not_grounded: int = 0
    as_written: int = 0
    # The person's name in each usable answer, in the answers' order; None where an answer
    # gave none or was not usable.
    names: list[str | None] = field(default_factory=list)


def tallied(subject: Subject, answers: Sequence[Sequence[Any] | None]) -> Tally:
    """The answers of one page, judged. An answer is the step's own checked fields (each
    with `name`, `value`, `grounded`, `as_written`), or None if it was not usable."""
    tally = Tally(answers=len(answers))
    wanted = NAME_FIELD[subject.form_type]
    for found in answers:
        if found is None:
            tally.not_usable += 1
            tally.names.append(None)
            for name, _stored, _printed in subject.values:
                tally.left_out[name] += 1
            continue
        tally.fields += len(found)
        tally.not_grounded += sum(1 for f in found if not f.grounded)
        tally.as_written += sum(1 for f in found if f.as_written)
        tally.names.append(next((f.value for f in found if f.name == wanted), None))
        for name, stored, _printed in subject.values:
            given = [f.value for f in found if f.name == name]
            if not given:
                tally.left_out[name] += 1
            elif any(right(name, stored, value) for value in given):
                tally.right[name] += 1
            else:
                tally.other_value[name] += 1
    return tally


def names_across(*names: Sequence[str | None]) -> tuple[int, int, int]:
    """Answer by answer, the names of several pages compared in pairs with Contract
    Analysis's own rule: how many sets agree throughout, how many do not, and how many
    lacked a name."""
    agree = differ = lacking = 0
    for row in zip(*names, strict=True):
        if any(name is None for name in row):
            lacking += 1
        elif all(
            analysis.names_agree(str(one), str(other))
            for index, one in enumerate(row)
            for other in row[index + 1 :]
        ):
            agree += 1
        else:
            differ += 1
    return agree, differ, lacking


@dataclass
class Cost:
    """What the run has cost: Textract pages at the stack's price a page, and the model's
    tokens at the catalog's prices (US dollars a million). It stops before a call that could
    take the whole over the limit."""

    limit: Decimal
    page_price: Decimal
    price_in: Decimal
    price_out: Decimal
    pages: int = 0
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    dearest: Decimal = Decimal(0)

    def _tokens(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (tokens_in * self.price_in + tokens_out * self.price_out) / 1_000_000

    @property
    def textract(self) -> Decimal:
        return self.pages * self.page_price

    @property
    def model(self) -> Decimal:
        return self._tokens(self.tokens_in, self.tokens_out)

    @property
    def total(self) -> Decimal:
        return self.textract + self.model

    def room_for_page(self) -> bool:
        return self.total + self.page_price <= self.limit

    def room_for_call(self, request_bytes: int, max_tokens: int) -> bool:
        """Twice the dearest call so far, or for the first call its whole text a token a
        byte and its whole output cap."""
        worst = self.dearest * 2 or self._tokens(request_bytes, max_tokens)
        return self.total + worst <= self.limit

    def add_call(self, tokens_in: int, tokens_out: int) -> None:
        self.calls += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.dearest = max(self.dearest, self._tokens(tokens_in, tokens_out))


class Stopped(Exception):
    """The run ends here: the limit has no room for the next call, or a call was refused."""


@dataclass(frozen=True)
class Reading:
    """One picture as Textract read it."""

    subject: Subject
    way: str
    text: str
    words: int
    confidence: float | None
    lowest: float | None
    picture_bytes: int


def read_photos(
    make: ModuleType,
    package: Mapping[str, Subject],
    read: Callable[[bytes], ocr.OcrPage],
    cost: Cost,
    say: Callable[[str], None] = print,
    only: str | None = None,
) -> list[Reading]:
    """Each picture, each way, through Textract. The other person's pay stub is taken one
    way only. `only`: that picture alone."""
    readings: list[Reading] = []
    for label in (STUB, FRONT, DARK_FRONT, OTHER_STUB):
        if only not in (None, label):
            continue
        subject = package[label]
        for way, degrees, dpi in WAYS if label != OTHER_STUB else WAYS[:1]:
            if not cost.room_for_page():
                raise Stopped(f"the next Textract page could take the cost over ${cost.limit}")
            picture = make.photo(
                list(subject.lines),
                f"reading:{label}",
                mark=subject.mark,
                mark_grey=subject.mark_grey,
                degrees=degrees,
                dpi=dpi,
            )
            try:
                page = read(picture)
            except ocr.PageRefused as refused:
                raise Stopped(f"Textract would not take {label}, {way}: {refused.code}") from None
            except ocr.OcrFailed as failure:
                raise Stopped(f"Textract refused {label}, {way}: {failure.error_type}") from None
            cost.pages += 1
            confidences = [word[5] for word in page.words]
            reading = Reading(
                subject,
                way,
                page.text,
                len(page.words),
                page.confidence,
                min(confidences) if confidences else None,
                len(picture),
            )
            readings.append(reading)
            found = printed_read(page.text, subject)
            missing = [name for name, _s, _p in subject.values if name not in found]
            say(
                f"  {label}, {way} ({degrees:g} degrees, {dpi} dots an inch, "
                f"{len(picture):,} bytes): {len(found)} of {len(subject.values)} printed "
                f"values read as printed; {reading.words} words, mean confidence "
                f"{_share(reading.confidence)}, lowest {_share(reading.lowest)}; "
                f"kind by rule: {kind_by_rule(page.text) or 'none'}"
                + (f"; not read as printed: {', '.join(missing)}" if missing else "")
            )
    return readings


def _share(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def ask_page(
    tools: ModuleType,
    bedrock: Any,
    profile_id: str,
    subject: Subject,
    text: str,
    source: str,
    repeat: int,
    cost: Cost,
    work: Path,
) -> list[list[Any] | None]:
    """The extract step's own request for one page's text, `repeat` times, each answer put
    through the step's own checks. None for an answer that was not usable."""
    spec = FORMS[subject.form_type]
    texts = PageTexts.from_pages([{"page": 1, "source": source, "text": text}], work)
    try:
        case = tools.form_case(texts, 1, tools.FormPage(subject.label, subject.form_type, text))
        size = len((tools.ask.DATA_RULES + case.instructions + case.block).encode())
        answers: list[list[Any] | None] = []
        for _ in range(repeat):
            if not cost.room_for_call(size, case.max_tokens):
                raise Stopped(f"the next model call could take the cost over ${cost.limit}")
            try:
                reply = bedrock.converse(
                    profile_id=profile_id,
                    system=tools.ask.DATA_RULES + case.instructions,
                    text=case.block,
                    tool=case.tool,
                    max_tokens=case.max_tokens,
                    strict=tools.strict_tools(),
                )
            except model.ModelFailed as failure:
                raise Stopped(f"the model refused a call: {failure.error_type}") from None
            cost.add_call(reply.input_tokens, reply.output_tokens)
            given = reply.single_call
            if given is None:
                answers.append(None)
                continue
            try:
                raw = extract._check(spec, (1,), given).fields
            except ValueError:
                answers.append(None)
                continue
            found = (extract._found(spec, texts, value, tools.DATE_ORDER) for value in raw)
            answers.append([f for f in found if f is not None])
        return answers
    finally:
        texts.close()


def say_tally(label: str, subject: Subject, tally: Tally, say: Callable[[str], None]) -> None:
    printed = len(subject.values) * tally.answers
    say(
        f"  {label}: {tally.answers - tally.not_usable} of {tally.answers} answers usable; "
        f"printed values right {sum(tally.right.values())} of {printed}, another value "
        f"{sum(tally.other_value.values())}, left out {sum(tally.left_out.values())}; "
        f"{tally.fields} fields returned, {tally.not_grounded} not found on the page, "
        f"{tally.as_written} kept as written"
    )
    for name, _stored, _printed in subject.values:
        if tally.other_value[name] or tally.left_out[name]:
            say(
                f"      {name}: right {tally.right[name]}, another value "
                f"{tally.other_value[name]}, left out {tally.left_out[name]}"
            )


def extract_all(
    tools: ModuleType,
    bedrock: Any,
    profile_id: str,
    package: Mapping[str, Subject],
    readings: Sequence[Reading],
    repeat: int,
    cost: Cost,
    work: Path,
    say: Callable[[str], None] = print,
    show: bool = False,
    only: str | None = None,
) -> dict[tuple[str, str], Tally]:
    """Every reading, and the application's own text, through the extract step's request.
    `only`: the readings alone, without the application."""
    tallies: dict[tuple[str, str], Tally] = {}
    application = package[APPLICATION]
    pages: list[tuple[Subject, str, str, str]] = []
    if only is None:
        pages.append((application, "text layer", "\n".join(application.lines), "native"))
    pages += [(reading.subject, reading.way, reading.text, "ocr") for reading in readings]
    for number, (subject, way, text, source) in enumerate(pages):
        answers = ask_page(
            tools, bedrock, profile_id, subject, text, source, repeat, cost,
            work / f"page-{number}.jsonl",
        )  # fmt: skip
        tally = tallied(subject, answers)
        tallies[(subject.label, way)] = tally
        say_tally(f"{subject.label}, {way}", subject, tally, say)
        if show:
            for found in answers:
                say("      " + ("(not usable)" if found is None else _shown(found)))
    return tallies


def _shown(found: Sequence[Any]) -> str:
    return "; ".join(
        f"{f.name}={f.value}" + ("" if f.grounded else " [not found on the page]") for f in found
    )


def say_names(tallies: Mapping[tuple[str, str], Tally], say: Callable[[str], None] = print) -> None:
    """The name across the package, for the pictures as the command writes them."""
    application = tallies[(APPLICATION, "text layer")].names
    stub = tallies[(STUB, AS_MADE)].names
    front = tallies[(FRONT, AS_MADE)].names
    other = tallies[(OTHER_STUB, AS_MADE)].names
    agree, differ, lacking = names_across(application, stub, front)
    say(
        f"  application, pay stub and ID front: the three names agree in {agree} of "
        f"{len(application)} sets of answers, differ in {differ}, a name missing in {lacking}"
    )
    agree, differ, lacking = names_across(application, other)
    say(
        f"  application and the pay stub in another name: the names differ in {differ} of "
        f"{len(application)}, agree in {agree}, a name missing in {lacking}"
    )


def one_try_ocr(session: Any) -> ocr.TextractOcr:
    """Textract as this script asks it: every page tried once."""
    client: Any = session.client(ocr.SERVICE, config=ocr.CLIENT_CONFIG)
    return ocr.TextractOcr(client, retry_seconds=0.0)


def measure(
    make: ModuleType,
    tools: ModuleType,
    read: Callable[[bytes], ocr.OcrPage],
    bedrock: Any,
    profile_id: str,
    cost: Cost,
    *,
    repeat: int,
    photos_only: bool = False,
    show: bool = False,
    only: str | None = None,
    say: Callable[[str], None] = print,
) -> bool:
    """The whole measurement. False if it was stopped. `only`: one picture's readings and
    their extraction, and no comparison of names."""
    package = subjects(make)
    finished = True
    try:
        say("1. Reading the photographs (Textract, one page a picture):")
        readings = read_photos(make, package, read, cost, say, only)
        if show:
            for reading in readings:
                say(f"  --- {reading.subject.label}, {reading.way} ---")
                say("  " + reading.text.replace("\n", "\n  "))
        if not photos_only:
            say(f"2. Extraction on what was read ({repeat} answers a page):")
            with tempfile.TemporaryDirectory() as work:
                tallies = extract_all(
                    tools, bedrock, profile_id, package, readings, repeat, cost, Path(work),
                    say, show, only,
                )  # fmt: skip
            if only is None:
                say("3. The name across the package, compared in code:")
                say_names(tallies, say)
    except Stopped as stopped:
        say(f"  STOPPED: {stopped}.")
        finished = False
    say(
        f"Cost: {cost.pages} Textract pages, ${cost.textract:.4f}; {cost.calls} model calls, "
        f"{cost.tokens_in:,} tokens in and {cost.tokens_out:,} out, ${cost.model:.4f}; "
        f"${cost.total:.4f} in all, of ${cost.limit}."
    )
    return finished


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--max-cost", type=Decimal, required=True)
    parser.add_argument("--photos-only", action="store_true")
    parser.add_argument("--show-values", action="store_true")
    parser.add_argument(
        "--only",
        choices=(STUB, FRONT, DARK_FRONT, OTHER_STUB),
        help="one picture alone: its readings and their extraction, with no comparison of names",
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat is at least 1")
    make = scripts_module("make_test_files")
    tools = scripts_module("check_extraction_tools")
    profile_id = tools.stack_config("defaultIngestModel", args.stack)
    tools.__dict__["DATE_ORDER"] = (
        tools.stack_config("defaultDateOrder", args.stack, required=False) or None
    )
    tools.__dict__["STRICT_TOOLS"] = tools.model_strict(args.stack, profile_id)
    price_in, price_out = tools.model_prices(args.stack, profile_id)
    page_price = Decimal(tools.stack_config("textractPricePerPage", args.stack))
    cost = Cost(args.max_cost, page_price, price_in, price_out)
    session = boto3.Session(profile_name=args.profile, region_name=REGION)
    print(f"The stack's default ingest model, through its profile: {profile_id}")
    print("Made-up pictures and a specimen only. A picture goes to Textract and to no model.")
    finished = measure(
        make,
        tools,
        one_try_ocr(session).read,
        tools.one_try(session),
        profile_id,
        cost,
        repeat=args.repeat,
        photos_only=args.photos_only,
        show=args.show_values,
        only=args.only,
    )
    return 0 if finished else 1


if __name__ == "__main__":
    sys.exit(main())
