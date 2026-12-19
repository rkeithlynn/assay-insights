"""The dependency audit, with dated exceptions (owner, 2026-12-01).

    uv run scripts/audit_dependencies.py

It audits the locked Python dependencies with `pip-audit`, as CI's "Dependency audit" step
always has, and then judges what the audit reports against `audit-exceptions.toml`.
**Development dependencies are among them** (checked 2026-12-19): the export it audits holds
the `dev` group (pytest, ruff, mypy, Bandit, pip-audit itself and what they bring in) beside
everything an image ships, and an advisory against any of them is judged alike:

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

**A project's own advisory list** (owner, 2026-12-02; `audit-sources.toml`). `pyHanko`
publishes its advisories only on its own repository, so pip-audit's database has none of
them. The list is read on every run:

- An advisory on it whose range covers the locked version is a failure. **No exception
  covers it**: the package reads untrusted input, so it is fixed at once or not used.
- **A list that cannot be read is a failure**, and so is an entry that cannot be judged.
- A source that names a package the lock does not hold is a failure.

It needs the network (pip-audit asks the advisory database, and each list is read from its
repository). In CI it sends the job's own token for GitHub with that one request, and no
other credential anywhere. It changes nothing.
"""

from __future__ import annotations

import datetime as dt
import json
import operator
import os
import re
import subprocess  # nosec B404
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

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


# --- A project's own advisory list (owner, 2026-12-02) -------------------------------------------
#
# Some projects publish their advisories only on their own repository: the database pip-audit
# asks then knows nothing of them. `audit-sources.toml` names such a repository and the locked
# packages its list is about. The list is read on every run, and an advisory on it whose range
# covers the locked version fails the audit. **No exception covers such an advisory**, and a
# list that cannot be read, or an entry that cannot be judged, fails the audit too: never a
# pass on what was not read.

SOURCES = ROOT / "audit-sources.toml"
SOURCE_KEYS = {"repository", "packages", "reason"}
# GitHub's API for a repository's published security advisories. A public service's own
# address, as the advisory database's is inside pip-audit; the repository comes from the file.
ADVISORY_LIST = "https://api.github.com/repos/{repository}/security-advisories"
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
PER_PAGE = 100
MAX_PAGES = 10
TRIES = 3
WAIT_SECONDS = (2.0, 5.0)
TIMEOUT_SECONDS = 30.0
# The only credential this script ever sends, and only to that address: the token a CI job
# already has for its own repository. Without one the list is read as anyone may read it.
# (The name of an environment variable, not a credential.)
TOKEN_VARIABLE = "GITHUB_TOKEN"  # noqa: S105  # nosec B105
_PART = re.compile(r"(<=|>=|==|<|>|=)\s*([0-9A-Za-z][0-9A-Za-z.+!_-]*)")
_COMPARE: Mapping[str, Callable[[Version, Version], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "=": operator.eq,
    "==": operator.eq,
}


class Unreadable(Exception):
    """An advisory list, or something on it, could not be read. Never a pass."""


@dataclass(frozen=True)
class Source:
    repository: str
    packages: tuple[str, ...]


def sources_of(text: str) -> tuple[list[Source], list[str]]:
    """The file's sources, and what is wrong with the file itself."""
    try:
        entries = tomllib.loads(text).get("source", [])
    except tomllib.TOMLDecodeError as exc:
        return [], [f"audit-sources.toml cannot be read: {exc}"]
    if not isinstance(entries, list):
        return [], ["audit-sources.toml: `source` is not a list of entries"]
    found: list[Source] = []
    problems: list[str] = []
    for number, entry in enumerate(entries, start=1):
        where = f"source {number}"
        if not isinstance(entry, dict) or set(entry) != SOURCE_KEYS:
            problems.append(f"{where}: it must have exactly {', '.join(sorted(SOURCE_KEYS))}")
            continue
        repository, packages, reason = entry["repository"], entry["packages"], entry["reason"]
        if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository):
            problems.append(f"{where}: its repository must be written as owner/name")
            continue
        if (
            not isinstance(packages, list)
            or not packages
            or not all(isinstance(name, str) and name.strip() for name in packages)
        ):
            problems.append(f"{where} ({repository}): it must name the packages its list covers")
            continue
        if not isinstance(reason, str) or len(" ".join(reason.split())) < MIN_REASON_CHARS:
            problems.append(f"{where} ({repository}): its reason must say why the list is read")
            continue
        found.append(Source(repository, tuple(normal(name) for name in packages)))
    names = [source.repository.casefold() for source in found]
    for name in sorted({name for name in names if names.count(name) > 1}):
        problems.append(f"{name}: it is listed twice")
    return found, problems


def in_range(version: str, written: object) -> bool:
    """Whether a version is inside a range as GitHub writes one ("<= 0.38.1", ">= 1.0, < 1.2").
    A range that cannot be read is `Unreadable`, never "not inside".

    Versions are compared by their plain order, so a release candidate of the fixed version
    is before the fix and inside "< the fix": a version specifier's rules would leave it out.
    """
    if not isinstance(written, str) or not written.strip():
        raise Unreadable("it gives no range of versions")
    try:
        locked = Version(version)
        inside = True
        for part in written.split(","):
            match = _PART.fullmatch(part.strip())
            if match is None:
                raise Unreadable(f"its range of versions cannot be read ({written!r})")
            inside = inside and _COMPARE[match.group(1)](locked, Version(match.group(2)))
    except InvalidVersion:
        raise Unreadable(f"its range of versions cannot be read ({written!r})") from None
    return inside


def judge_list(
    source: Source, advisories: object, locked: Mapping[str, str]
) -> tuple[list[str], int]:
    """(what fails the audit, how many advisories were judged) for one project's own list,
    against the locked versions (normalised name -> version)."""
    where = f"{source.repository}'s own advisory list"
    problems = [
        f"{where}: `{name}` is not a locked package. Correct the source, or remove it."
        for name in source.packages
        if name not in locked
    ]
    if not isinstance(advisories, list):
        return [*problems, f"{where} could not be read: it is not a list."], 0
    judged = 0
    for advisory in advisories:
        name = advisory.get("ghsa_id") if isinstance(advisory, dict) else None
        if not isinstance(name, str) or not name:
            problems.append(f"{where} could not be read: an entry has no ID.")
            continue
        try:
            if advisory.get("withdrawn_at") is not None:
                continue
            state = advisory.get("state")
            if not isinstance(state, str):
                raise Unreadable("it does not say whether it is published")
            if state != "published":
                # A draft, one in triage, one that was closed: not an advisory in effect.
                continue
            affected = advisory.get("vulnerabilities")
            if not isinstance(affected, list) or not affected:
                raise Unreadable("it names no package")
            for entry in affected:
                package = entry.get("package") if isinstance(entry, dict) else None
                if not isinstance(package, dict):
                    raise Unreadable("it names no package")
                ecosystem, called = package.get("ecosystem"), package.get("name")
                if not isinstance(ecosystem, str) or not isinstance(called, str):
                    raise Unreadable("it names no package")
                if ecosystem.casefold() != "pip":
                    continue
                version = locked.get(normal(called))
                if version is None:
                    continue
                if in_range(version, entry.get("vulnerable_version_range")):
                    fixed = entry.get("patched_versions")
                    fixes = fixed if isinstance(fixed, str) and fixed.strip() else "none yet"
                    problems.append(
                        f"{name} in {normal(called)} {version} (fixed in: {fixes}): on {where}. "
                        "No exception covers this list: fix it at once, or do not use the "
                        "package."
                    )
            judged += 1
        except Unreadable as exc:
            problems.append(f"{where}: {name} could not be judged: {exc}.")
    return problems, judged


def _get(url: str, token: str | None) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "dependency-audit",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    # An https address this module built from a checked repository name.
    request = urllib.request.Request(url, headers=headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as reply:  # noqa: S310  # nosec B310
        return json.loads(reply.read().decode("utf-8"))


def advisory_list(
    repository: str,
    *,
    get: Callable[[str, str | None], object] = _get,
    token: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[object]:
    """Every advisory on a repository's own list. `Unreadable` if any page of it cannot be
    read: what the service answered is named by its kind only, and never printed."""
    if not REPOSITORY.fullmatch(repository):
        raise Unreadable("the repository is not written as owner/name")
    found: list[object] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"{ADVISORY_LIST.format(repository=repository)}?per_page={PER_PAGE}&page={page}"
        for attempt in range(TRIES):
            try:
                entries = get(url, token)
                break
            except urllib.error.HTTPError as exc:
                failure = f"HTTP {exc.code}"
            except (OSError, ValueError) as exc:
                failure = type(exc).__name__
            if attempt + 1 == TRIES:
                raise Unreadable(f"{failure}, after {TRIES} tries")
            sleep(WAIT_SECONDS[min(attempt, len(WAIT_SECONDS) - 1)])
        if not isinstance(entries, list):
            raise Unreadable("the answer is not a list")
        found += entries
        if len(entries) < PER_PAGE:
            return found
    raise Unreadable(f"more than {MAX_PAGES * PER_PAGE} entries")


def audit_lists(
    locked: Mapping[str, str],
    *,
    read: Callable[[str], list[object]] | None = None,
) -> tuple[list[str], list[str]]:
    """(what fails the audit, what was read) for every source in `audit-sources.toml`."""
    read = read or (lambda repository: advisory_list(repository, token=_token()))
    sources, problems = sources_of(SOURCES.read_text(encoding="utf-8"))
    said: list[str] = []
    for source in sources:
        try:
            advisories = read(source.repository)
        except Unreadable as exc:
            problems.append(
                f"{source.repository}'s own advisory list could not be read ({exc}). "
                "The audit does not pass on a list it has not read."
            )
            continue
        failed, judged = judge_list(source, advisories, locked)
        problems += failed
        versions = ", ".join(f"{name} {locked[name]}" for name in source.packages if name in locked)
        if not failed:
            said.append(
                f"{source.repository}'s own advisory list: {judged} read, none covers the "
                f"locked {versions}."
            )
    return problems, said


def _token() -> str | None:
    return os.environ.get(TOKEN_VARIABLE) or None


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
    locked = {normal(d["name"]): d["version"] for d in report["dependencies"]}
    unread, said = audit_lists(locked)
    problems += unread
    print(f"Audited {len(report['dependencies'])} locked packages.")
    for line in said:
        print(f"READ      {line}")
    for line in excused:
        print(f"EXCEPTED  {line}")
    for line in problems:
        print(f"FAIL      {line}")
    if problems:
        return 1
    print(
        "ok: no advisory without an exception, no exception that is stale or expired, and "
        "none on a project's own list."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
