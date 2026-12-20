"""A tenant user's first sign-in is complete when the portal reports its session (owner,
2026-12-14).

Seen on 2026-12-14, the day the tenant pool began to require MFA: a new user signed in once,
worked, and was still shown as Invited, with "Resend invitation" offered, until their second
sign-in. Cognito's post-authentication trigger does not run again after an authenticator app
is set up in managed login, so that first sign-in sent `temporary_password_accepted` and no
`sign_in`, and in the tenant pool only `sign_in` made a user Active (migration 0007).

Now the portal's own report of the session (`POST /auth/session-started`, sent once after
every sign-in) completes it: a valid token is the proof. No migration: `app_tenant` could
already update its own tenant's users.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from pathlib import Path
from typing import Any

import jwt
import psycopg
import pytest

from tests.unit.test_api_step5 import (  # noqa: F401
    PLATFORM,
    TENANT,
    VIEWER,
    World,
    post_as,
    req,
    world,
)

SESSION = "/api/auth/session-started"
MIGRATIONS = Path(__file__).resolve().parents[2] / "db/assay_db/migrations/versions"
# The last migration that changed `auth_events.record()`, which records a sign-in.
LAST_SIGN_IN_MIGRATION = "0007"


def add_user(w: World, tenant: str, role: str, status: str = "invited") -> str:
    """A user of the test world with a sub of their own, so no other test's user is changed."""
    sub = f"first-{uuid.uuid4().hex[:10]}"
    w.users[sub] = uuid.uuid4()
    with psycopg.connect(w.url) as conn:
        conn.execute(
            "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (w.users[sub], getattr(w, tenant), sub, f"{sub}@example.test", "New", role, status),
        )
    return sub


def bearer(w: World, sub: str, tenant: str, role: str, *, signed_in: int, mfa: bool = True) -> str:
    if tenant == "platform":
        minted, issuer = PLATFORM.mint(sub=sub, groups=[role]), PLATFORM
    else:
        minted = TENANT.mint(sub=sub, groups=[role], tenant_id=getattr(w, tenant), mfa=mfa)
        issuer = TENANT
    payload = jwt.decode(minted, options={"verify_signature": False})
    payload["auth_time"] = signed_in
    return str(jwt.encode(payload, issuer.key, algorithm="RS256", headers={"kid": issuer.kid}))


def user(w: World, sub: str) -> tuple[str, dt.datetime | None]:
    with psycopg.connect(w.url) as conn:
        found = conn.execute(
            "SELECT status, last_sign_in_at FROM assay.users WHERE id = %s", (w.users[sub],)
        ).fetchone()
    assert found is not None
    return found[0], found[1]


def rows(w: World, sub: str, action: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(w.url) as conn:
        return conn.execute(
            "SELECT tenant_id, actor_user_id, actor_email, actor_role, category, target_type, "
            "target_label, detail, host(ip_address), user_agent, outcome "
            "FROM assay.audit_log WHERE action = %s AND target_id = %s",
            (action, str(w.users[sub])),
        ).fetchall()


COMPLETED = "first_sign_in_completed"


@pytest.mark.parametrize("role", ["tenant-user", "tenant-admin"])
def test_an_invited_users_first_session_makes_them_active(world: World, role: str) -> None:  # noqa: F811
    sub = add_user(world, "a", role)
    assert user(world, sub) == ("invited", None)
    signed_in = int(time.time()) - 20
    token = bearer(world, sub, "a", role, signed_in=signed_in)
    assert post_as(world, SESSION, token).status_code == 204
    status, last = user(world, sub)
    assert status == "active"
    assert last is not None and int(last.timestamp()) == signed_in
    [row] = rows(world, sub, COMPLETED)
    assert row == (
        world.a,
        world.users[sub],
        f"{sub}@example.test",
        role,
        "auth",
        "user",
        f"{sub}@example.test",
        {
            "before": {"status": "invited"},
            "after": {"status": "active"},
            "reported_by": "portal",
        },
        "198.51.100.7",
        "pytest-browser",
        "success",
    )
    # The session's own row is written as before, beside it.
    assert len(rows(world, sub, "session_started")) == 1


def test_it_is_done_once_and_a_later_session_changes_nothing_more(world: World) -> None:  # noqa: F811
    sub = add_user(world, "a", "tenant-user")
    first = int(time.time()) - 200
    for _ in range(3):
        token = bearer(world, sub, "a", "tenant-user", signed_in=first)
        assert post_as(world, SESSION, token).status_code == 204
    later = int(time.time()) - 5
    token = bearer(world, sub, "a", "tenant-user", signed_in=later)
    assert post_as(world, SESSION, token).status_code == 204
    assert len(rows(world, sub, COMPLETED)) == 1
    assert len(rows(world, sub, "session_started")) == 2
    # `last_sign_in_at` is the first sign-in's: a later one is the audit trigger's to record.
    status, last = user(world, sub)
    assert status == "active" and last is not None and int(last.timestamp()) == first


def test_a_first_sign_in_that_took_longer_than_the_window_is_still_completed(world: World) -> None:  # noqa: F811
    """A new user may need to install an authenticator app. The session row keeps its
    window (the address may no longer be where the user signed in); the completion has none."""
    sub = add_user(world, "a", "tenant-user")
    signed_in = int(time.time()) - 20 * 60
    token = bearer(world, sub, "a", "tenant-user", signed_in=signed_in)
    response = post_as(world, SESSION, token)
    assert (response.status_code, response.json()) == (409, {"detail": "session_not_new"})
    assert rows(world, sub, "session_started") == []
    status, last = user(world, sub)
    assert status == "active" and last is not None and int(last.timestamp()) == signed_in
    assert len(rows(world, sub, COMPLETED)) == 1


def test_a_token_from_the_future_completes_nothing(world: World) -> None:  # noqa: F811
    sub = add_user(world, "a", "tenant-user")
    token = bearer(world, sub, "a", "tenant-user", signed_in=int(time.time()) + 5 * 60)
    response = post_as(world, SESSION, token)
    assert (response.status_code, response.json()["detail"]) == (409, "session_not_new")
    assert user(world, sub) == ("invited", None)
    assert rows(world, sub, COMPLETED) == [] and rows(world, sub, "session_started") == []


def test_a_user_who_is_not_invited_is_not_touched(world: World) -> None:  # noqa: F811
    """An active user's `last_sign_in_at` stays the audit trigger's; a disabled user is
    refused before anything is looked at."""
    active = add_user(world, "a", "tenant-user", status="active")
    token = bearer(world, active, "a", "tenant-user", signed_in=int(time.time()) - 10)
    assert post_as(world, SESSION, token).status_code == 204
    assert user(world, active) == ("active", None)
    assert rows(world, active, COMPLETED) == []
    disabled = add_user(world, "a", "tenant-user", status="disabled")
    token = bearer(world, disabled, "a", "tenant-user", signed_in=int(time.time()) - 10)
    response = post_as(world, SESSION, token)
    assert response.status_code == 403
    assert user(world, disabled) == ("disabled", None)
    assert rows(world, disabled, COMPLETED) == []


def test_only_the_callers_own_row_changes(world: World) -> None:  # noqa: F811
    mine = add_user(world, "a", "tenant-user")
    same_tenant = add_user(world, "a", "tenant-user")
    other_tenant = add_user(world, "b", "tenant-user")
    token = bearer(world, mine, "a", "tenant-user", signed_in=int(time.time()) - 10)
    assert post_as(world, SESSION, token).status_code == 204
    assert user(world, mine)[0] == "active"
    assert user(world, same_tenant) == ("invited", None)
    assert user(world, other_tenant) == ("invited", None)
    # The seeded invited user of the module's world, too.
    assert user(world, "a-invited")[0] == "invited"


def test_a_token_without_mfa_completes_it_too_and_nothing_else_is_opened(world: World) -> None:  # noqa: F811
    """The sign-in reports are open before MFA set-up (a pool where MFA is optional: the
    portal's own set-up screen comes after the sign-in). Every other route still refuses."""
    sub = add_user(world, "a", "tenant-user")
    token = bearer(world, sub, "a", "tenant-user", signed_in=int(time.time()) - 10, mfa=False)
    assert post_as(world, SESSION, token).status_code == 204
    assert user(world, sub)[0] == "active"
    refused = world.client.get("/api/documents", headers={"Authorization": f"Bearer {token}"})
    assert (refused.status_code, refused.json()["detail"]) == (403, "mfa_required")


def test_a_platform_user_is_not_completed_here(world: World) -> None:  # noqa: F811
    """Their first sign-in is completed by `temporary_password_accepted` (migration 0007)."""
    sub = add_user(world, "platform", "master-user")
    token = bearer(world, sub, "platform", "master-user", signed_in=int(time.time()) - 10)
    assert post_as(world, SESSION, token).status_code == 204
    assert user(world, sub) == ("invited", None)
    assert rows(world, sub, COMPLETED) == []
    assert len(rows(world, sub, "session_started")) == 1


def test_the_users_screen_then_shows_active_and_no_invitation_to_resend(world: World) -> None:  # noqa: F811
    """What the owner saw, end to end through the API: Invited, one sign-in, Active."""
    sub = add_user(world, "a", "tenant-user")

    def listed() -> dict[str, Any]:
        [found] = [
            u
            for u in req(world, "GET", "/api/users", "a-admin").json()["users"]
            if u["id"] == str(world.users[sub])
        ]
        return dict(found)

    assert (listed()["status"], listed()["last_sign_in_at"]) == ("invited", None)
    token = bearer(world, sub, "a", "tenant-user", signed_in=int(time.time()) - 10)
    assert post_as(world, SESSION, token).status_code == 204
    assert listed()["status"] == "active" and listed()["last_sign_in_at"] is not None
    resend = req(world, "POST", f"/api/users/{world.users[sub]}/resend-invite", "a-admin")
    assert (resend.status_code, resend.json()["detail"]) == (409, "wrong_state")


def test_no_migration_was_needed() -> None:
    """The approved migration was not used: the tenant role could already change its own
    tenant's users (it disables and enables them), so nothing in the database changes.

    Held as what it means (owner, 2026-12-19; it used to pin the head revision, which every
    later migration moves): migration 0007 is the last that changed the function that
    records a sign-in, and no later migration names it."""
    later = sorted(
        path
        for path in MIGRATIONS.glob("*.py")
        if path.name[:4].isdigit() and path.name[:4] > LAST_SIGN_IN_MIGRATION
    )
    assert later
    assert [path.name for path in later if "auth_events" in path.read_text("utf-8")] == []
    earlier = [path.name for path in MIGRATIONS.glob(f"{LAST_SIGN_IN_MIGRATION}_*.py")]
    assert len(earlier) == 1
