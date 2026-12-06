"""The dependency audit's dated exceptions (owner, 2026-12-01;
`scripts/audit_dependencies.py`, `audit-exceptions.toml`).

The rule: an advisory that untrusted input can reach is fixed at once, whatever the age of
the fix; one that cannot be reached gets a dated exception until the fix is two weeks old.
So that an exception cannot outlive its reason, the audit fails when one is past its expiry,
and when one names an advisory the audit no longer reports.

No test here asks the advisory database anything: the judging is a function of what the
audit reported, the exceptions, and the day.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit_dependencies.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
EXPIRES = dt.date(2026, 12, 10)


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_dependencies", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_dependencies"] = module
    spec.loader.exec_module(module)
    return module


def finding(audit: ModuleType, **changes: object) -> object:
    base = {
        "package": "semver",
        "version": "3.1.2",
        "id": "CVE-2026-140095",
        "aliases": ("GHSA-3qgw-g8j9-rcg4",),
        "fix_versions": ("3.1.3",),
    }
    return audit.Finding(**(base | changes))


def exception(audit: ModuleType, **changes: object) -> object:
    base = {
        "id": "CVE-2026-140095",
        "package": "semver",
        "version": "3.1.2",
        "expires": EXPIRES,
        "reason": "Not reachable by untrusted input: every string parsed is a pinned value.",
    }
    return audit.Exception_(**(base | changes))


# --- Judging what the audit reports -------------------------------------------------------------


def test_an_advisory_with_an_exception_that_has_not_expired_is_excused(audit: ModuleType) -> None:
    problems, excused = audit.judge([finding(audit)], [exception(audit)], dt.date(2026, 12, 1))
    assert problems == []
    assert excused == [
        "CVE-2026-140095 in semver 3.1.2 (fixed in: 3.1.3): excepted until 2026-12-10."
    ]


def test_an_advisory_with_no_exception_fails(audit: ModuleType) -> None:
    problems, excused = audit.judge([finding(audit)], [], dt.date(2026, 12, 1))
    assert excused == []
    assert problems == [
        "CVE-2026-140095 in semver 3.1.2 (fixed in: 3.1.3): no exception covers it."
    ]


def test_nothing_reported_and_no_exception_passes(audit: ModuleType) -> None:
    assert audit.judge([], [], dt.date(2026, 12, 1)) == ([], [])


def test_the_day_of_the_expiry_is_the_last_day_an_exception_holds(audit: ModuleType) -> None:
    held, _ = audit.judge([finding(audit)], [exception(audit)], EXPIRES)
    assert held == []
    late, excused = audit.judge(
        [finding(audit)], [exception(audit)], EXPIRES + dt.timedelta(days=1)
    )
    assert excused == []
    assert late == [
        "CVE-2026-140095 (semver 3.1.2): its exception expired on 2026-12-10. Fix the "
        "advisory, and remove the exception."
    ]


def test_an_exception_for_an_advisory_the_audit_no_longer_reports_fails(
    audit: ModuleType,
) -> None:
    """The package was upgraded, or the advisory withdrawn: the entry is to be removed."""
    problems, excused = audit.judge([], [exception(audit)], dt.date(2026, 12, 1))
    assert excused == []
    assert problems == [
        "CVE-2026-140095 (semver 3.1.2): the audit no longer reports it. Remove the exception."
    ]


def test_an_expired_exception_fails_even_when_nothing_is_reported(audit: ModuleType) -> None:
    problems, _ = audit.judge([], [exception(audit)], dt.date(2027, 1, 1))
    assert len(problems) == 2
    assert "expired on 2026-12-10" in problems[0] and "no longer reports it" in problems[1]


@pytest.mark.parametrize(
    "changes",
    [
        {"version": "3.1.1"},  # another version of the package
        {"package": "semver2"},  # another package
        {"id": "CVE-2026-999999"},  # another advisory
    ],
)
def test_an_exception_covers_one_advisory_in_one_version_of_one_package(
    audit: ModuleType, changes: dict[str, object]
) -> None:
    other = exception(audit, **changes)
    problems, excused = audit.judge([finding(audit)], [other], dt.date(2026, 12, 1))
    assert excused == []
    # The advisory is not covered, and the exception covers nothing: both are said.
    assert len(problems) == 2
    assert any("no exception covers it" in line for line in problems)
    assert any("no longer reports it" in line for line in problems)


def test_an_exception_matches_an_advisory_by_any_of_its_names(audit: ModuleType) -> None:
    by_alias = exception(audit, id="ghsa-3qgw-g8j9-rcg4")
    assert audit.judge([finding(audit)], [by_alias], dt.date(2026, 12, 1))[0] == []
    # A package's name is compared as PyPI compares names.
    renamed = finding(audit, package="Sem_Ver")
    assert audit.judge([renamed], [exception(audit, package="sem-ver")], EXPIRES)[0] == []


def test_a_second_advisory_in_the_same_package_is_not_covered(audit: ModuleType) -> None:
    second = finding(audit, id="CVE-2026-150000", aliases=())
    problems, excused = audit.judge(
        [finding(audit), second], [exception(audit)], dt.date(2026, 12, 1)
    )
    assert len(excused) == 1
    assert problems == [
        "CVE-2026-150000 in semver 3.1.2 (fixed in: 3.1.3): no exception covers it."
    ]


def test_the_audits_report_is_read_as_findings(audit: ModuleType) -> None:
    report = {
        "dependencies": [
            {"name": "alpha", "version": "1.0", "vulns": []},
            {
                "name": "semver",
                "version": "3.1.2",
                "vulns": [
                    {
                        "id": "CVE-2026-140095",
                        "fix_versions": ["3.1.3"],
                        "aliases": ["GHSA-3qgw-g8j9-rcg4"],
                        "description": "not kept",
                    }
                ],
            },
            {"name": "skipped", "skip_reason": "not on the index"},
        ],
        "fixes": [],
    }
    assert audit.findings_of(report) == [finding(audit)]


# --- The file ------------------------------------------------------------------------------------

GOOD = """
[[exception]]
id = "CVE-2026-140095"
package = "semver"
version = "3.1.2"
expires = 2026-12-10
reason = "Not reachable by untrusted input: every string parsed is a pinned value."
"""


def test_a_well_formed_file_is_read(audit: ModuleType) -> None:
    found, problems = audit.exceptions_of(GOOD)
    assert problems == []
    assert found == [exception(audit)]
    assert audit.exceptions_of("") == ([], [])


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (("expires = 2026-12-10\n", ""), "must have exactly"),  # no expiry
        (('reason = "Not reachable', 'reason = ""\nwas = "Not reachable'), "must have exactly"),
        (("expires = 2026-12-10", 'expires = "2026-12-10"'), "must be a date"),
        (("expires = 2026-12-10", "expires = 2026-12-10T00:00:00Z"), "must be a date"),
        (
            ("Not reachable by untrusted input: every string parsed is a pinned value.", "ok"),
            "say why",
        ),
        (('version = "3.1.2"', 'version = ""'), "must be text"),
        (("[[exception]]", "[[exception]]\nnote = 1"), "must have exactly"),
    ],
)
def test_an_exception_without_what_it_must_have_is_a_failure(
    audit: ModuleType, change: tuple[str, str], said: str
) -> None:
    found, problems = audit.exceptions_of(GOOD.replace(*change))
    assert found == []
    assert len(problems) == 1 and said in problems[0]


def test_the_same_exception_twice_and_a_file_that_is_not_toml_are_failures(
    audit: ModuleType,
) -> None:
    _, twice = audit.exceptions_of(GOOD + GOOD)
    assert twice == ["CVE-2026-140095: it is listed twice for semver"]
    found, broken = audit.exceptions_of("[[exception")
    assert found == [] and len(broken) == 1 and "cannot be read" in broken[0]


def test_the_exceptions_in_the_repository_are_well_formed_and_match_the_lock(
    audit: ModuleType,
) -> None:
    """Every entry names a package at the version the lock holds: an entry for a version the
    lock no longer has would be reported by the audit step as stale."""
    found, problems = audit.exceptions_of(audit.EXCEPTIONS.read_text(encoding="utf-8"))
    assert problems == []
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {audit.normal(p["name"]): p["version"] for p in lock["package"]}
    for entry in found:
        assert locked.get(audit.normal(entry.package)) == entry.version, entry.id
        # It names an advisory by an ID the audit can report.
        assert re.fullmatch(r"(CVE|GHSA|PYSEC)-[0-9A-Za-z-]+", entry.id), entry.id


# --- CI ------------------------------------------------------------------------------------------


def test_ci_runs_the_audit_through_the_script_and_ignores_no_advisory_itself() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    step = workflow.split("- name: Dependency audit", 1)[1].split("- name:", 1)[0]
    assert "uv run scripts/audit_dependencies.py" in step
    # No advisory is silenced where no expiry and no reason can be held to it.
    assert "--ignore-vuln" not in workflow
    script = SCRIPT.read_text(encoding="utf-8")
    assert "--ignore-vuln" not in script
    # The audit itself is as strict as it was.
    for flag in ('"--strict"', '"--disable-pip"', '"--require-hashes"', '"--locked"'):
        assert flag in script


def test_the_security_scan_runs_whether_or_not_the_audit_passed() -> None:
    """Owner, 2026-12-01: a new advisory failed the audit, and Bandit, the step after it,
    did not run at all. It runs unless the job itself is cancelled."""
    workflow = WORKFLOW.read_text(encoding="utf-8")
    step = workflow.split("- name: Bandit", 1)[1].split("\n\n", 1)[0]
    assert "if: ${{ !cancelled() }}" in step
    assert "uv run bandit" in step
    # And it comes after the audit, in the same job.
    assert workflow.index("- name: Dependency audit") < workflow.index("- name: Bandit")
