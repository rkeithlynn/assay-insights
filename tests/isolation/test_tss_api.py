"""The TSS's private API refuses what it should (BUILD_SPEC.md section 6, rule 2)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid

import pytest

from assay_tss.client import TssClient, TssRequestError
from assay_tss.models import StorageAccess
from tests.isolation.conftest import Env


def test_unsigned_request_is_refused(env: Env) -> None:
    body = json.dumps(
        {
            "tenant_id": str(env.tenant_a),
            "access": StorageAccess.READ.value,
            "source_identity": f"{env.service}.probe",
        }
    ).encode()
    assert env.tss_endpoint.startswith("https://")
    request = urllib.request.Request(  # noqa: S310
        f"{env.tss_endpoint}/resolve",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as raised:
        urllib.request.urlopen(request, timeout=20)  # noqa: S310
    assert raised.value.code == 403


@pytest.mark.parametrize(
    "access",
    [
        StorageAccess.READ,
        StorageAccess.UPLOAD,
        StorageAccess.PIPELINE,
        StorageAccess.CHAT,
        StorageAccess.VECTOR_CLEANUP,
    ],
)
def test_the_runner_gets_no_context_for_a_tenant_that_is_not_a_test_tenant(
    env: Env, tss: TssClient, access: StorageAccess
) -> None:
    """Every access this role may ask for is issued for the two isolation test tenants and
    for no other (owner, 2026-12-22). The storage service refuses by that limit's own
    code, before it looks any tenant up. Until 2026-12-22 this test asked for `read` for
    a tenant ID that is no tenant's and was answered 404, `no_storage_for_tenant`: only
    the run's own event kept this role to its two tenants. The unit tests hold that
    answer for a caller with no limit."""
    with pytest.raises(TssRequestError) as raised:
        tss.resolve(uuid.uuid4(), access, f"{env.service}.probe")
    assert (raised.value.status, raised.value.code) == (403, "tenant_not_allowed")


def test_the_runner_is_refused_a_cleanup_session_for_any_tenant_but_the_two_test_tenants(
    env: Env, tss: TssClient
) -> None:
    """This role may ask for `vector_cleanup` for the two isolation test tenants and for no
    other (owner, 2026-12-22). The storage service refuses by that limit's own code, before
    it looks any tenant up. This Lambda knows no third tenant's ID, so the ID is one that is no
    tenant's; the limit does not ask whether a tenant exists (a unit test holds that with
    a third tenant's storage row in place)."""
    for _ in range(3):
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(uuid.uuid4(), StorageAccess.VECTOR_CLEANUP, f"{env.service}.probe")
        assert (raised.value.status, raised.value.code) == (403, "tenant_not_allowed")
    # The positive control: for a test tenant it is issued.
    for tenant in (env.tenant_a, env.tenant_b):
        issued = tss.resolve(tenant, StorageAccess.VECTOR_CLEANUP, f"{env.service}.probe")
        assert issued.access is StorageAccess.VECTOR_CLEANUP and issued.tenant_id == tenant


def test_caller_cannot_use_another_services_name(env: Env, tss: TssClient) -> None:
    """The service part of the source identity comes from the caller's IAM role."""
    with pytest.raises(TssRequestError) as raised:
        tss.resolve(env.tenant_a, StorageAccess.READ, "api.probe")
    assert (raised.value.status, raised.value.code) == (403, "source_identity_mismatch")


def test_unknown_route_is_refused(env: Env, tss: TssClient) -> None:
    with pytest.raises(TssRequestError) as raised:
        tss.send(tss.signed_request("/provision", b"{}"))
    assert raised.value.status in {403, 404}


def test_the_workers_route_refuses_every_other_caller(env: Env, tss: TssClient) -> None:
    """`/resolve-worker` serves the pipeline's worker task only (owner condition b, build
    step 6). This Lambda's role is not it: API Gateway refuses the request before the service
    sees it, because the role's policy and the API's policy name only `/resolve` for it.
    The worker's own side is tried by its probe (`assay_workers.worker.probe`)."""
    with pytest.raises(TssRequestError) as raised:
        tss.resolve_worker(uuid.uuid4(), 1, "A" * 43)
    assert raised.value.status == 403
    assert raised.value.code != "worker_grant_refused"  # it never reached a grant lookup


def test_a_packages_read_cannot_be_asked_for_by_name(env: Env, tss: TssClient) -> None:
    """No caller of `/resolve` is issued the session that reads a draft package's files
    (temporary packages, slice 3): it is issued only on the worker's route, against a
    package grant of a ready package. With a package named or without, for a tenant this
    runner may otherwise ask anything for."""
    for package_id in (None, uuid.uuid4()):
        with pytest.raises(TssRequestError) as raised:
            tss.resolve(
                env.tenant_a,
                StorageAccess.CASE_READ,
                f"{env.service}.probe",
                package_id=package_id,
            )
        assert (raised.value.status, raised.value.code) == (403, "access_not_allowed")


def test_the_workers_route_reads_no_package_for_another_caller(env: Env, tss: TssClient) -> None:
    """A package's read is asked for on `/resolve-worker`, which serves the pipeline's
    worker task only: this Lambda's role is refused by API Gateway before the service
    sees the request, as for a document's attempt. The worker's own side is tried by its
    probe."""
    with pytest.raises(TssRequestError) as raised:
        tss.resolve_package_worker(uuid.uuid4(), "A" * 43)
    assert raised.value.status == 403
    assert raised.value.code != "package_grant_refused"  # it never reached a grant lookup


def test_worker_access_cannot_be_asked_for_by_name(env: Env, tss: TssClient) -> None:
    """No caller of `/resolve` is issued the worker's access, for any tenant."""
    with pytest.raises(TssRequestError) as raised:
        tss.resolve(env.tenant_a, StorageAccess.WORKER, f"{env.service}.probe")
    assert (raised.value.status, raised.value.code) == (403, "access_not_allowed")
