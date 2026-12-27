"""The real sandbox child, in the worker task's image, reads the barcode on the back of the
specimen license (owner, 2026-12-27).

The task's main process runs as it does on Fargate (root with three capabilities, a
read-only root, no network) and starts the confined child for each picture. What is held:
the child, under its limits and its seccomp filter, reads the barcode from the PNG and from
the JPEG; a picture with none, a file that is no picture and a hostile file each answer by
a code or a named ending, never by a crash of the task; the child writes no file; and the
main process, which holds the credentials, never loads the barcode reader or the picture
wrapper. Needs Docker: skipped without it, except in CI.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from assay_schemas import aamva
from assay_workers.sandbox import runner
from tests.unit.test_worker_image import REPO_ROOT, image, with_files  # noqa: F401

BARCODE = """
import json, os, sys
from pathlib import Path
from assay_workers.sandbox import runner
from assay_workers.worker.__main__ import harden
harden()
before = runner.child_only_loaded()
results = {}
for source in sorted(Path("/in").iterdir()):
    directory = Path("/work") / (source.name.replace(".", "-") or "empty")
    directory.mkdir(mode=0o755)
    path = directory / "picture"
    path.write_bytes(source.read_bytes())
    os.chmod(path, 0o444)
    try:
        found = runner.barcode(path)
        results[source.name] = [found.problem, found.text]
    except runner.SandboxError as exc:
        results[source.name] = {"error": type(exc).__name__, "reason": exc.reason}
print(json.dumps({
    "results": results,
    "before": before,
    "after": runner.child_only_loaded(),
    "jobs": "assay_workers.sandbox.jobs" in sys.modules,
    "pictures": "assay_workers.sandbox.pictures" in sys.modules,
    "reader": "zxingcpp" in sys.modules,
    "left": sorted(p.name for p in Path("/work").rglob("*") if p.is_file()),
}))
"""


@pytest.fixture(scope="module")
def read(image: str, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:  # noqa: F811
    spec = importlib.util.spec_from_file_location(
        "make_test_files_for_barcode_image", REPO_ROOT / "scripts" / "make_test_files.py"
    )
    assert spec is not None and spec.loader is not None
    make = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make)
    backs = make.draft_back_files()
    _application, stub, front, _other = make.draft_pages()
    good = backs[make.PHOTO_ID_BACK_NAME]
    at = good.index(b"IDAT") + 4
    files = {
        "back.png": good,
        "back.jpg": backs[make.PHOTO_ID_BACK_JPEG_NAME],
        "other.png": backs[make.PHOTO_ID_BACK_OTHER_NAME],
        "front.png": make.photo(front, "f", mark=make.SPECIMEN_MARK, mark_grey=make.SPECIMEN_GREY),
        "stub.png": make.photo(stub, "s"),
        "document.pdf": make.pdf([stub]),
        "empty": b"",
        "rows-gone.png": good[:at] + bytes(len(good) - at - 12) + good[-12:],
        "cut.jpg": backs[make.PHOTO_ID_BACK_JPEG_NAME][:2000],
        "header-only.png": b"\x89PNG\r\n\x1a\n" + b"no chunks",
    }
    # A folder mounted into a container that runs as the task does must be readable by
    # everyone: the main process is root with no capability to read past a mode.
    folder = tmp_path_factory.mktemp("pictures")
    folder.chmod(0o755)  # nosec B103  (made-up test pictures)
    for name, body in files.items():
        path = folder / name
        path.write_bytes(body)
        path.chmod(0o644)
    found: dict[str, Any] = with_files(image, BARCODE, Path(folder))
    found["said"] = make.license_barcode_text(*make.DRAFT_APPLICANT.split())
    found["person"] = make.DRAFT_APPLICANT
    found["other"] = make.DRAFT_OTHER_PERSON
    return found


def test_the_real_child_reads_the_barcode_from_the_png_and_from_the_jpeg(
    read: dict[str, Any],
) -> None:
    results = read["results"]
    assert results["back.png"] == [None, read["said"]]
    assert results["back.jpg"] == [None, read["said"]]
    card = aamva.read(results["back.png"][1])
    assert card.full_name == read["person"].upper() and card.unread == ()
    other = aamva.read(results["other.png"][1])
    assert other.full_name == read["other"].upper()


def test_the_real_child_answers_by_a_code_for_everything_else(read: dict[str, Any]) -> None:
    results = read["results"]
    assert results["front.png"] == ["no_barcode", ""]
    assert results["stub.png"] == ["no_barcode", ""]
    assert results["document.pdf"] == ["not_a_picture", ""]
    assert results["empty"] == ["not_a_picture", ""]
    assert results["header-only.png"] == ["picture_not_read", ""]
    # Rows that do not decompress and a JPEG cut in its scan: a code, never an error.
    for name in ("rows-gone.png", "cut.jpg"):
        assert results[name] in (["no_barcode", ""], ["picture_not_read", ""]), name


def test_the_tasks_main_process_never_loads_the_reader_or_opens_a_picture(
    read: dict[str, Any],
) -> None:
    assert read["before"] == [] and read["after"] == []
    assert read["jobs"] is False and read["pictures"] is False and read["reader"] is False
    assert "zxingcpp" in runner.CHILD_ONLY_MODULES
    # No child wrote a file: only the task's own copies of the pictures are in its directory.
    assert set(read["left"]) == {"picture"}
