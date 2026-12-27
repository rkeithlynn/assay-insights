"""What the task that reads a draft package is handed, and how it reaches the package's
files (temporary packages, slice 3, part 2b). No database and no AWS: the list's own checks,
the entry point's refusals, and the reading session's two calls against a stand-in for S3.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_db import packages
from assay_db.models import PACKAGE_FILE_KINDS, PACKAGE_MEDIA_TYPES
from assay_tss.models import StorageAccess
from assay_workers import package_files
from assay_workers.worker import __main__ as entry
from assay_workers.worker import package_job
from assay_workers.worker.package_job import BadJob, FileSpec
from tests.unit.step6 import context

SHA = "ab" * 32
ONE: dict[str, Any] = {
    "file_id": "0b8f7a52-5b0c-4d0e-9a51-0d1c1a3f5e77",
    "kind": "paystub",
    "media_type": "image/png",
    "size_bytes": 1200,
    "sha256": SHA,
}


def listed(*files: Any) -> str:
    return json.dumps(list(files))


def another(**changes: Any) -> dict[str, Any]:
    return ONE | {"file_id": str(uuid.uuid4()), "sha256": uuid.uuid4().hex * 2} | changes


# --- The list ------------------------------------------------------------------------------------


def test_the_list_is_read_into_its_files_in_the_kinds_order() -> None:
    back = another(kind="id_back")
    envelope = another(kind="envelope", media_type="application/pdf")
    stub_a, stub_b = (
        another(file_id="ffffffff-0000-4000-8000-000000000001"),
        another(file_id="00000000-0000-4000-8000-000000000001"),
    )
    files = package_job.files_from(listed(back, stub_a, envelope, stub_b))
    assert [f.kind for f in files] == ["envelope", "paystub", "paystub", "id_back"]
    # Within a kind, by ID: the same list always gives the same order.
    assert [str(f.file_id) for f in files[1:3]] == [stub_b["file_id"], stub_a["file_id"]]
    assert files[0] == FileSpec(
        uuid.UUID(envelope["file_id"]), "envelope", "application/pdf", 1200, envelope["sha256"]
    )
    # What the claim step writes is what the task reads.
    assert package_job.files_from(package_job.listed(files)) == files


def test_the_kinds_the_media_types_and_the_limits_are_the_packages_own() -> None:
    assert tuple(package_job.KIND_ORDER) == PACKAGE_FILE_KINDS
    assert package_job.MAX_FILES == packages.MAX_FILES
    assert max(packages.MAX_PDF_BYTES, packages.MAX_IMAGE_BYTES) == package_job.MAX_FILE_BYTES
    for kind in PACKAGE_FILE_KINDS:
        for media in PACKAGE_MEDIA_TYPES:
            assert package_job.files_from(listed(another(kind=kind, media_type=media)))
    # Twelve files of the longest form fit in the list's limit.
    twelve = package_job.listed(
        [FileSpec(uuid.uuid4(), "application", "application/pdf", 104857600, SHA)] * 12
    )
    assert len(twelve) <= package_job.MAX_LIST_CHARS


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "{}",
        "[]",
        json.dumps([ONE] * 2),  # a file twice
        listed(*[another() for _ in range(13)]),
        listed({k: v for k, v in ONE.items() if k != "sha256"}),
        listed(ONE | {"file_name": "stub.png"}),  # no name is ever handed over
        listed(ONE | {"s3_key": "uploads/x/y"}),  # nor a key
        listed(ONE | {"kind": "passport"}),
        listed(ONE | {"media_type": "image/gif"}),
        listed(ONE | {"size_bytes": 0}),
        listed(ONE | {"size_bytes": -5}),
        listed(ONE | {"size_bytes": 104857601}),
        listed(ONE | {"size_bytes": True}),
        listed(ONE | {"size_bytes": "1200"}),
        listed(ONE | {"sha256": SHA.upper()}),
        listed(ONE | {"sha256": SHA[:-1]}),
        listed(ONE | {"file_id": "not-an-id"}),
        listed(ONE | {"file_id": ONE["file_id"].upper()}),
        listed(ONE | {"file_id": 7}),
        listed("a file"),
        "[" + " " * 5000 + "]",
    ],
)
def test_anything_but_a_packages_list_is_refused(text: str) -> None:
    with pytest.raises(BadJob):
        package_job.files_from(text)


def test_a_refusal_never_repeats_what_was_handed_over() -> None:
    marker = "MARKER-7f3a"
    for text in (
        listed(ONE | {"kind": marker}),
        listed(ONE | {"file_id": marker}),
        listed(ONE | {marker: 1}),
        marker,
    ):
        with pytest.raises(BadJob) as refused:
            package_job.files_from(text)
        assert marker not in str(refused.value)


def test_the_job_is_a_package_a_token_and_a_list_and_the_token_is_never_shown() -> None:
    package = str(uuid.uuid4())
    job = package_job.job_from(package, "s3cr3t-token", listed(ONE))
    assert str(job.package_id) == package and len(job.files) == 1
    assert "s3cr3t" not in repr(job) and "s3cr3t" not in str(job)
    for bad in (
        ("not-an-id", "t", listed(ONE)),
        (package, "", listed(ONE)),
        (package, "a:b", listed(ONE)),
    ):
        with pytest.raises(BadJob):
            package_job.job_from(*bad)


# --- The entry point -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "missing_or_bad",
    [
        {"PACKAGE_ID": None},
        {"WORKER_TOKEN": None},
        {"PACKAGE_FILES": None},
        {"PACKAGE_ID": "not-an-id"},
        {"PACKAGE_FILES": "[]"},
        {"TEXT_QUALITY_THRESHOLD": None},
        {"TEXTRACT_PRICE_PER_PAGE": "a price"},
        {"ATTEMPT_COST_CAP": None},
    ],
)
def test_a_task_started_without_a_usable_package_or_settings_does_nothing(
    missing_or_bad: dict[str, str | None], caplog: pytest.LogCaptureFixture
) -> None:
    env: dict[str, str] = {
        "WORKER_COMMAND": "package",
        "PACKAGE_ID": str(uuid.uuid4()),
        "WORKER_TOKEN": "s3cr3t-token",
        "PACKAGE_FILES": listed(ONE),
        "TEXT_QUALITY_THRESHOLD": "0.9",
        "TEXT_MAX_PAGES": "1000",
        "TEXTRACT_PRICE_PER_PAGE": "0.0015",
        "FIELD_CONFIDENCE_THRESHOLD": "0.7",
        "SPLIT_CONFIDENCE_THRESHOLD": "0.7",
        "ATTEMPT_COST_CAP": "3.00",
    }
    for key, value in missing_or_bad.items():
        if value is None:
            del env[key]
        else:
            env[key] = value
    # No storage endpoint and no database are in this environment: a task that got past its
    # own checks would fail on them by name, not return the code of a refused start.
    assert entry.run_package(env) == entry.EXIT_FAILED
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "s3cr3t" not in logged and SHA not in logged


def test_the_entry_point_runs_a_package_only_when_told_to(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    def ran_as(what: str) -> Any:
        def run(env: Any) -> int:
            ran.append(what)
            return 0

        return run

    monkeypatch.setattr(entry, "run_package", ran_as("package"))
    monkeypatch.setattr(entry, "run_job", ran_as("document"))
    monkeypatch.setattr(entry, "run_probe", ran_as("probe"))
    monkeypatch.setattr(entry, "harden", lambda: None)
    assert entry.main({"WORKER_COMMAND": "package"}) == 0
    assert entry.main({"WORKER_COMMAND": "probe"}) == 0
    assert entry.main({}) == 0
    assert entry.main({"WORKER_COMMAND": "Package"}) == 0
    assert ran == ["package", "probe", "document", "document"]


# --- The reading session -------------------------------------------------------------------------


class Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def iter_chunks(self, size: int) -> Any:
        for start in range(0, len(self._data), 7):
            yield self._data[start : start + 7]


class S3:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_object", kwargs))
        return {"Body": Body(self.objects[kwargs["Key"]])}

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        body = kwargs.pop("Body")
        self.calls.append(("put_object", kwargs))
        self.objects[kwargs["Key"]] = body.read()
        return {}


def session(package_id: uuid.UUID, s3: S3) -> Any:
    ctx = context(uuid.uuid4(), StorageAccess.CASE_READ).model_copy(
        update={"package_id": package_id}
    )
    files = package_files.S3PackageFiles(ctx)
    files._s3 = s3  # type: ignore[assignment]
    return files, ctx


def test_a_file_is_fetched_by_its_id_and_its_digest_is_of_the_bytes_that_arrived(
    tmp_path: Path,
) -> None:
    package_id, file_id = uuid.uuid4(), uuid.uuid4()
    body = b"%PDF-1.7 made up bytes of a file" * 3
    s3 = S3({f"uploads/{package_id}/{file_id}": body})
    files, ctx = session(package_id, s3)
    target = tmp_path / "file-1.pdf"
    assert files.download(file_id, target, limit=len(body)) == (
        hashlib.sha256(body).hexdigest(),
        len(body),
    )
    assert target.read_bytes() == body
    assert s3.calls == [
        ("get_object", {"Bucket": ctx.cases_bucket, "Key": f"uploads/{package_id}/{file_id}"})
    ]
    # One byte more than was registered: nothing is kept.
    with pytest.raises(package_files.TooLong):
        files.download(file_id, target, limit=len(body) - 1)
    assert not target.exists()


def test_the_text_object_is_written_at_the_packages_one_key(tmp_path: Path) -> None:
    package_id = uuid.uuid4()
    s3 = S3({})
    files, ctx = session(package_id, s3)
    source = tmp_path / "text.json"
    source.write_bytes(b'{"schema":1}')
    files.put_text(source)
    assert s3.calls == [
        (
            "put_object",
            {
                "Bucket": ctx.cases_bucket,
                "Key": f"text/{package_id}.json",
                "ContentType": "application/json",
            },
        )
    ]
    assert s3.objects == {f"text/{package_id}.json": b'{"schema":1}'}


@pytest.mark.parametrize(
    "access",
    [a for a in StorageAccess if a is not StorageAccess.CASE_READ],
)
def test_only_the_reading_session_reaches_a_packages_files(access: StorageAccess) -> None:
    with pytest.raises(ValueError, match="CASE_READ"):
        package_files.S3PackageFiles(
            context(uuid.uuid4(), access).model_copy(update={"package_id": uuid.uuid4()})
        )
    # And never without its one package.
    with pytest.raises(ValueError, match="CASE_READ"):
        package_files.S3PackageFiles(context(uuid.uuid4(), StorageAccess.CASE_READ))
