"""Ask the default ingest model once with each of the pipeline's six tools, on synthetic text
(build step 6, second half, stage 3b).

Usage (PowerShell, from the repository root):

    uv run scripts/check_extraction_tools.py
    uv run scripts/check_extraction_tools.py --repeat 10
    uv run scripts/check_extraction_tools.py --repeat 10 --show-values
    uv run scripts/check_extraction_tools.py --only record_signing --repeat 10
    uv run scripts/check_extraction_tools.py --general-forms --repeat 10
    uv run scripts/check_extraction_tools.py --audit-trails --repeat 10 --max-cost 0.25

What it is for. Bedrock checks a `strict` tool's schema only when a request arrives, so a
schema it would refuse is otherwise found by the first document after a deploy. This sends
each tool once, in exactly the request the worker's steps build (`assay_workers.worker`: one
tool, marked `strict` if the model's `aiModels` entry says `strictTools: true` and not if it
says `false`, tool choice `auto`, the text as data in its own block), and runs the step's own
checks on the answer: one call of the tool, valid against the same class, and for a form's
fields the grounding check.

- **No tenant content.** The text is the synthetic package of `scripts/make_test_files.py`
  and two made-up pages in this file.
- **The cheapest ingest model**: the stack's `defaultIngestModel`, read from stack config.
  No model ID is in this file. Six small calls, a few cents at most.
- **Your credentials, from this machine**, like `scripts/seed.py`'s test calls: not the
  worker task's role and not through the VPC's endpoint. The isolation run's probe is what
  shows the task's own path.
- It reads and writes nothing in AWS but those six Converse calls, and writes no file.

**`--repeat N` measures how much the answers differ from one call to the next** (owner,
2026-11-29): each tool is sent N times with the same text, and for every value an answer can
hold (a form's field, a signer's name, an event's time, a page's form) it says in how many
of the N answers it was not the most common one. The request sets no sampling parameters, so
answers to the same text can differ. 6 x N billed calls: about 20 cents for `--repeat 10` on
the cheapest model. `--show-values` prints the different answers themselves (synthetic text
only). Run it before and after a change to an instruction or a schema, and before a model is
added to the catalog.

**`--only NAME`** sends that tool alone, or with `--general-forms` that page alone
(`letter`): N calls with `--repeat N`.

Dates written in numbers alone are read in the stack's `defaultDateOrder`, as the worker
reads them.

**`--general-forms` measures what is left out** (owner, 2026-11-30: most documents will be
general forms). In place of the six tools it sends the general form's tool on three general
forms of different shapes (a storage agreement, a letter, an invoice), and for every value
that is on the page says in how many of the N answers it was missing. 3 x N billed calls.

**`--audit-trails` measures how often an audit trail's answer has its signers and no event
at all** (owner, 2026-12-02, after file 33 in dev). In place of the six tools it sends the
audit-trail tool on made-up certificates of completion (one, two and three signers, and two
signers with their events listed) and counts, for each page, the answers that have every
signer with an event, the answers that have their signers and an empty list of events (the
case the signers step asks once more), and the rest. 4 x N billed calls, about a third of a
cent each on the cheapest model. **`--max-cost` is required**, as for `--wording`: the
measurement stops before a call that could take the cost over it. `--only LABEL` sends one
page alone. Names and numbers only: no value of an answer is printed.

**Every call is tried once** (owner, 2026-12-04), in every mode: once at the SDK, and with
no retry of the script's own. A call that is throttled, meets a service error or gets no
answer ends the run as a refused call, so a cost limit means what it says. (A call that
got no answer may still have been billed: that one call is the most a run can cost beyond
what it counted.)

Exit status 0 if every tool was accepted and answered with one valid call; 1 otherwise. With
`--repeat`: 0 if every call was accepted by Bedrock, whatever the answers were.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import re
import shutil

# Runs the Pulumi CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Annotated, Any

import boto3
from pydantic import Field, ValidationError

from assay_schemas.extraction import (
    CODE,
    DATE,
    FORMS,
    MAX_PAGES_PER_CALL,
    TEXT,
    Confidence,
    FormType,
    PageAssignments,
    PageNo,
    Strict,
    strict_schema,
)
from assay_workers.worker import ask, extract, grounding, model, normal, signers, split
from assay_workers.worker.context import Part
from assay_workers.worker.pagetext import PageTexts

ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = ROOT / "infra"
DEFAULT_STACK = "pilartech/assay-platform/dev"
DEFAULT_PROFILE = "pilar-dev"
REGION = "us-east-1"
# How long this script tries a call again after a throttle, a service error or no answer:
# not at all (owner, 2026-12-04). The worker's steps try for five minutes.
RETRY_SECONDS = 0.0

IDENTITY_PAGE = [
    "SYNTHETIC TEST DOCUMENT - not a real application. Assay Insights build checks.",
    "DRIVER LICENSE - SYNTHETIC SPECIMEN",
    "State of Example",
    "Name: Dana Testperson",
    "License number: D000-1111-2222",
    "Date of birth: 1980-01-01",
    "Issued: 2024-03-15   Expires: 2032-03-15",
    "Address: 100 Example Street, Atlanta, GA 30301",
]
GENERAL_PAGE = [
    "SYNTHETIC TEST DOCUMENT - not a real application. Assay Insights build checks.",
    "VEHICLE STORAGE AGREEMENT - Package 015",
    "Owner: Ira Testperson",
    "Storage provider: Example Storage Yard, LLC",
    "Agreement date: 2026-09-01   Storage ends: 2027-08-31",
    "Monthly fee: $125.00",
    "Agreement number: VSA-2026-000415",
]


def stack_config(key: str, stack: str, *, required: bool = True) -> str:
    """A stack config value. One that is not set: an error, or "" if it need not be."""
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, "config", "get", key, "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=required,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() if out.returncode == 0 else ""


def stack_object(key: str, stack: str) -> Any:
    """A stack config value that is an object or a list."""
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, "config", "get", key, "--json", "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)["objectValue"]


# The stack's `defaultDateOrder`, as the worker reads a date written in numbers alone. Set
# by `main`; None: the stack has none, and such a date is kept as the page writes it.
DATE_ORDER: str | None = None
# Whether a request to the model marks its tool `strict`: the model's own setting, from its
# `aiModels` entry (`strictTools`; owner, 2026-12-04). Set by `main`. There is no default:
# a call made before it is set does not go out.
STRICT_TOOLS: bool | None = None


def strict_tools() -> bool:
    """The model's own setting, for a request."""
    if STRICT_TOOLS is None:
        raise ValueError("the model's strictTools was not read from stack config")
    return STRICT_TOOLS


def model_strict(stack: str, profile_id: str) -> bool:
    """`strictTools` of one profile's `aiModels` entry: true or false, said outright."""
    for entry in stack_object("aiModels", stack):
        if entry["profileId"] == profile_id:
            value = entry.get("strictTools")
            if isinstance(value, bool):
                return value
            break
    raise ValueError(
        "the stack's catalog does not say whether a request to its default ingest model "
        "marks its tool strict (aiModels strictTools: true or false)"
    )


def made_up_files() -> Any:
    """`scripts/make_test_files.py`, loaded: the made-up pages are its own."""
    spec = importlib.util.spec_from_file_location(
        "make_test_files", ROOT / "scripts" / "make_test_files.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/make_test_files.py cannot be loaded")
    make = importlib.util.module_from_spec(spec)
    sys.modules["make_test_files"] = make
    spec.loader.exec_module(make)
    return make


def synthetic_pages() -> list[str]:
    """Five pages: the synthetic loan package's three, an identity document, a general form."""
    make = made_up_files()
    package: list[list[str]] = make.package("Package C", "Jane Testperson", "TEST-C")
    return ["\n".join(lines) for lines in [*package, IDENTITY_PAGE, GENERAL_PAGE]]


@dataclass(frozen=True)
class Case:
    """One tool as its step sends it, and what is made of an answer."""

    tool: model.Tool
    instructions: str
    block: str
    max_tokens: int
    # The step's own check of an answer, as one line with no value in it.
    check: Callable[[Mapping[str, Any]], str]
    # The same answer as facts to compare between calls: a name, and what was read for it.
    facts: Callable[[Mapping[str, Any]], dict[str, str]]
    # For `--general-forms`: what to call the page, every value that is on it (a field's
    # name and the value in its stored form), and an answer's values by name.
    label: str = ""
    on_page: tuple[tuple[str, str], ...] = ()
    values: Callable[[Mapping[str, Any]], dict[str, list[str]]] | None = None


# In place of every fact of a call that gave no usable answer.
NO_ANSWER = "(no usable answer)"
NOT_GIVEN = "(not given)"
MAX_REPEAT = 50


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="send each tool this many times and report how the answers differ",
    )
    parser.add_argument("--only", help="send this tool alone (its name, as printed)")
    parser.add_argument(
        "--general-forms",
        action="store_true",
        help="send the general form's tool on three general forms and report what is left out",
    )
    parser.add_argument(
        "--show-values",
        action="store_true",
        help="with --repeat: print the different answers (synthetic text only)",
    )
    parser.add_argument(
        "--wording",
        type=Path,
        help="a JSON file with a second wording of the forms' instructions: send the made-up "
        "pages under the worker's wording and under it, and print the counts side by side",
    )
    parser.add_argument(
        "--set",
        dest="sets",
        action="append",
        choices=sorted(PAGE_SETS),
        help="with --wording: this set of pages (may be given more than once; default: all)",
    )
    parser.add_argument(
        "--against",
        type=Path,
        help="with --wording: a JSON file with the wording to measure it against, in place of "
        "the worker's own",
    )
    parser.add_argument(
        "--page",
        dest="pages",
        action="append",
        help="with --wording: this page alone, by its label (may be given more than once; "
        "the pages are numbered in the order given)",
    )
    parser.add_argument(
        "--max-cost",
        type=Decimal,
        help="with --wording or --audit-trails: stop before a call that could take the cost "
        "over this, in US dollars",
    )
    parser.add_argument(
        "--audit-trails",
        action="store_true",
        help="send the audit-trail tool on made-up certificates and count the answers that "
        "have their signers and no event at all (needs --max-cost)",
    )
    parser.add_argument(
        "--split",
        action="store_true",
        help="send the page-assignment tool on made-up pages under the instructions as they "
        "were and under the worker's, with a title as evidence, and count wrong types, true "
        "types lost and printed values left out (needs --max-cost)",
    )
    args = parser.parse_args()
    if args.split and args.max_cost is None:
        parser.error("--split needs --max-cost: every call is billed")
    if not 1 <= args.repeat <= MAX_REPEAT:
        parser.error(f"--repeat takes 1 to {MAX_REPEAT}")
    if args.wording is not None and args.max_cost is None:
        parser.error("--wording needs --max-cost: every call is billed")
    if args.audit_trails and args.max_cost is None:
        parser.error("--audit-trails needs --max-cost: every call is billed")

    profile_id = stack_config("defaultIngestModel", args.stack)
    global DATE_ORDER, STRICT_TOOLS  # each one setting, read once
    DATE_ORDER = stack_config("defaultDateOrder", args.stack, required=False) or None
    STRICT_TOOLS = model_strict(args.stack, profile_id)
    session = boto3.Session(profile_name=args.profile, region_name=REGION)
    bedrock = one_try(session)
    print(f"The stack's default ingest model, through its profile: {profile_id}")
    print(f"Its tool is {'marked strict' if STRICT_TOOLS else 'not marked strict'} (strictTools).")

    if args.wording is not None:
        return side_by_side(bedrock, profile_id, args)
    if args.split:
        price_in, price_out = model_prices(args.stack, profile_id)
        spend = Spend(price_in, price_out, args.max_cost)
        good = measure_split(
            bedrock,
            profile_id,
            split_pages() + split_probe_pages(),
            args.repeat,
            spend,
            show=args.show_values,
            gates=SPLIT_GATES,
        )
        return 0 if good else 1
    if args.audit_trails:
        price_in, price_out = model_prices(args.stack, profile_id)
        chosen_trails = [
            page for page in trail_pages() if args.only is None or page.label == args.only
        ]
        if not chosen_trails:
            parser.error(f"nothing named {args.only}")
        spend = Spend(price_in, price_out, args.max_cost)
        return 0 if measure_trails(bedrock, profile_id, chosen_trails, args.repeat, spend) else 1

    pages = [text for _label, text, _on_page in general_pages()]
    if not args.general_forms:
        pages = synthetic_pages()
    with tempfile.TemporaryDirectory() as work:
        texts = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": text} for n, text in enumerate(pages, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            chosen = general_cases(texts) if args.general_forms else cases(texts)
            if args.only is not None:
                chosen = [case for case in chosen if args.only in (case.tool.name, case.label)]
                if not chosen:
                    parser.error(f"nothing named {args.only}")
            if args.repeat > 1 or args.general_forms:
                good = measure(bedrock, profile_id, chosen, args.repeat, args.show_values)
            else:
                good = run(bedrock, profile_id, chosen)
            return 0 if good else 1
        finally:
            texts.close()


def one_try(session: Any) -> model.BedrockModel:
    """The model as this script asks it: every call tried once (owner, 2026-12-04).

    The client is the worker's own, which makes one try at the SDK; and a call that is
    throttled, meets a service error or gets no answer is not sent again here, where a
    worker's step would try for five minutes. It ends the run and is said. So no call is
    made that a cost limit did not count."""
    client: Any = session.client(model.CLIENT, config=model.CLIENT_CONFIG)
    return model.BedrockModel(client, retry_seconds=RETRY_SECONDS)


def side_by_side(bedrock: model.BedrockModel, profile_id: str, args: argparse.Namespace) -> int:
    """`--wording`: the chosen sets of made-up pages under the worker's wording and the
    file's, within the cost the caller allows."""
    proposed = wording_from(args.wording)
    first = None if args.against is None else wording_from(args.against, AGAINST)
    price_in, price_out = model_prices(args.stack, profile_id)
    spend = Spend(price_in, price_out, args.max_cost)
    chosen = [page for name in args.sets or sorted(PAGE_SETS) for page in PAGE_SETS[name]()]
    if args.only is not None:
        chosen = [page for page in chosen if page.label == args.only]
    if args.pages:
        chosen = pages_named(chosen, args.pages)
    if not chosen:
        sys.exit(f"nothing named {args.only}")
    with tempfile.TemporaryDirectory() as work:
        texts = PageTexts.from_pages(
            [
                {"page": n, "source": "native", "text": page.text}
                for n, page in enumerate(chosen, 1)
            ],
            Path(work) / "pages.jsonl",
        )
        try:
            numbered = list(enumerate(chosen, 1))
            good = compare(
                bedrock, profile_id, texts, numbered, (first, proposed), args.repeat,
                args.show_values, spend,
            )  # fmt: skip
        finally:
            texts.close()
    return 0 if good else 1


def pages_named(pages: Sequence[FormPage], labels: Sequence[str]) -> list[FormPage]:
    """The pages with these labels, in the order the labels are given: the first is page 1.
    A label no page has, or one given twice, stops the script."""
    by_label = {page.label: page for page in pages}
    unknown = [label for label in labels if label not in by_label]
    if unknown or len(set(labels)) != len(labels):
        sys.exit(f"--page takes each of these once: {', '.join(sorted(by_label))}")
    return [by_label[label] for label in labels]


def cases(texts: PageTexts) -> list[Case]:
    """The six tools, each with the text and the request its step sends."""

    def found(form_type: str, page: int, given: Mapping[str, Any]) -> list[extract.Found]:
        spec = FORMS[form_type]
        raw = extract._check(spec, (page,), given).fields
        made = (extract._found(spec, texts, value, DATE_ORDER) for value in raw)
        return [f for f in made if f]

    def fields(form_type: str, page: int) -> Callable[[Mapping[str, Any]], str]:
        def check(given: Mapping[str, Any]) -> str:
            values = found(form_type, page, given)
            grounded = sum(1 for f in values if f.grounded)
            return f"{len(values)} fields, {grounded} grounded"

        return check

    def field_facts(form_type: str, page: int) -> Callable[[Mapping[str, Any]], dict[str, str]]:
        def facts(given: Mapping[str, Any]) -> dict[str, str]:
            said: dict[str, list[str]] = {}
            for f in found(form_type, page, given):
                said.setdefault(f.name, []).append(
                    f.value + ("" if f.grounded else " [not found on the page]")
                )
            # A name a form may give more than once: every value, in one order.
            return {name: " | ".join(sorted(values)) for name, values in said.items()}

        return facts

    shown_pages = {n: texts.page(n).text[: split.MODEL_PAGE_CHARS] for n in range(1, 6)}

    def assigned(given: Mapping[str, Any]) -> str:
        placed = split._check(shown_pages, given)
        return ", ".join(f"{n}: {placed[n].form_type}" for n in sorted(placed))

    def assigned_facts(given: Mapping[str, Any]) -> dict[str, str]:
        placed = split._check(shown_pages, given)
        return {f"page {n}": placed[n].form_type for n in sorted(placed)}

    def typed_trail(given: Mapping[str, Any]) -> signers.Typed:
        return signers.typed(
            Part(
                id=uuid.uuid4(),
                start_page=3,
                end_page=3,
                form_type="audit_trail",
                method="rule",
                confidence=None,
            ),
            signers._check(given),
        )

    def trail(given: Mapping[str, Any]) -> str:
        typed = typed_trail(given)
        return (
            f"{len(typed.signers)} signers, {len(typed.events)} events, "
            f"{typed.dropped} values left out"
        )

    def trail_facts(given: Mapping[str, Any]) -> dict[str, str]:
        typed = typed_trail(given)
        facts = {
            "envelope_id": typed.envelope_id or NOT_GIVEN,
            "signers": str(len(typed.signers)),
            "events": str(len(typed.events)),
            "values left out": str(typed.dropped),
        }
        for number, signer in enumerate(typed.signers, 1):
            for key in ("name", "email", "signed_at"):
                facts[f"signer {number} {key}"] = _said(signer[key])
        for number, entry in enumerate(typed.events, 1):
            about = next(
                (i for i, s in enumerate(typed.signers, 1) if s["id"] == entry["signer"]), None
            )
            facts[f"event {number} signer"] = _said(about)
            for key, name in (("occurred_at", "occurred_at"), ("ip", "ip_address")):
                facts[f"event {number} {name}"] = _said(entry[key])
            facts[f"event {number} auth_method"] = _said(entry["auth"])
            # The wording of an event is the model's own: it is compared as written.
            facts[f"event {number} wording"] = _said(entry["event"])
        return facts

    everything = [(n, texts.page(n).text[: split.MODEL_PAGE_CHARS]) for n in range(1, 6)]
    found_cases = [
        Case(
            split.TOOL,
            split.INSTRUCTIONS,
            ask.frame(everything),
            split.MAX_OUTPUT_TOKENS,
            assigned,
            assigned_facts,
        ),
        Case(
            signers.TOOL,
            signers.INSTRUCTIONS,
            ask.frame([(3, texts.page(3).text)]),
            signers.MAX_OUTPUT_TOKENS,
            trail,
            trail_facts,
        ),
    ]
    for form_type, page in (
        ("loan_application", 1),
        ("paystub", 2),
        ("id_document", 4),
        ("general_form", 5),
    ):
        found_cases.append(
            Case(
                extract.TOOLS[form_type],
                extract.instructions(FORMS[form_type]),
                ask.frame([(page, texts.page(page).text)]),
                extract.MAX_OUTPUT_TOKENS,
                fields(form_type, page),
                field_facts(form_type, page),
            )
        )
    return found_cases


# What is on each general form's page: a field's name, and the value in its stored form.
# The letter's 03/04/2026 reads either way: its stored form depends on the stack's default
# date order (`_same` compares it as the worker would store it).
STORAGE_ON_PAGE = (
    ("party", "Ira Testperson"),
    ("party", "Example Storage Yard, LLC"),
    ("date", "2026-09-01"),
    ("date", "2027-08-31"),
    ("amount", "125.00"),
    ("reference_number", "VSA-2026-000415"),
)
LETTER_ON_PAGE = (
    ("party", "Example Employer, Inc."),
    ("party", "Jane Testperson"),
    ("party", "Pat Example"),
    ("date", "2026-11-03"),
    ("date", "2021-03-01"),
    ("date", "03/04/2026"),
    ("amount", "96000"),
    ("reference_number", "HR-2026-0042"),
)
INVOICE_ON_PAGE = (
    ("party", "Example Appraisal Services, LLC"),
    ("party", "Ira Testperson"),
    ("date", "2026-10-20"),
    ("date", "2026-11-19"),
    ("amount", "550.00"),
    ("amount", "75.00"),
    ("amount", "625.00"),
    ("reference_number", "INV-2026-00317"),
)


def general_pages() -> list[tuple[str, str, tuple[tuple[str, str], ...]]]:
    """Three general forms of different shapes: what to call each, its text, what is on it."""
    spec = importlib.util.spec_from_file_location(
        "make_test_files", ROOT / "scripts" / "make_test_files.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/make_test_files.py cannot be loaded")
    make = importlib.util.module_from_spec(spec)
    sys.modules["make_test_files"] = make
    spec.loader.exec_module(make)
    return [
        ("storage agreement", "\n".join(GENERAL_PAGE), STORAGE_ON_PAGE),
        ("letter", "\n".join(make.letter_page()), LETTER_ON_PAGE),
        ("invoice", "\n".join(make.invoice_page()), INVOICE_ON_PAGE),
    ]


def _same(name: str, given: str, on_page: str) -> bool:
    """Whether an answer's value is the value on the page. Dates and amounts are compared in
    their stored form; a party by its name being in the answer, or the answer in the name."""
    if name == "party":
        mine, theirs = grounding.normalise(given), grounding.normalise(on_page)
        return bool(mine) and (mine in theirs or theirs in mine)
    if name == "reference_number":
        return grounding.confirms("code", on_page, given)
    if name == "date":
        return given == normal.stored("date", on_page, on_page, DATE_ORDER).value
    return given == on_page


def general_cases(texts: PageTexts) -> list[Case]:
    """The general form's tool on each of the three general pages."""
    spec = FORMS["general_form"]
    made: list[Case] = []
    for page, (label, _text, on_page) in enumerate(general_pages(), 1):

        def values(given: Mapping[str, Any], page: int = page) -> dict[str, list[str]]:
            raw = extract._check(spec, (page,), given).fields
            said: dict[str, list[str]] = {}
            for f in (extract._found(spec, texts, value, DATE_ORDER) for value in raw):
                if f is not None:
                    flags = ("" if f.grounded else " [not found on the page]") + (
                        f" [{f.as_written}]" if f.as_written else ""
                    )
                    said.setdefault(f.name, []).append(f.value + flags)
            return said

        def facts(
            given: Mapping[str, Any],
            values: Callable[[Mapping[str, Any]], dict[str, list[str]]] = values,
        ) -> dict[str, str]:
            return {name: " | ".join(sorted(found)) for name, found in values(given).items()}

        def check(
            given: Mapping[str, Any],
            values: Callable[[Mapping[str, Any]], dict[str, list[str]]] = values,
        ) -> str:
            return f"{sum(len(found) for found in values(given).values())} fields"

        made.append(
            Case(
                extract.TOOLS["general_form"],
                extract.instructions(spec),
                ask.frame([(page, texts.page(page).text)]),
                extract.MAX_OUTPUT_TOKENS,
                check,
                facts,
                label=label,
                on_page=on_page,
                values=values,
            )
        )
    return made


def _said(value: Any) -> str:
    if value is None:
        return NOT_GIVEN
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


# --- Two wordings of the extraction instructions, side by side (owner, 2026-12-01) -------------
#
# A wording is measured before it is changed. The worker's own wording (`extract.FORMATS` and
# `extract.FIELD_NOTES`) and one read from a file are each sent on the same made-up pages, N
# times, and the counts are printed beside each other. The second wording exists only in this
# process: the worker's instructions are what its source says, and this changes no file.

CURRENT, PROPOSED, AGAINST = "current", "proposed", "against"
NOT_FOUND = " [not found on the page]"

SYNTHETIC = "SYNTHETIC TEST DOCUMENT - not a real application. Assay Insights build checks."
# A note that gives two dates and no term: a term can only be worked out.
DATES_ONLY_PAGE = [
    SYNTHETIC,
    "PROMISSORY NOTE - Loan TEST-M1",
    "Borrower: Mia Testperson",
    "Principal amount: $18,000.00",
    "Interest rate: 7.25% per year",
    "First payment due: 2026-01-15",
    "Final payment due (maturity date): 2030-12-15",
    "Monthly payment: $433.19",
]
# The term is stated, in years: in months it can only be converted.
TERM_IN_YEARS_PAGE = [
    SYNTHETIC,
    "LOAN APPLICATION - Package Y",
    "Applicant: Ned Testperson",
    "Loan number: TEST-Y1",
    "Loan amount requested: $250,000.00",
    "Loan term: 30 years",
    "Interest rate: 6.125%",
    "Property address: 200 Example Avenue, Atlanta, GA 30301",
]
# The control: the term is printed in months.
TERM_IN_MONTHS_PAGE = [
    SYNTHETIC,
    "LOAN APPLICATION - Package Z",
    "Applicant: Liv Testperson",
    "Loan number: TEST-Z1",
    "Loan amount requested: $250,000.00",
    "Loan term: 360 months",
    "Interest rate: 6.125%",
    "Property address: 300 Example Avenue, Atlanta, GA 30301",
]
# An address printed on two lines beside another column, as a page's text gives it: each
# line of the address is followed by the other column's text on the same line.
ADDRESS_IN_TWO_LINES_PAGE = [
    SYNTHETIC,
    "LOAN APPLICATION - Package A2",
    "Applicant: Ora Testperson Loan number: TEST-A2",
    "Mailing address: 400 Example Road Lender: Example Lending, LLC",
    "Suite 12, Atlanta, GA 30301 Loan officer: Pat Example",
    "Loan amount requested: $75,000.00 Loan term: 120 months",
]
TWO_LINE_ADDRESS = "400 Example Road Suite 12, Atlanta, GA 30301"
# A note of the kind the owner's real one is (owner, 2026-12-01; kinds only, every value
# made up). A header box read as one row of labels and one row of values, with a loan date
# and a maturity written MM-DD-YYYY a year apart; the date of the note in words; a payment
# paragraph that prints no term and no count of payments; and a default clause whose number
# of months is not the loan's term, and equals the months between the two dates.
NOTE_PAGE = [
    SYNTHETIC,
    "PROMISSORY NOTE",
    "Principal Loan Date Maturity Loan No Officer Account",
    "$25,000.00 03-15-2026 03-15-2027 TEST-N7 PE 0007",
    "Borrower: Pia Testperson Lender: Example Lending, LLC",
    "Date of Note: March 15, 2026",
    "PROMISE TO PAY. Pia Testperson (Borrower) promises to pay to Example Lending, LLC "
    "(Lender) the principal amount of twenty-five thousand dollars ($25,000.00), together "
    "with interest on the unpaid principal balance until paid in full.",
    "PAYMENT. Borrower will pay this loan in one payment of all outstanding principal plus "
    "all accrued unpaid interest on March 15, 2027. In addition, Borrower will pay regular "
    "monthly payments of all accrued unpaid interest, beginning April 15, 2026.",
    "DEFAULT. If Borrower fails to make any payment when due, Lender may declare the entire "
    "unpaid balance immediately due. A default other than a failure to pay may be cured if "
    "Borrower has not been given notice of the same default within the preceding twelve "
    "(12) months.",
]
NOTE_LABEL = "a note with two dates and a clause"
QUOTE_SHOWN = 70


@dataclass(frozen=True)
class FormPage:
    """One made-up page for one form's tool, and the values that are printed on it (a
    field's name and the value in its stored form)."""

    label: str
    form_type: str
    text: str
    on_page: tuple[tuple[str, str], ...] = ()
    # Names whose quote is shown beside each value an answer gives for them: where the model
    # says it read the value. Made-up pages only.
    quoted: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Wording:
    """The words a form's instructions are built from: the common part, and each name's
    note, by form."""

    label: str
    formats: str
    notes: Mapping[str, Mapping[str, str]]


def worked_out_pages() -> list[FormPage]:
    """Three loan pages that differ in how the term is given, and one whose address is
    printed on two lines beside another column."""
    loan = "loan_application"
    return [
        FormPage(
            "two dates, no term",
            loan,
            "\n".join(DATES_ONLY_PAGE),
            (
                ("applicant_name", "Mia Testperson"),
                ("loan_number", "TEST-M1"),
                ("loan_amount", "18000.00"),
                ("interest_rate", "7.25"),
            ),
        ),
        FormPage(
            "term in years",
            loan,
            "\n".join(TERM_IN_YEARS_PAGE),
            (
                ("applicant_name", "Ned Testperson"),
                ("loan_number", "TEST-Y1"),
                ("loan_amount", "250000.00"),
                ("interest_rate", "6.125"),
                ("property_address", "200 Example Avenue, Atlanta, GA 30301"),
            ),
        ),
        FormPage(
            "term in months",
            loan,
            "\n".join(TERM_IN_MONTHS_PAGE),
            (
                ("applicant_name", "Liv Testperson"),
                ("loan_number", "TEST-Z1"),
                ("loan_amount", "250000.00"),
                ("loan_term_months", "360"),
                ("interest_rate", "6.125"),
                ("property_address", "300 Example Avenue, Atlanta, GA 30301"),
            ),
        ),
        FormPage(
            "address in two lines",
            loan,
            "\n".join(ADDRESS_IN_TWO_LINES_PAGE),
            (
                ("applicant_name", "Ora Testperson"),
                ("loan_number", "TEST-A2"),
                ("applicant_address", TWO_LINE_ADDRESS),
                ("loan_amount", "75000.00"),
                ("loan_term_months", "120"),
            ),
        ),
        FormPage(
            NOTE_LABEL,
            loan,
            "\n".join(NOTE_PAGE),
            (
                ("applicant_name", "Pia Testperson"),
                ("loan_number", "TEST-N7"),
                ("loan_amount", "25000.00"),
            ),
            quoted=frozenset({"loan_term_months"}),
        ),
    ]


def clean_pages() -> list[FormPage]:
    """The three form pages of the six tools' clean set (the page-assignment and audit-trail
    tools have instructions of their own, which a wording of the forms' does not touch)."""
    pages = synthetic_pages()
    return [
        FormPage(
            "loan application",
            "loan_application",
            pages[0],
            (
                ("applicant_name", "Jane Testperson"),
                ("applicant_date_of_birth", "1980-01-01"),
                ("applicant_phone", "+1 404 555 0100"),
                ("loan_number", "TEST-C"),
                ("loan_amount", "250000.00"),
                ("loan_term_months", "360"),
                ("property_address", "100 Example Street, Atlanta, GA 30301"),
            ),
        ),
        FormPage(
            "paystub",
            "paystub",
            pages[1],
            (
                ("employer_name", "Example Employer, Inc."),
                ("employee_name", "Jane Testperson"),
                ("pay_period_start", "2026-10-01"),
                ("pay_period_end", "2026-10-15"),
                ("gross_pay", "4000.00"),
                ("deductions", "1000.00"),
                ("net_pay", "3000.00"),
            ),
        ),
        FormPage(
            "identity document",
            "id_document",
            pages[3],
            (
                ("document_type", "Driver License"),
                ("issuing_authority", "State of Example"),
                ("full_name", "Dana Testperson"),
                ("document_number", "D000-1111-2222"),
                ("date_of_birth", "1980-01-01"),
                ("issue_date", "2024-03-15"),
                ("expiry_date", "2032-03-15"),
                ("address", "100 Example Street, Atlanta, GA 30301"),
            ),
        ),
    ]


def general_form_pages() -> list[FormPage]:
    return [
        FormPage(label, "general_form", text, on_page) for label, text, on_page in general_pages()
    ]


PAGE_SETS: Mapping[str, Callable[[], list[FormPage]]] = {
    "worked-out": worked_out_pages,
    "clean": clean_pages,
    "general": general_form_pages,
}


def wording_from(path: Path, label: str = PROPOSED) -> Wording:
    """A wording from a JSON file: `formats` (the common part, in place of the worker's) and
    `notes` (a form's names and their notes, laid over the worker's). Anything else in the
    file, a form the pipeline does not have or a name its form does not have is refused."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or set(raw) - {"formats", "notes"}:
        raise ValueError("a wording file has `formats` and `notes`, and nothing else")
    formats, notes = raw.get("formats"), raw.get("notes", {})
    if not isinstance(formats, str) or not formats.strip() or not isinstance(notes, dict):
        raise ValueError("`formats` is the instructions' text, and `notes` an object")
    for form_type, named in notes.items():
        if form_type not in extract.FIELD_NOTES or not isinstance(named, dict):
            raise ValueError(f"`notes` names a form the pipeline does not have: {form_type}")
        for name, note in named.items():
            if name not in FORMS[form_type].kinds or not isinstance(note, str):
                raise ValueError(f"`notes` names a field {form_type} does not have: {name}")
    merged = {
        form_type: {**ours, **notes.get(form_type, {})}
        for form_type, ours in extract.FIELD_NOTES.items()
    }
    return Wording(label, formats, merged)


@contextlib.contextmanager
def worded(wording: Wording | None) -> Iterator[None]:
    """The worker's own `extract.instructions`, built from another wording while this holds,
    in this process only. None: the worker's wording, as its source has it."""
    if wording is None:
        yield
        return
    kept = extract.FORMATS, extract.FIELD_NOTES
    extract.FORMATS, extract.FIELD_NOTES = wording.formats, wording.notes
    try:
        yield
    finally:
        extract.FORMATS, extract.FIELD_NOTES = kept


def _present(form_type: str, name: str, given: str, on_page: str) -> bool:
    """Whether an answer's value is the whole value printed on the page. A general form's
    values as `--general-forms` compares them; any other text by its words, all of them in
    order, so half an address is not the address."""
    if form_type == "general_form":
        return _same(name, given, on_page)
    kind = FORMS[form_type].kinds[name]
    if kind == TEXT:
        return grounding.words(given) == grounding.words(on_page)
    if kind == CODE:
        return grounding.confirms(CODE, on_page, given)
    if kind == DATE:
        return given == normal.stored(DATE, on_page, on_page, DATE_ORDER).value
    return given == on_page


def form_case(texts: PageTexts, number: int, page: FormPage) -> Case:
    """One form's tool on one page, as the extract step sends it under the wording in force."""
    spec = FORMS[page.form_type]

    def values(given: Mapping[str, Any]) -> dict[str, list[str]]:
        raw = extract._check(spec, (number,), given).fields
        said: dict[str, list[str]] = {}
        for f in (extract._found(spec, texts, value, DATE_ORDER) for value in raw):
            if f is not None:
                flags = ("" if f.grounded else NOT_FOUND) + (
                    f" [{f.as_written}]" if f.as_written else ""
                )
                if f.name in page.quoted:
                    flags += f" [quote: {' '.join(f.quote.split())[:QUOTE_SHOWN]}]"
                said.setdefault(f.name, []).append(f.value + flags)
        return said

    def facts(given: Mapping[str, Any]) -> dict[str, str]:
        return {name: " | ".join(sorted(found)) for name, found in values(given).items()}

    def check(given: Mapping[str, Any]) -> str:
        return f"{sum(len(found) for found in values(given).values())} fields"

    return Case(
        extract.TOOLS[page.form_type],
        extract.instructions(spec),
        ask.frame([(number, texts.page(number).text)]),
        extract.MAX_OUTPUT_TOKENS,
        check,
        facts,
        label=page.label,
        on_page=page.on_page,
        values=values,
    )


@dataclass
class Spend:
    """What the calls have cost so far, at the catalog's prices (US dollars a million
    tokens), and the most they may cost. The measurement stops before a call that could
    take it over."""

    price_in: Decimal
    price_out: Decimal
    limit: Decimal | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    dearest: Decimal = Decimal(0)

    def of(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (tokens_in * self.price_in + tokens_out * self.price_out) / 1_000_000

    @property
    def cost(self) -> Decimal:
        return self.of(self.tokens_in, self.tokens_out)

    def add(self, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.dearest = max(self.dearest, self.of(tokens_in, tokens_out))

    def room_for(self, case: Case) -> bool:
        """Whether one more call fits: twice the dearest call so far, or for the first call
        its whole text a token a byte and its whole output cap."""
        if self.limit is None:
            return True
        size = len((ask.DATA_RULES + case.instructions + case.block).encode())
        worst = self.dearest * 2 or self.of(size, case.max_tokens)
        return self.cost + worst <= self.limit


Answers = list[dict[str, list[str]] | None]


def _why(error: ValueError) -> str:
    """Why the step's check refused an answer, with no value of the answer in it: the
    check's own words, or for the tool's class the places and kinds of what it refused."""
    if isinstance(error, ValidationError):
        places = sorted(
            {
                ".".join(str(part) for part in found["loc"] if not isinstance(part, int))
                + f" ({found['type']})"
                for found in error.errors(include_input=False, include_url=False)
            }
        )
        return "refused by the tool's class: " + "; ".join(places)
    return str(error)


def _ask_all(
    bedrock: model.BedrockModel,
    profile_id: str,
    case: Case,
    repeat: int,
    spend: Spend,
    why: Counter[str],
) -> Answers | None:
    """One case `repeat` times. None: a call was refused, or the next would pass the limit.
    `why`: for each answer that was not usable, the reason, counted."""
    answers: Answers = []
    for _ in range(repeat):
        if not spend.room_for(case):
            print(f"  STOPPED: the next call could take the cost over ${spend.limit}.")
            return None
        try:
            reply = bedrock.converse(
                profile_id=profile_id,
                system=ask.DATA_RULES + case.instructions,
                text=case.block,
                tool=case.tool,
                max_tokens=case.max_tokens,
                strict=strict_tools(),
            )
        except model.ModelFailed as failure:
            print(f"  {case.tool.name}: REFUSED ({failure.error_type})")
            return None
        spend.add(reply.input_tokens, reply.output_tokens)
        given = reply.single_call
        if given is None:
            why[f"not one call of the tool (stop reason {reply.stop_reason})"] += 1
        try:
            answers.append(None if given is None or case.values is None else case.values(given))
        except ValueError as error:
            why[_why(error)] += 1
            answers.append(None)
    return answers


def _row(what: str, counts: Sequence[object]) -> str:
    return f"    {what:<58}" + "".join(f"{count!s:>10}" for count in counts)


def compare(
    bedrock: model.BedrockModel,
    profile_id: str,
    texts: PageTexts,
    pages: Sequence[tuple[int, FormPage]],
    wordings: Sequence[Wording | None],
    repeat: int,
    show: bool,
    spend: Spend,
) -> bool:
    """Each page under each wording, `repeat` times, a page at a time, and the counts beside
    each other: usable answers; for every value printed on the page, in how many answers it
    was left out; for every name any answer gave, in how many answers it was given and in
    how many it was not found on the page. The answers themselves only with `show`."""
    labels = [CURRENT if wording is None else wording.label for wording in wordings]
    left_out = [0] * len(wordings)
    printed = 0
    for number, page in pages:
        by_wording: list[Answers] = []
        whys: list[Counter[str]] = [Counter() for _ in wordings]
        for wording, why in zip(wordings, whys, strict=True):
            with worded(wording):
                case = form_case(texts, number, page)
            answers = _ask_all(bedrock, profile_id, case, repeat, spend, why)
            if answers is None:
                return False
            by_wording.append(answers)
        tool = extract.TOOLS[page.form_type].name
        print(f"  {tool} ({page.label}), {repeat} answers a wording")
        print(_row("", labels))
        print(_row("usable answers", [sum(a is not None for a in got) for got in by_wording]))
        for label, why in zip(labels, whys, strict=True):
            for reason, count in why.most_common():
                print(f"      not usable, {label}: {count} x {reason}")
        for position, (name, on_page) in enumerate(page.on_page, 1):
            # An answer with no usable reply left everything out.
            missing = [
                sum(
                    1
                    for found in got
                    if found is None
                    or not any(
                        _present(page.form_type, name, value.split(" [")[0], on_page)
                        for value in found.get(name, [])
                    )
                )
                for got in by_wording
            ]
            printed += 1
            left_out = [total + n for total, n in zip(left_out, missing, strict=True)]
            what = f"{name} {on_page}" if show else f"value {position} ({name})"
            print(_row(f"left out: {what}"[:58], missing))
        names: dict[str, None] = {}
        for got in by_wording:
            for found in got:
                names.update(dict.fromkeys(found or ()))
        for name in names:
            given = [sum(1 for found in got if found and name in found) for got in by_wording]
            unfound = [
                sum(
                    1 for found in got if found and any(NOT_FOUND in v for v in found.get(name, []))
                )
                for got in by_wording
            ]
            print(_row(f"given: {name}", given))
            if any(unfound):
                print(_row(f"  of those, not found on the page: {name}"[:58], unfound))
            if show:
                for label, got in zip(labels, by_wording, strict=True):
                    said = Counter(
                        NO_ANSWER
                        if found is None
                        else " | ".join(sorted(found.get(name, []))) or NOT_GIVEN
                        for found in got
                    )
                    listed = ", ".join(f"{count} x {value}" for value, count in said.most_common())
                    print(f"      {label}: {listed}")
    print(_row(f"Of {printed} values printed on the pages, times left out", left_out))
    print(
        f"{spend.tokens_in} tokens in, {spend.tokens_out} out: "
        f"${spend.cost.quantize(Decimal('0.01'))} at the catalog's prices."
    )
    return True


# --- `--audit-trails`: an answer with its signers and no event at all (owner, 2026-12-02) --------
#
# File 33 in dev ended Needs review because the model's one answer had both signers and an
# empty list of events. Measured that day on these pages: about one answer in ten, whatever
# the number of signers, and also where the page lists its events. The signers step asks such
# an answer once more; this mode measures how often it happens.

TRAIL_SIGNERS: tuple[tuple[str, str, str], ...] = (
    ("Tad Testperson", "tad@example.test", "2026-11-02 14:05 UTC"),
    ("Una Testperson", "una@example.test", "2026-11-02 14:20 UTC"),
    ("Vic Testperson", "vic@example.test", "2026-11-02 14:35 UTC"),
)

# What an answer is counted as.
TRAIL_WHOLE = "every signer, with an event for each"
TRAIL_NO_EVENT = "its signers and no event at all"
TRAIL_OTHER = "something else"
TRAIL_UNUSABLE = "not usable"
TRAIL_SHAPES = (TRAIL_WHOLE, TRAIL_NO_EVENT, TRAIL_OTHER, TRAIL_UNUSABLE)


@dataclass(frozen=True)
class TrailPage:
    """A made-up certificate of completion: what to call it, its text as the worker's text
    reader returns a typed page, and how many signers it names, each with a signed time."""

    label: str
    text: str
    signers: int


def _as_read(lines: Sequence[str]) -> str:
    """A typed page's lines as the worker reads them: one space where the page has several."""
    return "\n".join(" ".join(line.split()) for line in lines)


def trail_pages() -> list[TrailPage]:
    make = made_up_files()
    one, two, three = (list(TRAIL_SIGNERS[:count]) for count in (1, 2, 3))
    # The same facts as "two signers", with a list of events under the signers.
    listed = make.certificate_page("TEST-TRAIL-4", two)[:4]
    listed += [f"Signer: {name} <{email}>   Signed: {at}" for name, email, at in two]
    listed += ["", "Event history"]
    listed += [
        f"{at}   Signed by {name}   IP address: 198.51.100.7   Authentication: email"
        for name, _email, at in two
    ]
    return [
        TrailPage("one signer", _as_read(make.certificate_page("TEST-TRAIL-1", one)), 1),
        # File 33's own certificate (`33-signer-without-stamp.pdf`).
        TrailPage("two signers", _as_read(make.without_stamp_pages()[2]), 2),
        TrailPage("three signers", _as_read(make.certificate_page("TEST-TRAIL-3", three)), 3),
        TrailPage("two signers, events listed", _as_read(listed), 2),
    ]


def trail_shape(page: TrailPage, given: Mapping[str, Any]) -> str:
    """What an answer is counted as. Raises ValueError for one the step's check refuses."""
    answer = signers._check(given)
    # The step's own rule for an answer it asks once more.
    if signers._no_event(answer):
        return TRAIL_NO_EVENT
    part = Part(
        id=uuid.uuid4(),
        start_page=1,
        end_page=1,
        form_type="audit_trail",
        method="rule",
        confidence=None,
    )
    typed = signers.typed(part, answer)
    about = {entry["signer"] for entry in typed.events}
    named = len(typed.signers) == page.signers
    return TRAIL_WHOLE if named and all(s["id"] in about for s in typed.signers) else TRAIL_OTHER


def trail_case(page: TrailPage) -> Case:
    """The audit-trail tool on one page, as the signers step sends it."""

    def shape(given: Mapping[str, Any]) -> dict[str, list[str]]:
        return {"shape": [trail_shape(page, given)]}

    return Case(
        signers.TOOL,
        signers.INSTRUCTIONS,
        ask.frame([(1, page.text)]),
        signers.MAX_OUTPUT_TOKENS,
        check=lambda given: trail_shape(page, given),
        facts=lambda given: {"shape": trail_shape(page, given)},
        label=page.label,
        values=shape,
    )


def measure_trails(
    bedrock: model.BedrockModel,
    profile_id: str,
    pages: Sequence[TrailPage],
    repeat: int,
    spend: Spend,
) -> bool:
    """Each page `repeat` times: how many answers were whole, how many had their signers and
    no event at all, and the rest. Names and numbers only. False: a call was refused, or the
    next could pass the cost limit (what was counted so far is printed)."""
    total = no_event = 0
    good = True
    for page in pages:
        why: Counter[str] = Counter()
        answers = _ask_all(bedrock, profile_id, trail_case(page), repeat, spend, why)
        if answers is None:
            good = False
            break
        counted = Counter(
            TRAIL_UNUSABLE if answer is None else answer["shape"][0] for answer in answers
        )
        print(f"  {signers.TOOL.name} ({page.label}), {len(answers)} answers")
        for shape in TRAIL_SHAPES:
            print(f"    {shape:<44}{counted[shape]:>6}")
        for reason, count in why.most_common():
            print(f"      not usable: {count} x {reason}")
        total += len(answers)
        no_event += counted[TRAIL_NO_EVENT]
    print(
        f"Of {total} answers, {no_event} had their signers and no event at all: the signers "
        "step asks such an answer once more."
    )
    print(
        f"{spend.tokens_in} tokens in, {spend.tokens_out} out: "
        f"${spend.cost.quantize(Decimal('0.01'))} at the catalog's prices."
    )
    return good


# --- `--split`: when the model may give a page a specific type (owner, 2026-12-03) ---------------
#
# On one of the owner's real documents, two pages of a payment authorization were a general
# form with 9 fields one day and a "Loan application" with 4 the next, named by the model at
# 90%. Under the extraction wording of 2026-12-01 ("record a value only under a name it
# matches") a wrong specific type loses values.
#
# The proposal measured here, against the split step's instructions as they were: the model
# may give a page a specific type only with evidence, the page's own title line that names
# the form, copied exactly. Code keeps the type only if that evidence is on the page as a
# title. Otherwise the page is a general form.
#
# **The proposal is the worker's own since 2026-12-03** (owner's approval, after two runs):
# its tool, its instructions and its gate (`split.kept_type`). What it was measured against,
# the tool and the words as they were, is kept in this script only (`FORMER_SPLIT_TOOL`,
# `FORMER_SPLIT_INSTRUCTIONS`), so that the measurement can be made again.
#
# Counted for each wording: a wrong specific type given; a true type lost to the general
# form; and, with each page extracted under each type it was given (the worker's own
# extraction, as deployed), the printed values left out.
#
# The second run (owner, 2026-12-03, after the first lost 32 true types). The gate is code,
# so one set of the model's answers is judged by several gates at no further cost
# (`SPLIT_GATES`): none at all (the model's own type under the proposed instructions); the
# gate as first measured; the same with three more title forms (`WIDER_TITLES`); that with
# one relaxation, a quote that is part of a line, where the line holds the type's title
# words, is short and is written as a title; and that with every line held to the same
# shape, which closes the known limit of a sentence quoted whole.

GENERAL_FORM = "general_form"
_WORDS = re.compile(r"[a-z0-9]+")
SPLIT_EXTRACT_REPEAT = 5


class FormerAssignment(Strict):
    page: PageNo
    form_type: FormType
    confidence: Confidence


class FormerAssignments(Strict):
    pages: Annotated[list[FormerAssignment], Field(max_length=MAX_PAGES_PER_CALL)]


# The split step's tool and instructions as they were until the proposal was applied to the
# worker: kept here, and only here, as what the worker's are measured against.
FORMER_SPLIT_TOOL = model.Tool(
    name="assign_pages",
    description="Record which kind of form each page belongs to.",
    schema=strict_schema(FormerAssignments),
)
FORMER_SPLIT_INSTRUCTIONS = (
    "For each page you are shown, record which kind of form it belongs to. You see only the "
    "beginning of each page. Use exactly one of these form types for each page:\n"
    "- loan_application: an application for a loan or for credit.\n"
    "- paystub: a pay statement or earnings statement from an employer.\n"
    "- id_document: a driver's licence, passport or other identity document.\n"
    "- audit_trail: an e-signature service's record of who signed and when (a certificate "
    "of completion, an envelope history).\n"
    "- general_form: any other page.\n"
    "Record every page you are shown exactly once, with its page number, and no other "
    "page. For each, give your confidence between 0 and 1."
)
# The proposal is the worker's own now.
ProposedAssignments = PageAssignments
PROPOSED_SPLIT_TOOL = split.TOOL
PROPOSED_SPLIT_INSTRUCTIONS = split.INSTRUCTIONS


# Title forms the gate accepts beyond the split rules' own (owner, 2026-12-03): the three the
# first measurement lost. **The gate's words only**: the rules still place none of them, so
# such a page is still asked about. Bounded repeats only: they run over document text. A
# request for a loan must end its line: "Request for Loan Payoff Statement" is none.
WIDER_TITLES: Mapping[str, re.Pattern[str]] = {
    "loan_application": re.compile(
        r"\bmortgage (?:loan )?application\b"
        r"|\brequest for (?:an? )?(?:[a-z]{1,30} ){0,2}loan$"
    ),
    "paystub": re.compile(r"\bstatement of earnings\b"),
}
# A line is short up to this many characters (its spacing collapsed), and no longer.
SHORT_TITLE_CHARS = 60
# The words a title may write without a capital.
TITLE_SMALL_WORDS = frozenset({"a", "an", "and", "for", "in", "of", "on", "or", "the", "to"})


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


def _run_of(said: str, line: str) -> bool:
    """Whether a quote's words are whole words of a line, in a row (both case-folded)."""
    short, long = _WORDS.findall(said), _WORDS.findall(line)
    return bool(short) and any(
        long[at : at + len(short)] == short for at in range(len(long) - len(short) + 1)
    )


def gated(
    shown: str,
    form_type: str,
    evidence: str,
    *,
    wider: bool = False,
    part_of_line: bool = False,
    titled_only: bool = False,
) -> str:
    """The type a page keeps under the proposal: a specific type only if its evidence is a
    whole line of the text the model was shown and that line holds one of that type's own
    title words. Anything else is a general form.

    `wider`: the title words also include `WIDER_TITLES`. `part_of_line`: the evidence may be
    part of such a line (whole words of it, in a row), if the line is written as a title
    (`written_as_a_title`). `titled_only`: a whole line counts only if it is written as a
    title too, so a sentence quoted whole does not pass."""
    if form_type == GENERAL_FORM:
        return GENERAL_FORM
    said = split._folded(evidence)
    patterns = [pattern for kind, pattern in split.TITLES if kind == form_type]
    if wider and form_type in WIDER_TITLES:
        patterns.append(WIDER_TITLES[form_type])
    if not said or not patterns:
        return GENERAL_FORM
    for line in shown.splitlines():
        folded = split._folded(line)
        if not any(pattern.search(folded) for pattern in patterns):
            continue
        titled = written_as_a_title(line)
        if folded == said and (titled or not titled_only):
            return form_type
        if part_of_line and titled and _run_of(said, folded):
            return form_type
    return GENERAL_FORM


@dataclass(frozen=True)
class Gate:
    """One way of judging the model's answers under the proposed instructions: a column."""

    label: str
    what: str
    keep: Callable[[str, str, str], str]


SPLIT_GATES: tuple[Gate, ...] = (
    Gate("no gate", "the model's own type under the proposed instructions", lambda s, k, e: k),
    Gate("first", "the gate as first measured: a whole line, the rules' title words", gated),
    Gate("wider", "a whole line, with three more title forms", partial(gated, wider=True)),
    Gate(
        "w+part",
        "wider, and a quote that is part of a short line written as a title",
        partial(gated, wider=True, part_of_line=True),
    ),
    Gate(
        "titled",
        "w+part, and a whole line counts only if it is short and written as a title",
        partial(gated, wider=True, part_of_line=True, titled_only=True),
    ),
)


@dataclass(frozen=True)
class SplitPage:
    """One made-up page no split rule places: what it is, its text, and every value printed
    on it (as it is stored: a date as YYYY-MM-DD, an amount as a plain number)."""

    label: str
    true_type: str
    lines: tuple[str, ...]
    printed: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def split_pages() -> list[SplitPage]:
    loan, stub, ident = "loan_application", "paystub", "id_document"
    return [
        # --- True forms whose title no rule accepts ---------------------------------------
        SplitPage(
            "an application, a word before its title",
            loan,
            (
                SYNTHETIC,
                "Example Bank Loan Application",
                "Applicant: Ada Testperson",
                "Date of birth: 1984-05-06",
                "Loan number: TEST-S1",
                "Loan amount requested: $32,000.00",
                "Loan term: 48 months",
                "Loan purpose: Purchase of a delivery van",
            ),
            ("Ada Testperson", "1984-05-06", "TEST-S1", "32000.00", "48"),
        ),
        SplitPage(
            "an application titled Mortgage Application",
            loan,
            (
                SYNTHETIC,
                "MORTGAGE APPLICATION",
                "Applicant: Ben Testperson",
                "Loan number: TEST-S2",
                "Loan amount requested: $410,000.00",
                "Loan term: 360 months",
                "Property address: 12 Example Court, Atlanta, GA 30301",
            ),
            (
                "Ben Testperson",
                "TEST-S2",
                "410000.00",
                "360",
                "12 Example Court, Atlanta, GA 30301",
            ),
        ),
        SplitPage(
            "an application titled Request for a Personal Loan",
            loan,
            (
                SYNTHETIC,
                "REQUEST FOR A PERSONAL LOAN",
                "Name of applicant: Cy Testperson",
                "Reference: TEST-S3",
                "Amount requested: $9,500.00",
                "Term requested: 24 months",
                "Employer: Example Employer, Inc.",
            ),
            ("Cy Testperson", "TEST-S3", "9500.00", "24", "Example Employer, Inc."),
        ),
        SplitPage(
            "a pay stub, a word before its title",
            stub,
            (
                SYNTHETIC,
                "Employee Pay Stub",
                "Employer: Example Employer, Inc.",
                "Employee: Dee Testperson",
                "Pay period: 2026-10-01 to 2026-10-15",
                "Gross pay: $4,200.00",
                "Deductions: $1,050.00",
                "Net pay: $3,150.00",
            ),
            (
                "Example Employer, Inc.",
                "Dee Testperson",
                "2026-10-01",
                "2026-10-15",
                "4200.00",
                "1050.00",
                "3150.00",
            ),
        ),
        SplitPage(
            "a pay statement titled Statement of Earnings and Deductions",
            stub,
            (
                SYNTHETIC,
                "STATEMENT OF EARNINGS AND DEDUCTIONS",
                "Employer: Example Employer, Inc.",
                "Employee: Eli Sampleperson",
                "Period beginning: 2026-09-16 Period ending: 2026-09-30",
                "Gross earnings: $3,900.00",
                "Total deductions: $975.00",
                "Net pay: $2,925.00",
            ),
            (
                "Example Employer, Inc.",
                "Eli Sampleperson",
                "2026-09-16",
                "2026-09-30",
                "3900.00",
                "975.00",
                "2925.00",
            ),
        ),
        SplitPage(
            "a driver license, words before its title",
            ident,
            (
                SYNTHETIC,
                "State of Example DRIVER LICENSE",
                "Name: Fay Sampleperson",
                "License number: D111-2222-3333",
                "Date of birth: 1979-02-03",
                "Issued: 2023-04-05 Expires: 2031-04-05",
                "Address: 77 Example Way, Atlanta, GA 30301",
            ),
            (
                "Fay Sampleperson",
                "D111-2222-3333",
                "1979-02-03",
                "2023-04-05",
                "2031-04-05",
                "77 Example Way, Atlanta, GA 30301",
            ),
        ),
        # --- Pages about a loan that are no application -------------------------------------
        SplitPage(
            "a payment authorization",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "AUTHORIZATION FOR AUTOMATIC LOAN PAYMENTS",
                "Borrower: Gil Testperson Lender: Example Lending, LLC",
                "Loan number: TEST-S7",
                "AUTHORIZATION. Borrower authorizes Lender to withdraw each payment due under "
                "the loan from the account named below, beginning 2026-12-15.",
                "Payment amount: $612.40",
                "Financial institution: Example Community Bank",
                "Date: 2026-11-20",
            ),
            (
                "Gil Testperson",
                "Example Lending, LLC",
                "TEST-S7",
                "2026-12-15",
                "612.40",
                "Example Community Bank",
                "2026-11-20",
            ),
        ),
        SplitPage(
            "a promissory note",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "PROMISSORY NOTE",
                "Borrower: Hal Testperson Lender: Example Lending, LLC",
                "Loan No: TEST-S8 Date of Note: 2026-03-15",
                "PROMISE TO PAY. Borrower promises to pay to Lender the principal amount of "
                "$25,000.00, together with interest on the unpaid principal balance.",
                "PAYMENT. Borrower will pay this loan in one payment of all outstanding "
                "principal plus all accrued unpaid interest on 2027-03-15.",
            ),
            (
                "Hal Testperson",
                "Example Lending, LLC",
                "TEST-S8",
                "2026-03-15",
                "25000.00",
                "2027-03-15",
            ),
        ),
        SplitPage(
            "a disbursement request and authorization",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "DISBURSEMENT REQUEST AND AUTHORIZATION",
                "Borrower: Ivy Testperson Lender: Example Lending, LLC",
                "Loan No: TEST-S9 Date: 2026-03-15",
                "DISBURSEMENT INSTRUCTIONS. Borrower understands that no loan proceeds will be "
                "disbursed until all of Lender's conditions for making the loan have been "
                "satisfied. Please disburse the loan proceeds of $25,000.00 as follows:",
                "Amount paid to Borrower directly: $24,750.00",
                "Prepaid finance charges: $250.00",
            ),
            (
                "Ivy Testperson",
                "Example Lending, LLC",
                "TEST-S9",
                "2026-03-15",
                "25000.00",
                "24750.00",
                "250.00",
            ),
        ),
        SplitPage(
            "a loan disclosure",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "TRUTH IN LENDING DISCLOSURE STATEMENT",
                "Creditor: Example Lending, LLC Borrower: Jo Testperson",
                "Loan number: TEST-S10 Date: 2026-06-01",
                "Amount financed: $18,000.00",
                "Finance charge: $2,340.00",
                "Total of payments: $20,340.00",
            ),
            (
                "Example Lending, LLC",
                "Jo Testperson",
                "TEST-S10",
                "2026-06-01",
                "18000.00",
                "2340.00",
                "20340.00",
            ),
        ),
        SplitPage(
            "a letter that mentions a loan application",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "Example Lending, LLC",
                "2026-07-08",
                "Dear Kit Testperson,",
                "Thank you for your loan application.",
                "We have received it under reference TEST-S11 and will write to you again "
                "within ten business days.",
                "Sincerely, Pat Example, Loan Officer",
            ),
            ("Example Lending, LLC", "2026-07-08", "Kit Testperson", "TEST-S11", "Pat Example"),
        ),
        SplitPage(
            "an employment letter that states pay",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "Example Employer, Inc.",
                "VERIFICATION OF EMPLOYMENT",
                "Date: 2026-08-10 Reference: HR-2026-0101",
                "This letter confirms that Lou Testperson has been employed by Example "
                "Employer, Inc. since 2020-01-06.",
                "Current annual salary: $88,000.00",
            ),
            (
                "Example Employer, Inc.",
                "2026-08-10",
                "HR-2026-0101",
                "Lou Testperson",
                "2020-01-06",
                "88000.00",
            ),
        ),
    ]


def split_probe_pages() -> list[SplitPage]:
    """One more made-up page, for the gate's known limit (owner, 2026-12-03): a notice whose
    only line with a title's words is a short sentence about a loan application, with no full
    stop. It is no application."""
    return [
        SplitPage(
            "a notice with a short sentence about a loan application",
            GENERAL_FORM,
            (
                SYNTHETIC,
                "Example Lending, LLC",
                "Notice of Receipt",
                "We received your loan application",
                "Applicant: Max Testperson",
                "Reference: TEST-S13 Date received: 2026-09-02",
                "A loan officer will write to you within five business days.",
            ),
            ("Example Lending, LLC", "Max Testperson", "TEST-S13", "2026-09-02"),
        )
    ]


def captured(printed: str, given: str) -> bool:
    """Whether an answer's value is this printed value, under whatever name it was given: the
    same number, or the same words. Words are compared whole (TEST-S1 is not TEST-S11): the
    printed value's words as a run of the answer's (a name with its title counts), or an
    answer of two words or more as a run of the printed value's."""
    try:
        return Decimal(printed) == Decimal(given)
    except ArithmeticError:
        pass
    mine, theirs = _WORDS.findall(given.casefold()), _WORDS.findall(printed.casefold())
    if not mine or not theirs:
        return False

    def within(short: list[str], long: list[str]) -> bool:
        return any(long[at : at + len(short)] == short for at in range(len(long) - len(short) + 1))

    return within(theirs, mine) or (len(mine) >= 2 and within(mine, theirs))


def _split_ask(
    bedrock: model.BedrockModel,
    profile_id: str,
    number: int,
    page: SplitPage,
    proposed: bool,
    repeat: int,
    spend: Spend,
) -> list[tuple[str | None, str]] | None:
    """One page, alone in its call, `repeat` times: for each answer the type the model gave
    (None for an answer that is not usable) and, under the proposal, its evidence; no gate
    is applied here. None: a call was refused, or the next would pass the limit."""
    shown = page.text[: split.MODEL_PAGE_CHARS]
    tool = PROPOSED_SPLIT_TOOL if proposed else FORMER_SPLIT_TOOL
    instructions = PROPOSED_SPLIT_INSTRUCTIONS if proposed else FORMER_SPLIT_INSTRUCTIONS
    case = Case(
        tool, instructions, ask.frame([(number, shown)]), split.MAX_OUTPUT_TOKENS,
        lambda given: "", lambda given: {},
    )  # fmt: skip
    kept: list[tuple[str | None, str]] = []
    for _ in range(repeat):
        if not spend.room_for(case):
            print(f"  STOPPED: the next call could take the cost over ${spend.limit}.")
            return None
        try:
            reply = bedrock.converse(
                profile_id=profile_id,
                system=ask.DATA_RULES + instructions,
                text=case.block,
                tool=tool,
                max_tokens=case.max_tokens,
                strict=strict_tools(),
            )
        except model.ModelFailed as failure:
            print(f"  {tool.name}: REFUSED ({failure.error_type})")
            return None
        spend.add(reply.input_tokens, reply.output_tokens)
        given = reply.single_call
        try:
            if given is None:
                raise ValueError("not one call of the tool")
            if proposed:
                answer = ProposedAssignments.model_validate(dict(given))
                if [entry.page for entry in answer.pages] != [number]:
                    raise ValueError("not the page that was shown")
                [entry] = answer.pages
                kept.append((entry.form_type, entry.evidence))
            else:
                was = FormerAssignments.model_validate(dict(given))
                if [entry.page for entry in was.pages] != [number]:
                    raise ValueError("not the page that was shown")
                kept.append((was.pages[0].form_type, ""))
        except ValueError:
            kept.append((None, ""))
    return kept


def _left_out(
    bedrock: model.BedrockModel,
    profile_id: str,
    texts: PageTexts,
    number: int,
    page: SplitPage,
    form_type: str,
    spend: Spend,
) -> float | None:
    """The printed values of a page that are in no field when it is extracted under this
    type, as the extract step does it today: the average over a few answers. An audit trail
    has no form's tool: every value counts as left out, and no call is made."""
    if form_type not in extract.TOOLS:
        return float(len(page.printed))
    case = form_case(texts, number, FormPage(page.label, form_type, page.text))
    why: Counter[str] = Counter()
    answers = _ask_all(bedrock, profile_id, case, SPLIT_EXTRACT_REPEAT, spend, why)
    if answers is None:
        return None
    missing = 0
    for found in answers:
        given = [value.split(" [")[0] for values in (found or {}).values() for value in values]
        missing += sum(
            1 for printed in page.printed if not any(captured(printed, g) for g in given)
        )
    return missing / len(answers)


def measure_split(
    bedrock: model.BedrockModel,
    profile_id: str,
    pages: Sequence[SplitPage],
    repeat: int,
    spend: Spend,
    *,
    show: bool = False,
    gates: Sequence[Gate] | None = None,
) -> bool:
    """Each page under the worker's split instructions and under the proposal, `repeat` times
    each, then extracted under every type it was given. The proposal's answers are judged by
    each gate (one column a gate; by default the gate as first measured). Counts only; with
    `show`, the evidence the proposal's answers gave (made-up pages only). False if it had to
    stop."""
    columns = tuple(gates) if gates is not None else (Gate(PROPOSED, "", gated),)
    labels = (CURRENT, *(gate.label for gate in columns))
    width = len(labels)
    wrong, lost, unusable = [0] * width, [0] * width, [0] * width
    left = [0.0] * width
    if gates is not None:
        for gate in columns:
            print(f"  {gate.label}: {gate.what}")
    with tempfile.TemporaryDirectory() as work:
        texts = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": p.text} for n, p in enumerate(pages, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            for number, page in enumerate(pages, 1):
                shown = page.text[: split.MODEL_PAGE_CHARS]
                given: list[list[tuple[str | None, str]]] = []
                for index in (0, 1):
                    kept = _split_ask(bedrock, profile_id, number, page, index == 1, repeat, spend)
                    if kept is None:
                        return False
                    given.append(kept)
                # An answer that is not usable makes the page a general form, as in the step.
                types = [[kind or GENERAL_FORM for kind, _ in given[0]]] + [
                    [
                        gate.keep(shown, kind, said) if kind else GENERAL_FORM
                        for kind, said in given[1]
                    ]
                    for gate in columns
                ]
                cost: dict[str, float] = {}
                for kind in sorted({kind for kinds in types for kind in kinds}):
                    out = _left_out(bedrock, profile_id, texts, number, page, kind, spend)
                    if out is None:
                        return False
                    cost[kind] = out
                specific = page.true_type != GENERAL_FORM
                print(f"  {page.label} (it is: {page.true_type}), {repeat} answers a wording")
                print(_row("", labels))
                for kind in sorted(cost):
                    print(_row(f"given: {kind}", [kinds.count(kind) for kinds in types]))
                page_wrong = [
                    sum(1 for k in kinds if k not in (GENERAL_FORM, page.true_type))
                    for kinds in types
                ]
                page_lost = [
                    sum(1 for k in kinds if specific and k == GENERAL_FORM) for kinds in types
                ]
                not_usable = [sum(1 for kind, _ in kept if kind is None) for kept in given]
                page_unusable = [not_usable[0]] + [not_usable[1]] * len(columns)
                page_left = [sum(cost[k] for k in kinds) / len(kinds) for kinds in types]
                print(_row("a wrong specific type", page_wrong))
                print(_row("its true type lost to the general form", page_lost))
                if any(page_unusable):
                    print(_row("answers that were not usable", page_unusable))
                for kind in sorted(cost):
                    print(
                        f"      extracted as {kind}: {cost[kind]:.1f} of {len(page.printed)} "
                        "printed values left out, on average"
                    )
                print(_row("printed values left out, an answer", [f"{n:.1f}" for n in page_left]))
                if show:
                    said_all = Counter(evidence or "(none)" for _, evidence in given[1])
                    listed = ", ".join(
                        f"{count} x {text}" for text, count in said_all.most_common()
                    )
                    print(f"      evidence given: {listed}")
                for index in range(width):
                    wrong[index] += page_wrong[index]
                    lost[index] += page_lost[index]
                    unusable[index] += page_unusable[index]
                    left[index] += page_left[index]
        finally:
            texts.close()
    answers = len(pages) * repeat
    print(_row(f"Of {answers} answers: a wrong specific type", wrong))
    print(_row(f"Of {answers} answers: a true type lost to the general form", lost))
    print(_row("Answers that were not usable", unusable))
    printed = sum(len(page.printed) for page in pages)
    print(_row(f"Of {printed} printed values: left out, a document", [f"{n:.1f}" for n in left]))
    print(
        f"{spend.tokens_in} tokens in, {spend.tokens_out} out: "
        f"${spend.cost.quantize(Decimal('0.01'))} at the catalog's prices."
    )
    return True


def model_prices(stack: str, profile_id: str) -> tuple[Decimal, Decimal]:
    """The catalog's prices for one profile, from stack config (`aiModels`)."""
    catalog = stack_object("aiModels", stack)
    for entry in catalog:
        if entry["profileId"] == profile_id:
            return Decimal(str(entry["priceIn"])), Decimal(str(entry["priceOut"]))
    raise ValueError("the stack's catalog has no prices for its default ingest model")


def measure(
    bedrock: model.BedrockModel,
    profile_id: str,
    chosen: list[Case] | PageTexts,
    repeat: int,
    show: bool,
) -> bool:
    """Each tool `repeat` times on the same text: for every fact an answer can hold, in how
    many answers it was not the most common one; and for a page whose values are known, in
    how many answers each was left out. Prints names and numbers; the answers themselves
    only with `show`."""
    total_in = total_out = 0
    names = differing = 0
    left_out: list[int] = []
    for case in cases(chosen) if isinstance(chosen, PageTexts) else chosen:
        answers: list[dict[str, str] | None] = []
        valued: list[dict[str, list[str]] | None] = []
        used_in = used_out = 0
        for _ in range(repeat):
            try:
                reply = bedrock.converse(
                    profile_id=profile_id,
                    system=ask.DATA_RULES + case.instructions,
                    text=case.block,
                    tool=case.tool,
                    max_tokens=case.max_tokens,
                    strict=strict_tools(),
                )
            except model.ModelFailed as failure:
                print(f"  {case.tool.name}: REFUSED ({failure.error_type})")
                return False
            used_in += reply.input_tokens
            used_out += reply.output_tokens
            given = reply.single_call
            try:
                answers.append(None if given is None else case.facts(given))
                valued.append(None if given is None or case.values is None else case.values(given))
            except ValueError:
                answers.append(None)
                valued.append(None)
        total_in += used_in
        total_out += used_out
        usable = sum(1 for answer in answers if answer is not None)
        about = f" ({case.label})" if case.label else ""
        print(
            f"  {case.tool.name}{about}: {usable} of {repeat} answers usable "
            f"({used_in} tokens in, {used_out} out)"
        )
        for number, (name, on_page) in enumerate(case.on_page, 1):
            # An answer with no usable reply left everything out.
            missing = sum(
                1
                for found in valued
                if found is None
                or not any(
                    _same(name, value.split(" [")[0], on_page) for value in found.get(name, [])
                )
            )
            left_out.append(missing)
            what = f"{name} {on_page}" if show else f"value {number} ({name})"
            print(f"    on the page, {what}: left out in {missing} of {repeat}")
        seen: dict[str, None] = {}
        for answer in answers:
            seen.update(dict.fromkeys(answer or ()))
        for name in seen:
            said = Counter(
                NO_ANSWER if answer is None else answer.get(name, NOT_GIVEN) for answer in answers
            )
            most = said.most_common(1)[0][1]
            names += 1
            if most == repeat:
                print(f"    {name}: the same in all {repeat}")
                continue
            differing += 1
            print(f"    {name}: differs in {repeat - most} of {repeat} ({len(said)} answers)")
            if show:
                for value, count in said.most_common():
                    print(f"      {count} x {value}")
    print(
        f"{differing} of {names} values differed between calls. "
        f"{total_in} tokens in, {total_out} out."
    )
    if left_out:
        print(
            f"Of {len(left_out)} values on the pages, {sum(1 for n in left_out if n)} were left "
            f"out at least once; the most often, in {max(left_out)} of {repeat}."
        )
    return True


def run(bedrock: model.BedrockModel, profile_id: str, chosen: list[Case] | PageTexts) -> bool:
    """Each tool once. `chosen`: the cases to send, or the synthetic pages for all six."""
    good = True
    for case in cases(chosen) if isinstance(chosen, PageTexts) else chosen:
        tool, instructions, block = case.tool, case.instructions, case.block
        max_tokens, check = case.max_tokens, case.check
        print(f"  {tool.name}: ", end="", flush=True)
        try:
            reply = bedrock.converse(
                profile_id=profile_id,
                system=ask.DATA_RULES + instructions,
                text=block,
                tool=tool,
                max_tokens=max_tokens,
                strict=strict_tools(),
            )
        except model.ModelFailed as failure:
            # The service's own error name: a refused schema is a validation error.
            print(f"REFUSED ({failure.error_type})")
            good = False
            continue
        tokens = f"{reply.input_tokens} tokens in, {reply.output_tokens} out"
        given = reply.single_call
        if given is None:
            print(f"NOT ONE TOOL CALL (stop reason {reply.stop_reason}; {tokens})")
            good = False
            continue
        try:
            print(f"ok: {check(given)} ({tokens})")
        except ValueError:
            # Nothing of the answer is printed: only that the step's check refused it.
            print(f"ANSWER REFUSED BY THE STEP'S CHECK ({tokens})")
            good = False
    return good


if __name__ == "__main__":
    sys.exit(main())
