"""Values from a draft package's files (temporary packages, slice 3, part 2c).

Once a package's files are read (`package_read`), the files whose kind names one of the
built-in forms are read for their values, so that Contract Analysis's checks in code are
code's on a draft package as they are on a stored document:

| The kind the person chose | Read as |
| --- | --- |
| `application` | a loan application |
| `paystub` | a pay stub |
| `id_front` | an identity document |

- **The person's choice of kind decides the form. No model assigns a page** of these.
- **The request, the checks and the grounding are the extract step's own**
  (`extract.read_forms`): the same tools, the same instructions, the text as data in its
  own block, every value checked against its page. Nothing of it was changed for a package.
- **Text only.** What a model is sent is a page's text: what the text layer said, or what
  Textract read on a picture. **No picture goes to a model**, and this module is handed
  none: it is given page texts and nothing else of a file.
- The back of an ID and a file of kind `other` are not read for values: the back of an ID
  gives its barcode's values in code (`package_read`).
- **The envelope is one file of several forms** (`envelope_for`; owner, 2026-12-27: a group
  checked against one of the tenant's envelope types). Its pages are told apart by the
  split step's own rules and its own question (`split.assign`, unchanged), and each form is
  then read as a stored document's is, a general form too. An e-signature audit trail in it
  is named and not read: a package is a draft. The envelope is read by itself, never
  together with the other files: what one file says of a party decides nothing in another.
- **An envelope whose forms could not be told apart says so** (no `parts`): the tenant has
  no usable ingest model, or the cost cap has no room for the question. The rest of the
  read stands. It never reads as an envelope with no forms.
- **A sensitive value leaves this module as its last four characters**, as a document's
  row holds it. The whole value is nowhere but in the page's own text.
- **No quote is kept.** A quote can hold a whole sensitive number; the page's text is in
  the same object for whoever needs to show where a value stands.

Every call that returned was billed, and has its `ai_usage` row before anything is made of
its reply: the package's ID, no document, the step `package_extract` (`package_split` for
the question that tells an envelope's forms apart), the tenant's selected
ingest model (the database admits no other), and the page as the package's read numbers
it. If the row cannot be written, what it would have held is logged at ERROR in its place.

Calls are reserved against the read's one budget, with its Textract pages: a call the cap
has no room for is not sent, and the values say so (`extraction_incomplete`).

`package_read` itself imports nothing that asks a model: this module is handed to it, as
`PackageDeps.values`, by the task's entry point.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Engine
from sqlalchemy import text as sql

from assay_schemas.extraction import FORMS, NOTE_CODES, SCHEMA_VERSION
from assay_workers.worker import ask, extract, model, split
from assay_workers.worker.billed import billed_call
from assay_workers.worker.budget import Budget
from assay_workers.worker.context import ModelClient, Part
from assay_workers.worker.extract import EXTRACTION_INCOMPLETE, Found
from assay_workers.worker.package_read import (
    NO_INGEST_MODEL,
    Bound,
    Envelope,
    EnvelopeRead,
    Extracted,
    FormFile,
    ReadStopped,
    Values,
)
from assay_workers.worker.pagetext import PageTexts
from assay_workers.worker.values import masked

log = logging.getLogger("assay.worker")

STEP = "package_extract"
SPLIT_STEP = "package_split"
# How a part came to be: the person chose the file's kind (a document's part is found by
# `rule` or by `model`).
BY_KIND = "kind"
NOT_RECORDED = ask.NOT_RECORDED

USAGE = sql(
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, package_id, page_no, input_tokens, output_tokens, cost, request_id, duration_ms) "
    "VALUES (:tenant, :job, :service, :operation, :model, :version, :step, :package, :page, "
    ":tokens_in, :tokens_out, :cost, :request, :duration)"
)


def _entry(form_type: str, found: Found, offset: int) -> dict[str, Any]:
    return {
        "name": found.name,
        "label": found.label,
        # A sensitive value: its last four characters, and no more.
        "value": masked(found.value) if found.sensitive else found.value,
        "masked": found.sensitive,
        # Its page within its own file.
        "page": found.page - offset,
        "confidence": found.confidence,
        "grounded": found.grounded,
        "grounded_by": found.grounded_by,
        "text_layer_match": found.text_layer_match,
        "as_written": found.as_written,
        "parts_disagreed": found.disagreed,
        "label_check": found.label_check if found.grounded else None,
        # What kind of value it is, by the form's own schema.
        "kind": FORMS[form_type].kinds.get(found.name),
    }


def _record(
    engine: Engine,
    who: Bound,
    wm: model.WorkerModel,
    question: ask.Question[Any],
    sent: ask.Sent,
) -> None:
    """The call returned: it was billed. Its usage row, before anything is made of the reply."""
    row = {
        "tenant": who.tenant_id,
        "job": ask.JOB,
        "service": model.SERVICE,
        "operation": model.OPERATION,
        "model": wm.model_id,
        "version": wm.profile_id,
        "step": question.step,
        "package": who.package_id,
        "page": question.page,
        "tokens_in": sent.reply.input_tokens,
        "tokens_out": sent.reply.output_tokens,
        "cost": model.cost(sent.reply, wm),
        "request": sent.reply.request_id,
        "duration": sent.duration_ms,
    }
    # Counted in the worker's own total, whether or not the row below can be written.
    billed_call(
        service=model.SERVICE, operation=model.OPERATION, step=question.step, cost=row["cost"]
    )
    try:
        with engine.begin() as conn:
            conn.execute(USAGE, row)
    except Exception:
        # Numbers, names and Bedrock's request ID: no content.
        log.error(
            NOT_RECORDED,
            extra=who.fields
            | {
                "service": model.SERVICE,
                "operation": model.OPERATION,
                "model_version": wm.profile_id,
                "step": question.step,
                "page_no": question.page,
                "input_tokens": sent.reply.input_tokens,
                "output_tokens": sent.reply.output_tokens,
                "cost": str(row["cost"]),
                "request_id": sent.reply.request_id,
            },
        )
        raise


def values(
    texts: PageTexts,
    forms: Sequence[FormFile],
    budget: Budget,
    who: Bound,
    *,
    engine: Engine,
    models: ModelClient,
    date_order: str | None,
    threshold: float,
) -> Extracted:
    """Read each form file's values. `texts` holds the package's pages under the package's
    own numbers. Raises `ReadStopped` if the tenant has no usable ingest model, and
    `model.ModelFailed` (after recording every call that returned) if a call could not be
    made at all."""
    if not forms:
        return Extracted()
    try:
        wm = ask.worker_model_of(engine)
    except ask.NoIngestModel:
        raise ReadStopped(NO_INGEST_MODEL) from None
    parts = [
        Part(
            id=uuid.uuid4(),
            start_page=form.first,
            end_page=form.last,
            form_type=form.form_type,
            method=BY_KIND,
            confidence=None,
        )
        for form in forms
    ]

    def asker(
        questions: Sequence[ask.Question[extract.Checked]],
    ) -> list[ask.Answer[extract.Checked]]:
        # Each question is the extract step's own, recorded under this step's name.
        mine = [_as_step(question) for question in questions]
        return ask.ask_with(
            models,
            wm,
            budget,
            lambda question, sent: _record(engine, who, wm, question, sent),
            mine,
        )

    got = extract.read_forms(
        texts,
        parts,
        model=lambda: wm,
        asker=asker,
        date_order=date_order,
        threshold=threshold,
        # Nothing of a package is stored whole: no value is unmasked.
        whole=lambda results: (results, 0),
    )
    by_part = {part.id: fields for part, fields in got.results}
    out = Extracted(
        count=len(got.every),
        flagged=got.ungrounded,
        model_calls=sum(answer.calls for answer in got.answers),
    )
    for form, part in zip(forms, parts, strict=True):
        out.forms[form.index] = form.form_type
        out.fields[form.index] = [
            _entry(form.form_type, found, form.first - 1) for found in by_part.get(part.id, [])
        ]
    out.summary = {
        "schema_version": SCHEMA_VERSION,
        # The inference profile the values were read with, as a document's fields object
        # names it.
        "model_version": wm.profile_id,
        "forms": len(forms),
        "fields": out.count,
        "fields_flagged": out.flagged,
        "fields_low_confidence": got.low,
        "model_calls": out.model_calls,
        "model_retries": sum(answer.retries for answer in got.answers),
        # Why each answer that was refused was refused: a fixed code to a count.
        "answers_refused": ask.refused_counts(got.answers),
        # Two lists, as a document's step records them: reasons a person should look, and
        # notes, which never are one.
        "review": sorted(got.review - NOTE_CODES),
        "notes": sorted(got.review & NOTE_CODES),
        "field_threshold": threshold,
    }
    return out


def _as_step[T](question: ask.Question[T], step: str = STEP, before: int = 0) -> ask.Question[T]:
    """The question as asked, under this step's name and at the page as the package numbers
    it (`before`: its pages before the file)."""
    import dataclasses

    page = None if question.page is None else question.page + before
    return dataclasses.replace(question, step=step, page=page)


def envelope(
    texts: PageTexts,
    before: int,
    budget: Budget,
    who: Bound,
    *,
    engine: Engine,
    models: ModelClient,
    date_order: str | None,
    threshold: float,
    split_threshold: float,
) -> EnvelopeRead:
    """The forms inside one envelope, each with its values. `texts`: the envelope's own
    pages, from 1. Raises `model.ModelFailed` as `values` does."""
    try:
        wm = ask.worker_model_of(engine)
    except ask.NoIngestModel:
        return EnvelopeRead()

    def asking[T](step: str) -> Callable[[Sequence[ask.Question[T]]], list[ask.Answer[T]]]:
        return lambda questions: ask.ask_with(
            models,
            wm,
            budget,
            lambda question, sent: _record(engine, who, wm, question, sent),
            [_as_step(question, step, before) for question in questions],
        )

    assigned = split.assign(texts, wm, asking(SPLIT_STEP), threshold=split_threshold)
    calls = sum(answer.calls for answer in assigned.answers)
    if assigned.skipped:
        return EnvelopeRead(
            summary={"review": [EXTRACTION_INCOMPLETE], "model_calls": calls}, model_calls=calls
        )
    parts = split.parts_of(assigned.placed, len(texts))
    got = extract.read_forms(
        texts,
        [part for part in parts if part.form_type in FORMS],
        model=lambda: wm,
        asker=asking(STEP),
        date_order=date_order,
        threshold=threshold,
        whole=lambda results: (results, 0),
    )
    by_part = {part.id: fields for part, fields in got.results}
    calls += sum(answer.calls for answer in got.answers)
    reasons = got.review | assigned.review
    return EnvelopeRead(
        parts=[
            {
                "form_type": part.form_type,
                "start_page": part.start_page,
                "end_page": part.end_page,
                "method": part.method,
                "confidence": part.confidence,
                "fields": [_entry(part.form_type, found, 0) for found in by_part.get(part.id, [])],
            }
            for part in parts
        ],
        summary={
            "schema_version": SCHEMA_VERSION,
            "model_version": wm.profile_id,
            "parts": len(parts),
            "pages_by_rule": assigned.by_rule,
            "fields": len(got.every),
            "fields_flagged": got.ungrounded,
            "fields_low_confidence": got.low,
            "model_calls": calls,
            "answers_refused": ask.refused_counts([*assigned.answers, *got.answers]),
            "review": sorted(reasons - NOTE_CODES),
            "notes": sorted(reasons & NOTE_CODES),
            "field_threshold": threshold,
            "split_threshold": split_threshold,
        },
        count=len(got.every),
        flagged=got.ungrounded,
        model_calls=calls,
    )


def envelope_for(
    engine: Engine,
    models: ModelClient,
    *,
    date_order: str | None,
    threshold: float,
    split_threshold: float,
) -> Envelope:
    """What the entry point hands the read as `PackageDeps.envelope`."""

    def run(texts: PageTexts, before: int, budget: Budget, who: Bound) -> EnvelopeRead:
        return envelope(
            texts,
            before,
            budget,
            who,
            engine=engine,
            models=models,
            date_order=date_order,
            threshold=threshold,
            split_threshold=split_threshold,
        )

    return run


def values_for(
    engine: Engine, models: ModelClient, *, date_order: str | None, threshold: float
) -> Values:
    """What the entry point hands the read as `PackageDeps.values`: the extraction, with the
    task's bound session, its model client and the extract step's two settings."""

    def run(texts: PageTexts, forms: Sequence[FormFile], budget: Budget, who: Bound) -> Extracted:
        return values(
            texts,
            forms,
            budget,
            who,
            engine=engine,
            models=models,
            date_order=date_order,
            threshold=threshold,
        )

    return run
