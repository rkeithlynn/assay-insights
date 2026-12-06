"""Every test that can be made of a signature of the older method is made (owner, 2026-12-04).

The owner's rule: a changed file is called changed. "Made by an older method that is not
checked", with no review, is left only for a well-formed signature on which no test, or no
further test, could be made. Anything malformed, and anything that fails a test, goes to
review.

- A. Contents that are not what the method holds (four ways): `unchecked`,
  `structure_not_read`.
- B. The signature could not be tried with the certificate it carries, for an error:
  `unchecked`, `signature_check_failed`. A signer's digest of a kind that is not judged
  stays `older_method`, with a code of its own (`digest_kind_not_checked`).
- C. Signed attributes: the digest and the range tests are made first. Only a file that
  passes them reads `older_method`, `signed_attributes`. The signature over the attributes
  is not tested, and a test here says what that leaves open.
- D. Several signatures: each signature of the older method has the digest test made on its
  own range.
- E. The other older method (`adbe.x509.rsa_sha1`) is not tested at all: a changed file of
  that kind is not detected, and a test here says so.

Made-up files only. No time is read and no certificate is validated.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_schemas.signing import SIGNATURE_STATE_WHYS, SIGNATURE_WHY_CODES, signature_why
from assay_workers.sandbox import jobs, runner
from tests.unit.pgtest import requires_db
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_sandbox_signature import Tools, checked, one_byte_changed
from tests.unit.test_sandbox_signature import script as script
from tests.unit.test_sandbox_signature import tools as tools
from tests.unit.test_signature_older_method import Made
from tests.unit.test_signature_older_method import made as made
from tests.unit.test_worker_signature_step import engines as engines
from tests.unit.test_worker_signature_step import processed, reasons
from tests.unit.test_worker_signature_step import w as w
from tests.unit.test_worker_stage3 import detail, signature_rows

OLDER = "older_method"
NOT_READ = ("unchecked", 1, "structure_not_read")
FAILED = ("unchecked", 1, "signature_check_failed")
DIFFERS = "sha1_digest_differs"


def message_of(made: Made, tmp_path: Path) -> Any:
    """The PKCS#7 message of the made-up file's signature, to change and write back."""
    from asn1crypto import cms  # type: ignore[import-untyped]

    path = tmp_path / "source.pdf"
    path.write_bytes(made.body)
    found = jobs._one_signature(path)
    assert found is not None and found[1] is not None
    return cms.ContentInfo.load(found[1])


def rewritten(made: Made, message: Any) -> bytes:
    body: bytes = made.with_contents(message.dump(force=True))
    return body


# --- A. Contents that are not what the method holds ----------------------------------------------


def test_a_signature_pdfium_cannot_give_could_not_be_checked(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "_one_signature", lambda path, index=0: None)
    assert checked(tmp_path, made.body) == NOT_READ


def test_contents_that_are_missing_or_more_than_is_read_could_not_be_checked(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.pdf"
    path.write_bytes(made.body)
    numbers, _contents = jobs._one_signature(path) or (None, None)
    # Missing: PDFium gives the byte range and no contents.
    monkeypatch.setattr(jobs, "_one_signature", lambda path, index=0: (numbers, None))
    assert checked(tmp_path, made.body) == NOT_READ
    monkeypatch.undo()
    # More than is read.
    monkeypatch.setattr(jobs, "MAX_CONTENTS_BYTES", 64)
    assert jobs._one_signature(path) == (numbers, None)
    assert checked(tmp_path, made.body) == NOT_READ


def test_contents_that_are_no_signed_data_message_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    from asn1crypto import cms

    assert checked(tmp_path, made.with_contents(b"not a message at all")) == NOT_READ
    # A well-formed message of another kind.
    other = cms.ContentInfo({"content_type": "data", "content": b"plain data"})
    assert checked(tmp_path, made.with_contents(other.dump())) == NOT_READ


def test_a_message_whose_content_is_not_a_20_byte_digest_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    message = message_of(made, tmp_path)
    message["content"]["encap_content_info"]["content"] = b"too short"
    assert checked(tmp_path, rewritten(made, message)) == NOT_READ
    # Content of another kind than data.
    message = message_of(made, tmp_path)
    message["content"]["encap_content_info"]["content_type"] = "signed_data"
    assert checked(tmp_path, rewritten(made, message)) == NOT_READ


def test_the_structure_code_goes_with_could_not_be_checked_only() -> None:
    code = "structure_not_read"
    assert code == jobs.WHY_STRUCTURE_NOT_READ
    assert code in jobs.UNCHECKED_WHYS and code not in jobs.OLDER_METHOD_WHYS
    assert [state for state, codes in SIGNATURE_STATE_WHYS.items() if code in codes] == [
        "unchecked"
    ]
    # A document processed while the code went with the older method shows its line alone.
    assert signature_why("unchecked", code) == code
    assert signature_why("older_method", code) is None


# --- B. The signature could not be tried, and a digest of a kind that is not judged ---------------


def test_a_message_that_carries_no_certificate_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    """The digest is the file's and the range is whole; the signature cannot be tried,
    because the certificate it names is not in the message."""
    from asn1crypto import cms

    message = message_of(made, tmp_path)
    message["content"]["certificates"] = cms.CertificateSet([])
    assert checked(tmp_path, rewritten(made, message)) == FAILED


@pytest.mark.parametrize("where", ["the certificate", "the mathematics"])
def test_an_error_while_the_signature_is_tried_could_not_be_checked(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    import pyhanko.sign.general as general
    import pyhanko.sign.validation.generic_cms as generic_cms

    def raises(*_: Any, **__: Any) -> Any:
        raise RuntimeError("TEXT FROM THE FILE")

    if where == "the certificate":
        monkeypatch.setattr(general, "extract_certificate_info", raises)
    else:
        monkeypatch.setattr(generic_cms, "validate_sig_integrity", raises)
    assert checked(tmp_path, made.body) == FAILED


def test_an_error_is_said_only_after_the_digest_and_the_range_tests(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed file is called changed, and added content is said, before the signature
    is tried at all."""
    import pyhanko.sign.validation.generic_cms as generic_cms

    def raises(*_: Any, **__: Any) -> Any:
        raise RuntimeError("TEXT FROM THE FILE")

    monkeypatch.setattr(generic_cms, "validate_sig_integrity", raises)
    assert checked(tmp_path, one_byte_changed(made.body, b"Borrower")) == ("modified", 1, DIFFERS)
    assert checked(tmp_path, made.body + b"\n% added\n") == (
        "unchecked",
        1,
        "content_after_signed_range",
    )


def test_a_signers_digest_of_a_kind_not_judged_is_still_not_checked(
    made: Made, tmp_path: Path
) -> None:
    """Left as it was (owner, 2026-12-04): well-formed, the digest and the range tests
    passed, and the signature over the digest is not tried. No review."""
    message = message_of(made, tmp_path)
    [signer] = message["content"]["signer_infos"]
    signer["digest_algorithm"] = {"algorithm": "md5"}
    assert checked(tmp_path, rewritten(made, message)) == (OLDER, 1, "digest_kind_not_checked")
    # The tests before it are still made: a changed file of that kind is called changed.
    changed = one_byte_changed(rewritten(made, message), b"Borrower")
    assert checked(tmp_path, changed) == ("modified", 1, DIFFERS)


def test_the_new_code_goes_with_could_not_be_checked_only() -> None:
    code = "signature_check_failed"
    assert code == jobs.WHY_SIGNATURE_CHECK_FAILED
    assert code in jobs.UNCHECKED_WHYS and code in runner.SIGNATURE_UNCHECKED_WHYS
    assert [state for state, codes in SIGNATURE_STATE_WHYS.items() if code in codes] == [
        "unchecked"
    ]
    for word in ("valid", "trusted", "verified", "time", "date", "when"):
        assert word not in code


# --- C. Signed attributes: the digest and the range tests come first ------------------------------


def test_signed_attributes_on_an_unchanged_whole_file_are_not_checked(
    made: Made, tmp_path: Path
) -> None:
    assert checked(tmp_path, made.sealed(attributes=True)) == (OLDER, 1, "signed_attributes")


def test_signed_attributes_over_a_changed_file_are_modified(made: Made, tmp_path: Path) -> None:
    sealed = made.sealed(attributes=True)
    assert checked(tmp_path, one_byte_changed(sealed, b"Borrower")) == ("modified", 1, DIFFERS)
    last = sealed.rindex(b"%%EOF")
    assert checked(tmp_path, one_byte_changed(sealed, sealed[last - 12 : last])) == (
        "modified",
        1,
        DIFFERS,
    )


def test_signed_attributes_with_content_added_after_signing_could_not_be_checked(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    sealed = made.sealed(attributes=True)
    added = ("unchecked", 1, "content_after_signed_range")
    assert checked(tmp_path, sealed + b"\n% added after signing\n") == added
    assert checked(tmp_path, tools.page_replaced(sealed)) == added


def test_signed_attributes_over_a_range_that_is_not_whole_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    size = len(made.body)
    numbers = (1, made.before - 1, made.after, size - made.after)
    assert checked(tmp_path, made.sealed(attributes=True, numbers=numbers)) == (
        "unchecked",
        1,
        "range_leaves_bytes_unsigned",
    )


def test_what_signed_attributes_leave_untested_is_known(made: Made, tmp_path: Path) -> None:
    """Recorded for the owner, and held here so that it is never forgotten: the signature
    over the attributes is not tested, and neither is the attributes' own digest of the
    content. So a file changed after signing whose 20-byte content was rewritten to the
    changed file's digest, with the attributes and the signature left as they were, still
    reads "not checked". (Without signed attributes the same rewrite is caught: the
    signature over the content no longer holds.)"""
    import hashlib

    from asn1crypto import cms

    def rewritten_to_match(sealed: bytes) -> bytes:
        changed = one_byte_changed(sealed, b"Borrower")
        path = tmp_path / "changed.pdf"
        path.write_bytes(changed)
        found = jobs._one_signature(path)
        assert found is not None and found[0] is not None and found[1] is not None
        covered = b"".join(
            changed[start : start + length]
            for start, length in zip(found[0][::2], found[0][1::2], strict=True)
        )
        message = cms.ContentInfo.load(found[1])
        digest = hashlib.sha1(covered).digest()  # noqa: S324
        message["content"]["encap_content_info"]["content"] = digest
        room = 2 * made.script.SIGNATURE_ROOM
        written = message.dump(force=True).hex().ljust(room, "0").encode()
        out: bytes = changed[: made.before + 1] + written + changed[made.after - 1 :]
        return out

    with_attributes = rewritten_to_match(made.sealed(attributes=True))
    assert checked(tmp_path, with_attributes) == (OLDER, 1, "signed_attributes")
    plain = rewritten_to_match(made.body)
    assert checked(tmp_path, plain) == ("modified", 1, "sha1_signature_does_not_hold")


# --- D. Several signatures ------------------------------------------------------------------------


def test_an_older_signature_whose_digest_differs_is_modified_beside_one_that_holds(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """The file changed after the older signature, and was then signed again by a method
    that is checked. The second signature holds over the whole file as it is; the first
    one's own digest test says the file changed."""
    changed = one_byte_changed(made.body, b"Borrower")
    assert checked(tmp_path, tools.sign(changed, "Second")) == ("modified", 2, DIFFERS)
    # With signed attributes on the older one too: the digest test does not need them.
    changed = one_byte_changed(made.sealed(attributes=True), b"Borrower")
    assert checked(tmp_path, tools.sign(changed, "Second")) == ("modified", 2, DIFFERS)


def test_an_older_signature_whose_digest_matches_is_as_before(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, twice) == (OLDER, 2, "not_the_only_signature")
    # Each signature is read by its own number: the first is the older one's range, which
    # stops before the second signature's revision, as it should.
    path = tmp_path / "twice.pdf"
    path.write_bytes(twice)
    assert jobs._methods(path, 2) == ["adbe.pkcs7.sha1", "adbe.pkcs7.detached"]
    first, second = jobs._one_signature(path, 0), jobs._one_signature(path, 1)
    assert first is not None and second is not None
    assert first[0] == (0, made.before, made.after, len(made.body) - made.after)
    assert second[0] is not None and sum(second[0][-2:]) == len(twice) > len(made.body)


def test_a_failing_signature_that_is_checked_still_says_so_in_its_own_words(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """As before: the answer of a signature that is checked stands, with its own code,
    also where the older signature's digest differs too."""
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, one_byte_changed(twice, b"Borrower")) == (
        "modified",
        2,
        "covered_bytes_changed",
    )
    weak = tools.sign(made.body, "Second", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("unchecked", 2, "weak_digest")


def test_a_changed_file_is_called_changed_whatever_else_could_not_be_judged(
    made: Made, tmp_path: Path, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = one_byte_changed(made.body, b"Borrower")
    # Beside a signature that cannot be judged (a weak digest).
    weak = tools.sign(changed, "Second", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("modified", 2, DIFFERS)

    # And where the stronger check raises an error.
    def raises(path: Path, expected: int) -> tuple[str, str | None]:
        raise RuntimeError("TEXT FROM THE FILE")

    monkeypatch.setattr(jobs, "_judged", raises)
    assert checked(tmp_path, tools.sign(changed, "Second")) == ("modified", 2, DIFFERS)
    # With nothing changed the error is what is said, as before.
    assert checked(tmp_path, tools.sign(made.body, "Second")) == ("unchecked", 2, "error")


def test_a_malformed_older_signature_among_several_could_not_be_checked(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """Malformed goes to review, also where another signature holds: the same code as for
    one signature."""
    garbled = tools.sign(made.with_contents(b"not a message at all"), "Second")
    assert checked(tmp_path, garbled) == ("unchecked", 2, "structure_not_read")
    # The older one's code is said before a signature that cannot be judged.
    weak = tools.sign(made.with_contents(b"not a message at all"), "Second", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("unchecked", 2, "structure_not_read")
    # A changed file under a signature that is checked is still said first.
    assert checked(tmp_path, one_byte_changed(garbled, b"Borrower")) == (
        "modified",
        2,
        "covered_bytes_changed",
    )


ADDED = ("unchecked", 2, "content_after_signed_range")


def test_two_signatures_with_nothing_after_the_last_are_as_before(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """An older signature first, and a signature that is checked after it whose range
    reaches the file's end. The older one's range rightly stops before the end: the test
    is of whichever range ends last."""
    twice = tools.sign(made.body, "Second")
    assert len(twice) > len(made.body)
    assert checked(tmp_path, twice) == (OLDER, 2, "not_the_only_signature")
    assert jobs._a_range_reaches_the_end(tmp_path / "document.pdf", 2, len(twice))
    # A third signature (a document timestamp) that reaches the end: the same.
    assert checked(tmp_path, tools.timestamp(twice)) == (OLDER, 3, "not_the_only_signature")


def test_bytes_after_the_last_signatures_range_are_content_added_after_signing(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """Owner, 2026-12-04: whichever signature's range ends last must reach the file's end.
    Bytes appended that are no revision are not seen by the stronger check at all (it reads
    such a file as not modified); with an older signature in the file they are said."""
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, twice + b"\n% added after signing\n") == ADDED
    assert checked(tmp_path, twice + b"\n") == ADDED
    assert not jobs._a_range_reaches_the_end(tmp_path / "document.pdf", 2, len(twice) + 1)


def test_a_change_the_stronger_check_names_is_still_said_in_its_own_words(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """Where both apply, the stronger check's own answer is said: a later revision that
    replaces a page is `modified`, which says more than "content was added"."""
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, tools.page_replaced(twice)) == ("modified", 2, "later_changes")
    # And one it cannot judge stays its own "could not be checked".
    weak = tools.sign(made.body, "Second", md_algorithm="sha1")
    assert checked(tmp_path, weak + b"\n% added\n") == ("unchecked", 2, "weak_digest")


def test_validation_data_added_after_the_last_signature_is_content_added_too(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """Known, and for the owner to see: a later revision that adds only validation data is
    a change the stronger check allows (a file with no older signature still reads "not
    modified" for it). Beside an older signature the end-of-file test is made, and no
    signature's range reaches the end: it could not be checked."""
    from tests.unit.test_signature_tolerance import with_validation_data

    twice = tools.sign(made.body, "Second")
    later = with_validation_data(tools, twice)
    assert b"/DSS" in later and len(later) > len(twice)
    assert checked(tmp_path, later) == ADDED
    # The same revision on a file with no older signature: as before.
    clean = tools.sign(made.script.files(None)["01-normal.pdf"], "Signature1")
    assert checked(tmp_path, with_validation_data(tools, clean)) == ("not_modified", 1, None)


def test_an_older_signature_last_with_content_after_it_could_not_be_checked(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two signatures of older methods, the one of `adbe.pkcs7.sha1` ending last, and
    content appended after it. (PDFium's count and names are stood in for: the test-file
    script cannot add a second signature of an older method. The file's bytes, the byte
    range and the digest are real.)"""

    def never(*_: Any) -> tuple[str, str | None]:
        raise AssertionError("no signature here is of a method pyHanko knows")

    monkeypatch.setattr(jobs, "_judged", never)
    monkeypatch.setattr(jobs, "_signature_count", lambda path: 2)
    monkeypatch.setattr(
        jobs, "_methods", lambda path, count: ["adbe.x509.rsa_sha1", jobs.SHA1_METHOD]
    )
    real = jobs._one_signature
    # The second signature is the file's real one; the first has an earlier, shorter range.
    earlier = ((0, 100, 200, 300), b"")
    monkeypatch.setattr(
        jobs, "_one_signature", lambda path, index=0: real(path, 0) if index == 1 else earlier
    )
    assert checked(tmp_path, made.body) == (OLDER, 2, "not_the_only_signature")
    assert checked(tmp_path, made.body + b"\n% added after signing\n") == ADDED
    # A changed byte is still said first.
    changed = one_byte_changed(made.body, b"Borrower") + b"\n% added\n"
    assert checked(tmp_path, changed) == ("modified", 2, DIFFERS)


def test_a_range_that_cannot_be_read_reaches_nothing(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "document.pdf"
    path.write_bytes(made.body)
    size = len(made.body)
    assert jobs._a_range_reaches_the_end(path, 1, size)
    for given in (None, (None, b""), ((0, 10, 5, size - 5), b""), ((0, size + 1), b"")):
        monkeypatch.setattr(jobs, "_one_signature", lambda path, index=0, given=given: given)
        assert not jobs._a_range_reaches_the_end(path, 1, size), given


def test_two_signatures_of_older_methods_have_the_digest_test_and_no_other(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signature of `adbe.x509.rsa_sha1` beside one of `adbe.pkcs7.sha1` (PDFium's count
    and names stood in for): the first is tested by its digest, the second not at all, and
    `pyHanko` is not asked."""

    def never(*_: Any) -> tuple[str, str | None]:
        raise AssertionError("no signature here is of a method pyHanko knows")

    monkeypatch.setattr(jobs, "_judged", never)
    monkeypatch.setattr(jobs, "_signature_count", lambda path: 2)
    monkeypatch.setattr(
        jobs, "_methods", lambda path, count: [jobs.SHA1_METHOD, "adbe.x509.rsa_sha1"]
    )
    assert checked(tmp_path, made.body) == (OLDER, 2, "not_the_only_signature")
    assert checked(tmp_path, one_byte_changed(made.body, b"Borrower")) == ("modified", 2, DIFFERS)
    # The second signature's range cannot be given, so only the first one's counts for
    # the end of the file: content after it is said.
    assert checked(tmp_path, made.body + b"\n% added\n") == ADDED


# --- E. The other older method --------------------------------------------------------------------


def test_a_changed_file_of_the_other_older_method_is_not_detected(
    tmp_path: Path, script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Left as it is, and recorded (owner, 2026-12-04): no test of any kind is made of a
    signature of `adbe.x509.rsa_sha1`, so a changed file of that kind reads exactly as an
    unchanged one. This test holds the known gap, not a wish."""
    key, certificates = script.older_signers()
    monkeypatch.setattr(script, "OLDER_SUBFILTER", "adbe.x509.rsa_sha1")
    body = script.signed_pdf(
        script.package("Package X", "Hal Testperson", "TEST-X"),
        seed="x509-changed",
        key=key,
        certificate=certificates[0],
        older=certificates,
    )
    answer = (OLDER, 1, "method_not_checked")
    assert checked(tmp_path, body) == answer
    assert checked(tmp_path, one_byte_changed(body, b"Borrower")) == answer
    assert checked(tmp_path, body + b"\n% added after signing\n") == answer


# --- The codes ------------------------------------------------------------------------------------


def test_the_codes_are_twenty_five_and_the_older_methods_are_five() -> None:
    assert len(runner.SIGNATURE_WHYS) == len(set(runner.SIGNATURE_WHYS)) == 25
    assert set(runner.SIGNATURE_WHYS) == set(SIGNATURE_WHY_CODES)
    assert (
        set(jobs.OLDER_METHOD_WHYS)
        == set(runner.SIGNATURE_OLDER_METHOD_WHYS)
        == {
            "method_not_checked",
            "not_the_only_signature",
            "signed_attributes",
            "signature_not_confirmed",
            "digest_kind_not_checked",
        }
    )
    assert set(jobs.MODIFIED_WHYS) == set(runner.SIGNATURE_MODIFIED_WHYS)
    assert set(jobs.UNCHECKED_WHYS) == set(runner.SIGNATURE_UNCHECKED_WHYS)
    assert len(runner.SIGNATURE_MODIFIED_WHYS) == 6
    assert len(runner.SIGNATURE_UNCHECKED_WHYS) == 13
    for code in runner.SIGNATURE_WHYS:
        for word in ("valid", "trusted", "verified", "time", "date", "when"):
            assert word not in code, code


@pytest.mark.parametrize(
    "document",
    [
        {"result": "unchecked", "signatures": 1, "why": "structure_not_read"},
        {"result": "unchecked", "signatures": 2, "why": "structure_not_read"},
        {"result": "unchecked", "signatures": 1, "why": "signature_check_failed"},
        {"result": "older_method", "signatures": 1, "why": "signature_not_confirmed"},
        {"result": "older_method", "signatures": 1, "why": "digest_kind_not_checked"},
    ],
)
def test_the_runner_takes_each_answer(document: dict[str, Any]) -> None:
    assert runner.SignatureCheck.model_validate(document).why == document["why"]


@pytest.mark.parametrize(
    "document",
    [
        {"result": "older_method", "signatures": 1, "why": "structure_not_read"},
        {"result": "older_method", "signatures": 1, "why": "signature_check_failed"},
        {"result": "modified", "signatures": 1, "why": "signature_check_failed"},
        {"result": "unchanged_sha1", "signatures": 1, "why": "signature_check_failed"},
    ],
)
def test_the_runner_refuses_a_code_with_an_answer_it_does_not_go_with(
    document: dict[str, Any],
) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        runner.SignatureCheck.model_validate(document)


# --- Through the step: every `unchecked` and every `modified` answer is a reason for review -------


def bodies(script: ModuleType, tools: Tools, tmp_path: Path) -> dict[str, bytes]:
    from asn1crypto import cms

    made = Made(script)
    no_certificate = message_of(made, tmp_path)
    no_certificate["content"]["certificates"] = cms.CertificateSet([])
    attributes = made.sealed(attributes=True)
    return {
        "garbled contents": made.with_contents(b"not a message at all"),
        "no certificate": rewritten(made, no_certificate),
        "attributes, changed": one_byte_changed(attributes, b"Borrower"),
        "attributes, content added": attributes + b"\n% added after signing\n",
        "two signatures, the older one's digest differs": tools.sign(
            one_byte_changed(made.body, b"Borrower"), "Second"
        ),
        "two signatures, the older one garbled": tools.sign(
            made.with_contents(b"not a message at all"), "Second"
        ),
    }


# What, the stored result, `intact`, the count, the reason's code, the reason for review:
# each declared, none worked out. `intact` is false for a file said to have changed, and
# empty where nothing is said.
MODIFIED, UNCHECKED = "signature_modified", "signature_unchecked"
CASES = [
    ("garbled contents", "unchecked", None, 1, "structure_not_read", UNCHECKED),
    ("no certificate", "unchecked", None, 1, "signature_check_failed", UNCHECKED),
    ("attributes, changed", "modified", False, 1, DIFFERS, MODIFIED),
    ("attributes, content added", "unchecked", None, 1, "content_after_signed_range", UNCHECKED),
    ("two signatures, the older one's digest differs", "modified", False, 2, DIFFERS, MODIFIED),
    (
        "two signatures, the older one garbled",
        "unchecked",
        None,
        2,
        "structure_not_read",
        UNCHECKED,
    ),
]


@requires_db
@pytest.mark.parametrize(("what", "result", "intact", "count", "why", "reason"), CASES)
def test_each_answer_needs_review_through_the_step(
    w: World,
    tmp_path: Path,
    engines: list[Any],
    script: ModuleType,
    tools: Tools,
    caplog: pytest.LogCaptureFixture,
    what: str,
    result: str,
    intact: bool | None,
    count: int,
    why: str,
    reason: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    body = bodies(script, tools, tmp_path)[what]
    doc_id, _b, _seen = processed(w, tmp_path, engines, body)
    [row] = signature_rows(w, doc_id)
    assert row[:4] == (1, result, intact, count)
    event = detail(w, doc_id, "signers")
    assert event["signature_check"] == result
    assert event["signature_why"] == why
    assert event["review"] == [reason]
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == [reason]
    assert reasons(caplog) == [("INFO", result, count, why)]
