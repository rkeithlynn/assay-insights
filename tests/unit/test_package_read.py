"""One draft package read into its text object (temporary packages, slice 3, part 2b).

The read itself, as the worker task runs it, against a real PostgreSQL as `app_worker` bound
to the package's grant. The sandbox's jobs run in this process (`tests.unit.stage2`), Textract
is a stand-in that never opens a picture, and the package's files are a stand-in for the
reading session: what the task fetched, and the one object it wrote.

Made-up files only: the test-file script's own pages and specimens.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest
from botocore.exceptions import ClientError
from sqlalchemy import Engine

from assay_db import packages
from assay_db.roles import APP_WORKER
from assay_tss import keys
from assay_workers.package_files import TooLong
from assay_workers.sandbox import jobs, runner
from assay_workers.sandbox.runner import InspectResult, SandboxLimit, SandboxNotStarted
from assay_workers.worker import db as worker_db
from assay_workers.worker import package_read
from assay_workers.worker.context import TextSettings
from assay_workers.worker.ocr import OcrFailed, OcrPage, PageRefused
from assay_workers.worker.package_job import FileSpec, PackageJob
from assay_workers.worker.package_read import PackageDeps
from tests.unit.pgtest import TestDb, _conninfo, requires_db
from tests.unit.stage2 import PRICE, SETTINGS, FakeOcr, InProcessPages, in_process, ocr_page
from tests.unit.stage2 import synthetic_files as script_module
from tests.unit.test_db_migration_0037 import NOW, Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_migration_0039 import end
from tests.unit.test_package_grants import claim

pytestmark = requires_db

PDF, JPEG, PNG = "application/pdf", "image/jpeg", "image/png"
WORKERS = Path(__file__).resolve().parents[2] / "workers" / "assay_workers"
CAP = Decimal("3.00")
OPERATION = "DetectDocumentText"
NONE = (None, None, None)
LICENSE_KEYS = {
    "family_name",
    "given_names",
    "suffix",
    "full_name",
    "name_truncated",
    "date_of_birth",
    "issue_date",
    "expiry_date",
    "jurisdiction",
    "country",
    "elements_unread",
}


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return script_module()


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:
    """The draft package's files (53 to 59), and three of the ordinary set."""
    files: dict[str, bytes] = {**script.draft_files(), **script.draft_back_files()}
    ordinary = script.files(None)
    for name in ("01-normal.pdf", "03-password-protected.pdf", "08-scanned.pdf"):
        files[name] = ordinary[name]
    return files


@dataclass
class Files:
    """The reading session's stand-in: the package's objects by file ID, what was fetched,
    and the text object, if one was written."""

    objects: dict[uuid.UUID, bytes]
    fetched: list[uuid.UUID] = field(default_factory=list)
    text: bytes | None = None
    # What the task's shared directory held, beside the file being fetched, at each fetch.
    beside: list[list[str]] = field(default_factory=list)
    sessions: int = 0

    def download(self, file_id: uuid.UUID, path: Path, *, limit: int) -> tuple[str, int]:
        self.fetched.append(file_id)
        self.beside.append(sorted(p.name for p in path.parent.glob("file-*")))
        if file_id not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        body = self.objects[file_id]
        if len(body) > limit:
            raise TooLong
        path.write_bytes(body)
        return hashlib.sha256(body).hexdigest(), len(body)

    def put_text(self, path: Path) -> None:
        assert self.text is None, "the text object is written once"
        self.text = path.read_bytes()

    def session(self) -> Files:
        self.sessions += 1
        return self


@dataclass
class World:
    job: PackageJob
    files: Files
    engine: Engine
    ocr: FakeOcr
    pages: InProcessPages
    tenant: uuid.UUID
    inspected: list[str] = field(default_factory=list)
    barcodes: list[str] = field(default_factory=list)

    def spec(self, kind: str) -> FileSpec:
        return next(s for s in self.job.files if s.kind == kind)


def in_process_inspect(path: Path) -> InspectResult:
    return InspectResult.model_validate(jobs.inspect(path))


def in_process_barcode(path: Path) -> runner.BarcodeRecord:
    return runner.barcode(path, spawn=in_process)


def package(
    db: TestDb, t: Tenant, contents: list[tuple[str, str, bytes]], *, registered: Any = None
) -> World:
    """A ready package of these files (kind, media type, bytes), claimed, with a session
    bound to its grant. `registered(n, body)` may give the bytes a file is registered as,
    where they differ from the object's."""
    package_id = uuid.uuid4()
    as_registered = [
        body if registered is None else registered(n, body)
        for n, (_, _, body) in enumerate(contents)
    ]
    new = [
        packages.NewFile(kind, media, len(body), hashlib.sha256(body).hexdigest())
        for (kind, media, _), body in zip(contents, as_registered, strict=True)
    ]
    with t.tx() as conn:
        created = packages.create(
            conn,
            tenant_id=t.tenant,
            user_id=t.user,
            package_id=package_id,
            files=new,
            key_for=lambda file_id: keys.cases_upload_key(package_id, file_id),
            now=NOW,
        )
    with t.tx() as conn:
        for file in packages.files_of(conn, package_id):
            locked = packages.lock(conn, package_id)
            assert locked is not None
            packages.record_verdict(
                conn, locked, file, status="clean", scan_result="NO_THREATS_FOUND", now=NOW
            )
    token = claim(t, package_id)
    assert token
    specs = [
        FileSpec(made.file_id, kind, made.media_type, made.size_bytes, made.sha256)
        for made, (kind, _, _) in zip(created.files, contents, strict=True)
    ]
    from assay_workers.worker import package_job

    job = PackageJob(
        package_id=package_id,
        token=token,
        files=package_job.files_from(package_job.listed(specs)),
    )
    objects = {
        made.file_id: body for made, (_, _, body) in zip(created.files, contents, strict=True)
    }
    engine = worker_db.bound_package_engine(
        lambda: psycopg.connect(_conninfo(db.name, APP_WORKER)), job
    )
    return World(
        job=job,
        files=Files(objects),
        engine=engine,
        ocr=FakeOcr(),
        pages=InProcessPages(),
        tenant=t.tenant,
    )


def deps(
    w: World,
    tmp_path: Path,
    *,
    settings: TextSettings = SETTINGS,
    cap: Decimal = CAP,
    inspect: Any = None,
    barcode: Any = None,
) -> PackageDeps:
    def inspected(path: Path) -> InspectResult:
        w.inspected.append(path.name)
        return (inspect or in_process_inspect)(path)

    def looked(path: Path) -> runner.BarcodeRecord:
        w.barcodes.append(path.name)
        found: runner.BarcodeRecord = (barcode or in_process_barcode)(path)
        return found

    return PackageDeps(
        engine=w.engine,
        files=w.files.session,
        inspect=inspected,
        barcode=looked,
        pages=w.pages,
        ocr=w.ocr,
        text=settings,
        cost_cap=cap,
        work_dir=tmp_path,
    )


@pytest.fixture
def worlds() -> Iterator[list[World]]:
    made: list[World] = []
    yield made
    for world in made:
        world.engine.dispose()


def reads(db: TestDb, package_id: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT outcome, reason, files, pages, pages_ocr, pages_unread, fields, "
            "fields_flagged, model_calls FROM assay.package_reads WHERE package_id = %s "
            "ORDER BY at",
            (package_id,),
        ).fetchall()


def usage(db: TestDb, package_id: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT tenant_id, job, service, operation, step, page_no, units, unit, cost, "
            "document_id, attempt, model_id FROM assay.ai_usage WHERE package_id = %s "
            "ORDER BY page_no",
            (package_id,),
        ).fetchall()


def draft(made: dict[str, bytes], script: ModuleType) -> list[tuple[str, str, bytes]]:
    """The draft package, handed over out of order on purpose."""
    return [
        ("id_back", PNG, made[script.PHOTO_ID_BACK_NAME]),
        ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
        ("application", PDF, made[script.DRAFT_APPLICATION_NAME]),
        ("id_front", PNG, made[script.PHOTO_ID_NAME]),
    ]


# --- A package that is read ----------------------------------------------------------------------


def test_a_ready_package_is_read_into_one_text_object_and_recorded(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    w = package(db, a, draft(made, script))
    worlds.append(w)
    w.ocr.answers = [
        ocr_page("PAY STUB\nEmployee: " + script.DRAFT_APPLICANT),
        ocr_page("Loan Application\nNot what the person chose"),
        ocr_page("BACK OF A LICENSE"),
    ]
    caplog.set_level(logging.DEBUG)

    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.READ

    # The files are read in the kinds' order, whatever order they were handed over in.
    kinds = [spec.kind for spec in w.job.files]
    assert kinds == ["application", "paystub", "id_front", "id_back"]
    assert w.files.fetched == [spec.file_id for spec in w.job.files]
    # One file at a time: nothing of the package is beside the file a child is given.
    assert w.files.beside == [[], [], [], []]
    # Only the PDF is opened as one; only the back of the ID is looked at for a barcode.
    assert w.inspected == ["file-1.pdf"] and w.barcodes == ["file-4.png"]
    # Each picture's own bytes went to Textract, as they were uploaded, and nothing else.
    assert w.ocr.pictures == [
        made[script.PHOTO_STUB_NAME],
        made[script.PHOTO_ID_NAME],
        made[script.PHOTO_ID_BACK_NAME],
    ]

    assert w.files.text is not None
    stored = json.loads(w.files.text)
    assert set(stored) == {"schema", "package_id", "threshold", "ocr_rules", "files"}
    assert stored["schema"] == 1 and stored["package_id"] == str(w.job.package_id)
    files = stored["files"]
    assert [f["file_id"] for f in files] == [str(spec.file_id) for spec in w.job.files]
    assert [f["kind"] for f in files] == kinds
    assert [f["media_type"] for f in files] == [PDF, PNG, PNG, PNG]
    assert [f["sha256"] for f in files] == [spec.sha256 for spec in w.job.files]
    application, stub, front, back = files
    # The PDF's page is its text layer's; each picture is one page, read by Textract.
    assert [p["source"] for p in application["pages"]] == ["native"]
    assert script.DRAFT_APPLICANT in application["pages"][0]["text"]
    for picture in (stub, front, back):
        assert [(p["page"], p["source"]) for p in picture["pages"]] == [(1, "ocr")]
    assert stub["pages"][0]["text"].startswith("PAY STUB")
    # The kind the person chose, against what the heading names.
    assert application["kind_check"] == "agrees"
    assert stub["kind_check"] == "agrees"
    assert front["kind_check"] == "differs"
    assert back["kind_check"] == "not_checked"
    # The barcode: the name, the dates and the issuer, and nothing else of the card.
    assert back["barcode"] == "read"
    assert set(back["license"]) == LICENSE_KEYS
    assert back["license"]["full_name"].lower() == script.DRAFT_APPLICANT.lower()
    assert back["license"]["date_of_birth"] == "1980-01-01"
    assert back["license"]["expiry_date"] == "2033-02-10"
    assert "barcode" not in application and "license" not in front
    # Not the card's number and not the address, anywhere in the object.
    whole = w.files.text.decode("utf-8")
    assert "E00055550053" not in whole and "EXAMPLE STREET" not in whole
    assert "0053SPECIMEN" not in whole

    assert reads(db, w.job.package_id) == [("read", None, 4, 4, 3, 0, 0, 0, 0)]
    assert usage(db, w.job.package_id) == [
        # The last three: no document, no attempt and no model. A page read for a package.
        (a.tenant, "ingest", "textract", OPERATION, "package_text", n, 1, "page", PRICE, *NONE)
        for n in (2, 3, 4)
    ]
    # Nothing of a file is in a log line: not a word of a page, not a name.
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert script.DRAFT_APPLICANT not in logged and "Testperson" not in logged
    assert "PAY STUB" not in logged and "TESTPERSON" not in logged
    # And nothing of it is in the database: the read's row is counts.
    assert w.files.sessions >= 2  # fresh credentials for the write


def test_a_scanned_pdf_is_drawn_for_textract_and_the_pages_are_numbered_across_the_package(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(
        db,
        a,
        [
            ("application", PDF, made["01-normal.pdf"]),
            ("other", PDF, made["08-scanned.pdf"]),
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
        ],
    )
    worlds.append(w)
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.READ
    stored = json.loads(w.files.text or b"")
    application, _stub, other = stored["files"]
    assert [f["kind"] for f in stored["files"]] == ["application", "paystub", "other"]
    assert [p["source"] for p in application["pages"]] == ["native"] * 3
    assert [p["source"] for p in other["pages"]] == ["ocr"] * 3
    # The scan's pages were drawn in a child; the picture was not.
    assert w.pages.render_calls == [[1, 2, 3]]
    assert len(w.ocr.pictures) == 4 and w.ocr.pictures[0] == made[script.PHOTO_STUB_NAME]
    assert all(p.startswith(runner.PNG_SIGNATURE) for p in w.ocr.pictures[1:])
    assert reads(db, w.job.package_id) == [("read", None, 3, 7, 4, 0, 0, 0, 0)]
    # Pages 1 to 3 are the application's; the picture is 4; the scan's are 5 to 7.
    assert [row[5] for row in usage(db, w.job.package_id)] == [4, 5, 6, 7]


def test_a_picture_textract_will_not_take_is_a_page_that_could_not_be_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(
        db,
        a,
        [
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
            ("id_front", PNG, made[script.PHOTO_ID_NAME]),
        ],
    )
    worlds.append(w)
    w.ocr.answers = [PageRefused("UnsupportedDocumentException")]
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.READ
    stub, front = json.loads(w.files.text or b"")["files"]
    assert stub["pages"][0]["problem"] == "UnsupportedDocumentException"
    assert stub["pages"][0]["text"] == "" and "problem" not in front["pages"][0]
    assert reads(db, w.job.package_id) == [("read", None, 2, 2, 1, 1, 0, 0, 0)]
    # A page that was refused was not billed: one usage row, the second picture's.
    assert [row[5] for row in usage(db, w.job.package_id)] == [2]


@pytest.mark.parametrize(
    ("name", "media", "expected"),
    [
        ("58-id-back-photo.jpg", JPEG, "read"),
        ("55-id-front-photo.png", PNG, "no_barcode"),
        ("53-draft-application.pdf", PDF, "not_a_picture_file"),
    ],
)
def test_the_back_of_an_id_says_whether_a_barcode_was_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    worlds: list[World],
    tmp_path: Path,
    name: str,
    media: str,
    expected: str,
) -> None:
    w = package(db, a, [("id_back", media, made[name])])
    worlds.append(w)
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.READ
    (back,) = json.loads(w.files.text or b"")["files"]
    assert back["barcode"] == expected
    assert ("license" in back) == (expected == "read")
    # A PDF is not looked at for a barcode at all.
    assert bool(w.barcodes) == (media != PDF)


def test_a_barcode_that_is_not_a_licenses_gives_no_license(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, [("id_back", PNG, made[script.PHOTO_ID_BACK_NAME])])
    worlds.append(w)
    other = runner.BarcodeRecord(kind="barcode", page=1, problem=None, text="WIFI:S:example;;")
    assert package_read.read(w.job, deps(w, tmp_path, barcode=lambda _p: other)) == "read"
    (back,) = json.loads(w.files.text or b"")["files"]
    assert back["barcode"] == "not_a_license" and "license" not in back
    assert "WIFI" not in (w.files.text or b"").decode()


# --- A package that is not read ------------------------------------------------------------------


def failed(db: TestDb, w: World, code: str, *, files: int = 0, pages: int = 0) -> None:
    assert w.files.text is None, "a read that failed writes no text object"
    rows = reads(db, w.job.package_id)
    assert [(r[0], r[1]) for r in rows] == [("failed", code)]
    assert (rows[0][2], rows[0][3]) == (files, pages)


@pytest.mark.parametrize("how", ["other_bytes", "longer", "shorter", "missing"])
def test_a_file_that_is_not_what_was_registered_ends_the_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    how: str,
) -> None:
    body = made[script.DRAFT_APPLICATION_NAME]
    w = package(db, a, [("application", PDF, body)])
    worlds.append(w)
    (spec,) = w.job.files
    if how == "other_bytes":
        w.files.objects[spec.file_id] = body[:-1] + bytes([body[-1] ^ 1])
    elif how == "longer":
        w.files.objects[spec.file_id] = body + b"\n"
    elif how == "shorter":
        w.files.objects[spec.file_id] = body[:-1]
    else:
        del w.files.objects[spec.file_id]
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.FAILED
    failed(db, w, "file_mismatch")
    # Nothing opened it: no child was started for a file that is not the registered one.
    assert w.inspected == [] and w.pages.text_calls == [] and w.ocr.pictures == []
    assert not list(tmp_path.rglob("file-*"))


@pytest.mark.parametrize(
    ("registered_as", "name"),
    [
        (PNG, "53-draft-application.pdf"),
        (PDF, "54-paystub-photo.png"),
        (JPEG, "54-paystub-photo.png"),
    ],
)
def test_a_file_whose_first_bytes_are_not_its_media_types_ends_the_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    worlds: list[World],
    tmp_path: Path,
    registered_as: str,
    name: str,
) -> None:
    w = package(db, a, [("other", registered_as, made[name])])
    worlds.append(w)
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.FAILED
    failed(db, w, "media_type_differs")
    assert w.inspected == [] and w.ocr.pictures == [] and w.barcodes == []


def test_a_pdf_that_needs_a_password_or_does_not_open_ends_the_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    worlds: list[World],
    tmp_path: Path,
) -> None:
    locked = package(db, a, [("other", PDF, made["03-password-protected.pdf"])])
    broken = package(db, a, [("other", PDF, b"%PDF-1.7\nnot a document at all\n")])
    worlds += [locked, broken]
    assert package_read.read(locked.job, deps(locked, tmp_path)) == package_read.FAILED
    failed(db, locked, "pdf_encrypted")
    assert package_read.read(broken.job, deps(broken, tmp_path)) == package_read.FAILED
    failed(db, broken, "not_a_pdf")


def test_the_tenants_page_limit_holds_the_package_as_a_whole(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    contents = [
        ("application", PDF, made["01-normal.pdf"]),
        ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
    ]
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("UPDATE assay.tenants SET max_pages = 3 WHERE id = %s", (a.tenant,))
    try:
        over = package(db, a, contents)
        worlds.append(over)
        # Three pages of the PDF fit; the picture is the fourth page of the package.
        assert package_read.read(over.job, deps(over, tmp_path)) == package_read.FAILED
        failed(db, over, "over_page_limit", files=1, pages=3)
        assert over.ocr.pictures == []
        with psycopg.connect(db.url, autocommit=True) as conn:
            conn.execute("UPDATE assay.tenants SET max_pages = 4 WHERE id = %s", (a.tenant,))
        fits = package(db, a, contents)
        worlds.append(fits)
        assert package_read.read(fits.job, deps(fits, tmp_path)) == package_read.READ
    finally:
        with psycopg.connect(db.url, autocommit=True) as conn:
            conn.execute("UPDATE assay.tenants SET max_pages = 100 WHERE id = %s", (a.tenant,))

    # The platform's own limit, where the tenant's is wider.
    platform = package(db, a, contents)
    worlds.append(platform)
    narrow = TextSettings(threshold=0.90, max_pages=2, price_per_page=PRICE)
    assert (
        package_read.read(platform.job, deps(platform, tmp_path, settings=narrow))
        == package_read.FAILED
    )
    failed(db, platform, "too_many_pages")
    # The PDF was opened to count its pages, and no page of it was read.
    assert platform.pages.text_calls == []


def test_the_cost_cap_holds_one_read_and_every_billed_page_is_recorded(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(
        db,
        a,
        [
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
            ("id_front", PNG, made[script.PHOTO_ID_NAME]),
        ],
    )
    worlds.append(w)
    # Room for one page and not for two.
    assert package_read.read(w.job, deps(w, tmp_path, cap=PRICE + PRICE / 2)) == "failed"
    failed(db, w, "cost_cap", files=1, pages=1)
    assert len(w.ocr.pictures) == 1
    assert [row[5] for row in usage(db, w.job.package_id)] == [1]


def test_a_child_that_does_not_end_well_ends_the_read_and_one_that_cannot_start_is_the_tasks_fault(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def stopped(_path: Path) -> InspectResult:
        raise SandboxLimit(runner.CPU_LIMIT)

    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    with caplog.at_level(logging.ERROR):
        assert package_read.read(w.job, deps(w, tmp_path, inspect=stopped)) == "failed"
    failed(db, w, "page_unreadable")
    (line,) = [r for r in caplog.records if r.getMessage() == package_read.STOPPED_AT_A_LIMIT]
    assert line.__dict__["ending"] == "cpu_limit" and line.__dict__["sandbox_limit"] is True

    def not_started(_path: Path) -> InspectResult:
        raise SandboxNotStarted

    again = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(again)
    with pytest.raises(SandboxNotStarted):
        package_read.read(again.job, deps(again, tmp_path, inspect=not_started))
    # Not the file's fault: the read itself wrote no verdict on the package.
    assert reads(db, again.job.package_id) == [] and again.files.text is None
    # The entry point records that the read failed, if it still can.
    package_read.record_failure(again.engine, again.job)
    assert reads(db, again.job.package_id) == [("failed", "read_failed", 0, 0, 0, 0, 0, 0, 0)]


def test_textract_failing_the_task_is_the_tasks_failure_and_billed_pages_stay_recorded(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(
        db,
        a,
        [
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
            ("id_front", PNG, made[script.PHOTO_ID_NAME]),
        ],
    )
    worlds.append(w)
    w.ocr.answers = [ocr_page("PAY STUB"), OcrFailed("AccessDeniedException")]
    with pytest.raises(OcrFailed):
        package_read.read(w.job, deps(w, tmp_path))
    assert w.files.text is None and reads(db, w.job.package_id) == []
    assert [row[5] for row in usage(db, w.job.package_id)] == [1]
    assert not list(tmp_path.rglob("file-*"))


# --- The binding ---------------------------------------------------------------------------------


def test_a_read_needs_a_session_bound_to_its_own_package(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    body = made[script.DRAFT_APPLICATION_NAME]
    mine = package(db, a, [("application", PDF, body)])
    theirs = package(db, b, [("application", PDF, body)])
    worlds += [mine, theirs]
    # Another package's session, the other tenant's among them: nothing is fetched.
    crossed = World(
        job=mine.job,
        files=mine.files,
        engine=theirs.engine,
        ocr=FakeOcr(),
        pages=InProcessPages(),
        tenant=a.tenant,
    )
    with pytest.raises(package_read.NotBound):
        package_read.read(crossed.job, deps(crossed, tmp_path))
    assert mine.files.fetched == [] and mine.files.text is None
    assert reads(db, mine.job.package_id) == [] and reads(db, theirs.job.package_id) == []

    # A token that is not the grant's binds nothing: the session is never opened.
    forged = PackageJob(package_id=mine.job.package_id, token="not-the-token", files=mine.job.files)
    engine = worker_db.bound_package_engine(
        lambda: psycopg.connect(_conninfo(db.name, APP_WORKER)), forged
    )
    try:
        with pytest.raises(Exception) as raised:
            package_read.bound(engine, forged)
        cause = raised.value.__cause__ or raised.value.__context__ or raised.value
        assert isinstance(raised.value, worker_db.GrantRefused) or isinstance(
            cause, worker_db.GrantRefused
        )
    finally:
        engine.dispose()


@pytest.mark.parametrize("how", ["withdrawn", "refused", "expired", "grant_ended"])
def test_a_package_that_stops_being_ready_while_it_is_read_gets_nothing_written(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    how: str,
) -> None:
    w = package(
        db,
        a,
        [
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
            ("id_front", PNG, made[script.PHOTO_ID_NAME]),
        ],
    )
    worlds.append(w)

    class Ending(FakeOcr):
        def read(self, image: bytes) -> OcrPage:
            page = super().read(image)
            if len(self.pictures) == 2:
                end(a, w.job.package_id, how)
            return page

    w.ocr = Ending()
    # The second picture was read and billed; its usage row is refused once the binding is
    # gone, so the bill is logged in the row's place and the task fails.
    with pytest.raises(Exception):  # noqa: B017  (the database's refusal, by any name)
        package_read.read(w.job, deps(w, tmp_path))
    assert w.files.text is None and reads(db, w.job.package_id) == []
    assert [row[5] for row in usage(db, w.job.package_id)] == [1]
    # Nor can the entry point write a row for it.
    package_read.record_failure(w.engine, w.job)
    assert reads(db, w.job.package_id) == []


def test_a_package_that_ends_after_its_last_page_gets_no_text_object_and_no_row(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    real = package_read.write_text_object

    def then_withdrawn(*args: Any, **kwargs: Any) -> bool:
        done = real(*args, **kwargs)
        end(a, w.job.package_id, "withdrawn")
        return done

    monkeypatch.setattr(package_read, "write_text_object", then_withdrawn)
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.NOT_BOUND
    assert w.files.text is None and reads(db, w.job.package_id) == []


# --- The text object and the module itself -------------------------------------------------------


def test_a_text_object_over_its_size_is_not_written(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    real = package_read.write_text_object
    monkeypatch.setattr(
        package_read, "write_text_object", lambda *a, **k: real(*a, **(k | {"limit": 300}))
    )
    assert package_read.read(w.job, deps(w, tmp_path)) == package_read.FAILED
    failed(db, w, "text_too_large", files=1, pages=1)


def test_every_reason_a_read_can_fail_for_is_a_code_the_database_takes() -> None:
    import re

    form = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
    assert all(form.fullmatch(reason) for reason in package_read.REASONS)
    # Eleven since Head 43: a tenant with no usable ingest model to read values with.
    assert len(set(package_read.REASONS)) == len(package_read.REASONS) == 11
    assert "no_ingest_model" in package_read.REASONS


def test_the_read_asks_no_model_and_names_no_key_itself() -> None:
    """No image and no text of a package goes to a Claude model from this module: it imports
    nothing that calls one. And it builds no key: the reading session does."""
    source = (WORKERS / "worker" / "package_read.py").read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    for forbidden in ("model", "ask", "embedding", "extract", "signers", "embed"):
        assert f"assay_workers.worker.{forbidden}" not in imported
    assert not any(name.startswith(("boto3", "assay_tss")) for name in imported)
    assert "uploads/" not in source and "converse" not in source.lower()
    files = (WORKERS / "package_files.py").read_text(encoding="utf-8")
    assert "uploads/" not in files and "text/" not in files
    assert "list_objects" not in files and "delete_object" not in files
