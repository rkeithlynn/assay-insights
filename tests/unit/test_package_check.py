"""scripts/package_check.py: it asks before creating anything, keeps to one tenant, never
shows the token, sends no file name, and says plainly whether a package ended as it should.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import sys
import time
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.request import Request

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "package_check.py"
EICAR_SHA256 = "275a021bbfb6489e54d471899f7db9d1663fc695ec2fe2a2c4538aabf651fd0f"
TENANT = uuid.UUID("7f3a91c2-0000-4000-8000-000000000001")
HOST = "portal.example.test"
PACKAGE = "11111111-2222-4333-8444-555555555555"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("package_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["package_check"] = module
    spec.loader.exec_module(module)
    return module


def _token(minutes: float, use: str = "access") -> str:
    claims = {"token_use": use, "exp": time.time() + minutes * 60}

    def part(value: Any) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part(claims)}.signature-part"


class FakeApi:
    """The portal's API and the cases bucket, as the script would meet them."""

    def __init__(self, *, me_tenant: uuid.UUID = TENANT, ending: str = "ready") -> None:
        self.me_tenant = me_tenant
        self.ending = ending  # what the scans make of the package
        self.calls: list[tuple[str, str]] = []
        self.registered: list[dict[str, Any]] = []
        self.sent_body: dict[str, Any] = {}
        self.uploaded: dict[str, bytes] = {}
        self.reads = 0
        self.withdrawn = False
        self.sweeps_until_removed = 2

    def package(self) -> dict[str, Any]:
        self.reads += 1
        scanning = self.reads < 2
        status, reason = "uploading", None
        if not scanning:
            status = self.ending
            reason = "threat_found" if self.ending == "refused" else None
        if self.withdrawn:
            status, reason = "withdrawn", "withdrawn"
            self.sweeps_until_removed -= 1
        gone = (self.withdrawn and self.sweeps_until_removed <= 0) or status == "refused"
        files = [
            {
                "id": f["id"],
                "kind": f["kind"],
                "media_type": f["media_type"],
                "size_bytes": f["size_bytes"],
                "status": "registered"
                if scanning
                else "infected"
                if self.ending == "refused" and f["kind"] == "other"
                else "clean",
                "verdict_at": None,
                "removed_at": "2026-12-27T20:00:00Z" if gone else None,
                "seen_gone_at": None,
            }
            for f in self.registered
        ]
        return {
            "id": PACKAGE,
            "status": status,
            "reason": reason,
            "file_days": 1,
            "emptied_at": "2026-12-27T20:20:00Z" if gone and self.reads > 6 else None,
            "files": files,
        }

    def send(self, request: Request) -> tuple[int, bytes]:
        method, url = request.get_method(), request.full_url
        self.calls.append((method, url))
        path = url.split(HOST, 1)[-1]

        def ok(body: Any, status: int = 200) -> tuple[int, bytes]:
            return status, json.dumps(body).encode()

        if url.startswith("https://cases.example.test/"):
            assert isinstance(request.data, bytes)
            self.uploaded[url.rsplit("/", 1)[-1]] = request.data
            return 200, b""
        if path == "/api/me":
            return ok(
                {
                    "role": "tenant-admin",
                    "mfa_required": False,
                    "tenant": {"id": str(self.me_tenant), "name": "Test Tenant"},
                    "user": {"email": "admin@example.test"},
                }
            )
        if path == "/api/packages" and method == "POST":
            assert isinstance(request.data, bytes)
            self.sent_body = json.loads(request.data)
            self.registered = [
                {**f, "id": f"file-{i}"} for i, f in enumerate(self.sent_body["files"])
            ]
            return ok(
                {
                    "id": PACKAGE,
                    "status": "uploading",
                    "file_days": 1,
                    "files": [
                        {
                            "id": f["id"],
                            "kind": f["kind"],
                            "sha256": f["sha256"],
                            "upload": {
                                "url": f"https://cases.example.test/{f['sha256']}",
                                "method": "PUT",
                                "headers": {"Content-Type": f["media_type"]},
                            },
                        }
                        # In another order than they were sent.
                        for f in reversed(self.registered)
                    ],
                },
                201,
            )
        if path == f"/api/packages/{PACKAGE}" and method == "GET":
            return ok(self.package())
        if path == f"/api/packages/{PACKAGE}/withdraw" and method == "POST":
            self.withdrawn = True
            return ok(self.package())
        return 404, b""


def _run(script: ModuleType, fake: FakeApi, answers: list[str], token: str, argv: list[str]) -> int:
    replies = iter(answers)
    result: int = script.run(
        argv,
        read_token=lambda _prompt: token,
        ask=lambda _prompt: next(replies),
        send=fake.send,
        sleep=lambda _s: None,
    )
    return result


CLEAN = ["clean", "--host", HOST, "--tenant", str(TENANT)]
EICAR = ["eicar", "--host", HOST, "--tenant", str(TENANT)]


def test_nothing_is_created_without_a_yes(script: ModuleType, capsys: Any) -> None:
    fake = FakeApi()
    assert _run(script, fake, ["no"], _token(30), CLEAN) == 0
    assert fake.calls == [("GET", f"https://{HOST}/api/me")]
    assert "Nothing was created." in capsys.readouterr().out


def test_another_tenants_token_is_refused_before_anything_is_created(script: ModuleType) -> None:
    fake = FakeApi(me_tenant=uuid.uuid4())
    assert _run(script, fake, [], _token(30), CLEAN) == 1
    assert [m for m, _ in fake.calls] == ["GET"]


@pytest.mark.parametrize("token", ["not-a-token", "a.b", None])
def test_a_wrong_or_short_lived_token_is_refused_without_a_call(
    script: ModuleType, token: str | None
) -> None:
    fake = FakeApi()
    for bad in (token or _token(5), _token(30, use="id")):
        assert _run(script, fake, [], bad, CLEAN) == 2
    assert fake.calls == []


def test_the_clean_case_uploads_each_file_to_its_own_link_and_ends_ready_then_removed(
    script: ModuleType, capsys: Any
) -> None:
    token = _token(30)
    fake = FakeApi()
    assert _run(script, fake, ["yes", "yes"], token, CLEAN) == 0
    # What was sent names no file: a kind, a type, a size and a digest each.
    assert set(fake.sent_body) == {"files"}
    assert [set(f) for f in fake.sent_body["files"]] == [
        {"kind", "media_type", "size_bytes", "sha256"}
    ] * 3
    assert [(f["kind"], f["media_type"]) for f in fake.sent_body["files"]] == [
        ("envelope", "application/pdf"),
        ("paystub", "application/pdf"),
        ("id_front", "image/png"),
    ]
    # Each upload went to the link registered under its own digest, whatever the order.
    assert len(fake.uploaded) == 3
    for digest, data in fake.uploaded.items():
        assert hashlib.sha256(data).hexdigest() == digest
    sizes = {f["sha256"]: f["size_bytes"] for f in fake.sent_body["files"]}
    assert {d: len(b) for d, b in fake.uploaded.items()} == sizes
    assert ("POST", f"https://{HOST}/api/packages/{PACKAGE}/withdraw") in fake.calls
    out = capsys.readouterr()
    assert "As expected: every file scanned clean, and the package is ready." in out.out
    assert "As expected: every file is recorded as removed." in out.out
    assert token not in out.out + out.err and token.split(".")[1] not in out.out + out.err
    # It calls the portal's own routes and the upload links, and nothing else.
    for _method, url in fake.calls:
        assert url.startswith((f"https://{HOST}/api/me", f"https://{HOST}/api/packages")) or (
            url.startswith("https://cases.example.test/")
        )


def test_the_clean_case_can_leave_the_package_and_can_wait_for_the_proof(
    script: ModuleType, capsys: Any
) -> None:
    fake = FakeApi()
    assert _run(script, fake, ["yes", "no"], _token(30), CLEAN) == 0
    assert not fake.withdrawn
    proof = FakeApi()
    assert _run(script, proof, ["yes", "yes"], _token(30), [*CLEAN, "--wait-for-proof"]) == 0
    assert "As expected: the prefix was seen empty." in capsys.readouterr().out


def test_the_clean_case_fails_if_the_package_is_refused(script: ModuleType, capsys: Any) -> None:
    fake = FakeApi(ending="refused")
    assert _run(script, fake, ["yes"], _token(30), CLEAN) == 1
    assert "NOT as expected" in capsys.readouterr().out


def test_the_eicar_case_expects_a_refusal_and_every_file_removed(
    script: ModuleType, capsys: Any
) -> None:
    fake = FakeApi(ending="refused")
    assert _run(script, fake, ["yes"], _token(30), EICAR) == 0
    assert "As expected: refused for a threat, and every file removed." in capsys.readouterr().out
    assert [(f["kind"], f["media_type"]) for f in fake.sent_body["files"]] == [
        ("envelope", "application/pdf"),
        ("other", "application/pdf"),
    ]
    # The test file is assembled in memory, and is the published one.
    assert EICAR_SHA256 in fake.uploaded
    # Nothing is withdrawn: a refused package's files go by themselves.
    assert not fake.withdrawn


def test_the_eicar_case_fails_if_the_package_became_ready(script: ModuleType, capsys: Any) -> None:
    fake = FakeApi(ending="ready")
    assert _run(script, fake, ["yes"], _token(30), EICAR) == 1
    assert "NOT as expected" in capsys.readouterr().out


def test_the_script_holds_no_test_file_and_writes_nothing(script: ModuleType) -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    # The EICAR bytes are ingest_check's masked form, unmasked there in memory.
    assert "MASKED_EICAR" not in source
    assert "open(" not in source and "write_bytes" not in source and "write_text" not in source
    png = script.one_pixel_png(7)
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"IEND\xaeB`\x82")
    assert script.one_pixel_png(7) != script.one_pixel_png(8)
