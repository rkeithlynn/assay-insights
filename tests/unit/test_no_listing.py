"""The pipeline and the API never work from a listing of any prefix (build step 6).

They work from database rows and scan events only; no session they get may list a bucket
either (assay_tss.policies, decision 16). This test reads the source: no listing call may
appear in the API, the pipeline or the shared schemas. The isolation tests and the
provisioning role's probe list on purpose (to prove a refusal, or the one key they read),
and are not part of either.

**One exemption** (owner, 2026-12-01): the worker's isolation probe asks S3 Vectors to list
its own tenant's index, once, in one named function, to show that a worker session is
refused. Only the worker task holds a worker session, so the call has to be in the pipeline's
code. `REFUSAL_CHECKS` names the file, the call and the function; the call may appear nowhere
else, and no more than once there.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECKED = ("api/assay_api", "workers/assay_workers", "schemas/assay_schemas")
LISTING_CALLS = frozenset(
    {
        "list_objects",
        "list_objects_v2",
        "list_object_versions",
        "list_multipart_uploads",
        "list_vectors",
        "get_paginator",
        "ListObjects",
        "ListObjectsV2",
        "ListObjectVersions",
    }
)
# The one listing call the pipeline's code may hold: the isolation probe shows that a worker
# session is refused when it lists its own tenant's vectors. One name, one function, once.
REFUSAL_CHECKS = {
    ("workers/assay_workers/worker/probe.py", "list_vectors"): "_listing_vectors_is_refused",
}


def _sources() -> list[Path]:
    return sorted(p for tree in CHECKED for p in (ROOT / tree).rglob("*.py"))


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _exempt(path: Path, tree: ast.AST) -> set[int]:
    """The nodes of `path` that sit inside a function `REFUSAL_CHECKS` names for it and
    carry the one call that function is exempted for."""
    relative = path.relative_to(ROOT).as_posix()
    exempt: set[int] = set()
    for (file, call), function in REFUSAL_CHECKS.items():
        if file != relative:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function:
                exempt |= {id(inner) for inner in ast.walk(node) if _name(inner) == call}
    return exempt


def test_there_are_sources_to_check() -> None:
    names = {p.name for p in _sources()}
    assert {"scan.py", "steps.py", "sweeper.py", "batches.py", "storage.py"} <= names


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_listing_call(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    exempt = _exempt(path, tree)
    for node in ast.walk(tree):
        if id(node) in exempt:
            continue
        name = _name(node)
        assert name not in LISTING_CALLS, f"{path.name}: {name}"


def test_the_one_exemption_is_the_probes_refusal_check_and_no_other() -> None:
    assert REFUSAL_CHECKS == {
        ("workers/assay_workers/worker/probe.py", "list_vectors"): "_listing_vectors_is_refused"
    }


def test_the_exempted_call_appears_exactly_once_in_its_file_and_in_its_function() -> None:
    for (file, call), function in REFUSAL_CHECKS.items():
        source = (ROOT / file).read_text(encoding="utf-8")
        # Once in the file's whole text: not in a comment or a docstring either.
        assert source.count(call) == 1, file
        tree = ast.parse(source)
        functions = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function
        ]
        assert len(functions) == 1, function
        inside = [node for node in ast.walk(functions[0]) if _name(node) == call]
        everywhere = [node for node in ast.walk(tree) if _name(node) == call]
        # The call is made, as an attribute, once, and only there.
        assert len(inside) == len(everywhere) == 1
        assert isinstance(inside[0], ast.Attribute)


def test_the_exemption_frees_no_other_call_and_no_other_function() -> None:
    """The same function may hold no other listing call, and the same call in any other
    function of the file is still refused."""
    [((file, call), function)] = REFUSAL_CHECKS.items()
    path = ROOT / file
    other_call = ast.parse(f"def {function}(api):\n    api.list_objects_v2()\n")
    assert _exempt(path, other_call) == set()
    elsewhere = ast.parse(f"def another(api):\n    api.{call}()\n")
    assert _exempt(path, elsewhere) == set()
    in_place = ast.parse(f"def {function}(api):\n    api.{call}()\n")
    assert len(_exempt(path, in_place)) == 1
    # And in any other file the function's name frees nothing.
    assert _exempt(ROOT / "workers/assay_workers/steps.py", in_place) == set()
