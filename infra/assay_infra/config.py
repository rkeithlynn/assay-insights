"""Stack configuration.

Every account ID, hostname, email address and model ID comes from stack config
(`Pulumi.<stack>.yaml`), never from code.
"""

from __future__ import annotations

import ipaddress
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import pulumi


@dataclass(frozen=True)
class DnsConfig:
    hosted_zone: str
    tenant_host: str
    admin_host: str

    @property
    def hosts(self) -> list[str]:
        return [self.tenant_host, self.admin_host]


@dataclass(frozen=True)
class SignInConfig:
    """Our own addresses for the two pools' sign-in pages (managed login; owner, 2026-12-18).

    Each is a Cognito custom domain: a name in the hosted zone, served by a CloudFront
    distribution that Cognito manages, under the sign-in certificate. The prefix domains
    (`AuthConfig`) stay beside them until the owner has verified the switch.
    """

    tenant_host: str
    platform_host: str

    @property
    def hosts(self) -> list[str]:
        return [self.tenant_host, self.platform_host]


@dataclass(frozen=True)
class NetworkConfig:
    vpc_cidr: str
    # Availability Zone IDs (for example use1-az2), not names: names are shuffled per account.
    workload_az_id: str
    second_az_id: str


@dataclass(frozen=True)
class DatabaseConfig:
    engine_version: str
    database_name: str
    min_acu: float
    max_acu: float
    auto_pause_seconds: int

    @property
    def major_version(self) -> str:
        return self.engine_version.split(".", 1)[0]


@dataclass(frozen=True)
class AuthConfig:
    # Each pool's sign-in address is `SignInConfig`'s. The two Cognito prefix domains
    # (`tenantAuthDomainPrefix`, `platformAuthDomainPrefix`) went on 2026-12-19 (owner): a
    # stack that still sets either is refused (`no_prefix_domains`).
    # Refresh-token rotation, per app client (stack config tenantRefreshTokenRotation and
    # platformRefreshTokenRotation; owner, 2026-11-25). True: rotation on, and the client's
    # only explicit flow is ALLOW_CUSTOM_AUTH. False: rotation explicitly off, and the
    # refresh flow back (the way back if sign-in breaks). None (unset): the client is left
    # as it was before rotation existed here.
    tenant_refresh_rotation: bool | None = None
    platform_refresh_rotation: bool | None = None
    # The tenant pool requires MFA of every user at sign-in (stack config
    # `tenantMfaRequired`; owner, 2026-12-13). False or unset: optional, as the pool was
    # made, which is also the way back. The API requires MFA of every tenant user either
    # way. Set it only after the isolation run's rehearsal on the replica pool has
    # shown the move accepted.
    tenant_mfa_required: bool = False


@dataclass(frozen=True)
class AlertsConfig:
    # Where alarm notifications are emailed. The owner confirms the subscription.
    email: str
    # Where security notices (a quarantined upload) are emailed, on their own topic. Blank
    # until the owner sets it; the topic and its subscription arrive with the notice itself
    # (build step 6, second half, part 2).
    security_notice_email: str = ""


@dataclass(frozen=True)
class PipelineConfig:
    # The most worker tasks one tenant's documents may have running at once (owner decision,
    # 2026-11-24). The account's Fargate vCPU quota is the ceiling across tenants.
    worker_max_per_tenant: int = 5
    # Lambda reserved concurrency (owner decision, 2026-11-25; stack config
    # scanReservedConcurrency and tssReservedConcurrency). Reserved concurrency is both a
    # cap and a guarantee. The scan function is capped because uploads drive it and its
    # overflow is safe (Lambda queues scan results and retries them). The TSS is guaranteed
    # its share so that no burst of other functions can leave it without one. None: not
    # set, which is the only choice in an account whose quota is still too low (Lambda
    # keeps 100 unreserved, and a new account allows 10 in all): raise the quota first.
    scan_reserved_concurrency: int | None = None
    tss_reserved_concurrency: int | None = None
    # Stale vectors (owner, 2026-12-21; stack config staleVectorRemoval): `count`, the
    # default, only counts an earlier attempt's vectors and logs the count for each tenant;
    # `remove` removes them, within a cap a run. Switched to `remove` by the owner, after
    # the counts have been read.
    stale_vector_removal: str = "count"


@dataclass(frozen=True)
class TextConfig:
    """Step 5, text (build step 6, second half, stage 2). Every value is the owner's, from
    stack config: none has a default here, and a stack without one fails its preview."""

    # A page whose quality score is below this goes to Textract (`textQualityThreshold`).
    quality_threshold: str
    # A document with more pages than this is not read at all (`textMaxPages`).
    max_pages: int
    # What one Textract DetectDocumentText page costs, in US dollars
    # (`textractPricePerPage`). Recorded with every call (ai_usage.unit_price).
    textract_price_per_page: str
    # The spend guard: an alarm when the account's Textract pages in a day pass this
    # (`textractDailyPagesAlarm`).
    textract_daily_pages_alarm: int


@dataclass(frozen=True)
class ExtractConfig:
    """Steps 6 to 8 (build step 6, second half, stage 3b). Every value is the owner's, from
    stack config: none has a default here, and a stack without one fails its preview."""

    # A field whose confidence is below this is a reason for review
    # (`fieldConfidenceThreshold`).
    field_confidence_threshold: str
    # So is a page the model assigned to a form with less than this
    # (`splitConfidenceThreshold`).
    split_confidence_threshold: str
    # The most one attempt of one document may cost, Textract and Bedrock together, in US
    # dollars (`attemptCostCap`; owner, 2026-11-28).
    attempt_cost_cap: str
    # How long one worker task may run (`workerTimeoutMinutes`), and how long its attempt
    # grant lasts (`workerGrantMinutes`): owner's decision 3, 60 and 70.
    worker_timeout_minutes: int
    worker_grant_minutes: int
    # How a date written in numbers alone ("03/04/2026") is read when a value is stored:
    # `month_first` or `day_first` (`defaultDateOrder`; owner, 2026-11-30). The one setting
    # of these a stack may leave out: such a date is then stored as the page writes it and
    # flagged. The tenant's own date order replaces it in the tenant-level phase.
    default_date_order: str | None = None


DATE_ORDERS = ("month_first", "day_first")


@dataclass(frozen=True)
class ChunkConfig:
    """Step 10's chunking (build step 6, second half, stage 4b; owner's decision 2,
    2026-11-30). Every value is the owner's, from stack config: none has a default here, and
    a stack without one fails its preview."""

    # A chunk of a page's text ends at the first good place at or after this many characters
    # (`chunkTargetChars`), and at this many at the latest (`chunkMaxChars`).
    target_chars: int
    max_chars: int
    # The next chunk begins this many characters before the last one ended
    # (`chunkOverlapChars`).
    overlap_chars: int
    # Which chunking this is (`chunkingVersion`). Every `chunks` row records it: raise it
    # whenever a size above, or the worker's chunking rules, change.
    version: int


@dataclass(frozen=True)
class ApiConfig:
    # The most documents one request may mark as reviewed (`reviewManyMax`; owner,
    # 2026-12-03). A stack setting: no such number is in the API's code.
    review_many_max: int
    # The inference profiles the API may call to answer questions: every catalog model
    # (`aiModels`) with the `query` job (owner, 2026-12-13; it replaces the list
    # `apiQueryModels`). `load_config` fills it from the catalog.
    # Empty: the API calls no model, and asking a question is refused.
    query_profiles: tuple[str, ...] = ()
    # The most one question may cost, in US dollars (`questionCostCap`; owner,
    # 2026-12-13). A question that could cost more is refused before any model is
    # called. A stack that does not say has `DEFAULT_QUESTION_COST_CAP`.
    question_cost_cap: str = "1.00"
    # Contract Analysis (owner, 2026-12-25). The one model allowed for it until a tenant's
    # admin chooses (`defaultAnalysisModel`: a catalog profile with the `query` job; a
    # stack that does not say has its `defaultQueryModel`), and the most one analysis may
    # cost in US dollars (`analysisCostCap`; a stack that does not say has
    # `DEFAULT_ANALYSIS_COST_CAP`). `load_config` fills both.
    analysis_default_profile: str = ""
    analysis_cost_cap: str = "1.00"
    # The Envelope summary (owner, 2026-12-27): the most one summary may cost in US
    # dollars (`summaryCostCap`; a stack that does not say has `DEFAULT_SUMMARY_COST_CAP`).
    summary_cost_cap: str = "1.00"


@dataclass(frozen=True)
class TenancyConfig:
    # The only principal that may assume the break-glass role (an IAM role ARN).
    break_glass_principal_arn: str
    # Dimensions of the embedding model's vectors; fixed when a tenant's index is created.
    vector_dimensions: int
    # Deploy the in-VPC isolation test runner (tests/isolation). Development stacks only.
    isolation_tests: bool
    # The GuardDuty scan role reads and tags objects under inbox/ only, the prefix each
    # tenant's plan scans (stack config malwareScanInboxOnly; owner, 2026-11-27). False or
    # unset: the whole bucket, as AWS's page writes the role. The way back is "false".
    scan_inbox_only: bool
    # The provider's default tags, repeated on every tenant resource.
    default_tags: dict[str, str]
    # The two isolation test tenants (stack config isolationTenantIds, which
    # scripts/run_isolation.py also reads): the only tenants the isolation runner may ask
    # the storage service for a `vector_cleanup` session of (owner, 2026-12-22). None set:
    # for no tenant.
    isolation_tenant_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class EdgeConfig:
    # AWS WAF rate-based rule: requests per IP address in any 5-minute window.
    waf_rate_limit: int
    # The portal signs a user out after this many minutes without activity in any of its
    # tabs (owner decision, 2026-11-24). Both hosts; written to config.json.
    portal_idle_minutes: int = 30


@dataclass(frozen=True)
class CatalogModel:
    """One entry of the model catalog (`aiModels`). The profile ID is stack config's, never
    code's. Prices are US dollars per million tokens, as text; blank until the owner sets
    them.

    `strict_tools` (`strictTools`; owner, 2026-12-04): whether a request to the model marks
    its tool `strict`. Every entry says so, true or false: there is no default, so a model
    cannot be added without that decision. `long_prompt_tokens` (`longPromptTokens`): the
    number of prompt tokens above which AWS charges the model a higher price, for a model
    that has one; the worker then holds a request to it under that number. The program
    checks both and uses neither: `scripts/seed.py` loads them into the catalog, and the
    worker learns them from the database.

    `long_price_in`, `long_price_out` (`longPromptPriceIn`, `longPromptPriceOut`; owner,
    2026-12-13): what AWS charges above that number, as text; both or neither, and only
    with `longPromptTokens`. `retired` (`retired: true`): the seed gives the model that
    status, which the database refuses while a tenant selects it. A retired entry keeps
    its permissions and its alarm until the entry itself is removed."""

    profile_id: str
    jobs: tuple[str, ...]
    price_in: str
    price_out: str
    # The entry's name, which also names its spend alarm.
    name: str
    strict_tools: bool
    long_prompt_tokens: int | None = None
    long_price_in: str = ""
    long_price_out: str = ""
    retired: bool = False


@dataclass(frozen=True)
class EmbeddingModel:
    """The embedding model (`embeddingModel`; stage 4a). One for the platform, never a
    tenant's choice: every tenant's vector index has its dimensions for good. It has no `us.`
    inference profile, so it is named by its model ID and called in this Region: the one
    named exception to the Bedrock rule (BUILD_SPEC.md section 2). The ID is stack config's,
    never code's. The price is US dollars per million input tokens, as text; blank until the
    owner sets it."""

    name: str
    model_id: str
    price_in: str


@dataclass(frozen=True)
class ModelsConfig:
    # Bedrock inference profile IDs of the models every new tenant starts with (section 7b).
    default_ingest_model: str
    default_query_model: str
    # Every profile ID in the catalog (aiModels), which scripts/seed.py loads.
    catalog_profiles: tuple[str, ...]
    # The catalog's entries, with the jobs and prices of each (stage 3a).
    catalog: tuple[CatalogModel, ...] = ()
    # The spend guard (`bedrockDailySpendAlarm`; owner, 2026-11-28): an alarm when the
    # account's Bedrock calls to the catalog's models cost more than this many US dollars in
    # 24 hours. An alert only: it stops nothing.
    bedrock_daily_spend_alarm: str = ""
    # The embedding model (stage 4a). `load_config` requires it.
    embedding: EmbeddingModel | None = None
    # The Envelope summary's (`defaultSummaryModel`; owner, 2026-12-27): the summary model
    # a tenant is given when it has none. Empty: the stack names none, and a tenant has no
    # summary model until a master admin enables one and its admin selects it.
    default_summary_model: str = ""

    @property
    def ingest_profiles(self) -> tuple[str, ...]:
        """The profiles the worker task may call: the catalog's `ingest` models."""
        return tuple(m.profile_id for m in self.catalog if INGEST_JOB in m.jobs)

    @property
    def query_profiles(self) -> tuple[str, ...]:
        """The profiles the API may call to answer questions: the catalog's `query`
        models (owner, 2026-12-13)."""
        return tuple(m.profile_id for m in self.catalog if QUERY_JOB in m.jobs)


@dataclass(frozen=True)
class PlatformConfig:
    region: str
    # Prefix for physical resource names, for example "assay-dev".
    name_prefix: str
    dns: DnsConfig
    sign_in: SignInConfig
    network: NetworkConfig
    database: DatabaseConfig
    auth: AuthConfig
    tenancy: TenancyConfig
    alerts: AlertsConfig
    edge: EdgeConfig
    models: ModelsConfig
    text: TextConfig
    extract: ExtractConfig
    chunks: ChunkConfig
    api: ApiConfig
    pipeline: PipelineConfig = PipelineConfig()
    # Asleep (stack config `sleep`; owner, 2026-11-28): the API service has no task, the
    # sweeper's and the partition job's schedules are disabled and the API's 5xx alarm sends
    # nothing, so that the database pauses. Only the development stack may sleep.
    sleeping: bool = False


# The one stack that may sleep, and the only one whose config may carry `allowSleep`.
SLEEP_STACK = "dev"


def sleep_setting(*, sleep: bool | None, allowed: bool | None, stack: str) -> bool:
    """Whether this stack is asleep. Two guards, each enough to refuse by itself: `sleep`
    counts only on a stack whose own config says `allowSleep`, and `allowSleep` may be set on
    the development stack alone. `scripts/dev_sleep.py` refuses any other stack as well."""
    if allowed and stack != SLEEP_STACK:
        raise ValueError(f"allowSleep may be set on the {SLEEP_STACK} stack only, not on {stack!r}")
    if sleep and not allowed:
        raise ValueError("sleep is set, and this stack's config does not have allowSleep")
    return bool(sleep)


def schedule_state(sleeping: bool) -> str:
    """An EventBridge schedule's state: disabled while the stack sleeps."""
    return "DISABLED" if sleeping else "ENABLED"


def _within_zone(host: str, zone: str) -> bool:
    return host == zone or host.endswith(f".{zone}")


def build_dns(hosted_zone: str, tenant_host: str, admin_host: str) -> DnsConfig:
    cfg = DnsConfig(
        hosted_zone=hosted_zone.lower().rstrip("."),
        tenant_host=tenant_host.lower().rstrip("."),
        admin_host=admin_host.lower().rstrip("."),
    )
    for host in cfg.hosts:
        if not _within_zone(host, cfg.hosted_zone):
            raise ValueError(f"host {host!r} is not inside hosted zone {cfg.hosted_zone!r}")
    if cfg.tenant_host == cfg.admin_host:
        raise ValueError("tenantHost and adminHost must differ")
    return cfg


_DNS_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def build_sign_in(dns: DnsConfig, tenant_host: str, platform_host: str) -> SignInConfig:
    """The two sign-in hosts, checked against what Cognito asks of a custom domain.

    - Each is one label under a portal host. Cognito requires the parent of a custom domain
      to have an address record ("Its parent domain must have a valid DNS A record"), and
      the portal hosts are the names of the zone that have one.
    - The two are at the same level ("Where custom domains use the same TLD, keep them at
      the same subdomain level"), differ from each other, and are no portal host.
    """
    cfg = SignInConfig(
        tenant_host=tenant_host.lower().rstrip("."),
        platform_host=platform_host.lower().rstrip("."),
    )
    for key, host in (
        ("tenantSignInHost", cfg.tenant_host),
        ("platformSignInHost", cfg.platform_host),
    ):
        label, _, parent = host.partition(".")
        if not _DNS_LABEL.match(label):
            raise ValueError(f"{key} {host!r} must begin with a lower-case DNS label")
        if not _within_zone(host, dns.hosted_zone):
            raise ValueError(f"{key} {host!r} is not inside hosted zone {dns.hosted_zone!r}")
        if host in dns.hosts:
            raise ValueError(f"{key} {host!r} is a portal host")
        if parent not in dns.hosts:
            raise ValueError(
                f"{key} {host!r} must be one label under a portal host "
                f"({' or '.join(dns.hosts)}): Cognito needs its parent to have an address record"
            )
    if cfg.tenant_host == cfg.platform_host:
        raise ValueError("tenantSignInHost and platformSignInHost must differ")
    if cfg.tenant_host.count(".") != cfg.platform_host.count("."):
        raise ValueError("tenantSignInHost and platformSignInHost must be at the same level")
    return cfg


def validate_network(cfg: NetworkConfig) -> NetworkConfig:
    net = ipaddress.ip_network(cfg.vpc_cidr)
    if not net.is_private:
        raise ValueError(f"vpcCidr {cfg.vpc_cidr!r} must be a private range")
    if net.prefixlen > 18:
        raise ValueError(f"vpcCidr {cfg.vpc_cidr!r} must be /18 or larger")
    if cfg.workload_az_id == cfg.second_az_id:
        raise ValueError("workloadAzId and secondAzId must differ")
    return cfg


def validate_database(cfg: DatabaseConfig) -> DatabaseConfig:
    if not 0 <= cfg.min_acu <= cfg.max_acu:
        raise ValueError("dbMinAcu must be between 0 and dbMaxAcu")
    if cfg.min_acu == 0 and not 300 <= cfg.auto_pause_seconds <= 86400:
        raise ValueError("dbAutoPauseSeconds must be between 300 and 86400")
    if not cfg.database_name.isidentifier() or cfg.database_name.lower() != cfg.database_name:
        raise ValueError("dbName must be a lower-case identifier")
    return cfg


# The two settings that named a pool's Cognito prefix domain, until 2026-12-19.
PREFIX_DOMAIN_KEYS = ("tenantAuthDomainPrefix", "platformAuthDomainPrefix")


def no_prefix_domains(given: Mapping[str, str | None]) -> None:
    """A pool's sign-in pages are at a name of ours and nowhere else (owner, 2026-12-19). A
    stack that still names a prefix domain is refused, so that nobody takes a leftover
    setting for an address that exists."""
    for key in PREFIX_DOMAIN_KEYS:
        if given.get(key) is not None:
            raise ValueError(
                f"{key} is no longer a setting: a pool's sign-in pages are at its sign-in "
                "host only (tenantSignInHost, platformSignInHost). Remove the key."
            )


_ROLE_ARN = re.compile(r"^arn:aws:iam::\d{12}:role/[\w+=,.@/-]+$")
# Amazon Titan Text Embeddings V2 produces 256, 512 or 1024 dimensions.
VECTOR_DIMENSIONS = (256, 512, 1024)


_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


def validate_alerts(cfg: AlertsConfig) -> AlertsConfig:
    if not _EMAIL.match(cfg.email):
        raise ValueError("alarmEmail must be an email address")
    if cfg.security_notice_email and not _EMAIL.match(cfg.security_notice_email):
        raise ValueError("securityNoticeEmail must be an email address, or blank")
    return cfg


WORKER_MAX_PER_TENANT_RANGE = (1, 50)


# A reservation of 0 would stop the function altogether; the upper end leaves Lambda's own
# 100 unreserved in an account that allows 1,000.
RESERVED_CONCURRENCY_RANGE = (1, 900)


# assay_workers.stale_vectors.MODES: what the sweeper does with an earlier attempt's vectors.
STALE_VECTOR_MODES = ("count", "remove")


def validate_pipeline(cfg: PipelineConfig) -> PipelineConfig:
    if cfg.stale_vector_removal not in STALE_VECTOR_MODES:
        # A misspelt setting must never be read as "remove", nor silently as "count".
        raise ValueError(f"staleVectorRemoval must be one of {', '.join(STALE_VECTOR_MODES)}")
    low, high = WORKER_MAX_PER_TENANT_RANGE
    if not low <= cfg.worker_max_per_tenant <= high:
        raise ValueError(f"workerMaxPerTenant must be between {low} and {high}")
    low, high = RESERVED_CONCURRENCY_RANGE
    scan, tss = cfg.scan_reserved_concurrency, cfg.tss_reserved_concurrency
    for key, value in (("scanReservedConcurrency", scan), ("tssReservedConcurrency", tss)):
        if value is not None and not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}, or unset")
    if (scan is None) != (tss is None):
        # The scan function's cap alone would leave the TSS unprotected, and the TSS's
        # reservation alone would leave the scan function able to take everything else.
        raise ValueError("set scanReservedConcurrency and tssReservedConcurrency together")
    if scan is not None and tss is not None and tss < scan:
        # Every running scan function may be waiting for a TSS call at the same moment.
        raise ValueError("tssReservedConcurrency must be at least scanReservedConcurrency")
    return cfg


# More pages than this could not be read in the worker task's time.
TEXT_MAX_PAGES_RANGE = (1, 3000)
TEXTRACT_DAILY_PAGES_RANGE = (1, 10_000_000)


def validate_text(cfg: TextConfig) -> TextConfig:
    try:
        threshold = Decimal(cfg.quality_threshold)
    except InvalidOperation:
        raise ValueError("textQualityThreshold must be a number") from None
    if not threshold.is_finite() or not 0 < threshold <= 1:
        raise ValueError("textQualityThreshold must be above 0 and at most 1")
    low, high = TEXT_MAX_PAGES_RANGE
    if not low <= cfg.max_pages <= high:
        raise ValueError(f"textMaxPages must be between {low} and {high}")
    if not cfg.textract_price_per_page.strip():
        raise ValueError(
            "textractPricePerPage is not set: enter what one Textract DetectDocumentText page "
            "costs, in US dollars"
        )
    try:
        price = Decimal(cfg.textract_price_per_page)
    except InvalidOperation:
        raise ValueError("textractPricePerPage must be a number") from None
    if not price.is_finite() or price < 0:
        raise ValueError("textractPricePerPage must be zero or more")
    low, high = TEXTRACT_DAILY_PAGES_RANGE
    if not low <= cfg.textract_daily_pages_alarm <= high:
        raise ValueError(f"textractDailyPagesAlarm must be between {low} and {high}")
    return cfg


# One attempt's cost cap: at least a cent, and never so high that it is no cap.
ATTEMPT_COST_CAP_RANGE = (Decimal("0.01"), Decimal("1000"))
# A worker task: at least five minutes, and at most ten hours (inside the execution's twelve).
WORKER_TIMEOUT_MINUTES_RANGE = (5, 600)
# A grant outlives its task by at least the time a task takes to start, and by no more than
# an hour: a grant is also the tenant's worker slot.
WORKER_GRANT_MARGIN_MINUTES = (5, 60)


def _threshold(name: str, value: str) -> None:
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{name} must be a number") from None
    if not number.is_finite() or not 0 <= number <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


def validate_extract(cfg: ExtractConfig) -> ExtractConfig:
    if cfg.default_date_order is not None and cfg.default_date_order not in DATE_ORDERS:
        raise ValueError(f"defaultDateOrder must be one of {', '.join(DATE_ORDERS)}")
    _threshold("fieldConfidenceThreshold", cfg.field_confidence_threshold)
    _threshold("splitConfidenceThreshold", cfg.split_confidence_threshold)
    try:
        cap = Decimal(cfg.attempt_cost_cap)
    except InvalidOperation:
        raise ValueError("attemptCostCap must be a number of US dollars") from None
    low_cap, high_cap = ATTEMPT_COST_CAP_RANGE
    if not cap.is_finite() or not low_cap <= cap <= high_cap:
        raise ValueError(f"attemptCostCap must be between {low_cap} and {high_cap}")
    low, high = WORKER_TIMEOUT_MINUTES_RANGE
    if not low <= cfg.worker_timeout_minutes <= high:
        raise ValueError(f"workerTimeoutMinutes must be between {low} and {high}")
    least, most = WORKER_GRANT_MARGIN_MINUTES
    margin = cfg.worker_grant_minutes - cfg.worker_timeout_minutes
    if not least <= margin <= most:
        raise ValueError(
            f"workerGrantMinutes must be {least} to {most} minutes more than workerTimeoutMinutes"
        )
    return cfg


# The most characters one chunk may have, whatever a stack says: the embedding model reads
# at most 8,192 tokens, a token is never shorter than a byte, and a character is at most four
# bytes. The worker holds the same limit (`assay_workers.worker.chunking.MOST_CHARS_EVER`).
CHUNK_MAX_CHARS_LIMIT = 2_000
# A chunk shorter than this says too little to be found by.
CHUNK_TARGET_CHARS_MIN = 200
CHUNKING_VERSION_RANGE = (1, 999_999)


def validate_chunks(cfg: ChunkConfig) -> ChunkConfig:
    if not CHUNK_TARGET_CHARS_MIN <= cfg.target_chars <= cfg.max_chars <= CHUNK_MAX_CHARS_LIMIT:
        raise ValueError(
            f"chunkTargetChars must be at least {CHUNK_TARGET_CHARS_MIN} and at most "
            f"chunkMaxChars, and chunkMaxChars at most {CHUNK_MAX_CHARS_LIMIT}"
        )
    if not 0 <= cfg.overlap_chars < cfg.target_chars:
        raise ValueError("chunkOverlapChars must be zero or more and less than chunkTargetChars")
    low, high = CHUNKING_VERSION_RANGE
    if not low <= cfg.version <= high:
        raise ValueError(f"chunkingVersion must be between {low} and {high}")
    return cfg


# AWS WAF's lowest rate limit is 10; anything under 100 would lock out a normal user.
WAF_RATE_LIMIT_RANGE = (100, 20_000_000)
# Longer than the 2-minute warning; shorter than the 8-hour refresh token.
# One request's worth of documents to mark as reviewed. The screen selects from one page
# of the list, so a value above the list's page size is never reached from the portal;
# the ceiling here only keeps one transaction's work bounded.
REVIEW_MANY_MAX_RANGE = (1, 500)


# The cap per question (`questionCostCap`; owner, 2026-12-13), in US dollars.
DEFAULT_QUESTION_COST_CAP = "1.00"
QUESTION_COST_CAP_RANGE = (Decimal("0.01"), Decimal("100"))


def question_cost_cap_setting(raw: str | None) -> str:
    """`questionCostCap` as text: the stack's own, or the default when it does not say."""
    text = (raw or "").strip() or DEFAULT_QUESTION_COST_CAP
    try:
        dollars = Decimal(text)
    except InvalidOperation:
        raise ValueError("questionCostCap must be a number of US dollars") from None
    low, high = QUESTION_COST_CAP_RANGE
    if not dollars.is_finite() or not low <= dollars <= high:
        raise ValueError(f"questionCostCap must be between {low} and {high}")
    return text


# The cap per Contract Analysis (`analysisCostCap`; owner, 2026-12-25), in US dollars.
DEFAULT_ANALYSIS_COST_CAP = "1.00"


def analysis_cost_cap_setting(raw: str | None) -> str:
    """`analysisCostCap` as text: the stack's own, or the default when it does not say."""
    text = (raw or "").strip() or DEFAULT_ANALYSIS_COST_CAP
    try:
        dollars = Decimal(text)
    except InvalidOperation:
        raise ValueError("analysisCostCap must be a number of US dollars") from None
    low, high = QUESTION_COST_CAP_RANGE
    if not dollars.is_finite() or not low <= dollars <= high:
        raise ValueError(f"analysisCostCap must be between {low} and {high}")
    return text


# The cap per Envelope summary (`summaryCostCap`; owner, 2026-12-27), in US dollars.
DEFAULT_SUMMARY_COST_CAP = "1.00"


def summary_cost_cap_setting(raw: str | None) -> str:
    """`summaryCostCap` as text: the stack's own, or the default when it does not say."""
    text = (raw or "").strip() or DEFAULT_SUMMARY_COST_CAP
    try:
        dollars = Decimal(text)
    except InvalidOperation:
        raise ValueError("summaryCostCap must be a number of US dollars") from None
    low, high = QUESTION_COST_CAP_RANGE
    if not dollars.is_finite() or not low <= dollars <= high:
        raise ValueError(f"summaryCostCap must be between {low} and {high}")
    return text


def analysis_default_setting(raw: str | None, models: ModelsConfig) -> str:
    """`defaultAnalysisModel`: the one profile allowed for Contract Analysis until a
    tenant's admin chooses. The stack's own, or its `defaultQueryModel` when it does not
    say. It must be a catalog entry with the `query` job that is not retired: those are
    the models the API's own role may call."""
    profile = (raw or "").strip() or models.default_query_model
    entry = next((m for m in models.catalog if m.profile_id == profile), None)
    if entry is None:
        raise ValueError("defaultAnalysisModel must be one of the aiModels profile IDs")
    if QUERY_JOB not in entry.jobs:
        raise ValueError("defaultAnalysisModel must be an aiModels entry with the query job")
    if entry.retired:
        raise ValueError("defaultAnalysisModel must not be an aiModels entry that says retired")
    return profile


def validate_api(cfg: ApiConfig) -> ApiConfig:
    low, high = REVIEW_MANY_MAX_RANGE
    if not low <= cfg.review_many_max <= high:
        raise ValueError(f"reviewManyMax must be between {low} and {high}")
    question_cost_cap_setting(cfg.question_cost_cap)
    analysis_cost_cap_setting(cfg.analysis_cost_cap)
    summary_cost_cap_setting(cfg.summary_cost_cap)
    return cfg


QUERY_JOB = "query"


def validate_api_query(cfg: ApiConfig, models: ModelsConfig) -> ApiConfig:
    """Each profile the API may call is a catalog model with the `query` job, named once."""
    if len(set(cfg.query_profiles)) != len(cfg.query_profiles):
        raise ValueError("apiQueryModels names a profile twice")
    query = {m.profile_id for m in models.catalog if QUERY_JOB in m.jobs}
    for profile_id in cfg.query_profiles:
        if profile_id not in query:
            raise ValueError(f"apiQueryModels: {profile_id!r} is not a catalog query model")
    return cfg


def no_api_query_models_setting(raw: object) -> None:
    """`apiQueryModels` is no longer a setting (owner, 2026-12-13): the API may call every
    catalog model with the `query` job. A stack that still has the key is told so, not
    read as if the list still narrowed anything."""
    if raw is not None:
        raise ValueError(
            "apiQueryModels is no longer a setting: remove it. The API may call every "
            "aiModels entry with the query job"
        )


PORTAL_IDLE_MINUTES_RANGE = (5, 480)
_PROFILE_ID = re.compile(r"^us\.[a-z0-9][a-z0-9.:-]{2,200}$")


def validate_edge(cfg: EdgeConfig) -> EdgeConfig:
    low, high = WAF_RATE_LIMIT_RANGE
    if not low <= cfg.waf_rate_limit <= high:
        raise ValueError(f"wafRateLimit must be between {low} and {high}")
    low, high = PORTAL_IDLE_MINUTES_RANGE
    if not low <= cfg.portal_idle_minutes <= high:
        raise ValueError(f"portalIdleTimeoutMinutes must be between {low} and {high}")
    return cfg


INGEST_JOB = "ingest"
# The Envelope summary's job (owner, 2026-12-27): a tenant's third designation.
SUMMARY_JOB = "summary"
MODEL_JOBS = (INGEST_JOB, "query", SUMMARY_JOB)  # assay_db.models.TENANT_JOBS
# The least a long-prompt threshold may be (`longPromptTokens`): a small number would leave
# a request no room for its own instructions. assay_db.catalog.MIN_LONG_PROMPT_TOKENS.
MIN_LONG_PROMPT_TOKENS = 10_000
BEDROCK_DAILY_SPEND_RANGE = (Decimal("0.01"), Decimal("100000"))
# The embedding model's own ID, as Bedrock names a foundation model: never an inference
# profile's (`us.`, `global.`). assay_db.catalog._MODEL_ID.
_EMBEDDING_MODEL_ID = re.compile(r"^(?!us\.)(?!global\.)[a-z0-9][a-z0-9.:-]{2,200}$")
MAX_MODEL_NAME = 100  # assay_db.catalog.MAX_NAME


def model_slug(name: str) -> str:
    """A model's name as part of a resource's name: its letters and digits in lower case,
    everything else a hyphen ("Example Model 4.5" is `example-model-4-5`)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _strict_tools(entry: dict[str, object], profile: str) -> bool:
    """`strictTools`: true or false, said for every entry. No default."""
    value = entry.get("strictTools")
    if not isinstance(value, bool):
        raise ValueError(
            f"aiModels strictTools of {profile!r} is not set: say true (a request to this "
            "model marks its tool strict) or false (it does not). There is no default"
        )
    return value


def _long_prompt_tokens(entry: dict[str, object], profile: str) -> int | None:
    """`longPromptTokens`: left out, or a whole number of prompt tokens."""
    value = entry.get("longPromptTokens")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < MIN_LONG_PROMPT_TOKENS:
        raise ValueError(
            f"aiModels longPromptTokens of {profile!r} must be a whole number of at least "
            f"{MIN_LONG_PROMPT_TOKENS} (the prompt tokens above which AWS charges the model "
            "a higher price), or left out"
        )
    return value


def _long_prices(entry: dict[str, object], profile: str, threshold: int | None) -> tuple[str, str]:
    """`longPromptPriceIn`, `longPromptPriceOut`: both or neither, and only for an entry
    that has `longPromptTokens`."""
    price_in = _price(entry, "longPromptPriceIn", profile)
    price_out = _price(entry, "longPromptPriceOut", profile)
    if bool(price_in) != bool(price_out):
        raise ValueError(
            f"aiModels longPromptPriceIn and longPromptPriceOut of {profile!r} go together"
        )
    if price_in and threshold is None:
        raise ValueError(f"aiModels long-prompt prices of {profile!r} need its longPromptTokens")
    return price_in, price_out


def _retired(entry: dict[str, object], profile: str) -> bool:
    """`retired`: left out, or true or false."""
    value = entry.get("retired")
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"aiModels retired of {profile!r} must be true or false")
    return value


def build_embedding(raw: object) -> EmbeddingModel:
    """`embeddingModel`: a name, a model ID and a price for a million input tokens."""
    if not isinstance(raw, dict):
        raise ValueError("embeddingModel must be an object with name, modelId and priceIn")
    name = " ".join(str(raw.get("name") or "").split())
    if not name or len(name) > MAX_MODEL_NAME:
        raise ValueError(f"embeddingModel name must be 1 to {MAX_MODEL_NAME} characters")
    model_id = str(raw.get("modelId") or "")
    if not _EMBEDDING_MODEL_ID.match(model_id):
        raise ValueError(
            "embeddingModel modelId must be the model's own ID, not an inference profile's"
        )
    return EmbeddingModel(
        name=name, model_id=model_id, price_in=_price(raw, "priceIn", model_id, "embeddingModel")
    )


def _price(entry: dict[str, object], key: str, profile: str, setting: str = "aiModels") -> str:
    """A price as text: blank (not set yet), or a number of zero or more."""
    raw = entry.get(key)
    text = "" if raw is None else str(raw).strip()
    if not text:
        return ""
    try:
        price = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{setting} {key} of {profile!r} must be a number") from None
    if not price.is_finite() or price < 0:
        raise ValueError(f"{setting} {key} of {profile!r} must be zero or more")
    return text


def build_models(
    raw_catalog: object,
    default_ingest: str,
    default_query: str,
    daily_spend_alarm: str | None = None,
    raw_embedding: object | None = None,
    default_summary: str | None = None,
) -> ModelsConfig:
    """Only `us.` inference profiles (section 2), and the defaults must be in the catalog.

    `daily_spend_alarm` (`bedrockDailySpendAlarm`) is required by `load_config`. Given, every
    model's two prices must be set, because each model's alarm multiplies its tokens by
    them. Each model has an alarm of its own, named after it, so every entry has a name and
    no two names read alike; the catalog's size is not limited by the alarms.

    `raw_embedding` (`embeddingModel`; stage 4a) is required by `load_config` too. It is no
    catalog entry of `aiModels`: it has no inference profile, and no tenant selects it. With
    the alarm, its price must be set as well."""
    embedding = None if raw_embedding is None else build_embedding(raw_embedding)
    if not isinstance(raw_catalog, list) or not raw_catalog:
        raise ValueError("aiModels must be a non-empty list")
    profiles: list[str] = []
    catalog: list[CatalogModel] = []
    slugs: list[str] = []
    for entry in raw_catalog:
        profile = str(entry.get("profileId", "")) if isinstance(entry, dict) else ""
        if not _PROFILE_ID.match(profile):
            raise ValueError(f"aiModels profileId {profile!r} must be a us. inference profile")
        profiles.append(profile)
        jobs = entry.get("jobs")
        if (
            not isinstance(jobs, list)
            or not jobs
            or len(set(jobs)) != len(jobs)
            or any(job not in MODEL_JOBS for job in jobs)
        ):
            raise ValueError(
                f"aiModels jobs of {profile!r} must be a list of {' and '.join(MODEL_JOBS)}"
            )
        if SUMMARY_JOB in jobs and QUERY_JOB not in jobs:
            # The API makes a summary's call with its own role, which may call the
            # catalog's query models and no other. A summary-only model needs that
            # permission widened first: the owner's decision, not a config entry's.
            raise ValueError(
                f"aiModels jobs of {profile!r}: a model with the {SUMMARY_JOB} job must also "
                f"have the {QUERY_JOB} job (the models the API may call)"
            )
        name = " ".join(str(entry.get("name") or "").split())
        if not name or len(name) > MAX_MODEL_NAME or not model_slug(name):
            raise ValueError(
                f"aiModels name of {profile!r} must be 1 to {MAX_MODEL_NAME} characters, "
                "with a letter or a digit"
            )
        slugs.append(model_slug(name))
        threshold = _long_prompt_tokens(entry, profile)
        long_in, long_out = _long_prices(entry, profile, threshold)
        catalog.append(
            CatalogModel(
                profile_id=profile,
                jobs=tuple(str(job) for job in jobs),
                price_in=_price(entry, "priceIn", profile),
                price_out=_price(entry, "priceOut", profile),
                name=name,
                strict_tools=_strict_tools(entry, profile),
                long_prompt_tokens=threshold,
                long_price_in=long_in,
                long_price_out=long_out,
                retired=_retired(entry, profile),
            )
        )
    if len(set(profiles)) != len(profiles):
        raise ValueError("aiModels lists a profileId twice")
    if len(set(slugs)) != len(slugs):
        # Each model's spend alarm is named after it.
        raise ValueError("aiModels has two names that read alike")
    for name, value in (
        ("defaultIngestModel", default_ingest),
        ("defaultQueryModel", default_query),
    ):
        if value not in profiles:
            raise ValueError(f"{name} must be one of the aiModels profile IDs")
    by_profile = {m.profile_id: m for m in catalog}
    if INGEST_JOB not in by_profile[default_ingest].jobs:
        raise ValueError("defaultIngestModel must be an aiModels entry with the ingest job")
    for name, value in (
        ("defaultIngestModel", default_ingest),
        ("defaultQueryModel", default_query),
    ):
        # A new tenant is never started on a model no tenant may select.
        if by_profile[value].retired:
            raise ValueError(f"{name} must not be an aiModels entry that says retired")
    summary_default = (default_summary or "").strip()
    if summary_default:
        entry = by_profile.get(summary_default)
        if entry is None:
            raise ValueError("defaultSummaryModel must be one of the aiModels profile IDs")
        if SUMMARY_JOB not in entry.jobs:
            raise ValueError("defaultSummaryModel must be an aiModels entry with the summary job")
        if entry.retired:
            raise ValueError("defaultSummaryModel must not be an aiModels entry that says retired")
    alarm = ""
    if daily_spend_alarm is not None:
        alarm = daily_spend_alarm.strip()
        try:
            dollars = Decimal(alarm)
        except InvalidOperation:
            raise ValueError("bedrockDailySpendAlarm must be a number of US dollars") from None
        low, high = BEDROCK_DAILY_SPEND_RANGE
        if not dollars.is_finite() or not low <= dollars <= high:
            raise ValueError(f"bedrockDailySpendAlarm must be between {low} and {high}")
        unpriced = [m.profile_id for m in catalog if not m.price_in or not m.price_out]
        if unpriced:
            raise ValueError(
                "bedrockDailySpendAlarm needs the priceIn and priceOut of every aiModels "
                f"entry; not set for: {', '.join(unpriced)}"
            )
        if embedding is not None and not embedding.price_in:
            raise ValueError(
                "bedrockDailySpendAlarm needs the priceIn of embeddingModel "
                f"({embedding.model_id}): US dollars per million input tokens"
            )
    if embedding is not None and embedding.model_id in profiles:
        raise ValueError("embeddingModel modelId is also an aiModels profileId")
    if embedding is not None and model_slug(embedding.name) in slugs:
        # Its spend alarm is named after it too.
        raise ValueError("embeddingModel name reads like an aiModels name")
    return ModelsConfig(
        default_ingest_model=default_ingest,
        default_query_model=default_query,
        default_summary_model=summary_default,
        catalog_profiles=tuple(profiles),
        catalog=tuple(catalog),
        bedrock_daily_spend_alarm=alarm,
        embedding=embedding,
    )


def isolation_tenant_ids(raw: str | None) -> tuple[str, ...]:
    """`isolationTenantIds` ("<id>,<id>") as tenant IDs in their one written form. Unset or
    blank: none. Anything that is not a UUID stops the preview."""
    parts = [part.strip() for part in (raw or "").split(",") if part.strip()]
    try:
        return tuple(str(uuid.UUID(part)) for part in parts)
    except ValueError:
        raise ValueError("isolationTenantIds must be tenant IDs separated by a comma") from None


def validate_tenancy(cfg: TenancyConfig) -> TenancyConfig:
    if not _ROLE_ARN.match(cfg.break_glass_principal_arn):
        raise ValueError("breakGlassPrincipalArn must be an IAM role ARN")
    if cfg.vector_dimensions not in VECTOR_DIMENSIONS:
        raise ValueError(f"vectorDimensions must be one of {VECTOR_DIMENSIONS}")
    if not cfg.default_tags:
        # The provisioning role's policy tells platform resources from new ones by a tag
        # that every platform resource carries.
        raise ValueError("aws:defaultTags must set at least one tag")
    ids = cfg.isolation_tenant_ids
    if ids and (len(ids) != 2 or ids[0] == ids[1]):
        raise ValueError("isolationTenantIds must hold two different tenant IDs")
    return cfg


def load_config() -> PlatformConfig:
    conf = pulumi.Config()
    default_tags = (pulumi.Config("aws").get_object("defaultTags") or {}).get("tags") or {}
    no_api_query_models_setting(conf.get_object("apiQueryModels"))
    no_prefix_domains({key: conf.get(key) for key in PREFIX_DOMAIN_KEYS})
    models = build_models(
        conf.require_object("aiModels"),
        conf.require("defaultIngestModel"),
        conf.require("defaultQueryModel"),
        conf.require("bedrockDailySpendAlarm"),
        conf.require_object("embeddingModel"),
        conf.get("defaultSummaryModel"),
    )
    dns = build_dns(
        hosted_zone=conf.require("hostedZone"),
        tenant_host=conf.require("tenantHost"),
        admin_host=conf.require("adminHost"),
    )
    cfg = PlatformConfig(
        region=pulumi.Config("aws").require("region"),
        name_prefix=f"assay-{pulumi.get_stack()}",
        dns=dns,
        sign_in=build_sign_in(
            dns,
            tenant_host=conf.require("tenantSignInHost"),
            platform_host=conf.require("platformSignInHost"),
        ),
        network=validate_network(
            NetworkConfig(
                vpc_cidr=conf.require("vpcCidr"),
                workload_az_id=conf.require("workloadAzId"),
                second_az_id=conf.require("secondAzId"),
            )
        ),
        database=validate_database(
            DatabaseConfig(
                engine_version=conf.require("dbEngineVersion"),
                database_name=conf.require("dbName"),
                min_acu=conf.require_float("dbMinAcu"),
                max_acu=conf.require_float("dbMaxAcu"),
                auto_pause_seconds=conf.require_int("dbAutoPauseSeconds"),
            )
        ),
        auth=AuthConfig(
            tenant_refresh_rotation=conf.get_bool("tenantRefreshTokenRotation"),
            platform_refresh_rotation=conf.get_bool("platformRefreshTokenRotation"),
            tenant_mfa_required=bool(conf.get_bool("tenantMfaRequired")),
        ),
        tenancy=validate_tenancy(
            TenancyConfig(
                break_glass_principal_arn=conf.require("breakGlassPrincipalArn"),
                vector_dimensions=conf.require_int("vectorDimensions"),
                isolation_tests=conf.get_bool("isolationTests") or False,
                scan_inbox_only=conf.get_bool("malwareScanInboxOnly") or False,
                default_tags={str(k): str(v) for k, v in default_tags.items()},
                isolation_tenant_ids=isolation_tenant_ids(conf.get("isolationTenantIds")),
            )
        ),
        alerts=validate_alerts(
            AlertsConfig(
                email=conf.require("alarmEmail"),
                security_notice_email=(conf.get("securityNoticeEmail") or "").strip(),
            )
        ),
        pipeline=validate_pipeline(
            PipelineConfig(
                worker_max_per_tenant=conf.require_int("workerMaxPerTenant"),
                scan_reserved_concurrency=conf.get_int("scanReservedConcurrency"),
                tss_reserved_concurrency=conf.get_int("tssReservedConcurrency"),
                stale_vector_removal=(conf.get("staleVectorRemoval") or "count").strip(),
            )
        ),
        text=validate_text(
            TextConfig(
                quality_threshold=conf.require("textQualityThreshold").strip(),
                max_pages=conf.require_int("textMaxPages"),
                textract_price_per_page=(conf.get("textractPricePerPage") or "").strip(),
                textract_daily_pages_alarm=conf.require_int("textractDailyPagesAlarm"),
            )
        ),
        extract=validate_extract(
            ExtractConfig(
                field_confidence_threshold=conf.require("fieldConfidenceThreshold").strip(),
                split_confidence_threshold=conf.require("splitConfidenceThreshold").strip(),
                attempt_cost_cap=conf.require("attemptCostCap").strip(),
                default_date_order=(conf.get("defaultDateOrder") or "").strip() or None,
                worker_timeout_minutes=conf.require_int("workerTimeoutMinutes"),
                worker_grant_minutes=conf.require_int("workerGrantMinutes"),
            )
        ),
        chunks=validate_chunks(
            ChunkConfig(
                target_chars=conf.require_int("chunkTargetChars"),
                max_chars=conf.require_int("chunkMaxChars"),
                overlap_chars=conf.require_int("chunkOverlapChars"),
                version=conf.require_int("chunkingVersion"),
            )
        ),
        api=validate_api(
            ApiConfig(
                review_many_max=conf.require_int("reviewManyMax"),
                query_profiles=models.query_profiles,
                question_cost_cap=question_cost_cap_setting(conf.get("questionCostCap")),
                analysis_default_profile=analysis_default_setting(
                    conf.get("defaultAnalysisModel"), models
                ),
                analysis_cost_cap=analysis_cost_cap_setting(conf.get("analysisCostCap")),
                summary_cost_cap=summary_cost_cap_setting(conf.get("summaryCostCap")),
            )
        ),
        edge=validate_edge(
            EdgeConfig(
                waf_rate_limit=conf.require_int("wafRateLimit"),
                portal_idle_minutes=conf.require_int("portalIdleTimeoutMinutes"),
            )
        ),
        models=models,
        sleeping=sleep_setting(
            sleep=conf.get_bool("sleep"),
            allowed=conf.get_bool("allowSleep"),
            stack=pulumi.get_stack(),
        ),
    )
    validate_api_query(cfg.api, cfg.models)
    return cfg
