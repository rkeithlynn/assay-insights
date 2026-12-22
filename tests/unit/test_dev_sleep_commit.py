"""`dev_sleep.py sleep` and `wake` say first which commit the folder is at (owner,
2026-12-21, after three wakes begun on the wrong commit in one day).

Both run `pulumi up` on the folder as it stands. The first line printed, before the
preview, is the commit and its subject; a second line follows only if tracked files other
than the stack's config differ from that commit.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "dev_sleep.py"
CONFIG = "infra/Pulumi.dev.yaml"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dev_sleep_commit", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["dev_sleep_commit"] = module
    spec.loader.exec_module(module)
    return module


def git(head: str | None, branch: str | None = "HEAD", status: str | None = ""):  # type: ignore[no-untyped-def]
    answers = {"log": head, "rev-parse": branch, "status": status}

    def answer(*args: str) -> str | None:
        return answers[args[0]]

    return answer


def test_the_line_is_the_commit_and_its_subject(script: ModuleType) -> None:
    lines = script.commit_lines(git("e483a6f\tAsk: one of two fixed texts (4e applied)\n"), CONFIG)
    assert lines == ["Commit e483a6f (detached): Ask: one of two fixed texts (4e applied)"]


def test_a_branch_is_named_and_a_subject_with_a_tab_is_kept_whole(script: ModuleType) -> None:
    lines = script.commit_lines(git("abc1234\tA subject\twith a tab\n", "head-11\n"), CONFIG)
    assert lines == ["Commit abc1234 (branch head-11): A subject\twith a tab"]


def test_the_sleep_line_of_the_stack_config_is_not_a_difference(script: ModuleType) -> None:
    """Asleep, that one file differs from its commit by the line this script wrote."""
    lines = script.commit_lines(git("abc1234\tA subject\n", status=f" M {CONFIG}\n"), CONFIG)
    assert len(lines) == 1


def test_other_changed_tracked_files_are_said_on_a_second_line(script: ModuleType) -> None:
    status = f" M {CONFIG}\n M api/assay_api/query.py\nM  infra/assay_infra/auth.py\n"
    lines = script.commit_lines(git("abc1234\tA subject\n", status=status), CONFIG)
    assert lines[0] == "Commit abc1234 (detached): A subject"
    assert lines[1].strip().startswith("2 tracked files in this folder differ from that commit")
    assert "api/assay_api/query.py" in lines[1] and "infra/assay_infra/auth.py" in lines[1]
    assert CONFIG not in lines[1]


def test_many_changed_files_are_counted_and_five_are_named(script: ModuleType) -> None:
    status = "".join(f" M file-{n}.py\n" for n in range(9))
    [_, second] = script.commit_lines(git("abc1234\tA subject\n", status=status), CONFIG)
    assert second.strip().startswith("9 tracked files")
    assert second.count("file-") == 5 and second.endswith("...")


def test_a_folder_git_cannot_read_says_so_and_claims_no_commit(script: ModuleType) -> None:
    [line] = script.commit_lines(git(None), CONFIG)
    assert line.startswith("Commit: could not be read")
    lines = script.commit_lines(git("abc1234\tA subject\n", status=None), CONFIG)
    assert lines[1].strip() == "Whether the folder differs from that commit could not be read."


@pytest.mark.parametrize("command", ["sleep", "wake"])
def test_the_commit_is_the_first_thing_said_before_anything_is_done(
    script: ModuleType,
    command: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    done: list[str] = []

    def stand_in(stack: str, tools: object, path: Path, say: object) -> int:
        done.append(capsys.readouterr().out)
        return 0

    monkeypatch.setattr(
        script, "commit_lines", lambda config: [f"Commit abc1234 (detached): {config}"]
    )
    monkeypatch.setitem(script.COMMANDS, command, stand_in)
    monkeypatch.setattr(sys, "argv", ["dev_sleep.py", command])
    assert script.main() == 0
    # What had been printed when the command began: the commit line, and nothing before it.
    assert done == [f"Commit abc1234 (detached): {CONFIG}\n"]


def test_status_deploys_nothing_and_prints_no_commit(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def never(config: str) -> list[str]:
        raise AssertionError("status does not deploy")

    monkeypatch.setattr(script, "commit_lines", never)
    monkeypatch.setitem(script.COMMANDS, "status", lambda *a: 0)
    monkeypatch.setattr(sys, "argv", ["dev_sleep.py", "status"])
    assert script.main() == 0
    assert capsys.readouterr().out == ""


def test_every_command_that_runs_the_update_says_its_commit(script: ModuleType) -> None:
    """`sleep` and `wake` are the commands that call `change`, which runs `pulumi up`."""
    import inspect

    deploying = {
        name for name, command in script.COMMANDS.items() if "change(" in inspect.getsource(command)
    }
    assert deploying == set(script.DEPLOYING) == {"sleep", "wake"}


def test_the_real_reading_names_this_checkouts_own_commit(script: ModuleType) -> None:
    """Against the real git, in this checkout: one line, in the form the tests above hold."""
    lines = script.commit_lines()
    assert lines and lines[0].startswith("Commit ")
