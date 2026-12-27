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

- An advisory on it whose range covers the locked version is a failure, unless an entry
  of `audit-exceptions.toml` covers that advisory in that version of that package and has
  not expired (owner, 2026-12-25; until that day no exception covered such an advisory).
- **Such an entry has two things more, and fails the audit without either** (owner,
  2026-12-25): the day it was added (`added`); and the test that pins what the check runs
  of the package (`test`), which must be the one the list's source names (`reach_test` in
  `audit-sources.toml`). A list whose source names no such test can have no exception.
- **Such an entry ends no later than 30 days after the advisory was published, as the list
  itself gives that day** (`published_at`; owner, 2026-12-26). Until then the 30 days were
  counted from the entry's own `added`, so an entry given a later `added` could be renewed
  for ever. An advisory for which the list gives no such day can have no exception.
- **A list that cannot be read is a failure**, and so is an entry that cannot be judged.
  No exception covers either.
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
# What an entry for an advisory on a project's own list must also have (owner, 2026-12-25):
# the day it was added, and the test that pins what the check runs of the package.
LIST_KEYS = {"added", "test"}
# Such an entry ends no later than this many days after the advisory was published, as the
# list gives that day (owner, 2026-12-26: never counted from the entry's own `added`, which
# whoever renews the entry writes).
LIST_ENTRY_MAX_DAYS = 30
# A reason is a sentence about reachability, not a word.
MIN_REASON_CHARS = 40
# A test file of this repository, written from its root with forward slashes.
TEST_PATH = re.compile(r"tests/(?:[A-Za-z0-9_]+/)*test_[A-Za-z0-9_]+\.py")


@dataclass(frozen=True)
class Finding:
    """One advisory the audit reports against one locked package."""

    package: str
    version: str
    id: str
    aliases: tuple[str, ...] = ()
    fix_versions: tuple[str, ...] = ()
    # Where it was read, when that is not pip-audit's database: "<repository>'s own advisory
    # list".
    origin: str = ""
    # For an advisory on such a list: the test its source names as pinning what the check
    # runs of the package. An exception for it must name the same test.
    reach_test: str = ""
    # For an advisory on such a list: the day the list says it was published, in UTC. None
    # when the list gives no such day that can be read: no exception can then cover it.
    published: dt.date | None = None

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
    # Only for an advisory on a project's own list, and required there.
    added: dt.date | None = None
    test: str = ""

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
        if not isinstance(entry, dict) or not KEYS <= set(entry) <= KEYS | LIST_KEYS:
            problems.append(
                f"{where}: it must have exactly {', '.join(sorted(KEYS))} (and, only for an "
                f"advisory on a project's own list, {' and '.join(sorted(LIST_KEYS))})"
            )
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
        if "added" in entry and type(entry["added"]) is not dt.date:
            problems.append(
                f"{where} ({entry['id']}): the day it was added must be a date, as 2026-12-25"
            )
            continue
        named = entry.get("test", "")
        if "test" in entry and not (isinstance(named, str) and TEST_PATH.fullmatch(named)):
            problems.append(
                f"{where} ({entry['id']}): its test must be a test file's path, as "
                "tests/unit/test_example.py"
            )
            continue
        found.append(
            Exception_(
                id=entry["id"].strip(),
                package=entry["package"].strip(),
                version=entry["version"].strip(),
                expires=entry["expires"],
                reason=" ".join(entry["reason"].split()),
                added=entry.get("added"),
                test=named,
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
        on = f", on {finding.origin}" if finding.origin else ""
        refused = [line for e in covering for line in list_entry_problems(e, finding, today)]
        if refused:
            # An entry that may not cover it covers nothing: said once, and not excused.
            problems += refused
            continue
        if not covering:
            problems.append(
                f"{finding.id} in {finding.package} {finding.version} (fixed in: {fixes}){on}: "
                "no exception covers it."
            )
        elif all(today <= e.expires for e in covering):
            until = min(e.expires for e in covering).isoformat()
            excused.append(
                f"{finding.id} in {finding.package} {finding.version} (fixed in: {fixes}){on}: "
                f"excepted until {until}."
            )
    return problems, excused


def list_entry_problems(exception: Exception_, finding: Finding, today: dt.date) -> list[str]:
    """What keeps an entry from covering an advisory on a project's own list (owner,
    2026-12-25). Nothing, for a finding of pip-audit's database: the limit is the list's."""
    if not finding.origin:
        return []
    who = f"{exception.id} ({exception.package} {exception.version})"
    if not finding.reach_test:
        return [
            f"{who}: {finding.origin} names no test that pins what the check runs of the "
            "package (`reach_test` in audit-sources.toml), so no exception can cover an "
            "advisory on it."
        ]
    problems: list[str] = []
    if exception.added is None or not exception.test:
        problems.append(
            f"{who}: an exception for an advisory on a project's own list must say the day "
            "it was added (`added`) and name the test that pins what the check runs "
            f"(`test`): {finding.reach_test}."
        )
    if exception.test and exception.test != finding.reach_test:
        problems.append(
            f"{who}: its test must be {finding.reach_test}, which {finding.origin}'s source "
            "names as pinning what the check runs."
        )
    if exception.added is not None and exception.added > today:
        problems.append(
            f"{who}: it says it was added on {exception.added.isoformat()}, a day that "
            "has not come."
        )
    # The 30 days are the advisory's, not the entry's: an entry written again with a later
    # `added` ends no later than the first one could (owner, 2026-12-26).
    if finding.published is None:
        problems.append(
            f"{who}: {finding.origin} gives no day on which {finding.id} was published "
            "(`published_at`), so the days an exception may last cannot be counted and no "
            "exception can cover it."
        )
    else:
        days = (exception.expires - finding.published).days
        if days > LIST_ENTRY_MAX_DAYS:
            problems.append(
                f"{who}: it ends {days} days after the advisory was published "
                f"({finding.published.isoformat()} to {exception.expires.isoformat()}). An "
                f"exception for an advisory on a project's own list ends no later than "
                f"{LIST_ENTRY_MAX_DAYS} days after the advisory is published there."
            )
    return problems


# --- A project's own advisory list (owner, 2026-12-02) -------------------------------------------
#
# Some projects publish their advisories only on their own repository: the database pip-audit
# asks then knows nothing of them. `audit-sources.toml` names such a repository and the locked
# packages its list is about. The list is read on every run, and an advisory on it whose range
# covers the locked version is a finding, judged against the dated exceptions as pip-audit's
# findings are (owner, 2026-12-25). A list that cannot be read, or an entry that cannot be
# judged, fails the audit whatever the exceptions say: never a pass on what was not read.

SOURCES = ROOT / "audit-sources.toml"
SOURCE_KEYS = {"repository", "packages", "reason"}
# Optional: the test that pins what the check runs of the list's packages. Without it no
# exception can cover an advisory on the list.
SOURCE_OPTIONAL_KEYS = {"reach_test"}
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
    reach_test: str = ""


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
        if (
            not isinstance(entry, dict)
            or not SOURCE_KEYS <= set(entry) <= SOURCE_KEYS | SOURCE_OPTIONAL_KEYS
        ):
            problems.append(f"{where}: it must have exactly {', '.join(sorted(SOURCE_KEYS))}")
            continue
        repository, packages, reason = entry["repository"], entry["packages"], entry["reason"]
        reach_test = entry.get("reach_test", "")
        if not isinstance(reach_test, str) or (
            "reach_test" in entry and not TEST_PATH.fullmatch(reach_test)
        ):
            problems.append(
                f"{where}: its reach_test must be a test file's path, as tests/unit/test_example.py"
            )
            continue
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
        found.append(Source(repository, tuple(normal(name) for name in packages), reach_test))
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


def list_findings(
    source: Source, advisories: object, locked: Mapping[str, str]
) -> tuple[list[Finding], list[str], int]:
    """(the advisories that cover a locked version, what fails the audit whatever the
    exceptions say, how many advisories were judged) for one project's own list, against the
    locked versions (normalised name -> version)."""
    where = f"{source.repository}'s own advisory list"
    found: list[Finding] = []
    problems = [
        f"{where}: `{name}` is not a locked package. Correct the source, or remove it."
        for name in source.packages
        if name not in locked
    ]
    if not isinstance(advisories, list):
        return [], [*problems, f"{where} could not be read: it is not a list."], 0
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
            # Kept only if the whole advisory can be judged: never half of one.
            covering: list[Finding] = []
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
                    covering.append(
                        Finding(
                            package=normal(called),
                            version=version,
                            id=name,
                            aliases=_other_names(advisory),
                            fix_versions=(
                                (fixed.strip(),) if isinstance(fixed, str) and fixed.strip() else ()
                            ),
                            origin=where,
                            reach_test=source.reach_test,
                            published=_published(advisory),
                        )
                    )
            found += covering
            judged += 1
        except Unreadable as exc:
            problems.append(f"{where}: {name} could not be judged: {exc}.")
    return found, problems, judged


def _other_names(advisory: Mapping[str, Any]) -> tuple[str, ...]:
    """An advisory's CVE name, if the list gives one: an exception may name either."""
    other = advisory.get("cve_id")
    return (other,) if isinstance(other, str) and other.strip() else ()


def _published(advisory: Mapping[str, Any]) -> dt.date | None:
    """The day the list says an advisory was published, in UTC: GitHub gives `published_at`
    as an instant with its zone ("2026-12-24T23:02:57Z"). None for anything else: a missing
    value, a time with no zone, text that is no time."""
    given = advisory.get("published_at")
    if not isinstance(given, str):
        return None
    try:
        instant = dt.datetime.fromisoformat(given.strip())
    except ValueError:
        return None
    if instant.tzinfo is None:
        return None
    return instant.astimezone(dt.UTC).date()


def judge_list(
    source: Source, advisories: object, locked: Mapping[str, str]
) -> tuple[list[str], int]:
    """(what fails the audit, how many advisories were judged) for one project's own list
    when no exception covers anything on it: the list's own failures, then every advisory
    that covers a locked version. The same two functions the audit itself runs."""
    found, problems, judged = list_findings(source, advisories, locked)
    failed, _excused = judge(found, [], dt.date.min)
    return [*problems, *failed], judged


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
) -> tuple[list[str], list[str], list[Finding]]:
    """(what fails the audit whatever the exceptions say, what was read, the advisories that
    cover a locked version) for every source in `audit-sources.toml`. The last are judged
    with pip-audit's findings, against the dated exceptions."""
    read = read or (lambda repository: advisory_list(repository, token=_token()))
    sources, problems = sources_of(SOURCES.read_text(encoding="utf-8"))
    said: list[str] = []
    found: list[Finding] = []
    for source in sources:
        if source.reach_test and not (ROOT / source.reach_test).is_file():
            problems.append(
                f"{source.repository}'s own advisory list: its reach_test, "
                f"{source.reach_test}, is not a file of this repository."
            )
        try:
            advisories = read(source.repository)
        except Unreadable as exc:
            problems.append(
                f"{source.repository}'s own advisory list could not be read ({exc}). "
                "The audit does not pass on a list it has not read."
            )
            continue
        covering, failed, judged = list_findings(source, advisories, locked)
        problems += failed
        found += covering
        versions = ", ".join(f"{name} {locked[name]}" for name in source.packages if name in locked)
        if not failed and not covering:
            said.append(
                f"{source.repository}'s own advisory list: {judged} read, none covers the "
                f"locked {versions}."
            )
        elif not failed:
            said.append(
                f"{source.repository}'s own advisory list: {judged} read, {len(covering)} "
                f"against the locked {versions}, each judged against the dated exceptions."
            )
    return problems, said, found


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


def _today() -> dt.date:
    """The day an expiry is judged against: today, in UTC."""
    return dt.datetime.now(dt.UTC).date()


def main() -> int:
    exceptions, problems = exceptions_of(EXCEPTIONS.read_text(encoding="utf-8"))
    report = audit()
    findings = findings_of(report)
    locked = {normal(d["name"]): d["version"] for d in report["dependencies"]}
    unread, said, listed = audit_lists(locked)
    problems += unread
    # One judging for both kinds of finding: an exception is stale only if neither pip-audit
    # nor a project's own list reports its advisory any more.
    failed, excused = judge([*findings, *listed], exceptions, _today())
    problems += failed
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
        "ok: no advisory without an exception, in the database or on a project's own list, "
        "and no exception that is stale or expired."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
