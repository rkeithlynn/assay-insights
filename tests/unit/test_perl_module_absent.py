"""No image holds the Perl module Module::Load (owner, 2026-12-18).

CVE-2026-151128 and CVE-2026-151129 are critical findings in that module. They are accepted
in `image-scan-acceptances.toml` for one reason: no image holds the module, and nothing in any
image runs Perl. The first half of that reason is held here and in the scan, so that a base
image or a dependency that brings the module in fails the day it arrives:

- here, for every image the project builds, in CI's `python` job on every push (the Docker
  tests cannot be skipped there: `ASSAY_REQUIRE_IMAGE_TESTS=1`);
- in `scripts/scan_images.py`, for every image it scans (the three pinned bases and the eleven
  built images), in the scheduled Advisories workflow every day.

The search reads an image's files from a container that is created and never started
(`docker export`), so it needs no program inside the image. Where the image has a perl, perl
is asked as well.

The Docker tests skip without Docker, except in CI.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import subprocess
import sys
import tarfile
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.unit.test_migrate_image import REQUIRED, _docker_available

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "scan_images.py"

requires_docker = pytest.mark.skipif(
    not REQUIRED and not _docker_available(), reason="Docker is not available"
)

DECLARES = b"package Module::Load;\nuse strict;\n1;\n"


@pytest.fixture(scope="module")
def scan() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scan_images_perl_module", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def image_files(files: Mapping[str, bytes | None]) -> io.BytesIO:
    """A tar stream as `docker export` gives it: a path, and its content (None: a directory)."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            if content is None:
                member.type = tarfile.DIRTYPE
                archive.addfile(member)
            else:
                member.size = len(content)
                member.mode = 0o755
                archive.addfile(member, io.BytesIO(content))
    stream.seek(0)
    return stream


# --- The search itself ---------------------------------------------------------------------------


def test_the_module_and_its_file_are_these(scan: ModuleType) -> None:
    assert scan.PERL_MODULE == "Module::Load"
    assert scan.PERL_MODULE_FILE == "Module/Load.pm"


@pytest.mark.parametrize(
    "path",
    [
        "usr/share/perl/5.40.1/Module/Load.pm",
        "usr/local/share/perl/5.40.1/Module/Load.pm",
        "./opt/vendored/lib/Module/Load.pm",
        "Module/Load.pm",
    ],
)
def test_the_modules_own_file_is_found_wherever_it_lies(scan: ModuleType, path: str) -> None:
    """Whatever the file holds: its name alone is enough."""
    held, _ = scan.perl_module_in(image_files({"usr/bin/true": b"\x7fELF", path: b"1;\n"}))
    assert held == [path.removeprefix("./")]


def test_a_perl_file_that_declares_the_module_is_found_under_any_name(scan: ModuleType) -> None:
    files = {
        "usr/share/perl5/Bundled.pm": b"package Other;\n1;\n" + DECLARES,
        "usr/share/perl5/Indented.pm": b"  package   Module::Load ;\n1;\n",
    }
    held, _ = scan.perl_module_in(image_files(files))
    assert held == ["usr/share/perl5/Bundled.pm", "usr/share/perl5/Indented.pm"]


def test_another_module_is_not_taken_for_it(scan: ModuleType) -> None:
    """Module::Load::Conditional is a module of its own, and so is one that only uses or
    mentions Module::Load; a file that is no Perl module is not read."""
    files = {
        "usr/share/perl/5.40.1/Module/Load/Conditional.pm": (
            b"package Module::Load::Conditional;\nuse Module::Load;\n1;\n"
        ),
        "usr/share/perl/5.40.1/Module/Loaded.pm": b"package Module::Loaded;\n1;\n",
        "usr/share/perl5/Mentions.pm": b"package Mentions;\n# package Module::Load;\n1;\n",
        "usr/share/perl5/Text.pm": b'package Text;\nmy $s = "package Module::Load;";\n1;\n',
        "usr/share/doc/notes.txt": DECLARES,
        "usr/lib/python3/Load.pm.py": DECLARES,
        "usr/share/perl5/Module": None,
    }
    assert scan.perl_module_in(image_files(files)) == ([], False)


def test_a_perl_source_file_over_the_limit_is_not_read_but_the_named_file_always_counts(
    scan: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan, "MAX_PERL_SOURCE_BYTES", 8)
    files = {"usr/share/perl5/Big.pm": DECLARES, "usr/share/perl5/Module/Load.pm": DECLARES}
    held, _ = scan.perl_module_in(image_files(files))
    assert held == ["usr/share/perl5/Module/Load.pm"]


@pytest.mark.parametrize(
    ("path", "has_perl"),
    [
        ("usr/bin/perl", True),
        ("usr/bin/perl5.40.1", True),
        ("usr/local/bin/perl", True),
        ("bin/perl", True),
        ("usr/sbin/perl", True),
        ("usr/bin/perldoc", False),
        ("usr/share/perl/5.40.1/strict.pm", False),
        ("usr/lib/x86_64-linux-gnu/perl-base/Config.pm", False),
        ("usr/bin/python3", False),
    ],
)
def test_an_image_has_a_perl_only_if_a_perl_program_is_in_a_bin_folder(
    scan: ModuleType, path: str, has_perl: bool
) -> None:
    assert scan.perl_module_in(image_files({path: b"x"})) == ([], has_perl)


# --- What the search asks of Docker --------------------------------------------------------------


class Docker:
    """Stands in for the Docker CLI: records what was asked, and answers perl's question."""

    def __init__(self, files: Mapping[str, bytes | None], *, perl_loads_it: bool = False) -> None:
        self.files = files
        self.perl_loads_it = perl_loads_it
        self.asked: list[list[str]] = []

    def docker(self, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        self.asked.append(list(arguments))
        if arguments[0] == "create":
            return subprocess.CompletedProcess(arguments, 0, "container-1\n", "")
        if arguments[0] == "run":
            return subprocess.CompletedProcess(arguments, 0 if self.perl_loads_it else 2, "", "")
        return subprocess.CompletedProcess(arguments, 0, "", "")

    def exported(self, container: str) -> Any:
        self.asked.append(["export", container])
        stream = image_files(self.files)

        class Process:
            stdout = stream
            returncode = 0

            def __enter__(self) -> Process:
                return self

            def __exit__(self, *_: object) -> None:
                return None

        return Process()


def searched(scan: ModuleType, monkeypatch: pytest.MonkeyPatch, docker: Docker) -> list[str]:
    monkeypatch.setattr(scan, "docker", docker.docker)
    monkeypatch.setattr(scan, "exported", docker.exported)
    held: list[str] = scan.perl_module("image:tag")
    return held


def test_the_image_is_never_started_for_the_search_and_its_container_is_removed(
    scan: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image with no perl: a container is created with no network, its files are read,
    and it is removed. Nothing is run."""
    docker = Docker({"var/runtime/bootstrap": b"x"})
    assert searched(scan, monkeypatch, docker) == []
    assert docker.asked == [
        ["create", "--network", "none", "image:tag", "-"],
        ["export", "container-1"],
        ["rm", "-f", "container-1"],
    ]


def test_where_the_image_has_a_perl_it_is_asked_too_with_no_network(
    scan: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = Docker({"usr/bin/perl": b"x"})
    assert searched(scan, monkeypatch, docker) == []
    perl = ["--entrypoint", "perl", "image:tag", "-e", "require Module::Load"]
    assert docker.asked[-1] == ["run", "--rm", "--network", "none", *perl]

    loads = Docker({"usr/bin/perl": b"x"}, perl_loads_it=True)
    assert searched(scan, monkeypatch, loads) == ["perl can load Module::Load"]

    both = Docker({"usr/bin/perl": b"x", "x/Module/Load.pm": b"1;"}, perl_loads_it=True)
    assert searched(scan, monkeypatch, both) == ["x/Module/Load.pm", "perl can load Module::Load"]


def test_the_container_is_removed_when_its_files_cannot_be_read(
    scan: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = Docker({})

    def broken(container: str) -> Any:
        raise OSError("no stream")

    monkeypatch.setattr(scan, "docker", docker.docker)
    monkeypatch.setattr(scan, "exported", broken)
    with pytest.raises(OSError, match="no stream"):
        scan.perl_module("image:tag")
    assert docker.asked[-1] == ["rm", "-f", "container-1"]


# --- The scan fails on it, whatever the acceptances say ------------------------------------------


def run_scan(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    held: dict[str, list[str]],
) -> tuple[int, str]:
    """`main` with stand-ins for Docker and the scanner: no image has any vulnerability."""
    file = tmp_path / "image-scan-acceptances.toml"
    file.write_text("", encoding="utf-8")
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
    monkeypatch.setattr(scan, "scan", lambda archive: {"matches": []})
    monkeypatch.setattr(scan, "perl_module", lambda tag: held.get(tag, []))
    code = scan.main([], today=dt.date(2026, 12, 18))
    return code, capsys.readouterr().out


def test_a_run_passes_when_no_image_holds_the_module(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out = run_scan(scan, monkeypatch, tmp_path, capsys, {})
    assert code == 0
    assert "Module::Load" not in out


def test_a_run_fails_on_an_image_that_holds_the_module_and_names_it(
    scan: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every scanned image is searched, a base among them, and nothing else has to be wrong."""
    path = "usr/share/perl/5.40.1/Module/Load.pm"
    for target in ("two/Dockerfile", "base@sha256:" + "0" * 64):
        code, out = run_scan(scan, monkeypatch, tmp_path, capsys, {target: [path]})
        assert code == 1
        assert f"FAIL  {target}: no known vulnerability" in out
        assert f"        the Perl module Module::Load is in the image: {path}" in out
        assert "ok    one/Dockerfile: no known vulnerability" in out
        assert "1 image(s) hold the Perl module Module::Load." in out
        assert "No image has a critical vulnerability" not in out


def test_the_scan_searches_every_image_it_scans_and_nothing_can_switch_that_off(
    scan: ModuleType,
) -> None:
    """Read from the source: one call in the loop over the targets, with no condition on it
    and no command-line option for it."""
    source = SCRIPT.read_text(encoding="utf-8")
    loop = source[source.index("def main(") :]
    assert loop.count("held = perl_module(tag)") == 1
    assert "perl" not in loop[: loop.index("for label, image in targets")]
    assert source.count("add_argument(") == 1


def test_ci_cannot_skip_the_docker_tests_and_the_daily_workflow_runs_the_scan() -> None:
    """Where the search runs besides the owner's machine."""
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'ASSAY_REQUIRE_IMAGE_TESTS: "1"' in ci
    advisories = (ROOT / ".github" / "workflows" / "advisories.yml").read_text(encoding="utf-8")
    assert "uv run scripts/scan_images.py" in advisories
    assert "schedule:" in advisories


def test_both_ids_are_still_accepted_so_this_file_still_has_its_reason(scan: ModuleType) -> None:
    """If the two entries go (the base carries a fix), this file can go with them."""
    entries, problems = scan.acceptances_of(scan.ACCEPTANCES.read_text(encoding="utf-8"))
    assert problems == []
    accepted = {a.id for a in entries}
    assert {"CVE-2026-151128", "CVE-2026-151129"} <= accepted


# --- The images themselves -----------------------------------------------------------------------


def docker(arguments: list[str], *, text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *arguments],  # noqa: S607
        input=text,
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )


def dockerfiles() -> list[str]:
    spec = importlib.util.spec_from_file_location(
        "ci_base_images_perl_module", ROOT / "scripts" / "ci_base_images.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return [path.relative_to(ROOT).as_posix() for path in module.dockerfiles(ROOT)]


def test_every_dockerfile_the_project_builds_is_searched(scan: ModuleType) -> None:
    assert dockerfiles() == scan.built_images()
    assert len(dockerfiles()) == 11


@requires_docker
@pytest.mark.parametrize("dockerfile", dockerfiles())
def test_no_built_image_holds_the_module(scan: ModuleType, dockerfile: str) -> None:
    """Built under a tag of this test's own: the scan names its images `assay-scan/...` and
    removes each when it is done, and a run of it beside the tests must not lose one."""
    tag = "assay-test/perl-module-" + dockerfile.replace("/", "-").replace(".", "-").lower()
    built = docker(
        ["build", "--platform", "linux/amd64", "-f", str(ROOT / dockerfile), "-t", tag, str(ROOT)]
    )
    assert built.returncode == 0, built.stderr[-2000:]
    try:
        assert scan.perl_module(tag) == []
    finally:
        docker(["rmi", "-f", tag])


def debian_base() -> str:
    """The pinned base image of the images that have a perl, as the API's Dockerfile names
    it in its last stage."""
    text = (ROOT / "api" / "Dockerfile").read_text(encoding="utf-8")
    stages = [line.split()[1] for line in text.splitlines() if line.startswith("FROM ")]
    assert "@sha256:" in stages[-1]
    return stages[-1]


@requires_docker
def test_the_search_finds_the_module_in_an_image_it_was_put_into(scan: ModuleType) -> None:
    """The search can fail: the pinned base with the module added holds it by its file, and
    its perl loads it. The same base without it holds nothing."""
    base = debian_base()
    assert scan.perl_module(base) == []
    tag = "assay-test/perl-module-planted:local"
    planted = (
        f"FROM {base}\n"
        "RUN mkdir -p /usr/local/share/perl/5.40.1/Module "
        "&& printf 'package Module::Load;\\n1;\\n' "
        "> /usr/local/share/perl/5.40.1/Module/Load.pm\n"
    )
    result = docker(["build", "--platform", "linux/amd64", "-t", tag, "-"], text=planted)
    assert result.returncode == 0, result.stderr[-2000:]
    try:
        assert scan.perl_module(tag) == [
            "usr/local/share/perl/5.40.1/Module/Load.pm",
            "perl can load Module::Load",
        ]
    finally:
        docker(["rmi", "-f", tag])
