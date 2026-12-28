"""The ingestion pipeline (BUILD_SPEC.md sections 4 and 8; build step 6).

    GuardDuty scan result ──EventBridge──> scan Lambda ──┐
    POST /batches/{id}/close (API) ──────────────────────┼──> ingest queue ──> starter Lambda
    sweeper Lambda (every 5 minutes) ────────────────────┘        │                 │
                                                       dead-letter queue    one execution per PDF
                                                                                    │
       pipeline state machine: fingerprint ──> claim ──> worker task ──> release
                                   │             │  ^        │
                                   │             └──┘ wait   └─> release ─┬─> failed (catch)
                                   └─> failed (catch)   (no slot; or the  └─> wait, claim again
                                                         task never ran)      (it never ran)

- **Scan Lambda** (`assay_workers.scan`): EventBridge invokes it for GuardDuty Malware
  Protection Object Scan Result events about tenant buckets. Lambda retries a failed event
  twice, then sends it to the scan dead-letter queue (as does EventBridge, if it cannot
  deliver it). Both dead-letter queues raise an alarm when anything arrives.
- **Ingest queue**: one job per eligible PDF (IDs only). TLS only; only the API, the scan
  Lambda and the sweeper may send (its policy and the `sqs` endpoint's policy). A job that
  fails five times stays in its dead-letter queue.
- **Starter** (`assay_workers.starter`): reads the queue and starts one execution per
  document, named after it, through the `states` endpoint. A suspended tenant's documents
  are held (owner decision 19).
- **State machine**: Standard, logging errors only and never execution data. Its Lambda steps
  run in the step Lambda (`assay_workers.steps`); any failure goes to the `failed` step,
  which marks the document failed with a short code, and the execution fails (alarmed).
- **Worker task** (`assay_workers.worker`, second half of build step 6): one Fargate task per
  document's attempt, started by the state machine with `ecs:runTask.sync`. It is the only
  part of the pipeline that opens a PDF, and it does so in a sandbox child
  (`assay_workers.sandbox`). The `claim` step first takes one of the tenant's worker slots
  and creates the attempt grant, whose one-time token the state machine passes to that one
  task; `release` ends the grant afterwards. A task that never started (no Fargate capacity,
  for example) is not the document's failure: the state machine waits and claims again.
- **Sweeper** (`assay_workers.sweeper`), every five minutes (EventBridge Scheduler).

Every function runs in the VPC as database role `app_tenant` and reaches the TSS through
the `execute-api` endpoint with its own caller name and access (`TssCaller`): the scan
Lambda, the step Lambda and the sweeper get `PIPELINE` only; the starter is no TSS caller.
No function has any S3, KMS or AI-service permission of its own: object access is through
TSS-issued tenant credentials only. Each function's ERROR lines raise an alarm (an
unregistered scan key, a scan that never arrived, a job that could not be queued), as do
Lambda errors.

The worker task's role has even less (owner conditions A and B, 2026-11-24). It may connect
to the database as `app_worker` only, whose sessions see one document while its grant is
live, and call the TSS's `/resolve-worker` route only, which issues credentials for that one
document's keys. It has no S3, KMS or queue permission. Since stage 2 it has one AI-service
permission: Textract `DetectDocumentText`, only through the VPC's Textract endpoint, whose
policy admits this one role and that one action. The operation takes a page's picture as
bytes and reads nothing stored. Since stage 3a it has a second: Bedrock `InvokeModel` (which
is what Converse is authorized as), on the catalog's ingest inference profiles and on those
profiles' models in the Regions each profile lists, only through the VPC's `bedrock-runtime`
endpoint, whose policy admits this one role, that one action and those resources. In stage
3a only the isolation probe calls it, with a fixed prompt: no tenant content. Since stage 4a
the same action also reaches one more resource, the embedding model in this Region, named by
its model ID (it has no inference profile: BUILD_SPEC.md section 2), again only through that
endpoint; in stage 4a only the isolation probe calls it, with a fixed sentence. Its container runs
as root with every capability dropped except SETUID, SETGID and KILL, which starting and
stopping the sandbox child as another user needs, on a read-only root filesystem.

**The grant's token is visible** in three places, to principals that can read them: the
execution's history (Step Functions keeps the state), the task's description (the container
overrides), and CloudTrail (the `RunTask` request parameters). This is accepted (owner,
2026-11-24): the token is useless without the worker task's role, which alone may present it
to the TSS or sign in as `app_worker`, and it is dead when the attempt ends (`release`) or
the grant expires. The state machine's own log still records no execution data.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pulumi
import pulumi_aws as aws

from assay_infra.api import _ecs_tasks_trust, execution_role_policy
from assay_infra.config import (
    CatalogModel,
    ChunkConfig,
    EmbeddingModel,
    model_slug,
    schedule_state,
)
from assay_infra.database import Database, db_user_arn
from assay_infra.images import WORKSPACE_MANIFESTS, ContainerImage
from assay_infra.network import Network
from assay_infra.tss import VPC_NETWORK_INTERFACE_STATEMENT, _service_trust

APP_TENANT_DB_USER = "app_tenant"  # assay_db.roles.APP_TENANT

DOCKERFILE = "workers/lambda.Dockerfile"
IMAGE_TREES = ("db/assay_db", "schemas/assay_schemas", "tss/assay_tss", "workers/assay_workers")

# The TSS caller names (source identities `<service>.<job>`), assay_workers.*.SERVICE.
SCAN_SERVICE = "scan"
STEPS_SERVICE = "pipeline"
SWEEPER_SERVICE = "sweeper"
# The function that records scan verdicts for cases buckets (temporary packages).
CASES_SERVICE = "cases"
# The worker task: `/resolve-worker` only (assay_tss.service.Resolver.resolve_worker).
WORKER_SERVICE = "worker"

# --- The worker task (build step 6, second half) -------------------------------------------
WORKER_DB_USER = "app_worker"  # assay_db.roles.APP_WORKER
WORKER_DOCKERFILE = "workers/worker.Dockerfile"
WORKER_CONTAINER = "worker"
# What the worker task is started with to read a draft package, in place of a document
# (`WORKER_COMMAND`; assay_workers.worker.__main__).
PACKAGE_COMMAND = "package"
# Root, on purpose (workers/worker.Dockerfile): the task's main process starts each sandbox
# child as another user. Its capabilities are cut to the three below.
WORKER_USER = "0:0"
WORKER_CPU = "1024"
WORKER_MEMORY = "4096"
WORK_VOLUME = "work"
WORK_DIR = "/work"  # workers/worker.Dockerfile
# How long one worker task may run, and how long its attempt grant lasts (owner's decision
# 3, 2026-11-28: 60 minutes and 70). Both come from stack config (`workerTimeoutMinutes`,
# `workerGrantMinutes`); these are what the component uses when it is given neither.
WORKER_TIMEOUT_SECONDS = 3600
# A grant lasts as long as its task may, plus the time a task takes to start.
WORKER_GRANT_SECONDS = WORKER_TIMEOUT_SECONDS + 600
# What the task's main process keeps: to switch a child to the sandbox user and group, and
# to stop it. Fargate cannot add capabilities, so "drop ALL, add three" is not available:
# every other capability is dropped by name.
WORKER_CAPABILITIES = frozenset({"SETUID", "SETGID", "KILL"})
ALL_CAPABILITIES = (
    "AUDIT_CONTROL",
    "AUDIT_WRITE",
    "BLOCK_SUSPEND",
    "CHOWN",
    "DAC_OVERRIDE",
    "DAC_READ_SEARCH",
    "FOWNER",
    "FSETID",
    "IPC_LOCK",
    "IPC_OWNER",
    "KILL",
    "LEASE",
    "LINUX_IMMUTABLE",
    "MAC_ADMIN",
    "MAC_OVERRIDE",
    "MKNOD",
    "NET_ADMIN",
    "NET_BIND_SERVICE",
    "NET_BROADCAST",
    "NET_RAW",
    "SETFCAP",
    "SETGID",
    "SETPCAP",
    "SETUID",
    "SYS_ADMIN",
    "SYS_BOOT",
    "SYS_CHROOT",
    "SYS_MODULE",
    "SYS_NICE",
    "SYS_PACCT",
    "SYS_PTRACE",
    "SYS_RAWIO",
    "SYS_RESOURCE",
    "SYS_TIME",
    "SYS_TTY_CONFIG",
    "SYSLOG",
    "WAKE_ALARM",
)
DROPPED_CAPABILITIES = tuple(c for c in ALL_CAPABILITIES if c not in WORKER_CAPABILITIES)
# What the task reads from its environment. The document, attempt and token are not here:
# Step Functions passes those to each task as overrides.
WORKER_VARIABLES = (
    "AWS_REGION",
    "NAME_PREFIX",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "TSS_ENDPOINT_URL",
    # Step 5 (stage 2), all from stack config: the quality threshold, the page limit and
    # what a Textract page costs. The task does not start without them.
    "TEXT_QUALITY_THRESHOLD",
    "TEXT_MAX_PAGES",
    "TEXTRACT_PRICE_PER_PAGE",
    # Steps 6 to 8 (stage 3b), all from stack config: the two confidence thresholds and the
    # cost cap per attempt, in US dollars.
    "FIELD_CONFIDENCE_THRESHOLD",
    "SPLIT_CONFIDENCE_THRESHOLD",
    "ATTEMPT_COST_CAP",
    # Stage 4a, from stack config (`vectorDimensions`): the size of every tenant's vector
    # index, which an embedding is asked for in.
    "VECTOR_DIMENSIONS",
    # Step 10 (stage 4b), all from stack config: the three chunk sizes, in characters, and
    # the chunking's version, which every `chunks` row records.
    "CHUNK_TARGET_CHARS",
    "CHUNK_MAX_CHARS",
    "CHUNK_OVERLAP_CHARS",
    "CHUNKING_VERSION",
)
# The spend guard reads Textract's own count of successful calls. Each call is one page.
TEXTRACT_NAMESPACE = "AWS/Textract"
TEXTRACT_CALLS_METRIC = "SuccessfulRequestCount"
TEXTRACT_OPERATION = "DetectDocumentText"
DAY_SECONDS = 86400
# The Bedrock spend guard reads Bedrock's own token counts, which it publishes per model ID
# as called: for a call through an inference profile, the profile's ID.
BEDROCK_NAMESPACE = "AWS/Bedrock"
BEDROCK_TOKENS_IN = "InputTokenCount"
BEDROCK_TOKENS_OUT = "OutputTokenCount"
BEDROCK_MODEL_DIMENSION = "ModelId"
# Catalog prices are US dollars per million tokens.
TOKENS_PER_PRICE = 1_000_000
# How long a document waits before it asks again for a worker slot, or for Fargate capacity.
SLOT_WAIT_SECONDS = 30
CAPACITY_WAIT_SECONDS = 60
# One execution may wait for a slot or for capacity for this long. A Standard execution
# keeps at most 25,000 history events; at about 13 a wait this stays well inside it.
EXECUTION_TIMEOUT_SECONDS = 12 * 3600

LOG_RETENTION_DAYS = 30
METRIC_NAMESPACE = "Assay/Pipeline"
# The worker's line for each call it was billed for (`assay_workers.worker.billed`), and
# the number in it: the call's cost in US dollars. A test holds the two to the worker's.
BILLED_CALL_LINES = '{ $.message = "billed call" }'
BILLED_CALL_COST = "$.cost"
WORKER_SPEND_METRIC = "worker-billed-cost"
# Lambda's JSON log format puts the level in `level`.
ERROR_LINES = '{ $.level = "ERROR" }'
DLQ_RETENTION_SECONDS = 14 * 24 * 3600
MAX_RECEIVES = 5
SWEEP_SCHEDULE = "rate(5 minutes)"
# GuardDuty's event for Malware Protection for S3.
SCAN_EVENT_SOURCE = "aws.guardduty"
SCAN_EVENT_DETAIL_TYPE = "GuardDuty Malware Protection Object Scan Result"

SEND_ACTIONS = ("sqs:SendMessage",)
CONSUME_ACTIONS = (
    "sqs:ReceiveMessage",
    "sqs:DeleteMessage",
    "sqs:ChangeMessageVisibility",
    "sqs:GetQueueAttributes",
)


@dataclass(frozen=True)
class FunctionSpec:
    handler: str
    description: str
    memory: int
    timeout: int
    # /tmp, in MB. The step Lambda downloads a PDF of up to 100 MB there.
    ephemeral: int = 512


FUNCTIONS: Mapping[str, FunctionSpec] = {
    "scan": FunctionSpec(
        "assay_workers.scan.handler", "Record GuardDuty scan results for uploads", 512, 60
    ),
    "starter": FunctionSpec(
        "assay_workers.starter.handler", "Start one pipeline execution per eligible PDF", 256, 30
    ),
    "steps": FunctionSpec(
        "assay_workers.steps.handler",
        "Pipeline steps: fingerprint (step 4) and the failure handler",
        2048,
        300,
        ephemeral=1024,
    ),
    "sweeper": FunctionSpec(
        "assay_workers.sweeper.handler",
        "Close stale batches, time out scans, queue unstarted documents",
        512,
        240,
    ),
    # Temporary packages, slice 2 (owner, 2026-12-27): a function of its own for the
    # scan verdicts of cases buckets. It reads no object.
    "cases": FunctionSpec(
        "assay_workers.cases.handler",
        "Record scan verdicts for draft packages; remove a refused package's files",
        512,
        120,
    ),
}
# AWS recommends a visibility timeout of six times the function's timeout for SQS sources.
INGEST_VISIBILITY_SECONDS = 6 * FUNCTIONS["starter"].timeout


def _json(document: object) -> str:
    return json.dumps(document, separators=(",", ":"))


@dataclass(frozen=True)
class PipelineRoles:
    """Created before the TSS, which names each of them as a caller."""

    scan: aws.iam.Role
    starter: aws.iam.Role
    steps: aws.iam.Role
    sweeper: aws.iam.Role
    # The worker task's role: the only caller of the TSS's /resolve-worker route.
    worker: aws.iam.Role
    # The function that records scan verdicts for cases buckets (temporary packages).
    cases: aws.iam.Role

    def by_function(self) -> dict[str, aws.iam.Role]:
        return {
            "scan": self.scan,
            "starter": self.starter,
            "steps": self.steps,
            "sweeper": self.sweeper,
            "cases": self.cases,
        }


def pipeline_roles(name: str, account_id: pulumi.Input[str], region: str) -> PipelineRoles:
    account = pulumi.Output.from_input(account_id)
    trust = account.apply(lambda acct: _service_trust("lambda.amazonaws.com", acct))

    def role(function: str, description: str) -> aws.iam.Role:
        return aws.iam.Role(
            f"{name}-{function}-role", description=description, assume_role_policy=trust
        )

    return PipelineRoles(
        scan=role("scan", "Pipeline scan results: record them, quarantine infected uploads"),
        starter=role("starter", "Pipeline starter: one execution per eligible document"),
        steps=role("steps", "Pipeline steps: fingerprint and failure handling"),
        sweeper=role("sweeper", "Pipeline sweeper: stale batches, overdue scans, requeues"),
        worker=aws.iam.Role(
            f"{name}-worker-task-role",
            description="Pipeline worker task: one document per task, bound to its grant",
            assume_role_policy=account.apply(lambda acct: _ecs_tasks_trust(acct, region)),
        ),
        cases=role("cases", "Draft packages: record scan verdicts, remove refused files"),
    )


# The one Textract operation: synchronous, one page a call, the page's picture as bytes.
TEXTRACT_ACTION = "textract:DetectDocumentText"


def textract_statement(sid: str, textract_endpoint: str) -> dict[str, object]:
    """`DetectDocumentText`, and only through the VPC's Textract endpoint.

    Textract has no resource-level permissions, so the resource is `*`: the operation reads
    nothing stored, only the bytes in the request. The condition ties the permission to the
    endpoint, whose own policy says who may use it; credentials taken out of the VPC could
    not call Textract with it.
    """
    return {
        "Sid": sid,
        "Effect": "Allow",
        "Action": TEXTRACT_ACTION,
        "Resource": "*",
        "Condition": {"StringEquals": {"aws:SourceVpce": textract_endpoint}},
    }


# The one Bedrock action. Converse is authorized as InvokeModel; its streaming form is
# another action (InvokeModelWithResponseStream), which nothing here allows.
BEDROCK_ACTION = "bedrock:InvokeModel"
# The condition key that ties a model in a destination Region to the profile it was called
# through: without it the statement would allow calling the model directly.
BEDROCK_PROFILE_KEY = "bedrock:InferenceProfileArn"
_PROFILE_ARN = re.compile(
    r"arn:aws:bedrock:(?P<region>[a-z0-9-]+):\d{12}:inference-profile/(?P<id>us\.[A-Za-z0-9.:-]+)"
)
_MODEL_ARN = re.compile(r"arn:aws:bedrock:[a-z0-9-]+::foundation-model/[A-Za-z0-9.:-]+")


class BedrockProfileError(ValueError):
    """What Bedrock listed for a profile is not what the program may put in a policy. Fails
    the preview."""


@dataclass(frozen=True)
class BedrockProfile:
    """A `us.` inference profile as Bedrock itself lists it: its ARN in this Region, and the
    ARN of its model in each Region the profile may route a call to. Read at `pulumi up`
    (`aws.bedrock.get_inference_profile`) for each profile ID in stack config: no model ID
    and no Region list is written in code."""

    arn: str
    model_arns: tuple[str, ...]


def bedrock_profile(
    *, profile_id: str, region: str, arn: str, model_arns: Sequence[str]
) -> BedrockProfile:
    """Bedrock's listing of one configured profile, checked before it reaches a policy: the
    profile is the one asked for, in this Region; every model is a foundation model named in
    full (no wildcard); and there is at least one."""
    found = _PROFILE_ARN.fullmatch(arn)
    if found is None or found["region"] != region or found["id"] != profile_id:
        raise BedrockProfileError(
            f"Bedrock's listing of {profile_id!r} is not that profile in {region}"
        )
    models = tuple(sorted(set(model_arns)))
    if not models or any(_MODEL_ARN.fullmatch(model) is None for model in models):
        raise BedrockProfileError(f"Bedrock lists no usable models for {profile_id!r}")
    return BedrockProfile(arn=arn, model_arns=models)


def bedrock_statements(
    sid: str, profiles: Sequence[BedrockProfile], bedrock_endpoint: str
) -> list[dict[str, object]]:
    """`InvokeModel` on the catalog's ingest profiles and nothing else of Bedrock (owner,
    2026-11-28, P1 to P3).

    - One statement for the profiles themselves, in this Region.
    - One statement a profile for its models in the Regions it lists, which Bedrock
      authorizes as well when it routes a call. Each holds only when the call came through
      that profile (`bedrock:InferenceProfileArn`), so no model can be called directly.
    - Every statement holds only through the VPC's `bedrock-runtime` endpoint, whose own
      policy says who may use it.

    The streaming call, any other model, a `global.` profile and every other Bedrock action
    are outside it.
    """
    if not profiles:
        raise BedrockProfileError("no ingest profile: the catalog has no ingest model")
    ordered = sorted(profiles, key=lambda profile: profile.arn)
    through_endpoint = {"aws:SourceVpce": bedrock_endpoint}
    statements: list[dict[str, object]] = [
        {
            "Sid": f"{sid}ThroughProfiles",
            "Effect": "Allow",
            "Action": BEDROCK_ACTION,
            "Resource": [profile.arn for profile in ordered],
            "Condition": {"StringEquals": dict(through_endpoint)},
        }
    ]
    for number, profile in enumerate(ordered, start=1):
        statements.append(
            {
                "Sid": f"{sid}InRegionsOfProfile{number}",
                "Effect": "Allow",
                "Action": BEDROCK_ACTION,
                "Resource": list(profile.model_arns),
                "Condition": {
                    "StringEquals": {**through_endpoint, BEDROCK_PROFILE_KEY: profile.arn}
                },
            }
        )
    return statements


def embedding_model_arn(*, model_id: str, region: str, arn: str) -> str:
    """Bedrock's listing of the configured embedding model, checked before it reaches a
    policy: it is that foundation model, in this Region, named in full. Read at `pulumi up`
    (`aws.bedrockfoundation.get_model`) for the model ID in stack config: no model ID is
    written in code."""
    expected = f"arn:aws:bedrock:{region}::foundation-model/{model_id}"
    if arn != expected or _MODEL_ARN.fullmatch(arn) is None:
        raise BedrockProfileError(
            f"Bedrock's listing of {model_id!r} is not that foundation model in {region}"
        )
    return arn


def embedding_statement(sid: str, embedding_model: str, bedrock_endpoint: str) -> dict[str, object]:
    """`InvokeModel` on the embedding model in this Region, named by its model ID (owner,
    2026-11-30, P1). It has no inference profile, so there is nothing to route: the call is
    served where it is made. Only through the VPC's `bedrock-runtime` endpoint, like every
    other Bedrock statement here. The streaming call is another action, and the same model in
    any other Region another resource: neither is allowed."""
    if _MODEL_ARN.fullmatch(embedding_model) is None:
        raise BedrockProfileError("the embedding model is not a foundation model named in full")
    return {
        "Sid": sid,
        "Effect": "Allow",
        "Action": BEDROCK_ACTION,
        "Resource": embedding_model,
        "Condition": {"StringEquals": {"aws:SourceVpce": bedrock_endpoint}},
    }


def worker_role_policy(
    *,
    db_user: str,
    textract_endpoint: str,
    bedrock_endpoint: str,
    bedrock_profiles: Sequence[BedrockProfile],
    embedding_model: str | None = None,
) -> str:
    """The worker task's own permissions: sign in to the database as `app_worker`, have
    Textract read a page's picture (stage 2), call the catalog's ingest models through
    their inference profiles (stage 3a), and call the embedding model (stage 4a;
    `embedding_model` is its ARN, which the program always gives). Its one TSS route is
    granted by TenantStorage; it has no S3, S3 Vectors, KMS or queue permission."""
    embedding = (
        []
        if embedding_model is None
        else [embedding_statement("CallEmbeddingModel", embedding_model, bedrock_endpoint)]
    )
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "ConnectAsAppWorker",
                    "Effect": "Allow",
                    "Action": "rds-db:connect",
                    "Resource": db_user,
                },
                textract_statement("ReadPagesWithTextract", textract_endpoint),
                *bedrock_statements("CallIngestModels", bedrock_profiles, bedrock_endpoint),
                *embedding,
            ],
        }
    )


def bedrock_endpoint_policy(
    *,
    worker_role: str,
    profiles: Sequence[BedrockProfile],
    embedding_model: str | None = None,
    api_role: str | None = None,
    query_profiles: Sequence[BedrockProfile] = (),
) -> str:
    """Through the VPC's `bedrock-runtime` endpoint: one role, one action, the catalog's
    ingest profiles and their models (owner, 2026-11-28, P5). The endpoint had the default
    allow-everything policy since build step 2; nothing in the VPC called it.

    Since stage 4a (owner, 2026-11-30, P3) it admits one more resource for the same role and
    action: the embedding model in this Region (`embedding_model`, its ARN, which the program
    always gives), in a statement of its own."""
    if not profiles:
        raise BedrockProfileError("no ingest profile: the catalog has no ingest model")
    resources = sorted(
        {profile.arn for profile in profiles}
        | {model for profile in profiles for model in profile.model_arns}
    )
    by_the_worker = {"ArnEquals": {"aws:PrincipalArn": worker_role}}
    statements: list[dict[str, object]] = [
        {
            "Sid": "WorkerTaskCallsIngestModels",
            "Effect": "Allow",
            "Principal": "*",
            "Action": BEDROCK_ACTION,
            "Resource": resources,
            "Condition": by_the_worker,
        }
    ]
    if embedding_model is not None:
        if _MODEL_ARN.fullmatch(embedding_model) is None:
            raise BedrockProfileError("the embedding model is not a foundation model named in full")
        statements.append(
            {
                "Sid": "WorkerTaskCallsEmbeddingModel",
                "Effect": "Allow",
                "Principal": "*",
                "Action": BEDROCK_ACTION,
                "Resource": embedding_model,
                "Condition": by_the_worker,
            }
        )
    # Since 2026-12-07 (owner): the API task role, the same one action, its query profiles
    # and their models, and the embedding model; in statements of its own. The endpoint then
    # admits exactly two roles.
    if api_role is not None:
        if not query_profiles or embedding_model is None:
            raise BedrockProfileError(
                "the API's statements need its query profiles and the embedding model"
            )
        by_the_api = {"ArnEquals": {"aws:PrincipalArn": api_role}}
        statements.append(
            {
                "Sid": "ApiTaskCallsQueryModels",
                "Effect": "Allow",
                "Principal": "*",
                "Action": BEDROCK_ACTION,
                "Resource": sorted(
                    {profile.arn for profile in query_profiles}
                    | {model for profile in query_profiles for model in profile.model_arns}
                ),
                "Condition": by_the_api,
            }
        )
        statements.append(
            {
                "Sid": "ApiTaskCallsEmbeddingModel",
                "Effect": "Allow",
                "Principal": "*",
                "Action": BEDROCK_ACTION,
                "Resource": embedding_model,
                "Condition": by_the_api,
            }
        )
    return _json({"Version": "2012-10-17", "Statement": statements})


def bedrock_spend_metrics(
    models: Sequence[CatalogModel], embedding: EmbeddingModel | None = None
) -> tuple[list[tuple[str, str, str]], str]:
    """A spend alarm's inputs: each catalog model's tokens in and out as (query ID, metric
    name, profile ID), and the expression that prices them, in US dollars. The embedding
    model (stage 4a) adds its tokens in, under its model ID: an embedding has no output
    tokens.

    `FILL(..., 0)`: a math expression has no value for a period in which any of its metrics
    has no data point, and a model nobody called has none.
    """
    metrics: list[tuple[str, str, str]] = []
    terms: list[str] = []
    for number, model in enumerate(models):
        for name, metric, price in (
            (f"tokens_in_{number}", BEDROCK_TOKENS_IN, model.price_in),
            (f"tokens_out_{number}", BEDROCK_TOKENS_OUT, model.price_out),
        ):
            metrics.append((name, metric, model.profile_id))
            terms.append(f"FILL({name}, 0) * {price}")
    if embedding is not None:
        metrics.append(("tokens_in_embedding", BEDROCK_TOKENS_IN, embedding.model_id))
        terms.append(f"FILL(tokens_in_embedding, 0) * {embedding.price_in}")
    return metrics, f"({' + '.join(terms)}) / {TOKENS_PER_PRICE}"


@dataclass(frozen=True)
class SpendAlarm:
    """One model's spend alarm: what its name ends with, the model as a sentence names it,
    its metrics as (query ID, metric name, the ID the model is called by) and the expression
    that prices them, in US dollars."""

    slug: str
    label: str
    metrics: tuple[tuple[str, str, str], ...]
    expression: str


def bedrock_spend_alarms(
    models: Sequence[CatalogModel], embedding: EmbeddingModel | None = None
) -> list[SpendAlarm]:
    """One alarm for each catalog model, and one for the embedding model (owner, 2026-12-04).
    Each prices its own model's tokens: two metrics a chat model, one for the embedding
    model. So no alarm comes near the ten metrics an alarm on an expression may read,
    however many models the catalog has."""
    alarms: list[SpendAlarm] = []
    for model in models:
        metrics, expression = bedrock_spend_metrics([model])
        alarms.append(
            SpendAlarm(
                slug=model_slug(model.name),
                label=model.name,
                metrics=tuple(metrics),
                expression=expression,
            )
        )
    if embedding is not None:
        metrics, expression = bedrock_spend_metrics([], embedding)
        alarms.append(
            SpendAlarm(
                slug=model_slug(embedding.name),
                label=embedding.name,
                metrics=tuple(metrics),
                expression=expression,
            )
        )
    slugs = [alarm.slug for alarm in alarms]
    if not all(slugs) or len(set(slugs)) != len(slugs):
        raise ValueError("two models' spend alarms would have the same name")
    return alarms


def textract_endpoint_policy(*, worker_role: str) -> str:
    """Through the VPC's Textract endpoint: one role, one action. The endpoint had the default
    allow-everything policy since build step 2; nothing called it."""
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "WorkerTaskReadsPages",
                    "Effect": "Allow",
                    "Principal": "*",
                    "Action": TEXTRACT_ACTION,
                    "Resource": "*",
                    "Condition": {"ArnEquals": {"aws:PrincipalArn": worker_role}},
                }
            ],
        }
    )


class WorkerEnvironmentError(ValueError):
    """The worker task would start without what it needs. Fails the preview."""


def worker_container_definitions(
    *, image: str, log_group: str, region: str, environment: Mapping[str, str]
) -> str:
    """Written exactly as ECS stores a container definition (see assay_infra.api)."""
    missing = [name for name in WORKER_VARIABLES if not environment.get(name)]
    if missing:
        raise WorkerEnvironmentError(f"worker task environment lacks {', '.join(missing)}")
    return json.dumps(
        [
            {
                "name": WORKER_CONTAINER,
                "image": image,
                "cpu": 0,
                "essential": True,
                "user": WORKER_USER,
                "readonlyRootFilesystem": True,
                "privileged": False,
                "portMappings": [],
                "environment": [{"name": k, "value": v} for k, v in sorted(environment.items())],
                "linuxParameters": {
                    "capabilities": {"add": [], "drop": list(DROPPED_CAPABILITIES)}
                },
                # The task's only writable directory: the PDF being inspected.
                "mountPoints": [
                    {"sourceVolume": WORK_VOLUME, "containerPath": WORK_DIR, "readOnly": False}
                ],
                "volumesFrom": [],
                "systemControls": [],
                "logConfiguration": {
                    "logDriver": "awslogs",
                    "options": {
                        "awslogs-group": log_group,
                        "awslogs-region": region,
                        "awslogs-stream-prefix": WORKER_CONTAINER,
                        "mode": "non-blocking",
                    },
                },
            }
        ],
        sort_keys=True,
    )


def _logs(log_group: str) -> dict[str, object]:
    return {
        "Sid": "Logs",
        "Effect": "Allow",
        "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": f"{log_group}:*",
    }


def _db(db_user: str) -> dict[str, object]:
    return {
        "Sid": "ConnectAsAppTenant",
        "Effect": "Allow",
        "Action": "rds-db:connect",
        "Resource": db_user,
    }


def function_role_policy(
    function: str,
    *,
    log_group: str,
    db_user: str,
    ingest_queue: str,
    scan_dlq: str,
    state_machine: str,
    security_topic: str,
    notices_key: str,
    region: str,
    # The cases function's own dead-letter queue. Needed for that function only.
    cases_dlq: str = "",
    # The state machine that reads a ready draft package. For the starter only.
    package_state_machine: str = "",
) -> str:
    """Each function's own permissions. The TSS invoke grant is added by TenantStorage."""
    statements: list[dict[str, object]] = [
        _logs(log_group),
        dict(VPC_NETWORK_INTERFACE_STATEMENT),
        _db(db_user),
    ]
    # The cases function since 2026-12-28 (owner): the read of a package it has just made
    # ready. Its job is two IDs, checked against the database by the starter and the claim.
    if function in ("scan", "sweeper", "cases"):
        statements.append(
            {
                "Sid": "QueueIngestJobs",
                "Effect": "Allow",
                "Action": list(SEND_ACTIONS),
                "Resource": ingest_queue,
            }
        )
    if function in ("scan", "cases"):
        # Lambda's on-failure destination sends with the function's own role. Each of
        # the two has a dead-letter queue of its own and may send to no other.
        statements.append(
            {
                "Sid": "FailedEventsToTheDeadLetterQueue",
                "Effect": "Allow",
                "Action": list(SEND_ACTIONS),
                "Resource": scan_dlq if function == "scan" else cases_dlq,
            }
        )
        # The quarantine notice (owner decision 4, second half): publish to the one
        # security-notice topic, and use its key only through SNS, which encrypts the
        # message with it. The role cannot call KMS with this key itself.
        statements += [
            {
                "Sid": "PublishSecurityNotices",
                "Effect": "Allow",
                "Action": "sns:Publish",
                "Resource": security_topic,
            },
            {
                "Sid": "NoticeKeyThroughSnsOnly",
                "Effect": "Allow",
                "Action": ["kms:GenerateDataKey*", "kms:Decrypt"],
                "Resource": notices_key,
                "Condition": {"StringEquals": {"kms:ViaService": f"sns.{region}.amazonaws.com"}},
            },
        ]
    if function == "starter":
        statements += [
            {
                "Sid": "ConsumeIngestJobs",
                "Effect": "Allow",
                "Action": list(CONSUME_ACTIONS),
                "Resource": ingest_queue,
            },
            {
                "Sid": "StartDocumentIngestion",
                "Effect": "Allow",
                "Action": "states:StartExecution",
                "Resource": state_machine,
            },
        ]
        if package_state_machine:
            # Temporary packages, slice 3: the read of a ready draft package is an
            # execution of a state machine of its own, started by the same function.
            statements.append(
                {
                    "Sid": "StartPackageReads",
                    "Effect": "Allow",
                    "Action": "states:StartExecution",
                    "Resource": package_state_machine,
                }
            )
    return _json({"Version": "2012-10-17", "Statement": statements})


def _role_policy(function: str, values: dict[str, str]) -> str:
    return function_role_policy(function, **values)


def ingest_queue_policy(*, queue: str, senders: list[str]) -> str:
    """Only the named senders may send. TLS only."""
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "OnlyNamedSenders",
                    "Effect": "Deny",
                    "Principal": "*",
                    "Action": list(SEND_ACTIONS),
                    "Resource": queue,
                    "Condition": {"ArnNotEquals": {"aws:PrincipalArn": sorted(senders)}},
                },
                {
                    "Sid": "DenyInsecureTransport",
                    "Effect": "Deny",
                    "Principal": "*",
                    "Action": "sqs:*",
                    "Resource": queue,
                    "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                },
            ],
        }
    )


def scan_dlq_policy(*, queue: str, rule: str) -> str:
    """EventBridge may put events it could not deliver here, for this rule only. TLS only."""
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "EventBridgeDeadLetters",
                    "Effect": "Allow",
                    "Principal": {"Service": "events.amazonaws.com"},
                    "Action": list(SEND_ACTIONS),
                    "Resource": queue,
                    "Condition": {"ArnEquals": {"aws:SourceArn": rule}},
                },
                {
                    "Sid": "DenyInsecureTransport",
                    "Effect": "Deny",
                    "Principal": "*",
                    "Action": "sqs:*",
                    "Resource": queue,
                    "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                },
            ],
        }
    )


def cases_event_pattern(name_prefix: str) -> str:
    """Scan results for cases buckets (`<prefix>-c-...`) only: a draft package's files."""
    return _json(
        {
            "source": [SCAN_EVENT_SOURCE],
            "detail-type": [SCAN_EVENT_DETAIL_TYPE],
            "detail": {"s3ObjectDetails": {"bucketName": [{"prefix": f"{name_prefix}-c-"}]}},
        }
    )


def scan_event_pattern(name_prefix: str) -> str:
    """Scan results for tenant buckets (`<prefix>-t-...`) only."""
    return _json(
        {
            "source": [SCAN_EVENT_SOURCE],
            "detail-type": [SCAN_EVENT_DETAIL_TYPE],
            "detail": {"s3ObjectDetails": {"bucketName": [{"prefix": f"{name_prefix}-t-"}]}},
        }
    )


# Lambda's own transient errors: always worth retrying.
LAMBDA_RETRY: dict[str, object] = {
    "ErrorEquals": [
        "Lambda.ServiceException",
        "Lambda.AWSLambdaException",
        "Lambda.SdkClientException",
        "Lambda.TooManyRequestsException",
    ],
    "IntervalSeconds": 5,
    "MaxAttempts": 4,
    "BackoffRate": 2,
}
# The step's own errors (the database resuming, S3, the TSS): twice more, then fail.
STEP_RETRY: dict[str, object] = {
    "ErrorEquals": ["States.TaskFailed"],
    "IntervalSeconds": 30,
    "MaxAttempts": 2,
    "BackoffRate": 2,
}


# The RunTask call itself failing (throttling, a service error): tried again here. A task
# that was accepted and then never ran is handled after the catch, by `release`.
ECS_RETRY: dict[str, object] = {
    "ErrorEquals": ["ECS.AmazonECSException", "ECS.ServerException", "ECS.ThrottlingException"],
    "IntervalSeconds": 30,
    "MaxAttempts": 6,
    "BackoffRate": 2,
    "MaxDelaySeconds": 300,
    "JitterStrategy": "FULL",
}


def state_machine_definition(
    *,
    steps_function: str,
    cluster: str,
    task_definition: str,
    subnet: str,
    security_group: str,
    worker_timeout_seconds: int = WORKER_TIMEOUT_SECONDS,
) -> str:
    """Input: `{"tenant_id", "document_id", "attempt"}`, from the starter. Every Lambda step
    gets the attempt and does nothing unless it is still the document's current one.

    Fingerprint (Lambda), then `Companion` (Lambda, step 9: the companion file's values,
    plain code), then the worker task for everything that needs the PDF opened:

    - `Companion` runs before the claim (stage 4b; owner's decision 10, 2026-11-30). The
      worker task sets the document's final status at its last write, so nothing may be left
      to do after it: a document reads finished when the work is finished, and Fargate's
      teardown of the task and the slot's release happen out of sight. It answers `stopped`
      for a document that is no longer to be processed, and `Claim` then stops as well.
    - `Claim` takes one of the tenant's worker slots and creates the attempt grant. With no
      slot free it answers `wait`; the execution waits and asks again.
    - `Worker` runs one Fargate task and waits for it. The task gets the document, the
      attempt and the grant's token as overrides, and nothing else about the document. Its
      result is discarded: the task's description repeats those overrides.
    - `Release` ends the grant. After a failed task it also says whether the task ever
      started. If it never did (no capacity, an image that could not be pulled), that is not
      the document's failure: the execution waits and claims again. The execution's own
      timeout is the only limit, and it leaves the document `processing`, never `failed`.
      After a task that ended well it is the execution's last state.

    A step's error goes to its own Pass state, which sets `failed_step` to that step's name
    (fixed text from this definition, never from the error), then to `Failed`. `Failed` gets
    the step's name and the error's name (`$.error.Error`) only, never its `Cause` (a message
    or stack trace), records them on the document and fails the execution. For the worker
    task, `Failed` reads which of its steps was under way from the database.

    `$.claim` holds the token only between `Claim` and `Release`, which overwrites it.
    """

    def caught(step: str) -> dict[str, object]:
        return {
            "Type": "Pass",
            "Result": step,
            "ResultPath": "$.failed_step",
            "Next": "Failed",
        }

    def invoke(step: str, extra: Mapping[str, object] | None = None) -> dict[str, object]:
        payload: dict[str, object] = {
            "step": step,
            "tenant_id.$": "$.tenant_id",
            "document_id.$": "$.document_id",
            "attempt.$": "$.attempt",
            **(extra or {}),
        }
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::lambda:invoke",
            "Parameters": {"FunctionName": steps_function, "Payload": payload},
            "OutputPath": "$.Payload",
            "Retry": [LAMBDA_RETRY],
        }

    def step(name: str, *, result: str, failed: str, then: str) -> dict[str, object]:
        """A Lambda step whose whole answer goes to `result`, with its catch."""
        return {
            **invoke(name),
            "ResultSelector": {"result.$": "$.Payload"},
            "ResultPath": result,
            "OutputPath": "$",
            "TimeoutSeconds": FUNCTIONS["steps"].timeout + 60,
            "Retry": [LAMBDA_RETRY, STEP_RETRY],
            "Catch": [{"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": failed}],
            "Next": then,
        }

    worker = {
        "Type": "Task",
        "Resource": "arn:aws:states:::ecs:runTask.sync",
        "Parameters": {
            "Cluster": cluster,
            "TaskDefinition": task_definition,
            "LaunchType": "FARGATE",
            "PlatformVersion": "LATEST",
            "NetworkConfiguration": {
                "AwsvpcConfiguration": {
                    "Subnets": [subnet],
                    "SecurityGroups": [security_group],
                    "AssignPublicIp": "DISABLED",
                }
            },
            "Overrides": {
                "ContainerOverrides": [
                    {
                        "Name": WORKER_CONTAINER,
                        "Environment": [
                            {"Name": "DOCUMENT_ID", "Value.$": "$.document_id"},
                            {
                                "Name": "ATTEMPT",
                                "Value.$": "States.Format('{}', $.claim.result.attempt)",
                            },
                            {"Name": "WORKER_TOKEN", "Value.$": "$.claim.result.token"},
                        ],
                    }
                ]
            },
        },
        # Discarded: the task's description repeats the overrides, the token among them.
        "ResultPath": None,
        "TimeoutSeconds": worker_timeout_seconds,
        "Retry": [ECS_RETRY],
        "Catch": [
            {"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "ReleaseAfterFailure"}
        ],
        "Next": "Release",
    }

    return json.dumps(
        {
            "Comment": "Ingest one PDF: fingerprint, companion, the worker task (build step 6)",
            "StartAt": "Fingerprint",
            "TimeoutSeconds": EXECUTION_TIMEOUT_SECONDS,
            "States": {
                "Fingerprint": {
                    **invoke("fingerprint"),
                    "ResultPath": "$.fingerprint",
                    "OutputPath": "$",
                    "ResultSelector": {"outcome.$": "$.Payload.outcome"},
                    "TimeoutSeconds": FUNCTIONS["steps"].timeout + 60,
                    "Retry": [LAMBDA_RETRY, STEP_RETRY],
                    "Catch": [
                        {
                            "ErrorEquals": ["States.ALL"],
                            "ResultPath": "$.error",
                            "Next": "FingerprintFailed",
                        }
                    ],
                    "Next": "Outcome",
                },
                "FingerprintFailed": caught("fingerprint"),
                "Outcome": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.fingerprint.outcome",
                            "StringEquals": "continue",
                            "Next": "Companion",
                        },
                        {
                            "Variable": "$.fingerprint.outcome",
                            "StringEquals": "refused",
                            "Next": "Refused",
                        },
                    ],
                    # duplicate, failed: the document's status says why.
                    "Default": "Stopped",
                },
                # Step 9, before the claim (stage 4b): the task's last write is the document's
                # final status, so nothing follows the task but its release. It answers
                # `stopped` for a document that is no longer to be processed; `Claim` sees the
                # same and stops.
                "Companion": step(
                    "companion", result="$.companion", failed="CompanionFailed", then="Claim"
                ),
                "CompanionFailed": caught("companion"),
                "Claim": step("claim", result="$.claim", failed="ClaimFailed", then="Claimed"),
                "ClaimFailed": caught("claim"),
                "Claimed": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.claim.result.outcome",
                            "StringEquals": "claimed",
                            "Next": "Worker",
                        },
                        {
                            "Variable": "$.claim.result.outcome",
                            "StringEquals": "wait",
                            "Next": "WaitForSlot",
                        },
                    ],
                    # The document is no longer to be processed (its batch was discarded).
                    "Default": "Stopped",
                },
                "WaitForSlot": {"Type": "Wait", "Seconds": SLOT_WAIT_SECONDS, "Next": "Claim"},
                "Worker": worker,
                # The task ended well, and the document has the status the task gave it. A
                # release that fails leaves the grant to expire and fails the execution
                # (alarmed); the document's state is the task's.
                "Release": {
                    **invoke("release"),
                    "ResultSelector": {"result.$": "$.Payload"},
                    "ResultPath": "$.claim",
                    "OutputPath": "$",
                    "TimeoutSeconds": FUNCTIONS["steps"].timeout + 60,
                    "Retry": [LAMBDA_RETRY, STEP_RETRY],
                    "Next": "Done",
                },
                "ReleaseAfterFailure": step(
                    "release", result="$.claim", failed="WorkerFailed", then="WorkerStarted"
                ),
                "WorkerStarted": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.claim.result.worker_started",
                            "BooleanEquals": True,
                            "Next": "WorkerFailed",
                        }
                    ],
                    # The task never ran: not the document's failure. Wait, and claim again.
                    "Default": "WaitForCapacity",
                },
                "WaitForCapacity": {
                    "Type": "Wait",
                    "Seconds": CAPACITY_WAIT_SECONDS,
                    "Next": "Claim",
                },
                "WorkerFailed": caught("worker"),
                "Done": {"Type": "Succeed"},
                "Stopped": {"Type": "Succeed"},
                "Refused": {
                    "Type": "Fail",
                    "Error": "Refused",
                    "Cause": "The reserved isolation-test document ID is never processed.",
                },
                "Failed": {
                    **invoke(
                        "failed",
                        {"failed_step.$": "$.failed_step", "error_type.$": "$.error.Error"},
                    ),
                    "TimeoutSeconds": FUNCTIONS["steps"].timeout + 60,
                    "Next": "FailedEnd",
                },
                "FailedEnd": {
                    "Type": "Fail",
                    "Error": "DocumentFailed",
                    "Cause": "The document failed. See its pipeline steps in ingestion history.",
                },
            },
        },
        sort_keys=True,
    )


def package_state_machine_definition(
    *,
    steps_function: str,
    cluster: str,
    task_definition: str,
    subnet: str,
    security_group: str,
    worker_timeout_seconds: int = WORKER_TIMEOUT_SECONDS,
) -> str:
    """The read of one ready draft package (temporary packages, slice 3). Input:
    `{"tenant_id", "package_id", "try_no"}`, from the starter. A state machine of its own:
    the one that ingests a document is not changed for it.

    - `Claim` (Lambda): the package must be ready and unread. It takes one of the tenant's
      worker slots, makes the package's grant, and answers with the grant's token and the
      list of the package's files (IDs, kinds, media types, sizes, SHA-256: no key and no
      file name). With no slot free it answers `wait`; the execution waits and asks again.
    - `Worker` runs one Fargate task of the worker's task definition and waits for it. The
      task gets `WORKER_COMMAND=package`, the package's ID, the token and the list as
      overrides, and nothing else. Its result is discarded.
    - `Release` (Lambda) ends the grant, however the task ended.

    A task that failed, or never started, fails the execution after its grant is released;
    nothing is waited out here. The sweeper starts the read again, three times at most.
    A failure's `Cause` (a message or stack trace) is passed to no step.

    `$.claim` holds the token only between `Claim` and the release, which overwrites it.
    """

    def invoke(step: str) -> dict[str, object]:
        return {
            "Type": "Task",
            "Resource": "arn:aws:states:::lambda:invoke",
            "Parameters": {
                "FunctionName": steps_function,
                "Payload": {
                    "step": step,
                    "tenant_id.$": "$.tenant_id",
                    "package_id.$": "$.package_id",
                },
            },
            "ResultSelector": {"result.$": "$.Payload"},
            "ResultPath": "$.claim",
            "OutputPath": "$",
            "TimeoutSeconds": FUNCTIONS["steps"].timeout + 60,
            "Retry": [LAMBDA_RETRY, STEP_RETRY],
        }

    def caught(then: str) -> list[dict[str, object]]:
        return [{"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": then}]

    worker = {
        "Type": "Task",
        "Resource": "arn:aws:states:::ecs:runTask.sync",
        "Parameters": {
            "Cluster": cluster,
            "TaskDefinition": task_definition,
            "LaunchType": "FARGATE",
            "PlatformVersion": "LATEST",
            "NetworkConfiguration": {
                "AwsvpcConfiguration": {
                    "Subnets": [subnet],
                    "SecurityGroups": [security_group],
                    "AssignPublicIp": "DISABLED",
                }
            },
            "Overrides": {
                "ContainerOverrides": [
                    {
                        "Name": WORKER_CONTAINER,
                        "Environment": [
                            {"Name": "WORKER_COMMAND", "Value": PACKAGE_COMMAND},
                            {"Name": "PACKAGE_ID", "Value.$": "$.package_id"},
                            {"Name": "WORKER_TOKEN", "Value.$": "$.claim.result.token"},
                            {"Name": "PACKAGE_FILES", "Value.$": "$.claim.result.files"},
                        ],
                    }
                ]
            },
        },
        # Discarded: the task's description repeats the overrides, the token among them.
        "ResultPath": None,
        "TimeoutSeconds": worker_timeout_seconds,
        "Retry": [ECS_RETRY],
        "Catch": caught("ReleaseAfterFailure"),
        "Next": "Release",
    }

    return json.dumps(
        {
            "Comment": "Read one ready draft package: claim, the worker task, release",
            "StartAt": "Claim",
            "TimeoutSeconds": EXECUTION_TIMEOUT_SECONDS,
            "States": {
                "Claim": {
                    **invoke("package_claim"),
                    "Catch": caught("Failed"),
                    "Next": "Claimed",
                },
                "Claimed": {
                    "Type": "Choice",
                    "Choices": [
                        {
                            "Variable": "$.claim.result.outcome",
                            "StringEquals": "claimed",
                            "Next": "Worker",
                        },
                        {
                            "Variable": "$.claim.result.outcome",
                            "StringEquals": "wait",
                            "Next": "WaitForSlot",
                        },
                    ],
                    # The package is not to be read: it ended, or it has been read.
                    "Default": "Stopped",
                },
                "WaitForSlot": {"Type": "Wait", "Seconds": SLOT_WAIT_SECONDS, "Next": "Claim"},
                "Worker": worker,
                # A release that fails leaves the grant to expire and fails the execution
                # (alarmed); what the task recorded stands.
                "Release": {**invoke("package_release"), "Next": "Done"},
                "ReleaseAfterFailure": {
                    **invoke("package_release"),
                    "Catch": caught("Failed"),
                    "Next": "Failed",
                },
                "Done": {"Type": "Succeed"},
                "Stopped": {"Type": "Succeed"},
                "Failed": {
                    "Type": "Fail",
                    "Error": "PackageReadFailed",
                    "Cause": "The read of a draft package did not finish. The sweeper tries again.",
                },
            },
        },
        sort_keys=True,
    )


def state_machine_role_policy(
    *,
    steps_function: str,
    region: str,
    account_id: str,
    cluster_name: str,
    cluster: str,
    task_family: str,
    task_role: str,
    execution_role: str,
) -> str:
    """Run the Lambda steps and the worker task, and nothing else. `iam:PassRole` is for the
    worker task's two roles only, and only to ECS tasks."""
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "RunTheSteps",
                    "Effect": "Allow",
                    "Action": "lambda:InvokeFunction",
                    "Resource": [steps_function, f"{steps_function}:*"],
                },
                {
                    "Sid": "RunTheWorkerTask",
                    "Effect": "Allow",
                    "Action": "ecs:RunTask",
                    "Resource": (
                        f"arn:aws:ecs:{region}:{account_id}:task-definition/{task_family}:*"
                    ),
                    "Condition": {"ArnEquals": {"ecs:cluster": cluster}},
                },
                {
                    "Sid": "WatchAndStopIt",
                    "Effect": "Allow",
                    "Action": ["ecs:StopTask", "ecs:DescribeTasks"],
                    "Resource": f"arn:aws:ecs:{region}:{account_id}:task/{cluster_name}/*",
                },
                {
                    "Sid": "PassTheWorkerTaskRoles",
                    "Effect": "Allow",
                    "Action": "iam:PassRole",
                    "Resource": sorted([task_role, execution_role]),
                    "Condition": {
                        "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}
                    },
                },
                {
                    # The managed rule Step Functions uses to learn that the task stopped.
                    "Sid": "TaskStateChangeRule",
                    "Effect": "Allow",
                    "Action": ["events:PutTargets", "events:PutRule", "events:DescribeRule"],
                    "Resource": (
                        f"arn:aws:events:{region}:{account_id}:rule/"
                        "StepFunctionsGetEventsForECSTaskRule"
                    ),
                },
                {
                    # Log delivery actions do not support resource scoping.
                    "Sid": "LogDelivery",
                    "Effect": "Allow",
                    "Action": [
                        "logs:CreateLogDelivery",
                        "logs:GetLogDelivery",
                        "logs:UpdateLogDelivery",
                        "logs:DeleteLogDelivery",
                        "logs:ListLogDeliveries",
                        "logs:PutResourcePolicy",
                        "logs:DescribeResourcePolicies",
                        "logs:DescribeLogGroups",
                    ],
                    "Resource": "*",
                },
            ],
        }
    )


def scheduler_role_policy(*, function: str) -> str:
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "RunTheSweeper",
                    "Effect": "Allow",
                    "Action": "lambda:InvokeFunction",
                    "Resource": function,
                }
            ],
        }
    )


class Pipeline(pulumi.ComponentResource):
    def __init__(
        self,
        name: str,
        *,
        repo_root: Path,
        region: str,
        account_id: pulumi.Input[str],
        name_prefix: str,
        network: Network,
        database: Database,
        database_name: str,
        roles: PipelineRoles,
        tss_endpoint_url: pulumi.Input[str],
        # The API's task role: the only sender of ingest jobs besides the scan Lambda and the
        # sweeper (POST /batches/{id}/close).
        api_task_role: aws.iam.Role,
        alarm_topic_arn: pulumi.Input[str],
        # Where the scan function publishes a quarantine notice, and the key that topic is
        # encrypted with (assay_infra.alerts.SecurityNotices).
        security_topic_arn: pulumi.Input[str],
        notices_key_arn: pulumi.Input[str],
        # Step 5 (stage 2), from stack config: `textQualityThreshold`, `textMaxPages`,
        # `textractPricePerPage` and `textractDailyPagesAlarm`.
        text_quality_threshold: str,
        text_max_pages: int,
        textract_price_per_page: str,
        textract_daily_pages_alarm: int,
        # The VPC's Textract endpoint: the worker's permission holds only through it.
        textract_endpoint_id: pulumi.Input[str],
        # Stage 3a. The VPC's `bedrock-runtime` endpoint, and the catalog's ingest profiles
        # as Bedrock lists them: the worker's Bedrock permission is those, through it.
        bedrock_endpoint_id: pulumi.Input[str],
        bedrock_profiles: pulumi.Input[Sequence[BedrockProfile]],
        # The catalog (`aiModels`) with its prices, and `bedrockDailySpendAlarm`, in US
        # dollars: the spend guard.
        catalog: Sequence[CatalogModel],
        bedrock_daily_spend_alarm: str,
        # Stage 4a. The embedding model (`embeddingModel`), its ARN as Bedrock lists it, and
        # the size of every tenant's vector index (`vectorDimensions`).
        embedding: EmbeddingModel,
        embedding_model_arn: pulumi.Input[str],
        vector_dimensions: int,
        # Steps 6 to 8 (stage 3b), from stack config: `fieldConfidenceThreshold`,
        # `splitConfidenceThreshold` and `attemptCostCap` (US dollars). The worker task gets
        # all three in its environment and does not start without them.
        field_confidence_threshold: str,
        split_confidence_threshold: str,
        attempt_cost_cap: str,
        # Step 10 (stage 4b), from stack config: `chunkTargetChars`, `chunkMaxChars`,
        # `chunkOverlapChars` and `chunkingVersion`. The worker task gets all four in its
        # environment and does not start without them.
        chunks: ChunkConfig,
        # How a date written in numbers alone is read (`defaultDateOrder`); None: the stack
        # sets no default, and the worker's environment has no such variable.
        default_date_order: str | None = None,
        # How long one worker task may run and how long its grant lasts, in seconds (stack
        # config `workerTimeoutMinutes` and `workerGrantMinutes`).
        worker_timeout_seconds: int = WORKER_TIMEOUT_SECONDS,
        worker_grant_seconds: int = WORKER_GRANT_SECONDS,
        # The cap on one tenant's concurrent worker tasks (stack config workerMaxPerTenant).
        worker_max_per_tenant: int = 5,
        # What the sweeper does with an earlier attempt's vectors: `count` or `remove`
        # (owner, 2026-12-21; assay_infra.config.STALE_VECTOR_MODES).
        stale_vector_removal: str = "count",
        # The scan function's reserved concurrency (stack config scanReservedConcurrency):
        # the most scan results handled at once. None: no reservation. No other function
        # here gets one: their callers are synchronous, and a throttled step fails its
        # document (the throttle test of 2026-11-24).
        scan_reserved_concurrency: int | None = None,
        aws_profile: str | None = None,
        # Sleep (stack config `sleep`, dev only; owner, 2026-11-28): the sweeper's schedule
        # is disabled, so nothing wakes the database every five minutes.
        sleeping: bool = False,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__("assay:pipeline:Pipeline", name, None, opts)
        self._alarm_topic_arn = alarm_topic_arn
        child = pulumi.ResourceOptions(parent=self)
        account = pulumi.Output.from_input(account_id)
        self.roles = roles

        # --- Queues -----------------------------------------------------------------------
        self.ingest_dlq = aws.sqs.Queue(
            f"{name}-ingest-dlq",
            name=f"{name}-ingest-dlq",
            sqs_managed_sse_enabled=True,
            message_retention_seconds=DLQ_RETENTION_SECONDS,
            opts=child,
        )
        self.ingest_queue = aws.sqs.Queue(
            f"{name}-ingest",
            name=f"{name}-ingest",
            sqs_managed_sse_enabled=True,
            visibility_timeout_seconds=INGEST_VISIBILITY_SECONDS,
            message_retention_seconds=DLQ_RETENTION_SECONDS,
            redrive_policy=self.ingest_dlq.arn.apply(
                lambda arn: _json({"deadLetterTargetArn": arn, "maxReceiveCount": MAX_RECEIVES})
            ),
            opts=child,
        )
        self.scan_dlq = aws.sqs.Queue(
            f"{name}-scan-dlq",
            name=f"{name}-scan-dlq",
            sqs_managed_sse_enabled=True,
            message_retention_seconds=DLQ_RETENTION_SECONDS,
            opts=child,
        )
        # The cases function's own: verdicts for cases buckets that could not be
        # recorded (temporary packages, slice 2).
        self.cases_dlq = aws.sqs.Queue(
            f"{name}-cases-dlq",
            name=f"{name}-cases-dlq",
            sqs_managed_sse_enabled=True,
            message_retention_seconds=DLQ_RETENTION_SECONDS,
            opts=child,
        )
        self.ingest_senders = [api_task_role, roles.scan, roles.sweeper, roles.cases]
        self.ingest_policy = aws.sqs.QueuePolicy(
            f"{name}-ingest-policy",
            queue_url=self.ingest_queue.url,
            policy=pulumi.Output.all(
                self.ingest_queue.arn, *[r.arn for r in self.ingest_senders]
            ).apply(lambda v: ingest_queue_policy(queue=v[0], senders=list(v[1:]))),
            opts=child,
        )

        # --- Image and functions ----------------------------------------------------------
        self.image = ContainerImage(
            name,
            repo_root=repo_root,
            dockerfile=DOCKERFILE,
            files=WORKSPACE_MANIFESTS,
            trees=IMAGE_TREES,
            region=region,
            account_id=account_id,
            lambda_pull=True,
            aws_profile=aws_profile,
            opts=child,
        )
        db_user = db_user_arn(region, account_id, database.cluster_resource_id, APP_TENANT_DB_USER)
        # The state machine's ARN, built from its name, so the starter's policy and
        # environment need not wait for it (and the state machine names the step function).
        self.state_machine_name = name
        state_machine_arn = account.apply(
            lambda acct: f"arn:aws:states:{region}:{acct}:stateMachine:{name}"
        )
        # The state machine that reads a ready draft package: its ARN the same way.
        self.package_state_machine_name = f"{name}-packages"
        package_state_machine_arn = account.apply(
            lambda acct: f"arn:aws:states:{region}:{acct}:stateMachine:{name}-packages"
        )
        self.log_groups: dict[str, aws.cloudwatch.LogGroup] = {}
        self.functions: dict[str, aws.lambda_.Function] = {}
        self.alarms: list[aws.cloudwatch.MetricAlarm] = []
        for function, spec in FUNCTIONS.items():
            fn_name = f"{name}-{function}"
            role = roles.by_function()[function]
            log_group = aws.cloudwatch.LogGroup(
                f"{fn_name}-logs",
                name=f"/aws/lambda/{fn_name}",
                retention_in_days=LOG_RETENTION_DAYS,
                opts=child,
            )
            policy = aws.iam.RolePolicy(
                f"{fn_name}-policy",
                role=role.id,
                policy=pulumi.Output.all(
                    log_group=log_group.arn,
                    db_user=db_user,
                    ingest_queue=self.ingest_queue.arn,
                    scan_dlq=self.scan_dlq.arn,
                    cases_dlq=self.cases_dlq.arn,
                    state_machine=state_machine_arn,
                    package_state_machine=package_state_machine_arn,
                    security_topic=security_topic_arn,
                    notices_key=notices_key_arn,
                    region=region,
                ).apply(functools.partial(_role_policy, function)),
                opts=child,
            )
            variables: dict[str, pulumi.Input[str]] = {
                "DB_HOST": database.endpoint,
                "DB_PORT": database.port.apply(str),
                "DB_NAME": database_name,
                "NAME_PREFIX": name_prefix,
                "TSS_ENDPOINT_URL": tss_endpoint_url,
                "INGEST_QUEUE_URL": self.ingest_queue.url,
            }
            if function == "starter":
                variables["STATE_MACHINE_ARN"] = state_machine_arn
                variables["PACKAGE_STATE_MACHINE_ARN"] = package_state_machine_arn
            if function in ("scan", "cases"):
                variables["SECURITY_TOPIC_ARN"] = security_topic_arn
            if function == "steps":
                # The claim step: the tenant's worker slots, and how long a grant lasts.
                variables["WORKER_MAX_PER_TENANT"] = str(worker_max_per_tenant)
                variables["WORKER_GRANT_SECONDS"] = str(worker_grant_seconds)
            if function == "sweeper":
                # assay_workers.stale_vectors.MODE_VARIABLE.
                variables["STALE_VECTOR_REMOVAL"] = stale_vector_removal
            self.log_groups[function] = log_group
            self.functions[function] = aws.lambda_.Function(
                f"{fn_name}-fn",
                name=fn_name,
                description=spec.description,
                role=role.arn,
                package_type="Image",
                image_uri=self.image.image_uri,
                image_config=aws.lambda_.FunctionImageConfigArgs(commands=[spec.handler]),
                architectures=["x86_64"],
                memory_size=spec.memory,
                timeout=spec.timeout,
                ephemeral_storage=aws.lambda_.FunctionEphemeralStorageArgs(size=spec.ephemeral),
                # Results over the cap wait in Lambda's asynchronous queue, are retried with
                # backoff for the event age below (an hour), then go to the scan dead-letter
                # queue, whose depth raises an alarm.
                reserved_concurrent_executions=(
                    scan_reserved_concurrency if function == "scan" else None
                ),
                vpc_config=aws.lambda_.FunctionVpcConfigArgs(
                    subnet_ids=[network.workload_subnet.id],
                    security_group_ids=[network.workload_security_group.id],
                ),
                environment=aws.lambda_.FunctionEnvironmentArgs(variables=variables),
                logging_config=aws.lambda_.FunctionLoggingConfigArgs(
                    log_format="JSON",
                    log_group=log_group.name,
                    application_log_level="INFO",
                    system_log_level="WARN",
                ),
                opts=pulumi.ResourceOptions(parent=self, depends_on=[policy]),
            )
            aws.cloudwatch.LogMetricFilter(
                f"{fn_name}-errors",
                name=f"{fn_name}-errors",
                log_group_name=log_group.name,
                pattern=ERROR_LINES,
                metric_transformation=aws.cloudwatch.LogMetricFilterMetricTransformationArgs(
                    name=f"{function}-errors",
                    namespace=METRIC_NAMESPACE,
                    value="1",
                    default_value="0",
                ),
                opts=child,
            )
            self.alarms += [
                self._alarm(
                    f"{fn_name}-errors",
                    f"The pipeline's {function} function logged an error.",
                    namespace=METRIC_NAMESPACE,
                    metric=f"{function}-errors",
                    dimensions=None,
                ),
                self._alarm(
                    f"{fn_name}-failed",
                    f"The pipeline's {function} function failed (Lambda errors).",
                    namespace="AWS/Lambda",
                    metric="Errors",
                    dimensions={"FunctionName": self.functions[function].name},
                ),
            ]

        # --- Scan results -----------------------------------------------------------------
        scan_fn = self.functions["scan"]
        self.scan_rule = aws.cloudwatch.EventRule(
            f"{name}-scan-results",
            name=f"{name}-scan-results",
            description="GuardDuty Malware Protection scan results for tenant buckets",
            event_pattern=scan_event_pattern(name_prefix),
            opts=child,
        )
        self.scan_dlq_policy = aws.sqs.QueuePolicy(
            f"{name}-scan-dlq-policy",
            queue_url=self.scan_dlq.url,
            policy=pulumi.Output.all(queue=self.scan_dlq.arn, rule=self.scan_rule.arn).apply(
                lambda a: scan_dlq_policy(**a)
            ),
            opts=child,
        )
        permission = aws.lambda_.Permission(
            f"{name}-scan-invoke",
            action="lambda:InvokeFunction",
            function=scan_fn.name,
            principal="events.amazonaws.com",
            source_arn=self.scan_rule.arn,
            opts=child,
        )
        self.scan_target = aws.cloudwatch.EventTarget(
            f"{name}-scan-target",
            rule=self.scan_rule.name,
            target_id="scan",
            arn=scan_fn.arn,
            retry_policy=aws.cloudwatch.EventTargetRetryPolicyArgs(
                maximum_event_age_in_seconds=3600, maximum_retry_attempts=10
            ),
            dead_letter_config=aws.cloudwatch.EventTargetDeadLetterConfigArgs(
                arn=self.scan_dlq.arn
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[permission]),
        )
        self.scan_retries = aws.lambda_.FunctionEventInvokeConfig(
            f"{name}-scan-retries",
            function_name=scan_fn.name,
            maximum_retry_attempts=2,
            maximum_event_age_in_seconds=3600,
            destination_config=aws.lambda_.FunctionEventInvokeConfigDestinationConfigArgs(
                on_failure=aws.lambda_.FunctionEventInvokeConfigDestinationConfigOnFailureArgs(
                    destination=self.scan_dlq.arn
                )
            ),
            opts=child,
        )

        # --- Scan results for cases buckets (temporary packages, slice 2) -----------------
        cases_fn = self.functions["cases"]
        self.cases_rule = aws.cloudwatch.EventRule(
            f"{name}-cases-results",
            name=f"{name}-cases-results",
            description="GuardDuty Malware Protection scan results for cases buckets",
            event_pattern=cases_event_pattern(name_prefix),
            opts=child,
        )
        self.cases_dlq_policy = aws.sqs.QueuePolicy(
            f"{name}-cases-dlq-policy",
            queue_url=self.cases_dlq.url,
            policy=pulumi.Output.all(queue=self.cases_dlq.arn, rule=self.cases_rule.arn).apply(
                lambda a: scan_dlq_policy(**a)
            ),
            opts=child,
        )
        cases_permission = aws.lambda_.Permission(
            f"{name}-cases-invoke",
            action="lambda:InvokeFunction",
            function=cases_fn.name,
            principal="events.amazonaws.com",
            source_arn=self.cases_rule.arn,
            opts=child,
        )
        self.cases_target = aws.cloudwatch.EventTarget(
            f"{name}-cases-target",
            rule=self.cases_rule.name,
            target_id="cases",
            arn=cases_fn.arn,
            retry_policy=aws.cloudwatch.EventTargetRetryPolicyArgs(
                maximum_event_age_in_seconds=3600, maximum_retry_attempts=10
            ),
            dead_letter_config=aws.cloudwatch.EventTargetDeadLetterConfigArgs(
                arn=self.cases_dlq.arn
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[cases_permission]),
        )
        self.cases_retries = aws.lambda_.FunctionEventInvokeConfig(
            f"{name}-cases-retries",
            function_name=cases_fn.name,
            maximum_retry_attempts=2,
            maximum_event_age_in_seconds=3600,
            destination_config=aws.lambda_.FunctionEventInvokeConfigDestinationConfigArgs(
                on_failure=aws.lambda_.FunctionEventInvokeConfigDestinationConfigOnFailureArgs(
                    destination=self.cases_dlq.arn
                )
            ),
            opts=child,
        )

        # --- The worker task (build step 6, second half) ----------------------------------
        self.worker_image = ContainerImage(
            f"{name}-worker",
            repo_root=repo_root,
            dockerfile=WORKER_DOCKERFILE,
            files=WORKSPACE_MANIFESTS,
            trees=IMAGE_TREES,
            region=region,
            account_id=account_id,
            aws_profile=aws_profile,
            opts=child,
        )
        self.worker_log_group = aws.cloudwatch.LogGroup(
            f"{name}-worker-logs",
            name=f"/aws/ecs/{name}-worker",
            retention_in_days=LOG_RETENTION_DAYS,
            opts=child,
        )
        self.worker_policy = aws.iam.RolePolicy(
            f"{name}-worker-task-policy",
            role=roles.worker.id,
            policy=pulumi.Output.all(
                db_user=db_user_arn(
                    region, account_id, database.cluster_resource_id, WORKER_DB_USER
                ),
                textract_endpoint=textract_endpoint_id,
                bedrock_endpoint=bedrock_endpoint_id,
                bedrock_profiles=bedrock_profiles,
                embedding_model=embedding_model_arn,
            ).apply(lambda a: worker_role_policy(**a)),
            opts=child,
        )
        self.worker_execution_role = aws.iam.Role(
            f"{name}-worker-execution-role",
            description="Pipeline worker task execution: pull the image, write logs",
            assume_role_policy=account.apply(lambda acct: _ecs_tasks_trust(acct, region)),
            opts=child,
        )
        aws.iam.RolePolicy(
            f"{name}-worker-execution-policy",
            role=self.worker_execution_role.id,
            policy=pulumi.Output.all(
                repository=self.worker_image.repository.arn, log_group=self.worker_log_group.arn
            ).apply(lambda a: execution_role_policy(**a)),
            opts=child,
        )
        self.worker_cluster = aws.ecs.Cluster(
            f"{name}-worker-cluster",
            name=f"{name}-worker",
            settings=[aws.ecs.ClusterSettingArgs(name="containerInsights", value="enabled")],
            opts=child,
        )
        worker_environment = pulumi.Output.all(
            DB_HOST=database.endpoint,
            DB_PORT=database.port.apply(str),
            TSS_ENDPOINT_URL=tss_endpoint_url,
        ).apply(
            lambda env: {
                **env,
                "AWS_REGION": region,
                "NAME_PREFIX": name_prefix,
                "DB_NAME": database_name,
                "TEXT_QUALITY_THRESHOLD": text_quality_threshold,
                "TEXT_MAX_PAGES": str(text_max_pages),
                "TEXTRACT_PRICE_PER_PAGE": textract_price_per_page,
                "FIELD_CONFIDENCE_THRESHOLD": field_confidence_threshold,
                "SPLIT_CONFIDENCE_THRESHOLD": split_confidence_threshold,
                "ATTEMPT_COST_CAP": attempt_cost_cap,
                "VECTOR_DIMENSIONS": str(vector_dimensions),
                "CHUNK_TARGET_CHARS": str(chunks.target_chars),
                "CHUNK_MAX_CHARS": str(chunks.max_chars),
                "CHUNK_OVERLAP_CHARS": str(chunks.overlap_chars),
                "CHUNKING_VERSION": str(chunks.version),
                **(
                    {} if default_date_order is None else {"DEFAULT_DATE_ORDER": default_date_order}
                ),
            }
        )
        self.worker_task_definition = aws.ecs.TaskDefinition(
            f"{name}-worker-task",
            family=f"{name}-worker",
            cpu=WORKER_CPU,
            memory=WORKER_MEMORY,
            network_mode="awsvpc",
            requires_compatibilities=["FARGATE"],
            runtime_platform=aws.ecs.TaskDefinitionRuntimePlatformArgs(
                cpu_architecture="X86_64", operating_system_family="LINUX"
            ),
            execution_role_arn=self.worker_execution_role.arn,
            task_role_arn=roles.worker.arn,
            volumes=[aws.ecs.TaskDefinitionVolumeArgs(name=WORK_VOLUME)],
            container_definitions=pulumi.Output.all(
                image=self.worker_image.image_uri,
                log_group=self.worker_log_group.name,
                environment=worker_environment,
            ).apply(lambda a: worker_container_definitions(region=region, **a)),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[self.worker_policy]),
        )
        aws.cloudwatch.LogMetricFilter(
            f"{name}-worker-errors",
            name=f"{name}-worker-errors",
            log_group_name=self.worker_log_group.name,
            pattern=ERROR_LINES,
            metric_transformation=aws.cloudwatch.LogMetricFilterMetricTransformationArgs(
                name="worker-errors",
                namespace=METRIC_NAMESPACE,
                value="1",
                default_value="0",
            ),
            opts=child,
        )
        self.alarms.append(
            self._alarm(
                f"{name}-worker-errors",
                "The pipeline's worker task logged an error.",
                namespace=METRIC_NAMESPACE,
                metric="worker-errors",
                dimensions=None,
            )
        )

        # --- The state machine ------------------------------------------------------------
        steps_fn = self.functions["steps"]
        self.state_machine_log_group = aws.cloudwatch.LogGroup(
            f"{name}-sfn-logs",
            name=f"/aws/vendedlogs/states/{name}",
            retention_in_days=LOG_RETENTION_DAYS,
            opts=child,
        )
        state_machine_role = aws.iam.Role(
            f"{name}-sfn-role",
            # Unchanged since the first half (a description cannot change in place): it
            # now also runs the worker task.
            description="Pipeline state machine: run the pipeline's Lambda steps",
            assume_role_policy=account.apply(
                lambda acct: _service_trust("states.amazonaws.com", acct)
            ),
            opts=child,
        )
        self.state_machine_policy = state_machine_policy = aws.iam.RolePolicy(
            f"{name}-sfn-policy",
            role=state_machine_role.id,
            policy=pulumi.Output.all(
                steps_function=steps_fn.arn,
                account_id=account,
                cluster_name=self.worker_cluster.name,
                cluster=self.worker_cluster.arn,
                task_family=self.worker_task_definition.family,
                task_role=roles.worker.arn,
                execution_role=self.worker_execution_role.arn,
            ).apply(lambda a: state_machine_role_policy(region=region, **a)),
            opts=child,
        )
        self.state_machine = aws.sfn.StateMachine(
            f"{name}-sfn",
            name=name,
            type="STANDARD",
            role_arn=state_machine_role.arn,
            definition=pulumi.Output.all(
                steps_function=steps_fn.arn,
                cluster=self.worker_cluster.arn,
                task_definition=self.worker_task_definition.arn,
                subnet=network.workload_subnet.id,
                security_group=network.workload_security_group.id,
            ).apply(
                lambda a: state_machine_definition(
                    worker_timeout_seconds=worker_timeout_seconds, **a
                )
            ),
            # Errors only, and never the execution's data.
            logging_configuration=aws.sfn.StateMachineLoggingConfigurationArgs(
                level="ERROR",
                include_execution_data=False,
                log_destination=pulumi.Output.concat(self.state_machine_log_group.arn, ":*"),
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[state_machine_policy]),
        )

        # The read of a ready draft package (temporary packages, slice 3): a state machine
        # of its own, so that the one above is not changed for it. It runs the same steps
        # function and the same task definition in the same cluster, so it has the same
        # role: that role's policy names no state machine.
        self.package_state_machine_log_group = aws.cloudwatch.LogGroup(
            f"{name}-packages-sfn-logs",
            name=f"/aws/vendedlogs/states/{name}-packages",
            retention_in_days=LOG_RETENTION_DAYS,
            opts=child,
        )
        self.package_state_machine = aws.sfn.StateMachine(
            f"{name}-packages-sfn",
            name=self.package_state_machine_name,
            type="STANDARD",
            role_arn=state_machine_role.arn,
            definition=pulumi.Output.all(
                steps_function=steps_fn.arn,
                cluster=self.worker_cluster.arn,
                task_definition=self.worker_task_definition.arn,
                subnet=network.workload_subnet.id,
                security_group=network.workload_security_group.id,
            ).apply(
                lambda a: package_state_machine_definition(
                    worker_timeout_seconds=worker_timeout_seconds, **a
                )
            ),
            # Errors only, and never the execution's data: the grant's token is in it.
            logging_configuration=aws.sfn.StateMachineLoggingConfigurationArgs(
                level="ERROR",
                include_execution_data=False,
                log_destination=pulumi.Output.concat(
                    self.package_state_machine_log_group.arn, ":*"
                ),
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[state_machine_policy]),
        )

        # --- The starter ------------------------------------------------------------------
        self.starter_source = aws.lambda_.EventSourceMapping(
            f"{name}-starter-source",
            event_source_arn=self.ingest_queue.arn,
            function_name=self.functions["starter"].arn,
            batch_size=10,
            function_response_types=["ReportBatchItemFailures"],
            # Starting executions is quick; a small cap keeps the database calm.
            scaling_config=aws.lambda_.EventSourceMappingScalingConfigArgs(maximum_concurrency=2),
            opts=child,
        )

        # --- The sweeper ------------------------------------------------------------------
        scheduler_role = aws.iam.Role(
            f"{name}-sweep-schedule-role",
            description="Scheduler: run the pipeline sweeper every five minutes",
            assume_role_policy=account.apply(
                lambda acct: _service_trust("scheduler.amazonaws.com", acct)
            ),
            opts=child,
        )
        self.schedule_policy = aws.iam.RolePolicy(
            f"{name}-sweep-schedule-policy",
            role=scheduler_role.id,
            policy=self.functions["sweeper"].arn.apply(
                lambda arn: scheduler_role_policy(function=arn)
            ),
            opts=child,
        )
        self.schedule = aws.scheduler.Schedule(
            f"{name}-sweep",
            name=f"{name}-sweep",
            description="Batch housekeeping: stale batches, overdue scans, unstarted documents",
            schedule_expression=SWEEP_SCHEDULE,
            state=schedule_state(sleeping),
            flexible_time_window=aws.scheduler.ScheduleFlexibleTimeWindowArgs(mode="OFF"),
            target=aws.scheduler.ScheduleTargetArgs(
                arn=self.functions["sweeper"].arn,
                role_arn=scheduler_role.arn,
                retry_policy=aws.scheduler.ScheduleTargetRetryPolicyArgs(
                    maximum_event_age_in_seconds=300, maximum_retry_attempts=0
                ),
            ),
            opts=child,
        )

        # --- Alarms (section 4, item 9) ---------------------------------------------------
        for queue_name, queue, description in (
            ("ingest-dlq", self.ingest_dlq, "Ingest jobs failed five times and were not started."),
            ("scan-dlq", self.scan_dlq, "Scan results could not be recorded."),
            (
                "cases-dlq",
                self.cases_dlq,
                "Scan results for draft packages could not be recorded.",
            ),
        ):
            self.alarms.append(
                self._alarm(
                    f"{name}-{queue_name}-depth",
                    description,
                    namespace="AWS/SQS",
                    metric="ApproximateNumberOfMessagesVisible",
                    dimensions={"QueueName": queue.name},
                    stat="Maximum",
                )
            )
        for metric, description in (
            ("ExecutionsFailed", "A document's pipeline execution failed."),
            ("ExecutionsTimedOut", "A document's pipeline execution timed out."),
        ):
            self.alarms.append(
                self._alarm(
                    f"{name}-{metric.lower()}",
                    description,
                    namespace="AWS/States",
                    metric=metric,
                    dimensions={"StateMachineArn": self.state_machine.arn},
                )
            )
        for metric, description in (
            ("ExecutionsFailed", "The read of a draft package failed."),
            ("ExecutionsTimedOut", "The read of a draft package timed out."),
        ):
            self.alarms.append(
                self._alarm(
                    f"{name}-packages-{metric.lower()}",
                    description,
                    namespace="AWS/States",
                    metric=metric,
                    dimensions={"StateMachineArn": self.package_state_machine.arn},
                )
            )

        # The spend guard (owner, 2026-11-27): Textract pages in any 24 hours, for the whole
        # account in this Region, whoever called. One successful DetectDocumentText call is
        # one page; Textract has no metric that counts pages. With no evaluation window set,
        # CloudWatch slides the day: the alarm is checked every minute against the 24 hours
        # before it, so it fires within minutes of the count being passed, and stays in ALARM
        # until those 24 hours no longer hold that many.
        self.textract_pages_alarm = aws.cloudwatch.MetricAlarm(
            f"{name}-textract-pages-day-alarm",
            name=f"{name}-textract-pages-day",
            alarm_description=(
                f"Textract read more than {textract_daily_pages_alarm} pages in 24 hours "
                "(DetectDocumentText calls, the whole account)."
            ),
            alarm_actions=[self._alarm_topic_arn],
            namespace=TEXTRACT_NAMESPACE,
            metric_name=TEXTRACT_CALLS_METRIC,
            dimensions={"Operation": TEXTRACT_OPERATION},
            statistic="Sum",
            period=DAY_SECONDS,
            evaluation_periods=1,
            threshold=textract_daily_pages_alarm,
            comparison_operator="GreaterThanThreshold",
            treat_missing_data="notBreaching",
            opts=pulumi.ResourceOptions(parent=self),
        )
        self.alarms.append(self.textract_pages_alarm)

        # The Bedrock spend guard (owner, 2026-11-28; `bedrockDailySpendAlarm`), since the
        # catalog deploy (owner, 2026-12-04) **one alarm for each model**: what the account's
        # calls to that model cost in any 24 hours, whoever called, at the catalog's prices.
        # An alarm on an expression takes ten metrics; one alarm a model reads two (the
        # embedding model's: one), so the alarms no longer limit the catalog's size. Alerts
        # only: they stop nothing. Each slides like the alarm above. Not counted: a model
        # that is not in the catalog (no role here may call one).
        self.bedrock_spend_alarms: dict[str, aws.cloudwatch.MetricAlarm] = {}
        for spend in bedrock_spend_alarms(catalog, embedding):
            alarm = aws.cloudwatch.MetricAlarm(
                f"{name}-bedrock-spend-day-{spend.slug}-alarm",
                name=f"{name}-bedrock-spend-day-{spend.slug}",
                alarm_description=(
                    f"Bedrock calls to {spend.label} cost more than "
                    f"{bedrock_daily_spend_alarm} US dollars in 24 hours (the whole account, "
                    "at the catalog's prices)."
                ),
                alarm_actions=[self._alarm_topic_arn],
                metric_queries=[
                    *[
                        aws.cloudwatch.MetricAlarmMetricQueryArgs(
                            id=query_id,
                            metric=aws.cloudwatch.MetricAlarmMetricQueryMetricArgs(
                                namespace=BEDROCK_NAMESPACE,
                                metric_name=metric_name,
                                dimensions={BEDROCK_MODEL_DIMENSION: called_as},
                                period=DAY_SECONDS,
                                stat="Sum",
                            ),
                            return_data=False,
                        )
                        for query_id, metric_name, called_as in spend.metrics
                    ],
                    aws.cloudwatch.MetricAlarmMetricQueryArgs(
                        id="spend",
                        expression=spend.expression,
                        label=f"Spend on {spend.label} in 24 hours (US dollars)",
                        return_data=True,
                    ),
                ],
                evaluation_periods=1,
                threshold=float(bedrock_daily_spend_alarm),
                comparison_operator="GreaterThanThreshold",
                treat_missing_data="notBreaching",
                opts=pulumi.ResourceOptions(parent=self),
            )
            self.bedrock_spend_alarms[spend.slug] = alarm
            self.alarms.append(alarm)

        # The worker's own total (owner, 2026-12-04): what watches the sum. The worker logs
        # one line of numbers for each call it was billed for (`billed.BILLED_CALL`: a model
        # call, an embedding, a Textract page), where it writes the call's usage row. This
        # filter adds up their cost; the alarm is on that sum over any 24 hours, at the same
        # number of dollars. Every model and Textract together, for what the worker itself
        # called: not a call made outside the worker. An alert only.
        aws.cloudwatch.LogMetricFilter(
            f"{name}-worker-billed-cost",
            name=f"{name}-worker-billed-cost",
            log_group_name=self.worker_log_group.name,
            pattern=BILLED_CALL_LINES,
            metric_transformation=aws.cloudwatch.LogMetricFilterMetricTransformationArgs(
                name=WORKER_SPEND_METRIC,
                namespace=METRIC_NAMESPACE,
                value=BILLED_CALL_COST,
                default_value="0",
            ),
            opts=child,
        )
        self.worker_spend_alarm = aws.cloudwatch.MetricAlarm(
            f"{name}-worker-spend-day-alarm",
            name=f"{name}-worker-spend-day",
            alarm_description=(
                f"The worker's billed calls (every model and Textract) cost more than "
                f"{bedrock_daily_spend_alarm} US dollars in 24 hours, by the worker's own count."
            ),
            alarm_actions=[self._alarm_topic_arn],
            namespace=METRIC_NAMESPACE,
            metric_name=WORKER_SPEND_METRIC,
            statistic="Sum",
            period=DAY_SECONDS,
            evaluation_periods=1,
            threshold=float(bedrock_daily_spend_alarm),
            comparison_operator="GreaterThanThreshold",
            treat_missing_data="notBreaching",
            opts=pulumi.ResourceOptions(parent=self),
        )
        self.alarms.append(self.worker_spend_alarm)

        self.register_outputs(
            {
                "ingest_queue_url": self.ingest_queue.url,
                "state_machine_arn": self.state_machine.arn,
                "package_state_machine_arn": self.package_state_machine.arn,
            }
        )

    def _alarm(
        self,
        name: str,
        description: str,
        *,
        namespace: str,
        metric: str,
        dimensions: Mapping[str, pulumi.Input[str]] | None,
        stat: str = "Sum",
    ) -> aws.cloudwatch.MetricAlarm:
        return aws.cloudwatch.MetricAlarm(
            f"{name}-alarm",
            name=name,
            alarm_description=description,
            alarm_actions=[self._alarm_topic_arn],
            namespace=namespace,
            metric_name=metric,
            dimensions=dict(dimensions) if dimensions else None,
            statistic=stat,
            period=300,
            evaluation_periods=1,
            threshold=1,
            comparison_operator="GreaterThanOrEqualToThreshold",
            treat_missing_data="notBreaching",
            opts=pulumi.ResourceOptions(parent=self),
        )
