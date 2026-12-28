"""An access of a caller that is issued for named tenants only (owner, 2026-12-22).

The isolation runner may ask the storage service for a `vector_cleanup` session, which can
remove any vector of a tenant's index, **for the two isolation test tenants and for no
other**. The storage service holds that, not the runner: the limit is in the caller's own
entry of `TSS_CALLERS`, read from the signing IAM role, never from the request.

With a fake database reader and a fake STS, as `test_tss_service.py`.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, cast

import pytest
import yaml  # type: ignore[import-untyped]

from assay_infra import config as infra_config
from assay_infra import tss as infra_tss
from assay_tss import service
from assay_tss.models import REQUESTABLE_ACCESS, StorageAccess
from assay_tss.service import CallerGrant, parse_callers
from tests.unit.test_tss_service import TENANT_A, TENANT_B, profile, request, resolver

REPO_ROOT = Path(__file__).resolve().parents[2]
# A third tenant, with storage of its own: a real business tenant beside the two test tenants.
TENANT_C = uuid.UUID("cccccccc-0000-4000-8000-000000000003")
CLEANUP = StorageAccess.VECTOR_CLEANUP
RUNNER_ACCESS = frozenset(
    {
        StorageAccess.PIPELINE,
        StorageAccess.READ,
        StorageAccess.UPLOAD,
        StorageAccess.CHAT,
        CLEANUP,
    }
)
# The isolation runner as the program grants it: every access, each for the two test
# tenants only (owner, 2026-12-22).
RUNNER = CallerGrant(
    service="isolation",
    access=RUNNER_ACCESS,
    tenants={access: frozenset({TENANT_A, TENANT_B}) for access in RUNNER_ACCESS},
)
# A caller limited in one access only: the mechanism is by access.
ONE_LIMIT = CallerGrant(
    service="isolation",
    access=RUNNER_ACCESS,
    tenants={CLEANUP: frozenset({TENANT_A, TENANT_B})},
)
SWEEPER = CallerGrant(service="sweeper", access=frozenset({StorageAccess.PIPELINE, CLEANUP}))


def ask(tenant: uuid.UUID, access: StorageAccess, source: str = "isolation.probe") -> Any:
    return request(tenant_id=tenant, access=access, source=source)


# --- The storage service ------------------------------------------------------------------------


@pytest.mark.parametrize("tenant", [TENANT_A, TENANT_B])
def test_the_runner_is_issued_a_cleanup_session_for_each_test_tenant(tenant: uuid.UUID) -> None:
    subject, _, sts = resolver(profile(TENANT_A), profile(TENANT_B), profile(TENANT_C))
    context = subject.resolve(ask(tenant, CLEANUP), caller=RUNNER)
    assert (context.tenant_id, context.access) == (tenant, CLEANUP)
    assert len(sts.calls) == 1


def test_the_runner_is_refused_a_cleanup_session_for_another_tenant_that_exists() -> None:
    """The owner's condition. The third tenant has storage, and the runner may ask for
    this access: the limit alone refuses, before the tenant is looked up and before any
    role is assumed."""
    subject, reader, sts = resolver(profile(TENANT_A), profile(TENANT_B), profile(TENANT_C))
    with pytest.raises(service.TenantNotAllowed) as refused:
        subject.resolve(ask(TENANT_C, CLEANUP), caller=RUNNER)
    assert (refused.value.status, refused.value.code) == (403, "tenant_not_allowed")
    assert reader.asked == [] and sts.calls == []
    # Its message names no tenant.
    assert str(TENANT_C) not in str(refused.value)


def test_a_tenant_that_does_not_exist_is_refused_the_same_way() -> None:
    """So the refusal does not say whether a tenant exists, and the isolation run, which
    knows no third tenant's ID, tries the same refusal with an ID that is no tenant's."""
    subject, reader, sts = resolver(profile(TENANT_A), profile(TENANT_B))
    for _ in range(5):
        with pytest.raises(service.TenantNotAllowed):
            subject.resolve(ask(uuid.uuid4(), CLEANUP), caller=RUNNER)
    assert reader.asked == [] and sts.calls == []


@pytest.mark.parametrize("access", sorted(RUNNER_ACCESS - {CLEANUP}))
def test_the_limit_is_of_the_one_access_it_names(access: StorageAccess) -> None:
    """The mechanism is by access: a caller limited in `vector_cleanup` alone is issued
    its other accesses for any tenant. (The runner itself is limited in all five.)"""
    subject, reader, _ = resolver(profile(TENANT_A), profile(TENANT_B), profile(TENANT_C))
    context = subject.resolve(ask(TENANT_C, access), caller=ONE_LIMIT)
    assert (context.tenant_id, context.access) == (TENANT_C, access)
    assert reader.asked == [TENANT_C]


@pytest.mark.parametrize("access", sorted(RUNNER_ACCESS))
def test_the_runner_is_refused_every_access_for_another_tenant(access: StorageAccess) -> None:
    """Owner, 2026-12-22: all five of the runner's accesses, for a third tenant that has
    storage. Refused by the limit, before the tenant is looked up or a role assumed."""
    subject, reader, sts = resolver(profile(TENANT_A), profile(TENANT_B), profile(TENANT_C))
    with pytest.raises(service.TenantNotAllowed):
        subject.resolve(ask(TENANT_C, access), caller=RUNNER)
    assert reader.asked == [] and sts.calls == []
    # And for each test tenant it is issued.
    for tenant in (TENANT_A, TENANT_B):
        assert subject.resolve(ask(tenant, access), caller=RUNNER).tenant_id == tenant


def test_a_caller_with_no_limit_is_issued_the_access_for_any_tenant() -> None:
    """The sweeper: it removes stale vectors for every tenant that has them."""
    assert SWEEPER.tenants == {}
    subject, _, _ = resolver(profile(TENANT_A), profile(TENANT_C))
    for tenant in (TENANT_A, TENANT_C):
        got = subject.resolve(ask(tenant, CLEANUP, "sweeper.stale-1"), caller=SWEEPER)
        assert got.tenant_id == tenant


def test_an_empty_limit_is_for_no_tenant_never_for_any() -> None:
    nobody = CallerGrant(service="isolation", access=RUNNER_ACCESS, tenants={CLEANUP: frozenset()})
    subject, reader, sts = resolver(profile(TENANT_A))
    with pytest.raises(service.TenantNotAllowed):
        subject.resolve(ask(TENANT_A, CLEANUP), caller=nobody)
    assert reader.asked == [] and sts.calls == []


def test_an_access_the_caller_does_not_have_is_refused_as_before_whatever_the_tenant() -> None:
    narrow = CallerGrant(service="isolation", access=frozenset({StorageAccess.READ}))
    subject, _, _ = resolver(profile(TENANT_A))
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(TENANT_A, CLEANUP), caller=narrow)


# --- `TSS_CALLERS` -------------------------------------------------------------------------------


def entry(**changes: Any) -> str:
    grant: dict[str, Any] = {"service": "isolation", "access": ["read", "vector_cleanup"]}
    return json.dumps({"runner-role": grant | changes})


def test_an_entry_without_a_limit_reads_as_it_always_did() -> None:
    [grant] = parse_callers(entry()).values()
    assert grant == CallerGrant(
        service="isolation", access=frozenset({StorageAccess.READ, CLEANUP})
    )
    assert grant.tenants == {}


def test_an_entrys_limit_is_read_as_tenant_ids_for_that_access() -> None:
    [grant] = parse_callers(
        entry(tenants={"vector_cleanup": [str(TENANT_A), str(TENANT_B)]})
    ).values()
    assert grant.tenants == {CLEANUP: frozenset({TENANT_A, TENANT_B})}
    [nobody] = parse_callers(entry(tenants={"vector_cleanup": []})).values()
    assert nobody.tenants == {CLEANUP: frozenset()}


@pytest.mark.parametrize(
    "tenants",
    [
        [str(TENANT_A)],  # not a map from an access
        "vector_cleanup",
        {"vector_cleanup": str(TENANT_A)},  # not a list
        {"vector_cleanup": [1, 2]},
        {"vector_cleanup": ["not-a-tenant-id"]},
        {"pipeline": [str(TENANT_A)]},  # an access the entry does not have
        {"cleanup": [str(TENANT_A)]},  # no such access
        None,
    ],
)
def test_a_limit_that_is_not_well_formed_is_refused_and_never_read_as_none(tenants: Any) -> None:
    with pytest.raises(ValueError):
        parse_callers(entry(tenants=tenants))


def test_an_entry_still_takes_no_other_key_and_the_worker_no_limit() -> None:
    with pytest.raises(ValueError):
        parse_callers(entry(tenant="x"))
    with pytest.raises(ValueError):
        parse_callers(
            json.dumps(
                {
                    "w": {
                        "service": "worker",
                        "access": ["worker"],
                        "tenants": {"worker": [str(TENANT_A)]},
                    }
                }
            )
        )


# --- What the program hands the storage function ------------------------------------------


def infra_caller(**kwargs: Any) -> infra_tss.TssCaller:
    return infra_tss.TssCaller(role=cast(Any, None), **kwargs)


def test_only_an_entry_with_a_limit_carries_it_and_the_service_reads_it_back() -> None:
    ids = (str(TENANT_B), str(TENANT_A))
    callers = {
        "sweeper": infra_caller(access=("pipeline", "vector_cleanup")),
        "isolation": infra_caller(
            access=("pipeline", "read", "upload", "chat", "vector_cleanup"),
            tenants={"vector_cleanup": ids},
        ),
    }
    infra_tss.check_callers(callers)
    written = infra_tss.caller_grants(
        {"sweeper": "sweeper-role", "isolation": "runner-role"}, callers
    )
    document = json.loads(written)
    assert document["sweeper-role"] == {
        "service": "sweeper",
        "access": ["pipeline", "vector_cleanup"],
    }
    assert document["runner-role"]["tenants"] == {
        "vector_cleanup": sorted([str(TENANT_A), str(TENANT_B)])
    }
    read = parse_callers(written)
    assert read["runner-role"] == ONE_LIMIT
    assert read["sweeper-role"] == SWEEPER


def test_a_limit_on_an_access_the_caller_lacks_stops_the_program() -> None:
    with pytest.raises(ValueError, match="tenant limit"):
        infra_tss.check_callers(
            {"isolation": infra_caller(access=("read",), tenants={"vector_cleanup": ()})}
        )


def test_a_runner_with_no_test_tenants_configured_gets_the_access_for_no_tenant() -> None:
    """A stack that deploys the runner before its test tenants exist: the limit is written
    as an empty list, which the service reads as "for no tenant"."""
    callers = {
        "isolation": infra_caller(access=("read", "vector_cleanup"), tenants={"vector_cleanup": ()})
    }
    # An empty limit is still a limit: the key is written.
    written = json.loads(infra_tss.caller_grants({"isolation": "runner-role"}, callers))
    assert written["runner-role"].get("tenants") == {"vector_cleanup": []}


# --- Stack config -------------------------------------------------------------------------------


def test_the_stacks_test_tenants_are_read_in_one_written_form() -> None:
    upper = str(TENANT_A).upper()
    assert infra_config.isolation_tenant_ids(f" {upper} , {TENANT_B} ") == (
        str(TENANT_A),
        str(TENANT_B),
    )
    assert infra_config.isolation_tenant_ids(None) == ()
    assert infra_config.isolation_tenant_ids("  ") == ()
    with pytest.raises(ValueError, match="isolationTenantIds"):
        infra_config.isolation_tenant_ids("not-an-id,also-not")


def test_the_dev_stack_names_two_test_tenants_and_the_program_limits_the_runner_to_them() -> None:
    stack = yaml.safe_load((REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text("utf-8"))
    ids = infra_config.isolation_tenant_ids(stack["config"]["assay-platform:isolationTenantIds"])
    assert len(ids) == 2 and ids[0] != ids[1]
    program = (REPO_ROOT / "infra" / "__main__.py").read_text("utf-8")
    # Every access of the runner, each for the stack's two test tenants (owner,
    # 2026-12-22; until then `vector_cleanup` alone).
    assert (
        "tenants={access: config.tenancy.isolation_tenant_ids for access in RUNNER_ACCESS}"
        in program
    )
    # And since temporary packages (2026-12-27) the two accesses bound to a package.
    start = program.index("RUNNER_ACCESS = (")
    names = [
        line.strip().strip('",')
        for line in program[start : program.index(")\n", start)].splitlines()[1:]
        if line.strip().startswith('"')
    ]
    assert names == [
        "pipeline",
        "read",
        "upload",
        "chat",
        "vector_cleanup",
        "case_upload",
        "case_remove",
        # Slice 3: the removal of what was read from a package.
        "case_text_remove",
        # The API's three for a draft package (2026-12-28).
        "case_text_read",
        "case_commentary",
        "case_summary",
        # The two that remove such a record (2026-12-28).
        "case_commentary_remove",
        "case_summary_remove",
    ]
    assert "access=RUNNER_ACCESS," in program
    # The runner is the one caller the program limits, and the one caller besides the
    # sweeper that may ask for `vector_cleanup`.
    assert program.count("tenants=") == 1
    assert program.count('"vector_cleanup"') == 2


def test_the_limit_is_of_an_access_a_caller_may_ask_for_by_name() -> None:
    assert CLEANUP in REQUESTABLE_ACCESS
