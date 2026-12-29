"""The worker isolation probe's five checks of the signature check (owner, 2026-12-02).

In AWS the probe runs the real `signature` job, in the real sandbox, on Fargate, on files
whose answers are known: each of the four results. And it shows that the task's main process,
which holds the credentials, has loaded nothing of what the check brought into the image.

Here the job runs in this process (the confined child needs Linux), against a real
PostgreSQL for the rest of the probe. Each check passes on a correct system and fails, by
name, when what it guards is broken.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pypdfium2
import pytest

from assay_workers.sandbox import jobs, runner
from assay_workers.worker import probe_files
from tests.unit.pgtest import requires_db
from tests.unit.test_make_test_files import page_texts
from tests.unit.test_worker_probe import GoodSandbox, World, failed
from tests.unit.test_worker_probe import world as world

SIGNATURE_CHECKS = (
    "signature: a PDF with no digital signature",
    "signature: a signed PDF that was not changed",
    "signature: a signed PDF with one byte changed",
    "signature: a file that cannot be opened is not judged",
    "signature: the main process has loaded none of the check's libraries",
)
EXPECTED = ("none:0", "not_modified:1", "modified:1", "unchecked:0", "none")
# Two more since a signature made by an older method (owner, 2026-12-03). They are held
# in test_worker_probe_older_method.py, and named here because a check broken on purpose
# below fails them too.
OLDER_UNCHANGED = "signature: an older-method signature on a PDF that was not changed"
OLDER_CHANGED = "signature: an older-method signature on a PDF with one byte changed"
# 192 since the stamps, and these five: the count the isolation run reports.
CHECKS_WITH_SIGNATURES = 192 + len(SIGNATURE_CHECKS)
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_probes_signed_file"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- The probe's signed file ----------------------------------------------------------------------


def test_the_probes_signed_pdf_is_the_scripts_signed_file_in_every_way_that_can_be_held(
    script: ModuleType, tmp_path: Path
) -> None:
    """The script signs with a new key on every run, so these bytes cannot be made again.
    Held instead: its pages are the script's, it has the script's one signature over the
    whole file, and the job says it is not modified."""
    signed = probe_files.signed()
    again = script.signed_files()[script.SIGNED_NAME]
    assert page_texts(signed) == page_texts(again)
    assert len(signed) == len(again)
    # One signature over everything but its own bytes, which have the script's room.
    first, before, after, rest = script.byte_range(signed)
    assert first == 0 and after - before == 2 * script.SIGNATURE_ROOM + 2
    assert after + rest == len(signed)
    assert script.byte_range(again) == (first, before, after, rest)
    # Outside the signature, the two differ only in the time the signature dictionary states.
    differing = [i for i, (a, b) in enumerate(zip(signed, again, strict=True)) if a != b]
    outside = [i for i in differing if not before <= i < after]
    stated = signed.index(b"/M (D:")
    assert all(stated <= i < stated + 24 for i in outside)
    document = pypdfium2.PdfDocument(signed)
    try:
        assert len(document) == 3
    finally:
        document.close()
    path = tmp_path / "document.pdf"
    path.write_bytes(signed)
    assert jobs.signature(path) == {"result": "not_modified", "signatures": 1, "why": None}


def test_the_probes_changed_pdf_is_the_scripts_one_changed_byte(
    script: ModuleType, tmp_path: Path
) -> None:
    signed, changed = probe_files.signed(), probe_files.signed_then_changed()
    assert changed == script.changed_after_signing(signed)
    assert len(changed) == len(signed)
    assert [i for i, (a, b) in enumerate(zip(signed, changed, strict=True)) if a != b] == [
        signed.index(script.CHANGED_AT) + len(script.CHANGED_AT) - 1
    ]
    path = tmp_path / "document.pdf"
    path.write_bytes(changed)
    assert jobs.signature(path) == {
        "result": "modified",
        "signatures": 1,
        "why": "covered_bytes_changed",
    }


def test_the_probes_signed_file_holds_a_certificate_and_no_private_key() -> None:
    """Only what a signed PDF holds: the signature and the made-up signer's certificate."""
    from asn1crypto import cms  # type: ignore[import-untyped]

    signed = probe_files.signed()
    start = signed.index(b"/Contents <") + len(b"/Contents <")
    blob = signed[start : signed.index(b">", start)]
    der = bytes.fromhex(blob[: 2 * (4 + int(blob[4:8], 16))].decode())
    content = cms.ContentInfo.load(der)
    assert content["content_type"].native == "signed_data"
    [certificate] = content["content"]["certificates"]
    subject = certificate.chosen.subject.native
    assert subject["common_name"] == "Eli Testperson (synthetic test signer)"
    assert b"PRIVATE KEY" not in signed
    # A signed-data structure has no place for a key: certificates, digests and a signature.
    assert set(content["content"].native) <= {
        "version",
        "digest_algorithms",
        "encap_content_info",
        "certificates",
        "crls",
        "signer_infos",
    }


# --- The checks -----------------------------------------------------------------------------------


@requires_db
def test_the_signature_checks_pass_on_a_correct_system_and_each_result_is_named(
    world: World,
) -> None:
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == []
    names = [c.name for c in checks]
    for expected in SIGNATURE_CHECKS:
        assert names.count(expected) == 1, expected
    # And two since a signature made by an older method (owner, 2026-12-03;
    # test_worker_probe_older_method.py).
    assert (
        len(names)
        == len(set(names))
        == CHECKS_WITH_SIGNATURES + 2 + 1 + 1 + 1 + 2 + 3 + 3 + 19 + 1
        == 230
    )  # and 1: /resolve refuses the worker (chat), 2026-12-07; and 1: (vector_cleanup), 2026-12-22
    by_name = {c.name: (c.expected, c.outcome) for c in checks}
    for name, expected in zip(SIGNATURE_CHECKS, EXPECTED, strict=True):
        assert by_name[name] == (expected, expected), name
    # After the inspection job's checks, as the steps run; the parent is looked at last, when
    # every job has run.
    assert names.index("inspection: refuses a file that is not a PDF") < names.index(
        SIGNATURE_CHECKS[0]
    )
    assert names.index(SIGNATURE_CHECKS[3]) < names.index(SIGNATURE_CHECKS[4])
    assert names.index(SIGNATURE_CHECKS[4]) > names.index(
        "pages: the text job reads each page's text layer"
    )
    # Nothing is left in the work directory.
    assert list(world.work_dir.iterdir()) == []


@requires_db
def test_a_check_that_calls_a_changed_pdf_unchanged_fails_by_name(world: World) -> None:
    class Blind(GoodSandbox):
        def signature(self, path: Path) -> runner.SignatureCheck:
            found = super().signature(path)
            if found.result == "modified":
                return runner.SignatureCheck(result="not_modified", signatures=1, why=None)
            return found

    problems = failed(world.probe(world.prepare(), sandbox=Blind()).run())
    # Both changed files: the one checked the stronger way, and the older method's.
    assert problems == [
        f"{SIGNATURE_CHECKS[2]}: expected modified:1, was not_modified:1",
        f"{OLDER_CHANGED}: expected modified:1, was not_modified:1",
    ]


@requires_db
def test_a_check_that_finds_no_signature_in_a_signed_pdf_fails_by_name(world: World) -> None:
    class Missing(GoodSandbox):
        def signature(self, path: Path) -> runner.SignatureCheck:
            return runner.SignatureCheck(result="none", signatures=0, why=None)

    problems = failed(world.probe(world.prepare(), sandbox=Missing()).run())
    assert problems == [
        f"{SIGNATURE_CHECKS[1]}: expected not_modified:1, was none:0",
        f"{SIGNATURE_CHECKS[2]}: expected modified:1, was none:0",
        f"{SIGNATURE_CHECKS[3]}: expected unchecked:0, was none:0",
        f"{OLDER_UNCHANGED}: expected unchanged_sha1:1, was none:0",
        f"{OLDER_CHANGED}: expected modified:1, was none:0",
    ]


@requires_db
def test_a_signature_child_that_is_stopped_fails_its_check_with_its_ending(world: World) -> None:
    class Stopped(GoodSandbox):
        def signature(self, path: Path) -> runner.SignatureCheck:
            raise runner.SandboxLimit("cpu_limit")

    problems = failed(world.probe(world.prepare(), sandbox=Stopped()).run())
    assert problems == [
        f"{name}: expected {expected}, was error:cpu_limit"
        for name, expected in zip(SIGNATURE_CHECKS[:4], EXPECTED[:4], strict=True)
    ] + [
        f"{OLDER_UNCHANGED}: expected unchanged_sha1:1, was error:cpu_limit",
        f"{OLDER_CHANGED}: expected modified:1, was error:cpu_limit",
    ]
    assert list(world.work_dir.iterdir()) == []


@requires_db
def test_a_main_process_that_loaded_pyhanko_or_aiohttp_fails_by_name(world: World) -> None:
    class Loaded(GoodSandbox):
        def child_only_loaded(self) -> list[str]:
            return ["aiohttp", "pyhanko"]

    problems = failed(world.probe(world.prepare(), sandbox=Loaded()).run())
    assert problems == [f"{SIGNATURE_CHECKS[4]}: expected none, was aiohttp,pyhanko"]


def test_the_real_runner_answers_both_questions_the_probe_asks() -> None:
    """The probe's sandbox is the runner module itself in the task."""
    assert callable(runner.signature) and callable(runner.child_only_loaded)
    assert set(runner.child_only_loaded()) <= set(runner.CHILD_ONLY_MODULES)
