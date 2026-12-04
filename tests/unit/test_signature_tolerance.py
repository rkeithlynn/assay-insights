"""The signature check's one tolerance (owner, 2026-12-03).

An e-signing service's own writer gives the free entry for object 0, in a cross-reference
stream, the generation 4294967295. `pyHanko`'s strict reader refuses the whole file for it,
so such a document read "could not be checked" (`pdf_refused`): the owner's six-page real
document does. The check stays strict and leaves that one entry out before the library's
check sees it: object 0, a free entry, exactly that generation, and nothing else. A
`not_modified` answer for such a file carries the thirteenth reason code,
`tolerated_free_entry`.

Made-up files only: a small PDF written here with the fault, signed with `pyHanko`'s own
tools and a key that is never kept.
"""

from __future__ import annotations

import binascii
import struct
from io import BytesIO
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest

from assay_workers.sandbox import jobs, runner
from assay_workers.worker import signers
from assay_workers.worker.context import SignatureResult
from tests.unit.test_sandbox_signature import Tools, checked, script, tools  # noqa: F401

TOLERATED: Literal["tolerated_free_entry"] = "tolerated_free_entry"
THE_FAULT = 0xFFFFFFFF
CONTENT = b"BT /F1 12 Tf 72 700 Td (Made-up page for a test) Tj ET"


def faulty(
    generation: int = THE_FAULT,
    *,
    on_object: int = 0,
    kind: int = 0,
    size: int = 6,
) -> bytes:
    """Five objects and a cross-reference stream (/W [1 4 4], not compressed) whose entry for
    `on_object` has this generation. As the fault is: object 0, a free entry (kind 0),
    4294967295. `size` is the stream's /Size (6 is right)."""
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}

    def add(number: int, body: bytes) -> None:
        offsets[number] = len(out)
        out.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")

    add(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    add(2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    add(
        3,
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources "
        b"<< /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>",
    )
    add(4, b"<< /Length %d >>\nstream\n" % len(CONTENT) + CONTENT + b"\nendstream")
    offsets[5] = len(out)
    rows = b""
    for number in range(6):
        row = (0, 0, 65535) if number == 0 else (1, offsets[number], 0)
        if number == on_object:
            row = (kind if number == 0 else row[0], row[1], generation)
        rows += struct.pack(">BII", *row)
    out.extend(
        b"5 0 obj\n<< /Type /XRef /Size %d /W [1 4 4] /Root 1 0 R "
        b"/ID [<00112233445566778899aabbccddeeff> <00112233445566778899aabbccddeeff>] "
        b"/Length %d >>\nstream\n" % (size, len(rows)) + rows + b"\nendstream\nendobj\n"
    )
    out.extend(b"startxref\n%d\n%%%%EOF\n" % offsets[5])
    return bytes(out)


def with_validation_data(tools: Tools, signed: bytes) -> bytes:  # noqa: F811
    """A later revision that adds a document security store (validation data) and nothing
    else: what a signing service adds after the signature."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation.dss import DocumentSecurityStore

    reader = PdfFileReader(BytesIO(signed), strict=False)
    [embedded] = reader.embedded_signatures
    out = BytesIO(signed)
    out.seek(0, 2)
    DocumentSecurityStore.add_dss(
        output_stream=out,
        sig_contents=binascii.hexlify(embedded.pkcs7_content),
        certs=[tools.signer.signing_cert],
        strict=False,
    )
    return out.getvalue()


def one_byte_changed(signed: bytes) -> bytes:
    at = signed.index(b"Made-up page")
    return signed[:at] + b"m" + signed[at + 1 :]


@pytest.fixture(scope="module")
def signed(tools: Tools) -> bytes:  # noqa: F811
    """The made-up file with the fault and a valid signature."""
    return tools.sign(faulty(), "Signature1")


def strict_refusal(body: bytes) -> str:
    """What `pyHanko`'s strict reader says of a file, with no tolerance."""
    from pyhanko.pdf_utils.misc import PdfStrictReadError
    from pyhanko.pdf_utils.reader import PdfFileReader

    try:
        PdfFileReader(BytesIO(body), strict=True)
    except PdfStrictReadError as error:
        return str(error)
    return "read"


# --- The owner's four --------------------------------------------------------------------------


def test_the_fault_with_a_valid_signature_is_not_modified_and_says_how_it_was_read(
    tmp_path: Path, signed: bytes
) -> None:
    assert checked(tmp_path, signed) == ("not_modified", 1, TOLERATED)


def test_the_same_with_one_covered_byte_changed_is_modified(tmp_path: Path, signed: bytes) -> None:
    assert checked(tmp_path, one_byte_changed(signed)) == ("modified", 1, "covered_bytes_changed")


def test_the_same_with_content_added_after_signing_is_modified(
    tmp_path: Path,
    signed: bytes,
    tools: Tools,  # noqa: F811
) -> None:
    assert checked(tmp_path, tools.page_replaced(signed)) == ("modified", 1, "later_changes")


def test_only_validation_data_added_later_is_not_modified_with_and_without_the_fault(
    tmp_path: Path,
    signed: bytes,
    tools: Tools,  # noqa: F811
    script: ModuleType,  # noqa: F811
) -> None:
    """The owner's six-page real document, in kind: a signature, then a later revision that
    adds validation data only."""
    later = with_validation_data(tools, signed)
    assert b"/DSS" in later and len(later) > len(signed)
    assert checked(tmp_path, later) == ("not_modified", 1, TOLERATED)
    # Content added after the validation data is still a change.
    assert checked(tmp_path, tools.page_replaced(later)) == ("modified", 1, "later_changes")
    # A file without the fault: the same answer, and no code.
    clean = tools.sign(script.files(None)["01-normal.pdf"], "Signature1")
    assert checked(tmp_path, with_validation_data(tools, clean)) == ("not_modified", 1, None)


def test_a_document_timestamp_added_later_is_not_modified(
    tmp_path: Path,
    signed: bytes,
    tools: Tools,  # noqa: F811
) -> None:
    assert checked(tmp_path, tools.timestamp(signed)) == ("not_modified", 2, TOLERATED)


# --- Nothing else is tolerated ------------------------------------------------------------------


@pytest.mark.parametrize("generation", [65536, 0xFFFFFFFE, 0x7FFFFFFF])
def test_any_other_illegal_generation_is_refused(
    tmp_path: Path,
    tools: Tools,  # noqa: F811
    generation: int,
) -> None:
    body = tools.sign(faulty(generation), "Signature1")
    assert checked(tmp_path, body) == ("unchecked", 1, "pdf_refused")


def test_the_same_generation_on_any_other_object_is_refused(
    tmp_path: Path,
    tools: Tools,  # noqa: F811
) -> None:
    body = tools.sign(faulty(THE_FAULT, on_object=4), "Signature1")
    assert "Illegal generation 4294967295 for object ID 4" in strict_refusal(body)
    assert checked(tmp_path, body) == ("unchecked", 1, "pdf_refused")


def test_the_fault_together_with_a_second_fault_is_refused(tmp_path: Path, signed: bytes) -> None:
    """The reader is still strict: a wrong /Size beside the tolerated entry refuses the file."""
    second = signed.replace(b"/Size 6 /W", b"/Size 5 /W", 1)
    assert second != signed
    assert checked(tmp_path, second) == ("unchecked", 1, "pdf_refused")


def test_a_file_without_the_fault_reads_as_before_and_carries_no_code(
    tmp_path: Path,
    tools: Tools,  # noqa: F811
    script: ModuleType,  # noqa: F811
) -> None:
    clean = tools.sign(script.files(None)["01-normal.pdf"], "Signature1")
    assert checked(tmp_path, clean) == ("not_modified", 1, None)
    # A legal free entry for object 0 in a cross-reference stream is no fault and no tolerance.
    legal = tools.sign(faulty(65535), "Signature1")
    assert checked(tmp_path, legal) == ("not_modified", 1, None)


def test_a_modified_or_unchecked_answer_never_carries_the_tolerances_code(
    tmp_path: Path,
    signed: bytes,
    tools: Tools,  # noqa: F811
) -> None:
    for body in (one_byte_changed(signed), tools.page_replaced(signed)):
        assert checked(tmp_path, body)[2] != TOLERATED
    weak = tools.sign(faulty(), "Signature1", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("unchecked", 1, "weak_digest")


# --- The library, and the hook ------------------------------------------------------------------


def test_the_library_still_refuses_the_file_without_the_tolerance(signed: bytes) -> None:
    """If this fails, `pyHanko` changed how it treats the entry: read its change, and decide
    whether the tolerance is still needed and still exact, before touching this test."""
    assert strict_refusal(faulty()) == "Illegal generation 4294967295 for object ID 0."
    assert strict_refusal(signed) == "Illegal generation 4294967295 for object ID 0."


def test_the_librarys_own_method_is_back_when_the_job_ends(tmp_path: Path, signed: bytes) -> None:
    from pyhanko.pdf_utils import xref

    before = xref.XRefSectionData.process_entries
    for body in (signed, one_byte_changed(signed), signed.replace(b"/Size 6 /W", b"/Size 5 /W")):
        checked(tmp_path, body)
        assert xref.XRefSectionData.process_entries is before
    # Also when the reading raised inside the tolerance.
    with pytest.raises(RuntimeError), jobs._Tolerating(xref):
        assert xref.XRefSectionData.process_entries is not before
        raise RuntimeError("made up")
    assert xref.XRefSectionData.process_entries is before
    assert strict_refusal(signed) != "read"


def test_the_tolerance_names_one_entry_and_the_library_is_bound_below_0_39() -> None:
    assert (jobs.TOLERATED_OBJECT, jobs.TOLERATED_GENERATION) == (0, 4294967295)
    # It hooks one method of the library's own: the bound holds the version it was read in.
    manifest = (Path(__file__).resolve().parents[2] / "workers" / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert '"pyhanko>=0.38.2,<0.39"' in manifest
    from pyhanko.pdf_utils import xref

    assert callable(xref.XRefSectionData.process_entries)
    assert {"idnum", "generation", "xref_type"} <= set(xref.XRefEntry.__dataclass_fields__)


# --- The thirteenth code -------------------------------------------------------------------------


def test_the_thirteenth_code_goes_with_not_modified_and_with_nothing_else() -> None:
    assert jobs.NOT_MODIFIED_WHYS == (TOLERATED,) == runner.SIGNATURE_NOT_MODIFIED_WHYS
    # Twenty-two since a signature made by an older method (owner, 2026-12-03); one more
    # for a right digest under a signature that does not hold (owner, 2026-12-04).
    assert len(runner.SIGNATURE_WHYS) == 24
    every = (
        runner.SIGNATURE_MODIFIED_WHYS
        + runner.SIGNATURE_UNCHECKED_WHYS
        + (TOLERATED,)
        + runner.SIGNATURE_OLDER_METHOD_WHYS
    )
    assert frozenset(every) == runner.SIGNATURE_WHYS
    good = runner.SignatureCheck(result="not_modified", signatures=1, why=TOLERATED)
    assert good.why == TOLERATED
    assert runner.SignatureCheck(result="not_modified", signatures=1, why=None).why is None
    for result, count in (("none", 0), ("modified", 1), ("unchecked", 1)):
        with pytest.raises(ValueError):
            runner.SignatureCheck(result=result, signatures=count, why=TOLERATED)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        runner.SignatureCheck(result="not_modified", signatures=1, why="later_changes")


@pytest.mark.parametrize(
    ("result", "why", "kept"),
    [
        ("not_modified", TOLERATED, TOLERATED),
        ("not_modified", None, None),
        ("not_modified", "later_changes", None),
        ("modified", TOLERATED, None),
        ("unchecked", TOLERATED, None),
        ("none", TOLERATED, None),
    ],
)
def test_the_step_keeps_the_code_only_on_a_not_modified_answer(
    result: str, why: Any, kept: str | None
) -> None:
    signatures = 0 if result == "none" else 1
    assert signers.signature_why(SignatureResult(result, signatures, why)) == kept
