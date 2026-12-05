"""The isolation probe and a model's own request settings (the catalog deploy; owner,
2026-12-04).

The probe's one model call is the request a step sends its tenant's model: with the tool
marked `strict` for a model whose catalog row says so, and with no `strict` key for one that
runs without the mark. It learns which from `pipeline.worker_model()`, as a step does. Its
three billed calls are counted in the worker's own total. No check was added: the probe
still makes 199.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from assay_workers.worker import billed
from tests.unit.pgtest import requires_db
from tests.unit.test_worker_probe import CHECKS, World, failed, world

pytestmark = requires_db
__all__ = ["world"]  # the fixture, re-used


@contextmanager
def the_probes_model(world: World, *, strict: bool, long_prompt: int | None) -> Iterator[None]:
    world.db.execute(
        "UPDATE assay.ai_models SET strict_tools = %s, long_prompt_tokens = %s WHERE id = %s",
        strict,
        long_prompt,
        world.model,
    )
    try:
        yield
    finally:
        world.db.execute(
            "UPDATE assay.ai_models SET strict_tools = true, long_prompt_tokens = NULL "
            "WHERE id = %s",
            world.model,
        )


def test_a_model_that_runs_without_the_mark_is_probed_without_it(world: World) -> None:
    with the_probes_model(world, strict=False, long_prompt=100_000):
        checks = world.probe(world.prepare()).run()
        assert failed(checks) == [] and len(checks) == CHECKS
        [request] = world.task_bedrock.requests
    [tool] = request["toolConfig"]["tools"]
    assert "strict" not in tool["toolSpec"]
    assert set(tool["toolSpec"]) == {"name", "description", "inputSchema"}
    assert request["toolConfig"]["toolChoice"] == {"auto": {}}
    assert set(request) == {"modelId", "system", "messages", "inferenceConfig", "toolConfig"}


def test_a_model_with_the_mark_is_probed_with_it_as_before(world: World) -> None:
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == [] and len(checks) == CHECKS
    [request] = world.task_bedrock.requests
    assert request["toolConfig"]["tools"][0]["toolSpec"]["strict"] is True


def test_the_probes_three_billed_calls_are_in_the_workers_own_total(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """A run's Textract page, model call and embedding call are real and billed, and each has
    its usage row. Each is also one line of the worker's count, at the row's cost."""
    cases = world.prepare()
    before = world.db.rows("SELECT count(*) FROM assay.ai_usage")[0][0]
    with caplog.at_level(logging.INFO, logger="assay.worker"):
        assert failed(world.probe(cases).run()) == []
    rows = world.db.rows(
        "SELECT service, operation, cost FROM assay.ai_usage ORDER BY at DESC LIMIT %s",
        world.db.rows("SELECT count(*) FROM assay.ai_usage")[0][0] - before,
    )
    lines = [r for r in caplog.records if r.getMessage() == billed.BILLED_CALL]
    assert len(lines) == len(rows) == 3
    assert sorted((r.service, r.operation, r.cost.value) for r in lines) == sorted(  # type: ignore[attr-defined]
        (row[0], row[1], row[2]) for row in rows
    )
    assert {(r.service, r.operation) for r in lines} == {  # type: ignore[attr-defined]
        ("textract", "DetectDocumentText"),
        ("bedrock", "Converse"),
        ("bedrock", "InvokeModel"),
    }
