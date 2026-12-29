"""Run tests/isolation inside the VPC, against the real account, and print the results.

Usage (PowerShell, from the repository root):

    uv run scripts/run_isolation.py
    uv run scripts/run_isolation.py --tenant-a <tenant id> --tenant-b <tenant id>

The tests need two active business tenants. Without arguments, their IDs come from stack
config `isolationTenantIds` ("<id>,<id>"). The TSS and the database are private, so nothing
here runs on this machine.

**First, the endpoint policies.** A VPC endpoint's policy takes some minutes to take effect
after it is set (the Bedrock endpoint's took between 3 minutes 38 seconds and 6 minutes 36
seconds on 2026-11-29, and a test that ran in between failed for it). So before anything
else the script asks the isolation Lambda whether the Textract, Bedrock and S3 Vectors
endpoints refuse its role yet, and asks again every 20 seconds until all three do, for at
most 15 minutes. It says how long each took. If a refusal has not appeared by then, the run
fails and nothing else is started. Usually all refuse at once and this costs nothing. The
tests are unchanged: each still makes its call once and requires the refusal.

The S3 Vectors endpoint (stage 4a) is asked for the settings of an index that does not exist,
in a vector bucket that is no tenant's: its policy covers tenant resources only, so it must
refuse. Until the policy is in effect S3 Vectors answers that there is no such bucket, which
reads nothing and is not billed.

**An endpoint policy that gains an allow** cannot be seen from the isolation Lambda: only
the role the allow is for can show it. Stage 4a's deploy adds the embedding model to the
Bedrock endpoint's policy for the worker task's role, so the worker's probe (3 below) waits
there itself: while the endpoint still refuses its embedding call by the policy's own words,
it asks again every 20 seconds, for at most 15 minutes.

Then three things are started, and the script waits for each:

1. the isolation test Lambda (stack config `isolationTests: true`), which runs
   tests/isolation with pytest;
2. the provisioning task with its `probe` command, which tries, as the provisioning role,
   to read and write the tenants' objects and vectors. It must be refused every time.

3. the worker task with its `probe` command (build step 6, second half), which tries, as
   the worker's own role, to get storage credentials and a database session for anything
   but the one document its grant names, and checks the PDF sandbox's confinement on
   Fargate itself. The isolation Lambda prepares its fixture documents and grants first,
   ends one grant while the probe watches, and clears them afterwards.

   Since stage 3a the probe also asks the tenant's ingest model a fixed question, through the
   VPC's Bedrock endpoint (no tenant content). The question carries a marker made here for
   this run, which the model sends back. Afterwards every log group of the stack is searched
   for the marker: it may be in none, because no prompt or reply content is logged anywhere.

   Since stage 4a it also embeds one fixed sentence with the platform's embedding model and
   writes one vector to the first test tenant's index, under its own fixture document. Both
   carry the same marker, for the same search.

A fourth part runs here, with your credentials, because Cognito cannot be reached from the
VPC: `tests/isolation/cognito_clients.py` checks that neither portal app client may write
anything but `name`, and that a signed-in user's own token cannot change their
`custom:tenant_id` or `email` (on a throwaway replica pool it creates and deletes).

**Each part is a section with one of four outcomes** (owner, 2026-12-19): passed, failed,
did not finish, or not run. The run's last lines list every section with its outcome.

- A section that raises does not stop the sections after it, and is never a traceback: it is
  reported as "did not finish", by name, with the kind of error. (On 2026-12-19 IAM
  throttled the policy simulator at its last decision; the run ended in a traceback and the
  marker search never ran.)
- **A probe's results are read from its task's log, and they are whole only when the probe's
  own last line ("probe finished") is read and counts as many results as were read.** Until
  then the log is read again, every 5 seconds for at most 2 minutes after the task stopped.
  A probe whose results are not whole by then is a failed section, by name, with the reason:
  never "0 passed, 0 failed". (On 2026-12-18 the provisioning probe's 28 results were in its
  log four seconds after it wrote them, and the run reported none: CloudWatch Logs may
  return an empty page while more events are available, and the script took the first empty
  page for the end.)
- The first two sections gate the rest, as before: when one fails, the others are "not run".

Exits 1 unless every section passed.
"""

from __future__ import annotations

import argparse
import json
import shutil

# Runs the Pulumi CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from assay_infra import invitation
from tests.isolation import api_bedrock, cognito_clients

INFRA_DIR = Path(__file__).resolve().parent.parent / "infra"
DEFAULT_STACK = "pilartech/assay-platform/dev"
TENANTS_CONFIG_KEY = "isolationTenantIds"
MARKS = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}
# assay_infra.provisioning.CONTAINER_NAME: the container, and its log stream prefix.
PROBE_CONTAINER = "provision"
PROBE_COMMAND = "probe"
PROBE_STARTED_BY = "isolation-tests"
# assay_infra.pipeline.WORKER_CONTAINER, and assay_workers.worker.probe.READY_FOR_END.
WORKER_CONTAINER = "worker"
WORKER_READY_FOR_END = "ready_for_end"
# assay_workers.worker.probe.ENDPOINT_WAITED.
WORKER_ENDPOINT_WAITED = "endpoint_policy_waited"
WORKER_POLL_SECONDS = 5
# The probe's own checks take a few minutes; its wait for a changed endpoint policy (stage
# 4a) may add fifteen.
WORKER_PROBE_TIMEOUT_SECONDS = 1800
# CloudWatch Logs takes some seconds to make a new line searchable.
MARKER_SETTLE_SECONDS = 30
# How long a VPC endpoint's policy may take to be in effect after it was set, and how often
# the script asks. Seen on 2026-11-29: more than 3 minutes 38 seconds, less than 6 minutes 36.
ENDPOINT_POLICY_LIMIT_SECONDS = 900
ENDPOINT_POLICY_POLL_SECONDS = 20
# tests/isolation/endpoint_policies.py: its action, its endpoints, and the one answer that
# means a policy is in effect.
ENDPOINT_POLICIES_ACTION = "endpoint_policies"
ENDPOINT_POLICIES = ("bedrock", "s3vectors", "textract")
POLICY_IN_EFFECT = "refused_by_endpoint_policy"
POLICY_NOT_IN_EFFECT = "allowed"
# The stack's name for a vector bucket that must not exist (assay_infra.vectors).
ENDPOINT_CHECK_OUTPUT = "vectors_endpoint_check_bucket"
# A probe's last log line (assay_tss.provision.__main__, assay_workers.worker.probe): it
# counts the results the probe made.
PROBE_FINISHED = "probe finished"
# How long a stopped probe's results may take to be read whole from its log, and how often
# the log is read again. Seen on 2026-12-18: the lines were ingested four seconds after the
# probe wrote them.
PROBE_RESULTS_LIMIT_SECONDS = 120
PROBE_RESULTS_POLL_SECONDS = 5
# A log stream is read page by page until its token repeats. A probe's is a few pages.
LOG_PAGES_MAX = 2000

# --- Sections and their outcomes (owner, 2026-12-19) ---------------------------------------

PASSED, FAILED, NOT_FINISHED, NOT_RUN = "passed", "FAILED", "DID NOT FINISH", "not run"
BUCKET_SECTION = "no vector bucket has the endpoint check's name"
POLICIES_SECTION = "the endpoint policies are in effect"
TESTS_SECTION = "the isolation Lambda's tests"
PROVISIONING_SECTION = "the provisioning role's probe"
# Since 2026-12-27 each tenant has a cases bucket, made when its stack is next run. The
# provisioning role's probe reads its settings (assay_tss.provision.probe: the checks named
# "cases bucket: ..."), and is the one check that shows the bucket is there. A bucket that
# is not there answers that it does not exist, or, through the VPC's S3 endpoint, a refusal.
CASES_CHECK = "cases bucket:"
NO_SUCH_BUCKET = "error:NoSuchBucket"
DENIED = "denied"
NO_CASES_BUCKET_YET = (
    "\nA cases bucket's settings could not be read. If that tenant's stack has not been run "
    "since the cases bucket was added, the bucket does not exist yet: run "
    "`uv run scripts/update_tenants.py --preview`, then `uv run scripts/update_tenants.py`, "
    "then this again. If it has been run, the provisioning role's access to the bucket is "
    "not as written: stop and look."
)


def cases_bucket_not_read(check: dict[str, Any]) -> bool:
    """A failed settings check of a cases bucket whose bucket did not answer: it does not
    exist, or the role was refused where it expected an answer."""
    return (
        str(check.get("check", "")).startswith(CASES_CHECK)
        and str(check.get("expected")) != DENIED
        and str(check.get("outcome")) in (NO_SUCH_BUCKET, DENIED)
    )


WORKER_SECTION = "the worker task's probe"
COGNITO_SECTION = "the Cognito checks"
API_SECTION = "the API role's Bedrock permission"
MARKER_SECTION = "the marker search"
SECTIONS = (
    BUCKET_SECTION,
    POLICIES_SECTION,
    TESTS_SECTION,
    PROVISIONING_SECTION,
    WORKER_SECTION,
    COGNITO_SECTION,
    API_SECTION,
    MARKER_SECTION,
)


class NotFinished(RuntimeError):
    """A section could not finish, for a reason that is safe to print: fixed words, a
    service's error code and an operation's name. Never a request, which can hold a grant's
    token."""


def why(error: BaseException) -> str:
    """The kind of error that stopped a section, without its message: a service's message
    can repeat the request it refused, and a request can hold a grant's token."""
    if isinstance(error, NotFinished):
        return str(error)
    if isinstance(error, ClientError):
        code = str(error.response.get("Error", {}).get("Code", "unknown"))
        return f"{code} from {error.operation_name}"
    return type(error).__name__


class Outcomes:
    """Each section's outcome, in the run's order. A section that was never started is "not
    run"."""

    def __init__(self, say: Callable[[str], None] = print) -> None:
        self.states = dict.fromkeys(SECTIONS, NOT_RUN)
        self.say = say

    def run(self, name: str, section: Callable[[], bool]) -> bool:
        """Run one section. True when it passed. A section that raises did not finish: it is
        said by name, with the kind of error and no traceback, and the run goes on."""
        try:
            self.states[name] = PASSED if section() else FAILED
        except Exception as error:
            self.states[name] = NOT_FINISHED
            self.say(f"\nNOT FINISHED  {name}: {why(error)}")
        return self.states[name] == PASSED

    @property
    def ok(self) -> bool:
        return all(state == PASSED for state in self.states.values())

    def report(self) -> None:
        """The run's last lines: every section and its outcome."""
        width = max(len(state) for state in (PASSED, FAILED, NOT_FINISHED, NOT_RUN))
        self.say("\nSections:")
        for name, state in self.states.items():
            self.say(f"  {state.ljust(width)}  {name}")


def pulumi(*args: str, stack: str, check: bool = True) -> str:
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, *args, "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=check,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() if out.returncode == 0 else ""


def parse_tenants(value: str) -> tuple[uuid.UUID, uuid.UUID]:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if len(parts) != 2:
        raise ValueError(f"{TENANTS_CONFIG_KEY} must hold two tenant IDs separated by a comma")
    first, second = uuid.UUID(parts[0]), uuid.UUID(parts[1])
    if first == second:
        raise ValueError("the two tenant IDs must differ")
    return first, second


def report(result: dict[str, Any]) -> bool:
    """Print one line per test and the totals. True when every test passed."""
    for test in result.get("tests", []):
        print(f"{MARKS.get(test['outcome'], test['outcome'].upper())}  {test['test']}")
        if test.get("detail"):
            print("      " + test["detail"].replace("\n", "\n      "))
    totals = ", ".join(f"{result.get(k, 0)} {k}" for k in ("passed", "failed", "skipped"))
    print(f"\n{totals}")
    return bool(result.get("ok"))


# --- The provisioning role's probe ---------------------------------------------------------


def probe_overrides(tenants: tuple[uuid.UUID, uuid.UUID]) -> dict[str, Any]:
    return {
        "containerOverrides": [
            {
                "name": PROBE_CONTAINER,
                "environment": [
                    {"name": "PROVISION_COMMAND", "value": PROBE_COMMAND},
                    {"name": "PROBE_TENANTS", "value": ",".join(str(t) for t in tenants)},
                ],
            }
        ]
    }


def probe_checks(messages: list[str]) -> list[dict[str, Any]]:
    """The probe's results, from the task's JSON log lines."""
    checks = []
    for message in messages:
        try:
            entry = json.loads(message)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("message") == "probe" and "check" in entry:
            checks.append(entry)
    return checks


def report_probe(checks: list[dict[str, Any]], exit_code: int | None) -> bool:
    """Print one line per check. True when the task exited 0 and every check held."""
    for check in checks:
        mark = "PASS" if check.get("ok") else "FAIL"
        tenant = str(check.get("tenant_id", ""))[:8]
        print(
            f"{mark}  provisioning role, tenant {tenant}: {check['check']} "
            f"(expected {check.get('expected')}, was {check.get('outcome')})"
        )
    failed = [c for c in checks if not c.get("ok")]
    if any(cases_bucket_not_read(c) for c in failed):
        print(NO_CASES_BUCKET_YET)
    print(
        f"\n{len(checks) - len(failed)} passed, {len(failed)} failed (task exit code {exit_code})"
    )
    return bool(checks) and not failed and exit_code == 0


def log_messages(logs: Any, group: str, stream: str) -> list[str]:
    """Every line of a log stream, from its head.

    **An empty page is not the end.** AWS: "A returned page might only be partially full, or
    even empty", and "If you have reached the end of the stream, it returns the same token
    you passed in." So the stream is read until the token repeats, and never only until a
    page comes back empty (the fault of 2026-12-18)."""
    messages: list[str] = []
    token: str | None = None
    for _ in range(LOG_PAGES_MAX):
        kwargs: dict[str, Any] = {
            "logGroupName": group,
            "logStreamName": stream,
            "startFromHead": True,
        }
        if token:
            kwargs["nextToken"] = token
        page = logs.get_log_events(**kwargs)
        messages += [event["message"] for event in page["events"]]
        if page["nextForwardToken"] == token:
            return messages
        token = page["nextForwardToken"]
    raise NotFinished(f"a log stream had more than {LOG_PAGES_MAX} pages, and was not read whole")


class ProbeResults(NamedTuple):
    """What was read of a stopped probe's log, and whether it is whole."""

    messages: list[str]
    # How many result lines were read, and how many the probe's last line counts (None when
    # that line was not read).
    read: int
    counted: int | None
    waited: float
    reads: int

    @property
    def whole(self) -> bool:
        return self.counted is not None and self.counted == self.read

    @property
    def missing(self) -> str:
        """Why the results are not whole, in words."""
        if self.counted is None:
            return f'{self.read} result lines and no "{PROBE_FINISHED}" line'
        return f"{self.read} result lines, where the probe's last line counts {self.counted}"


def probe_count(messages: list[str]) -> tuple[int, int | None]:
    """How many result lines a probe's log has, and how many its last line counts."""
    read, counted = 0, None
    for message in messages:
        try:
            entry = json.loads(message)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("message") == "probe" and "check" in entry:
            read += 1
        elif entry.get("message") == PROBE_FINISHED and isinstance(entry.get("checks"), int):
            counted = entry["checks"]
    return read, counted


def wait_for_probe_results(
    read: Callable[[], list[str]],
    *,
    limit: float = PROBE_RESULTS_LIMIT_SECONDS,
    interval: float = PROBE_RESULTS_POLL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> ProbeResults:
    """Read a stopped probe's log until its results are whole, for at most `limit` seconds.

    The named condition: the probe's own last line ("probe finished") is read, and it counts
    exactly as many results as were read. A log that is still empty, or has some results and
    no last line, is read again: its lines can arrive after the task has stopped. The caller
    decides what an answer that is not whole means; here nothing is judged."""
    started = clock()
    reads = 0
    while True:
        messages = read()
        reads += 1
        count, counted = probe_count(messages)
        results = ProbeResults(messages, count, counted, clock() - started, reads)
        if results.whole or results.waited + interval > limit:
            return results
        sleep(interval)


def stream_reader(logs: Any, group: str, stream: str) -> Callable[[], list[str]]:
    """Reads one log stream whole. A stream that does not exist yet has no lines yet."""

    def read() -> list[str]:
        try:
            return log_messages(logs, group, stream)
        except logs.exceptions.ResourceNotFoundException:
            return []

    return read


def say_probe_wait(who: str, results: ProbeResults, say: Callable[[str], None] = print) -> None:
    """How long the results took to be read whole, when they were not there at once. Printed,
    never judged."""
    if results.whole and results.reads > 1:
        say(
            f"NOTE  {who}: its results were read whole after {minutes(results.waited)} "
            f"({results.reads} reads of its log)"
        )


def results_not_whole(
    section: str, results: ProbeResults, task: dict[str, Any], exit_code: int | None, where: str
) -> str:
    """The one line for a probe whose results could not be read whole: a failure, by name,
    with the reason."""
    return (
        f"FAIL  {section}: its results were not read whole. The task stopped "
        f"(exit code {exit_code}; {task.get('stoppedReason')}), and after "
        f"{minutes(results.waited)} and {results.reads} reads its log had {results.missing}. "
        f"Nothing is known of what it found. See {where}."
    )


def run_probe(session: boto3.Session, stack: str, tenants: tuple[uuid.UUID, uuid.UUID]) -> bool:
    cluster = pulumi("stack", "output", "provisioning_cluster_name", stack=stack)
    task_definition = pulumi("stack", "output", "provisioning_task_definition_arn", stack=stack)
    log_group = pulumi("stack", "output", "provisioning_log_group", stack=stack)
    subnet = pulumi("stack", "output", "workload_subnet_id", stack=stack)
    security_group = pulumi("stack", "output", "workload_security_group_id", stack=stack)

    ecs = session.client("ecs")
    print(f"\nRunning the provisioning role's probe in cluster {cluster} ...", flush=True)
    started = ecs.run_task(
        cluster=cluster,
        taskDefinition=task_definition,
        launchType="FARGATE",
        platformVersion="LATEST",
        count=1,
        startedBy=PROBE_STARTED_BY,
        networkConfiguration={
            "awsvpcConfiguration": {
                "subnets": [subnet],
                "securityGroups": [security_group],
                "assignPublicIp": "DISABLED",
            }
        },
        overrides=probe_overrides(tenants),
    )
    if started.get("failures") or not started.get("tasks"):
        print(f"The probe task did not start: {started.get('failures')}", file=sys.stderr)
        return False
    task_arn = started["tasks"][0]["taskArn"]
    ecs.get_waiter("tasks_stopped").wait(
        cluster=cluster, tasks=[task_arn], WaiterConfig={"Delay": 6, "MaxAttempts": 100}
    )
    task = ecs.describe_tasks(cluster=cluster, tasks=[task_arn])["tasks"][0]
    exit_code = task["containers"][0].get("exitCode")
    stream = f"{PROBE_CONTAINER}/{PROBE_CONTAINER}/{task_arn.rsplit('/', 1)[-1]}"
    results = wait_for_probe_results(stream_reader(session.client("logs"), log_group, stream))
    say_probe_wait("provisioning role", results)
    if not results.whole:
        # Never "0 passed, 0 failed": results that were not read are not results.
        print(
            results_not_whole(
                PROVISIONING_SECTION,
                results,
                task,
                exit_code,
                f"log stream {stream} in {log_group}",
            )
        )
        return False
    return report_probe(probe_checks(results.messages), exit_code)


# --- The worker task's probe --------------------------------------------------------------


def invoke_runner(session: boto3.Session, function: str, payload: dict[str, Any]) -> Any:
    client = session.client("lambda", config=Config(read_timeout=120, retries={"max_attempts": 0}))
    response = client.invoke(
        FunctionName=function,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    result = json.loads(response["Payload"].read() or b"null")
    if "FunctionError" in response or not isinstance(result, dict):
        # The function's error, never the request: the request can hold grant tokens.
        raise NotFinished(f"the isolation Lambda failed on {payload.get('action')}")
    return result


def minutes(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole} seconds" if whole < 60 else f"{whole // 60} min {whole % 60} s"


def wait_for_endpoint_policies(
    ask: Callable[[list[str]], dict[str, str]],
    *,
    limit: float = ENDPOINT_POLICY_LIMIT_SECONDS,
    interval: float = ENDPOINT_POLICY_POLL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> bool:
    """Wait until each endpoint's policy refuses the isolation Lambda's role, for at most
    `limit` seconds. True when every one does.

    `ask(endpoints)` makes one call through each named endpoint and answers
    `refused_by_endpoint_policy`, `allowed`, or how else the call ended. Only the first
    counts: a refusal for another reason, or no answer at all, is asked about again like an
    answered call, and fails the wait if it is still the answer at the limit. An endpoint
    that has refused is not asked again.
    """
    started = clock()
    pending = list(ENDPOINT_POLICIES)
    answered = dict.fromkeys(pending, 0)
    last: dict[str, str] = {}
    announced = False
    while True:
        answers = ask(pending)
        elapsed = clock() - started
        for endpoint in list(pending):
            last[endpoint] = answers.get(endpoint, "no_answer")
            if last[endpoint] == POLICY_IN_EFFECT:
                pending.remove(endpoint)
                waited = "at once" if not announced else f"after {minutes(elapsed)} of waiting"
                billed = (
                    f"; {answered[endpoint]} of this run's calls through it were answered "
                    "first, each one billed"
                    if answered[endpoint]
                    else ""
                )
                say(
                    f"PASS  the {endpoint} endpoint's policy is in effect: refused {waited}{billed}"
                )
            elif last[endpoint] == POLICY_NOT_IN_EFFECT:
                answered[endpoint] += 1
        if not pending:
            return True
        if elapsed + interval > limit:
            for endpoint in pending:
                say(
                    f"FAIL  the {endpoint} endpoint's policy did not refuse the isolation role "
                    f"within {minutes(limit)} (the last answer was {last[endpoint]})"
                )
            return False
        if not announced:
            announced = True
            waiting = ", ".join(f"{endpoint} ({last[endpoint]})" for endpoint in pending)
            say(
                f"An endpoint policy is not in effect yet: {waiting}. Asking again every "
                f"{minutes(interval)}, for at most {minutes(limit)} ..."
            )
        sleep(interval)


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


def report_endpoint_check_bucket(
    s3vectors: Any, name: str, say: Callable[[str], None] = print
) -> bool:
    """The S3 Vectors endpoint is asked about an index in a vector bucket that is no tenant's
    and is never created, and the isolation role may read that one index's settings (owner,
    2026-11-30). So no vector bucket of that name may exist: asked with the caller's own
    credentials, before anything else runs."""
    if not name:
        say(
            f"FAIL  the stack has no output {ENDPOINT_CHECK_OUTPUT}. Deploy the stack first "
            "(`pulumi up`, or `uv run scripts/dev_sleep.py wake`): the name is the program's."
        )
        return False
    if vector_bucket_exists(s3vectors, name):
        say(
            f"FAIL  a vector bucket named {name} exists. The isolation role may read the "
            "settings of an index in it. Nothing of this project creates it: find out who "
            "did, and delete it."
        )
        return False
    say(f"PASS  no vector bucket named {name} exists (the S3 Vectors endpoint check's resource)")
    return True


def run_endpoint_check_bucket(session: boto3.Session, stack: str) -> bool:
    name = pulumi("stack", "output", ENDPOINT_CHECK_OUTPUT, stack=stack, check=False)
    return report_endpoint_check_bucket(session.client("s3vectors"), name)


def run_endpoint_policies(session: boto3.Session, stack: str) -> bool:
    function = pulumi("stack", "output", "isolation_function_name", stack=stack)
    print(
        "Checking that the Textract, Bedrock and S3 Vectors endpoint policies are in effect "
        f"(asked of {function}) ...",
        flush=True,
    )

    def ask(endpoints: list[str]) -> dict[str, str]:
        result = invoke_runner(
            session, function, {"action": ENDPOINT_POLICIES_ACTION, "endpoints": endpoints}
        )
        answers = result.get("answers")
        return {str(k): str(v) for k, v in answers.items()} if isinstance(answers, dict) else {}

    try:
        return wait_for_endpoint_policies(ask)
    except RuntimeError:
        # A function deployed before this script knew the question takes it for a test run
        # and fails: the stack is older than this script, and nothing can be said either way.
        print(
            f"FAIL  {function} could not answer the endpoint policy question. If the stack was "
            "deployed before this script learned to ask it, deploy the stack first (`pulumi "
            "up`, or `uv run scripts/dev_sleep.py wake`): the question is in the isolation "
            "function's image."
        )
        return False


def new_marker() -> str:
    """This run's marker for the probe's fixed prompt: 32 hexadecimal characters that mean
    nothing and occur nowhere else (assay_workers.worker.probe.MARKER)."""
    return uuid.uuid4().hex


def stack_log_groups(logs: Any, name_prefix: str) -> list[str]:
    """Every log group of the stack: each has the stack's name prefix in its name (the
    functions', the tasks', the state machines', the database's, the API's, the firewall's,
    the flow log's)."""
    groups: list[str] = []
    for page in logs.get_paginator("describe_log_groups").paginate():
        groups += [g["logGroupName"] for g in page["logGroups"] if name_prefix in g["logGroupName"]]
    return sorted(groups)


def groups_with_marker(logs: Any, groups: list[str], marker: str, since_ms: int) -> list[str]:
    """The log groups that hold the marker in a line written since `since_ms`."""
    found = []
    for group in groups:
        pages = logs.get_paginator("filter_log_events").paginate(
            logGroupName=group, startTime=since_ms, filterPattern=f'"{marker}"'
        )
        if any(page.get("events") for page in pages):
            found.append(group)
    return found


def report_marker(groups: list[str], found: list[str]) -> bool:
    """True when the stack has log groups and none of them holds the marker."""
    if not groups:
        print("FAIL  the stack's log groups were not found, so none was searched")
        return False
    if found:
        print(f"FAIL  the fixed prompt's marker was logged, in: {', '.join(found)}")
        return False
    print(f"PASS  the fixed prompt's marker is in none of the stack's {len(groups)} log groups")
    return True


def run_marker_search(session: boto3.Session, stack: str, marker: str, since_ms: int) -> bool:
    print(
        f"\nSearching the stack's logs for the fixed prompt's marker "
        f"(after {MARKER_SETTLE_SECONDS} seconds, for the last lines to arrive) ...",
        flush=True,
    )
    time.sleep(MARKER_SETTLE_SECONDS)
    logs = session.client("logs")
    groups = stack_log_groups(logs, f"assay-{stack.rsplit('/', 1)[-1]}")
    return report_marker(groups, groups_with_marker(logs, groups, marker, since_ms))


def worker_overrides(cases: dict[str, Any]) -> dict[str, Any]:
    return {
        "containerOverrides": [
            {
                "name": WORKER_CONTAINER,
                "environment": [
                    {"name": "WORKER_COMMAND", "value": PROBE_COMMAND},
                    {"name": "PROBE_CASES", "value": json.dumps(cases, separators=(",", ":"))},
                ],
            }
        ]
    }


def worker_entries(messages: list[str]) -> list[dict[str, Any]]:
    entries = []
    for message in messages:
        try:
            entry = json.loads(message)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("message") == "probe":
            entries.append(entry)
    return entries


def report_package_text(outcome: str) -> bool:
    """One line: the session that reads a draft package's text back reads the object the
    worker task's probe wrote. Not one of the probe's own checks, so not in their count."""
    held = outcome == "allowed"
    print(
        f"{'PASS' if held else 'FAIL'}  what the worker task read from a draft package is read "
        f"back by a session of its own (expected allowed, was {outcome})"
    )
    return held


def report_package_text_checks(checks: list[dict[str, Any]]) -> bool:
    """One line for each check on what the worker task's probe wrote as a draft package's
    text: who is refused reading it, and the one session that removes it. Not the probe's
    own checks, so not in their count. No checks at all is no pass."""
    held = 0
    for check in checks:
        ok = check.get("outcome") == check.get("expected")
        held += ok
        print(
            f"{'PASS' if ok else 'FAIL'}  what was read from a draft package: {check.get('check')} "
            f"(expected {check.get('expected')}, was {check.get('outcome')})"
        )
    print(f"{held} of {len(checks)} held")
    return bool(checks) and held == len(checks)


def report_worker_probe(entries: list[dict[str, Any]], exit_code: int | None) -> bool:
    """Print one line per check. True when the task exited 0 and every check held."""
    checks = [e for e in entries if "check" in e]
    for check in checks:
        mark = "PASS" if check.get("ok") else "FAIL"
        print(
            f"{mark}  worker task: {check['check']} "
            f"(expected {check.get('expected')}, was {check.get('outcome')})"
        )
    failed = [c for c in checks if not c.get("ok")]
    for waited in (e for e in entries if e.get("signal") == WORKER_ENDPOINT_WAITED):
        # The probe's own wait for an endpoint policy that had just gained an allow (stage
        # 4a): how long that policy took to be in effect, as the worker task saw it.
        print(
            "NOTE  worker task: the Bedrock endpoint's policy refused the embedding call "
            f"at first; it was answered after {waited.get('seconds')} seconds "
            f"({waited.get('calls')} calls)"
        )
    print(
        f"\n{len(checks) - len(failed)} passed, {len(failed)} failed (task exit code {exit_code})"
    )
    return bool(checks) and not failed and exit_code == 0


def run_worker_probe(
    session: boto3.Session, stack: str, tenants: tuple[uuid.UUID, uuid.UUID], marker: str
) -> bool:
    function = pulumi("stack", "output", "isolation_function_name", stack=stack)
    cluster = pulumi("stack", "output", "worker_cluster_name", stack=stack)
    task_definition = pulumi("stack", "output", "worker_task_definition_arn", stack=stack)
    log_group = pulumi("stack", "output", "worker_log_group", stack=stack)
    subnet = pulumi("stack", "output", "workload_subnet_id", stack=stack)
    security_group = pulumi("stack", "output", "workload_security_group_id", stack=stack)
    names = {"tenant_a": str(tenants[0]), "tenant_b": str(tenants[1])}

    print(f"\nRunning the worker task's probe in cluster {cluster} ...", flush=True)
    cases = invoke_runner(session, function, {"action": "worker_fixture", **names})["cases"]
    # Added here, after the Lambda's answer: the Lambda is never given the marker.
    cases["marker"] = marker
    ecs, logs = session.client("ecs"), session.client("logs")
    try:
        started = ecs.run_task(
            cluster=cluster,
            taskDefinition=task_definition,
            launchType="FARGATE",
            platformVersion="LATEST",
            count=1,
            startedBy=PROBE_STARTED_BY,
            networkConfiguration={
                "awsvpcConfiguration": {
                    "subnets": [subnet],
                    "securityGroups": [security_group],
                    "assignPublicIp": "DISABLED",
                }
            },
            overrides=worker_overrides(cases),
        )
        if started.get("failures") or not started.get("tasks"):
            print(f"The worker probe did not start: {started.get('failures')}", file=sys.stderr)
            return False
        task_arn = started["tasks"][0]["taskArn"]
        stream = f"{WORKER_CONTAINER}/{WORKER_CONTAINER}/{task_arn.rsplit('/', 1)[-1]}"
        ended = False
        deadline = time.monotonic() + WORKER_PROBE_TIMEOUT_SECONDS
        task: dict[str, Any] = {}
        while time.monotonic() < deadline:
            task = ecs.describe_tasks(cluster=cluster, tasks=[task_arn])["tasks"][0]
            if not ended:
                # The probe has bound a session to this grant and is watching it. End it now.
                try:
                    entries = worker_entries(log_messages(logs, log_group, stream))
                except logs.exceptions.ResourceNotFoundException:
                    entries = []  # the task has not written a line yet
                if any(e.get("signal") == WORKER_READY_FOR_END for e in entries):
                    invoke_runner(
                        session,
                        function,
                        {
                            "action": "end_worker_grant",
                            **names,
                            "document_id": cases["to_end"]["document_id"],
                        },
                    )
                    ended = True
            if task.get("lastStatus") == "STOPPED":
                break
            time.sleep(WORKER_POLL_SECONDS)
        exit_code = (task.get("containers") or [{}])[0].get("exitCode")
        where = f"log stream {stream} in {log_group}"
        if task.get("lastStatus") != "STOPPED":
            print(
                f"FAIL  {WORKER_SECTION}: the task had not stopped after "
                f"{minutes(WORKER_PROBE_TIMEOUT_SECONDS)} (it was {task.get('lastStatus')}). "
                f"Nothing is known of what it found. See {where}."
            )
            return False
        results = wait_for_probe_results(stream_reader(logs, log_group, stream))
        say_probe_wait("worker task", results)
        if not results.whole:
            print(results_not_whole(WORKER_SECTION, results, task, exit_code, where))
            return False
        # Before the cleanup withdraws the package: the session that reads a package's text
        # back is issued for a ready package only.
        answer = invoke_runner(
            session,
            function,
            {
                "action": "package_text",
                **names,
                "package_id": cases["package"]["package_id"],
                "other_tenant_package_id": cases["other_tenant_package"]["package_id"],
            },
        )
        read_back = report_package_text(str(answer.get("outcome")))
        read_back = report_package_text_checks(answer.get("checks") or []) and read_back
        return report_worker_probe(worker_entries(results.messages), exit_code) and read_back
    finally:
        invoke_runner(session, function, {"action": "worker_cleanup", **names})


def run_cognito_clients(session: boto3.Session, stack: str) -> bool:
    print("\nChecking the portal app clients against Cognito ...", flush=True)
    checks = cognito_clients.run(
        session,
        rotated={
            kind: pulumi("stack", "output", f"{kind}_refresh_token_rotation", stack=stack) == "true"
            for kind in ("tenant", "platform")
        },
        tenant=(
            pulumi("stack", "output", "tenant_user_pool_id", stack=stack),
            pulumi("stack", "output", "tenant_app_client_id", stack=stack),
        ),
        platform=(
            pulumi("stack", "output", "platform_user_pool_id", stack=stack),
            pulumi("stack", "output", "platform_app_client_id", stack=stack),
        ),
        name_prefix=f"assay-{stack.rsplit('/', 1)[-1]}",
        tenant_mfa_required=(
            pulumi("stack", "output", "tenant_mfa_required", stack=stack) == "true"
        ),
        pre_token_function=pulumi("stack", "output", "pre_token_function_name", stack=stack),
        # Each pool's own invitation: the tenant pool's links to the portal's set-up page
        # (owner, 2026-12-21).
        invitation={"tenant": written_setup_invitation, "platform": written_invitation},
        # The tenant pool's set-up client, which that page uses.
        setup_client=pulumi("stack", "output", "tenant_setup_client_id", stack=stack),
        # Each pool's own sign-in address and their certificate (owner, 2026-12-18).
        sign_in={
            kind: pulumi("stack", "output", f"{kind}_sign_in_host", stack=stack)
            for kind in ("tenant", "platform")
        },
        sign_in_certificate=pulumi("stack", "output", "sign_in_certificate_arn", stack=stack),
    )
    return report_cognito(checks)


def written_invitation(sign_in_url: str, days: int, sign_in_host: str) -> dict[str, str]:
    """The program's invitation for a portal at this address, this many days, and a pool
    whose sign-in pages are at this host."""
    return invitation.write(sign_in_url, days, sign_in_host).as_cognito()


def written_setup_invitation(sign_in_url: str, days: int, sign_in_host: str) -> dict[str, str]:
    """The program's invitation for the tenant pool (owner, 2026-12-21): its link goes to the
    portal's own set-up page, so it names no sign-in host. The host is taken, as every
    writer takes it, and not used."""
    del sign_in_host
    return invitation.write_setup(sign_in_url, days).as_cognito()


def run_replica_only(session: boto3.Session, stack: str) -> bool:
    """The replica pool's checks alone (`--replica-only`): a throwaway user pool is made,
    used and deleted, and nothing deployed is called but two reads of the tenant pool and
    its client. For a change to a pool's settings that is not deployed yet (the invitation
    email, 2026-12-14): the replica shows what Cognito does with it before a real pool is
    changed. It uses this working tree's code. No billed call. It takes about four minutes:
    one of the set-up client's checks waits until a challenge's session has expired."""
    print("\nRunning the replica pool's checks alone ...", flush=True)
    checks = cognito_clients.replica_attempt(
        session,
        session.client("cognito-idp"),
        tenant_pool=pulumi("stack", "output", "tenant_user_pool_id", stack=stack),
        tenant_client=pulumi("stack", "output", "tenant_app_client_id", stack=stack),
        name_prefix=f"assay-{stack.rsplit('/', 1)[-1]}",
        # The replica is of the tenant pool.
        invitation=written_setup_invitation,
        # Only here: the set-up client's expired session, which waits three minutes.
        session_expiry=True,
    )
    return report_cognito(checks)


def report_cognito(checks: list[cognito_clients.Check]) -> bool:
    for check in checks:
        mark = "PASS" if check.ok else "FAIL"
        # A wait's note (how long, how many early refusals) is printed, never judged.
        note = f" [{check.note}]" if check.note else ""
        print(f"{mark}  {check.check} (expected {check.expected}, was {check.outcome}){note}")
    failed = [c for c in checks if not c.ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    return bool(checks) and not failed


def run_api_bedrock(session: boto3.Session, stack: str) -> bool:
    """The API role's Bedrock permission, by IAM's policy simulator (owner, 2026-12-07)."""
    print("\nJudging the API role's Bedrock permission with IAM's policy simulator ...", flush=True)
    query_profiles = json.loads(
        pulumi("stack", "output", "api_query_profile_arns", "--json", stack=stack)
    )
    if not query_profiles:
        print("SKIP  the stack gives the API no query model")
        return True
    try:
        checks = api_bedrock.run(
            session.client("iam"),
            role_arn=pulumi("stack", "output", "api_task_role_arn", stack=stack),
            endpoint=pulumi("stack", "output", "bedrock_endpoint_id", stack=stack),
            query_profiles=query_profiles,
            other_profiles=json.loads(
                pulumi("stack", "output", "ingest_profile_arns", "--json", stack=stack)
            ),
            embedding_model=pulumi("stack", "output", "embedding_model_arn", stack=stack),
        )
    except api_bedrock.Throttled as throttled:
        # The decisions IAM did give stand as they are; the one it never gave is not a
        # decision, and the section did not finish.
        report_api_bedrock(throttled.checks)
        raise NotFinished(
            f"IAM throttled the policy simulator {throttled.tries} times in "
            f'{minutes(throttled.seconds)} at "{throttled.at}", and gave no decision. '
            f"{len(throttled.checks)} decisions were made before it; the rest were not asked for"
        ) from None
    return report_api_bedrock(checks)


def report_api_bedrock(checks: list[api_bedrock.Check]) -> bool:
    for check in checks:
        mark = "PASS" if check.ok else "FAIL"
        print(f"{mark}  {check.check} (expected {check.expected}, was {check.outcome})")
    failed = [c for c in checks if not c.ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    return bool(checks) and not failed


def run_tests(session: boto3.Session, stack: str, tenants: tuple[uuid.UUID, uuid.UUID]) -> bool:
    function = pulumi("stack", "output", "isolation_function_name", stack=stack)
    # A paused database takes a while to resume; the function's own timeout is 300 seconds.
    client = session.client("lambda", config=Config(read_timeout=330, retries={"max_attempts": 0}))
    print(
        f"Running tests/isolation in {function} for {tenants[0]} and {tenants[1]} ...", flush=True
    )
    response = client.invoke(
        FunctionName=function,
        InvocationType="RequestResponse",
        Payload=json.dumps({"tenant_a": str(tenants[0]), "tenant_b": str(tenants[1])}).encode(),
    )
    payload = json.loads(response["Payload"].read() or b"null")
    if "FunctionError" in response or not isinstance(payload, dict):
        print(json.dumps(payload, indent=2), file=sys.stderr)
        print("The isolation test run itself failed.", file=sys.stderr)
        return False
    return report(payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--tenant-a", type=uuid.UUID)
    parser.add_argument("--tenant-b", type=uuid.UUID)
    parser.add_argument("--stack", default=DEFAULT_STACK)
    parser.add_argument(
        "--replica-only",
        action="store_true",
        help="run only the replica user pool's checks (made, used and deleted; nothing "
        "deployed is changed and no billed call is made), with this working tree's code",
    )
    args = parser.parse_args()

    if args.replica_only:
        profile = pulumi("config", "get", "aws:profile", stack=args.stack)
        region = pulumi("config", "get", "aws:region", stack=args.stack)
        session = boto3.Session(profile_name=profile, region_name=region)
        if not run_replica_only(session, args.stack):
            print("The replica pool's checks did not all pass.", file=sys.stderr)
            return 1
        print("Every check on the replica pool passed. Nothing else was run.")
        return 0

    if args.tenant_a and args.tenant_b:
        tenants = (args.tenant_a, args.tenant_b)
    elif args.tenant_a or args.tenant_b:
        parser.error("give both --tenant-a and --tenant-b, or neither")
    else:
        configured = pulumi("config", "get", TENANTS_CONFIG_KEY, stack=args.stack, check=False)
        if not configured:
            sys.exit(
                f"No test tenants: pass --tenant-a and --tenant-b, or set stack config "
                f"{TENANTS_CONFIG_KEY} to the two tenant IDs."
            )
        tenants = parse_tenants(configured)

    profile = pulumi("config", "get", "aws:profile", stack=args.stack)
    region = pulumi("config", "get", "aws:region", stack=args.stack)
    session = boto3.Session(profile_name=profile, region_name=region)

    outcomes = Outcomes()
    # First of all: the vector bucket the S3 Vectors endpoint is asked about must not exist.
    if not outcomes.run(BUCKET_SECTION, lambda: run_endpoint_check_bucket(session, args.stack)):
        print("Nothing else was run.", file=sys.stderr)
        outcomes.report()
        return 1
    # Before anything that depends on them: an endpoint policy that was just set is not in
    # effect at once. Nothing else runs until each is seen to refuse.
    if not outcomes.run(POLICIES_SECTION, lambda: run_endpoint_policies(session, args.stack)):
        print(
            "An endpoint policy is not in effect. Nothing else was run: read the policy on "
            "the endpoint, and run this again.",
            file=sys.stderr,
        )
        outcomes.report()
        return 1
    print()
    marker, since_ms = new_marker(), int(time.time() * 1000)
    # Each section runs whatever became of the one before it (owner, 2026-12-19).
    outcomes.run(TESTS_SECTION, lambda: run_tests(session, args.stack, tenants))
    outcomes.run(PROVISIONING_SECTION, lambda: run_probe(session, args.stack, tenants))
    outcomes.run(WORKER_SECTION, lambda: run_worker_probe(session, args.stack, tenants, marker))
    outcomes.run(COGNITO_SECTION, lambda: run_cognito_clients(session, args.stack))
    outcomes.run(API_SECTION, lambda: run_api_bedrock(session, args.stack))
    outcomes.run(MARKER_SECTION, lambda: run_marker_search(session, args.stack, marker, since_ms))
    # The run's last lines: which sections passed, failed or did not finish.
    outcomes.report()
    if not outcomes.ok:
        print("Isolation tests did not all pass.")
        return 1
    print("Every isolation test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
