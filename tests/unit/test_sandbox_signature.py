"""The signature check's sandbox job (owner, 2026-11-29 and 2026-12-02): whether a PDF changed
after it was digitally signed, as one of four codes and a count.

- `none`: PDFium finds no signature. `pyHanko` is not loaded for such a file.
- `not_modified`: every signature covers a whole revision of the file, its digest is the
  digest of what it covers, its mathematics holds, and whatever was added afterwards is a
  change a signed PDF allows (another signature, a document timestamp).
- `modified`: one of those is not so.
- `unchecked`: it cannot be said. Never a guess, and never a failure of the document.

It says nothing about who signed: no certificate is validated and nothing is fetched. It
reads no time. Only `pyHanko`'s synchronous integrity functions are used, so the child needs
neither a network nor an event loop.

The job runs in this process here (the confined child needs Linux); the worker's image tests
run the real child. The signed files are made here with the test-file script and with
`pyHanko`'s own signing tools: made-up signers, keys that are never kept.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import inspect
import json
import subprocess
import sys
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError

from assay_workers.sandbox import jobs, runner
from assay_workers.sandbox.confine import Limits
from assay_workers.sandbox.runner import Completed
from assay_workers.worker import __main__ as entry
from assay_workers.worker.context import SignatureResult
from tests.unit.test_sandbox import SOURCE, WORKERS, imports, output, spawn_returning

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make_test_files.py"
FOUR = ("none", "not_modified", "modified", "unchecked")


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_signature_job"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plain(script: ModuleType) -> bytes:
    body: bytes = script.pdf(script.package("Package S", "Jane Testperson", "TEST-S"))
    return body


@pytest.fixture(scope="module")
def pair(script: ModuleType) -> dict[str, bytes]:
    made: dict[str, bytes] = script.signed_files()
    return made


def checked(tmp_path: Path, body: bytes) -> tuple[str, int, str | None]:
    """What the job says of a file: its result, its count, and why (a code, or nothing)."""
    path = tmp_path / "document.pdf"
    path.write_bytes(body)
    found = jobs.signature(path)
    assert set(found) == {"result", "signatures", "why"}
    return found["result"], found["signatures"], found["why"]


# --- Signed PDFs made with pyHanko's own tools ----------------------------------------------------


class Tools:
    """`pyHanko`'s signing side, for making test files. Never used by the worker."""

    def __init__(self, script: ModuleType) -> None:
        from asn1crypto import keys, x509  # type: ignore[import-untyped]
        from cryptography.hazmat.primitives import serialization
        from pyhanko.sign import signers, timestamps
        from pyhanko_certvalidator.registry import SimpleCertificateStore

        def store() -> Any:
            return SimpleCertificateStore()  # type: ignore[no-untyped-call]

        def loaded() -> tuple[Any, Any]:
            key, certificate = script.new_signer()
            return (
                x509.Certificate.load(certificate.public_bytes(serialization.Encoding.DER)),
                keys.PrivateKeyInfo.load(
                    key.private_bytes(
                        serialization.Encoding.DER,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                ),
            )

        certificate, key = loaded()
        self.signer = signers.SimpleSigner(
            signing_cert=certificate, signing_key=key, cert_registry=store()
        )
        stamp_certificate, stamp_key = loaded()
        self.stamper = timestamps.DummyTimeStamper(
            tsa_cert=stamp_certificate, tsa_key=stamp_key, certs_to_embed=store()
        )

    def sign(self, body: bytes, field: str, **metadata: Any) -> bytes:
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
        from pyhanko.sign import signers

        writer = IncrementalPdfFileWriter(BytesIO(body), strict=False)
        meta = signers.PdfSignatureMetadata(field_name=field, **metadata)
        signed: bytes = signers.sign_pdf(writer, meta, signer=self.signer).getvalue()
        return signed

    def certify(self, body: bytes, field: str, permission: str) -> bytes:
        from pyhanko.sign import fields

        return self.sign(
            body, field, certify=True, docmdp_permissions=getattr(fields.MDPPerm, permission)
        )

    def timestamp(self, body: bytes) -> bytes:
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
        from pyhanko.sign import signers

        writer = IncrementalPdfFileWriter(BytesIO(body), strict=False)
        stamped: bytes = (
            signers.PdfTimeStamper(self.stamper).timestamp_pdf(writer, "sha256").getvalue()
        )
        return stamped

    @staticmethod
    def page_replaced(body: bytes) -> bytes:
        """A later revision that gives the first page other content: what "changed after it
        was signed" usually is, with every signed byte left as it was."""
        from pyhanko.pdf_utils import generic
        from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

        writer = IncrementalPdfFileWriter(BytesIO(body), strict=False)
        reference = writer.root["/Pages"]["/Kids"].raw_get(0)
        stream = generic.StreamObject(stream_data=b"BT /F1 12 Tf 72 700 Td (Added later) Tj ET")
        reference.get_object()["/Contents"] = writer.add_object(stream)
        writer.mark_update(reference)
        out = BytesIO()
        writer.write(out)  # type: ignore[no-untyped-call]
        return out.getvalue()


@pytest.fixture(scope="module")
def tools(script: ModuleType) -> Tools:
    return Tools(script)


def one_byte_changed(body: bytes, marker: bytes) -> bytes:
    at = body.index(marker)
    return body[:at] + bytes([body[at] ^ 1]) + body[at + 1 :]


# --- The four results -----------------------------------------------------------------------------


def test_a_pdf_with_no_signature_is_none_and_pyhanko_is_never_asked(
    tmp_path: Path, plain: bytes, script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(path: Path, expected: int) -> tuple[str, str | None]:
        raise AssertionError("pyHanko was asked about a PDF with no signature")

    monkeypatch.setattr(jobs, "_judged", never)
    assert checked(tmp_path, plain) == ("none", 0, None)
    # A filled form has form fields and no signature.
    assert checked(tmp_path, script.files(None)["10-filled-form.pdf"]) == ("none", 0, None)


def test_the_signed_test_file_is_not_modified_and_the_changed_one_is_modified(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes]
) -> None:
    """Files 12 and 13: the same signature, and one byte of the text it covers changed."""
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == ("not_modified", 1, None)
    assert checked(tmp_path, pair[script.CHANGED_NAME]) == (
        "modified",
        1,
        "covered_bytes_changed",
    )


def test_a_changed_byte_anywhere_the_signature_covers_is_modified(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes]
) -> None:
    signed = pair[script.SIGNED_NAME]
    _first, before, after, rest = script.byte_range(signed)
    # Before the signature's own bytes, and after them.
    for at in (before // 2, after + rest // 2):
        changed = signed[:at] + bytes([signed[at] ^ 1]) + signed[at + 1 :]
        assert checked(tmp_path, changed)[0] in ("modified", "unchecked"), at
    # In the text of a page: the file still opens, and it is `modified`, never `unchecked`.
    assert checked(tmp_path, one_byte_changed(signed, b"Borrower")) == (
        "modified",
        1,
        "covered_bytes_changed",
    )


def test_a_changed_digest_or_signature_value_is_modified(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes]
) -> None:
    """The signature's own bytes are not among those it covers. Changed where the signature
    states the digest it signed, or in the signature's value, its mathematics no longer
    holds."""
    signed = pair[script.SIGNED_NAME]
    _first, before, after, _rest = script.byte_range(signed)
    blob = signed[before + 1 : after - 1]  # the signature, as hexadecimal digits
    length = 4 + int(blob[4:8], 16)  # of the signature itself; zeros fill the rest
    digest = hashlib.sha256(script.signed_bytes(signed)).hexdigest().encode()
    places = {
        # The digest no longer is that of the bytes it covers (and what was signed changed
        # with it): the first of the two is the reason said.
        "the digest it states": (blob.index(digest) + 10, "covered_bytes_changed"),
        # A signature's value is its last part: 256 bytes for the test key.
        "its value": (2 * length - 100, "signature_does_not_hold"),
    }
    for what, (offset, why) in places.items():
        at = before + 1 + offset
        other = b"0" if signed[at : at + 1] != b"0" else b"1"
        changed = signed[:at] + other + signed[at + 1 :]
        assert checked(tmp_path, changed) == ("modified", 1, why), what


def test_the_certificate_inside_a_signature_is_not_what_is_judged(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes]
) -> None:
    """A known limit, by design: the check says whether the PDF changed, never who signed
    it. No certificate is validated, so the certificate a signature carries can itself be
    damaged (here its own signature, which is what makes it a certificate) and the answer is
    the same. Nothing shows a name from it, and nothing says the signer is trusted."""
    from asn1crypto import cms

    signed = pair[script.SIGNED_NAME]
    _first, before, after, _rest = script.byte_range(signed)
    blob = signed[before + 1 : after - 1]
    der = bytes.fromhex(blob[: 2 * (4 + int(blob[4:8], 16))].decode())
    certificate = cms.ContentInfo.load(der)["content"]["certificates"][0].chosen.dump()
    # The last bytes of a certificate are its issuer's signature over it.
    at = before + 1 + 2 * (der.index(certificate) + len(certificate) - 20)
    other = b"0" if signed[at : at + 1] != b"0" else b"1"
    damaged = signed[:at] + other + signed[at + 1 :]
    assert damaged != signed
    assert checked(tmp_path, damaged) == ("not_modified", 1, None)


def test_signatures_made_by_pyhanko_read_the_same_way(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    signed = tools.sign(plain, "Signature1")
    assert checked(tmp_path, signed) == ("not_modified", 1, None)
    assert checked(tmp_path, one_byte_changed(signed, b"Borrower")) == (
        "modified",
        1,
        "covered_bytes_changed",
    )


def test_a_second_signature_added_later_is_no_change(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    """Each signer signs the file as it then is: the first signature covers its revision, not
    the whole file, and what came after it is another signature."""
    twice = tools.sign(tools.sign(plain, "Signature1"), "Signature2")
    assert checked(tmp_path, twice) == ("not_modified", 2, None)


def test_page_content_replaced_in_a_later_revision_is_modified(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    """Every signed byte is as it was, and each signature's mathematics holds: what changed
    was added after them. This is what a changed signed PDF usually looks like."""
    once = tools.sign(plain, "Signature1")
    assert checked(tmp_path, tools.page_replaced(once)) == ("modified", 1, "later_changes")
    twice = tools.sign(once, "Signature2")
    assert checked(tmp_path, tools.page_replaced(twice)) == ("modified", 2, "later_changes")


def test_a_certifying_signature_is_judged_like_any_other_and_is_not_named(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    """An e-signing service certifies a PDF when it seals it. The answer is the same two
    values: that the signature is a certifying one is not said (owner, 2026-12-02)."""
    sealed = tools.certify(plain, "Signature1", "NO_CHANGES")
    assert checked(tmp_path, sealed) == ("not_modified", 1, None)
    assert checked(tmp_path, tools.page_replaced(sealed)) == ("modified", 1, "later_changes")
    # One that allows forms to be filled in and signed, and then a signature: no change.
    open_to_signing = tools.certify(plain, "Signature1", "FILL_FORMS")
    assert checked(tmp_path, tools.sign(open_to_signing, "Signature2")) == ("not_modified", 2, None)


def test_a_document_timestamp_is_checked_and_its_time_is_not_read(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    stamped = tools.timestamp(tools.sign(plain, "Signature1"))
    assert checked(tmp_path, stamped) == ("not_modified", 2, None)
    assert checked(tmp_path, one_byte_changed(stamped, b"Borrower")) == (
        "modified",
        2,
        "covered_bytes_changed",
    )
    # A timestamp alone, on a file nobody signed.
    assert checked(tmp_path, tools.timestamp(plain)) == ("not_modified", 1, None)


def test_a_signature_over_a_weak_digest_is_not_judged(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    """SHA-1, MD5 and MD2 (`pyHanko`'s own list): two different files can be made to have the
    same digest, so such a signature cannot say the file is unchanged."""
    weak = tools.sign(plain, "Signature1", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("unchecked", 1, "weak_digest")


def test_bytes_after_the_end_that_are_no_revision_are_not_counted_as_a_change(
    tmp_path: Path, plain: bytes, tools: Tools
) -> None:
    """A known limit, held here so that it is known: a comment appended after the file's end
    adds no revision, no reader shows it, and `pyHanko` does not count it."""
    signed = tools.sign(plain, "Signature1")
    appended = signed + b"\n% appended after the signed file\n"
    assert checked(tmp_path, appended) == ("not_modified", 1, None)


# --- A signed PDF that is permission-restricted with no password (owner, 2026-12-03) --------------


def test_a_restricted_signed_pdf_is_opened_with_the_empty_password_and_judged(
    tmp_path: Path, script: ModuleType
) -> None:
    """File 35: encrypted, opens for anyone, a certifying signature. `pyHanko` reads nothing of
    an encrypted file until it is opened with a password; the empty one opens this, as it
    does for PDFium, which reads the same file's text. As it was first built, such a file
    read `unchecked` (`pdf_refused`)."""
    restricted = script.restricted_files()[script.RESTRICTED_NAME]
    assert checked(tmp_path, restricted) == ("not_modified", 1, None)
    # One covered byte changed, in the encrypted text of a page.
    _first, before, _after, _rest = script.byte_range(restricted)
    at = before // 2
    changed = restricted[:at] + bytes([restricted[at] ^ 1]) + restricted[at + 1 :]
    assert checked(tmp_path, changed) == ("modified", 1, "covered_bytes_changed")


def test_a_restricted_pdf_that_is_not_certifying_and_a_certifying_one_that_is_not_restricted(
    tmp_path: Path, script: ModuleType
) -> None:
    key, certificate = script.new_signer()
    pages = script.package("Package R", "Fay Testperson", "TEST-R")
    for options in ({"restricted": True}, {"certifying": True}):
        body = script.signed_pdf(pages, seed="r", key=key, certificate=certificate, **options)
        assert checked(tmp_path, body) == ("not_modified", 1, None), options


def test_only_the_empty_password_is_ever_tried_and_a_file_it_does_not_open_is_not_judged(
    tmp_path: Path, script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyhanko.pdf_utils.crypt import AuthResult, AuthStatus
    from pyhanko.pdf_utils.reader import PdfFileReader

    tried: list[object] = []
    real = PdfFileReader.decrypt

    def watching(self: PdfFileReader, password: str | bytes) -> AuthResult:
        tried.append(password)
        return real(self, password)

    monkeypatch.setattr(PdfFileReader, "decrypt", watching)
    restricted = script.restricted_files()[script.RESTRICTED_NAME]
    assert checked(tmp_path, restricted)[0] == "not_modified"
    assert tried == [b""]
    # A file that is not encrypted is asked for no password at all.
    tried.clear()
    assert checked(tmp_path, script.signed_files()[script.SIGNED_NAME])[0] == "not_modified"
    assert tried == []

    # If the empty password does not open it, nothing else is tried and it is not judged.
    def refusing(self: PdfFileReader, password: str | bytes) -> AuthResult:
        tried.append(password)
        return AuthResult(status=AuthStatus.FAILED)

    monkeypatch.setattr(PdfFileReader, "decrypt", refusing)
    assert checked(tmp_path, restricted) == ("unchecked", 1, "pdf_refused")
    assert tried == [b""]
    # In the job's own words: one password, and it is the empty one.
    source = inspect.getsource(jobs._judged)
    assert source.count("decrypt(") == 1 and 'reader.decrypt(b"")' in source
    assert "decrypt_pubkey" not in source and "password" not in source.replace(
        "empty password", ""
    ).replace("real password", "")


def test_a_pdf_that_needs_a_real_password_is_never_opened_by_the_check(
    tmp_path: Path, script: ModuleType
) -> None:
    """The inspection holds such a file before this step. If one came this far, PDFium would
    not open it, and `pyHanko` is not loaded for it."""
    made = script.files(None)
    for name in ("03-password-protected.pdf", "07-password-protected-128.pdf"):
        assert checked(tmp_path, made[name]) == ("unchecked", 0, "not_opened"), name


# --- What cannot be said is `unchecked` -----------------------------------------------------------


def test_a_file_that_does_not_open_is_unchecked(tmp_path: Path, script: ModuleType) -> None:
    made = script.files(None)
    for name in ("03-password-protected.pdf", "06-not-a-pdf.pdf"):
        assert checked(tmp_path, made[name]) == ("unchecked", 0, "not_opened"), name
    assert checked(tmp_path, b"%PDF-1.7 " + bytes(range(256)) * 8) == (
        "unchecked",
        0,
        "not_opened",
    )


@pytest.mark.parametrize("coverage", ["UNCLEAR", "CONTIGUOUS_BLOCK_FROM_START"])
def test_a_signature_that_covers_less_than_a_whole_revision_is_modified(
    tmp_path: Path,
    script: ModuleType,
    pair: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    coverage: str,
) -> None:
    """The file then holds bytes nobody signed, beside the signature's own. The coverage is
    `pyHanko`'s judgement (its own tests hold it); this holds what the job makes of it."""
    from pyhanko.sign.validation.pdf_embedded import EmbeddedPdfSignature
    from pyhanko.sign.validation.status import SignatureCoverageLevel

    level = getattr(SignatureCoverageLevel, coverage)
    monkeypatch.setattr(EmbeddedPdfSignature, "evaluate_signature_coverage", lambda self: level)
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == (
        "modified",
        1,
        "less_than_a_revision",
    )


def test_when_the_two_readers_count_differently_nothing_is_judged(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PDFium says how many signatures there are and `pyHanko` judges them. A file the two
    read differently is one somebody made to be read differently."""
    monkeypatch.setattr(jobs, "_signature_count", lambda path: 2)
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == ("unchecked", 2, "readers_disagree")


def test_whatever_the_parser_raises_is_unchecked_and_memory_is_the_parents_to_name(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reason is the kind of refusal, by the error's class: never its words, which could
    hold anything from the file."""
    from pyhanko.pdf_utils.misc import PdfReadError, PdfStrictReadError
    from pyhanko.sign.general import CMSExtractionError
    from pyhanko.sign.validation.errors import SignatureValidationError

    def raising(error: BaseException) -> Callable[[Path, int], tuple[str, str | None]]:
        def check(path: Path, expected: int) -> tuple[str, str | None]:
            raise error

        return check

    signed = pair[script.SIGNED_NAME]
    words = "TEXT FROM THE FILE"
    for error, why in (
        (PdfReadError(words), "pdf_refused"),
        (PdfStrictReadError(words), "pdf_refused"),
        (SignatureValidationError(words), "signature_refused"),
        (CMSExtractionError(words), "signature_refused"),  # type: ignore[no-untyped-call]
        (ValueError(words), "error"),
        (KeyError(words), "error"),
        (RecursionError(), "error"),
        (OverflowError(), "error"),
        (OSError(), "error"),
        (AssertionError(words), "error"),
    ):
        monkeypatch.setattr(jobs, "_judged", raising(error))
        found = checked(tmp_path, signed)
        assert found == ("unchecked", 1, why), error
        assert words not in repr(jobs.signature(tmp_path / "document.pdf"))
    # The address-space limit ends the child with its own status (`memory_limit`).
    monkeypatch.setattr(jobs, "_judged", raising(MemoryError()))
    with pytest.raises(MemoryError):
        checked(tmp_path, signed)


def test_more_signatures_than_are_checked_one_by_one_is_unchecked(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(path: Path, expected: int) -> tuple[str, str | None]:
        raise AssertionError("checked one by one")

    monkeypatch.setattr(jobs, "_judged", never)
    monkeypatch.setattr(jobs, "_signature_count", lambda path: jobs.MAX_SIGNATURES + 1)
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == (
        "unchecked",
        jobs.MAX_SIGNATURES,
        "too_many_signatures",
    )
    assert jobs.MAX_SIGNATURES == runner.MAX_SIGNATURES


def test_a_signature_of_a_kind_that_is_not_known_is_not_judged(
    tmp_path: Path, script: ModuleType, pair: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a signature over the file's bytes and a document timestamp are judged."""
    from pyhanko.sign.validation import generic_cms
    from pyhanko.sign.validation.errors import SignatureValidationError

    def refuses(*args: Any, **kwargs: Any) -> tuple[bool, bool]:
        raise SignatureValidationError("not as expected")

    monkeypatch.setattr(generic_cms, "validate_sig_integrity", refuses)
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == ("unchecked", 1, "signature_refused")


# --- The parent distrusts the answer --------------------------------------------------------------


def test_the_job_is_one_of_the_childs_jobs_and_has_its_own_result_model() -> None:
    assert jobs.JOBS["signature"] is jobs.signature
    assert runner.RESULTS["signature"] is runner.SignatureCheck
    assert "signature" not in jobs.PAGE_JOBS  # it sends nothing down the page channel


@pytest.mark.parametrize(
    ("document", "signatures"),
    [
        ({"result": "none", "signatures": 0, "why": None}, 0),
        ({"result": "not_modified", "signatures": 1, "why": None}, 1),
        ({"result": "modified", "signatures": 3, "why": "later_changes"}, 3),
        ({"result": "modified", "signatures": 1, "why": "covered_bytes_changed"}, 1),
        ({"result": "unchecked", "signatures": 0, "why": "not_opened"}, 0),
        ({"result": "unchecked", "signatures": 2, "why": "weak_digest"}, 2),
    ],
)
def test_a_valid_answer_is_returned(document: dict[str, Any], signatures: int) -> None:
    result = runner.signature(SOURCE, spawn=output(document))
    assert (result.result, result.signatures) == (document["result"], signatures)
    assert result.why == document["why"]


@pytest.mark.parametrize(
    "document",
    [
        {"result": "valid", "signatures": 1, "why": None},
        {"result": "trusted", "signatures": 1, "why": None},
        {"result": "verified", "signatures": 1, "why": None},
        {"result": "certified", "signatures": 1, "why": None},
        {"result": "NOT_MODIFIED", "signatures": 1, "why": None},
        {"result": None, "signatures": 1, "why": None},
        {"result": "not_modified", "why": None},
        {"signatures": 1, "why": None},
        {"result": "not_modified", "signatures": 1},
        {"result": "not_modified", "signatures": "1", "why": None},
        {"result": "not_modified", "signatures": 1.0, "why": None},
        {"result": "not_modified", "signatures": True, "why": None},
        {"result": "not_modified", "signatures": -1, "why": None},
        {"result": "not_modified", "signatures": runner.MAX_SIGNATURES + 1, "why": None},
        # A count that does not fit the result.
        {"result": "none", "signatures": 1, "why": None},
        {"result": "not_modified", "signatures": 0, "why": None},
        {"result": "modified", "signatures": 0, "why": "later_changes"},
        # A reason that does not fit the result, or is none of the fixed ones.
        {"result": "none", "signatures": 0, "why": "not_opened"},
        {"result": "not_modified", "signatures": 1, "why": "later_changes"},
        {"result": "modified", "signatures": 1, "why": None},
        {"result": "modified", "signatures": 1, "why": "weak_digest"},
        {"result": "unchecked", "signatures": 1, "why": None},
        {"result": "unchecked", "signatures": 1, "why": "later_changes"},
        {"result": "unchecked", "signatures": 1, "why": "PdfReadError: text from the file"},
        {"result": "modified", "signatures": 1, "why": "the amount on page 1"},
        {"result": "modified", "signatures": 1, "why": 3},
        # Nothing else may travel with the answer: no time, no name, no kind of signature.
        {
            "result": "not_modified",
            "signatures": 1,
            "why": None,
            "signed_at": "2026-11-02T14:05:00Z",
        },
        {"result": "not_modified", "signatures": 1, "why": None, "signer": "Eli Testperson"},
        {"result": "not_modified", "signatures": 1, "why": None, "certifying": True},
        {"result": "not_modified", "signatures": 1, "why": None, "path": "/work/job/d.pdf"},
        [],
        "not_modified",
    ],
)
def test_anything_else_is_bad_output(document: Any) -> None:
    with pytest.raises(runner.SandboxBadOutput):
        runner.signature(SOURCE, spawn=output(document))


def test_a_child_that_does_not_end_well_is_named_and_gives_no_answer() -> None:
    for done, reason in (
        (Completed(returncode=-9, stdout=b"", timed_out=True), "wall_clock_timeout"),
        (Completed(returncode=-24, stdout=b""), "cpu_limit"),
        (Completed(returncode=12, stdout=b""), "memory_limit"),
        (Completed(returncode=-11, stdout=b""), "signal_SIGSEGV"),
        (Completed(returncode=1, stdout=b""), "exit_1"),
    ):
        with pytest.raises(runner.SandboxError) as caught:
            runner.signature(SOURCE, spawn=spawn_returning(done))
        assert caught.value.reason == reason


def test_the_child_is_started_for_this_job_on_this_file_with_the_ordinary_limits() -> None:
    seen: list[Any] = []

    def spawn(argv: Any, limits: Any) -> Completed:
        seen.append((list(argv), limits))
        return Completed(
            returncode=0,
            stdout=json.dumps({"result": "none", "signatures": 0, "why": None}).encode(),
        )

    runner.signature(SOURCE, spawn=spawn)
    [(argv, limits)] = seen
    assert argv[-3:] == [runner.CHILD_MODULE, "signature", str(SOURCE)]
    # No file may be written and the clock is the ordinary one: an ending at a limit is a
    # check that could not finish, which flags the document and does not fail it.
    assert limits == Limits() and limits.file_size_bytes == 0


def test_the_task_hands_the_step_the_sandbox_job_and_passes_its_answer_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Path] = []

    def answer(source: Path) -> runner.SignatureCheck:
        seen.append(source)
        return runner.SignatureCheck(result="modified", signatures=2, why="later_changes")

    monkeypatch.setattr(runner, "signature", answer)
    assert entry.signature_check(SOURCE) == SignatureResult(
        result="modified", signatures=2, why="later_changes"
    )
    assert seen == [SOURCE]
    source = Path(entry.__file__).read_text(encoding="utf-8")
    assert "signature=signature_check," in source and "signature=None" not in source


# --- No time, and nothing about who signed --------------------------------------------------------


def test_the_answer_has_a_result_and_a_count_and_no_time_at_every_step() -> None:
    """A certifying signature's time is the e-signing service's, never a signer's (owner,
    2026-12-01): no time leaves the child, so none can be shown or copied."""
    answer = {"result", "signatures", "why"}
    assert set(runner.SignatureCheck.model_fields) == answer
    assert {f.name for f in dataclasses.fields(SignatureResult)} == answer
    assert set(inspect.signature(runner.SignatureCheck).parameters) == answer
    # `why` is a code from a fixed set: none of them is or holds a time, a name or a place.
    assert set(jobs.MODIFIED_WHYS) == set(runner.SIGNATURE_MODIFIED_WHYS)
    assert set(jobs.UNCHECKED_WHYS) == set(runner.SIGNATURE_UNCHECKED_WHYS)
    assert set(jobs.NOT_MODIFIED_WHYS) == set(runner.SIGNATURE_NOT_MODIFIED_WHYS)
    assert set(jobs.OLDER_METHOD_WHYS) == set(runner.SIGNATURE_OLDER_METHOD_WHYS)
    # Thirteen since the one tolerance (owner, 2026-12-03): the last goes with `not_modified`.
    # Twenty-two since a signature made by an older method (owner, 2026-12-03): one more
    # for `modified`, two for `unchecked` (it does not cover the whole file), and six for
    # a signature that is not checked.
    assert set(runner.SIGNATURE_WHYS) == {
        "covered_bytes_changed",
        "signature_does_not_hold",
        "less_than_a_revision",
        "later_changes",
        "sha1_digest_differs",
        # Owner, 2026-12-04: a right digest under a signature that does not hold, and a
        # signature that could not be tried for an error.
        "sha1_signature_does_not_hold",
        "signature_check_failed",
        "not_opened",
        "too_many_signatures",
        "readers_disagree",
        "weak_digest",
        "unknown_kind",
        "pdf_refused",
        "signature_refused",
        "error",
        "content_after_signed_range",
        "range_leaves_bytes_unsigned",
        "tolerated_free_entry",
        "method_not_checked",
        "not_the_only_signature",
        "byte_range_not_read",
        "signed_attributes",
        "structure_not_read",
        "signature_not_confirmed",
        # Owner, 2026-12-04: a signer's digest of a kind that is not judged has its own.
        "digest_kind_not_checked",
    }


def test_the_job_reads_no_time_validates_no_certificate_and_fetches_nothing() -> None:
    source = "".join(
        inspect.getsource(function)
        for function in (jobs.signature, jobs._judged, jobs._signature_count, jobs._refusal)
    )
    code = "\n".join(
        line.split("#")[0] for line in source.splitlines() if not line.strip().startswith("#")
    )
    for forbidden in (
        # A time of the signature's, of a timestamp's or of a certificate's.
        "gen_time",
        "signing_time",
        "self_reported",
        "timestamp_validity",
        "not_valid",
        "validity",
        "datetime",
        '"/M"',
        # Who signed, and whether to trust them.
        "subject",
        "ValidationContext",
        "validate_pdf_signature",
        "validate_pdf_timestamp",
        "trust",
        # The functions that need an event loop or a network.
        "async",
        "await",
        "asyncio",
        "aiohttp",
        "fetch",
        "requests",
    ):
        assert forbidden not in code, forbidden
    # The synchronous integrity functions, and only they.
    for used in ("compute_integrity_info", "summarise_integrity_info", "validate_sig_integrity"):
        assert used in code, used


def test_no_signature_line_or_code_says_valid_trusted_or_verified() -> None:
    assert (
        jobs.SIGNATURE_NONE,
        jobs.SIGNATURE_NOT_MODIFIED,
        jobs.SIGNATURE_MODIFIED,
        jobs.SIGNATURE_UNCHECKED,
    ) == FOUR
    for code in FOUR:
        assert not any(word in code for word in ("valid", "trust", "verif"))


# --- pyHanko is loaded in the child and nowhere else ----------------------------------------------


def _top_level_imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def test_pyhanko_is_imported_inside_one_function_of_the_childs_jobs_and_nowhere_else() -> None:
    child_only = tuple(runner.CHILD_ONLY_MODULES)
    for tree in ("api", "db", "infra", "schemas", "tss", "workers"):
        for path in (ROOT / tree).rglob("*.py"):
            if ".venv" in path.parts or "node_modules" in path.parts:
                continue
            found = [name for name in imports(path) if name.split(".")[0] in child_only]
            if path == WORKERS / "sandbox" / "jobs.py":
                # `asn1crypto` since a signature made by an older method (owner,
                # 2026-12-03): its message is read in the function that judges one.
                # `zxingcpp` since the barcode on the back of a license (owner, 2026-12-27):
                # imported in the one function that reads a picture's barcode.
                assert found and all(
                    name.startswith("pyhanko.") or name in ("asn1crypto", "zxingcpp")
                    for name in found
                ), found
                # Never at the top of the module: only when a signed file is being judged.
                top = [n for n in _top_level_imports(path) if n.split(".")[0] in child_only]
                assert top == []
            else:
                assert found == [], (path, found)
    function = ast.parse(inspect.getsource(jobs._judged))
    inside = [n.module for n in ast.walk(function) if isinstance(n, ast.ImportFrom)]
    # `pyhanko.pdf_utils` for its `xref`, which the one tolerance hooks (owner, 2026-12-03).
    assert sorted(m for m in inside if m and m.startswith("pyhanko")) == [
        "pyhanko.pdf_utils",
        "pyhanko.pdf_utils.crypt",
        "pyhanko.pdf_utils.reader",
        "pyhanko.sign.validation.generic_cms",
        "pyhanko.sign.validation.status",
        "pyhanko.sign.validation.utils",
    ]


def test_the_childs_libraries_are_nineteen_of_the_twenty_packages_the_image_gained() -> None:
    """`runner.CHILD_ONLY_MODULES` is every package the worker task's image gained with the
    check, by the name it is imported under: the fifteen that are new to the lock, and five
    the lock already held for other uses (`cryptography` and what it needs, `idna`). `attrs`
    is imported as `attr` and as `attrs`; `cffi` also as `_cffi_backend`.

    The twentieth, `certifi`, is not on the list: the main process loads it (below)."""
    new_to_the_lock = {
        "aiohappyeyeballs",
        "aiohttp",
        "aiosignal",
        "asn1crypto",
        "attr",
        "attrs",
        "frozenlist",
        "lxml",
        "multidict",
        "oscrypto",
        "propcache",
        "pyhanko",
        "pyhanko_certvalidator",
        "tzlocal",
        "uritools",
        "yarl",
    }
    new_to_the_image = {"_cffi_backend", "cffi", "cryptography", "idna", "pycparser"}
    # And one that came with the barcode on the back of a license (owner, 2026-12-27): the
    # reader, which brought no other package in. The main process never loads it either.
    barcode_reader = {"zxingcpp"}
    assert set(runner.CHILD_ONLY_MODULES) == new_to_the_lock | new_to_the_image | barcode_reader
    assert len(runner.CHILD_ONLY_MODULES) == len(set(runner.CHILD_ONLY_MODULES)) == 22
    assert "certifi" not in runner.CHILD_ONLY_MODULES
    for name in runner.CHILD_ONLY_MODULES:
        assert importlib.util.find_spec(name) is not None, name
    assert runner.child_only_loaded() == sorted(
        name for name in runner.CHILD_ONLY_MODULES if name in sys.modules
    )
    # None is a library the task's main process is built on.
    assert not set(runner.CHILD_ONLY_MODULES) & {
        "boto3",
        "botocore",
        "psycopg",
        "sqlalchemy",
        "pydantic",
        "pypdfium2",
    }


PARENT = """
import json, sys
import assay_workers.worker.__main__
import assay_workers.worker.run
import assay_workers.worker.probe
import assay_workers.worker.signers
from assay_workers.sandbox import runner
jobs = "assay_workers.sandbox.jobs" in sys.modules
certifi = "certifi" in sys.modules
print(json.dumps({"loaded": runner.child_only_loaded(), "jobs": jobs, "certifi": certifi}))
"""


def test_the_tasks_main_process_loads_none_of_them() -> None:
    """Everything the task's main process imports, in a fresh interpreter: the entry point, the
    steps, the probe and the sandbox's parent side. Neither `pyHanko` nor `aiohttp` nor
    anything else the check brought in is loaded, and neither is the module of the jobs."""
    done = subprocess.run(
        [sys.executable, "-c", PARENT], capture_output=True, text=True, check=True, cwd=ROOT
    )
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert (found["loaded"], found["jobs"]) == ([], False)
    # The one package of the twenty this process does load: botocore imports `certifi` when
    # it is installed, for the path of its file of CA certificates.
    assert found["certifi"] is True
    import botocore.httpsession

    source = Path(botocore.httpsession.__file__).read_text(encoding="utf-8")
    assert "from certifi import where" in source


def test_loading_the_job_loads_aiohttp_which_is_why_only_the_child_may() -> None:
    """Option A (owner, 2026-12-02): `aiohttp` stays in the image, because everything under
    `pyhanko.sign` imports it when loaded. This shows that it does, in a fresh interpreter."""
    code = (
        "import sys\n"
        "from assay_workers.sandbox import jobs\n"
        "before = 'aiohttp' in sys.modules or 'pyhanko' in sys.modules\n"
        "import pyhanko.sign.validation.generic_cms\n"
        "print(before, 'aiohttp' in sys.modules)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=ROOT
    )
    # Importing the jobs module loads neither; judging a signed file loads both.
    assert done.stdout.split() == ["False", "True"]


def test_a_result_the_step_would_refuse_cannot_come_from_the_runner() -> None:
    """The step stores only the four results; the runner's model admits only those four."""
    with pytest.raises(ValidationError):
        runner.SignatureCheck(result="valid", signatures=1, why=None)  # type: ignore[arg-type]
