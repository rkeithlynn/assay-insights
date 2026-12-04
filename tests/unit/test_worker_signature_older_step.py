"""A signature made by an older method, through the worker's `signers` step, with the real
job, against a real PostgreSQL (owner, 2026-12-03).

- One `signature_check` row an attempt, as for every result. `intact` is empty for both of
  the older method's results: that column is for a signature checked the stronger way.
- Neither result is a reason for review. A file of the older method whose SHA-1 digest
  differs is `modified`, and that is a reason for review, as every changed file is.
- The reason is kept in the step's event as its code, and logged as a code.
- A signature adds no signer and no signing event, whatever its method.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import runner
from tests.unit.pgtest import requires_db
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_signature_step import engines as engines
from tests.unit.test_worker_signature_step import processed, reasons, signers_and_events
from tests.unit.test_worker_signature_step import script as script
from tests.unit.test_worker_signature_step import w as w
from tests.unit.test_worker_stage3 import detail, fields_object, signature_rows

pytestmark = requires_db

FLAGS = {"signature_modified", "signature_unchecked"}


def test_an_unchanged_file_of_the_older_method_is_its_own_result_and_raises_nothing(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    body = script.older_method_files()[script.OLDER_NAME]
    doc_id, b, seen = processed(w, tmp_path, engines, body)
    assert [path.name for path in seen] == ["document.pdf"]
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    # Never `intact`: nothing that reads that column takes this for the stronger check.
    assert (attempt, result, intact, signatures) == (1, "unchanged_sha1", None, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "unchanged_sha1"
    assert "signature_why" not in event and not FLAGS & set(event["review"])
    assert fields_object(w, b, doc_id)["audit_trail"]["signature_check"] == "unchanged_sha1"
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
    # No reason, so no line.
    assert reasons(caplog) == []


def test_a_changed_file_of_the_older_method_is_modified_and_needs_review(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    body = script.older_method_files()[script.OLDER_CHANGED_NAME]
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "modified", False, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "modified"
    assert event["signature_why"] == "sha1_digest_differs"
    assert event["review"] == ["signature_modified"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signature_modified"]
    assert reasons(caplog) == [("INFO", "modified", 1, "sha1_digest_differs")]


def test_content_added_after_an_older_methods_signature_needs_review(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Owner, 2026-12-03, night: the digest matches and the file goes on after what was
    signed. Never "older method, not checked" with no review: it could not be checked,
    and the document needs review as for every signature that could not be checked."""
    caplog.set_level(logging.DEBUG)
    body = script.older_method_files()[script.OLDER_NAME] + b"\n% added after signing\n"
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "unchecked", None, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "unchecked"
    assert event["signature_why"] == "content_after_signed_range"
    assert event["review"] == ["signature_unchecked"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signature_unchecked"]
    assert reasons(caplog) == [("INFO", "unchecked", 1, "content_after_signed_range")]


def test_a_signature_of_the_older_method_that_is_not_checked_says_why_and_raises_nothing(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    key, certificates = script.older_signers()
    signed = script.signed_pdf(
        script.package("Package 039", "Hal Testperson", "TEST-039"),
        seed="attributes",
        key=key,
        certificate=certificates[0],
        older=certificates,
    )
    body = script.seal_older(signed, key, certificates, attributes=True)
    doc_id, b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "older_method", None, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "older_method"
    assert event["signature_why"] == "signed_attributes"
    assert event["signature_why"] in runner.SIGNATURE_OLDER_METHOD_WHYS
    # Not checked is not "could not be checked": no reason for review by itself.
    assert not FLAGS & set(event["review"])
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
    assert fields_object(w, b, doc_id)["audit_trail"]["signature_check"] == "older_method"
    # One INFO line, with codes and a count, and nothing of the document.
    assert reasons(caplog) == [("INFO", "older_method", 1, "signed_attributes")]
    for value in ("Hal Testperson", "synthetic test signer", "TEST-039"):
        assert value not in caplog.text


def test_an_older_methods_signature_adds_no_signer_no_event_and_no_time(
    w: World, tmp_path: Path, engines: list[Any], script: ModuleType
) -> None:
    body = script.older_method_files()[script.OLDER_NAME]
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    signers, events = signers_and_events(w, doc_id)
    assert signers == [("Hal Testperson", "audit_trail")] and events == 1
    [row] = w.db.rows(
        "SELECT row_to_json(c)::text FROM assay.signature_check c WHERE document_id = %s", doc_id
    )
    assert "synthetic test signer" not in row[0] and "Synthetic test signature" not in row[0]
