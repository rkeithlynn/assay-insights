"""Temporary packages, slice 3, part 2d: the state machine that reads a ready draft package,
and who may start it (owner, 2026-12-27).

A state machine of its own, beside the one that ingests a document, which is not changed
for it. It runs the same steps function and the same worker task, with the same role.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pulumi

from assay_infra import pipeline
from assay_infra.network import states_endpoint_policy
from assay_workers import steps
from tests.unit.test_infra_pipeline import ALARM, ROLE_POLICY, TOPIC, _one, _policy, _ready, _stack

REPO_ROOT = Path(__file__).resolve().parents[2]
SFN = "aws:sfn/stateMachine:StateMachine"
FIXED = {
    "steps_function": "arn:steps",
    "cluster": "arn:cluster",
    "task_definition": "arn:task",
    "subnet": "subnet-1",
    "security_group": "sg-1",
}
# The definition of the state machine that ingests a document, for the arguments above, as
# it was before a package's read was wired (2026-12-27, Head 43): its SHA-256 and length.
DOCUMENT_DEFINITION = ("94dcc8f0c841aba22fbf3bcd99763c449fee81f8f84fd07b0d68f119c03f2700", 7066)


def definition(**more: Any) -> dict[str, Any]:
    made: dict[str, Any] = json.loads(
        pipeline.package_state_machine_definition(
            steps_function=FIXED["steps_function"],
            cluster=FIXED["cluster"],
            task_definition=FIXED["task_definition"],
            subnet=FIXED["subnet"],
            security_group=FIXED["security_group"],
            **more,
        )
    )
    return made


def test_the_state_machine_that_ingests_a_document_is_not_changed() -> None:
    made = pipeline.state_machine_definition(
        steps_function=FIXED["steps_function"],
        cluster=FIXED["cluster"],
        task_definition=FIXED["task_definition"],
        subnet=FIXED["subnet"],
        security_group=FIXED["security_group"],
    )
    assert (hashlib.sha256(made.encode()).hexdigest(), len(made)) == DOCUMENT_DEFINITION
    assert "package" not in made.lower()


def test_a_packages_read_is_claim_the_worker_task_and_release() -> None:
    made = definition()
    states = made["States"]
    assert made["StartAt"] == "Claim"
    assert made["TimeoutSeconds"] == pipeline.EXECUTION_TIMEOUT_SECONDS
    assert set(states) == {
        "Claim",
        "Claimed",
        "WaitForSlot",
        "Worker",
        "Release",
        "ReleaseAfterFailure",
        "Done",
        "Stopped",
        "Failed",
    }
    resources = {s.get("Resource") for s in states.values() if s["Type"] == "Task"}
    assert resources == {"arn:aws:states:::lambda:invoke", "arn:aws:states:::ecs:runTask.sync"}

    # The Lambda steps: the two of a package, told the tenant and the package and no more.
    called = {
        name: state["Parameters"]["Payload"]
        for name, state in states.items()
        if state.get("Resource") == "arn:aws:states:::lambda:invoke"
    }
    assert {name: payload["step"] for name, payload in called.items()} == {
        "Claim": "package_claim",
        "Release": "package_release",
        "ReleaseAfterFailure": "package_release",
    }
    for name, payload in called.items():
        assert payload == {
            "step": payload["step"],
            "tenant_id.$": "$.tenant_id",
            "package_id.$": "$.package_id",
        }, name
        assert states[name]["Parameters"]["FunctionName"] == "arn:steps"
        # Its whole answer overwrites `$.claim`: the release takes the token out of the state.
        assert states[name]["ResultPath"] == "$.claim"
    assert {payload["step"] for payload in called.values()} <= set(steps.STEPS)

    # The claim's three answers.
    choices = {c["StringEquals"]: c["Next"] for c in states["Claimed"]["Choices"]}
    assert choices == {"claimed": "Worker", "wait": "WaitForSlot"}
    assert states["Claimed"]["Default"] == "Stopped"
    assert states["WaitForSlot"] == {
        "Type": "Wait",
        "Seconds": pipeline.SLOT_WAIT_SECONDS,
        "Next": "Claim",
    }
    assert states["Release"]["Next"] == "Done" and "Catch" not in states["Release"]
    assert states["Done"] == {"Type": "Succeed"} and states["Stopped"] == {"Type": "Succeed"}


def test_the_task_is_handed_four_values_and_nothing_else_about_the_package() -> None:
    worker = definition(worker_timeout_seconds=1234)["States"]["Worker"]
    assert worker["TimeoutSeconds"] == 1234
    assert worker["ResultPath"] is None  # discarded: its description repeats the token
    parameters = worker["Parameters"]
    assert (parameters["Cluster"], parameters["TaskDefinition"]) == ("arn:cluster", "arn:task")
    assert parameters["NetworkConfiguration"]["AwsvpcConfiguration"] == {
        "Subnets": ["subnet-1"],
        "SecurityGroups": ["sg-1"],
        "AssignPublicIp": "DISABLED",
    }
    [override] = parameters["Overrides"]["ContainerOverrides"]
    assert override["Name"] == pipeline.WORKER_CONTAINER
    assert override["Environment"] == [
        {"Name": "WORKER_COMMAND", "Value": "package"},
        {"Name": "PACKAGE_ID", "Value.$": "$.package_id"},
        {"Name": "WORKER_TOKEN", "Value.$": "$.claim.result.token"},
        {"Name": "PACKAGE_FILES", "Value.$": "$.claim.result.files"},
    ]
    # What the task's entry point reads for a package, and no tenant among it.
    entry = (REPO_ROOT / "workers/assay_workers/worker/__main__.py").read_text(encoding="utf-8")
    for variable in ("PACKAGE_ID", "WORKER_TOKEN", "PACKAGE_FILES"):
        assert f'"{variable}"' in entry, variable
    assert 'values.get("WORKER_COMMAND") == "package"' in entry
    assert "TENANT" not in json.dumps(override)


def test_a_failure_releases_the_grant_and_then_fails_and_no_cause_is_passed_on() -> None:
    states = definition()["States"]
    assert states["Worker"]["Catch"] == [
        {"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "ReleaseAfterFailure"}
    ]
    assert states["ReleaseAfterFailure"]["Next"] == "Failed"
    for name in ("Claim", "ReleaseAfterFailure"):
        assert states[name]["Catch"] == [
            {"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "Failed"}
        ], name
    assert states["Failed"]["Type"] == "Fail" and states["Failed"]["Error"] == "PackageReadFailed"
    # An error's message or stack trace reaches no step: no payload names `$.error` at all.
    for name, state in states.items():
        payload = json.dumps(state.get("Parameters", {}))
        assert "$.error" not in payload and "Cause" not in payload, name
    # Nothing is waited out for a task that never started: the sweeper starts the read again.
    assert "WaitForCapacity" not in states


@pulumi.runtime.test
def test_the_packages_state_machine_has_the_documents_role_and_never_logs_execution_data() -> Any:
    p = _stack("pr1")

    def check(_: list[Any]) -> None:
        documents = _one(SFN, "pr1-pipeline-sfn")
        packages = _one(SFN, "pr1-pipeline-packages-sfn")
        assert packages["name"] == "pr1-pipeline-packages" and packages["type"] == "STANDARD"
        # The same role: its policy names no state machine, and nothing was added to it.
        assert packages["roleArn"] == documents["roleArn"]
        # Errors only, and never the execution's data: the grant's token is in that data.
        assert packages["loggingConfiguration"]["includeExecutionData"] is False
        assert packages["loggingConfiguration"]["level"] == "ERROR"
        assert packages["loggingConfiguration"]["logDestination"].endswith(":*")
        group = _one("aws:cloudwatch/logGroup:LogGroup", "pr1-pipeline-packages-sfn-logs")
        assert group["name"] == "/aws/vendedlogs/states/pr1-pipeline-packages"
        assert group["retentionInDays"] == pipeline.LOG_RETENTION_DAYS
        made = json.loads(packages["definition"])
        assert made["StartAt"] == "Claim"
        # It runs the worker's own task definition, in the worker's own cluster.
        ingest = json.loads(documents["definition"])["States"]["Worker"]["Parameters"]
        read = made["States"]["Worker"]["Parameters"]
        for key in ("Cluster", "TaskDefinition", "NetworkConfiguration", "LaunchType"):
            assert read[key] == ingest[key], key
        # The state machine's role may still do exactly what it could.
        policy = _policy(ROLE_POLICY, "pr1-pipeline-sfn-policy")
        assert [s["Sid"] for s in policy["Statement"]] == [
            "RunTheSteps",
            "RunTheWorkerTask",
            "WatchAndStopIt",
            "PassTheWorkerTaskRoles",
            "TaskStateChangeRule",
            "LogDelivery",
        ]

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_only_the_starter_may_start_a_packages_read() -> Any:
    p = _stack("pr2")

    def check(_: list[Any]) -> None:
        starting: dict[str, list[dict[str, Any]]] = {}
        for function in pipeline.FUNCTIONS:
            policy = _policy(ROLE_POLICY, f"pr2-pipeline-{function}-policy")
            starting[function] = [
                s for s in policy["Statement"] if s["Action"] == "states:StartExecution"
            ]
        assert {function for function, found in starting.items() if found} == {"starter"}
        documents, packages = starting["starter"]
        assert documents["Sid"] == "StartDocumentIngestion"
        assert documents["Resource"].endswith(":stateMachine:pr2-pipeline")
        assert packages == {
            "Sid": "StartPackageReads",
            "Effect": "Allow",
            "Action": "states:StartExecution",
            "Resource": documents["Resource"] + "-packages",
        }
        # The starter is told which state machine, and no other function is.
        for function in pipeline.FUNCTIONS:
            fn = _one("aws:lambda/function:Function", f"pr2-pipeline-{function}-fn")
            variables = fn["environment"]["variables"]
            if function == "starter":
                assert variables["PACKAGE_STATE_MACHINE_ARN"] == packages["Resource"]
                assert variables["STATE_MACHINE_ARN"] == documents["Resource"]
            else:
                assert "PACKAGE_STATE_MACHINE_ARN" not in variables, function

    return _ready(p).apply(check)


def test_a_role_policy_with_no_packages_state_machine_is_as_it_was() -> None:
    values = {
        "log_group": "arn:logs",
        "db_user": "arn:db",
        "ingest_queue": "arn:queue",
        "scan_dlq": "arn:dlq",
        "state_machine": "arn:sm",
        "security_topic": "arn:topic",
        "notices_key": "arn:key",
        "region": "aa-north-1",
    }
    for function in pipeline.FUNCTIONS:
        plain = json.loads(pipeline.function_role_policy(function, **values))
        withit = json.loads(
            pipeline.function_role_policy(function, package_state_machine="arn:pkg", **values)
        )
        if function == "starter":
            assert withit["Statement"][:-1] == plain["Statement"]
            assert withit["Statement"][-1]["Resource"] == "arn:pkg"
        else:
            assert withit == plain, function


def test_the_states_endpoint_lets_only_the_starter_start_a_packages_read() -> None:
    without = json.loads(
        states_endpoint_policy(
            state_machine="arn:provision",
            callers=["arn:api", "arn:seed"],
            pipeline_state_machine="arn:pipeline",
            pipeline_callers=["arn:starter"],
        )
    )
    policy = json.loads(
        states_endpoint_policy(
            state_machine="arn:provision",
            callers=["arn:api", "arn:seed"],
            pipeline_state_machine="arn:pipeline",
            pipeline_callers=["arn:starter"],
            package_state_machine="arn:packages",
        )
    )
    # The two statements there were, as they were, and one more.
    assert policy["Statement"][:2] == without["Statement"] and len(without["Statement"]) == 2
    assert policy["Statement"][2] == {
        "Sid": "StartPackageReads",
        "Effect": "Allow",
        "Principal": "*",
        "Action": "states:StartExecution",
        "Resource": "arn:packages",
        "Condition": {"ArnEquals": {"aws:PrincipalArn": "arn:starter"}},
    }
    # With nobody named to start the pipeline, nobody may start a package's read either.
    nobody = json.loads(
        states_endpoint_policy(
            state_machine="arn:provision", callers=["arn:api"], package_state_machine="arn:packages"
        )
    )
    assert [s["Sid"] for s in nobody["Statement"]] == ["StartTenantProvisioning"]
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert 'package_state_machine=a["packages"]' in program
    assert "packages=pipeline.package_state_machine.arn" in program


@pulumi.runtime.test
def test_a_failed_or_timed_out_read_raises_an_alarm_on_the_alarm_topic() -> Any:
    p = _stack("pr3")

    def check(_: list[Any]) -> None:
        for metric in ("ExecutionsFailed", "ExecutionsTimedOut"):
            alarm = _one(ALARM, f"pr3-pipeline-packages-{metric.lower()}-alarm")
            assert alarm["name"] == f"pr3-pipeline-packages-{metric.lower()}"
            assert (alarm["namespace"], alarm["metricName"]) == ("AWS/States", metric)
            assert alarm["alarmActions"] == [TOPIC]
            assert set(alarm["dimensions"]) == {"StateMachineArn"}
            # The documents' own alarm is still there, under its own name.
            assert _one(ALARM, f"pr3-pipeline-{metric.lower()}-alarm")["name"] == (
                f"pr3-pipeline-{metric.lower()}"
            )

    return _ready(p).apply(check)


def test_the_stack_names_the_packages_state_machine_for_the_sleep_script() -> None:
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    line = (
        'pulumi.export("pipeline_packages_state_machine_arn", pipeline.package_state_machine.arn)'
    )
    assert line in program


def _sleep_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "dev_sleep_under_test", REPO_ROOT / "scripts" / "dev_sleep.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Client:
    def __init__(self, running: dict[str, int]) -> None:
        self.running = running
        self.asked: list[str] = []

    def list_executions(self, *, stateMachineArn: str, **_: Any) -> dict[str, Any]:
        self.asked.append(stateMachineArn)
        return {"executions": [{}] * self.running.get(stateMachineArn, 0)}

    def list_tasks(self, **_: Any) -> dict[str, Any]:
        return {"taskArns": []}

    def get_queue_attributes(self, **_: Any) -> dict[str, Any]:
        return {"Attributes": {}}


def test_sleep_waits_for_a_running_read_and_still_works_on_a_stack_from_before_it() -> None:
    script = _sleep_script()
    outputs = {
        "pipeline_state_machine_arn": "arn:documents",
        "provisioning_state_machine_arn": "arn:provisioning",
        "pipeline_packages_state_machine_arn": "arn:packages",
        "worker_cluster_name": "workers",
        "provisioning_cluster_name": "provisioning",
        "ingest_queue_url": "https://queue/ingest",
        "auth_events_queue_url": "https://queue/auth",
    }
    assert script.PACKAGES_STATE_MACHINE == "pipeline_packages_state_machine_arn"

    def busy(given: dict[str, Any], running: dict[str, int]) -> tuple[list[str], list[str]]:
        tools = script.RealTools.__new__(script.RealTools)
        client = _Client(running)
        tools._client = lambda service: client
        reasons: list[str] = tools.busy(given)
        return client.asked, reasons

    asked, reasons = busy(outputs, {})
    assert asked == ["arn:documents", "arn:provisioning", "arn:packages"] and reasons == []
    asked, reasons = busy(outputs, {"arn:packages": 2})
    assert reasons == ["2 running execution(s): pipeline_packages_state_machine_arn"]
    # A stack deployed before this head has no such output: the two it has are asked.
    older = {k: v for k, v in outputs.items() if k != "pipeline_packages_state_machine_arn"}
    asked, reasons = busy(older, {})
    assert asked == ["arn:documents", "arn:provisioning"] and reasons == []
