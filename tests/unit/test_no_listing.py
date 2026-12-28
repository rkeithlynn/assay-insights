"""The pipeline and the API never work from a listing of any prefix (build step 6).

They work from database rows and scan events only; no session they get may list a bucket
either (assay_tss.policies, decision 16). This test reads the source: no listing call may
appear in the API, the pipeline or the shared schemas. The isolation tests and the
provisioning role's probe list on purpose (to prove a refusal, or the one key they read),
and are not part of either.

**Two exemptions. The first** (owner, 2026-12-01): the worker's isolation probe asks S3
Vectors to list its own tenant's index, once, in one named function, to show that a worker
session is refused. Only the worker task holds a worker session, so the call has to be in the
pipeline's code. `REFUSAL_CHECKS` names the file, the call and the function; the call may
appear nowhere else, and no more than once there.

**The second** (owner, 2026-12-28): "Code may list one package's prefix in a cases bucket, to
remove its files and see them gone. ... The ban stands for archive buckets and for all other
code." `PACKAGE_REMOVALS` names the three functions, each by its class and its name: one
`list_objects_v2` in each, of the session's own cases bucket, under a prefix that is one
package's or one key of it.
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
# The functions that remove what one draft package left in a cases bucket and see it gone, and
# what each asks the listing for: the package's own prefix, or exactly one key.
PACKAGE_STORE = "workers/assay_workers/package_store.py"
PACKAGE_LISTING = "list_objects_v2"
PACKAGE_REMOVALS = {
    ("S3PackageRemover", "_listed"): "self._prefix",
    ("S3PackageTextRemover", "_listed"): "self._key",
    ("S3RecordRemover", "remove"): "key",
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
    if relative == PACKAGE_STORE:
        for method in _removals(tree).values():
            exempt |= {id(inner) for inner in ast.walk(method) if _name(inner) == PACKAGE_LISTING}
    return exempt


def _removals(tree: ast.AST) -> dict[tuple[str, str], ast.FunctionDef]:
    """The methods `PACKAGE_REMOVALS` names, each found in its own class."""
    return {
        (owner.name, method.name): method
        for owner in ast.walk(tree)
        if isinstance(owner, ast.ClassDef)
        for method in owner.body
        if isinstance(method, ast.FunctionDef) and (owner.name, method.name) in PACKAGE_REMOVALS
    }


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


# --- The removals of a draft package (owner, 2026-12-28) ---------------------------------------


def _package_store() -> ast.Module:
    return ast.parse((ROOT / PACKAGE_STORE).read_text(encoding="utf-8"))


def test_exactly_three_functions_may_list_a_packages_own_prefix() -> None:
    assert PACKAGE_REMOVALS == {
        ("S3PackageRemover", "_listed"): "self._prefix",
        ("S3PackageTextRemover", "_listed"): "self._key",
        ("S3RecordRemover", "remove"): "key",
    }
    tree = _package_store()
    found = _removals(tree)
    assert set(found) == set(PACKAGE_REMOVALS)
    everywhere = [node for node in ast.walk(tree) if _name(node) == PACKAGE_LISTING]
    inside = [
        node
        for method in found.values()
        for node in ast.walk(method)
        if _name(node) == PACKAGE_LISTING
    ]
    # One call in each, made as an attribute, and none anywhere else in the file.
    assert len(everywhere) == len(inside) == len(PACKAGE_REMOVALS)
    assert all(isinstance(node, ast.Attribute) for node in inside)


def test_each_lists_the_sessions_cases_bucket_under_one_package_and_nothing_wider() -> None:
    tree = _package_store()
    for name, method in _removals(tree).items():
        [call] = [
            node
            for node in ast.walk(method)
            if isinstance(node, ast.Call) and _name(node.func) == PACKAGE_LISTING
        ]
        assert not call.args, name
        given = {word.arg: ast.unparse(word.value) for word in call.keywords}
        assert given == {
            "Bucket": "self._bucket",
            "Prefix": PACKAGE_REMOVALS[name],
            "MaxKeys": "PASS_KEYS",
        }, name
    # And the bucket each class lists is its session's cases bucket, never the archive's.
    buckets = [
        ast.unparse(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "self._bucket"
    ]
    assert buckets == ["ctx.cases_bucket"] * 3


def test_that_exemption_frees_no_other_call_class_function_or_file() -> None:
    path = ROOT / PACKAGE_STORE

    def freed(source: str, where: Path = path) -> int:
        return len(_exempt(where, ast.parse(source)))

    listing = "        self._s3.list_objects_v2()\n"
    in_place = f"class S3PackageRemover:\n    def _listed(self):\n{listing}"
    assert freed(in_place) == 1
    assert freed(in_place, ROOT / "workers/assay_workers/steps.py") == 0
    assert freed(f"class S3PackageRemover:\n    def remove(self):\n{listing}") == 0
    assert freed(f"class Another:\n    def _listed(self):\n{listing}") == 0
    assert freed("def _listed(s3):\n    s3.list_objects_v2()\n") == 0
    for call in LISTING_CALLS - {PACKAGE_LISTING}:
        other = f"class S3PackageRemover:\n    def _listed(self):\n        self._s3.{call}()\n"
        assert freed(other) == 0
