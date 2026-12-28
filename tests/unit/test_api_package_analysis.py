"""Contract Analysis on a draft package (owner, 2026-12-27; migration 0042): the route, who
may, what stops it, what the model is sent, where the commentary lives and what the database
keeps.

Bedrock and the bucket are stand-ins; the database is real, and the API runs as
`app_tenant` exactly as on Aurora. Every file is made up."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from assay_api import package_objects
from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.database import Databases
from assay_api.package_objects import S3PackageObjects, check_record_key
from assay_api.routes.analyses import Analysing
from assay_tss import keys
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess, StorageContext
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.step6 import (
    TEST_INGEST_MODEL,
    TEST_INGEST_PROFILE,
    USERS,
    Db,
    FakeQueue,
    context,
)
from tests.unit.test_api_analyses import FakeBedrock, FakeLog, FakeTexts, place, tool_reply
from tests.unit.test_api_packages import PLATFORM, TENANT, VIEWER, PackageStorage
from tests.unit.test_db_stage4a import state
from tests.unit.test_package_docs import (
    APPLICANT,
    OTHER,
    application,
    back,
    file,
    front,
    page,
    stub,
)

TEXT, COMMENTARY = StorageAccess.CASE_TEXT_READ, StorageAccess.CASE_COMMENTARY
SUMMARY = StorageAccess.CASE_SUMMARY
ENVELOPE_WORDS = "PROMISSORY NOTE\nThe borrower Dana Testperson promises to pay 250,000.00."
# Words that are only in the made-up files: none may be in a database row.
PLANTED = ("Testperson", "TESTPERSON", "Otherperson", "PROMISSORY", "250,000")


@dataclass
class FakeObjects:
    """The cases bucket: what was read of each package, and the records made of it. It holds
    each context to its own key, as the storage service's session policies do."""

    texts: dict[uuid.UUID, bytes] = field(default_factory=dict)
    records: dict[str, bytes] = field(default_factory=dict)
    asked: list[tuple[str, StorageAccess, str]] = field(default_factory=list)
    down: bool = False

    def text(self, ctx: StorageContext) -> bytes | None:
        assert ctx.access is TEXT and ctx.package_id is not None
        self.asked.append(("text", ctx.access, ctx.cases_text_key()))
        return self.texts[ctx.package_id]

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        check_record_key(ctx, key)
        if self.down:
            raise OSError("no store")
        self.asked.append(("put", ctx.access, key))
        self.records[key] = body

    def get(self, ctx: StorageContext, key: str) -> bytes:
        check_record_key(ctx, key)
        self.asked.append(("get", ctx.access, key))
        return self.records[key]


@dataclass
class World:
    db: Db
    client: TestClient
    bedrock: FakeBedrock
    log: FakeLog
    objects: FakeObjects
    storage: PackageStorage

    def req(self, method: str, path: str, sub: str = "a-admin", **kwargs: Any) -> Any:
        tenant, role = USERS[sub]
        issuer = PLATFORM if tenant == "platform" else TENANT
        token = issuer.mint(sub=sub, groups=[role], tenant_id=self.db.tenants[tenant], mfa=True)
        return self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}", **VIEWER}, **kwargs
        )

    def run(self, package_id: uuid.UUID, sub: str = "a-admin", **more: Any) -> Any:
        return self.req("POST", "/api/analyses", sub, json={"package_id": str(package_id), **more})

    def package(
        self,
        *files: dict[str, Any],
        tenant: str = "a",
        status: str = "ready",
        read: str | None = "read",
        head: Mapping[str, Any] | None = None,
    ) -> uuid.UUID:
        """A package as the pipeline leaves one: its row, its read's record and what was
        read of it."""
        package_id = uuid.uuid4()
        opener = next(
            self.db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin"
        )
        ended = status not in ("uploading", "ready")
        self.db.execute(
            "INSERT INTO assay.packages (id, tenant_id, created_by, status, reason, file_days, "
            "links_expire_at, ended_at) VALUES (%s, %s, %s, %s, %s, 1, now(), %s)",
            package_id,
            self.db.tenants[tenant],
            opener,
            status,
            "period_over" if ended else None,
            dt.datetime.now(dt.UTC) if ended else None,
        )
        if read is not None:
            self.db.execute(
                "INSERT INTO assay.package_reads (tenant_id, package_id, outcome, reason) "
                "VALUES (%s, %s, %s, %s)",
                self.db.tenants[tenant],
                package_id,
                read,
                None if read == "read" else "no_ingest_model",
            )
        self.objects.texts[package_id] = json.dumps(
            {"schema": 1, "package_id": str(package_id)} | dict(head or {}) | {"files": list(files)}
        ).encode()
        return package_id


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    bedrock = FakeBedrock(reply=lambda a: tool_reply([]))
    log, objects, storage = FakeLog(), FakeObjects(), PackageStorage()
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
        analysing=Analysing(
            bedrock=bedrock,
            profiles=frozenset({TEST_INGEST_PROFILE}),
            default_profile=TEST_INGEST_PROFILE,
            cost_cap=Decimal("1.00"),
            log=log,
            texts=FakeTexts(),
            package_objects=objects,
        ),
    )
    with TestClient(app) as client:
        yield World(step6_db, client, bedrock, log, objects, storage)


@pytest.fixture(autouse=True)
def _as_it_was(request: pytest.FixtureRequest) -> Iterator[None]:
    if "w" not in request.fixturenames:
        yield
        return
    w: World = request.getfixturevalue("w")
    w.bedrock.reply = lambda a: tool_reply([])
    w.bedrock.sent.clear()
    w.objects.asked.clear()
    w.objects.down = False
    w.storage.packages_asked.clear()
    w.storage.asked.clear()
    w.storage.down = False
    yield
    with psycopg.connect(w.db.url, autocommit=True) as conn:
        packaged = "IN (SELECT id FROM assay.analyses WHERE package_id IS NOT NULL)"
        conn.execute(f"DELETE FROM assay.analysis_findings WHERE analysis_id {packaged}")
        conn.execute(f"DELETE FROM assay.ai_usage WHERE analysis_id {packaged}")
        conn.execute("DELETE FROM assay.analyses WHERE package_id IS NOT NULL")
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.packages")
        conn.execute("DELETE FROM assay.audit_log WHERE detail ? 'package_id'")


def envelope() -> dict[str, Any]:
    return file("envelope", [page(ENVELOPE_WORDS)])


def sent_text(w: World) -> str:
    return json.dumps(w.bedrock.sent)


# --- An analysis of a package -------------------------------------------------------------------


@requires_db
def test_a_ready_package_is_analysed_file_by_file_and_its_commentary_is_in_the_cases_bucket(
    w: World,
) -> None:
    w.bedrock.reply = lambda a: tool_reply(
        [
            {
                "code": "name_differs",
                "statement": "The note names the borrower and the pay stub another person.",
                "places": [
                    place("D1", "The borrower Dana Testperson promises to pay"),
                    place("D3", f"Employee: {OTHER}"),
                ],
            }
        ]
    )
    package_id = w.package(envelope(), application(), stub(OTHER), front(), back(OTHER.upper()))
    answer = w.run(package_id)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["package_id"] == str(package_id)
    # A file has no name: the kind its person chose, in fixed words.
    assert [d["file_name"] for d in body["document_list"]] == [
        "Envelope",
        "Loan application",
        "Pay stub",
        "ID (front)",
        "ID (back)",
    ]
    by_code, by_model = body["finding_list"]
    assert (by_code["source"], by_code["code"]) == ("code", "name_differs")
    assert "the barcode on page 1" in by_code["statement"]
    # The one place that no page prints says so; every other place has no such key.
    marked = [p for p in by_code["places"] if "barcode" in p]
    assert marked == [
        {"document": 5, "page": 1, "quote": OTHER.upper(), "barcode": True},
    ]
    assert by_model["source"] == "model"
    assert all(set(p) == {"document", "page", "quote"} for p in by_model["places"])

    # Where the commentary is: under the package's own prefix of the cases bucket.
    key = keys.cases_commentary_key(package_id, uuid.UUID(body["id"]))
    assert list(w.objects.records)[-1] == key
    record = json.loads(w.objects.records[key])
    assert record["package_id"] == str(package_id)
    assert record["findings"][0]["places"][-1]["barcode"] is True
    # Never in the archive bucket: no session of it was asked for, and nothing written.
    assert w.storage.asked == [] and w.log.objects == {}
    tenant = w.db.tenants["a"]
    assert w.storage.packages_asked == [
        (tenant, TEXT, "analysis_package", package_id),
        (tenant, COMMENTARY, "analysis_record", package_id),
    ]

    again = w.req("GET", f"/api/analyses/{body['id']}").json()
    assert again == body
    listed = w.req("GET", "/api/analyses").json()
    assert (listed[0]["id"], listed[0]["package_id"]) == (body["id"], str(package_id))


@requires_db
def test_the_model_is_sent_page_texts_and_nothing_that_names_a_file_a_kind_or_the_barcode(
    w: World,
) -> None:
    package_id = w.package(envelope(), application(), back("CARDHOLDER ONLYINBARCODE"))
    assert w.run(package_id).status_code == 200
    [arguments] = w.bedrock.sent
    text = json.dumps(arguments)
    assert "PROMISSORY NOTE" in text and "BACK OF A LICENSE" in text
    for never in (str(package_id), "ONLYINBARCODE", "ID (back)", "id_back", "Loan application D"):
        assert never not in text, never
    for value in json.loads(w.objects.texts[package_id])["files"]:
        assert value["file_id"] not in text


@requires_db
def test_the_database_keeps_counts_codes_and_ids_and_no_document_row(w: World) -> None:
    package_id = w.package(envelope(), application(), stub(OTHER))
    body = w.run(package_id).json()
    rows = w.db.rows(
        "SELECT package_id, documents, pages, findings_code, result_key, status "
        "FROM assay.analyses WHERE id = %s",
        body["id"],
    )
    assert rows == [(package_id, 3, 4, 1, f"commentary/{package_id}/{body['id']}.json", "complete")]
    assert (
        w.db.rows("SELECT * FROM assay.analysis_documents WHERE analysis_id = %s", body["id"]) == []
    )
    stored = "\n".join(
        str(r)
        for table in ("analyses", "analysis_findings", "ai_usage", "audit_log", "packages")
        for r in w.db.rows(f"SELECT to_jsonb(t) FROM assay.{table} t")
    )
    for word in PLANTED:
        assert word not in stored, word
    [(job, cost)] = w.db.rows(
        "SELECT job, cost FROM assay.ai_usage WHERE analysis_id = %s", body["id"]
    )
    assert job == "analysis" and cost > 0
    [(detail, target)] = w.db.rows(
        "SELECT detail, target_id FROM assay.audit_log "
        "WHERE action = 'contract_analysis_run' AND target_id = %s",
        body["id"],
    )
    assert detail["package_id"] == str(package_id) and detail["documents"] == 3
    assert target == body["id"]


# --- What stops one ------------------------------------------------------------------------------


@requires_db
@pytest.mark.parametrize(
    ("made", "status", "code"),
    [
        ({"status": "uploading", "read": None}, 409, "package_not_ready"),
        ({"status": "withdrawn"}, 409, "package_not_ready"),
        ({"status": "refused"}, 409, "package_not_ready"),
        ({"status": "expired"}, 409, "package_not_ready"),
        ({"read": None}, 409, "package_not_read"),
        ({"read": "failed"}, 409, "package_read_failed"),
        ({"tenant": "b"}, 404, "package_not_found"),
        ({"head": {"schema": 9}}, 502, "package_text_unavailable"),
        ({"head": {"package_id": str(uuid.uuid4())}}, 502, "package_text_unavailable"),
    ],
)
def test_a_package_that_cannot_be_analysed_is_refused_before_any_call(
    w: World, made: dict[str, Any], status: int, code: str
) -> None:
    package_id = w.package(application(), **made)
    answer = w.run(package_id)
    assert (answer.status_code, answer.json()["detail"]) == (status, code)
    assert w.bedrock.sent == [] and w.objects.records.get(str(package_id)) is None
    if status != 502:
        # Nothing of storage was asked for.
        assert w.storage.packages_asked == [] and w.objects.asked == []
    assert w.db.rows("SELECT 1 FROM assay.analyses WHERE package_id = %s", package_id) == []


@requires_db
def test_an_unknown_package_and_a_storage_service_that_does_not_answer(w: World) -> None:
    assert w.run(uuid.uuid4()).json()["detail"] == "package_not_found"
    package_id = w.package(application())
    w.storage.down = True
    answer = w.run(package_id)
    assert (answer.status_code, answer.json()["detail"]) == (503, "storage_unavailable")
    assert w.bedrock.sent == []


@requires_db
def test_a_package_that_ends_between_the_two_questions_is_not_ready(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    package_id = w.package(application())

    def ended(*_: Any) -> StorageContext:
        raise TssRequestError(409, "package_not_ready")

    monkeypatch.setattr(w.storage, "package", ended)
    answer = w.run(package_id)
    assert (answer.status_code, answer.json()["detail"]) == (409, "package_not_ready")


@requires_db
def test_nobody_else_analyses_an_admins_package_or_sees_what_was_made_of_it(w: World) -> None:
    package_id = w.package(application(), stub())
    refused = w.run(package_id, "a-user")
    assert (refused.status_code, refused.json()["detail"]) == (404, "package_not_found")
    for sub in ("m-admin", "m-user"):
        assert w.run(package_id, sub).status_code == 403
    assert w.run(package_id, "b-admin").json()["detail"] == "package_not_found"
    assert w.bedrock.sent == []
    made = w.run(package_id).json()["id"]
    for sub in ("a-user", "b-admin", "b-user"):
        assert w.req("GET", f"/api/analyses/{made}", sub).status_code == 404, sub
        assert made not in w.req("GET", "/api/analyses", sub).text, sub
    for sub in ("m-admin", "m-user"):
        assert w.req("GET", f"/api/analyses/{made}", sub).status_code == 403


@requires_db
def test_documents_or_a_package_and_never_both_or_neither(w: World) -> None:
    package_id = w.package(application())
    bodies: tuple[dict[str, Any], ...] = (
        {},
        {"document_ids": [str(uuid.uuid4())], "package_id": str(package_id)},
        {"document_ids": []},
        {"package_id": None},
    )
    for body in bodies:
        assert w.req("POST", "/api/analyses", json=body).status_code == 422, body


@requires_db
def test_an_envelope_type_that_is_not_the_tenants_stops_a_package_too(w: World) -> None:
    package_id = w.package(application())
    answer = w.run(package_id, envelope_type_id=str(uuid.uuid4()))
    assert (answer.status_code, answer.json()["detail"]) == (404, "envelope_type_not_found")
    assert w.objects.asked == [] and w.bedrock.sent == []


@requires_db
def test_a_packages_envelope_is_checked_against_one_of_the_tenants_types(w: World) -> None:
    """The envelope alone, by code: the application beside it is not a form of the envelope,
    and nothing of the type is in the model's request."""
    made = w.req(
        "POST",
        "/api/envelope-types",
        json={
            "code": "EPACKQ",
            "title": "Qorvath draft set",
            "forms": [{"built_in_form": "paystub"}, {"built_in_form": "loan_application"}],
        },
    )
    assert made.status_code == 201, made.text
    of_type = made.json()["id"]
    inside = envelope() | {
        "parts": [
            {
                "form_type": "paystub",
                "start_page": 1,
                "end_page": 1,
                "method": "rule",
                "confidence": None,
                "fields": [],
            }
        ]
    }
    answer = w.run(w.package(application(), inside), envelope_type_id=of_type)
    assert answer.status_code == 200, answer.text
    checked = answer.json()["type_check"]
    assert [(f["built_in"], f["state"], f["documents"]) for f in checked["forms"]] == [
        ("paystub", "present", [2]),
        ("loan_application", "not_found", []),
    ]
    assert checked["forms_missing"] == 1
    assert "Qorvath" not in sent_text(w) and "EPACKQ" not in sent_text(w)

    # A package that cannot be held against a type says why, before any call.
    w.bedrock.sent.clear()
    for files, code in (
        ([application()], "package_has_no_envelope"),
        ([envelope()], "package_forms_not_told_apart"),
    ):
        refused = w.run(w.package(*files), envelope_type_id=of_type)
        assert (refused.status_code, refused.json()["detail"]) == (409, code)
    assert w.bedrock.sent == []
    # Without a type, each is analysed as before, and there is no check.
    plain = w.run(w.package(envelope()))
    assert plain.status_code == 200 and plain.json().get("type_check") is None


@requires_db
def test_a_commentary_that_cannot_be_stored_is_not_shown_and_the_call_is_recorded(
    w: World,
) -> None:
    package_id = w.package(application(), stub(OTHER))
    w.objects.down = True
    body = w.run(package_id).json()
    assert (body["status"], body["error"]) == ("failed", "record_not_stored")
    assert body["finding_list"] == [] and body["findings"] == 0
    assert w.db.rows(
        "SELECT result_key, package_id FROM assay.analyses WHERE id = %s", body["id"]
    ) == [(None, package_id)]
    assert len(w.db.rows("SELECT 1 FROM assay.ai_usage WHERE analysis_id = %s", body["id"])) == 1


@requires_db
def test_a_commentary_outlives_its_packages_files(w: World) -> None:
    package_id = w.package(application(), stub(OTHER))
    made = w.run(package_id).json()
    w.db.execute(
        "UPDATE assay.packages SET status = 'expired', reason = 'period_over', ended_at = now() "
        "WHERE id = %s",
        package_id,
    )
    assert w.req("GET", f"/api/analyses/{made['id']}").json() == made
    assert w.run(package_id).json()["detail"] == "package_not_ready"


# --- The database's own rules (0042) --------------------------------------------------------------


@requires_db
def test_the_database_keeps_each_commentary_in_its_own_place(w: World) -> None:
    package_id, other = w.package(application()), w.package(application())
    of_b = w.package(application(), tenant="b")
    admin = w.db.users["a-admin"]

    def insert(package: uuid.UUID | None, key: str | None) -> None:
        one = uuid.uuid4()
        with psycopg.connect(w.db.url) as conn:
            conn.execute(
                "INSERT INTO assay.analyses (id, tenant_id, requested_by, status, model_id, "
                "documents, pages, check_version, result_key, error_code, package_id) "
                "VALUES (%s, %s, %s, %s, %s, 1, 1, 2, %s, %s, %s)",
                (
                    one,
                    w.db.tenants["a"],
                    admin,
                    "failed" if key is None else "complete",
                    TEST_INGEST_MODEL,
                    None if key is None else key.replace("{id}", str(one)),
                    "record_not_stored" if key is None else None,
                    package,
                ),
            )
            conn.rollback()

    insert(None, "chat/analysis/{id}.json")
    insert(package_id, f"commentary/{package_id}/{{id}}.json")
    insert(package_id, None)
    for package, key in (
        (package_id, "chat/analysis/{id}.json"),
        (package_id, f"commentary/{other}/{{id}}.json"),
        (package_id, f"commentary/{package_id}/{uuid.uuid4()}.json"),
        (package_id, f"summary/{package_id}/{{id}}.json"),
        (None, f"commentary/{package_id}/{{id}}.json"),
    ):
        with pytest.raises(psycopg.errors.CheckViolation, match="ck_analyses_package"):
            insert(package, key)
    for stranger in (of_b, uuid.uuid4()):
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            insert(stranger, f"commentary/{stranger}/{{id}}.json")


@requires_db
def test_only_the_tenants_role_has_the_new_column_and_no_view_shows_it(w: World) -> None:
    holders = w.db.rows(
        "SELECT DISTINCT grantee, privilege_type FROM information_schema.column_privileges "
        "WHERE table_schema = 'assay' AND table_name = 'analyses' AND column_name = 'package_id' "
        "AND grantee NOT IN ('migrator', 'postgres', 'rds_master_test') ORDER BY 1, 2"
    )
    # The lookup role reads it since migration 0044 (which tenants have a record past its
    # period): the tenant alone leaves that function.
    assert holders == [
        ("app_tenant", "INSERT"),
        ("app_tenant", "SELECT"),
        ("pipeline_lookup", "SELECT"),
    ]
    views = w.db.rows("SELECT viewname FROM pg_views WHERE definition LIKE '%%analyses%%'")
    assert views == []


# --- The objects' own keys, with no database ---------------------------------------------------


def ctx(access: StorageAccess, package_id: uuid.UUID | None) -> StorageContext:
    return context(uuid.uuid4(), access).model_copy(update={"package_id": package_id})


def test_each_context_reaches_its_own_records_and_no_other() -> None:
    one, other, record = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    check_record_key(ctx(COMMENTARY, one), keys.cases_commentary_key(one, record))
    check_record_key(ctx(SUMMARY, one), keys.cases_summary_key(one, record))
    refused: Sequence[tuple[StorageAccess, uuid.UUID | None, str]] = (
        (COMMENTARY, one, keys.cases_summary_key(one, record)),
        (SUMMARY, one, keys.cases_commentary_key(one, record)),
        (COMMENTARY, one, keys.cases_commentary_key(other, record)),
        (COMMENTARY, one, keys.cases_text_key(one)),
        (COMMENTARY, one, keys.cases_upload_key(one, record)),
        (COMMENTARY, one, keys.analysis_key(record)),
        (COMMENTARY, None, keys.cases_commentary_key(one, record)),
        (TEXT, one, keys.cases_commentary_key(one, record)),
        (StorageAccess.CHAT, one, keys.cases_commentary_key(one, record)),
    )
    for access, package_id, key in refused:
        with pytest.raises(ValueError, match="own prefix"):
            check_record_key(ctx(access, package_id), key)
    for access in (COMMENTARY, SUMMARY, StorageAccess.READ, StorageAccess.CASE_UPLOAD):
        with pytest.raises(ValueError, match="CASE_TEXT_READ"):
            S3PackageObjects().text(ctx(access, one))


def test_the_shared_module_names_neither_page() -> None:
    source = Path(package_objects.__file__).read_text("utf-8")
    code = source.split('"""', 2)[2]
    for engine in ("analysis", "assay_api.summary", "import summary", "package_docs", "envelope"):
        assert engine not in code, engine
    assert "delete" not in code and "list_" not in code


def test_the_applicant_is_the_made_up_one() -> None:
    assert APPLICANT.endswith("Testperson") and OTHER.endswith("Otherperson")


@requires_db
def test_migration_0042_gains_one_column_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0041")
        before = state(name)
        _migrate(name, "0042")
        after = state(name)
        changed = {key for key in before if before[key] != after[key]}
        assert not changed & {"functions", "routines", "policies"}, changed
        _migrate(name, "0041", down=True)
        assert state(name) == before
        _migrate(name, "0042")
        assert state(name) == after
    finally:
        _drop_database(name)
