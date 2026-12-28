"""The API's three sessions for a draft package (owner, 2026-12-27): what was read from a
ready one, its commentaries, and its Envelope summaries; and migration 0041, which tells the
storage service whether a package is ready.

Held here: each session policy word for word; that none reaches an uploaded file, the archive
bucket, or the other's prefix; that a commentary's session reaches no summary and a summary's
no commentary; that what was read is handed out for a `ready` package of the caller's tenant
only; who may ask; and the lookup, as each database role.
"""

from __future__ import annotations

import fnmatch
import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest

from assay_tss import keys, naming, policies, service
from assay_tss.models import (
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    REQUESTABLE_ACCESS,
    ResolveRequest,
    StorageAccess,
)
from assay_tss.service import CallerGrant
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.test_db_migration_0037 import Tenant
from tests.unit.test_db_migration_0037 import a as a
from tests.unit.test_db_migration_0037 import b as b
from tests.unit.test_db_migration_0039 import clean as clean
from tests.unit.test_db_migration_0039 import db as db
from tests.unit.test_db_migration_0039 import end
from tests.unit.test_db_stage4a import state
from tests.unit.test_package_grants import ready
from tests.unit.test_tss_service import (
    ACCOUNT,
    SETTINGS,
    TENANT_A,
    TENANT_B,
    FakeReader,
    FakeSts,
    profile,
)

TEXT = StorageAccess.CASE_TEXT_READ
COMMENTARY = StorageAccess.CASE_COMMENTARY
SUMMARY = StorageAccess.CASE_SUMMARY
PACKAGE = uuid.UUID("9a000000-0000-4000-8000-000000000001")
OTHER = uuid.UUID("9a000000-0000-4000-8000-000000000002")
RECORD = uuid.UUID("9b000000-0000-4000-8000-000000000001")
CASES_A = f"arn:aws:s3:::{naming.cases_bucket_name('assay-dev', TENANT_A)}"
ARCHIVE_A = f"arn:aws:s3:::{naming.bucket_name('assay-dev', TENANT_A)}"
KEY = profile(TENANT_A).kms_key_arn
API = CallerGrant(service="api", access=frozenset({StorageAccess.READ, *PACKAGE_RECORD_ACCESS}))
RUNNER = CallerGrant(
    service="isolation",
    access=frozenset(PACKAGE_RECORD_ACCESS),
    tenants={access: frozenset({TENANT_A}) for access in PACKAGE_RECORD_ACCESS},
)
MAIN = (Path(__file__).resolve().parents[2] / "infra" / "__main__.py").read_text("utf-8")


class Reader(FakeReader):
    """`test_tss_service`'s stand-in, with the packages that are ready."""

    def __init__(self, *profiles: Any) -> None:
        super().__init__(*profiles)
        self.ready: set[tuple[uuid.UUID, uuid.UUID]] = {(TENANT_A, PACKAGE)}
        self.ready_asked: list[tuple[uuid.UUID, uuid.UUID]] = []

    def package_ready(self, tenant_id: uuid.UUID, package_id: uuid.UUID) -> bool:
        self.ready_asked.append((tenant_id, package_id))
        return (tenant_id, package_id) in self.ready


def resolver() -> tuple[service.Resolver, Reader, FakeSts]:
    reader, sts = Reader(profile(TENANT_A), profile(TENANT_B)), FakeSts()
    return service.Resolver(SETTINGS, reader, sts), reader, sts  # type: ignore[arg-type]


def ask(
    access: StorageAccess,
    package: uuid.UUID | None = PACKAGE,
    *,
    tenant: uuid.UUID = TENANT_A,
    source: str = "api.analysis-1",
) -> ResolveRequest:
    return ResolveRequest(
        tenant_id=tenant, access=access, source_identity=source, package_id=package
    )


def policy(access: StorageAccess, package: uuid.UUID = PACKAGE) -> dict[str, Any]:
    return policies.package_record_policy(access, profile(TENANT_A), package_id=package)


# --- The three policies, word for word -----------------------------------------------------------


def test_what_was_read_is_read_and_nothing_else() -> None:
    assert policy(TEXT)["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:GetObject"],
            "Resource": f"{CASES_A}/text/{PACKAGE}.json",
        },
        {"Effect": "Allow", "Action": ["kms:Decrypt"], "Resource": KEY},
    ]


@pytest.mark.parametrize(("access", "prefix"), [(COMMENTARY, "commentary"), (SUMMARY, "summary")])
def test_a_record_is_read_and_written_under_its_own_prefix(
    access: StorageAccess, prefix: str
) -> None:
    assert policy(access)["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:PutObject"],
            "Resource": f"{CASES_A}/{prefix}/{PACKAGE}/*",
        },
        {"Effect": "Allow", "Action": ["kms:Decrypt", "kms:GenerateDataKey"], "Resource": KEY},
    ]


def reaches(access: StorageAccess, key: str, bucket: str = CASES_A) -> bool:
    return any(
        fnmatch.fnmatchcase(f"{bucket}/{key}", s["Resource"]) for s in policy(access)["Statement"]
    )


@pytest.mark.parametrize("access", PACKAGE_RECORD_ACCESS)
def test_none_reaches_an_uploaded_file_another_package_or_the_archive(
    access: StorageAccess,
) -> None:
    for key in (
        keys.cases_upload_key(PACKAGE, RECORD),
        keys.cases_text_key(OTHER),
        keys.cases_commentary_key(OTHER, RECORD),
        keys.cases_summary_key(OTHER, RECORD),
    ):
        assert not reaches(access, key), key
    for key in ("inbox/x", "derived/text/x.json", f"commentary/{PACKAGE}/x", "chat/x"):
        assert not reaches(access, key, ARCHIVE_A), key
    allowed = {action for s in policy(access)["Statement"] for action in s["Action"]}
    # No removal, no listing, no version, no tag, no vector, no face.
    assert allowed <= {"s3:GetObject", "s3:PutObject", "kms:Decrypt", "kms:GenerateDataKey"}
    template = policies.tenant_role_policy(region="us-east-1", account_id=ACCOUNT)
    assert allowed <= {
        action
        for s in template["Statement"]
        if s["Effect"] == "Allow"
        for action in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])
    }
    assert len(policies.package_record_policy_json(access, profile(TENANT_A), package_id=PACKAGE))


def test_a_commentary_and_a_summary_are_out_of_each_others_reach() -> None:
    """Contract Analysis and the Envelope summary share no text (owner, 2026-12-27)."""
    commentary = keys.cases_commentary_key(PACKAGE, RECORD)
    summary = keys.cases_summary_key(PACKAGE, RECORD)
    text = keys.cases_text_key(PACKAGE)
    assert [reaches(COMMENTARY, k) for k in (commentary, summary, text)] == [True, False, False]
    assert [reaches(SUMMARY, k) for k in (commentary, summary, text)] == [False, True, False]
    assert [reaches(TEXT, k) for k in (commentary, summary, text)] == [False, False, True]


def test_the_three_are_a_list_of_their_own() -> None:
    assert set(PACKAGE_RECORD_ACCESS) == {TEXT, COMMENTARY, SUMMARY}
    assert not set(PACKAGE_RECORD_ACCESS) & {*PACKAGE_ACCESS, *REQUESTABLE_ACCESS}
    for access in StorageAccess:
        if access in PACKAGE_RECORD_ACCESS:
            with pytest.raises(ValueError, match="package_record_policy"):
                policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
        else:
            with pytest.raises(ValueError, match="three package sessions"):
                policies.package_record_policy(access, profile(TENANT_A), package_id=PACKAGE)


# --- Keys ----------------------------------------------------------------------------------------


def test_a_records_key_is_two_ids_and_the_reserved_id_is_refused() -> None:
    assert keys.cases_commentary_key(PACKAGE, RECORD) == f"commentary/{PACKAGE}/{RECORD}.json"
    assert keys.cases_summary_key(PACKAGE, RECORD) == f"summary/{PACKAGE}/{RECORD}.json"
    reserved = keys.RESERVED_DOCUMENT_ID
    for build in (keys.cases_commentary_key, keys.cases_summary_key):
        with pytest.raises(keys.ReservedId):
            build(reserved, RECORD)
        with pytest.raises(keys.ReservedId):
            build(PACKAGE, reserved)
    assert keys.isolation_fixture_commentary_key() == f"commentary/{reserved}/{reserved}.json"
    assert keys.isolation_fixture_summary_key() == f"summary/{reserved}/{reserved}.json"


def test_a_context_builds_its_own_packages_keys_and_no_others() -> None:
    subject, _, _ = resolver()
    context = subject.resolve(ask(COMMENTARY), caller=API)
    assert context.cases_commentary_key(RECORD) == f"commentary/{PACKAGE}/{RECORD}.json"
    assert context.cases_summary_key(RECORD) == f"summary/{PACKAGE}/{RECORD}.json"
    unbound = subject.resolve(ask(StorageAccess.READ, None), caller=API)
    for build in (unbound.cases_commentary_key, unbound.cases_summary_key):
        with pytest.raises(ValueError, match="bound to no package"):
            build(RECORD)


# --- Who is issued one ---------------------------------------------------------------------------


@pytest.mark.parametrize("access", PACKAGE_RECORD_ACCESS)
def test_the_api_is_issued_each_with_its_package(access: StorageAccess) -> None:
    subject, reader, sts = resolver()
    context = subject.resolve(ask(access), caller=API)
    assert context.access is access and context.package_id == PACKAGE
    [call] = sts.calls
    assert json.loads(call["Policy"]) == policy(access)
    assert call["DurationSeconds"] == 900
    # Only what was read depends on the package being ready: a commentary outlives the files.
    assert reader.ready_asked == ([(TENANT_A, PACKAGE)] if access is TEXT else [])


def test_what_was_read_is_refused_unless_the_package_is_ready_and_the_tenants() -> None:
    subject, reader, sts = resolver()
    for request in (ask(TEXT, OTHER), ask(TEXT, PACKAGE, tenant=TENANT_B)):
        with pytest.raises(service.PackageNotReady) as refused:
            subject.resolve(request, caller=API)
        assert (refused.value.status, refused.value.code) == (409, "package_not_ready")
    reader.ready.clear()  # withdrawn since
    with pytest.raises(service.PackageNotReady):
        subject.resolve(ask(TEXT), caller=API)
    assert sts.calls == []


@pytest.mark.parametrize("access", PACKAGE_RECORD_ACCESS)
def test_each_must_name_a_package_and_only_a_caller_that_holds_it_may_ask(
    access: StorageAccess,
) -> None:
    subject, reader, sts = resolver()
    with pytest.raises(service.PackageMismatch):
        subject.resolve(ask(access, None), caller=API)
    for name, held in (
        ("api", {StorageAccess.READ, *PACKAGE_ACCESS}),
        ("cases", {StorageAccess.CASE_REMOVE, StorageAccess.CASE_TEXT_REMOVE}),
        ("worker", {StorageAccess.WORKER}),
    ):
        caller = CallerGrant(service=name, access=frozenset(held))
        with pytest.raises(service.AccessNotAllowed):
            subject.resolve(ask(access, source=f"{name}.x-1"), caller=caller)
    assert sts.calls == [] and reader.ready_asked == []


@pytest.mark.parametrize("access", PACKAGE_RECORD_ACCESS)
def test_the_reserved_id_is_the_isolation_runners_alone(access: StorageAccess) -> None:
    subject, reader, sts = resolver()
    reserved = keys.RESERVED_DOCUMENT_ID
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(access, reserved), caller=API)
    assert sts.calls == []
    source = "isolation.cases-1"
    assert subject.resolve(ask(access, reserved, source=source), caller=RUNNER).package_id == (
        reserved
    )
    assert reader.ready_asked == []
    # A package that is not reserved is asked about for the runner as for the API.
    if access is TEXT:
        with pytest.raises(service.PackageNotReady):
            subject.resolve(ask(access, OTHER, source=source), caller=RUNNER)
    with pytest.raises(service.TenantNotAllowed):
        subject.resolve(ask(access, reserved, tenant=TENANT_B, source=source), caller=RUNNER)


def test_the_program_gives_the_three_to_the_api_and_the_isolation_runner() -> None:
    for access in PACKAGE_RECORD_ACCESS:
        assert MAIN.count(f'"{access.value}"') == 2, access


# --- Migration 0041 ------------------------------------------------------------------------------

FUNCTION = "package_is_ready"
OTHER_ROLES = [
    "app_tenant",
    "app_worker",
    "platform_reader",
    "platform_writer",
    "audit_writer",
    "platform_view_owner",
]


def is_ready(db: TestDb, tenant: uuid.UUID, package: uuid.UUID, role: str = "tss") -> Any:
    with psycopg.connect(db.url) as conn:
        conn.execute(f"SET ROLE {role}")
        [value] = conn.execute(
            "SELECT pipeline.package_is_ready(%s, %s)", (tenant, package)
        ).fetchone() or (None,)
    return value


@requires_db
def test_only_a_ready_package_of_that_tenant_is_ready(
    db: TestDb, a: Tenant, b: Tenant, clean: None
) -> None:
    mine = ready(a)
    assert is_ready(db, a.tenant, mine) is True
    # Another tenant's, an unknown one, and one that has no verdict yet.
    assert is_ready(db, b.tenant, mine) is False
    assert is_ready(db, a.tenant, uuid.uuid4()) is False
    assert is_ready(db, a.tenant, a.make("envelope").package_id) is False
    for how in ("withdrawn", "expired", "refused"):
        ended = ready(a)
        end(a, ended, how)
        assert is_ready(db, a.tenant, ended) is False, how


@requires_db
@pytest.mark.parametrize("role", OTHER_ROLES)
def test_only_the_storage_service_may_ask(db: TestDb, role: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        is_ready(db, uuid.uuid4(), uuid.uuid4(), role)


@requires_db
def test_migration_0041_gains_one_function_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0040")
        before = state(name)
        _migrate(name, "0041")
        after = state(name)
        assert set(after["functions"]) - set(before["functions"]) == {("pipeline", FUNCTION)}
        gained = set(after["routines"]) - set(before["routines"])
        assert {row for row in gained if row[0] != "postgres"} == {
            ("tss", FUNCTION, "EXECUTE"),
            ("pipeline_lookup", FUNCTION, "EXECUTE"),
        }
        assert set(before["routines"]) <= set(after["routines"])
        for key in before:
            if key not in ("functions", "routines"):
                assert before[key] == after[key], key
        _migrate(name, "0040", down=True)
        assert state(name) == before
    finally:
        _drop_database(name)
