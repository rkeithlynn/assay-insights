"""Step 6, split into forms (BUILD_SPEC.md section 8; build step 6, second half, stage 3b).

Every page of the document is assigned to a part: a loan application, a paystub, an identity
document, the e-signature audit trail, or a general form (the fixed set in
`assay_schemas.extraction`).

1. **Rules first, in code.** A page whose heading carries a form's title or an audit trail's
   markers is that form. A page with no title that says "Page 2 of 3" goes on from the page
   before it. A page with no text at all goes on from the page before it too.
2. **The model for the rest.** The pages no rule placed are shown to the tenant's ingest
   model, the first 1,500 characters of each, at most 40 pages a call, and it names one of
   the five form types for each, with a confidence. Its answer must name exactly the pages it
   was shown, each once; anything else is asked once more. Pages that still have no answer
   are general forms, with a reason for review.
3. **Parts.** Pages that follow each other in the same form are one part. A titled page
   starts a new part, so two paystubs in a row are two parts.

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

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text as sql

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
from assay_workers.worker.model import Tool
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
PAGE_MARKER = re.compile(r"\bpage (\d{1,4}) of (\d{1,4})\b")
_SPACING = re.compile(r"\s+")

TOOL = Tool(
    name="assign_pages",
    description="Record which kind of form each page belongs to.",
    schema=strict_schema(PageAssignments),
)
INSTRUCTIONS = (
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

PART_ROW = sql(
    "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
    "end_page, form_type, method, confidence) VALUES (:id, :tenant, :document, :attempt, "
    ":start, :end, :form, :method, :confidence)"
)


@dataclass
class Placed:
    """One page's place: its form, how it was found, and whether it begins a new part."""

    form_type: str
    method: str
    confidence: float | None = None
    starts: bool = False


def _folded(text: str) -> str:
    return _SPACING.sub(" ", text.casefold()).strip()


def title_of(heading: str) -> str | None:
    """The form a page's heading names: the title that comes first in it."""
    best: tuple[int, str] | None = None
    for form_type, pattern in TITLES:
        match = pattern.search(heading)
        if match is not None and (best is None or match.start() < best[0]):
            best = (match.start(), form_type)
    return None if best is None else best[1]


def marker_of(text: str) -> tuple[int, int] | None:
    """A "Page 2 of 3" marker on the page, if it has exactly one that makes sense."""
    found = {
        (int(m[1]), int(m[2])) for m in PAGE_MARKER.finditer(text) if 1 <= int(m[1]) <= int(m[2])
    }
    return next(iter(found)) if len(found) == 1 else None


def by_rules(texts: PageTexts) -> dict[int, Placed]:
    """The pages the rules place. A page that is missing here goes to the model."""
    placed: dict[int, Placed] = {}
    markers: dict[int, tuple[int, int] | None] = {}
    for number in range(1, len(texts) + 1):
        folded = _folded(texts.page(number).text)
        marker = markers[number] = marker_of(folded)
        before = placed.get(number - 1)
        title = title_of(folded[:HEADING_CHARS])
        if title is not None:
            # A titled page begins a part, unless it is the next numbered page of the same
            # form: "Page 2 of 3" after "Page 1 of 3", under a running title.
            previous = markers.get(number - 1)
            goes_on = (
                before is not None
                and before.form_type == title
                and marker is not None
                and previous is not None
                and marker[0] > 1
                and previous == (marker[0] - 1, marker[1])
            )
            placed[number] = Placed(title, RULE, starts=not goes_on)
        elif before is not None and (not folded or (marker is not None and marker[0] > 1)):
            # No title: an empty page, or a later numbered page, goes on from the one before.
            placed[number] = Placed(before.form_type, RULE)
        elif not folded:
            # An empty first page: nothing to ask a model about.
            placed[number] = Placed(GENERAL_FORM, RULE)
    return placed


def _check(pages: Sequence[int], given: Mapping[str, Any]) -> dict[int, Placed]:
    """The model's answer for one call: exactly the pages it was shown, each once."""
    answer = PageAssignments.model_validate(dict(given))
    named = [entry.page for entry in answer.pages]
    if sorted(named) != sorted(pages):
        raise ValueError("not the pages that were shown")
    return {
        entry.page: Placed(entry.form_type, MODEL, confidence=entry.confidence)
        for entry in answer.pages
    }


def _questions(texts: PageTexts, pages: Sequence[int]) -> list[ask.Question[dict[int, Placed]]]:
    questions: list[ask.Question[dict[int, Placed]]] = []
    for start in range(0, len(pages), MAX_PAGES_PER_CALL):
        chunk = tuple(pages[start : start + MAX_PAGES_PER_CALL])
        block = ask.frame([(n, texts.page(n).text[:MODEL_PAGE_CHARS]) for n in chunk])

        def check(given: Mapping[str, Any], chunk: tuple[int, ...] = chunk) -> dict[int, Placed]:
            return _check(chunk, given)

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


def parts_of(placed: Mapping[int, Placed], total: int) -> list[Part]:
    """Pages that follow each other in the same form are one part; a page that starts a part
    is never joined to the one before it."""
    parts: list[Part] = []
    first = 1
    for number in range(1, total + 2):
        here = placed.get(number)
        before = placed[number - 1] if number > 1 else None
        if before is None:
            continue
        if here is not None and here.form_type == before.form_type and not here.starts:
            continue
        pages = [placed[n] for n in range(first, number)]
        scores = [p.confidence for p in pages if p.method == MODEL and p.confidence is not None]
        parts.append(
            Part(
                id=uuid.uuid4(),
                start_page=first,
                end_page=number - 1,
                form_type=before.form_type,
                method=MODEL if any(p.method == MODEL for p in pages) else RULE,
                confidence=min(scores) if scores else None,
            )
        )
        first = number
    return parts


def split(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    total = len(texts)
    # Asked for before anything else, so a tenant with no usable model fails here by name,
    # whether or not this document needs a call.
    source.model = ask.worker_model(deps)

    placed = by_rules(texts)
    by_rule = len(placed)
    left = [number for number in range(1, total + 1) if number not in placed]
    answers = ask.ask(deps, doc, source, _questions(texts, left)) if left else []
    if any(answer.skipped for answer in answers):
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
    review: set[str] = set()
    for answer in answers:
        if answer.value is not None:
            placed.update(answer.value)
    for number in left:
        if number not in placed:
            # No usable answer, twice: a general form, to be looked at.
            placed[number] = Placed(GENERAL_FORM, MODEL, confidence=0.0)
            review.add(VALIDATION_FAILED)
    threshold = deps.extract.split_threshold
    if any(
        p.method == MODEL and p.confidence is not None and p.confidence < threshold
        for p in placed.values()
    ):
        review.add(LOW_SPLIT_CONFIDENCE)

    parts = parts_of(placed, total)
    detail = {
        "parts": len(parts),
        "pages_by_rule": by_rule,
        "pages_by_model": total - by_rule,
        "model_calls": sum(answer.calls for answer in answers),
        "model_retries": sum(answer.retries for answer in answers),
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
                }
                for part in parts
            ],
        )
        event(conn, doc, STEP, CONTINUE, detail)
    source.parts = tuple(parts)
    log.info("split", extra={**doc.fields, **{k: v for k, v in detail.items() if k != "review"}})
    return CONTINUE
