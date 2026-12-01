"""The dependency audit, with dated exceptions (owner, 2026-12-01).

    uv run scripts/audit_dependencies.py

It audits the locked Python dependencies with `pip-audit`, as CI's "Dependency audit" step
always has, and then judges what the audit reports against `audit-exceptions.toml`:

- An advisory the audit reports is a failure, unless an exception covers it: the same
  advisory (by its ID or one of its other names), the same package and the same version.
- **An exception past its expiry is a failure**, whether or not the advisory is still
  reported. The day of the expiry is the last day it holds.
- **An exception that names an advisory the audit no longer reports is a failure**: the
  package was upgraded or the advisory withdrawn, and the entry is to be removed.
- An exception with no reason, no expiry, or anything it should not have is a failure.

The rule the exceptions follow (CLAUDE.md): an advisory that untrusted input can reach is
fixed at once, whatever the age of the fix; one that cannot be reached gets a dated
exception until the fix is two weeks old.

It needs the network (pip-audit asks the advisory database). It changes nothing.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess  # nosec B404
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXCEPTIONS = ROOT / "audit-exceptions.toml"
KEYS = {"id", "package", "version", "expires", "reason"}
# A reason is a sentence about reachability, not a word.
MIN_REASON_CHARS = 40


@dataclass(frozen=True)
class Finding:
    """One advisory the audit reports against one locked package."""

    package: str
    version: str
    id: str
    aliases: tuple[str, ...] = ()
    fix_versions: tuple[str, ...] = ()

    @property
    def names(self) -> set[str]:
        return {self.id.casefold(), *(alias.casefold() for alias in self.aliases)}


@dataclass(frozen=True)
class Exception_:
    id: str
    package: str
    version: str
    expires: dt.date
    reason: str

    def covers(self, finding: Finding) -> bool:
        return (
            self.id.casefold() in finding.names
            and normal(self.package) == normal(finding.package)
            and self.version == finding.version
        )


def normal(package: str) -> str:
    """A package's name as PyPI compares names."""
    return package.casefold().replace("_", "-").replace(".", "-")


def exceptions_of(text: str) -> tuple[list[Exception_], list[str]]:
    """The file's exceptions, and what is wrong with the file itself."""
    problems: list[str] = []
    found: list[Exception_] = []
    try:
        entries = tomllib.loads(text).get("exception", [])
    except tomllib.TOMLDecodeError as exc:
        return [], [f"audit-exceptions.toml cannot be read: {exc}"]
    if not isinstance(entries, list):
        return [], ["audit-exceptions.toml: `exception` is not a list of entries"]
    for number, entry in enumerate(entries, start=1):
        where = f"exception {number}"
        if not isinstance(entry, dict) or set(entry) != KEYS:
            problems.append(f"{where}: it must have exactly {', '.join(sorted(KEYS))}")
            continue
        texts = {key: entry[key] for key in KEYS - {"expires"}}
        if not all(isinstance(value, str) and value.strip() for value in texts.values()):
            problems.append(f"{where}: its id, package, version and reason must be text")
            continue
        # A date and not a time: `datetime` is a kind of `date`, so its type is asked exactly.
        if type(entry["expires"]) is not dt.date:
            problems.append(f"{where} ({entry['id']}): its expiry must be a date, as 2026-12-10")
            continue
        if len(" ".join(entry["reason"].split())) < MIN_REASON_CHARS:
            problems.append(f"{where} ({entry['id']}): its reason must say why it is not reachable")
            continue
        found.append(
            Exception_(
                id=entry["id"].strip(),
                package=entry["package"].strip(),
                version=entry["version"].strip(),
                expires=entry["expires"],
                reason=" ".join(entry["reason"].split()),
            )
        )
    seen: set[tuple[str, str, str]] = set()
    for exception in found:
        key = (exception.id.casefold(), normal(exception.package), exception.version)
        if key in seen:
            problems.append(f"{exception.id}: it is listed twice for {exception.package}")
        seen.add(key)
    return found, problems


def findings_of(report: Mapping[str, Any]) -> list[Finding]:
    """pip-audit's JSON report as findings."""
    found: list[Finding] = []
    for dependency in report["dependencies"]:
        for vuln in dependency.get("vulns", []):
            found.append(
                Finding(
                    package=dependency["name"],
                    version=dependency["version"],
                    id=vuln["id"],
                    aliases=tuple(vuln.get("aliases", [])),
                    fix_versions=tuple(vuln.get("fix_versions", [])),
                )
            )
    return found


def judge(
    findings: Sequence[Finding], exceptions: Sequence[Exception_], today: dt.date
) -> tuple[list[str], list[str]]:
    """(what fails the audit, what is excused). Nothing fails only if every reported
    advisory is covered by an exception that has not expired, and every exception still
    covers something."""
    problems: list[str] = []
    excused: list[str] = []
    for exception in exceptions:
        if today > exception.expires:
            problems.append(
                f"{exception.id} ({exception.package} {exception.version}): its exception "
                f"expired on {exception.expires.isoformat()}. Fix the advisory, and remove "
                "the exception."
            )
        if not any(exception.covers(finding) for finding in findings):
            problems.append(
                f"{exception.id} ({exception.package} {exception.version}): the audit no "
                "longer reports it. Remove the exception."
            )
    for finding in findings:
        covering = [e for e in exceptions if e.covers(finding)]
        fixes = ", ".join(finding.fix_versions) or "none yet"
        if not covering:
            problems.append(
                f"{finding.id} in {finding.package} {finding.version} (fixed in: {fixes}): "
                "no exception covers it."
            )
        elif all(today <= e.expires for e in covering):
            until = min(e.expires for e in covering).isoformat()
            excused.append(
                f"{finding.id} in {finding.package} {finding.version} (fixed in: {fixes}): "
                f"excepted until {until}."
            )
    return problems, excused


def audit() -> Mapping[str, Any]:
    """Run pip-audit on the locked dependencies, as CI always has, and return its report."""
    with tempfile.TemporaryDirectory() as folder:
        requirements = Path(folder) / "requirements.txt"
        # Fixed commands with fixed arguments: no input reaches either.
        subprocess.run(  # noqa: S603  # nosec B603 B607
            [  # noqa: S607
                "uv",
                "export",
                "--locked",
                "--no-emit-workspace",
                "--format",
                "requirements-txt",
                "-o",
                str(requirements),
            ],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        result = subprocess.run(  # noqa: S603  # nosec B603
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--strict",
                "--disable-pip",
                "--require-hashes",
                "--format",
                "json",
                "--progress-spinner",
                "off",
                "-r",
                str(requirements),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    # 0: nothing found. 1: advisories found, and the report says which. Anything else, or a
    # report that cannot be read, is the audit itself failing: never a pass.
    if result.returncode not in (0, 1):
        sys.stderr.write(result.stderr)
        raise SystemExit(f"pip-audit did not finish (exit {result.returncode})")
    try:
        report = json.loads(result.stdout)
        report["dependencies"][0]["name"]
    except ValueError, LookupError, TypeError:
        sys.stderr.write(result.stderr)
        raise SystemExit("pip-audit's report could not be read") from None
    return report  # type: ignore[no-any-return]


def main() -> int:
    exceptions, problems = exceptions_of(EXCEPTIONS.read_text(encoding="utf-8"))
    report = audit()
    findings = findings_of(report)
    failed, excused = judge(findings, exceptions, dt.datetime.now(dt.UTC).date())
    problems += failed
    print(f"Audited {len(report['dependencies'])} locked packages.")
    for line in excused:
        print(f"EXCEPTED  {line}")
    for line in problems:
        print(f"FAIL      {line}")
    if problems:
        return 1
    print("ok: no advisory without an exception, and no exception that is stale or expired.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
