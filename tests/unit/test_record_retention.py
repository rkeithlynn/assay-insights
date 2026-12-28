"""How long what is made from a draft package is kept, and its removal with proof (owner,
2026-12-27; migration 0044): a Contract Analysis's commentary and an Envelope summary, each
one object of the tenant's cases bucket.

Held here: the two removal sessions word for word, and that each reaches its own kind of
record of one package and reads nothing; who may ask; the sweep, against a real PostgreSQL
with stand-ins for the bucket; that nothing is recorded that was not seen gone; what the
pages are told afterwards; the setting, its limits for every role and its audit row; and the
lookup, as each database role. Every file is made up."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import logging
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors

from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.database import Databases
from assay_api.routes.analyses import Analysing
from assay_api.routes.summaries import Summarising
from assay_db import records
from assay_tss import keys, naming, policies, service
from assay_tss.models import (
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    PACKAGE_RECORD_REMOVAL,
    REQUESTABLE_ACCESS,
    StorageAccess,
)
from assay_tss.service import CallerGrant
from assay_workers import package_store, record_retention, sweeper
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.step6 import PREFIX, TEST_INGEST_PROFILE, Db, FakeQueue, FakeStorage, context
from tests.unit.test_api_analyses import FakeBedrock, FakeLog, FakeTexts
from tests.unit.test_api_analyses import tool_reply as analysis_reply
from tests.unit.test_api_package_analysis import FakeObjects
from tests.unit.test_api_package_analysis import World as PackageWorld
from tests.unit.test_api_packages import PLATFORM, TENANT, PackageStorage
from tests.unit.test_api_summaries import BORROWER, PAGE_1, PAGE_2
from tests.unit.test_api_summaries import FakeBedrock as SummaryBedrock
from tests.unit.test_api_summaries import FakeTexts as SummaryTexts
from tests.unit.test_api_summaries import tool_reply as summary_reply
from tests.unit.test_db_stage4a import state
from tests.unit.test_package_docs import application, file, page
from tests.unit.test_package_records import (
    ARCHIVE_A,
    CASES_A,
    MAIN,
    OTHER,
    PACKAGE,
    RECORD,
    ask,
    resolver,
)
from tests.unit.test_tss_service import ACCOUNT, TENANT_A, TENANT_B, profile

COMMENTARY = StorageAccess.CASE_COMMENTARY_REMOVE
SUMMARY = StorageAccess.CASE_SUMMARY_REMOVE
KINDS = [(COMMENTARY, "commentary"), (SUMMARY, "summary")]
SWEEPER = CallerGrant(
    service="sweeper", access=frozenset({StorageAccess.PIPELINE, *PACKAGE_RECORD_REMOVAL})
)
RUNNER = CallerGrant(
    service="isolation",
    access=frozenset(PACKAGE_RECORD_REMOVAL),
    tenants={access: frozenset({TENANT_A}) for access in PACKAGE_RECORD_REMOVAL},
)
MODEL = uuid.UUID("11111111-2222-4333-8444-555555555544")
MODEL_PROFILE = "us.test.record-retention-model-v1"
DAY = dt.timedelta(days=1)
SETTING = "/api/settings/retention/commentary"
KEPT = "/api/settings/retention/kept-summaries/effect"


def policy(access: StorageAccess, package: uuid.UUID = PACKAGE) -> dict[str, Any]:
    return policies.package_record_removal_policy(access, profile(TENANT_A), package_id=package)


# --- The two sessions ----------------------------------------------------------------------------


@pytest.mark.parametrize(("access", "prefix"), KINDS)
def test_a_removal_session_deletes_and_lists_under_its_one_prefix(
    access: StorageAccess, prefix: str
) -> None:
    assert policy(access)["Statement"] == [
        {
            "Effect": "Allow",
            "Action": ["s3:DeleteObject"],
            "Resource": f"{CASES_A}/{prefix}/{PACKAGE}/*",
        },
        {
            "Effect": "Allow",
            "Action": ["s3:ListBucket"],
            "Resource": CASES_A,
            "Condition": {"StringLike": {"s3:prefix": f"{prefix}/{PACKAGE}/*"}},
        },
    ]


@pytest.mark.parametrize(("access", "prefix"), KINDS)
def test_it_reads_nothing_and_reaches_nothing_else(access: StorageAccess, prefix: str) -> None:
    document = policy(access)
    text = json.dumps(document)
    allowed = {action for statement in document["Statement"] for action in statement["Action"]}
    assert allowed == {"s3:DeleteObject", "s3:ListBucket"} and "kms:" not in text
    assert f"{ARCHIVE_A}/" not in text and ARCHIVE_A not in text.replace(CASES_A, "")
    assert naming.cases_bucket_name("assay-dev", TENANT_B) not in text
    resource = document["Statement"][0]["Resource"]

    def reaches(key: str) -> bool:
        return fnmatch.fnmatchcase(f"{CASES_A}/{key}", resource)

    assert reaches(f"{prefix}/{PACKAGE}/{RECORD}.json")
    for key in (
        *(f"{other}/{PACKAGE}/{RECORD}.json" for _, other in KINDS if other != prefix),
        f"{prefix}/{OTHER}/{RECORD}.json",
        keys.cases_text_key(PACKAGE),
        keys.cases_upload_key(PACKAGE, RECORD),
    ):
        assert not reaches(key), key


def test_the_two_are_a_list_of_their_own_and_no_other_policy_builder_takes_them() -> None:
    assert set(PACKAGE_RECORD_REMOVAL) == {COMMENTARY, SUMMARY}
    assert not set(PACKAGE_RECORD_REMOVAL) & {
        *PACKAGE_ACCESS,
        *PACKAGE_RECORD_ACCESS,
        *REQUESTABLE_ACCESS,
    }
    for access in StorageAccess:
        if access in PACKAGE_RECORD_REMOVAL:
            with pytest.raises(ValueError, match="package_record_removal_policy"):
                policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
        else:
            with pytest.raises(ValueError, match="two record removals"):
                policies.package_record_removal_policy(
                    access, profile(TENANT_A), package_id=PACKAGE
                )


@pytest.mark.parametrize("access", PACKAGE_RECORD_REMOVAL)
def test_it_is_issued_with_a_package_to_a_caller_that_holds_it(access: StorageAccess) -> None:
    subject, _, sts = resolver()
    # A package that is not ready any more: a record's period is its own.
    got = subject.resolve(ask(access, OTHER, source="sweeper.commentary-1"), caller=SWEEPER)
    assert got.access is access and got.package_id == OTHER
    [call] = sts.calls
    assert call["Policy"] == policies.package_record_removal_policy_json(
        access, profile(TENANT_A), package_id=OTHER
    )
    subject, _, sts = resolver()
    with pytest.raises(service.PackageMismatch):
        subject.resolve(ask(access, None, source="sweeper.commentary-1"), caller=SWEEPER)
    for name, held in (
        ("api", PACKAGE_RECORD_ACCESS),
        ("cases", (StorageAccess.CASE_REMOVE, StorageAccess.CASE_TEXT_REMOVE)),
        ("worker", (StorageAccess.WORKER,)),
    ):
        caller = CallerGrant(service=name, access=frozenset(held))
        with pytest.raises(service.AccessNotAllowed):
            subject.resolve(ask(access, source=f"{name}.record-1"), caller=caller)
    # The isolation runner: the test tenants only; and the reserved ID is its alone.
    reserved = keys.RESERVED_DOCUMENT_ID
    with pytest.raises(service.TenantNotAllowed):
        subject.resolve(ask(access, tenant=TENANT_B, source="isolation.r-1"), caller=RUNNER)
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(ask(access, reserved, source="sweeper.r-1"), caller=SWEEPER)
    assert sts.calls == []
    assert subject.resolve(
        ask(access, reserved, source="isolation.r-1"), caller=RUNNER
    ).package_id == (reserved)


def test_the_program_gives_the_two_to_the_sweeper_and_the_isolation_runner() -> None:
    for access in PACKAGE_RECORD_REMOVAL:
        assert MAIN.count(f'"{access.value}"') == 2, access
    api = MAIN[MAIN.index('"api": TssCaller(') : MAIN.index("SCAN_SERVICE: TssCaller")]
    assert "_remove" not in api


# --- The remover ---------------------------------------------------------------------------------


class S3:
    def __init__(self, found: list[str], stays: bool = False) -> None:
        self.keys, self.stays = list(found), stays
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("list", kwargs))
        return {"Contents": [{"Key": k} for k in self.keys if k.startswith(kwargs["Prefix"])]}

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("delete", kwargs))
        if not self.stays:
            self.keys.remove(kwargs["Key"])
        return {}


@pytest.mark.parametrize(("access", "prefix"), KINDS)
def test_the_remover_deletes_one_key_and_looks_for_exactly_that_key(
    access: StorageAccess, prefix: str
) -> None:
    tenant, package = uuid.uuid4(), uuid.uuid4()
    ctx = context(tenant, access).model_copy(update={"package_id": package})
    mine = f"{prefix}/{package}/{uuid.uuid4()}.json"
    beside = f"{prefix}/{package}/{uuid.uuid4()}.json"
    made = package_store.S3RecordRemover(ctx)
    s3 = S3([mine, beside])
    made._s3 = s3  # type: ignore[assignment]
    assert made.remove(mine) is True and s3.keys == [beside]
    bucket = naming.cases_bucket_of(naming.bucket_name(PREFIX, tenant))
    assert [(call, kw["Bucket"], kw.get("Key", kw.get("Prefix"))) for call, kw in s3.calls] == [
        ("delete", bucket, mine),
        ("list", bucket, mine),
    ]
    # Still there after its removal: not seen gone.
    made._s3 = S3([mine], stays=True)  # type: ignore[assignment]
    assert made.remove(mine) is False
    # A key of another package, of the other kind, or of an uploaded file: never asked for.
    s3 = S3([])
    made._s3 = s3  # type: ignore[assignment]
    for key in (
        f"{prefix}/{uuid.uuid4()}/{uuid.uuid4()}.json",
        f"{'summary' if prefix == 'commentary' else 'commentary'}/{package}/{uuid.uuid4()}.json",
        f"uploads/{package}/{uuid.uuid4()}",
    ):
        with pytest.raises(ValueError, match="not a record"):
            made.remove(key)
    assert s3.calls == []


@pytest.mark.parametrize("access", [a for a in StorageAccess if a not in PACKAGE_RECORD_REMOVAL])
def test_no_other_session_is_taken_for_the_record_remover(access: StorageAccess) -> None:
    ctx = context(uuid.uuid4(), access).model_copy(update={"package_id": uuid.uuid4()})
    with pytest.raises(ValueError, match="removal context"):
        package_store.S3RecordRemover(ctx)


# --- The sweep -----------------------------------------------------------------------------------


@dataclass
class Source:
    """Where the sweep gets a session that removes: it holds each to its package and kind."""

    objects: FakeObjects
    asked: list[tuple[uuid.UUID, uuid.UUID, str, str, str]] = field(default_factory=list)
    stays: set[str] = field(default_factory=set)
    refuse: dict[uuid.UUID, Exception] = field(default_factory=dict)

    def record_remover(
        self, tenant_id: uuid.UUID, package_id: uuid.UUID, kind: str, service: str, job: str
    ) -> Remover:
        self.asked.append((tenant_id, package_id, kind, service, job))
        if tenant_id in self.refuse:
            raise self.refuse[tenant_id]
        return Remover(self, f"{kind}/{package_id}/")


@dataclass
class Remover:
    source: Source
    prefix: str

    def remove(self, key: str) -> bool:
        assert key.startswith(self.prefix)
        if key in self.source.stays:
            return False
        self.source.objects.records.pop(key, None)
        return True


class World(PackageWorld):
    source: Source

    def analysed(self, package_id: uuid.UUID, sub: str = "a-admin") -> uuid.UUID:
        answer = self.run(package_id, sub)
        assert answer.status_code == 200, answer.text
        return uuid.UUID(answer.json()["id"])

    def summarised(self, package_id: uuid.UUID, sub: str = "a-admin") -> uuid.UUID:
        answer = self.req("POST", "/api/summaries", sub, json={"package_id": str(package_id)})
        assert answer.status_code == 200, answer.text
        return uuid.UUID(answer.json()["id"])

    def age(self, one: uuid.UUID, by: dt.timedelta) -> None:
        for table in ("analyses", "envelope_summaries"):
            self.db.execute(
                f"UPDATE assay.{table} SET requested_at = requested_at - %s WHERE id = %s", by, one
            )

    def sweep(self) -> dict[str, Any]:
        return record_retention.sweep(
            self.db.app_tenant, self.source, dt.datetime.now(dt.UTC), service="sweeper"
        )

    def removals(self) -> set[tuple[Any, ...]]:
        rows = self.db.rows(
            "SELECT tenant_id, kind, record_id, package_id FROM assay.record_removals"
        )
        return set(rows)

    def audited(self, action: str) -> list[dict[str, Any]]:
        rows = self.db.rows(
            "SELECT category, actor_role, target_label, detail FROM assay.audit_log "
            "WHERE action = %s ORDER BY at",
            action,
        )
        return [{"category": r[0], "role": r[1], "label": r[2], **r[3]} for r in rows]


def everything() -> list[dict[str, Any]]:
    return [application(), file("envelope", [page(PAGE_1), page(PAGE_2)])]


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    db = step6_db
    db.execute(
        "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
        "strict_tools) VALUES (%s, 'Retention model', %s, ARRAY['summary'], 2.00, 10.00, "
        "'active', false)",
        MODEL,
        MODEL_PROFILE,
    )
    for tenant in ("a", "b"):
        db.execute(
            "INSERT INTO assay.tenant_models (tenant_id, model_id, job) VALUES (%s, %s, 'summary')",
            db.tenants[tenant],
            MODEL,
        )
        db.execute(
            "UPDATE assay.tenants SET summary_model = %s WHERE id = %s", MODEL, db.tenants[tenant]
        )
    bedrock = FakeBedrock(reply=lambda a: analysis_reply([]))
    log, objects, storage = FakeLog(), FakeObjects(), PackageStorage()
    app = create_app(
        verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
        databases=Databases(
            tenant_engine=db.app_tenant,
            platform_engine=db.platform_reader,
            writer_engine=db.platform_writer,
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
        summarising=Summarising(
            bedrock=SummaryBedrock(reply=lambda a: summary_reply([BORROWER])),
            profiles=frozenset({MODEL_PROFILE}),
            cost_cap=Decimal("1.00"),
            texts=SummaryTexts(),
            package_objects=objects,
        ),
    )
    with TestClient(app) as client:
        made = World(db, client, bedrock, log, objects, storage)
        made.source = Source(objects)
        yield made


@pytest.fixture(autouse=True)
def _as_it_was(request: pytest.FixtureRequest) -> Iterator[None]:
    if "w" not in request.fixturenames:
        yield
        return
    w: World = request.getfixturevalue("w")
    w.source = Source(w.objects)
    w.objects.records.clear()
    w.objects.asked.clear()
    yield
    with psycopg.connect(w.db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.record_removals")
        conn.execute("DELETE FROM assay.analysis_findings")
        conn.execute("DELETE FROM assay.ai_usage WHERE analysis_id IS NOT NULL")
        conn.execute("DELETE FROM assay.ai_usage WHERE summary_id IS NOT NULL")
        conn.execute("DELETE FROM assay.analyses")
        conn.execute("DELETE FROM assay.envelope_summaries")
        conn.execute("DELETE FROM assay.package_reads")
        conn.execute("DELETE FROM assay.packages")
        conn.execute(
            "DELETE FROM assay.audit_log WHERE detail ? 'package_id' "
            "OR action IN ('retention_changed', 'package_records_removed')"
        )
        conn.execute(
            "UPDATE assay.tenants SET commentary_retention_days = 396, summary_retention_days = 396"
        )


@requires_db
def test_each_kind_goes_when_its_own_period_is_over_and_is_seen_gone_first(w: World) -> None:
    package_id = w.package(*everything())
    tenant = w.db.tenants["a"]
    old, new, summary = w.analysed(package_id), w.analysed(package_id), w.summarised(package_id)
    w.age(old, 30 * DAY)
    w.age(summary, 30 * DAY)
    assert w.sweep() == {"tenants": 0, "commentaries": 0, "summaries": 0, "waiting": 0}
    # The commentary's period is shortened: the summary has its own.
    w.db.execute("UPDATE assay.tenants SET commentary_retention_days = 30 WHERE id = %s", tenant)
    assert w.sweep() == {"tenants": 1, "commentaries": 1, "summaries": 0, "waiting": 0}
    assert w.removals() == {(tenant, "commentary", old, package_id)}
    assert set(w.objects.records) == {
        f"commentary/{package_id}/{new}.json",
        f"summary/{package_id}/{summary}.json",
    }
    assert w.source.asked == [
        (tenant, package_id, "commentary", "sweeper", f"commentary-{package_id.hex[:16]}")
    ]
    w.db.execute("UPDATE assay.tenants SET summary_retention_days = 30 WHERE id = %s", tenant)
    assert w.sweep() == {"tenants": 1, "commentaries": 0, "summaries": 1, "waiting": 0}
    assert (tenant, "summary", summary, package_id) in w.removals()
    assert set(w.objects.records) == {f"commentary/{package_id}/{new}.json"}
    # Nothing is left to do: nobody is asked again.
    asked = len(w.source.asked)
    assert w.sweep()["tenants"] == 0 and len(w.source.asked) == asked
    first, second = w.audited("package_records_removed")
    assert first == {
        "category": "document",
        "role": "system",
        "label": None,
        "reason": "period_over",
        "commentaries": 1,
        "summaries": 0,
        "commentary_days": 30,
        "summary_days": 396,
        "seen_gone": True,
        "by": "sweeper",
    }
    assert (second["commentaries"], second["summaries"]) == (0, 1)


@requires_db
def test_a_day_short_of_the_period_nothing_is_removed(w: World) -> None:
    package_id = w.package(*everything())
    one = w.analysed(package_id)
    w.age(one, 396 * DAY - dt.timedelta(minutes=5))
    assert w.sweep()["tenants"] == 0
    w.age(one, dt.timedelta(minutes=6))
    assert w.sweep()["commentaries"] == 1


@requires_db
def test_one_that_is_still_there_is_not_recorded_and_is_tried_again(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    package_id = w.package(*everything())
    one, two = w.analysed(package_id), w.analysed(package_id)
    for each in (one, two):
        w.age(each, 400 * DAY)
    w.source.stays.add(f"commentary/{package_id}/{one}.json")
    caplog.set_level(logging.INFO)
    assert w.sweep() == {"tenants": 1, "commentaries": 1, "summaries": 0, "waiting": 1}
    assert {row[2] for row in w.removals()} == {two}
    assert [r.levelname for r in caplog.records if "still there" in r.getMessage()] == ["WARNING"]
    w.source.stays.clear()
    assert w.sweep()["commentaries"] == 1
    assert {row[2] for row in w.removals()} == {one, two}


@requires_db
def test_one_tenants_failure_stops_no_other_and_says_a_name_only(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    of_a, of_b = w.package(*everything()), w.package(*everything(), tenant="b")
    one, two = w.analysed(of_a), w.analysed(of_b, "b-admin")
    for each in (one, two):
        w.age(each, 400 * DAY)
    w.source.refuse[w.db.tenants["a"]] = RuntimeError("denied for commentary/secret-key")
    caplog.set_level(logging.INFO)
    done = w.sweep()
    assert (done["tenants"], done["commentaries"]) == (2, 1)
    assert w.removals() == {(w.db.tenants["b"], "commentary", two, of_b)}
    [line] = [r for r in caplog.records if r.getMessage() == record_retention.NOT_REMOVED]
    assert (line.levelname, line.__dict__["error"], line.__dict__["tenant"]) == (
        "ERROR",
        "RuntimeError",
        str(w.db.tenants["a"]),
    )
    assert "secret-key" not in repr(line.__dict__)
    w.source.refuse.clear()
    assert w.sweep()["commentaries"] == 1


@requires_db
def test_what_was_removed_before_a_failure_is_recorded_and_audited(w: World) -> None:
    package_id = w.package(*everything())
    one, summary = w.analysed(package_id), w.summarised(package_id)
    for each in (one, summary):
        w.age(each, 400 * DAY)
    real = w.source.record_remover

    def failing(
        tenant_id: uuid.UUID, package_id: uuid.UUID, kind: str, service: str, job: str
    ) -> Remover:
        if kind == "summary":
            raise RuntimeError("no session")
        return real(tenant_id, package_id, kind, service, job)

    w.source.record_remover = failing  # type: ignore[method-assign]
    w.sweep()
    assert {row[1] for row in w.removals()} == {"commentary"}
    [row] = w.audited("package_records_removed")
    assert (row["commentaries"], row["summaries"]) == (1, 0)


@requires_db
def test_a_run_removes_at_most_its_cap_of_a_kind_the_oldest_first(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_retention, "MAX_A_RUN", 2)
    package_id = w.package(*everything())
    made = [w.analysed(package_id) for _ in range(3)]
    for n, one in enumerate(made):
        w.age(one, (400 + n) * DAY)
    assert w.sweep()["commentaries"] == 2
    assert {row[2] for row in w.removals()} == set(made[1:])
    assert w.sweep()["commentaries"] == 1


@requires_db
def test_a_stored_documents_analysis_and_one_with_no_record_are_never_chosen(w: World) -> None:
    """A stored document's commentary is in the archive bucket, where no role may delete."""
    package_id = w.package(*everything())
    with psycopg.connect(w.db.url, autocommit=True) as conn:
        for key, error, package in (
            ("chat/analysis/{id}.json", None, None),
            (None, "record_not_stored", package_id),
        ):
            one = uuid.uuid4()
            conn.execute(
                "INSERT INTO assay.analyses (id, tenant_id, requested_by, status, model_id, "
                "documents, pages, check_version, result_key, error_code, package_id, "
                "requested_at) VALUES (%s, %s, %s, %s, "
                "(SELECT id FROM assay.ai_models WHERE profile_id = %s), 1, 1, 2, %s, %s, %s, "
                "now() - interval '2 years')",
                (
                    one,
                    w.db.tenants["a"],
                    w.db.users["a-admin"],
                    "complete" if key else "failed",
                    TEST_INGEST_PROFILE,
                    key.replace("{id}", str(one)) if key else None,
                    error,
                    package,
                ),
            )
    assert w.sweep()["tenants"] == 0 and w.source.asked == []


@requires_db
def test_the_sweeper_runs_it_last_and_its_failure_is_never_the_sweeps(
    w: World, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    package_id = w.package(*everything())
    one = w.analysed(package_id)
    w.age(one, 400 * DAY)
    deps = sweeper.Deps(
        engine=w.db.app_tenant,
        storage=FakeStorage(),
        queue=FakeQueue(),
        records=w.source,
    )
    caplog.set_level(logging.INFO)
    sweeper.handle(deps)
    assert {row[2] for row in w.removals()} == {one}
    [line] = [r for r in caplog.records if r.getMessage() == "package records sweep finished"]
    assert line.__dict__["commentaries"] == 1

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the lookup failed")

    monkeypatch.setattr(record_retention, "sweep", broken)
    sweeper.handle(deps)
    assert [
        r.__dict__["error"]
        for r in caplog.records
        if r.getMessage() == "the package records sweep failed"
    ] == ["RuntimeError"]


# --- What the pages are told ---------------------------------------------------------------------


@requires_db
def test_a_removed_commentary_and_summary_leave_their_counts_and_no_word(w: World) -> None:
    package_id = w.package(*everything())
    one, summary = w.analysed(package_id), w.summarised(package_id)
    whole = w.req("GET", f"/api/summaries/{summary}").json()
    assert whole["summary"] is not None and "removed_at" not in whole
    assert "removed_at" not in w.req("GET", f"/api/analyses/{one}").json()
    for each in (one, summary):
        w.age(each, 400 * DAY)
    w.sweep()
    w.objects.asked.clear()
    w.storage.packages_asked.clear()

    analysis = w.req("GET", f"/api/analyses/{one}")
    assert analysis.status_code == 200, analysis.text
    assert analysis.json()["removed_at"] and analysis.json()["finding_list"] == []
    assert analysis.json()["status"] == "complete"
    gone = w.req("GET", f"/api/summaries/{summary}").json()
    assert gone["removed_at"] and gone["summary"] is None and gone["sources"] == []
    assert gone["statements_shown"] == whole["statements_shown"]
    # Nothing was asked of the storage service or the bucket for them.
    assert w.objects.asked == [] and w.storage.packages_asked == []
    assert w.req("GET", "/api/analyses").json()[0]["removed_at"]
    assert w.req("GET", "/api/summaries").json()[0]["removed_at"]


# --- The setting ---------------------------------------------------------------------------------


@requires_db
def test_the_commentary_period_is_thirteen_months_unless_the_admin_chooses_fewer(w: World) -> None:
    assert w.req("GET", SETTING).json() == {"days": 396, "days_least": 1, "days_most": 396}
    for days in (0, -1, 397, "x", None, 1.5):
        assert w.req("PUT", SETTING, json={"days": days}).status_code == 422, days
    assert w.req("PUT", SETTING, json={"days": 5, "x": 1}).status_code == 422
    for bad in (0, 397):
        assert w.req("GET", f"{SETTING}/effect?days={bad}").status_code == 422
        assert w.req("GET", f"{KEPT}?days={bad}").status_code == 422
    assert w.req("GET", SETTING).json()["days"] == 396 and not w.audited("retention_changed")


@requires_db
def test_the_page_can_ask_what_a_period_would_remove_and_a_change_is_audited(w: World) -> None:
    package_id, of_b = w.package(*everything()), w.package(*everything(), tenant="b")
    one, two = w.analysed(package_id), w.analysed(package_id)
    summary = w.summarised(package_id)
    w.age(w.analysed(of_b, "b-admin"), 90 * DAY)
    for each in (one, summary):
        w.age(each, 60 * DAY)
    assert w.req("GET", f"{SETTING}/effect?days=30").json() == {"days": 30, "records": 1}
    assert w.req("GET", f"{SETTING}/effect?days=61").json()["records"] == 0
    assert w.req("GET", f"{KEPT}?days=30").json() == {"days": 30, "records": 1}
    assert w.req("GET", f"{KEPT}?days=61").json()["records"] == 0
    assert w.req("PUT", SETTING, json={"days": 30}).json()["days"] == 30
    [row] = w.audited("retention_changed")
    assert row["category"] == "tenant" and row["role"] == "tenant-admin"
    assert {k: row[k] for k in ("rule", "before", "after", "records_older")} == {
        "rule": "commentary",
        "before": 396,
        "after": 30,
        "records_older": 1,
    }
    # The same again changes nothing and writes no row; the other tenant's is its own.
    assert w.req("PUT", SETTING, json={"days": 30}).status_code == 200
    assert len(w.audited("retention_changed")) == 1
    assert w.req("GET", SETTING, "b-admin").json()["days"] == 396
    # What was removed is no longer counted.
    w.sweep()
    assert {row[2] for row in w.removals()} == {one}
    assert w.req("GET", f"{SETTING}/effect?days=30").json()["records"] == 0
    assert two not in {row[2] for row in w.removals()}


@requires_db
def test_only_the_tenants_own_admins_reach_the_setting(w: World) -> None:
    for method, path, more in (
        ("GET", SETTING, {}),
        ("GET", f"{SETTING}/effect?days=5", {}),
        ("GET", f"{KEPT}?days=5", {}),
        ("PUT", SETTING, {"json": {"days": 5}}),
    ):
        for sub in ("a-user", "m-admin", "m-user"):
            assert w.req(method, path, sub, **more).status_code == 403, (path, sub)
    assert w.req("GET", SETTING).json()["days"] == 396 and not w.audited("retention_changed")


# --- The database holds the rule -----------------------------------------------------------------


@requires_db
def test_the_period_has_its_limits_for_every_role_and_a_removal_is_written_once(w: World) -> None:
    tenant, other = w.db.tenants["a"], w.db.tenants["b"]
    package_id, of_b = w.package(*everything()), w.package(*everything(), tenant="b")
    for days in (0, 397, None):
        with pytest.raises((errors.CheckViolation, errors.NotNullViolation)):
            w.db.execute("UPDATE assay.tenants SET commentary_retention_days = %s", days)

    def as_tenant(statement: str, *values: Any) -> int:
        raw = w.db.app_tenant.raw_connection()
        try:
            conn: Any = raw.driver_connection
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            return int(conn.execute(statement, values).rowcount)
        finally:
            raw.rollback()
            raw.close()

    insert = (
        "INSERT INTO assay.record_removals (tenant_id, kind, record_id, package_id) "
        "VALUES (%s, %s, %s, %s)"
    )
    one = uuid.uuid4()
    assert as_tenant(insert, tenant, "commentary", one, package_id) == 1
    with pytest.raises(errors.CheckViolation):
        as_tenant(insert, tenant, "upload", one, package_id)
    with pytest.raises(errors.ForeignKeyViolation):
        as_tenant(insert, tenant, "summary", one, of_b)
    with pytest.raises(errors.InsufficientPrivilege):
        as_tenant(insert, other, "summary", one, of_b)
    for statement in (
        "UPDATE assay.record_removals SET removed_at = now()",
        "DELETE FROM assay.record_removals",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            as_tenant(statement)
    # Its own period, and never another tenant's.
    change = "UPDATE assay.tenants SET commentary_retention_days = 7 WHERE id = %s"
    assert as_tenant(change, tenant) == 1 and as_tenant(change, other) == 0


@requires_db
def test_no_other_role_reads_a_removal_or_the_period_and_no_view_shows_one(w: World) -> None:
    holders = w.db.rows(
        "SELECT DISTINCT grantee, privilege_type FROM information_schema.column_privileges "
        "WHERE table_schema = 'assay' AND table_name = 'record_removals' "
        "AND grantee NOT IN ('migrator', 'postgres', 'rds_master_test') ORDER BY 1, 2"
    )
    assert holders == [
        ("app_tenant", "INSERT"),
        ("app_tenant", "SELECT"),
        ("pipeline_lookup", "SELECT"),
    ]
    views = w.db.rows(
        "SELECT viewname FROM pg_views WHERE definition LIKE '%%record_removals%%' "
        "OR definition LIKE '%%commentary_retention_days%%'"
    )
    assert views == []
    assert records.KINDS == ("commentary", "summary")


@requires_db
def test_migration_0044_adds_what_it_says_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0043")
        before = state(name)
        _migrate(name, "0044")
        after = state(name)
        gained = {row for row in set(after["columns"]) - set(before["columns"])}
        others = {r for r in gained if r[0] not in ("migrator", "postgres")}
        assert {r[0] for r in others} == {
            "app_tenant",
            "pipeline_lookup",
            "platform_reader",
            "platform_writer",
        }
        # The two platform roles hold SELECT on the whole of `tenants` since 0001: the new
        # period, a number of days, is under it, and nothing else of this revision is.
        assert {r for r in others if str(r[0]).startswith("platform_")} == {
            r
            for r in others
            if str(r[0]).startswith("platform_") and "commentary_retention_days" in r
        }
        _migrate(name, "0043", down=True)
        assert state(name) == before
        _migrate(name, "0044")
        assert state(name) == after
    finally:
        _drop_database(name)
