"""Check a deployed stack: the AI services' data settings, Lambda concurrency, and that every
configured log is arriving.

Usage (PowerShell, from the repository root):

    uv run scripts/check_deployment.py --ai-services     # only the AI services check
    uv run scripts/check_deployment.py --before-deploy   # a new account, before `pulumi up`
    uv run scripts/check_deployment.py                   # after the isolation run
    uv run scripts/check_deployment.py --strict          # also fail on a log not proven

Read-only: it describes resources and reads metrics, and changes nothing. It reads no log
event and no object, only whether one exists.

0. AI services (a failure, in every mode; BUILD_SPEC.md section 6, rule 6). No document
   content may go to an AI service unless both hold:
   - The AI services opt-out policy in effect for this account says `optOut` by default and
     for every service it names, so for Textract and Rekognition too. No policy in effect
     fails.
   - Bedrock model invocation logging is off in the stack's Region: the account has no
     logging configuration there at all.
   - Zero data retention (owner, 2026-12-01). The account's Bedrock data-retention mode
     reads `none` in every Region the stack names (`zeroDataRetentionRegions`, which must
     include the stack's own). Under `none` Bedrock stores no request and no response, and
     refuses a model that requires retention. A Region that cannot be read fails, and is
     said apart from one that reads another mode. A Region a catalog inference profile may
     route a call to that the stack does not name is reported as not checked.
   - The models endpoint's own account setting (owner, 2026-12-06) must read `none` in every
     Region the stack names (`GET /v1/data_retention` on `bedrock-mantle`). The account has
     two such settings, and AWS's pages do not say whether they are one. One that cannot be
     read (an error, an answer that is not 200, not JSON or has no mode) fails.
   - Each catalog model that Bedrock's models endpoint lists must allow `none`
     (`allowed_modes`). A catalog model the endpoint does not list is reported as "cannot
     be read", which is not a failure: the setting above is what refuses it. An endpoint
     that cannot be read at all fails.
   - Each catalog model's effective mode (owner, 2026-12-06): in every Region the stack
     names, a catalog model the models endpoint lists must have the effective mode `none`
     (`data_retention.mode` of its record); its mode and the mode's source are printed. A
     catalog model the endpoint does not list there is reported as "not read", which is no
     failure. A Region a catalog inference profile may route a call to that the stack does
     not name is reported as "not readable", which is no failure. Each Region's listing is
     read once, and the stack Region's is the one the part above read.
   - The verdict says only what was tested, and what was not (owner, 2026-12-02): it names
     the Regions read and counts the models seen to allow `none` and to have the effective
     mode `none`, and beside them the Regions not checked and the models that could not be
     read. It never says that nothing is stored: that is more than the check can see.

1. Lambda concurrency.
   - The account's limit (a warning). It must cover the two reservations below and what
     stays unreserved: a full batch's pipeline steps and everything else. A new account
     allows 10, which is too few even to set the reservations: raise the quota first.
   - The two reserved-concurrency settings (a failure). The scan function's cap and the
     Tenant Storage Service's guaranteed share are read from the functions themselves and
     must equal the stack's `scanReservedConcurrency` and `tssReservedConcurrency`. A stack
     that sets neither is warned about.

2. Log destinations (a failure). For every resource with the stack's tags, the script reads
   where its logs are configured to go, from the resource itself, and then whether anything
   has ever arrived there:

   - `ok`: the destination has received something.
   - `EMPTY`: nothing has arrived, although the source was active or cannot be idle. Fails.
   - `MISSING`: the destination does not exist. Fails.
   - `not proven`: nothing has arrived and the source's own metrics show it was never
     active (the break-glass role's log, for one: nobody has assumed the role). Reported,
     and a failure only with `--strict`.

   Covered: API Gateway access logs, Lambda functions, ECS task definitions, Step Functions,
   VPC flow logs, WAF, Aurora's log exports, EventBridge rules that write to a log group,
   load balancer access and connection logs, and every CloudWatch Logs delivery (CloudFront).
   A new kind of log in the stack needs a function here.

3. What the database's own log may hold (a failure; owner, 2026-11-29). The cluster's log
   is exported to CloudWatch and keeps every error. From the cluster's parameter group, and
   from each instance's, the script reads the parameters that decide what a log line
   carries:
   - `log_error_verbosity` must be `terse`: an error is logged without its DETAIL, HINT,
     QUERY and CONTEXT lines, which can quote a value.
   - No statement, duration, parameter value or audit record may be logged: `log_statement`,
     `log_min_duration_statement`, `log_min_duration_sample`, `log_duration`,
     `log_parameter_max_length_on_error`, `auto_explain.log_min_duration` and `pgaudit.log`
     must each be off, either set so or left at the engine's default, which is off.
   - Every instance must have the cluster's parameters in effect (`in-sync`).

4. The S3 Vectors endpoint-check bucket (a failure; owner, 2026-11-30). The isolation run sees
   the S3 Vectors endpoint's policy in effect by asking for an index in a vector bucket that
   is no tenant's and is never created (stack output `vectors_endpoint_check_bucket`). The
   isolation role may read that one index's settings, so no vector bucket of that name may
   exist. The script lists the account's vector buckets by that name (names only) and fails
   if one is there, or if the stack has no such output yet.

5. Our own sign-in addresses (a failure; owner, 2026-12-18). Each user pool's sign-in pages
   are served at a name of ours, a Cognito custom domain (stack outputs
   `tenant_sign_in_host` and `platform_sign_in_host`, under `sign_in_certificate_arn`). For
   each pool the script reads the domain from Cognito and the name from DNS:
   - the domain exists, belongs to the stack's pool, is `ACTIVE`, uses the stack's sign-in
     certificate and is at managed login version 2;
   - **its minimum TLS reads `TLS_V1_2_2021` or `TLS_V1_3_2025`.** The program does not set
     it (the locked provider cannot); AWS refuses less for a version 2 domain, and this is
     where that is read. Anything else fails, and so does a domain that does not say;
   - the name resolves to an address;
   - **the pool has no prefix domain left** (owner, 2026-12-19): its sign-in pages are at
     that one name and at no `amazoncognito.com` address.
   It fails if the stack has no such outputs yet.

Run it after the stack has been used (the isolation run starts every task and calls the
TSS): a log whose source has no activity metric, an ECS task's for one, is `EMPTY` until the
task has run once.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil

# Runs the Pulumi CLI with fixed arguments and no shell.
import socket
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import BotoCoreError, ClientError
from botocore.httpsession import URLLib3Session

from assay_db.batches import MAX_PDFS_PER_BATCH

INFRA_DIR = Path(__file__).resolve().parent.parent / "infra"
DEFAULT_STACK = "pilartech/assay-platform/dev"

# Reserved concurrency (owner decision, 2026-11-25), as stack config has it. A stack that
# sets neither is measured against these, the values the Development stack uses.
SCAN_CONFIG_KEY = "scanReservedConcurrency"
TSS_CONFIG_KEY = "tssReservedConcurrency"
DECIDED = {"scan": 50, "tss": 300}
# What has to stay unreserved beside them: one full batch's pipeline steps, which are not
# capped (a throttled step fails its document), and everything else that runs at the same
# time (the Cognito triggers, the API's admin calls, the sweeper, the migrations).
OTHER_FUNCTIONS = 200
UNRESERVED_NEEDED = MAX_PDFS_PER_BATCH + OTHER_FUNCTIONS
# What to ask AWS for: the usual default, and what the Development account was given.
QUOTA_TO_REQUEST = 1000
LAMBDA_SERVICE_CODE = "lambda"
CONCURRENCY_QUOTA_CODE = "L-B99A9384"
OPEN_REQUEST = frozenset({"PENDING", "CASE_OPENED"})

# Activity is counted up to this long ago, so a log still on its way is not called missing.
SETTLE = dt.timedelta(minutes=15)
DEFAULT_DAYS = 14

LOG_GROUP = "log group"
S3 = "S3"
UNKNOWN = "unknown"

OK = "ok"
EMPTY = "EMPTY"
MISSING = "MISSING"
NOT_PROVEN = "not proven"
FAILURES = frozenset({EMPTY, MISSING})

RESOURCE_TYPES = (
    "apigateway",
    "lambda:function",
    "ecs:task-definition",
    "states:stateMachine",
    "ec2:vpc-flow-log",
    "wafv2",
    "rds:cluster",
    "events:rule",
    "elasticloadbalancing:loadbalancer",
    "cloudfront:distribution",
)

Client = Callable[[str], Any]


@dataclass(frozen=True)
class Metric:
    namespace: str
    name: str
    dimensions: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Destination:
    """Where one resource's logs are configured to go."""

    source: str
    kind: str
    target: str
    # Metrics that count the source's activity. Empty: nothing says whether it was active,
    # so an empty destination is a failure.
    activity: tuple[Metric, ...] = ()


@dataclass(frozen=True)
class Finding:
    destination: Destination
    verdict: str
    detail: str


def pulumi(*args: str, stack: str) -> str:
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, *args, "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


# --- AI services: opt-out policy and model invocation logging ---------------------------------

OPT_OUT_POLICY_TYPE = "AISERVICES_OPT_OUT_POLICY"
OPT_OUT = "optOut"
DEFAULT_SERVICE = "default"
# The AI services this build sends tenant content to that the opt-out policy covers. Each
# is reported by name, with the setting that applies to it: its own, or the default.
SERVICES_IN_USE = ("textract", "rekognition")
NO_EFFECTIVE_POLICY = "EffectivePolicyNotFoundException"


def opt_out_report(organizations: Any) -> tuple[bool, list[str]]:
    """Whether the AI services opt-out policy in effect for this account opts every service
    out. The default must be `optOut`, and so must every service the policy names: an
    exception for one service fails the check whichever service it is."""
    lines = ["AI services opt-out policy (the policy in effect for this account):"]
    try:
        effective = organizations.describe_effective_policy(PolicyType=OPT_OUT_POLICY_TYPE)
    except ClientError as error:
        if error.response["Error"]["Code"] != NO_EFFECTIVE_POLICY:
            raise
        lines.append("  FAILED: no AI services opt-out policy is in effect for this account.")
        return False, lines
    policy = effective["EffectivePolicy"]
    updated = policy.get("LastUpdatedTimestamp")
    if updated is not None:
        lines.append(f"  last updated {updated.astimezone(dt.UTC):%Y-%m-%d %H:%M:%S} UTC")
    try:
        services = json.loads(policy["PolicyContent"])["services"]
        settings = {
            str(name).lower(): str(entry["opt_out_policy"]) for name, entry in services.items()
        }
    except KeyError, TypeError, ValueError, AttributeError:
        lines.append("  FAILED: the policy's content is not in the form this check reads.")
        return False, lines

    passed = True
    for name in sorted(settings, key=lambda n: (n != DEFAULT_SERVICE, n)):
        good = settings[name] == OPT_OUT
        passed = passed and good
        lines.append(f"  {'ok' if good else 'FAILED'}: {name}: {settings[name]}")
    if DEFAULT_SERVICE not in settings:
        passed = False
        lines.append("  FAILED: the policy sets no default, so a service it does not name is in.")
    for name in SERVICES_IN_USE:
        if name in settings:
            continue  # reported above, by its own setting
        applies = settings.get(DEFAULT_SERVICE)
        if applies == OPT_OUT:
            lines.append(f"  ok: {name}: {applies} (the default applies; no setting of its own)")
        else:
            passed = False
            lines.append(f"  FAILED: {name}: no setting of its own, and the default is {applies}")
    return passed, lines


def invocation_logging_report(bedrock: Any, region: str) -> tuple[bool, list[str]]:
    """Whether Bedrock model invocation logging is off in `region`: no logging configuration
    at all. A configuration with every destination disabled still fails: the spec's state is
    "off", and nothing should be one setting away from logging prompts."""
    lines = [f"Bedrock model invocation logging ({region}):"]
    config = bedrock.get_model_invocation_logging_configuration().get("loggingConfig")
    if not config:
        lines.append("  ok: off (the account has no invocation logging configuration here).")
        return True, lines
    # Names only: which kinds of destination and data the configuration has.
    lines.append(f"  FAILED: a logging configuration exists ({', '.join(sorted(config))}).")
    return False, lines


def ai_services_report(organizations: Any, bedrock: Any, region: str) -> tuple[bool, list[str]]:
    """Both checks, always both, so one failure never hides the other."""
    opted_out, lines = opt_out_report(organizations)
    logging_off, more = invocation_logging_report(bedrock, region)
    lines += ["", *more, ""]
    if opted_out and logging_off:
        lines.append("AI services: ok. Both settings are as BUILD_SPEC.md section 6 requires.")
    else:
        lines.append(
            "AI services: FAILED. No document content may go to Textract, Bedrock or "
            "Rekognition until both settings above are ok."
        )
    return opted_out and logging_off, lines


# --- AI services: zero data retention (owner, 2026-12-01) -------------------------------------
#
# Two things are read, and nothing is changed.
#
# - The account's data-retention mode, from Bedrock's control plane, in each Region the stack
#   names. That is the setting AWS documents for calls on the `bedrock-runtime` endpoint
#   (Converse, InvokeModel), which is how every call of this build is made.
# - Each catalog model's `allowed_modes`, from Bedrock's models endpoint: AWS's page says the
#   control plane has no such signal a model.
# - The models endpoint's own account setting, and each listed catalog model's effective
#   mode there (owner, 2026-12-06). Nothing of this build sends a model request through that
#   endpoint, but the account has the two settings and AWS's pages do not say whether they
#   are one, so both must read `none`.

RETENTION_REGIONS_KEY = "zeroDataRetentionRegions"
CATALOG_KEY = "aiModels"
EMBEDDING_KEY = "embeddingModel"
ZERO_RETENTION = "none"
# The models endpoint: AWS's own service host, by Region, and the name its requests are
# signed for. The SDK has no client for it.
MODELS_SERVICE = "bedrock-mantle"
MODELS_PATH = "/v1/models"
DATA_RETENTION_PATH = "/v1/data_retention"
MODELS_TIMEOUT_SECONDS = 30
# A mode or a source as the models endpoint writes one. Anything else it sends is printed as
# "not given": these answers are AWS's, and still not ours to echo blindly.
_SAFE_WORD = re.compile(r"[a-z_]{1,40}")
NOT_GIVEN = "not given"
# One signed GET of the models endpoint: (Region, path) to (status, body).
EndpointGet = Callable[[str, str], tuple[int, bytes]]
_REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-[0-9]")
_FOUNDATION_MODEL = re.compile(
    r"arn:aws:bedrock:(?P<region>[a-z0-9-]+)::foundation-model/(?P<id>[A-Za-z0-9._:-]+)"
)
# What a catalog model's ID may have after the name the models endpoint lists it under: a
# release date, a version, a revision, and nothing else. So a model is never taken for one
# whose name only begins the same way.
_RELEASE_SUFFIX = re.compile(r"(-[0-9]{8})?(-v[0-9]+)?(:[0-9]+)?")


@dataclass(frozen=True)
class CatalogModel:
    """One model of the catalog, as Bedrock lists it now: the foundation model's own ID, and
    the Regions a call to it may be served in."""

    name: str
    model_id: str
    regions: tuple[str, ...]


def config_objects(stack: str) -> dict[str, Any]:
    """The stack's (non-secret) config values that are objects or lists, by key without the
    project's prefix."""
    raw = json.loads(pulumi("config", "--json", stack=stack))
    return {
        key.split(":", 1)[-1]: entry["objectValue"]
        for key, entry in raw.items()
        if not entry.get("secret") and "objectValue" in entry
    }


def retention_regions(raw: str | None, region: str) -> tuple[tuple[str, ...], str | None]:
    """The Regions the stack names, and what is wrong with the setting if anything is."""
    names = tuple(part.strip() for part in (raw or "").split(",") if part.strip())
    if not names:
        return (), f"the stack's config names no Regions ({RETENTION_REGIONS_KEY})."
    if any(_REGION.fullmatch(name) is None for name in names) or len(set(names)) != len(names):
        return (), f"{RETENTION_REGIONS_KEY} is not a list of Regions, each named once."
    if region not in names:
        return (), f"{RETENTION_REGIONS_KEY} does not include the stack's own Region ({region})."
    return names, None


def catalog_models(bedrock: Any, models: Any, embedding: Any, region: str) -> list[CatalogModel]:
    """The catalog (`aiModels`, `embeddingModel`) as Bedrock lists it. An inference profile is
    asked for its models, as the Pulumi program asks: no model ID and no Region is written
    here. The embedding model has no profile and is called in the stack's Region."""
    catalog = []
    for entry in models:
        listing = bedrock.get_inference_profile(inferenceProfileIdentifier=entry["profileId"])
        found = [_FOUNDATION_MODEL.fullmatch(model["modelArn"]) for model in listing["models"]]
        ids = {match["id"] for match in found if match is not None}
        if None in found or len(ids) != 1:
            raise ValueError(f"Bedrock's listing of {entry['profileId']!r} is not one model")
        regions = tuple(sorted({match["region"] for match in found if match is not None}))
        catalog.append(CatalogModel(str(entry["name"]), ids.pop(), regions))
    catalog.append(CatalogModel(str(embedding["name"]), str(embedding["modelId"]), (region,)))
    return catalog


def retention_modes_report(
    bedrock_in: Callable[[str], Any], regions: Iterable[str], routed: Iterable[str]
) -> tuple[bool, list[str]]:
    """The account's mode in each named Region: `none`, or a failure. `routed`: every Region
    a catalog model may be served in; one that is not named is said, and not judged."""
    lines = ["Bedrock data retention (the account's mode, a Region):"]
    named = tuple(regions)
    passed = True
    for region in named:
        try:
            answer = bedrock_in(region).get_account_data_retention()
        except ClientError as error:
            passed = False
            code = error.response["Error"]["Code"]
            lines.append(f"  FAILED: {region}: could not be read ({code}).")
            continue
        mode = answer.get("mode")
        if mode != ZERO_RETENTION:
            passed = False
            lines.append(f"  FAILED: {region}: {mode} (it must be {ZERO_RETENTION}).")
            continue
        updated = answer.get("updatedAt")
        since = f", set {updated.astimezone(dt.UTC):%Y-%m-%d %H:%M:%S} UTC" if updated else ""
        lines.append(f"  ok: {region}: {mode}{since}")
    for region in sorted(set(routed) - set(named)):
        lines.append(
            f"  not checked: {region}: a catalog inference profile may route a call there, "
            f"and the stack's {RETENTION_REGIONS_KEY} does not name it."
        )
    return passed, lines


def listed_as(model_id: str, listed: Iterable[str]) -> str | None:
    """The name the models endpoint lists a catalog model under: the model's own ID, or its
    ID without its release date, version and revision. The longest such name."""
    names = [
        name
        for name in listed
        if model_id.startswith(name) and _RELEASE_SUFFIX.fullmatch(model_id[len(name) :])
    ]
    return max(names, key=len) if names else None


def model_modes_report(
    listing: Callable[[], tuple[int, bytes]], catalog: Iterable[CatalogModel], region: str
) -> tuple[bool, list[str]]:
    """Whether each catalog model the models endpoint lists allows `none`. A model it does
    not list cannot be read, which is said and is no failure. A listing that cannot be read
    is a failure: an error is not an answer."""
    lines = [f"Bedrock models that allow zero data retention (the models endpoint, {region}):"]
    try:
        status, body = listing()
    except BotoCoreError as error:
        lines.append(f"  FAILED: the models endpoint could not be read ({type(error).__name__}).")
        return False, lines
    if status != HTTPStatus.OK:
        lines.append(f"  FAILED: the models endpoint could not be read (HTTP {status}).")
        return False, lines
    try:
        answer: Any = json.loads(body)
        models = {str(model["id"]): model for model in answer["data"]}
    except KeyError, TypeError, ValueError:
        lines.append("  FAILED: the models endpoint's answer is not in the form this check reads.")
        return False, lines
    if answer.get("has_more"):
        lines.append("  FAILED: the models endpoint lists more than the one page this reads.")
        return False, lines

    passed = True
    for model in catalog:
        name = listed_as(model.model_id, models)
        if name is None:
            lines.append(f"  cannot be read: {model.name}: the models endpoint does not list it.")
            continue
        retention = models[name].get("data_retention")
        modes = retention.get("allowed_modes") if isinstance(retention, dict) else None
        if not isinstance(modes, list):
            passed = False
            lines.append(f"  FAILED: {model.name}: listed as {name}, without its allowed modes.")
        elif ZERO_RETENTION not in modes:
            passed = False
            allowed = ", ".join(sorted(str(mode) for mode in modes)) or "no mode"
            lines.append(f"  FAILED: {model.name}: listed as {name}; it allows only {allowed}.")
        else:
            lines.append(f"  ok: {model.name}: allows {ZERO_RETENTION} (listed as {name})")
    return passed, lines


def safe_word(value: Any) -> str:
    """A mode or a source as the models endpoint writes one, or "not given"."""
    if isinstance(value, str) and _SAFE_WORD.fullmatch(value):
        return value
    return NOT_GIVEN


def read_once(read: Callable[[], tuple[int, bytes]]) -> Callable[[], tuple[int, bytes]]:
    """`read`, asked at most once: every later call gets the first answer, or the same error."""
    kept: list[tuple[int, bytes] | BotoCoreError] = []

    def again() -> tuple[int, bytes]:
        if not kept:
            try:
                kept.append(read())
            except BotoCoreError as error:
                kept.append(error)
        answer = kept[0]
        if isinstance(answer, BotoCoreError):
            raise answer
        return answer

    return again


def _endpoint_json(read: Callable[[], tuple[int, bytes]]) -> tuple[Any, str | None]:
    """The models endpoint's answer as JSON, or what kept it from being read."""
    try:
        status, body = read()
    except BotoCoreError as error:
        return None, f"could not be read ({type(error).__name__})"
    if status != HTTPStatus.OK:
        return None, f"could not be read (HTTP {status})"
    try:
        return json.loads(body), None
    except ValueError:
        return None, "could not be read (not JSON)"


def _not_readable(region: str) -> str:
    return (
        f"  not readable: {region}: a catalog inference profile may route a call there, and "
        f"the stack's {RETENTION_REGIONS_KEY} does not name it, so it is not asked."
    )


def endpoint_settings_report(
    endpoint: EndpointGet, regions: Iterable[str], routed: Iterable[str]
) -> tuple[bool, list[str]]:
    """The models endpoint's own account setting in each named Region: `none`, or a failure.
    One that cannot be read fails: an error is not an answer. `routed`: every Region a
    catalog model may be served in; one that is not named is said, and not judged."""
    lines = ["Bedrock data retention (the models endpoint's own account setting, a Region):"]
    named = tuple(regions)
    passed = True
    for region in named:
        answer, problem = _endpoint_json(partial(endpoint, region, DATA_RETENTION_PATH))
        mode = answer.get("mode") if isinstance(answer, dict) else None
        if problem is None and not isinstance(mode, str):
            problem = "could not be read (its answer gives no mode)"
        if problem is not None:
            passed = False
            lines.append(f"  FAILED: {region}: {problem}.")
        elif mode != ZERO_RETENTION:
            passed = False
            lines.append(f"  FAILED: {region}: {safe_word(mode)} (it must be {ZERO_RETENTION}).")
        else:
            lines.append(f"  ok: {region}: {ZERO_RETENTION}")
    lines += [_not_readable(region) for region in sorted(set(routed) - set(named))]
    return passed, lines


def effective_modes_report(
    listing_in: Callable[[str], Callable[[], tuple[int, bytes]]],
    catalog: Iterable[CatalogModel],
    regions: Iterable[str],
    routed: Iterable[str],
) -> tuple[bool, list[str]]:
    """Each catalog model's effective mode in each named Region, with the mode's source: a
    model the models endpoint lists there must read `none`. A model it does not list there is
    "not read", and no failure. A listing that cannot be read fails. `routed`: as above."""
    lines = ["Bedrock models' effective data-retention mode (the models endpoint, a Region):"]
    named = tuple(regions)
    models = list(catalog)
    passed = True
    for region in named:
        answer, problem = _endpoint_json(listing_in(region))
        failure = None if problem is None else f"the models endpoint {problem}"
        listed: dict[str, Any] = {}
        if failure is None:
            try:
                listed = {str(model["id"]): model for model in answer["data"]}
            except KeyError, TypeError:
                failure = "the models endpoint's answer is not in the form this check reads"
            else:
                if answer.get("has_more"):
                    failure = "the models endpoint lists more than the one page this reads"
        if failure is not None:
            passed = False
            lines.append(f"  FAILED: {region}: {failure}.")
            continue
        for model in models:
            name = listed_as(model.model_id, listed)
            if name is None:
                lines.append(
                    f"  not read: {region}: {model.name}: the models endpoint does not list it."
                )
                continue
            record = listed[name].get("data_retention") if isinstance(listed[name], dict) else None
            record = record if isinstance(record, dict) else {}
            mode = record.get("mode")
            said = f"effective mode {safe_word(mode)}, source {safe_word(record.get('source'))}"
            if mode == ZERO_RETENTION:
                lines.append(f"  ok: {region}: {model.name}: {said} (listed as {name})")
            else:
                passed = False
                lines.append(
                    f"  FAILED: {region}: {model.name}: {said} (it must be {ZERO_RETENTION}; "
                    f"listed as {name})."
                )
    lines += [_not_readable(region) for region in sorted(set(routed) - set(named))]
    return passed, lines


def data_retention_report(
    bedrock_in: Callable[[str], Any],
    listing: Callable[[], tuple[int, bytes]],
    *,
    endpoint: EndpointGet,
    region: str,
    regions_setting: str | None,
    models: Any,
    embedding: Any,
) -> tuple[bool, list[str]]:
    """Every part, always every part, so one failure never hides another.

    `listing` is the stack Region's list of models; `endpoint` reads the models endpoint in
    any Region. Each Region's list is read once: the stack Region's through `listing`, for
    both parts that need it.

    The last line says only what was tested (owner, 2026-12-02): the Regions whose two
    settings were read, how many catalog models were seen to allow `none`, and how many were
    seen with the effective mode `none` in each Region; and, beside it, what was not: a
    Region a profile may route to that the stack does not name, and the catalog models the
    models endpoint does not list. It does not say that nothing is stored."""
    catalog = catalog_models(bedrock_in(region), models, embedding, region)
    routed = tuple(r for model in catalog for r in model.regions)
    named, wrong = retention_regions(regions_setting, region)
    listings = {region: read_once(listing)}

    def listing_in(name: str) -> Callable[[], tuple[int, bytes]]:
        if name not in listings:
            listings[name] = read_once(partial(endpoint, name, MODELS_PATH))
        return listings[name]

    if wrong is None:
        set_to_none, lines = retention_modes_report(bedrock_in, named, routed)
        setting_none, setting_lines = endpoint_settings_report(endpoint, named, routed)
    else:
        set_to_none = setting_none = False
        lines = ["Bedrock data retention (the account's mode, a Region):", f"  FAILED: {wrong}"]
        setting_lines = [
            "Bedrock data retention (the models endpoint's own account setting, a Region):",
            f"  FAILED: {wrong}",
        ]
    allowed, more = model_modes_report(listing_in(region), catalog, region)
    if wrong is None:
        effective_none, effective_lines = effective_modes_report(listing_in, catalog, named, routed)
    else:
        effective_none = False
        effective_lines = [
            "Bedrock models' effective data-retention mode (the models endpoint, a Region):",
            f"  FAILED: {wrong}",
        ]
    lines += ["", *setting_lines, "", *more, "", *effective_lines, ""]
    passed = set_to_none and setting_none and allowed and effective_none
    if passed:
        lines.append(
            tested_verdict(
                named,
                catalog,
                more,
                setting_lines=setting_lines,
                effective_lines=effective_lines,
            )
        )
    else:
        lines.append(
            "Bedrock data retention: FAILED. No document content may go to Bedrock until "
            "every part above is ok."
        )
    return passed, lines


def _listed(names: Iterable[str]) -> str:
    """Names in a sentence: "a", "a and b", "a, b and c"."""
    ordered = list(names)
    if len(ordered) <= 1:
        return "".join(ordered)
    return f"{', '.join(ordered[:-1])} and {ordered[-1]}"


def _models(count: int) -> str:
    return f"{count} catalog model{'' if count == 1 else 's'}"


def _by_region(lines: Iterable[str], start: str, regions: Iterable[str]) -> dict[str, int]:
    """How many of `lines` begin `start` and then name each Region."""
    counts = dict.fromkeys(regions, 0)
    for line in lines:
        if line.startswith(start):
            where = line[len(start) :].split(":", 1)[0]
            if where in counts:
                counts[where] += 1
    return counts


def _counts(counts: dict[str, int]) -> str:
    return _listed(f"{count} in {region}" for region, count in counts.items())


def tested_verdict(
    named: Iterable[str],
    catalog: Iterable[CatalogModel],
    model_lines: Iterable[str],
    *,
    setting_lines: Iterable[str] | None = None,
    effective_lines: Iterable[str] | None = None,
) -> str:
    """The passing verdict: what was tested, and what was not. Never more than that.

    `setting_lines` and `effective_lines` are the two parts of 2026-12-06 (the models
    endpoint's own account setting; each catalog model's effective mode). Each is said only
    when it was run."""
    regions = tuple(named)
    routed = {region for model in catalog for region in model.regions}
    unnamed = sorted(routed - set(regions))
    lines = list(model_lines)
    allow = sum(line.startswith("  ok: ") for line in lines)
    unread = sum(line.startswith("  cannot be read: ") for line in lines)
    tested = [f"the account's mode reads {ZERO_RETENTION} in {_listed(regions)}"]
    if setting_lines is not None:
        settings_ok = _by_region(setting_lines, "  ok: ", regions)
        read = [region for region, count in settings_ok.items() if count]
        tested.append(
            f"the models endpoint's own account setting reads {ZERO_RETENTION} in {_listed(read)}"
        )
    tested.append(
        f"{_models(allow)} the models endpoint lists "
        f"{'allows' if allow == 1 else 'allow'} {ZERO_RETENTION}"
    )
    effective = None if effective_lines is None else list(effective_lines)
    if effective is not None:
        tested.append(
            f"the effective mode of every catalog model the models endpoint lists reads "
            f"{ZERO_RETENTION} ({_counts(_by_region(effective, '  ok: ', regions))})"
        )
    said = f"Bedrock data retention: ok. Tested: {'; '.join(tested)}."
    untested = []
    if unnamed:
        untested.append(f"{_listed(unnamed)}, where a catalog inference profile may route a call")
    if effective is None:
        if unread:
            untested.append(f"{_models(unread)} the endpoint does not list")
    else:
        not_read = {
            region: count
            for region, count in _by_region(effective, "  not read: ", regions).items()
            if count
        }
        if not_read:
            untested.append(f"the catalog models the endpoint does not list ({_counts(not_read)})")
    return said + (f" Not tested: {'; '.join(untested)}." if untested else "")


def models_endpoint(session: Any) -> EndpointGet:
    """Signed GETs of the models endpoint, in any Region, with the caller's own credentials."""

    def get(region: str, path: str) -> tuple[int, bytes]:
        url = f"https://{MODELS_SERVICE}.{region}.api.aws{path}"
        request = AWSRequest(method="GET", url=url)
        SigV4Auth(session.get_credentials(), MODELS_SERVICE, region).add_auth(request)
        reply = URLLib3Session(timeout=MODELS_TIMEOUT_SECONDS).send(request.prepare())
        return reply.status_code, reply.content

    return get


def models_listing(session: Any, region: str) -> Callable[[], tuple[int, bytes]]:
    """One signed GET of the models endpoint's list, with the caller's own credentials."""
    return partial(models_endpoint(session), region, MODELS_PATH)


# --- Lambda concurrency -----------------------------------------------------------------------


def stack_values(stack: str) -> dict[str, str]:
    """The stack's own (non-secret) config values, by key without the project's prefix."""
    raw = json.loads(pulumi("config", "--json", stack=stack))
    return {
        key.split(":", 1)[-1]: str(entry["value"])
        for key, entry in raw.items()
        if not entry.get("secret") and "value" in entry
    }


def configured_reservations(values: dict[str, str]) -> dict[str, int | None]:
    """What the stack says the scan function and the TSS reserve. None: not set."""

    def value(key: str) -> int | None:
        return int(values[key]) if values.get(key) else None

    return {"scan": value(SCAN_CONFIG_KEY), "tss": value(TSS_CONFIG_KEY)}


def concurrency_needed(reserved: dict[str, int | None]) -> int:
    """The account limit the stack needs: its two reservations (the decided ones if it sets
    none) and what must stay unreserved."""
    return sum(reserved[name] or DECIDED[name] for name in DECIDED) + UNRESERVED_NEEDED


def concurrency_report(
    lambda_client: Any, quotas: Any, reserved: dict[str, int | None] | None = None
) -> tuple[bool, list[str]]:
    """Whether the account's limit covers the pipeline, and the lines that say so."""
    reserved = reserved or dict.fromkeys(DECIDED)
    needed = concurrency_needed(reserved)
    scan, tss = (reserved[name] or DECIDED[name] for name in ("scan", "tss"))
    limit = int(lambda_client.get_account_settings()["AccountLimit"]["ConcurrentExecutions"])
    lines = [f"Lambda concurrent executions: the account allows {limit:,}."]
    sums = (
        f"{scan} reserved for the scan function, {tss} for the Tenant Storage Service, and "
        f"{UNRESERVED_NEEDED} unreserved (a full batch's {MAX_PDFS_PER_BATCH} pipeline steps "
        f"and {OTHER_FUNCTIONS} for everything else)"
    )
    if limit >= needed:
        lines.append(f"  ok: the pipeline needs {needed:,}: {sums}.")
        return True, lines
    lines.append(
        f"  WARNING: the pipeline needs {needed:,}: {sums}. Below that the reservations "
        "cannot be set (Lambda keeps 100 unreserved, so `pulumi up` is refused), and without "
        "them Lambda throttles calls and good documents can end on hold. Leave "
        f"{SCAN_CONFIG_KEY} and {TSS_CONFIG_KEY} unset until the quota is raised."
    )
    history = quotas.list_requested_service_quota_change_history_by_quota(
        ServiceCode=LAMBDA_SERVICE_CODE, QuotaCode=CONCURRENCY_QUOTA_CODE
    )
    requests = sorted(history.get("RequestedQuotas", []), key=lambda r: r["Created"], reverse=True)
    waiting = [r for r in requests if r.get("Status") in OPEN_REQUEST]
    if waiting:
        request = waiting[0]
        lines.append(
            f"  An increase to {int(request['DesiredValue']):,} was requested on "
            f"{request['Created']:%Y-%m-%d} and is {request['Status']}. Wait until it is granted."
        )
    else:
        lines.append(
            "  Request the increase, and wait until it is granted: aws service-quotas "
            f"request-service-quota-increase --service-code {LAMBDA_SERVICE_CODE} "
            f"--quota-code {CONCURRENCY_QUOTA_CODE} --desired-value {QUOTA_TO_REQUEST}"
        )
    return False, lines


def reservation_report(
    lambda_client: Any, functions: dict[str, str], reserved: dict[str, int | None]
) -> tuple[bool, list[str]]:
    """Whether each function's reserved concurrency in AWS is what the stack says.

    `functions` names the deployed scan function and TSS function; `reserved` is what stack
    config sets for each (None: nothing). A difference fails: the deploy did not apply the
    setting, or someone changed it by hand. A stack that sets neither passes with a warning.
    """
    labels = {"scan": "the scan function", "tss": "the Tenant Storage Service"}
    lines = ["Reserved concurrency:"]
    passed = True
    for name, label in labels.items():
        answer = lambda_client.get_function_concurrency(FunctionName=functions[name])
        actual = answer.get("ReservedConcurrentExecutions")
        expected = reserved[name]
        where = f"{label} ({functions[name]})"
        if actual != expected:
            passed = False
            lines.append(
                f"  FAILED: {where} reserves {actual if actual is not None else 'nothing'}; "
                f"the stack says {expected if expected is not None else 'nothing'}."
            )
        elif expected is None:
            lines.append(
                f"  WARNING: {where} reserves nothing, and the stack sets nothing. Set "
                f"{SCAN_CONFIG_KEY} and {TSS_CONFIG_KEY} once the account's quota allows it."
            )
        else:
            lines.append(f"  ok: {where} reserves {actual}, as the stack says.")
    unreserved = int(
        lambda_client.get_account_settings()["AccountLimit"]["UnreservedConcurrentExecutions"]
    )
    if unreserved < UNRESERVED_NEEDED:
        lines.append(
            f"  WARNING: {unreserved} concurrent executions are left unreserved; the pipeline's "
            f"other functions need {UNRESERVED_NEEDED}."
        )
    else:
        lines.append(f"  ok: {unreserved} left unreserved for every other function.")
    return passed, lines


# --- What the database's own log may hold -----------------------------------------------------

# assay_infra.database.LOG_ERROR_VERBOSITY and TERSE: the one parameter the stack sets.
LOG_ERROR_VERBOSITY = "log_error_verbosity"
# parameter -> its off value. Each decides whether a log line can carry a statement, a
# parameter's value or a row: off is also every one's engine default, so a parameter that
# nobody set passes.
LOGGING_OFF = {
    "log_statement": "none",
    "log_min_duration_statement": "-1",
    "log_min_duration_sample": "-1",
    "log_duration": "0",
    "log_parameter_max_length_on_error": "0",
    "auto_explain.log_min_duration": "-1",
    "pgaudit.log": "none",
}
# Must be set, and to this: its engine default (`default`) logs an error's DETAIL and CONTEXT.
LOGGING_REQUIRED = {LOG_ERROR_VERBOSITY: "terse"}
IN_SYNC = "in-sync"


def _group_parameters(rds: Any, operation: str, key: str, group: str) -> dict[str, str | None]:
    """The logging parameters of one parameter group: name -> value (None: never set)."""
    wanted = {*LOGGING_OFF, *LOGGING_REQUIRED}
    found: dict[str, str | None] = {}
    for page in rds.get_paginator(operation).paginate(**{key: group}):
        for parameter in page.get("Parameters", []):
            name = parameter.get("ParameterName")
            if name in wanted:
                found[name] = parameter.get("ParameterValue")
    return found


def database_logging_report(rds: Any, cluster_identifier: str) -> tuple[bool, list[str]]:
    """Whether the cluster's own log can hold more of an error than its message, or any
    statement or parameter value. Read from the cluster's parameter group and from each
    instance's (an instance's value, where one is set, is the one in effect)."""
    lines = [f"The database's own log ({cluster_identifier}):"]
    clusters = rds.describe_db_clusters(DBClusterIdentifier=cluster_identifier)["DBClusters"]
    if len(clusters) != 1:
        return False, [*lines, "  FAILED: the cluster was not found."]
    cluster = clusters[0]
    groups = [
        (
            f"cluster parameter group {cluster['DBClusterParameterGroup']}",
            _group_parameters(
                rds,
                "describe_db_cluster_parameters",
                "DBClusterParameterGroupName",
                cluster["DBClusterParameterGroup"],
            ),
            True,
        )
    ]
    passed = True
    members = cluster.get("DBClusterMembers", [])
    if not members:
        passed = False
        lines.append("  FAILED: the cluster has no instance.")
    for member in members:
        name = member["DBInstanceIdentifier"]
        status = member.get("DBClusterParameterGroupStatus")
        if status != IN_SYNC:
            passed = False
            lines.append(
                f"  FAILED: instance {name} does not have the cluster's parameters in effect "
                f"(status {status})."
            )
        instance = rds.describe_db_instances(DBInstanceIdentifier=name)["DBInstances"][0]
        for group in instance.get("DBParameterGroups", []):
            groups.append(
                (
                    f"parameter group {group['DBParameterGroupName']} of instance {name}",
                    _group_parameters(
                        rds,
                        "describe_db_parameters",
                        "DBParameterGroupName",
                        group["DBParameterGroupName"],
                    ),
                    False,
                )
            )
    defaults = 0
    for where, parameters, is_cluster in groups:
        for name, value in LOGGING_REQUIRED.items():
            actual = parameters.get(name)
            # The cluster's group must set it. An instance's group may leave it alone, and
            # may not set it to anything else.
            if actual != value and (is_cluster or actual is not None):
                passed = False
                lines.append(
                    f"  FAILED: {name} is {actual if actual is not None else 'not set'} in the "
                    f"{where}; it must be {value}."
                )
        for name, off in LOGGING_OFF.items():
            actual = parameters.get(name)
            if actual is None:
                defaults += 1
            elif actual != off:
                passed = False
                lines.append(f"  FAILED: {name} is {actual} in the {where}; it must be {off}.")
    if passed:
        lines.append(
            f"  ok: {LOG_ERROR_VERBOSITY} is {LOGGING_REQUIRED[LOG_ERROR_VERBOSITY]}, and no "
            f"statement, duration, parameter value or audit record is logged "
            f"({len(groups)} parameter groups read; {defaults} settings at the engine's default)."
        )
    return passed, lines


# --- The S3 Vectors endpoint-check bucket ---------------------------------------------------

# The stack's name for a vector bucket that must not exist (assay_infra.vectors).
ENDPOINT_CHECK_OUTPUT = "vectors_endpoint_check_bucket"


def vector_bucket_exists(s3vectors: Any, name: str) -> bool:
    """Whether the account has a vector bucket of exactly this name. It lists vector buckets
    whose name begins with it and reads their names: no index and no vector."""
    token: str | None = None
    while True:
        request: dict[str, str] = {"prefix": name}
        if token:
            request["nextToken"] = token
        page = s3vectors.list_vector_buckets(**request)
        if any(bucket.get("vectorBucketName") == name for bucket in page.get("vectorBuckets", [])):
            return True
        token = page.get("nextToken")
        if not token:
            return False


def endpoint_check_report(s3vectors: Any, name: str | None) -> tuple[bool, list[str]]:
    """The isolation role may read the settings of one index in a vector bucket that is no
    tenant's (owner, 2026-11-30): that is how the isolation run sees the S3 Vectors endpoint's
    policy in effect. The permission reads nothing only while no such bucket exists."""
    lines = ["The S3 Vectors endpoint-check bucket:"]
    if not name:
        return False, [
            *lines,
            f"  FAILED: the stack has no output {ENDPOINT_CHECK_OUTPUT}. Deploy the stack "
            "first: the name is the program's.",
        ]
    if vector_bucket_exists(s3vectors, name):
        return False, [
            *lines,
            f"  FAILED: a vector bucket named {name} exists. The isolation role may read the "
            "settings of an index in it. Nothing of this project creates it: find out who "
            "did, and delete it.",
        ]
    return True, [*lines, f"  ok: no vector bucket named {name} exists."]


# --- Our own sign-in addresses -------------------------------------------------------------------

SIGN_IN_HOST_OUTPUTS = {"tenant": "tenant_sign_in_host", "platform": "platform_sign_in_host"}
SIGN_IN_POOL_OUTPUTS = {"tenant": "tenant_user_pool_id", "platform": "platform_user_pool_id"}
SIGN_IN_CERTIFICATE_OUTPUT = "sign_in_certificate_arn"
# What a custom domain's security policy must read (`assay_infra.signin.ACCEPTED_TLS`; a unit
# test holds the two alike). Cognito's third value, TLS_V1, permits TLS 1.0.
ACCEPTED_TLS = ("TLS_V1_3_2025", "TLS_V1_2_2021")
MANAGED_LOGIN_VERSION = 2


def resolves(host: str) -> bool:
    """Whether the name has an address, by this machine's resolver."""
    try:
        return bool(socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP))
    except OSError:
        return False


def sign_in_report(
    cognito: Any, outputs: dict[str, Any], resolve: Callable[[str], bool] = resolves
) -> tuple[bool, list[str]]:
    """Each pool's own sign-in address, as Cognito and DNS have it, against the stack's
    outputs. Reads only."""
    lines = ["Our own sign-in addresses:"]
    wanted = [*SIGN_IN_HOST_OUTPUTS.values(), *SIGN_IN_POOL_OUTPUTS.values()]
    missing = [name for name in [*wanted, SIGN_IN_CERTIFICATE_OUTPUT] if not outputs.get(name)]
    if missing:
        return False, [
            *lines,
            f"  FAILED: the stack has no output {', '.join(missing)}. Deploy the stack first: "
            "the names are the program's.",
        ]
    certificate = outputs[SIGN_IN_CERTIFICATE_OUTPUT]
    passed = True
    for kind in sorted(SIGN_IN_HOST_OUTPUTS):
        host = outputs[SIGN_IN_HOST_OUTPUTS[kind]]
        pool_id = outputs[SIGN_IN_POOL_OUTPUTS[kind]]
        domain = cognito.describe_user_pool_domain(Domain=host).get("DomainDescription") or {}
        custom = domain.get("CustomDomainConfig") or {}
        policy = custom.get("SecurityPolicy")
        problems = []
        if not domain:
            problems.append("Cognito has no domain of that name")
        else:
            if domain.get("UserPoolId") != pool_id:
                problems.append("the domain is not the stack's pool's")
            if domain.get("Status") != "ACTIVE":
                problems.append(f"its status is {domain.get('Status')}")
            if custom.get("CertificateArn") != certificate:
                problems.append("it is not under the stack's sign-in certificate")
            if domain.get("ManagedLoginVersion") != MANAGED_LOGIN_VERSION:
                problems.append(f"managed login version {domain.get('ManagedLoginVersion')}")
            if policy not in ACCEPTED_TLS:
                problems.append(
                    f"its minimum TLS reads {policy or 'nothing'}, not TLS_V1_2_2021 or stricter"
                )
        if not resolve(host):
            problems.append("the name does not resolve")
        # The pool's only sign-in address (owner, 2026-12-19): no prefix domain is left.
        try:
            left = prefix_domain_left(cognito, pool_id)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "unknown")
            problems.append(f"the pool could not be read ({code})")
        else:
            if left:
                problems.append(f"the pool still has the prefix domain {left}")
        if problems:
            passed = False
            lines.append(f"  FAILED  {kind} pool, {host}: {'; '.join(problems)}.")
        else:
            lines.append(
                f"  ok      {kind} pool, {host}: active, the stack's pool and certificate, "
                f"managed login version {MANAGED_LOGIN_VERSION}, minimum TLS {policy}, "
                "resolves, and the pool has no prefix domain."
            )
    return passed, lines


def prefix_domain_left(cognito: Any, pool_id: str) -> str | None:
    """The pool's Cognito prefix domain (`<prefix>.auth.<region>.amazoncognito.com`), if it
    still has one. The two went on 2026-12-19 (owner): a pool's sign-in pages are at its own
    sign-in host and nowhere else.

    The pool names its prefix under `Domain`. What it names there is judged by its own
    description: a domain of this pool with no certificate of ours is a prefix domain.
    Anything else the pool may put there (it is not known what a pool with a custom domain
    alone reports) is none."""
    name = (cognito.describe_user_pool(UserPoolId=pool_id).get("UserPool") or {}).get("Domain")
    if not name:
        return None
    described = cognito.describe_user_pool_domain(Domain=name).get("DomainDescription") or {}
    if described.get("UserPoolId") == pool_id and not described.get("CustomDomainConfig"):
        return str(name)
    return None


# --- Which resources belong to the stack ----------------------------------------------------


def tagged_resources(tagging: Any, tags: dict[str, str]) -> list[str]:
    arns: list[str] = []
    pages = tagging.get_paginator("get_resources").paginate(
        TagFilters=[{"Key": key, "Values": [value]} for key, value in sorted(tags.items())],
        ResourceTypeFilters=list(RESOURCE_TYPES),
    )
    for page in pages:
        arns += [entry["ResourceARN"] for entry in page["ResourceTagMappingList"]]
    return sorted(set(arns))


def log_group_name(arn: str) -> str:
    """The log group an ARN names, with or without the trailing `:*`."""
    return arn.split(":log-group:", 1)[1].removesuffix(":*")


def _arn_destination(source: str, arn: str, activity: tuple[Metric, ...] = ()) -> Destination:
    if ":log-group:" in arn:
        return Destination(source, LOG_GROUP, log_group_name(arn), activity)
    if arn.startswith("arn:aws:s3:::"):
        return Destination(source, S3, arn.removeprefix("arn:aws:s3:::"), activity)
    return Destination(source, UNKNOWN, arn, activity)


# --- Where each kind of resource sends its logs ---------------------------------------------


def api_stages(client: Client, arns: Iterable[str]) -> list[Destination]:
    found = []
    gateway = client("apigateway")
    for arn in arns:
        parts = arn.split("/")
        if ":apigateway:" not in arn or len(parts) != 5 or parts[3] != "stages":
            continue
        api_id, stage_name = parts[2], parts[4]
        stage = gateway.get_stage(restApiId=api_id, stageName=stage_name)
        target = (stage.get("accessLogSettings") or {}).get("destinationArn")
        if not target:
            continue
        api_name = gateway.get_rest_api(restApiId=api_id)["name"]
        requests = Metric("AWS/ApiGateway", "Count", (("ApiName", api_name), ("Stage", stage_name)))
        source = f"API Gateway {api_name}/{stage_name} access log"
        found.append(_arn_destination(source, target, (requests,)))
    return found


def lambda_functions(client: Client, arns: Iterable[str]) -> list[Destination]:
    found = []
    for arn in arns:
        if ":lambda:" not in arn or ":function:" not in arn:
            continue
        name = arn.split(":function:", 1)[1]
        config = client("lambda").get_function_configuration(FunctionName=name)
        group = (config.get("LoggingConfig") or {}).get("LogGroup") or f"/aws/lambda/{name}"
        invocations = Metric("AWS/Lambda", "Invocations", (("FunctionName", name),))
        found.append(Destination(f"Lambda function {name}", LOG_GROUP, group, (invocations,)))
    return found


def ecs_tasks(client: Client, arns: Iterable[str]) -> list[Destination]:
    families = sorted(
        {arn.split(":task-definition/", 1)[1].rsplit(":", 1)[0] for arn in arns if ":ecs:" in arn}
    )
    found = []
    for family in families:
        try:
            # The family's latest active revision.
            task = client("ecs").describe_task_definition(taskDefinition=family)["taskDefinition"]
        except ClientError:
            continue  # every revision is deregistered
        for container in task["containerDefinitions"]:
            log = container.get("logConfiguration") or {}
            group = (log.get("options") or {}).get("awslogs-group")
            if log.get("logDriver") == "awslogs" and group:
                source = f"ECS task {family}, container {container['name']}"
                found.append(Destination(source, LOG_GROUP, group))
    return found


def state_machines(client: Client, arns: Iterable[str]) -> list[Destination]:
    found = []
    for arn in arns:
        if ":states:" not in arn or ":stateMachine:" not in arn:
            continue
        machine = client("stepfunctions").describe_state_machine(stateMachineArn=arn)
        logging = machine.get("loggingConfiguration") or {}
        level = logging.get("level", "OFF")
        if level == "OFF":
            continue
        dimensions = (("StateMachineArn", arn),)
        names: tuple[str, ...]
        if level == "ALL":
            names = ("ExecutionsStarted",)
        else:
            # At ERROR or FATAL only failures are logged: a failed execution must have left one.
            names = ("ExecutionsFailed", "ExecutionsTimedOut", "ExecutionsAborted")
        activity = tuple(Metric("AWS/States", name, dimensions) for name in names)
        for entry in logging.get("destinations", []):
            group_arn = (entry.get("cloudWatchLogsLogGroup") or {}).get("logGroupArn")
            if group_arn:
                source = f"State machine {machine['name']} ({level})"
                found.append(_arn_destination(source, group_arn, activity))
    return found


def flow_logs(client: Client, arns: Iterable[str]) -> list[Destination]:
    ids = [arn.rsplit("/", 1)[1] for arn in arns if ":vpc-flow-log/" in arn]
    if not ids:
        return []
    found = []
    for flow in client("ec2").describe_flow_logs(FlowLogIds=ids)["FlowLogs"]:
        source = f"VPC flow log {flow['FlowLogId']} ({flow.get('ResourceId', '')})"
        if flow.get("LogGroupName"):
            found.append(Destination(source, LOG_GROUP, flow["LogGroupName"]))
        elif flow.get("LogDestination"):
            found.append(_arn_destination(source, flow["LogDestination"]))
    return found


def web_acls(client: Client, arns: Iterable[str]) -> list[Destination]:
    found = []
    for arn in arns:
        if ":wafv2:" not in arn or "/webacl/" not in arn:
            continue
        try:
            config = client("wafv2").get_logging_configuration(ResourceArn=arn)
        except ClientError as error:
            if error.response["Error"]["Code"] == "WAFNonexistentItemException":
                continue  # no logging configured
            raise
        name = arn.split("/webacl/", 1)[1].split("/", 1)[0]
        for target in config["LoggingConfiguration"]["LogDestinationConfigs"]:
            found.append(_arn_destination(f"WAF web ACL {name}", target))
    return found


def database_clusters(client: Client, arns: Iterable[str]) -> list[Destination]:
    wanted = {arn for arn in arns if ":rds:" in arn}
    if not wanted:
        return []
    found = []
    for page in client("rds").get_paginator("describe_db_clusters").paginate():
        for cluster in page["DBClusters"]:
            if cluster["DBClusterArn"] not in wanted:
                continue
            identifier = cluster["DBClusterIdentifier"]
            for export in cluster.get("EnabledCloudwatchLogsExports", []):
                source = f"Aurora cluster {identifier}, {export} log"
                group = f"/aws/rds/cluster/{identifier}/{export}"
                found.append(Destination(source, LOG_GROUP, group))
    return found


def event_rules(client: Client, arns: Iterable[str]) -> list[Destination]:
    found = []
    for arn in arns:
        if ":events:" not in arn or ":rule/" not in arn:
            continue
        name = arn.split(":rule/", 1)[1]
        if "/" in name:
            continue  # a rule on another event bus
        matched = Metric("AWS/Events", "MatchedEvents", (("RuleName", name),))
        for target in client("events").list_targets_by_rule(Rule=name)["Targets"]:
            if ":log-group:" in target["Arn"]:
                source = f"EventBridge rule {name}"
                found.append(_arn_destination(source, target["Arn"], (matched,)))
    return found


def load_balancers(client: Client, arns: Iterable[str], account_id: str) -> list[Destination]:
    found = []
    for arn in arns:
        if ":loadbalancer/" not in arn:
            continue
        label = arn.split(":loadbalancer/", 1)[1]
        attributes = {
            entry["Key"]: entry["Value"]
            for entry in client("elbv2").describe_load_balancer_attributes(LoadBalancerArn=arn)[
                "Attributes"
            ]
        }
        requests = Metric("AWS/ApplicationELB", "RequestCount", (("LoadBalancer", label),))
        # The folder is where real logs go. The load balancer's test file, written when
        # logging is switched on, sits one level above it and proves nothing. Access and
        # connection logs with the same bucket and prefix share the folder, and this check
        # cannot tell them apart.
        for kind in ("access_logs", "connection_logs"):
            if attributes.get(f"{kind}.s3.enabled") != "true":
                continue
            prefix = attributes.get(f"{kind}.s3.prefix", "").strip("/")
            parts = (prefix, "AWSLogs", account_id, "elasticloadbalancing")
            path = "/".join(part for part in parts if part)
            target = f"{attributes[f'{kind}.s3.bucket']}/{path}/"
            source = f"Load balancer {label.split('/')[1]}, {kind.replace('_', ' ')}"
            found.append(Destination(source, S3, target, (requests,)))
    return found


def log_deliveries(client: Client, arns: Iterable[str], account_id: str) -> list[Destination]:
    """CloudWatch Logs deliveries (CloudFront's access logs are one) from tagged resources."""
    wanted = set(arns)
    logs = client("logs")
    sources = {
        source["name"]: source
        for source in logs.describe_delivery_sources().get("deliverySources", [])
        if wanted & set(source.get("resourceArns", []))
    }
    found = []
    for delivery in logs.describe_deliveries().get("deliveries", []):
        source = sources.get(delivery["deliverySourceName"])
        if source is None:
            continue
        name = delivery["deliveryDestinationArn"].rsplit(":", 1)[1]
        destination = logs.get_delivery_destination(name=name)["deliveryDestination"]
        target = destination["deliveryDestinationConfiguration"]["destinationResourceArn"]
        resource = source["resourceArns"][0]
        activity: tuple[Metric, ...] = ()
        if source.get("service") == "cloudfront":
            distribution = resource.rsplit("/", 1)[1]
            activity = (
                Metric(
                    "AWS/CloudFront",
                    "Requests",
                    (("DistributionId", distribution), ("Region", "Global")),
                ),
            )
        label = f"{source.get('service', 'log')} {resource.rsplit('/', 1)[-1]}, "
        label += f"{source.get('logType', 'logs').lower().replace('_', ' ')}"
        found_one = _arn_destination(label, target, activity)
        if found_one.kind == S3:
            suffix = (delivery.get("s3DeliveryConfiguration") or {}).get("suffixPath", "")
            # The fixed start of the path; anything after another variable differs per object.
            fixed = suffix.replace("{account-id}", account_id).split("{", 1)[0]
            bucket_and_prefix = found_one.target.rstrip("/") + "/" + fixed.lstrip("/")
            found_one = Destination(label, S3, bucket_and_prefix, activity)
        found.append(found_one)
    return found


def discover(client: Client, arns: list[str], account_id: str) -> list[Destination]:
    found = [
        *api_stages(client, arns),
        *lambda_functions(client, arns),
        *ecs_tasks(client, arns),
        *state_machines(client, arns),
        *flow_logs(client, arns),
        *web_acls(client, arns),
        *database_clusters(client, arns),
        *event_rules(client, arns),
        *load_balancers(client, arns, account_id),
        *log_deliveries(client, arns, account_id),
    ]
    return sorted(found, key=lambda d: d.source)


# --- Has anything arrived? ------------------------------------------------------------------


def log_group_last_event(logs: Any, group: str) -> dt.datetime | None:
    """When the log group last received an event; None if it never has. Raises if missing."""
    streams = logs.describe_log_streams(
        logGroupName=group, orderBy="LastEventTime", descending=True, limit=1
    )["logStreams"]
    for stream in streams:
        stamp = stream.get("lastIngestionTime") or stream.get("lastEventTimestamp")
        if stamp:
            return dt.datetime.fromtimestamp(stamp / 1000, dt.UTC)
    return None


def s3_has_object(s3: Any, target: str) -> bool:
    bucket, _, prefix = target.partition("/")
    return bool(s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1).get("KeyCount"))


def activity_total(
    cloudwatch: Any, metrics: tuple[Metric, ...], start: dt.datetime, end: dt.datetime
) -> float:
    total = 0.0
    for metric in metrics:
        points = cloudwatch.get_metric_statistics(
            Namespace=metric.namespace,
            MetricName=metric.name,
            Dimensions=[{"Name": name, "Value": value} for name, value in metric.dimensions],
            StartTime=start,
            EndTime=end,
            Period=86400,
            Statistics=["Sum"],
        )["Datapoints"]
        total += sum(point["Sum"] for point in points)
    return total


def judge(
    destination: Destination, client: Client, start: dt.datetime, end: dt.datetime
) -> Finding:
    if destination.kind == UNKNOWN:
        return Finding(destination, MISSING, "a kind of destination this script cannot read")
    try:
        if destination.kind == LOG_GROUP:
            last = log_group_last_event(client("logs"), destination.target)
            if last is not None:
                return Finding(destination, OK, f"last received {last:%Y-%m-%d %H:%M} UTC")
        elif s3_has_object(client("s3"), destination.target):
            return Finding(destination, OK, "has objects")
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code in {"ResourceNotFoundException", "NoSuchBucket"}:
            return Finding(destination, MISSING, "the destination does not exist")
        raise
    if not destination.activity:
        return Finding(destination, EMPTY, "nothing has ever arrived")
    count = activity_total(client("cloudwatch"), destination.activity, start, end)
    names = ", ".join(sorted({metric.name for metric in destination.activity}))
    if count > 0:
        detail = f"nothing has ever arrived, and the source was active ({names}: {count:,.0f})"
        return Finding(destination, EMPTY, detail)
    return Finding(
        destination, NOT_PROVEN, f"nothing has arrived; the source was idle ({names}: 0)"
    )


def log_report(findings: list[Finding], *, strict: bool) -> tuple[bool, list[str]]:
    lines = [f"Log destinations: {len(findings)} configured."]
    if not findings:
        lines.append("  FAILED: none found. Check the stack's tags, or use --before-deploy.")
        return False, lines
    width = max(len(finding.destination.source) for finding in findings)
    for finding in findings:
        target = f"{finding.destination.kind} {finding.destination.target}"
        lines.append(
            f"  {finding.verdict:<10} {finding.destination.source:<{width}}  {target}: "
            f"{finding.detail}"
        )
    failed = [f for f in findings if f.verdict in FAILURES or (strict and f.verdict == NOT_PROVEN)]
    unproven = sum(finding.verdict == NOT_PROVEN for finding in findings)
    if failed:
        lines.append(f"  FAILED: {len(failed)} of {len(findings)} log destinations.")
    else:
        lines.append(f"  ok: {len(findings) - unproven} receiving, {unproven} not proven.")
    return not failed, lines


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument(
        "--ai-services",
        action="store_true",
        help=(
            "only the AI services check (opt-out policy, Bedrock invocation logging, "
            "zero data retention)"
        ),
    )
    parser.add_argument(
        "--before-deploy",
        action="store_true",
        help="only the Lambda concurrency check (nothing is deployed yet)",
    )
    parser.add_argument(
        "--strict", action="store_true", help="fail on a log that is empty with an idle source"
    )
    parser.add_argument(
        "--days", type=int, default=DEFAULT_DAYS, help="how far back to count a source's activity"
    )
    args = parser.parse_args()

    region = pulumi("config", "get", "aws:region", stack=args.stack)
    session = boto3.Session(
        profile_name=pulumi("config", "get", "aws:profile", stack=args.stack),
        region_name=region,
    )
    clients: dict[str, Any] = {}

    def client(name: str) -> Any:
        if name not in clients:
            # The name is one of this script's own; boto3's stubs want a literal.
            clients[name] = session.client(name)  # type: ignore[call-overload]
        return clients[name]

    # First, and in every mode: it needs no deployed stack, and it decides whether any
    # document content may go to an AI service at all.
    ai_ok, lines = ai_services_report(client("organizations"), client("bedrock"), region)
    print("\n".join(lines) + "\n", flush=True)
    # Zero data retention (owner, 2026-12-01): part of the same check, in every mode.
    objects = config_objects(args.stack)
    retention_ok, lines = data_retention_report(
        lambda name: session.client("bedrock", region_name=name),
        models_listing(session, region),
        # The models endpoint's own account setting, and each named Region's list of models
        # (owner, 2026-12-06): read-only, with the caller's own credentials.
        endpoint=models_endpoint(session),
        region=region,
        regions_setting=stack_values(args.stack).get(RETENTION_REGIONS_KEY),
        models=objects[CATALOG_KEY],
        embedding=objects[EMBEDDING_KEY],
    )
    print("\n".join(lines) + "\n", flush=True)
    ai_ok = ai_ok and retention_ok
    if args.ai_services:
        return 0 if ai_ok else 1

    reserved = configured_reservations(stack_values(args.stack))
    enough, lines = concurrency_report(client("lambda"), client("service-quotas"), reserved)
    print("\n".join(lines), flush=True)
    if args.before_deploy:
        return 0 if ai_ok else 1

    outputs = json.loads(pulumi("stack", "output", "--json", stack=args.stack))
    functions = {
        "scan": outputs["pipeline_function_names"]["scan"],
        "tss": outputs["tss_function_name"],
    }
    reservations_ok, lines = reservation_report(client("lambda"), functions, reserved)
    print("\n" + "\n".join(lines), flush=True)

    logging_ok, lines = database_logging_report(client("rds"), outputs["db_cluster_identifier"])
    print("\n" + "\n".join(lines), flush=True)

    check_bucket_ok, lines = endpoint_check_report(
        client("s3vectors"), outputs.get(ENDPOINT_CHECK_OUTPUT)
    )
    print("\n" + "\n".join(lines), flush=True)

    sign_in_ok, lines = sign_in_report(client("cognito-idp"), outputs)
    print("\n" + "\n".join(lines), flush=True)

    tags = json.loads(pulumi("config", "get", "aws:defaultTags", stack=args.stack))["tags"]
    account_id = client("sts").get_caller_identity()["Account"]
    arns = tagged_resources(client("resourcegroupstaggingapi"), tags)
    end = dt.datetime.now(dt.UTC) - SETTLE
    start = end - dt.timedelta(days=args.days)
    findings = [judge(d, client, start, end) for d in discover(client, arns, account_id)]
    passed, lines = log_report(findings, strict=args.strict)
    print("\n" + "\n".join(lines))
    if not enough:
        print("\nThe Lambda concurrency warning above still stands.")
    if not reservations_ok:
        print("\nFAILED: a function's reserved concurrency is not what the stack says (above).")
    if not logging_ok:
        print("\nFAILED: what the database's own log may hold (above).")
    if not ai_ok:
        print("\nFAILED: the AI services check (at the top).")
    if not sign_in_ok:
        print("\nFAILED: our own sign-in addresses (above).")
    if not check_bucket_ok:
        # A return of its own: the line below is as it was (a test pins its text).
        print("\nFAILED: the S3 Vectors endpoint-check bucket (above).")
        return 1
    if not sign_in_ok:
        # The same: a return of its own.
        return 1
    return 0 if passed and reservations_ok and logging_ok and ai_ok else 1


if __name__ == "__main__":
    sys.exit(main())
