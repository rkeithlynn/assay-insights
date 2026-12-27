"""Values from a draft package's files (temporary packages, slice 3, part 2c).

The read of `test_package_read`, with the task's way to read values handed in
(`package_extract.values_for`): against a real PostgreSQL as `app_worker` bound to the
package's grant, with a stand-in for Bedrock that answers from the text it is sent and keeps
every request it was handed.

Made-up files only: the test-file script's own pages and specimens.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import re
import uuid
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest

from assay_workers.worker import package_extract, package_read
from assay_workers.worker.model import ModelFailed
from assay_workers.worker.package_read import FormFile, PackageDeps
from tests.unit.pgtest import TestDb, requires_db
from tests.unit.stage2 import PRICE, ocr_page
from tests.unit.stage3 import Call, FakeModels, reads_the_package
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_migration_0039 import end
from tests.unit.test_db_worker_stage3 import PROFILE, add_model, choose
from tests.unit.test_package_read import JPEG, PDF, PNG, World, deps, package, reads
from tests.unit.test_package_read import made as made
from tests.unit.test_package_read import script as script
from tests.unit.test_package_read import worlds as worlds

pytestmark = requires_db

WORKERS = Path(__file__).resolve().parents[2] / "workers" / "assay_workers"
THRESHOLD = 0.7


def _field(
    name: str, value: str, page: int, quote: str, confidence: float = 0.95
) -> dict[str, Any]:
    return {"name": name, "value": value, "page": page, "confidence": confidence, "quote": quote}


def id_document(call: Call) -> dict[str, Any]:
    """A careful model, for the specimen ID's front."""
    fields: list[dict[str, Any]] = []
    for page, text in call.pages.items():
        if (m := re.search(r"Name: ([A-Za-z ]+)", text)) is not None:
            fields.append(_field("full_name", m[1].strip(), page, m[0].strip()))
        if (m := re.search(r"License number: (\S+)", text)) is not None:
            fields.append(_field("document_number", m[1], page, m[0]))
        if (m := re.search(r"Date of birth: (\d{4}-\d{2}-\d{2})", text)) is not None:
            fields.append(_field("date_of_birth", m[1], page, m[0]))
    return {"fields": fields}


def careful(**overrides: Any) -> FakeModels:
    return reads_the_package(record_id_document=id_document, **overrides)


@pytest.fixture
def model_a(db: TestDb, a: Tenant) -> uuid.UUID:
    """Tenant A's selected ingest model."""
    model = add_model(db, PROFILE)
    choose(db, a.tenant, model)
    return model


def with_values(
    w: World, tmp_path: Path, models: FakeModels, *, cap: Decimal = Decimal("3.00")
) -> PackageDeps:
    return dataclasses.replace(
        deps(w, tmp_path, cap=cap),
        values=package_extract.values_for(
            w.engine, models, date_order="month_first", threshold=THRESHOLD
        ),
    )


def usage(db: TestDb, package_id: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(db.url) as conn:
        return conn.execute(
            "SELECT service, step, page_no, model_id, document_id, attempt, job, tenant_id "
            "FROM assay.ai_usage WHERE package_id = %s ORDER BY service, page_no",
            (package_id,),
        ).fetchall()


def photographed(script: ModuleType) -> tuple[str, str]:
    """What Textract is taken to have read on the pay stub's picture and on the ID's front:
    the lines the pictures were drawn from."""
    _application, stub, front, _other = script.draft_pages()
    return "\n".join(stub), "\n".join(front)


def draft(made: dict[str, bytes], script: ModuleType) -> list[tuple[str, str, bytes]]:
    return [
        ("application", PDF, made[script.DRAFT_APPLICATION_NAME]),
        ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
        ("id_front", PNG, made[script.PHOTO_ID_NAME]),
        ("id_back", JPEG, made[script.PHOTO_ID_BACK_JPEG_NAME]),
        ("other", PDF, made["01-normal.pdf"]),
    ]


def by_name(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f["name"]: f for f in fields}


# --- The files that are forms --------------------------------------------------------------------


def test_the_files_that_are_forms_are_read_for_their_values(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    w = package(db, a, draft(made, script))
    worlds.append(w)
    stub_text, front_text = photographed(script)
    w.ocr.answers = [ocr_page(stub_text), ocr_page(front_text), ocr_page("BACK OF A LICENSE")]
    models = careful()

    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.READ

    stored = json.loads(w.files.text or b"")
    application, stub, front, back, other = stored["files"]
    assert [f["kind"] for f in stored["files"]] == [
        "application",
        "paystub",
        "id_front",
        "id_back",
        "other",
    ]
    # The person's choice of kind decides the form.
    assert application["form_type"] == "loan_application"
    assert stub["form_type"] == "paystub" and front["form_type"] == "id_document"
    # The back of an ID and a file of another kind are not read for values.
    for not_a_form in (back, other):
        assert "form_type" not in not_a_form and "fields" not in not_a_form

    loan = by_name(application["fields"])
    assert loan["applicant_name"]["value"] == script.DRAFT_APPLICANT
    assert loan["loan_number"]["value"] == script.DRAFT_LOAN
    assert loan["applicant_name"]["grounded"] is True and loan["applicant_name"]["page"] == 1
    pay = by_name(stub["fields"])
    assert pay["employee_name"]["value"] == script.DRAFT_APPLICANT
    # A field's page is its page within its own file: the picture is page 2 of the package.
    assert {f["page"] for f in stub["fields"]} == {1}
    assert pay["net_pay"]["kind"] == "amount" and pay["net_pay"]["grounded"] is True
    card = by_name(front["fields"])
    assert card["full_name"]["value"] == script.DRAFT_APPLICANT
    # A sensitive value: its last four characters, and no more.
    assert card["document_number"] == card["document_number"] | {"value": "0053", "masked": True}
    assert card["full_name"]["masked"] is False
    # No quote is kept, and no field holds the whole number.
    every = application["fields"] + stub["fields"] + front["fields"]
    assert all("quote" not in f for f in every)
    assert "E000-5555-0053" not in json.dumps([f for f in every])
    assert set(every[0]) == {
        "name",
        "label",
        "value",
        "masked",
        "page",
        "confidence",
        "grounded",
        "grounded_by",
        "text_layer_match",
        "as_written",
        "parts_disagreed",
        "label_check",
        "kind",
    }

    said = stored["values"]
    assert said["forms"] == 3 and said["fields"] == len(every) and said["model_calls"] == 3
    assert said["fields_flagged"] == 0 and said["review"] == [] and said["answers_refused"] == {}
    assert said["field_threshold"] == THRESHOLD and said["model_version"].startswith(PROFILE)

    # The record: the read's counts, with the fields and the calls.
    assert reads(db, w.job.package_id) == [("read", None, 5, 7, 3, 0, len(every), 0, 3)]
    # One usage row a model call, under this step's name, for the tenant's own model, with
    # the page as the package numbers it; and the Textract pages as before.
    assert usage(db, w.job.package_id) == [
        ("bedrock", "package_extract", n, model_a, None, None, "ingest", a.tenant)
        for n in (1, 2, 3)
    ] + [("textract", "package_text", n, None, None, None, "ingest", a.tenant) for n in (2, 3, 4)]

    # What a model was sent: text, in the extract step's own requests, and nothing else.
    assert sorted(call.tool.name for call in models.calls) == [
        "record_id_document",
        "record_loan_application",
        "record_paystub",
    ]
    for call in models.calls:
        assert isinstance(call.text, str) and "PNG" not in call.text
        assert len(call.pages) == 1
    # The pictures went to Textract, and to nothing else.
    assert len(w.ocr.pictures) == 3
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "Testperson" not in logged and "E000-5555-0053" not in logged


def test_a_package_with_no_form_file_asks_no_model_and_needs_none(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    # No ingest model is chosen for the tenant at all.
    choose(db, a.tenant, None)
    w = package(
        db,
        a,
        [
            ("envelope", PDF, made["01-normal.pdf"]),
            ("id_back", PNG, made[script.PHOTO_ID_BACK_NAME]),
        ],
    )
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.READ
    stored = json.loads(w.files.text or b"")
    assert "values" not in stored and all("fields" not in f for f in stored["files"])
    assert models.calls == []
    assert reads(db, w.job.package_id) == [("read", None, 2, 4, 1, 0, 0, 0, 0)]


def test_a_form_file_with_no_text_is_asked_nothing(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    from assay_workers.worker.ocr import PageRefused

    w = package(db, a, [("paystub", PNG, made[script.PHOTO_STUB_NAME])])
    worlds.append(w)
    w.ocr.answers = [PageRefused("UnsupportedDocumentException")]
    models = careful()
    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.READ
    assert models.calls == []
    (stub,) = json.loads(w.files.text or b"")["files"]
    assert "form_type" not in stub


def test_a_tenant_with_no_usable_ingest_model_ends_the_read_by_name(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    choose(db, a.tenant, None)
    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.FAILED
    assert w.files.text is None and models.calls == []
    assert [(r[0], r[1]) for r in reads(db, w.job.package_id)] == [("failed", "no_ingest_model")]


def test_a_value_that_is_not_on_its_page_is_kept_and_flagged(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    def invents(call: Call) -> dict[str, Any]:
        return {
            "fields": [
                _field("applicant_name", "Someone Else", 1, "Borrower: Someone Else"),
                _field("loan_number", script.DRAFT_LOAN, 1, f"Loan number: {script.DRAFT_LOAN}"),
            ]
        }

    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    models = careful(record_loan_application=invents)
    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.READ
    stored = json.loads(w.files.text or b"")
    fields = by_name(stored["files"][0]["fields"])
    assert fields["applicant_name"]["grounded"] is False
    assert fields["loan_number"]["grounded"] is True
    assert stored["values"]["fields_flagged"] == 1
    assert stored["values"]["review"] == ["ungrounded_value"]
    assert reads(db, w.job.package_id) == [("read", None, 1, 1, 0, 0, 2, 1, 1)]


def test_a_call_the_cost_cap_has_no_room_for_is_not_sent_and_the_values_say_so(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, [("paystub", PNG, made[script.PHOTO_STUB_NAME])])
    worlds.append(w)
    w.ocr.answers = [ocr_page(photographed(script)[0])]
    models = careful()
    # Room for the picture's one Textract page, and for no model call's worst case.
    cap = PRICE + Decimal("0.0001")
    assert package_read.read(w.job, with_values(w, tmp_path, models, cap=cap)) == "read"
    stored = json.loads(w.files.text or b"")
    assert models.calls == []
    assert stored["values"]["review"] == ["extraction_incomplete"]
    assert stored["values"]["model_calls"] == 0 and stored["files"][0]["fields"] == []
    assert [row[0] for row in usage(db, w.job.package_id)] == ["textract"]


def test_bedrock_failing_the_task_is_the_tasks_failure(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    def refuses(call: Call) -> dict[str, Any]:
        raise ModelFailed("AccessDeniedException")

    w = package(
        db,
        a,
        [
            ("application", PDF, made[script.DRAFT_APPLICATION_NAME]),
            ("paystub", PNG, made[script.PHOTO_STUB_NAME]),
        ],
    )
    worlds.append(w)
    w.ocr.answers = [ocr_page(photographed(script)[0])]
    models = careful(record_paystub=refuses)
    with pytest.raises(ModelFailed):
        package_read.read(w.job, with_values(w, tmp_path, models))
    assert w.files.text is None and reads(db, w.job.package_id) == []
    # The call that returned was billed, and is recorded; so is the Textract page.
    assert [(row[0], row[2]) for row in usage(db, w.job.package_id)] == [
        ("bedrock", 1),
        ("textract", 2),
    ]


def test_a_package_that_ends_while_its_values_are_read_gets_nothing_written(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)

    def then_withdrawn(call: Call) -> dict[str, Any]:
        end(a, w.job.package_id, "withdrawn")
        return {"fields": []}

    models = careful(record_loan_application=then_withdrawn)
    # The call was billed; its usage row is refused once the binding is gone, so the bill is
    # logged in the row's place and the task fails.
    with pytest.raises(Exception):  # noqa: B017  (the database's refusal, by any name)
        package_read.read(w.job, with_values(w, tmp_path, models))
    assert w.files.text is None and reads(db, w.job.package_id) == []
    assert usage(db, w.job.package_id) == []


def test_another_tenants_model_is_never_the_one_a_package_is_read_with(
    db: TestDb,
    a: Tenant,
    b: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    other = add_model(db, PROFILE, price_in="3.30")
    choose(db, b.tenant, other)
    w = package(db, a, [("application", PDF, made[script.DRAFT_APPLICATION_NAME])])
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, with_values(w, tmp_path, models)) == package_read.READ
    assert {row[3] for row in usage(db, w.job.package_id)} == {model_a}
    (call,) = models.calls
    assert call.profile_id.endswith(model_a.hex[:8])


# --- Which files are forms -----------------------------------------------------------------------


def test_the_files_that_are_forms_and_their_pages_as_the_package_numbers_them() -> None:
    files = [
        ("envelope", 17, True),
        ("application", 3, True),
        ("paystub", 1, True),
        ("paystub", 1, False),  # no text at all: asked nothing
        ("id_front", 1, True),
        ("id_back", 1, True),
        ("other", 2, True),
    ]
    assert package_read.form_files(files) == [
        FormFile(index=1, form_type="loan_application", first=18, last=20),
        FormFile(index=2, form_type="paystub", first=21, last=21),
        FormFile(index=4, form_type="id_document", first=23, last=23),
    ]
    assert package_read.form_files([("envelope", 5, True), ("other", 1, True)]) == []
    assert package_read.form_files([]) == []


# --- The two modules -----------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_the_module_that_asks_a_model_is_handed_no_file_and_the_read_asks_none() -> None:
    """No picture goes to a model: the module that asks one imports nothing that fetches,
    opens or draws a file, and no reader of Textract. The read, which holds the files,
    imports nothing that asks a model: the two meet only at the entry point."""
    asks = _imports(WORKERS / "worker" / "package_extract.py")
    for forbidden in (
        "assay_workers.package_files",
        "assay_workers.sandbox",
        "assay_workers.sandbox.runner",
        "assay_workers.worker.ocr",
        "assay_workers.worker.text",
        "boto3",
    ):
        assert forbidden not in asks
    reads_files = _imports(WORKERS / "worker" / "package_read.py")
    for forbidden in ("model", "ask", "extract", "embedding", "package_extract"):
        assert f"assay_workers.worker.{forbidden}" not in reads_files
    entry = (WORKERS / "worker" / "__main__.py").read_text(encoding="utf-8")
    assert "values=package_extract.values_for(" in entry
