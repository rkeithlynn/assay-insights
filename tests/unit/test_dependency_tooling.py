"""Development dependencies are audited, and npm holds the two-week age rule (owner,
2026-12-19).

- **The audit rule for development dependencies:** a critical finding fails; a high finding
  is listed. For the portal that is `npm audit --audit-level=critical` over every dependency
  (it prints every finding and fails on a critical one); the workflows' steps are held in
  `test_advisories.py`. What ships in the portal is audited apart and fails on anything.
- **Python had no such gap:** the export the audit reads holds the `dev` group, and an
  advisory against any locked package fails unless a dated exception covers it.
- **The age rule in tooling:** `portal/.npmrc` sets `min-release-age`. uv's `exclude-newer`
  was not set on 2026-12-19 (it would have refused the lock as it stood that day). **It is
  set since 2026-12-27**, with the first head that changed the lock (owner): 14 days, in the
  workspace's root, and the lock records the same span.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "scripts" / "audit_dependencies.py"
NPMRC = ROOT / "portal" / ".npmrc"
# The owner's rule: a release is taken once it is two weeks old.
AGE_DAYS = 14


def dev_group() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names = [
        re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0] for line in project["dependency-groups"]["dev"]
    ]
    assert len(names) >= 5
    return names


def test_the_python_audit_leaves_no_group_out() -> None:
    """The audit's export is uv's default for the project: every dependency and the `dev`
    group. Nothing in the script narrows it."""
    source = AUDIT.read_text(encoding="utf-8")
    command = source[source.index('"uv",') : source.index("str(requirements),")]
    assert '"export",' in command and '"--locked",' in command
    for narrowing in (
        "--no-dev",
        "--no-group",
        "--only-group",
        "--no-default-groups",
        "--only-dev",
    ):
        assert narrowing not in source, narrowing
    for extra in ("--no-extra", "--package"):
        assert extra not in command, extra


def test_the_export_the_audit_reads_holds_every_development_dependency() -> None:
    """Run as the audit runs it, from the lock alone: each package of the `dev` group is in
    what pip-audit is given, beside what the images ship."""
    uv = shutil.which("uv")
    if uv is None:  # pragma: no cover - every machine that runs the suite has uv
        pytest.skip("uv is not on the path")
    exported = subprocess.run(
        [uv, "export", "--locked", "--no-emit-workspace", "--format", "requirements-txt"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    pinned = {
        match.group(1).lower().replace("_", "-")
        for match in re.finditer(r"^([A-Za-z0-9_.-]+)==", exported, flags=re.MULTILINE)
    }
    for name in dev_group():
        assert name.lower() in pinned, name
    # And what ships: a dependency of an image, not of the dev group.
    assert {"fastapi", "psycopg", "boto3"} <= pinned


def test_npm_resolves_no_release_younger_than_two_weeks() -> None:
    settings = [
        line.strip()
        for line in NPMRC.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith(("#", ";"))
    ]
    # The one setting of the file: no registry, no token, nothing that weakens an install.
    assert settings == [f"min-release-age={AGE_DAYS}"]


def test_uv_resolves_no_release_younger_than_two_weeks() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    settings = project["tool"]["uv"]
    assert settings["exclude-newer"] == f"{AGE_DAYS} days"
    # No package is let past the rule by name.
    assert "exclude-newer-package" not in settings
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert lock["options"]["exclude-newer-span"] == f"P{AGE_DAYS}D"
    # The rule is the workspace's: no member sets one of its own, and nothing that installs
    # or locks passes another on a command line.
    members = sorted(ROOT.glob("*/pyproject.toml"))
    assert len(members) >= 6
    for place in [
        *members,
        *(ROOT / ".github" / "workflows").glob("*.yml"),
        *ROOT.glob("*/*Dockerfile"),
        *ROOT.glob("tests/isolation/Dockerfile"),
        *(ROOT / "scripts").glob("*.py"),
    ]:
        assert "exclude-newer" not in place.read_text(encoding="utf-8"), place


def test_no_install_in_the_project_switches_the_age_rule_off() -> None:
    """The override is for one command typed by hand, with the owner's word. No workflow,
    Dockerfile or script carries it."""
    places = [
        *(ROOT / ".github" / "workflows").glob("*.yml"),
        ROOT / "portal" / "Dockerfile",
        ROOT / "portal" / "package.json",
        *(ROOT / "scripts").glob("*.py"),
    ]
    for place in places:
        text = place.read_text(encoding="utf-8")
        assert "min-release-age" not in text, place.name


def test_ci_installs_the_portal_from_its_lock_and_never_resolves() -> None:
    """`npm ci` installs exactly the lock, so the age rule cannot change what CI builds."""
    for name in ("ci.yml", "advisories.yml"):
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        installs = re.findall(r"run: (npm (?:ci|install|i|update)\b[^\n]*)", text)
        assert installs and all(run.startswith("npm ci --ignore-scripts") for run in installs), name
