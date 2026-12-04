"""The signature check through the worker's `signers` step, with the real job, against a real
PostgreSQL (owner, 2026-12-02).

The step and its four results were built and tested around a stand-in (stage 3b). Here the
checker is the sandbox job itself, run in this process on the PDF the step hands it: the
made-up signed pair (files 12 and 13) and a PDF with no signature.

- One `signature_check` row an attempt: the result, whether the file is intact, and how many
  signatures it has. No time of a signature's, no name.
- A PDF changed after it was signed is a reason for review (`signature_modified`); one that
  could not be checked is another (`signature_unchecked`); neither fails the document.
- A signature adds no signer and no signing event: those come from an audit trail or a
  companion file, and from nothing else.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs, runner
from assay_workers.worker import run as worker_run
from assay_workers.worker import signers
from assay_workers.worker.context import SignatureResult
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, fields_object, package, pdf, signature_rows
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_signature_step"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def the_job(path: Path) -> SignatureResult:
    """What `__main__.signature_check` does, with the job run here and not in a child: the
    answer goes through the runner's own model first, as a child's does."""
    found = runner.SignatureCheck.model_validate(jobs.signature(path))
    return SignatureResult(result=found.result, signatures=found.signatures, why=found.why)


def processed(
    w: World, tmp_path: Path, engines: list[Any], body: bytes
) -> tuple[uuid.UUID, Any, list[Path]]:
    doc_id, b, job = start(w, body)
    seen: list[Path] = []

    def check(path: Path) -> SignatureResult:
        seen.append(path)
        return the_job(path)

    deps = deps_for(
        w, job, b.tenant_id, tmp_path, engines, models=reads_the_package(), signature=check
    )
    assert worker_run.run(job, deps) == "continue"
    return doc_id, b, seen


def signers_and_events(w: World, doc_id: uuid.UUID) -> tuple[list[tuple[Any, ...]], int]:
    signers = w.db.rows(
        "SELECT name, source FROM assay.signers WHERE document_id = %s ORDER BY name", doc_id
    )
    [(events,)] = w.db.rows(
        "SELECT count(*) FROM assay.signing_events WHERE document_id = %s", doc_id
    )
    return signers, events


def test_the_signed_file_is_not_modified_and_raises_nothing(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    doc_id, b, seen = processed(w, tmp_path, engines, script.signed_files()[script.SIGNED_NAME])
    # The job was handed the task's own copy of the PDF, once.
    assert [path.name for path in seen] == ["document.pdf"]
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "not_modified", True, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "not_modified"
    assert not {"signature_modified", "signature_unchecked"} & set(event["review"])
    assert fields_object(w, b, doc_id)["audit_trail"]["signature_check"] == "not_modified"
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


def test_the_file_changed_after_signing_is_modified_and_needs_review(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    doc_id, b, _seen = processed(w, tmp_path, engines, script.signed_files()[script.CHANGED_NAME])
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "modified", False, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "modified"
    assert event["review"] == ["signature_modified"]
    # Never a failure: the document goes on, flagged, with exactly that reason.
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signature_modified"]
    assert fields_object(w, b, doc_id)["audit_trail"]["signature_check"] == "modified"


def test_a_pdf_with_no_signature_is_none_and_raises_nothing(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    body = script.pdf(
        script.package("Package N", "Jane Testperson", f"TEST-{uuid.uuid4().hex[:6]}")
    )
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "none", None, 0)
    assert detail(w, doc_id, "signers")["signature_check"] == "none"
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []


def test_a_signature_adds_no_signer_no_event_and_no_time(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    """The signed file names its signer in the signature and in its certificate. Neither is a
    signer of the document: its one signer is the audit trail's, with the trail's time."""
    signed = script.signed_files()[script.SIGNED_NAME]
    doc_id, _b, _seen = processed(w, tmp_path, engines, signed)
    signers, events = signers_and_events(w, doc_id)
    assert signers == [("Eli Testperson", "audit_trail")] and events == 1
    # The row of the check: no column of it holds a time but the check's own, and none a name.
    columns = {
        name: kind
        for name, kind in w.db.rows(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'assay' AND table_name = 'signature_check'"
        )
    }
    assert {n for n, kind in columns.items() if "time" in kind or kind == "date"} == {"checked_at"}
    [row] = w.db.rows(
        "SELECT row_to_json(c)::text FROM assay.signature_check c WHERE document_id = %s", doc_id
    )
    assert "synthetic test signer" not in row[0] and "Synthetic test signature" not in row[0]


# --- Why: a code in the task's log, for a result that is `modified` or `unchecked` ----------------


def reasons(caplog: pytest.LogCaptureFixture) -> list[tuple[str, Any, Any, Any]]:
    return [
        (record.levelname, record.__dict__["result"], record.__dict__["signatures"], record.why)  # type: ignore[attr-defined]
        for record in caplog.records
        if record.getMessage() == signers.CHECK_SAID_WHY
    ]


def test_a_modified_pdf_logs_which_rule_decided_as_a_code_and_not_as_an_error(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    doc_id, _b, _seen = processed(w, tmp_path, engines, script.signed_files()[script.CHANGED_NAME])
    # A handled outcome: one INFO line, which no alarm reads, with codes and a count.
    assert reasons(caplog) == [("INFO", "modified", 1, "covered_bytes_changed")]
    assert not [r for r in caplog.records if r.getMessage() == signers.CHECK_ENDED_BADLY]
    [record] = [r for r in caplog.records if r.getMessage() == signers.CHECK_SAID_WHY]
    assert record.__dict__["document_id"] == str(doc_id)
    # Nothing of the document is in the log: not its signer, not a value of its pages.
    for value in ("Eli Testperson", "synthetic test signer", "950,000", "TEST-012"):
        assert value not in caplog.text


def test_a_pdf_that_is_not_modified_or_has_no_signature_logs_no_reason(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    processed(w, tmp_path, engines, script.signed_files()[script.SIGNED_NAME])
    assert reasons(caplog) == []


def test_only_a_reason_from_the_fixed_set_is_ever_logged(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The step logs the reason only if it is one of the codes: a checker that answered
    anything else (it cannot come through the runner's model) has its words left out."""
    caplog.set_level(logging.DEBUG)
    words = "TEXT FROM THE FILE"
    doc_id, b, job = start(w, pdf(package()))

    def check(path: Path) -> SignatureResult:
        return SignatureResult(result="unchecked", signatures=1, why=words)

    deps = deps_for(
        w, job, b.tenant_id, tmp_path, engines, models=reads_the_package(), signature=check
    )
    assert worker_run.run(job, deps) == "continue"
    assert reasons(caplog) == [] and words not in caplog.text
    assert "signature_why" not in detail(w, doc_id, "signers")
    # The result itself is recorded all the same, and flags the document.
    assert detail(w, doc_id, "signers")["signature_check"] == "unchecked"
    assert review_reasons(w, doc_id) == ["signature_unchecked"]


# --- The reason is kept in the step's event, as its code (owner, 2026-12-03) ---------------------


def test_a_modified_pdfs_reason_is_in_the_signers_event_as_its_code(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    """So that it can be counted without reading logs. No migration: an event's detail takes
    the key as it takes every other."""
    doc_id, _b, _seen = processed(w, tmp_path, engines, script.signed_files()[script.CHANGED_NAME])
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "modified"
    assert event["signature_why"] == "covered_bytes_changed"
    # A code and nothing of the document.
    assert event["signature_why"] in runner.SIGNATURE_WHYS


def test_an_answer_with_no_reason_has_no_such_key(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    signed, _b, _seen = processed(w, tmp_path, engines, script.signed_files()[script.SIGNED_NAME])
    assert "signature_why" not in detail(w, signed, "signers")
    body = script.pdf(
        script.package("Package N", "Jane Testperson", f"TEST-{uuid.uuid4().hex[:6]}")
    )
    plain, _b, _seen = processed(w, tmp_path, engines, body)
    assert "signature_why" not in detail(w, plain, "signers")


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        (SignatureResult("modified", 1, "later_changes"), "later_changes"),
        (SignatureResult("unchecked", 1, "weak_digest"), "weak_digest"),
        (SignatureResult("unchecked", 0, "not_opened"), "not_opened"),
        # A reason that does not go with the answer, or is none of the twelve, is left out.
        (SignatureResult("modified", 1, "weak_digest"), None),
        (SignatureResult("unchecked", 1, "later_changes"), None),
        (SignatureResult("not_modified", 1, "later_changes"), None),
        (SignatureResult("none", 0, "not_opened"), None),
        (SignatureResult("unchecked", 1, "TEXT FROM THE FILE"), None),
        (SignatureResult("modified", 1, None), None),
        # A child that did not end well: `unchecked`, and its ending is the log's, as an error.
        (runner.SandboxLimit("cpu_limit"), None),
    ],
)
def test_only_a_code_that_goes_with_the_answer_is_kept_in_the_event(
    w: World, tmp_path: Path, engines: list[Any], answer: Any, kept: str | None
) -> None:
    doc_id, b, job = start(w, pdf(package()))

    def check(path: Path) -> SignatureResult:
        if isinstance(answer, Exception):
            raise answer
        found: SignatureResult = answer
        return found

    deps = deps_for(
        w, job, b.tenant_id, tmp_path, engines, models=reads_the_package(), signature=check
    )
    assert worker_run.run(job, deps) == "continue"
    event = detail(w, doc_id, "signers")
    assert event.get("signature_why") == kept
    assert ("signature_why" in event) is (kept is not None)
    assert "TEXT FROM THE FILE" not in str(event)


def test_the_thirteen_codes_are_the_ones_the_step_keeps() -> None:
    # Twenty-two since a signature made by an older method (owner, 2026-12-03): the nine
    # more are held by test_signature_older_method.py. One more since 2026-12-04, held
    # by test_signature_older_review.py.
    assert len(runner.SIGNATURE_WHYS) == 25
    for why in runner.SIGNATURE_MODIFIED_WHYS:
        assert signers.signature_why(SignatureResult("modified", 1, why)) == why
        assert signers.signature_why(SignatureResult("unchecked", 1, why)) is None
    for why in runner.SIGNATURE_UNCHECKED_WHYS:
        assert signers.signature_why(SignatureResult("unchecked", 1, why)) == why
        assert signers.signature_why(SignatureResult("modified", 1, why)) is None
    # The thirteenth (owner, 2026-12-03): kept on a `not_modified` answer, and on no other.
    for why in runner.SIGNATURE_NOT_MODIFIED_WHYS:
        assert signers.signature_why(SignatureResult("not_modified", 1, why)) == why
        assert signers.signature_why(SignatureResult("modified", 1, why)) is None
        assert signers.signature_why(SignatureResult("unchecked", 1, why)) is None
    for why in runner.SIGNATURE_MODIFIED_WHYS + runner.SIGNATURE_UNCHECKED_WHYS:
        assert signers.signature_why(SignatureResult("not_modified", 1, why)) is None
    assert signers.signature_why(None) is None


def test_the_master_view_has_the_reason_as_one_column_of_codes(w: World) -> None:
    """The master step view shows numbers, an error's name, and since migration 0020
    (owner, 2026-12-03) the signature check's reason as its code, in one column.
    test_db_migration_0020.py holds what the column may show."""
    columns = [
        name
        for (name,) in w.db.rows(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'platform' AND table_name = 'ingestion_events_v'"
        )
    ]
    assert [name for name in columns if "why" in name or "signature" in name] == ["signature_why"]


# --- A signed PDF that is permission-restricted with no password (owner, 2026-12-03) --------------


def test_the_restricted_signed_file_is_read_like_any_other_and_is_not_modified(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    """File 35: the pipeline opens it (it needs no password), and the check opens it the same
    way, with the empty password."""
    body = script.restricted_files()[script.RESTRICTED_NAME]
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "not_modified", True, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "not_modified" and "signature_why" not in event
    # Its text was read from the text layer: three pages, none by OCR.
    text = detail(w, doc_id, "text")
    assert (text["pages"], text["pages_native"], text["pages_ocr"]) == (3, 3, 0)
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
