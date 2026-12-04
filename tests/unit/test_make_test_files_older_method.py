"""Files 39 and 40 (owner, 2026-12-03): the made-up package with one signature made by the
older method `adbe.pkcs7.sha1`, and the same bytes with one covered byte changed.

What an e-signature service's download can carry: a PKCS#7 message whose content is the
SHA-1 digest of the file's signed bytes, with no signed attributes, signed with RSA and
SHA-1, embedding three certificates; a byte range from the start of the file to its end
that leaves out exactly the signature's own hex string.

Read here from the files themselves, and checked with `cryptography` alone: not with the
library the worker's check uses. Made-up content, a made-up signer, keys that are never kept.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from assay_workers.sandbox import jobs
from tests.unit.test_invisible_form_field import pages, to_textract
from tests.unit.test_make_test_files import page_texts

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"
RUN = "20261203-000000-abcdef"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_older_method_files"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def made(script: ModuleType) -> dict[str, bytes]:
    files: dict[str, bytes] = script.older_method_files(RUN)
    return files


def message(script: ModuleType, body: bytes) -> bytes:
    """The signature's contents: the DER message at the start of its hex string, without
    the zeros that fill the room."""
    _first, before, after, _rest = script.byte_range(body)
    blob = body[before + 1 : after - 1]
    return bytes.fromhex(blob[: 2 * (4 + int(blob[4:8], 16))].decode())


def test_the_two_files_and_their_names(script: ModuleType, made: dict[str, bytes]) -> None:
    assert (script.OLDER_NAME, script.OLDER_CHANGED_NAME) == (
        "39-signed-older-method.pdf",
        "40-signed-older-method-changed.pdf",
    )
    assert list(made) == [script.OLDER_NAME, script.OLDER_CHANGED_NAME]
    # A new key on every call, like 12 and 13: never the same bytes twice.
    again = script.older_method_files(RUN)
    assert again[script.OLDER_NAME] != made[script.OLDER_NAME]
    assert len(again[script.OLDER_NAME]) == len(made[script.OLDER_NAME])
    # Nothing of a key is in either file.
    for body in made.values():
        assert b"PRIVATE KEY" not in body and b"BEGIN CERTIFICATE" not in body


def test_its_pages_are_the_packages_and_no_page_goes_to_textract(
    script: ModuleType, made: dict[str, bytes], tmp_path: Path
) -> None:
    body = made[script.OLDER_NAME]
    plain = script.pdf(script.package("Package 039", "Hal Testperson", "TEST-039", RUN))
    assert page_texts(body) == page_texts(plain)
    path = tmp_path / "document.pdf"
    path.write_bytes(body)
    assert jobs.inspect(path) == {"problem": None, "pages": 3}
    # The signature's field has no area, so its page is read from the text layer.
    assert [to_textract(record) for record in pages(body)] == [False, False, False]


def test_its_one_signature_names_the_older_method_and_covers_all_but_itself(
    script: ModuleType, made: dict[str, bytes], tmp_path: Path
) -> None:
    body = made[script.OLDER_NAME]
    assert body.count(b"/SubFilter /adbe.pkcs7.sha1 ") == 1 and b"adbe.pkcs7.detached" not in body
    assert body.count(b"/Type /Sig ") == 1
    first, before, after, rest = script.byte_range(body)
    assert first == 0 and after + rest == len(body)
    # What is left out is the hex string in its angle brackets, and nothing else.
    assert body[before : before + 1] == b"<" and body[after - 1 : after] == b">"
    assert after - before == 2 * script.SIGNATURE_ROOM + 2
    assert set(body[before + 1 : after - 1]) <= set(b"0123456789abcdef")
    path = tmp_path / "document.pdf"
    path.write_bytes(body)
    assert jobs._signature_count(path) == 1
    assert jobs._methods(path, 1) == [script.OLDER_SUBFILTER] == ["adbe.pkcs7.sha1"]


def test_the_message_holds_the_files_sha1_digest_and_a_signature_that_holds(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    """Checked with `cryptography` and `hashlib` alone."""
    from asn1crypto import cms  # type: ignore[import-untyped]

    body = made[script.OLDER_NAME]
    content = cms.ContentInfo.load(message(script, body))
    assert content["content_type"].native == "signed_data"
    signed = content["content"]
    inner = signed["encap_content_info"]
    assert inner["content_type"].native == "data"
    stated = inner["content"].native
    # The method's own digest of the file: SHA-1, 20 bytes.
    digest = hashlib.sha1(script.signed_bytes(body)).digest()  # noqa: S324
    assert stated == digest and len(stated) == 20
    [signer] = signed["signer_infos"]
    assert signer["signed_attrs"].native is None
    assert signer["digest_algorithm"]["algorithm"].native == "sha1"
    assert signer["signature_algorithm"]["algorithm"].native == "rsassa_pkcs1v15"
    # Three certificates, in the order a DER set gives them: the signer's is the one the
    # signer's identifier names, by its serial number.
    certificates = [
        x509.load_der_x509_certificate(choice.chosen.dump()) for choice in signed["certificates"]
    ]
    assert len(certificates) == 3
    named = signer["sid"].chosen["serial_number"].native
    [own] = [c for c in certificates if c.serial_number == named]
    key = own.public_key()
    assert isinstance(key, rsa.RSAPublicKey)
    # The signature is over the content itself, with RSA and SHA-1.
    key.verify(signer["signature"].native, stated, padding.PKCS1v15(), hashes.SHA1())  # noqa: S303
    # And with neither of the other two certificates' keys.
    others = [c for c in certificates if c.serial_number != named]
    assert len(others) == 2
    for other in others:
        other_key = other.public_key()
        assert isinstance(other_key, rsa.RSAPublicKey)
        with pytest.raises(InvalidSignature):
            other_key.verify(
                signer["signature"].native,
                stated,
                padding.PKCS1v15(),
                hashes.SHA1(),  # noqa: S303
            )
    # A signed-data structure has no place for a private key.
    assert set(signed.native) <= {
        "version",
        "digest_algorithms",
        "encap_content_info",
        "certificates",
        "crls",
        "signer_infos",
    }


def test_the_changed_file_is_the_same_bytes_with_one_covered_byte_changed(
    script: ModuleType, made: dict[str, bytes]
) -> None:
    signed, changed = made[script.OLDER_NAME], made[script.OLDER_CHANGED_NAME]
    assert changed == script.changed_after_signing(signed) and len(changed) == len(signed)
    differing = [i for i, (a, b) in enumerate(zip(signed, changed, strict=True)) if a != b]
    assert differing == [signed.index(script.CHANGED_AT) + len(script.CHANGED_AT) - 1]
    _first, before, _after, _rest = script.byte_range(signed)
    assert differing[0] < before
    # The same signature, which now states another digest than the file's.
    assert message(script, changed) == message(script, signed)
    assert (
        hashlib.sha1(script.signed_bytes(changed)).digest()  # noqa: S324
        != hashlib.sha1(script.signed_bytes(signed)).digest()  # noqa: S324
    )
    # What a reader sees: another amount on the first page.
    assert page_texts(changed)[0] != page_texts(signed)[0]
    assert page_texts(changed)[1:] == page_texts(signed)[1:]


def test_what_the_check_says_of_each(
    script: ModuleType, made: dict[str, bytes], tmp_path: Path
) -> None:
    for name, expected in (
        (script.OLDER_NAME, {"result": "unchanged_sha1", "signatures": 1, "why": None}),
        (
            script.OLDER_CHANGED_NAME,
            {"result": "modified", "signatures": 1, "why": "sha1_digest_differs"},
        ),
    ):
        path = tmp_path / name
        path.write_bytes(made[name])
        assert jobs.signature(path) == expected, name


def test_the_signed_attributes_form_is_made_only_when_asked_for(script: ModuleType) -> None:
    from asn1crypto import cms

    key, certificates = script.older_signers()
    covered = b"made-up bytes"
    plain = cms.ContentInfo.load(script.older_method_signature(key, certificates, covered))
    [signer] = plain["content"]["signer_infos"]
    assert signer["signed_attrs"].native is None
    other = cms.ContentInfo.load(
        script.older_method_signature(key, certificates, covered, attributes=True)
    )
    [signer] = other["content"]["signer_infos"]
    assert {attribute["type"] for attribute in signer["signed_attrs"].native} == {
        "content_type",
        "message_digest",
    }
