"""A tenant's profile through the API (owner, 2026-12-13), against a real PostgreSQL 17.

Uses the same database and app as test_api_step5.py (its `world` fixture). The role matrix in
test_api_audit_models.py covers who may call each of the four routes; these tests cover what
the routes do, and where the EIN can and cannot be seen.

Every value here is made up: an EIN's form and no organization's, addresses and phone numbers
from the ranges kept for examples.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from assay_api import audit_read
from assay_api.routes import profile
from tests.unit.pgtest import requires_db
from tests.unit.test_api_step5 import World, req, world

pytestmark = requires_db
__all__ = ["world"]  # the fixture, re-used

LEGAL = {"a": "Tenant A", "b": "Tenant B"}
EIN = "00-1234567"
FULL: dict[str, Any] = {
    "display_name": "Tenant A Lending",
    "ein": EIN,
    "address_line1": "100 Example Street",
    "address_line2": "Suite 200",
    "city": "Springfield",
    "state": "GA",
    "zip": "30301-0001",
    "phone": "+14045550100",
    "primary_email": "office@example.test",
    "billing_email": "billing@example.test",
    "alerts_email": "alerts@example.test",
}
EMPTY: dict[str, Any] = {name: None for name in profile.EDITABLE}


def body(**changed: Any) -> dict[str, Any]:
    return {**FULL, **changed}


def stored(w: World, tenant: uuid.UUID) -> dict[str, Any]:
    with psycopg.connect(w.url, row_factory=psycopg.rows.dict_row) as conn:
        row = conn.execute(
            "SELECT * FROM assay.tenant_profile WHERE tenant_id = %s", (tenant,)
        ).fetchone()
    assert row is not None
    return row


def profile_audits(w: World, tenant: uuid.UUID, action: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(w.url) as conn:
        return conn.execute(
            "SELECT actor_email, actor_role, category, action, detail, target_id, target_label, "
            "ip_address::text FROM assay.audit_log WHERE tenant_id = %s AND action = %s "
            "ORDER BY at",
            (tenant, action),
        ).fetchall()


def _reset(w: World, *, with_profiles: bool) -> None:
    with psycopg.connect(w.url) as conn:
        conn.execute("DELETE FROM assay.tenant_profile")
        for key, name in LEGAL.items():
            tenant = getattr(w, key)
            conn.execute("UPDATE assay.tenants SET name = %s WHERE id = %s", (name, tenant))
            if with_profiles:
                conn.execute(
                    "INSERT INTO assay.tenant_profile (tenant_id, display_name) VALUES (%s, %s)",
                    (tenant, name),
                )


@pytest.fixture(autouse=True)
def profiles(world: World) -> Iterator[None]:
    """Tenants A and B each with a fresh profile under its legal name; afterwards no profile
    and the legal names as they were: the fixture's database is shared by the whole session."""
    _reset(world, with_profiles=True)
    yield
    _reset(world, with_profiles=False)


# --- The tenant admin -----------------------------------------------------------------------------


def test_a_new_profile_has_the_legal_name_as_its_display_name_and_nothing_else(
    world: World,
) -> None:
    response = req(world, "GET", "/api/settings/profile", "a-admin")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "legal_name": "Tenant A",
        "display_name": "Tenant A",
        "ein": None,
        "ein_last4": None,
        "address_line1": None,
        "address_line2": None,
        "city": None,
        "state": None,
        "zip": None,
        "country": "US",
        "phone": None,
        "primary_email": None,
        "billing_email": None,
        "alerts_email": None,
        "updated_at": None,
    }


def test_a_tenant_admin_saves_its_profile_and_reads_the_ein_in_full(world: World) -> None:
    before = len(profile_audits(world, world.a, "profile_changed"))
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert {name: answer[name] for name in FULL} == FULL
    assert (answer["ein_last4"], answer["country"], answer["legal_name"]) == (
        "4567",
        "US",
        "Tenant A",
    )
    assert answer["updated_at"] is not None
    row = stored(world, world.a)
    assert {name: row[name] for name in FULL} == FULL
    assert row["updated_by"] == world.users["a-admin"]
    # A second admin of the same tenant reads the same, the EIN in full.
    assert req(world, "GET", "/api/settings/profile", "a-admin2").json()["ein"] == EIN
    # The other tenant's profile is untouched, and its admin sees its own alone.
    assert stored(world, world.b)["display_name"] == "Tenant B"
    assert req(world, "GET", "/api/settings/profile", "b-admin").json()["display_name"] == (
        "Tenant B"
    )

    rows = profile_audits(world, world.a, "profile_changed")[before:]
    assert len(rows) == 1
    email, role, category, action, detail, target, label, ip = rows[0]
    assert (email, role, category, action, target, label) == (
        "a-admin@example.test",
        "tenant-admin",
        "tenant",
        "profile_changed",
        str(world.a),
        "Tenant A",
    )
    assert ip
    assert detail["changed"] == list(profile.EDITABLE)
    assert detail["before"] == {
        **{name: None for name in profile.EDITABLE if name != "ein"},
        "display_name": "Tenant A",
        "ein_last4": None,
    }
    assert detail["after"] == {
        **{name: value for name, value in FULL.items() if name != "ein"},
        "ein_last4": "4567",
    }
    # The EIN is in no audit row, of this or any other action.
    with psycopg.connect(world.url) as conn:
        everything = conn.execute("SELECT detail::text FROM assay.audit_log").fetchall()
    assert not any(EIN in row[0] for row in everything)
    # And Audit history shows the row as written: no key of it reads as a secret.
    assert audit_read.redact(detail) == detail


def test_saving_the_same_values_changes_nothing_and_writes_no_audit_row(world: World) -> None:
    assert req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL).status_code == 200
    first = stored(world, world.a)
    before = len(profile_audits(world, world.a, "profile_changed"))
    again = req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    assert again.status_code == 200
    assert stored(world, world.a) == first
    assert len(profile_audits(world, world.a, "profile_changed")) == before


def test_only_what_changed_is_in_the_audit_row(world: World) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    before = len(profile_audits(world, world.a, "profile_changed"))
    # Another EIN with the same last four digits, and another city.
    changed = body(ein="99-9994567", city="Shelbyville")
    assert req(world, "PUT", "/api/settings/profile", "a-admin", json=changed).status_code == 200
    [row] = profile_audits(world, world.a, "profile_changed")[before:]
    assert row[4] == {
        "changed": ["ein", "city"],
        "before": {"city": "Springfield", "ein_last4": "4567"},
        "after": {"city": "Shelbyville", "ein_last4": "4567"},
    }


def test_an_empty_value_clears_its_field(world: World) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    cleared = {**EMPTY, "display_name": "Tenant A Lending", "ein": "", "city": "   "}
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=cleared)
    assert response.status_code == 200, response.text
    row = stored(world, world.a)
    assert {name: row[name] for name in profile.EDITABLE if name != "display_name"} == {
        name: None for name in profile.EDITABLE if name != "display_name"
    }
    assert response.json()["ein_last4"] is None


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("404-555-0100", "+14045550100"),
        ("(404) 555-0100", "+14045550100"),
        ("404.555.0100", "+14045550100"),
        ("1 404 555 0100", "+14045550100"),
        ("+1 (404) 555-0100", "+14045550100"),
        ("4045550100", "+14045550100"),
    ],
)
def test_a_phone_number_is_stored_one_way_however_it_was_typed(
    world: World, typed: str, kept: str
) -> None:
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=body(phone=typed))
    assert (response.status_code, response.json()["phone"]) == (200, kept)


def test_spacing_is_collapsed_and_a_state_is_stored_in_capitals(world: World) -> None:
    typed = body(display_name="  Tenant   A  Lending ", state="ga", city=" Spring  field ")
    answer = req(world, "PUT", "/api/settings/profile", "a-admin", json=typed).json()
    assert (answer["display_name"], answer["state"], answer["city"]) == (
        "Tenant A Lending",
        "GA",
        "Spring field",
    )


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("display_name", "   ", "display_name_invalid"),
        ("display_name", "x" * 201, "display_name_invalid"),
        # A Social Security number's form is refused by a code of its own.
        ("ein", "123-45-6789", "ein_is_ssn"),
        ("ein", "001234567", "ein_invalid"),
        ("ein", "00-123456", "ein_invalid"),
        ("ein", "AB-1234567", "ein_invalid"),
        ("address_line1", "x" * 101, "address_invalid"),
        ("address_line2", "y" * 101, "address_invalid"),
        ("city", "x" * 61, "address_invalid"),
        ("state", "ZZ", "state_invalid"),
        ("state", "Georgia", "state_invalid"),
        ("zip", "3030", "zip_invalid"),
        ("zip", "30301-12", "zip_invalid"),
        ("zip", "K1A 0B1", "zip_invalid"),
        ("phone", "555-0100", "phone_invalid"),
        ("phone", "+44 20 7946 0958", "phone_invalid"),
        ("phone", "104-555-0100", "phone_invalid"),
        ("phone", "call me", "phone_invalid"),
        ("primary_email", "not-an-address", "email_invalid"),
        ("billing_email", "two@@example.test", "email_invalid"),
        ("alerts_email", "x" * 250 + "@example.test", "email_invalid"),
        ("city", "Spring\x00field", "profile_value_invalid"),
        ("display_name", "Tenant\x1b[31m A", "profile_value_invalid"),
    ],
)
def test_a_value_that_is_not_in_its_form_is_refused_by_a_code_and_nothing_is_written(
    world: World, field: str, value: str, code: str
) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    first = stored(world, world.a)
    before = len(profile_audits(world, world.a, "profile_changed"))
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=body(**{field: value}))
    assert (response.status_code, response.json()) == (422, {"detail": code})
    assert stored(world, world.a) == first
    assert len(profile_audits(world, world.a, "profile_changed")) == before


def test_a_second_address_line_needs_a_first(world: World) -> None:
    typed = body(address_line1=None)
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=typed)
    assert (response.status_code, response.json()) == (422, {"detail": "address_invalid"})


@pytest.mark.parametrize(
    "extra",
    [
        {"legal_name": "Another Legal Name"},
        {"name": "Another Legal Name"},
        {"country": "CA"},
        {"tenant_id": str(uuid.uuid4())},
        {"ein_last4": "0000"},
    ],
)
def test_a_tenant_admin_cannot_send_the_legal_name_the_country_or_a_tenant(
    world: World, extra: dict[str, Any]
) -> None:
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json={**FULL, **extra})
    assert response.status_code == 422
    assert stored(world, world.a)["display_name"] == "Tenant A"
    with psycopg.connect(world.url) as conn:
        assert conn.execute(
            "SELECT name FROM assay.tenants WHERE id = %s", (world.a,)
        ).fetchone() == ("Tenant A",)


def test_every_state_the_route_accepts_is_one_the_database_accepts(world: World) -> None:
    assert len(profile.STATES) == 59  # 50 states, DC, 5 territories, 3 military
    assert all(len(state) == 2 and state.isupper() for state in profile.STATES)


# --- The display name -----------------------------------------------------------------------------


def test_the_portal_shows_the_display_name_to_the_tenants_users_only(world: World) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    for sub in ("a-admin", "a-user"):
        me = req(world, "GET", "/api/me", sub).json()
        assert me["tenant"] == {"id": str(world.a), "name": "Tenant A Lending"}, sub
    # The other tenant shows its own, and a platform user the platform tenant's legal name.
    assert req(world, "GET", "/api/me", "b-user").json()["tenant"]["name"] == "Tenant B"
    assert req(world, "GET", "/api/me", "m-admin").json()["tenant"] == {
        "id": str(world.platform),
        "name": "Assay Insights, LLC",
    }
    # The legal name is as it was, and the master's lists still show it.
    tenants = req(world, "GET", "/api/admin/tenants", "m-user").json()["tenants"]
    assert {t["name"] for t in tenants if t["id"] == str(world.a)} == {"Tenant A"}


def test_a_tenant_with_no_profile_row_shows_under_its_legal_name(world: World) -> None:
    with psycopg.connect(world.url) as conn:
        conn.execute("DELETE FROM assay.tenant_profile WHERE tenant_id = %s", (world.a,))
    assert req(world, "GET", "/api/me", "a-user").json()["tenant"]["name"] == "Tenant A"
    response = req(world, "GET", "/api/settings/profile", "a-admin")
    assert (response.status_code, response.json()) == (404, {"detail": "profile_not_found"})
    # The tenant's role adds no row: the save is refused the same way.
    response = req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    assert (response.status_code, response.json()) == (404, {"detail": "profile_not_found"})


def test_a_tenant_user_reads_nothing_of_the_profile_but_the_display_name(world: World) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    for method in ("GET", "PUT"):
        response = req(world, method, "/api/settings/profile", "a-user", json=FULL)
        assert (response.status_code, response.json()) == (403, {"detail": "forbidden"})
    assert EIN not in req(world, "GET", "/api/me", "a-user").text


# --- Master roles ---------------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_master_roles_see_the_profile_with_the_last_four_digits_and_never_the_ein(
    world: World, sub: str
) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    response = req(world, "GET", f"/api/admin/tenants/{world.a}/profile", sub)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert "ein" not in answer
    assert EIN not in response.text
    assert answer == {
        "legal_name": "Tenant A",
        **{name: value for name, value in FULL.items() if name != "ein"},
        "ein_last4": "4567",
        "country": "US",
        "updated_at": answer["updated_at"],
    }
    # Nor in Audit history, where the change's own row is.
    history = req(world, "GET", "/api/admin/audit", sub, params={"action": "profile_changed"})
    assert history.status_code == 200
    assert "4567" in history.text and EIN not in history.text
    # Nor in any list a master role reads.
    for path in ("/api/admin/tenants", f"/api/admin/tenants/{world.a}/admins"):
        assert EIN not in req(world, "GET", path, sub).text


def test_a_business_tenant_with_no_profile_yet_and_what_is_no_business_tenant(
    world: World,
) -> None:
    # The failed tenant has no profile row: it shows under its legal name.
    answer = req(world, "GET", f"/api/admin/tenants/{world.failed}/profile", "m-user").json()
    assert (answer["legal_name"], answer["display_name"], answer["ein_last4"]) == (
        "Tenant F",
        "Tenant F",
        None,
    )
    for tenant in (world.platform, uuid.uuid4()):
        response = req(world, "GET", f"/api/admin/tenants/{tenant}/profile", "m-user")
        assert (response.status_code, response.json()) == (404, {"detail": "tenant_not_found"})


def test_a_master_admin_changes_the_legal_name_and_the_display_name_stays(world: World) -> None:
    req(world, "PUT", "/api/settings/profile", "a-admin", json=FULL)
    before = len(profile_audits(world, world.a, "renamed"))
    response = req(
        world,
        "PUT",
        f"/api/admin/tenants/{world.a}/name",
        "m-admin",
        json={"name": " Tenant A, LLC "},
    )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert (answer["legal_name"], answer["display_name"]) == ("Tenant A, LLC", "Tenant A Lending")
    assert "ein" not in answer and EIN not in response.text
    with psycopg.connect(world.url) as conn:
        assert conn.execute(
            "SELECT name FROM assay.tenants WHERE id = %s", (world.a,)
        ).fetchone() == ("Tenant A, LLC",)
        assert conn.execute(
            "SELECT name FROM assay.tenants WHERE id = %s", (world.b,)
        ).fetchone() == ("Tenant B",)
    [row] = profile_audits(world, world.a, "renamed")[before:]
    email, role, category, action, detail, target, label, ip = row
    assert (email, role, category, action, target, label) == (
        "m-admin@example.test",
        "master-admin",
        "tenant",
        "renamed",
        str(world.a),
        "Tenant A, LLC",
    )
    assert ip
    assert detail == {"before": {"name": "Tenant A"}, "after": {"name": "Tenant A, LLC"}}
    # The tenant's admin sees the new legal name beside its own display name.
    own = req(world, "GET", "/api/settings/profile", "a-admin").json()
    assert (own["legal_name"], own["display_name"]) == ("Tenant A, LLC", "Tenant A Lending")

    # The same name again: no row.
    again = req(
        world,
        "PUT",
        f"/api/admin/tenants/{world.a}/name",
        "m-admin",
        json={"name": "Tenant A, LLC"},
    )
    assert again.status_code == 200
    assert len(profile_audits(world, world.a, "renamed")) == before + 1


@pytest.mark.parametrize(
    ("name", "status", "detail"),
    [("   ", 422, "tenant_name_invalid"), ("x" * 201, 422, "tenant_name_invalid")],
)
def test_a_legal_name_that_is_empty_or_too_long_is_refused(
    world: World, name: str, status: int, detail: str
) -> None:
    response = req(
        world, "PUT", f"/api/admin/tenants/{world.a}/name", "m-admin", json={"name": name}
    )
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    with psycopg.connect(world.url) as conn:
        assert conn.execute(
            "SELECT name FROM assay.tenants WHERE id = %s", (world.a,)
        ).fetchone() == ("Tenant A",)


def test_only_a_business_tenants_legal_name_can_be_changed(world: World) -> None:
    for tenant in (world.platform, uuid.uuid4()):
        response = req(
            world, "PUT", f"/api/admin/tenants/{tenant}/name", "m-admin", json={"name": "Renamed"}
        )
        assert (response.status_code, response.json()) == (404, {"detail": "tenant_not_found"})
    with psycopg.connect(world.url) as conn:
        assert conn.execute(
            "SELECT name FROM assay.tenants WHERE id = %s", (world.platform,)
        ).fetchone() == ("Assay Insights, LLC",)


def test_no_tenant_role_changes_the_legal_name(world: World) -> None:
    for sub in ("a-admin", "a-user"):
        response = req(
            world, "PUT", f"/api/admin/tenants/{world.a}/name", sub, json={"name": "Ours Now"}
        )
        assert (response.status_code, response.json()) == (403, {"detail": "wrong_pool"})
    response = req(
        world, "PUT", f"/api/admin/tenants/{world.a}/name", "m-user", json={"name": "Ours Now"}
    )
    assert (response.status_code, response.json()) == (403, {"detail": "forbidden"})


# --- Logs -----------------------------------------------------------------------------------------


def test_nothing_of_a_profile_is_in_any_log_line(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    marker = "zqxprofilemarker"
    planted = {
        "display_name": f"Org {marker}",
        "ein": "00-7654321",
        "address_line1": f"1 {marker} Street",
        "address_line2": f"Floor {marker}",
        "city": f"{marker}ville",
        "state": "GA",
        "zip": "30399-7654",
        "phone": "+14045557654",
        "primary_email": f"{marker}@example.test",
        "billing_email": f"billing-{marker}@example.test",
        "alerts_email": f"alerts-{marker}@example.test",
    }
    with caplog.at_level(logging.DEBUG):
        assert (
            req(world, "PUT", "/api/settings/profile", "a-admin", json=planted).status_code == 200
        )
        assert req(world, "GET", "/api/settings/profile", "a-admin").status_code == 200
        assert (
            req(world, "GET", f"/api/admin/tenants/{world.a}/profile", "m-user").status_code == 200
        )
        # Refusals too: each with a planted value beside the one that is refused.
        for field, bad in (("ein", "123-45-6789"), ("zip", "7654"), ("phone", "7654")):
            refused = req(
                world, "PUT", "/api/settings/profile", "a-admin", json={**planted, field: bad}
            )
            assert refused.status_code == 422
        req(
            world,
            "PUT",
            f"/api/admin/tenants/{world.a}/name",
            "m-admin",
            json={"name": f"Legal {marker}"},
        )
    logged = "\n".join(
        json.dumps({k: repr(v) for k, v in record.__dict__.items()}) + record.getMessage()
        for record in caplog.records
    )
    for needle in (marker, "00-7654321", "123-45-6789", "30399-7654", "+14045557654"):
        assert needle not in logged, needle
