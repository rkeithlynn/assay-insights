"""Stage 4b's infrastructure (build step 6, second half): the chunk sizes as stack config,
the worker task's environment for step 10, and the state machine's order, with the companion
step before the claim and nothing after the worker task but its release."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pulumi
import pytest

from assay_infra import config, pipeline
from assay_infra.config import ChunkConfig, validate_chunks
from assay_workers.worker import chunking
from tests.unit.conftest import after_settled
from tests.unit.test_infra_pipeline import _one, _stack

REPO_ROOT = Path(__file__).resolve().parents[2]
# The owner's decision 2 (2026-11-30): a target of 1,200 characters, at most 1,600, 200 of
# overlap; and the first chunking is version 1.
GOOD = ChunkConfig(target_chars=1200, max_chars=1600, overlap_chars=200, version=1)
KEYS = ("chunkTargetChars", "chunkMaxChars", "chunkOverlapChars", "chunkingVersion")
VARIABLES = ("CHUNK_TARGET_CHARS", "CHUNK_MAX_CHARS", "CHUNK_OVERLAP_CHARS", "CHUNKING_VERSION")


# --- The chunk sizes -----------------------------------------------------------------------------


def test_the_sizes_as_the_owner_decided_them_are_accepted() -> None:
    assert validate_chunks(GOOD) is GOOD


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"target_chars": 199}, "chunkTargetChars must be at least 200"),
        ({"target_chars": 1601}, "chunkTargetChars must be at least 200 and at most chunkMaxChars"),
        ({"max_chars": 1199}, "at most chunkMaxChars"),
        ({"max_chars": 2001}, "chunkMaxChars at most 2000"),
        ({"overlap_chars": -1}, "chunkOverlapChars must be zero or more"),
        ({"overlap_chars": 1200}, "less than chunkTargetChars"),
        ({"version": 0}, "chunkingVersion must be between"),
        ({"version": 1_000_000}, "chunkingVersion must be between"),
    ],
)
def test_sizes_that_make_no_sense_fail_the_preview(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_chunks(dataclasses.replace(GOOD, **change))


def test_what_the_stack_accepts_the_worker_accepts_and_the_two_hold_the_same_limit() -> None:
    """The program validates the sizes at a preview; the task validates them again when it
    starts. What passes the first must pass the second, or a deploy would start tasks that
    cannot run."""
    assert config.CHUNK_MAX_CHARS_LIMIT == chunking.MOST_CHARS_EVER
    for sizes in (
        GOOD,
        ChunkConfig(target_chars=200, max_chars=200, overlap_chars=0, version=1),
        ChunkConfig(target_chars=2000, max_chars=2000, overlap_chars=1999, version=999_999),
    ):
        validate_chunks(sizes)
        chunking.Sizes(
            target=sizes.target_chars,
            most=sizes.max_chars,
            overlap=sizes.overlap_chars,
            version=sizes.version,
        )


def test_every_size_is_required_stack_config_and_none_is_written_in_code() -> None:
    source = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    stack = (REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8")
    for key in KEYS:
        assert f'conf.require_int("{key}")' in source, key
    # The owner's values.
    for line in (
        'assay-platform:chunkTargetChars: "1200"',
        'assay-platform:chunkMaxChars: "1600"',
        'assay-platform:chunkOverlapChars: "200"',
        'assay-platform:chunkingVersion: "1"',
    ):
        assert line in stack, line
    # In the worker, only the task's entry point reads them, with no default.
    workers = REPO_ROOT / "workers" / "assay_workers"
    for path in workers.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name in VARIABLES:
            if f'"{name}"' in text:
                assert path.name == "__main__.py", (path.name, name)


@pulumi.runtime.test
def test_the_worker_task_gets_the_chunk_sizes_and_the_chunkings_version() -> Any:
    p = _stack(
        "pl4b",
        chunks=ChunkConfig(target_chars=900, max_chars=1300, overlap_chars=150, version=4),
    )

    def check(_: list[Any]) -> None:
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "pl4b-pipeline-worker-task")
        [container] = json.loads(task["containerDefinitions"])
        environment = {e["name"]: e["value"] for e in container["environment"]}
        assert environment["CHUNK_TARGET_CHARS"] == "900"
        assert environment["CHUNK_MAX_CHARS"] == "1300"
        assert environment["CHUNK_OVERLAP_CHARS"] == "150"
        assert environment["CHUNKING_VERSION"] == "4"
        # The size of the index the vectors are for, as since stage 4a.
        assert environment["VECTOR_DIMENSIONS"] == "1024"

    return after_settled(p.worker_task_definition.id).apply(check)


def test_a_task_without_one_of_the_sizes_is_not_defined() -> None:
    for name in VARIABLES:
        assert name in pipeline.WORKER_VARIABLES
        environment = {key: "x" for key in pipeline.WORKER_VARIABLES if key != name}
        with pytest.raises(ValueError, match=name):
            pipeline.worker_container_definitions(
                region="us-east-1", image="i", log_group="g", environment=environment
            )


# --- The state machine's order -------------------------------------------------------------------


def definition() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        pipeline.state_machine_definition(
            steps_function="f", cluster="c", task_definition="t", subnet="s", security_group="g"
        )
    )
    return loaded


def path(states: dict[str, Any], start: str, choose: dict[str, str]) -> list[str]:
    """The states an execution passes through from `start`, taking the named branch at each
    choice, until it ends or would repeat."""
    seen: list[str] = []
    name: str | None = start
    while name is not None and name not in seen:
        seen.append(name)
        state = states[name]
        if state["Type"] == "Choice":
            wanted = choose[name]
            name = next(
                (
                    c["Next"]
                    for c in state["Choices"]
                    if wanted in (c.get("StringEquals"), c.get("BooleanEquals"))
                ),
                state.get("Default"),
            )
        else:
            name = state.get("Next")
    return seen


def test_the_companion_step_runs_before_the_claim_and_nothing_follows_the_release() -> None:
    """Owner's decision 10 (2026-11-30). The worker task sets the final status at its last
    write, so nothing may be left to do after it: the document reads finished when the work
    is finished, and Fargate's teardown and the slot's release happen out of sight."""
    states = definition()["States"]
    happy = path(states, "Fingerprint", {"Outcome": "continue", "Claimed": "claimed"})
    assert happy == [
        "Fingerprint",
        "Outcome",
        "Companion",
        "Claim",
        "Claimed",
        "Worker",
        "Release",
        "Done",
    ]
    assert states["Done"] == {"Type": "Succeed"}
    # The release is the last thing an execution does after a task that ended well.
    assert states["Release"]["Next"] == "Done"
    # The companion step is the steps function's `companion`, for this document's attempt.
    payload = states["Companion"]["Parameters"]["Payload"]
    assert payload["step"] == "companion"
    assert payload["attempt.$"] == "$.attempt" and payload["document_id.$"] == "$.document_id"
    assert states["Companion"]["Next"] == "Claim"


def test_the_companion_step_runs_once_however_long_the_claim_waits() -> None:
    """A document that waits for a worker slot, or whose task could not start, goes back to
    the claim: never through the companion step again."""
    states = definition()["States"]
    assert states["WaitForSlot"]["Next"] == "Claim"
    assert states["WaitForCapacity"]["Next"] == "Claim"
    into_companion = [
        name
        for name, state in states.items()
        if state.get("Next") == "Companion"
        or state.get("Default") == "Companion"
        or any(c.get("Next") == "Companion" for c in state.get("Choices", []))
    ]
    assert into_companion == ["Outcome"]


def test_a_companion_step_that_fails_names_itself_before_any_task_is_started() -> None:
    states = definition()["States"]
    [catch] = states["Companion"]["Catch"]
    assert (catch["ErrorEquals"], catch["ResultPath"]) == (["States.ALL"], "$.error")
    assert catch["Next"] == "CompanionFailed"
    assert states["CompanionFailed"] == {
        "Type": "Pass",
        "Result": "companion",
        "ResultPath": "$.failed_step",
        "Next": "Failed",
    }
    failed = path(states, "CompanionFailed", {})
    assert failed == ["CompanionFailed", "Failed", "FailedEnd"]
    assert "Worker" not in failed and "Claim" not in failed
    # It is tried again first, as every Lambda step is; and the execution ends as a failure,
    # which is alarmed: a companion step that fails never stops a PDF silently.
    assert states["Companion"]["Retry"] == [pipeline.LAMBDA_RETRY, pipeline.STEP_RETRY]
    assert states["FailedEnd"]["Type"] == "Fail"


def test_a_failed_task_is_still_released_and_then_failed_or_tried_again() -> None:
    states = definition()["States"]
    [catch] = states["Worker"]["Catch"]
    assert catch["Next"] == "ReleaseAfterFailure"
    started = path(states, "ReleaseAfterFailure", {"WorkerStarted": True})  # type: ignore[dict-item]
    assert started == [
        "ReleaseAfterFailure",
        "WorkerStarted",
        "WorkerFailed",
        "Failed",
        "FailedEnd",
    ]
    # A task that never started is not the document's failure: wait, and claim again.
    assert states["WorkerStarted"]["Default"] == "WaitForCapacity"


def test_every_state_is_reachable_and_every_catch_names_its_step() -> None:
    states = definition()["States"]
    reached: set[str] = set()
    waiting = ["Fingerprint"]
    while waiting:
        name = waiting.pop()
        if name in reached:
            continue
        reached.add(name)
        state = states[name]
        targets = [state.get("Next"), state.get("Default")]
        targets += [c.get("Next") for c in state.get("Choices", [])]
        targets += [c.get("Next") for c in state.get("Catch", [])]
        waiting += [t for t in targets if t]
    assert reached == set(states)
    for name, state in states.items():
        for catch in state.get("Catch", []):
            target = states[catch["Next"]]
            # A Pass state that names the step (fixed text), or the release after a failed task.
            assert target["Type"] == "Pass" or catch["Next"] == "ReleaseAfterFailure", name
