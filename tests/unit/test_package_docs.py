"""A draft package's text object as an analysis's documents, and the name across a package
(owner, 2026-12-27: "on the application, on the pay stub, on the front of the ID, and in the
PDF417 barcode on the back of a driver's license").

Made-up values only. The last tests run the worker's own read of the made-up draft package
(against a real PostgreSQL) and hand what it wrote to `docs_of`, so the two cannot drift
apart unseen.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import uuid
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_api import analysis, package_docs, package_envelope, package_text, summary
from assay_api.package_docs import docs_of
from assay_api.package_envelope import NoEnvelope, envelope_docs
from assay_api.package_text import NotAPackageText, files_of
from assay_db.models import PACKAGE_FILE_KINDS
from assay_workers.worker import package_read
from tests.unit.pgtest import TestDb, requires_db
from tests.unit.stage2 import ocr_page
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_package_extract import careful, draft, photographed, with_values
from tests.unit.test_package_extract import model_a as model_a
from tests.unit.test_package_read import World, package
from tests.unit.test_package_read import made as made
from tests.unit.test_package_read import script as script
from tests.unit.test_package_read import worlds as worlds

PACKAGE = uuid.UUID("7d0c1e0a-3b1f-4d53-9d55-0d6a4f1f2a01")
TODAY = dt.date(2026, 12, 27)
APPLICANT = "Dana Testperson"
OTHER = "Riley Otherperson"
MARKER = "ZZMARKERZZ"


def field(name: str, value: Any, page: Any = 1, **over: Any) -> dict[str, Any]:
    return {
        "name": name,
        "label": None,
        "value": value,
        "masked": False,
        "page": page,
        "confidence": 0.95,
        "grounded": True,
        "grounded_by": "quote",
        "text_layer_match": None,
        "as_written": None,
        "parts_disagreed": False,
        "label_check": "label_matches",
        "kind": "text",
    } | over


def page(text: str, source: str = "native") -> dict[str, Any]:
    return {"page": 1, "source": source, "text": text, "words": []}


def file(kind: str, pages: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    return {
        "file_id": str(uuid.uuid4()),
        "kind": kind,
        "media_type": "application/pdf",
        "sha256": "0" * 64,
        "kind_check": "not_checked",
        "pages": pages,
    } | more


def card(name: str = APPLICANT.upper(), **over: Any) -> dict[str, Any]:
    return {
        "family_name": "TESTPERSON",
        "given_names": "DANA",
        "suffix": None,
        "full_name": name,
        "name_truncated": False,
        "date_of_birth": "1980-01-01",
        "issue_date": "2025-02-10",
        "expiry_date": "2033-02-10",
        "jurisdiction": "ZZ",
        "country": "USA",
        "elements_unread": 0,
    } | over


def back(name: str = APPLICANT.upper()) -> dict[str, Any]:
    return file("id_back", [page("BACK OF A LICENSE", "ocr")], barcode="read", license=card(name))


def stored(*files: dict[str, Any], **head: Any) -> bytes:
    return json.dumps(
        {"schema": 1, "package_id": str(PACKAGE), "threshold": 0.9, "ocr_rules": 4}
        | head
        | {"files": list(files)}
    ).encode()


def application(name: str = APPLICANT) -> dict[str, Any]:
    return file(
        "application",
        [page(f"Loan Application\nApplicant: {name}"), page("Page 2 of 2")],
        form_type="loan_application",
        fields=[
            field("applicant_name", name),
            field("loan_amount", "250000.00", 2, kind="amount"),
            field("application_date", "2026-10-28", 2, kind="date"),
        ],
    )


def stub(name: str = APPLICANT) -> dict[str, Any]:
    return file(
        "paystub",
        [page(f"PAY STUB\nEmployee: {name}", "ocr")],
        form_type="paystub",
        fields=[field("employee_name", name)],
    )


def front(name: str = APPLICANT) -> dict[str, Any]:
    return file(
        "id_front",
        [page(f"DRIVER LICENSE\nName: {name}", "ocr")],
        form_type="id_document",
        fields=[field("full_name", name)],
    )


def names(found: list[analysis.Finding]) -> list[analysis.Finding]:
    return [f for f in found if f.code == "name_differs"]


# --- The object as documents ---------------------------------------------------------------------


def test_each_file_is_a_document_of_the_analysis_in_the_objects_order() -> None:
    files = [application(), stub(), stub(), front(), back(), file("other", [page("A letter.")])]
    docs = docs_of(stored(*files), PACKAGE)

    assert [d.seq for d in docs] == [1, 2, 3, 4, 5, 6]
    assert [d.document_id for d in docs] == [uuid.UUID(f["file_id"]) for f in files]
    # Where a stored document's file name stands: the kind, in fixed words.
    assert [d.file_name for d in docs] == [
        "Loan application",
        "Pay stub",
        "Pay stub 2",
        "ID (front)",
        "ID (back)",
        "Other file",
    ]
    assert docs[0].pages == {
        1: f"Loan Application\nApplicant: {APPLICANT}",
        2: "Page 2 of 2",
    }
    assert docs[0].ocr_pages == frozenset() and docs[1].ocr_pages == frozenset({1})
    assert [d.forms for d in docs] == [
        ("loan_application",),
        ("paystub",),
        ("paystub",),
        ("id_document",),
        ("id_document",),
        (),
    ]
    # An ID's front and back are the pages looked at for a machine-readable zone.
    assert [d.id_pages for d in docs] == [(), (), (), (1,), (1,), ()]
    assert all(d.signers == [] and d.events == [] and d.trail_pages == () for d in docs)


def test_a_values_number_and_date_are_read_from_its_stored_form() -> None:
    [doc] = docs_of(stored(application()), PACKAGE)

    assert doc.facts == [
        analysis.Fact("loan_application", "applicant_name", APPLICANT, None, None, 1),
        analysis.Fact(
            "loan_application", "loan_amount", "250000.00", Decimal("250000.00"), None, 2
        ),
        analysis.Fact(
            "loan_application", "application_date", "2026-10-28", None, dt.date(2026, 10, 28), 2
        ),
    ]


def test_a_value_that_cannot_be_read_as_its_kind_has_none_and_refuses_nothing() -> None:
    form = application()
    form["fields"] = [
        field("loan_amount", "$250,000", kind="amount"),
        field("application_date", "2026-02-30", kind="date"),
        field("application_date", "October 2026", kind="date"),
        field("loan_term_months", "30 years", kind="integer"),
    ]
    [doc] = docs_of(stored(form), PACKAGE)

    assert [(f.value, f.number, f.date) for f in doc.facts] == [
        ("$250,000", None, None),
        ("2026-02-30", None, None),
        ("October 2026", None, None),
        ("30 years", None, None),
    ]


def test_the_kind_is_the_forms_own_and_never_what_the_object_says() -> None:
    form = application()
    # The object calls a name a number; the form's schema says it is text.
    form["fields"] = [field("applicant_name", "12345", kind="amount")]
    [doc] = docs_of(stored(form), PACKAGE)

    assert doc.facts == [
        analysis.Fact("loan_application", "applicant_name", "12345", None, None, 1)
    ]


@pytest.mark.parametrize(
    "entry",
    [
        field("applicant_name", APPLICANT, grounded=False),
        field("applicant_name", APPLICANT, grounded="yes"),
        field("applicant_name", APPLICANT, masked=True),
        field("applicant_name", APPLICANT, masked=None),
        field("applicant_name", APPLICANT, label_check="another_label"),
        field("applicant_name", APPLICANT, label_check="role_term_differs"),
        field("no_such_field", APPLICANT),
        field("employee_name", APPLICANT),  # another form's name
        field("applicant_name", ""),
        field("applicant_name", 7),
        field("applicant_name", None),
        field("applicant_name", APPLICANT, 0),
        field("applicant_name", APPLICANT, 3),  # the file has two pages
        field("applicant_name", APPLICANT, True),
        field("applicant_name", APPLICANT, "1"),
        "applicant_name",
        None,
    ],
)
def test_a_value_code_may_not_compare_is_left_out_singly(entry: Any) -> None:
    form = application()
    form["fields"] = [entry, field("loan_number", "TEST-900", kind="code")]
    [doc] = docs_of(stored(form), PACKAGE)

    assert [(f.name, f.value) for f in doc.facts] == [("loan_number", "TEST-900")]


@pytest.mark.parametrize("fields", [None, "x", {"name": "applicant_name"}, 3])
def test_fields_that_are_no_list_give_no_facts(fields: Any) -> None:
    form = application()
    form["fields"] = fields

    assert docs_of(stored(form), PACKAGE)[0].facts == []


def test_a_file_is_read_as_the_form_its_kind_says_and_no_other() -> None:
    wrong = application()
    wrong["form_type"] = "paystub"
    wrong["fields"] = [field("employee_name", APPLICANT)]
    other = file("other", [page("x")], form_type="loan_application", fields=application()["fields"])
    unread = file("paystub", [page("", "ocr")])
    docs = docs_of(stored(wrong, other, unread), PACKAGE)

    assert [d.forms for d in docs] == [(), (), ()]
    assert all(d.facts == [] for d in docs)


# --- The name in the barcode ---------------------------------------------------------------------


def test_the_barcodes_name_is_a_fact_of_the_back_of_the_id() -> None:
    [doc] = docs_of(stored(back()), PACKAGE)

    assert doc.facts[0] == analysis.Fact(
        "id_document", analysis.BARCODE_NAME, APPLICANT.upper(), None, None, 1
    )
    # Since 2026-12-28 its date of birth and its expiry date are facts too
    # (`test_package_barcode_dates.py`), and nothing else: not its issue date, not its issuer.
    assert {f.name for f in doc.facts} == {
        "barcode_name",
        "barcode_date_of_birth",
        "barcode_expiry_date",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"barcode": "no_barcode"},
        {"barcode": "not_a_license"},
        {"barcode": None},
        {"license": None},
        {"license": "DANA TESTPERSON"},
        {"license": card(name_truncated=True)},
        {"license": card(name_truncated=None)},
        {"license": card(full_name=None)},
        {"license": card(full_name="   ")},
        {"license": card(full_name=7)},
        {"license": card(full_name="DANA\x00TESTPERSON")},
        {"license": card(full_name="DANA \x1b[31mTESTPERSON")},
        {"license": card(full_name="D" * 201)},
        {"kind": "id_front"},
        {"kind": "other"},
        {"pages": []},
    ],
)
def test_a_barcodes_name_is_used_only_where_it_may_be_compared(change: dict[str, Any]) -> None:
    [doc] = docs_of(stored(back() | change), PACKAGE)

    assert [f for f in doc.facts if f.name == analysis.BARCODE_NAME] == []


def test_a_barcodes_name_has_its_spacing_made_single() -> None:
    [doc] = docs_of(stored(back() | {"license": card(full_name=" DANA \n TESTPERSON ")}), PACKAGE)

    names_read = [f.value for f in doc.facts if f.name == analysis.BARCODE_NAME]
    assert names_read == ["DANA TESTPERSON"]


# --- The name across a package -------------------------------------------------------------------


def test_one_name_on_all_four_is_no_finding() -> None:
    docs = docs_of(stored(application(), stub(), front(), back()), PACKAGE)

    assert names(analysis.code_findings(docs, TODAY)) == []
    givers, relation = analysis._names_compared(docs)
    # All four gave a name, the back of the ID among them.
    assert givers == [1, 2, 3, 4] and relation == analysis._AGREE


def test_a_barcode_that_names_someone_else_is_a_finding_that_says_it_is_the_barcode() -> None:
    docs = docs_of(stored(application(), stub(), front(), back(OTHER.upper())), PACKAGE)

    [finding] = names(analysis.code_findings(docs, TODAY))
    assert finding.source == "code" and finding.subject == "applicant_name"
    assert finding.statement == (
        "The documents do not give one name for the applicant: "
        f'"{APPLICANT}" (D1, page 1); "{OTHER.upper()}" (D4, the barcode on page 1).'
    )
    assert [(p.seq, p.page, p.quote) for p in finding.places] == [
        (1, 1, APPLICANT),
        (4, 1, OTHER.upper()),
    ]
    assert analysis._names_compared(docs) == ([1, 2, 3, 4], analysis._DIFFER)


def test_each_of_the_four_places_can_be_the_one_that_differs() -> None:
    for files, seq, where in [
        ((application(OTHER), stub(), front(), back()), 2, "(D2, page 1)"),
        ((application(), stub(OTHER), front(), back()), 2, "(D2, page 1)"),
        ((application(), stub(), front(OTHER), back()), 3, "(D3, page 1)"),
        ((application(), stub(), front(), back(OTHER)), 4, "(D4, the barcode on page 1)"),
    ]:
        [finding] = names(analysis.code_findings(docs_of(stored(*files), PACKAGE), TODAY))
        assert where in finding.statement, where
        assert seq in [p.seq for p in finding.places]


def test_with_no_application_the_front_and_the_barcode_must_still_be_one_person() -> None:
    same = docs_of(stored(front(), back()), PACKAGE)
    differ = docs_of(stored(front(), back(OTHER)), PACKAGE)

    assert names(analysis.code_findings(same, TODAY)) == []
    [finding] = names(analysis.code_findings(differ, TODAY))
    assert "(D2, the barcode on page 1)" in finding.statement


def test_a_middle_name_or_capitals_in_the_barcode_are_no_difference() -> None:
    docs = docs_of(stored(application(), back("DANA Q TESTPERSON")), PACKAGE)

    assert names(analysis.code_findings(docs, TODAY)) == []


def test_a_name_the_card_says_was_cut_short_is_not_compared() -> None:
    cut = back() | {"license": card(full_name="DANA TESTPERS", name_truncated=True)}
    docs = docs_of(stored(application(), cut), PACKAGE)

    assert names(analysis.code_findings(docs, TODAY)) == []
    assert analysis._names_compared(docs) == ([1], analysis._NOT_COMPARED)


def name_state(*files: dict[str, Any]) -> tuple[list[int], str]:
    docs = package_docs.docs_of(stored(*files), PACKAGE)
    found = analysis.overview(docs, analysis.code_findings(docs, dt.date(2026, 12, 28)))
    [thing] = [t for t in found.compared if t.subject == "applicant_name"]
    return list(thing.documents), thing.state


def test_a_name_not_read_from_one_of_the_four_is_never_said_to_agree() -> None:
    """Owner, 2026-12-28. The saved answers of 2026-12-27 have such an ID front: the mark
    printed darker, at 100 and 75 dots an inch, where the name's line was not read."""
    assert name_state(application(), stub(), front(), back()) == ([1, 2, 3, 4], "agree")
    no_name = front() | {"fields": [field("document_number", "E000", masked=True)]}
    assert name_state(application(), stub(), no_name) == ([1, 2], "not_compared")
    no_values = front() | {"fields": []}
    assert name_state(application(), stub(), no_values, back())[1] == "not_compared"
    # Nothing at all could be read from the file: its kind still says what it is.
    for bare in (file("id_front", [page("", "ocr")]), file("paystub", [page("", "ocr")])):
        assert name_state(application(), front(), bare)[1] == "not_compared"
    # The barcode was not found, was uploaded as a PDF, or cut the name short.
    unread = file("id_back", [page("BACK OF A LICENSE", "ocr")], barcode="no_barcode")
    cut = back() | {"license": card(name_truncated=True)}
    for behind in (unread, cut):
        assert name_state(application(), stub(), front(), behind) == ([1, 2, 3], "not_compared")
    # And a name that differs is still a difference.
    assert name_state(application(), stub("Rex Otherperson"), no_name)[1] == "differ"


def test_a_stored_documents_name_is_said_as_before() -> None:
    """A fact that is not the barcode's is placed by its page, in the words there were."""
    doc = analysis.Doc(seq=3, document_id=uuid.uuid4(), file_name="x.pdf")
    printed = analysis.Fact("id_document", "full_name", APPLICANT, None, None, 2)

    assert analysis._where(doc, printed) == "(D3, page 2)"
    assert analysis.OTHER_NAMES[:2] == (("paystub", "employee_name"), ("id_document", "full_name"))


def test_no_file_name_and_no_kinds_words_go_to_a_model() -> None:
    docs = docs_of(stored(application(), stub(), front(), back()), PACKAGE)
    sent = analysis.documents_text(docs, "0" * 32)

    for name in package_text.KIND_NAMES.values():
        assert name not in sent
    # The barcode's name is no page's text: a model is not shown it.
    assert APPLICANT.upper() not in sent


# --- The object is checked, not trusted ----------------------------------------------------------


def _bad_files() -> list[tuple[str, Any]]:
    one = application()
    twice = [one, dict(one)]
    return [
        ("no_files", []),
        ("no_files", None),
        ("no_files", {"0": application()}),
        ("too_many_files", [application() for _ in range(13)]),
        ("file_not_valid", ["application"]),
        ("file_not_valid", [application() | {"kind": "contract"}]),
        ("file_not_valid", [application() | {"kind": None}]),
        ("file_not_valid", [application() | {"file_id": "not-an-id"}]),
        ("file_not_valid", [application() | {"file_id": None}]),
        ("file_not_valid", twice),
        ("file_not_valid", [application() | {"pages": None}]),
        ("file_not_valid", [application() | {"pages": {"1": page("x")}}]),
        ("page_not_valid", [application() | {"pages": ["text"]}]),
        ("page_not_valid", [application() | {"pages": [{"page": 1, "source": "native"}]}]),
        ("page_not_valid", [application() | {"pages": [page("x") | {"text": 7}]}]),
    ]


@pytest.mark.parametrize(("code", "files"), _bad_files())
def test_files_that_are_not_what_the_read_writes_refuse_the_object(code: str, files: Any) -> None:
    raw = json.dumps({"schema": 1, "package_id": str(PACKAGE), "files": files}).encode()

    with pytest.raises(NotAPackageText) as refused:
        docs_of(raw, PACKAGE)
    assert refused.value.code == code and code in package_text.CODES


@pytest.mark.parametrize(
    ("code", "raw"),
    [
        ("not_json", b""),
        ("not_json", b"{" + MARKER.encode()),
        ("not_json", b"\xff\xfe"),
        ("not_an_object", b"[]"),
        ("not_an_object", json.dumps(MARKER).encode()),
        ("schema_not_known", stored(application(), schema=2)),
        ("schema_not_known", stored(application(), schema="1")),
        ("schema_not_known", stored(application(), schema=True)),
        ("schema_not_known", json.dumps({"package_id": str(PACKAGE), "files": []}).encode()),
        ("not_this_package", stored(application(), package_id=str(uuid.uuid4()))),
        ("not_this_package", stored(application(), package_id=None)),
        ("not_this_package", stored(application(), package_id=MARKER)),
    ],
)
def test_an_object_that_is_not_this_packages_text_is_refused_by_a_code(
    code: str, raw: bytes
) -> None:
    with pytest.raises(NotAPackageText) as refused:
        docs_of(raw, PACKAGE)
    assert refused.value.code == code
    # The refusal says how, and nothing of what the object held.
    assert MARKER not in str(refused.value) and str(refused.value) == code


def test_the_api_and_the_read_agree_on_the_objects_version_kinds_and_forms() -> None:
    assert package_text.SCHEMA == package_read.SCHEMA_VERSION
    assert dict(package_docs.KIND_FORMS) == dict(package_read.KIND_TITLES)
    assert set(package_text.KIND_NAMES) == set(PACKAGE_FILE_KINDS)
    assert package_docs.BARCODE_READ == package_read.READ
    assert {
        "not_json",
        "not_an_object",
        "schema_not_known",
        "not_this_package",
        "no_files",
        "too_many_files",
        "file_not_valid",
        "page_not_valid",
    } == package_text.CODES


def _source(module: ModuleType) -> str:
    return Path(str(module.__file__)).read_text(encoding="utf-8")


def _imports(module: ModuleType) -> set[str]:
    """Every module a module imports, and every name it takes from one."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(_source(module))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(str(node.module))
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_the_three_modules_read_no_file_no_bucket_and_ask_no_model() -> None:
    for module in (package_text, package_docs, package_envelope):
        source = _source(module)
        assert "boto" not in source and "open(" not in source, module.__name__
        assert not any("bedrock" in name or "storage" in name for name in _imports(module))


def test_the_reading_of_the_object_is_neither_engines_and_the_two_share_no_module() -> None:
    """Contract Analysis and the Envelope summary share the reading of a package's text
    object and nothing else (owner, 2026-12-27: "The two never share text")."""
    shared = _imports(package_text)
    assert not any("analysis" in name or "summary" in name for name in shared)
    assert shared == {
        "__future__",
        "__future__.annotations",
        "json",
        "uuid",
        "collections.abc",
        "collections.abc.Mapping",
        "dataclasses",
        "dataclasses.dataclass",
        "typing",
        "typing.Any",
        "assay_db.models",
        "assay_db.models.PACKAGE_FILE_KINDS",
        "assay_db.packages",
        "assay_db.packages.MAX_FILES",
    }
    of_the_summary = _imports(package_envelope)
    assert not any("analysis" in name or "package_docs" in name for name in of_the_summary)
    of_the_analysis = _imports(package_docs)
    assert not any("summary" in name or "package_envelope" in name for name in of_the_analysis)
    # And neither engine imports the other's reader.
    assert not any("package" in name for name in _imports(summary) | _imports(analysis))


# --- The envelope, for the Envelope summary ------------------------------------------------------


def envelope(text: str = "PROMISSORY NOTE\nThe borrower promises to pay.") -> dict[str, Any]:
    return file("envelope", [page(text), page("Page 2 of the note.")])


def test_a_summary_reads_the_envelope_and_nothing_else_of_a_package() -> None:
    files = [envelope(), application(), stub(), front(), back(), file("other", [page("A letter.")])]
    [doc] = envelope_docs(stored(*files), PACKAGE)

    assert isinstance(doc, summary.Doc)
    assert (doc.seq, doc.label, doc.file_name) == (1, "D1", "Envelope")
    assert doc.document_id == uuid.UUID(files[0]["file_id"])
    assert doc.pages == {
        1: "PROMISSORY NOTE\nThe borrower promises to pay.",
        2: "Page 2 of the note.",
    }
    # Page texts and nothing more: no value, no form, no barcode.
    assert set(vars(doc)) == {"seq", "document_id", "file_name", "pages"}
    sent = summary.documents_text([doc], "0" * 32)
    assert APPLICANT not in sent and "A letter." not in sent and "PAY STUB" not in sent


def test_each_envelope_file_is_a_document_numbered_among_the_envelopes() -> None:
    files = [application(), envelope("FIRST"), stub(), envelope("SECOND")]
    docs = envelope_docs(stored(*files), PACKAGE)

    assert [(d.seq, d.file_name, d.pages[1]) for d in docs] == [
        (1, "Envelope", "FIRST"),
        (2, "Envelope 2", "SECOND"),
    ]


def test_a_package_with_no_envelope_has_nothing_to_summarise() -> None:
    with pytest.raises(NoEnvelope):
        envelope_docs(stored(application(), stub(), front(), back()), PACKAGE)
    # An object that is not a package's text is refused as such, before that.
    with pytest.raises(NotAPackageText) as refused:
        envelope_docs(b"[]", PACKAGE)
    assert refused.value.code == "not_an_object"


def test_the_files_as_read_keep_what_the_read_said_of_each() -> None:
    files = files_of(stored(application(), back()), PACKAGE)

    assert [(f.seq, f.kind, f.name) for f in files] == [
        (1, "application", "Loan application"),
        (2, "id_back", "ID (back)"),
    ]
    assert files[0].head["form_type"] == "loan_application" and "pages" not in files[0].head
    assert files[1].head["barcode"] == "read" and files[1].ocr_pages == frozenset({1})


# --- What the worker's own read writes -----------------------------------------------------------


@requires_db
def test_what_the_read_writes_is_what_the_analysis_reads(
    db: TestDb,
    a: Tenant,
    clean: None,
    model_a: uuid.UUID,
    made: dict[str, bytes],
    script: ModuleType,
    worlds: list[World],
    tmp_path: Path,
) -> None:
    w = package(db, a, draft(made, script))
    worlds.append(w)
    stub_text, front_text = photographed(script)
    w.ocr.answers = [ocr_page(stub_text), ocr_page(front_text), ocr_page("BACK OF A LICENSE")]
    assert package_read.read(w.job, with_values(w, tmp_path, careful())) == package_read.READ
    raw = w.files.text or b""

    docs = docs_of(raw, w.job.package_id)

    assert [d.file_name for d in docs] == [
        "Loan application",
        "Pay stub",
        "ID (front)",
        "ID (back)",
        "Other file",
    ]
    assert [d.document_id for d in docs] == [spec.file_id for spec in w.job.files]
    said = {(d.seq, f.form, f.name): f.value for d in docs for f in d.facts}
    assert said[(1, "loan_application", "applicant_name")] == script.DRAFT_APPLICANT
    assert said[(2, "paystub", "employee_name")] == script.DRAFT_APPLICANT
    assert said[(3, "id_document", "full_name")] == script.DRAFT_APPLICANT
    assert said[(4, "id_document", "barcode_name")].lower() == script.DRAFT_APPLICANT.lower()
    # The masked number is no fact: code never compares a masked value.
    assert (3, "id_document", "document_number") not in said
    # The pay stub's amounts are numbers, as the database would read them.
    pay = {f.name: f for f in docs[1].facts}
    assert pay["net_pay"].number is not None and pay["net_pay"].number == Decimal(
        pay["net_pay"].value
    )
    assert docs[1].ocr_pages == frozenset({1}) and docs[0].ocr_pages == frozenset()
    assert docs[2].id_pages == (1,) and docs[3].id_pages == (1,)

    # One name across the package: no finding.
    assert names(analysis.code_findings(docs, TODAY)) == []
    assert analysis._names_compared(docs) == ([1, 2, 3, 4], analysis._AGREE)

    # The same package with another name in the barcode: the finding names the barcode.
    changed = json.loads(raw)
    changed["files"][3]["license"]["full_name"] = OTHER.upper()
    other = docs_of(json.dumps(changed).encode(), w.job.package_id)
    [finding] = names(analysis.code_findings(other, TODAY))
    assert "(D4, the barcode on page 1)" in finding.statement
    assert finding.record.relation == "same_in_both"
