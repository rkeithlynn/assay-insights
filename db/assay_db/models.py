"""SQLAlchemy 2.0 models for every table in BUILD_SPEC.md section 7.

Conventions:

- Everything lives in schema `assay`. UUID primary keys, `timestamptz` everywhere.
- Every table except `ai_models` has `tenant_id` (in `tenants` the tenant ID is `id`) and a
  forced row-level security policy; see `assay_db.security`.
- Child tables reference their parent through `(tenant_id, parent_id)`, so the database
  itself rejects a row that points at another tenant's document, part, face or user.
- Values the spec enumerates are `text` columns with a CHECK constraint, not enum types.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from assay_db import typed

SCHEMA = "assay"

NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
}

# Enumerated values from the spec. The API and workers import these.
TENANT_KINDS = ("platform", "business")
TENANT_STATUSES = ("provisioning", "active", "suspended", "failed")
# A catalog model's status (migration 0028). A retired model is selected by no tenant.
MODEL_STATUSES = ("active", "retired")
# assay_tss.models.IsolationMode and StorageStatus.
STORAGE_MODES = ("dedicated",)
STORAGE_STATUSES = ("active", "offboarded")
# The jobs a tenant has a model for: its admin selects one of each (tenant_models).
JOBS = ("ingest", "query")
# The embedding model's job (stage 4; migration 0016). The platform's, never a tenant's: one
# model embeds for every tenant, because a tenant's vector index has that model's dimensions
# for good. It is in no tenant's list and no tenant selects it.
EMBED_JOB = "embed"
# The Envelope summary's job (owner, 2026-12-27; migration 0036): a tenant's third
# designation, under the rules of the other two. A master admin enables models for it, the
# tenant's admin selects one (`tenants.summary_model`), and only a catalog model that has
# the job is offered. A tenant may have none: it can then make no summary.
SUMMARY_JOB = "summary"
# Every job a tenant's list of models may hold (`tenant_models.job`).
TENANT_JOBS = (*JOBS, SUMMARY_JOB)
# Every job a catalog model may have, and every job an AI call may be recorded under.
CATALOG_JOBS = (*TENANT_JOBS, EMBED_JOB)
# Contract Analysis (owner, 2026-12-25; migration 0033): a job an AI call may be recorded
# under, and a purpose of its own on Billing. It is no catalog job: a model a tenant may
# allow for it is an active catalog model that has the `query` job, which are the models
# the API's own role may call.
ANALYSIS_JOB = "analysis"
USAGE_JOBS = (*CATALOG_JOBS, ANALYSIS_JOB)
ANALYSIS_STATUSES = ("complete", "failed")
SUMMARY_STATUSES = ("complete", "failed")
# Thirteen months in days: the longest a tenant may keep an Envelope summary, and what it
# keeps one unless its admin chooses fewer (migration 0036).
SUMMARY_RETENTION_MOST = 396
# Temporary packages (owner, 2026-12-27; migration 0037). A package is a draft loan
# package's files, uploaded to be analysed or summarised and never kept as documents.
# - `uploading`: its files are registered and their scan verdicts are awaited.
# - `ready`: every file's verdict is clean.
# - `refused`, `withdrawn`, `expired`: ended; its files are removed. `reason` says why.
PACKAGE_STATUSES = ("uploading", "ready", "refused", "withdrawn", "expired")
PACKAGE_LIVE_STATUSES = ("uploading", "ready")
PACKAGE_REASONS = (
    "threat_found",
    "not_scanned",
    "no_verdict",
    "withdrawn",
    "period_over",
)
# What a file is, chosen by the person who adds it.
PACKAGE_FILE_KINDS = (
    "envelope",
    "application",
    "paystub",
    "id_front",
    "id_back",
    "other",
)
PACKAGE_MEDIA_TYPES = ("application/pdf", "image/jpeg", "image/png")
# - `registered`: no verdict yet.
# - `clean`, `infected`: GuardDuty's verdict.
# - `unscanned`: GuardDuty said it could not scan the file.
# - `no_verdict`: nothing came in time: never uploaded, or never scanned.
PACKAGE_FILE_STATUSES = ("registered", "clean", "infected", "unscanned", "no_verdict")
# How many days a tenant keeps a package's uploaded files, photo IDs among them: 1
# unless its admin chooses otherwise, 30 at most, and 0 for "removed once read".
PACKAGE_FILE_DAYS_DEFAULT = 1
PACKAGE_FILE_DAYS_MOST = 30
# As assay_schemas.analysis has them (a test holds the two alike): the database package
# does not import the schemas.
ANALYSIS_FINDING_CODES = (
    "name_differs",
    "employer_differs",
    "income_differs",
    "amount_differs",
    "birth_date_differs",
    "date_differs",
    "address_differs",
    "identifier_differs",
    "statement_contradicted",
    "figures_do_not_add_up",
    "dates_out_of_order",
    "document_expired",
    "content_missing",
    "other_concern",
    # Migration 0035 (owner, 2026-12-26).
    "text_addressed_to_reader",
    "signers_share_email",
    "signer_differs_from_applicant",
    "check_digits_do_not_match",
)
ANALYSIS_SUBJECTS = (
    "applicant_name",
    "employer",
    "income",
    "pay",
    "loan_amount",
    "amount",
    "birth_date",
    "date",
    "address",
    "identity_document",
    "identifier",
    "other",
    # Migration 0035 (owner, 2026-12-26).
    "signing",
)
# Who made an AI call (ai_usage.service). Textract is billed by the page and has no tokens.
AI_SERVICES = ("bedrock", "textract")
USER_ROLES = ("master-admin", "master-user", "tenant-admin", "tenant-user")
USER_STATUSES = ("invited", "active", "disabled")
BATCH_STATUSES = ("open", "closed", "discarded")
DOCUMENT_STATUSES = (
    "uploaded",
    "scanning",
    "processing",
    "ready",
    "needs_review",
    "quarantined",
    "on_hold",
    "failed",
    "duplicate",
    # The document's batch was discarded, or its file removed, before it was processed
    # (owner decision, build step 6). Left out of the ingestion history unless asked for.
    "discarded",
)
# An upload in a batch (build step 6): one PDF or one companion file.
BATCH_FILE_KINDS = ("pdf", "companion")
# `companion_replacement`: a companion file attached or replaced after ingestion (build
# step 6, second half). It is registered against its document, not paired by name.
BATCH_FILE_PURPOSES = ("upload", "companion_replacement")
BATCH_FILE_STATUSES = (
    "registered",  # waiting for the upload and its scan result
    "clean",  # scanned clean; size and checksum match the registration; companion valid
    "invalid",  # a companion file that scanned clean but fails validation
    "mismatch",  # stored size or checksum differs from the registration
    "infected",  # THREATS_FOUND: moved to quarantine/
    "unsupported",  # UNSUPPORTED, ACCESS_DENIED or FAILED scan: held
    "scan_timeout",  # uploaded, but no scan result arrived in time: held
    "not_uploaded",  # registered, but nothing arrived before the link expired
    "removed",  # taken out of the batch by the admin, or dropped when it closed
)
PART_METHODS = ("rule", "model")
LABEL_SOURCES = ("companion",)
TEXT_SOURCES = ("native", "ocr")
SIGNER_SOURCES = ("audit_trail", "companion")
# Whether a PDF changed after it was signed (signature_check.result). Never "valid" or
# "trusted": the check says nothing about who signed.
# `older_method` and `unchanged_sha1` (migration 0020; owner, 2026-12-03): a signature made
# by an older method, not checked, or checked by its SHA-1 digest alone.
SIGNATURE_RESULTS = (
    "none",
    "not_modified",
    "modified",
    "unchecked",
    "older_method",
    "unchanged_sha1",
)
# A stamp on a page (migration 0019): a signature stamp (a name and a time, as an e-signing
# service prints them), or the envelope ID stamped in a page's heading. What the page shows:
# never a signer, and never among SIGNER_SOURCES.
STAMP_KINDS = ("signature", "envelope_id")
# The platforms whose signature stamp is read. One: Adobe Acrobat Sign.
STAMP_PLATFORMS = ("acrobat_sign",)
# What the `signers` step found when it held a stamp to the document's audit trail.
STAMP_COMPARISONS = ("agrees", "who", "when", "not_comparable", "envelope")
# `security`: a file quarantined. `document`: "Process again", a companion file replaced,
# "Mark as reviewed" (build step 6, second half).
AUDIT_CATEGORIES = ("auth", "user", "tenant", "audit", "security", "document")
ATTACHMENT_KINDS = (
    "paystub",
    "bank_statement",
    "tax_form",
    "id_document",
    "live_photo",
    "other",
)
FACE_KINDS = ("id_document", "live_photo")
FACE_MATCH_SCOPES = ("same_document", "other_document")
FRAUD_SCORE_KINDS = ("identity_photo", "stipulation")
REVIEW_STATES = ("open", "confirmed", "dismissed")


def one_of(column: str, values: tuple[str, ...]) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


uuid_pk = Annotated[
    uuid.UUID,
    mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")),
]
uuid_col = Annotated[uuid.UUID, mapped_column(UUID(as_uuid=True))]
tstz = Annotated[dt.datetime, mapped_column(DateTime(timezone=True))]
tstz_now = Annotated[
    dt.datetime, mapped_column(DateTime(timezone=True), server_default=text("now()"))
]
json_doc = Annotated[Any, mapped_column(JSONB)]


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012
        str: Text(),
        int: Integer(),
        float: REAL(),
        bool: Boolean(),
        dt.date: Date(),
    }


def tenant_fk() -> Any:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), nullable=False, index=True
    )


def child_of(parent: str, column: str) -> ForeignKeyConstraint:
    """`(tenant_id, column)` references `parent(tenant_id, id)`: parent and child share a tenant."""
    return ForeignKeyConstraint(
        ["tenant_id", column],
        [f"{SCHEMA}.{parent}.tenant_id", f"{SCHEMA}.{parent}.id"],
    )


def same_attempt(parent: str, column: str, name: str) -> ForeignKeyConstraint:
    """`column` references a `parent` row of the same tenant, document and attempt. Named:
    the convention's name would be longer than PostgreSQL keeps."""
    return ForeignKeyConstraint(
        ["tenant_id", "document_id", "attempt", column],
        [
            f"{SCHEMA}.{parent}.tenant_id",
            f"{SCHEMA}.{parent}.document_id",
            f"{SCHEMA}.{parent}.attempt",
            f"{SCHEMA}.{parent}.id",
        ],
        name=name,
    )


# --- Platform-wide catalog -------------------------------------------------------------


class AiModel(Base):
    """The model catalog (section 7b). Platform-wide: the only table without `tenant_id`."""

    __tablename__ = "ai_models"
    __table_args__ = (
        CheckConstraint(
            "cardinality(jobs) > 0 AND "
            "jobs <@ ARRAY['ingest', 'query', 'embed', 'summary']::text[]",
            name="jobs",
        ),
        # An embedding model is that and nothing else: it answers no question and reads no form.
        CheckConstraint("NOT ('embed' = ANY (jobs)) OR cardinality(jobs) = 1", name="embed_alone"),
        CheckConstraint("price_in >= 0 AND price_out >= 0", name="prices"),
        # Migration 0022. Empty (one price), or a threshold no smaller than any real one.
        CheckConstraint(
            "long_prompt_tokens IS NULL OR long_prompt_tokens >= 10000",
            name="long_prompt_tokens",
        ),
        # The embedding model is sent no tool, and has one price.
        CheckConstraint(
            "NOT ('embed' = ANY (jobs)) OR (strict_tools IS FALSE AND long_prompt_tokens IS NULL)",
            name="embed_no_tool_settings",
        ),
        # Migration 0028.
        one_of("status", MODEL_STATUSES),
        # The long-prompt prices: both or neither, and only for a model with a threshold.
        CheckConstraint(
            "(long_price_in IS NULL) = (long_price_out IS NULL) AND (long_price_in IS NULL OR "
            "(long_prompt_tokens IS NOT NULL AND long_price_in >= 0 AND long_price_out >= 0))",
            name="long_prices",
        ),
        UniqueConstraint("selectable_id", name="uq_ai_models_selectable_id"),
    )

    id: Mapped[uuid_pk]
    name: Mapped[str]
    # Bedrock inference profile ID. Comes from stack config through scripts/seed.py. For the
    # embedding model, which has no inference profile, its model ID (BUILD_SPEC.md section 2).
    profile_id: Mapped[str] = mapped_column(unique=True)
    jobs: Mapped[list[str]] = mapped_column(ARRAY(Text))
    # Price per million tokens, in US dollars.
    price_in: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    price_out: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    status: Mapped[str]
    # Whether a request to the model marks its one tool `strict` (migration 0022; stack
    # config `strictTools`). No default: a model is loaded with the value its config gives.
    strict_tools: Mapped[bool]
    # The number of prompt tokens above which AWS charges the model's higher price, for a
    # model that has one (stack config `longPromptTokens`). The worker holds a request to
    # such a model under it. Empty: one price.
    long_prompt_tokens: Mapped[int | None]
    # What AWS charges, per million tokens, for a call whose prompt is above that
    # threshold (migration 0028; stack config `longPromptPriceIn`, `longPromptPriceOut`).
    long_price_in: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    long_price_out: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # The model's own ID while it is active, empty otherwise (migration 0028). A tenant's
    # two selections reference it, so a selection names an active model and a selected
    # model cannot be retired: the database refuses both, for every role.
    selectable_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), Computed("CASE WHEN status = 'active' THEN id END", persisted=True)
    )


# --- Tenants and users -----------------------------------------------------------------


class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (
        one_of("kind", TENANT_KINDS),
        one_of("status", TENANT_STATUSES),
        CheckConstraint("max_pages >= 1 AND max_pages <= max_pages_ceiling", name="max_pages"),
        CheckConstraint("max_pages_ceiling >= 1", name="max_pages_ceiling"),
        # Migration 0028: each selection names an active model (`ai_models.selectable_id`).
        ForeignKeyConstraint(
            ["extraction_model"],
            [f"{SCHEMA}.ai_models.selectable_id"],
            name="fk_tenants_extraction_model_selectable",
        ),
        ForeignKeyConstraint(
            ["answer_model"],
            [f"{SCHEMA}.ai_models.selectable_id"],
            name="fk_tenants_answer_model_selectable",
        ),
        # Migration 0036: the third selection, under the same rule.
        ForeignKeyConstraint(
            ["summary_model"],
            [f"{SCHEMA}.ai_models.selectable_id"],
            name="fk_tenants_summary_model_selectable",
        ),
        CheckConstraint(
            f"summary_retention_days BETWEEN 1 AND {SUMMARY_RETENTION_MOST}",
            name="summary_retention_days",
        ),
        CheckConstraint(
            f"commentary_retention_days BETWEEN 1 AND {SUMMARY_RETENTION_MOST}",
            name="commentary_retention_days",
        ),
        # Migration 0037: the limits of the file-retention rule, for every role.
        CheckConstraint(
            f"package_file_retention_days BETWEEN 0 AND {PACKAGE_FILE_DAYS_MOST}",
            name="package_file_retention_days",
        ),
    )

    # Here `id` is the tenant ID.
    id: Mapped[uuid_pk]
    name: Mapped[str]
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="provisioning")
    extraction_model: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    answer_model: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    identity_scoring_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[tstz_now]
    # The largest number of pages a document may have (a tenant admin's choice), and the
    # most the tenant may choose (the master admin's, per tenant). Migration 0013.
    max_pages: Mapped[int] = mapped_column(server_default=text("100"))
    max_pages_ceiling: Mapped[int] = mapped_column(server_default=text("250"))
    # The model the tenant's Envelope summaries are asked of: its admin's selection among
    # the models a master admin enabled for the job `summary`. Empty: none yet.
    summary_model: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    # How many days the tenant keeps an Envelope summary (its admin's choice, 1 to 396).
    summary_retention_days: Mapped[int] = mapped_column(
        server_default=text(str(SUMMARY_RETENTION_MOST))
    )
    # How long the commentary of a Contract Analysis of a draft package is kept (0044).
    commentary_retention_days: Mapped[int] = mapped_column(
        server_default=text(str(SUMMARY_RETENTION_MOST))
    )
    # How many days the tenant keeps a package's uploaded files, photo IDs among them
    # (its admin's choice, 0 to 30; 0: removed once read).
    package_file_retention_days: Mapped[int] = mapped_column(
        server_default=text(str(PACKAGE_FILE_DAYS_DEFAULT))
    )


class TenantModel(Base):
    """The catalog models available to a tenant, per job."""

    __tablename__ = "tenant_models"
    __table_args__ = (
        one_of("job", TENANT_JOBS),
        UniqueConstraint("tenant_id", "model_id", "job"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    job: Mapped[str]
    # A master admin, who belongs to the platform tenant: a plain reference, not tenant-scoped.
    enabled_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.users.id"))
    enabled_at: Mapped[tstz_now]


class TenantStorage(Base):
    """Where a tenant's data lives. Readable only by the `tss` database role."""

    __tablename__ = "tenant_storage"
    __table_args__ = (one_of("mode", STORAGE_MODES), one_of("status", STORAGE_STATUSES))

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.tenants.id"), unique=True, nullable=False
    )
    mode: Mapped[str]
    bucket: Mapped[str]
    prefix: Mapped[str | None]
    kms_key_arn: Mapped[str]
    role_arn: Mapped[str]
    vector_bucket: Mapped[str]
    vector_index: Mapped[str]
    region: Mapped[str]
    version: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        one_of("role", USER_ROLES),
        one_of("status", USER_STATUSES),
        UniqueConstraint("tenant_id", "id"),
        Index("uq_users_tenant_id_email", "tenant_id", text("lower(email)"), unique=True),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    cognito_sub: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str]
    name: Mapped[str]
    role: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="invited")
    # A master admin invites a tenant's first admin, so this may cross tenants.
    invited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.users.id"))
    last_sign_in_at: Mapped[tstz | None]
    # Set when the user's MFA is reset or the user is disabled. The API refuses any token
    # from a sign-in before this time (global sign-out revokes only refresh tokens).
    sessions_revoked_at: Mapped[tstz | None]


# --- Batches and documents -------------------------------------------------------------


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (
        one_of("status", BATCH_STATUSES),
        UniqueConstraint("tenant_id", "id"),
        child_of("users", "opened_by"),
        ForeignKeyConstraint(
            ["tenant_id", "envelope_type_id"],
            [f"{SCHEMA}.envelope_types.tenant_id", f"{SCHEMA}.envelope_types.id"],
            name="fk_batches_envelope_type",
        ),
        # Section 10: one open batch per user.
        Index(
            "uq_batches_one_open_per_user",
            "tenant_id",
            "opened_by",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    name: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="open")
    opened_by: Mapped[uuid_col]
    opened_at: Mapped[tstz_now]
    closed_at: Mapped[tstz | None]
    # An envelope type chosen for the batch at upload (owner, 2026-12-22; migration 0032):
    # its documents take it when they are registered. Empty unless one was chosen.
    envelope_type_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        one_of("status", DOCUMENT_STATUSES),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256"),
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint("companion_attempt >= 1", name="companion_attempt"),
        CheckConstraint("content_attempt >= 1", name="content_attempt"),
        UniqueConstraint("tenant_id", "id"),
        child_of("batches", "batch_id"),
        child_of("users", "uploaded_by"),
        child_of("documents", "duplicate_of"),
        Index("ix_documents_tenant_id_received_at", "tenant_id", text("received_at DESC")),
        Index("ix_documents_tenant_id_batch_id", "tenant_id", "batch_id"),
        Index("ix_documents_tenant_id_sha256", "tenant_id", "sha256"),
        # The master view's history across tenants, newest first.
        Index("ix_documents_received_at", text("received_at DESC")),
        # One original per hash within a tenant. Duplicates point at it (duplicate_of), and a
        # failed original no longer counts. Backs up the fingerprint step's advisory lock.
        Index(
            "uq_documents_tenant_id_sha256_original",
            "tenant_id",
            "sha256",
            unique=True,
            postgresql_where=text(
                "sha256 IS NOT NULL AND duplicate_of IS NULL AND status <> 'failed'"
            ),
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    batch_id: Mapped[uuid_col]
    uploaded_by: Mapped[uuid_col]
    file_name: Mapped[str]
    sha256: Mapped[str | None]
    s3_key: Mapped[str | None]
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    page_count: Mapped[int | None]
    has_companion: Mapped[bool] = mapped_column(server_default=text("false"))
    application_ref: Mapped[str | None]
    loan_number: Mapped[str | None]
    cosigner_name: Mapped[str | None]
    package_created_on: Mapped[dt.date | None]
    package_completed_on: Mapped[dt.date | None]
    status: Mapped[str] = mapped_column(server_default="uploaded")
    error_code: Mapped[str | None]
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    received_at: Mapped[tstz_now]
    completed_at: Mapped[tstz | None]
    pipeline_version: Mapped[str | None]
    # When the document became eligible and was sent to the ingest queue (build step 6). The
    # sweeper queues it again if no execution started within a while.
    queued_at: Mapped[tstz | None]
    # Which run of the pipeline is current (build step 6, second half). A worker's grant
    # names an attempt, and is good only while that attempt is the document's current one.
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    # Old results are kept, not deleted (owner decision 2, second half): derived rows carry
    # an attempt, and these point at the current one. Each moves in the transaction that
    # writes the new rows, so a reader sees the previous results until then.
    # Companion data: `signers` (source companion), `companion_loan_terms`, `document_labels`.
    companion_attempt: Mapped[int | None]
    # Text and extraction results. NULL until the stages that write them.
    content_attempt: Mapped[int | None]
    # The S3 version of `derived/text/{doc}.json` that `content_attempt` stands for. Readers
    # use this version, never the latest: every version is kept (migration 0012).
    text_version_id: Mapped[str | None]
    # The same for `derived/fields/{doc}.json` (migration 0014).
    fields_version_id: Mapped[str | None]
    # The upload (`batch_files.id`) the current companion data came from.
    companion_file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class WorkerGrant(Base):
    """One run of the worker task for one document's attempt (build step 6, second half).

    The pipeline's `claim` step creates the row just before it starts the task, with a random
    token of which only the SHA-256 is kept here. The task gets the token from Step Functions
    and presents it, with the document ID and attempt, to the Tenant Storage Service
    (`/resolve-worker`) and to the database (`pipeline.bind_worker`). Both take the tenant
    from this row, never from the worker, and only while the grant is live: not ended, not
    expired, and for the document's current attempt. A live grant is also the tenant's slot
    in the cap on concurrent workers.
    """

    __tablename__ = "worker_grants"
    __table_args__ = (
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="token_hash"),
        CheckConstraint("attempt >= 1", name="attempt"),
        UniqueConstraint("token_hash"),
        child_of("documents", "document_id"),
        Index("ix_worker_grants_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    attempt: Mapped[int]
    token_hash: Mapped[str]
    created_at: Mapped[tstz_now]
    expires_at: Mapped[tstz]
    ended_at: Mapped[tstz | None]


class BatchFile(Base):
    """One upload in a batch (build step 6): a PDF or a companion file.

    `id` is the upload's opaque file ID, the last part of its inbox key; a PDF's document has
    the same ID. `file_name` is kept here only, never in an S3 key. `size_bytes` and `sha256`
    are what the browser registered; the presigned link signs both, and the scan step checks
    the stored object against them. `version_id` is the object version that scanned clean:
    every later read, hash and copy uses it.
    """

    __tablename__ = "batch_files"
    __table_args__ = (
        one_of("kind", BATCH_FILE_KINDS),
        one_of("status", BATCH_FILE_STATUSES),
        one_of("purpose", BATCH_FILE_PURPOSES),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256"),
        CheckConstraint("size_bytes > 0", name="size_bytes"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("s3_key"),
        child_of("batches", "batch_id"),
        child_of("documents", "document_id"),
        child_of("users", "registered_by"),
        Index("ix_batch_files_tenant_id_batch_id", "tenant_id", "batch_id"),
        # Pairing is by base name, so a batch holds one live upload per kind and base name.
        # A replacement companion is registered against its document and may share a name.
        Index(
            "uq_batch_files_live_name",
            "tenant_id",
            "batch_id",
            "kind",
            "base_name",
            unique=True,
            postgresql_where=text("status <> 'removed' AND purpose = 'upload'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    batch_id: Mapped[uuid_col]
    kind: Mapped[str]
    file_name: Mapped[str]
    # The name without its extension, lower-cased: how a companion finds its PDF.
    base_name: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str]
    s3_key: Mapped[str]
    content_type: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="registered")
    error_code: Mapped[str | None]
    # For an invalid companion: [{code, key}], naming keys only, never values.
    error_detail: Mapped[json_doc | None]
    # GuardDuty's scanResultStatus, as received.
    scan_result: Mapped[str | None]
    version_id: Mapped[str | None]
    scanned_at: Mapped[tstz | None]
    # The PDF's document. For a companion file, set when the batch closes and pairs it.
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    registered_by: Mapped[uuid_col]
    registered_at: Mapped[tstz_now]
    purpose: Mapped[str] = mapped_column(server_default="upload")
    # For a replacement companion: when its values became the document's current ones.
    applied_at: Mapped[tstz | None]
    # For an infected file: when its security notice was published.
    notice_sent_at: Mapped[tstz | None]


class DocumentEvent(Base):
    __tablename__ = "document_events"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        # Only a text step's result has a text version (migration 0015).
        CheckConstraint(
            "text_version_id IS NULL OR "
            "(step = 'text' AND status = 'continue' AND text_version_id <> '')",
            name="text_version_id",
        ),
        child_of("documents", "document_id"),
        Index("ix_document_events_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    step: Mapped[str]
    status: Mapped[str]
    at: Mapped[tstz_now]
    detail: Mapped[json_doc | None]
    # The document's attempt when the event was written (build step 6, second half).
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    # For a text step's result: the S3 version of the text object the attempt wrote or
    # reused (migration 0015). `pipeline.worker_text_version()` reads it, so that the lookup
    # role never reads `detail`.
    text_version_id: Mapped[str | None]


class DocumentPart(Base):
    __tablename__ = "document_parts"
    __table_args__ = (
        one_of("method", PART_METHODS),
        CheckConstraint("start_page >= 1 AND end_page >= start_page", name="pages"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint(
            "split_evidence IS NULL OR jsonb_typeof(split_evidence) = 'array'",
            name="split_evidence",
        ),
        UniqueConstraint("tenant_id", "id"),
        # What a field's foreign key points at: a part of its own document and attempt.
        UniqueConstraint("tenant_id", "document_id", "attempt", "id"),
        child_of("documents", "document_id"),
        Index("ix_document_parts_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    start_page: Mapped[int]
    end_page: Mapped[int]
    form_type: Mapped[str]
    method: Mapped[str]
    confidence: Mapped[float | None]
    # Which attempt found the part (documents.content_attempt points at the current one).
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    # How each page of the part came to be in it (migration 0023): a list with an entry a
    # page, of numbers and fixed codes (`assay_schemas.evidence.PageSplitEvidence`). No text
    # of a page. NULL: written before the column.
    split_evidence: Mapped[json_doc | None]


class DocumentLabel(Base):
    """Custom companion-file keys (section 8). Values keep their JSON type."""

    __tablename__ = "document_labels"
    __table_args__ = (
        one_of("source", LABEL_SOURCES),
        CheckConstraint("attempt >= 1", name="attempt"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "document_id", "attempt", "key"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    key: Mapped[str]
    value: Mapped[json_doc]
    source: Mapped[str] = mapped_column(server_default="companion")
    # Which version of the document's companion data (documents.companion_attempt).
    attempt: Mapped[int] = mapped_column(server_default=text("1"))


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (
        one_of("text_source", TEXT_SOURCES),
        CheckConstraint("page_no >= 1", name="page_no"),
        CheckConstraint("attempt >= 1", name="attempt"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "document_id", "attempt", "page_no"),
        Index("ix_pages_search_tsv", "search_tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    # Which attempt read the page (documents.content_attempt points at the current one).
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    page_no: Mapped[int]
    text_source: Mapped[str]
    quality_score: Mapped[float | None]
    ocr_confidence: Mapped[float | None]
    char_count: Mapped[int | None]
    search_tsv: Mapped[Any | None] = mapped_column(TSVECTOR)


class VectorRemoval(Base):
    """An attempt of a document whose vectors were removed from the tenant's index, after a
    later attempt became the document's content (owner, 2026-12-21; migration 0031).

    Numbers and IDs only. Insert-only: the sweeper adds a row once S3 Vectors has accepted
    the removal, and nothing changes or deletes one. The attempt's `chunks` rows stay.
    """

    __tablename__ = "vector_removals"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint("vectors >= 1", name="vectors"),
        child_of("documents", "document_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    attempt: Mapped[int] = mapped_column(primary_key=True)
    # How many vectors were removed: the attempt's `chunks` rows.
    vectors: Mapped[int]
    removed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )


class Chunk(Base):
    """One chunk of a page's text, as one attempt embedded it (stage 4; migration 0016).

    **Numbers and a digest: no text.** A chunk's text is in the tenant's vector index, beside
    its vector, under the tenant's key, and nowhere in the database. This row says which
    chunk it is, where on its page it lies, and the SHA-256 of its text.

    It is written by the worker task, whose session is bound to one document and one attempt,
    and by nothing else. The vector index cannot say who wrote a vector (a worker's vector
    access is tenant-wide: S3 Vectors has no narrower permission), so this row is what can: a
    search hit counts only if a row exists for its key, its document is `ready`, its attempt
    is the document's content attempt, and its text hashes to `text_sha256` (owner,
    2026-11-30; BUILD_SPEC.md section 14).
    """

    __tablename__ = "chunks"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint("chunk_no >= 0", name="chunk_no"),
        CheckConstraint("page_no >= 1", name="page_no"),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="chars"),
        CheckConstraint(
            "(word_start IS NULL AND word_end IS NULL) OR "
            "(word_start IS NOT NULL AND word_end IS NOT NULL "
            "AND word_start >= 0 AND word_end >= word_start)",
            name="words",
        ),
        CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name="text_sha256"),
        CheckConstraint("chunking >= 1", name="chunking"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "document_id", "attempt", "chunk_no"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    # Which attempt embedded it (documents.content_attempt points at the current one).
    attempt: Mapped[int]
    # Its number within the attempt, from 0: the last part of its vector's key.
    chunk_no: Mapped[int]
    page_no: Mapped[int]
    # Where it lies in its page's source text: characters, and the page's words by position.
    char_start: Mapped[int]
    char_end: Mapped[int]
    word_start: Mapped[int | None]
    word_end: Mapped[int | None]
    # SHA-256 of the chunk's text, as stored beside its vector.
    text_sha256: Mapped[str]
    # Which chunking made it (stack config `chunkingVersion`), so a later change of the sizes
    # can be told from an earlier one.
    chunking: Mapped[int]


class SignatureStamp(Base):
    """One stamp found on one page, for one attempt (migration 0019; owner, 2026-12-01).

    A signature stamp is a name and a time in the page's text, as an e-signing service prints
    them; an envelope stamp is the envelope ID in a page's heading. Both are read by rule, in
    code, and each is a slice of its page's source text.

    **What the page shows, never a signer.** A stamp's time is the page's own wording, and an
    instant only when its zone is known; it is never copied into `signers` or
    `signing_events`. `comparison` is what the step found when it held the stamp to the
    document's audit trail, and `signer_id` the trail's signer it was matched to.

    Written by the worker task, bound to one document and one attempt, and by nothing else.
    """

    __tablename__ = "signature_stamps"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint("page_no >= 1", name="page_no"),
        one_of("kind", STAMP_KINDS),
        CheckConstraint("platform IS NULL OR platform IN ('acrobat_sign')", name="platform"),
        CheckConstraint(
            "comparison IS NULL OR comparison IN "
            "('agrees', 'who', 'when', 'not_comparable', 'envelope')",
            name="comparison",
        ),
        CheckConstraint(
            "text_layer_match IS NULL OR text_layer_match IN ('same', 'absent')",
            name="text_layer_match",
        ),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="chars"),
        CheckConstraint(
            "(word_start IS NULL AND word_end IS NULL) OR "
            "(word_start IS NOT NULL AND word_end IS NOT NULL "
            "AND word_start >= 0 AND word_end >= word_start)",
            name="words",
        ),
        # What each kind holds, and what it may not.
        CheckConstraint(
            "(kind = 'signature' AND platform IS NOT NULL "
            "AND name IS NOT NULL AND char_length(name) BETWEEN 1 AND 80 "
            "AND time_written IS NOT NULL AND char_length(time_written) BETWEEN 1 AND 64 "
            "AND envelope_id IS NULL "
            "AND (comparison IS NULL OR comparison IN "
            "('agrees', 'who', 'when', 'not_comparable'))) "
            "OR (kind = 'envelope_id' AND platform IS NULL AND name IS NULL "
            "AND time_written IS NULL AND stamp_time IS NULL AND signer_id IS NULL "
            "AND envelope_id IS NOT NULL AND envelope_id ~ '^[0-9A-Za-z][0-9A-Za-z-]{7,99}$' "
            "AND (comparison IS NULL OR comparison IN ('agrees', 'envelope')))",
            name="shape",
        ),
        CheckConstraint(
            "signer_id IS NULL OR (comparison IS NOT NULL "
            "AND comparison IN ('agrees', 'when', 'not_comparable'))",
            name="matched",
        ),
        child_of("documents", "document_id"),
        same_attempt("signers", "signer_id", "fk_signature_stamps_signer_of_same_attempt"),
        Index("ix_signature_stamps_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    # Which attempt read it (documents.content_attempt points at the current one).
    attempt: Mapped[int]
    page_no: Mapped[int]
    kind: Mapped[str]
    platform: Mapped[str | None]
    # A signature stamp: the name and the time as the page writes them.
    name: Mapped[str | None]
    time_written: Mapped[str | None]
    # The stamp's time as an instant, only when its zone is one the owner's table names. The
    # page's own claim: never when a person is known to have signed.
    stamp_time: Mapped[tstz | None]
    # An envelope stamp: the identifier as the page writes it.
    envelope_id: Mapped[str | None]
    # Where it lies in its page's source text: characters, and the page's words by position.
    char_start: Mapped[int]
    char_end: Mapped[int]
    word_start: Mapped[int | None]
    word_end: Mapped[int | None]
    # For a page read by OCR that kept its text layer: whether the stamp is in that too.
    text_layer_match: Mapped[str | None]
    # The audit trail's signer it was matched to, and what the comparison found.
    signer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    comparison: Mapped[str | None]


class SignatureCheck(Base):
    __tablename__ = "signature_check"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        one_of("result", SIGNATURE_RESULTS),
        # `intact` says the same thing as `result` for the two results of the stronger
        # check, and is empty for every other (migration 0020: the two older-method
        # results among them).
        CheckConstraint(
            "(result = 'not_modified' AND intact IS TRUE) OR "
            "(result = 'modified' AND intact IS FALSE) OR "
            "(result IN ('none', 'unchecked', 'older_method', 'unchanged_sha1') "
            "AND intact IS NULL)",
            name="result_shape",
        ),
        CheckConstraint("signatures >= 0", name="signatures"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "document_id", "attempt"),
        Index("ix_signature_check_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    intact: Mapped[bool | None]
    envelope_id: Mapped[str | None]
    checked_at: Mapped[tstz_now]
    # One row per attempt (migration 0014). `result` is whether the PDF changed after it was
    # signed, never who signed it: no signature, not modified, modified, or not checkable.
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    result: Mapped[str]
    signatures: Mapped[int] = mapped_column(server_default=text("0"))


class Signer(Base):
    __tablename__ = "signers"
    __table_args__ = (
        one_of("source", SIGNER_SOURCES),
        CheckConstraint("attempt >= 1", name="attempt"),
        UniqueConstraint("tenant_id", "id"),
        # What a signing event's foreign key points at: a signer of its own document and
        # attempt.
        UniqueConstraint("tenant_id", "document_id", "attempt", "id"),
        child_of("documents", "document_id"),
        Index("ix_signers_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    name: Mapped[str | None]
    email: Mapped[str | None]
    phone: Mapped[str | None]
    location: Mapped[str | None]
    signed_at: Mapped[tstz | None]
    source: Mapped[str]
    # For source `companion`: the version of the companion data (documents.companion_attempt).
    # For source `audit_trail`: the attempt that read it (documents.content_attempt).
    attempt: Mapped[int] = mapped_column(server_default=text("1"))


class CompanionLoanTerms(Base):
    __tablename__ = "companion_loan_terms"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "document_id", "attempt"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    term_months: Mapped[int | None]
    maturity_date: Mapped[dt.date | None]
    # Annual percent, for example 6.125.
    rate: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))


class SigningEvent(Base):
    __tablename__ = "signing_events"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        child_of("documents", "document_id"),
        child_of("signers", "signer_id"),
        same_attempt("signers", "signer_id", "fk_signing_events_signer_of_same_attempt"),
        Index("ix_signing_events_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    signer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    event: Mapped[str]
    occurred_at: Mapped[tstz | None]
    ip_address: Mapped[str | None] = mapped_column(INET)
    auth_method: Mapped[str | None]
    attempt: Mapped[int] = mapped_column(server_default=text("1"))


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint(
            "text_layer_match IS NULL OR text_layer_match IN ('same', 'absent')",
            name="text_layer_match",
        ),
        CheckConstraint(
            "grounded_by IS NULL OR "
            "(grounded IS TRUE AND grounded_by IN ('quote', 'page', 'position'))",
            name="grounded_by",
        ),
        CheckConstraint(
            "label_check IS NULL OR (grounded IS TRUE AND label_check IN ("
            "'label_matches', 'another_label', 'no_label_near', 'in_running_text', "
            "'positions_not_known', 'own_label_not_printed', 'role_term_differs'))",
            name="label_check",
        ),
        CheckConstraint(
            "not_grounded_why IS NULL OR (grounded IS FALSE AND not_grounded_why IN "
            "('quote_not_on_page', 'value_not_in_quote', 'quote_and_value'))",
            name="not_grounded_why",
        ),
        CheckConstraint(
            "page_cited IS NULL OR (page_cited >= 1 AND page_no IS NOT NULL "
            "AND page_cited <> page_no)",
            name="page_cited",
        ),
        CheckConstraint(
            "quote_by_words IS FALSE OR not_grounded_why IS NULL "
            "OR not_grounded_why = 'value_not_in_quote'",
            name="quote_by_words",
        ),
        CheckConstraint(
            "not_grounded_evidence IS NULL OR "
            "(grounded IS FALSE AND jsonb_typeof(not_grounded_evidence) = 'object')",
            name="not_grounded_evidence",
        ),
        CheckConstraint(typed.KIND_CHECK, name="kind"),
        child_of("document_parts", "part_id"),
        child_of("documents", "document_id"),
        same_attempt("document_parts", "part_id", "fk_extracted_fields_part_of_same_attempt"),
        Index("ix_extracted_fields_tenant_id_part_id", "tenant_id", "part_id"),
        Index("ix_extracted_fields_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    part_id: Mapped[uuid_col]
    field: Mapped[str]
    value: Mapped[json_doc | None]
    page_no: Mapped[int | None]
    confidence: Mapped[float | None]
    schema_version: Mapped[str]
    model_version: Mapped[str | None]
    # The field's document and the attempt that extracted it (migration 0014): its part is a
    # part of the same document and attempt.
    document_id: Mapped[uuid_col]
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    # Whether the value's quote was found on its page and confirms it. NULL: not checked.
    grounded: Mapped[bool | None]
    # For a value on a page read by OCR that kept its text layer: whether the quote is in
    # that text layer too. Shown, and never a reason for review.
    text_layer_match: Mapped[str | None]
    # The row holds the value's last four characters only; the whole value is in the tenant's
    # fields object.
    masked: Mapped[bool] = mapped_column(server_default=text("false"))
    # How a grounded value was found (migration 0017): `quote` when the two grounding rules
    # held, `page` when the looser check found the value on the page itself. NULL: not
    # grounded, or written before the column existed.
    grounded_by: Mapped[str | None]
    # `position` too (migration 0024): found under its label in a header table, by the
    # words' boxes.
    # Whether the label a grounded value is stored under is beside, directly above or
    # directly below it (migration 0024), as a fixed code. NULL: not judged, or written
    # before the column.
    label_check: Mapped[str | None]
    # A long form was read in several windows and they gave different values for this field;
    # the row holds the winning window's (migration 0018).
    parts_disagreed: Mapped[bool] = mapped_column(server_default=text("false"))
    # Why a value is not grounded (migration 0020): which of the two grounding rules
    # refused it, as a code. NULL: grounded, no rule applied, or written before the column.
    not_grounded_why: Mapped[str | None]
    # The value's quote is on its page by its words and not character for character
    # (migration 0021). False for every row written before the column.
    quote_by_words: Mapped[bool] = mapped_column(server_default=text("false"))
    # The page the model cited, where code set another: the quote was not on the cited
    # page and is on `page_no`, a page of the same form (migration 0021). NULL: the
    # row's page is the one cited, or written before the column.
    page_cited: Mapped[int | None]
    # For a value that is not grounded: how its quote and its page differ (migration 0023),
    # in numbers and fixed codes (`assay_schemas.evidence.FieldEvidence`). No quote and no
    # value. NULL: grounded, or written before the column.
    not_grounded_evidence: Mapped[json_doc | None]
    # What kind of value the row holds (migration 0031): one of the six kinds, written by
    # the worker with the row. NULL: a field no list names.
    kind: Mapped[str | None]
    # The value as a number or a date, made by PostgreSQL from the stored text, which stays
    # the contract (owner, 2026-12-21; `assay_db.typed`). NULL: a value that cannot be read
    # as its kind, a masked value, or another kind. Nothing writes either.
    value_number: Mapped[Decimal | None] = mapped_column(
        Numeric(), Computed(typed.VALUE_NUMBER, persisted=True)
    )
    value_date: Mapped[dt.date | None] = mapped_column(
        Date(), Computed(typed.VALUE_DATE, persisted=True)
    )


# --- AI questions ----------------------------------------------------------------------


class ChatConversation(Base):
    __tablename__ = "chat_conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        child_of("users", "user_id"),
        Index("ix_chat_conversations_tenant_id_user_id", "tenant_id", "user_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    user_id: Mapped[uuid_col]
    title: Mapped[str | None]
    created_at: Mapped[tstz_now]


# What answered a question, and why code would not run a plan (migration 0034). The same
# lists as `assay_schemas.listaudit` (a test holds them alike).
ANSWERED_BY = ("passages", "list")
PLAN_REFUSALS = (
    "nothing_asked",
    "too_many_conditions",
    "no_field",
    "unknown_field",
    "kinds_differ",
    "unknown_comparison",
    "comparison_not_for_kind",
    "value_not_read",
    "sort_incomplete",
    "first_without_sort",
)
MAX_LISTED_DOCS = 50


class ChatAudit(Base):
    __tablename__ = "chat_audit"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        child_of("chat_conversations", "conversation_id"),
        child_of("users", "user_id"),
        Index("ix_chat_audit_tenant_id_conversation_id", "tenant_id", "conversation_id"),
        CheckConstraint(
            "(db_wait_ms IS NULL OR db_wait_ms >= 0) AND (search_ms IS NULL OR search_ms >= 0) "
            "AND (total_ms IS NULL OR total_ms >= 0)",
            name="timings",
        ),
        # What answered the question, and a list answer's own record (migration 0034).
        one_of("answered_by", ANSWERED_BY),
        CheckConstraint(
            "(answered_by IS NOT DISTINCT FROM 'list') = (list_plan IS NOT NULL) "
            "AND (list_plan IS NULL) = (list_counts IS NULL) "
            "AND (list_plan IS NULL) = (listed_doc_ids IS NULL) "
            "AND (list_plan IS NULL OR jsonb_typeof(list_plan) = 'object') "
            "AND (list_counts IS NULL OR jsonb_typeof(list_counts) = 'object') "
            f"AND (listed_doc_ids IS NULL OR cardinality(listed_doc_ids) <= {MAX_LISTED_DOCS})",
            name="list_answer",
        ),
        CheckConstraint(
            "plan_refused IS NULL OR (plan_refused IN ("
            + ", ".join(f"'{code}'" for code in PLAN_REFUSALS)
            + ") AND answered_by IS NOT DISTINCT FROM 'passages')",
            name="plan_refused",
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    conversation_id: Mapped[uuid_col]
    user_id: Mapped[uuid_col]
    asked_at: Mapped[tstz_now]
    retrieved_doc_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), server_default=text("'{}'")
    )
    log_s3_key: Mapped[str | None]
    model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    # How long the question took, in whole milliseconds (migration 0030): the wait for the
    # database at the caller check, the embedding call with the vector query, and all of it.
    # Numbers only. Empty for a question asked before the migration.
    db_wait_ms: Mapped[int | None]
    search_ms: Mapped[int | None]
    total_ms: Mapped[int | None]
    # A list answer's audit record (migration 0034; `assay_schemas.listaudit`): what answered
    # the question; for a list the plan as codes (no value), its counts and the IDs of the
    # documents it listed, 50 at most; and a refused plan's fixed code. Empty for a question
    # asked before the migration.
    answered_by: Mapped[str | None]
    list_plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    list_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    listed_doc_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)))
    plan_refused: Mapped[str | None]


class AiUsage(Base):
    """One row per call to an AI service. Cost is frozen at call time.

    A Bedrock call names its catalog model and counts tokens. A Textract call (migration
    0012) has neither: it says which operation it was, the service's own model version, and
    what it was billed by (`units` of `unit` at `unit_price`).
    """

    __tablename__ = "ai_usage"
    __table_args__ = (
        one_of("job", USAGE_JOBS),
        one_of("service", AI_SERVICES),
        CheckConstraint("input_tokens >= 0 AND output_tokens >= 0", name="tokens"),
        # A Contract Analysis call names its analysis and nothing else (migration 0033).
        CheckConstraint(
            "(job = 'analysis') = (analysis_id IS NOT NULL) AND (analysis_id IS NULL OR "
            "(document_id IS NULL AND chat_audit_id IS NULL))",
            name="analysis",
        ),
        # An Envelope summary's call names its summary and nothing else (migration 0036).
        CheckConstraint(
            "(job = 'summary') = (summary_id IS NOT NULL) AND (summary_id IS NULL OR "
            "(document_id IS NULL AND chat_audit_id IS NULL AND analysis_id IS NULL))",
            name="summary",
        ),
        CheckConstraint(
            "(service = 'bedrock' AND model_id IS NOT NULL) OR "
            "(service = 'textract' AND model_id IS NULL AND operation IS NOT NULL "
            "AND units IS NOT NULL AND units >= 1 AND unit IS NOT NULL AND unit = 'page' "
            "AND unit_price IS NOT NULL AND unit_price >= 0)",
            name="service_shape",
        ),
        CheckConstraint(
            "(attempt IS NULL OR attempt >= 1) AND (page_no IS NULL OR page_no >= 1)",
            name="usage_for",
        ),
        CheckConstraint("step IS NULL OR step ~ '^[a-z_]{1,32}$'", name="step"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration"),
        # A call made while reading a draft package names its package and nothing else
        # (migration 0039), and is the ingest job's.
        CheckConstraint(
            "package_id IS NULL OR (job = 'ingest' AND document_id IS NULL AND attempt IS NULL "
            "AND chat_audit_id IS NULL AND analysis_id IS NULL AND summary_id IS NULL)",
            name="package",
        ),
        child_of("documents", "document_id"),
        child_of("chat_audit", "chat_audit_id"),
        Index("ix_ai_usage_tenant_id_document_id", "tenant_id", "document_id"),
        Index("ix_ai_usage_tenant_id_at", "tenant_id", "at"),
        Index("ix_ai_usage_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    job: Mapped[str]
    model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    chat_audit_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    request_id: Mapped[str | None]
    service: Mapped[str] = mapped_column(server_default="bedrock")
    operation: Mapped[str | None]
    model_version: Mapped[str | None]
    # The document's attempt and page the call was for, when it was for one.
    attempt: Mapped[int | None]
    page_no: Mapped[int | None]
    units: Mapped[int | None]
    unit: Mapped[str | None]
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # When the call was made (migration 0013). A row written before that migration has the
    # best time its document's events give, and says so.
    at: Mapped[tstz_now]
    at_estimated: Mapped[bool] = mapped_column(server_default=text("false"))
    # Which pipeline step made the call (migration 0014).
    step: Mapped[str | None]
    # How long the row's call or calls took, in whole milliseconds, as the caller measured
    # it (migration 0030). The API records it for a question's calls; the worker does not
    # yet (it has no grant on the column).
    duration_ms: Mapped[int | None]
    # The Contract Analysis the call was made for (migration 0033). **No foreign key**, as
    # the analysis API spec has it for a case (8b.10): a usage row is a cost record and
    # stays whatever becomes of the analysis.
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # The Envelope summary the call was made for (migration 0036). No foreign key, as above.
    summary_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # The draft package the call was made for (migration 0039). **No foreign key**, for the
    # same reason: the cost record stays whatever becomes of the package.
    package_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# --- Contract Analysis (owner, 2026-12-25; migration 0033) ------------------------------------


class TenantAnalysisModel(Base):
    """A model a tenant allows for Contract Analysis, and which of them is its default.

    A tenant admin sets them. While `allowed`, the row references the model's
    `selectable_id` (`ai_models`, migration 0028): so an allowed model is an active one,
    and a model any tenant allows cannot be retired, as for the two selections. A model a
    tenant no longer allows keeps its row with `allowed` false and no such reference:
    nothing is deleted. A tenant with no allowed row has made no choice yet.
    """

    __tablename__ = "tenant_analysis_models"
    __table_args__ = (
        CheckConstraint(
            "(allowed AND selectable_id IS NOT NULL AND selectable_id = model_id) OR "
            "(NOT allowed AND selectable_id IS NULL AND NOT is_default)",
            name="allowed_is_selectable",
        ),
        ForeignKeyConstraint(
            ["selectable_id"],
            [f"{SCHEMA}.ai_models.selectable_id"],
            name="fk_tenant_analysis_models_selectable",
        ),
        Index(
            "uq_tenant_analysis_models_default",
            "tenant_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), primary_key=True
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.ai_models.id"), primary_key=True
    )
    selectable_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    allowed: Mapped[bool] = mapped_column(server_default=text("true"))
    is_default: Mapped[bool] = mapped_column(server_default=text("false"))
    updated_at: Mapped[tstz_now]


class Analysis(Base):
    """One Contract Analysis: who asked, when, with which model, over how many documents,
    and how it ended. **Counts, IDs and codes only**: the commentary's words and every value
    are in the tenant's bucket (`result_key`), and nowhere in the database.

    `package_id`: the draft package it read, in place of stored documents (0042). Its
    record is then in the cases bucket.
    """

    __tablename__ = "analyses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        child_of("users", "requested_by"),
        one_of("status", ANALYSIS_STATUSES),
        CheckConstraint("documents BETWEEN 1 AND 12 AND pages >= 0", name="size"),
        CheckConstraint(
            "findings >= 0 AND findings_code >= 0 AND findings_model >= 0 "
            "AND findings = findings_code + findings_model AND checks_run >= 0 "
            "AND check_version >= 1 AND (duration_ms IS NULL OR duration_ms >= 0)",
            name="counts",
        ),
        CheckConstraint("jsonb_typeof(dropped) = 'object'", name="dropped"),
        CheckConstraint(
            "(status = 'complete' AND result_key IS NOT NULL AND error_code IS NULL) OR "
            "(status = 'failed' AND error_code IS NOT NULL AND error_code ~ '^[a-z_]{1,40}$')",
            name="outcome",
        ),
        # A draft package's commentary has its one place in the cases bucket, and a stored
        # document's is never there (0042).
        CheckConstraint(
            "result_key IS NULL OR CASE WHEN package_id IS NULL "
            "THEN result_key NOT LIKE 'commentary/%' "
            "ELSE result_key = 'commentary/' || package_id::text || '/' || id::text || '.json' END",
            name="package",
        ),
        child_of("packages", "package_id"),
        Index("ix_analyses_tenant_id_requested_at", "tenant_id", "requested_at"),
        Index("ix_analyses_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    requested_by: Mapped[uuid_col]
    requested_at: Mapped[tstz_now]
    status: Mapped[str]
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    documents: Mapped[int]
    pages: Mapped[int]
    findings: Mapped[int] = mapped_column(server_default=text("0"))
    findings_code: Mapped[int] = mapped_column(server_default=text("0"))
    findings_model: Mapped[int] = mapped_column(server_default=text("0"))
    # Why findings of the model's were not shown: a fixed reason to a count.
    dropped: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    checks_run: Mapped[int] = mapped_column(server_default=text("0"))
    check_version: Mapped[int]
    # Whether the model gave a usable reply (one call of the tool).
    model_answered: Mapped[bool] = mapped_column(server_default=text("false"))
    result_key: Mapped[str | None]
    error_code: Mapped[str | None]
    duration_ms: Mapped[int | None]
    package_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AnalysisDocument(Base):
    """A document an analysis read, by its place in the analysis's own list (`seq`), at the
    attempt that was its content then. IDs and numbers only."""

    __tablename__ = "analysis_documents"
    __table_args__ = (
        CheckConstraint("seq BETWEEN 1 AND 12 AND attempt >= 1", name="place"),
        child_of("analyses", "analysis_id"),
        child_of("documents", "document_id"),
        UniqueConstraint("tenant_id", "analysis_id", "document_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), primary_key=True
    )
    analysis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[uuid_col]
    attempt: Mapped[int]


class AnalysisFinding(Base):
    """One finding of an analysis, as the database keeps it (the owner's "one findings
    record", 2026-12-25): a fixed code for the kind of finding, what it concerns, which
    check made it, evidence as codes and numbers (`assay_schemas.analysis.FindingRecord`),
    and the check's version. **No word of a document, no value, no quote, no sentence.**"""

    __tablename__ = "analysis_findings"
    __table_args__ = (
        one_of("code", ANALYSIS_FINDING_CODES),
        one_of("subject", ANALYSIS_SUBJECTS),
        one_of("kind", ("conflict", "concern")),
        one_of("source", ("code", "model")),
        CheckConstraint("seq >= 1 AND check_version >= 1", name="place"),
        CheckConstraint("jsonb_typeof(evidence) = 'object'", name="evidence"),
        child_of("analyses", "analysis_id"),
        UniqueConstraint("tenant_id", "analysis_id", "seq"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    analysis_id: Mapped[uuid_col]
    seq: Mapped[int]
    code: Mapped[str]
    subject: Mapped[str]
    kind: Mapped[str]
    source: Mapped[str]
    evidence: Mapped[json_doc]
    check_version: Mapped[int]


# --- The Envelope summary (owner, 2026-12-27; migration 0036) ---------------------------------


class EnvelopeSummary(Base):
    """One Envelope summary that was asked for: who asked, when, of which document at which
    attempt, with which model, how it ended, and the summary by numbers and fixed codes
    (`record`: `assay_schemas.summary.SummaryRecord`). **No word of a summary and no word
    of a document.** It shares nothing with Contract Analysis's tables.

    Or of one draft package's envelope, in place of a document (0043): then `result_key`
    says where its words are kept, in the tenant's cases bucket. A stored document's
    summary has no key: its words are kept nowhere."""

    __tablename__ = "envelope_summaries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        child_of("documents", "document_id"),
        child_of("users", "requested_by"),
        one_of("status", SUMMARY_STATUSES),
        CheckConstraint(
            "attempt >= 1 AND pages >= 0 AND statements_given >= 0 AND statements_shown >= 0 "
            "AND statements_shown <= statements_given AND wording_version >= 1 "
            "AND (duration_ms IS NULL OR duration_ms >= 0)",
            name="counts",
        ),
        CheckConstraint("jsonb_typeof(record) = 'object'", name="record"),
        CheckConstraint(
            "(status = 'complete' AND error_code IS NULL AND statements_shown >= 1) OR "
            "(status = 'failed' AND error_code IS NOT NULL AND error_code ~ '^[a-z_]{1,40}$' "
            "AND statements_shown = 0)",
            name="outcome",
        ),
        CheckConstraint(
            "(package_id IS NULL) = (document_id IS NOT NULL) "
            "AND (document_id IS NULL) = (attempt IS NULL)",
            name="subject",
        ),
        CheckConstraint(
            "CASE WHEN package_id IS NULL THEN result_key IS NULL "
            "WHEN result_key IS NULL THEN status = 'failed' "
            "ELSE result_key = 'summary/' || package_id::text || '/' || id::text || '.json' END",
            name="result_key",
        ),
        child_of("packages", "package_id"),
        Index("ix_envelope_summaries_tenant_id_requested_at", "tenant_id", "requested_at"),
        Index("ix_envelope_summaries_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    attempt: Mapped[int | None]
    requested_by: Mapped[uuid_col]
    requested_at: Mapped[tstz_now]
    status: Mapped[str]
    model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.ai_models.id"))
    pages: Mapped[int]
    statements_given: Mapped[int] = mapped_column(server_default=text("0"))
    statements_shown: Mapped[int] = mapped_column(server_default=text("0"))
    record: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    wording_version: Mapped[int]
    error_code: Mapped[str | None]
    duration_ms: Mapped[int | None]
    package_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    result_key: Mapped[str | None]


# --- Temporary packages (owner, 2026-12-27; migration 0037) --------------------------------


class Package(Base):
    """One draft package: files uploaded to be analysed or summarised, **never kept as
    documents**. They live in the tenant's cases bucket under `uploads/{id}/` and nowhere
    else, and are removed when the package ends or its period is over.

    `file_days` is the tenant's file period when the package was made: a later, longer
    period never keeps this package's files longer. `links_expire_at` is when its last
    upload link stops working: nothing can be written under its prefix after that, so
    **`emptied_at`, the time a listing of its prefix was seen empty, is set only after
    it**. No file name is in this table or in its files'."""

    __tablename__ = "packages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        child_of("users", "created_by"),
        one_of("status", PACKAGE_STATUSES),
        one_of("reason", PACKAGE_REASONS),
        CheckConstraint(f"file_days BETWEEN 0 AND {PACKAGE_FILE_DAYS_MOST}", name="file_days"),
        # Live: no end and no reason. Ended: both.
        CheckConstraint(
            "(status IN ('uploading', 'ready')) = (ended_at IS NULL) "
            "AND (ended_at IS NULL) = (reason IS NULL)",
            name="ended",
        ),
        # The proof is of an ended package, and never earlier than its links' end.
        CheckConstraint(
            "emptied_at IS NULL OR (ended_at IS NOT NULL AND emptied_at >= links_expire_at)",
            name="emptied",
        ),
        Index("ix_packages_tenant_id_created_at", "tenant_id", "created_at"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    created_by: Mapped[uuid_col]
    created_at: Mapped[tstz_now]
    status: Mapped[str] = mapped_column(server_default="uploading")
    reason: Mapped[str | None]
    file_days: Mapped[int]
    links_expire_at: Mapped[tstz]
    ended_at: Mapped[tstz | None]
    emptied_at: Mapped[tstz | None]


class PackageFile(Base):
    """One file of a package. `id` is the last part of its key, and the key's shape is
    held here: `uploads/{package}/{id}`. What it is (`kind`) was chosen by the person who
    added it; `media_type`, `size_bytes` and `sha256` are what the browser registered, and
    the upload link signs all three. **No file name.**

    `removed_at`: when S3 accepted the removal of its object. `seen_gone_at`: when a
    listing of its package's prefix was seen empty, after the package's links had ended."""

    __tablename__ = "package_files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("s3_key"),
        child_of("packages", "package_id"),
        one_of("kind", PACKAGE_FILE_KINDS),
        one_of("media_type", PACKAGE_MEDIA_TYPES),
        one_of("status", PACKAGE_FILE_STATUSES),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256"),
        CheckConstraint("size_bytes > 0", name="size_bytes"),
        CheckConstraint(
            "s3_key = 'uploads/' || package_id::text || '/' || id::text", name="s3_key"
        ),
        CheckConstraint("(status = 'registered') = (verdict_at IS NULL)", name="verdict"),
        CheckConstraint(
            "scan_result IS NULL OR scan_result ~ '^[A-Z_]{1,40}$'", name="scan_result"
        ),
        CheckConstraint("seen_gone_at IS NULL OR removed_at IS NOT NULL", name="seen_gone"),
        Index("ix_package_files_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    package_id: Mapped[uuid_col]
    kind: Mapped[str]
    media_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str]
    s3_key: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="registered")
    scan_result: Mapped[str | None]
    verdict_at: Mapped[tstz | None]
    removed_at: Mapped[tstz | None]
    seen_gone_at: Mapped[tstz | None]
    notice_sent_at: Mapped[tstz | None]


class PackageGrant(Base):
    """One run of the worker task that reads one ready package (migration 0038).

    In the form of `WorkerGrant`: a random token of which only the SHA-256 is kept here,
    presented by the task to the Tenant Storage Service, which takes the tenant from this
    row and answers only while the grant is live (not ended, not expired) **and the package
    is `ready`**. A live grant is one of the tenant's worker slots. `app_tenant` may end a
    grant and never extend one.
    """

    __tablename__ = "package_grants"
    __table_args__ = (
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="token_hash"),
        UniqueConstraint("token_hash"),
        child_of("packages", "package_id"),
        Index("ix_package_grants_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    package_id: Mapped[uuid_col]
    token_hash: Mapped[str]
    created_at: Mapped[tstz_now]
    expires_at: Mapped[tstz]
    ended_at: Mapped[tstz | None]


PACKAGE_READ_OUTCOMES = ("read", "failed")
# What a read counted, each a whole-number column of its own.
PACKAGE_READ_COUNTS = (
    "files",
    "pages",
    "pages_ocr",
    "pages_unread",
    "fields",
    "fields_flagged",
    "model_calls",
)


class PackageRead(Base):
    """The record of one read of one draft package (migration 0039): when, how it ended,
    and seven counts. **No text, no value and no file name, and no column that could hold
    one** but `reason`, which a check holds to a code's form. Insert-only: the worker task
    writes the row for the package its session is bound to, and reads none; the tenant's
    role reads its own tenant's, and may write one for a read whose task died first.
    """

    __tablename__ = "package_reads"
    __table_args__ = (
        one_of("outcome", PACKAGE_READ_OUTCOMES),
        CheckConstraint(
            "(outcome = 'read' AND reason IS NULL) OR "
            "(outcome = 'failed' AND reason IS NOT NULL AND reason ~ '^[a-z][a-z0-9_]{1,39}$')",
            name="reason",
        ),
        CheckConstraint(
            " AND ".join(f"{column} >= 0" for column in PACKAGE_READ_COUNTS), name="counts"
        ),
        child_of("packages", "package_id"),
        Index("ix_package_reads_tenant_id_package_id", "tenant_id", "package_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    package_id: Mapped[uuid_col]
    at: Mapped[tstz_now]
    outcome: Mapped[str]
    reason: Mapped[str | None]
    files: Mapped[int] = mapped_column(server_default=text("0"))
    pages: Mapped[int] = mapped_column(server_default=text("0"))
    pages_ocr: Mapped[int] = mapped_column(server_default=text("0"))
    pages_unread: Mapped[int] = mapped_column(server_default=text("0"))
    fields: Mapped[int] = mapped_column(server_default=text("0"))
    fields_flagged: Mapped[int] = mapped_column(server_default=text("0"))
    model_calls: Mapped[int] = mapped_column(server_default=text("0"))


class RecordRemoval(Base):
    """A commentary or an Envelope summary of a draft package that was removed from the
    tenant's cases bucket when its period was over, **and seen gone** (owner, 2026-12-27;
    migration 0044). IDs, a fixed code and a time. Insert-only; `record_id` is the
    analysis's or the summary's own ID, by `kind`."""

    __tablename__ = "record_removals"
    __table_args__ = (
        one_of("kind", ("commentary", "summary")),
        child_of("packages", "package_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    package_id: Mapped[uuid_col]
    removed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("clock_timestamp()")
    )


# --- Audit trail (section 7a) ----------------------------------------------------------


class AuditLog(Base):
    """Append-only audit trail, partitioned by month on `at`.

    `category` is not in section 7's column list; it is section 7a's Category column, which
    `GET /admin/audit` filters on.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        PrimaryKeyConstraint("id", "at"),
        one_of("category", AUDIT_CATEGORIES),
        Index("ix_audit_log_at", text("at DESC")),
        Index("ix_audit_log_tenant_id_at", "tenant_id", text("at DESC")),
        {"postgresql_partition_by": "RANGE (at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    at: Mapped[tstz_now]
    # Plain values, not foreign keys: an audit insert must never fail on a reference.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_email: Mapped[str | None]
    actor_role: Mapped[str | None]
    category: Mapped[str]
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    target_label: Mapped[str | None]
    # Values before and after. Never passwords, tokens or codes.
    detail: Mapped[json_doc | None]
    outcome: Mapped[str]
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None]


# --- Stipulations and fraud scoring (section 8a) ---------------------------------------


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (
        one_of("kind", ATTACHMENT_KINDS),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256"),
        UniqueConstraint("tenant_id", "id"),
        child_of("documents", "document_id"),
        Index("ix_attachments_tenant_id_document_id", "tenant_id", "document_id"),
        Index("ix_attachments_tenant_id_sha256", "tenant_id", "sha256"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    kind: Mapped[str] = mapped_column(server_default="other")
    file_name: Mapped[str]
    s3_key: Mapped[str | None]
    sha256: Mapped[str | None]
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    content_type: Mapped[str | None]
    page_count: Mapped[int | None]
    status: Mapped[str]


class Face(Base):
    __tablename__ = "faces"
    __table_args__ = (
        one_of("kind", FACE_KINDS),
        UniqueConstraint("tenant_id", "id"),
        child_of("documents", "document_id"),
        child_of("attachments", "attachment_id"),
        Index("ix_faces_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    page_no: Mapped[int | None]
    kind: Mapped[str]
    rekognition_face_id: Mapped[str | None]
    s3_key: Mapped[str]
    image_sha256: Mapped[str]


class FaceMatch(Base):
    __tablename__ = "face_matches"
    __table_args__ = (
        one_of("scope", FACE_MATCH_SCOPES),
        CheckConstraint("similarity BETWEEN 0 AND 100", name="similarity"),
        child_of("faces", "face_id"),
        child_of("faces", "matched_face_id"),
        Index("ix_face_matches_tenant_id_face_id", "tenant_id", "face_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    face_id: Mapped[uuid_col]
    matched_face_id: Mapped[uuid_col]
    similarity: Mapped[float]
    scope: Mapped[str]


class FraudScore(Base):
    __tablename__ = "fraud_scores"
    __table_args__ = (
        one_of("kind", FRAUD_SCORE_KINDS),
        one_of("review_state", REVIEW_STATES),
        CheckConstraint("score BETWEEN 0 AND 100", name="score"),
        child_of("documents", "document_id"),
        child_of("attachments", "attachment_id"),
        child_of("users", "reviewed_by"),
        Index("ix_fraud_scores_tenant_id_score", "tenant_id", "score"),
        Index("ix_fraud_scores_tenant_id_document_id", "tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str]
    score: Mapped[int]
    # JSON list of {code, text, points, page or attachment}.
    reasons: Mapped[json_doc] = mapped_column(server_default=text("'[]'::jsonb"))
    rules_version: Mapped[str]
    model_version: Mapped[str | None]
    scored_at: Mapped[tstz_now]
    review_state: Mapped[str] = mapped_column(server_default="open")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    review_note: Mapped[str | None]


# --- Envelope types, slice 1 (owner, 2026-12-22; migration 0032) ------------------------------
#
# A tenant's own definitions: field definitions, forms and envelope types, with versions, and
# a document's envelope type. They replace the demo's four `document_type*` tables (0026).
# The tenant role reads and adds; it changes only a status, a version pointer, a `version_to`
# and a document's assignment; it deletes nothing. A code, a kind and a version's own rows
# are never changed. The worker reads its bound document's envelope type through
# `pipeline.worker_envelope_type()` alone. The lists are assay_schemas.envelopes', frozen in
# the migration; a test holds the three alike.

ENVELOPE_IGNORABLE = (
    "signature_unchecked",
    "signing_times_disagree",
    "low_split_confidence",
    "ungrounded_value",
    "value_under_another_label",
    "role_term_differs",
    "value_beside_a_blank",
)
TYPE_STATUSES = ("active", "retired")
TYPE_CODE_KINDS = ("form", "envelope")
FIELD_DEFINITION_KINDS = ("text", "date", "amount", "integer", "code", "percent")
BUILT_IN_FORMS = ("loan_application", "paystub", "id_document", "audit_trail", "general_form")
LOOK_ALIKE_CODES = ("PAYSTUB", "IDDOCUMENT", "AUDITTRAIL")
ENVELOPE_ORIGINS = ("assigned", "upload", "cleared")
EXAMPLE_ORIGINS = ("assigned", "upload")
PLATFORM_FIELD_NAMES = (
    "applicant_name",
    "applicant_date_of_birth",
    "applicant_ssn",
    "applicant_address",
    "applicant_phone",
    "applicant_email",
    "co_applicant_name",
    "employer_name",
    "annual_income",
    "monthly_income",
    "loan_number",
    "loan_amount",
    "loan_term_months",
    "interest_rate",
    "loan_purpose",
    "property_address",
    "application_date",
    "bank_account_number",
    "bank_routing_number",
    "employee_name",
    "employee_ssn",
    "pay_period_start",
    "pay_period_end",
    "pay_date",
    "gross_pay",
    "deductions",
    "net_pay",
    "ytd_gross_pay",
    "ytd_net_pay",
    "deposit_account_number",
    "full_name",
    "document_type",
    "document_number",
    "date_of_birth",
    "issue_date",
    "expiry_date",
    "issuing_authority",
    "address",
)
# A name as it is compared: lower case, everything but letters and digits a space.
NAME_KEY = "btrim(regexp_replace(lower(name), '[^0-9a-z]+', ' ', 'g'))"
PAGES = (
    "(pages_min IS NULL OR pages_min BETWEEN 1 AND 1000) AND "
    "(pages_max IS NULL OR pages_max BETWEEN 1 AND 1000) AND "
    "(pages_min IS NULL OR pages_max IS NULL OR pages_min <= pages_max)"
)
RANGE = "version_from >= 1 AND (version_to IS NULL OR version_to > version_from)"


def named_fk(
    table: str, short: str, columns: list[str], parent: str, parent_columns: list[str]
) -> ForeignKeyConstraint:
    """A foreign key within one tenant, named by hand: the convention's name would be longer
    than PostgreSQL keeps."""
    return ForeignKeyConstraint(
        ["tenant_id", *columns],
        [f"{SCHEMA}.{parent}.tenant_id", *(f"{SCHEMA}.{parent}.{c}" for c in parent_columns)],
        name=f"fk_{table}_{short}",
    )


class TypeCode(Base):
    """A code a tenant has taken, for a form or for an envelope type. One namespace: a code
    is one or the other, never both, and is never changed, freed or reused (insert-only)."""

    __tablename__ = "type_codes"
    __table_args__ = (
        CheckConstraint("code ~ '^[A-Z0-9]{1,10}$'", name="code"),
        CheckConstraint(
            "code NOT IN (" + ", ".join(f"'{c}'" for c in LOOK_ALIKE_CODES) + ")", name="reserved"
        ),
        one_of("kind", TYPE_CODE_KINDS),
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "code", "kind"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    code: Mapped[str]
    kind: Mapped[str]
    created_at: Mapped[tstz_now]


class FieldDefinition(Base):
    """One field of the tenant, shared by every form that uses it. Its kind never changes
    (no UPDATE grant) and `sensitive` only ever becomes true (a trigger, for every role)."""

    __tablename__ = "field_definitions"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 60", name="name"),
        one_of("kind", FIELD_DEFINITION_KINDS),
        one_of("status", TYPE_STATUSES),
        child_of("users", "created_by"),
        UniqueConstraint("tenant_id", "id"),
        # A name is one definition among the tenant's active ones, without case or spacing.
        Index(
            "uq_field_definitions_active_name",
            "tenant_id",
            text(NAME_KEY),
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    name: Mapped[str]
    kind: Mapped[str]
    sensitive: Mapped[bool] = mapped_column(server_default=text("false"))
    status: Mapped[str] = mapped_column(server_default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[tstz_now]
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class FormType(Base):
    """A form: its code, whether it can be used now, and its current version. What a version
    says of the form (title, title hints, fields) is in `form_type_versions` and
    `form_type_fields`."""

    __tablename__ = "form_types"
    __table_args__ = (
        CheckConstraint("code_kind = 'form'", name="code_kind"),
        one_of("status", TYPE_STATUSES),
        CheckConstraint("version >= 1", name="version"),
        named_fk("form_types", "code", ["code", "code_kind"], "type_codes", ["code", "kind"]),
        child_of("users", "created_by"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "code"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    code: Mapped[str]
    code_kind: Mapped[str] = mapped_column(server_default="form")
    status: Mapped[str] = mapped_column(server_default="active")
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[tstz_now]


class FormTypeVersion(Base):
    """What one version of a form says of the form itself. Insert-only."""

    __tablename__ = "form_type_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 80", name="title"),
        CheckConstraint("cardinality(title_hints) <= 5", name="title_hints"),
        child_of("form_types", "form_type_id"),
        child_of("users", "created_by"),
        UniqueConstraint("tenant_id", "form_type_id", "version"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    form_type_id: Mapped[uuid_col]
    version: Mapped[int]
    title: Mapped[str]
    title_hints: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), server_default=text("'{}'::text[]")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[tstz_now]


class FormTypeField(Base):
    """A form's use of a field, from one version until another: a tenant's definition or one
    of the platform's own fields, exactly one. Only `version_to` is ever set, once."""

    __tablename__ = "form_type_fields"
    __table_args__ = (
        CheckConstraint("(definition_id IS NULL) <> (platform_field IS NULL)", name="one_field"),
        CheckConstraint(
            "platform_field IS NULL OR platform_field IN ("
            + ", ".join(f"'{n}'" for n in PLATFORM_FIELD_NAMES)
            + ")",
            name="platform_field",
        ),
        CheckConstraint("hint IS NULL OR char_length(hint) <= 120", name="hint"),
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint(RANGE, name="versions"),
        child_of("form_types", "form_type_id"),
        named_fk("form_type_fields", "definition", ["definition_id"], "field_definitions", ["id"]),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    form_type_id: Mapped[uuid_col]
    definition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    platform_field: Mapped[str | None]
    required: Mapped[bool] = mapped_column(server_default=text("false"))
    hint: Mapped[str | None]
    position: Mapped[int]
    version_from: Mapped[int]
    version_to: Mapped[int | None]


class EnvelopeType(Base):
    """An envelope type: its code, whether it can be given to a document now, and its
    current version."""

    __tablename__ = "envelope_types"
    __table_args__ = (
        CheckConstraint("code_kind = 'envelope'", name="code_kind"),
        one_of("status", TYPE_STATUSES),
        CheckConstraint("version >= 1", name="version"),
        named_fk("envelope_types", "code", ["code", "code_kind"], "type_codes", ["code", "kind"]),
        child_of("users", "created_by"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "code"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    code: Mapped[str]
    code_kind: Mapped[str] = mapped_column(server_default="envelope")
    status: Mapped[str] = mapped_column(server_default="active")
    version: Mapped[int] = mapped_column(server_default=text("1"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[tstz_now]


class EnvelopeTypeVersion(Base):
    """What one version of an envelope type says of the type itself. Insert-only."""

    __tablename__ = "envelope_type_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 80", name="title"),
        CheckConstraint(PAGES, name="pages"),
        named_fk(
            "envelope_type_versions",
            "envelope_type",
            ["envelope_type_id"],
            "envelope_types",
            ["id"],
        ),
        child_of("users", "created_by"),
        UniqueConstraint("tenant_id", "envelope_type_id", "version"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    envelope_type_id: Mapped[uuid_col]
    version: Mapped[int]
    title: Mapped[str]
    pages_min: Mapped[int | None]
    pages_max: Mapped[int | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[tstz_now]


class EnvelopeTypeForm(Base):
    """A form's place in an envelope type, from one version until another: a tenant's form
    at one of its versions, or a built-in form, exactly one."""

    __tablename__ = "envelope_type_forms"
    __table_args__ = (
        CheckConstraint(
            "(form_type_id IS NOT NULL AND form_version IS NOT NULL AND built_in_form IS NULL) "
            "OR (form_type_id IS NULL AND form_version IS NULL AND built_in_form IS NOT NULL)",
            name="one_form",
        ),
        one_of("built_in_form", BUILT_IN_FORMS),
        CheckConstraint("position >= 0", name="position"),
        CheckConstraint(PAGES, name="pages"),
        CheckConstraint(RANGE, name="versions"),
        named_fk(
            "envelope_type_forms", "envelope_type", ["envelope_type_id"], "envelope_types", ["id"]
        ),
        named_fk(
            "envelope_type_forms",
            "form_version",
            ["form_type_id", "form_version"],
            "form_type_versions",
            ["form_type_id", "version"],
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    envelope_type_id: Mapped[uuid_col]
    position: Mapped[int]
    form_type_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    form_version: Mapped[int | None]
    built_in_form: Mapped[str | None]
    expected: Mapped[bool] = mapped_column(server_default=text("true"))
    pages_min: Mapped[int | None]
    pages_max: Mapped[int | None]
    version_from: Mapped[int]
    version_to: Mapped[int | None]


class EnvelopeTypeReason(Base):
    """A reason for review an envelope type ignores, from one version until another. Only
    the platform's ignorable reasons may be stored: the check is the database's half of the
    ceiling, the code's is assay_schemas.doctypes."""

    __tablename__ = "envelope_type_reasons"
    __table_args__ = (
        one_of("reason", ENVELOPE_IGNORABLE),
        CheckConstraint(RANGE, name="versions"),
        named_fk(
            "envelope_type_reasons", "envelope_type", ["envelope_type_id"], "envelope_types", ["id"]
        ),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    envelope_type_id: Mapped[uuid_col]
    reason: Mapped[str]
    version_from: Mapped[int]
    version_to: Mapped[int | None]


class DocumentEnvelope(Base):
    """A document's envelope type as it stands: one row a document, with none once an admin
    cleared it (`origin` `cleared`)."""

    __tablename__ = "document_envelopes"
    __table_args__ = (
        one_of("origin", ENVELOPE_ORIGINS),
        CheckConstraint("(origin = 'cleared') = (envelope_type_id IS NULL)", name="cleared"),
        child_of("documents", "document_id"),
        named_fk(
            "document_envelopes", "envelope_type", ["envelope_type_id"], "envelope_types", ["id"]
        ),
        child_of("users", "assigned_by"),
        UniqueConstraint("tenant_id", "document_id"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    document_id: Mapped[uuid_col]
    envelope_type_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    origin: Mapped[str]
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assigned_at: Mapped[tstz_now]


class EnvelopeTypeExample(Base):
    """A document that a person gave this envelope type. Insert-only: the history, and what
    recognition is later taught with, **only while the document's row of `document_envelopes`
    still names this type** (owner, 2026-12-22: a rule for slice 5)."""

    __tablename__ = "envelope_type_examples"
    __table_args__ = (
        one_of("origin", EXAMPLE_ORIGINS),
        CheckConstraint("attempt >= 1", name="attempt"),
        named_fk(
            "envelope_type_examples",
            "envelope_type",
            ["envelope_type_id"],
            "envelope_types",
            ["id"],
        ),
        child_of("documents", "document_id"),
        child_of("users", "added_by"),
    )

    id: Mapped[uuid_pk]
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    envelope_type_id: Mapped[uuid_col]
    document_id: Mapped[uuid_col]
    attempt: Mapped[int]
    origin: Mapped[str]
    added_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    added_at: Mapped[tstz_now]


# --- A tenant's profile (migration 0029; owner, 2026-12-13) ----------------------------------

_EMAIL = "char_length({0}) <= 254 AND {0} ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'"


def _email_or_none(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR (" + _EMAIL.format(column) + ")", name=column)


class TenantProfile(Base):
    """What a tenant says of itself: one row a business tenant, keyed by the tenant.

    `ein` is readable by the tenant's own role only: master roles read
    `platform.tenant_profiles_v`, which has its last four digits (`ein_last4`) in its place.
    The three email addresses are stored only: nothing is sent to them.
    """

    __tablename__ = "tenant_profile"
    __table_args__ = (
        CheckConstraint("char_length(display_name) BETWEEN 1 AND 200", name="display_name"),
        CheckConstraint("ein IS NULL OR ein ~ '^[0-9]{2}-[0-9]{7}$'", name="ein"),
        CheckConstraint(
            "address_line1 IS NULL OR char_length(address_line1) BETWEEN 1 AND 100",
            name="address_line1",
        ),
        CheckConstraint(
            "address_line2 IS NULL OR char_length(address_line2) BETWEEN 1 AND 100",
            name="address_line2",
        ),
        CheckConstraint("city IS NULL OR char_length(city) BETWEEN 1 AND 60", name="city"),
        CheckConstraint("state IS NULL OR state ~ '^[A-Z]{2}$'", name="state"),
        CheckConstraint("zip IS NULL OR zip ~ '^[0-9]{5}(-[0-9]{4})?$'", name="zip"),
        CheckConstraint("country = 'US'", name="country"),
        CheckConstraint("phone IS NULL OR phone ~ '^[+]1[2-9][0-9]{9}$'", name="phone"),
        _email_or_none("primary_email"),
        _email_or_none("billing_email"),
        _email_or_none("alerts_email"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey(f"{SCHEMA}.tenants.id"), primary_key=True
    )
    display_name: Mapped[str]
    ein: Mapped[str | None]
    ein_last4: Mapped[str | None] = mapped_column(
        Text(), Computed('"right"(ein, 4)', persisted=True)
    )
    address_line1: Mapped[str | None]
    address_line2: Mapped[str | None]
    city: Mapped[str | None]
    state: Mapped[str | None]
    zip: Mapped[str | None]
    country: Mapped[str] = mapped_column(server_default="US")
    phone: Mapped[str | None]
    primary_email: Mapped[str | None]
    billing_email: Mapped[str | None]
    alerts_email: Mapped[str | None]
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


# Every table except `ai_models` carries the tenant and has forced RLS.
TENANT_TABLES: tuple[str, ...] = tuple(
    t.name for t in Base.metadata.sorted_tables if t.name != AiModel.__tablename__
)
