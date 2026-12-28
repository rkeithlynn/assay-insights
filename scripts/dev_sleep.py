"""Put the development stack to sleep, or wake it (the light variant; owner, 2026-11-28).

Usage (PowerShell, from the repository root):

    uv run scripts/dev_sleep.py status     # read-only: asleep or awake, and the database
    uv run scripts/dev_sleep.py sleep
    uv run scripts/dev_sleep.py wake

**This script runs `pulumi up`**, which is the owner's to run: run it yourself. `pulumi up`
shows its own preview and asks before it changes anything; answering no leaves the stack and
its config as they were.

Asleep, the stack keeps everything that holds data or state and every security control. Three
things change, all through stack config `sleep` and nothing outside Pulumi:

1. The API service has no task.
2. The sweeper's schedule and the monthly partition job's schedule are disabled.
3. The API's 5xx alarm sends nothing (a load balancer with no target answers 503).

With nothing connecting to it, the database pauses by itself after its auto-pause time.

`sleep` refuses while a document is in progress (a running execution or task, or a queue that
is not empty). `wake` ends with the migration, the isolation suite and `check_deployment.py`,
in that order (the deployment check reads logs the isolation run has just written), and exits
1 unless all three pass. The isolation suite's tenants come from stack config
`isolationTenantIds`; each run costs one Textract page and one small model call.

**An endpoint policy the update just set is not in effect at once** (minutes, on 2026-11-29).
The isolation run therefore begins by waiting until the Textract and Bedrock endpoints are
seen to refuse its role, for at most 15 minutes, and says how long each took; if a refusal
has not appeared by then it fails, and so does the wake. Nothing here skips that wait, and
the deployment check runs only after it.

**`sleep` and `wake` deploy this folder as it stands**, so each begins by printing the
commit the folder is at and that commit's subject, before `pulumi up` shows its preview
(owner, 2026-12-21, after three wakes begun on the wrong commit in one day). A second line
follows only if tracked files other than the stack's config differ from that commit.

**`sleep` changes nothing but the sleep** (owner, 2026-12-28, after a sleep begun on a
folder that held another head started to deploy that head). Before `pulumi up` asks anything,
`sleep` reads a preview of its own, which changes nothing, and refuses if anything but the
four resources a sleep changes would change, or if one of them would change in any other
way. It then says what else would change and which commit the folder is at, and puts the
config back. A preview it cannot read is refused too. `wake` has no such guard: a wake is
how a change is deployed.

Development only. Two guards, each enough by itself: this script refuses any stack but the
development stack, and the Pulumi program refuses `sleep` on a stack whose config lacks
`allowSleep` (and refuses `allowSleep` on any other stack).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil

# Runs the Pulumi CLI and this repository's own scripts, with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

REPO_ROOT = Path(__file__).resolve().parent.parent
INFRA_DIR = REPO_ROOT / "infra"
SCRIPTS_DIR = REPO_ROOT / "scripts"
DEFAULT_STACK = "pilartech/assay-platform/dev"
# assay_infra.config.SLEEP_STACK: the one stack that may sleep.
SLEEP_STACK = "dev"
SLEEP_KEY = "sleep"
ALLOW_KEY = "allowSleep"
TENANTS_KEY = "isolationTenantIds"
# The stack output that names the state machine which reads a draft package.
PACKAGES_STATE_MACHINE = "pipeline_packages_state_machine_arn"
# The one line of the stack's config this script changes, and nothing else in the file.
SLEEP_LINE = re.compile(r'^(?P<head>\s+[\w-]+:sleep:\s*)"(?P<value>true|false)"(?P<tail>\s*)$')
# What the stack does after waking, in order. Each is one of this repository's scripts.
# `run_isolation.py` waits first for the endpoint policies to be in effect (above).
WAKE_CHECKS = ("migrate.py", "run_isolation.py", "check_deployment.py")
SERVICE_WAIT_SECONDS = 600
CAPACITY_METRIC = "ServerlessDatabaseCapacity"


# The commands that run `pulumi up` on this folder, and so say first which commit it is at.
DEPLOYING = ("sleep", "wake")
GIT_SECONDS = 20


def _git(*args: str) -> str | None:
    """One git command's output in this repository, or None if git could not answer."""
    exe = shutil.which("git")
    if exe is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603  # nosec B603
            [exe, "-C", REPO_ROOT.as_posix(), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_SECONDS,
        )
    except OSError, subprocess.SubprocessError:
        return None
    return result.stdout if result.returncode == 0 else None


def commit_lines(
    git: Callable[..., str | None] = _git, config: str = "infra/Pulumi.dev.yaml"
) -> list[str]:
    """What this folder would deploy: its commit and that commit's subject, as one line.
    A second line only if tracked files other than the stack's config (whose `sleep` line
    this script itself changes) differ from the commit: the update deploys the folder, not
    the commit."""
    head = (git("log", "-1", "--format=%h%x09%s") or "").strip()
    if not head:
        return ["Commit: could not be read (is git on PATH, and is this a checkout?)"]
    short, _, subject = head.partition("\t")
    branch = (git("rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    where = "detached" if branch in ("", "HEAD") else f"branch {branch}"
    lines = [f"Commit {short} ({where}): {subject}"]
    status = git("status", "--porcelain", "--untracked-files=no")
    if status is None:
        lines.append("  Whether the folder differs from that commit could not be read.")
        return lines
    changed = [
        line[3:].strip().strip('"')
        for line in status.splitlines()
        if len(line) > 3 and line[3:].strip().strip('"') != config
    ]
    if changed:
        lines.append(
            f"  {len(changed)} tracked file{'s' if len(changed) != 1 else ''} in this folder "
            "differ from that commit, and the update deploys the folder as it is: "
            + ", ".join(changed[:5])
            + (" ..." if len(changed) > 5 else "")
        )
    return lines


# What a sleep changes, and the only properties of each it may change: the resource's type,
# how its Pulumi name ends, and the properties (`api.py`, `pipeline.py`, `migrations.py`).
SLEEP_CHANGES: dict[tuple[str, str], frozenset[str]] = {
    ("aws:ecs/service:Service", "-api-service"): frozenset({"desiredCount"}),
    ("aws:cloudwatch/metricAlarm:MetricAlarm", "-api-5xx-alarm"): frozenset({"actionsEnabled"}),
    ("aws:scheduler/schedule:Schedule", "-pipeline-sweep"): frozenset({"state"}),
    ("aws:scheduler/schedule:Schedule", "-db-migrate-partitions"): frozenset({"state"}),
}
# A step of a preview that changes nothing: the resource stays, or is only read.
NO_CHANGE = frozenset({"same", "read", "refresh"})
OTHERS_SHOWN = 20


class PreviewUnread(Exception):
    """The preview could not be made or is not of the form this script knows."""


def other_changes(preview: Any) -> list[str]:
    """Everything a preview (`pulumi preview --json`) would change beyond a sleep's own
    changes, one line a resource: the operation, the resource's name and type, and which of
    its properties. Names only: a preview holds values, and none is ever said."""
    steps = preview.get("steps") if isinstance(preview, dict) else None
    if not isinstance(steps, list) or not steps:
        raise PreviewUnread("it lists no resources")
    others: list[str] = []
    for step in steps:
        op = step.get("op") if isinstance(step, dict) else None
        urn = step.get("urn") if isinstance(step, dict) else None
        if not isinstance(op, str) or not isinstance(urn, str) or urn.count("::") < 3:
            raise PreviewUnread("a line of it is not of the form this script knows")
        if op in NO_CHANGE:
            continue
        kind, name = urn.split("::", 2)[2].split("::", 1)
        kind = kind.rsplit("$", 1)[-1]
        reasons = step.get("diffReasons")
        changed = {str(reason) for reason in reasons} if isinstance(reasons, list) else set()
        allowed = next(
            (
                properties
                for (its_kind, ending), properties in SLEEP_CHANGES.items()
                if kind == its_kind and name.endswith(ending)
            ),
            frozenset[str](),
        )
        # An update that does not say what it changes is not known to be the sleep's.
        if op == "update" and changed and changed <= allowed:
            continue
        what = f" ({', '.join(sorted(changed))})" if changed else ""
        others.append(f"{op} {name}, {kind}{what}")
    return sorted(set(others))


def guard_sleep(tools: Tools, commit: Callable[[], list[str]]) -> None:
    """Refuse unless the sleep's own preview changes the sleep's own resources and nothing
    else. The config's `sleep` line is already set, so the preview is of the sleep itself."""
    try:
        others = other_changes(tools.preview())
    except PreviewUnread as unread:
        raise Refused(
            f"the sleep's preview could not be read: {unread}. Nothing was changed. If the AWS "
            "sign-in has expired, sign in and try again."
        ) from unread
    if not others:
        return
    shown = others[:OTHERS_SHOWN]
    more = len(others) - len(shown)
    raise Refused(
        "this folder is not what is deployed: a sleep from it would also change "
        f"{len(others)} other resource{'s' if len(others) != 1 else ''}.\n  "
        + "\n  ".join(shown + ([f"... and {more} more"] if more else []))
        + "\nThis folder is at:\n  "
        + "\n  ".join(commit())
        + "\nNothing was changed. Check out the commit that is deployed, then sleep again. "
        "To deploy this folder, use wake."
    )


class Refused(Exception):
    """The script will not do this. The message says why; nothing was changed."""


class Tools(Protocol):
    """Everything the script touches outside itself, so the tests can stand in for it."""

    def config_get(self, key: str) -> str: ...
    def outputs(self) -> dict[str, Any]: ...
    def preview(self) -> Any: ...
    def pulumi_up(self) -> int: ...
    def run_script(self, name: str) -> int: ...
    def busy(self, outputs: dict[str, Any]) -> list[str]: ...
    def wait_for_api(self, outputs: dict[str, Any]) -> bool: ...
    def report(self, outputs: dict[str, Any]) -> list[str]: ...


def stack_name(stack: str) -> str:
    """`dev` of `pilartech/assay-platform/dev`."""
    return stack.rsplit("/", 1)[-1]


def config_file(stack: str, infra_dir: Path = INFRA_DIR) -> Path:
    return infra_dir / f"Pulumi.{stack_name(stack)}.yaml"


def check_stack(stack: str) -> None:
    """Guard 1: only the development stack."""
    if stack_name(stack) != SLEEP_STACK:
        raise Refused(
            f"{stack!r} is not the development stack. Only {SLEEP_STACK!r} may sleep or be woken "
            "by this script."
        )


def read_sleep(path: Path) -> bool:
    """The stack config's `sleep` value, from the file itself."""
    values = [
        match["value"]
        for line in path.read_text(encoding="utf-8").splitlines()
        if (match := SLEEP_LINE.match(line))
    ]
    if len(values) != 1:
        raise Refused(f'{path.name} must have exactly one `sleep: "true"` or `"false"` line')
    return values[0] == "true"


def write_sleep(path: Path, asleep: bool) -> None:
    """Change that one line and nothing else: the rest of the file, its comments and its line
    endings stay byte for byte."""
    read_sleep(path)  # exactly one such line, or refuse
    text = path.read_bytes().decode("utf-8")
    lines = text.splitlines(keepends=True)
    value = "true" if asleep else "false"
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        match = SLEEP_LINE.match(body)
        if match:
            ending = line[len(body) :]
            lines[index] = f'{match["head"]}"{value}"{match["tail"]}{ending}'
    path.write_bytes("".join(lines).encode("utf-8"))


def prepare(stack: str, tools: Tools, path: Path) -> dict[str, Any]:
    """Both guards and the stack's outputs, before anything is changed."""
    check_stack(stack)
    if tools.config_get(ALLOW_KEY).strip().lower() != "true":
        raise Refused(f"this stack's config does not have {ALLOW_KEY}: it may not sleep")
    read_sleep(path)
    return tools.outputs()


def change(asleep: bool, tools: Tools, path: Path, say: Callable[[str], None]) -> bool:
    """Set `sleep` in the stack's config and run `pulumi up`. If the update does not finish
    (declined at its prompt, or failed), the config goes back to what it was. A sleep is
    guarded first (`guard_sleep`), and a refused one puts the config back too."""
    before = read_sleep(path)
    write_sleep(path, asleep)
    if asleep:
        say("Reading the sleep's own preview, which changes nothing ...")
        try:
            guard_sleep(tools, commit_lines)
        except BaseException:
            write_sleep(path, before)
            raise
    code = tools.pulumi_up()
    if code != 0:
        write_sleep(path, before)
        say(
            f"`pulumi up` did not finish (exit code {code}). {path.name} is back as it was. "
            "If the update failed partway, run `pulumi preview` and read it before anything else."
        )
        return False
    return True


def sleep(stack: str, tools: Tools, path: Path, say: Callable[[str], None]) -> int:
    outputs = prepare(stack, tools, path)
    busy = tools.busy(outputs)
    if busy:
        raise Refused(
            "work is in progress; the stack does not sleep until it is done:\n  "
            + "\n  ".join(busy)
        )
    if not change(True, tools, path, say):
        return 1
    say("Asleep: no API task, both schedules disabled, the API's 5xx alarm sends nothing.")
    say("The database pauses once nothing has connected to it for its auto-pause time.")
    say("Read it with: uv run scripts/dev_sleep.py status")
    return 0


def wake(stack: str, tools: Tools, path: Path, say: Callable[[str], None]) -> int:
    outputs = prepare(stack, tools, path)
    if not tools.config_get(TENANTS_KEY).strip():
        raise Refused(f"stack config {TENANTS_KEY} is not set: the isolation suite needs it")
    if not change(False, tools, path, say):
        return 1
    # The update can add outputs; read them again.
    outputs = tools.outputs()
    failed: list[str] = []
    if not tools.wait_for_api(outputs):
        failed.append("the API service did not become stable")
    for name in WAKE_CHECKS:
        say(f"\n--- {name} ---")
        if tools.run_script(name) != 0:
            failed.append(f"{name} did not pass")
            if name == WAKE_CHECKS[0]:
                # Without the migration the later checks would only report its absence.
                break
    if failed:
        say("\nThe stack is awake, and NOT verified:\n  " + "\n  ".join(failed))
        return 1
    say("\nAwake and verified: the migration, the isolation suite and the deployment check passed.")
    return 0


def status(stack: str, tools: Tools, path: Path, say: Callable[[str], None]) -> int:
    check_stack(stack)
    outputs = tools.outputs()
    say(f"stack config `sleep`: {'true' if read_sleep(path) else 'false'}")
    say(f"deployed as asleep:   {str(bool(outputs.get('sleeping'))).lower()}")
    for line in tools.report(outputs):
        say(line)
    return 0


# --- The real tools ------------------------------------------------------------------------


class RealTools:
    def __init__(self, stack: str) -> None:
        self.stack = stack
        self._session: Any = None

    def _pulumi(self, *args: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
        exe = shutil.which("pulumi")
        if exe is None:
            sys.exit("pulumi CLI not found on PATH")
        return subprocess.run(  # noqa: S603  # nosec B603
            [exe, *args, "--stack", self.stack, "--cwd", INFRA_DIR.as_posix()],
            check=False,
            capture_output=capture,
            text=True,
        )

    def config_get(self, key: str) -> str:
        result = self._pulumi("config", "get", key)
        return result.stdout.strip() if result.returncode == 0 else ""

    def outputs(self) -> dict[str, Any]:
        result = self._pulumi("stack", "output", "--json")
        if result.returncode != 0:
            sys.exit(f"could not read the stack's outputs:\n{result.stderr.strip()}")
        outputs: dict[str, Any] = json.loads(result.stdout)
        return outputs

    def preview(self) -> Any:
        result = self._pulumi("preview", "--json", "--non-interactive")
        if result.returncode != 0:
            # Its output can hold a resource's values: only that it failed is said.
            raise PreviewUnread(f"`pulumi preview` failed (exit code {result.returncode})")
        try:
            return json.loads(result.stdout)
        except ValueError as error:
            raise PreviewUnread("its answer is not JSON") from error

    def pulumi_up(self) -> int:
        # Not captured: `pulumi up` shows its preview and asks its own question.
        return self._pulumi("up", capture=False).returncode

    def run_script(self, name: str) -> int:
        return subprocess.run(  # noqa: S603  # nosec B603
            [sys.executable, (SCRIPTS_DIR / name).as_posix(), "--stack", self.stack], check=False
        ).returncode

    def _client(self, service: str) -> Any:
        if self._session is None:
            import boto3

            self._session = boto3.Session(
                profile_name=self.config_get("aws:profile") or None,
                region_name=self.config_get("aws:region"),
            )
        return self._session.client(service)

    def busy(self, outputs: dict[str, Any]) -> list[str]:
        """Why the stack is not idle: running executions and tasks, and queued messages."""
        reasons: list[str] = []
        states = self._client("stepfunctions")
        machines = ["pipeline_state_machine_arn", "provisioning_state_machine_arn"]
        # The read of a draft package. A stack deployed before it has no such output.
        if outputs.get(PACKAGES_STATE_MACHINE):
            machines.append(PACKAGES_STATE_MACHINE)
        for key in machines:
            running = states.list_executions(
                stateMachineArn=outputs[key], statusFilter="RUNNING", maxResults=10
            )["executions"]
            if running:
                reasons.append(f"{len(running)} running execution(s): {key}")
        ecs = self._client("ecs")
        for key in ("worker_cluster_name", "provisioning_cluster_name"):
            tasks = ecs.list_tasks(cluster=outputs[key], desiredStatus="RUNNING")["taskArns"]
            if tasks:
                reasons.append(f"{len(tasks)} running task(s): {key}")
        sqs = self._client("sqs")
        counts = (
            "ApproximateNumberOfMessages",
            "ApproximateNumberOfMessagesNotVisible",
            "ApproximateNumberOfMessagesDelayed",
        )
        for key in ("ingest_queue_url", "auth_events_queue_url"):
            attributes = sqs.get_queue_attributes(QueueUrl=outputs[key], AttributeNames=counts)
            waiting = sum(int(attributes["Attributes"].get(name, 0)) for name in counts)
            if waiting:
                reasons.append(f"{waiting} message(s) waiting: {key}")
        return reasons

    def wait_for_api(self, outputs: dict[str, Any]) -> bool:
        from botocore.exceptions import WaiterError

        print("\nWaiting for the API service's task ...", flush=True)
        waiter = self._client("ecs").get_waiter("services_stable")
        try:
            waiter.wait(
                cluster=outputs["api_cluster_name"],
                services=[outputs["api_service_name"]],
                WaiterConfig={"Delay": 15, "MaxAttempts": SERVICE_WAIT_SECONDS // 15},
            )
        except WaiterError:
            return False
        return True

    def report(self, outputs: dict[str, Any]) -> list[str]:
        """Read-only: the API service, the two schedules and the database's capacity."""
        lines: list[str] = []
        service = self._client("ecs").describe_services(
            cluster=outputs["api_cluster_name"], services=[outputs["api_service_name"]]
        )["services"][0]
        lines.append(
            f"API service: {service['desiredCount']} wanted, {service['runningCount']} running"
        )
        scheduler = self._client("scheduler")
        for name in outputs.get("schedule_names", []):
            lines.append(f"schedule {name}: {scheduler.get_schedule(Name=name)['State']}")
        cluster = outputs.get("db_cluster_identifier")
        if cluster:
            now = dt.datetime.now(dt.UTC)
            points = self._client("cloudwatch").get_metric_statistics(
                Namespace="AWS/RDS",
                MetricName=CAPACITY_METRIC,
                Dimensions=[{"Name": "DBClusterIdentifier", "Value": cluster}],
                StartTime=now - dt.timedelta(hours=1),
                EndTime=now,
                Period=300,
                Statistics=["Maximum"],
            )["Datapoints"]
            lines.extend(capacity_lines(points))
        return lines


def utc_offset(moment: dt.datetime) -> str:
    """A time's offset from UTC, as `UTC-05:00`."""
    minutes = int((moment.utcoffset() or dt.timedelta()).total_seconds()) // 60
    sign = "-" if minutes < 0 else "+"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def capacity_lines(points: list[dict[str, Any]], zone: dt.tzinfo | None = None) -> list[str]:
    """The database's capacity over the last hour, and whether it is paused now: its latest
    five minutes at zero ACU.

    Each row shows its time twice, and says which is which: this machine's local time (or
    `zone`'s), then UTC in brackets. The AWS SDK hands back each reading's time in the local
    zone, and the rows once printed that under a heading that said UTC (owner, 2026-11-29).
    A time is never printed as it arrives: it is converted to each of the two first."""
    if not points:
        return ["database capacity: no data in the last hour"]
    ordered = sorted(points, key=lambda point: point["Timestamp"])
    latest = ordered[-1]["Timestamp"].astimezone(zone)
    lines = [
        "database capacity (ACU, the most in each five minutes; "
        f"local time, {utc_offset(latest)}, with UTC in brackets):"
    ]
    for point in ordered:
        local, utc = point["Timestamp"].astimezone(zone), point["Timestamp"].astimezone(dt.UTC)
        lines.append(f"  {local:%H:%M} ({utc:%H:%M} UTC)  {point['Maximum']:.1f}")
    paused = ordered[-1]["Maximum"] == 0
    lines.append(f"database paused now: {'yes' if paused else 'no'}")
    return lines


COMMANDS: dict[str, Callable[[str, Tools, Path, Callable[[str], None]], int]] = {
    "status": status,
    "sleep": sleep,
    "wake": wake,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--stack", default=DEFAULT_STACK)
    args = parser.parse_args()
    if args.command in DEPLOYING:
        # First, before the preview: which commit this folder is at.
        for line in commit_lines(config=config_file(args.stack).relative_to(REPO_ROOT).as_posix()):
            print(line, flush=True)
    try:
        return COMMANDS[args.command](
            args.stack, RealTools(args.stack), config_file(args.stack), print
        )
    except Refused as refused:
        print(f"Refused: {refused}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
