"""What was read from a package is removed with it (temporary packages, slice 3; owner,
2026-12-27).

The object that will hold a package's text and extracted values (`text/{package}.json`, in
the tenant's cases bucket) is outside the prefix the removal session of slice 2 reaches, and
that session stays exactly what it was. A session of its own, `case_text_remove`, deletes
that one key and lists the bucket for exactly that key. A package is called empty only when
its uploaded files **and** what was read from them are both seen gone.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_tss import keys, naming, policies, service
from assay_tss.models import PACKAGE_ACCESS, REQUESTABLE_ACCESS, StorageAccess
from assay_tss.service import CallerGrant
from assay_workers import package_store
from tests.unit.step6 import PREFIX, context
from tests.unit.test_package_access import (
    ARCHIVE_A,
    CASES_A,
    OTHER_PACKAGE,
    PACKAGE,
    RUNNER,
    ask,
    policy,
    resolver,
)
from tests.unit.test_package_verdicts import FakeS3, World, ready
from tests.unit.test_package_verdicts import w as w  # a fixture
from tests.unit.test_tss_service import TENANT_A, TENANT_B, profile

REPO_ROOT = Path(__file__).resolve().parents[2]
TEXT = StorageAccess.CASE_TEXT_REMOVE
SWEEPER = CallerGrant(
    service="sweeper", access=frozenset({StorageAccess.CASE_REMOVE, TEXT, StorageAccess.PIPELINE})
)
CASES = CallerGrant(service="cases", access=frozenset({StorageAccess.CASE_REMOVE, TEXT}))
KEY = f"text/{PACKAGE}.json"


# --- The session ---------------------------------------------------------------------------------


def test_the_session_deletes_one_text_key_and_lists_exactly_that_key() -> None:
    assert policy(TEXT)["Statement"] == [
        {"Effect": "Allow", "Action": ["s3:DeleteObject"], "Resource": f"{CASES_A}/{KEY}"},
        {
            "Effect": "Allow",
            "Action": ["s3:ListBucket"],
            "Resource": CASES_A,
            "Condition": {"StringEquals": {"s3:prefix": KEY}},
        },
    ]


def test_it_reaches_nothing_that_was_uploaded_and_nothing_of_any_other_package() -> None:
    document = policy(TEXT)
    text = json.dumps(document)
    assert "uploads/" not in text and str(OTHER_PACKAGE) not in text
    assert "*" not in text  # one exact key, and one exact prefix to list: no pattern at all
    allowed = {action for statement in document["Statement"] for action in statement["Action"]}
    assert allowed == {"s3:DeleteObject", "s3:ListBucket"}
    # Nothing of the archive bucket, no key use, no other tenant.
    assert ARCHIVE_A not in text and "kms:" not in text
    assert naming.cases_bucket_name("assay-dev", TENANT_B) not in text


def test_the_session_that_removes_uploaded_files_is_what_it_was() -> None:
    """Slice 2's removal session does not reach a text key: the two do not overlap."""
    files = policy(StorageAccess.CASE_REMOVE)
    assert "text/" not in json.dumps(files)
    assert [s["Resource"] for s in files["Statement"]] == [
        f"{CASES_A}/uploads/{PACKAGE}/*",
        CASES_A,
    ]
    assert files["Statement"][1]["Condition"] == {
        "StringEquals": {"s3:prefix": f"uploads/{PACKAGE}/"}
    }


def test_the_reserved_id_has_the_isolation_tests_own_text_key() -> None:
    reserved = keys.RESERVED_DOCUMENT_ID
    assert keys.isolation_fixture_cases_text_key() == f"text/{reserved}.json"
    assert keys.cases_session_text_key(reserved) == keys.isolation_fixture_cases_text_key()
    assert keys.cases_session_text_key(PACKAGE) == keys.cases_text_key(PACKAGE) == KEY
    # No package's text object can be at the reserved key: the builder refuses the ID.
    with pytest.raises(ValueError):
        keys.cases_text_key(reserved)
    statement = policy(TEXT, reserved)["Statement"][0]
    assert statement["Resource"] == f"{CASES_A}/text/{reserved}.json"


def test_it_is_asked_for_with_a_package_and_only_by_a_caller_that_holds_it() -> None:
    assert TEXT in PACKAGE_ACCESS and TEXT not in REQUESTABLE_ACCESS
    for caller in (SWEEPER, CASES):
        subject, _, sts = resolver()
        got = subject.resolve(ask(TEXT, source=f"{caller.service}.package-1"), caller=caller)
        assert got.access is TEXT and got.package_id == PACKAGE
        [call] = sts.calls
        assert call["Policy"] == policies.package_session_policy_json(
            TEXT, profile(TENANT_A), package_id=PACKAGE
        )
        assert call["DurationSeconds"] == 900
    # Without a package: refused. By a caller whose list lacks it: refused.
    subject, _, sts = resolver()
    with pytest.raises(service.PackageMismatch):
        subject.resolve(ask(TEXT, None, source="cases.package-1"), caller=CASES)
    for caller in (
        CallerGrant(service="api", access=frozenset({StorageAccess.CASE_UPLOAD})),
        CallerGrant(service="cases", access=frozenset({StorageAccess.CASE_REMOVE})),
        CallerGrant(service="worker", access=frozenset({StorageAccess.WORKER})),
    ):
        with pytest.raises(service.AccessNotAllowed):
            subject.resolve(ask(TEXT, source=f"{caller.service}.package-1"), caller=caller)
    assert sts.calls == []


def test_the_reserved_text_key_is_for_the_isolation_runner_alone() -> None:
    reserved = keys.RESERVED_DOCUMENT_ID
    subject, _, sts = resolver()
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(TEXT, reserved, source="cases.package-1"), caller=CASES)
    assert sts.calls == []
    got = subject.resolve(ask(TEXT, reserved, source="isolation.cases-1"), caller=RUNNER)
    assert got.package_id == reserved


# --- The remover ---------------------------------------------------------------------------------


def text_remover(tenant: uuid.UUID, package: uuid.UUID, found: list[str]) -> tuple[Any, FakeS3]:
    ctx = context(tenant, TEXT).model_copy(update={"package_id": package})
    made = package_store.S3PackageTextRemover(ctx)
    s3 = FakeS3(found)
    made._s3 = s3  # type: ignore[assignment]
    return made, s3


def test_the_remover_removes_its_one_key_and_sees_it_gone() -> None:
    tenant, package = uuid.uuid4(), uuid.uuid4()
    key = f"text/{package}.json"
    made, s3 = text_remover(tenant, package, [key])
    assert not made.seen_empty()
    assert made.remove() == 1 and s3.keys == [] and made.seen_empty()
    # Removing what is not there removes nothing, and asks S3 for no delete.
    before = len([call for call, _ in s3.calls if call == "delete"])
    assert made.remove() == 0
    assert len([call for call, _ in s3.calls if call == "delete"]) == before
    bucket = naming.cases_bucket_of(naming.bucket_name(PREFIX, tenant))
    for call, kwargs in s3.calls:
        assert kwargs["Bucket"] == bucket
        if call == "list":
            assert kwargs["Prefix"] == key
        else:
            assert kwargs["Key"] == key
    assert {call for call, _ in s3.calls} == {"list", "delete"}


def test_the_remover_never_acts_on_any_other_key_whatever_a_listing_answers() -> None:
    """A listing by prefix also answers with a longer key that begins the same way, and a
    stand-in here answers with keys that are not under the prefix at all."""
    tenant, package = uuid.uuid4(), uuid.uuid4()
    foreign = [
        f"text/{package}.json.bak",
        f"text/{uuid.uuid4()}.json",
        f"uploads/{package}/{uuid.uuid4()}",
    ]
    made, s3 = text_remover(tenant, package, list(foreign))
    assert made.remove() == 0 and s3.keys == foreign and made.seen_empty()
    assert [call for call, _ in s3.calls if call == "delete"] == []


@pytest.mark.parametrize("access", [a for a in StorageAccess if a is not TEXT])
def test_no_other_session_is_taken_for_the_text_remover(access: StorageAccess) -> None:
    ctx = context(uuid.uuid4(), access).model_copy(update={"package_id": uuid.uuid4()})
    with pytest.raises(ValueError, match="CASE_TEXT_REMOVE"):
        package_store.S3PackageTextRemover(ctx)


def test_the_text_remover_needs_its_package_and_is_not_taken_for_the_files_remover() -> None:
    with pytest.raises(ValueError, match="CASE_TEXT_REMOVE"):
        package_store.S3PackageTextRemover(context(uuid.uuid4(), TEXT))
    ctx = context(uuid.uuid4(), TEXT).model_copy(update={"package_id": uuid.uuid4()})
    with pytest.raises(ValueError, match="CASE_REMOVE"):
        package_store.S3PackageRemover(ctx)


# --- The removal and its proof -------------------------------------------------------------------


def test_what_was_read_goes_with_the_files_and_the_package_is_empty_when_both_are_gone(
    w: World,
) -> None:
    made = ready(w)
    w.bucket.texts.add(made.id)
    w.age(made, dt.timedelta(days=2))
    swept = w.sweep()
    assert swept == {"tenants": 1, "refused": 0, "expired": 1, "emptied": 1, "waiting": 0}
    assert w.package(made) == ("expired", "period_over", True, True)
    assert made.id not in w.bucket.texts and w.bucket.of(made.tenant, made.id) == set()
    # Both sessions were asked for, for this package, by the sweeper.
    assert [(asked[1], asked[2]) for asked in w.bucket.asked_text] == [(made.id, "sweeper")]
    # The audit row counts what was read among the objects removed: one file and the text.
    detail = w.audit("package_files_removed")[0][5]
    assert detail["objects_removed"] == 2 and detail["seen_empty"] is True
    assert detail["emptied"] is True


def test_a_package_whose_text_is_still_there_is_never_called_empty(w: World) -> None:
    """Its uploaded files are gone and marked; the proof waits until what was read from
    them is gone too, and the next sweep tries again."""
    made = ready(w)
    w.bucket.texts.add(made.id)
    w.bucket.text_stays.add(made.id)
    w.age(made, dt.timedelta(days=2))
    swept = w.sweep()
    assert swept["expired"] == 1 and swept["emptied"] == 0
    assert w.package(made) == ("expired", "period_over", True, False)
    assert w.bucket.of(made.tenant, made.id) == set()
    detail = w.audit("package_files_removed")[-1][5]
    assert detail["seen_empty"] is False and detail["emptied"] is False

    w.bucket.text_stays.discard(made.id)
    again = w.sweep()
    assert again["emptied"] == 1
    assert w.package(made) == ("expired", "period_over", True, True)
    assert made.id not in w.bucket.texts


def test_a_package_that_was_never_read_is_emptied_as_before(w: World) -> None:
    made = ready(w)
    w.age(made, dt.timedelta(days=2))
    assert w.sweep()["emptied"] == 1
    assert w.audit("package_files_removed")[0][5]["objects_removed"] == 1
    assert len(w.bucket.asked_text) == 1


def test_a_live_packages_text_is_never_removed(w: World) -> None:
    made = ready(w)
    w.bucket.texts.add(made.id)
    assert w.sweep()["emptied"] == 0
    assert made.id in w.bucket.texts and w.bucket.asked_text == []


# --- Who may ask, in the program -----------------------------------------------------------------


def test_the_program_gives_the_text_removal_to_the_two_that_remove_files_and_to_the_runner() -> (
    None
):
    program = (REPO_ROOT / "infra" / "__main__.py").read_text("utf-8")
    assert program.count('"case_text_remove"') == 3
    # Head 49: the sweeper's list goes on with the two removals of what was made of a package.
    held = re.sub(
        r"\s+", " ", program[program.index("SWEEPER_SERVICE: TssCaller(") :].split(")", 1)[0]
    )
    assert (
        '*PIPELINE_ACCESS, "vector_cleanup", "case_remove", "case_text_remove", '
        '"case_commentary_remove", "case_summary_remove",' in held
    )
    assert 'role=pipeline_role.cases, access=("case_remove", "case_text_remove")' in program
    # Not the API, which signs upload links, and not the worker task, which reads.
    api = program[program.index('"api": TssCaller(') : program.index("SCAN_SERVICE: TssCaller")]
    # Head 46: and the three sessions for what the platform made from a package; no removal.
    assert re.findall(r'^ +"(\w+)",$', api, re.M) == [
        "read",
        "upload",
        "chat",
        "case_upload",
        "case_text_read",
        "case_commentary",
        "case_summary",
    ]
    assert 'WORKER_SERVICE: TssCaller(role=pipeline_role.worker, access=("worker",))' in program
