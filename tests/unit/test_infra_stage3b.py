"""Stage 3b's stack settings (build step 6, second half): the two confidence thresholds, the
cost cap per attempt, and how long a worker task and its grant last. All are the owner's,
from stack config; none is written in code."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pulumi
import pytest

from assay_infra import pipeline
from assay_infra.config import ExtractConfig, validate_extract
from tests.unit.conftest import after_settled
from tests.unit.test_infra_pipeline import _one, _stack

REPO_ROOT = Path(__file__).resolve().parents[2]
GOOD = ExtractConfig(
    field_confidence_threshold="0.7",
    split_confidence_threshold="0.7",
    attempt_cost_cap="3",
    worker_timeout_minutes=60,
    worker_grant_minutes=70,
)
KEYS = (
    "fieldConfidenceThreshold",
    "splitConfidenceThreshold",
    "attemptCostCap",
    "workerTimeoutMinutes",
    "workerGrantMinutes",
)


def test_the_settings_as_the_owner_decided_them_are_accepted() -> None:
    assert validate_extract(GOOD) is GOOD


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"field_confidence_threshold": "high"}, "fieldConfidenceThreshold must be a number"),
        ({"field_confidence_threshold": "1.01"}, "fieldConfidenceThreshold must be between"),
        ({"field_confidence_threshold": "-0.1"}, "fieldConfidenceThreshold must be between"),
        ({"field_confidence_threshold": "NaN"}, "fieldConfidenceThreshold must be between"),
        ({"split_confidence_threshold": ""}, "splitConfidenceThreshold must be a number"),
        ({"split_confidence_threshold": "2"}, "splitConfidenceThreshold must be between"),
        ({"attempt_cost_cap": ""}, "attemptCostCap must be a number"),
        ({"attempt_cost_cap": "three"}, "attemptCostCap must be a number"),
        ({"attempt_cost_cap": "0"}, "attemptCostCap must be between"),
        ({"attempt_cost_cap": "-3"}, "attemptCostCap must be between"),
        ({"attempt_cost_cap": "Infinity"}, "attemptCostCap must be between"),
        ({"attempt_cost_cap": "1000.01"}, "attemptCostCap must be between"),
        ({"worker_timeout_minutes": 4}, "workerTimeoutMinutes must be between"),
        ({"worker_timeout_minutes": 601, "worker_grant_minutes": 611}, "workerTimeoutMinutes"),
        # A grant must outlive its task (a task takes time to start), and not by much: a
        # live grant is also one of the tenant's worker slots.
        ({"worker_grant_minutes": 60}, "workerGrantMinutes must be"),
        ({"worker_grant_minutes": 64}, "workerGrantMinutes must be"),
        ({"worker_grant_minutes": 121}, "workerGrantMinutes must be"),
        ({"worker_grant_minutes": 30}, "workerGrantMinutes must be"),
    ],
)
def test_a_setting_that_makes_no_sense_fails_the_preview(
    change: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_extract(dataclasses.replace(GOOD, **change))


def test_every_setting_is_required_stack_config_and_none_is_written_in_code() -> None:
    config = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    stack = (REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8")
    for key in KEYS:
        assert f'conf.require("{key}")' in config or f'conf.require_int("{key}")' in config, key
        assert f"assay-platform:{key}:" in stack, key
    # The owner's values (2026-11-28): 0.7 and 0.7, three dollars, 60 minutes and 70.
    for line in (
        'assay-platform:fieldConfidenceThreshold: "0.7"',
        'assay-platform:splitConfidenceThreshold: "0.7"',
        'assay-platform:attemptCostCap: "3"',
        'assay-platform:workerTimeoutMinutes: "60"',
        'assay-platform:workerGrantMinutes: "70"',
    ):
        assert line in stack, line
    # No threshold and no cap in the worker's code: its entry point reads them, with no
    # default, and nothing else in the package names the variables.
    workers = REPO_ROOT / "workers" / "assay_workers"
    for path in workers.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for name in (
            "FIELD_CONFIDENCE_THRESHOLD",
            "SPLIT_CONFIDENCE_THRESHOLD",
            "ATTEMPT_COST_CAP",
        ):
            if f'"{name}"' in source:  # the variable's name, as the environment has it
                assert path.name == "__main__.py", (path.name, name)
        assert "cost_cap=Decimal(" not in source or path.name == "__main__.py", path.name


def test_the_task_and_its_grant_last_as_long_as_the_stack_says() -> None:
    """Owner's decision 3: 60 minutes and 70. What the component uses when it is given
    neither is the same."""
    assert pipeline.WORKER_TIMEOUT_SECONDS == 60 * 60
    assert pipeline.WORKER_GRANT_SECONDS == 70 * 60

    def definition(**settings: int) -> dict[str, Any]:
        text = pipeline.state_machine_definition(
            steps_function="f",
            cluster="c",
            task_definition="t",
            subnet="s",
            security_group="g",
            **settings,
        )
        loaded: dict[str, Any] = json.loads(text)
        return loaded

    default = definition()
    assert default["States"]["Worker"]["TimeoutSeconds"] == 3600
    longer = definition(worker_timeout_seconds=5400)
    assert longer["States"]["Worker"]["TimeoutSeconds"] == 5400
    # The execution may still wait far longer than one task runs.
    assert default["TimeoutSeconds"] == pipeline.EXECUTION_TIMEOUT_SECONDS > 5400


@pulumi.runtime.test
def test_the_worker_task_gets_the_three_settings_and_the_claim_step_the_grants_time() -> Any:
    p = _stack(
        "pl3b",
        field_confidence_threshold="0.75",
        split_confidence_threshold="0.65",
        attempt_cost_cap="2.50",
        worker_timeout_seconds=5400,
        worker_grant_seconds=6000,
    )

    def check(_: list[Any]) -> None:
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "pl3b-pipeline-worker-task")
        [container] = json.loads(task["containerDefinitions"])
        environment = {e["name"]: e["value"] for e in container["environment"]}
        assert environment["FIELD_CONFIDENCE_THRESHOLD"] == "0.75"
        assert environment["SPLIT_CONFIDENCE_THRESHOLD"] == "0.65"
        assert environment["ATTEMPT_COST_CAP"] == "2.50"
        steps = _one("aws:lambda/function:Function", "pl3b-pipeline-steps-fn")
        assert steps["environment"]["variables"]["WORKER_GRANT_SECONDS"] == "6000"
        machine = _one("aws:sfn/stateMachine:StateMachine", "pl3b-pipeline-sfn")
        definition = json.loads(machine["definition"])
        assert definition["States"]["Worker"]["TimeoutSeconds"] == 5400

    return after_settled(p.state_machine.id, p.worker_task_definition.id).apply(check)


def test_a_task_without_one_of_the_settings_is_not_defined() -> None:
    """`worker_container_definitions` refuses an environment that lacks a variable the task
    reads: the preview fails, not the task."""
    for name in ("FIELD_CONFIDENCE_THRESHOLD", "SPLIT_CONFIDENCE_THRESHOLD", "ATTEMPT_COST_CAP"):
        assert name in pipeline.WORKER_VARIABLES
        environment = {key: "x" for key in pipeline.WORKER_VARIABLES if key != name}
        with pytest.raises(ValueError, match=name):
            pipeline.worker_container_definitions(
                region="us-east-1", image="i", log_group="g", environment=environment
            )


# --- The default date order (owner, 2026-11-30) ---------------------------------------------------


def test_the_default_date_order_is_one_of_two_or_left_out() -> None:
    import dataclasses

    from assay_infra import config

    base = config.ExtractConfig(
        field_confidence_threshold="0.7",
        split_confidence_threshold="0.7",
        attempt_cost_cap="3",
        worker_timeout_minutes=60,
        worker_grant_minutes=70,
    )
    assert config.validate_extract(base).default_date_order is None
    for order in ("month_first", "day_first"):
        given = dataclasses.replace(base, default_date_order=order)
        assert config.validate_extract(given).default_date_order == order
    with pytest.raises(ValueError, match="defaultDateOrder"):
        config.validate_extract(dataclasses.replace(base, default_date_order="mdy"))


def test_the_dev_stack_reads_a_date_month_first() -> None:
    stack = (Path(__file__).resolve().parents[2] / "infra" / "Pulumi.dev.yaml").read_text(
        encoding="utf-8"
    )
    assert "assay-platform:defaultDateOrder: month_first" in stack
