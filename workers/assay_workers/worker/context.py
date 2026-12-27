"""What every step of the worker task works with: its document, its dependencies, the PDF.

Shared by `run` (the loop and the `inspect` step), `text` (step 5), the steps that ask a
model (`split`, `signers`, `extract`: steps 6 to 8) and `embed` (step 10), so none imports
another.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import Connection, Engine, text

from assay_db import batches
from assay_workers.runtime import TenantStorage
from assay_workers.sandbox.runner import InspectResult, PageImage, PageRecord
from assay_workers.worker.budget import Budget
from assay_workers.worker.chunking import Sizes
from assay_workers.worker.embedding import Embedding
from assay_workers.worker.model import Reply, Tool, WorkerModel
from assay_workers.worker.ocr import Ocr
from assay_workers.worker.pagetext import PageTexts

log = logging.getLogger("assay.worker")

CONTINUE, ON_HOLD, FAILED, NOT_ELIGIBLE = "continue", "on_hold", "failed", "not_eligible"
CHECKSUM_MISMATCH = "checksum_mismatch"
# The prefix of an event's error type that names a sandbox ending: `sandbox.cpu_limit`.
SANDBOX = "sandbox"


class ChecksumMismatch(Exception):
    """The stored PDF is not the one that was registered and scanned."""


class Pages(Protocol):
    """The sandbox, as the text step uses it: each call is one confined child, and `handle`
    gets one checked record at a time."""

    def read_text(
        self, source: Path, first: int, last: int, handle: Callable[[PageRecord], None]
    ) -> None: ...

    def render(
        self, source: Path, pages: Sequence[int], handle: Callable[[PageImage], None]
    ) -> None: ...


@dataclass(frozen=True)
class TextSettings:
    """Step 5's settings, all from stack config (never from code)."""

    # A page whose quality score is below this goes to Textract (`textQualityThreshold`).
    threshold: float
    # A document with more pages than this is not read at all (`textMaxPages`).
    max_pages: int
    # What one Textract page costs, in US dollars (`textractPricePerPage`).
    price_per_page: Decimal

    def __post_init__(self) -> None:
        if not 0.0 < self.threshold <= 1.0:
            raise ValueError("the quality threshold must be above 0 and at most 1")
        if self.max_pages < 1:
            raise ValueError("the page limit must be at least 1")
        if not self.price_per_page.is_finite() or self.price_per_page < 0:
            raise ValueError("the price of a page must be zero or more")


class Reads(Protocol):
    """What reading pages needs of a task: the sandbox's page jobs, Textract, and the text
    step's settings. A document's `Deps` is one; so is a package's
    (`package_read.PackageDeps`)."""

    @property
    def pages(self) -> Pages: ...

    @property
    def ocr(self) -> Ocr: ...

    @property
    def text(self) -> TextSettings: ...


class ModelClient(Protocol):
    """Bedrock's Converse, as the steps use it (`model.BedrockModel`): one call, tried again
    while Bedrock is busy. Raises `model.ModelFailed`."""

    def converse(
        self,
        *,
        profile_id: str,
        system: str,
        text: str,
        tool: Tool,
        max_tokens: int,
        strict: bool,
    ) -> Reply: ...


# How a date written in numbers alone is read (stack config `defaultDateOrder`).
MONTH_FIRST, DAY_FIRST = "month_first", "day_first"
DATE_ORDERS = (MONTH_FIRST, DAY_FIRST)


@dataclass(frozen=True)
class ExtractSettings:
    """Steps 6 to 8's settings, all from stack config (never from code)."""

    # A field whose confidence is below this is a reason for review (`fieldConfidenceThreshold`).
    field_threshold: float
    # So is a page the model assigned to a form with less than this (`splitConfidenceThreshold`).
    split_threshold: float
    # The most one attempt may cost, Textract and Bedrock together, in US dollars
    # (`attemptCostCap`).
    cost_cap: Decimal
    # How a date written in numbers alone is read: `month_first` or `day_first`
    # (`defaultDateOrder`). None: no default, and such a date is stored as written, flagged.
    date_order: str | None = None

    def __post_init__(self) -> None:
        for threshold in (self.field_threshold, self.split_threshold):
            if not 0.0 <= threshold <= 1.0:
                raise ValueError("a confidence threshold is between 0 and 1")
        if not self.cost_cap.is_finite() or self.cost_cap <= 0:
            raise ValueError("the cost cap must be above zero")


class EmbedClient(Protocol):
    """The embedding model, as step 10 uses it (`embedding.Embedder`): one text, one vector,
    tried again while Bedrock is busy. Raises `embedding.EmbeddingFailed`."""

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedding: ...


@dataclass(frozen=True)
class EmbedSettings:
    """Step 10's settings, all from stack config (never from code)."""

    # How a page's text is cut into chunks (`chunkTargetChars`, `chunkMaxChars`,
    # `chunkOverlapChars`), and the version of that chunking (`chunkingVersion`).
    sizes: Sizes
    # The size of every tenant's vector index (`vectorDimensions`).
    dimensions: int

    def __post_init__(self) -> None:
        if isinstance(self.dimensions, bool) or self.dimensions < 1:
            raise ValueError("the size of the vector index is a whole number from 1")


@dataclass(frozen=True)
class SignatureResult:
    """What the signature check's sandbox job answers: numbers and a code from a fixed set
    (`none`, `not_modified`, `modified`, `unchecked`, and for a signature made by an older
    method `older_method` and `unchanged_sha1`). Whether the PDF changed after it was
    signed; never who signed it. `why`: for a result that is `modified`, `unchecked` or
    `older_method`, a code that says which rule decided (`runner.SIGNATURE_WHYS`)."""

    result: str
    signatures: int
    why: str | None = None


@dataclass(frozen=True)
class Deps:
    # Bound to the job's grant: it sees one document of one tenant.
    engine: Engine
    # The document's storage, from the TSS's /resolve-worker. Asked for when needed; each
    # call gives fresh credentials (they last 15 minutes).
    storage: Callable[[], TenantStorage]
    # Opens the PDF in a sandbox child.
    inspect: Callable[[Path], InspectResult]
    # The task's writable directory.
    work_dir: Path
    # Step 5: sandbox children that read and draw pages, Textract, and the step's settings.
    pages: Pages
    ocr: Ocr
    text: TextSettings
    # Steps 6 to 8 (stage 3b): Bedrock, through the task's own role, and the steps' settings.
    models: ModelClient
    extract: ExtractSettings
    # Step 10 (stage 4b): the embedding model, through the task's own role, and the step's
    # settings. The vectors are written with the document's storage (`storage().vectors`).
    embedder: EmbedClient
    embed: EmbedSettings
    # The signature check, in a sandbox child (`runner.signature`; owner, 2026-12-02). With
    # None the `signers` step records that no check was made, writes no `signature_check`
    # row and flags nothing: how every document processed before the check existed reads.
    signature: Callable[[Path], SignatureResult] | None = None


@dataclass(frozen=True)
class Document:
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    files: tuple[Any, ...]
    attempt: int = 1
    # Where the document's PDF is now: its `originals/` key once an attempt has copied it.
    s3_key: str | None = None

    def file(self, kind: str) -> Any | None:
        return next((f for f in self.files if f.kind == kind), None)

    @property
    def fields(self) -> dict[str, str]:
        return {"tenant_id": str(self.tenant_id), "document_id": str(self.document_id)}


@dataclass(frozen=True)
class Part:
    """One form the split step found: its pages, and how they were assigned. The task makes
    the ID itself: it can read no part back."""

    id: uuid.UUID
    start_page: int
    end_page: int
    form_type: str
    # `rule` or `model`.
    method: str
    # The least confidence of a page the model assigned; none for a part found by rule.
    confidence: float | None
    # How each of its pages came to be in it (`assay_schemas.evidence.PageSplitEvidence`,
    # as plain values): numbers and fixed codes, never a word of a page.
    evidence: tuple[dict[str, Any], ...] = ()


@dataclass
class Source:
    """The document's PDF, downloaded once for all the task's steps.

    `shared` is the directory the sandbox user can read (and only read): it holds the PDF.
    `private` is the parent's own, closed to every other user: page pictures and text wait
    there between a child's answer and Textract or the bucket.
    """

    doc: Document
    deps: Deps
    shared: Path
    private: Path
    # The storage the PDF was downloaded with, for a step that goes on at once.
    storage: TenantStorage | None = field(default=None, repr=False)
    _path: Path | None = field(default=None, repr=False)
    # What the steps of this task hand on to the ones after them. In memory only: the task
    # can read none of it back from the database.
    # - the attempt's page text and the S3 version of the text object it is (the text step);
    texts: PageTexts | None = field(default=None, repr=False)
    text_version: str | None = None
    # - the tenant's ingest model and the document's forms (the split step);
    model: WorkerModel | None = None
    parts: tuple[Part, ...] | None = None
    # - what the audit trail said, for the fields object (the signers step);
    trail: dict[str, Any] | None = field(default=None, repr=False)
    # - the envelope IDs the signers step stored whole (owner, 2026-12-04): an audit
    #   trail's, where it is on the trail's own pages, and each envelope stamp read by rule
    #   from the pages. For the extract step's one exception to masking. Empty when the
    #   signers step handed none on: nothing is then stored whole for them;
    envelope_ids: tuple[str, ...] = field(default=(), repr=False)
    # - the S3 version of the fields object (the extract step);
    fields_version: str | None = None
    # - every reason for review a step of this attempt recorded, as codes, never a note
    #   (`split`, `signers`, `extract`): the last step makes the final status from them;
    review: set[str] = field(default_factory=set)
    # - the names and labels of the fields the extract step stored, for a document
    #   type's required fields (owner, 2026-12-07): matched in code, never logged;
    field_names: frozenset[str] = field(default=frozenset(), repr=False)
    # - and what the attempt has spent against its cap.
    _budget: Budget | None = field(default=None, repr=False)

    @property
    def budget(self) -> Budget:
        if self._budget is None:
            self._budget = Budget(self.deps.extract.cost_cap)
        return self._budget

    def fetch(self) -> Path:
        """The PDF at exactly the version that scanned clean, its SHA-256 checked against
        the registration once more. Raises `ChecksumMismatch`."""
        if self._path is not None:
            return self._path
        pdf = self.doc.file(batches.PDF)
        if pdf is None or pdf.version_id is None:
            raise RuntimeError("the document has no clean PDF")
        path = self.shared / "document.pdf"
        self.storage = self.deps.storage()
        digest = self.storage.objects.download(pdf.s3_key, pdf.version_id, path)
        path.chmod(0o444)
        if digest != pdf.sha256:
            raise ChecksumMismatch
        self._path = path
        return path


def event(
    conn: Connection,
    doc: Document,
    step: str,
    status: str,
    detail: dict[str, Any] | None = None,
    *,
    text_version_id: str | None = None,
) -> None:
    """`text_version_id`: for the text step's result only (`batches.document_event`)."""
    batches.document_event(
        conn,
        tenant_id=doc.tenant_id,
        document_id=doc.document_id,
        step=step,
        status=status,
        detail=detail,
        text_version_id=text_version_id,
    )


def finish(
    deps: Deps,
    doc: Document,
    *,
    step: str,
    status: str,
    outcome: str,
    code: str,
    error_type: str | None = None,
    level: int = logging.INFO,
) -> str:
    """The document stops here: held or failed, with its code. `error_type` is a name for
    master admins (how a sandbox child ended); a tenant user sees the code's words only."""
    detail = {"error": code} if error_type is None else {"error": code, "error_type": error_type}
    with deps.engine.begin() as conn:
        event(conn, doc, step, outcome, detail)
        conn.execute(
            text(
                "UPDATE assay.documents SET status = :status, error_code = :code, "
                "completed_at = now() WHERE id = :id AND status = 'processing'"
            ),
            {"id": doc.document_id, "status": status, "code": code},
        )
    log.log(level, "not processed", extra=doc.fields | {"error": code, "step": step})
    return outcome


def checksum_mismatch(deps: Deps, doc: Document, step: str) -> str:
    """The scan step and the fingerprint step both checked this version; a difference now
    means the object changed under its version, which S3 does not allow. Fail loudly."""
    return finish(
        deps,
        doc,
        step=step,
        status="failed",
        outcome=FAILED,
        code=CHECKSUM_MISMATCH,
        level=logging.ERROR,
    )
