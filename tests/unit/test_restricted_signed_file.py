"""File 35, `35-signed-restricted.pdf` (owner, 2026-12-03): a signed PDF that is
permission-restricted with no password, with a certifying signature.

An e-signing service's sealed download can be such a file: it opens for anyone, its owner's
password is what would allow printing, copying or changing it, and its one signature is the
document's certifying signature. The pipeline opens it like any PDF that needs no password.
The signature check must open it the same way: with the empty password, and with no other.

Made-up content, a made-up signer, a key that is never kept.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pypdfium2
import pypdfium2.raw as pdfium
import pytest

from assay_workers.sandbox import jobs
from tests.unit.test_invisible_form_field import pages, to_textract
from tests.unit.test_make_test_files import page_texts
from tests.unit.test_signed_test_files import verify

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_restricted_file"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def body(script: ModuleType) -> bytes:
    made: bytes = script.restricted_files()[script.RESTRICTED_NAME]
    return made


def test_it_opens_with_no_password_and_is_restricted(body: bytes, tmp_path: Path) -> None:
    path = tmp_path / "document.pdf"
    path.write_bytes(body)
    # The pipeline's own inspection: a PDF that opens, three pages, no password asked for.
    assert jobs.inspect(path) == {"problem": None, "pages": 3}
    document = pypdfium2.PdfDocument(path)
    try:
        # Encrypted (the standard handler, revision 3), and restricted: neither printing,
        # nor changing, nor copying, nor filling in is among what it allows.
        assert pdfium.FPDF_GetSecurityHandlerRevision(document.raw) == 3
        allowed = pdfium.FPDF_GetDocPermissions(document.raw)
        for bit in (3, 4, 5, 6, 9, 11, 12):
            assert not allowed & (1 << (bit - 1)), bit
        assert int(pdfium.FPDF_GetSignatureCount(document.raw)) == 1
    finally:
        document.close()


def test_its_pages_are_the_packages_and_its_text_is_not_readable_in_the_file(
    script: ModuleType, body: bytes
) -> None:
    plain = script.pdf(script.package("Package 035", "Fay Testperson", "TEST-035"))
    assert page_texts(body) == page_texts(plain)
    # Encrypted: no line of a page, and no text string of the signature, is in the bytes.
    for text in (b"Fay Testperson", b"TEST-035", b"Eli Testperson)", b"Synthetic test signature"):
        assert text not in body
    assert b"/Encrypt " in body and b"/Filter /Standard" in body


def test_its_signature_is_a_certifying_one_over_everything_but_itself(
    script: ModuleType, body: bytes
) -> None:
    first, before, after, rest = script.byte_range(body)
    assert first == 0 and after + rest == len(body)
    assert after - before == 2 * script.SIGNATURE_ROOM + 2
    # The signature's own bytes are not encrypted (the format leaves them as they are), and
    # it verifies as its made-up signer's over exactly what the byte range names.
    verify(script, body)
    # A certifying signature: the document's permissions point at it, and it allows no change.
    assert b"/Perms << /DocMDP " in body
    assert b"/TransformMethod /DocMDP" in body and b"/TransformParams /P 1 " in body


def test_no_page_of_it_goes_to_textract(body: bytes) -> None:
    """Its signature field has no area, so no page counts as drawn on: the text is the text
    layer's, as for 12."""
    records = pages(body)
    assert len(records) == 3
    assert [to_textract(record) for record in records] == [False, False, False]


def test_it_is_new_on_every_run_and_holds_no_key(script: ModuleType, body: bytes) -> None:
    again = script.restricted_files()[script.RESTRICTED_NAME]
    assert again != body and len(again) == len(body)
    assert b"PRIVATE KEY" not in body and b"BEGIN CERTIFICATE" not in body
    fresh = script.restricted_files("run-a")[script.RESTRICTED_NAME]
    assert "Test run: run-a" in page_texts(fresh)[0]


def test_the_files_made_before_it_are_the_same_bytes(script: ModuleType) -> None:
    """The encryption gained an owner's password and its own permissions for this file. With
    neither given it is what it was: the two password-protected files have not changed."""
    made = script.files(None)
    for name, password, bits in (
        ("03-password-protected.pdf", script.PASSWORD, 40),
        ("07-password-protected-128.pdf", script.PASSWORD, 128),
    ):
        document = pypdfium2.PdfDocument(made[name], password=password)
        try:
            assert len(document) == 3, (name, bits)
        finally:
            document.close()
        with pytest.raises(pypdfium2.PdfiumError):
            pypdfium2.PdfDocument(made[name])


# --- File 36: the same kind of file, encrypted with AES (owner, 2026-12-03) -----------------------


@pytest.fixture(scope="module")
def aes_body(script: ModuleType) -> bytes:
    made: bytes = script.restricted_files()[script.RESTRICTED_AES_NAME]
    return made


def test_the_aes_file_opens_with_no_password_and_is_restricted(
    aes_body: bytes, tmp_path: Path
) -> None:
    path = tmp_path / "document.pdf"
    path.write_bytes(aes_body)
    assert jobs.inspect(path) == {"problem": None, "pages": 3}
    document = pypdfium2.PdfDocument(path)
    try:
        # The standard handler's revision 4: a crypt filter, which here is AES.
        assert pdfium.FPDF_GetSecurityHandlerRevision(document.raw) == 4
        allowed = pdfium.FPDF_GetDocPermissions(document.raw)
        for bit in (3, 4, 5, 6, 9, 11, 12):
            assert not allowed & (1 << (bit - 1)), bit
        assert int(pdfium.FPDF_GetSignatureCount(document.raw)) == 1
    finally:
        document.close()
    assert b"/CFM /AESV2" in aes_body and b"/StmF /StdCF /StrF /StdCF" in aes_body


def test_the_aes_files_pages_are_the_packages_and_its_text_is_not_readable_in_the_file(
    script: ModuleType, aes_body: bytes
) -> None:
    plain = script.pdf(script.package("Package 036", "Gus Testperson", "TEST-036"))
    assert page_texts(aes_body) == page_texts(plain)
    for text in (b"Gus Testperson", b"TEST-036", b"Eli Testperson)", b"Synthetic test signature"):
        assert text not in aes_body


def test_the_aes_files_signature_is_a_certifying_one_and_verifies(
    script: ModuleType, aes_body: bytes
) -> None:
    first, _before, after, rest = script.byte_range(aes_body)
    assert first == 0 and after + rest == len(aes_body)
    verify(script, aes_body)
    assert b"/Perms << /DocMDP " in aes_body and b"/TransformMethod /DocMDP" in aes_body


def test_no_page_of_the_aes_file_goes_to_textract(aes_body: bytes) -> None:
    records = pages(aes_body)
    assert len(records) == 3
    assert [to_textract(record) for record in records] == [False, False, False]


def test_the_signature_check_judges_the_aes_file(script: ModuleType, tmp_path: Path) -> None:
    """Opened with the empty password, as 35 is: not modified; and with one covered byte
    changed, modified."""
    body = script.restricted_files()[script.RESTRICTED_AES_NAME]
    path = tmp_path / "document.pdf"
    path.write_bytes(body)
    assert jobs.signature(path) == {"result": "not_modified", "signatures": 1, "why": None}
    at = script.byte_range(body)[1] // 2
    path.write_bytes(body[:at] + bytes([body[at] ^ 1]) + body[at + 1 :])
    assert jobs.signature(path) == {
        "result": "modified",
        "signatures": 1,
        "why": "covered_bytes_changed",
    }


def test_aes_is_refused_at_40_bits(script: ModuleType) -> None:
    with pytest.raises(ValueError, match="AES needs 128 bits"):
        script.Encryption("", bytes(16), bits=40, aes=True)
