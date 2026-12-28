"""The forms inside a draft package's envelope (owner, 2026-12-27: Contract Analysis checked
against one of the tenant's envelope types, on a draft package).

The worker's read, with the task's way to tell an envelope's forms apart handed in
(`package_extract.envelope_for`), against a real PostgreSQL as `app_worker` bound to the
package's grant, with a stand-in for Bedrock. Then what it wrote, read by the API's own code
and held against an envelope type. Made-up files only.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_api import package_docs, typecheck
from assay_api.package_docs import FormsNotToldApart, NoEnvelopeFile, docs_of, envelope_forms
from assay_api.package_envelope import envelope_docs
from assay_workers.worker import package_extract, package_read, split
from assay_workers.worker.package_read import PackageDeps
from tests.unit.pgtest import TestDb, requires_db
from tests.unit.stage2 import PRICE
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_worker_stage3 import choose
from tests.unit.test_package_docs import PACKAGE, application, field, file, page, stored
from tests.unit.test_package_extract import (
    THRESHOLD,
    _field,
    by_name,
    careful,
    usage,
    with_values,
)
from tests.unit.test_package_extract import model_a as model_a
from tests.unit.test_package_read import PDF, World, package, reads
from tests.unit.test_package_read import made as made
from tests.unit.test_package_read import script as script
from tests.unit.test_package_read import worlds as worlds

SPLIT_THRESHOLD = 0.7
NOTICE = "41-notice-drawn-last.pdf"


def told_apart(
    w: World, tmp_path: Path, models: FakeModels, *, cap: Decimal = Decimal("3.00")
) -> PackageDeps:
    return dataclasses.replace(
        with_values(w, tmp_path, models, cap=cap),
        envelope=package_extract.envelope_for(
            w.engine,
            models,
            date_order="month_first",
            threshold=THRESHOLD,
            split_threshold=SPLIT_THRESHOLD,
        ),
    )


@pytest.fixture(scope="module")
def five(script: ModuleType) -> bytes:
    """Five one-page forms that no rule names, each under a title of its own."""
    found: bytes = script.notice_last_files()[NOTICE]
    return found


def titles_of(call: Call) -> dict[int, str]:
    """Each page's own title as a careful model quotes it: the first line that code itself
    would count as one."""
    said: dict[int, str] = {}
    before: str | None = None
    for number, text in sorted(call.pages.items()):
        said[number] = next(
            (
                line.strip()
                for line in text.splitlines()
                if line.strip() and split.own_title(text, line.strip(), before) is not None
            ),
            "",
        )
        before = text
    return said


def by_title(call: Call) -> dict[str, Any]:
    return {
        "pages": [
            {"page": n, "form_type": "general_form", "confidence": 0.9, "evidence": title}
            for n, title in titles_of(call).items()
        ]
    }


def title_only(call: Call) -> dict[str, Any]:
    """A general form's title, quoted from its page."""
    fields = []
    for number, title in titles_of(call).items():
        if title:
            fields.append(_field("title", title, number, title) | {"label": "Form title"})
    return {"fields": fields}


@requires_db
def test_the_forms_a_rule_names_are_told_apart_with_no_split_call_and_read(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, [("envelope", PDF, made["01-normal.pdf"])])
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, told_apart(w, tmp_path, models)) == package_read.READ

    (envelope,) = json.loads(w.files.text or b"")["files"]
    parts = envelope["parts"]
    assert [(p["form_type"], p["start_page"], p["end_page"], p["method"]) for p in parts] == [
        ("loan_application", 1, 1, "rule"),
        ("paystub", 2, 2, "rule"),
        ("audit_trail", 3, 3, "rule"),
    ]
    assert by_name(parts[0]["fields"])["applicant_name"]["value"] == "Jane Testperson"
    assert {f["page"] for f in parts[1]["fields"]} == {2}
    # An audit trail is named and not read: nothing of it is asked of a model.
    assert parts[2]["fields"] == [] and models.of("record_signing") == []
    assert models.of("assign_pages_with_evidence") == []
    # The file itself is no form, and no quote is kept.
    assert "form_type" not in envelope and all("quote" not in f for p in parts for f in p["fields"])
    said = envelope["parts_summary"]
    count = sum(len(p["fields"]) for p in parts)
    assert (said["parts"], said["pages_by_rule"], said["model_calls"]) == (3, 3, 2)
    assert said["fields"] == count and said["review"] == []
    assert reads(db, w.job.package_id) == [("read", None, 1, 3, 0, 0, count, 0, 2)]
    assert [(r[1], r[2]) for r in usage(db, w.job.package_id)] == [
        ("package_extract", 1),
        ("package_extract", 2),
    ]


@requires_db
def test_the_pages_no_rule_names_are_asked_of_the_model_once_and_the_pages_are_the_packages(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    five: bytes,
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    w = package(
        db,
        a,
        [("application", PDF, made[script.DRAFT_APPLICATION_NAME]), ("envelope", PDF, five)],
    )
    worlds.append(w)
    models = careful(assign_pages_with_evidence=by_title, record_general_form=title_only)
    assert package_read.read(w.job, told_apart(w, tmp_path, models)) == package_read.READ

    # The envelope is a package's first file, whatever order the files were added in.
    envelope, loan = json.loads(w.files.text or b"")["files"]
    # The other file is read as it always was.
    assert loan["form_type"] == "loan_application" and "parts" not in loan
    parts = envelope["parts"]
    assert [(p["form_type"], p["start_page"], p["end_page"], p["method"]) for p in parts] == [
        ("general_form", n, n, "model") for n in range(1, 6)
    ]
    assert all(p["fields"][0]["name"] == "title" for p in parts)
    [asked] = models.of("assign_pages_with_evidence")
    assert sorted(asked.pages) == [1, 2, 3, 4, 5]
    # Nothing of the application's page is in what the envelope's questions show.
    assert script.DRAFT_LOAN not in asked.text
    # The split call is a step of its own.
    steps = [(r[1], r[2]) for r in usage(db, w.job.package_id)]
    assert ("package_split", 1) in steps
    assert sorted(n for step, n in steps if step == "package_extract") == [1, 2, 3, 4, 5, 6]
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "Testperson" not in logged


@requires_db
def test_with_no_ingest_model_an_envelope_is_read_and_its_forms_are_not_told_apart(
    db: TestDb,
    a: Tenant,
    clean: None,
    made: dict[str, bytes],
    worlds: list[World],
    tmp_path: Path,
) -> None:
    choose(db, a.tenant, None)
    w = package(db, a, [("envelope", PDF, made["01-normal.pdf"])])
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, told_apart(w, tmp_path, models)) == package_read.READ
    raw = w.files.text or b""
    (envelope,) = json.loads(raw)["files"]
    assert "parts" not in envelope and models.calls == []
    assert len(envelope["pages"]) == 3
    with pytest.raises(FormsNotToldApart):
        envelope_forms(raw, w.job.package_id)


@requires_db
def test_a_question_the_cap_has_no_room_for_leaves_the_forms_not_told_apart(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    five: bytes,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, [("envelope", PDF, five)])
    worlds.append(w)
    models = careful()
    assert package_read.read(w.job, told_apart(w, tmp_path, models, cap=PRICE)) == "read"
    (envelope,) = json.loads(w.files.text or b"")["files"]
    assert models.calls == [] and "parts" not in envelope
    assert envelope["parts_summary"] == {"review": ["extraction_incomplete"], "model_calls": 0}


@requires_db
def test_what_the_read_wrote_is_held_against_a_type_and_the_summary_sees_none_of_it(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    five: bytes,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    """The two sides cannot drift apart unseen: the object the worker writes is what the
    API's code reads."""
    w = package(db, a, [("envelope", PDF, five)])
    worlds.append(w)
    models = careful(assign_pages_with_evidence=by_title, record_general_form=title_only)
    package_read.read(w.job, told_apart(w, tmp_path, models))
    raw = w.files.text or b""
    forms, names = envelope_forms(raw, w.job.package_id)
    assert forms == [typecheck.DocForms(1, ("general_form",))]
    titles = [n.title for n in names]
    assert len(titles) == 5 and all(titles)
    checked = typecheck.check(of_type(own(str(titles[2])), own("Qorvath rider")), forms, names)
    assert [f.state for f in checked.forms] == ["present", "not_found"]
    # The summary's documents have page texts and nothing more.
    [doc] = envelope_docs(raw, w.job.package_id)
    assert set(vars(doc)) == {"seq", "document_id", "file_name", "pages"}


def test_a_question_is_recorded_at_the_page_as_the_package_numbers_it() -> None:
    from assay_workers.worker import ask

    asked: ask.Question[Any] = ask.Question(
        step="split", instructions="", block="", tool=split.TOOL, max_tokens=1, page=2, check=dict
    )
    moved = package_extract._as_step(asked, "package_split", 3)
    assert (moved.step, moved.page) == ("package_split", 5)
    assert package_extract._as_step(asked).page == 2


# --- The API's reading of an envelope's forms -----------------------------------------------------


def own(title: str, *required: str, expected: bool = True) -> typecheck.FormOfType:
    return typecheck.FormOfType(0, title, (), None, expected, required)


def of_type(*forms: typecheck.FormOfType) -> typecheck.TypeOfEnvelope:
    return typecheck.TypeOfEnvelope(
        str(uuid.uuid4()),
        1,
        "ETEST",
        "Test set",
        tuple(dataclasses.replace(f, position=n) for n, f in enumerate(forms, start=1)),
    )


def part(form: str, first: Any = 1, last: Any = 1, fields: Any = ()) -> dict[str, Any]:
    return {
        "form_type": form,
        "start_page": first,
        "end_page": last,
        "method": "model",
        "confidence": 0.9,
        "fields": list(fields) if isinstance(fields, tuple) else fields,
    }


def envelope(*parts: Any, pages: int = 3) -> dict[str, Any]:
    return file("envelope", [page(f"Page {n}") for n in range(1, pages + 1)], parts=list(parts))


def test_a_form_inside_the_envelope_is_a_form_of_that_one_document_with_its_values() -> None:
    inside = envelope(
        part("loan_application", 1, 1, (field("loan_amount", "300000.00", 1, kind="amount"),)),
        part("general_form", 2, 2, (field("title", "Closing note", 2),)),
        part("id_document", 3, 3),
    )
    [doc] = docs_of(stored(inside), PACKAGE)
    assert doc.forms == ("loan_application", "general_form", "id_document")
    assert [(f.form, f.name, f.number) for f in doc.facts] == [
        ("loan_application", "loan_amount", Decimal("300000.00"))
    ]
    assert doc.id_pages == (3,)


def test_the_envelope_alone_is_held_against_a_type_and_not_what_was_added_beside_it() -> None:
    raw = stored(
        application(),
        envelope(part("paystub", 1, 1, (field("net_pay", "10.00", 1), field("employer_name", "")))),
    )
    forms, names = envelope_forms(raw, PACKAGE)
    # Document 2 of the analysis: the envelope. The application beside it is not here.
    assert forms == [typecheck.DocForms(2, ("paystub",))]
    assert [(n.document, n.name, n.page) for n in names] == [(2, "net_pay", 1)]


def test_a_general_forms_title_and_its_labels_answer_for_the_tenants_own_form() -> None:
    raw = stored(
        envelope(
            part(
                "general_form",
                1,
                2,
                (
                    field("title", "Vellmark Promissory Note", 1),
                    field("party", "Dana Testperson", 2, label="Zentrobor borrower"),
                    field("title", "Hidden", 1, masked=True),
                ),
            )
        )
    )
    forms, names = envelope_forms(raw, PACKAGE)
    assert [n.title for n in names] == ["Vellmark Promissory Note", None, None]
    checked = typecheck.check(
        of_type(own("Vellmark note", "Zentrobor borrower", "Maturity date")), forms, names
    )
    assert [f.state for f in checked.forms] == ["present"]
    assert [f.state for f in checked.fields] == ["filled", "not_filled"]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "general_form",
        part("no_such_form"),
        part("paystub", 0, 1),
        part("paystub", 2, 1),
        part("paystub", 1, 4),  # the file has three pages
        part("paystub", True, 1),
        part("paystub", "1", 1),
        part(7),  # type: ignore[arg-type]
    ],
)
def test_a_form_that_is_not_of_the_shape_the_read_writes_is_left_out_singly(bad: Any) -> None:
    raw = stored(envelope(bad, part("paystub", 3, 3)))
    assert envelope_forms(raw, PACKAGE)[0] == [typecheck.DocForms(1, ("paystub",))]
    assert docs_of(raw, PACKAGE)[0].forms == ("paystub",)


@pytest.mark.parametrize("fields", [None, "x", {"name": "title"}, ["title", None, {"name": 3}]])
def test_values_that_are_no_values_give_no_names(fields: Any) -> None:
    forms, names = envelope_forms(stored(envelope(part("general_form", 1, 1, fields))), PACKAGE)
    assert forms == [typecheck.DocForms(1, ("general_form",))] and names == []


def test_no_envelope_and_forms_not_told_apart_are_two_different_answers() -> None:
    with pytest.raises(NoEnvelopeFile):
        envelope_forms(stored(application()), PACKAGE)
    with pytest.raises(FormsNotToldApart):
        envelope_forms(stored(file("envelope", [page("x")])), PACKAGE)
    # An envelope in which nothing was found is told apart, and holds no form.
    assert envelope_forms(stored(envelope()), PACKAGE) == ([typecheck.DocForms(1, ())], [])


def test_only_an_envelope_has_forms_inside_it() -> None:
    other = file("other", [page("x")], parts=[part("paystub")])
    assert docs_of(stored(other), PACKAGE)[0].forms == ()
    assert package_docs.KIND_FORMS.get("envelope") is None
