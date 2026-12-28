"""Step 3: one Step Functions execution per eligible PDF (BUILD_SPEC.md section 8).

Reads the ingest queue (an SQS event source, with partial batch responses). For each job:

- The reserved isolation-test document ID is refused: nothing is read, written or started.
- In the job's tenant only: the document must be `processing` (eligible) with no execution
  started yet. Anything else is dropped, logged.
- A tenant that is not `active` (suspended) gets no new execution: the job is dropped and the
  document waits, still eligible. The sweeper queues it again once the tenant is active
  (owner decision 19, build step 6). Executions already running finish.
- The execution is named after the document and its current attempt (the first attempt
  keeps the bare document ID), so a job delivered twice starts it once; a `start` event
  records it. The attempt comes from the document's row, never from the job, and goes into
  the execution's input: every later step checks it is still the document's current one.

A job that fails (the database, Step Functions) is returned as a batch item failure, retried
by SQS and, after five receives, kept in the dead-letter queue, whose depth raises an alarm.

**A job of kind `package`** (temporary packages, slice 3; owner, 2026-12-27) is a ready
draft package whose read is due. In the job's tenant only: the package must be `ready`,
with no record of a read and fewer than three tries; the tenant must be active. Then one
execution of **the packages state machine** is started, named after the package and the
try (`pkg-{package}-{n}`), so a job delivered twice starts it once. The try's number comes
from the package's own grants, never from the job. **A job for a package whose read is under
way (a live grant) is dropped**: two senders may each have queued it. The document
pipeline's state machine is never started for a package, nor the packages one for a
document.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from aws_lambda_powertools.utilities.batch import (
    BatchProcessor,
    EventType,
    process_partial_response,
)
from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
from pydantic import ValidationError
from sqlalchemy import Engine, text

from assay_db import batches, packages
from assay_schemas.pipeline import (
    PACKAGE,
    IngestJob,
    PackageReadJob,
    execution_name,
    package_execution_name,
)
from assay_tss import keys
from assay_workers.runtime import Settings, tenant_fields, tenant_tx

if TYPE_CHECKING:
    from mypy_boto3_stepfunctions import SFNClient

log = logging.getLogger()
log.setLevel(logging.INFO)


class Executions(Protocol):
    def start(self, job: IngestJob, attempt: int) -> str: ...


class StepFunctionsExecutions:
    def __init__(self, state_machine_arn: str, client: SFNClient) -> None:
        self._arn = state_machine_arn
        self._client = client

    def start(self, job: IngestJob, attempt: int) -> str:
        try:
            started = self._client.start_execution(
                stateMachineArn=self._arn,
                name=execution_name(job.document_id, attempt),
                input=json.dumps(
                    {
                        "tenant_id": str(job.tenant_id),
                        "document_id": str(job.document_id),
                        "attempt": attempt,
                    }
                ),
            )
            return str(started["executionArn"])
        except self._client.exceptions.ExecutionAlreadyExists:
            return "already_started"


class PackageExecutions(Protocol):
    def start(self, job: PackageReadJob, try_no: int) -> str: ...


class StepFunctionsPackageExecutions:
    def __init__(self, state_machine_arn: str, client: SFNClient) -> None:
        self._arn = state_machine_arn
        self._client = client

    def start(self, job: PackageReadJob, try_no: int) -> str:
        try:
            started = self._client.start_execution(
                stateMachineArn=self._arn,
                name=package_execution_name(job.package_id, try_no),
                # The job's two IDs, and which try this is.
                input=json.dumps(
                    {**job.model_dump(mode="json", exclude={"kind"}), "try_no": try_no}
                ),
            )
            return str(started["executionArn"])
        except self._client.exceptions.ExecutionAlreadyExists:
            return "already_started"


class NoPackageStateMachine(RuntimeError):
    """The starter was handed a package's job and no state machine to start for it."""


@dataclass(frozen=True)
class Deps:
    engine: Engine
    executions: Executions
    # The packages state machine. Without one a package's job fails, and is retried.
    package_executions: PackageExecutions | None = None


def start_one(job: IngestJob, deps: Deps) -> str:
    fields = tenant_fields(job.tenant_id, document_id=str(job.document_id))
    if keys.is_reserved(job.document_id):
        log.warning("the reserved isolation-test document ID is never processed", extra=fields)
        return "refused_reserved"
    with tenant_tx(deps.engine, job.tenant_id) as conn:
        row = conn.execute(
            text(
                "SELECT d.status, d.attempt, EXISTS (SELECT 1 FROM assay.document_events e "
                "WHERE e.document_id = d.id AND e.step = 'start' AND e.attempt = d.attempt) "
                "AS started FROM assay.documents d WHERE d.id = :id FOR UPDATE"
            ),
            {"id": job.document_id},
        ).one_or_none()
        if row is None or row.status != "processing":
            log.warning("job for a document that is not eligible; dropped", extra=fields)
            return "not_eligible"
        if row.started:
            log.info("execution already started; dropped", extra=fields)
            return "already_started"
        if not batches.tenant_is_active(conn, job.tenant_id):
            log.info("tenant not active: held until it is active again", extra=fields)
            return "held"
        execution = deps.executions.start(job, int(row.attempt))
        batches.document_event(
            conn,
            tenant_id=job.tenant_id,
            document_id=job.document_id,
            step="start",
            status="started",
        )
    log.info("execution started", extra=fields | {"execution": execution, "attempt": row.attempt})
    return "started"


def start_package(job: PackageReadJob, deps: Deps) -> str:
    fields = tenant_fields(job.tenant_id, package_id=str(job.package_id))
    if keys.is_reserved(job.package_id):
        log.warning("the reserved isolation-test ID is never read as a package", extra=fields)
        return "refused_reserved"
    if deps.package_executions is None:
        raise NoPackageStateMachine("PACKAGE_STATE_MACHINE_ARN is not set")
    with tenant_tx(deps.engine, job.tenant_id) as conn:
        package = packages.get(conn, job.package_id)
        if (
            package is None
            or package.status != packages.READY
            or packages.read_recorded(conn, job.package_id)
        ):
            log.warning("job for a package that is not to be read; dropped", extra=fields)
            return "not_eligible"
        if packages.read_under_way(conn, job.package_id):
            # Queued twice (by the last verdict and by a sweep): the first started it.
            log.info("package read already under way; dropped", extra=fields)
            return "under_way"
        tries = packages.read_tries(conn, job.package_id)
        if tries >= packages.MAX_READ_TRIES:
            log.warning("job for a package whose tries are used up; dropped", extra=fields)
            return "not_eligible"
        if not batches.tenant_is_active(conn, job.tenant_id):
            log.info("tenant not active: held until it is active again", extra=fields)
            return "held"
    execution = deps.package_executions.start(job, tries + 1)
    if execution == "already_started":
        log.info("package read already started; dropped", extra=fields)
        return "already_started"
    log.info("package read started", extra=fields | {"execution": execution, "try": tries + 1})
    return "started"


def handle_record(record: SQSRecord, deps: Deps) -> str:
    try:
        body = json.loads(record.body)
        if isinstance(body, dict) and body.get("kind") == PACKAGE:
            package_job = PackageReadJob.model_validate(body)
        else:
            package_job = None
    except ValueError, ValidationError:
        log.error("malformed ingest job; dropped", extra={"message_id": record.message_id})
        return "malformed"
    if package_job is not None:
        return start_package(package_job, deps)
    try:
        job = IngestJob.model_validate(body)
    except ValueError, ValidationError:
        # Never retried: it could never succeed. Logged at ERROR, which raises an alarm.
        log.error("malformed ingest job; dropped", extra={"message_id": record.message_id})
        return "malformed"
    return start_one(job, deps)


_deps: Deps | None = None


def _state() -> Deps:
    global _deps
    if _deps is None:
        import boto3

        from assay_workers.runtime import AWS_CONFIG, app_tenant_engine

        settings = Settings.from_env()
        if not settings.state_machine_arn:
            raise RuntimeError("STATE_MACHINE_ARN is not set")
        client: SFNClient = boto3.client(
            "stepfunctions", region_name=settings.region, config=AWS_CONFIG
        )
        _deps = Deps(
            engine=app_tenant_engine(),
            executions=StepFunctionsExecutions(settings.state_machine_arn, client),
            package_executions=(
                StepFunctionsPackageExecutions(settings.package_state_machine_arn, client)
                if settings.package_state_machine_arn
                else None
            ),
        )
    return _deps


def handle(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    processor = BatchProcessor(event_type=EventType.SQS)
    response = process_partial_response(
        event=event,
        record_handler=lambda record: handle_record(record, deps),
        processor=processor,
        context=None,
    )
    return dict(response)


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    return handle(event, _state())
