"""Scan the pinned base images and the project's built images for known vulnerabilities.

    uv run scripts/scan_images.py [--only-base]

Run by the scheduled advisories workflow (.github/workflows/advisories.yml) once a day, and by
hand when wanted. It never runs on a push, and it blocks nothing (owner, 2026-12-06): a
scheduled run that fails is the report.

- The scanner is Grype, run from its image pinned by digest (`SCANNER`), with its public
  vulnerability database. No credentials and no registry sign-in: every image is public.
- The images: the three pinned base images (`ci_base_images.images()`, read from the
  Dockerfiles) and each image the project builds (`built_images()`: every Dockerfile but the
  portal's, eleven today), built here for linux/amd64 from the working tree, saved to a
  file, scanned from that file and removed.
- What fails the run, in any image, **unless a dated acceptance covers it** (below): a
  vulnerability of severity high **for which a fixed version exists** (owner, 2026-12-06),
  and **a vulnerability of severity critical, with or without a fix** (owner, 2026-12-13).
  Everything else is listed, and does not fail it.
- Nothing here reaches AWS.

**Dated acceptances** (owner, 2026-12-12; `image-scan-acceptances.toml`). An entry accepts
one finding: one ID, in one package, at one installed version, with the fix the scanner named
when it was accepted (`fix`: `none`, or the fixed version), until a date, with a written
reason. Never a severity, and never a package alone.

- A finding that fails the run does not fail it while an entry covers it: the same ID, the
  same package, the same version, and the same answer on whether a fix exists.
- **An entry past its expiry is a failure**, whether or not the finding is still reported,
  and it covers nothing. The day of the expiry is the last day it holds.
- **An entry that covers no high or critical finding of any image is a failure** (a whole
  run only, not `--only-base`): the base was updated or the finding withdrawn, and the entry
  is to be removed.
- **An entry accepted as having no fix stops covering its finding the day the scanner names
  a fix**: that finding then fails the run, as any other with a fix does.
- An entry with no reason, no expiry, or anything it should not have is a failure.
- A high finding with no fix that no entry covers is listed by name under its image ("not
  accepted, no fix"). It does not fail the run: for a high finding the rule of 2026-12-06
  is as it was. A critical finding with no fix fails the run until an entry (`fix`: `none`)
  covers it.

**The Perl module no image may hold** (owner, 2026-12-18). CVE-2026-151128 and
CVE-2026-151129 are accepted because no image holds the Perl module Module::Load. Every
image scanned here is also searched for it (`perl_module`), and an image that holds it fails
the run, whatever the acceptances say. `tests/unit/test_perl_module_absent.py` makes the same
search of every built image in CI's `python` job.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import shutil

# Runs the Docker CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import tomllib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

ROOT = Path(__file__).resolve().parent.parent


def sibling(name: str) -> Any:
    """Another script of this folder, loaded as a module (scripts/ is not a package)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ci_base_images = sibling("ci_base_images")

# Grype v0.122.1 (released 2026-11-18), the multi-platform index on GitHub's registry.
SCANNER = (
    "ghcr.io/anchore/grype@sha256:661583704a253c0448ed63998b5ea2cd9d5a76ee71eedc4aed439b8ce3e93a1c"
)
FAIL_ON = frozenset({"High", "Critical"})
# Of those, the severities that fail a run also when no fixed version exists (owner,
# 2026-12-13): a new critical finding is never only listed.
FAIL_WITHOUT_A_FIX = frozenset({"Critical"})
SEVERITIES = ("Critical", "High", "Medium", "Low", "Negligible", "Unknown")

ACCEPTANCES = ROOT / "image-scan-acceptances.toml"
KEYS = {"id", "package", "version", "fix", "expires", "reason"}
# What an entry's `fix` says of a finding the scanner names no fixed version for.
NO_FIX = "none"
# A reason is a sentence about why the finding is accepted, not a word.
MIN_REASON_CHARS = 40

Run = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def docker(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """The Docker CLI with fixed arguments and no shell."""
    exe = shutil.which("docker")
    if exe is None:
        sys.exit("docker CLI not found on PATH")
    return subprocess.run(  # noqa: S603  # nosec B603
        [exe, *arguments], capture_output=True, text=True, check=False, timeout=3600
    )


def summary(report: dict[str, Any]) -> tuple[Counter[str], list[str]]:
    """Grype's JSON report: the count by severity, and each failing finding as one line
    (its ID, package, installed version and fixed versions). A high finding fails with a
    fix; a critical one fails with or without."""
    counts: Counter[str] = Counter()
    failing: list[str] = []
    for match in report.get("matches", []):
        vulnerability = match.get("vulnerability", {})
        severity = str(vulnerability.get("severity") or "Unknown")
        counts[severity if severity in SEVERITIES else "Unknown"] += 1
        fix = vulnerability.get("fix", {})
        fixed = [str(v) for v in fix.get("versions", [])] if fix.get("state") == "fixed" else []
        if severity in FAIL_ON and (fixed or severity in FAIL_WITHOUT_A_FIX):
            artifact = match.get("artifact", {})
            fix_text = f"fixed in {', '.join(fixed)}" if fixed else "no fix"
            failing.append(
                f"{vulnerability.get('id')} {severity}: {artifact.get('name')} "
                f"{artifact.get('version')} ({fix_text})"
            )
    return counts, sorted(set(failing))


@dataclass(frozen=True)
class Finding:
    """One high or critical vulnerability the scanner reports in one package of an image."""

    id: str
    package: str
    version: str
    severity: str
    fixed: tuple[str, ...] = ()

    @property
    def fails(self) -> bool:
        """A fixed version exists (the rule of 2026-12-06), or it is critical (the rule
        of 2026-12-13: with or without a fix)."""
        return bool(self.fixed) or self.severity in FAIL_WITHOUT_A_FIX

    def line(self) -> str:
        fix = f"fixed in {', '.join(self.fixed)}" if self.fixed else "no fix"
        return f"{self.id} {self.severity}: {self.package} {self.version} ({fix})"


@dataclass(frozen=True)
class Acceptance:
    """One finding accepted until a date: one ID, one package, one version."""

    id: str
    package: str
    version: str
    fix: str
    expires: dt.date
    reason: str

    def names(self, finding: Finding) -> bool:
        """The entry is about this finding: the same ID, package and installed version."""
        return (
            self.id.casefold() == finding.id.casefold()
            and self.package == finding.package
            and self.version == finding.version
        )

    def covers(self, finding: Finding) -> bool:
        """It names the finding, and the scanner still answers as it did on whether a fix
        exists: an entry made when there was none does not cover a finding that has one."""
        return self.names(finding) and (self.fix == NO_FIX) == (not finding.fixed)

    def label(self) -> str:
        return f"{self.id} ({self.package} {self.version})"


def findings(report: Mapping[str, Any]) -> list[Finding]:
    """Grype's JSON report as its high and critical findings, each once."""
    found: set[Finding] = set()
    for match in report.get("matches", []):
        vulnerability = match.get("vulnerability", {})
        severity = str(vulnerability.get("severity") or "Unknown")
        if severity not in FAIL_ON:
            continue
        fix = vulnerability.get("fix", {})
        fixed = [str(v) for v in fix.get("versions", [])] if fix.get("state") == "fixed" else []
        artifact = match.get("artifact", {})
        found.add(
            Finding(
                id=str(vulnerability.get("id")),
                package=str(artifact.get("name")),
                version=str(artifact.get("version")),
                severity=severity,
                fixed=tuple(fixed),
            )
        )
    return sorted(found, key=lambda f: (f.id, f.package, f.version))


def acceptances_of(text: str) -> tuple[list[Acceptance], list[str]]:
    """The file's acceptances, and what is wrong with the file itself."""
    name = ACCEPTANCES.name
    try:
        entries = tomllib.loads(text).get("accepted", [])
    except tomllib.TOMLDecodeError as exc:
        return [], [f"{name} cannot be read: {exc}"]
    if not isinstance(entries, list):
        return [], [f"{name}: `accepted` is not a list of entries"]
    problems: list[str] = []
    found: list[Acceptance] = []
    for number, entry in enumerate(entries, start=1):
        where = f"acceptance {number}"
        if not isinstance(entry, dict) or set(entry) != KEYS:
            problems.append(f"{where}: it must have exactly {', '.join(sorted(KEYS))}")
            continue
        texts = {key: entry[key] for key in KEYS - {"expires"}}
        if not all(isinstance(value, str) and value.strip() for value in texts.values()):
            problems.append(f"{where}: its id, package, version, fix and reason must be text")
            continue
        # A date and not a time: `datetime` is a kind of `date`, so its type is asked exactly.
        if type(entry["expires"]) is not dt.date:
            problems.append(f"{where} ({entry['id']}): its expiry must be a date, as 2026-12-26")
            continue
        if len(" ".join(entry["reason"].split())) < MIN_REASON_CHARS:
            problems.append(f"{where} ({entry['id']}): its reason must say why it is accepted")
            continue
        found.append(
            Acceptance(
                id=entry["id"].strip(),
                package=entry["package"].strip(),
                version=entry["version"].strip(),
                fix=entry["fix"].strip(),
                expires=entry["expires"],
                reason=" ".join(entry["reason"].split()),
            )
        )
    seen: set[tuple[str, str, str]] = set()
    for acceptance in found:
        key = (acceptance.id.casefold(), acceptance.package, acceptance.version)
        if key in seen:
            problems.append(f"{acceptance.label()}: it is listed twice")
        seen.add(key)
    return found, problems


@dataclass(frozen=True)
class Verdict:
    """One image's high and critical findings, judged against the acceptances."""

    failing: tuple[Finding, ...]  # it fails a run, and no live acceptance covers it
    accepted: tuple[tuple[Finding, dt.date], ...]  # covered, with the day it runs out
    noted: tuple[Finding, ...]  # high, no fix and no acceptance: listed, never a failure


def judge(found: Sequence[Finding], acceptances: Sequence[Acceptance], today: dt.date) -> Verdict:
    live = [a for a in acceptances if today <= a.expires]
    failing: list[Finding] = []
    accepted: list[tuple[Finding, dt.date]] = []
    noted: list[Finding] = []
    for finding in found:
        covering = [a for a in live if a.covers(finding)]
        if covering:
            accepted.append((finding, min(a.expires for a in covering)))
        elif finding.fails:
            failing.append(finding)
        else:
            noted.append(finding)
    return Verdict(tuple(failing), tuple(accepted), tuple(noted))


def file_problems(
    acceptances: Sequence[Acceptance],
    found: Sequence[Finding],
    today: dt.date,
    *,
    whole: bool,
) -> list[str]:
    """What is wrong with the acceptances themselves, given every finding of the run: an
    entry past its expiry, and (on a whole run) an entry that covers nothing any more."""
    problems: list[str] = []
    for acceptance in acceptances:
        if today > acceptance.expires:
            problems.append(
                f"{acceptance.label()}: its acceptance expired on "
                f"{acceptance.expires.isoformat()}. Fix the finding or decide again, and "
                "remove the entry."
            )
        if not whole or any(acceptance.covers(finding) for finding in found):
            continue
        if any(acceptance.names(finding) for finding in found):
            was = "no fix" if acceptance.fix == NO_FIX else "a fix"
            now = "names a fix" if acceptance.fix == NO_FIX else "names no fix"
            problems.append(
                f"{acceptance.label()}: it was accepted with {was}, and the scanner now "
                f"{now}. The entry covers nothing: decide again, and remove it."
            )
        else:
            problems.append(
                f"{acceptance.label()}: no image has this finding at high or critical any "
                "more. Remove the entry."
            )
    return problems


# --- The Perl module no image may hold -----------------------------------------------------------

# The module of CVE-2026-151128 and CVE-2026-151129, by its name and by its file.
PERL_MODULE = "Module::Load"
PERL_MODULE_FILE = "Module/Load.pm"
# A Perl source file larger than this is not read for the module's declaration (none in any
# image is near it); a file of the module's own name counts whatever its size.
MAX_PERL_SOURCE_BYTES = 4_000_000
_DECLARES_THE_MODULE = re.compile(rb"^[ \t]*package[ \t]+Module::Load[ \t]*;", re.MULTILINE)
_PERL_PROGRAM = re.compile(r"(?:^|/)s?bin/perl[0-9.]*$")
LOADS_IT = f"perl can load {PERL_MODULE}"


def perl_module_in(files: IO[bytes]) -> tuple[list[str], bool]:
    """An image's files as one tar stream (`docker export`): each path that holds the Perl
    module, and whether the image has a perl program at all.

    A path holds it when the file is `Module/Load.pm` under any directory, or when a `.pm`
    file declares `package Module::Load;`. `Module/Load/Conditional.pm` is another module.
    """
    held: list[str] = []
    has_perl = False
    with tarfile.open(fileobj=files, mode="r|") as archive:
        for member in archive:
            name = member.name.removeprefix("./").lstrip("/")
            if _PERL_PROGRAM.search(name) and not member.isdir():
                has_perl = True
            if name == PERL_MODULE_FILE or name.endswith("/" + PERL_MODULE_FILE):
                held.append(name)
            elif name.endswith(".pm") and member.isfile() and member.size <= MAX_PERL_SOURCE_BYTES:
                source = archive.extractfile(member)
                if source is not None and _DECLARES_THE_MODULE.search(source.read()):
                    held.append(name)
    return sorted(held), has_perl


def exported(container: str) -> subprocess.Popen[bytes]:
    """`docker export` of a container that was created and never started, as a stream."""
    exe = shutil.which("docker")
    if exe is None:
        sys.exit("docker CLI not found on PATH")
    return subprocess.Popen(  # noqa: S603  # nosec B603
        [exe, "export", container], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )


def perl_module(tag: str) -> list[str]:
    """What of the Perl module the image holds: nothing, in every image today.

    The image's files are read from a container that is created and never started, so the
    search needs no program inside the image. Where the image has a perl, perl itself is
    asked as well (with no network), in case the module is somewhere the search does not see.
    """
    created = docker(["create", "--network", "none", tag, "-"])
    if created.returncode != 0:
        why = created.stderr.strip()[-300:]
        raise RuntimeError(f"could not create a container of {tag}: {why}")
    container = created.stdout.strip()
    try:
        with exported(container) as process:
            if process.stdout is None:
                raise RuntimeError(f"could not read the files of {tag}")
            held, has_perl = perl_module_in(process.stdout)
            while process.stdout.read(1 << 20):
                pass
        if process.returncode != 0:
            raise RuntimeError(f"could not read the files of {tag}")
    finally:
        docker(["rm", "-f", container])
    if has_perl:
        ask = ["-e", f"require {PERL_MODULE}"]
        asked = docker(["run", "--rm", "--network", "none", "--entrypoint", "perl", tag, *ask])
        if asked.returncode == 0:
            held.append(LOADS_IT)
    return held


def built_images() -> list[str]:
    """Every Dockerfile the project builds an image from in CI's reach: all but the
    portal's. The eight that install locked dependencies and the three that are the Lambda
    base and a few source files."""
    return [path.relative_to(ROOT).as_posix() for path in ci_base_images.dockerfiles(ROOT)]


def scan(archive: Path, run: Run = docker) -> dict[str, Any]:
    result = run(
        [
            "run",
            "--rm",
            "--network",
            "bridge",
            "-v",
            f"{archive.parent}:/scan:ro",
            SCANNER,
            f"docker-archive:/scan/{archive.name}",
            "-o",
            "json",
            "--quiet",
        ]
    )
    if result.returncode != 0:
        raise RuntimeError(f"the scanner failed on {archive.name}: {result.stderr.strip()[-500:]}")
    report: dict[str, Any] = json.loads(result.stdout)
    return report


def save(image: str, directory: Path, run: Run = docker) -> Path:
    archive = directory / (image.replace("/", "_").replace(":", "_").replace("@", "_") + ".tar")
    result = run(["save", "-o", str(archive), image])
    if result.returncode != 0:
        raise RuntimeError(f"could not save {image}: {result.stderr.strip()[-500:]}")
    return archive


def built(dockerfile: str, run: Run = docker) -> str:
    tag = "assay-scan/" + dockerfile.replace("/", "-").replace(".", "-").lower() + ":local"
    result = run(
        ["build", "--platform", "linux/amd64", "-f", str(ROOT / dockerfile), "-t", tag, str(ROOT)]
    )
    if result.returncode != 0:
        raise RuntimeError(f"could not build {dockerfile}: {result.stderr.strip()[-500:]}")
    return tag


def main(arguments: Sequence[str] | None = None, *, today: dt.date | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--only-base", action="store_true", help="scan the base images only")
    args = parser.parse_args(arguments)
    targets: list[tuple[str, str]] = [(name, name) for name in ci_base_images.images()]
    if not args.only_base:
        targets += [(dockerfile, "") for dockerfile in built_images()]
    today = today or dt.datetime.now(dt.UTC).date()
    acceptances, problems = acceptances_of(
        ACCEPTANCES.read_text(encoding="utf-8") if ACCEPTANCES.exists() else ""
    )
    failed = 0
    holding = 0
    everything: list[Finding] = []
    with tempfile.TemporaryDirectory() as work:
        for label, image in targets:
            tag = image or built(label)
            try:
                archive = save(tag, Path(work))
                report = scan(archive)
                archive.unlink()
                held = perl_module(tag)
            finally:
                if not image:
                    docker(["rmi", "-f", tag])
            counts, _ = summary(report)
            found = findings(report)
            everything += found
            verdict = judge(found, acceptances, today)
            line = ", ".join(f"{n} {s.lower()}" for s in SEVERITIES if (n := counts[s]))
            if verdict.accepted:
                until = min(day for _, day in verdict.accepted).isoformat()
                line += f"; {len(verdict.accepted)} high or critical accepted, first expiry {until}"
            print(
                f"{'FAIL' if verdict.failing or held else 'ok  '}  {label}: "
                f"{line or 'no known vulnerability'}"
            )
            for path in held:
                print(f"        the Perl module {PERL_MODULE} is in the image: {path}")
            holding += bool(held)
            for finding in verdict.failing:
                print(f"        {finding.line()}")
            for finding in verdict.noted:
                print(f"        not accepted, no fix: {finding.line()}")
            failed += bool(verdict.failing)
    problems += file_problems(acceptances, everything, today, whole=not args.only_base)
    for problem in problems:
        print(f"FAIL  {ACCEPTANCES.name}: {problem}")
    if failed:
        print(
            f"\n{failed} image(s) have a critical vulnerability, or a high one with a fix "
            "available, that no acceptance covers."
        )
    if holding:
        print(
            f"\n{holding} image(s) hold the Perl module {PERL_MODULE}. CVE-2026-151128 and "
            "CVE-2026-151129 were accepted because none did: stop, and decide again."
        )
    if problems:
        print(f"\n{len(problems)} problem(s) with {ACCEPTANCES.name}.")
    if failed or holding or problems:
        return 1
    print(
        "\nNo image has a critical vulnerability, or a high one with a fix available, that "
        "no acceptance covers."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
