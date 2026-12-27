"""What the signature check brought into the lock, and the owner's conditions on it
(2026-11-29, 2026-12-02 and 2026-12-03).

- `pyHanko` at 0.38.2 or later: 0.38.1 has an advisory about exactly what the check does.
- Only the worker task's image has it: it is in the `worker` extra, which the Lambda image
  does not install.
- `lxml`, which comes in with it, was held below 6.2 while 6.2.1 was younger than two weeks.
  The cap was lifted on 2026-12-13 (owner): the lock holds exactly 6.2.1, and no manifest
  bounds it.
- A hold is a bound in the extra, never a `[tool.uv]` constraint: every image installs
  with `uv pip install --require-hashes`, which reads such a constraint from the workspace's
  `pyproject.toml` and refuses to install (found when the worker's image was first built with
  one, 2026-12-03).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]
# The fifteen packages the lock gained with pyHanko, and nothing else changed version.
BROUGHT_IN = {
    "aiohappyeyeballs",
    "aiohttp",
    "aiosignal",
    "asn1crypto",
    "attrs",
    "frozenlist",
    "lxml",
    "multidict",
    "oscrypto",
    "propcache",
    "pyhanko",
    "pyhanko-certvalidator",
    "tzlocal",
    "uritools",
    "yarl",
}


def locked() -> dict[str, dict[str, Any]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {package["name"]: package for package in lock["package"]}


def test_pyhanko_is_locked_at_a_version_without_the_coverage_advisory() -> None:
    packages = locked()
    assert Version(str(packages["pyhanko"]["version"])) >= Version("0.38.2")
    assert Version(str(packages["pyhanko-certvalidator"]["version"])) >= Version("0.33.0")
    manifest = (ROOT / "workers" / "pyproject.toml").read_text(encoding="utf-8")
    assert '"pyhanko>=0.38.2,<0.39"' in manifest


def test_everything_it_brought_in_is_locked_and_reaches_only_the_worker_extra() -> None:
    packages = locked()
    assert set(packages) >= BROUGHT_IN
    workers = tomllib.loads((ROOT / "workers" / "pyproject.toml").read_text(encoding="utf-8"))
    base = " ".join(workers["project"]["dependencies"])
    extra = workers["project"]["optional-dependencies"]["worker"]
    # With the barcode reader (owner, 2026-12-27), which brought nothing else in.
    assert sorted(extra) == sorted(
        ["pypdfium2>=5.15.2,<5.16", "pyhanko>=0.38.2,<0.39", "zxing-cpp>=3.2,<3.3"]
    )
    for name in BROUGHT_IN | {"pypdfium2"}:
        assert name not in base, name
    # No other workspace member asks for any of them, so no other image installs them
    # (`tests/unit/image_packages.json` holds each image's packages exactly).
    for manifest in ROOT.glob("*/pyproject.toml"):
        if manifest.parent.name == "workers":
            continue
        text = manifest.read_text(encoding="utf-8").lower()
        for name in BROUGHT_IN:
            assert f'"{name}' not in text, (manifest, name)
    assert '"pyhanko' not in (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()


def test_lxml_is_locked_at_exactly_6_2_1_and_no_manifest_bounds_it() -> None:
    assert Version(str(locked()["lxml"]["version"])) == Version("6.2.1")
    manifest = (ROOT / "workers" / "pyproject.toml").read_text(encoding="utf-8")
    # The cap is gone from the extra, and no workspace manifest states a bound on lxml.
    for path in [ROOT / "pyproject.toml", *ROOT.glob("*/pyproject.toml")]:
        assert '"lxml' not in path.read_text(encoding="utf-8").lower(), path
    # The day the cap was lifted is written where the bound was.
    assert "2026-12-13" in manifest


def test_no_workspace_manifest_has_a_uv_constraint_the_image_builds_would_refuse() -> None:
    for manifest in [ROOT / "pyproject.toml", *ROOT.glob("*/pyproject.toml")]:
        settings = tomllib.loads(manifest.read_text(encoding="utf-8")).get("tool", {}).get("uv", {})
        for key in ("constraint-dependencies", "override-dependencies"):
            assert key not in settings, (manifest, key)
    # What makes such a constraint fatal: the images install by hash.
    dockerfile = (ROOT / "workers" / "worker.Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes" in dockerfile and "--only-binary :all:" in dockerfile


def test_every_native_package_it_brought_in_has_a_python_3_14_linux_x86_64_wheel() -> None:
    """The images are built for linux/amd64 on Python 3.14 from wheels only."""
    for name, package in locked().items():
        if name not in BROUGHT_IN:
            continue
        wheels = [str(wheel["url"]).rsplit("/", 1)[1] for wheel in package.get("wheels", [])]
        assert wheels, name
        usable = [
            wheel
            for wheel in wheels
            if wheel.endswith("-none-any.whl")
            or (
                ("cp314-cp314-" in wheel or "-abi3-" in wheel)
                and "x86_64" in wheel
                and "manylinux" in wheel
            )
        ]
        assert usable, (name, wheels)
