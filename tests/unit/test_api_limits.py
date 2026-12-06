"""The tenant page limit through the API (owner, 2026-11-28), against a real PostgreSQL 17.

Uses the same database and app as test_api_step5.py (its `world` fixture). The role matrix in
test_api_audit_models.py covers who may call each of the four routes; these tests cover what
the routes do.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from tests.unit.pgtest import requires_db
from tests.unit.test_api_step5 import World, req, world

pytestmark = requires_db
__all__ = ["world"]  # the fixture, re-used

PLATFORM_CEILING = 1000  # what the fixture's app was given as `textMaxPages`


def limits(w: World, tenant: uuid.UUID) -> tuple[int, int]:
    with psycopg.connect(w.url) as conn:
        row = conn.execute(
            "SELECT max_pages, max_pages_ceiling FROM assay.tenants WHERE id = %s", (tenant,)
        ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1])


def limit_audits(w: World, tenant: uuid.UUID) -> list[tuple[Any, ...]]:
    with psycopg.connect(w.url) as conn:
        return conn.execute(
            "SELECT actor_email, actor_role, category, action, detail, target_id, ip_address::text "
            "FROM assay.audit_log WHERE tenant_id = %s AND action = 'limits_changed' ORDER BY at",
            (tenant,),
        ).fetchall()


@pytest.fixture(autouse=True)
def defaults(world: World) -> Iterator[None]:
    """Every tenant at the defaults before each test, and its limit audit rows counted from
    there: the fixture's database is shared by the whole session."""
    with psycopg.connect(world.url) as conn:
        conn.execute("UPDATE assay.tenants SET max_pages = 100, max_pages_ceiling = 250")
    yield
    with psycopg.connect(world.url) as conn:
        conn.execute("UPDATE assay.tenants SET max_pages = 100, max_pages_ceiling = 250")


# --- The tenant admin ---------------------------------------------------------------------------


def test_a_tenant_admin_reads_and_changes_its_own_limit_with_one_audit_row(world: World) -> None:
    before = len(limit_audits(world, world.a))
    assert req(world, "GET", "/api/settings/limits", "a-admin").json() == {
        "max_pages": 100,
        "max_pages_ceiling": 250,
    }
    response = req(world, "PUT", "/api/settings/limits", "a-admin", json={"max_pages": 180})
    assert (response.status_code, response.json()) == (
        200,
        {"max_pages": 180, "max_pages_ceiling": 250},
    )
    assert limits(world, world.a) == (180, 250)
    # The other tenant is untouched.
    assert limits(world, world.b) == (100, 250)
    rows = limit_audits(world, world.a)[before:]
    assert len(rows) == 1
    email, role, category, action, detail, target, ip = rows[0]
    assert (role, category, action, target) == (
        "tenant-admin",
        "tenant",
        "limits_changed",
        str(world.a),
    )
    assert email and ip
    assert detail == {"setting": "max_pages", "before": 100, "after": 180}


def test_saving_the_same_value_changes_nothing_and_writes_no_audit_row(world: World) -> None:
    before = len(limit_audits(world, world.a))
    response = req(world, "PUT", "/api/settings/limits", "a-admin", json={"max_pages": 100})
    assert response.status_code == 200
    assert len(limit_audits(world, world.a)) == before


@pytest.mark.parametrize("pages", [251, 1000, 2_147_483_647])
def test_a_tenant_admin_cannot_go_over_the_ceiling(world: World, pages: int) -> None:
    before = len(limit_audits(world, world.a))
    response = req(world, "PUT", "/api/settings/limits", "a-admin", json={"max_pages": pages})
    assert (response.status_code, response.json()["detail"]) == (409, "page_limit_over_ceiling")
    assert limits(world, world.a) == (100, 250)
    assert len(limit_audits(world, world.a)) == before


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"max_pages": 0},
        {"max_pages": -3},
        {"max_pages": "many"},
        {"max_pages": 12.5},
        {"max_pages": 2_147_483_648},
        # A tenant admin cannot name the ceiling, or anything else.
        {"max_pages": 100, "max_pages_ceiling": 1000},
        {"max_pages": 100, "tenant_id": "00000000-0000-4000-8000-000000000000"},
    ],
)
def test_a_limit_that_is_not_a_whole_number_of_at_least_one_is_refused(
    world: World, body: dict[str, Any]
) -> None:
    response = req(world, "PUT", "/api/settings/limits", "a-admin", json=body)
    assert response.status_code == 422
    assert limits(world, world.a) == (100, 250)


def test_a_tenants_limit_is_its_own_whatever_the_request_says(world: World) -> None:
    """The tenant comes from the token alone. Tenant B's admin changes tenant B's."""
    assert (
        req(world, "PUT", "/api/settings/limits", "b-admin", json={"max_pages": 7}).status_code
        == 200
    )
    assert limits(world, world.b) == (7, 250)
    assert limits(world, world.a) == (100, 250)
    assert req(world, "GET", "/api/settings/limits", "a-admin").json()["max_pages"] == 100


# --- The master roles ---------------------------------------------------------------------------


def test_both_master_roles_read_a_tenants_limits_and_the_platforms_ceiling(world: World) -> None:
    for sub in ("m-admin", "m-user"):
        response = req(world, "GET", f"/api/admin/tenants/{world.a}/limits", sub)
        assert (response.status_code, response.json()) == (
            200,
            {"max_pages": 100, "max_pages_ceiling": 250, "platform_ceiling": PLATFORM_CEILING},
        )


def test_the_master_admin_raises_a_tenants_ceiling_and_the_tenant_may_then_go_up_to_it(
    world: World,
) -> None:
    before = len(limit_audits(world, world.a))
    path = f"/api/admin/tenants/{world.a}/limits"
    response = req(world, "PUT", path, "m-admin", json={"max_pages_ceiling": 1000})
    assert (response.status_code, response.json()) == (
        200,
        {"max_pages": 100, "max_pages_ceiling": 1000, "platform_ceiling": PLATFORM_CEILING},
    )
    assert limits(world, world.a) == (100, 1000)
    # Raising the ceiling does not move the tenant's own value: one audit row, the ceiling's.
    rows = limit_audits(world, world.a)[before:]
    assert [(r[1], r[4]) for r in rows] == [
        ("master-admin", {"setting": "max_pages_ceiling", "before": 250, "after": 1000})
    ]
    assert (
        req(world, "PUT", "/api/settings/limits", "a-admin", json={"max_pages": 1000}).status_code
        == 200
    )
    assert limits(world, world.a) == (1000, 1000)


def test_lowering_the_ceiling_lowers_the_tenants_limit_with_it_and_audits_both(
    world: World,
) -> None:
    before = len(limit_audits(world, world.a))
    path = f"/api/admin/tenants/{world.a}/limits"
    response = req(world, "PUT", path, "m-admin", json={"max_pages_ceiling": 40})
    assert (response.status_code, response.json()) == (
        200,
        {"max_pages": 40, "max_pages_ceiling": 40, "platform_ceiling": PLATFORM_CEILING},
    )
    assert limits(world, world.a) == (40, 40)
    rows = limit_audits(world, world.a)[before:]
    assert [(r[1], r[4]) for r in rows] == [
        ("master-admin", {"setting": "max_pages_ceiling", "before": 250, "after": 40}),
        (
            "master-admin",
            {
                "setting": "max_pages",
                "before": 100,
                "after": 40,
                "reason": "the ceiling was lowered below the tenant's limit",
            },
        ),
    ]
    # A ceiling lowered to a value still above the tenant's own leaves that value alone.
    more = len(limit_audits(world, world.b))
    assert (
        req(
            world,
            "PUT",
            f"/api/admin/tenants/{world.b}/limits",
            "m-admin",
            json={"max_pages_ceiling": 150},
        ).json()["max_pages"]
        == 100
    )
    assert len(limit_audits(world, world.b)) == more + 1


@pytest.mark.parametrize("ceiling", [PLATFORM_CEILING + 1, 5000, 2_147_483_647])
def test_no_tenants_ceiling_may_pass_the_platforms(world: World, ceiling: int) -> None:
    before = len(limit_audits(world, world.a))
    response = req(
        world,
        "PUT",
        f"/api/admin/tenants/{world.a}/limits",
        "m-admin",
        json={"max_pages_ceiling": ceiling},
    )
    assert (response.status_code, response.json()["detail"]) == (409, "page_ceiling_over_platform")
    assert limits(world, world.a) == (100, 250)
    assert len(limit_audits(world, world.a)) == before


@pytest.mark.parametrize(
    "body", [{}, {"max_pages_ceiling": 0}, {"max_pages_ceiling": "x"}, {"max_pages": 5}]
)
def test_a_ceiling_that_is_not_a_whole_number_of_at_least_one_is_refused(
    world: World, body: dict[str, Any]
) -> None:
    response = req(world, "PUT", f"/api/admin/tenants/{world.a}/limits", "m-admin", json=body)
    assert response.status_code == 422
    assert limits(world, world.a) == (100, 250)


def test_the_platform_tenant_and_an_unknown_tenant_have_no_limits_to_set(world: World) -> None:
    for tenant in (world.platform, uuid.uuid4()):
        path = f"/api/admin/tenants/{tenant}/limits"
        assert req(world, "GET", path, "m-admin").status_code == 404
        response = req(world, "PUT", path, "m-admin", json={"max_pages_ceiling": 10})
        assert (response.status_code, response.json()["detail"]) == (404, "tenant_not_found")


def test_the_master_user_reads_and_never_changes(world: World) -> None:
    before = len(limit_audits(world, world.a))
    response = req(
        world,
        "PUT",
        f"/api/admin/tenants/{world.a}/limits",
        "m-user",
        json={"max_pages_ceiling": 900},
    )
    assert (response.status_code, response.json()["detail"]) == (403, "forbidden")
    assert limits(world, world.a) == (100, 250)
    assert len(limit_audits(world, world.a)) == before
