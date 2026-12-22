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

**The signature check** (owner, 2026-11-29 and 2026-12-02). `pyHanko` reads the PDF, so the
check runs in a sandbox child (`sandbox.jobs.signature`), handed in as `Deps.signature`. It
says whether the PDF changed after it was signed, never who signed it, and it reads no time.
One `signature_check` row an attempt; a changed PDF is flagged (`signature_modified`); a
check that could not finish is flagged (`signature_unchecked`; decision 9) and is never a
failure. A signature made by an older method (owner, 2026-12-03) is its own result and is
not flagged: `older_method` (not checked) or `unchanged_sha1` (its SHA-1 digest matches).
With no checker (`Deps.signature` None) the step writes **no** row, flags nothing,
and its event says `signature_check: not_available`: nothing claims a check was made.

**An audit trail that gives nothing is flagged** (owner, 2026-11-29, after the first run in
dev: a valid answer with no signer in it raised nothing). For each audit-trail part, whatever
the reason: no signer read from it is `no_signer_read`, no signing event read from it is
`no_signing_event_read`. A value left out in code (point 2) is `value_dropped`.

**An answer that names a signer and no event at all is asked once more** (owner,
2026-12-02, after file 33 in dev: about one answer in ten on the made-up certificates had
its signers and an empty list of events, whatever the number of signers). The instructions
make a signer's signed time an event, so such an answer lacks what they ask for. It is kept:
if the second answer has no event either, the signers stand and `no_signing_event_read` is
raised, as before.

Reasons for review recorded here (applied in stage 4): `validation_failed`,
`page_text_truncated`, `extraction_incomplete` (the cost cap had no room for the call, or the
audit trail is longer than one call), `no_signer_read`, `no_signing_event_read`,
`value_dropped`, and the two signature reasons above.

4. **Stamps on the pages** (owner, 2026-12-01 and 2026-12-02; `stamps`). A signature
   stamp (a name with a date and a time in brackets) and the envelope ID stamped in a
   page's heading are read by rule, in code, on the pages of forms only: never by a
   model, and never on an audit-trail page. Each is a `signature_stamps` row: a slice
   of its page's text. When the document has an audit trail too, the two are compared
   here, from this attempt's own values: a stamp that names someone the trail does not
   have as signed (`signers_disagree`), a time more than two minutes from the trail's
   (`signing_times_disagree`), and an envelope stamp that is not the trail's envelope
   ID or one of several (`envelope_ids_disagree`) are reasons for review. A time that
   cannot be compared, and a signer of the trail with no stamp, are notes: counted in
   the event, never a reason. **A stamp is what the page shows, never a signer**: no
   stamp becomes a `signers` row, and a stamp's time is no signer's.

Nothing here logs a value, and nothing a model returned or a page says becomes a key, a
path or SQL.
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
from assay_schemas.signing import ENVELOPE, NOT_COMPARABLE, SIGNATURE, WHEN, WHO, is_signing
from assay_workers.sandbox.runner import (
    SIGNATURE_MODIFIED_WHYS,
    SIGNATURE_NOT_MODIFIED_WHYS,
    SIGNATURE_OLDER_METHOD_WHYS,
    SIGNATURE_UNCHECKED_WHYS,
    SandboxError,
    SandboxNotStarted,
)
from assay_workers.worker import ask, chunking, grounding, stamps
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
from assay_workers.worker.pagetext import OCR, NotInHand, PageTexts
from assay_workers.worker.values import VALUE_DROPPED, clean, json_text

log = logging.getLogger("assay.worker")

STEP = "signers"
# As the split's and the extract step's, for every model (owner, 2026-12-04; 4,096
# before): thinking counts toward the cap.
MAX_OUTPUT_TOKENS = 8_192
SOURCE = "audit_trail"
ENVELOPE_FIELD = "envelope_id"

VALIDATION_FAILED = "validation_failed"
PAGE_TEXT_TRUNCATED = "page_text_truncated"
EXTRACTION_INCOMPLETE = "extraction_incomplete"
NO_SIGNER_READ = "no_signer_read"
NO_SIGNING_EVENT_READ = "no_signing_event_read"
SIGNATURE_MODIFIED = "signature_modified"
SIGNATURE_UNCHECKED = "signature_unchecked"

# The signature check's results (migrations 0014 and 0020), and what the event says when no
# check was made at all. Two are for a signature made by an older method (owner,
# 2026-12-03): `older_method`, which is not checked, and `unchanged_sha1`, whose SHA-1
# digest of the file still matches. **Neither is a reason for review, and neither is ever
# `intact`**: that column says a signature was checked the stronger way and holds.
NONE, NOT_MODIFIED, MODIFIED, UNCHECKED = "none", "not_modified", "modified", "unchecked"
OLDER_METHOD, UNCHANGED_SHA1 = "older_method", "unchanged_sha1"
RESULTS = frozenset({NONE, NOT_MODIFIED, MODIFIED, UNCHECKED, OLDER_METHOD, UNCHANGED_SHA1})
NOT_AVAILABLE = "not_available"
INTACT: Mapping[str, bool | None] = {
    NOT_MODIFIED: True,
    MODIFIED: False,
    NONE: None,
    UNCHECKED: None,
    OLDER_METHOD: None,
    UNCHANGED_SHA1: None,
}
CHECK_ENDED_BADLY = "the signature check did not end well"
CHECK_SAID_WHY = "the signature check gave its reason"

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
    # Owner, 2026-12-03, as measured: on a trail written as a history table every row
    # came back in 19 answers of 20 with this sentence, in 5 of 10 without it.
    "A trail that lists its history as a table has one event for each row of the table: "
    "record every row, in the trail's order, and leave none out. A row about the document "
    "as a whole and not about one signer (the document was completed, the completed "
    "document was sent) is an event too, with signer 0.\n"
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
    "masked, kind) VALUES (:tenant, :document, :attempt, :part, :field, "
    "CAST(:value AS jsonb), :page, :confidence, :schema, :version, :grounded, :layer, :masked, "
    ":kind)"
)
SIGNATURE_ROW = sql(
    "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, envelope_id, "
    "result, signatures) VALUES (:tenant, :document, :attempt, :intact, :envelope, :result, "
    ":signatures)"
)


STAMP_ROW = sql(
    "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
    "platform, name, time_written, stamp_time, envelope_id, char_start, char_end, "
    "word_start, word_end, text_layer_match, signer_id, comparison) VALUES (:tenant, "
    ":document, :attempt, :page, :kind, :platform, :name, :time_written, :stamp_time, "
    ":envelope, :char_start, :char_end, :word_start, :word_end, :layer, :signer, "
    ":comparison)"
)
MAX_TIME_CHARS = 64
SAME, ABSENT = "same", "absent"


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


def _no_event(trail: AuditTrail) -> bool:
    """An answer that names a signer and gives no event at all: asked once more, and kept."""
    return bool(trail.signers) and not trail.events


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
    why = signature_why(result)
    if why is not None:
        # Which rule decided, as a code: what lets a `modified` or an `unchecked` be
        # explained without the file. A handled outcome: not an error, no alarm.
        log.info(
            CHECK_SAID_WHY,
            extra=doc.fields
            | {"result": result.result, "signatures": result.signatures, "why": why},
        )
    return result


def signature_why(checked: SignatureResult | None) -> str | None:
    """Why the check's answer is `modified`, `unchecked` or `older_method`, or that a
    `not_modified` answer was read with the one tolerance: its code from the fixed set
    (`runner.SIGNATURE_WHYS`), and only a code that goes with that answer. None for every
    other answer, for a check that was not made,
    and for one whose child did not end well (that ending is in the task's log, as an error).
    Anything else a checker gave as its reason is left out."""
    if checked is None:
        return None
    if checked.result == MODIFIED and checked.why in SIGNATURE_MODIFIED_WHYS:
        return checked.why
    if checked.result == UNCHECKED and checked.why in SIGNATURE_UNCHECKED_WHYS:
        return checked.why
    if checked.result == NOT_MODIFIED and checked.why in SIGNATURE_NOT_MODIFIED_WHYS:
        return checked.why
    if checked.result == OLDER_METHOD and checked.why in SIGNATURE_OLDER_METHOD_WHYS:
        return checked.why
    return None


def trail_signers(read: list[Typed]) -> list[stamps.TrailSigner]:
    """Every signer of every audit trail that was read, as one list, for the comparison with
    the stamps: whether the trail has each as signed (a signed time, or a signing event), and
    when."""
    out: list[stamps.TrailSigner] = []
    for trail in read:
        for signer in trail.signers:
            signing = [
                entry
                for entry in trail.events
                if entry["signer"] == signer["id"] and is_signing(entry["event"])
            ]
            at = signer["signed_at"] or next(
                (e["occurred_at"] for e in signing if e["occurred_at"] is not None), None
            )
            out.append(
                stamps.TrailSigner(
                    id=signer["id"],
                    name=signer["name"],
                    signed=signer["signed_at"] is not None or bool(signing),
                    signed_at=at,
                )
            )
    return out


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


def read_stamps(texts: PageTexts, trails: list[Part], read: list[Typed]) -> stamps.Compared:
    """The stamps on the pages of forms, held to the audit trails that were read. Never a page
    of an audit trail: the trail must not agree with itself."""
    trail_pages = {n for part in trails for n in range(part.start_page, part.end_page + 1)}

    def form_texts() -> Any:
        for number in range(1, len(texts) + 1):
            if number not in trail_pages:
                page = texts.page(number)
                if not page.unread:
                    yield number, page.text

    found, over = stamps.read(form_texts())
    compared = stamps.compare(
        found,
        # With no audit trail read, or one that names no signer, a signature stamp is
        # compared with nothing (`stamps.compare`).
        signers=trail_signers(read) if read else None,
        envelope_ids=[trail.envelope_id for trail in read if trail.envelope_id is not None],
    )
    return stamps.Compared(
        stamps=compared.stamps,
        review=compared.review,
        without_stamp=compared.without_stamp,
        over=over,
    )


def stamp_rows(texts: PageTexts, found: tuple[stamps.Stamp, ...]) -> list[dict[str, Any]]:
    """The stamps as rows: each with its words' positions on its page and, on a page read by
    OCR that kept its text layer, whether the stamp is in that too."""
    rows: list[dict[str, Any]] = []
    by_page: dict[int, list[stamps.Stamp]] = {}
    for stamp in found:
        by_page.setdefault(stamp.page, []).append(stamp)
    for number, on_page in sorted(by_page.items()):
        page = texts.page(number)
        places = chunking.word_places(page.text, page.words) if page.words else None
        layer = (
            _flat(page.text_layer) if page.source == OCR and page.text_layer is not None else None
        )
        for stamp in on_page:
            words = chunking.words_in(chunking.Span(stamp.start, stamp.end), places)
            match = None
            if layer is not None:
                match = SAME if _flat(page.text[stamp.start : stamp.end]) in layer else ABSENT
            rows.append(
                {
                    "page": number,
                    "kind": stamp.kind,
                    "platform": stamp.platform,
                    # A value from the page, like every extracted value: cleaned and cut to
                    # its bound before it is sent anywhere.
                    "name": None
                    if stamp.name is None
                    else clean(stamp.name, stamps.MAX_NAME_CHARS),
                    "time_written": (
                        None
                        if stamp.time_written is None
                        else clean(stamp.time_written, MAX_TIME_CHARS)
                    ),
                    "stamp_time": stamp.stamp_time,
                    "envelope": stamp.envelope_id,
                    "char_start": stamp.start,
                    "char_end": stamp.end,
                    "word_start": None if words is None else words[0],
                    "word_end": None if words is None else words[1],
                    "layer": match,
                    "signer": stamp.signer_id,
                    "comparison": stamp.comparison,
                }
            )
    return rows


def signers(doc: Document, deps: Deps, source: Source) -> str:
    texts = ask.texts_in_hand(source)
    if source.parts is None:
        raise NotInHand
    trails = [part for part in source.parts if part.form_type == AUDIT_TRAIL]
    review: set[str] = set()

    questions: list[ask.Question[AuditTrail]] = []
    for part in trails:
        pages = list(range(part.start_page, part.end_page + 1))
        # For a model with a higher price for long prompts, a window is also sized in
        # bytes (owner, 2026-12-04). For any other model: nothing, as before.
        room = ask.text_room(ask.model_in_hand(deps, source), instructions=INSTRUCTIONS, tool=TOOL)
        found = ask.windows(texts, pages, max_bytes=room)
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
                incomplete=_no_event,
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

    # Stamps on the pages, read by rule, and their comparison with the audit trail.
    compared = read_stamps(texts, trails, read)
    review |= compared.review
    stamped = stamp_rows(texts, compared.stamps)
    signature_stamps = [s for s in compared.stamps if s.kind == SIGNATURE]
    on_a_trail = {n for part in trails for n in range(part.start_page, part.end_page + 1)}
    form_pages_unread = sum(
        1
        for number in range(1, len(texts) + 1)
        if number not in on_a_trail and texts.page(number).unread
    )

    checked = check_signature(doc, deps, source)
    if checked is not None and checked.result == MODIFIED:
        review.add(SIGNATURE_MODIFIED)
    if checked is not None and checked.result == UNCHECKED:
        review.add(SIGNATURE_UNCHECKED)

    version = None if source.model is None else source.model.profile_id
    fields: list[dict[str, Any]] = []
    # The envelope IDs this step stores whole, for the extract step (owner, 2026-12-04):
    # each envelope stamp read by rule, and below each audit trail's that is on its pages.
    envelope_ids = [
        s.envelope_id for s in compared.stamps if s.kind == ENVELOPE and s.envelope_id is not None
    ]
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
        if on_page is not None:
            envelope_ids.append(trail.envelope_id)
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
                # An identifier (migration 0031): kept as the trail writes it.
                "kind": CODE,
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
        # Stamps on the pages (owner, 2026-12-01): how many signature stamps were read
        # and on how many pages, what their comparison with the audit trail found, and
        # the envelope stamps. Counts: no name, time or ID is in an event.
        "stamps": len(signature_stamps),
        "stamp_pages": len({s.page for s in signature_stamps}),
        # Whether any stamp was held to the trail: not when no trail was read, and not
        # when the trail names no signer (owner, 2026-12-02).
        "stamps_compared": any(s.comparison is not None for s in signature_stamps),
        "stamps_who_disagree": sum(1 for s in signature_stamps if s.comparison == WHO),
        "stamps_when_disagree": sum(1 for s in signature_stamps if s.comparison == WHEN),
        "stamps_not_comparable": sum(1 for s in signature_stamps if s.comparison == NOT_COMPARABLE),
        "signers_without_stamp": len(compared.without_stamp),
        "envelope_stamps": sum(1 for s in compared.stamps if s.kind == ENVELOPE),
        "stamps_over_limit": compared.over,
        "stamp_pages_unread": form_pages_unread,
        "signature_check": NOT_AVAILABLE if checked is None else checked.result,
        "model_calls": sum(answer.calls for answer in answers),
        "model_retries": sum(answer.retries for answer in answers),
        # Why each answer the step refused was refused: a fixed code to a count, and
        # nothing of an answer (owner, 2026-12-05).
        "answers_refused": ask.refused_counts(answers),
        "review": sorted(review),
    }
    # Why the check's answer is `modified` or `unchecked` (owner, 2026-12-03): its code, kept
    # with the step's result so that it can be counted without reading logs. The key is there
    # only for an answer that has a reason.
    why = signature_why(checked)
    if why is not None:
        detail["signature_why"] = why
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
        if stamped:
            # After the signers: a stamp may point at the trail's signer it matched.
            conn.execute(STAMP_ROW, [base | row for row in stamped])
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
    # For `extract`: a general form's reference number that equals one of these is stored
    # whole too (`extract.stored_whole`). Handed on only once the rows are written.
    source.envelope_ids = tuple(envelope_ids)
    # For the fields object (the tenant's bucket): what the trail said, whole.
    source.trail = {
        "signature_check": detail["signature_check"],
        # What the pages' stamps say, whole, as the rows hold them.
        "stamps": [
            row
            | {
                "stamp_time": (
                    None if row["stamp_time"] is None else row["stamp_time"].isoformat()
                ),
                "signer": None if row["signer"] is None else str(row["signer"]),
            }
            for row in stamped
        ],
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
