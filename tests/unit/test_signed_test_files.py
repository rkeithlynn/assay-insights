"""The two signed test files (`scripts/make_test_files.py`: 12 and 13) are what they claim.

12 carries one real PDF digital signature: a detached PKCS#7 signature over the whole file
except the signature's own hex string. 13 is 12 with one byte of its text changed inside the
signed range. Both are checked here without any PDF signing library:

- PDFium, the worker's own PDF library, sees one signature in each, of the kind the file
  says, over the byte range the file says;
- the signature is verified by hand: its signed attributes carry the SHA-256 of the signed
  bytes, and the signer's certificate (in the signature itself) verifies the RSA signature
  over those attributes. For 12 both hold. For 13 the digest no longer matches the file.

The signature check itself (`pyHanko`, in a sandbox child) arrives on or after 2026-12-03;
these files are what it will be tried on.
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pypdfium2
import pypdfium2.raw as pdfium_c
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs7

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"

# DER tags.
SEQUENCE, SET, OCTET_STRING, OBJECT_ID = 0x30, 0x31, 0x04, 0x06
CONTEXT_0 = 0xA0
# id-signedData (1.2.840.113549.1.7.2) and the messageDigest attribute (1.2.840.113549.1.9.4).
SIGNED_DATA = bytes.fromhex("2a864886f70d010702")
MESSAGE_DIGEST = bytes.fromhex("2a864886f70d010904")


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_test_files_signed", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_test_files_signed"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:
    result: dict[str, bytes] = script.signed_files()
    return result


# --- A little DER, enough to read a signature ---------------------------------------------------


def element(data: bytes, at: int) -> tuple[int, int, int]:
    """One DER element at `at`: its tag, and where its value starts and ends."""
    tag, length, at = data[at], data[at + 1], at + 2
    if length & 0x80:
        size = length & 0x7F
        assert size, "indefinite lengths are not DER"
        length, at = int.from_bytes(data[at : at + size], "big"), at + size
    assert at + length <= len(data)
    return tag, at, at + length


def children(data: bytes, start: int, end: int) -> list[tuple[int, int, int, int]]:
    """The elements between `start` and `end`: tag, where each begins, its value's bounds."""
    found = []
    at = start
    while at < end:
        tag, value, after = element(data, at)
        found.append((tag, at, value, after))
        at = after
    assert at == end
    return found


def signer_info(cms: bytes) -> tuple[bytes, bytes, bytes]:
    """From a CMS SignedData with one signer: the signed attributes as they are signed (a
    SET), the message digest they carry, and the signature."""
    tag, value, end = element(cms, 0)
    assert tag == SEQUENCE
    content_type, content = children(cms, value, end)
    assert content_type[0] == OBJECT_ID and cms[content_type[2] : content_type[3]] == SIGNED_DATA
    assert content[0] == CONTEXT_0
    [signed_data] = children(cms, content[2], content[3])
    parts = children(cms, signed_data[2], signed_data[3])
    # version, digestAlgorithms, encapContentInfo, [0] certificates, signerInfos.
    assert [p[0] for p in parts] == [0x02, SET, SEQUENCE, CONTEXT_0, SET]
    # Detached: the content itself is not in the signature.
    assert len(children(cms, parts[2][2], parts[2][3])) == 1
    [signer] = children(cms, parts[4][2], parts[4][3])
    fields = children(cms, signer[2], signer[3])
    # version, sid, digestAlgorithm, [0] signedAttrs, signatureAlgorithm, signature.
    assert [f[0] for f in fields] == [0x02, SEQUENCE, SEQUENCE, CONTEXT_0, SEQUENCE, OCTET_STRING]
    attributes = fields[3]
    digest = None
    for attribute in children(cms, attributes[2], attributes[3]):
        oid, values = children(cms, attribute[2], attribute[3])
        if cms[oid[2] : oid[3]] == MESSAGE_DIGEST:
            [octets] = children(cms, values[2], values[3])
            digest = cms[octets[2] : octets[3]]
    assert digest is not None
    # What is signed is the attributes as a SET: the same bytes with the tag changed.
    signed = bytes([SET]) + cms[attributes[1] + 1 : attributes[3]]
    return signed, digest, cms[fields[5][2] : fields[5][3]]


def contents(script: ModuleType, body: bytes) -> bytes:
    """The signature's DER, from the hex string the byte range leaves out."""
    first, before, after, rest = script.byte_range(body)
    assert first == 0 and after + rest == len(body)
    hex_string = body[before:after]
    assert hex_string[:1] == b"<" and hex_string[-1:] == b">"
    assert len(hex_string) == 2 * script.SIGNATURE_ROOM + 2
    padded = bytes.fromhex(hex_string[1:-1].decode("ascii"))
    _tag, _value, end = element(padded, 0)
    assert set(padded[end:]) <= {0}  # after the signature, only padding
    return padded[:end]


def verify(script: ModuleType, body: bytes) -> None:
    """Raises unless the signature in `body` is its signer's, over exactly the bytes the
    byte range names."""
    cms = contents(script, body)
    [certificate] = pkcs7.load_der_pkcs7_certificates(cms)
    signed, digest, signature = signer_info(cms)
    key = certificate.public_key()
    assert isinstance(key, rsa.RSAPublicKey)
    key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    if hashlib.sha256(script.signed_bytes(body)).digest() != digest:
        raise InvalidSignature("the file is not what was signed")


# --- The files -----------------------------------------------------------------------------------


def test_the_signed_file_has_one_signature_over_everything_but_itself(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    body = made[script.SIGNED_NAME]
    for word in (
        b"/Type /Sig",
        b"/Filter /Adobe.PKCS7",
        b"/SubFilter /adbe.pkcs7.detached",
        b"/FT /Sig",
        b"/SigFlags 3",
    ):
        assert body.count(word) == 1, word
    assert body.count(b"/ByteRange [") == 1 and body.count(b"/Contents <") == 1
    first, before, after, rest = script.byte_range(body)
    # The whole file except the hex string: from the start to its `<`, and from after its `>`
    # to the end.
    assert first == 0 and before + (after - before) + rest == len(body)
    assert body[before:after].startswith(b"<") and body[before:after].endswith(b">")
    assert body[before - len(b"/Contents ") : before] == b"/Contents "
    covered = script.signed_bytes(body)
    assert len(covered) == len(body) - (2 * script.SIGNATURE_ROOM + 2)
    assert b"/ByteRange [" in covered and b"/Contents " in covered


def test_the_signature_is_real_and_is_its_made_up_signers(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    body = made[script.SIGNED_NAME]
    cms = contents(script, body)
    [certificate] = pkcs7.load_der_pkcs7_certificates(cms)
    assert "synthetic test signer" in certificate.subject.rfc4514_string()
    assert certificate.subject == certificate.issuer  # self-signed: nobody real vouches for it
    verify(script, body)  # does not raise


def test_the_changed_file_differs_in_one_signed_byte_and_no_longer_verifies(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    signed, changed = made[script.SIGNED_NAME], made[script.CHANGED_NAME]
    assert len(signed) == len(changed)
    different = [i for i, (a, b) in enumerate(zip(signed, changed, strict=True)) if a != b]
    assert len(different) == 1
    _first, before, _after, _rest = script.byte_range(signed)
    assert different[0] < before  # inside the signed range, before the signature
    # The same byte range and the same signature as the file it was made from.
    assert script.byte_range(changed) == script.byte_range(signed)
    assert contents(script, changed) == contents(script, signed)
    with pytest.raises(InvalidSignature):
        verify(script, changed)
    # What changed is a value on the first page.
    first_page = pypdfium2.PdfDocument(signed)
    changed_page = pypdfium2.PdfDocument(changed)
    try:
        assert "Amount: $250,000.00" in first_page[0].get_textpage().get_text_range()
        assert "Amount: $950,000.00" in changed_page[0].get_textpage().get_text_range()
    finally:
        first_page.close()
        changed_page.close()


def test_pdfium_sees_the_signature_and_its_byte_range(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    for name in (script.SIGNED_NAME, script.CHANGED_NAME):
        body = made[name]
        document = pypdfium2.PdfDocument(body)
        try:
            assert len(document) == 3
            assert "SYNTHETIC TEST DOCUMENT" in document[0].get_textpage().get_text_range()
            assert "TEST-012" in document[0].get_textpage().get_text_range()
            assert pdfium_c.FPDF_GetSignatureCount(document.raw) == 1
            signature = pdfium_c.FPDF_GetSignatureObject(document.raw, 0)
            numbers = (ctypes.c_int * 4)()
            assert pdfium_c.FPDFSignatureObj_GetByteRange(signature, numbers, 4) == 4
            assert tuple(numbers) == script.byte_range(body)
            size = pdfium_c.FPDFSignatureObj_GetSubFilter(signature, None, 0)
            buffer = ctypes.create_string_buffer(size)
            pdfium_c.FPDFSignatureObj_GetSubFilter(signature, buffer, size)
            assert buffer.value == b"adbe.pkcs7.detached"
            # PDFium hands back the signature's bytes, padding and all.
            length = pdfium_c.FPDFSignatureObj_GetContents(signature, None, 0)
            assert length == script.SIGNATURE_ROOM
            held = ctypes.create_string_buffer(length)
            pdfium_c.FPDFSignatureObj_GetContents(signature, held, length)
            assert held.raw.startswith(contents(script, body))
        finally:
            document.close()


def test_the_signed_files_are_new_on_every_run_and_with_a_run_id(script: ModuleType) -> None:
    first, second = script.signed_files(), script.signed_files()
    # A new key each time: never the same bytes twice, with or without `--fresh`.
    assert first[script.SIGNED_NAME] != second[script.SIGNED_NAME]
    assert contents(script, first[script.SIGNED_NAME]) != contents(
        script, second[script.SIGNED_NAME]
    )
    fresh = script.signed_files("run-a")
    verify(script, fresh[script.SIGNED_NAME])
    document = pypdfium2.PdfDocument(fresh[script.SIGNED_NAME])
    try:
        for page in range(3):
            assert "Test run: run-a" in document[page].get_textpage().get_text_range()
    finally:
        document.close()


def test_no_key_is_in_the_script_or_the_files(script: ModuleType, made: dict[str, bytes]) -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "BEGIN" not in source and "PRIVATE KEY" not in source
    assert "generate_private_key" in source  # made at run time, in memory
    assert "private_bytes" not in source  # and never serialised
    for body in made.values():
        assert b"PRIVATE KEY" not in body
