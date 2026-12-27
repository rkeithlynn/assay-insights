"""The barcode on the back of a license, read from a picture by the sandbox's `barcode` job
(owner, 2026-12-27), and the name it gives compared with the package's other documents.

The job runs here in the test's own process (`stage2.in_process`), as the page jobs' unit
tests run: the same code at the same locked versions, not the confined child.
`tests/unit/test_barcode_image.py` runs the real child in the task's image. Made-up
pictures and a specimen only: a fictional issuer number, made-up people.

What is held: the barcode is read from the PNG and from the JPEG, with the SPECIMEN mark
behind its bars; a picture with no barcode, a file that is no picture and a file too large
each answer by a code; the parent accepts only a record of the one form; the name and the
dates in the barcode are the front's; another person's barcode differs by Contract
Analysis's own rule; and the reader is imported in one function of the child's jobs only.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_api import analysis
from assay_schemas import aamva
from assay_workers.sandbox import jobs, runner
from tests.unit.stage2 import in_process
from tests.unit.test_make_test_files import script  # noqa: F401
from tests.unit.test_text_parts import sending

WORKERS = Path(__file__).resolve().parents[2] / "workers" / "assay_workers"


@pytest.fixture(scope="module")
def backs(script: ModuleType) -> dict[str, bytes]:  # noqa: F811
    files: dict[str, bytes] = script.draft_back_files()
    assert tuple(files) == script.DRAFT_BACK_NAMES
    assert script.DRAFT_BACK_NAMES == (
        "57-id-back-photo.png",
        "58-id-back-photo.jpg",
        "59-id-back-photo-other-name.png",
    )
    return files


def read(tmp_path: Path, body: bytes, name: str = "picture") -> runner.BarcodeRecord:
    path = tmp_path / name
    path.write_bytes(body)
    return runner.barcode(path, spawn=in_process)


def test_the_specimens_barcode_is_read_from_the_png_and_from_the_jpeg(
    script: ModuleType,  # noqa: F811
    backs: dict[str, bytes],
    tmp_path: Path,
) -> None:
    given, family = script.DRAFT_APPLICANT.split()
    said = script.license_barcode_text(given, family)
    assert backs[script.PHOTO_ID_BACK_NAME].startswith(b"\x89PNG\r\n\x1a\n")
    assert backs[script.PHOTO_ID_BACK_JPEG_NAME].startswith(b"\xff\xd8")
    for name in (script.PHOTO_ID_BACK_NAME, script.PHOTO_ID_BACK_JPEG_NAME):
        found = read(tmp_path, backs[name], name)
        assert (found.problem, found.text) == (None, said), name
    other = read(tmp_path, backs[script.PHOTO_ID_BACK_OTHER_NAME], "other")
    assert other.problem is None and other.text != said
    assert "DCSOTHERPERSON" in other.text


def test_the_barcode_says_the_fronts_values_and_names_the_same_person(
    script: ModuleType,  # noqa: F811
    backs: dict[str, bytes],
    tmp_path: Path,
) -> None:
    card = aamva.read(read(tmp_path, backs[script.PHOTO_ID_BACK_NAME]).text)
    _application, _stub, front, _other_stub = script.draft_pages()
    assert card.issuer == script.SPECIMEN_ISSUER == "999999"
    # The name: the application's, the pay stub's and the ID front's, by the rule Contract
    # Analysis compares names with.
    assert analysis.names_agree(str(card.full_name), script.DRAFT_APPLICANT)
    assert f"Name: {script.DRAFT_APPLICANT}" in front
    # The dates and the number are the front's own.
    assert f"Date of birth: {card.date_of_birth}" in front
    assert f"Issued: {card.issue_date}   Expires: {card.expiry_date}" in front
    [number] = [line for line in front if line.startswith("License number: ")]
    assert number.removeprefix("License number: ").replace("-", "") == card.number
    assert card.unread == () and not card.name_truncated
    # Another person's barcode names another person.
    other = aamva.read(read(tmp_path, backs[script.PHOTO_ID_BACK_OTHER_NAME]).text)
    assert not analysis.names_agree(str(other.full_name), script.DRAFT_APPLICANT)
    assert analysis.names_agree(str(other.full_name), script.DRAFT_OTHER_PERSON)


def test_the_specimens_back_says_what_it_is_in_its_words_its_barcode_and_its_mark(
    script: ModuleType,  # noqa: F811
) -> None:
    lines = script.id_back_lines()
    assert lines[0] == "STATE OF EXAMPLE - A FICTIONAL ISSUER"
    assert "SPECIMEN" in lines[1] and "Not a real license" in lines[2]
    said = script.license_barcode_text("Mae", "Testperson")
    assert "ANSI 999999" in said and "DCF0053SPECIMEN" in said and "ZXZXASPECIMEN" in said
    # The mark is behind the barcode: in the page as it is drawn, the barcode's box has
    # pixels of the mark's grey in every quarter of its width, between the black bars.
    picture = script.barcode_picture(said)
    source = script.Pages("mark-behind-barcode")
    box_width = picture[1] * script.BARCODE_POINTS_A_PIXEL
    box_height = picture[2] * script.BARCODE_POINTS_A_PIXEL
    bottom = 500.0
    source.page(
        typed=lines,
        mark=script.SPECIMEN_MARK,
        mark_grey=script.SPECIMEN_GREY,
        stencil=(*picture, (72.0, bottom, box_width, box_height)),
    )
    pixels, width, _height = script._drawn(source.build(), script.PRINT_DPI)
    scale = script.PRINT_DPI / 72
    grey = round(script.SPECIMEN_GREY * 255)
    rows = range(round((792 - bottom - box_height) * scale) + 2, round((792 - bottom) * scale) - 2)
    quarter = round(box_width * scale) // 4
    for part in range(4):
        start = round(72 * scale) + part * quarter
        of_the_mark = black = 0
        for row in rows:
            line = pixels[row * width + start : row * width + start + quarter]
            of_the_mark += sum(1 for value in line if abs(value - grey) <= 12)
            black += sum(1 for value in line if value < 40)
        assert of_the_mark >= 50 and black >= 500, (part, of_the_mark, black)


def test_a_picture_with_no_barcode_and_a_file_that_is_no_picture_answer_by_a_code(
    script: ModuleType,  # noqa: F811
    tmp_path: Path,
) -> None:
    _application, stub, front, _other = script.draft_pages()
    for body, code in (
        (
            script.photo(front, "f", mark=script.SPECIMEN_MARK, mark_grey=script.SPECIMEN_GREY),
            "no_barcode",
        ),
        (script.photo(stub, "s"), "no_barcode"),
        (script.pdf([stub]), "not_a_picture"),
        (b"", "not_a_picture"),
        (b"\x89PNG\r\n\x1a\n" + b"not a png at all", "picture_not_read"),
        (b"\xff\xd8\xff\xd9", "picture_not_read"),
    ):
        found = read(tmp_path, body)
        assert (found.problem, found.text) == (code, ""), code
    # A file over the size a picture may have is not read into memory at all.
    large = tmp_path / "large"
    with large.open("wb") as out:
        out.write(b"\x89PNG\r\n\x1a\n")
        out.seek(jobs.MAX_PICTURE_BYTES)
        out.write(b"\x00")
    found = runner.barcode(large, spawn=in_process)
    assert (found.problem, found.text) == ("picture_too_large", "")


def test_a_picture_whose_rows_are_not_what_its_header_says_gives_no_barcode_and_no_error(
    script: ModuleType,  # noqa: F811
    backs: dict[str, bytes],
    tmp_path: Path,
) -> None:
    """PDFium is handed rows that do not decompress, or a JPEG cut in its scan: the job
    answers by a code and does not raise."""
    good = backs[script.PHOTO_ID_BACK_NAME]
    at = good.index(b"IDAT") + 4
    broken = good[:at] + bytes(len(good) - at - 12) + good[-12:]
    assert read(tmp_path, broken).problem in ("no_barcode", "picture_not_read")
    cut = backs[script.PHOTO_ID_BACK_JPEG_NAME][:2000]
    assert read(tmp_path, cut).problem in ("no_barcode", "picture_not_read")


def record(**changes: Any) -> dict[str, Any]:
    return {"kind": "barcode", "page": 1, "problem": None, "text": "ANSI"} | changes


@pytest.mark.parametrize(
    "records",
    [
        [],
        [record(), record()],
        [record(page=2)],
        [record(kind="text")],
        [record(text="")],
        [record(problem="no_barcode")],
        [record(problem="made_up_code", text="")],
        [record(text="x" * (runner.MAX_BARCODE_CHARS + 1))],
        [record(text=7)],
        [record(extra="x")],
        [b"not json"],
    ],
)
def test_the_parent_accepts_only_one_record_of_the_one_form(records: list[Any]) -> None:
    with pytest.raises(runner.SandboxError):
        runner.barcode(Path("picture"), spawn=sending(records))


def test_a_good_record_is_handed_on_as_it_is() -> None:
    found = runner.barcode(Path("picture"), spawn=sending([record()]))
    assert (found.problem, found.text) == (None, "ANSI")
    none = runner.barcode(Path("picture"), spawn=sending([record(problem="no_barcode", text="")]))
    assert (none.problem, none.text) == ("no_barcode", "")
    # The codes are the job's and the wrapper's own.
    from assay_workers.sandbox import pictures

    assert {jobs.NO_BARCODE, jobs.PICTURE_NOT_READ, jobs.PICTURE_TOO_LARGE} == {
        runner.NO_BARCODE,
        runner.PICTURE_NOT_READ,
        runner.PICTURE_TOO_LARGE,
    }
    assert pictures.NOT_A_PICTURE == runner.NOT_A_PICTURE
    assert pictures.PICTURE_NOT_READ == jobs.PICTURE_NOT_READ
    assert pictures.PICTURE_TOO_LARGE == jobs.PICTURE_TOO_LARGE


def imports_of(path: Path) -> list[tuple[str, str]]:
    """Every import in a file, with the function it is in ("" at the top of the module)."""
    found: list[tuple[str, str]] = []

    def walk(node: ast.AST, inside: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(child, child.name)
                continue
            if isinstance(child, ast.Import):
                found.extend((alias.name, inside) for alias in child.names)
            elif isinstance(child, ast.ImportFrom):
                found.append((child.module or "", inside))
            walk(child, inside)

    walk(ast.parse(path.read_text(encoding="utf-8")), "")
    return found


def test_the_reader_is_imported_in_one_function_of_the_childs_jobs_and_nowhere_else() -> None:
    root = WORKERS.parents[1]
    named: dict[str, list[str]] = {}
    for package in ("workers", "api", "db", "tss", "schemas", "infra"):
        for path in (root / package).rglob("*.py"):
            where = [inside for module, inside in imports_of(path) if module.startswith("zxingcpp")]
            if where:
                named[path.relative_to(root).as_posix()] = where
    assert named == {"workers/assay_workers/sandbox/jobs.py": ["_barcode"]}
    # The parent's side names the reader only as a module it must never load.
    assert "zxingcpp" in runner.CHILD_ONLY_MODULES
    source = (WORKERS / "sandbox" / "runner.py").read_text(encoding="utf-8")
    assert source.count("zxingcpp") == 1
    # No picture is opened by the parent: the wrapper is the child's.
    assert "assay_workers.sandbox.pictures" not in [
        module for module, _inside in imports_of(WORKERS / "sandbox" / "runner.py")
    ]
    for path in (WORKERS / "worker").glob("*.py"):
        assert "assay_workers.sandbox.pictures" not in [m for m, _ in imports_of(path)], path.name


def test_the_job_reads_one_barcode_format_and_no_face() -> None:
    source = (WORKERS / "sandbox" / "jobs.py").read_text(encoding="utf-8")
    assert "formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.PDF417)" in source
    assert source.count("zxingcpp.read_barcodes(") == 1
    for word in ("rekognition", "detect_faces", "compare_faces", "face_"):
        assert word not in source.lower()
