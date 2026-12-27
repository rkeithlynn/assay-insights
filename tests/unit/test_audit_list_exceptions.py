"""A dated exception for an advisory on a project's own list (owner, 2026-12-25;
`scripts/audit_dependencies.py`, `audit-exceptions.toml`).

Until that day no exception covered an advisory on `pyHanko`'s own list. The owner's rule
since: an entry in the form of the image scan's acceptances (the advisory's ID, the package
and its version, the reason and an end date) covers one, **an entry past its end date fails
the audit, and so does an entry for an advisory that no longer applies**. What no entry
covers: a list that cannot be read, an entry on it that cannot be judged, and a source that
names a package the lock does not hold.

**The owner's limit on such an entry** (2026-12-25): it says the day it was added, and it
names the test that pins what the check runs of the package, which is the one its list's
source names. An entry without either fails the audit.

**It ends no later than 30 days after the advisory was published, as the list itself gives
that day** (owner, 2026-12-26: "An entry renewed with a later added date must not pass").
As first built the days were counted from the entry's own `added`. An advisory for which
the list gives no published day can have no exception.

No test here asks GitHub or the advisory database anything.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit_dependencies.py"
REPOSITORY = "example-owner/example-signing"
WHERE = f"{REPOSITORY}'s own advisory list"
LOCKED = {"example-signing": "0.38.2", "example-certs": "0.33.1", "other": "1.0.0"}
ADVISORY = "GHSA-aaaa-bbbb-0001"
ADDED = dt.date(2026, 12, 25)
ENDS = dt.date(2027, 1, 11)
# The day the made-up list says its advisory was published (owner, 2026-12-26: the 30 days
# are counted from it), as GitHub writes an instant.
PUBLISHED_AT = "2026-12-24T23:02:57Z"
PUBLISHED = dt.date(2026, 12, 24)
PINNED_BY = "tests/unit/test_example.py"
REASON = "The check does not run the code this advisory concerns: a test holds it."


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_dependencies_list_exceptions", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_dependencies_list_exceptions"] = module
    spec.loader.exec_module(module)
    return module


def listed(
    name: str = ADVISORY,
    package: str = "example-certs",
    covers: str = "<= 0.33.1",
    fixed: str = ">= 0.33.2",
    **more: Any,
) -> dict[str, Any]:
    return {
        "ghsa_id": name,
        "state": "published",
        "published_at": PUBLISHED_AT,
        "withdrawn_at": None,
        "vulnerabilities": [
            {
                "package": {"ecosystem": "pip", "name": package},
                "vulnerable_version_range": covers,
                "patched_versions": fixed,
            }
        ],
    } | more


def entry(audit: ModuleType, **changes: Any) -> Any:
    base = {
        "id": ADVISORY,
        "package": "example-certs",
        "version": "0.33.1",
        "expires": ENDS,
        "reason": REASON,
        "added": ADDED,
        "test": PINNED_BY,
    }
    return audit.Exception_(**(base | changes))


def found(
    audit: ModuleType,
    advisories: list[Any],
    locked: dict[str, str] = LOCKED,
    reach_test: str = PINNED_BY,
) -> Any:
    source = audit.Source(REPOSITORY, ("example-signing", "example-certs"), reach_test)
    return audit.list_findings(source, advisories, locked)


def test_an_advisory_that_covers_the_locked_version_is_a_finding_that_names_its_list(
    audit: ModuleType,
) -> None:
    second = listed("GHSA-aaaa-bbbb-0002", "other", "<= 1.0.0", ">= 1.0.1")
    findings, problems, judged = found(audit, [listed(), second])
    assert problems == [] and judged == 2
    assert findings == [
        audit.Finding(
            package="example-certs",
            version="0.33.1",
            id=ADVISORY,
            fix_versions=(">= 0.33.2",),
            origin=WHERE,
            reach_test=PINNED_BY,
            published=PUBLISHED,
        ),
        audit.Finding(
            package="other",
            version="1.0.0",
            id="GHSA-aaaa-bbbb-0002",
            fix_versions=(">= 1.0.1",),
            origin=WHERE,
            reach_test=PINNED_BY,
            published=PUBLISHED,
        ),
    ]


def test_with_no_entry_it_fails_and_an_entry_for_exactly_it_excuses_it_until_its_end_date(
    audit: ModuleType,
) -> None:
    findings, _problems, _judged = found(audit, [listed()])
    said = f"{ADVISORY} in example-certs 0.33.1 (fixed in: >= 0.33.2), on {WHERE}"
    assert audit.judge(findings, [], ENDS) == ([f"{said}: no exception covers it."], [])
    # The day of the end date is the last day the entry holds.
    for day in (dt.date(2026, 12, 25), ENDS):
        assert audit.judge(findings, [entry(audit)], day) == (
            [],
            [f"{said}: excepted until 2027-01-11."],
        )
    failed, excused = audit.judge(findings, [entry(audit)], ENDS + dt.timedelta(days=1))
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): its exception expired on 2027-01-11. Fix the "
        "advisory, and remove the exception."
    ]


@pytest.mark.parametrize(
    "other",
    [
        {"id": "GHSA-aaaa-bbbb-9999"},
        {"package": "example-signing"},
        {"version": "0.33.0"},
        {"version": "0.33.2"},
    ],
)
def test_an_entry_covers_one_advisory_in_one_version_of_one_package_and_nothing_else(
    audit: ModuleType, other: dict[str, str]
) -> None:
    findings, _problems, _judged = found(audit, [listed()])
    failed, excused = audit.judge(findings, [entry(audit, **other)], dt.date(2026, 12, 25))
    assert excused == []
    assert len(failed) == 2
    # The entry covers nothing (it is to be removed), and the advisory has no entry.
    assert "the audit no longer reports it. Remove the exception." in failed[0]
    assert failed[1].endswith("no exception covers it.")


def test_an_entry_for_an_advisory_that_no_longer_applies_fails_the_audit(
    audit: ModuleType,
) -> None:
    """The lock moved to the fixed release, the advisory was withdrawn, or the list no longer
    has it: the entry is stale whichever it was."""
    today = dt.date(2026, 12, 25)
    stale = (
        f"{ADVISORY} (example-certs 0.33.1): the audit no longer reports it. Remove the exception."
    )
    moved, problems, _judged = found(audit, [listed()], LOCKED | {"example-certs": "0.33.2"})
    assert moved == [] and problems == []
    assert audit.judge(moved, [entry(audit)], today) == ([stale], [])
    withdrawn, _problems, _judged = found(audit, [listed(withdrawn_at="2026-12-26T00:00:00Z")])
    assert audit.judge(withdrawn, [entry(audit)], today) == ([stale], [])
    gone, _problems, _judged = found(audit, [])
    assert audit.judge(gone, [entry(audit)], today) == ([stale], [])


def test_an_entry_may_name_the_advisory_by_its_other_name_when_the_list_gives_one(
    audit: ModuleType,
) -> None:
    findings, _problems, _judged = found(audit, [listed(cve_id="CVE-2026-000001")])
    assert findings[0].aliases == ("CVE-2026-000001",)
    failed, excused = audit.judge(
        findings, [entry(audit, id="cve-2026-000001")], dt.date(2026, 12, 25)
    )
    assert failed == [] and len(excused) == 1
    for absent in (None, "", "  ", 7):
        findings, _problems, _judged = found(audit, [listed(cve_id=absent)])
        assert findings[0].aliases == ()


def test_no_entry_covers_what_could_not_be_read_or_judged(audit: ModuleType) -> None:
    """The entry is for an advisory that was read and judged. A list that is no list, an
    advisory that cannot be judged, and a source that names a package the lock does not hold
    fail the audit with the entry in place."""
    today = dt.date(2026, 12, 25)
    half = listed()
    half["vulnerabilities"].append(
        {"package": {"ecosystem": "pip", "name": "example-signing"}, "vulnerable_version_range": 5}
    )
    findings, problems, judged = found(audit, [half])
    # Never half of an advisory: the part that could be read is not kept as a finding.
    assert findings == [] and judged == 0
    assert problems == [f"{WHERE}: {ADVISORY} could not be judged: it gives no range of versions."]
    failed, _excused = audit.judge(findings, [entry(audit)], today)
    assert len(failed) == 1 and "no longer reports it" in failed[0]

    findings, problems, judged = found(audit, {"message": "Not Found"})  # type: ignore[arg-type]
    assert findings == [] and judged == 0
    assert problems == [f"{WHERE} could not be read: it is not a list."]

    source = audit.Source(REPOSITORY, ("example-certs", "gone"), PINNED_BY)
    findings, problems, _judged = audit.list_findings(source, [listed()], LOCKED)
    assert [finding.id for finding in findings] == [ADVISORY]
    assert problems == [
        f"{WHERE}: `gone` is not a locked package. Correct the source, or remove it."
    ]


# --- The owner's limit on such an entry (2026-12-25) ---------------------------------------------


def test_an_entry_without_the_day_it_was_added_or_without_its_test_fails_the_audit(
    audit: ModuleType,
) -> None:
    findings, _problems, _judged = found(audit, [listed()])
    who = f"{ADVISORY} (example-certs 0.33.1)"
    must = (
        f"{who}: an exception for an advisory on a project's own list must say the day it was "
        f"added (`added`) and name the test that pins what the check runs (`test`): {PINNED_BY}."
    )
    for lacking in ({"added": None}, {"test": ""}, {"added": None, "test": ""}):
        failed, excused = audit.judge(findings, [entry(audit, **lacking)], ADDED)
        assert excused == [], lacking
        assert failed == [must], lacking
    # The same entry is whole for a finding of pip-audit's database: the limit is the list's.
    plain = audit.Finding(package="example-certs", version="0.33.1", id=ADVISORY)
    failed, excused = audit.judge([plain], [entry(audit, added=None, test="")], ADDED)
    assert failed == [] and len(excused) == 1


def test_the_test_an_entry_names_must_be_the_one_its_lists_source_names(
    audit: ModuleType,
) -> None:
    findings, _problems, _judged = found(audit, [listed()])
    failed, excused = audit.judge(
        findings, [entry(audit, test="tests/unit/test_another.py")], ADDED
    )
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): its test must be {PINNED_BY}, which {WHERE}'s "
        "source names as pinning what the check runs."
    ]
    # A list whose source names no such test can have no exception at all.
    unpinned, _problems, _judged = found(audit, [listed()], reach_test="")
    failed, excused = audit.judge(unpinned, [entry(audit)], ADDED)
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): {WHERE} names no test that pins what the check "
        "runs of the package (`reach_test` in audit-sources.toml), so no exception can cover "
        "an advisory on it."
    ]


def test_an_entry_ends_no_later_than_thirty_days_after_its_advisory_was_published(
    audit: ModuleType,
) -> None:
    """Changed with the owner's approval of 2026-12-26: until then the 30 days were counted
    from the entry's own `added` (2026-12-25 here), and an end of 2027-01-24 passed."""
    findings, _problems, _judged = found(audit, [listed()])
    assert audit.LIST_ENTRY_MAX_DAYS == 30
    thirty = PUBLISHED + dt.timedelta(days=30)
    failed, excused = audit.judge(findings, [entry(audit, expires=thirty)], ADDED)
    assert failed == [] and len(excused) == 1
    failed, excused = audit.judge(
        findings, [entry(audit, expires=thirty + dt.timedelta(days=1))], ADDED
    )
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): it ends 31 days after the advisory was published "
        "(2026-12-24 to 2027-01-24). An exception for an advisory on a project's own list "
        "ends no later than 30 days after the advisory is published there."
    ]
    # The day it was added is not a day that has not come.
    failed, excused = audit.judge(findings, [entry(audit)], ADDED - dt.timedelta(days=1))
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): it says it was added on 2026-12-25, a day that "
        "has not come."
    ]


# --- The 30 days are the advisory's own (owner, 2026-12-26) --------------------------------------


def test_an_entry_given_a_later_added_date_ends_no_later_than_the_first_could(
    audit: ModuleType,
) -> None:
    """The owner's change of 2026-12-26: "An entry renewed with a later added date must not
    pass." The days are counted from the day the list says the advisory was published, which
    whoever writes the entry cannot move."""
    findings, _problems, _judged = found(audit, [listed()])
    assert findings[0].published == PUBLISHED
    last = PUBLISHED + dt.timedelta(days=audit.LIST_ENTRY_MAX_DAYS)
    assert last == dt.date(2027, 1, 23)
    who = f"{ADVISORY} (example-certs 0.33.1)"
    # Whatever day the entry says it was added, the last day it may end is the same.
    for added in (ADDED, dt.date(2027, 1, 10), dt.date(2027, 1, 23)):
        failed, excused = audit.judge(findings, [entry(audit, added=added, expires=last)], last)
        assert failed == [] and len(excused) == 1, added
        renewed = entry(audit, added=added, expires=added + dt.timedelta(days=30))
        failed, excused = audit.judge(findings, [renewed], added)
        days = (renewed.expires - PUBLISHED).days
        assert excused == [], added
        assert failed == [
            f"{who}: it ends {days} days after the advisory was published (2026-12-24 to "
            f"{renewed.expires.isoformat()}). An exception for an advisory on a project's own "
            "list ends no later than 30 days after the advisory is published there."
        ], added
    # An entry added long after: every end date that is not already past is too late.
    late = entry(audit, added=dt.date(2027, 3, 1), expires=dt.date(2027, 3, 2))
    failed, excused = audit.judge(findings, [late], dt.date(2027, 3, 1))
    assert excused == [] and len(failed) == 1 and "68 days after the advisory" in failed[0]


@pytest.mark.parametrize(
    ("given", "day"),
    [
        ("2026-12-24T23:02:57Z", dt.date(2026, 12, 24)),
        ("2026-12-24T00:00:00Z", dt.date(2026, 12, 24)),
        ("2026-12-24T23:59:59+00:00", dt.date(2026, 12, 24)),
        # The day in UTC, whatever zone the instant is written in.
        ("2026-12-24T19:30:00-05:00", dt.date(2026, 12, 25)),
        ("2026-12-25T01:00:00+02:00", dt.date(2026, 12, 24)),
        (" 2026-12-24T23:02:57Z ", dt.date(2026, 12, 24)),
    ],
)
def test_the_published_day_is_the_lists_own_instant_in_utc(
    audit: ModuleType, given: str, day: dt.date
) -> None:
    findings, problems, _judged = found(audit, [listed(published_at=given)])
    assert problems == [] and findings[0].published == day


@pytest.mark.parametrize(
    "given",
    [None, "", "   ", 7, 20261224, True, "yesterday", "2026-12-24", "2026-12-24T23:02:57", []],
)
def test_an_advisory_with_no_published_day_is_still_a_finding_and_can_have_no_exception(
    audit: ModuleType, given: object
) -> None:
    """A missing value, one that is no instant, and an instant with no zone (its day cannot
    be said) are each "no day". The advisory still counts against the lock: without an
    entry it fails as any finding does, and no entry can excuse it."""
    findings, problems, judged = found(audit, [listed(published_at=given)])
    assert problems == [] and judged == 1
    assert [(f.id, f.published) for f in findings] == [(ADVISORY, None)]
    said = f"{ADVISORY} in example-certs 0.33.1 (fixed in: >= 0.33.2), on {WHERE}"
    assert audit.judge(findings, [], ADDED) == ([f"{said}: no exception covers it."], [])
    failed, excused = audit.judge(findings, [entry(audit)], ADDED)
    assert excused == []
    assert failed == [
        f"{ADVISORY} (example-certs 0.33.1): {WHERE} gives no day on which {ADVISORY} was "
        "published (`published_at`), so the days an exception may last cannot be counted and "
        "no exception can cover it."
    ]
    # The key left out altogether is the same.
    bare = listed()
    del bare["published_at"]
    findings, _problems, _judged = found(audit, [bare])
    assert findings[0].published is None


def test_a_finding_of_the_database_has_no_published_day_and_needs_none(audit: ModuleType) -> None:
    plain = audit.Finding(package="example-certs", version="0.33.1", id=ADVISORY)
    assert plain.published is None
    far = entry(audit, added=None, test="", expires=dt.date(2099, 1, 1))
    failed, excused = audit.judge([plain], [far], ADDED)
    assert failed == [] and len(excused) == 1


def test_the_files_own_rules_for_the_two_keys(audit: ModuleType) -> None:
    good = written()
    entries, problems = audit.exceptions_of(good)
    assert problems == []
    assert [(e.added, e.test, e.expires) for e in entries] == [
        (ADDED, "tests/unit/test_audit_list_exceptions.py", ENDS)
    ]
    for broken, said in (
        (good.replace("added = 2026-12-25", 'added = "2026-12-25"'), "must be a date"),
        (good.replace("added = 2026-12-25", "added = 2026-12-25T00:00:00Z"), "must be a date"),
        (good.replace('test = "tests/unit/', 'test = "../outside/'), "must be a test file's path"),
        (good.replace('test = "tests/unit/test_audit', 'test = "tests/unit/audit'), "test file"),
        (good.replace('test = "tests/', "test = 7 #"), "must be a test file's path"),
        (good + "note = 1\n", "must have exactly"),
    ):
        entries, problems = audit.exceptions_of(broken)
        assert entries == [] and len(problems) == 1 and said in problems[0], broken
    # A source's own test is written the same way, and is optional there.
    source = (
        '[[source]]\nrepository = "owner/name"\npackages = ["a-package"]\n'
        'reason = "It reads uploaded files, and lists its advisories only here."\n'
    )
    pinned = source + 'reach_test = "tests/unit/test_example.py"\n'
    assert audit.sources_of(pinned) == (
        [audit.Source("owner/name", ("a-package",), "tests/unit/test_example.py")],
        [],
    )
    assert audit.sources_of(source)[0][0].reach_test == ""
    for wrong in ('reach_test = "test_example.py"\n', "reach_test = 3\n", 'reach_test = ""\n'):
        sources, problems = audit.sources_of(source + wrong)
        assert sources == [] and len(problems) == 1 and "reach_test" in problems[0], wrong


# --- The audit as it runs ------------------------------------------------------------------------


def run(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    entries: str,
    advisories: list[Any] | None,
    today: dt.date = dt.date(2026, 12, 26),
    locked: str = "0.33.1",
    reported: list[dict[str, Any]] | None = None,
    reach_test: str = "tests/unit/test_audit_list_exceptions.py",
) -> tuple[int, list[str]]:
    """The script's own `main` on a given day, with the database's report, the list and the
    two files given."""
    exceptions = tmp_path / "audit-exceptions.toml"
    exceptions.write_text(entries, encoding="utf-8")
    sources = tmp_path / "audit-sources.toml"
    sources.write_text(
        f'[[source]]\nrepository = "{REPOSITORY}"\npackages = ["example-certs"]\n'
        'reason = "It reads uploaded files, and lists its advisories only here."\n'
        + (f'reach_test = "{reach_test}"\n' if reach_test else ""),
        encoding="utf-8",
    )
    report = {
        "dependencies": [
            {"name": "example-certs", "version": locked, "vulns": []},
            {"name": "other", "version": "1.0.0", "vulns": reported or []},
        ]
    }

    def read(repository: str, **_given: Any) -> list[Any]:
        assert repository == REPOSITORY
        if advisories is None:
            raise audit.Unreadable("HTTP 403, after 3 tries")
        return advisories

    monkeypatch.setattr(audit, "EXCEPTIONS", exceptions)
    monkeypatch.setattr(audit, "SOURCES", sources)
    monkeypatch.setattr(audit, "audit", lambda: report)
    monkeypatch.setattr(audit, "advisory_list", read)
    monkeypatch.setattr(audit, "_today", lambda: today)
    code = audit.main()
    return code, capsys.readouterr().out.splitlines()


def written(
    expires: str = "2027-01-11",
    added: str | None = "2026-12-25",
    test: str | None = "tests/unit/test_audit_list_exceptions.py",
) -> str:
    """An entry as the file has one."""
    return (
        f'[[exception]]\nid = "{ADVISORY}"\npackage = "example-certs"\n'
        f'version = "0.33.1"\nexpires = {expires}\nreason = "{REASON}"\n'
        + ("" if added is None else f"added = {added}\n")
        + ("" if test is None else f'test = "{test}"\n')
    )


def fails(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith("FAIL")]


def test_the_audit_passes_with_an_entry_and_says_what_it_read_and_what_it_excused(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, lines = run(
        audit, monkeypatch, tmp_path, capsys, entries=written(), advisories=[listed()]
    )
    assert code == 0
    assert lines == [
        "Audited 2 locked packages.",
        f"READ      {WHERE}: 1 read, 1 against the locked example-certs 0.33.1, each judged "
        "against the dated exceptions.",
        f"EXCEPTED  {ADVISORY} in example-certs 0.33.1 (fixed in: >= 0.33.2), on {WHERE}: "
        "excepted until 2027-01-11.",
        "ok: no advisory without an exception, in the database or on a project's own list, "
        "and no exception that is stale or expired.",
    ]
    # The last day it holds.
    code, _lines = run(
        audit, monkeypatch, tmp_path, capsys, entries=written(), advisories=[listed()], today=ENDS
    )
    assert code == 0


def test_the_audit_fails_without_the_entry_past_its_end_date_and_once_it_no_longer_applies(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # No entry.
    code, lines = run(audit, monkeypatch, tmp_path, capsys, entries="", advisories=[listed()])
    assert code == 1
    assert fails(lines) == [
        f"FAIL      {ADVISORY} in example-certs 0.33.1 (fixed in: >= 0.33.2), on {WHERE}: "
        "no exception covers it."
    ]
    # The day after its end date.
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=written(),
        advisories=[listed()],
        today=ENDS + dt.timedelta(days=1),
    )
    assert code == 1
    assert fails(lines) == [
        f"FAIL      {ADVISORY} (example-certs 0.33.1): its exception expired on 2027-01-11. "
        "Fix the advisory, and remove the exception."
    ]
    assert not any(line.startswith(("EXCEPTED", "ok")) for line in lines)
    # The lock holds the fixed release: the entry no longer applies.
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=written(),
        advisories=[listed()],
        locked="0.33.2",
    )
    assert code == 1
    assert fails(lines) == [
        f"FAIL      {ADVISORY} (example-certs 0.33.1): the audit no longer reports it. "
        "Remove the exception."
    ]
    assert f"READ      {WHERE}: 1 read, none covers the locked example-certs 0.33.2." in lines


@pytest.mark.parametrize(
    ("entries", "source_test", "said"),
    [
        (written(added=None), "tests/unit/test_audit_list_exceptions.py", "must say the day"),
        (written(test=None), "tests/unit/test_audit_list_exceptions.py", "must say the day"),
        (
            written(test="tests/unit/test_audit_exceptions.py"),
            "tests/unit/test_audit_list_exceptions.py",
            "its test must be tests/unit/test_audit_list_exceptions.py",
        ),
        (
            written(expires="2027-01-24"),
            "tests/unit/test_audit_list_exceptions.py",
            "31 days after the advisory was published",
        ),
        (written(added="2026-12-27"), "tests/unit/test_audit_list_exceptions.py", "has not come"),
        (written(), "", "names no test that pins what the check runs"),
    ],
)
def test_the_audit_fails_on_an_entry_outside_the_owners_limit(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    entries: str,
    source_test: str,
    said: str,
) -> None:
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=entries,
        advisories=[listed()],
        reach_test=source_test,
    )
    assert code == 1
    [failed] = fails(lines)
    assert said in failed
    assert not any(line.startswith(("EXCEPTED", "ok")) for line in lines)


def test_the_audit_fails_on_an_entry_renewed_with_a_later_added_date(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Through the script's own `main`: the entry of 2026-12-25 written again on 2027-01-10
    with that day as `added` and an end 30 days after it. Under the rule as first built it
    passed."""
    renewed = written(added="2027-01-10", expires="2027-02-09")
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=renewed,
        advisories=[listed()],
        today=dt.date(2027, 1, 10),
    )
    assert code == 1
    assert fails(lines) == [
        f"FAIL      {ADVISORY} (example-certs 0.33.1): it ends 47 days after the advisory was "
        "published (2026-12-24 to 2027-02-09). An exception for an advisory on a project's "
        "own list ends no later than 30 days after the advisory is published there."
    ]
    assert not any(line.startswith(("EXCEPTED", "ok")) for line in lines)
    # And an advisory for which the list gives no published day.
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=written(),
        advisories=[listed(published_at=None)],
    )
    assert code == 1
    [failed] = fails(lines)
    assert "gives no day on which" in failed and "no exception can cover it" in failed


def test_a_source_whose_test_is_no_file_of_the_repository_fails_the_audit(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=written(test="tests/unit/test_that_is_not_there.py"),
        advisories=[listed()],
        reach_test="tests/unit/test_that_is_not_there.py",
    )
    assert code == 1
    assert fails(lines) == [
        f"FAIL      {WHERE}: its reach_test, tests/unit/test_that_is_not_there.py, is not a "
        "file of this repository."
    ]


def test_a_list_that_cannot_be_read_fails_the_audit_whatever_the_entries_say(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, lines = run(audit, monkeypatch, tmp_path, capsys, entries=written(), advisories=None)
    assert code == 1
    assert fails(lines)[0] == (
        f"FAIL      {WHERE} could not be read (HTTP 403, after 3 tries). The audit does not "
        "pass on a list it has not read."
    )
    assert not any(line.startswith(("READ", "EXCEPTED", "ok")) for line in lines)


def test_one_judging_covers_the_databases_findings_and_the_lists_together(
    audit: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An entry is stale only if neither the database nor a list reports its advisory, and
    each kind of finding needs an entry of its own. An entry for the database's finding
    needs neither of the list's two keys."""
    both = written() + (
        '[[exception]]\nid = "CVE-2026-000002"\npackage = "other"\nversion = "1.0.0"\n'
        f'expires = 2099-01-01\nreason = "{REASON}"\n'
    )
    reported = [{"id": "CVE-2026-000002", "aliases": [], "fix_versions": ["1.0.1"]}]
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=both,
        advisories=[listed()],
        reported=reported,
    )
    assert code == 0
    assert sum(line.startswith("EXCEPTED") for line in lines) == 2
    code, lines = run(
        audit,
        monkeypatch,
        tmp_path,
        capsys,
        entries=written(),
        advisories=[listed()],
        reported=reported,
    )
    assert code == 1
    assert fails(lines) == [
        "FAIL      CVE-2026-000002 in other 1.0.0 (fixed in: 1.0.1): no exception covers it."
    ]


# --- The two entries in the repository -----------------------------------------------------------

REACH_TEST = "tests/unit/test_certvalidator_reach.py"


def test_the_repositorys_entries_are_whole_and_inside_the_owners_limit(audit: ModuleType) -> None:
    entries, problems = audit.exceptions_of(audit.EXCEPTIONS.read_text(encoding="utf-8"))
    assert problems == []
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {audit.normal(p["name"]): p["version"] for p in lock["package"]}
    version = locked["pyhanko-certvalidator"]
    assert [(e.id, e.package, e.version, e.added, e.expires, e.test) for e in entries] == [
        ("GHSA-q24f-247g-vqxr", "pyhanko-certvalidator", version, ADDED, ENDS, REACH_TEST),
        ("GHSA-8pg6-j454-w5cw", "pyhanko-certvalidator", version, ADDED, ENDS, REACH_TEST),
    ]
    # 17 days: inside the 30. Each says which functions the advisory concerns.
    assert (ENDS - ADDED).days == 17
    assert "_find_crl_issuer" in entries[0].reason and "dns_tree_contains" in entries[1].reason
    # The list's source names the same test, and it is a file here.
    [source], problems = audit.sources_of(audit.SOURCES.read_text(encoding="utf-8"))
    assert problems == [] and source.reach_test == REACH_TEST
    assert (ROOT / REACH_TEST).is_file()


def test_the_two_advisories_as_listed_on_2026_12_24_are_covered_by_the_two_entries(
    audit: ModuleType,
) -> None:
    """The two as the list gives them (public facts: each ID, package and range), judged with
    the repository's own entries and source: excused through 2027-01-11, a failure from the
    next day, and stale entries the day the lock holds 0.33.2."""
    advisories = [
        listed("GHSA-q24f-247g-vqxr", "pyhanko-certvalidator"),
        listed("GHSA-8pg6-j454-w5cw", "pyhanko-certvalidator"),
    ]
    [pyhanko], _problems = audit.sources_of(audit.SOURCES.read_text(encoding="utf-8"))
    entries, _problems = audit.exceptions_of(audit.EXCEPTIONS.read_text(encoding="utf-8"))
    locked = {"pyhanko": "0.38.2", "pyhanko-certvalidator": "0.33.1"}
    findings, problems, judged = audit.list_findings(pyhanko, advisories, locked)
    assert problems == [] and judged == 2 and len(findings) == 2
    for day in (ADDED, ENDS):
        failed, excused = audit.judge(findings, entries, day)
        assert failed == [] and len(excused) == 2, day
    failed, excused = audit.judge(findings, entries, ENDS + dt.timedelta(days=1))
    assert excused == [] and len(failed) == 2 and all("expired on" in line for line in failed)
    fixed, _problems, _judged = audit.list_findings(
        pyhanko, advisories, locked | {"pyhanko-certvalidator": "0.33.2"}
    )
    failed, _excused = audit.judge(fixed, entries, dt.date(2027, 1, 7))
    assert len(failed) == 2 and all("no longer reports it" in line for line in failed)


def test_the_two_entries_end_eighteen_days_after_their_advisories_were_published(
    audit: ModuleType,
) -> None:
    """The two as the list gave their published instants on 2026-12-26 (public facts). Each
    entry ends 18 days after its advisory was published; the last day either could end is
    2027-01-23, whatever `added` says."""
    advisories = [
        listed("GHSA-q24f-247g-vqxr", "pyhanko-certvalidator", published_at="2026-12-24T23:02:57Z"),
        listed("GHSA-8pg6-j454-w5cw", "pyhanko-certvalidator", published_at="2026-12-24T23:04:23Z"),
    ]
    [pyhanko], _problems = audit.sources_of(audit.SOURCES.read_text(encoding="utf-8"))
    entries, _problems = audit.exceptions_of(audit.EXCEPTIONS.read_text(encoding="utf-8"))
    locked = {"pyhanko": "0.38.2", "pyhanko-certvalidator": "0.33.1"}
    findings, problems, _judged = audit.list_findings(pyhanko, advisories, locked)
    assert problems == []
    assert [finding.published for finding in findings] == [PUBLISHED, PUBLISHED]
    assert [(e.expires - PUBLISHED).days for e in entries] == [18, 18]
    failed, excused = audit.judge(findings, entries, ENDS)
    assert failed == [] and len(excused) == 2
    # The same two entries written again with a later `added` and a later end: refused.
    again = [
        audit.Exception_(
            id=e.id,
            package=e.package,
            version=e.version,
            expires=dt.date(2027, 1, 24),
            reason=e.reason,
            added=dt.date(2027, 1, 11),
            test=e.test,
        )
        for e in entries
    ]
    failed, excused = audit.judge(findings, again, dt.date(2027, 1, 11))
    assert excused == [] and len(failed) == 2
    assert all("31 days after the advisory was published" in line for line in failed)
