#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Exercise temporary packages in AWS through the portal's own API (slice 2).

Usage, from the repository root or in AWS CloudShell (Python's standard library only; keep
`ingest_check.py` beside this file, which uses its sign-in and its made-up files):

    uv run scripts/package_check.py clean --host <tenant portal host> --tenant <tenant id>
    python3 package_check.py eicar --host <tenant portal host> --tenant <tenant id>

Cases:

- `clean`: a made-up package of three files made in memory (an envelope PDF, a pay stub PDF
  and a one-pixel PNG as the front of an ID). It uploads each through its own link, waits
  for the three scan verdicts and expects the package to be `ready`. Then it offers to
  withdraw the package, and waits until every file is recorded as removed. With
  `--wait-for-proof` it also waits until the package's prefix was seen empty, which is
  recorded only once the upload links have ended (about twenty minutes after the package
  was made).
- `eicar`: a made-up envelope PDF and the EICAR anti-malware test file, assembled in memory
  at run time. GuardDuty should find it; the package should be `refused` (`threat_found`),
  and every file of it removed at once. Run this case in AWS CloudShell.

It signs in as you: paste the access token of your signed-in portal tab (a tenant admin) at
the hidden prompt. The token is never echoed, logged, written to disk or passed on a command
line. The script calls only the portal's own routes (`/api/me`, `/api/packages`) and the
presigned upload links. It refuses unless the token's tenant is the one named with
`--tenant`, and asks before it creates anything.

Nothing is written to disk, and no file has a name: a package's files are a kind, a type, a
size and a digest. **Nothing uploaded here is ever a document.**
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib.util
import struct
import sys
import time
import uuid
import zlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

POLL_SECONDS = 10
VERDICT_LIMIT_SECONDS = 15 * 60
REMOVAL_LIMIT_SECONDS = 10 * 60
PROOF_LIMIT_SECONDS = 30 * 60
PDF, PNG = "application/pdf", "image/png"


def shared() -> ModuleType:
    """`ingest_check.py`, from beside this file: the sign-in, the HTTP calls, the made-up
    PDF and the masked EICAR bytes are its own, written once."""
    path = Path(__file__).resolve().with_name("ingest_check.py")
    spec = importlib.util.spec_from_file_location("ingest_check", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("ingest_check.py must be beside this script")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def one_pixel_png(shade: int) -> bytes:
    """A valid one-pixel greyscale PNG, made in memory."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    pixel = zlib.compress(bytes([0, shade % 256]))
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixel) + chunk(b"IEND", b"")
    )


def made_up(case: str, base: ModuleType) -> list[tuple[str, str, bytes]]:
    """The package's files: kind, media type, bytes. New bytes on every run."""
    label = uuid.uuid4().hex[:12]
    envelope = ("envelope", PDF, base.small_pdf(f"package-check envelope {label}"))
    if case == "eicar":
        return [envelope, ("other", PDF, base.eicar_bytes())]
    return [
        envelope,
        ("paystub", PDF, base.small_pdf(f"package-check pay stub {label}")),
        ("id_front", PNG, one_pixel_png(uuid.uuid4().int)),
    ]


def show(package: dict[str, Any]) -> None:
    reason = f" ({package['reason']})" if package.get("reason") else ""
    print(f"Package {package['id']}: {package['status']}{reason}")
    for f in package.get("files", []):
        removed = ", removed" if f.get("removed_at") else ""
        gone = ", seen gone" if f.get("seen_gone_at") else ""
        print(f"  {f['kind']} ({f['media_type']}): {f['status']}{removed}{gone}")


def run(
    argv: list[str],
    *,
    read_token: Callable[[str], str] = getpass.getpass,
    ask: Callable[[str], str] = input,
    send: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
) -> int:
    base = shared()
    send = send or base.urlopen_send
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("case", choices=["clean", "eicar"])
    parser.add_argument("--host", required=True, help="the tenant portal's host name")
    parser.add_argument("--tenant", required=True, type=uuid.UUID, help="the test tenant's ID")
    parser.add_argument("--wait-for-proof", action="store_true")
    args = parser.parse_args(argv)
    host = args.host.strip().lower()
    if not base.HOST_SHAPE.match(host):
        print("--host must be a host name, such as the tenant portal's (no https://).")
        return 2

    token = read_token("Access token from your portal tab (input hidden): ").strip()
    try:
        left = base.token_minutes_left(token, now())
    except ValueError as exc:
        print(f"Not used: {exc}.")
        return 2
    if left < base.MIN_TOKEN_MINUTES:
        print(f"The token expires in {max(left, 0):.0f} minutes. Copy a fresh one and run again.")
        return 2
    api = base.Api(host, token, send)

    status, me = api.call("GET", "/api/me")
    if status != 200 or not isinstance(me, dict):
        print(f"GET /api/me refused: {status} {base.detail(me)}")
        return 1
    tenant = me.get("tenant") or {}
    print(f"Tenant: {tenant.get('name')} ({tenant.get('id')})")
    print(f"Signed in as {me.get('user', {}).get('email')} ({me.get('role')}).")
    if str(tenant.get("id")) != str(args.tenant):
        print("That is not the tenant named with --tenant. Nothing was created.")
        return 1
    if me.get("role") != "tenant-admin" or me.get("mfa_required"):
        print("A package needs a tenant admin with MFA set up. Nothing was created.")
        return 1
    answer = ask(f"Create a test package in {tenant.get('name')} for '{args.case}'? Type yes: ")
    if answer.strip().lower() != "yes":
        print("Nothing was created.")
        return 0

    files = made_up(args.case, base)
    by_digest = {hashlib.sha256(data).hexdigest(): data for _kind, _media, data in files}
    status, created = api.call(
        "POST",
        "/api/packages",
        {
            "files": [
                {
                    "kind": kind,
                    "media_type": media,
                    "size_bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                for kind, media, data in files
            ]
        },
    )
    if status != 201 or not isinstance(created, dict):
        print(f"Making the package was refused: {status} {base.detail(created)}")
        return 1
    package_id = created["id"]
    print(f"Package {package_id} made; its files are kept {created['file_days']} day(s) at most.")
    for entry in created["files"]:
        # Each file goes to the link registered for its own digest.
        put_status, code = base.put_file(entry["upload"], by_digest[entry["sha256"]], send)
        print(f"  {entry['kind']}: uploaded ({put_status}{' ' + code if code else ''})")
        if put_status not in (200, 204):
            print("The upload was refused. The package is refused after 30 minutes.")
            return 1

    def read() -> dict[str, Any] | None:
        got_status, got = api.call("GET", f"/api/packages/{package_id}")
        if got_status != 200 or not isinstance(got, dict):
            print(f"Reading the package failed: {got_status} {base.detail(got)}")
            return None
        return got

    def wait(until: Callable[[dict[str, Any]], bool], limit: int) -> dict[str, Any] | None:
        waited = 0
        while True:
            current = read()
            if current is None or until(current) or waited >= limit:
                return current
            sleep(POLL_SECONDS)
            waited += POLL_SECONDS

    def removed(package: dict[str, Any]) -> bool:
        return all(f.get("removed_at") for f in package["files"])

    print("Waiting for the malware scans ...")
    current = wait(lambda p: p["status"] != "uploading", VERDICT_LIMIT_SECONDS)
    if current is None:
        return 1
    show(current)

    if args.case == "eicar":
        current = wait(removed, REMOVAL_LIMIT_SECONDS) or current
        expected = (
            (current["status"], current.get("reason")) == ("refused", "threat_found")
            and any(f["status"] == "infected" for f in current["files"])
            and removed(current)
        )
        show(current)
        print(
            "As expected: refused for a threat, and every file removed."
            if expected
            else "NOT as expected: see above."
        )
        return 0 if expected else 1

    if current["status"] != "ready":
        print("NOT as expected: a package of clean files should be ready.")
        return 1
    print("As expected: every file scanned clean, and the package is ready.")
    if ask("Withdraw the package now? Type yes: ").strip().lower() != "yes":
        print("Left as it is: its files are removed when the tenant's period is over.")
        return 0
    status, withdrawn = api.call("POST", f"/api/packages/{package_id}/withdraw")
    print(f"Withdraw: {status} {base.detail(withdrawn)}".rstrip())
    if status != 200:
        return 1
    print("Waiting for the sweeper to remove its files (it runs every five minutes) ...")
    current = wait(removed, REMOVAL_LIMIT_SECONDS)
    if current is None:
        return 1
    show(current)
    if not removed(current):
        print("NOT as expected: the files were not recorded as removed within ten minutes.")
        return 1
    print("As expected: every file is recorded as removed.")
    if not args.wait_for_proof:
        print("The proof (the prefix seen empty) is recorded once the upload links have ended.")
        return 0
    print("Waiting for the proof ...")
    current = wait(lambda p: bool(p.get("emptied_at")), PROOF_LIMIT_SECONDS)
    if current is None:
        return 1
    show(current)
    proved = bool(current.get("emptied_at"))
    print("As expected: the prefix was seen empty." if proved else "NOT as expected: no proof.")
    return 0 if proved else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
