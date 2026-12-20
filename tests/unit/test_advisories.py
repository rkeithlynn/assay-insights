"""The scheduled advisories (owner, 2026-12-06: the four approved): a daily run of the two
dependency audits, every portal dependency as a report, the pinned scanner on the base and
built images, and nothing that can block a push or reach a credential.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "advisories.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def scan() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "scan_images", ROOT / "scripts" / "scan_images.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_images"] = module
    spec.loader.exec_module(module)
    return module


def workflow() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_it_runs_on_a_schedule_and_by_hand_and_never_on_a_push() -> None:
    triggers = workflow()[True]  # YAML reads the key `on` as true
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert triggers["schedule"] == [{"cron": "17 6 * * *"}]


def test_it_holds_no_credential_and_reads_only() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert workflow()["permissions"] == {"contents": "read"}
    for word in ("secrets.", "docker login", "aws-actions", "AWS_", "id-token", "registry-url"):
        assert word not in text
    # The one token is the job's own, for the audit's advisory lists, as in CI.
    assert text.count("${{ github.token }}") == 1


def test_every_action_is_pinned_to_a_full_commit() -> None:
    uses = re.findall(r"uses:\s*(\S+)", WORKFLOW.read_text(encoding="utf-8"))
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action


def test_the_audits_are_ci_s_own_and_a_critical_finding_in_any_portal_dependency_fails() -> None:
    """Development dependencies too (owner, 2026-12-19): a critical finding fails; a high
    one is listed. Until then every portal dependency was a report that never failed."""
    steps = {s.get("name"): s for s in workflow()["jobs"]["dependencies"]["steps"]}
    assert (
        steps["Dependency audit (Python, locked)"]["run"] == "uv run scripts/audit_dependencies.py"
    )
    assert steps["Dependency audit (what ships in the portal)"]["run"] == (
        "npm audit --omit=dev --audit-level=low"
    )
    every = steps["Dependency audit (every portal dependency; a critical finding fails)"]
    # `--audit-level` sets what fails the step; npm prints every finding whatever it is.
    assert every["run"] == "npm audit --audit-level=critical"
    assert "|| true" not in every["run"] and "--omit" not in every["run"]
    # It runs whether or not the audit of what ships passed, so both are always reported.
    assert every["if"] == "${{ !cancelled() }}"


def test_ci_fails_on_a_critical_finding_in_any_portal_dependency() -> None:
    portal = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]["portal"]["steps"]
    [step] = [
        s
        for s in portal
        if s.get("name") == "Dependency audit (every dependency; a critical finding fails)"
    ]
    assert step["run"] == "npm audit --audit-level=critical"
    assert step["if"] == "${{ !cancelled() }}"
    # The audit of what ships still fails the build, as before.
    [ships] = [s for s in portal if s.get("name") == "Dependency audit (what ships in the portal)"]
    assert "|| true" not in ships["run"]


def test_the_scanner_is_pinned_by_digest(scan: ModuleType) -> None:
    assert re.fullmatch(r"ghcr\.io/anchore/grype@sha256:[0-9a-f]{64}", scan.SCANNER)
    assert workflow()["jobs"]["images"]["steps"][-1]["run"] == "uv run scripts/scan_images.py"


def finding(
    severity: str, state: str = "fixed", versions: tuple[str, ...] = ("1.2.4",)
) -> dict[str, Any]:
    return {
        "vulnerability": {
            "id": f"CVE-0000-{severity}",
            "severity": severity,
            "fix": {"state": state, "versions": list(versions)},
        },
        "artifact": {"name": "libexample", "version": "1.2.3"},
    }


@pytest.mark.parametrize(
    ("match", "fails"),
    [
        (finding("Critical"), True),
        (finding("High"), True),
        (finding("High", "not-fixed", ()), False),
        (finding("High", "wont-fix", ()), False),
        (finding("Medium"), False),
        (finding("Low"), False),
        (finding("Negligible"), False),
    ],
)
def test_a_high_finding_fails_only_with_a_fix_and_nothing_below_high_fails(
    scan: ModuleType, match: dict[str, Any], fails: bool
) -> None:
    counts, failing = scan.summary({"matches": [match]})
    assert sum(counts.values()) == 1
    assert bool(failing) is fails


@pytest.mark.parametrize("state", ["not-fixed", "wont-fix", "unknown"])
def test_a_critical_finding_fails_even_when_it_has_no_fix(scan: ModuleType, state: str) -> None:
    """Owner, 2026-12-13: a new critical finding is never only listed. A high finding with
    no fix still is (the test above)."""
    counts, failing = scan.summary({"matches": [finding("Critical", state, ())]})
    assert counts == {"Critical": 1}
    assert failing == ["CVE-0000-Critical Critical: libexample 1.2.3 (no fix)"]
    _, high = scan.summary({"matches": [finding("High", state, ())]})
    assert high == []


def test_the_summary_counts_by_severity_and_names_each_failing_finding(scan: ModuleType) -> None:
    counts, failing = scan.summary(
        {"matches": [finding("High"), finding("High"), finding("Low"), {"vulnerability": {}}]}
    )
    assert counts == {"High": 2, "Low": 1, "Unknown": 1}
    assert failing == ["CVE-0000-High High: libexample 1.2.3 (fixed in 1.2.4)"]


def test_an_image_is_scanned_from_a_file_mounted_read_only_and_never_through_the_socket(
    scan: ModuleType, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def run(arguments: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(arguments))
        return subprocess.CompletedProcess(arguments, 0, '{"matches": []}', "")

    archive = tmp_path / "image.tar"
    assert scan.scan(archive, run) == {"matches": []}
    [call] = calls
    assert call[call.index("-v") + 1] == f"{tmp_path}:/scan:ro"
    assert scan.SCANNER in call and "docker-archive:/scan/image.tar" in call
    assert not any("docker.sock" in part for part in call)


def test_a_scanner_that_fails_stops_the_run(scan: ModuleType, tmp_path: Path) -> None:
    def run(arguments: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(arguments, 1, "", "no database")

    with pytest.raises(RuntimeError, match="the scanner failed"):
        scan.scan(tmp_path / "image.tar", run)
