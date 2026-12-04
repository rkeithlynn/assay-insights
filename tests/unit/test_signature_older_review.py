"""Two answers of the older signing method that are a reason for review (owner, 2026-12-04).

The owner's rule: "made by an older method that is not checked", with no review, is only
for a well-formed signature of a kind the check does not judge. Anything malformed or
failing a test goes to review.

1. **A right digest under a signature that does not hold with the certificate it carries.**
   Whoever changes a file and writes its new digest into the message, without the signer's
   key, makes exactly this. It is answered as the stronger check answers a right digest
   under a signature value that does not hold (`modified`, `signature_does_not_hold`;
   `test_sandbox_signature.py::test_a_changed_digest_or_signature_value_is_modified`):
   `modified`, with a code of its own, `sha1_signature_does_not_hold`.
2. **A byte range that cannot be read** (not pairs of numbers, a range past the file's end
   or over another): `unchecked`, `byte_range_not_read`, as such a file read before the
   older method had answers of its own.

Made-up files only. No time is read and no certificate is validated.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError

from assay_schemas.signing import SIGNATURE_STATE_WHYS, SIGNATURE_WHY_CODES, signature_why
from assay_workers.sandbox import jobs, runner
from tests.unit.pgtest import requires_db
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_sandbox_signature import checked, one_byte_changed
from tests.unit.test_sandbox_signature import script as script
from tests.unit.test_signature_older_method import Made
from tests.unit.test_signature_older_method import made as made
from tests.unit.test_worker_signature_step import engines as engines
from tests.unit.test_worker_signature_step import processed, reasons
from tests.unit.test_worker_signature_step import w as w
from tests.unit.test_worker_stage3 import detail, signature_rows

NEW = "sha1_signature_does_not_hold"
UNREAD = "byte_range_not_read"
DOES_NOT_HOLD = ("modified", 1, NEW)
NOT_READ = ("unchecked", 1, UNREAD)


def with_range(body: bytes, numbers: tuple[int, ...]) -> bytes:
    """The file as it was sealed, with another byte range stated in the place of its own."""
    out = bytearray(body)
    start = out.index(b"/ByteRange ") + len(b"/ByteRange ")
    room = out.index(b" /Contents <") - start
    written = ("[" + " ".join(str(n) for n in numbers) + "]").ljust(room).encode()
    assert len(written) == room
    out[start : start + room] = written
    return bytes(out)


# --- 1. A right digest under a signature that does not hold --------------------------------------


def test_the_right_digest_under_a_signature_made_with_another_key_is_modified(
    made: Made, tmp_path: Path, script: ModuleType
) -> None:
    """The message holds the file's true SHA-1 digest and names the signer's certificate,
    but the signature over it was made with a key that is not that certificate's."""
    other_key, _other = script.new_signer()
    forged = made.sealed(key=other_key)
    assert checked(tmp_path, forged) == DOES_NOT_HOLD
    # The same file sealed with the signer's own key is unchanged: the key is the difference.
    assert checked(tmp_path, made.sealed()) == ("unchanged_sha1", 1, None)


def test_a_changed_signature_value_is_modified_too(made: Made, tmp_path: Path) -> None:
    from asn1crypto import cms  # type: ignore[import-untyped]

    path = tmp_path / "source.pdf"
    path.write_bytes(made.body)
    found = jobs._one_signature(path)
    assert found is not None and found[1] is not None
    message = cms.ContentInfo.load(found[1])
    [signer] = message["content"]["signer_infos"]
    value = bytearray(signer["signature"].native)
    value[5] ^= 1
    signer["signature"] = bytes(value)
    assert checked(tmp_path, made.with_contents(message.dump(force=True))) == DOES_NOT_HOLD


def test_it_is_answered_as_the_stronger_check_answers_the_same_fault() -> None:
    """The stronger check: a right digest and a signature value that does not hold is
    `modified` with `signature_does_not_hold`. The older method's answer is the same result,
    with a code of its own, and both are among the codes of `modified` and of no other."""
    assert jobs.WHY_SIGNATURE_DOES_NOT_HOLD == "signature_does_not_hold"
    assert jobs.WHY_SHA1_SIGNATURE_DOES_NOT_HOLD == NEW
    assert {"signature_does_not_hold", NEW} <= set(jobs.MODIFIED_WHYS)
    assert NEW not in jobs.UNCHECKED_WHYS and NEW not in jobs.OLDER_METHOD_WHYS
    assert NEW in SIGNATURE_STATE_WHYS["modified"]
    assert [state for state, codes in SIGNATURE_STATE_WHYS.items() if NEW in codes] == ["modified"]


def test_a_digest_that_differs_is_said_before_a_signature_that_does_not_hold(
    made: Made, tmp_path: Path, script: ModuleType
) -> None:
    """Both faults in one file: the changed bytes are what is said."""
    other_key, _other = script.new_signer()
    forged = one_byte_changed(made.sealed(key=other_key), b"Borrower")
    assert checked(tmp_path, forged) == ("modified", 1, "sha1_digest_differs")


def test_a_signature_that_cannot_be_tried_could_not_be_checked(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner, 2026-12-04, second message: when the signature cannot be tried at all (the
    library raises), the file could not be checked: a reason for review, with a code of
    its own (`test_signature_older_every_test.py` has the rest)."""
    import pyhanko.sign.validation.generic_cms as generic_cms

    def raises(*_: Any, **__: Any) -> Any:
        raise RuntimeError("TEXT FROM THE FILE")

    monkeypatch.setattr(generic_cms, "validate_sig_integrity", raises)
    assert checked(tmp_path, made.body) == ("unchecked", 1, "signature_check_failed")


# --- 2. A byte range that cannot be read ---------------------------------------------------------


def ranges(made: Made) -> dict[str, tuple[int, ...]]:
    size = len(made.body)
    return {
        "its second range runs past the file's end": (0, made.before, made.after, size),
        "its ranges run over each other": (0, made.after + 5, made.after, size - made.after),
        "three numbers are not pairs": (0, made.before, made.after),
        "one number": (0,),
        "a first range past the file's end": (0, size + 10, made.after, 0),
    }


@pytest.mark.parametrize(
    "what",
    [
        "its second range runs past the file's end",
        "its ranges run over each other",
        "three numbers are not pairs",
        "one number",
        "a first range past the file's end",
    ],
)
def test_a_byte_range_that_cannot_be_read_could_not_be_checked(
    made: Made, tmp_path: Path, what: str
) -> None:
    """No digest can be taken of such a range: nothing is said of the file but that it
    could not be checked, which is a reason for review."""
    assert checked(tmp_path, with_range(made.body, ranges(made)[what])) == NOT_READ


def test_more_numbers_than_are_read_could_not_be_checked(made: Made, tmp_path: Path) -> None:
    """A byte range of more numbers than are read is not read at all. (One more than the
    most: the made-up file has room for no longer a list.)"""
    numbers = (0,) * (jobs.MAX_BYTE_RANGE_NUMBERS + 1)
    assert checked(tmp_path, with_range(made.body, numbers)) == NOT_READ


def test_the_code_goes_with_could_not_be_checked_and_no_longer_with_the_older_method() -> None:
    assert jobs.WHY_BYTE_RANGE_NOT_READ == UNREAD
    assert UNREAD in jobs.UNCHECKED_WHYS and UNREAD not in jobs.OLDER_METHOD_WHYS
    assert UNREAD in runner.SIGNATURE_UNCHECKED_WHYS
    assert UNREAD not in runner.SIGNATURE_OLDER_METHOD_WHYS
    assert [state for state, codes in SIGNATURE_STATE_WHYS.items() if UNREAD in codes] == [
        "unchecked"
    ]
    # A document processed while the code went with the older method keeps its line, and
    # the reason stored with that state is no longer one of its codes: nothing is sent.
    assert signature_why("unchecked", UNREAD) == UNREAD
    assert signature_why("older_method", UNREAD) is None


# --- The codes, the runner, the step -------------------------------------------------------------


def test_the_two_codes_are_among_the_twenty_five() -> None:
    assert len(runner.SIGNATURE_WHYS) == len(set(runner.SIGNATURE_WHYS)) == 25
    assert set(runner.SIGNATURE_WHYS) == set(SIGNATURE_WHY_CODES)
    assert {NEW, UNREAD} <= set(runner.SIGNATURE_WHYS)
    assert not {NEW, UNREAD} & set(runner.SIGNATURE_OLDER_METHOD_WHYS)
    assert set(jobs.MODIFIED_WHYS) == set(runner.SIGNATURE_MODIFIED_WHYS)
    assert set(jobs.UNCHECKED_WHYS) == set(runner.SIGNATURE_UNCHECKED_WHYS)
    # No code says who signed, when, or that anything is good.
    for code in runner.SIGNATURE_WHYS:
        for word in ("valid", "trusted", "verified", "time", "date", "when"):
            assert word not in code, code


@pytest.mark.parametrize(
    "document",
    [
        {"result": "modified", "signatures": 1, "why": NEW},
        {"result": "unchecked", "signatures": 1, "why": UNREAD},
    ],
)
def test_the_runner_takes_the_two_answers(document: dict[str, Any]) -> None:
    assert runner.SignatureCheck.model_validate(document).why == document["why"]


@pytest.mark.parametrize(
    "document",
    [
        {"result": "older_method", "signatures": 1, "why": UNREAD},
        {"result": "older_method", "signatures": 1, "why": NEW},
        {"result": "unchecked", "signatures": 1, "why": NEW},
        {"result": "unchanged_sha1", "signatures": 1, "why": NEW},
        {"result": "not_modified", "signatures": 1, "why": NEW},
        {"result": "modified", "signatures": 1, "why": UNREAD},
    ],
)
def test_the_runner_refuses_either_code_with_another_answer(document: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        runner.SignatureCheck.model_validate(document)


@requires_db
def test_a_signature_that_does_not_hold_needs_review_through_the_step(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    key, certificates = script.older_signers()
    other_key, _other = script.new_signer()
    signed = script.signed_pdf(
        script.package("Package 041", "Ida Testperson", "TEST-041"),
        seed="another-key",
        key=key,
        certificate=certificates[0],
        older=certificates,
    )
    body = script.seal_older(signed, other_key, certificates)
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    # `modified`, and `intact` false, as for every file that is said to have changed.
    assert (attempt, result, intact, signatures) == (1, "modified", False, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "modified"
    assert event["signature_why"] == NEW
    assert event["review"] == ["signature_modified"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signature_modified"]
    assert reasons(caplog) == [("INFO", "modified", 1, NEW)]


@requires_db
def test_a_byte_range_that_cannot_be_read_needs_review_through_the_step(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    sealed: bytes = script.older_method_files()[script.OLDER_NAME]
    before = sealed.index(b"/Contents <") + len(b"/Contents ")
    after = before + 2 * script.SIGNATURE_ROOM + 2
    # The second range is said to run on past the file's end, as a file cut short has.
    body = with_range(sealed, (0, before, after, len(sealed)))
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [(attempt, result, intact, signatures, _envelope)] = signature_rows(w, doc_id)
    assert (attempt, result, intact, signatures) == (1, "unchecked", None, 1)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == "unchecked"
    assert event["signature_why"] == UNREAD
    assert event["review"] == ["signature_unchecked"]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["signature_unchecked"]
    assert reasons(caplog) == [("INFO", "unchecked", 1, UNREAD)]
