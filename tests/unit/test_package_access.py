"""The two storage accesses that are bound to one package of a tenant's cases bucket
(temporary packages, slice 2; owner, 2026-12-27): `case_upload` and `case_remove`.

What is held here: each one's session policy word for word; that neither reaches the archive
bucket, a vector, the face collection or any read of an object; that a package must be
named for these two and for no other access; who may ask; the keys; and that a request
which names no package is sent exactly as before.

**`case_remove` is the first session that lists**: its own package's prefix of the cases
bucket, and nothing else. The owner decides on that widening; the guard that no pipeline
source holds a listing call (`test_no_listing.py`) is left as it is.
"""

from __future__ import annotations

import fnmatch
import json
import uuid
from typing import Any

import pytest

from assay_tss import keys, naming, policies, service
from assay_tss.client import TssClient
from assay_tss.models import (
    PACKAGE_ACCESS,
    REQUESTABLE_ACCESS,
    ResolveRequest,
    StorageAccess,
    StorageContext,
)
from assay_tss.service import CallerGrant
from tests.unit.test_tss_service import (
    ACCOUNT,
    SETTINGS,
    TENANT_A,
    TENANT_B,
    FakeReader,
    FakeSts,
    profile,
)

PACKAGE = uuid.UUID("9a000000-0000-4000-8000-000000000001")
OTHER_PACKAGE = uuid.UUID("9a000000-0000-4000-8000-000000000002")
FILE = uuid.UUID("9f000000-0000-4000-8000-000000000001")
CASES_A = f"arn:aws:s3:::{naming.cases_bucket_name('assay-dev', TENANT_A)}"
ARCHIVE_A = f"arn:aws:s3:::{naming.bucket_name('assay-dev', TENANT_A)}"

API = CallerGrant(service="api", access=frozenset({StorageAccess.CASE_UPLOAD}))
CASES = CallerGrant(service="cases", access=frozenset({StorageAccess.CASE_REMOVE}))
RUNNER = CallerGrant(
    service="isolation",
    access=frozenset(PACKAGE_ACCESS),
    tenants={access: frozenset({TENANT_A}) for access in PACKAGE_ACCESS},
)


def policy(access: StorageAccess, package: uuid.UUID = PACKAGE) -> dict[str, Any]:
    return policies.package_session_policy(access, profile(TENANT_A), package_id=package)


def resolver() -> tuple[service.Resolver, FakeReader, FakeSts]:
    reader, sts = FakeReader(profile(TENANT_A), profile(TENANT_B)), FakeSts()
    return service.Resolver(SETTINGS, reader, sts), reader, sts  # type: ignore[arg-type]


def ask(
    access: StorageAccess,
    package: uuid.UUID | None = PACKAGE,
    *,
    tenant: uuid.UUID = TENANT_A,
    source: str = "api.package-1",
) -> ResolveRequest:
    return ResolveRequest(
        tenant_id=tenant, access=access, source_identity=source, package_id=package
    )


# --- The two policies, word for word -------------------------------------------------------------


def test_case_upload_puts_under_its_packages_prefix_and_nothing_else() -> None:
    assert policy(StorageAccess.CASE_UPLOAD)["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:PutObject"],
            "Resource": f"{CASES_A}/uploads/{PACKAGE}/*",
        },
        {
            "Effect": "Allow",
            "Action": ["kms:GenerateDataKey"],
            "Resource": profile(TENANT_A).kms_key_arn,
        },
    ]


def test_case_remove_deletes_under_its_packages_prefix_and_lists_exactly_that_prefix() -> None:
    assert policy(StorageAccess.CASE_REMOVE)["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:DeleteObject"],
            "Resource": f"{CASES_A}/uploads/{PACKAGE}/*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:ListBucket"],
            "Resource": CASES_A,
            "Condition": {"StringEquals": {"s3:prefix": f"uploads/{PACKAGE}/"}},
        },
    ]


@pytest.mark.parametrize("access", PACKAGE_ACCESS)
def test_neither_reads_an_object_nor_reaches_anything_of_the_archive(access: StorageAccess) -> None:
    document = policy(access)
    text = json.dumps(document)
    allowed = {a for s in document["Statement"] for a in s["Action"]}
    # No read of any object, in any form; no version; no tag; no vector; no face.
    assert not {a for a in allowed if a.startswith(("s3:Get", "s3:Head"))}
    assert "Version" not in "".join(sorted(allowed))
    assert not any(a.startswith(("s3vectors:", "rekognition:")) for a in allowed)
    assert "kms:Decrypt" not in allowed
    # Nothing of the archive bucket, by name or by a pattern that could match it.
    for statement in document["Statement"]:
        for resource in [statement["Resource"]]:
            assert not fnmatch.fnmatchcase(f"{ARCHIVE_A}/inbox/x", resource)
            assert not fnmatch.fnmatchcase(ARCHIVE_A, resource)
            assert resource != "*"
    assert naming.bucket_name("assay-dev", TENANT_A) not in text
    assert str(TENANT_B) not in text and naming.cases_bucket_name("assay-dev", TENANT_B) not in text


def test_only_one_statement_lists_and_it_cannot_list_another_packages_prefix() -> None:
    """The one listing a tenant session makes: of its own package's prefix. The condition
    is an exact match, so no other prefix of the bucket, and not the bucket as a whole."""
    document = policy(StorageAccess.CASE_REMOVE)
    listing = [s for s in document["Statement"] if "s3:ListBucket" in s["Action"]]
    assert len(listing) == 1
    assert listing[0]["Condition"] == {"StringEquals": {"s3:prefix": f"uploads/{PACKAGE}/"}}
    assert f"uploads/{OTHER_PACKAGE}/" not in json.dumps(document)
    # And a session that uploads lists nothing.
    assert "s3:ListBucket" not in json.dumps(policy(StorageAccess.CASE_UPLOAD))


@pytest.mark.parametrize("access", PACKAGE_ACCESS)
def test_each_allows_nothing_the_tenant_roles_template_does_not(access: StorageAccess) -> None:
    template = policies.tenant_role_policy(region="us-east-1", account_id=ACCOUNT)
    template_allows = {
        a
        for s in template["Statement"]
        if s["Effect"] == "Allow"
        for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])
    }
    allowed = {a for s in policy(access)["Statement"] for a in s["Action"]}
    assert allowed <= template_allows
    assert not allowed & set(policies.TENANT_DENIED_ACTIONS)


@pytest.mark.parametrize("access", PACKAGE_ACCESS)
def test_each_fits_the_sts_limit_with_room(access: StorageAccess) -> None:
    text = policies.package_session_policy_json(access, profile(TENANT_A), package_id=PACKAGE)
    # One prefix, whatever the number of files: far under the limit.
    assert len(text) < 400 <= policies.SESSION_POLICY_MAX_CHARS


def test_no_other_access_has_a_package_policy_and_these_two_have_no_other() -> None:
    for access in StorageAccess:
        if access in PACKAGE_ACCESS:
            with pytest.raises(ValueError, match="package_session_policy"):
                policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
        else:
            with pytest.raises(ValueError, match="bound to a package"):
                policies.package_session_policy(access, profile(TENANT_A), package_id=PACKAGE)
    # And since slice 3 the session that removes what was read from a package
    # (tests/unit/test_package_text_removal.py).
    assert set(PACKAGE_ACCESS) == {
        StorageAccess.CASE_UPLOAD,
        StorageAccess.CASE_REMOVE,
        StorageAccess.CASE_TEXT_REMOVE,
    }
    assert not set(PACKAGE_ACCESS) & set(REQUESTABLE_ACCESS)


# --- The resolver --------------------------------------------------------------------------------


def test_a_package_session_is_issued_with_its_package_and_its_policy() -> None:
    subject, _, sts = resolver()
    context = subject.resolve(ask(StorageAccess.CASE_UPLOAD), caller=API)
    assert context.access is StorageAccess.CASE_UPLOAD and context.package_id == PACKAGE
    assert context.cases_bucket == naming.cases_bucket_name("assay-dev", TENANT_A)
    assert context.cases_upload_key(FILE) == f"uploads/{PACKAGE}/{FILE}"
    [call] = sts.calls
    assert json.loads(call["Policy"]) == policy(StorageAccess.CASE_UPLOAD)
    assert call["RoleSessionName"] == f"t-{TENANT_A.hex[:8]}-case_upload"


@pytest.mark.parametrize("access", PACKAGE_ACCESS)
def test_a_package_access_without_a_package_is_refused(access: StorageAccess) -> None:
    subject, reader, sts = resolver()
    caller = CallerGrant(service="api", access=frozenset(PACKAGE_ACCESS))
    with pytest.raises(service.PackageMismatch):
        subject.resolve(ask(access, None), caller=caller)
    assert reader.asked == [] and sts.calls == []


@pytest.mark.parametrize("access", REQUESTABLE_ACCESS)
def test_no_other_access_may_name_a_package(access: StorageAccess) -> None:
    subject, reader, sts = resolver()
    caller = CallerGrant(service="api", access=frozenset(REQUESTABLE_ACCESS))
    with pytest.raises(service.PackageMismatch):
        subject.resolve(ask(access), caller=caller)
    assert reader.asked == [] and sts.calls == []


def test_a_caller_gets_only_the_package_access_its_grant_lists() -> None:
    subject, _, sts = resolver()
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(StorageAccess.CASE_REMOVE), caller=API)
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(StorageAccess.CASE_UPLOAD, source="cases.package-1"), caller=CASES)
    # And nothing of a tenant as a whole.
    for access in REQUESTABLE_ACCESS:
        with pytest.raises(service.AccessNotAllowed):
            subject.resolve(ask(access, None, source="cases.job-1"), caller=CASES)
    assert sts.calls == []


def test_the_reserved_id_is_for_a_caller_limited_to_named_tenants_and_no_other() -> None:
    """The isolation tests' own prefix (`uploads/{reserved}/`): issued to the runner, which
    is limited to the two test tenants, and refused to the API and the cases function."""
    subject, _, sts = resolver()
    reserved = keys.RESERVED_DOCUMENT_ID
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(StorageAccess.CASE_UPLOAD, reserved), caller=API)
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(
            ask(StorageAccess.CASE_REMOVE, reserved, source="cases.package-1"), caller=CASES
        )
    assert sts.calls == []
    context = subject.resolve(
        ask(StorageAccess.CASE_REMOVE, reserved, source="isolation.cases-1"), caller=RUNNER
    )
    [call] = sts.calls
    listing = json.loads(call["Policy"])["Statement"][1]
    assert listing["Condition"] == {"StringEquals": {"s3:prefix": f"uploads/{reserved}/"}}
    assert context.package_id == reserved
    # No file of a package can ever have a key there.
    with pytest.raises(keys.ReservedId):
        context.cases_upload_key(FILE)
    # And the runner is refused for any tenant but its two.
    with pytest.raises(service.TenantNotAllowed):
        subject.resolve(
            ask(StorageAccess.CASE_REMOVE, reserved, tenant=TENANT_B, source="isolation.c-1"),
            caller=RUNNER,
        )


def test_a_context_bound_to_no_package_builds_no_package_key() -> None:
    subject, _, _ = resolver()
    caller = CallerGrant(service="api", access=frozenset({StorageAccess.READ}))
    context = subject.resolve(ask(StorageAccess.READ, None), caller=caller)
    assert context.package_id is None
    with pytest.raises(ValueError, match="bound to no package"):
        context.cases_upload_key(FILE)


# --- Keys ----------------------------------------------------------------------------------------


def test_a_package_files_key_is_two_ids_and_parses_back() -> None:
    key = keys.cases_upload_key(PACKAGE, FILE)
    assert key == f"uploads/{PACKAGE}/{FILE}"
    assert keys.parse_cases_upload_key(key) == (PACKAGE, FILE)
    assert key.startswith(keys.cases_package_prefix(PACKAGE))
    for other in (
        f"uploads/{PACKAGE}",
        f"uploads/{PACKAGE}/",
        f"uploads/{PACKAGE}/{FILE}/x",
        f"uploads/{PACKAGE}/name.pdf",
        f"inbox/{PACKAGE}/{FILE}",
        f"text/{PACKAGE}/{FILE}",
        f"uploads/{str(PACKAGE).upper()}/{FILE}",
        keys.isolation_fixture_cases_key(),
    ):
        assert keys.parse_cases_upload_key(other) is None, other


def test_the_isolation_fixtures_key_is_under_the_reserved_id_and_no_files() -> None:
    reserved = keys.RESERVED_DOCUMENT_ID
    assert keys.isolation_fixture_cases_prefix() == f"uploads/{reserved}/"
    assert keys.isolation_fixture_cases_key() == f"uploads/{reserved}/{reserved}"
    assert keys.cases_session_prefix(reserved) == keys.isolation_fixture_cases_prefix()
    assert keys.cases_session_prefix(PACKAGE) == keys.cases_package_prefix(PACKAGE)
    for build in (keys.cases_package_prefix, lambda p: keys.cases_upload_key(p, FILE)):
        with pytest.raises(keys.ReservedId):
            build(reserved)


# --- The client ----------------------------------------------------------------------------------


def test_a_request_that_names_no_package_is_sent_exactly_as_before() -> None:
    sent: list[bytes] = []

    class Client(TssClient):
        def signed_request(self, path: str, body: bytes) -> Any:
            sent.append(body)
            return None

        def send(self, request: Any) -> dict[str, Any]:
            subject, _, _ = resolver()
            asked = ResolveRequest.model_validate_json(sent[-1])
            caller = CallerGrant(
                service="api", access=frozenset({*REQUESTABLE_ACCESS, *PACKAGE_ACCESS})
            )
            return subject.resolve(asked, caller=caller).to_wire()

    client = Client("https://tss.example.test", region="us-east-1")
    client.resolve(TENANT_A, StorageAccess.READ, "api.job-1")
    assert json.loads(sent[-1]) == {
        "tenant_id": str(TENANT_A),
        "access": "read",
        "source_identity": "api.job-1",
    }
    context = client.resolve(
        TENANT_A, StorageAccess.CASE_UPLOAD, "api.package-1", package_id=PACKAGE
    )
    assert json.loads(sent[-1])["package_id"] == str(PACKAGE)
    assert isinstance(context, StorageContext) and context.package_id == PACKAGE
