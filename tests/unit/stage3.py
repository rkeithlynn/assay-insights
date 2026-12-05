"""Stand-ins for the tests of steps 6 to 8 (build step 6, second half, stage 3b).

- `FakeModels`: Bedrock's Converse, as the steps call it (`context.ModelClient`). It never
  calls anything: it answers each request from a function chosen by the request's tool, and
  keeps every request it was sent, so a test can read exactly what would have gone to a
  model. No test calls a real model, so none needs an ingest model of its own: the tenant's
  model in the test database is a made-up catalog row (`step6.TEST_INGEST_PROFILE`).
- `reads_the_package`: answers as a careful model would for the synthetic loan package of
  `scripts/make_test_files.py`: it finds the values in the text it was shown and quotes them.
- `EXTRACT`: the steps' settings as the development stack has them.
- `FakeEmbedder` and `EMBED` (stage 4b): the embedding model as the `embed` step calls it
  (`context.EmbedClient`), and that step's settings as the development stack has them, but
  for a small vector. It never calls anything, and keeps every text it was sent.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from assay_workers.worker.chunking import Sizes
from assay_workers.worker.context import EmbedSettings, ExtractSettings
from assay_workers.worker.embedding import Embedding
from assay_workers.worker.model import TOOL_USE, Reply, Tool
from tests.unit.step6 import TEST_DIMENSIONS

EXTRACT = ExtractSettings(field_threshold=0.7, split_threshold=0.7, cost_cap=Decimal("3"))
# The development stack's chunk sizes (`chunkTargetChars`, `chunkMaxChars`,
# `chunkOverlapChars`, `chunkingVersion`), and the test tenants' small vector indexes.
EMBED = EmbedSettings(
    sizes=Sizes(target=1200, most=1600, overlap=200, version=1), dimensions=TEST_DIMENSIONS
)


@dataclass
class FakeEmbedder:
    """The embedding model: one text in, one vector of the size asked for out. It keeps what
    it was sent, in order, so a test can read exactly what would have gone to the model."""

    sent: list[dict[str, Any]] = field(default_factory=list)
    # Raised in place of an answer, for the call with this number (from 1).
    fail_at: int | None = None
    failure: Exception | None = None

    @property
    def texts(self) -> list[str]:
        return [str(call["text"]) for call in self.sent]

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedding:
        self.sent.append({"model_id": model_id, "text": text, "dimensions": dimensions})
        if self.failure is not None and self.fail_at == len(self.sent):
            raise self.failure
        # Tokens as a model would count them, near enough: never more than the bytes.
        tokens = max(1, len(text.encode("utf-8")) // 4)
        return Embedding(
            vector=tuple(0.5 for _ in range(dimensions)),
            input_tokens=tokens,
            request_id=f"embed-request-{len(self.sent)}",
        )


# A page's opening line inside a framed block: `PAGE <number> <the call's random value>`.
PAGE_LINE = re.compile(r"^PAGE (\d+) ([0-9a-f]{32})$", re.MULTILINE)
BEGIN_LINE = re.compile(r"^BEGIN DOCUMENT TEXT ([0-9a-f]{32})$", re.MULTILINE)


@dataclass(frozen=True)
class Call:
    """One request, as the model client was handed it."""

    profile_id: str
    system: str
    text: str
    tool: Tool
    max_tokens: int
    # Whether the request marked its tool `strict` (the model's own setting). None: a call
    # a test made up itself.
    strict: bool | None = None

    @property
    def nonce(self) -> str:
        match = BEGIN_LINE.search(self.text)
        assert match is not None, "the request has no framed block"
        return match[1]

    @property
    def pages(self) -> dict[int, str]:
        """The pages of the block, by number: only lines that carry the call's own value
        count as page lines, as the instructions tell a model."""
        nonce = self.nonce
        body = self.text.split(f"BEGIN DOCUMENT TEXT {nonce}\n", 1)[1]
        body = body.rsplit(f"\nEND DOCUMENT TEXT {nonce}", 1)[0]
        pages: dict[int, str] = {}
        marks = [m for m in PAGE_LINE.finditer(body) if m[2] == nonce]
        for index, mark in enumerate(marks):
            end = marks[index + 1].start() if index + 1 < len(marks) else len(body)
            pages[int(mark[1])] = body[mark.end() : end].strip("\n")
        return pages


Answer = Callable[[Call], Any]


def tool_call(given: Mapping[str, Any], *, tokens_in: int = 100, tokens_out: int = 40) -> Reply:
    return Reply(
        stop_reason=TOOL_USE,
        calls=(given,),
        other_calls=0,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        request_id="request-0001",
    )


def prose(*, stop_reason: str = "end_turn") -> Reply:
    """A reply that calls no tool: words only, a decline, or one cut off at the cap."""
    return Reply(
        stop_reason=stop_reason,
        calls=(),
        other_calls=0,
        input_tokens=100,
        output_tokens=40,
        request_id="request-0002",
    )


def every_page_general(call: Call) -> dict[str, Any]:
    return {
        "pages": [
            {"page": page, "form_type": "general_form", "confidence": 0.9, "evidence": ""}
            for page in call.pages
        ]
    }


def nothing_found(call: Call) -> dict[str, Any]:
    return {"fields": []}


def no_trail(call: Call) -> dict[str, Any]:
    return {"envelope_id": "", "signers": [], "events": []}


DEFAULTS: Mapping[str, Answer] = {
    "assign_pages_with_evidence": every_page_general,
    "record_signing": no_trail,
    "record_loan_application": nothing_found,
    "record_paystub": nothing_found,
    "record_id_document": nothing_found,
    "record_general_form": nothing_found,
}


@dataclass
class FakeModels:
    """Answers by the request's tool. An answer function returns a tool call's input, a whole
    `Reply`, or raises. `answers` overrides `DEFAULTS`; a list is used up in order, its last
    entry repeating."""

    answers: dict[str, Answer | list[Answer]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    in_flight: int = 0
    most_in_flight: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def converse(
        self,
        *,
        profile_id: str,
        system: str,
        text: str,
        tool: Tool,
        max_tokens: int,
        strict: bool,
    ) -> Reply:
        call = Call(profile_id, system, text, tool, max_tokens, strict)
        with self._lock:
            self.calls.append(call)
            self.in_flight += 1
            self.most_in_flight = max(self.most_in_flight, self.in_flight)
            chosen = self.answers.get(tool.name, DEFAULTS[tool.name])
            if isinstance(chosen, list):
                answer = chosen.pop(0) if len(chosen) > 1 else chosen[0]
            else:
                answer = chosen
        try:
            given = answer(call)
        finally:
            with self._lock:
                self.in_flight -= 1
        if isinstance(given, Reply):
            return given
        # Tokens as a model's would be: well under a token a byte.
        return tool_call(given, tokens_in=len(text.encode()) // 4 + 50, tokens_out=60)

    def of(self, tool: str) -> list[Call]:
        return [call for call in self.calls if call.tool.name == tool]


# --- A careful model, for the synthetic loan package ---------------------------------------------


def _field(
    name: str, value: str, page: int, quote: str, confidence: float = 0.95
) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": confidence, "quote": quote}


def _first(pattern: str, text: str) -> re.Match[str] | None:
    return re.search(pattern, text)


def loan_application(call: Call) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for page, text in call.pages.items():
        if (m := _first(r"Borrower: ([A-Za-z ]+)", text)) is not None:
            fields.append(_field("applicant_name", m[1].strip(), page, m[0].strip()))
        if (m := _first(r"Date of birth: (\d{4}-\d{2}-\d{2})", text)) is not None:
            fields.append(_field("applicant_date_of_birth", m[1], page, m[0]))
        if (m := _first(r"Phone: (\+[0-9 ]+)", text)) is not None:
            fields.append(_field("applicant_phone", m[1].strip(), page, m[0].strip()))
        if (m := _first(r"Loan number: (\S+)", text)) is not None:
            fields.append(_field("loan_number", m[1], page, m[0]))
        if (m := _first(r"Amount: \$([0-9,]+\.\d{2})", text)) is not None:
            fields.append(_field("loan_amount", m[1].replace(",", ""), page, m[0]))
        if (m := _first(r"Term: (\d+) months", text)) is not None:
            fields.append(_field("loan_term_months", m[1], page, m[0]))
        if (m := _first(r"Property: (.+)", text)) is not None:
            fields.append(_field("property_address", m[1].strip(), page, m[0].strip()))
    return {"fields": fields}


def paystub(call: Call) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for page, text in call.pages.items():
        if (m := _first(r"PAYSTUB - (.+)", text)) is not None:
            fields.append(_field("employer_name", m[1].strip(), page, m[0].strip()))
        if (m := _first(r"Employee: ([A-Za-z ]+?)\s+Pay period", text)) is not None:
            fields.append(_field("employee_name", m[1].strip(), page, f"Employee: {m[1].strip()}"))
        if (
            m := _first(r"Pay period: (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})", text)
        ) is not None:
            fields.append(_field("pay_period_start", m[1], page, m[0]))
            fields.append(_field("pay_period_end", m[2], page, m[0]))
        for name, label in (
            ("gross_pay", "Gross pay"),
            ("deductions", "Deductions"),
            ("net_pay", "Net pay"),
        ):
            if (m := _first(label + r": \$([0-9,]+\.\d{2})", text)) is not None:
                fields.append(_field(name, m[1].replace(",", ""), page, m[0]))
    return {"fields": fields}


def audit_trail(call: Call) -> dict[str, Any]:
    text = "\n".join(call.pages.values())
    envelope = _first(r"Envelope ID: ([0-9a-f-]{36})", text)
    signer = _first(
        r"Signer: ([A-Za-z ]+?) <([^>]+)>\s+Signed: (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}) UTC",
        text,
    )
    address = _first(r"IP address: ([0-9.]+)\s+Authentication: (\w+)", text)
    signed_at = "" if signer is None else f"{signer[3]}T{signer[4]}:00+00:00"
    return {
        "envelope_id": "" if envelope is None else envelope[1],
        "signers": (
            []
            if signer is None
            else [{"name": signer[1].strip(), "email": signer[2], "signed_at": signed_at}]
        ),
        "events": (
            []
            if signer is None
            else [
                {
                    "signer": 1,
                    "event": "Signed",
                    "occurred_at": signed_at,
                    "ip_address": "" if address is None else address[1],
                    "auth_method": "" if address is None else address[2],
                }
            ]
        ),
    }


def reads_the_package(**overrides: Answer | list[Answer]) -> FakeModels:
    """A model that reads the synthetic package well."""
    return FakeModels(
        answers={
            "record_loan_application": loan_application,
            "record_paystub": paystub,
            "record_signing": audit_trail,
            **overrides,
        }
    )
