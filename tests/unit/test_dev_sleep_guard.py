"""scripts/dev_sleep.py: a sleep changes the sleep's own four resources, or it does not start
(owner, 2026-12-28).

`pulumi up` deploys the folder as it stands. A sleep begun on a folder that held another head
started to deploy that head (stack update 128, 2026-12-27). So `sleep` reads a preview of its
own before anything is asked, and refuses if anything else would change.
"""

from __future__ import annotations

import json
from pathlib import Path
from subprocess import CompletedProcess
from types import ModuleType
from typing import Any

import pytest

from tests.unit.test_dev_sleep import DEV, REPO_ROOT, STACK_FILE, FakeTools, _file, _run
from tests.unit.test_dev_sleep import script as script

SERVICE = "aws:ecs/service:Service"
ALARM = "aws:cloudwatch/metricAlarm:MetricAlarm"
SCHEDULE = "aws:scheduler/schedule:Schedule"
IMAGE = "command:local:Command"
FUNCTION = "aws:lambda/function:Function"


def step(op: str, kind: str, name: str, *changed: str) -> dict[str, Any]:
    return {
        "op": op,
        "urn": f"urn:pulumi:dev::assay-platform::assay:x:Part$assay:y:Part${kind}::{name}",
        "diffReasons": list(changed) or None,
        # What a real preview also holds, and no line may repeat.
        "newState": {"inputs": {"environment": "a-value-of-a-resource"}},
    }


def the_sleep() -> list[dict[str, Any]]:
    """The four changes a sleep makes, as the real preview names them."""
    return [
        {"op": "same", "urn": "urn:pulumi:dev::assay-platform::pulumi:pulumi:Stack::s"},
        step("update", SERVICE, "assay-dev-api-service", "desiredCount"),
        step("update", ALARM, "assay-dev-api-5xx-alarm", "actionsEnabled"),
        step("update", SCHEDULE, "assay-dev-pipeline-sweep", "state"),
        step("update", SCHEDULE, "assay-dev-db-migrate-partitions", "state"),
        step("same", FUNCTION, "assay-dev-pipeline-scan-fn"),
        step("read", FUNCTION, "assay-dev-something-read"),
    ]


class Tools(FakeTools):
    def __init__(self, preview: Any, **more: Any) -> None:
        super().__init__(**more)
        self._preview = preview
        self.sleep_when_previewed: str | None = None

    def preview(self) -> Any:
        self.calls.append("preview")
        assert self.path is not None
        self.sleep_when_previewed = self.path.read_text().splitlines()[4]
        if isinstance(self._preview, Exception):
            raise self._preview
        return self._preview


@pytest.fixture(autouse=True)
def at_a_commit(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(script, "commit_lines", lambda: ["Commit abc1234 (detached): Head 99"])


def test_the_sleeps_own_four_changes_are_let_through(script: ModuleType, tmp_path: Path) -> None:
    tools, path = Tools({"steps": the_sleep()}), _file(tmp_path)
    code, _said = _run(script, "sleep", tools, path)
    assert code == 0
    # Read before the update, and of the sleep itself: the config's line was already set.
    assert tools.calls == ["busy?", "preview", "pulumi up"]
    assert tools.sleep_when_previewed == '  assay-platform:sleep: "true"'
    assert script.read_sleep(path) is True


def test_a_stack_already_asleep_changes_nothing_and_is_let_through(script: ModuleType) -> None:
    assert script.other_changes({"steps": [s | {"op": "same"} for s in the_sleep()]}) == []


@pytest.mark.parametrize(
    ("other", "line"),
    [
        (
            step("replace", IMAGE, "assay-dev-api-image", "triggers"),
            "replace assay-dev-api-image, command:local:Command (triggers)",
        ),
        (
            step("update", FUNCTION, "assay-dev-tss-fn", "imageUri", "environment"),
            "update assay-dev-tss-fn, aws:lambda/function:Function (environment, imageUri)",
        ),
        (
            step("create", "aws:sqs/queue:Queue", "assay-dev-new"),
            "create assay-dev-new, aws:sqs/queue:Queue",
        ),
        (
            step("delete", "aws:iam/role:Role", "assay-dev-old"),
            "delete assay-dev-old, aws:iam/role:Role",
        ),
        # One of the four, changed in another way as well, or in no way that is said.
        (
            step("update", SERVICE, "assay-dev-api-service", "desiredCount", "taskDefinition"),
            "update assay-dev-api-service, aws:ecs/service:Service (desiredCount, taskDefinition)",
        ),
        (
            step("replace", SCHEDULE, "assay-dev-pipeline-sweep", "state"),
            "replace assay-dev-pipeline-sweep, aws:scheduler/schedule:Schedule (state)",
        ),
        (
            step("update", ALARM, "assay-dev-api-5xx-alarm"),
            "update assay-dev-api-5xx-alarm, aws:cloudwatch/metricAlarm:MetricAlarm",
        ),
        # The same property of another alarm, and the same name on another kind of resource.
        (
            step("update", ALARM, "assay-dev-break-glass-assumed", "actionsEnabled"),
            "update assay-dev-break-glass-assumed, aws:cloudwatch/metricAlarm:MetricAlarm "
            "(actionsEnabled)",
        ),
        (
            step("update", FUNCTION, "assay-dev-pipeline-sweep", "state"),
            "update assay-dev-pipeline-sweep, aws:lambda/function:Function (state)",
        ),
    ],
)
def test_anything_else_refuses_the_sleep_before_it_asks(
    script: ModuleType, tmp_path: Path, other: dict[str, Any], line: str
) -> None:
    others = [s for s in the_sleep() if s["urn"] != other["urn"]]
    tools, path = Tools({"steps": [*others, other]}), _file(tmp_path)
    with pytest.raises(script.Refused) as refused:
        _run(script, "sleep", tools, path)
    said = str(refused.value)
    assert f"\n  {line}\n" in said
    assert "1 other resource." in said
    assert "Commit abc1234 (detached): Head 99" in said
    assert "Nothing was changed" in said
    # `pulumi up` was never started, and the config is byte for byte what it was.
    assert tools.calls == ["busy?", "preview"]
    assert path.read_bytes() == STACK_FILE.encode()
    # Names only: no value of any resource.
    assert "a-value-of-a-resource" not in said


def test_many_changes_are_counted_and_twenty_are_named(script: ModuleType, tmp_path: Path) -> None:
    many = [step("replace", IMAGE, f"assay-dev-{n:02}-image", "triggers") for n in range(23)]
    with pytest.raises(script.Refused) as refused:
        _run(script, "sleep", Tools({"steps": [*the_sleep(), *many]}), _file(tmp_path))
    said = str(refused.value)
    assert "23 other resources." in said
    assert said.count("-image, ") == 20
    assert "... and 3 more" in said


@pytest.mark.parametrize(
    "preview",
    [
        None,
        [],
        {},
        {"steps": []},
        {"steps": ["a line"]},
        {"steps": [{"op": "same"}]},
        {"steps": [{"op": "same", "urn": "not-a-urn"}]},
        {"steps": [{"urn": "urn:pulumi:dev::p::a:b:C::n"}]},
    ],
)
def test_a_preview_that_cannot_be_read_refuses_the_sleep(
    script: ModuleType, tmp_path: Path, preview: Any
) -> None:
    tools, path = Tools(preview), _file(tmp_path)
    with pytest.raises(script.Refused, match="could not be read"):
        _run(script, "sleep", tools, path)
    assert "pulumi up" not in tools.calls
    assert path.read_text() == STACK_FILE


@pytest.mark.parametrize("raised", [RuntimeError("no network"), KeyboardInterrupt()])
def test_whatever_stops_the_preview_puts_the_config_back(
    script: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raised: BaseException
) -> None:
    def stopped() -> Any:
        raise raised

    tools, path = Tools({}), _file(tmp_path)
    monkeypatch.setattr(tools, "preview", stopped)
    with pytest.raises(type(raised)):
        _run(script, "sleep", tools, path)
    assert path.read_text() == STACK_FILE
    assert "pulumi up" not in tools.calls


def test_wake_is_not_guarded_a_wake_is_how_a_change_is_deployed(
    script: ModuleType, tmp_path: Path
) -> None:
    tools = Tools({"steps": [step("replace", IMAGE, "assay-dev-api-image", "triggers")]})
    code, _said = _run(script, "wake", tools, _file(tmp_path))
    assert code == 0
    assert "preview" not in tools.calls


def test_the_real_preview_is_the_read_only_command_and_its_output_is_never_said(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[tuple[str, ...]] = []
    answers = [CompletedProcess([], 0, json.dumps({"steps": the_sleep()}), "")]
    tools = script.RealTools(DEV)

    def pulumi(*args: str, capture: bool = True) -> CompletedProcess[str]:
        ran.append(args)
        return answers.pop()

    monkeypatch.setattr(tools, "_pulumi", pulumi)
    assert script.other_changes(tools.preview()) == []
    assert ran == [("preview", "--json", "--non-interactive")]
    for failed in (
        CompletedProcess([], 255, "a secret", "a secret"),
        CompletedProcess([], 0, "a secret", ""),
    ):
        answers.append(failed)
        with pytest.raises(script.PreviewUnread) as unread:
            tools.preview()
        assert "a secret" not in str(unread.value)


def test_the_four_are_the_resources_and_properties_the_program_switches() -> None:
    """Each name's ending is one the program gives, beside the setting that switches it."""
    infra = REPO_ROOT / "infra" / "assay_infra"
    api = (infra / "api.py").read_text(encoding="utf-8")
    assert "-5xx-alarm" in api and "actions_enabled=not sleeping" in api
    assert "desired_count=0 if sleeping" in api
    for module in ("pipeline.py", "migrations.py"):
        assert "state=schedule_state(sleeping)" in (infra / module).read_text(encoding="utf-8")
