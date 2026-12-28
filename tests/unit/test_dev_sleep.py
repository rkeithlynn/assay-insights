"""scripts/dev_sleep.py, and the program's side of sleep (owner, 2026-11-28; light variant).

Asleep means three things and nothing else: no API task, both schedules disabled, the API's
5xx alarm sending nothing. Only the development stack may sleep, by two guards that each
refuse alone. Sleep refuses while work is in progress; wake ends with the migration, the
isolation suite and the deployment check, and says so plainly when one does not pass.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pulumi
import pytest

from assay_infra import config as infra_config
from assay_infra.config import schedule_state, sleep_setting
from assay_infra.database import Database
from assay_infra.migrations import MigrationRunner
from assay_infra.network import Network
from tests.unit import test_infra_auth_api as api_tests
from tests.unit import test_infra_pipeline as pipeline_tests
from tests.unit.conftest import ACCOUNT_ID, REGION, after_settled, registered
from tests.unit.test_infra_data import DB, NET

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "dev_sleep.py"
DEV = "pilartech/assay-platform/dev"
STACK_FILE = """\
config:
  aws:region: us-east-1
  # A comment that mentions sleep: "true" and must stay as it is.
  assay-platform:allowSleep: "true"
  assay-platform:sleep: "false"
  assay-platform:isolationTenantIds: "a,b"
"""


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dev_sleep", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["dev_sleep"] = module
    spec.loader.exec_module(module)
    return module


class FakeTools:
    """Stands in for Pulumi, AWS and the repository's other scripts, and records the order."""

    def __init__(
        self,
        *,
        config: dict[str, str] | None = None,
        busy: list[str] | None = None,
        up: int = 0,
        scripts: dict[str, int] | None = None,
        api_stable: bool = True,
    ) -> None:
        self.config = {"allowSleep": "true", "isolationTenantIds": "a,b"} | (config or {})
        self._busy = busy or []
        self._up = up
        self._scripts = scripts or {}
        self._api_stable = api_stable
        self.calls: list[str] = []
        self.sleep_when_updated: bool | None = None
        self.path: Path | None = None

    def config_get(self, key: str) -> str:
        return self.config.get(key, "")

    def outputs(self) -> dict[str, Any]:
        return {"sleeping": False}

    def preview(self) -> Any:
        # A sleep of the folder that is deployed: nothing else would change
        # (tests/unit/test_dev_sleep_guard.py has the rest).
        return {"steps": [{"op": "same", "urn": "urn:pulumi:dev::p::pulumi:pulumi:Stack::s"}]}

    def pulumi_up(self) -> int:
        self.calls.append("pulumi up")
        if self.path is not None:
            self.sleep_when_updated = 'sleep: "true"' in self.path.read_text().splitlines()[4]
        return self._up

    def run_script(self, name: str) -> int:
        self.calls.append(name)
        return self._scripts.get(name, 0)

    def busy(self, outputs: dict[str, Any]) -> list[str]:
        self.calls.append("busy?")
        return self._busy

    def wait_for_api(self, outputs: dict[str, Any]) -> bool:
        self.calls.append("wait for the API")
        return self._api_stable

    def report(self, outputs: dict[str, Any]) -> list[str]:
        return ["API service: 0 wanted, 0 running"]


def _file(tmp_path: Path, text: str = STACK_FILE) -> Path:
    path = tmp_path / "Pulumi.dev.yaml"
    path.write_bytes(text.encode("utf-8"))
    return path


def _run(
    script: ModuleType, command: str, tools: FakeTools, path: Path, stack: str = DEV
) -> tuple[int, list[str]]:
    said: list[str] = []
    tools.path = path
    code: int = script.COMMANDS[command](stack, tools, path, said.append)
    return code, said


# --- The two guards ------------------------------------------------------------------------


@pytest.mark.parametrize("stack", ["pilartech/assay-platform/staging", "production", "dev2", ""])
@pytest.mark.parametrize("command", ["sleep", "wake", "status"])
def test_the_script_refuses_every_stack_but_dev(
    script: ModuleType, tmp_path: Path, stack: str, command: str
) -> None:
    tools, path = FakeTools(), _file(tmp_path)
    with pytest.raises(script.Refused, match="not the development stack"):
        _run(script, command, tools, path, stack=stack)
    assert tools.calls == []
    assert path.read_text() == STACK_FILE


@pytest.mark.parametrize("command", ["sleep", "wake"])
@pytest.mark.parametrize("value", ["", "false", "yes"])
def test_the_script_refuses_a_stack_whose_config_does_not_allow_sleep(
    script: ModuleType, tmp_path: Path, command: str, value: str
) -> None:
    tools, path = FakeTools(config={"allowSleep": value}), _file(tmp_path)
    with pytest.raises(script.Refused, match="allowSleep"):
        _run(script, command, tools, path)
    assert "pulumi up" not in tools.calls
    assert path.read_text() == STACK_FILE


def test_the_program_refuses_sleep_without_allow_sleep_and_allow_sleep_off_dev() -> None:
    assert sleep_setting(sleep=None, allowed=None, stack="production") is False
    assert sleep_setting(sleep=False, allowed=True, stack="dev") is False
    assert sleep_setting(sleep=True, allowed=True, stack="dev") is True
    # Guard 2a: `sleep` counts only where the stack's own config allows it.
    for allowed in (None, False):
        with pytest.raises(ValueError, match="allowSleep"):
            sleep_setting(sleep=True, allowed=allowed, stack="dev")
    # Guard 2b: no other stack may carry `allowSleep`, asleep or not.
    for stack in ("staging", "production", "dev2"):
        for asleep in (None, False, True):
            with pytest.raises(ValueError, match="dev stack only"):
                sleep_setting(sleep=asleep, allowed=True, stack=stack)


def test_the_script_and_the_program_name_the_same_stack(script: ModuleType) -> None:
    assert script.SLEEP_STACK == infra_config.SLEEP_STACK == "dev"
    assert script.stack_name(script.DEFAULT_STACK) == "dev"


def test_only_the_dev_stack_file_allows_sleep_and_it_is_committed_awake() -> None:
    for path in sorted((REPO_ROOT / "infra").glob("Pulumi.*.yaml")):
        text = path.read_text(encoding="utf-8")
        if path.name == "Pulumi.dev.yaml":
            assert 'assay-platform:allowSleep: "true"' in text
            assert "assay-platform:isolationTenantIds:" in text
        else:
            assert "allowSleep" not in text, path.name
            assert ":sleep:" not in text, path.name


# --- The one line of config ----------------------------------------------------------------


def test_only_the_sleep_line_changes_and_the_rest_stays_byte_for_byte(
    script: ModuleType, tmp_path: Path
) -> None:
    for ending in ("\n", "\r\n"):
        text = STACK_FILE.replace("\n", ending)
        path = _file(tmp_path, text)
        assert script.read_sleep(path) is False
        script.write_sleep(path, True)
        assert script.read_sleep(path) is True
        assert path.read_bytes().decode() == text.replace(
            'assay-platform:sleep: "false"', 'assay-platform:sleep: "true"'
        )
        script.write_sleep(path, False)
        assert path.read_bytes().decode() == text


@pytest.mark.parametrize(
    "text",
    [
        "config:\n  aws:region: us-east-1\n",
        STACK_FILE + '  assay-platform:sleep: "true"\n',
        STACK_FILE.replace('sleep: "false"', "sleep: maybe"),
    ],
)
def test_a_file_without_exactly_one_sleep_line_is_refused(
    script: ModuleType, tmp_path: Path, text: str
) -> None:
    path = _file(tmp_path, text)
    with pytest.raises(script.Refused, match="exactly one"):
        script.read_sleep(path)
    with pytest.raises(script.Refused):
        script.write_sleep(path, True)
    assert path.read_text() == text


# --- Sleep ---------------------------------------------------------------------------------


def test_sleep_sets_the_config_runs_the_update_and_leaves_it_asleep(
    script: ModuleType, tmp_path: Path
) -> None:
    tools, path = FakeTools(), _file(tmp_path)
    code, said = _run(script, "sleep", tools, path)
    assert code == 0
    assert tools.calls == ["busy?", "pulumi up"]
    # The update ran with the config already changed, and it stays changed.
    assert tools.sleep_when_updated is True
    assert script.read_sleep(path) is True
    assert any("Asleep" in line for line in said)


def test_sleep_refuses_while_work_is_in_progress(script: ModuleType, tmp_path: Path) -> None:
    tools = FakeTools(busy=["1 running execution(s): pipeline_state_machine_arn"])
    path = _file(tmp_path)
    with pytest.raises(script.Refused, match="work is in progress"):
        _run(script, "sleep", tools, path)
    assert tools.calls == ["busy?"]
    assert path.read_text() == STACK_FILE


@pytest.mark.parametrize("command", ["sleep", "wake"])
def test_an_update_that_does_not_finish_puts_the_config_back(
    script: ModuleType, tmp_path: Path, command: str
) -> None:
    start = STACK_FILE if command == "sleep" else STACK_FILE.replace('"false"', '"true"')
    tools, path = FakeTools(up=255), _file(tmp_path, start)
    code, said = _run(script, command, tools, path)
    assert code == 1
    assert path.read_text() == start
    assert any("back as it was" in line for line in said)
    # Nothing is checked after an update that did not happen.
    assert not set(tools.calls) & set(script.WAKE_CHECKS)


# --- Wake ----------------------------------------------------------------------------------


def test_wake_ends_with_the_migration_the_isolation_suite_and_the_deployment_check(
    script: ModuleType, tmp_path: Path
) -> None:
    tools = FakeTools()
    path = _file(tmp_path, STACK_FILE.replace('"false"', '"true"'))
    code, said = _run(script, "wake", tools, path)
    assert code == 0
    assert tools.calls == [
        "pulumi up",
        "wait for the API",
        "migrate.py",
        "run_isolation.py",
        "check_deployment.py",
    ]
    assert tools.sleep_when_updated is False
    assert script.read_sleep(path) is False
    assert said[-1].strip().startswith("Awake and verified")


@pytest.mark.parametrize("failing", ["run_isolation.py", "check_deployment.py"])
def test_wake_fails_and_says_which_check_did_not_pass(
    script: ModuleType, tmp_path: Path, failing: str
) -> None:
    tools = FakeTools(scripts={failing: 1})
    path = _file(tmp_path, STACK_FILE.replace('"false"', '"true"'))
    code, said = _run(script, "wake", tools, path)
    assert code == 1
    # Both checks still run: one failure does not hide the other's result.
    assert tools.calls[-2:] == ["run_isolation.py", "check_deployment.py"]
    assert "NOT verified" in said[-1] and failing in said[-1]
    # The stack is awake all the same, and its config says so.
    assert script.read_sleep(path) is False


def test_wake_stops_at_a_failed_migration(script: ModuleType, tmp_path: Path) -> None:
    tools = FakeTools(scripts={"migrate.py": 1})
    path = _file(tmp_path, STACK_FILE.replace('"false"', '"true"'))
    code, said = _run(script, "wake", tools, path)
    assert code == 1
    assert tools.calls[-1] == "migrate.py"
    assert "migrate.py did not pass" in said[-1]


def test_wake_fails_if_the_api_never_becomes_stable(script: ModuleType, tmp_path: Path) -> None:
    tools = FakeTools(api_stable=False)
    path = _file(tmp_path, STACK_FILE.replace('"false"', '"true"'))
    code, said = _run(script, "wake", tools, path)
    assert code == 1
    assert "the API service did not become stable" in said[-1]


def test_wake_needs_the_isolation_tenants_before_it_changes_anything(
    script: ModuleType, tmp_path: Path
) -> None:
    tools = FakeTools(config={"isolationTenantIds": ""})
    start = STACK_FILE.replace('"false"', '"true"')
    path = _file(tmp_path, start)
    with pytest.raises(script.Refused, match="isolationTenantIds"):
        _run(script, "wake", tools, path)
    assert tools.calls == []
    assert path.read_text() == start


def test_every_wake_check_is_a_script_that_exists_and_takes_the_stack(script: ModuleType) -> None:
    assert script.WAKE_CHECKS == ("migrate.py", "run_isolation.py", "check_deployment.py")
    for name in script.WAKE_CHECKS:
        source = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert 'add_argument("--stack"' in source, name


# --- Status --------------------------------------------------------------------------------


def test_the_database_is_reported_paused_only_when_its_latest_reading_is_zero(
    script: ModuleType,
) -> None:
    at = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.UTC)

    def points(*values: float) -> list[dict[str, Any]]:
        return [
            {"Timestamp": at + dt.timedelta(minutes=5 * i), "Maximum": value}
            for i, value in enumerate(values)
        ]

    assert script.capacity_lines(points(0.5, 0.5, 0.0))[-1] == "database paused now: yes"
    assert script.capacity_lines(points(0.0, 0.0, 0.5))[-1] == "database paused now: no"
    # Out of order as CloudWatch returns them: the latest reading still decides.
    assert script.capacity_lines(list(reversed(points(0.5, 0.0))))[-1] == "database paused now: yes"
    assert script.capacity_lines([]) == ["database capacity: no data in the last hour"]


def test_a_readings_time_is_shown_as_local_time_and_as_utc_each_labelled(
    script: ModuleType,
) -> None:
    """Owner, 2026-11-29: the rows read 10:35 to 11:30 under a heading that said UTC, when it
    was 11:36 Eastern. The AWS SDK hands back each reading's time in the machine's own zone,
    and it was printed as it came. Now each row is converted, and shows local time and UTC."""
    eastern = dt.timezone(dt.timedelta(hours=-5))
    # 16:30 UTC, as the SDK returns it on a machine in US Eastern: 11:30 at UTC-05:00.
    as_returned = dt.datetime(2026, 11, 29, 11, 30, tzinfo=eastern)
    earlier = as_returned - dt.timedelta(minutes=5)
    points: list[dict[str, Any]] = [
        {"Timestamp": as_returned, "Maximum": 0.0},
        {"Timestamp": earlier, "Maximum": 0.5},
    ]

    lines = script.capacity_lines(points, eastern)
    assert lines == [
        "database capacity (ACU, the most in each five minutes; "
        "local time, UTC-05:00, with UTC in brackets):",
        "  11:25 (16:25 UTC)  0.5",
        "  11:30 (16:30 UTC)  0.0",
        "database paused now: yes",
    ]
    # The same readings handed over in UTC give the same rows: nothing is printed as it came.
    in_utc = [{**point, "Timestamp": point["Timestamp"].astimezone(dt.UTC)} for point in points]
    assert script.capacity_lines(in_utc, eastern) == lines

    # Whatever zone this machine is in, the time in brackets is UTC, and no row's time stands
    # under a bare "UTC" heading any more.
    here = script.capacity_lines(points)
    assert here[1].endswith("(16:25 UTC)  0.5") and here[2].endswith("(16:30 UTC)  0.0")
    assert "local time, UTC" in here[0] and not here[0].endswith("UTC):")
    # A zone east of UTC, with minutes, is named the same way.
    india = dt.timezone(dt.timedelta(hours=5, minutes=30))
    assert script.capacity_lines(points, india)[:2] == [
        "database capacity (ACU, the most in each five minutes; "
        "local time, UTC+05:30, with UTC in brackets):",
        "  21:55 (16:25 UTC)  0.5",
    ]


# --- The program: exactly three things change ----------------------------------------------


def test_a_schedule_is_disabled_asleep_and_enabled_awake() -> None:
    assert schedule_state(True) == "DISABLED"
    assert schedule_state(False) == "ENABLED"


@pulumi.runtime.test
def test_asleep_the_api_has_no_task_and_its_alarm_sends_nothing() -> Any:
    auth_a, asleep, _ = api_tests._stack("sl1", sleeping=True)
    auth_b, awake, _ = api_tests._stack("sl2", sleeping=False)

    def check(_: list[Any]) -> None:
        for prefix, sleeping in (("sl1", True), ("sl2", False)):
            service = api_tests._one("aws:ecs/service:Service", f"{prefix}-api-service")
            assert service["desiredCount"] == (0 if sleeping else 1)
            alarm = api_tests._one(
                "aws:cloudwatch/metricAlarm:MetricAlarm", f"{prefix}-api-5xx-alarm"
            )
            assert alarm["actionsEnabled"] is (not sleeping)
            # Asleep or awake, the alarm is the same alarm and still names the topic.
            assert alarm["alarmActions"] == [api_tests.ALARM_TOPIC]
        # Nothing else about the two stacks differs: the same resources, type by type.
        kinds = {
            prefix: sorted(
                (kind, name.removeprefix(prefix))
                for kind in ("aws:ecs/service:Service", "aws:lb/loadBalancer:LoadBalancer")
                for name, _inputs in registered(kind)
                if name.startswith(prefix)
            )
            for prefix in ("sl1", "sl2")
        }
        assert kinds["sl1"] == kinds["sl2"] and kinds["sl1"]

    return after_settled(
        api_tests._after_everything(auth_a, asleep), api_tests._after_everything(auth_b, awake)
    ).apply(check)


@pulumi.runtime.test
def test_asleep_both_schedules_are_disabled_and_nothing_else_about_them_changes() -> Any:
    asleep = pipeline_tests._stack("sl3", sleeping=True)
    awake = pipeline_tests._stack("sl4")

    network = Network("sl5", cfg=NET, region=REGION, account_id=ACCOUNT_ID)
    database = Database("sl5-db", cfg=DB, network=network, account_id=ACCOUNT_ID)
    partitions = {
        sleeping: MigrationRunner(
            f"sl5-{'asleep' if sleeping else 'awake'}-db-migrate",
            repo_root=REPO_ROOT,
            region=REGION,
            account_id=ACCOUNT_ID,
            network=network,
            database=database,
            database_name=DB.database_name,
            sleeping=sleeping,
        )
        for sleeping in (True, False)
    }

    def check(_: list[Any]) -> None:
        schedule = "aws:scheduler/schedule:Schedule"
        sweep_asleep = pipeline_tests._one(schedule, "sl3-pipeline-sweep")
        sweep_awake = pipeline_tests._one(schedule, "sl4-pipeline-sweep")
        assert sweep_asleep["state"] == "DISABLED"
        assert sweep_awake["state"] == "ENABLED"
        assert sweep_asleep["scheduleExpression"] == sweep_awake["scheduleExpression"]
        monthly_asleep = pipeline_tests._one(schedule, "sl5-asleep-db-migrate-partitions")
        monthly_awake = pipeline_tests._one(schedule, "sl5-awake-db-migrate-partitions")
        assert monthly_asleep["state"] == "DISABLED"
        assert monthly_awake["state"] == "ENABLED"
        assert monthly_asleep["scheduleExpression"] == monthly_awake["scheduleExpression"]
        # These components have no other schedule that could wake the database: one for the
        # pipeline, one for the migration runner.
        mine = sorted(
            name for name, _inputs in registered(schedule) if name.startswith(("sl3", "sl4", "sl5"))
        )
        assert mine == [
            "sl3-pipeline-sweep",
            "sl4-pipeline-sweep",
            "sl5-asleep-db-migrate-partitions",
            "sl5-awake-db-migrate-partitions",
        ]

    return after_settled(
        pipeline_tests._ready(asleep),
        pipeline_tests._ready(awake),
        *[runner.schedule.id for runner in partitions.values()],
    ).apply(check)


def test_the_program_passes_the_setting_to_exactly_the_three_components() -> None:
    """`sleeping` reaches the API, the pipeline and the migration runner, and nothing else:
    no endpoint, policy, bucket, key or database setting depends on it."""
    source = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert source.count("sleeping=config.sleeping") == 3
    for module in sorted((REPO_ROOT / "infra" / "assay_infra").glob("*.py")):
        uses = "sleeping" in module.read_text(encoding="utf-8")
        assert uses == (module.name in {"api.py", "pipeline.py", "migrations.py", "config.py"}), (
            module.name
        )
