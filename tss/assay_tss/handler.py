"""The TSS Lambda, behind a private API Gateway REST API with IAM authorization.

Two routes. API Gateway has already verified the SigV4 signature; the caller's role arrives
in `requestContext.identity.userArn`.

- `POST /resolve`: the API and the pipeline's Lambda functions, by tenant ID. The caller's
  role decides which service name the source identity must carry and which accesses it may
  ask for.
- `POST /resolve-worker`: the pipeline's worker task only, by document ID, attempt and its
  one-time token. It names no tenant; the tenant comes from the grant's database row.
  The same route, for the same caller, serves a ready package's read (temporary packages,
  slice 3): by package ID and a package grant's token, and again no tenant.

Credentials are returned in the response body and are never logged. Neither is a worker's
token.

**The first call of an execution environment** (owner, 2026-12-21). On 2026-12-20 the first
call took 7 seconds and every later one under a tenth of a second. Two things, neither of
which changes what a request may do:

1. Every "storage context issued" line says what the request's parts took, in whole
   milliseconds: `state_ms` (the settings, the database engine and the STS client, when this
   request had to make them), `db_ms`, `sts_ms` and `total_ms`, and whether it was the
   environment's first request (`first_call`). Numbers only.
2. When Lambda loads the function, `warm` makes those objects and opens the database
   connection, so that the first request finds them: the same connection, as the same
   database role, that the first request would have opened. It waits at most
   `WARM_WAIT_SECONDS` for the connection and never fails the start-up; a request that
   arrives before the connection is there opens its own, as before.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from typing import Any

import boto3
from botocore.config import Config
from pydantic import ValidationError

from assay_tss.models import (
    PackageWorkerRequest,
    ResolveRequest,
    StorageContext,
    WorkerResolveRequest,
)
from assay_tss.service import (
    PACKED_POLICY_PERCENT,
    CallerGrant,
    DbStorageReader,
    Resolver,
    ServiceSettings,
    Timings,
    TssError,
    caller_service,
)

log = logging.getLogger()
log.setLevel(logging.INFO)

APPLICATION_NAME = "assay-tss"
DB_USER = "tss"  # assay_db.roles.TSS
RESOLVE_ROUTE = ("POST", "/resolve")
WORKER_ROUTE = ("POST", "/resolve-worker")
STS_CONFIG = Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})

# How long the start-up waits for the database connection it opens. Lambda gives a
# function's start-up ten seconds in all.
WARM_WAIT_SECONDS = 5.0
# Lambda sets this in a function's environment, and nothing else here does.
LAMBDA_NAME_VARIABLE = "AWS_LAMBDA_FUNCTION_NAME"

_resolver: Resolver | None = None
_settings: ServiceSettings | None = None
_engine: Any = None
# Whether this execution environment has answered a request yet.
_answered = False


def _ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _state() -> tuple[ServiceSettings, Resolver]:
    """One database engine and one STS client per execution environment."""
    global _resolver, _settings, _engine
    if _resolver is None or _settings is None:
        from assay_db.connect import DbTarget, iam_engine

        _settings = ServiceSettings.from_env()
        engine = iam_engine(
            DbTarget.from_env(), DB_USER, application_name=APPLICATION_NAME, pool_size=1
        )
        _engine = engine
        sts = boto3.client(
            "sts",
            region_name=_settings.region,
            # The regional endpoint: the only one the VPC's STS endpoint serves.
            endpoint_url=f"https://sts.{_settings.region}.amazonaws.com",
            config=STS_CONFIG,
        )
        _resolver = Resolver(_settings, DbStorageReader(engine), sts)
    return _settings, _resolver


def _response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(body),
    }


def _body(event: dict[str, Any]) -> str:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        return base64.b64decode(raw).decode()
    return str(raw)


def _open_connection(engine: Any) -> None:
    """Open the pool's connection and give it back, so that the first request finds it."""
    with engine.connect():
        pass


def warm(wait_seconds: float = WARM_WAIT_SECONDS) -> dict[str, Any]:
    """At start-up: make what `_state` makes, and open the database connection. What it
    did, as numbers for the log. It never raises: a start-up that cannot warm leaves the
    first request to do the work, as it always did."""
    started = time.monotonic()
    report: dict[str, Any] = {"state_ms": 0, "connect_ms": 0, "connected": False}
    try:
        _state()
        report["state_ms"] = _ms(started)
        engine = _engine
        done = threading.Event()
        failed: list[str] = []

        def connect() -> None:
            try:
                _open_connection(engine)
            except Exception as exc:  # by its name only
                failed.append(type(exc).__name__)
            finally:
                done.set()

        connecting = time.monotonic()
        # A daemon thread: a connection that takes longer than the wait goes on being made,
        # and the pool has it when it arrives.
        threading.Thread(target=connect, name="tss-warm", daemon=True).start()
        report["connected"] = done.wait(wait_seconds) and not failed
        report["connect_ms"] = _ms(connecting)
        if failed:
            report["error"] = failed[0]
    except Exception as exc:  # by its name only: an error's text could hold a setting
        report["error"] = type(exc).__name__
    log.info("warmed at start-up", extra=report)
    return report


def handle(
    event: dict[str, Any],
    settings: ServiceSettings,
    resolver: Resolver,
    timings: Timings | None = None,
    *,
    first_call: bool | None = None,
) -> dict[str, Any]:
    """`timings`: what the request's parts took so far (`state_ms`), to which the resolver's
    own are added; all of it goes into the "storage context issued" line, with whether the
    request was its execution environment's first (`first_call`)."""
    started = time.monotonic()
    timings = {} if timings is None else timings
    route = (event.get("httpMethod"), event.get("resource"))
    if route not in (RESOLVE_ROUTE, WORKER_ROUTE):
        return _response(404, {"error": "not_found"})
    identity = (event.get("requestContext") or {}).get("identity") or {}
    fields: dict[str, Any] = {"route": str(route[1]).lstrip("/")}
    try:
        caller = caller_service(identity.get("userArn"), settings.callers)
        fields["service"] = caller.service
        if route == WORKER_ROUTE:
            context = _resolve_worker(_body(event), caller, resolver, fields, timings)
        else:
            context = _resolve(_body(event), caller, resolver, fields, timings)
    except ValidationError as exc:
        log.warning("invalid request", extra=fields | {"errors": exc.error_count()})
        return _response(400, {"error": "invalid_request"})
    except TssError as exc:
        level = logging.ERROR if exc.status >= 500 else logging.WARNING
        log.log(level, "request refused", extra=fields | {"error": exc.code, "detail": str(exc)})
        return _response(exc.status, {"error": exc.code})
    fields |= {
        "tenant_id": str(context.tenant_id),
        "source_identity": context.source_identity,
        "expires": context.credentials.expiration.isoformat(),
        # What the request's parts took, in whole milliseconds. Numbers only.
        "state_ms": timings.get("state_ms", 0),
        "db_ms": timings.get("db_ms", 0),
        "sts_ms": timings.get("sts_ms", 0),
        "total_ms": timings.get("state_ms", 0) + _ms(started),
    }
    if first_call is not None:
        fields["first_call"] = first_call
    if PACKED_POLICY_PERCENT in timings:
        # How full the session's packed policy and tags are, as STS says it: a number.
        fields[PACKED_POLICY_PERCENT] = timings[PACKED_POLICY_PERCENT]
    log.info("storage context issued", extra=fields)
    return _response(200, context.to_wire())


def _resolve(
    body: str,
    caller: CallerGrant,
    resolver: Resolver,
    fields: dict[str, Any],
    timings: Timings | None = None,
) -> StorageContext:
    request = ResolveRequest.model_validate_json(body)
    fields |= {
        "tenant_id": str(request.tenant_id),
        "access": request.access.value,
        "source_identity": request.source_identity,
    }
    if request.package_id is not None:
        fields["package_id"] = str(request.package_id)
    return resolver.resolve(request, caller=caller, timings=timings)


def _names_a_package(body: str) -> bool:
    """Whether a worker's request is for a package: a JSON object with `package_id`. A body
    that is no JSON object is left to the document request's own validation."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return False
    return isinstance(parsed, dict) and "package_id" in parsed


def _resolve_worker(
    body: str,
    caller: CallerGrant,
    resolver: Resolver,
    fields: dict[str, Any],
    timings: Timings | None = None,
) -> StorageContext:
    """The document and attempt are logged; the token never is.

    The worker's one route serves two requests: a document's attempt, and (temporary
    packages, slice 3) a ready package's read, which names a package and no document."""
    if _names_a_package(body):
        package = PackageWorkerRequest.model_validate_json(body)
        fields |= {"package_id": str(package.package_id), "access": "case_read"}
        return resolver.resolve_package_worker(package, caller=caller, timings=timings)
    request = WorkerResolveRequest.model_validate_json(body)
    fields |= {
        "document_id": str(request.document_id),
        "attempt": request.attempt,
        "access": "worker",
    }
    return resolver.resolve_worker(request, caller=caller, timings=timings)


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    global _answered
    first, _answered = not _answered, True
    try:
        started = time.monotonic()
        settings, resolver = _state()
        timings: Timings = {"state_ms": _ms(started)}
        return handle(event, settings, resolver, timings, first_call=first)
    except Exception:
        # Never return a stack trace or a database error to the caller.
        log.exception("unhandled error")
        return _response(500, {"error": "internal_error"})


if os.environ.get(LAMBDA_NAME_VARIABLE):
    # Loaded by Lambda: do the first request's fixed work now.
    warm()
