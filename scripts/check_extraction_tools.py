"""Ask the default ingest model once with each of the pipeline's six tools, on synthetic text
(build step 6, second half, stage 3b).

Usage (PowerShell, from the repository root):

    uv run scripts/check_extraction_tools.py
    uv run scripts/check_extraction_tools.py --repeat 10
    uv run scripts/check_extraction_tools.py --repeat 10 --show-values
    uv run scripts/check_extraction_tools.py --only record_signing --repeat 10
    uv run scripts/check_extraction_tools.py --general-forms --repeat 10

What it is for. Bedrock checks a `strict` tool's schema only when a request arrives, so a
schema it would refuse is otherwise found by the first document after a deploy. This sends
each tool once, in exactly the request the worker's steps build (`assay_workers.worker`: one
strict tool, tool choice `auto`, the text as data in its own block), and runs the step's own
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

Exit status 0 if every tool was accepted and answered with one valid call; 1 otherwise. With
`--repeat`: 0 if every call was accepted by Bedrock, whatever the answers were.
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil

# Runs the Pulumi CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3

from assay_schemas.extraction import FORMS
from assay_workers.worker import ask, extract, grounding, model, normal, signers, split
from assay_workers.worker.context import Part
from assay_workers.worker.pagetext import PageTexts

ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = ROOT / "infra"
DEFAULT_STACK = "pilartech/assay-platform/dev"
DEFAULT_PROFILE = "pilar-dev"
REGION = "us-east-1"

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


# The stack's `defaultDateOrder`, as the worker reads a date written in numbers alone. Set
# by `main`; None: the stack has none, and such a date is kept as the page writes it.
DATE_ORDER: str | None = None


def synthetic_pages() -> list[str]:
    """Five pages: the synthetic loan package's three, an identity document, a general form."""
    spec = importlib.util.spec_from_file_location(
        "make_test_files", ROOT / "scripts" / "make_test_files.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/make_test_files.py cannot be loaded")
    make = importlib.util.module_from_spec(spec)
    sys.modules["make_test_files"] = make
    spec.loader.exec_module(make)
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
    args = parser.parse_args()
    if not 1 <= args.repeat <= MAX_REPEAT:
        parser.error(f"--repeat takes 1 to {MAX_REPEAT}")

    profile_id = stack_config("defaultIngestModel", args.stack)
    global DATE_ORDER  # one setting, read once
    DATE_ORDER = stack_config("defaultDateOrder", args.stack, required=False) or None
    session = boto3.Session(profile_name=args.profile, region_name=REGION)
    client: Any = session.client(model.CLIENT, config=model.CLIENT_CONFIG)  # type: ignore[call-overload]
    bedrock = model.BedrockModel(client)
    print(f"The stack's default ingest model, through its profile: {profile_id}")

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


def cases(texts: PageTexts) -> list[Case]:
    """The six tools, each with the text and the request its step sends."""

    def found(form_type: str, page: int, given: Mapping[str, Any]) -> list[extract.Found]:
        spec = FORMS[form_type]
        raw = extract._check(spec, (page,), given)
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

    def assigned(given: Mapping[str, Any]) -> str:
        placed = split._check((1, 2, 3, 4, 5), given)
        return ", ".join(f"{n}: {placed[n].form_type}" for n in sorted(placed))

    def assigned_facts(given: Mapping[str, Any]) -> dict[str, str]:
        placed = split._check((1, 2, 3, 4, 5), given)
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
            raw = extract._check(spec, (page,), given)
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
