"""Step 7, signer details (BUILD_SPEC.md section 8; build step 6, second half, stage 3b).

1. **The audit trail.** The tenant's ingest model reads the audit-trail part into `signers`
   (source `audit_trail`) and `signing_events`: one call a part, the part's text as data.
   A document with no audit-trail part makes no call.
2. **Every value is checked and typed here, in code, before it goes to the database**
   (question B, 2026-11-29). A time must be a time with its zone; an address must be an IP
   address; an email must look like one. A value that is not is left out (the column stays
   empty) and counted in the step's event. It never reaches the database, so the database
   never has a reason to quote it in an error. Text is cut to its column's limit and loses
   its control characters.
3. **The envelope ID** is kept as a field of the audit-trail part, marked grounded if it is
   on the part's pages.

**The signature check is not made yet** (owner, 2026-11-29). `pyHanko` reads the PDF, so its
check runs in a sandbox child, and that job arrives with `pyHanko` on or after 2026-12-03.
Until then `Deps.signature` is None: the step writes **no** `signature_check` row, flags
nothing, and its event says `signature_check: not_available`. Nothing claims a check was
made. When the job exists it is handed in as `Deps.signature`, and the rest of this step is
as it is: one row an attempt, a changed PDF flagged (`signature_modified`), a check that
could not finish flagged (`signature_unchecked`; decision 9) and never a failure.

**An audit trail that gives nothing is flagged** (owner, 2026-11-29, after the first run in
dev: a valid answer with no signer in it raised nothing). For each audit-trail part, whatever
the reason: no signer read from it is `no_signer_read`, no signing event read from it is
`no_signing_event_read`. A value left out in code (point 2) is `value_dropped`.

Reasons for review recorded here (applied in stage 4): `validation_failed`,
`page_text_truncated`, `extraction_incomplete` (the cost cap had no room for the call, or the
audit trail is longer than one call), `no_signer_read`, `no_signing_event_read`,
`value_dropped`, and the two signature reasons above.

Nothing here logs a value, and nothing a model returned becomes a key, a path or SQL.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text as sql

from assay_schemas.extraction import (
    AUDIT_TRAIL,
    CODE,
    SCHEMA_VERSION,
    AuditTrail,
    strict_schema,
)
from assay_workers.sandbox.runner import SandboxError, SandboxNotStarted
from assay_workers.worker import ask, grounding
from assay_workers.worker.context import (
    CONTINUE,
    NOT_ELIGIBLE,
    Deps,
    Document,
    Part,
    SignatureResult,
    Source,
    event,
)
from assay_workers.worker.model import Tool
from assay_workers.worker.pagetext import NotInHand
from assay_workers.worker.values import VALUE_DROPPED, clean, json_text

log = logging.getLogger("assay.worker")

STEP = "signers"
MAX_OUTPUT_TOKENS = 4_096
SOURCE = "audit_trail"
ENVELOPE_FIELD = "envelope_id"

VALIDATION_FAILED = "validation_failed"
PAGE_TEXT_TRUNCATED = "page_text_truncated"
EXTRACTION_INCOMPLETE = "extraction_incomplete"
NO_SIGNER_READ = "no_signer_read"
NO_SIGNING_EVENT_READ = "no_signing_event_read"
SIGNATURE_MODIFIED = "signature_modified"
SIGNATURE_UNCHECKED = "signature_unchecked"

# The signature check's four results (migration 0014), and what the event says when no check
# was made at all.
NONE, NOT_MODIFIED, MODIFIED, UNCHECKED = "none", "not_modified", "modified", "unchecked"
RESULTS = frozenset({NONE, NOT_MODIFIED, MODIFIED, UNCHECKED})
NOT_AVAILABLE = "not_available"
INTACT: Mapping[str, bool | None] = {
    NOT_MODIFIED: True,
    MODIFIED: False,
    NONE: None,
    UNCHECKED: None,
}
CHECK_ENDED_BADLY = "the signature check did not end well"

MAX_NAME_CHARS = 200
MAX_EMAIL_CHARS = 254
MAX_ENVELOPE_CHARS = 100
EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,189}")

TOOL = Tool(
    name="record_signing",
    description="Record what an e-signature audit trail says about who signed and when.",
    schema=strict_schema(AuditTrail),
)
INSTRUCTIONS = (
    "The pages are an e-signature service's audit trail. Record:\n"
    "- envelope_id: the envelope or transaction identifier, as written.\n"
    "- signers: each person the trail names as a signer, with name, email and signed_at "
    "(when that signer signed).\n"
    "- events: each event the trail lists (sent, viewed, signed, and so on), with the "
    "signer it is about (1 for the first entry of signers, 2 for the second; 0 if it names "
    "none), what happened in a few words, occurred_at, ip_address and auth_method (how the "
    "signer was authenticated).\n"
    "A signer's signed time is one event, even when the trail has no list of events: if the "
    "trail gives a signer's signed time and lists no signing event for that signer, record "
    'one event for it, "Signed", with that signer, the signed time as occurred_at, and the '
    "IP address and authentication the trail gives for the signing.\n"
    "Write every time in ISO 8601 with its offset from UTC, for example "
    "2026-11-02T14:05:00+00:00. If the trail does not give the time zone, leave the time "
    "empty. Use an empty string for anything the trail does not say, and still record the "
    "signer or the event it belongs to. Record only what the trail says: never guess a "
    "value."
)

SIGNER_ROW = sql(
    "INSERT INTO assay.signers (id, tenant_id, document_id, attempt, name, email, signed_at, "
    "source) VALUES (:id, :tenant, :document, :attempt, :name, :email, :signed_at, :source)"
)
EVENT_ROW = sql(
    "INSERT INTO assay.signing_events (tenant_id, document_id, attempt, signer_id, event, "
    "occurred_at, ip_address, auth_method) VALUES (:tenant, :document, :attempt, :signer, "
    ":event, :occurred_at, CAST(:ip AS inet), :auth)"
)
FIELD_ROW = sql(
    "INSERT INTO assay.extracted_fields (tenant_id, document_id, attempt, part_id, field, "
    "value, page_no, confidence, schema_version, model_version, grounded, text_layer_match, "
    "masked) VALUES (:tenant, :document, :attempt, :part, :field, CAST(:value AS jsonb), "
    ":page, :confidence, :schema, :version, :grounded, :layer, :masked)"
)
SIGNATURE_ROW = sql(
    "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, envelope_id, "
    "result, signatures) VALUES (:tenant, :document, :attempt, :intact, :envelope, :result, "
    ":signatures)"
)


@dataclass
class Typed:
    """What one audit trail gave, checked and typed. `dropped` counts the values that were
    not what their column holds and were left out."""

    part: Part
    envelope_id: str | None = None
    signers: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    dropped: int = 0


def moment(value: str) -> dt.datetime | None:
    """A time with its zone, or nothing. Never a guess at a zone."""
    text = value.strip()
    if not text or len(text) > 64:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def address(value: str) -> str | None:
    """An IP address in its plain form, or nothing."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def email_of(value: str) -> str | None:
    text = value.strip()
    return text if len(text) <= MAX_EMAIL_CHARS and EMAIL.fullmatch(text) else None


def typed(part: Part, trail: AuditTrail) -> Typed:
    """The trail's values as the database's columns hold them. A value of the wrong type is
    left out and counted; it is never sent."""
    out = Typed(part=part, envelope_id=clean(trail.envelope_id, MAX_ENVELOPE_CHARS))

    def kept[T](raw: str, value: T | None) -> T | None:
        if value is None and raw.strip():
            out.dropped += 1
        return value

    for signer in trail.signers:
        out.signers.append(
            {
                "id": uuid.uuid4(),
                "name": clean(signer.name, MAX_NAME_CHARS),
                "email": kept(signer.email, email_of(signer.email)),
                "signed_at": kept(signer.signed_at, moment(signer.signed_at)),
            }
        )
    for entry in trail.events:
        what = clean(entry.event, MAX_NAME_CHARS)
        if what is None:
            out.dropped += 1
            continue
        known = 1 <= entry.signer <= len(out.signers)
        if entry.signer and not known:
            out.dropped += 1
        out.events.append(
            {
                "signer": out.signers[entry.signer - 1]["id"] if known else None,
                "event": what,
                "occurred_at": kept(entry.occurred_at, moment(entry.occurred_at)),
                "ip": kept(entry.ip_address, address(entry.ip_address)),
                "auth": clean(entry.auth_method, MAX_NAME_CHARS),
            }
        )
    return out


def _check(given: Mapping[str, Any]) -> AuditTrail:
    return AuditTrail.model_validate(dict(given))


def check_signature(doc: Document, deps: Deps, source: Source) -> SignatureResult | None:
    """The signature check, if the task has one. None: no check was made, and nothing may
    say one was. A check that could not finish is `unchecked` (decision 9): the document
    goes on, flagged."""
    if deps.signature is None:
        return None
    try:
        result = deps.signature(source.fetch())
    except SandboxNotStarted:
        # The task could not start the child: the task's failure, not the file's.
        raise
    except SandboxError as exc:
        log.error(CHECK_ENDED_BADLY, extra=doc.fields | {"ending": exc.reason})
        return SignatureResult(result=UNCHECKED, signatures=0)
    if result.result not in RESULTS or result.signatures < 0:
        log.error(CHECK_ENDED_BADLY, extra=doc.fields | {"ending": "bad_result"})
        return SignatureResult(result=UNCHECKED, signatures=0)
    return result


def signers(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    if source.parts is None:
        raise NotInHand
    trails = [part for part in source.parts if part.form_type == AUDIT_TRAIL]
    review: set[str] = set()

    questions: list[ask.Question[AuditTrail]] = []
    for part in trails:
        pages = list(range(part.start_page, part.end_page + 1))
        found = ask.windows(texts, pages)
        window = found[0]
        if len(found) > 1:
            # Longer than one call: the first call's pages are read, and the rest flagged.
            review.add(EXTRACTION_INCOMPLETE)
        if window.cut:
            review.add(PAGE_TEXT_TRUNCATED)
        questions.append(
            ask.Question(
                step=STEP,
                instructions=INSTRUCTIONS,
                block=ask.window_block(window),
                tool=TOOL,
                max_tokens=MAX_OUTPUT_TOKENS,
                page=window.first,
                check=_check,
            )
        )
    answers = ask.ask(deps, doc, source, questions) if questions else []

    read: list[Typed] = []
    for part, answer in zip(trails, answers, strict=True):
        got = None if answer.value is None else typed(part, answer.value)
        if got is not None:
            read.append(got)
        elif answer.skipped:
            review.add(EXTRACTION_INCOMPLETE)
        else:
            review.add(VALIDATION_FAILED)
        # An audit trail was found: whatever the reason, one that gave no signer, or no
        # signing event, is never silent.
        if got is None or not got.signers:
            review.add(NO_SIGNER_READ)
        if got is None or not got.events:
            review.add(NO_SIGNING_EVENT_READ)
    if any(trail.dropped for trail in read):
        review.add(VALUE_DROPPED)

    checked = check_signature(doc, deps, source)
    if checked is not None and checked.result == MODIFIED:
        review.add(SIGNATURE_MODIFIED)
    if checked is not None and checked.result == UNCHECKED:
        review.add(SIGNATURE_UNCHECKED)

    version = None if source.model is None else source.model.profile_id
    fields: list[dict[str, Any]] = []
    for trail in read:
        if trail.envelope_id is None:
            continue
        trail_pages = range(trail.part.start_page, trail.part.end_page + 1)
        on_page = next(
            (
                n
                for n in trail_pages
                if grounding.confirms(CODE, trail.envelope_id, texts.page(n).text)
            ),
            None,
        )
        fields.append(
            {
                "tenant": doc.tenant_id,
                "document": doc.document_id,
                "attempt": doc.attempt,
                "part": trail.part.id,
                "field": ENVELOPE_FIELD,
                "value": json_text(trail.envelope_id),
                "page": on_page,
                "confidence": None,
                "schema": SCHEMA_VERSION,
                "version": version,
                "grounded": on_page is not None,
                "layer": None,
                "masked": False,
            }
        )

    base = {"tenant": doc.tenant_id, "document": doc.document_id, "attempt": doc.attempt}
    signer_rows = [base | signer | {"source": SOURCE} for trail in read for signer in trail.signers]
    event_rows = [base | entry for trail in read for entry in trail.events]
    detail = {
        "audit_trail": bool(trails),
        "signers": len(signer_rows),
        "signing_events": len(event_rows),
        "values_dropped": sum(trail.dropped for trail in read),
        "signature_check": NOT_AVAILABLE if checked is None else checked.result,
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
            log.warning("superseded while reading signers; nothing written", extra=doc.fields)
            return NOT_ELIGIBLE
        if signer_rows:
            conn.execute(SIGNER_ROW, signer_rows)
        if event_rows:
            conn.execute(EVENT_ROW, event_rows)
        if fields:
            conn.execute(FIELD_ROW, fields)
        if checked is not None:
            envelope = next((t.envelope_id for t in read if t.envelope_id is not None), None)
            conn.execute(
                SIGNATURE_ROW,
                base
                | {
                    "intact": INTACT[checked.result],
                    "envelope": envelope,
                    "result": checked.result,
                    "signatures": checked.signatures,
                },
            )
        event(conn, doc, STEP, CONTINUE, detail)

    # For `embed`, which makes the final status from every step's reasons for review.
    source.review.update(review)
    # For the fields object (the tenant's bucket): what the trail said, whole.
    source.trail = {
        "signature_check": detail["signature_check"],
        "trails": [
            {
                "part_id": str(trail.part.id),
                "envelope_id": trail.envelope_id,
                "signers": [
                    {
                        "name": s["name"],
                        "email": s["email"],
                        "signed_at": None if s["signed_at"] is None else s["signed_at"].isoformat(),
                    }
                    for s in trail.signers
                ],
                "events": [
                    {
                        "signer": next(
                            (i for i, s in enumerate(trail.signers, 1) if s["id"] == e["signer"]),
                            None,
                        ),
                        "event": e["event"],
                        "occurred_at": (
                            None if e["occurred_at"] is None else e["occurred_at"].isoformat()
                        ),
                        "ip_address": e["ip"],
                        "auth_method": e["auth"],
                    }
                    for e in trail.events
                ],
            }
            for trail in read
        ],
    }
    numbers = {k: v for k, v in detail.items() if isinstance(v, int) and not isinstance(v, bool)}
    log.info("signers read", extra={**doc.fields, **numbers})
    return CONTINUE
