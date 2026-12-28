"""Temporary packages through the API (slice 2; owner, 2026-12-27): making a package and
its upload links, reading its state, withdrawing it, the file-retention setting, and who
may do and see what.

A package's files are never documents: nothing here writes a `documents`, `batches` or
`batch_files` row, and every link is to the tenant's cases bucket.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest
from fastapi.testclient import TestClient

from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.database import Databases
from assay_db import packages
from assay_schemas.pipeline import checksum_b64
from assay_tss import naming
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess, StorageContext
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import requires_db
from tests.unit.step6 import PREFIX, REGION, USERS, Db, FakeQueue, FakeStorage, context
from tests.unit.tokens import make_issuer

pytestmark = requires_db

TENANT = make_issuer("tenant")
PLATFORM = make_issuer("platform")
VIEWER = {"CloudFront-Viewer-Address": "198.51.100.7:44321", "User-Agent": "pytest-browser"}
TABLES = ("packages", "package_files", "documents", "batches", "batch_files")


def sha(n: int) -> str:
    return f"{n:064x}"


def file(kind: str = "envelope", n: int = 1, **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": kind,
        "media_type": "application/pdf",
        "size_bytes": 1000 + n,
        "sha256": sha(n),
    }
    return body | changes


@dataclass
class PackageStorage(FakeStorage):
    """The API's storage, with the context that is bound to one package."""

    packages_asked: list[tuple[uuid.UUID, StorageAccess, str, uuid.UUID]] = field(
        default_factory=list
    )
    down: bool = False

    def package(
        self, tenant_id: uuid.UUID, access: StorageAccess, job: str, package_id: uuid.UUID
    ) -> StorageContext:
        if self.down:
            raise TssRequestError(503, "unavailable", transient=True)
        self.packages_asked.append((tenant_id, access, job, package_id))
        return context(tenant_id, access).model_copy(update={"package_id": package_id})


@dataclass
class World:
    db: Db
    client: TestClient
    storage: PackageStorage

    def req(self, method: str, path: str, sub: str = "a-admin", **kwargs: Any) -> Any:
        tenant, role = USERS[sub]
        issuer = PLATFORM if tenant == "platform" else TENANT
        token = issuer.mint(sub=sub, groups=[role], tenant_id=self.db.tenants[tenant], mfa=True)
        return self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}", **VIEWER}, **kwargs
        )

    def make(self, *files: dict[str, Any], sub: str = "a-admin") -> Any:
        return self.req("POST", "/api/packages", sub, json={"files": list(files or [file()])})

    def counts(self) -> dict[str, int]:
        return {t: int(self.db.row(f"SELECT count(*) FROM assay.{t}")[0]) for t in TABLES}  # type: ignore[index]

    def audit(self, action: str) -> list[tuple[Any, ...]]:
        return self.db.rows(
            "SELECT category, target_type, target_id, target_label, detail, actor_email "
            "FROM assay.audit_log WHERE action = %s ORDER BY at",
            action,
        )


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    storage = PackageStorage()
    app = create_app(
        verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
        databases=Databases(
            tenant_engine=step6_db.app_tenant,
            platform_engine=step6_db.platform_reader,
            writer_engine=step6_db.platform_writer,
        ),
        cognito=FakeCognito(),
        provisioning=FakeProvisioning(),
        storage=storage,
        ingest=FakeQueue(),
    )
    with TestClient(app) as client:
        yield World(step6_db, client, storage)


@pytest.fixture(autouse=True)
def _as_it_was(w: World) -> Iterator[None]:
    w.storage.packages_asked.clear()
    w.storage.down = False
    yield
    with psycopg.connect(w.db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.package_files")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("UPDATE assay.tenants SET package_file_retention_days = 1")
        conn.execute(
            "DELETE FROM assay.audit_log WHERE action LIKE 'package%' "
            "OR action = 'retention_changed'"
        )


# --- Making a package ----------------------------------------------------------------------------


def test_a_package_is_made_with_a_link_for_each_file_into_the_cases_bucket(w: World) -> None:
    before = w.counts()
    given = [
        file("envelope", 1),
        file("paystub", 2, media_type="image/jpeg"),
        file("id_front", 3, media_type="image/png"),
    ]
    answer = w.make(*given)
    assert answer.status_code == 201
    body = answer.json()
    package_id = uuid.UUID(body["id"])
    tenant = w.db.tenants["a"]
    assert body["status"] == "uploading" and body["file_days"] == 1
    assert [(f["kind"], f["sha256"]) for f in body["files"]] == [
        (g["kind"], g["sha256"]) for g in given
    ]
    # The API asked for one thing of the cases bucket: to write under this package.
    assert [(t, a, p) for t, a, _job, p in w.storage.packages_asked] == [
        (tenant, StorageAccess.CASE_UPLOAD, package_id)
    ]
    assert w.storage.asked == []
    cases_bucket = naming.cases_bucket_name(PREFIX, tenant)
    for sent, got in zip(given, body["files"], strict=True):
        url = urlsplit(got["upload"]["url"])
        assert url.scheme == "https"
        # The cases bucket, never the archive bucket, and a key of two IDs.
        assert url.netloc == f"{cases_bucket}.s3.{REGION}.amazonaws.com"
        assert url.path == f"/uploads/{package_id}/{got['id']}"
        signed = parse_qs(url.query)["X-Amz-SignedHeaders"][0].split(";")
        assert {"content-length", "content-type", "x-amz-checksum-sha256"} <= set(signed)
        assert got["upload"]["headers"] == {
            "Content-Type": sent["media_type"],
            "x-amz-checksum-sha256": checksum_b64(sent["sha256"]),
        }
    expires = dt.datetime.fromisoformat(body["links_expire_at"])
    assert dt.timedelta(minutes=14) < expires - dt.datetime.now(dt.UTC) <= dt.timedelta(minutes=15)
    # Two tables gained rows; nothing that is a document did.
    after = w.counts()
    assert after == before | {"packages": before["packages"] + 1, "package_files": 3}
    rows = w.db.rows(
        "SELECT kind, media_type, size_bytes, sha256, s3_key, status FROM assay.package_files "
        "WHERE package_id = %s ORDER BY sha256",
        package_id,
    )
    assert [r[:4] for r in rows] == [
        (g["kind"], g["media_type"], g["size_bytes"], g["sha256"]) for g in given
    ]
    assert all(r[5] == "registered" and r[4].startswith(f"uploads/{package_id}/") for r in rows)
    # Its audit row: IDs, counts and fixed codes.
    [(category, target_type, target_id, label, detail, actor)] = w.audit("package_created")
    assert (category, target_type, target_id, label) == ("document", "package", body["id"], None)
    assert {k: detail[k] for k in ("files", "kinds", "file_days")} == {
        "files": 3,
        "kinds": {"envelope": 1, "id_front": 1, "paystub": 1},
        "file_days": 1,
    }
    assert actor is not None


def test_no_file_name_is_taken_and_none_is_stored(w: World) -> None:
    before = w.counts()
    for extra in ({"name": "draft-loan-package.pdf"}, {"file_name": "x.pdf"}, {"label": "x"}):
        assert w.make(file() | extra).status_code == 422
    assert w.req("POST", "/api/packages", json={"files": [file()], "name": "x"}).status_code == 422
    assert w.counts() == before and w.storage.packages_asked == []


@pytest.mark.parametrize(
    ("files", "code"),
    [
        ([file("envelope", 1), file("envelope", 2)], "package_one_envelope"),
        ([file("envelope", 1, media_type="image/jpeg")], "package_file_type_for_kind"),
        (
            [file("id_front", 1, media_type="image/png", size_bytes=packages.MAX_IMAGE_BYTES + 1)],
            "package_file_size",
        ),
        ([file("paystub", 1), file("other", 1)], "package_file_twice"),
    ],
)
def test_a_package_that_may_not_be_made_is_refused_by_a_code_before_anything_is_asked(
    w: World, files: list[dict[str, Any]], code: str
) -> None:
    before = w.counts()
    answer = w.make(*files)
    assert (answer.status_code, answer.json()["detail"]) == (422, code)
    assert w.counts() == before and w.storage.packages_asked == []
    assert w.audit("package_created") == []


@pytest.mark.parametrize(
    "bad",
    [
        {"files": []},
        {"files": [file(kind="selfie")]},
        {"files": [file(media_type="image/gif")]},
        {"files": [file(size_bytes=0)]},
        {"files": [file(sha256="AB" * 32)]},
        {"files": [file("other", n) for n in range(1, 14)]},
        {},
    ],
)
def test_a_malformed_request_makes_nothing(w: World, bad: dict[str, Any]) -> None:
    before = w.counts()
    assert w.req("POST", "/api/packages", json=bad).status_code == 422
    assert w.counts() == before and w.storage.packages_asked == []


def test_with_storage_unavailable_nothing_is_made(w: World) -> None:
    before = w.counts()
    w.storage.down = True
    answer = w.make()
    assert (answer.status_code, answer.json()["detail"]) == (502, "storage_unavailable")
    assert w.counts() == before and w.audit("package_created") == []


def test_a_package_takes_the_tenants_period_of_the_day_it_is_made(w: World) -> None:
    assert (
        w.req("PUT", "/api/settings/retention/package-files", json={"days": 7}).status_code == 200
    )
    assert w.make().json()["file_days"] == 7
    # Another tenant's period is its own.
    assert w.make(sub="b-admin").json()["file_days"] == 1


# --- Reading and withdrawing ---------------------------------------------------------------------


def test_a_packages_state_is_read_with_its_files_and_no_key_or_link(w: World) -> None:
    made = w.make(file("envelope", 1), file("id_back", 2, media_type="image/png")).json()
    got = w.req("GET", f"/api/packages/{made['id']}")
    assert got.status_code == 200
    body = got.json()
    assert set(body) == {
        "id",
        "status",
        "reason",
        "read",
        "created_at",
        "file_days",
        "links_expire_at",
        "ended_at",
        "emptied_at",
        "files",
    }
    assert (body["status"], body["reason"], body["ended_at"]) == ("uploading", None, None)
    assert body["read"] is None
    assert {(f["kind"], f["media_type"], f["status"]) for f in body["files"]} == {
        ("envelope", "application/pdf", "registered"),
        ("id_back", "image/png", "registered"),
    }
    for f in body["files"]:
        assert set(f) == {
            "id",
            "kind",
            "media_type",
            "size_bytes",
            "status",
            "verdict_at",
            "removed_at",
            "seen_gone_at",
        }
    # No route returns a file, a link to read one, or a key.
    text = got.text + w.req("GET", "/api/packages").text
    assert "uploads/" not in text and "amazonaws" not in text and "s3_key" not in text
    listed = w.req("GET", "/api/packages").json()["packages"]
    assert [(p["id"], p["status"], p["files"]) for p in listed] == [(made["id"], "uploading", 2)]
    assert w.req("GET", f"/api/packages/{uuid.uuid4()}").status_code == 404
    assert w.req("GET", "/api/packages/not-an-id").status_code == 422


def test_a_package_says_how_the_latest_read_of_its_files_ended_and_nothing_else_of_it(
    w: World,
) -> None:
    """A page can use a package once its files have been read (Head 50). Read, failed or
    nothing: never the reason's code, a page count or a word."""
    first, second = (w.make(file("other", n)).json()["id"] for n in (1, 2))

    def ended(package: str, outcome: str, ago: str) -> None:
        w.db.execute(
            "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason, at) "
            "VALUES (%s, %s, %s, %s, now() - %s::interval)",
            w.db.tenants["a"],
            package,
            outcome,
            None if outcome == "read" else "page_unreadable",
            ago,
        )

    def seen(package: str) -> tuple[Any, Any]:
        listed = {p["id"]: p for p in w.req("GET", "/api/packages").json()["packages"]}
        got = w.req("GET", f"/api/packages/{package}")
        assert "page_unreadable" not in got.text
        return listed[package]["read"], got.json()["read"]

    assert seen(first) == seen(second) == (None, None)
    ended(first, "failed", "10 minutes")
    assert seen(first) == ("failed", "failed")
    ended(first, "read", "1 minute")
    # The latest one counts, and another package's says nothing of this one.
    assert seen(first) == ("read", "read")
    assert seen(second) == (None, None)


def test_a_package_is_withdrawn_once_and_the_audit_says_so(w: World) -> None:
    made = w.make().json()
    path = f"/api/packages/{made['id']}/withdraw"
    done = w.req("POST", path)
    assert done.status_code == 200
    body = done.json()
    assert (body["status"], body["reason"]) == ("withdrawn", "withdrawn")
    assert body["ended_at"] is not None and body["emptied_at"] is None
    again = w.req("POST", path)
    assert (again.status_code, again.json()["detail"]) == (409, "package_ended")
    [(category, target_type, target_id, label, detail, _actor)] = w.audit("package_withdrawn")
    assert (category, target_type, target_id, label) == ("document", "package", made["id"], None)
    assert detail["before"] == "uploading"
    assert w.req("POST", f"/api/packages/{uuid.uuid4()}/withdraw").status_code == 404
    # Withdrawing asks nothing of storage: the sweeper removes the files.
    assert len(w.storage.packages_asked) == 1


# --- Who may do and see what ---------------------------------------------------------------------


def test_nobody_reaches_another_persons_package_but_the_tenants_own_admins(w: World) -> None:
    """Since 2026-12-28 a tenant user makes packages and reaches their own
    (`test_packages_of_users.py`); everything else is as it was."""
    made = w.make().json()
    before = w.counts()
    asked = len(w.storage.packages_asked)
    paths: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/packages", {"json": {"files": [file()]}}),
        ("GET", "/api/packages", {}),
        ("GET", f"/api/packages/{made['id']}", {}),
        ("POST", f"/api/packages/{made['id']}/withdraw", {}),
        ("GET", "/api/settings/retention/package-files", {}),
        ("GET", "/api/settings/retention/package-files/effect?days=1", {}),
        ("PUT", "/api/settings/retention/package-files", {"json": {"days": 5}}),
    ]
    for sub in ("m-admin", "m-user", "s-admin"):
        for method, path, kwargs in paths:
            assert w.req(method, path, sub, **kwargs).status_code == 403, (sub, method, path)
    # A tenant user: the settings are not theirs, and this package is not there for them.
    for sub in ("a-user", "b-user"):
        for method, path, kwargs in paths:
            if "/retention/" in path:
                assert w.req(method, path, sub, **kwargs).status_code == 403, (sub, method, path)
            elif made["id"] in path:
                assert w.req(method, path, sub, **kwargs).status_code == 404, (sub, method, path)
        assert w.req("GET", "/api/packages", sub).json() == {"packages": []}
    # Another tenant's admin: no such package, and none listed.
    assert w.req("GET", f"/api/packages/{made['id']}", "b-admin").status_code == 404
    assert w.req("POST", f"/api/packages/{made['id']}/withdraw", "b-admin").status_code == 404
    assert w.req("GET", "/api/packages", "b-admin").json() == {"packages": []}
    # A refused call made nothing, changed nothing and asked storage for nothing.
    assert w.counts() == before and len(w.storage.packages_asked) == asked
    assert w.req("GET", f"/api/packages/{made['id']}").json()["status"] == "uploading"
    assert w.audit("retention_changed") == [] and w.audit("package_withdrawn") == []
    for method, path, kwargs in paths:
        assert w.client.request(method, path, **kwargs).status_code == 401


def test_no_master_route_names_a_package(w: World) -> None:
    w.make()
    spec = w.client.get("/api/openapi.json").json()
    for path in spec["paths"]:
        if path.startswith("/api/admin"):
            assert "package" not in path
    # Both master roles read audit rows: this one holds IDs, counts and codes.
    rows = w.req("GET", "/api/admin/audit", "m-admin").json()
    text = str(rows)
    assert "package_created" in text
    assert "uploads/" not in text and ".pdf" not in text


# --- The file-retention setting ------------------------------------------------------------------


def test_the_file_period_is_a_day_unless_the_admin_chooses_otherwise(w: World) -> None:
    assert w.req("GET", "/api/settings/retention/package-files").json() == {
        "days": 1,
        "days_least": 0,
        "days_most": 30,
    }
    for days in (-1, 31, "x", None, 1.5):
        refused = w.req("PUT", "/api/settings/retention/package-files", json={"days": days})
        assert refused.status_code == 422, days
    assert (
        w.req("PUT", "/api/settings/retention/package-files", json={"days": 5, "x": 1}).status_code
        == 422
    )
    assert w.audit("retention_changed") == []
    # The Envelope summary's own setting is as it was, and says nothing of files.
    assert set(w.req("GET", "/api/settings/retention").json()) == {
        "summary_days",
        "summary_days_least",
        "summary_days_most",
    }


def test_the_page_can_ask_what_a_period_would_remove_and_a_change_is_audited(w: World) -> None:
    assert (
        w.req("PUT", "/api/settings/retention/package-files", json={"days": 30}).status_code == 200
    )
    made = w.make(file("envelope", 1), file("paystub", 2)).json()
    # Three days old.
    w.db.execute(
        "UPDATE assay.packages SET created_at = created_at - interval '3 days' WHERE id = %s",
        made["id"],
    )
    effect = "/api/settings/retention/package-files/effect"
    assert w.req("GET", f"{effect}?days=30").json() == {"days": 30, "files": 0}
    assert w.req("GET", f"{effect}?days=2").json() == {"days": 2, "files": 2}
    # Removed once read (0) and one day are the same by the clock.
    assert w.req("GET", f"{effect}?days=0").json() == {"days": 0, "files": 2}
    for bad in ("-1", "31", "x"):
        assert w.req("GET", f"{effect}?days={bad}").status_code == 422
    assert w.req("GET", f"{effect}?days=1", "b-admin").json() == {"days": 1, "files": 0}
    w.db.execute("DELETE FROM assay.audit_log WHERE action = 'retention_changed'")

    saved = w.req("PUT", "/api/settings/retention/package-files", json={"days": 2})
    assert saved.json() == {"days": 2, "days_least": 0, "days_most": 30}
    [(category, target_type, _id, _label, detail, _actor)] = w.audit("retention_changed")
    assert (category, target_type) == ("tenant", "tenant")
    assert {k: detail[k] for k in ("rule", "before", "after", "files_older")} == {
        "rule": "package_files",
        "before": 30,
        "after": 2,
        "files_older": 2,
    }
    # The same value again changes nothing and writes no row.
    assert (
        w.req("PUT", "/api/settings/retention/package-files", json={"days": 2}).status_code == 200
    )
    assert len(w.audit("retention_changed")) == 1
    # Saving removes nothing by itself: the sweep does.
    assert w.req("GET", f"/api/packages/{made['id']}").json()["status"] == "uploading"
    assert w.req("GET", "/api/settings/retention/package-files", "b-admin").json()["days"] == 1
