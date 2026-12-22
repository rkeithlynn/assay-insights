"""Stale vector removal, switched on for dev (owner, 2026-12-22).

`staleVectorRemoval: "remove"` makes the sweeper remove an earlier attempt's vectors, where
`count` only counted them. It was set after the owner had read the counts for each tenant
(674 vectors of 37 earlier attempts, in three tenants). The switch must change one variable
of one function and nothing else: no role, policy, endpoint or grant.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pulumi
import yaml  # type: ignore[import-untyped]

from assay_infra.config import STALE_VECTOR_MODES
from assay_workers import stale_vectors
from tests.unit.conftest import CREATED, after_settled, registered
from tests.unit.test_infra_pipeline import _stack

REPO_ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = REPO_ROOT / "infra" / "Pulumi.dev.yaml"
FUNCTION = "aws:lambda/function:Function"


def test_the_dev_stack_switches_removal_on() -> None:
    config = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    # A real key with the mode's own word: not in a comment, and not Pulumi's "true".
    assert config["assay-platform:staleVectorRemoval"] == "remove"
    assert stale_vectors.mode_from({stale_vectors.MODE_VARIABLE: "remove"}) == "remove"


def test_the_stacks_two_words_are_the_sweepers_two_modes() -> None:
    assert set(STALE_VECTOR_MODES) == {stale_vectors.MODE_COUNT, stale_vectors.MODE_REMOVE}
    # A stack that says nothing only counts.
    program = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    assert '(conf.get("staleVectorRemoval") or "count").strip()' in program


def _by_name(prefix: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Every resource of this test that the mocks were given under a prefix, of whatever
    type, by its name without the prefix. The prefix is taken out of its inputs too, so it
    must be a word found nowhere else."""
    found = {}
    for type_token in sorted({resource.pulumi_resource_type for resource in CREATED}):
        for name, inputs in registered(type_token, f"{prefix}-"):
            plain = json.loads(json.dumps(inputs, sort_keys=True, default=str).replace(prefix, "X"))
            found[name.removeprefix(f"{prefix}-")] = (type_token, plain)
    return found


@pulumi.runtime.test
def test_the_switch_changes_one_variable_of_the_sweeper_and_nothing_else() -> Any:
    counting = _stack("svcounting", stale_vector_removal="count")
    removing = _stack("svremoving", stale_vector_removal="remove")

    def check(_: list[Any]) -> None:
        before, after = _by_name("svcounting"), _by_name("svremoving")
        # The same resources either way: none added, none removed.
        assert sorted(before) == sorted(after)
        # The comparison is not vacuous: the roles' policies, the worker's task definition,
        # the state machine and every function are among what is compared.
        assert {
            "pipeline-sweeper-fn",
            "pipeline-steps-fn",
            "pipeline-scan-fn",
            "pipeline-starter-fn",
            "pipeline-sweeper-policy",
            "pipeline-worker-task-policy",
            "pipeline-worker-task",
            "pipeline",
        } <= set(before)
        changed = {name for name in before if before[name] != after[name]}
        assert changed == {"pipeline-sweeper-fn"}
        was, now = before["pipeline-sweeper-fn"][1], after["pipeline-sweeper-fn"][1]
        assert before["pipeline-sweeper-fn"][0] == FUNCTION
        differing = {key for key in was.keys() | now.keys() if was.get(key) != now.get(key)}
        assert differing == {"environment"}
        old, new = was["environment"]["variables"], now["environment"]["variables"]
        assert {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)} == {
            stale_vectors.MODE_VARIABLE
        }
        assert (old[stale_vectors.MODE_VARIABLE], new[stale_vectors.MODE_VARIABLE]) == (
            "count",
            "remove",
        )

    # Settled: every resource of both stacks is registered before anything is compared.
    return after_settled(counting.state_machine.id, removing.state_machine.id).apply(check)
