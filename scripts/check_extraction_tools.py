"""Ask the default ingest model once with each of the pipeline's six tools, on synthetic text
(build step 6, second half, stage 3b).

Usage (PowerShell, from the repository root):

    uv run scripts/check_extraction_tools.py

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

Exit status 0 if every tool was accepted and answered with one valid call; 1 otherwise.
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
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import boto3

from assay_schemas.extraction import FORMS
from assay_workers.worker import ask, extract, model, signers, split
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


def stack_config(key: str, stack: str) -> str:
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, "config", "get", key, "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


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


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    args = parser.parse_args()

    profile_id = stack_config("defaultIngestModel", args.stack)
    session = boto3.Session(profile_name=args.profile, region_name=REGION)
    client: Any = session.client(model.CLIENT, config=model.CLIENT_CONFIG)  # type: ignore[call-overload]
    bedrock = model.BedrockModel(client)
    print(f"The stack's default ingest model, through its profile: {profile_id}")

    pages = synthetic_pages()
    with tempfile.TemporaryDirectory() as work:
        texts = PageTexts.from_pages(
            [{"page": n, "source": "native", "text": text} for n, text in enumerate(pages, 1)],
            Path(work) / "pages.jsonl",
        )
        try:
            return 0 if run(bedrock, profile_id, texts) else 1
        finally:
            texts.close()


def run(bedrock: model.BedrockModel, profile_id: str, texts: PageTexts) -> bool:
    def fields(form_type: str, page: int) -> Callable[[Mapping[str, Any]], str]:
        spec = FORMS[form_type]

        def check(given: Mapping[str, Any]) -> str:
            raw = extract._check(spec, (page,), given)
            found = [f for f in (extract._found(spec, texts, value) for value in raw) if f]
            grounded = sum(1 for f in found if f.grounded)
            return f"{len(found)} fields, {grounded} grounded"

        return check

    def assigned(given: Mapping[str, Any]) -> str:
        placed = split._check((1, 2, 3, 4, 5), given)
        return ", ".join(f"{n}: {placed[n].form_type}" for n in sorted(placed))

    def trail(given: Mapping[str, Any]) -> str:
        typed = signers.typed(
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
        return (
            f"{len(typed.signers)} signers, {len(typed.events)} events, "
            f"{typed.dropped} values left out"
        )

    everything = [(n, texts.page(n).text[: split.MODEL_PAGE_CHARS]) for n in range(1, 6)]
    cases: list[tuple[model.Tool, str, str, int, Callable[[Mapping[str, Any]], str]]] = [
        (split.TOOL, split.INSTRUCTIONS, ask.frame(everything), split.MAX_OUTPUT_TOKENS, assigned),
        (
            signers.TOOL,
            signers.INSTRUCTIONS,
            ask.frame([(3, texts.page(3).text)]),
            signers.MAX_OUTPUT_TOKENS,
            trail,
        ),
    ]
    for form_type, page in (
        ("loan_application", 1),
        ("paystub", 2),
        ("id_document", 4),
        ("general_form", 5),
    ):
        cases.append(
            (
                extract.TOOLS[form_type],
                extract.instructions(FORMS[form_type]),
                ask.frame([(page, texts.page(page).text)]),
                extract.MAX_OUTPUT_TOKENS,
                fields(form_type, page),
            )
        )

    good = True
    for tool, instructions, block, max_tokens, check in cases:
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
