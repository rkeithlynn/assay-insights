"""A signature made by an older method (owner, 2026-12-03): the sandbox job, on made-up files.

An e-signature service's download can carry one signature of the method `adbe.pkcs7.sha1`.
`pyHanko` lists no such signature, so the file used to read "could not be checked" for the
two readers' different counts. Now:

- `unchanged_sha1`, only when all of this holds: it is the file's one signature; its byte
  range starts at 0 and ends at the end of the file; what the range leaves out is exactly
  the signature's own contents; the SHA-1 of the bytes it covers is the 20-byte content of
  its PKCS#7 message; the message has no signed attributes; and the signature over that
  content holds with the signer's certificate, which the message carries.
- `modified` (`sha1_digest_differs`) when the digest of the covered bytes is another.
- `older_method`, with why, for anything else: not checked, and nothing more is said.

It says nothing about who signed: no certificate is validated, and no time is read. The
job runs in this process here; the worker's image tests run the real child.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError

from assay_schemas.signing import SIGNATURE_STATE_WHYS, SIGNATURE_WHY_CODES, signature_why
from assay_workers.sandbox import jobs, runner
from assay_workers.worker import signers
from assay_workers.worker.context import SignatureResult
from tests.unit.test_sandbox import SOURCE, output
from tests.unit.test_sandbox_signature import Tools, checked, one_byte_changed
from tests.unit.test_sandbox_signature import script as script
from tests.unit.test_sandbox_signature import tools as tools

OLDER = "older_method"
UNCHANGED = ("unchanged_sha1", 1, None)


class Made:
    """One made-up package signed by the older method, with what made it: a key that is
    never kept, and the three certificates the signature embeds."""

    def __init__(self, script: ModuleType) -> None:
        self.script = script
        self.key, self.certificates = script.older_signers()
        self.body: bytes = script.signed_pdf(
            script.package("Package O", "Hal Testperson", "TEST-O"),
            seed="older-method-tests",
            key=self.key,
            certificate=self.certificates[0],
            older=self.certificates,
        )
        # Where the signature's hex string is, with its angle brackets.
        self.before = self.body.index(b"/Contents <") + len(b"/Contents ")
        self.after = self.before + 2 * script.SIGNATURE_ROOM + 2

    def sealed(self, **how: Any) -> bytes:
        sealed: bytes = self.script.seal_older(
            self.body, how.pop("key", self.key), self.certificates, **how
        )
        return sealed

    def with_contents(self, message: bytes) -> bytes:
        """The same file with other bytes as the signature's contents. The byte range does
        not cover them, so no covered byte changes."""
        room = 2 * self.script.SIGNATURE_ROOM
        written = message.hex().ljust(room, "0").encode()
        assert len(written) == room
        return self.body[: self.before + 1] + written + self.body[self.after - 1 :]


@pytest.fixture(scope="module")
def made(script: ModuleType) -> Made:
    return Made(script)


# --- The made-up file is what the method writes ---------------------------------------------------


def test_the_made_up_file_is_what_the_older_method_writes(made: Made, tmp_path: Path) -> None:
    from asn1crypto import cms  # type: ignore[import-untyped]

    path = tmp_path / "older.pdf"
    path.write_bytes(made.body)
    assert jobs._signature_count(path) == 1
    assert jobs._methods(path, 1) == ["adbe.pkcs7.sha1"]
    found = jobs._one_signature(path)
    assert found is not None
    numbers, contents = found
    # One range from the start to the signature's hex string, one from after it to the end.
    assert numbers == (0, made.before, made.after, len(made.body) - made.after)
    assert contents is not None
    signed = cms.ContentInfo.load(contents)["content"]
    [signer] = signed["signer_infos"]
    assert signed["encap_content_info"]["content_type"].native == "data"
    assert len(signed["encap_content_info"]["content"].native) == 20
    assert signer["signed_attrs"].native is None
    assert signer["digest_algorithm"]["algorithm"].native == "sha1"
    assert len(signed["certificates"]) == 3
    # `pyHanko` lists no signature of this method: that is why the two readers disagreed.
    from io import BytesIO

    from pyhanko.pdf_utils.reader import PdfFileReader

    assert PdfFileReader(BytesIO(made.body)).embedded_signatures == []


def test_the_methods_names_are_the_two_older_ones_and_no_other() -> None:
    assert jobs.SHA1_METHOD == "adbe.pkcs7.sha1"
    assert jobs.OLDER_METHODS == ("adbe.pkcs7.sha1", "adbe.x509.rsa_sha1")
    # The four `pyHanko` lists are none of them.
    for method in ("adbe.pkcs7.detached", "ETSI.CAdES.detached", "ETSI.RFC3161", "PBAD.PAdES"):
        assert method not in jobs.OLDER_METHODS


# --- The owner's seven cases ----------------------------------------------------------------------


def test_an_unchanged_file_reads_unchanged_by_the_older_method(
    made: Made, tmp_path: Path, script: ModuleType
) -> None:
    assert checked(tmp_path, made.body) == UNCHANGED
    # The script's own file 39, a new key each time.
    assert checked(tmp_path, script.older_method_files()[script.OLDER_NAME]) == UNCHANGED


def test_one_covered_byte_changed_is_modified(
    made: Made, tmp_path: Path, script: ModuleType
) -> None:
    differs = ("modified", 1, "sha1_digest_differs")
    # Before the signature, and after it: both ranges are covered.
    assert checked(tmp_path, one_byte_changed(made.body, b"Borrower")) == differs
    last = made.body.rindex(b"%%EOF")
    assert last > made.after
    assert checked(tmp_path, one_byte_changed(made.body, made.body[last - 12 : last])) == differs
    # The script's file 40 is file 39 with one covered byte changed.
    files = script.older_method_files()
    assert checked(tmp_path, files[script.OLDER_CHANGED_NAME]) == differs
    assert len(files[script.OLDER_CHANGED_NAME]) == len(files[script.OLDER_NAME])


def test_bytes_added_after_signing_could_not_be_checked_and_never_read_unchanged(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """Every signed byte is as it was and the digest still matches; what was added is not
    covered. Owner, 2026-12-03, night: such a file has content added after signing. It
    never reads "older method, not checked" with no review: it could not be checked,
    with a reason of its own, and that is a reason for review."""
    not_whole = ("unchecked", 1, "content_after_signed_range")
    assert "content_after_signed_range" in runner.SIGNATURE_UNCHECKED_WHYS
    assert checked(tmp_path, made.body + b"\n% added after signing\n") == not_whole
    assert checked(tmp_path, made.body + b"\n") == not_whole
    # A later revision that replaces a page's content.
    assert checked(tmp_path, tools.page_replaced(made.body)) == not_whole


def test_a_range_that_does_not_start_at_0_could_not_be_checked(made: Made, tmp_path: Path) -> None:
    """The signature is made over exactly the range it states, so its digest matches: the
    first bytes of the file are simply not signed."""
    size = len(made.body)
    numbers = (1, made.before - 1, made.after, size - made.after)
    assert checked(tmp_path, made.sealed(numbers=numbers)) == (
        "unchecked",
        1,
        "range_leaves_bytes_unsigned",
    )


@pytest.mark.parametrize("gap", ["before the end", "wider than the contents", "six numbers"])
def test_a_range_that_leaves_a_second_gap_could_not_be_checked(
    made: Made, tmp_path: Path, gap: str
) -> None:
    """The digest matches in each: the signature is over exactly the ranges it states.
    What it leaves out was not signed, so the answer is "could not be checked"."""
    size = len(made.body)
    numbers: tuple[int, ...] = {
        # The last bytes of the file are not signed.
        "before the end": (0, made.before, made.after, size - made.after - 7),
        # More is left out than the signature's own hex string.
        "wider than the contents": (0, made.before - 9, made.after, size - made.after),
        # Three ranges: a gap of its own in the middle of the second.
        "six numbers": (0, made.before, made.after, 40, made.after + 50, size - made.after - 50),
    }[gap]
    why = {
        "before the end": "content_after_signed_range",
        "wider than the contents": "range_leaves_bytes_unsigned",
        "six numbers": "range_leaves_bytes_unsigned",
    }[gap]
    assert checked(tmp_path, made.sealed(numbers=numbers)) == ("unchecked", 1, why)


def test_a_range_that_points_outside_the_file_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    size = len(made.body)
    for numbers in (
        (0, made.before, made.after, size),
        (0, made.after + 5, made.after, size - made.after),
    ):
        path = tmp_path / "outside.pdf"
        # Sealed over the true range, then the stated one put in its place.
        body = bytearray(made.body)
        start = body.index(b"/ByteRange ") + len(b"/ByteRange ")
        room = body.index(b" /Contents <") - start
        body[start : start + room] = (
            ("[" + " ".join(str(n) for n in numbers) + "]").ljust(room).encode()
        )
        path.write_bytes(bytes(body))
        found = jobs.signature(path)
        # Owner, 2026-12-04: a range that cannot be read is "could not be checked".
        assert (found["result"], found["why"]) == ("unchecked", "byte_range_not_read")


def test_the_right_digest_under_a_signature_made_with_another_key_is_modified(
    made: Made, tmp_path: Path, script: ModuleType
) -> None:
    """The message holds the file's true SHA-1 digest and names the signer's certificate,
    but the signature over it was made with a key that is not that certificate's. Owner,
    2026-12-04: answered as the stronger check answers a signature that does not hold."""
    other_key, _other = script.new_signer()
    forged = made.sealed(key=other_key)
    assert checked(tmp_path, forged) == ("modified", 1, "sha1_signature_does_not_hold")


def test_two_signatures_are_not_checked(made: Made, tmp_path: Path, tools: Tools) -> None:
    """A second signature, of a method that is checked, added to the older one's file. It
    holds, and the file still reads "not checked": the older method's signature no longer
    covers the whole file, and what may follow it has no rule."""
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, twice) == (OLDER, 2, "not_the_only_signature")


def test_a_second_signature_that_fails_still_says_so(
    made: Made, tmp_path: Path, tools: Tools
) -> None:
    """The answer of a signature that is checked stands, with or without an older one
    beside it: a file changed under it is `modified`."""
    twice = tools.sign(made.body, "Second")
    assert checked(tmp_path, one_byte_changed(twice, b"Borrower")) == (
        "modified",
        2,
        "covered_bytes_changed",
    )
    # And one that cannot be judged is `unchecked`, as it would be alone.
    weak = tools.sign(made.body, "Second", md_algorithm="sha1")
    assert checked(tmp_path, weak) == ("unchecked", 2, "weak_digest")


def test_a_signature_with_signed_attributes_is_not_checked(made: Made, tmp_path: Path) -> None:
    """A form of the method in which the signer signs a set of attributes and not the
    digest itself. The digest and the range tests are made first (owner, 2026-12-04); the
    signature over the attributes is not tested."""
    assert checked(tmp_path, made.sealed(attributes=True)) == (OLDER, 1, "signed_attributes")


# --- Other things a file can hold -----------------------------------------------------------------


def test_the_other_older_method_is_not_checked_and_pyhanko_is_not_loaded_for_it(
    tmp_path: Path, script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, certificates = script.older_signers()
    monkeypatch.setattr(script, "OLDER_SUBFILTER", "adbe.x509.rsa_sha1")
    body = script.signed_pdf(
        script.package("Package X", "Hal Testperson", "TEST-X"),
        seed="x509",
        key=key,
        certificate=certificates[0],
        older=certificates,
    )

    def never(*_: Any) -> tuple[str, str | None]:
        raise AssertionError("a signature of this method is not judged at all")

    monkeypatch.setattr(jobs, "_judged", never)
    monkeypatch.setattr(jobs, "_older_judged", never)
    assert checked(tmp_path, body) == (OLDER, 1, "method_not_checked")


def test_contents_that_are_not_the_methods_message_could_not_be_checked(
    made: Made, tmp_path: Path
) -> None:
    from asn1crypto import cms

    # Owner, 2026-12-04: malformed goes to review.
    not_read = ("unchecked", 1, "structure_not_read")
    assert checked(tmp_path, made.with_contents(b"not a message at all")) == not_read
    # A message whose content is not a 20-byte digest.
    path = tmp_path / "source.pdf"
    path.write_bytes(made.body)
    found = jobs._one_signature(path)
    assert found is not None and found[1] is not None
    message = cms.ContentInfo.load(found[1])
    message["content"]["encap_content_info"]["content"] = b"too short"
    assert checked(tmp_path, made.with_contents(message.dump(force=True))) == not_read
    # A message of another kind.
    other = cms.ContentInfo({"content_type": "data", "content": b"plain data"})
    assert checked(tmp_path, made.with_contents(other.dump())) == not_read


def test_a_changed_signature_value_and_a_changed_digest_are_each_modified(
    made: Made, tmp_path: Path
) -> None:
    from asn1crypto import cms

    path = tmp_path / "source.pdf"
    path.write_bytes(made.body)
    found = jobs._one_signature(path)
    assert found is not None and found[1] is not None

    message = cms.ContentInfo.load(found[1])
    [signer] = message["content"]["signer_infos"]
    value = bytearray(signer["signature"].native)
    value[5] ^= 1
    signer["signature"] = bytes(value)
    # Owner, 2026-12-04: the digest is right and the signature does not hold.
    assert checked(tmp_path, made.with_contents(message.dump(force=True))) == (
        "modified",
        1,
        "sha1_signature_does_not_hold",
    )

    # The stated digest changed and the file left as it was: the two no longer agree.
    message = cms.ContentInfo.load(found[1])
    inner = message["content"]["encap_content_info"]
    stated = bytearray(inner["content"].native)
    stated[0] ^= 1
    inner["content"] = bytes(stated)
    assert checked(tmp_path, made.with_contents(message.dump(force=True))) == (
        "modified",
        1,
        "sha1_digest_differs",
    )


def test_whatever_the_parser_raises_could_not_be_checked_and_memory_is_the_parents_to_name(
    made: Made, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pyhanko.sign.validation.generic_cms as generic_cms

    def raises(error: type[BaseException]) -> Any:
        def call(*_: Any, **__: Any) -> Any:
            raise error("TEXT FROM THE FILE")

        return call

    monkeypatch.setattr(generic_cms, "validate_sig_integrity", raises(RuntimeError))
    # Owner, 2026-12-04: a signature that could not be tried could not be checked.
    assert checked(tmp_path, made.body) == ("unchecked", 1, "signature_check_failed")
    monkeypatch.setattr(generic_cms, "validate_sig_integrity", raises(MemoryError))
    path = tmp_path / "memory.pdf"
    path.write_bytes(made.body)
    with pytest.raises(MemoryError):
        jobs.signature(path)


def test_a_file_checked_the_stronger_way_is_judged_as_before(
    tmp_path: Path, script: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file with no signature of an older method never reaches the new rule."""

    def never(*_: Any) -> tuple[str, str | None]:
        raise AssertionError("no signature here is of an older method")

    monkeypatch.setattr(jobs, "_with_older", never)
    pair = script.signed_files()
    assert checked(tmp_path, pair[script.SIGNED_NAME]) == ("not_modified", 1, None)
    assert checked(tmp_path, pair[script.CHANGED_NAME]) == ("modified", 1, "covered_bytes_changed")


def test_the_gap_must_be_exactly_the_contents_in_hexadecimal() -> None:
    contents = bytes(range(8))
    assert jobs._is_contents(b"<" + contents.hex().encode() + b">", contents)
    assert jobs._is_contents(b"<" + contents.hex().upper().encode() + b">", contents)
    for gap in (
        contents.hex().encode(),
        b"<" + contents.hex().encode(),
        b"<" + contents.hex().encode() + b"> ",
        b" <" + contents.hex().encode() + b">",
        b"<" + contents.hex().encode() + b"00>",
        b"<" + b"zz" * 8 + b">",
        b"(" + contents.hex().encode() + b")",
        b"",
    ):
        assert not jobs._is_contents(gap, contents), gap


# --- The answer, its codes and the runner's model -------------------------------------------------


def test_the_codes_are_the_thirteen_and_eleven_for_the_older_method() -> None:
    assert (jobs.SIGNATURE_OLDER_METHOD, jobs.SIGNATURE_UNCHANGED_SHA1) == (
        "older_method",
        "unchanged_sha1",
    )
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
    # Owner, 2026-12-04: a byte range or contents that cannot be read, and a signature that
    # could not be tried, could not be checked; a right digest under a signature that does
    # not hold is modified.
    assert {
        "byte_range_not_read",
        "structure_not_read",
        "signature_check_failed",
    } <= set(runner.SIGNATURE_UNCHECKED_WHYS)
    assert "sha1_signature_does_not_hold" in runner.SIGNATURE_MODIFIED_WHYS
    assert set(jobs.MODIFIED_WHYS) == set(runner.SIGNATURE_MODIFIED_WHYS)
    assert "sha1_digest_differs" in runner.SIGNATURE_MODIFIED_WHYS
    # Two more for `unchecked` (owner, 2026-12-03, night): a signature of the older
    # method whose digest matches and which does not cover the whole file.
    assert {
        "content_after_signed_range",
        "range_leaves_bytes_unsigned",
    } <= set(jobs.UNCHECKED_WHYS)
    assert len(runner.SIGNATURE_WHYS) == len(set(runner.SIGNATURE_WHYS)) == 25
    # The codes the API and the master view know are the runner's, state by state.
    assert set(runner.SIGNATURE_WHYS) == SIGNATURE_WHY_CODES
    assert dict(SIGNATURE_STATE_WHYS) == {
        "none": frozenset(),
        "not_modified": frozenset(runner.SIGNATURE_NOT_MODIFIED_WHYS),
        "modified": frozenset(runner.SIGNATURE_MODIFIED_WHYS),
        "unchecked": frozenset(runner.SIGNATURE_UNCHECKED_WHYS),
        "older_method": frozenset(runner.SIGNATURE_OLDER_METHOD_WHYS),
        "unchanged_sha1": frozenset(),
    }
    # No code is, or holds, "valid", "trusted" or "verified".
    for code in (*runner.SIGNATURE_WHYS, OLDER, UNCHANGED[0]):
        assert not any(word in code for word in ("valid", "trust", "verif")), code


@pytest.mark.parametrize(
    "document",
    [
        {"result": "unchanged_sha1", "signatures": 1, "why": None},
        {"result": "older_method", "signatures": 1, "why": "method_not_checked"},
        {"result": "older_method", "signatures": 3, "why": "not_the_only_signature"},
        {"result": "older_method", "signatures": 1, "why": "signed_attributes"},
        {"result": "modified", "signatures": 1, "why": "sha1_digest_differs"},
    ],
)
def test_the_runner_takes_an_older_methods_answer(document: dict[str, Any]) -> None:
    result = runner.signature(SOURCE, spawn=output(document))
    assert (result.result, result.signatures, result.why) == tuple(document.values())


@pytest.mark.parametrize(
    "document",
    [
        # Unchanged by the older method: exactly one signature, and no reason.
        {"result": "unchanged_sha1", "signatures": 0, "why": None},
        {"result": "unchanged_sha1", "signatures": 2, "why": None},
        {"result": "unchanged_sha1", "signatures": 1, "why": "tolerated_free_entry"},
        {"result": "unchanged_sha1", "signatures": 1, "why": "signature_not_confirmed"},
        # Not checked: at least one signature, and always a reason of its own kind.
        {"result": "older_method", "signatures": 0, "why": "method_not_checked"},
        {"result": "older_method", "signatures": 1, "why": None},
        {"result": "older_method", "signatures": 1, "why": "readers_disagree"},
        {"result": "older_method", "signatures": 1, "why": "sha1_digest_differs"},
        # A reason of the older method's goes with no other result.
        {"result": "unchecked", "signatures": 1, "why": "method_not_checked"},
        {"result": "not_modified", "signatures": 1, "why": "byte_range_not_read"},
        {"result": "older_method", "signatures": 1, "why": "content_after_signed_range"},
        {"result": "modified", "signatures": 1, "why": "signed_attributes"},
        {"result": "unchecked", "signatures": 1, "why": "sha1_digest_differs"},
        # Words are never a reason.
        {"result": "older_method", "signatures": 1, "why": "TEXT FROM THE FILE"},
    ],
)
def test_the_runner_refuses_an_answer_whose_parts_do_not_go_together(
    document: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        runner.SignatureCheck.model_validate(document)


@pytest.mark.parametrize(
    ("state", "stored", "sent"),
    [
        ("older_method", "signed_attributes", "signed_attributes"),
        ("unchecked", "readers_disagree", "readers_disagree"),
        ("modified", "sha1_digest_differs", "sha1_digest_differs"),
        ("not_modified", "tolerated_free_entry", "tolerated_free_entry"),
        # A code of another state, words, or nothing: nothing is sent.
        ("unchecked", "signed_attributes", None),
        ("older_method", "readers_disagree", None),
        ("unchanged_sha1", "signature_not_confirmed", None),
        ("none", "not_opened", None),
        ("not_checked", "not_opened", None),
        ("unchecked", "TEXT FROM THE FILE", None),
        ("unchecked", None, None),
        ("unchecked", 7, None),
        ("unchecked", ["not_opened"], None),
    ],
)
def test_a_stored_reason_is_sent_only_as_one_of_its_states_codes(
    state: str, stored: Any, sent: str | None
) -> None:
    assert signature_why(state, stored) == sent


def test_the_step_keeps_an_older_methods_reason_and_flags_neither_result() -> None:
    assert (signers.OLDER_METHOD, signers.UNCHANGED_SHA1) == ("older_method", "unchanged_sha1")
    assert {OLDER, UNCHANGED[0]} <= set(signers.RESULTS)
    # `intact` says a signature was checked the stronger way: empty for both.
    assert signers.INTACT[OLDER] is None and signers.INTACT[UNCHANGED[0]] is None
    assert signers.INTACT["not_modified"] is True and signers.INTACT["modified"] is False

    def kept(result: str, why: str | None) -> str | None:
        return signers.signature_why(SignatureResult(result=result, signatures=1, why=why))

    for why in runner.SIGNATURE_OLDER_METHOD_WHYS:
        assert kept(OLDER, why) == why
    assert kept(OLDER, "readers_disagree") is None
    assert kept(OLDER, "TEXT FROM THE FILE") is None
    assert kept(UNCHANGED[0], "signed_attributes") is None
    assert kept("modified", "sha1_digest_differs") == "sha1_digest_differs"
    assert kept("unchecked", "sha1_digest_differs") is None


# --- No time, nothing about who signed, and the child alone ---------------------------------------


def test_the_older_methods_rule_reads_no_time_and_validates_no_certificate() -> None:
    source = "".join(
        inspect.getsource(function)
        for function in (
            jobs._older_judged,
            jobs._with_older,
            jobs._methods,
            jobs._method,
            jobs._one_signature,
            jobs._is_contents,
        )
    )
    # Docstrings say what is not done; only the code is searched.
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and ast.get_docstring(node):
            node.body = node.body[1:] or [ast.Pass()]
    code = ast.unparse(tree)
    for forbidden in (
        "GetTime",
        "signing_time",
        "gen_time",
        "self_reported",
        "not_valid",
        "validity",
        "datetime",
        "subject",
        "issuer",
        "ValidationContext",
        "validate_pdf_signature",
        "trust",
        "async",
        "await",
        "aiohttp",
        "fetch",
    ):
        assert forbidden not in code, forbidden
    for used in ("GetSubFilter", "GetByteRange", "GetContents", "validate_sig_integrity", "sha1"):
        assert used in code, used
    # The whole module never asks PDFium for a signature's time.
    assert "FPDFSignatureObj_GetTime" not in inspect.getsource(jobs)


def test_the_libraries_are_imported_inside_the_childs_three_functions_only() -> None:
    child_only = tuple(runner.CHILD_ONLY_MODULES)

    def inside(function: Any) -> list[str]:
        tree = ast.parse(inspect.getsource(function))
        names = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        names += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        return sorted(name for name in names if name.split(".")[0] in child_only)

    # Owner, 2026-12-04: one signature is read in a function of its own, which the rule
    # for several signatures uses too.
    assert inside(jobs._sha1_signature) == ["asn1crypto", "pyhanko.sign.general"]
    assert inside(jobs._older_judged) == [
        "pyhanko.sign.general",
        "pyhanko.sign.validation.generic_cms",
    ]
    for function in (
        jobs.signature,
        jobs._with_older,
        jobs._sha1_of,
        jobs._left_out,
        jobs._a_range_reaches_the_end,
        jobs._methods,
        jobs._method,
        jobs._one_signature,
        jobs._is_contents,
        jobs._signature_count,
    ):
        assert inside(function) == [], function.__name__
    # In the whole module, five functions import any of the child's libraries: the two
    # that judge a signed file, the one that reads a signature of the older method, the
    # one that names the kind of a parser's refusal, and (owner, 2026-12-27) the one that
    # reads a picture's barcode.
    module = ast.parse(Path(inspect.getsourcefile(jobs) or "").read_text(encoding="utf-8"))
    importing: set[str] = set()
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef):
            names = [n.module or "" for n in ast.walk(node) if isinstance(n, ast.ImportFrom)]
            names += [a.name for n in ast.walk(node) if isinstance(n, ast.Import) for a in n.names]
            if any(name.split(".")[0] in child_only for name in names):
                importing.add(node.name)
    assert importing == {"_judged", "_older_judged", "_sha1_signature", "_refusal", "_barcode"}
    # Both are among the libraries the task's main process must never load.
    assert {"asn1crypto", "pyhanko"} <= set(child_only)
    # Nothing new is installed for it: the three are in the image since the first check.
    assert not {"asn1crypto", "pyhanko", "cryptography"} - set(child_only)
