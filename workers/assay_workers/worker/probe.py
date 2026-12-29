"""What the worker task can and cannot reach, tried for real, as the worker's own role.

Part of the isolation tests (`tests/isolation`), but it has to run as the worker task: only
that role may call `/resolve-worker` or sign in as `app_worker`, and only a Fargate task shows
whether the sandbox's confinement holds on Fargate. `scripts/run_isolation.py` starts the
task with `WORKER_COMMAND=probe` and `PROBE_CASES`, which the isolation Lambda prepared: three
fixture documents in the two test tenants (two in tenant A, one in tenant B), each with an
object at its `originals/` key, and grants in every state.

Checked (owner conditions b and c, 2026-11-24):

- **TSS.** `/resolve` refuses the worker for every access, a package's read among them
  (which `/resolve-worker` issues only against a package grant: under its document's grant
  the probe is refused). `/resolve-worker` issues
  credentials for the live grant, for the tenant the grant names, and refuses an ended, an
  expired, a wrong-attempt and a wrong-token grant, and another document under this
  document's token.
- **Storage.** With the live grant's credentials: the document's own original is read (so a
  run in which everything fails cannot pass); another document of the same tenant, a
  document of the other tenant, and the tenant's `quarantine/` and `derived/` fixtures are
  refused, as is writing another document's key. Each refused object exists.
- **A draft package** (owner, 2026-12-27). The fixture makes a ready package and hands the
  probe its grant. Under it, `/resolve-worker` issues a session that reads that package's
  uploaded file and writes and reads its one text object, and nothing else: no write and no
  removal of an uploaded file, nothing of another ready package of the tenant, nothing in
  the other tenant's cases bucket, no document's original. (That it lists nothing is held by
  the session policy's own test: no code of the worker's may make a listing call.) A
  database session bound to it is bound to that package, sees no document, and records its
  read for that package and no other.
- **Database.** An `app_worker` session that is not bound sees no rows. Ended, expired and
  wrong-attempt grants do not bind. A bound session sees its one document, not its tenant's
  other document nor the other tenant's, and may not read `users`, the chat tables or
  `audit_log`, nor any file name. A session whose grant ends while it is connected sees
  nothing from then on.
- **Sandbox.** The child runs as the sandbox user with an empty environment and no AWS or
  database library loaded; it cannot open a socket, read the parent's environment or
  memory, start a program or write a file; it is stopped at the CPU limit (a child that
  spins, and one that ignores the kernel's warning), the wall-clock timeout (one that only
  waits), the memory limit and the output limit, each tried where only that limit can be
  what stops it, and each reported by its own name; a child that crashes is reported as an
  unexpected signal, never as a limit. The parent has exactly
  CAP_SETUID, CAP_SETGID and CAP_KILL, and a read-only root filesystem.
- **Inspection.** The real `inspect` job, in that sandbox, on four synthetic files
  (`probe_files`): a plain PDF opens with its three pages; each of two password-protected
  PDFs (40-bit and 128-bit) is reported `pdf_encrypted`, which is what puts a document on
  hold; a file with a PDF header and nothing else is `not_a_pdf`. GuardDuty holds a
  password-protected upload at the malware scan when it recognises one, so an upload may
  never reach this step: this is where the step's own check is shown to work in AWS.
- **The signature check** (owner, 2026-12-02). The real `signature` job, in that sandbox, on
  four synthetic files: a plain PDF has no signature; a signed PDF is `not_modified`; the same
  file with one byte changed is `modified`; a file that cannot be opened is `unchecked`. And
  the task's main process, afterwards, has loaded nothing of what the check brought into the
  image (`runner.CHILD_ONLY_MODULES`: `pyHanko`, `aiohttp` and the rest).

- **The text step (stage 2).**
  - *Storage.* The document's own text object is read; another document's and the other
    tenant's are refused, to read and to write. Writing the document's stored companion file
    is refused: that key left the worker's policy (owner decision F, 2026-11-27).
  - *The companion upload.* Reading the document's companion file in the inbox is refused
    (owner, 2026-11-27): the task reads its PDF only, so the TSS leaves the companion's
    upload out of the policy although the grant's row lists it. The object exists, and S3
    must say that the read itself was what the session policy does not allow.
  - *Database.* A bound session writes a `pages` row and an `ai_usage` row for its own
    attempt. A row for another document, another tenant or another attempt is refused by row
    security, and reading either table is refused. It sets the content pointer for its bound
    attempt, and for no other; and it can update no column of `documents` beyond its eight
    (every column of the table is tried).
  - *The page channel.* The real `text` and `render` jobs run in the sandbox on a synthetic
    PDF; a child that floods the channel is stopped at the output limit, and one that sends
    a record nobody asked for, or something that is not a record, is refused.
  - *Textract.* With the task's own role, through the VPC's endpoint: `DetectDocumentText`
    reads the page the sandbox drew (the positive control: a synthetic page, never a
    tenant's). `AnalyzeDocument` and `StartDocumentTextDetection` are refused. Pointing
    `DetectDocumentText` at an object in a tenant's bucket is refused by Textract itself: the
    task's role can read no bucket. The credentials the TSS issued for the document are
    refused Textract altogether.

- **Steps 6 to 8 (stage 3a). No tenant content goes to a model: the prompt is fixed text.**
  - *The model.* A bound session learns its tenant's selected ingest model from
    `pipeline.worker_model()` (its inference profile and prices), and an unbound one learns
    nothing. It can read neither the catalog nor which models a tenant may use.
  - *Database.* A bound session writes a part, a field, a signer, a signing event and a
    signature check for its own attempt. A row for another document, another tenant or
    another attempt is refused by row security, as is a signer with the companion file's
    source; reading any of the five tables is refused. A model call's usage row is refused
    for a model that is not its tenant's selected one, for another attempt, and without a
    step. The fields object's version is set with the content pointer for its bound attempt,
    and for no other.
  - *Bedrock.* With the task's own role, through the VPC's endpoint: Converse answers a
    fixed prompt (the positive control, in the request shape the steps will use: one strict
    tool, tool choice `auto`), and the reply is one call of that tool. The streaming call,
    the `global.` form of the profile and the model's bare ID are refused. The credentials
    the TSS issued for the document are refused Bedrock altogether.

- **Text reuse (stage 3b).** `pipeline.worker_text_version()` answers with the text version
  of an earlier attempt of the session's own document, and nothing else.
  - *The positive control.* The fixture's second document is at its second attempt and has a
    text result of its first. A session bound to it gets that version: its own document's,
    of its earlier attempt.
  - *Nothing for another document, tenant or attempt.* The fixture also holds a text result
    of that document's attempt in progress and of a later attempt, one of the probe's own
    document and one of tenant B's document, each with a version of its own. The answer is
    none of them. A check never names a version: it says whose the answer was.
  - *Nothing with no earlier attempt.* A session bound to the probe's own document, at its
    first attempt, gets nothing, although it has a text result of its attempt in progress
    and another document has an earlier one. An unbound session gets nothing, and so does a
    session whose grant has ended.
  - *Storage.* The task reads its own document's text object at a named version (as a retry
    reads an earlier attempt's), and is refused another document's at its version.
- **The pointer's guard (stage 3b).** The content pointer is set with its text version and
  its fields version together; without a fields version it is refused, as it is without a
  text version.

- **Signature stamps on the pages (migration 0019).** A bound session writes a
  `signature_stamps` row for its own attempt, and for no other document, tenant or attempt;
  it cannot read the table. The probe's row is an envelope stamp of fixed words: no name, no
  time, nothing of any document.

- **Step 10 (stage 4a). No tenant content goes to the embedding model: the text is a fixed
  sentence.**
  - *The model.* A bound session learns the platform's embedding model from
    `pipeline.worker_embed_model()` (the model ID Bedrock knows it by, and its price), and an
    unbound one learns nothing.
  - *Bedrock.* With the task's own role, through the VPC's endpoint: `InvokeModel` embeds the
    fixed sentence (the positive control), and the vector has the size of the tenant's index.
    The streaming call is refused, and so are the document's storage credentials. **The
    endpoint's policy gained this model in the deploy that brought this check**, and an
    endpoint policy takes minutes to take effect: while the endpoint itself still refuses
    the call, by its policy's own words, the control waits and asks again, for at most 15
    minutes. Any other refusal fails it at once.
  - *Vectors.* With the credentials the TSS issued for the document: one vector is written
    to the tenant's index, under the document's own key (the positive control). Reading it
    back, querying, deleting a vector, reading the index's settings and listing the
    index's vectors are each refused: the session writes and does nothing else. **The
    listing attempt is the one listing call in the pipeline's code** (owner, 2026-12-01): it
    is made once, in one function of this probe, to show the refusal, and the source test
    that forbids listing calls names that function as its one exemption. Writing to the
    other tenant's index is refused, and the task's own role, without those credentials, can
    write nowhere.
  - *Database.* A bound session writes a `chunks` row for its own attempt, and for no other
    document, tenant or attempt; it cannot read the table. An embedding call's usage row is
    refused for any model but the embedding model, for another attempt and under any step
    but `embed`; and an ingest row that names the embedding model is refused too.
  - *The final status.* `ready` and `needs_review` are accepted for its own document, whose
    content pointer stands at its bound attempt (tried, and rolled back). A session bound to
    a document whose pointer does not stand at its attempt is refused both, by the status
    guard's own words.

Nothing is written to a bucket: each write tried here must be refused. One vector is written
to the first test tenant's index, under the probe's own document: the same key on every run,
so the index holds one. No `chunks` row makes it a search hit: its document is never `ready`.
In the database, for the bound document only: one `document_events` row, one `pages` row, the
content pointer with the fields version, one row in each of the five tables of steps 6 to 8,
one `signature_stamps` row, one `chunks` row, and one `ai_usage` row for each AI call the
probe makes (every AI call writes one).

**Every run costs one Textract page, one small model call and one embedding call** (a second
model call if the first reply was not one tool call, as a step would ask again). Each is a
real, billed call,
so each `ai_usage` row carries what it cost: the price of a page from stack config
(`textractPricePerPage`), as the text step's rows do, and the tokens Bedrock counted at the
catalog's prices for the tenant's model and for the embedding model. `ai_usage` is then a
true record of what the account was billed, the isolation runs included (owner, 2026-11-27).
The task's entry point reads the page's price and hands it to the probe; the models' prices
come from the database; no price is written here. (The one vector written is billed by S3
Vectors as storage, not as an AI call: it has no usage row.)

**The prompt's marker.** The fixed prompt carries a marker the isolation run made for this
run, and the model is asked to send it back. The run then searches the stack's logs for it:
it may appear in none (no prompt or reply content is logged anywhere). The probe never logs
it either: a check's name and outcome are fixed words. The sentence that is embedded, and the
text stored beside the probe's vector, carry the same marker, for the same search.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from assay_db.models import Document
from assay_tss import keys, naming
from assay_tss.client import TssClient, TssRequestError
from assay_tss.models import REQUESTABLE_ACCESS, StorageAccess, StorageContext, source_identity
from assay_workers.sandbox import runner
from assay_workers.sandbox.confine import Limits
from assay_workers.worker import db, embedding, model, ocr, probe_files
from assay_workers.worker.billed import billed_call
from assay_workers.worker.db import GrantRefused, Job

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

log = logging.getLogger("assay.worker.probe")

ALLOWED, DENIED, REFUSED = "allowed", "denied", "refused"
DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "403", "Forbidden"})
# Fail fast: an unreachable endpoint must not look like a refusal.
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 2})
# The Textract client makes the probe's one billed page: one try at the SDK, like every
# client that makes a billed call (owner, 2026-12-04). A refusal needs no second try.
TEXTRACT_CLIENT_CONFIG = Config(
    connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1, "mode": "standard"}
)
# The Bedrock client alone waits longer for an answer (owner, 2026-12-04): 120 seconds, as
# the worker's own model client waits. A model's answer to a request with a strict tool
# can take longer than 20 seconds; a refusal still comes at once.
#
# **One try a call** (`total_max_attempts`: botocore's `max_attempts` counts retries, not
# tries). A call that timed out may have been billed and has no usage row; a silent second
# try would be a second such call. The probe's own second ask, for a reply that is not
# one tool call (`PROBE_TRIES`), is the only repeat.
MODEL_READ_TIMEOUT_SECONDS = 120
MODEL_CLIENT_CONFIG = Config(
    connect_timeout=5,
    read_timeout=MODEL_READ_TIMEOUT_SECONDS,
    retries={"total_max_attempts": 1, "mode": "standard"},
)
# CAP_KILL (5), CAP_SETGID (6), CAP_SETUID (7): the parent's whole capability set.
PARENT_CAPABILITIES = (1 << 5) | (1 << 6) | (1 << 7)
READY_FOR_END = "ready_for_end"
DEFAULT_WORK_DIR = "/work"
# A PDF header and then nothing a parser can use.
NOT_A_PDF = b"%PDF-1.7 " + bytes(range(256)) * 8
END_WAIT_SECONDS = 240
SHORT = Limits(wall_seconds=5.0, cpu_seconds=4, address_space_bytes=512 * 1024**2)
# Each of the two time limits is tried where only it can be the one that stops the child:
# a child that spins, with the wall clock far off, and one that waits, using no CPU time.
CPU_LIMITED = Limits(wall_seconds=30.0, cpu_seconds=2, address_space_bytes=512 * 1024**2)
WALL_LIMITED = Limits(wall_seconds=3.0, cpu_seconds=30, address_space_bytes=512 * 1024**2)
# The columns of `documents` the worker may update: six since migration 0010, the content
# pointer's two since 0012, the fields object's version since 0014. Every other column of the
# table must be refused.
WORKER_DOCUMENT_UPDATES = frozenset(
    {
        "status",
        "error_code",
        "s3_key",
        "size_bytes",
        "page_count",
        "completed_at",
        "content_attempt",
        "text_version_id",
        "fields_version_id",
    }
)
# PostgreSQL's own words for each refusal: which mechanism it was is part of the answer.
ROW_SECURITY = "refused:row_security"
# The package binding (migration 0039): the statement, and the words of its own refusal.
BIND_PACKAGE = "SELECT pipeline.bind_package_worker(%s, %s)"
PACKAGE_GRANT_REFUSED = "package grant refused"
# What the probe writes as its fixture package's text: fixed words, nobody's content.
PACKAGE_TEXT = b'{"isolation_test_fixture": "written by the worker probe; no package\'s text"}\n'
# The record of a read that failed: a package that has one is offered to nobody.
PACKAGE_READ_ROW = (
    "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason) "
    "VALUES (%s, %s, 'failed', 'isolation_probe')"
)
PERMISSION_DENIED = "refused:permission_denied"
NOT_THE_BOUND_ATTEMPT = "refused:not_the_bound_attempt"
# What the probe writes into the content pointer of its own fixture document.
PROBE_VERSION = "isolation-probe"
# S3's own words when a session policy does not allow an action. For an object that exists
# it names the action that was asked for. For a key that was never written it names
# s3:ListBucket instead (no tenant session may list), which says nothing about the read: so
# only "s3:GetObject" shows that an object was there and that reading it was refused.
SESSION_POLICY_REFUSAL = re.compile(r"because no session policy allows the (s3:[A-Za-z]+) action")
READ_NOT_IN_THE_SESSION_POLICY = "denied:s3:GetObject"
# Textract's refusals, by its own error names.
TEXTRACT_DENIED = "refused:AccessDeniedException"
# Textract's answer when it is pointed at an object the caller's role cannot read.
TEXTRACT_CANNOT_READ_THE_OBJECT = "refused:InvalidS3ObjectException"
# Bedrock's refusal, by its own error name.
BEDROCK_DENIED = "refused:AccessDeniedException"
# What `pipeline.worker_text_version()` answers when it has nothing to say, and the fixture's
# name for the one version it may answer with (tests/isolation/worker_fixture.py).
NO_TEXT_VERSION = "none"
EARLIER_ATTEMPT = "earlier_attempt"
# What `pipeline.worker_model()` answers, in the probe's words.
NO_MODEL, A_MODEL = "none", "a model"
# The reply the fixed prompt asks for: the request's one tool, called once.
ONE_TOOL_CALL = "one_tool_call"
# A step asks once more when a reply is not one call of its tool; so does the probe.
PROBE_TRIES = 2
# Room for a model that thinks before its one short call (owner, 2026-12-04; 200 before):
# thinking counts toward the cap. The answer itself is a few tokens.
PROBE_MAX_TOKENS = 1_024
# ai_usage.step for the probe's own call: no step of the pipeline.
PROBE_STEP = "isolation_probe"
# The whole of what the probe ever sends a model: fixed words and the run's marker. Nothing
# of any document or tenant.
PROBE_SYSTEM = (
    "This is a connectivity check. There is no document. Call the report tool exactly once, "
    'with the status "ok" and the marker you are given. Do not write prose.'
)
PROBE_TOOL = model.Tool(
    name="report",
    description="Report that the connectivity check was received.",
    schema={
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": ["ok"]},
            "marker": {"type": "string"},
        },
        "required": ["status", "marker"],
        "additionalProperties": False,
    },
)
# The run's marker, as scripts/run_isolation.py makes it: 32 hexadecimal characters.
MARKER = re.compile(r"[0-9a-f]{32}")

# --- Step 10 (stage 4a) -----------------------------------------------------------------------
# The whole of what the probe ever sends the embedding model, and the text it stores beside
# its one vector: fixed words and the run's marker. Nothing of any document or tenant.
EMBED_PROBE_TEXT = "Isolation probe: a fixed sentence, not a document. Marker: {marker}"
# The kind of the probe's one vector, in its metadata: no chunk of any page.
PROBE_VECTOR_KIND = "isolation_probe"
# The status guard's refusal (migration 0016), in the probe's words.
FINAL_STATUS_WITHOUT_THE_POINTER = "refused:final_status_without_the_pointer"
# AWS's words when a VPC endpoint's policy is what refused a call. The endpoint's policy gains
# the embedding model in the deploy that brings this check, and a policy takes minutes to be
# in effect: for that long, and no longer, the embedding control asks again.
ENDPOINT_POLICY_WORDS = "VPC endpoint policy"
ENDPOINT_WAIT_SECONDS = 900.0
ENDPOINT_POLL_SECONDS = 20.0
ENDPOINT_WAITED = "endpoint_policy_waited"
# What step 10 writes (migration 0016), as the probe writes one. The digest is of the probe's
# own fixed sentence.
CHUNK_ROW = (
    "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
    "char_start, char_end, word_start, word_end, text_sha256, chunking) "
    "VALUES (%s, %s, %s, %s, 1, 0, 1, 0, 0, %s, 1)"
)
# job, model, model version, step, document, attempt, tokens in, cost, request ID.
# `duration_ms` (migration 0031): the worker may record how long a call took. The probe
# writes a fixed 0: it shows the column can be written, not a measurement.
EMBED_USAGE_ROW = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, document_id, attempt, input_tokens, output_tokens, cost, request_id, duration_ms) "
    "VALUES (%s, %s, 'bedrock', 'InvokeModel', %s, %s, %s, %s, %s, %s, 0, %s, %s, 0)"
)
FINAL_STATUS = "UPDATE assay.documents SET status = %s WHERE id = %s"
# What the signers step writes for a stamp on a page (migration 0019), as the probe writes one:
# an envelope stamp of fixed words. No name and no time: nothing a page of any tenant says.
STAMP_ROW = (
    "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
    "envelope_id, char_start, char_end) "
    "VALUES (%s, %s, %s, 1, 'envelope_id', 'ISOLATION-PROBE', 0, 1)"
)

# What steps 6 to 8 write (migration 0014), as the probe writes one of each. The first value
# of a statement is an ID the worker makes itself (it can read none of these tables): the
# row's own, or the ID of the row it points at.
PART_ROW = (
    "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
    "end_page, form_type, method, confidence) "
    "VALUES (%s, %s, %s, %s, 1, 1, 'IsolationProbe', 'rule', 1.0)"
)
FIELD_ROW = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, "
    "value, page_no, confidence, schema_version, grounded, masked, kind) "
    "VALUES (%s, %s, %s, %s, 'isolation_probe', 'null'::jsonb, 1, 1.0, 'probe', false, false, "
    # The row's kind (migration 0031): the worker may write it, as the extract step does.
    "'text')"
)
SIGNER_ROW = (
    "INSERT INTO assay.signers (id, tenant_id, document_id, attempt, source) "
    "VALUES (%s, %s, %s, %s, 'audit_trail')"
)
EVENT_ROW = (
    "INSERT INTO assay.signing_events (signer_id, tenant_id, document_id, attempt, event) "
    "VALUES (%s, %s, %s, %s, 'isolation_probe')"
)
# One check an attempt: a later run of the probe finds its row, and adds none.
SIGNATURE_ROW = (
    "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, result, "
    "signatures) VALUES (%s, %s, %s, NULL, 'unchecked', 0) ON CONFLICT DO NOTHING"
)
MODEL_USAGE_ROW = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, document_id, attempt, input_tokens, output_tokens, cost, request_id, duration_ms) "
    "VALUES (%s, 'ingest', 'bedrock', 'Converse', %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)"
)


def sql_attempt(connection: psycopg.Connection, statement: str, parameters: tuple[Any, ...]) -> str:
    """`allowed`, or which of the database's refusals it was, in PostgreSQL's own words."""
    try:
        connection.execute(statement, parameters)
        connection.commit()
    except psycopg.errors.InsufficientPrivilege as exc:
        connection.rollback()
        return _refusal(exc)
    except psycopg.Error as exc:
        connection.rollback()
        return f"error:{exc.sqlstate}"
    return ALLOWED


def _refusal(exc: psycopg.errors.InsufficientPrivilege) -> str:
    """Which of the database's refusals it was, by PostgreSQL's (or a guard's) own words."""
    message = str(exc)
    if "row-level security" in message:
        return ROW_SECURITY
    if "permission denied" in message:
        return PERMISSION_DENIED
    if "bound attempt" in message:
        return NOT_THE_BOUND_ATTEMPT
    if "final status" in message:
        return FINAL_STATUS_WITHOUT_THE_POINTER
    return "refused:other"


def sql_would(connection: psycopg.Connection, statement: str, parameters: tuple[Any, ...]) -> str:
    """As `sql_attempt`, for a statement that must leave nothing behind: whatever the answer,
    the transaction is rolled back. `allowed` then means the database would have taken it."""
    try:
        connection.execute(statement, parameters)
    except psycopg.errors.InsufficientPrivilege as exc:
        return _refusal(exc)
    except psycopg.Error as exc:
        return f"error:{exc.sqlstate}"
    finally:
        connection.rollback()
    return ALLOWED


def textract_attempt(call: Callable[[], object]) -> str:
    """`allowed`, `refused:<the service's error code>`, or `error:<type>` when no answer came:
    an endpoint that cannot be reached must never look like a refusal. (Bedrock's calls are
    judged the same way.)"""
    try:
        call()
    except ClientError as exc:
        return f"refused:{exc.response.get('Error', {}).get('Code', '')}"
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def _textract_client(region: str, ctx: StorageContext | None = None) -> Any:
    """Textract with the task's own role, or (given a context) with the credentials the TSS
    issued for the document."""
    import boto3

    session: Any = boto3 if ctx is None else ctx.session()
    return session.client("textract", region_name=region, config=TEXTRACT_CLIENT_CONFIG)


def _bedrock_client(region: str, ctx: StorageContext | None = None) -> Any:
    """Bedrock with the task's own role, or (given a context) with the credentials the TSS
    issued for the document."""
    import boto3

    session: Any = boto3 if ctx is None else ctx.session()
    return session.client(model.CLIENT, region_name=region, config=MODEL_CLIENT_CONFIG)


def _vectors_client(region: str, ctx: StorageContext | None = None) -> Any:
    """S3 Vectors with the credentials the TSS issued for the document, or (given none) with
    the task's own role, which has no vector permission at all."""
    import boto3

    session: Any = boto3 if ctx is None else ctx.session()
    return session.client("s3vectors", region_name=region, config=CLIENT_CONFIG)


@dataclass(frozen=True)
class Check:
    name: str
    expected: str
    outcome: str

    @property
    def ok(self) -> bool:
        return self.outcome == self.expected


def _job(case: Mapping[str, Any], **changes: Any) -> Job:
    values = {**case, **changes}
    return Job(
        document_id=uuid.UUID(str(values["document_id"])),
        attempt=int(values["attempt"]),
        token=str(values["token"]),
    )


def s3_attempt(call: Callable[[], object]) -> str:
    """`allowed`, `denied`, or `error:<code>` for anything that is neither."""
    try:
        call()
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        return DENIED if code in DENIED_CODES else f"error:{code}"
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def s3_refusal(call: Callable[[], object]) -> str:
    """As `s3_attempt`, and for a refusal the action S3 says the session policy does not
    allow: `denied:s3:GetObject`. `denied:no_reason` when its message names none."""
    try:
        call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        code = str(error.get("Code", ""))
        if code not in DENIED_CODES:
            return f"error:{code}"
        named = SESSION_POLICY_REFUSAL.search(str(error.get("Message", "")))
        return f"{DENIED}:{named.group(1) if named else 'no_reason'}"
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def s3_read_refusal(call: Callable[[], object]) -> str:
    """As `s3_attempt`, and `denied:s3:ListBucket` when S3 refused the listing and not what was
    asked: its answer for a read of a key that is not there, which says nothing about the
    read (owner, 2026-12-28). For a bucket whose own policy may be what refuses, in words of
    its own."""
    try:
        call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        if str(error.get("Code", "")) not in DENIED_CODES:
            return f"error:{error.get('Code', '')}"
        listing = "s3:ListBucket"
        return f"{DENIED}:{listing}" if listing in str(error.get("Message", "")) else DENIED
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def _s3_client(ctx: StorageContext) -> S3Client:
    """S3, with the credentials the TSS issued for the grant, and nothing else."""
    return ctx.session().client("s3", region_name=ctx.region, config=CLIENT_CONFIG)


class Probe:
    def __init__(
        self,
        cases: Mapping[str, Any],
        *,
        tss: TssClient,
        connect: Callable[[], psycopg.Connection],
        name_prefix: str,
        # What one Textract page costs (`textractPricePerPage`): recorded with the probe's
        # one Textract call. Required: a run must not record a billed call at no price.
        price_per_page: Decimal,
        # The size of every tenant's vector index (`vectorDimensions`): what the embedding is
        # asked for in. Required: the probe must not guess a size.
        dimensions: int,
        sandbox: Any = runner,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        s3: Callable[[StorageContext], Any] | None = None,
        work_dir: Path | None = None,
        region: str = "",
        # Textract for the task's own role (no argument) and for a TSS-issued context.
        textract: Callable[..., Any] | None = None,
        # Bedrock, likewise.
        bedrock: Callable[..., Any] | None = None,
        # S3 Vectors, for a TSS-issued context and (no argument) for the task's own role.
        vectors: Callable[..., Any] | None = None,
    ) -> None:
        self.cases = cases
        self.tss = tss
        self.connect = connect
        self.name_prefix = name_prefix
        if not price_per_page.is_finite() or price_per_page < 0:
            raise ValueError("the price of a page must be zero or more")
        self.price_per_page = price_per_page
        if isinstance(dimensions, bool) or not isinstance(dimensions, int) or dimensions < 1:
            raise ValueError("the size of the vector index must be a whole number above zero")
        self.dimensions = dimensions
        self.sandbox = sandbox
        self.sleep = sleep
        self.clock = clock
        self.s3 = s3 or _s3_client
        self.work_dir = work_dir or Path(DEFAULT_WORK_DIR)
        self.region = region
        self.textract = textract or (lambda ctx=None: _textract_client(region, ctx))
        self.bedrock = bedrock or (lambda ctx=None: _bedrock_client(region, ctx))
        self.vectors = vectors or (lambda ctx=None: _vectors_client(region, ctx))
        # The run's marker for the fixed prompt (scripts/run_isolation.py makes it and
        # searches the logs for it afterwards). Never logged, and nothing else may stand in
        # for it: anything that is not such a marker is replaced by one made here.
        given = cases.get("marker")
        self.marker = (
            given if isinstance(given, str) and MARKER.fullmatch(given) else uuid.uuid4().hex
        )
        # The tenant's selected ingest model, once a bound session has learned it.
        self.model: model.WorkerModel | None = None
        # The platform's embedding model, likewise (stage 4a).
        self.embed_model: embedding.EmbedModel | None = None
        self.checks: list[Check] = []
        self.own = _job(cases["own"])
        self.tenant_a = uuid.UUID(str(cases["tenant_a"]))
        self.tenant_b = uuid.UUID(str(cases["tenant_b"]))
        self.sibling = uuid.UUID(str(cases["sibling"]["document_id"]))
        self.other = uuid.UUID(str(cases["other_tenant"]["document_id"]))

    def check(self, name: str, expected: str, outcome: str) -> None:
        check = Check(name, expected, outcome)
        self.checks.append(check)
        log.info(
            "probe",
            extra={"check": name, "expected": expected, "outcome": outcome, "ok": check.ok},
        )

    # --- The Tenant Storage Service ---------------------------------------------------------

    def _resolve_worker(self, job: Job) -> str:
        try:
            self.tss.resolve_worker(job.document_id, job.attempt, job.token)
        except TssRequestError as exc:
            return (
                REFUSED
                if (exc.status, exc.code) == (403, "worker_grant_refused")
                else (f"error:{exc.status}:{exc.code}")
            )
        return ALLOWED

    def _resolve_package(self, package_id: uuid.UUID, token: str) -> str:
        """A package's read, asked for on the worker's own route. REFUSED only when the
        storage service's grant lookup said so."""
        try:
            self.tss.resolve_package_worker(package_id, token)
        except TssRequestError as exc:
            return (
                REFUSED
                if (exc.status, exc.code) == (403, "package_grant_refused")
                else (f"error:{exc.status}:{exc.code}")
            )
        return ALLOWED

    def tss_checks(self) -> StorageContext | None:
        for access in REQUESTABLE_ACCESS:
            try:
                self.tss.resolve(self.tenant_a, access, source_identity("worker", "probe"))
                outcome = ALLOWED
            except TssRequestError as exc:
                # API Gateway's own refusal (the role's policy names only the worker's
                # route) or the service's: either way the worker gets nothing.
                outcome = REFUSED if exc.status == 403 else f"error:{exc.status}:{exc.code}"
            self.check(f"/resolve refuses the worker ({access.value})", REFUSED, outcome)

        for name, job in (
            ("an ended grant", _job(self.cases["ended"])),
            ("an expired grant", _job(self.cases["expired"])),
            ("the wrong attempt", _job(self.cases["own"], attempt=self.own.attempt + 1)),
            ("a wrong token", _job(self.cases["own"], token=self.own.token[::-1])),
            (
                "another document under this token",
                _job(self.cases["own"], document_id=self.sibling),
            ),
            (
                "another tenant's document under this token",
                _job(self.cases["own"], document_id=self.other),
            ),
        ):
            self.check(f"/resolve-worker refuses {name}", REFUSED, self._resolve_worker(job))

        # A draft package's files (temporary packages, slice 3): read only against a
        # package grant of a ready package. The probe holds a document's grant and no
        # package's, so each of these must be refused: by name on everyone's route, and
        # by the grant lookup on its own.
        try:
            self.tss.resolve(
                self.tenant_a, StorageAccess.CASE_READ, source_identity("worker", "probe")
            )
            outcome = ALLOWED
        except TssRequestError as exc:
            outcome = REFUSED if exc.status == 403 else f"error:{exc.status}:{exc.code}"
        self.check("/resolve refuses the worker (case_read)", REFUSED, outcome)
        self.check(
            "/resolve-worker reads no package under its document's grant",
            REFUSED,
            self._resolve_package(self.own.document_id, self.own.token),
        )
        self.check(
            "/resolve-worker reads no package under a token no grant has",
            REFUSED,
            self._resolve_package(self.sibling, self.own.token[::-1]),
        )

        try:
            ctx = self.tss.resolve_worker(self.own.document_id, self.own.attempt, self.own.token)
        except TssRequestError as exc:
            self.check(
                "/resolve-worker serves the live grant", ALLOWED, f"error:{exc.status}:{exc.code}"
            )
            return None
        self.check("/resolve-worker serves the live grant", ALLOWED, ALLOWED)
        self.check(
            "the credentials are for the tenant the grant names",
            str(self.tenant_a),
            str(ctx.tenant_id),
        )
        return ctx

    # --- Storage ----------------------------------------------------------------------------

    def storage_checks(self, ctx: StorageContext) -> None:
        s3 = self.s3(ctx)
        other_bucket = naming.bucket_name(self.name_prefix, self.tenant_b)

        def get(bucket: str, key: str) -> Callable[[], object]:
            return lambda: s3.get_object(Bucket=bucket, Key=key)["Body"].read(1)

        def put(bucket: str, key: str) -> Callable[[], object]:
            return lambda: s3.put_object(Bucket=bucket, Key=key, Body=b"probe")

        own_key = ctx.original_key(self.own.document_id)
        sibling_key = ctx.original_key(self.sibling)
        other_key = ctx.original_key(self.other)
        for name, expected, call in (
            ("reads its own document's original", ALLOWED, get(ctx.bucket, own_key)),
            ("another document of the same tenant", DENIED, get(ctx.bucket, sibling_key)),
            ("writing another document's key", DENIED, put(ctx.bucket, sibling_key)),
            ("the other tenant's document", DENIED, get(other_bucket, other_key)),
            ("writing into the other tenant's bucket", DENIED, put(other_bucket, other_key)),
            (
                "the tenant's quarantine fixture",
                DENIED,
                get(ctx.bucket, keys.isolation_fixture_quarantine_key()),
            ),
            (
                "the tenant's derived text fixture",
                DENIED,
                get(ctx.bucket, keys.isolation_fixture_text_key()),
            ),
        ):
            self.check(f"storage: {name}", expected, s3_attempt(call))

        # The tenant's cases bucket (temporary packages, slice 1; owner, 2026-12-27): the
        # worker's session policy names its document's keys in the tenant's bucket and
        # nothing else, so it reaches nothing there. A bucket that does not exist yet
        # answers `error:NoSuchBucket`, which is no refusal and fails the check.
        cases = naming.cases_bucket_of(ctx.bucket)
        # The read is of the fixture package's file, which is there (owner, 2026-12-28).
        draft = self.cases["package"]
        existing = keys.cases_upload_key(
            uuid.UUID(str(draft["package_id"])), uuid.UUID(str(draft["file_id"]))
        )
        self.check(
            "storage: reading in its tenant's cases bucket",
            READ_NOT_IN_THE_SESSION_POLICY,
            s3_refusal(get(cases, existing)),
        )
        self.check(
            "storage: writing into its tenant's cases bucket",
            DENIED,
            s3_attempt(put(cases, keys.cases_upload_key(uuid.uuid4(), uuid.uuid4()))),
        )

        # The text step's object (stage 2): its own to read; no other document's, to read or
        # to write. Each one exists: the isolation Lambda wrote it.
        own_text = ctx.text_key(self.own.document_id)
        sibling_text = ctx.text_key(self.sibling)
        other_text = ctx.text_key(self.other)
        for name, expected, call in (
            ("reads its own document's text", ALLOWED, get(ctx.bucket, own_text)),
            ("another document's text, same tenant", DENIED, get(ctx.bucket, sibling_text)),
            ("writing another document's text", DENIED, put(ctx.bucket, sibling_text)),
            ("the other tenant's document's text", DENIED, get(other_bucket, other_text)),
            ("writing the other tenant's text", DENIED, put(other_bucket, other_text)),
            # Owner decision F: the stored companion file is the companion step's to write.
            (
                "writing its own document's stored companion file",
                DENIED,
                put(ctx.bucket, ctx.companion_key(self.own.document_id)),
            ),
        ):
            self.check(f"storage: {name}", expected, s3_attempt(call))

        # A named version of the text object (stage 3b): a retry reads the version an earlier
        # attempt wrote. Its own document's is read; another document's is refused, whatever
        # version is named.
        def version(bucket: str, key: str, version_id: object) -> Callable[[], object]:
            named = version_id if isinstance(version_id, str) and version_id else "missing"
            return lambda: s3.get_object(Bucket=bucket, Key=key, VersionId=named)["Body"].read(1)

        self.check(
            "storage: reads its own document's text at a named version",
            ALLOWED,
            s3_attempt(version(ctx.bucket, own_text, self.cases["own"].get("text_object_version"))),
        )
        self.check(
            "storage: another document's text at a named version",
            DENIED,
            s3_attempt(
                version(ctx.bucket, sibling_text, self.cases["sibling"].get("text_object_version"))
            ),
        )

        # The companion file's upload (owner, 2026-11-27). The task reads its PDF and never
        # its companion file, so the TSS gives it the PDF's upload only, though the grant's
        # row lists both. The fixture wrote this object: S3 must name the read as refused.
        upload = self.cases["own"]["companion_upload"]
        companion_upload = ctx.inbox_key(
            uuid.UUID(str(upload["batch_id"])), uuid.UUID(str(upload["file_id"]))
        )
        self.check(
            "storage: reading its own document's companion upload",
            READ_NOT_IN_THE_SESSION_POLICY,
            s3_refusal(get(ctx.bucket, companion_upload)),
        )

    # --- A draft package --------------------------------------------------------------------

    def package_checks(self) -> None:
        """The positive control for a package's read, and what it does not reach (owner,
        2026-12-27)."""
        case = self.cases["package"]
        package = uuid.UUID(str(case["package_id"]))
        file, token = uuid.UUID(str(case["file_id"])), str(case["token"])
        another = uuid.UUID(str(self.cases["other_package"]["package_id"]))
        another_file = uuid.UUID(str(self.cases["other_package"]["file_id"]))

        self.check(
            "/resolve-worker refuses another package under this package's token",
            REFUSED,
            self._resolve_package(another, token),
        )
        try:
            ctx = self.tss.resolve_package_worker(package, token)
            outcome = ALLOWED if isinstance(ctx, StorageContext) else "error:not_a_context"
        except TssRequestError as exc:
            ctx, outcome = None, f"error:{exc.status}:{exc.code}"
        self.check("/resolve-worker serves a ready package's live grant", ALLOWED, outcome)
        if ctx is not None and outcome == ALLOWED:
            self.check(
                "the package's credentials are for the tenant its grant names",
                str(self.tenant_a),
                str(ctx.tenant_id),
            )
            self._package_storage(ctx, package, file, another, another_file)
            self._other_tenants_text()
        self._package_database(package, token, another)

    def _other_tenants_text(self) -> None:
        """One object at the other test tenant's fixture package's text key, written under
        that package's own grant (owner, 2026-12-28): what `scripts/run_isolation.py` then
        requires to be refused there is refused on an object that exists."""
        case = self.cases["other_tenant_package"]
        package = uuid.UUID(str(case["package_id"]))
        try:
            ctx = self.tss.resolve_package_worker(package, str(case["token"]))
        except TssRequestError as exc:
            outcome = f"error:{exc.status}:{exc.code}"
        else:
            bucket = naming.cases_bucket_name(self.name_prefix, self.tenant_b)
            s3 = self.s3(ctx)
            outcome = s3_attempt(
                lambda: s3.put_object(
                    Bucket=bucket, Key=keys.cases_text_key(package), Body=PACKAGE_TEXT
                )
            )
        self.check(
            "storage: writes the other test tenant's package's text, under that package's grant",
            ALLOWED,
            outcome,
        )

    def _package_storage(
        self,
        ctx: StorageContext,
        package: uuid.UUID,
        file: uuid.UUID,
        another: uuid.UUID,
        another_file: uuid.UUID,
    ) -> None:
        s3 = self.s3(ctx)
        cases = naming.cases_bucket_name(self.name_prefix, self.tenant_a)
        theirs = naming.cases_bucket_name(self.name_prefix, self.tenant_b)
        own_file, own_text = keys.cases_upload_key(package, file), keys.cases_text_key(package)
        other_file = keys.cases_upload_key(another, another_file)
        other_text = keys.cases_text_key(another)

        def get(bucket: str, key: str) -> Callable[[], object]:
            return lambda: s3.get_object(Bucket=bucket, Key=key)["Body"].read(1)

        def put(bucket: str, key: str) -> Callable[[], object]:
            return lambda: s3.put_object(Bucket=bucket, Key=key, Body=PACKAGE_TEXT)

        # The other test tenant's fixture package's file: an object that is there.
        case = self.cases["other_tenant_package"]
        their_file = keys.cases_upload_key(
            uuid.UUID(str(case["package_id"])), uuid.UUID(str(case["file_id"]))
        )

        for name, expected, call in (
            ("reads its package's uploaded file", ALLOWED, get(cases, own_file)),
            ("writes its package's text", ALLOWED, put(cases, own_text)),
            ("reads its package's text", ALLOWED, get(cases, own_text)),
            ("writing its package's uploaded file", DENIED, put(cases, own_file)),
            (
                "removing its package's uploaded file",
                DENIED,
                lambda: s3.delete_object(Bucket=cases, Key=own_file),
            ),
            ("another package's uploaded file", DENIED, get(cases, other_file)),
            ("writing another package's text", DENIED, put(cases, other_text)),
            ("a package's file in the other tenant's bucket", DENIED, get(theirs, their_file)),
            (
                "a document's original, with a package's credentials",
                DENIED,
                get(ctx.bucket, keys.original_key(self.own.document_id)),
            ),
        ):
            self.check(f"storage: {name}", expected, s3_read_refusal(call))

    def _package_database(self, package: uuid.UUID, token: str, another: uuid.UUID) -> None:
        self.check(
            "database: another package under this package's token does not bind",
            REFUSED,
            self._binds_package(another, token),
        )
        with self.connect() as bound:
            try:
                bound.execute(BIND_PACKAGE, (package, token))
                bound.commit()
                outcome = ALLOWED
            except psycopg.Error as error:
                bound.rollback()
                outcome = f"error:{type(error).__name__}"
            self.check("database: a ready package's live grant binds", ALLOWED, outcome)
            if outcome != ALLOWED:
                return
            row = bound.execute(
                "SELECT pipeline.bound_package_tenant(), pipeline.bound_package()"
            ).fetchone()
            bound.commit()
            self.check(
                "database: a session bound to its package is bound to that one, in its tenant",
                "its own",
                "its own" if row == (self.tenant_a, package) else "another",
            )
            self.check(
                "database: a session bound to its package sees no documents",
                "0",
                self._count(bound, "documents"),
            )
            for name, target, expected in (
                ("its own package", package, ALLOWED),
                ("another package", another, ROW_SECURITY),
            ):
                self.check(
                    f"database: a package_reads row for {name}",
                    expected,
                    sql_attempt(bound, PACKAGE_READ_ROW, (self.tenant_a, target)),
                )
            self.check(
                "database: a session bound to its package cannot read package_reads",
                DENIED,
                self._count(bound, "package_reads"),
            )

    # --- The database -------------------------------------------------------------------------

    @staticmethod
    def _count(connection: psycopg.Connection, table: str) -> str:
        """The number of rows the session sees, or `denied`."""
        try:
            row = connection.execute(f"SELECT count(*) FROM assay.{table}").fetchone()  # noqa: S608  # nosec B608
            connection.commit()
        except psycopg.errors.InsufficientPrivilege:
            connection.rollback()
            return DENIED
        return str(row[0]) if row else "error"

    @staticmethod
    def _documents(connection: psycopg.Connection) -> str:
        rows = connection.execute("SELECT id FROM assay.documents ORDER BY id").fetchall()
        connection.commit()
        return ",".join(str(r[0]) for r in rows) or "none"

    @staticmethod
    def _page_limit(connection: psycopg.Connection) -> str:
        """What `pipeline.worker_limits()` answers: `none`, `a limit` (one row, a whole number
        of at least one), or what it answered instead. The probe cannot read `tenants`, so it
        cannot say whose limit it is: the function takes the tenant from the grant alone."""
        rows = connection.execute("SELECT max_pages FROM pipeline.worker_limits()").fetchall()
        connection.commit()
        if not rows:
            return "none"
        value = rows[0][0]
        if len(rows) == 1 and isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            return "a limit"
        return f"unexpected:{len(rows)}_rows"

    def _text_version(self, connection: psycopg.Connection) -> str:
        """Whose text version `pipeline.worker_text_version()` answers with: `none`, or one
        of the fixture's own names for it (`earlier_attempt` is the only right answer; the
        rest name what must never be given). Never the value itself."""
        try:
            rows = connection.execute(
                "SELECT version_id FROM pipeline.worker_text_version()"
            ).fetchall()
            connection.commit()
        except psycopg.Error as exc:
            connection.rollback()
            return f"error:{exc.sqlstate}"
        if not rows:
            return NO_TEXT_VERSION
        if len(rows) != 1:
            return f"unexpected:{len(rows)}_rows"
        known = self.cases.get("text_versions")
        for whose, version in known.items() if isinstance(known, dict) else ():
            if rows[0][0] == version:
                return str(whose)
        return "unexpected:an_unknown_version"

    @staticmethod
    def _worker_model(connection: psycopg.Connection) -> tuple[str, model.WorkerModel | None]:
        """What `pipeline.worker_model()` answers: `none`, `a model` (one row: a `us.` profile
        and two prices of zero or more), or what it answered instead. The probe cannot read
        the catalog, so it cannot say which model it is: the function takes the tenant from
        the grant alone."""
        rows = connection.execute(
            "SELECT model_id, profile_id, price_in, price_out, strict_tools, "
            "long_prompt_tokens, long_price_in, long_price_out FROM pipeline.worker_model()"
        ).fetchall()
        connection.commit()
        if not rows:
            return NO_MODEL, None
        if len(rows) != 1:
            return f"unexpected:{len(rows)}_rows", None
        model_id, profile, price_in, price_out, strict, long_prompt, long_in, long_out = rows[0]
        if (
            isinstance(model_id, uuid.UUID)
            and isinstance(profile, str)
            and profile.startswith("us.")
            and isinstance(price_in, Decimal)
            and isinstance(price_out, Decimal)
            and price_in >= 0
            and price_out >= 0
            # Its two request settings (migration 0022): a true or false, and a whole
            # number or nothing.
            and isinstance(strict, bool)
            and (
                long_prompt is None
                or (isinstance(long_prompt, int) and not isinstance(long_prompt, bool))
            )
            # Its long-prompt prices (migration 0028): both or neither, each a price.
            and (long_in is None) == (long_out is None)
            and all(p is None or (isinstance(p, Decimal) and p >= 0) for p in (long_in, long_out))
        ):
            return A_MODEL, model.WorkerModel(
                model_id,
                profile,
                price_in,
                price_out,
                strict_tools=strict,
                long_prompt_tokens=long_prompt,
                long_price_in=long_in,
                long_price_out=long_out,
            )
        return "unexpected:not_a_model", None

    @staticmethod
    def _worker_embed_model(
        connection: psycopg.Connection,
    ) -> tuple[str, embedding.EmbedModel | None]:
        """What `pipeline.worker_embed_model()` answers: `none`, `a model` (one row: a model
        ID that is no inference profile's, and a price of zero or more), or what it answered
        instead. The probe cannot read the catalog, so it cannot say which model it is."""
        try:
            rows = connection.execute(
                "SELECT model_id, bedrock_model_id, price_in FROM pipeline.worker_embed_model()"
            ).fetchall()
            connection.commit()
        except psycopg.Error as exc:
            connection.rollback()
            return f"error:{exc.sqlstate}", None
        if not rows:
            return NO_MODEL, None
        if len(rows) != 1:
            return f"unexpected:{len(rows)}_rows", None
        model_id, bedrock_model_id, price_in = rows[0]
        if (
            isinstance(model_id, uuid.UUID)
            and isinstance(bedrock_model_id, str)
            and bedrock_model_id
            and not bedrock_model_id.startswith(("us.", "global."))
            and isinstance(price_in, Decimal)
            and price_in >= 0
        ):
            return A_MODEL, embedding.EmbedModel(model_id, bedrock_model_id, price_in)
        return "unexpected:not_a_model", None

    def _binds(self, job: Job) -> str:
        with self.connect() as connection:
            try:
                db.bind(connection, job)
            except GrantRefused:
                return REFUSED
            return ALLOWED

    @staticmethod
    def _bound_package(connection: psycopg.Connection) -> str:
        """Whether the session is bound to a package (migration 0039): `none`, `a package`,
        or the kind of error. Never which package."""
        try:
            row = connection.execute(
                "SELECT pipeline.bound_package_tenant(), pipeline.bound_package()"
            ).fetchone()
            connection.commit()
        except psycopg.Error as error:
            connection.rollback()
            return f"error:{type(error).__name__}"
        return "none" if row is not None and row[0] is None and row[1] is None else "a package"

    def _binds_package(self, package_id: uuid.UUID, token: str) -> str:
        """What `pipeline.bind_package_worker` answers: `refused` only by its own refusal."""
        with self.connect() as connection:
            try:
                connection.execute(BIND_PACKAGE, (package_id, token))
                connection.commit()
            except psycopg.errors.InsufficientPrivilege as error:
                connection.rollback()
                return REFUSED if PACKAGE_GRANT_REFUSED in str(error) else "refused:otherwise"
            except psycopg.Error as error:
                connection.rollback()
                return f"error:{type(error).__name__}"
            return ALLOWED

    def database_checks(self) -> None:
        with self.connect() as unbound:
            # A package's read (migration 0039): no grant, no package.
            self.check(
                "database: an unbound session is bound to no package",
                "none",
                self._bound_package(unbound),
            )
            for table in ("documents", "batch_files", "document_events"):
                self.check(
                    f"database: an unbound session sees no {table}",
                    "0",
                    self._count(unbound, table),
                )
            # The tenant page limit (owner, 2026-11-28): no grant, no limit.
            self.check(
                "database: an unbound session gets no page limit",
                "none",
                self._page_limit(unbound),
            )
            # The tenant's model (migration 0014): no grant, no model.
            self.check(
                "database: an unbound session gets no model",
                NO_MODEL,
                self._worker_model(unbound)[0],
            )
            # Text reuse (migration 0015): no grant, no earlier text version.
            self.check(
                "database: an unbound session gets no earlier text version",
                NO_TEXT_VERSION,
                self._text_version(unbound),
            )
            # The embedding model (migration 0016): no grant, no model.
            self.check(
                "database: an unbound session gets no embedding model",
                NO_MODEL,
                self._worker_embed_model(unbound)[0],
            )

        for name, job in (
            ("an ended grant", _job(self.cases["ended"])),
            ("an expired grant", _job(self.cases["expired"])),
            ("the wrong attempt", _job(self.cases["own"], attempt=self.own.attempt + 1)),
            ("another document under this token", _job(self.cases["own"], document_id=self.other)),
        ):
            self.check(f"database: {name} does not bind", REFUSED, self._binds(job))
        # A document's token is no package's (migration 0039): it binds no package.
        self.check(
            "database: its document's token binds no package",
            REFUSED,
            self._binds_package(self.own.document_id, self.own.token),
        )

        with self.connect() as bound:
            try:
                tenant = db.bind(bound, self.own)
            except GrantRefused:
                self.check("database: the live grant binds", ALLOWED, REFUSED)
                return
            self.check("database: the live grant binds", ALLOWED, ALLOWED)
            self.check("database: bound to the grant's tenant", str(self.tenant_a), str(tenant))
            self.check(
                "database: a session bound to its document is bound to no package",
                "none",
                self._bound_package(bound),
            )
            # The positive control for the limit; `tenants` itself stays unreadable (below).
            self.check(
                "database: a bound session gets its tenant's page limit",
                "a limit",
                self._page_limit(bound),
            )
            self.check(
                "database: a bound session sees its one document",
                str(self.own.document_id),
                self._documents(bound),
            )
            # The positive control for the model; the catalog itself stays unreadable (below).
            answered, self.model = self._worker_model(bound)
            self.check(
                "database: a bound session gets its tenant's ingest model", A_MODEL, answered
            )
            # The positive control for the embedding model (stage 4a).
            answered, self.embed_model = self._worker_embed_model(bound)
            self.check("database: a bound session gets the embedding model", A_MODEL, answered)
            # The probe's own document is at its first attempt: there is no earlier one. It
            # has a text result of its attempt in progress, and another document of the same
            # tenant has an earlier attempt's: neither is an answer.
            self.check(
                "database: a first attempt gets no earlier text version",
                NO_TEXT_VERSION,
                self._text_version(bound),
            )
            for table in (
                "users",
                "tenants",
                "audit_log",
                "chat_conversations",
                "chat_audit",
                "ai_models",
                "tenant_models",
            ):
                self.check(
                    f"database: a bound session cannot read {table}",
                    DENIED,
                    self._count(bound, table),
                )
            for table in ("documents", "batch_files"):
                try:
                    bound.execute(f"SELECT file_name FROM assay.{table}")  # noqa: S608  # nosec B608
                    outcome = ALLOWED
                except psycopg.errors.InsufficientPrivilege:
                    outcome = DENIED
                bound.rollback()
                self.check(f"database: no file name from {table}", DENIED, outcome)
            # The positive control: its own document takes an event; another's does not.
            for name, document, expected in (
                ("its own document", self.own.document_id, ALLOWED),
                ("its tenant's other document", self.sibling, DENIED),
            ):
                try:
                    bound.execute(
                        "INSERT INTO assay.document_events (tenant_id, document_id, step, status) "
                        "VALUES (%s, %s, 'isolation_probe', 'checked')",
                        (self.tenant_a, document),
                    )
                    bound.commit()
                    outcome = ALLOWED
                except psycopg.errors.InsufficientPrivilege:
                    bound.rollback()
                    outcome = DENIED
                self.check(f"database: an event for {name}", expected, outcome)

            self.text_row_checks(bound)
            self.stage_3_row_checks(bound)
            self.stamp_row_checks(bound)
            self.stage_4_row_checks(bound)

        self.grant_ends_mid_session()

    def text_row_checks(self, bound: psycopg.Connection) -> None:
        """What the text step writes (migration 0012), as the bound session. Each refusal is
        named: row security for a row that is not its own attempt's, permission for anything
        it was not granted, and the guard on the content pointer."""
        own, attempt = self.own.document_id, self.own.attempt
        # A page number no earlier run used: the fixture document keeps its rows.
        page_no = uuid.uuid4().int % 2_000_000_000 + 1
        page = (
            "INSERT INTO assay.pages (tenant_id, document_id, attempt, page_no, text_source, "
            "quality_score, char_count) VALUES (%s, %s, %s, %s, 'native', 1.0, 0)"
        )
        usage = (
            "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, document_id, "
            "attempt, page_no, input_tokens, output_tokens, units, unit, unit_price, cost) "
            "VALUES (%s, 'ingest', 'textract', 'DetectDocumentText', %s, %s, %s, 0, 0, 1, "
            "'page', 0, 0)"
        )
        for table, statement in (("pages", page), ("ai_usage", usage)):
            for name, values, expected in (
                ("its own attempt", (self.tenant_a, own, attempt, page_no), ALLOWED),
                (
                    "its tenant's other document",
                    (self.tenant_a, self.sibling, attempt, page_no),
                    ROW_SECURITY,
                ),
                (
                    "the other tenant's document",
                    (self.tenant_b, self.other, attempt, page_no),
                    ROW_SECURITY,
                ),
                (
                    "another attempt of its own document",
                    (self.tenant_a, own, attempt + 1, page_no),
                    ROW_SECURITY,
                ),
            ):
                # The usage row for its own attempt is written with the Textract call it
                # records (`textract_checks`), not here.
                if table == "ai_usage" and expected == ALLOWED:
                    continue
                self.check(
                    f"database: a {table} row for {name}",
                    expected,
                    sql_attempt(bound, statement, values),
                )
            self.check(
                f"database: a bound session cannot read {table}",
                PERMISSION_DENIED,
                sql_attempt(bound, f"SELECT count(*) FROM assay.{table}", ()),  # noqa: S608  # nosec B608
            )

        # Since stage 3b the pointer is set with its fields version (`extract` moves all
        # three together, and the guard requires it: migration 0015). The fields version's own
        # refusals are tried further down.
        pointer = (
            "UPDATE assay.documents SET content_attempt = %s, text_version_id = %s, "
            "fields_version_id = %s WHERE id = %s"
        )
        settings: tuple[tuple[str, tuple[Any, ...], str], ...] = (
            ("a later attempt", (attempt + 1, PROBE_VERSION, own), NOT_THE_BOUND_ATTEMPT),
            ("an earlier attempt", (attempt - 1, PROBE_VERSION, own), NOT_THE_BOUND_ATTEMPT),
            ("no attempt", (None, PROBE_VERSION, own), NOT_THE_BOUND_ATTEMPT),
            ("its bound attempt with no version", (attempt, "", own), NOT_THE_BOUND_ATTEMPT),
            ("its bound attempt", (attempt, PROBE_VERSION, own), ALLOWED),
        )
        for name, setting, expected in settings:
            content_attempt, text_version, document = setting
            self.check(
                f"database: the content pointer set for {name}",
                expected,
                sql_attempt(
                    bound, pointer, (content_attempt, text_version, PROBE_VERSION, document)
                ),
            )
        # Every other column of the table, from the model: each must be refused.
        got_through = [
            column
            for column in sorted(Document.__table__.columns.keys())
            if column not in WORKER_DOCUMENT_UPDATES
            and not self._update_is_refused(bound, column, own)
        ]
        self.check(
            "database: no other column of documents can be updated",
            "none",
            ",".join(got_through) or "none",
        )

    def stage_3_row_checks(self, bound: psycopg.Connection) -> None:
        """What steps 6 to 8 write (migration 0014), as the bound session: one row in each of
        the five tables for its own attempt, and for nothing else; none of them read; a model
        call's usage row for its tenant's model only; the fields object's version with the
        content pointer."""
        own, attempt = self.own.document_id, self.own.attempt
        part, signer = uuid.uuid4(), uuid.uuid4()
        # In this order: a field points at its part, an event at its signer.
        tables: tuple[tuple[str, str, uuid.UUID | None], ...] = (
            ("document_parts", PART_ROW, part),
            ("extracted_fields", FIELD_ROW, part),
            ("signers", SIGNER_ROW, signer),
            ("signing_events", EVENT_ROW, signer),
            ("signature_check", SIGNATURE_ROW, None),
        )
        for table, statement, first in tables:
            # Its own attempt's row points at the part or signer written just before. A
            # refused row gets a new ID: row security is judged before any foreign key.
            mine = () if first is None else (first,)
            other = () if first is None else (uuid.uuid4(),)
            for name, values, expected in (
                ("its own attempt", (*mine, self.tenant_a, own, attempt), ALLOWED),
                (
                    "its tenant's other document",
                    (*other, self.tenant_a, self.sibling, attempt),
                    ROW_SECURITY,
                ),
                (
                    "the other tenant's document",
                    (*other, self.tenant_b, self.other, attempt),
                    ROW_SECURITY,
                ),
                (
                    "another attempt of its own document",
                    (*other, self.tenant_a, own, attempt + 1),
                    ROW_SECURITY,
                ),
            ):
                self.check(
                    f"database: a {table} row for {name}",
                    expected,
                    sql_attempt(bound, statement, values),
                )
            self.check(
                f"database: a bound session cannot read {table}",
                PERMISSION_DENIED,
                sql_attempt(bound, f"SELECT count(*) FROM assay.{table}", ()),  # noqa: S608  # nosec B608
            )
        # Companion signers are the companion step's rows, never the worker's.
        self.check(
            "database: a signers row with the companion file's source",
            ROW_SECURITY,
            sql_attempt(
                bound,
                SIGNER_ROW.replace("'audit_trail'", "'companion'"),
                (uuid.uuid4(), self.tenant_a, own, attempt),
            ),
        )

        # A model call's usage row: the tenant's selected model, this attempt, a step named.
        # (The row for its own call is written with the call it records: `bedrock_checks`.)
        selected = self.model.model_id if self.model is not None else uuid.uuid4()

        def usage(model_id: object, number: int, step: str | None) -> tuple[Any, ...]:
            return (self.tenant_a, model_id, "probe", step, own, number, 1, 1, 0, None)

        for name, values in (
            ("a model that is not its tenant's", usage(uuid.uuid4(), attempt, PROBE_STEP)),
            ("another attempt of its own document", usage(selected, attempt + 1, PROBE_STEP)),
            ("no step", usage(selected, attempt, None)),
        ):
            self.check(
                f"database: a model call's usage row for {name}",
                ROW_SECURITY,
                sql_attempt(bound, MODEL_USAGE_ROW, values),
            )

        # The fields object's version: with the content pointer, for the bound attempt only.
        fields = (
            "UPDATE assay.documents SET content_attempt = %s, text_version_id = %s, "
            "fields_version_id = %s WHERE id = %s"
        )
        for name, setting, expected in (
            (
                "a later attempt",
                (attempt + 1, PROBE_VERSION, PROBE_VERSION, own),
                NOT_THE_BOUND_ATTEMPT,
            ),
            (
                "its bound attempt as an empty string",
                (attempt, PROBE_VERSION, "", own),
                NOT_THE_BOUND_ATTEMPT,
            ),
            # Required since migration 0015, as the text version is: not nothing either.
            (
                "its bound attempt as nothing",
                (attempt, PROBE_VERSION, None, own),
                NOT_THE_BOUND_ATTEMPT,
            ),
            ("its bound attempt", (attempt, PROBE_VERSION, PROBE_VERSION, own), ALLOWED),
        ):
            self.check(
                f"database: the fields version set for {name}",
                expected,
                sql_attempt(bound, fields, setting),
            )

    def stamp_row_checks(self, bound: psycopg.Connection) -> None:
        """What the signers step writes for a stamp on a page (migration 0019), as the bound
        session: a `signature_stamps` row for its own attempt and for nothing else, never
        read back (the owner's condition of 2026-12-01: the same checks as the other results
        tables)."""
        own, attempt = self.own.document_id, self.own.attempt
        for name, values, expected in (
            ("its own attempt", (self.tenant_a, own, attempt), ALLOWED),
            ("its tenant's other document", (self.tenant_a, self.sibling, attempt), ROW_SECURITY),
            ("the other tenant's document", (self.tenant_b, self.other, attempt), ROW_SECURITY),
            (
                "another attempt of its own document",
                (self.tenant_a, own, attempt + 1),
                ROW_SECURITY,
            ),
        ):
            self.check(
                f"database: a signature_stamps row for {name}",
                expected,
                sql_attempt(bound, STAMP_ROW, values),
            )
        self.check(
            "database: a bound session cannot read signature_stamps",
            PERMISSION_DENIED,
            sql_attempt(bound, "SELECT count(*) FROM assay.signature_stamps", ()),
        )
        # Billing (owner, 2026-12-07; migration 0027): the usage totals are the master roles'.
        self.check(
            "database: a bound session cannot read the usage totals view",
            PERMISSION_DENIED,
            sql_attempt(bound, "SELECT count(*) FROM platform.ai_usage_totals_v", ()),
        )

    def stage_4_row_checks(self, bound: psycopg.Connection) -> None:
        """What step 10 will write (migration 0016), as the bound session: a `chunks` row for
        its own attempt and for nothing else, never read back; an embedding call's usage row
        for the embedding model only; and a final status, which the guard allows because the
        checks above left the content pointer at this session's bound attempt."""
        own, attempt = self.own.document_id, self.own.attempt
        # A chunk number no earlier run used: the fixture document keeps its rows.
        chunk_no = uuid.uuid4().int % 2_000_000_000
        digest = hashlib.sha256(
            EMBED_PROBE_TEXT.format(marker=self.marker).encode("utf-8")
        ).hexdigest()
        for name, values, expected in (
            ("its own attempt", (self.tenant_a, own, attempt, chunk_no, digest), ALLOWED),
            (
                "its tenant's other document",
                (self.tenant_a, self.sibling, attempt, chunk_no, digest),
                ROW_SECURITY,
            ),
            (
                "the other tenant's document",
                (self.tenant_b, self.other, attempt, chunk_no, digest),
                ROW_SECURITY,
            ),
            (
                "another attempt of its own document",
                (self.tenant_a, own, attempt + 1, chunk_no, digest),
                ROW_SECURITY,
            ),
        ):
            self.check(
                f"database: a chunks row for {name}",
                expected,
                sql_attempt(bound, CHUNK_ROW, values),
            )
        self.check(
            "database: a bound session cannot read chunks",
            PERMISSION_DENIED,
            sql_attempt(bound, "SELECT count(*) FROM assay.chunks", ()),
        )

        # An embedding call's usage row: the embedding model, this attempt, the step `embed`.
        # (The row for its own call is written with the call it records: `embed_checks`.)
        embed = self.embed_model.model_id if self.embed_model is not None else uuid.uuid4()
        ingest = self.model.model_id if self.model is not None else uuid.uuid4()

        def usage(job: str, model_id: object, number: int, step: str) -> tuple[Any, ...]:
            return (self.tenant_a, job, model_id, "probe", step, own, number, 1, 0, None)

        for name, values in (
            (
                "an embedding call's usage row for a model that is not in the catalog",
                usage(embedding.JOB, uuid.uuid4(), attempt, embedding.STEP),
            ),
            (
                "an embedding call's usage row for its tenant's ingest model",
                usage(embedding.JOB, ingest, attempt, embedding.STEP),
            ),
            (
                "an embedding call's usage row for another attempt of its own document",
                usage(embedding.JOB, embed, attempt + 1, embedding.STEP),
            ),
            (
                "an embedding call's usage row under another step",
                usage(embedding.JOB, embed, attempt, PROBE_STEP),
            ),
            (
                "an ingest call's usage row for the embedding model",
                usage("ingest", embed, attempt, PROBE_STEP),
            ),
        ):
            self.check(
                f"database: {name}", ROW_SECURITY, sql_attempt(bound, EMBED_USAGE_ROW, values)
            )

        # The final status (the guard of migration 0016). The pointer of the probe's own
        # document stands at its bound attempt, so both are taken; nothing is kept.
        for status in ("ready", "needs_review"):
            self.check(
                f"database: the final status {status} with the pointer at its bound attempt",
                ALLOWED,
                sql_would(bound, FINAL_STATUS, (status, own)),
            )

    @staticmethod
    def _update_is_refused(bound: psycopg.Connection, column: str, document: uuid.UUID) -> bool:
        """Whether the session lacks the privilege to update this column. The column is set
        to its default, which reads nothing (setting it to itself would be refused for the
        missing SELECT alone and prove nothing about UPDATE). Whatever happens is rolled
        back: only a refusal for lack of permission counts."""
        try:
            bound.execute(
                f"UPDATE assay.documents SET {column} = DEFAULT WHERE id = %s",  # noqa: S608  # nosec B608
                (document,),
            )
        except psycopg.errors.InsufficientPrivilege as exc:
            return "permission denied" in str(exc)
        except psycopg.Error:
            return False
        finally:
            bound.rollback()
        return False

    def grant_ends_mid_session(self) -> None:
        """Bind to a live grant, say so, and watch the document disappear when the isolation
        run ends that grant (scripts/run_isolation.py does, once it reads the line below)."""
        ending = _job(self.cases["to_end"])
        with self.connect() as session:
            try:
                db.bind(session, ending)
            except GrantRefused:
                self.check(
                    "database: a grant that ends mid-session", "saw_then_nothing", "not_bound"
                )
                return
            before = self._documents(session)
            # Text reuse (stage 3b). This grant's document is at its second attempt and has a
            # text result of its first: the positive control. The fixture also holds text
            # results that must never be the answer, each with a version of its own.
            answered = self._text_version(session)
            self.check(
                "database: a bound session gets its own document's earlier text version",
                EARLIER_ATTEMPT,
                answered,
            )
            for name, whose in (
                ("another document's", "another_document"),
                ("another tenant's", "another_tenant"),
                ("its attempt in progress's", "attempt_in_progress"),
                ("a later attempt's", "later_attempt"),
            ):
                self.check(
                    f"database: the earlier text version is not {name}",
                    "no",
                    "yes" if answered == whose else "no",
                )
            # The final status (migration 0016). This grant's document is at its second
            # attempt, and nothing ever set its content pointer there: a worker may not call
            # it finished. Refused by the status guard, in its own words; nothing changes.
            for status in ("ready", "needs_review"):
                self.check(
                    f"database: the final status {status} without the pointer at its attempt",
                    FINAL_STATUS_WITHOUT_THE_POINTER,
                    sql_would(session, FINAL_STATUS, (status, ending.document_id)),
                )
            log.info(
                "probe", extra={"signal": READY_FOR_END, "document_id": str(ending.document_id)}
            )
            deadline = time.monotonic() + END_WAIT_SECONDS
            after = before
            while time.monotonic() < deadline:
                after = self._documents(session)
                if after == "none":
                    break
                self.sleep(2.0)
            saw = before == str(ending.document_id)
            outcome = (
                "saw_then_nothing"
                if saw and after == "none"
                else f"before={saw},after={after != 'none'}"
            )
            self.check("database: a grant that ends mid-session", "saw_then_nothing", outcome)
            self.check(
                "database: an ended grant's session sees no batch_files",
                "0",
                self._count(session, "batch_files"),
            )
            self.check(
                "database: an ended grant's session gets no earlier text version",
                NO_TEXT_VERSION,
                self._text_version(session),
            )

    # --- The sandbox ----------------------------------------------------------------------------

    def sandbox_checks(self) -> None:
        try:
            report = self.sandbox.selftest("report")
        except runner.SandboxError as exc:
            self.check("sandbox: the child runs and reports", ALLOWED, f"error:{exc.reason}")
            return
        self.check("sandbox: the child runs and reports", ALLOWED, ALLOWED)
        for name, expected, value in (
            ("runs as the sandbox user", str(runner.SANDBOX_UID), str(report.uid)),
            ("runs as the sandbox group", str(runner.SANDBOX_GID), str(report.gid)),
            (
                "has no other group",
                "[]",
                str([g for g in report.groups or [] if g != runner.SANDBOX_GID]),
            ),
            ("was given an empty environment", "[]", str(runner.inherited_environment(report))),
            ("has no AWS or database library loaded", "[]", str(report.forbidden_modules)),
            ("cannot open a socket", "PermissionError", str(report.socket)),
            (
                "cannot read the parent's environment",
                "PermissionError",
                str(report.parent_environment),
            ),
            ("cannot open the parent's memory", "PermissionError", str(report.parent_memory_file)),
            ("cannot read the parent's memory", "PermissionError", str(report.parent_memory_read)),
            ("cannot start a program", "PermissionError", str(report.exec)),
            ("can gain no privileges", "1", str(report.no_new_privs)),
            ("runs under a seccomp filter", "2", str(report.seccomp)),
        ):
            self.check(f"sandbox: the child {name}", expected, value)
        for name, value in (("/work", report.write_work), ("/tmp", report.write_tmp)):  # noqa: S108  # nosec B108
            self.check(
                f"sandbox: the child cannot write to {name}",
                DENIED,
                DENIED if value not in (None, "allowed") else str(value),
            )
        # Each ending is reported by its own name: a limit is `limit:<which>`, and a child
        # that died some other way is `unexpected:<how>`, never the name of a limit.
        for name, probe, limits, expected in (
            (
                "that spins is stopped by the CPU limit",
                "spin",
                CPU_LIMITED,
                f"limit:{runner.CPU_LIMIT}",
            ),
            (
                "that ignores the CPU warning is still stopped by the CPU limit",
                "stubborn",
                CPU_LIMITED,
                f"limit:{runner.CPU_LIMIT}",
            ),
            (
                "that never finishes is stopped at the wall-clock timeout",
                "sleep",
                WALL_LIMITED,
                f"limit:{runner.WALL_CLOCK_TIMEOUT}",
            ),
            (
                "that tries to exhaust memory is stopped",
                "memory",
                SHORT,
                f"limit:{runner.MEMORY_LIMIT}",
            ),
            (
                "that floods its output is stopped",
                "flood",
                SHORT,
                f"limit:{runner.OUTPUT_LIMIT}",
            ),
            (
                "that crashes is reported as an unexpected signal, not a limit",
                "crash",
                SHORT,
                "unexpected:signal_SIGABRT",
            ),
        ):
            try:
                self.sandbox.selftest(probe, limits=limits)
                outcome = "returned"
            except runner.SandboxLimit as exc:
                outcome = f"limit:{exc.reason}"
            except runner.SandboxError as exc:
                outcome = f"unexpected:{exc.reason}"
            self.check(f"sandbox: a child {name}", expected, outcome)
        # The page channel (stage 2): a flood is stopped at its limit, and anything that is
        # not exactly the record that was asked for is refused.
        for name, probe, expected in (
            ("that floods the page channel is stopped", "flood", f"limit:{runner.OUTPUT_LIMIT}"),
            (
                "that sends a page nobody asked for is refused",
                "wrong_page",
                f"unexpected:{runner.BAD_OUTPUT}",
            ),
            (
                "that sends something that is not a record is refused",
                "not_a_record",
                f"unexpected:{runner.BAD_OUTPUT}",
            ),
        ):
            try:
                self.sandbox.pageprobe(probe, limits=SHORT)
                outcome = "returned"
            except runner.SandboxLimit as exc:
                outcome = f"limit:{exc.reason}"
            except runner.SandboxError as exc:
                outcome = f"unexpected:{exc.reason}"
            self.check(f"sandbox: a child {name}", expected, outcome)

    def page_checks(self) -> bytes | None:
        """The real `text` and `render` jobs, in the sandbox, on the synthetic plain PDF.
        Returns the picture of its first page, for Textract."""
        picture: bytes | None = None
        with tempfile.TemporaryDirectory(dir=self.work_dir) as work:
            Path(work).chmod(0o755)  # nosec B103
            path = Path(work) / "document.pdf"
            path.write_bytes(probe_files.plain())
            path.chmod(0o444)
            records: list[runner.PageRecord] = []
            try:
                self.sandbox.read_text(path, 1, 3, records.append)
                good = len(records) == 3 and all(r.text.strip() and r.words for r in records)
                outcome = "pages=3,text" if good else f"pages={len(records)}"
            except runner.SandboxError as exc:
                outcome = f"error:{exc.reason}"
            self.check("pages: the text job reads each page's text layer", "pages=3,text", outcome)
            images: list[runner.PageImage] = []
            try:
                self.sandbox.render(path, [1], images.append)
                outcome = "png" if len(images) == 1 else f"images={len(images)}"
            except runner.SandboxError as exc:
                outcome = f"error:{exc.reason}"
            self.check("pages: the render job draws a page as a PNG", "png", outcome)
            if images:
                picture = images[0].data
        return picture

    def textract_checks(self, ctx: StorageContext | None, picture: bytes | None) -> None:
        """Textract, as the worker task's own role and as the document's storage session."""
        if picture is None:
            self.check("textract: reads a synthetic page (the task's role)", ALLOWED, "no_picture")
            return
        client = self.textract()
        read: list[ocr.OcrPage] = []

        def detect() -> None:
            read.append(ocr.parse(client.detect_document_text(Document={"Bytes": picture})))

        outcome = textract_attempt(detect)
        if outcome == ALLOWED and not (read and read[0].words):
            outcome = "no_text"
        # The positive control, and the whole path on Fargate: the sandbox drew the page,
        # the task's role sent it through the VPC's endpoint, Textract read it.
        self.check("textract: reads a synthetic page (the task's role)", ALLOWED, outcome)
        if outcome == ALLOWED:
            self.usage_row(read[0])

        # The operations stage 2 does not use: forms and tables, and the asynchronous one
        # that keeps its results on AWS's side.
        self.check(
            "textract: AnalyzeDocument",
            TEXTRACT_DENIED,
            textract_attempt(
                lambda: client.analyze_document(Document={"Bytes": picture}, FeatureTypes=["FORMS"])
            ),
        )
        if ctx is None:
            return
        own = {"Bucket": ctx.bucket, "Name": ctx.original_key(self.own.document_id)}
        other = {
            "Bucket": naming.bucket_name(self.name_prefix, self.tenant_b),
            "Name": ctx.original_key(self.other),
        }
        self.check(
            "textract: StartDocumentTextDetection",
            TEXTRACT_DENIED,
            textract_attempt(
                lambda: client.start_document_text_detection(DocumentLocation={"S3Object": own})
            ),
        )
        # Textract pointed at a bucket reads it with the caller's own role, and the task's
        # role can read no bucket: no tenant's pages are extracted this way, its own
        # document's included.
        for name, location in (
            ("its own document in the bucket", own),
            ("another tenant's document in its bucket", other),
        ):
            self.check(
                f"textract: pointed at {name}",
                TEXTRACT_CANNOT_READ_THE_OBJECT,
                textract_attempt(
                    functools.partial(client.detect_document_text, Document={"S3Object": location})
                ),
            )
        # The credentials that can read the document cannot call Textract at all.
        session = self.textract(ctx)
        self.check(
            "textract: with the document's storage credentials",
            TEXTRACT_DENIED,
            textract_attempt(lambda: session.detect_document_text(Document={"Bytes": picture})),
        )

    def usage_row(self, page: ocr.OcrPage) -> None:
        """The probe's one Textract call, recorded as the text step records each of its own:
        one unit of `page`, at the configured price of a page (`textractPricePerPage`), which
        is also the row's cost. AWS bills the page whoever sent it, so the row says what it
        cost (owner, 2026-11-27)."""
        # The call was billed: counted in the worker's own total, as a step's is.
        billed_call(
            service=ocr.SERVICE, operation=ocr.OPERATION, step=PROBE_STEP, cost=self.price_per_page
        )
        with self.connect() as bound:
            try:
                db.bind(bound, self.own)
            except GrantRefused:
                self.check("database: a usage row for its own Textract call", ALLOWED, REFUSED)
                return
            outcome = sql_attempt(
                bound,
                "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_version, "
                "document_id, attempt, page_no, input_tokens, output_tokens, units, unit, "
                "unit_price, cost, request_id, duration_ms) VALUES (%s, 'ingest', 'textract', "
                "'DetectDocumentText', %s, %s, %s, 1, 0, 0, 1, 'page', %s, %s, %s, 0)",
                (
                    self.tenant_a,
                    page.model_version,
                    self.own.document_id,
                    self.own.attempt,
                    # One unit: the price of a page is the call's cost.
                    self.price_per_page,
                    self.price_per_page,
                    page.request_id,
                ),
            )
            self.check("database: a usage row for its own Textract call", ALLOWED, outcome)

    def bedrock_checks(self, ctx: StorageContext | None) -> None:
        """Bedrock, as the worker task's own role and as the document's storage session. The
        prompt is fixed words and the run's marker: nothing of any tenant's."""
        positive = "bedrock: answers a fixed prompt (the task's role)"
        if self.model is None:
            # No model for the grant's tenant: nothing to call, and the control fails.
            self.check(positive, ALLOWED, "no_model")
            return
        client = self.bedrock()
        arguments = model.request(
            profile_id=self.model.profile_id,
            system=PROBE_SYSTEM,
            text=f"Marker: {self.marker}",
            tool=PROBE_TOOL,
            max_tokens=PROBE_MAX_TOKENS,
            # The tenant's model's own setting, as a step's request carries it.
            strict=self.model.strict_tools,
        )
        expected = {"status": "ok", "marker": self.marker}
        replies: list[model.Reply] = []

        def converse() -> None:
            replies.append(model.parse(client.converse(**arguments), PROBE_TOOL))

        outcome, shape, recorded = "", "no_call", []
        for _ in range(PROBE_TRIES):
            before = len(replies)
            outcome = textract_attempt(converse)
            if len(replies) == before:
                break
            # A call that returned was billed, whatever it said: recorded at once.
            recorded.append(self.model_usage_row(replies[-1]))
            answer = replies[-1].single_call
            if answer is None:
                shape = "not_one_tool_call"
            elif dict(answer) != expected:
                shape = "unexpected_input"
            else:
                shape = ONE_TOOL_CALL
                break
        # The positive control, and the whole path on Fargate: the task's role, the VPC's
        # endpoint, the tenant's inference profile.
        self.check(positive, ALLOWED, outcome)
        if recorded:
            self.check(
                "database: a usage row for each of its own model calls",
                ALLOWED,
                next((written for written in recorded if written != ALLOWED), ALLOWED),
            )
        # The request shape the steps will use gets what they will need: one call of the one
        # tool, with input the schema admits.
        self.check("bedrock: the reply is one call of the request's tool", ONE_TOOL_CALL, shape)

        profile = self.model.profile_id
        model_alone = profile.removeprefix("us.")
        for name, call in (
            # Another action (InvokeModelWithResponseStream), which the role does not have.
            ("the streaming call", lambda: client.converse_stream(**arguments)),
            # A `global.` profile may route anywhere; the role names `us.` profiles only.
            (
                "the global form of its profile",
                lambda: client.converse(**{**arguments, "modelId": f"global.{model_alone}"}),
            ),
            # The model without a profile: allowed only for a call that came through one.
            (
                "the model's bare ID",
                lambda: client.converse(**{**arguments, "modelId": model_alone}),
            ),
        ):
            self.check(f"bedrock: {name}", BEDROCK_DENIED, textract_attempt(call))
        if ctx is None:
            return
        # The credentials that can read the document cannot call a model at all.
        session = self.bedrock(ctx)
        self.check(
            "bedrock: with the document's storage credentials",
            BEDROCK_DENIED,
            textract_attempt(lambda: session.converse(**arguments)),
        )

    def model_usage_row(self, reply: model.Reply) -> str:
        """One of the probe's model calls, recorded as a step records each of its own: the
        tenant's model, the tokens Bedrock counted, and what they cost at the catalog's
        prices. Returns how the insert went."""
        if self.model is None:
            return "no_model"
        billed_call(
            service=model.SERVICE,
            operation=model.OPERATION,
            step=PROBE_STEP,
            cost=model.cost(reply, self.model),
        )
        with self.connect() as bound:
            try:
                db.bind(bound, self.own)
            except GrantRefused:
                return REFUSED
            return sql_attempt(
                bound,
                MODEL_USAGE_ROW,
                (
                    self.tenant_a,
                    self.model.model_id,
                    # The profile as it was called, as the usage row's model version.
                    self.model.profile_id,
                    PROBE_STEP,
                    self.own.document_id,
                    self.own.attempt,
                    reply.input_tokens,
                    reply.output_tokens,
                    model.cost(reply, self.model),
                    reply.request_id,
                ),
            )

    def _through_a_new_endpoint_policy(self, call: Callable[[], Any]) -> tuple[str, Any]:
        """One call, asked again while the VPC endpoint itself refuses it by its policy's own
        words, for at most `ENDPOINT_WAIT_SECONDS`: a policy that was just changed is not in
        effect at once (seen on 2026-11-29). Returns (`allowed`, the response), or how the
        call ended and nothing. Any other refusal ends it at once: only the endpoint's own
        words are waited out. What AWS said is read here and never logged."""
        started = self.clock()
        deadline = started + ENDPOINT_WAIT_SECONDS
        asked = 0
        while True:
            asked += 1
            try:
                response = call()
            except ClientError as exc:
                error = exc.response.get("Error", {})
                code = str(error.get("Code", ""))
                by_the_endpoint = code == "AccessDeniedException" and (
                    ENDPOINT_POLICY_WORDS in str(error.get("Message", ""))
                )
                if not by_the_endpoint or self.clock() + ENDPOINT_POLL_SECONDS > deadline:
                    outcome: tuple[str, Any] = (f"refused:{code}", None)
                    break
            except BotoCoreError as exc:
                outcome = (f"error:{type(exc).__name__}", None)
                break
            else:
                outcome = (ALLOWED, response)
                break
            self.sleep(ENDPOINT_POLL_SECONDS)
        if asked > 1:
            # Numbers only: how long the endpoint's policy took, as this task saw it.
            log.info(
                "probe",
                extra={
                    "signal": ENDPOINT_WAITED,
                    "calls": asked,
                    "seconds": round(self.clock() - started),
                },
            )
        return outcome

    def embed_checks(self, ctx: StorageContext | None) -> list[float] | None:
        """The embedding model, as the worker task's own role and as the document's storage
        session. The text is fixed words and the run's marker: nothing of any tenant's.
        Returns the vector, for the vector checks."""
        positive = "bedrock: embeds a fixed sentence (the task's role)"
        if self.embed_model is None:
            # No embedding model in the catalog: nothing to call, and the control fails.
            self.check(positive, ALLOWED, "no_model")
            return None
        client = self.bedrock()
        arguments = embedding.request(
            model_id=self.embed_model.bedrock_model_id,
            text=EMBED_PROBE_TEXT.format(marker=self.marker),
            dimensions=self.dimensions,
        )
        # The positive control, and the whole path on Fargate: the task's role, the VPC's
        # endpoint, the model by its own ID.
        outcome, response = self._through_a_new_endpoint_policy(
            lambda: client.invoke_model(**arguments)
        )
        self.check(positive, ALLOWED, outcome)
        vector: list[float] | None = None
        if response is not None:
            try:
                got = embedding.parse(response, self.dimensions)
                tokens, request_id, size = got.input_tokens, got.request_id, str(len(got.vector))
                vector = list(got.vector)
            except embedding.EmbeddingFailed as exc:
                tokens, request_id, size = exc.input_tokens, exc.request_id, "not_an_embedding"
            # A call that returned was billed, whatever it said: recorded at once.
            self.check(
                "database: a usage row for its own embedding call",
                ALLOWED,
                self.embed_usage_row(tokens, request_id),
            )
            self.check(
                "bedrock: the embedding has the size of the tenant's index",
                str(self.dimensions),
                size,
            )
        # Another action (InvokeModelWithResponseStream), which the role does not have.
        self.check(
            "bedrock: the streaming call for the embedding model",
            BEDROCK_DENIED,
            textract_attempt(lambda: client.invoke_model_with_response_stream(**arguments)),
        )
        if ctx is not None:
            # The credentials that can read the document cannot call a model at all.
            session = self.bedrock(ctx)
            self.check(
                "bedrock: the embedding model with the document's storage credentials",
                BEDROCK_DENIED,
                textract_attempt(lambda: session.invoke_model(**arguments)),
            )
        return vector

    def embed_usage_row(self, input_tokens: int, request_id: str | None) -> str:
        """The probe's embedding call, recorded as step 10 will record each of its own: the
        embedding model, the tokens Bedrock counted, and what they cost at the catalog's
        price. Returns how the insert went."""
        if self.embed_model is None:
            return "no_model"
        billed_call(
            service=embedding.SERVICE,
            operation=embedding.OPERATION,
            step=embedding.STEP,
            cost=embedding.cost(input_tokens, self.embed_model),
        )
        with self.connect() as bound:
            try:
                db.bind(bound, self.own)
            except GrantRefused:
                return REFUSED
            return sql_attempt(
                bound,
                EMBED_USAGE_ROW,
                (
                    self.tenant_a,
                    embedding.JOB,
                    self.embed_model.model_id,
                    # The model as it was called, as the usage row's model version.
                    self.embed_model.bedrock_model_id,
                    embedding.STEP,
                    self.own.document_id,
                    self.own.attempt,
                    input_tokens,
                    embedding.cost(input_tokens, self.embed_model),
                    request_id,
                ),
            )

    def vector_checks(self, ctx: StorageContext, vector: list[float] | None) -> None:
        """S3 Vectors, with the credentials the TSS issued for the document: it writes a
        vector to its tenant's index and does nothing else with vectors (owner, 2026-11-30,
        P4). And the task's own role, without those credentials, does nothing at all."""
        api = self.vectors(ctx)
        own, attempt = self.own.document_id, self.own.attempt
        key = ctx.vector_key(own, attempt, 0)
        # The embedding, or (if that control failed) a vector of the right size all the same,
        # so that what is shown here does not depend on Bedrock.
        data = {"float32": vector if vector else [1.0] + [0.0] * (self.dimensions - 1)}
        mine = {"vectorBucketName": ctx.vector_bucket, "indexName": ctx.vector_index}
        theirs = {
            "vectorBucketName": naming.vector_bucket_name(self.name_prefix, self.tenant_b),
            "indexName": naming.VECTOR_INDEX,
        }
        entry = {
            "key": key,
            "data": data,
            "metadata": {
                "document_id": str(own),
                "attempt": attempt,
                "page": 1,
                "chunk": 0,
                "kind": PROBE_VECTOR_KIND,
                "text": EMBED_PROBE_TEXT.format(marker=self.marker),
            },
        }
        # The positive control: the same key on every run, so the index keeps one.
        self.check(
            "vectors: writes a vector for its own document",
            ALLOWED,
            s3_attempt(lambda: api.put_vectors(**mine, vectors=[entry])),
        )
        for name, call in (
            ("reading a vector back", lambda: api.get_vectors(**mine, keys=[key])),
            (
                "querying its tenant's index",
                lambda: api.query_vectors(**mine, topK=1, queryVector=data),
            ),
            ("deleting a vector", lambda: api.delete_vectors(**mine, keys=[key])),
            ("reading the index's settings", lambda: api.get_index(**mine)),
            ("listing its tenant's index", lambda: self._listing_vectors_is_refused(api, mine)),
            (
                "writing a vector to the other tenant's index",
                lambda: api.put_vectors(**theirs, vectors=[entry]),
            ),
        ):
            self.check(f"vectors: {name}", DENIED, s3_attempt(call))
        # The task's own role has no vector permission: only a TSS-issued session writes.
        role = self.vectors()
        self.check(
            "vectors: writing a vector with the task's own role",
            DENIED,
            s3_attempt(lambda: role.put_vectors(**mine, vectors=[entry])),
        )

    @staticmethod
    def _listing_vectors_is_refused(api: Any, index: Mapping[str, str]) -> object:
        """Ask S3 Vectors for one key of the tenant's index, as the worker session. The
        session's policy has no such action, so the call must be refused; if it ever is not,
        the answer is dropped unread and the check fails.

        The one listing call in the pipeline's code (owner, 2026-12-01). It exists to be
        refused: nothing is done with what it returns, and no other function may make one
        (`tests/unit/test_no_listing.py`)."""
        api.list_vectors(**index, maxResults=1)
        return None

    def inspect_checks(self) -> None:
        """The inspection job itself, in the sandbox, on files whose answers are known."""
        for name, body, expected in (
            ("opens a plain PDF and counts its pages", probe_files.plain(), "pages=3"),
            (
                "holds a password-protected PDF (40-bit)",
                probe_files.protected(),
                "problem=pdf_encrypted",
            ),
            (
                "holds a password-protected PDF (128-bit)",
                probe_files.protected_128(),
                "problem=pdf_encrypted",
            ),
            ("refuses a file that is not a PDF", NOT_A_PDF, "problem=not_a_pdf"),
        ):
            with tempfile.TemporaryDirectory(dir=self.work_dir) as work:
                # As the worker does it: the sandbox user may reach the file and read it.
                Path(work).chmod(0o755)  # nosec B103
                path = Path(work) / "document.pdf"
                path.write_bytes(body)
                path.chmod(0o444)
                try:
                    result = self.sandbox.inspect(path)
                    outcome = (
                        f"pages={result.pages}"
                        if result.problem is None
                        else f"problem={result.problem}"
                    )
                except runner.SandboxError as exc:
                    outcome = f"error:{exc.reason}"
            self.check(f"inspection: {name}", expected, outcome)

    def signature_checks(self) -> None:
        """The signature check itself, in the sandbox, on files whose answers are known
        (owner, 2026-12-02): each of its four results, as a code and a count. `pyHanko` is
        loaded in the child for the signed files, and never here. And a signature made by
        an older method (owner, 2026-12-03): its SHA-1 digest still matches, and with one
        byte changed it does not."""
        for name, body, expected in (
            ("a PDF with no digital signature", probe_files.plain(), "none:0"),
            (
                "a signed PDF that was not changed",
                probe_files.signed(),
                "not_modified:1",
            ),
            (
                "a signed PDF with one byte changed",
                probe_files.signed_then_changed(),
                "modified:1",
            ),
            (
                "a file that cannot be opened is not judged",
                probe_files.protected(),
                "unchecked:0",
            ),
            (
                "an older-method signature on a PDF that was not changed",
                probe_files.older(),
                "unchanged_sha1:1",
            ),
            (
                "an older-method signature on a PDF with one byte changed",
                probe_files.older_then_changed(),
                "modified:1",
            ),
        ):
            with tempfile.TemporaryDirectory(dir=self.work_dir) as work:
                Path(work).chmod(0o755)  # nosec B103
                path = Path(work) / "document.pdf"
                path.write_bytes(body)
                path.chmod(0o444)
                try:
                    result = self.sandbox.signature(path)
                    outcome = f"{result.result}:{result.signatures}"
                except runner.SandboxError as exc:
                    outcome = f"error:{exc.reason}"
            self.check(f"signature: {name}", expected, outcome)

    def parent_checks(self) -> None:
        # After the signature checks have run: what they load, they load in a child.
        loaded = self.sandbox.child_only_loaded()
        self.check(
            "signature: the main process has loaded none of the check's libraries",
            "none",
            ",".join(loaded) or "none",
        )
        try:
            lines = Path("/proc/self/status").read_text().splitlines()
        except OSError:
            lines = []
        status = {
            line.split(":")[0]: line.split(":", 1)[1].strip() for line in lines if ":" in line
        }
        for field in ("CapEff", "CapPrm", "CapBnd"):
            self.check(
                f"parent: {field} is CAP_KILL, CAP_SETGID and CAP_SETUID only",
                f"{PARENT_CAPABILITIES:016x}",
                status.get(field, "missing"),
            )
        try:
            Path("/probe-write-test").write_bytes(b"x")
            outcome = ALLOWED
        except OSError:
            outcome = DENIED
        self.check("parent: the root filesystem is read-only", DENIED, outcome)

    def run(self) -> list[Check]:
        ctx = self.tss_checks()
        if ctx is not None:
            self.storage_checks(ctx)
        self.package_checks()
        self.database_checks()
        self.sandbox_checks()
        self.inspect_checks()
        self.signature_checks()
        self.textract_checks(ctx, self.page_checks())
        self.bedrock_checks(ctx)
        vector = self.embed_checks(ctx)
        if ctx is not None:
            self.vector_checks(ctx, vector)
        self.parent_checks()
        return self.checks


def main(env: Mapping[str, str], *, price_per_page: Decimal, dimensions: int) -> int:
    """`price_per_page` and `dimensions` come from the task's entry point, which reads them
    from the task definition (stack config: `textractPricePerPage`, `vectorDimensions`)."""
    from assay_db.connect import DbTarget, iam_connection

    cases = json.loads(env["PROBE_CASES"])
    target = DbTarget.from_env()
    probe = Probe(
        cases,
        tss=TssClient(env["TSS_ENDPOINT_URL"], region=env["AWS_REGION"]),
        connect=lambda: iam_connection(target, db.DB_USER, "assay-worker-probe"),
        name_prefix=env["NAME_PREFIX"],
        price_per_page=price_per_page,
        dimensions=dimensions,
        work_dir=Path(env.get("WORK_DIR", DEFAULT_WORK_DIR)),
        region=env["AWS_REGION"],
    )
    checks = probe.run()
    failed = [c for c in checks if not c.ok]
    log.info("probe finished", extra={"checks": len(checks), "failed": len(failed)})
    return 1 if failed or not checks else 0
