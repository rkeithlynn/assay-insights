"""The tool's `strict` mark is the model's own setting, and thinking is never set (the catalog
deploy; owner, 2026-12-04).

- `model.request` is the one place a request is built. For a model whose catalog row says
  `strict_tools` it marks the tool `strict`; for any other model the request has **no
  `strict` key at all**, which is the request that was measured on 2026-12-04.
- The steps send their tenant's model's own setting, learned from `pipeline.worker_model()`.
- A request names no thinking setting, whatever the model: each model runs with its default.
- The step's own check of an answer does not depend on the mark.
"""

from __future__ import annotations

import ast
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from assay_workers.worker import ask, model
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import FakeModels, reads_the_package
from tests.unit.step6 import TEST_INGEST_PROFILE, Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_long_prompt import the_tenants_model, untitled_page
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, field_rows, package, pdf
from tests.unit.test_worker_step6 import deps_for

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKER = REPO_ROOT / "workers" / "assay_workers"
TOOL = model.Tool(
    name="record_thing",
    description="Record the thing.",
    schema={"type": "object", "properties": {"thing": {"type": "string"}}, "required": ["thing"]},
)


def request(strict: Any) -> dict[str, Any]:
    return model.request(
        profile_id="us.example.model-v1",
        system="Call the tool.",
        text="Some text.",
        tool=TOOL,
        max_tokens=100,
        strict=strict,
    )


# --- The request ----------------------------------------------------------------------------------


def test_a_model_that_is_marked_gets_a_strict_tool() -> None:
    [tool] = request(True)["toolConfig"]["tools"]
    assert tool["toolSpec"]["strict"] is True


def test_a_model_that_is_not_marked_gets_a_request_with_no_strict_key_at_all() -> None:
    """Not `"strict": false`: the key is absent, as in the requests that were measured."""
    [tool] = request(False)["toolConfig"]["tools"]
    assert "strict" not in tool["toolSpec"]
    assert set(tool["toolSpec"]) == {"name", "description", "inputSchema"}


def test_the_two_requests_differ_in_that_one_key_and_nothing_else() -> None:
    marked, plain = request(True), request(False)
    del marked["toolConfig"]["tools"][0]["toolSpec"]["strict"]
    assert marked == plain


@pytest.mark.parametrize("strict", [None, "true", 1, 0, "", []])
def test_there_is_no_default_a_request_says_true_or_false(strict: Any) -> None:
    """Whoever builds a request says which. Anything but true or false builds none."""
    with pytest.raises(ValueError, match="true or false"):
        request(strict)
    with pytest.raises(TypeError):
        model.request(  # type: ignore[call-arg]
            profile_id="us.example.model-v1",
            system="Call the tool.",
            text="Some text.",
            tool=TOOL,
            max_tokens=100,
        )


@pytest.mark.parametrize("strict", [True, False])
def test_a_request_never_names_thinking_or_anything_else_of_the_models(strict: bool) -> None:
    """Thinking stays the model's default (owner, 2026-12-04): no request field, ever. The
    request is its five parts, as it has been since stage 3a."""
    made = request(strict)
    assert set(made) == {"modelId", "system", "messages", "inferenceConfig", "toolConfig"}
    assert made["inferenceConfig"] == {"maxTokens": 100}
    assert made["toolConfig"]["toolChoice"] == {"auto": {}}
    assert set(made["toolConfig"]) == {"tools", "toolChoice"}
    text = repr(made).lower()
    for word in ("thinking", "reasoning", "additionalmodelrequestfields", "budget_tokens"):
        assert word not in text


def test_no_code_of_the_worker_or_its_scripts_can_set_thinking() -> None:
    """Read from the source: nothing that builds or sends a request names a thinking setting
    or Converse's field for model-specific settings."""
    sources = [
        *sorted((WORKER / "worker").glob("*.py")),
        REPO_ROOT / "scripts" / "seed.py",
        REPO_ROOT / "scripts" / "check_extraction_tools.py",
    ]
    assert len(sources) > 10
    for path in sources:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        strings = {
            node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }  # fmt: skip
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
            node.arg for node in ast.walk(tree) if isinstance(node, ast.keyword) and node.arg
        }
        for word in ("additionalModelRequestFields", "budget_tokens", "reasoningConfig"):
            assert word not in strings and word not in names, (path.name, word)
        # A dictionary key or a keyword named for thinking: none.
        assert not {s for s in strings if s.lower() in {"thinking", "reasoning"}}, path.name


SAMPLING = ("temperature", "topP", "top_p", "topK", "top_k")


@pytest.mark.parametrize("strict", [True, False])
def test_a_request_never_sets_a_sampling_parameter(strict: bool) -> None:
    """Claude Sonnet 5.5 answers a request that sets `temperature`, `top_p` or `top_k` with an
    error, and Claude Haiku 5.5 is to be sent none (owner, 2026-12-04). A request's inference
    settings are its cap on output tokens and nothing else, for every model."""
    made = request(strict)
    assert made["inferenceConfig"] == {"maxTokens": 100}
    text = repr(made).lower()
    for word in SAMPLING:
        assert word.lower() not in text


def test_no_code_that_asks_a_model_can_set_a_sampling_parameter() -> None:
    """Read from the source of everything that sends a model a request: the worker (its steps
    and its probe), the seed's test call, the extraction check and the isolation tests.

    - Every `inferenceConfig` written anywhere holds `maxTokens` and no other key.
    - No sampling parameter is a dictionary key, a string or a keyword anywhere, but for one
      thing that is not a model's: `topK`, the number of results asked of a vector query."""
    sources = [
        *sorted(WORKER.rglob("*.py")),
        REPO_ROOT / "scripts" / "seed.py",
        REPO_ROOT / "scripts" / "check_extraction_tools.py",
        *sorted((REPO_ROOT / "tests" / "isolation").glob("*.py")),
    ]
    assert len(sources) > 30
    configs = 0
    for path in sources:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "inferenceConfig":
                        configs += 1
                        assert isinstance(value, ast.Dict), path.name
                        assert [k.value for k in value.keys if isinstance(k, ast.Constant)] == [
                            "maxTokens"
                        ], path.name
                        assert len(value.keys) == 1, path.name
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value not in SAMPLING, (path.name, node.value)
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg in SAMPLING:
                        # A vector query's own argument, never a model's.
                        called = node.func.attr if isinstance(node.func, ast.Attribute) else ""
                        assert (keyword.arg, called) == ("topK", "query_vectors"), path.name
            if isinstance(node, ast.keyword) and node.arg == "inferenceConfig":
                raise AssertionError(f"{path.name}: inferenceConfig is passed as a keyword")
    # The worker's one request, and the isolation tests' own.
    assert configs >= 2


def test_a_request_is_built_in_one_place() -> None:
    """`toolSpec` and the `strict` key are written in `model.request` and nowhere else in the
    worker; the scripts build their requests with it."""
    for path in sorted(WORKER.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        keys = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and node.value in ("toolSpec", "toolChoice")
        }
        if path.name == "model.py" and path.parent.name == "worker":
            assert keys == {"toolSpec", "toolChoice"}
        else:
            assert not keys, path
    for script in ("seed.py", "check_extraction_tools.py"):
        source = (REPO_ROOT / "scripts" / script).read_text(encoding="utf-8")
        assert '"toolSpec"' not in source and "'toolSpec'" not in source


class Client:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def converse(self, **request: Any) -> dict[str, Any]:
        self.requests.append(request)
        return {
            "stopReason": "tool_use",
            "output": {
                "message": {"content": [{"toolUse": {"name": TOOL.name, "input": {"thing": "x"}}}]}
            },
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


@pytest.mark.parametrize("strict", [True, False])
def test_the_model_client_sends_what_it_is_told(strict: bool) -> None:
    client = Client()
    reply = model.BedrockModel(client).converse(
        profile_id="us.example.model-v1",
        system="Call the tool.",
        text="Some text.",
        tool=TOOL,
        max_tokens=100,
        strict=strict,
    )
    assert client.requests == [request(strict)]
    # The reply is read the same way either way.
    assert reply.single_call == {"thing": "x"}


def test_a_workers_model_says_whether_its_tool_is_strict_and_has_no_default_for_it() -> None:
    with pytest.raises(TypeError):
        model.WorkerModel(  # type: ignore[call-arg]
            model_id=uuid.uuid4(),
            profile_id="us.example.model-v1",
            price_in=Decimal(1),
            price_out=Decimal(5),
        )
    one_price = model.WorkerModel(
        model_id=None,
        profile_id="us.example.model-v1",
        price_in=Decimal(1),
        price_out=Decimal(5),
        strict_tools=False,
    )
    # A threshold is the exception: a model has one price unless its row says otherwise.
    assert one_price.long_prompt_tokens is None


# --- Through the steps ----------------------------------------------------------------------------


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def package_with_an_untitled_page() -> bytes:
    """The loan package and one page no rule places: every step that asks a model asks."""
    pages = package()
    pages.append(["SYNTHETIC TEST DOCUMENT", f"Run {uuid.uuid4().hex[:12]}", "", "General terms."])
    return pdf(pages)


@requires_db
@pytest.mark.parametrize("strict", [True, False])
def test_every_step_sends_its_tenants_models_own_mark(
    w: World, tmp_path: Path, engines: list[Any], strict: bool
) -> None:
    with the_tenants_model(w, strict=strict, long_prompt=None):
        doc_id, b, job = start(w, package_with_an_untitled_page())
        models = reads_the_package()
        deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
        assert worker_run.run(job, deps) == "continue"
    asked = {call.tool.name for call in models.calls}
    assert {"assign_pages_with_evidence", "record_signing", "record_loan_application"} <= asked
    assert [call.strict for call in models.calls] == [strict] * len(models.calls)
    assert {call.profile_id for call in models.calls} == {TEST_INGEST_PROFILE}
    # The step's own check of every answer is the same: the same fields, nothing flagged.
    assert detail(w, doc_id, "extract")["review"] == []
    assert len([r for r in field_rows(w, doc_id) if r[0] == "loan_application"]) == 7


@requires_db
def test_the_worker_learns_both_settings_from_the_lookup_and_from_nowhere_else(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    for strict, long_prompt in ((True, None), (False, 100_000), (False, None), (True, 250_000)):
        with the_tenants_model(w, strict=strict, long_prompt=long_prompt):
            _doc_id, b, job = start(w, untitled_page())
            deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=FakeModels())
            seen: list[model.WorkerModel] = []
            real = ask.worker_model

            def spy(deps_: Any, real: Any = real, seen: list[model.WorkerModel] = seen) -> Any:
                seen.append(real(deps_))
                return seen[-1]

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(ask, "worker_model", spy)
                assert worker_run.run(job, deps) == "continue"
        assert seen and {(m.strict_tools, m.long_prompt_tokens) for m in seen} == {
            (strict, long_prompt)
        }
    source = (WORKER / "worker" / "ask.py").read_text(encoding="utf-8")
    assert source.count("FROM pipeline.worker_model()") == 1
    # No setting of a model comes from the task's environment.
    main = (WORKER / "worker" / "__main__.py").read_text(encoding="utf-8")
    assert "STRICT" not in main and "LONG_PROMPT" not in main
