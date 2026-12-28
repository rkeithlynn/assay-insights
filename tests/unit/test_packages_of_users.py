"""Tenant users and draft packages (owner, 2026-12-28): a tenant user makes packages and
analyses them, and reaches only the ones they made. "Another user's package answers 404. The
API enforces this, with tests for each route."

Bedrock and the bucket are stand-ins; the database is real, and the API runs as
`app_tenant`. Every file is made up."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from assay_api.routes import analyses as analyses_route
from assay_api.routes import packages as packages_route
from assay_tss.models import StorageAccess
from tests.unit.pgtest import requires_db
from tests.unit.test_api_package_analysis import World
from tests.unit.test_api_package_analysis import _as_it_was as _as_it_was
from tests.unit.test_api_package_analysis import w as w
from tests.unit.test_api_packages import file
from tests.unit.test_package_docs import application, stub

pytestmark = requires_db
SECOND = "a-user2"
MASTERS = ("m-admin", "m-user")


@pytest.fixture(scope="module", autouse=True)
def _a_second_user(w: World) -> None:
    """Another tenant user of the same tenant, for whom the first one's packages are not
    there."""
    from tests.unit.step6 import USERS

    USERS.setdefault(SECOND, ("a", "tenant-user"))
    if SECOND not in w.db.users:
        w.db.users[SECOND] = uuid.uuid4()
        w.db.execute(
            "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
            "VALUES (%s, %s, %s, %s, %s, 'tenant-user', 'active')",
            w.db.users[SECOND],
            w.db.tenants["a"],
            SECOND,
            f"{SECOND}@example.test",
            f"Name {SECOND}",
        )


@pytest.fixture(autouse=True)
def _files_gone_first(w: World, _as_it_was: None) -> Iterator[None]:
    """The packages made through the route have files, which must go before them."""
    yield
    w.db.execute("DELETE FROM assay.package_files")


def made(w: World, sub: str) -> str:
    answer = w.req("POST", "/api/packages", sub, json={"files": [file()]})
    assert answer.status_code == 201, answer.text
    return str(answer.json()["id"])


def of(w: World, sub: str, *files: dict[str, Any], **more: Any) -> uuid.UUID:
    """A read package that `sub` made."""
    package_id = w.package(*(files or (application(), stub())), **more)
    w.db.execute(
        "UPDATE assay.packages SET created_by = %s WHERE id = %s", w.db.users[sub], package_id
    )
    return package_id


def listed(w: World, sub: str) -> dict[str, dict[str, Any]]:
    answer = w.req("GET", "/api/packages", sub)
    assert answer.status_code == 200
    return {p["id"]: p for p in answer.json()["packages"]}


def details(w: World, action: str) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT actor_email, target_id, detail FROM assay.audit_log WHERE action = %s ORDER BY at",
        action,
    )


# --- POST /packages ------------------------------------------------------------------------------


def test_a_tenant_user_makes_a_package_under_the_same_limits_and_is_named_by_its_row(
    w: World,
) -> None:
    package_id = made(w, "a-user")

    assert w.db.row(
        "SELECT tenant_id, created_by, status FROM assay.packages WHERE id = %s", package_id
    ) == (w.db.tenants["a"], w.db.users["a-user"], "uploading")
    # One upload session, bound to that package, as for an admin.
    assert [(t, a, str(p)) for t, a, _job, p in w.storage.packages_asked] == [
        (w.db.tenants["a"], StorageAccess.CASE_UPLOAD, package_id)
    ]
    [(actor, target, detail)] = details(w, "package_created")
    assert (actor, target) == ("a-user@example.test", package_id)
    # Its maker is the row's actor: nobody else is named.
    assert "package_made_by" not in detail
    twelve = [file("other", n) for n in range(1, 14)]
    assert w.req("POST", "/api/packages", "a-user", json={"files": twelve}).status_code == 422


# --- GET /packages -------------------------------------------------------------------------------


def test_a_user_is_listed_their_own_and_an_admin_all_with_who_made_another_persons(
    w: World,
) -> None:
    mine, theirs, admins = made(w, "a-user"), made(w, SECOND), made(w, "a-admin")

    assert set(listed(w, "a-user")) == {mine}
    assert set(listed(w, SECOND)) == {theirs}
    assert listed(w, "b-admin") == {} and listed(w, "b-user") == {}
    # A tenant user is told nobody's address, their own included.
    assert "made_by" not in listed(w, "a-user")[mine]
    everyone = listed(w, "a-admin")
    assert set(everyone) == {mine, theirs, admins}
    assert everyone[mine]["made_by"] == "a-user@example.test"
    assert everyone[theirs]["made_by"] == f"{SECOND}@example.test"
    assert "made_by" not in everyone[admins]


def test_a_ready_package_whose_files_were_removed_once_read_says_so_to_whoever_sees_it(
    w: World,
) -> None:
    """Owner, 2026-12-28 (Head 59). The key is there for such a package and for no other."""
    gone, there, over = made(w, "a-user"), made(w, "a-user"), made(w, "a-user")
    w.db.execute("UPDATE assay.packages SET status = 'ready' WHERE id = ANY(%s)", [gone, there])
    w.db.execute(
        "UPDATE assay.packages SET status = 'withdrawn', reason = 'withdrawn', ended_at = now() "
        "WHERE id = %s",
        over,
    )
    w.db.execute(
        "UPDATE assay.package_files SET removed_at = now() WHERE package_id = ANY(%s)",
        [gone, over],
    )
    for sub in ("a-user", "a-admin"):
        rows = listed(w, sub)
        assert rows[gone]["files_removed"] is True, sub
        assert "files_removed" not in rows[there] and "files_removed" not in rows[over], sub


def test_a_users_own_packages_are_listed_however_many_others_made(w: World) -> None:
    mine = made(w, "a-user")
    for _ in range(51):
        w.package(application())

    assert set(listed(w, "a-user")) == {mine}


# --- GET /packages/{id} and POST /packages/{id}/withdraw -----------------------------------------


@pytest.mark.parametrize(("method", "path"), [("GET", ""), ("POST", "/withdraw")])
def test_another_users_package_is_not_there_and_is_left_as_it_was(
    w: World, method: str, path: str
) -> None:
    package_id, admins = made(w, "a-user"), made(w, "a-admin")
    unknown = w.req(method, f"/api/packages/{uuid.uuid4()}{path}", SECOND)

    for sub, target in [
        (SECOND, package_id),
        (SECOND, admins),
        ("a-user", admins),
        ("b-user", package_id),
        ("b-admin", package_id),
    ]:
        answer = w.req(method, f"/api/packages/{target}{path}", sub)
        # The very answer of a package that never was.
        assert (answer.status_code, answer.json()) == (404, unknown.json()), sub
    for sub in MASTERS:
        assert w.req(method, f"/api/packages/{package_id}{path}", sub).status_code == 403
    assert w.db.row("SELECT status FROM assay.packages WHERE id = %s", package_id) == ("uploading",)
    assert details(w, "package_withdrawn") == []


def test_its_maker_reads_and_withdraws_it_and_so_does_an_admin(w: World) -> None:
    mine, other = made(w, "a-user"), made(w, "a-user")

    assert w.req("GET", f"/api/packages/{mine}", "a-user").json()["status"] == "uploading"
    assert w.req("GET", f"/api/packages/{mine}", "a-admin").json()["status"] == "uploading"
    assert w.req("POST", f"/api/packages/{mine}/withdraw", "a-user").json()["status"] == "withdrawn"
    ended = w.req("POST", f"/api/packages/{other}/withdraw", "a-admin")
    assert ended.json()["status"] == "withdrawn"
    own, by_admin = details(w, "package_withdrawn")
    assert own[:2] == ("a-user@example.test", mine) and "package_made_by" not in own[2]
    # An admin's withdrawal says whose package it was: an ID, never an address or a name.
    assert by_admin[:2] == ("a-admin@example.test", other)
    assert by_admin[2]["package_made_by"] == str(w.db.users["a-user"])


# --- POST /analyses ------------------------------------------------------------------------------


def test_a_user_analyses_their_own_package_and_sees_no_model_or_cost(w: World) -> None:
    package_id = of(w, "a-user")
    answer = w.run(package_id, "a-user")

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["status"] == "complete" and body["package_id"] == str(package_id)
    assert body["usage"] is None and body["model"] is None and body["requested_by"] is None
    assert len(w.bedrock.sent) == 1
    [(actor, _target, detail)] = details(w, "contract_analysis_run")
    assert actor == "a-user@example.test" and detail["package_id"] == str(package_id)
    assert "package_made_by" not in detail


def test_another_users_package_is_never_analysed_and_nothing_is_asked(w: World) -> None:
    users, admins = of(w, "a-user"), of(w, "a-admin")

    for sub, package_id in [(SECOND, users), (SECOND, admins), ("a-user", admins)]:
        answer = w.run(package_id, sub)
        assert (answer.status_code, answer.json()["detail"]) == (404, "package_not_found")
    assert w.bedrock.sent == [] and w.objects.asked == [] and w.storage.packages_asked == []
    assert details(w, "contract_analysis_run") == []


def test_a_model_that_is_not_the_tenants_is_refused_to_a_user_too(w: World) -> None:
    answer = w.run(of(w, "a-user"), "a-user", model_id=str(uuid.uuid4()))

    assert answer.status_code in (404, 409) and w.bedrock.sent == []


def test_a_users_package_that_is_not_ready_or_not_read_is_refused_by_name(w: World) -> None:
    cases: list[tuple[dict[str, Any], str]] = [
        ({"status": "uploading", "read": None}, "package_not_ready"),
        ({"read": None}, "package_not_read"),
        ({"read": "failed"}, "package_read_failed"),
        ({"status": "withdrawn"}, "package_not_ready"),
    ]
    for more, code in cases:
        assert w.run(of(w, "a-user", **more), "a-user").json()["detail"] == code
    assert w.bedrock.sent == []


# --- GET /analyses and GET /analyses/{id} --------------------------------------------------------


def test_what_was_made_of_a_package_is_for_its_maker_and_the_tenants_admins(w: World) -> None:
    package_id = of(w, "a-user")
    own = w.run(package_id, "a-user").json()["id"]
    # An admin's analysis of the user's package is an analysis of the user's package.
    admins = w.run(package_id, "a-admin").json()["id"]
    of_admins = w.run(of(w, "a-admin"), "a-admin").json()["id"]

    def seen(sub: str) -> set[str]:
        ids = {a["id"] for a in w.req("GET", "/api/analyses", sub).json()}
        one_by_one = {
            i
            for i in (own, admins, of_admins)
            if w.req("GET", f"/api/analyses/{i}", sub).status_code == 200
        }
        assert ids & {own, admins, of_admins} == one_by_one, sub
        return one_by_one

    assert seen("a-user") == {own, admins}
    assert seen("a-admin") == seen("a-admin2") == {own, admins, of_admins}
    assert seen(SECOND) == seen("b-admin") == seen("b-user") == set()
    for i in (own, admins):
        answer = w.req("GET", f"/api/analyses/{i}", "a-user").json()
        assert answer["usage"] is None and answer["model"] is None
        assert answer["requested_by"] is None
    row = next(d for a, _t, d in details(w, "contract_analysis_run") if a == "a-admin@example.test")
    assert row["package_made_by"] == str(w.db.users["a-user"])
    missing = w.req("GET", f"/api/analyses/{uuid.uuid4()}", SECOND)
    refused = w.req("GET", f"/api/analyses/{own}", SECOND)
    assert (refused.status_code, refused.json()) == (404, missing.json())


def test_a_user_reads_the_commentary_of_a_package_that_has_ended(w: World) -> None:
    package_id = of(w, "a-user")
    made_of_it = w.run(package_id, "a-user").json()["id"]
    w.db.execute(
        "UPDATE assay.packages SET status = 'withdrawn', reason = 'withdrawn', ended_at = %s "
        "WHERE id = %s",
        dt.datetime.now(dt.UTC),
        package_id,
    )
    assert w.req("GET", f"/api/analyses/{made_of_it}", "a-user").json()["status"] == "complete"


# --- What stays with tenant admins ---------------------------------------------------------------


def test_the_envelope_summary_and_the_retention_settings_stay_with_admins(w: World) -> None:
    package_id = of(w, "a-user")
    for method, path, body in [
        ("POST", "/api/summaries", {"package_id": str(package_id)}),
        ("GET", "/api/summaries", None),
        ("GET", "/api/settings/retention/package-files", None),
        ("GET", "/api/settings/retention/package-files/effect?days=1", None),
        ("PUT", "/api/settings/retention/package-files", {"days": 5}),
        ("GET", "/api/settings/retention/commentary", None),
        ("GET", "/api/settings/analysis-models", None),
    ]:
        assert w.req(method, path, "a-user", json=body).status_code == 403, path


# --- The rule is in one place --------------------------------------------------------------------


def test_every_read_of_a_package_on_a_tenant_route_goes_through_the_one_rule() -> None:
    """`packages.get`, `lock` and `recent` answer for any package of the tenant unless they
    are told whose: a route that forgets is caught here."""
    import inspect
    import re

    for module in (packages_route, analyses_route):
        source = inspect.getsource(module)
        for call in re.findall(r"packages\.(?:get|lock|recent)\([^\n]*", source):
            assert "made_by=" in call, call
    source = inspect.getsource(analyses_route)
    assert source.count("read_package(") == 1 and "made_by=only_own(caller)" in source
