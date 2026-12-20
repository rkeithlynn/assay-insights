"""The chat-access isolation test's fixture key (owner, 2026-12-07): under chat/, under the
reserved ID, and never a key `chat_key` can build. The isolation run of 2026-12-07 failed on
its first form, which built it with `chat_key` and was refused."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from assay_tss import keys

ROOT = Path(__file__).resolve().parents[2]


def test_the_fixture_key_is_under_chat_and_the_reserved_id() -> None:
    reserved = keys.RESERVED_DOCUMENT_ID
    assert keys.isolation_fixture_chat_key() == f"chat/{reserved}/{reserved}.json"
    with pytest.raises(keys.ReservedId):
        keys.chat_key(reserved, reserved)


def test_no_isolation_test_builds_a_key_from_the_reserved_id_through_a_checked_builder() -> None:
    """Every key builder that checks its IDs refuses the reserved one: an isolation test that
    hands it one fails in AWS, as the first chat test did. They use the fixture builders."""
    checked = {"chat_key", "original_key", "text_key", "fields_key", "inbox_key", "vector_key"}
    for path in (ROOT / "tests" / "isolation").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in checked:
                continue
            for arg in node.args:
                assert not (
                    isinstance(arg, ast.Attribute) and arg.attr == "RESERVED_DOCUMENT_ID"
                ), f"{path.name}: {node.func.attr} with the reserved ID"
