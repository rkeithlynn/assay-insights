"""The dependency audit reads a project's own advisory list (owner, 2026-12-02;
`scripts/audit_dependencies.py`, `audit-sources.toml`).

`pyHanko` publishes its advisories only on its own repository: PyPI's, OSV's and GitHub's
global databases list none of them, so pip-audit cannot see them. The owner's decision:

- the audit reads that list, and fails on an advisory whose range covers the locked version;
- **if the list cannot be read, the audit fails**;
- only the token CI already has for GitHub, and no AWS credentials in CI.

`pyHanko` reads untrusted input. Until 2026-12-25 no dated exception covered an advisory
on its list: it was fixed at once, or the package was not used.

**That rule was replaced by the owner's decision of 2026-12-25.** Why: two advisories of
2026-12-24 cover the locked `pyhanko-certvalidator`, both about validating a certificate
(its revocation lists, its name constraints), which the signature check does not do; a test
runs the check on the made-up signed files and fails if any of that code runs
(`test_certvalidator_reach.py`); and the fix was a day old, and the owner keeps the
two-week rule. Since then a dated exception may cover an advisory on the list, with the
owner's limit: the entry says the day it was added, and it names the test that pins what
the check runs. An entry without either fails the audit (`test_audit_list_exceptions.py`).
**It ends no later than 30 days after the advisory was published, as the list gives that
day** (owner, 2026-12-26; until then the days were counted from the entry's own `added`).

No test here asks GitHub anything: the judging is a function of the list as it was read and
of the locked versions, and the reading is given a stand-in.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tomllib
import urllib.error
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit_dependencies.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
REPOSITORY = "example-owner/example-signing"
LOCKED = {"example-signing": "0.38.2", "example-certs": "0.33.0", "other": "1.0.0"}


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_dependencies_lists", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_dependencies_lists"] = module
    spec.loader.exec_module(module)
    return module


def source(audit: ModuleType, *packages: str) -> Any:
    return audit.Source(REPOSITORY, packages or ("example-signing", "example-certs"))


def advisory(
    name: str = "GHSA-aaaa-bbbb-cccc",
    *affected: tuple[str, str, str],
    state: str = "published",
    withdrawn_at: str | None = None,
    ecosystem: str = "pip",
) -> dict[str, Any]:
    """An entry as the list gives one: the keys the audit reads, and some it does not."""
    entries = affected or (("example-signing", "<= 0.38.1", ">= 0.38.2"),)
    return {
        "ghsa_id": name,
        "cve_id": None,
        "summary": "made up",
        "severity": "high",
        "state": state,
        "published_at": "2026-11-19T00:00:00Z",
        "withdrawn_at": withdrawn_at,
        "vulnerabilities": [
            {
                "package": {"ecosystem": ecosystem, "name": package},
                "vulnerable_version_range": written,
                "patched_versions": patched,
                "vulnerable_functions": [],
            }
            for package, written, patched in entries
        ],
    }


# --- A range of versions, as the list writes one --------------------------------------------------


@pytest.mark.parametrize(
    ("version", "written", "inside"),
    [
        ("0.38.1", "<= 0.38.1", True),
        ("0.38.2", "<= 0.38.1", False),
        ("0.38.2", "<=0.38.1", False),
        ("0.38.1", "<=0.38.1", True),
        ("0.33.0", "< 0.33.0", False),
        ("0.32.9", "< 0.33.0", True),
        ("1.1.0", ">= 1.0, < 1.2", True),
        ("1.2.0", ">= 1.0, < 1.2", False),
        ("0.9.0", ">= 1.0, < 1.2", False),
        ("1.2.3", "= 1.2.3", True),
        ("1.2.4", "= 1.2.3", False),
        ("2.0.0", "> 1.0", True),
        # A release candidate of the fixed version is not the fixed version.
        ("0.38.2rc1", "<= 0.38.1", False),
        ("0.38.2rc1", "< 0.38.2", True),
        ("0.38.1.post1", "<= 0.38.1", False),
    ],
)
def test_a_version_is_inside_a_range_or_it_is_not(
    audit: ModuleType, version: str, written: str, inside: bool
) -> None:
    assert audit.in_range(version, written) is inside


@pytest.mark.parametrize(
    "written",
    [None, "", "   ", 5, [], "all versions", "~> 0.38", "<= ", "0.38.1", "<= 0.38.1 or 1.0", "*"],
)
def test_a_range_that_cannot_be_read_is_never_taken_for_not_inside(
    audit: ModuleType, written: object
) -> None:
    with pytest.raises(audit.Unreadable):
        audit.in_range("0.38.2", written)


def test_a_locked_version_that_cannot_be_read_is_unreadable_too(audit: ModuleType) -> None:
    with pytest.raises(audit.Unreadable):
        audit.in_range("not a version", "<= 0.38.1")


# --- Judging a list -------------------------------------------------------------------------------


def test_an_advisory_whose_range_covers_the_locked_version_fails(audit: ModuleType) -> None:
    problems, judged = audit.judge_list(
        source(audit), [advisory()], LOCKED | {"example-signing": "0.38.1"}
    )
    assert judged == 1
    # Approved by the owner on 2026-12-25: an entry can now cover such an advisory, so the
    # line no longer says that none can.
    assert problems == [
        "GHSA-aaaa-bbbb-cccc in example-signing 0.38.1 (fixed in: >= 0.38.2), on "
        f"{REPOSITORY}'s own advisory list: no exception covers it."
    ]


def test_an_advisory_fixed_at_or_before_the_locked_version_passes(audit: ModuleType) -> None:
    listed = [
        advisory("GHSA-aaaa-bbbb-0001"),
        advisory("GHSA-aaaa-bbbb-0002", ("example-certs", "<=0.32.1", ">=0.33.0")),
        advisory(
            "GHSA-aaaa-bbbb-0003",
            ("Example_Signing", "<=0.37.0", ">=0.38.0"),
            ("example-certs", "<= 0.32.1", ">= 0.33.0"),
        ),
    ]
    assert audit.judge_list(source(audit), listed, LOCKED) == ([], 3)


def test_the_package_is_found_under_any_spelling_of_its_name(audit: ModuleType) -> None:
    """The list writes one package's name in two ways; PyPI compares names without case,
    and with `-`, `_` and `.` alike."""
    for spelling in ("Example-Signing", "example_signing", "EXAMPLE.SIGNING"):
        listed = [advisory("GHSA-aaaa-bbbb-0001", (spelling, "<= 0.38.2", ">= 0.38.3"))]
        problems, _judged = audit.judge_list(source(audit), listed, LOCKED)
        assert len(problems) == 1 and "example-signing 0.38.2" in problems[0], spelling


def test_every_package_an_advisory_names_is_judged_not_only_the_first(audit: ModuleType) -> None:
    listed = [
        advisory(
            "GHSA-aaaa-bbbb-0001",
            ("example-signing", "<= 0.37.0", ">= 0.38.0"),
            ("example-certs", "<= 0.33.0", ">= 0.33.1"),
        )
    ]
    problems, _judged = audit.judge_list(source(audit), listed, LOCKED)
    assert len(problems) == 1 and "example-certs 0.33.0" in problems[0]


def test_a_locked_package_the_source_does_not_name_is_judged_all_the_same(
    audit: ModuleType,
) -> None:
    """The list is about whatever it says it is about: an advisory there against any locked
    package fails, named in `audit-sources.toml` or not."""
    listed = [advisory("GHSA-aaaa-bbbb-0001", ("other", "<= 1.0.0", ">= 1.0.1"))]
    problems, _judged = audit.judge_list(source(audit), listed, LOCKED)
    assert len(problems) == 1 and "other 1.0.0" in problems[0]


def test_an_advisory_with_no_fix_yet_says_so(audit: ModuleType) -> None:
    for patched in (None, "", "  "):
        listed = [advisory("GHSA-aaaa-bbbb-0001", ("example-signing", "<= 0.38.2", patched))]  # type: ignore[arg-type]
        [problem] = audit.judge_list(source(audit), listed, LOCKED)[0]
        assert "(fixed in: none yet)" in problem


def test_what_is_not_an_advisory_in_effect_is_passed_over(audit: ModuleType) -> None:
    covering = ("example-signing", "<= 0.38.2", ">= 0.38.3")
    listed = [
        advisory("GHSA-aaaa-bbbb-0001", covering, withdrawn_at="2026-11-20T00:00:00Z"),
        advisory("GHSA-aaaa-bbbb-0002", covering, state="draft"),
        advisory("GHSA-aaaa-bbbb-0003", covering, state="triage"),
        advisory("GHSA-aaaa-bbbb-0004", covering, state="closed"),
        # Another ecosystem's package of the same name is not ours.
        advisory("GHSA-aaaa-bbbb-0005", covering, ecosystem="npm"),
        # A package the lock does not hold.
        advisory("GHSA-aaaa-bbbb-0006", ("not-locked", "<= 9", ">= 10")),
    ]
    assert audit.judge_list(source(audit), listed, LOCKED) == ([], 2)


@pytest.mark.parametrize(
    ("broken", "said"),
    [
        ({"vulnerabilities": []}, "it names no package"),
        ({"vulnerabilities": None}, "it names no package"),
        ({"vulnerabilities": ["x"]}, "it names no package"),
        ({"vulnerabilities": [{"package": None}]}, "it names no package"),
        ({"vulnerabilities": [{"package": {"ecosystem": "pip"}}]}, "it names no package"),
        ({"state": None}, "it does not say whether it is published"),
        (
            {
                "vulnerabilities": [
                    {
                        "package": {"ecosystem": "pip", "name": "example-signing"},
                        "vulnerable_version_range": None,
                    }
                ]
            },
            "it gives no range of versions",
        ),
        (
            {
                "vulnerabilities": [
                    {
                        "package": {"ecosystem": "pip", "name": "example-signing"},
                        "vulnerable_version_range": "every version",
                    }
                ]
            },
            "its range of versions cannot be read ('every version')",
        ),
    ],
)
def test_an_entry_that_cannot_be_judged_fails_the_audit(
    audit: ModuleType, broken: dict[str, Any], said: str
) -> None:
    listed = [advisory("GHSA-aaaa-bbbb-0001") | broken]
    problems, judged = audit.judge_list(source(audit), listed, LOCKED)
    assert judged == 0
    assert problems == [
        f"{REPOSITORY}'s own advisory list: GHSA-aaaa-bbbb-0001 could not be judged: {said}."
    ]


def test_a_list_that_is_not_a_list_or_an_entry_with_no_id_fails_the_audit(
    audit: ModuleType,
) -> None:
    for answer in ({"message": "Not Found"}, None, "rate limited", 7):
        problems, judged = audit.judge_list(source(audit), answer, LOCKED)
        assert judged == 0
        assert problems == [
            f"{REPOSITORY}'s own advisory list could not be read: it is not a list."
        ]
    for entry in ("x", {}, {"ghsa_id": ""}, {"ghsa_id": 5}):
        problems, _judged = audit.judge_list(source(audit), [entry], LOCKED)
        assert problems == [
            f"{REPOSITORY}'s own advisory list could not be read: an entry has no ID."
        ]


def test_a_source_that_names_a_package_the_lock_does_not_hold_fails(audit: ModuleType) -> None:
    problems, judged = audit.judge_list(source(audit, "example-signing", "gone"), [], LOCKED)
    assert judged == 0
    assert problems == [
        f"{REPOSITORY}'s own advisory list: `gone` is not a locked package. Correct the "
        "source, or remove it."
    ]


def test_an_exception_excuses_an_advisory_on_a_projects_own_list_only_through_the_one_judging(
    audit: ModuleType,
) -> None:
    """Until 2026-12-25 the two were never joined: no exception covered an advisory on a
    project's own list. The owner's decision of that day joins them in one place: what the
    lists report is judged with what pip-audit reports, against the same dated exceptions."""
    date = __import__("datetime").date
    source_text = SCRIPT.read_text(encoding="utf-8")
    main = source_text[source_text.index("def main() -> int:") :]
    assert "unread, said, listed = audit_lists(locked)" in main and "problems += unread" in main
    assert "judge([*findings, *listed], exceptions," in main
    pinned = audit.Source(REPOSITORY, ("example-signing",), "tests/unit/test_example.py")
    found, problems, _judged = audit.list_findings(
        pinned, [advisory()], LOCKED | {"example-signing": "0.38.1"}
    )
    assert problems == []
    entry = audit.Exception_(
        id="GHSA-aaaa-bbbb-cccc",
        package="example-signing",
        version="0.38.1",
        # 30 days after the made-up advisory was published (2026-11-19): the last day such
        # an entry may end (owner, 2026-12-26; it ended on 2026-12-20 until then).
        expires=date(2026, 12, 19),
        reason="The check does not run the code this advisory concerns: a test holds it.",
        added=date(2026, 12, 3),
        test="tests/unit/test_example.py",
    )
    failed, excused = audit.judge(found, [entry], date(2026, 12, 3))
    assert failed == [] and len(excused) == 1 and "excepted until 2026-12-19" in excused[0]
    # An exception that names such an advisory when the list does not report it is itself a
    # failure: the entry is stale.
    stale = audit.Exception_(
        id="GHSA-aaaa-bbbb-cccc",
        package="example-signing",
        version="0.38.1",
        expires=__import__("datetime").date(2099, 1, 1),
        reason="An attempt to excuse an advisory on a project's own list.",
    )
    failed, excused = audit.judge([], [stale], __import__("datetime").date(2026, 12, 3))
    assert excused == [] and len(failed) == 1 and "no longer reports it" in failed[0]


# --- Reading a list -------------------------------------------------------------------------------


class Pages:
    """A stand-in for GitHub: the pages it answers with, or the errors it raises first."""

    def __init__(self, *answers: object) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, str | None]] = []

    def __call__(self, url: str, token: str | None) -> object:
        self.asked.append((url, token))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def http_error(code: int) -> urllib.error.HTTPError:
    body = io.BytesIO(b'{"message": "a body that is never printed"}')
    return urllib.error.HTTPError("https://example.invalid", code, "refused", {}, body)  # type: ignore[arg-type]


def test_the_list_is_read_from_the_repositorys_own_address_with_the_token(
    audit: ModuleType,
) -> None:
    pages = Pages([advisory()])
    found = audit.advisory_list(REPOSITORY, get=pages, token="made-up-token")
    assert found == [advisory()]
    [(url, token)] = pages.asked
    assert url == (
        f"https://api.github.com/repos/{REPOSITORY}/security-advisories?per_page=100&page=1"
    )
    assert token == "made-up-token"


def test_a_long_list_is_read_page_by_page_to_its_end(audit: ModuleType) -> None:
    full = [advisory(f"GHSA-aaaa-bbbb-{n:04d}") for n in range(100)]
    pages = Pages(full, full, [advisory("GHSA-aaaa-bbbb-last")])
    found = audit.advisory_list(REPOSITORY, get=pages)
    assert len(found) == 201
    assert [url.rsplit("=", 1)[1] for url, _token in pages.asked] == ["1", "2", "3"]
    # A list longer than the audit reads is not half read.
    endless = Pages(*([full] * audit.MAX_PAGES))
    with pytest.raises(audit.Unreadable, match="more than 1000 entries"):
        audit.advisory_list(REPOSITORY, get=endless)


def test_a_failed_read_is_tried_again_and_then_fails_the_audit(audit: ModuleType) -> None:
    waits: list[float] = []
    once = Pages(http_error(502), [advisory()])
    assert audit.advisory_list(REPOSITORY, get=once, sleep=waits.append) == [advisory()]
    assert waits == [2.0]
    for failure, said in (
        (http_error(403), "HTTP 403, after 3 tries"),
        (http_error(429), "HTTP 429, after 3 tries"),
        (http_error(404), "HTTP 404, after 3 tries"),
        (TimeoutError(), "TimeoutError, after 3 tries"),
        (urllib.error.URLError("no route"), "URLError, after 3 tries"),
        (ValueError("not JSON"), "ValueError, after 3 tries"),
    ):
        waits.clear()
        never = Pages(failure, failure, failure)
        with pytest.raises(audit.Unreadable) as caught:
            audit.advisory_list(REPOSITORY, get=never, sleep=waits.append)
        assert str(caught.value) == said
        assert len(never.asked) == 3 and waits == [2.0, 5.0]
        # What the service answered is named by its kind: its words are not repeated.
        assert "never printed" not in str(caught.value)


def test_an_answer_that_is_not_a_list_is_unreadable(audit: ModuleType) -> None:
    for answer in ({"message": "API rate limit exceeded"}, None, "x"):
        with pytest.raises(audit.Unreadable, match="the answer is not a list"):
            audit.advisory_list(REPOSITORY, get=Pages(answer))


def test_only_a_repository_written_as_owner_and_name_is_ever_asked_for(
    audit: ModuleType,
) -> None:
    for written in (
        "",
        "pyHanko",
        "owner/name/more",
        "owner/name?x=1",
        "../../orgs/x",
        "owner/na me",
        "https://example.invalid/x",
        "owner/name#",
    ):
        pages = Pages([])
        with pytest.raises(audit.Unreadable, match="owner/name"):
            audit.advisory_list(written, get=pages)
        assert pages.asked == []


def test_a_list_that_cannot_be_read_fails_the_whole_audit_and_is_never_a_pass(
    audit: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sources = tmp_path / "audit-sources.toml"
    sources.write_text(
        f'[[source]]\nrepository = "{REPOSITORY}"\npackages = ["example-signing"]\n'
        'reason = "It reads uploaded files, and lists its advisories only here."\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(audit, "SOURCES", sources)

    def unreadable(repository: str) -> list[object]:
        raise audit.Unreadable("HTTP 403, after 3 tries")

    problems, said, found = audit.audit_lists(LOCKED, read=unreadable)
    assert said == [] and found == []
    assert problems == [
        f"{REPOSITORY}'s own advisory list could not be read (HTTP 403, after 3 tries). "
        "The audit does not pass on a list it has not read."
    ]
    # Read, with nothing against the locked version: said, and no problem.
    problems, said, found = audit.audit_lists(LOCKED, read=lambda repository: [advisory()])
    assert problems == [] and found == []
    assert said == [
        f"{REPOSITORY}'s own advisory list: 1 read, none covers the locked example-signing 0.38.2."
    ]
    # Read, with an advisory against it (approved by the owner on 2026-12-25): it is what
    # the list reports against the lock, to be judged against the dated exceptions with what
    # pip-audit reports. With no entry it fails.
    covering = [advisory("GHSA-aaaa-bbbb-0001", ("example-signing", "<= 0.38.2", ">= 0.38.3"))]
    problems, said, found = audit.audit_lists(LOCKED, read=lambda repository: covering)
    assert problems == []
    assert [finding.id for finding in found] == ["GHSA-aaaa-bbbb-0001"]
    assert said == [
        f"{REPOSITORY}'s own advisory list: 1 read, 1 against the locked example-signing "
        "0.38.2, each judged against the dated exceptions."
    ]
    [failed] = audit.judge(found, [], __import__("datetime").date(2026, 12, 25))[0]
    assert failed.startswith("GHSA-aaaa-bbbb-0001") and failed.endswith("no exception covers it.")


# --- The file -------------------------------------------------------------------------------------


def test_a_source_without_what_it_must_have_is_a_failure(audit: ModuleType) -> None:
    good = (
        '[[source]]\nrepository = "owner/name"\npackages = ["a-package"]\n'
        'reason = "It reads uploaded files, and lists its advisories only here."\n'
    )
    found, problems = audit.sources_of(good)
    assert problems == [] and found == [audit.Source("owner/name", ("a-package",))]
    for broken in (
        good.replace('repository = "owner/name"', 'repository = "name"'),
        good.replace('packages = ["a-package"]', "packages = []"),
        good.replace('packages = ["a-package"]', 'packages = "a-package"'),
        good.replace("It reads uploaded files, and lists its advisories only here.", "Because."),
        good + 'extra = "x"\n',
        '[[source]]\nrepository = "owner/name"\n',
    ):
        found, problems = audit.sources_of(broken)
        assert found == [] and len(problems) == 1, broken
    found, problems = audit.sources_of(good + good)
    assert problems == ["owner/name: it is listed twice"]
    assert audit.sources_of("[[source")[1][0].startswith("audit-sources.toml cannot be read")
    assert audit.sources_of("")[0] == []


def test_the_sources_in_the_repository_name_pyhanko_and_packages_the_lock_holds(
    audit: ModuleType,
) -> None:
    found, problems = audit.sources_of(audit.SOURCES.read_text(encoding="utf-8"))
    assert problems == []
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {audit.normal(p["name"]): p["version"] for p in lock["package"]}
    [pyhanko] = found
    assert pyhanko.repository == "MatthiasValvekens/pyHanko"
    assert pyhanko.packages == ("pyhanko", "pyhanko-certvalidator")
    for name in pyhanko.packages:
        assert name in locked, name
    # The versions the owner's condition was checked against on 2026-12-03; 0.33.1 since
    # 2026-12-12.
    assert locked["pyhanko"] == "0.38.2" and locked["pyhanko-certvalidator"] == "0.33.1"


def test_the_list_as_it_read_on_2026_12_03_passes_at_the_locked_versions_and_not_below(
    audit: ModuleType,
) -> None:
    """The nine advisories on pyHanko's own list as read on 2026-12-03 (public facts: each ID,
    package and range), judged as the audit judges them. None covers the locked versions; the
    release before the locked one is covered by the advisory the owner named."""
    listed = [
        advisory("GHSA-w7fh-vvfp-fggg", ("pyhanko", "<=0.38.0", ">=0.38.1")),
        advisory("GHSA-2gpw-4g6f-fwm2", ("pyHanko", "<= 0.38.0", ">= 0.38.1")),
        advisory("GHSA-639c-rx63-qgmx", ("pyhanko", "<= 0.38.1", ">=0.38.2")),
        advisory("GHSA-jwpv-5xfq-39jq", ("pyhanko", "<=0.37.0", ">=0.38.0")),
        advisory("GHSA-cmqx-pgqj-365f", ("pyhanko-certvalidator", "<=0.32.1", ">=0.33.0")),
        advisory(
            "GHSA-xwjg-jj2x-8xp3",
            ("pyhanko", "<=0.37.0", ">=0.38.0"),
            ("pyhanko-certvalidator", "<=0.32.1", ">=0.33.0"),
        ),
        advisory("GHSA-645q-4pcj-hw38", ("pyHanko", "<=0.37.0", ">=0.38.0")),
        advisory("GHSA-97fq-v55v-9vg9", ("pyhanko-certvalidator", "<= 0.32.0", ">= 0.32.1")),
        advisory("GHSA-pgw3-hgpw-27xc", ("pyhanko", "<=0.36.1", ">=0.36.2")),
    ]
    pyhanko = audit.Source("MatthiasValvekens/pyHanko", ("pyhanko", "pyhanko-certvalidator"))
    locked = {"pyhanko": "0.38.2", "pyhanko-certvalidator": "0.33.0"}
    assert audit.judge_list(pyhanko, listed, locked) == ([], 9)
    problems, _judged = audit.judge_list(pyhanko, listed, locked | {"pyhanko": "0.38.1"})
    assert [p.split(" ")[0] for p in problems] == ["GHSA-639c-rx63-qgmx"]
    problems, _judged = audit.judge_list(
        pyhanko, listed, locked | {"pyhanko-certvalidator": "0.32.1"}
    )
    assert [p.split(" ")[0] for p in problems] == ["GHSA-cmqx-pgqj-365f", "GHSA-xwjg-jj2x-8xp3"]


# --- CI, and what the script may send -------------------------------------------------------------


def test_ci_gives_the_audit_the_jobs_own_token_and_nothing_else() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    step = workflow.split("- name: Dependency audit\n", 1)[1].split("- name:", 1)[0]
    assert "uv run scripts/audit_dependencies.py" in step
    env = step.split("env:\n", 1)[1]
    lines = [line.strip() for line in env.splitlines() if line.strip() and "#" not in line]
    # The token every job is given for its own repository, and no stored secret.
    assert lines == ["GITHUB_TOKEN: ${{ github.token }}"]
    assert "secrets." not in workflow
    # The job may read the repository and nothing more: the token can write nothing.
    assert "permissions:\n  contents: read\n" in workflow
    assert workflow.count("github.token") == 1


def test_the_script_sends_its_one_token_to_one_address_and_has_no_other_credential(
    audit: ModuleType,
) -> None:
    source_text = SCRIPT.read_text(encoding="utf-8")
    assert audit.TOKEN_VARIABLE == "GITHUB_TOKEN"
    assert source_text.count("os.environ") == 1 and "os.environ.get(TOKEN_VARIABLE)" in source_text
    assert audit.ADVISORY_LIST == "https://api.github.com/repos/{repository}/security-advisories"
    assert source_text.count("urlopen(") == 1 and source_text.count("https://") == 1
    for forbidden in ("boto3", "AWS_", "aws ", "password", "secret", "http://"):
        assert forbidden not in source_text, forbidden
    # The token is never printed and never put in a message.
    for line in source_text.splitlines():
        if "print(" in line or "Unreadable(" in line or "sys.stderr" in line:
            assert "token" not in line.lower(), line


def test_the_token_goes_in_one_header_and_an_absent_token_sends_none(
    audit: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []

    class Reply:
        def __enter__(self) -> Reply:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return b"[]"

    def urlopen(request: Any, timeout: float) -> Reply:
        seen.append((request.full_url, dict(request.header_items()), timeout))
        return Reply()

    monkeypatch.setattr(audit.urllib.request, "urlopen", urlopen)
    assert audit._get("https://api.github.com/repos/o/n/security-advisories", "made-up") == []
    assert audit._get("https://api.github.com/repos/o/n/security-advisories", None) == []
    (_url, with_token, timeout), (_url2, without, _timeout) = seen
    assert with_token["Authorization"] == "Bearer made-up" and timeout == audit.TIMEOUT_SECONDS
    assert "Authorization" not in without
    # A generic client name: nothing of the project or its owner.
    assert without["User-agent"] == "dependency-audit"
    monkeypatch.setenv("GITHUB_TOKEN", "")
    assert audit._token() is None
    monkeypatch.setenv("GITHUB_TOKEN", "made-up")
    assert audit._token() == "made-up"
