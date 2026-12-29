"""The worker isolation probe's two checks of a signature made by an older method (owner,
2026-12-03).

In AWS the probe runs the real `signature` job, in the real sandbox, on Fargate, on a
made-up file with one signature of the method `adbe.pkcs7.sha1`: unchanged, its SHA-1
digest still matches; with one byte changed, it does not. Here the job runs in this process
(the confined child needs Linux), against a real PostgreSQL for the rest of the probe.

The file is the test-file script's `39-signed-older-method.pdf` as it was made once: the
script signs with a new key every time, so the bytes cannot be made again.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from assay_workers.sandbox import jobs, runner
from assay_workers.worker import probe_files
from tests.unit.pgtest import requires_db
from tests.unit.test_make_test_files import page_texts
from tests.unit.test_worker_probe import GoodSandbox, World, failed
from tests.unit.test_worker_probe import world as world
from tests.unit.test_worker_probe_signature import CHECKS_WITH_SIGNATURES, SIGNATURE_CHECKS

OLDER_CHECKS = (
    "signature: an older-method signature on a PDF that was not changed",
    "signature: an older-method signature on a PDF with one byte changed",
)
EXPECTED = ("unchanged_sha1:1", "modified:1")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_test_files.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    name = "make_test_files_for_the_probes_older_method_file"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- The probe's file ----------------------------------------------------------------------------


def test_the_probes_file_is_the_scripts_file_39_in_every_way_that_can_be_held(
    script: ModuleType, tmp_path: Path
) -> None:
    older = probe_files.older()
    again = script.older_method_files()[script.OLDER_NAME]
    assert page_texts(older) == page_texts(again)
    assert len(older) == len(again)
    # One signature of the older method over everything but its own hex string.
    assert older.count(b"/SubFilter /adbe.pkcs7.sha1 ") == 1
    first, before, after, rest = script.byte_range(older)
    assert first == 0 and after + rest == len(older)
    assert after - before == 2 * script.SIGNATURE_ROOM + 2
    assert script.byte_range(again) == (first, before, after, rest)
    # Outside the signature, the two differ only in the time the signature dictionary states.
    differing = [i for i, (a, b) in enumerate(zip(older, again, strict=True)) if a != b]
    outside = [i for i in differing if not before <= i < after]
    stated = older.index(b"/M (D:")
    assert all(stated <= i < stated + 24 for i in outside)
    path = tmp_path / "document.pdf"
    path.write_bytes(older)
    assert jobs.signature(path) == {"result": "unchanged_sha1", "signatures": 1, "why": None}


def test_the_probes_changed_file_is_the_scripts_one_changed_byte(
    script: ModuleType, tmp_path: Path
) -> None:
    older, changed = probe_files.older(), probe_files.older_then_changed()
    assert changed == script.changed_after_signing(older) and len(changed) == len(older)
    assert [i for i, (a, b) in enumerate(zip(older, changed, strict=True)) if a != b] == [
        older.index(script.CHANGED_AT) + len(script.CHANGED_AT) - 1
    ]
    path = tmp_path / "document.pdf"
    path.write_bytes(changed)
    assert jobs.signature(path) == {
        "result": "modified",
        "signatures": 1,
        "why": "sha1_digest_differs",
    }


def test_the_probes_file_holds_three_certificates_and_no_private_key() -> None:
    from asn1crypto import cms  # type: ignore[import-untyped]

    older = probe_files.older()
    start = older.index(b"/Contents <") + len(b"/Contents <")
    blob = older[start : older.index(b">", start)]
    content = cms.ContentInfo.load(bytes.fromhex(blob[: 2 * (4 + int(blob[4:8], 16))].decode()))
    assert content["content_type"].native == "signed_data"
    assert len(content["content"]["certificates"]) == 3
    for choice in content["content"]["certificates"]:
        # Made-up signers, each named as one.
        assert "(synthetic test signer)" in choice.chosen.subject.native["common_name"]
    assert b"PRIVATE KEY" not in older
    assert set(content["content"].native) <= {
        "version",
        "digest_algorithms",
        "encap_content_info",
        "certificates",
        "crls",
        "signer_infos",
    }


# --- The checks ----------------------------------------------------------------------------------


@requires_db
def test_the_two_checks_pass_on_a_correct_system_and_each_result_is_named(world: World) -> None:
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == []
    names = [c.name for c in checks]
    for expected in OLDER_CHECKS:
        assert names.count(expected) == 1, expected
    # 197 with the signature check's five, and these two: the count the isolation run reports.
    assert (
        len(names)
        == len(set(names))
        == CHECKS_WITH_SIGNATURES
        + len(OLDER_CHECKS)
        + 1
        + 1
        + 1
        + 2
        + 3  # and 3: a draft package's read, refused (2026-12-27)
        + 3  # and 3: the package binding, refused (2026-12-27, migration 0039)
        + 19  # and 19: a ready package's own grant (2026-12-28)
        + 1  # and 1: the other test tenant's package's text, written (2026-12-28)
        == 230
    )  # and 1: /resolve refuses the worker (chat), 2026-12-07; and 1: (vector_cleanup), 2026-12-22
    # and 2: the tenant's cases bucket, reading and writing (2026-12-27)
    by_name = {c.name: (c.expected, c.outcome) for c in checks}
    for name, expected in zip(OLDER_CHECKS, EXPECTED, strict=True):
        assert by_name[name] == (expected, expected), name
    # With the signature check's other files, before the parent is looked at.
    assert names.index(SIGNATURE_CHECKS[3]) < names.index(OLDER_CHECKS[0])
    assert names.index(OLDER_CHECKS[0]) < names.index(OLDER_CHECKS[1])
    assert names.index(OLDER_CHECKS[1]) < names.index(SIGNATURE_CHECKS[4])
    assert list(world.work_dir.iterdir()) == []


@requires_db
def test_a_check_that_takes_the_older_method_for_the_stronger_one_fails_by_name(
    world: World,
) -> None:
    """The two answers are never one: a check that said "not modified" of the older
    method's file would claim what a SHA-1 digest cannot show."""

    class Overclaiming(GoodSandbox):
        def signature(self, path: Path) -> runner.SignatureCheck:
            found = super().signature(path)
            if found.result == "unchanged_sha1":
                return runner.SignatureCheck(result="not_modified", signatures=1, why=None)
            return found

    problems = failed(world.probe(world.prepare(), sandbox=Overclaiming()).run())
    assert problems == [f"{OLDER_CHECKS[0]}: expected unchanged_sha1:1, was not_modified:1"]


@requires_db
def test_a_check_that_does_not_judge_the_older_method_fails_both_by_name(world: World) -> None:
    """As it was before: the two readers count differently, and nothing is judged."""

    class Before(GoodSandbox):
        def signature(self, path: Path) -> runner.SignatureCheck:
            found = super().signature(path)
            if found.result == "unchanged_sha1" or found.why == "sha1_digest_differs":
                return runner.SignatureCheck(
                    result="unchecked", signatures=1, why="readers_disagree"
                )
            return found

    problems = failed(world.probe(world.prepare(), sandbox=Before()).run())
    assert problems == [
        f"{OLDER_CHECKS[0]}: expected unchanged_sha1:1, was unchecked:1",
        f"{OLDER_CHECKS[1]}: expected modified:1, was unchecked:1",
    ]
