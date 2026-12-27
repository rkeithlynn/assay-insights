"""What of `pyhanko-certvalidator` the signature check runs, and what it does not (owner,
2026-12-25).

Two advisories of 2026-12-24 on `pyHanko`'s own list cover the locked version of that
package. Both are about validating a certificate: its revocation lists
(GHSA-q24f-247g-vqxr) and its name constraints (GHSA-8pg6-j454-w5cw). The signature check
validates no certificate: it says whether a PDF changed after it was signed, never who signed
it. The owner's condition for a dated exception: a test that runs the check on the made-up
signed files and fails if the code the advisories concern is called.

**The check does run code of the package**, and the owner was told before anything was
excepted: nine functions in three modules, which are the signature's raw mathematics
(`sig_validate.py`), the names of hash algorithms and a list helper (`util.py`) and a key
wrapper (`asn1_types.py`). The fixed release changes none of those three modules. This test
pins the nine: **any other function of the package that runs during the check fails it**,
the advisories' eight by name.

The job runs in this process (the confined child needs Linux), as in the other signature
tests. Every signed file is made here: made-up signers, keys that are never kept.
"""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import importlib
import inspect
import re
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any

import pytest

from assay_workers.sandbox import jobs
from tests.unit.test_sandbox_signature import Tools, script, tools  # noqa: F401
from tests.unit.test_signature_tolerance import faulty, with_validation_data

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "pyhanko-certvalidator"
MODULE = "pyhanko_certvalidator"

# The functions each advisory concerns: every function the fixed release (0.33.2) changes
# for it, read from the four commits of the fix on 2026-12-25.
ADVISORIES: dict[str, tuple[tuple[str, str], ...]] = {
    "GHSA-q24f-247g-vqxr": (
        ("context.py", "ValidationContext.record_validation"),
        ("context.py", "ValidationContext.check_validation"),
        ("context.py", "ValidationContext.clear_validation"),
        ("revinfo/manager.py", "RevinfoManager.record_crl_issuer"),
        ("revinfo/manager.py", "RevinfoManager.check_crl_issuer"),
        ("revinfo/validate_crl.py", "_find_crl_issuer"),
        ("revinfo/validate_crl.py", "_get_crl_scope_assuming_authority"),
    ),
    "GHSA-8pg6-j454-w5cw": (("name_trees.py", "dns_tree_contains"),),
}
# Everything of the package the check runs, as traced over every signature test on
# 2026-12-25 and shown to the owner: nothing else may.
RUNS: dict[str, frozenset[str]] = {
    "sig_validate.py": frozenset({"DefaultSignatureValidator.validate_signature", "_validate_raw"}),
    "util.py": frozenset(
        {
            "get_pyca_cryptography_hash",
            "get_pyca_cryptography_hash_for_signing",
            "ConsList.__iter__",
            "ConsList.cons",
            "ConsList.empty",
            "ConsList.sing",
        }
    ),
    "asn1_types.py": frozenset({"_pqc_setup.<locals>._public_key_spec_wrapped"}),
}
EXPIRES = dt.date(2027, 1, 11)


def home() -> str:
    found = importlib.import_module(MODULE).__file__
    assert found is not None
    return str(Path(found).resolve().parent)


def ran_during(work: Callable[[], object]) -> set[tuple[str, str]]:
    """Every function of the package that began to run while `work` ran, as (its file inside
    the package, its qualified name). A module's or a class's own body is no function."""
    inside = home()
    seen: set[tuple[str, str]] = set()

    def watch(frame: FrameType, event: str, arg: Any) -> None:
        code = frame.f_code
        if (
            event == "call"
            and code.co_filename.startswith(inside)
            and code.co_flags & inspect.CO_OPTIMIZED
        ):
            file = code.co_filename[len(inside) + 1 :].replace("\\", "/")
            seen.add((file, code.co_qualname))

    before = sys.getprofile()
    sys.setprofile(watch)
    try:
        work()
    finally:
        sys.setprofile(before)
    return seen


def not_allowed(ran: set[tuple[str, str]]) -> list[str]:
    """What ran that the check may not run: anything of the package but the nine."""
    return sorted(
        f"{file}::{name}" for file, name in ran if name not in RUNS.get(file, frozenset())
    )


@pytest.fixture(scope="module")
def signed_files(script: ModuleType, tools: Tools) -> dict[str, bytes]:  # noqa: F811
    """Every kind of made-up signed file the signature tests have: the test-file command's
    own six, and those made with `pyHanko`'s signing tools.

    Those tools run an event loop of their own and leave the process with none. The
    infrastructure tests that run after this file were given one when the suite started
    (`tests/unit/conftest.py`), and their stacks' futures belong to it: it is put back once
    the files are made. The signature check itself runs no loop."""
    try:
        given: asyncio.AbstractEventLoop | None = asyncio.get_event_loop()
    except RuntimeError:
        given = None
    try:
        return _signed_files(script, tools)
    finally:
        if given is not None:
            asyncio.set_event_loop(given)


def _signed_files(script: ModuleType, tools: Tools) -> dict[str, bytes]:  # noqa: F811
    plain: bytes = script.pdf(script.package("Package R", "Jane Testperson", "TEST-R"))
    made: dict[str, bytes] = {}
    made.update(script.signed_files())
    made.update(script.restricted_files())
    made.update(script.older_method_files())
    once = tools.sign(plain, "Signature1")
    made["signed with pyHanko's tools"] = once
    made["a second signature added later"] = tools.sign(once, "Signature2")
    made["a certifying signature"] = tools.certify(plain, "Signature1", "NO_CHANGES")
    made["a document timestamp added later"] = tools.timestamp(once)
    # A document security store is where a signed PDF carries certificates and revocation
    # lists: what the first advisory's forged list would arrive in.
    made["validation data added later"] = with_validation_data(tools, once)
    made["page content replaced later"] = Tools.page_replaced(once)
    tolerated = tools.sign(faulty(), "Signature1")
    made["the tolerated fault"] = tolerated
    made["the tolerated fault, validation data added later"] = with_validation_data(
        tools, tolerated
    )
    return made


def test_the_names_are_functions_of_the_installed_package() -> None:
    """Each function an advisory concerns is there under that name in the locked version, in
    a file of the package: a name that matched nothing would prove nothing."""
    inside = home()
    for advisory, functions in ADVISORIES.items():
        for file, name in functions:
            module = importlib.import_module(
                f"{MODULE}.{file.removesuffix('.py').replace('/', '.')}"
            )
            found: Any = module
            for part in name.split("."):
                found = getattr(found, part)
            code = found.__code__
            assert code.co_qualname == name, (advisory, file, name)
            assert code.co_filename.startswith(inside), (advisory, file, name)
            assert code.co_filename.replace("\\", "/").endswith(file), (advisory, file, name)
            # And none of them is among what the check runs.
            assert name not in RUNS.get(file, frozenset()), (advisory, file, name)
    assert sum(len(names) for names in RUNS.values()) == 9
    assert sum(len(functions) for functions in ADVISORIES.values()) == 8


def test_the_signature_check_runs_nine_functions_of_the_package_and_none_an_advisory_concerns(
    tmp_path: Path, signed_files: dict[str, bytes]
) -> None:
    assert len(signed_files) == 14
    concerned = {function for functions in ADVISORIES.values() for function in functions}
    results: dict[str, str] = {}
    ran: set[tuple[str, str]] = set()
    for name, body in signed_files.items():
        path = tmp_path / "document.pdf"
        path.write_bytes(body)
        # Once before the watch, so that what a first import runs is not counted as the
        # check's own work; then the same check again, watched.
        first = jobs.signature(path)
        answer: dict[str, Any] = {}
        during = ran_during(lambda: answer.update(jobs.signature(path)))  # noqa: B023
        assert answer == first, name
        assert first["signatures"] >= 1, name
        results[name] = first["result"]
        assert not_allowed(during) == [], name
        assert not during & concerned, name
        assert {file for file, _name in during} <= set(RUNS), name
        ran |= during
    # The check was really made: every answer it has is among these files' answers, and the
    # signature's mathematics was seen to run (so the watch sees the package at all).
    assert set(results.values()) == {"not_modified", "modified", "unchanged_sha1"}
    assert results["12-signed.pdf"] == "not_modified"
    assert results["validation data added later"] == "not_modified"
    assert ("sig_validate.py", "DefaultSignatureValidator.validate_signature") in ran
    assert ("sig_validate.py", "_validate_raw") in ran


def test_the_watch_fails_when_a_function_an_advisory_concerns_runs() -> None:
    """The control: with one of the eight called on purpose, the same watch and the same
    rule name it."""
    name_trees = importlib.import_module(f"{MODULE}.name_trees")
    ran = ran_during(lambda: name_trees.dns_tree_contains("example.test", "www.example.test"))
    assert ("name_trees.py", "dns_tree_contains") in ran
    assert "name_trees.py::dns_tree_contains" in not_allowed(ran)
    # A module's own body is not taken for a function, and nothing outside the package is
    # seen.
    assert ran_during(lambda: sorted([3, 1, 2])) == set()


def test_no_code_of_ours_imports_the_package() -> None:
    """Whatever of it runs, runs because `pyHanko` calls it inside the sandbox child."""
    for tree in ("api", "db", "infra", "schemas", "tss", "workers", "scripts"):
        for source in (ROOT / tree).rglob("*.py"):
            if ".venv" in source.parts or "node_modules" in source.parts:
                continue
            text = source.read_text(encoding="utf-8")
            assert f"import {MODULE}" not in text, source
            assert f"from {MODULE}" not in text, source


# --- From our own code, not only from the trace (owner, 2026-12-26) ------------------------------
#
# The trace above says what ran on the files tried. This says what the code can ask for at
# all: every name our pipeline's code uses of `pyHanko`, and what the two library functions
# it hands a certificate to are written to do at the locked version.

# Whatever builds a certificate validation context or asks for a path, a revocation or a name
# check, in `pyHanko` and its certificate library: as a name, an attribute or a keyword.
ASKS_FOR_VALIDATION = frozenset(
    {
        "ValidationContext",
        "validation_context",
        "signer_validation_context",
        "ts_validation_context",
        "ac_validation_context",
        "bootstrap_validation_context",
        "validate_pdf_signature",
        "async_validate_pdf_signature",
        "validate_pdf_ltv_signature",
        "async_validate_pdf_ltv_signature",
        "validate_pdf_timestamp",
        "async_validate_pdf_timestamp",
        "validate_cms_signature",
        "async_validate_cms_signature",
        "validate_detached_cms",
        "async_validate_detached_cms",
        "collect_validation_info",
        "async_collect_validation_info",
        "cms_basic_validation",
        "validate_cert_usage",
        "validate_path",
        "async_validate_path",
        "CertificateValidator",
        "PathBuilder",
        "PKIXValidationParams",
        "ValidationPath",
        "trust_roots",
        "extra_trust_roots",
        "other_certs",
        "revocation_mode",
        "revinfo_policy",
        "allow_fetching",
        "crls",
        "ocsps",
        "permitted_subtrees",
        "excluded_subtrees",
        "RevocationInfoValidationType",
        "DocumentSecurityStore",
    }
)
# Every name the pipeline's code imports from `pyHanko`, and the module it is imported from.
IMPORTS_OF_PYHANKO = {
    ("pyhanko.pdf_utils", "xref"),
    ("pyhanko.pdf_utils.crypt", "AuthStatus"),
    ("pyhanko.pdf_utils.misc", "PdfError"),
    ("pyhanko.pdf_utils.reader", "PdfFileReader"),
    ("pyhanko.sign.general", "ValueErrorWithMessage"),
    ("pyhanko.sign.general", "extract_certificate_info"),
    ("pyhanko.sign.general", "extract_signer_info"),
    ("pyhanko.sign.validation.generic_cms", "validate_sig_integrity"),
    ("pyhanko.sign.validation.status", "SignatureCoverageLevel"),
    ("pyhanko.sign.validation.utils", "DEFAULT_WEAK_HASH_ALGORITHMS"),
}
# A certificate validation context by its own name: `SignatureValidationContext` is another
# thing (a digest's name and whether the payload was hashed already).
VALIDATION_CONTEXT = re.compile(r"(?<![A-Za-z_])ValidationContext\b")
PATH_REVOCATION_OR_NAME = re.compile(
    r"validate_path|PathBuilder|trust_roots|revo|crl|ocsp|name_constraint|subtrees", re.I
)


def pipeline_sources() -> list[Path]:
    return sorted((ROOT / "workers" / "assay_workers").rglob("*.py"))


def test_our_code_builds_no_validation_context_and_asks_for_no_path_revocation_or_name_check() -> (
    None
):
    """Read from the code of the pipeline, where the signature check is: it uses ten names
    of `pyHanko`, none of which validates a certificate, and nowhere a name, an attribute or
    a keyword that builds a validation context or asks for a path, a revocation or a name
    check."""
    imported: set[tuple[str, str]] = set()
    read = 0
    for source in pipeline_sources():
        tree = ast.parse(source.read_text(encoding="utf-8"))
        read += 1
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
                "pyhanko",
                MODULE,
            ):
                imported |= {(node.module or "", alias.name) for alias in node.names}
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in ("pyhanko", MODULE), source
            used = (
                node.id
                if isinstance(node, ast.Name)
                else node.attr
                if isinstance(node, ast.Attribute)
                else node.arg
                if isinstance(node, ast.keyword)
                else None
            )
            assert used not in ASKS_FOR_VALIDATION, (source, used)
    assert read > 20
    assert imported == IMPORTS_OF_PYHANKO


def test_each_certificate_our_code_hands_over_goes_to_the_integrity_function_and_nothing_else() -> (
    None
):
    """Each call of `validate_sig_integrity` in our code gives it four values and no keyword
    (so never a validator of ours), and each `compute_integrity_info` is called with nothing
    (so with the library's own difference policy, and never a validation context)."""
    integrity = computes = 0
    for source in pipeline_sources():
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "validate_sig_integrity":
                integrity += 1
                assert len(node.args) == 4 and node.keywords == [], source
            if isinstance(node.func, ast.Attribute) and node.func.attr == "compute_integrity_info":
                computes += 1
                assert node.args == [] and node.keywords == [], source
    assert (integrity, computes) == (2, 1)


def test_the_two_library_functions_are_written_to_validate_no_certificate() -> None:
    """At the locked version, read from the installed source: the function our code hands a
    certificate to takes no validation context, says of itself that it makes no trust check,
    and builds only a `SignatureValidationContext` for the signature's mathematics; and the
    integrity computation takes a difference policy and nothing of a certificate."""
    generic = importlib.import_module("pyhanko.sign.validation.generic_cms")
    embedded = importlib.import_module("pyhanko.sign.validation.pdf_embedded")
    integrity = generic.validate_sig_integrity
    assert list(inspect.signature(integrity).parameters) == [
        "signer_info",
        "cert",
        "expected_content_type",
        "actual_digest",
        "sig_validator",
    ]
    written = inspect.getsource(integrity)
    assert "This function does not do any trust checks" in written
    assert "SignatureValidationContext(" in written
    assert VALIDATION_CONTEXT.search(written) is None
    assert PATH_REVOCATION_OR_NAME.search(written) is None
    compute = embedded.EmbeddedPdfSignature.compute_integrity_info
    assert list(inspect.signature(compute).parameters) == ["self", "diff_policy", "skip_diff"]
    written = inspect.getsource(compute)
    assert VALIDATION_CONTEXT.search(written) is None
    assert PATH_REVOCATION_OR_NAME.search(written) is None
    # The pattern is not blind: the library's full validation is written with all of it.
    full = inspect.getsource(generic.cms_basic_validation)
    assert VALIDATION_CONTEXT.search(full) is not None


def test_the_dated_exceptions_for_the_package_are_these_two_advisories_and_no_other() -> None:
    """An exception for this package rests on this file's evidence, so it may name only an
    advisory this file is about, at the locked version, until the owner's date. With none
    (once the fixed release is taken), this holds too."""
    entries = tomllib.loads((ROOT / "audit-exceptions.toml").read_text(encoding="utf-8")).get(
        "exception", []
    )
    ours = [entry for entry in entries if entry["package"] == PACKAGE]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    [locked] = [p["version"] for p in lock["package"] if p["name"] == PACKAGE]
    assert {entry["id"] for entry in ours} in (set(), set(ADVISORIES))
    for entry in ours:
        assert entry["version"] == locked, entry["id"]
        assert entry["expires"] == EXPIRES, entry["id"]
        # It names this file as the test that pins what the check runs (the owner's limit).
        assert entry["test"] == "tests/unit/test_certvalidator_reach.py", entry["id"]
