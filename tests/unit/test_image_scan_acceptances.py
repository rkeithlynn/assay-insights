"""The image scan's dated acceptances (owner, 2026-12-12).

An entry of `image-scan-acceptances.toml` accepts one finding: one ID, in one package, at one
installed version, until a date, with a written reason. Never a severity and never a package
alone, so a new finding still fails the scan the day it appears. An entry past its expiry,
and one that covers nothing any more, fail the run themselves.

What fails a run: a high finding for which a fixed version exists (owner, 2026-12-06), and a
critical finding with or without one (owner, 2026-12-13). `tests/unit/test_advisories.py`
holds both.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 12)
REASON = "Made up for the test: nothing of the project runs the program this is in."


@pytest.fixture(scope="module")
def scan() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "scan_images_acceptances", ROOT / "scripts" / "scan_images.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_images_acceptances"] = module
    spec.loader.exec_module(module)
    return module


def match(
    id_: str = "CVE-0000-1",
    package: str = "libexample",
    version: str = "1.2.3",
    severity: str = "High",
    fixed: tuple[str, ...] = ("1.2.4",),
) -> dict[str, Any]:
    state = "fixed" if fixed else "wont-fix"
    return {
        "vulnerability": {
            "id": id_,
            "severity": severity,
            "fix": {"state": state, "versions": list(fixed)},
        },
        "artifact": {"name": package, "version": version},
    }


def entry(**changes: Any) -> str:
    values: dict[str, Any] = {
        "id": "CVE-0000-1",
        "package": "libexample",
        "version": "1.2.3",
        "fix": "1.2.4",
        "expires": dt.date(2026, 12, 26),
        "reason": REASON,
    }
    values.update(changes)
    lines = ["[[accepted]]"]
    for key, value in values.items():
        if value is None:
            continue
        shown = value.isoformat() if isinstance(value, dt.date) else f'"{value}"'
        lines.append(f"{key} = {shown}")
    return "\n".join(lines) + "\n"


def accepted(scan: ModuleType, text: str) -> list[Any]:
    found, problems = scan.acceptances_of(text)
    assert problems == []
    return list(found)


def test_the_findings_are_the_high_and_critical_ones_each_once(scan: ModuleType) -> None:
    report = {
        "matches": [
            match(),
            match(),
            match("CVE-0000-2", severity="Critical", fixed=()),
            match("CVE-0000-3", severity="Medium"),
            match("CVE-0000-4", severity="Low"),
            {"vulnerability": {}},
        ]
    }
    assert scan.findings(report) == [
        scan.Finding("CVE-0000-1", "libexample", "1.2.3", "High", ("1.2.4",)),
        scan.Finding("CVE-0000-2", "libexample", "1.2.3", "Critical", ()),
    ]


def test_an_accepted_finding_does_not_fail_until_its_date_and_fails_the_day_after(
    scan: ModuleType,
) -> None:
    found = scan.findings({"matches": [match()]})
    entries = accepted(scan, entry())
    for day in (TODAY, dt.date(2026, 12, 26)):
        verdict = scan.judge(found, entries, day)
        assert verdict.failing == ()
        assert verdict.accepted == ((found[0], dt.date(2026, 12, 26)),)
        assert scan.file_problems(entries, found, day, whole=True) == []
    late = dt.date(2026, 12, 27)
    assert scan.judge(found, entries, late).failing == (found[0],)
    [problem] = scan.file_problems(entries, found, late, whole=True)
    assert "expired on 2026-12-26" in problem


@pytest.mark.parametrize(
    "other",
    [
        match("CVE-0000-9"),  # another finding in the accepted package
        match(package="libother"),  # the accepted ID in another package
        match(version="1.2.2"),  # the accepted finding at another installed version
        match("CVE-0000-9", package="libother", severity="Critical"),
    ],
)
def test_an_entry_accepts_one_id_in_one_package_at_one_version_and_nothing_else(
    scan: ModuleType, other: dict[str, Any]
) -> None:
    """No acceptance by package alone, by ID alone or by severity: a new finding fails the
    scan the day it appears, whatever is already accepted beside it."""
    found = scan.findings({"matches": [match(), other]})
    verdict = scan.judge(found, accepted(scan, entry()), TODAY)
    assert [f.id for f, _ in verdict.accepted] == ["CVE-0000-1"]
    assert len(verdict.failing) == 1
    assert verdict.failing[0] == scan.findings({"matches": [other]})[0]


@pytest.mark.parametrize("wild", ["*", "", "CVE-*", ".*", "High"])
def test_no_entry_can_name_a_pattern_or_a_severity(scan: ModuleType, wild: str) -> None:
    found = scan.findings({"matches": [match()]})
    for key in ("id", "package", "version"):
        entries, problems = scan.acceptances_of(entry(**{key: wild}))
        if wild == "":
            assert entries == [] and problems
            continue
        assert scan.judge(found, entries, TODAY).failing == (found[0],)
    _, problems = scan.acceptances_of(entry() + 'severity = "High"\n')
    assert problems == [
        "acceptance 1: it must have exactly expires, fix, id, package, reason, version"
    ]


def test_an_expired_entry_fails_the_run_whether_or_not_the_finding_is_still_reported(
    scan: ModuleType,
) -> None:
    entries = accepted(scan, entry(expires=dt.date(2026, 12, 11)))
    cases: list[list[Any]] = [[], scan.findings({"matches": [match()]})]
    for found in cases:
        problems = scan.file_problems(entries, found, TODAY, whole=False)
        assert len(problems) == 1 and "expired on 2026-12-11" in problems[0]


def test_an_entry_that_covers_nothing_any_more_fails_a_whole_run(scan: ModuleType) -> None:
    """The base was updated or the finding withdrawn: nothing a new digest fixes stays
    accepted."""
    entries = accepted(scan, entry())
    moved = scan.findings({"matches": [match(version="1.2.4", fixed=("1.2.5",))]})
    cases: list[list[Any]] = [[], moved, scan.findings({"matches": [match(severity="Medium")]})]
    for found in cases:
        [problem] = scan.file_problems(entries, found, TODAY, whole=True)
        assert problem == (
            "CVE-0000-1 (libexample 1.2.3): no image has this finding at high or critical "
            "any more. Remove the entry."
        )
        # A run of the base images alone has not seen every image, and does not judge this.
        assert scan.file_problems(entries, found, TODAY, whole=False) == []


def test_a_finding_accepted_with_no_fix_fails_the_day_the_scanner_names_one(
    scan: ModuleType,
) -> None:
    entries = accepted(scan, entry(fix="none", expires=dt.date(2027, 1, 11)))
    unfixed = scan.findings({"matches": [match(fixed=())]})
    verdict = scan.judge(unfixed, entries, TODAY)
    assert verdict.failing == () and verdict.noted == ()
    assert verdict.accepted == ((unfixed[0], dt.date(2027, 1, 11)),)
    assert scan.file_problems(entries, unfixed, TODAY, whole=True) == []

    fixed = scan.findings({"matches": [match()]})
    assert scan.judge(fixed, entries, TODAY).failing == (fixed[0],)
    [problem] = scan.file_problems(entries, fixed, TODAY, whole=True)
    assert "accepted with no fix, and the scanner now names a fix" in problem


def test_a_finding_accepted_with_a_fix_is_not_covered_once_the_scanner_names_none(
    scan: ModuleType,
) -> None:
    entries = accepted(scan, entry())
    unfixed = scan.findings({"matches": [match(fixed=())]})
    verdict = scan.judge(unfixed, entries, TODAY)
    assert verdict.accepted == () and verdict.noted == (unfixed[0],)
    [problem] = scan.file_problems(entries, unfixed, TODAY, whole=True)
    assert "accepted with a fix, and the scanner now names no fix" in problem


def test_a_high_finding_with_no_fix_and_no_entry_is_listed_and_does_not_fail(
    scan: ModuleType,
) -> None:
    """For a high finding the rule of 2026-12-06 is as it was: it fails a run only with a
    fix."""
    found = scan.findings({"matches": [match(fixed=()), match("CVE-0000-2")]})
    verdict = scan.judge(found, [], TODAY)
    assert [f.id for f in verdict.noted] == ["CVE-0000-1"]
    assert [f.id for f in verdict.failing] == ["CVE-0000-2"]


def test_a_critical_finding_with_no_fix_fails_until_an_entry_accepts_it(
    scan: ModuleType,
) -> None:
    """Owner, 2026-12-13: a new critical finding fails the scan even when it has no fix. It
    is accepted as any finding is: by its ID, package and version, until a date."""
    found = scan.findings(
        {"matches": [match(severity="Critical", fixed=()), match("CVE-0000-2", fixed=())]}
    )
    critical, high = found
    assert critical.fails and not high.fails
    assert critical.line() == "CVE-0000-1 Critical: libexample 1.2.3 (no fix)"

    verdict = scan.judge(found, [], TODAY)
    assert verdict.failing == (critical,)
    assert verdict.noted == (high,)

    entries = accepted(scan, entry(fix="none", expires=dt.date(2027, 1, 11)))
    verdict = scan.judge(found, entries, TODAY)
    assert verdict.failing == ()
    assert verdict.accepted == ((critical, dt.date(2027, 1, 11)),)
    assert scan.judge(found, entries, dt.date(2027, 1, 12)).failing == (critical,)
    # An entry for another ID, another package or another version does not accept it.
    for other in (entry(id="CVE-0000-9", fix="none"), entry(package="libother", fix="none")):
        assert scan.judge(found, accepted(scan, other), TODAY).failing == (critical,)
    # Nor does an entry that was made for a finding with a fix.
    assert scan.judge(found, accepted(scan, entry()), TODAY).failing == (critical,)


def test_a_run_fails_on_a_critical_finding_with_no_fix(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clean: dict[str, Any] = {"matches": []}
    reports = {
        BASE: clean,
        "one/Dockerfile": {"matches": [match(severity="Critical", fixed=())]},
        "two/Dockerfile": {"matches": [match("CVE-0000-2", fixed=())]},
    }
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, "", [])
    assert code == 1
    assert "FAIL  one/Dockerfile: 1 critical" in out
    assert "        CVE-0000-1 Critical: libexample 1.2.3 (no fix)" in out
    # The high finding with no fix is still only listed, and its image passes.
    assert "ok    two/Dockerfile: 1 high" in out
    assert "not accepted, no fix: CVE-0000-2 High: libexample 1.2.3 (no fix)" in out

    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, entry(fix="none"), [])
    assert code == 0, out
    assert "ok    one/Dockerfile: 1 critical; 1 high or critical accepted" in out


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("[[accepted", "image-scan-acceptances.toml cannot be read"),
        ('accepted = "all"\n', "`accepted` is not a list of entries"),
        (entry(reason=None), "it must have exactly"),
        (entry(expires=None), "it must have exactly"),
        (entry(fix=None), "it must have exactly"),
        (entry(reason="unreachable"), "its reason must say why it is accepted"),
        (entry(reason=" "), "must be text"),
        (entry().replace("2026-12-26", '"2026-12-26"'), "its expiry must be a date"),
        (entry().replace("2026-12-26", "2026-12-26T00:00:00Z"), "its expiry must be a date"),
        (entry() + entry(), "it is listed twice"),
    ],
)
def test_an_entry_that_is_not_whole_is_a_failure(scan: ModuleType, text: str, problem: str) -> None:
    _, problems = scan.acceptances_of(text)
    assert len(problems) == 1 and problem in problems[0]


def test_an_empty_file_accepts_nothing(scan: ModuleType) -> None:
    assert scan.acceptances_of("") == ([], [])
    assert scan.acceptances_of("# nothing is accepted\n") == ([], [])


# --- The run itself ------------------------------------------------------------------------------


def run_with(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    reports: dict[str, dict[str, Any]],
    acceptances: str,
    arguments: list[str],
    today: dt.date = TODAY,
) -> tuple[int, str]:
    """`main` with stand-ins for Docker and the scanner: each target has a made-up report."""
    file = tmp_path / "image-scan-acceptances.toml"
    file.write_text(acceptances, encoding="utf-8")
    monkeypatch.setattr(scan, "ACCEPTANCES", file)
    monkeypatch.setattr(scan.ci_base_images, "images", lambda: ["base@sha256:" + "0" * 64])
    monkeypatch.setattr(scan, "built_images", lambda: ["one/Dockerfile", "two/Dockerfile"])
    monkeypatch.setattr(scan, "built", lambda dockerfile: dockerfile)
    monkeypatch.setattr(
        scan, "docker", lambda arguments: subprocess.CompletedProcess(arguments, 0, "", "")
    )

    def save(image: str, directory: Path) -> Path:
        archive = directory / (image.replace("/", "_").replace(":", "_") + ".tar")
        archive.write_text(image, encoding="utf-8")
        return archive

    monkeypatch.setattr(scan, "save", save)
    monkeypatch.setattr(scan, "scan", lambda archive: reports[archive.read_text(encoding="utf-8")])
    # The search for the Perl module (tests/unit/test_perl_module_absent.py) reads an image's
    # files through Docker: stood in for here, like Docker itself. No image holds it.
    monkeypatch.setattr(scan, "perl_module", lambda tag: [])
    code = scan.main(arguments, today=today)
    return code, capsys.readouterr().out


BASE = "base@sha256:" + "0" * 64


def test_a_run_passes_only_when_every_failing_finding_is_accepted_and_every_entry_is_used(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    in_base = {"matches": [match(), match("CVE-0000-5", fixed=())]}
    reports = {
        BASE: in_base,
        "one/Dockerfile": in_base,
        "two/Dockerfile": {"matches": [match("GO-0000-7", "example.com/module", "v1.0.0")]},
    }
    both = entry() + entry(id="GO-0000-7", package="example.com/module", version="v1.0.0")

    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, both, [])
    assert code == 0, out
    assert "FAIL" not in out
    assert out.count("1 high or critical accepted, first expiry 2026-12-26") == 3
    # A high finding with no fix that nothing accepts is named under its image, and fails
    # nothing.
    assert out.count("not accepted, no fix: CVE-0000-5 High: libexample 1.2.3 (no fix)") == 2

    # Without the second entry the image that has that finding fails, and only that image.
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, entry(), [])
    assert code == 1
    assert "FAIL  two/Dockerfile" in out and "ok    one/Dockerfile" in out
    assert "GO-0000-7 High: example.com/module v1.0.0 (fixed in 1.2.4)" in out

    # An entry no image needs any more fails a whole run, and not a run of the bases alone.
    extra = both + entry(id="CVE-0000-8")
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, extra, [])
    assert code == 1
    assert "FAIL  image-scan-acceptances.toml: CVE-0000-8 (libexample 1.2.3): no image" in out
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, entry(), ["--only-base"])
    assert code == 0, out

    # The day after an entry's date, the finding fails again and the entry is named.
    late = dt.date(2026, 12, 27)
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, both, [], today=late)
    assert code == 1
    assert "FAIL  one/Dockerfile" in out and "expired on 2026-12-26" in out

    # A file that cannot be read accepts nothing, and fails the run.
    code, out = run_with(scan, monkeypatch, tmp_path, capsys, reports, "[[accepted", [])
    assert code == 1 and "cannot be read" in out and "FAIL  one/Dockerfile" in out


def test_every_image_the_project_builds_is_scanned(scan: ModuleType) -> None:
    """The eight that install locked dependencies and the three that are the Lambda base and
    a few source files: every Dockerfile but the portal's."""
    spec = importlib.util.spec_from_file_location(
        "image_packages_for_scan", ROOT / "scripts" / "image_packages.py"
    )
    assert spec and spec.loader
    packages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packages)
    scanned = scan.built_images()
    assert len(scanned) == len(set(scanned)) == 11
    assert set(packages.IMAGES) < set(scanned)
    assert set(scanned) - set(packages.IMAGES) == {
        "api/auth-trigger.Dockerfile",
        "api/cognito-admin.Dockerfile",
        "api/pre-token.Dockerfile",
    }
    assert not any(name.startswith("portal/") for name in scanned)


# --- The file as it is ---------------------------------------------------------------------------

# The periods the owner set, by the class of finding: on 2026-12-12, and on 2026-12-18 (the
# Lambda period extended once, from 2026-12-26, and two classes added, each accepted with a
# fix that no published base or release carries yet).
NO_FIX_UNTIL = dt.date(2027, 1, 11)  # Debian findings with no fix, in python:3.14-slim
LAMBDA_UNTIL = dt.date(2027, 1, 11)  # Amazon Linux findings whose fix is in no AWS base yet
COMPRESS_UNTIL = dt.date(2026, 12, 22)  # compress, in the Pulumi AWS provider plugin
COMPRESS = "github.com/klauspost/compress"
WITH_A_FIX_UNTIL = dt.date(2027, 1, 11)  # the two classes of 2026-12-18
# Go's standard library and golang.org/x/net, in the provisioning image's two Pulumi binaries.
GO_IDS = {"GO-2026-7037", "GO-2026-7038", "GO-2026-7051", "GO-2026-7052"}
GO_PACKAGES = {"stdlib", "golang.org/x/net"}
# shadow's account tools: Debian's fix is in no published python:3.14-slim yet.
ACCOUNT_TOOLS_ID = "CVE-2026-150246"
ACCOUNT_TOOLS_PACKAGES = {"passwd", "login.defs"}


def test_the_file_is_whole_and_every_entry_is_in_one_of_the_five_classes_the_owner_set(
    scan: ModuleType,
) -> None:
    """No entry outlasts the period its class was given, and nothing else is in the file."""
    entries, problems = scan.acceptances_of(scan.ACCEPTANCES.read_text(encoding="utf-8"))
    assert problems == []
    assert entries
    for acceptance in entries:
        if acceptance.package == COMPRESS:
            assert acceptance.fix != scan.NO_FIX
            assert acceptance.expires <= COMPRESS_UNTIL, acceptance.label()
        elif acceptance.id.startswith("ALAS2023-"):
            assert acceptance.fix != scan.NO_FIX, acceptance.label()
            assert acceptance.expires <= LAMBDA_UNTIL, acceptance.label()
        elif acceptance.id in GO_IDS:
            assert acceptance.package in GO_PACKAGES, acceptance.label()
            assert acceptance.fix != scan.NO_FIX, acceptance.label()
            assert acceptance.expires <= WITH_A_FIX_UNTIL, acceptance.label()
        elif acceptance.id == ACCOUNT_TOOLS_ID:
            assert acceptance.package in ACCOUNT_TOOLS_PACKAGES, acceptance.label()
            assert acceptance.fix != scan.NO_FIX, acceptance.label()
            assert acceptance.expires <= WITH_A_FIX_UNTIL, acceptance.label()
        else:
            assert acceptance.id.startswith("CVE-"), acceptance.label()
            assert acceptance.fix == scan.NO_FIX, acceptance.label()
            assert acceptance.expires <= NO_FIX_UNTIL, acceptance.label()
    # The compress entry went on 2026-12-21: plugin 7.56.0 is built with the fixed version.
    assert sum(a.package == COMPRESS for a in entries) == 0


def test_the_file_is_at_the_root_and_an_entry_has_these_six_keys(scan: ModuleType) -> None:
    assert ROOT / "image-scan-acceptances.toml" == scan.ACCEPTANCES
    assert sorted(scan.KEYS) == ["expires", "fix", "id", "package", "reason", "version"]
