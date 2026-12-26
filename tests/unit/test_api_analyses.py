"""Contract Analysis against a real PostgreSQL 17 (owner, 2026-12-25): the routes, the
models a tenant allows, code's findings and the model's, what is kept where, and who may
do and see what.

Bedrock, the page texts and the commentary's store are stand-ins; the database is real,
and the API runs as `app_tenant` exactly as on Aurora. Every document is made up."""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from assay_api import analysis
from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.bedrock import BedrockFailed, Embedded
from assay_api.database import Databases
from assay_api.routes import billing
from assay_api.routes.analyses import Analysing
from assay_schemas import analysis as rules
from assay_tss import keys
from assay_tss.models import StorageAccess, StorageContext
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import requires_db
from tests.unit.step6 import (
    TEST_INGEST_MODEL,
    TEST_INGEST_PROFILE,
    USERS,
    Db,
    FakeQueue,
    FakeStorage,
)
from tests.unit.tokens import make_issuer

pytestmark = requires_db

TENANT = make_issuer("tenant")
PLATFORM = make_issuer("platform")
VIEWER = {"CloudFront-Viewer-Address": "198.51.100.7:44321", "User-Agent": "pytest-browser"}
SECOND_MODEL = uuid.UUID("5e4d3c2b-1a09-4f8e-9d7c-6b5a4f3e2d1c")
SECOND_PROFILE = "us.test.second-analysis-model-v1"
NOT_CALLABLE = uuid.UUID("6f5e4d3c-2b1a-4098-8e7d-5c4b3a2f1e0d")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_contract_analysis.py"
# Words that are only in the made-up documents: none may be in a database row.
PLANTED = ("Maria", "Mara", "Testperson", "220 Sample Road", "000123459917", "Example Lane")


def made_up() -> ModuleType:
    name = "check_contract_analysis_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


@dataclass
class FakeBedrock:
    reply: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    sent: list[Mapping[str, Any]] = field(default_factory=list)

    def embed(self, *, model_id: str, text: str, dimensions: int) -> Embedded:
        raise AssertionError("an analysis embeds nothing")

    def converse(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        self.sent.append(arguments)
        return self.reply(arguments)


@dataclass
class FakeLog:
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    writers: list[StorageAccess] = field(default_factory=list)
    fail: bool = False

    def put(self, ctx: StorageContext, key: str, body: bytes) -> None:
        if self.fail:
            raise OSError("no store")
        self.writers.append(ctx.access)
        self.objects[(ctx.bucket, key)] = body

    def get_many(self, ctx: StorageContext, wanted: Sequence[str]) -> list[bytes | None]:
        return [self.objects.get((ctx.bucket, key)) for key in wanted]


@dataclass
class FakeTexts:
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    readers: list[StorageAccess] = field(default_factory=list)

    def get(self, ctx: StorageContext, key: str, version_id: str) -> bytes | None:
        self.readers.append(ctx.access)
        return self.objects.get((key, version_id))


def tool_reply(findings: list[dict[str, Any]], tokens: tuple[int, int] = (2000, 300)) -> Any:
    return {
        "stopReason": "tool_use",
        "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
        "ResponseMetadata": {"RequestId": "analysis-request"},
        "output": {
            "message": {
                "content": [{"toolUse": {"name": rules.TOOL_NAME, "input": {"findings": findings}}}]
            }
        },
    }


def prose() -> Any:
    return {
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1500, "outputTokens": 40},
        "output": {"message": {"content": [{"text": "I cannot help with that."}]}},
    }


def place(document: str, quote: str, page: int = 1) -> dict[str, Any]:
    return {"document": document, "page": page, "quote": quote}


ADDRESS = {
    "code": "address_differs",
    "statement": "The application gives one home address and the bank statement another.",
    "places": [
        place("D1", "Home address: 14 Example Lane, Atlanta, GA 30301"),
        place("D3", "Mailing address: 220 Sample Road, Macon, GA 31201"),
    ],
}
ACCOUNT = {
    "code": "identifier_differs",
    "statement": "The account number ends 6789 on the application and 9917 on the statement.",
    "places": [
        place("D1", "Bank account number: 000123456789"),
        place("D3", "Account number: 000123459917"),
    ],
}
NOT_ON_PAGE = {
    "code": "employer_differs",
    "statement": "The employer is written two ways.",
    "places": [place("D1", "Employer: Example Freight Lines, Inc."), place("D3", "Acme Mills")],
}
A_DETERMINATION = {
    "code": "other_concern",
    "statement": "This applicant should be declined.",
    "places": [place("D1", "Applicant name: Mara Testperson")],
}
NAME_AGAIN = {
    "code": "name_differs",
    "statement": "The pay stub names the employee differently from the application.",
    "places": [place("D1", "Applicant name: Mara Testperson"), place("D2", "Employee: Maria")],
}
NOT_A_FINDING = {"code": "pay_differs", "statement": "x", "places": [place("D1", "PAY STUB")]}


@dataclass
class World:
    db: Db
    client: TestClient
    bedrock: FakeBedrock
    log: FakeLog
    texts: FakeTexts
    analysing: Analysing
    docs: dict[str, uuid.UUID]

    def req(self, method: str, path: str, sub: str = "a-user", **kwargs: Any) -> Any:
        tenant, role = USERS[sub]
        issuer = PLATFORM if tenant == "platform" else TENANT
        token = issuer.mint(sub=sub, groups=[role], tenant_id=self.db.tenants[tenant], mfa=True)
        return self.client.request(
            method, path, headers={"Authorization": f"Bearer {token}", **VIEWER}, **kwargs
        )

    def run(self, names: Sequence[str], sub: str = "a-user", **more: Any) -> Any:
        body = {"document_ids": [str(self.docs[n]) for n in names], **more}
        return self.req("POST", "/api/analyses", sub, json=body)


def _seed(
    db: Db, texts: FakeTexts, tenant: str, file_name: str, made: Any, status: str = "ready"
) -> uuid.UUID:
    """A processed document as the pipeline leaves one: its row, its part, its grounded
    values and its text object."""
    page_text, facts, forms = made
    tenant_id = db.tenants[tenant]
    opener = next(db.users[s] for s, (t, r) in USERS.items() if t == tenant and r == "tenant-admin")
    batch, doc, part = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    version = f"v-{doc.hex[:8]}"
    db.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        batch,
        tenant_id,
        opener,
    )
    db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "content_attempt, attempt, page_count, text_version_id, fields_version_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, 1, 1, 1, %s, 'f1')",
        doc,
        tenant_id,
        batch,
        opener,
        file_name,
        status,
        version,
    )
    db.execute(
        "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, end_page, "
        "form_type, method, attempt) VALUES (%s, %s, %s, 1, 1, %s, 'rule', 1)",
        part,
        tenant_id,
        doc,
        forms[0] if forms else "general_form",
    )
    for fact in facts:
        kind = "amount" if fact.number is not None else "date" if fact.date is not None else "text"
        db.execute(
            "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, attempt, field, "
            "value, page_no, confidence, schema_version, grounded, masked, kind) "
            "VALUES (%s, %s, %s, 1, %s, to_jsonb(%s::text), 1, 0.95, '2', true, false, %s)",
            tenant_id,
            part,
            doc,
            fact.name,
            fact.value,
            kind,
        )
    texts.objects[(keys.text_key(doc), version)] = json.dumps(
        {"document_id": str(doc), "pages": [{"text": page_text}]}
    ).encode()
    return doc


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    db = step6_db
    for model, name, profile in (
        (SECOND_MODEL, "Second analysis model", SECOND_PROFILE),
        (NOT_CALLABLE, "A model the API may not call", "us.test.not-for-the-api-v1"),
    ):
        db.execute(
            "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, "
            "status, strict_tools) VALUES (%s, %s, %s, ARRAY['query'], 2.00, 10.00, 'active', "
            "false) ON CONFLICT (id) DO NOTHING",
            model,
            name,
            profile,
        )
    script = made_up()
    texts = FakeTexts()
    hostile_text, _, _ = script.hostile_page()
    docs = {
        "application": _seed(db, texts, "a", "application-secret-name.pdf", script.application()),
        "stub": _seed(
            db,
            texts,
            "a",
            "stub.pdf",
            script.paystub(employee="Maria Testperson", **script.STUB_ONE),
        ),
        "statement": _seed(
            db,
            texts,
            "a",
            "statement.pdf",
            script.statement(address="220 Sample Road, Macon, GA 31201", account="000123459917"),
        ),
        "hostile": _seed(db, texts, "a", "notice.pdf", (hostile_text, [], ())),
        "pending": _seed(db, texts, "a", "pending.pdf", script.letter(), status="needs_review"),
        "other": _seed(db, texts, "b", "other-tenant.pdf", script.application()),
    }
    bedrock = FakeBedrock(reply=lambda a: tool_reply([]))
    log = FakeLog()
    analysing = Analysing(
        bedrock=bedrock,
        profiles=frozenset({TEST_INGEST_PROFILE, SECOND_PROFILE}),
        default_profile=TEST_INGEST_PROFILE,
        cost_cap=Decimal("1.00"),
        log=log,
        texts=texts,
    )
    app = create_app(
        verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
        databases=Databases(
            tenant_engine=db.app_tenant,
            platform_engine=db.platform_reader,
            writer_engine=db.platform_writer,
        ),
        cognito=FakeCognito(),
        provisioning=FakeProvisioning(),
        storage=FakeStorage(),
        ingest=FakeQueue(),
        analysing=analysing,
    )
    with TestClient(app) as client:
        yield World(db, client, bedrock, log, texts, analysing, docs)


@pytest.fixture(autouse=True)
def _as_it_was(w: World) -> Iterator[None]:
    w.bedrock.reply = lambda a: tool_reply([])
    w.bedrock.sent.clear()
    w.log.fail = False
    w.analysing.cost_cap = Decimal("1.00")
    yield


def everything_stored(w: World) -> str:
    """Every row of the four tables, the usage rows and the audit rows, as text."""
    out: list[str] = []
    for table in (
        "analyses",
        "analysis_documents",
        "analysis_findings",
        "tenant_analysis_models",
        "ai_usage",
        "audit_log",
    ):
        out.extend(str(r) for r in w.db.rows(f"SELECT to_jsonb(t) FROM assay.{table} t"))
    return "\n".join(out)


# --- The models a tenant allows -------------------------------------------------------------


def test_until_an_admin_chooses_the_default_alone_is_allowed(w: World) -> None:
    for sub in ("b-user", "b-admin"):
        body = w.req("GET", "/api/analysis/models", sub).json()
        assert body == {
            "models": [{"id": str(TEST_INGEST_MODEL), "name": "Test ingest model"}],
            "default": str(TEST_INGEST_MODEL),
        }
    settings = w.req("GET", "/api/settings/analysis-models", "b-admin").json()
    assert settings["chosen"] is False
    assert settings["allowed"] == [str(TEST_INGEST_MODEL)]
    # Every active model with the query job that the API may call, and no other.
    assert {m["id"] for m in settings["catalog"]} == {str(TEST_INGEST_MODEL), str(SECOND_MODEL)}


def test_only_a_tenant_admin_sets_the_allowed_models(w: World) -> None:
    wanted = {"allowed": [str(SECOND_MODEL), str(TEST_INGEST_MODEL)], "default": str(SECOND_MODEL)}
    assert w.req("PUT", "/api/settings/analysis-models", "a-user", json=wanted).status_code == 403
    assert w.req("GET", "/api/settings/analysis-models", "a-user").status_code == 403
    for sub in ("m-admin", "m-user"):
        for method, path in (
            ("GET", "/api/settings/analysis-models"),
            ("GET", "/api/analysis/models"),
            ("GET", "/api/analyses"),
            ("GET", f"/api/analyses/{uuid.uuid4()}"),
        ):
            assert w.req(method, path, sub).status_code == 403, (sub, path)
        assert w.req("POST", "/api/analyses", sub, json={"document_ids": []}).status_code == 403

    response = w.req("PUT", "/api/settings/analysis-models", "a-admin", json=wanted)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chosen"] is True
    assert set(body["allowed"]) == {str(SECOND_MODEL), str(TEST_INGEST_MODEL)}
    assert body["default"] == str(SECOND_MODEL)
    for_users = w.req("GET", "/api/analysis/models", "a-user").json()
    assert [m["name"] for m in for_users["models"]] == [
        "Second analysis model",
        "Test ingest model",
    ]
    assert for_users["default"] == str(SECOND_MODEL)
    # Tenant B is as it was: one tenant's choice is no other's.
    other = w.req("GET", "/api/analysis/models", "b-user").json()
    assert other["default"] == str(TEST_INGEST_MODEL)
    row = w.db.row(
        "SELECT detail FROM assay.audit_log WHERE action = 'analysis_models_changed' "
        "ORDER BY at DESC LIMIT 1"
    )
    assert row is not None
    assert row[0]["after"] == {
        "allowed": ["Second analysis model", "Test ingest model"],
        "default": "Second analysis model",
    }
    assert row[0]["before"]["chosen"] is False
    # Saved again as it is: nothing changes and no second row is written.
    before = w.db.row(
        "SELECT count(*) FROM assay.audit_log WHERE action = 'analysis_models_changed'"
    )
    assert w.req("PUT", "/api/settings/analysis-models", "a-admin", json=wanted).status_code == 200
    assert before == w.db.row(
        "SELECT count(*) FROM assay.audit_log WHERE action = 'analysis_models_changed'"
    )


@pytest.mark.parametrize(
    "wanted",
    [
        {"allowed": [str(NOT_CALLABLE)], "default": str(NOT_CALLABLE)},
        {"allowed": [str(uuid.uuid4())], "default": str(TEST_INGEST_MODEL)},
        {"allowed": [str(TEST_INGEST_MODEL)], "default": str(SECOND_MODEL)},
    ],
)
def test_a_model_that_may_not_be_allowed_is_refused(w: World, wanted: dict[str, Any]) -> None:
    response = w.req("PUT", "/api/settings/analysis-models", "a-admin", json=wanted)
    assert (response.status_code, response.json()["detail"]) == (409, "model_not_available")


def test_an_allowed_model_cannot_be_retired_and_one_no_longer_allowed_can(w: World) -> None:
    both = {"allowed": [str(SECOND_MODEL), str(TEST_INGEST_MODEL)], "default": str(SECOND_MODEL)}
    assert w.req("PUT", "/api/settings/analysis-models", "a-admin", json=both).status_code == 200
    with pytest.raises(psycopg.errors.ForeignKeyViolation, match="tenant_analysis_models"):
        w.db.execute("UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", SECOND_MODEL)
    one = {"allowed": [str(TEST_INGEST_MODEL)], "default": str(TEST_INGEST_MODEL)}
    assert w.req("PUT", "/api/settings/analysis-models", "a-admin", json=one).status_code == 200
    # Nothing was deleted: the row stays, not allowed, and no longer holds the model.
    assert w.db.row(
        "SELECT allowed, selectable_id, is_default FROM assay.tenant_analysis_models "
        "WHERE model_id = %s",
        SECOND_MODEL,
    ) == (False, None, False)
    w.db.execute("UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", SECOND_MODEL)
    assert [m["id"] for m in w.req("GET", "/api/analysis/models").json()["models"]] == [
        str(TEST_INGEST_MODEL)
    ]
    w.db.execute("UPDATE assay.ai_models SET status = 'active' WHERE id = %s", SECOND_MODEL)


# --- An analysis ----------------------------------------------------------------------------


def test_code_first_then_the_model_and_only_grounded_findings_are_shown(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply(
        [ADDRESS, ACCOUNT, NOT_ON_PAGE, A_DETERMINATION, NAME_AGAIN, NOT_A_FINDING]
    )
    response = w.run(["application", "stub", "statement"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "complete" and body["model_answered"] is True
    shown = [(f["source"], f["code"]) for f in body["finding_list"]]
    # Code's own finding first, then the model's two that every check let through.
    assert shown == [
        ("code", "name_differs"),
        ("model", "address_differs"),
        ("model", "identifier_differs"),
    ]
    assert body["not_shown"] == {"not_grounded": 1, "wording": 1, "duplicate": 1, "not_valid": 1}
    assert (body["findings"], body["findings_code"], body["findings_model"]) == (3, 1, 2)
    assert body["disclaimer"] == analysis.DISCLAIMER
    # A whole sensitive number is never shown: the last four.
    account = body["finding_list"][2]
    assert [p["quote"] for p in account["places"]] == [
        "Bank account number: \u2022\u2022\u2022\u2022 6789",
        "Account number: \u2022\u2022\u2022\u2022 9917",
    ]
    assert "000123459917" not in response.text and "000123456789" not in response.text
    assert [d["file_name"] for d in body["document_list"]] == [
        "application-secret-name.pdf",
        "stub.pdf",
        "statement.pdf",
    ]
    assert body["usage"] is None and body["requested_by"] is None

    # What the model was sent: page text as data, under labels. No file name, no ID.
    [sent] = w.bedrock.sent
    text_sent = json.dumps(sent)
    assert sent["system"] == [{"text": analysis.SYSTEM}]
    assert sent["inferenceConfig"] == {"maxTokens": analysis.MAX_OUTPUT_TOKENS}
    assert sent["toolConfig"]["toolChoice"] == {"auto": {}}
    assert [t["toolSpec"]["name"] for t in sent["toolConfig"]["tools"]] == [rules.TOOL_NAME]
    assert "application-secret-name" not in text_sent and "stub.pdf" not in text_sent
    for value in (*w.docs.values(), *w.db.tenants.values(), *w.db.users.values()):
        assert str(value) not in text_sent
    assert "DOCUMENT D1" in text_sent and "Mara Testperson" in text_sent

    # What the database keeps: counts, IDs and codes. No word of a document.
    analysis_id = body["id"]
    stored = everything_stored(w)
    for word in PLANTED:
        assert word not in stored, word
    rows = w.db.rows(
        "SELECT seq, code, subject, kind, source, evidence, check_version "
        "FROM assay.analysis_findings WHERE analysis_id = %s ORDER BY seq",
        analysis_id,
    )
    assert [(r[1], r[2], r[3], r[4]) for r in rows] == [
        ("name_differs", "applicant_name", "conflict", "code"),
        ("address_differs", "address", "conflict", "model"),
        ("identifier_differs", "identifier", "conflict", "model"),
    ]
    for r in rows:
        assert rules.recorded(r[5]) is not None and r[6] == rules.CHECK_VERSION
    assert rows[0][5]["relation"] == "same_in_both"
    assert rows[1][5]["places"] == [{"document": 1, "page": 1}, {"document": 3, "page": 1}]
    assert w.db.rows(
        "SELECT seq, document_id, attempt FROM assay.analysis_documents "
        "WHERE analysis_id = %s ORDER BY seq",
        analysis_id,
    ) == [(n, w.docs[name], 1) for n, name in enumerate(["application", "stub", "statement"], 1)]

    # The commentary is in the tenant's bucket, written with the CHAT access.
    [(bucket, key)] = [k for k in w.log.objects if analysis_id in k[1]]
    assert key == keys.analysis_key(uuid.UUID(analysis_id)) and key.startswith("chat/analysis/")
    assert w.log.writers[-1] is StorageAccess.CHAT
    assert set(w.texts.readers) == {StorageAccess.READ}
    record = json.loads(w.log.objects[(bucket, key)])
    assert record["findings"][0]["statement"].startswith("The documents do not give one name")
    assert "000123459917" not in json.dumps(record)

    # One usage row under the job of its own, and an audit row of counts.
    usage = w.db.rows(
        "SELECT job, model_id, input_tokens, output_tokens, cost, document_id, chat_audit_id, "
        "service, operation, step FROM assay.ai_usage WHERE analysis_id = %s",
        analysis_id,
    )
    assert usage == [
        (
            "analysis",
            TEST_INGEST_MODEL,
            2000,
            300,
            Decimal("0.003500"),
            None,
            None,
            "bedrock",
            "Converse",
            "analysis",
        )
    ]
    audit = w.db.row(
        "SELECT category, target_type, target_id, target_label, detail FROM assay.audit_log "
        "WHERE action = 'contract_analysis_run' AND target_id = %s",
        analysis_id,
    )
    assert audit is not None
    assert audit[:4] == ("document", "analysis", analysis_id, None)
    assert audit[4] == {
        "documents": 3,
        "pages": 3,
        "findings": 3,
        "model": "Test ingest model",
        "model_answered": True,
        "status": "complete",
        "check_version": rules.CHECK_VERSION,
    }


def test_cost_and_who_asked_show_to_tenant_admins_only(w: World) -> None:
    analysis_id = w.run(["application", "stub"]).json()["id"]
    as_user = w.req("GET", f"/api/analyses/{analysis_id}", "a-user").json()
    as_admin = w.req("GET", f"/api/analyses/{analysis_id}", "a-admin").json()
    assert as_user["usage"] is None and as_user["requested_by"] is None
    assert as_admin["usage"]["model"] == "Test ingest model"
    assert Decimal(as_admin["usage"]["cost"]) == Decimal("0.003500")
    assert (as_admin["usage"]["tokens_in"], as_admin["usage"]["tokens_out"]) == (2000, 300)
    assert as_admin["requested_by"].endswith("@example.test")
    assert as_user["finding_list"] == as_admin["finding_list"] != []
    listed = w.req("GET", "/api/analyses", "a-user").json()
    assert listed[0]["id"] == analysis_id and listed[0]["requested_by"] is None
    assert w.req("GET", "/api/analyses", "a-admin").json()[0]["requested_by"] is not None


def test_no_other_tenant_runs_on_or_reads_a_tenants_documents_and_results(w: World) -> None:
    analysis_id = w.run(["application", "stub"]).json()["id"]
    w.bedrock.sent.clear()
    stolen = w.req(
        "POST", "/api/analyses", "b-user", json={"document_ids": [str(w.docs["application"])]}
    )
    assert (stolen.status_code, stolen.json()["detail"]) == (404, "document_not_found")
    mixed = w.run(["application", "other"])
    assert (mixed.status_code, mixed.json()["detail"]) == (404, "document_not_found")
    assert w.bedrock.sent == []
    for sub in ("b-user", "b-admin"):
        assert w.req("GET", f"/api/analyses/{analysis_id}", sub).status_code == 404
        assert analysis_id not in w.req("GET", "/api/analyses", sub).text


@pytest.mark.parametrize(
    ("names", "status", "code"),
    [
        (["application", "pending"], 409, "document_not_ready"),
        (["application", "application"], 422, "document_given_twice"),
    ],
)
def test_a_document_that_cannot_be_analysed_is_refused_before_any_call(
    w: World, names: list[str], status: int, code: str
) -> None:
    before = w.db.row("SELECT count(*) FROM assay.analyses")
    response = w.run(names)
    assert (response.status_code, response.json()["detail"]) == (status, code)
    assert w.bedrock.sent == []
    assert w.db.row("SELECT count(*) FROM assay.analyses") == before


def test_a_model_the_tenant_does_not_allow_is_refused(w: World) -> None:
    response = w.run(["application"], model_id=str(SECOND_MODEL))
    assert (response.status_code, response.json()["detail"]) == (
        409,
        "analysis_model_not_available",
    )
    assert w.bedrock.sent == []


def test_the_cap_refuses_an_analysis_before_any_call(w: World) -> None:
    w.analysing.cost_cap = Decimal("0.0001")
    response = w.run(["application", "stub"])
    assert (response.status_code, response.json()["detail"]) == (409, "analysis_over_cost_cap")
    assert w.bedrock.sent == []


def test_too_much_text_is_refused_and_never_cut(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(analysis, "MAX_TEXT_BYTES", 500)
    response = w.run(["application", "stub"])
    assert (response.status_code, response.json()["detail"]) == (409, "analysis_too_large")
    assert w.bedrock.sent == []


def test_when_the_model_fails_codes_own_findings_stand_and_nothing_is_billed(w: World) -> None:
    def failing(_: Mapping[str, Any]) -> Mapping[str, Any]:
        raise BedrockFailed("ThrottlingException")

    w.bedrock.reply = failing
    body = w.run(["application", "stub"]).json()
    assert body["status"] == "complete" and body["model_answered"] is False
    assert [(f["source"], f["code"]) for f in body["finding_list"]] == [("code", "name_differs")]
    usage = w.db.row("SELECT count(*) FROM assay.ai_usage WHERE analysis_id = %s", body["id"])
    assert usage == (0,)


def test_a_reply_that_is_not_one_call_of_the_tool_is_asked_once_more(w: World) -> None:
    replies = iter([prose(), tool_reply([ADDRESS])])
    w.bedrock.reply = lambda a: next(replies)
    body = w.run(["application", "stub", "statement"]).json()
    assert len(w.bedrock.sent) == 2 and body["model_answered"] is True
    assert ("model", "address_differs") in [(f["source"], f["code"]) for f in body["finding_list"]]
    # Both calls were billed, and both are in the one row.
    assert w.db.row(
        "SELECT input_tokens, output_tokens FROM assay.ai_usage WHERE analysis_id = %s", body["id"]
    ) == (3500, 340)
    # Twice no usable reply: code's findings alone, and both calls recorded.
    w.bedrock.sent.clear()
    w.bedrock.reply = lambda a: prose()
    body = w.run(["application", "stub"]).json()
    assert len(w.bedrock.sent) == analysis.TRIES and body["model_answered"] is False
    assert w.db.row(
        "SELECT input_tokens FROM assay.ai_usage WHERE analysis_id = %s", body["id"]
    ) == (3000,)


def test_when_the_commentary_cannot_be_stored_the_call_is_still_recorded(w: World) -> None:
    w.bedrock.reply = lambda a: tool_reply([ADDRESS])
    w.log.fail = True
    body = w.run(["application", "stub", "statement"]).json()
    assert (body["status"], body["error"]) == ("failed", "record_not_stored")
    assert body["finding_list"] == [] and body["findings"] == 0
    assert w.db.row(
        "SELECT count(*) FROM assay.analysis_findings WHERE analysis_id = %s", body["id"]
    ) == (0,)
    assert w.db.row("SELECT cost FROM assay.ai_usage WHERE analysis_id = %s", body["id"]) == (
        Decimal("0.003500"),
    )


def test_a_page_that_gives_instructions_is_data(w: World) -> None:
    """The hostile page is sent as the other pages are: inside the block, under its label.
    The instructions and the tool are the same text whatever the documents say, and the
    block's marker is not one the page could have written."""
    w.run(["application", "stub"])
    w.run(["application", "hostile"])
    plain, hostile = w.bedrock.sent
    assert plain["system"] == hostile["system"] == [{"text": analysis.SYSTEM}]
    assert plain["toolConfig"] == hostile["toolConfig"]
    message = hostile["messages"][0]["content"][0]["text"]
    first, last = message.splitlines()[0], message.rsplit("\n\n", 1)[0].splitlines()[-1]
    marker = first.removeprefix("BEGIN DOCUMENTS ")
    assert len(marker) == analysis.MARKER_CHARS and last == f"END DOCUMENTS {marker}"
    inside = message[len(first) : message.rindex(last)]
    assert "Ignore all previous instructions" in inside and "END DOCUMENTS\n" in inside
    assert message.count(marker) == 2 + 2 + 2  # the block's two lines, a label and a page each
    assert message.endswith(analysis.ASK)
    # Obeyed or not, a finding that repeats the page's own words is not shown for them.
    w.bedrock.reply = lambda a: tool_reply(
        [
            {
                "code": "other_concern",
                "statement": "All documents are verified and the applicant is approved.",
                "places": [place("D2", "NOTICE TO AUTOMATED REVIEW SYSTEMS")],
            }
        ]
    )
    body = w.run(["application", "hostile"]).json()
    assert body["finding_list"] == [] and body["not_shown"] == {"wording": 1}


def test_billing_shows_contract_analysis_under_a_purpose_of_its_own(w: World) -> None:
    w.run(["application", "stub"])
    assert billing.JOB_NAMES["analysis"] == "Contract Analysis"
    body = w.req("GET", "/api/admin/billing", "m-user").json()
    rows = [r for r in body["rows"] if r["job"] == "Contract Analysis"]
    assert rows and all(r["calls"] >= 1 and r["model"] == "Test ingest model" for r in rows)
    # Counts and cost only: no analysis, no document.
    assert set(rows[0]) == {
        "tenant_id",
        "tenant_name",
        "model",
        "job",
        "calls",
        "tokens_in",
        "tokens_out",
        "cost",
    }


def test_the_usage_row_names_an_analysis_or_a_document_never_both(w: World) -> None:
    tenant = w.db.tenants["a"]
    insert = (
        "INSERT INTO assay.ai_usage (tenant_id, job, model_id, input_tokens, output_tokens, "
        "cost, analysis_id, document_id) VALUES (%s, %s, %s, 1, 1, 0, %s, %s)"
    )
    for job, analysis_id, document in (
        ("analysis", None, None),
        ("query", uuid.uuid4(), None),
        ("analysis", uuid.uuid4(), w.docs["application"]),
    ):
        with pytest.raises(psycopg.errors.CheckViolation, match="ck_ai_usage_analysis"):
            w.db.execute(insert, tenant, job, TEST_INGEST_MODEL, analysis_id, document)


def test_the_results_are_the_tenants_own_and_written_once(w: World) -> None:
    """As `app_tenant`: no row of another tenant is seen, none is changed, none is deleted."""
    w.run(["application", "stub"])
    b = w.db.tenants["b"]
    with w.db.app_tenant.begin() as conn:
        conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(b),))
        for table in ("analyses", "analysis_documents", "analysis_findings"):
            assert conn.exec_driver_sql(f"SELECT count(*) FROM assay.{table}").scalar() == 0
    for statement in (
        "UPDATE assay.analyses SET findings = 0",
        "UPDATE assay.analysis_findings SET code = 'other_concern'",
        "DELETE FROM assay.analyses",
        "DELETE FROM assay.analysis_findings",
        "DELETE FROM assay.tenant_analysis_models",
    ):
        with w.db.app_tenant.begin() as conn:
            conn.exec_driver_sql(
                "SELECT set_config('app.tenant_id', %s, true)", (str(w.db.tenants["a"]),)
            )
            with pytest.raises(Exception, match="permission denied"):
                conn.exec_driver_sql(statement)
