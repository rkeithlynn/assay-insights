"""A signature that names an algorithm its certificate's key cannot make (owner, 2026-12-12).

`pyhanko-certvalidator` 0.33.1 answers such a signature as one that does not hold: it raises
`KeyTypeMismatch`, which is an `InvalidSignature`. 0.33.0 stopped at an assertion, and the
job answered "could not be checked" (`error` for a method that is checked,
`signature_check_failed` for the older one). 0.33.1 is the fix of an advisory on `pyHanko`'s
own list, and this change cannot be taken apart from it. The owner accepted the new answer:
it is the stricter one, and both are a reason for review.

No code's meaning changes with it. `signature_does_not_hold` and
`sha1_signature_does_not_hold` say that the signature does not hold with the certificate it
carries, which is true of a signature whose algorithm that certificate's key cannot make.

Made-up signers, and keys that are never kept. The job runs in this process, as in the other
signature tests; each file is a made-up signed PDF whose signature names another algorithm,
with every byte the signature covers left as it was.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs
from tests.unit.test_sandbox_signature import Tools, checked
from tests.unit.test_sandbox_signature import plain as plain
from tests.unit.test_sandbox_signature import script as script
from tests.unit.test_sandbox_signature import tools as tools
from tests.unit.test_signature_older_method import UNCHANGED, Made


def with_message(body: bytes, numbers: tuple[int, ...], message: bytes) -> bytes:
    """The same file with other bytes as its signature's contents: the hexadecimal string
    between the two ranges the signature covers. No covered byte changes."""
    start, end = numbers[1], numbers[2]
    assert body[start : start + 1] == b"<" and body[end - 1 : end] == b">"
    room = end - start - 2
    written = message.hex().ljust(room, "0").encode()
    assert len(written) == room
    return body[: start + 1] + written + body[end - 1 :]


def message_of(tmp_path: Path, body: bytes) -> tuple[tuple[int, ...], Any, Any]:
    """A signed file's byte range, its signature's message and that message's one signer."""
    from asn1crypto import cms  # type: ignore[import-untyped]

    path = tmp_path / "source.pdf"
    path.write_bytes(body)
    found = jobs._one_signature(path)
    assert found is not None and found[0] is not None and found[1] is not None
    message = cms.ContentInfo.load(found[1])
    [signer] = message["content"]["signer_infos"]
    return found[0], message, signer


def test_a_signature_that_names_an_algorithm_its_key_cannot_make_does_not_hold(
    tmp_path: Path,
    script: ModuleType,
    tools: Tools,
    plain: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cryptography.exceptions import InvalidSignature
    from pyhanko_certvalidator import sig_validate
    from pyhanko_certvalidator.errors import KeyTypeMismatch

    # The error the job's own call of the library takes for "does not hold".
    assert issubclass(KeyTypeMismatch, InvalidSignature)
    # What the library's own test of a signature raised, each time the job asked it.
    raised: list[type[BaseException]] = []
    validator = sig_validate.DefaultSignatureValidator
    original = validator.validate_signature

    def watched(self: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return original(self, *args, **kwargs)
        except BaseException as error:
            raised.append(type(error))
            raise

    monkeypatch.setattr(validator, "validate_signature", watched)

    # --- A method that is checked: one signature made with pyHanko's own tools, an RSA key.
    signed = tools.sign(plain, "Signature1")
    assert checked(tmp_path, signed) == ("not_modified", 1, None)
    numbers, message, signer = message_of(tmp_path, signed)
    assert signer["signature_algorithm"].signature_algo == "rsassa_pkcs1v15"
    # The same message written back reads as before: the rewriting itself is not the cause.
    same = with_message(signed, numbers, message.dump())
    assert len(same) == len(signed)
    assert checked(tmp_path, same) == ("not_modified", 1, None)
    assert raised == []

    # The signer now names ECDSA, wherever the message states its algorithm: in the signer's
    # own entry, and in the attribute that repeats it (left as it was, the two would differ
    # and the message would be refused for that, before any key is looked at).
    elliptic = {"algorithm": "sha256_ecdsa"}
    signer["signature_algorithm"] = elliptic
    repeated = 0
    for attribute in signer["signed_attrs"]:
        if attribute["type"].native == "cms_algorithm_protection":
            attribute["values"][0]["signature_algorithm"] = elliptic
            repeated += 1
    assert repeated == 1
    named = with_message(signed, numbers, message.dump(force=True))
    assert len(named) == len(signed)
    # Owner, 2026-12-12: the stricter answer. With 0.33.0 this was ("unchecked", 1, "error").
    assert checked(tmp_path, named) == ("modified", 1, "signature_does_not_hold")
    assert raised == [KeyTypeMismatch]

    # --- The older method: the same, on a signature with no signed attributes.
    raised.clear()
    made = Made(script)
    _numbers, message, signer = message_of(tmp_path, made.body)
    assert signer["signature_algorithm"].signature_algo == "rsassa_pkcs1v15"
    assert checked(tmp_path, made.with_contents(message.dump())) == UNCHANGED
    assert raised == []

    signer["signature_algorithm"] = {"algorithm": "sha1_ecdsa"}
    named = made.with_contents(message.dump(force=True))
    # With 0.33.0 this was ("unchecked", 1, "signature_check_failed").
    assert checked(tmp_path, named) == ("modified", 1, "sha1_signature_does_not_hold")
    assert raised == [KeyTypeMismatch]
