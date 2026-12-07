"""`scripts/data_retention.py` (owner, 2026-12-06): reads the account's two Bedrock
data-retention settings and each listed catalog model's own record, and with `--set-none`
sets the models endpoint's account setting to `none`, and nothing else.

No AWS call: every request is a stand-in. Made-up Regions and models.
"""

from __future__ import annotations

import ast
import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from botocore.exceptions import EndpointConnectionError

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "data_retention.py"
HOME, OTHER = "aa-north-1", "aa-north-2"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("data_retention_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Bedrock:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[str] = []

    def get_account_data_retention(self) -> Any:
        self.calls.append("get_account_data_retention")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Endpoint:
    """The models endpoint, a Region: its account setting and its list of models."""

    def __init__(self, setting: str, models: list[dict[str, Any]]) -> None:
        self.setting, self.models = setting, models
        self.sent: list[tuple[str, str, str, Any]] = []

    def __call__(
        self, method: str, region: str, path: str, body: dict[str, Any] | None
    ) -> tuple[int, bytes]:
        self.sent.append((method, region, path, body))
        if method == "PUT" and path == "/v1/data_retention":
            self.setting = str((body or {}).get("mode"))
            return 200, json.dumps({"mode": self.setting, "updated_at": 1}).encode()
        if method == "GET" and path == "/v1/data_retention":
            return 200, json.dumps({"mode": self.setting}).encode()
        if method == "GET" and path == "/v1/models":
            return 200, json.dumps({"object": "list", "data": self.models}).encode()
        return 404, b"{}"


def record(name: str, mode: str = "default") -> dict[str, Any]:
    return {
        "id": name,
        "data_retention": {
            "allowed_modes": ["default", "none", "aws_review"],
            "mode": mode,
            "source": "model_default" if mode == "default" else "account",
        },
    }


def catalog(script: ModuleType) -> list[Any]:
    cd = script.cd
    return [
        cd.CatalogModel("Small", "example.small-4-5-20251001-v1:0", (HOME, OTHER)),
        cd.CatalogModel("New", "example.new-5-5", (HOME, OTHER)),
        cd.CatalogModel("Embedding", "example.embed-v2:0", (HOME,)),
    ]


SET = dt.datetime(2026, 12, 1, 23, 8, 32, tzinfo=dt.UTC)


def test_reading_says_both_settings_and_each_listed_models_record(script: ModuleType) -> None:
    endpoint = Endpoint("inherit", [record("example.small-4-5")])
    bedrock = Bedrock({"mode": "none", "updatedAt": SET})
    lines = script.reading([HOME], lambda region: bedrock, endpoint, catalog(script))
    assert lines == [
        f"{HOME}:",
        "  control plane: none, set 2026-12-01 23:08:32 UTC",
        "  models endpoint, account setting: inherit",
        "    Small (example.small-4-5): effective mode default, source model_default, allows "
        "aws_review, default, none",
        "    New: not listed: nothing can be read of it here",
        "    Embedding: not listed: nothing can be read of it here",
    ]
    # Reads only.
    assert [sent[0] for sent in endpoint.sent] == ["GET", "GET"]
    assert bedrock.calls == ["get_account_data_retention"]


def test_set_none_sets_the_endpoints_account_setting_and_nothing_else(script: ModuleType) -> None:
    endpoint = Endpoint("inherit", [record("example.small-4-5")])
    passed, lines = script.set_none([HOME, OTHER], endpoint)
    assert passed
    assert endpoint.sent == [
        ("PUT", HOME, "/v1/data_retention", {"mode": "none"}),
        ("PUT", OTHER, "/v1/data_retention", {"mode": "none"}),
    ]
    assert lines == [
        f"{HOME}: set; the endpoint answered mode none",
        f"{OTHER}: set; the endpoint answered mode none",
    ]


def test_a_refused_or_unanswered_setting_says_not_set_and_fails(script: ModuleType) -> None:
    def refused(method: str, region: str, path: str, body: Any) -> tuple[int, bytes]:
        if region == HOME:
            return 403, b'{"error": "access_denied"}'
        raise EndpointConnectionError(endpoint_url="https://example.invalid")

    passed, lines = script.set_none([HOME, OTHER], refused)
    assert not passed
    assert lines == [f"{HOME}: NOT SET (HTTP 403)", f"{OTHER}: NOT SET (EndpointConnectionError)"]


def test_what_cannot_be_read_is_said_and_odd_answers_are_not_echoed(script: ModuleType) -> None:
    def broken(method: str, region: str, path: str, body: Any) -> tuple[int, bytes]:
        if path == "/v1/data_retention":
            return 200, json.dumps({"mode": "none\nok: all fine"}).encode()
        return 500, b""

    bedrock = Bedrock(EndpointConnectionError(endpoint_url="https://example.invalid"))
    lines = script.reading([HOME], lambda region: bedrock, broken, catalog(script))
    assert lines == [
        f"{HOME}:",
        "  control plane: could not be read (EndpointConnectionError)",
        "  models endpoint, account setting: not given",
        "  models endpoint, catalog models: could not be read (HTTP 500)",
    ]


def test_the_script_writes_no_account_region_or_model_and_sets_only_one_thing() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert re.search(r"\b\d{12}\b", source) is None
    assert re.search(r"\b(?:us|eu|ap|ca|sa|me|af)-[a-z]+-\d\b", source) is None
    assert "anthropic." not in source and "amazon." not in source
    tree = ast.parse(source)
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    # No AWS SDK write of any kind: the one change is the endpoint's own PUT.
    assert not {
        name for name in calls if name.startswith(("put_", "update_", "create_", "delete_"))
    }
    methods = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "request"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert methods == {"GET", "PUT"}
    assert source.count('"PUT"') == 1
