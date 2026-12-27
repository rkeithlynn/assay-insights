"""`resolve`, the Lambda handler and the client, with a fake database reader and a fake STS."""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError

from assay_tss import handler as tss_handler
from assay_tss import keys, naming, service
from assay_tss.client import TssClient, TssRequestError
from assay_tss.models import (
    REQUESTABLE_ACCESS,
    IsolationMode,
    ResolveRequest,
    StorageAccess,
    StorageStatus,
    TenantStorageProfile,
    WorkerResolveRequest,
)
from assay_tss.service import CallerGrant, Resolver, ServiceSettings, WorkerGrant

REGION = "us-east-1"
ACCOUNT = "000000000000"
PREFIX = "assay-dev"
TENANT_ROLE = f"arn:aws:iam::{ACCOUNT}:role/assay-dev-tenant"
TENANT_A = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
TENANT_B = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000002")
# A caller allowed every access, so the tests below can ask for any of them.
API = CallerGrant(service="api", access=frozenset(REQUESTABLE_ACCESS))
API_NARROW = CallerGrant(
    service="api", access=frozenset({StorageAccess.READ, StorageAccess.UPLOAD})
)
SETTINGS = ServiceSettings(
    region=REGION,
    name_prefix=PREFIX,
    tenant_role_arn=TENANT_ROLE,
    callers={
        "api-task-role-1a2b3c": API_NARROW,
        "steps-role-9z": CallerGrant(
            service="pipeline", access=frozenset({StorageAccess.PIPELINE})
        ),
        "worker-task-role-7q": CallerGrant(
            service="worker", access=frozenset({StorageAccess.WORKER})
        ),
    },
)
WORKER = SETTINGS.callers["worker-task-role-7q"]
STEPS = SETTINGS.callers["steps-role-9z"]
API_CALLER = f"arn:aws:sts::{ACCOUNT}:assumed-role/api-task-role-1a2b3c/session-1"
WORKER_CALLER = f"arn:aws:sts::{ACCOUNT}:assumed-role/worker-task-role-7q/0123456789abcdef"
STEPS_CALLER = f"arn:aws:sts::{ACCOUNT}:assumed-role/steps-role-9z/assay-dev-pipeline-steps"
DOCUMENT = uuid.UUID("d0000000-0000-4000-8000-000000000001")
BATCH = uuid.UUID("b0000000-0000-4000-8000-000000000001")
TOKEN = "t0ken-" + "A" * 40
EXPIRATION = dt.datetime(2026, 11, 23, 12, 15, tzinfo=dt.UTC)


def profile(tenant_id: uuid.UUID, **changes: Any) -> TenantStorageProfile:
    values: dict[str, Any] = {
        "tenant_id": tenant_id,
        "mode": IsolationMode.DEDICATED,
        "bucket": naming.bucket_name(PREFIX, tenant_id),
        "kms_key_arn": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{tenant_id}",
        "role_arn": TENANT_ROLE,
        "vector_bucket": naming.vector_bucket_name(PREFIX, tenant_id),
        "vector_index": naming.VECTOR_INDEX,
        "region": REGION,
    }
    return TenantStorageProfile(**(values | changes))


class FakeReader:
    def __init__(self, *profiles: TenantStorageProfile) -> None:
        self.rows = {p.tenant_id: p for p in profiles}
        self.asked: list[uuid.UUID] = []
        self.grants = {}
        self.grant_lookups = []

    def profile(self, tenant_id: uuid.UUID) -> TenantStorageProfile | None:
        self.asked.append(tenant_id)
        return self.rows.get(tenant_id)

    # (document, attempt, SHA-256 of the token) -> the live grant.
    grants: dict[tuple[uuid.UUID, int, str], WorkerGrant]
    grant_lookups: list[tuple[uuid.UUID, int, str]]

    def worker_grant(
        self, document_id: uuid.UUID, attempt: int, token_sha256: str
    ) -> WorkerGrant | None:
        self.grant_lookups.append((document_id, attempt, token_sha256))
        return self.grants.get((document_id, attempt, token_sha256))


class FakeSts:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def assume_role(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {
            "Credentials": {
                "AccessKeyId": "ASIAFAKE",
                "SecretAccessKey": "secret-from-sts",
                "SessionToken": "token-from-sts",
                "Expiration": EXPIRATION,
            }
        }


def resolver(*profiles: TenantStorageProfile) -> tuple[Resolver, FakeReader, FakeSts]:
    reader, sts = FakeReader(*profiles), FakeSts()
    return Resolver(SETTINGS, reader, sts), reader, sts  # type: ignore[arg-type]


def request(
    tenant_id: uuid.UUID = TENANT_A,
    access: StorageAccess = StorageAccess.PIPELINE,
    source: str = "api.batch-42",
) -> ResolveRequest:
    return ResolveRequest(tenant_id=tenant_id, access=access, source_identity=source)


# --- resolve --------------------------------------------------------------------------------


def test_resolve_assumes_the_tenant_role_for_15_minutes_with_tags_and_source_identity() -> None:
    subject, reader, sts = resolver(profile(TENANT_A), profile(TENANT_B))
    context = subject.resolve(request(), caller=API)

    assert reader.asked == [TENANT_A]
    [call] = sts.calls
    assert call["RoleArn"] == TENANT_ROLE
    assert call["DurationSeconds"] == 900
    assert call["SourceIdentity"] == "api.batch-42"
    assert call["Tags"] == [
        {"Key": "tenant_id", "Value": str(TENANT_A)},
        {"Key": "bucket", "Value": "assay-dev-t-aaaaaaaa"},
        {"Key": "vector_bucket", "Value": "assay-dev-t-aaaaaaaa-vectors"},
        # The cases bucket's tag (owner, 2026-12-27): the same 8 hex digits.
        {"Key": "cases_bucket", "Value": "assay-dev-c-aaaaaaaa"},
    ]
    assert call["RoleSessionName"] == "t-aaaaaaaa-pipeline"

    assert context.tenant_id == TENANT_A
    assert context.bucket == "assay-dev-t-aaaaaaaa"
    assert context.face_collection == "assay-dev-t-aaaaaaaa"
    assert context.credentials.expiration == EXPIRATION
    assert context.credentials.secret_access_key.get_secret_value() == "secret-from-sts"


def test_session_policy_names_the_exact_bucket_key_index_and_collection() -> None:
    subject, _, sts = resolver(profile(TENANT_A), profile(TENANT_B))
    subject.resolve(request(), caller=API)
    policy = json.loads(sts.calls[0]["Policy"])
    resources = {
        r
        for s in policy["Statement"]
        for r in (s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]])
    }
    # No bucket ARN: no session may list the bucket.
    assert resources == {
        "arn:aws:s3:::assay-dev-t-aaaaaaaa/*",
        f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{TENANT_A}",
        f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/assay-dev-t-aaaaaaaa-vectors/index/documents",
        f"arn:aws:rekognition:{REGION}:{ACCOUNT}:collection/assay-dev-t-aaaaaaaa",
    }
    assert "bbbbbbbb" not in sts.calls[0]["Policy"]


def test_upload_access_gets_the_narrow_session_policy() -> None:
    subject, _, sts = resolver(profile(TENANT_A))
    subject.resolve(request(access=StorageAccess.UPLOAD), caller=API)
    policy = json.loads(sts.calls[0]["Policy"])
    assert [s["Action"] for s in policy["Statement"]] == [["s3:PutObject"], ["kms:GenerateDataKey"]]
    assert sts.calls[0]["RoleSessionName"] == "t-aaaaaaaa-upload"


def test_a_refused_assume_role_is_reported_with_its_own_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Regression (2026-11-23): STS refused the TSS (a trust policy fault) and every resolve
    answered a bare `internal_error`. The caller now gets a code that says what failed, and
    the log has STS's own message, which names the refused action."""
    message = (
        "User: arn:aws:sts::000000000000:assumed-role/tss/tss is not authorized to perform: "
        "sts:SetSourceIdentity on resource: arn:aws:iam::000000000000:role/assay-dev-tenant"
    )

    class RefusingSts:
        def assume_role(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": message}}, "AssumeRole")

    subject = Resolver(SETTINGS, FakeReader(profile(TENANT_A)), RefusingSts())  # type: ignore[arg-type]
    with pytest.raises(service.TenantRoleRefused) as raised:
        subject.resolve(request(), caller=API)
    assert "sts:SetSourceIdentity" in str(raised.value)

    with caplog.at_level(logging.INFO):
        response = tss_handler.handle(event(good_body()), SETTINGS, subject)
    assert response["statusCode"] == 500
    # The code only: STS's message, with its ARNs, stays in the log.
    assert json.loads(response["body"]) == {"error": "tenant_role_refused"}
    logged = " ".join(str(r.__dict__) for r in caplog.records)
    assert "sts:SetSourceIdentity" in logged


def test_unknown_tenant_gets_nothing() -> None:
    subject, _, sts = resolver(profile(TENANT_B))
    with pytest.raises(service.UnknownTenant):
        subject.resolve(request(TENANT_A), caller=API)
    assert sts.calls == []


def test_offboarded_storage_gets_nothing() -> None:
    subject, _, sts = resolver(profile(TENANT_A, status=StorageStatus.OFFBOARDED))
    with pytest.raises(service.StorageNotActive):
        subject.resolve(request(), caller=API)
    assert sts.calls == []


@pytest.mark.parametrize(
    "changes",
    [
        # A changed row must never point one tenant at another tenant's resources or role.
        {"bucket": naming.bucket_name(PREFIX, TENANT_B)},
        {"vector_bucket": naming.vector_bucket_name(PREFIX, TENANT_B)},
        {"vector_index": "other"},
        {"role_arn": f"arn:aws:iam::{ACCOUNT}:role/some-other-role"},
        {"region": "us-east-2"},
        {"kms_key_arn": "arn:aws:kms:us-east-1:999999999999:key/elsewhere"},
        {"tenant_id": TENANT_B},
    ],
)
def test_a_row_that_does_not_match_the_tenant_is_refused(changes: dict[str, Any]) -> None:
    row = profile(TENANT_A).model_copy(update=changes)
    reader, sts = FakeReader(), FakeSts()
    reader.rows[TENANT_A] = row
    subject = Resolver(SETTINGS, reader, sts)  # type: ignore[arg-type]
    with pytest.raises(service.StorageProfileInvalid):
        subject.resolve(request(), caller=API)
    assert sts.calls == []


def test_source_identity_must_carry_the_callers_own_service() -> None:
    subject, _, sts = resolver(profile(TENANT_A))
    with pytest.raises(service.SourceIdentityMismatch):
        subject.resolve(request(source="worker.doc-1"), caller=API)
    assert sts.calls == []


@pytest.mark.parametrize(
    ("caller", "access"),
    [
        # The API signs upload links and reads originals; it never gets pipeline access.
        (API_NARROW, StorageAccess.PIPELINE),
        # The pipeline gets nothing but pipeline access.
        (
            CallerGrant(service="api", access=frozenset({StorageAccess.PIPELINE})),
            StorageAccess.READ,
        ),
    ],
)
def test_a_caller_gets_only_the_accesses_it_is_granted(
    caller: CallerGrant, access: StorageAccess
) -> None:
    subject, reader, sts = resolver(profile(TENANT_A))
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(request(access=access), caller=caller)
    assert sts.calls == [] and reader.asked == []


# --- Who is calling --------------------------------------------------------------------------


def test_caller_service_comes_from_the_iam_role_that_signed_the_request() -> None:
    assert service.caller_service(API_CALLER, SETTINGS.callers) == API_NARROW


@pytest.mark.parametrize(
    "user_arn",
    [
        None,
        "",
        f"arn:aws:sts::{ACCOUNT}:assumed-role/unknown-role/session",
        f"arn:aws:iam::{ACCOUNT}:user/api-task-role-1a2b3c",
        f"arn:aws:iam::{ACCOUNT}:role/api-task-role-1a2b3c",
        f"arn:aws:sts::{ACCOUNT}:assumed-role/api-task-role-1a2b3c",
        f"arn:aws:sts::{ACCOUNT}:assumed-role/x/api-task-role-1a2b3c/y",
    ],
)
def test_unknown_callers_are_refused(user_arn: str | None) -> None:
    with pytest.raises(service.CallerNotAllowed):
        service.caller_service(user_arn, SETTINGS.callers)


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("NAME_PREFIX", PREFIX)
    monkeypatch.setenv("TENANT_ROLE_ARN", TENANT_ROLE)
    monkeypatch.setenv(
        "TSS_CALLERS", json.dumps({"role-a": {"service": "api", "access": ["read", "upload"]}})
    )
    settings = ServiceSettings.from_env()
    assert settings.account_id == ACCOUNT
    assert settings.callers == {"role-a": API_NARROW}
    for bad in (
        ["role-a"],
        {"role-a": "api"},
        {"role-a": {"service": "api"}},
        {"role-a": {"service": "api", "access": []}},
        {"role-a": {"service": "api", "access": ["everything"]}},
        {"role-a": {"service": "api", "access": ["read"], "extra": True}},
    ):
        monkeypatch.setenv("TSS_CALLERS", json.dumps(bad))
        with pytest.raises(ValueError):
            ServiceSettings.from_env()


# --- The Lambda handler -----------------------------------------------------------------------


def event(
    body: Any, *, user_arn: str | None = API_CALLER, resource: str = "/resolve"
) -> dict[str, Any]:
    return {
        "httpMethod": "POST",
        "resource": resource,
        "body": body if isinstance(body, str) else json.dumps(body),
        "requestContext": {"identity": {"userArn": user_arn}},
    }


def good_body(**changes: Any) -> dict[str, Any]:
    return {
        "tenant_id": str(TENANT_A),
        "access": "read",
        "source_identity": "api.request-7",
    } | changes


def test_handler_returns_a_storage_context() -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    response = tss_handler.handle(event(good_body()), SETTINGS, subject)
    assert response["statusCode"] == 200
    assert response["headers"]["Cache-Control"] == "no-store"
    body = json.loads(response["body"])
    assert body["bucket"] == "assay-dev-t-aaaaaaaa"
    assert body["credentials"]["secret_access_key"] == "secret-from-sts"
    assert body["credentials"]["expiration"] == EXPIRATION.isoformat()


@pytest.mark.parametrize(
    ("request_event", "status", "error"),
    [
        (event(good_body(), user_arn=None), 403, "caller_not_allowed"),
        (event(good_body(source_identity="worker.x")), 403, "source_identity_mismatch"),
        (event(good_body(access="pipeline")), 403, "access_not_allowed"),
        (event(good_body(tenant_id=str(TENANT_B))), 404, "no_storage_for_tenant"),
        (event(good_body(access="everything")), 400, "invalid_request"),
        (event(good_body(bucket="assay-dev-t-bbbbbbbb")), 400, "invalid_request"),
        (event("not json"), 400, "invalid_request"),
        (event(good_body(), resource="/provision"), 404, "not_found"),
    ],
)
def test_handler_refusals(request_event: dict[str, Any], status: int, error: str) -> None:
    subject, _, sts = resolver(profile(TENANT_A))
    response = tss_handler.handle(request_event, SETTINGS, subject)
    assert (response["statusCode"], json.loads(response["body"])) == (status, {"error": error})
    assert sts.calls == []


def test_handler_never_logs_credentials(caplog: pytest.LogCaptureFixture) -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    with caplog.at_level(logging.INFO):
        tss_handler.handle(event(good_body()), SETTINGS, subject)
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "storage context issued" in logged
    assert "secret-from-sts" not in logged and "token-from-sts" not in logged


def test_unhandled_errors_do_not_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> None:
        raise RuntimeError("password=hunter2 host=db.internal")

    monkeypatch.setattr(tss_handler, "_state", boom)
    response = tss_handler.handler(event(good_body()), None)
    assert response["statusCode"] == 500
    assert response["body"] == json.dumps({"error": "internal_error"})


# --- The client ------------------------------------------------------------------------------


def client() -> TssClient:
    session = boto3.Session(
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake", region_name=REGION
    )
    return TssClient(
        "https://abc123.execute-api.us-east-1.amazonaws.com/v1", region=REGION, session=session
    )


def test_client_signs_requests_for_execute_api() -> None:
    signed = client().signed_request("/resolve", b"{}")
    assert signed.full_url == "https://abc123.execute-api.us-east-1.amazonaws.com/v1/resolve"
    assert signed.get_method() == "POST"
    authorization = signed.get_header("Authorization")
    assert authorization is not None
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=AKIAFAKE/")
    assert f"/{REGION}/execute-api/aws4_request" in authorization


def test_client_refuses_plain_http() -> None:
    with pytest.raises(ValueError, match="https"):
        TssClient("http://abc123.execute-api.us-east-1.amazonaws.com/v1", region=REGION)


def test_client_parses_the_wire_format(monkeypatch: pytest.MonkeyPatch) -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    wire = subject.resolve(request(access=StorageAccess.READ), caller=API).to_wire()
    sent: list[bytes] = []
    tss = client()

    def fake_send(req: Any) -> dict[str, Any]:
        sent.append(req.data)
        return wire

    monkeypatch.setattr(tss, "send", fake_send)
    context = tss.resolve(TENANT_A, StorageAccess.READ, "api.batch-42")
    assert json.loads(sent[0]) == {
        "tenant_id": str(TENANT_A),
        "access": "read",
        "source_identity": "api.batch-42",
    }
    assert context.bucket == "assay-dev-t-aaaaaaaa"
    assert context.credentials.session_token.get_secret_value() == "token-from-sts"


def test_client_does_not_provision_or_offboard() -> None:
    with pytest.raises(NotImplementedError):
        client().provision(TENANT_A, IsolationMode.DEDICATED)
    with pytest.raises(NotImplementedError):
        client().offboard(TENANT_A)


# --- resolve_worker: one document, for the tenant its grant names -----------------------------


def worker_request(
    document: uuid.UUID = DOCUMENT, attempt: int = 1, token: str = TOKEN
) -> WorkerResolveRequest:
    return WorkerResolveRequest.model_validate(
        {"document_id": str(document), "attempt": attempt, "token": token}
    )


def worker_resolver(
    tenant: uuid.UUID = TENANT_A, inbox_keys: tuple[str, ...] | None = None
) -> tuple[Resolver, FakeReader, FakeSts]:
    subject, reader, sts = resolver(profile(TENANT_A), profile(TENANT_B))
    reader.grants[(DOCUMENT, 1, service.token_hash(TOKEN))] = WorkerGrant(
        tenant_id=tenant,
        inbox_keys=(keys.inbox_key(BATCH, DOCUMENT),) if inbox_keys is None else inbox_keys,
    )
    return subject, reader, sts


def test_resolve_worker_takes_the_tenant_from_the_grant_and_scopes_to_the_document() -> None:
    subject, reader, sts = worker_resolver(TENANT_B)
    context = subject.resolve_worker(worker_request(), caller=WORKER)

    # The tenant is the grant's: the request named none.
    assert context.tenant_id == TENANT_B and context.bucket == "assay-dev-t-bbbbbbbb"
    assert context.access is StorageAccess.WORKER and context.document_id == DOCUMENT
    assert reader.asked == [TENANT_B]
    # The database is asked for the token's hash, never the token.
    assert reader.grant_lookups == [(DOCUMENT, 1, service.token_hash(TOKEN))]

    call = sts.calls[0]
    assert call["DurationSeconds"] == 900
    assert call["RoleSessionName"] == "t-bbbbbbbb-worker"
    assert call["SourceIdentity"] == f"worker.{DOCUMENT.hex[:12]}-a1"
    assert {t["Key"]: t["Value"] for t in call["Tags"]}["tenant_id"] == str(TENANT_B)
    policy = json.loads(call["Policy"])
    resources = {r for s in policy["Statement"] for r in _as_list(s["Resource"])}
    assert f"arn:aws:s3:::assay-dev-t-bbbbbbbb/originals/{DOCUMENT}.pdf" in resources
    assert f"arn:aws:s3:::assay-dev-t-bbbbbbbb/inbox/{BATCH}/{DOCUMENT}" in resources
    assert "*" not in call["Policy"] and TOKEN not in call["Policy"]
    assert "assay-dev-t-aaaaaaaa" not in call["Policy"]


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


@pytest.mark.parametrize(
    "presented",
    [
        {"token": TOKEN + "x"},
        {"attempt": 2},
        {"document": uuid.UUID("d0000000-0000-4000-8000-000000000002")},
    ],
)
def test_a_grant_that_does_not_match_gets_nothing(presented: dict[str, Any]) -> None:
    subject, _, sts = worker_resolver()
    with pytest.raises(service.WorkerGrantRefused) as refused:
        subject.resolve_worker(worker_request(**presented), caller=WORKER)
    assert refused.value.status == 403 and refused.value.code == "worker_grant_refused"
    assert sts.calls == []


def test_the_reserved_document_never_gets_worker_credentials() -> None:
    subject, reader, sts = worker_resolver()
    reader.grants[(keys.RESERVED_DOCUMENT_ID, 1, service.token_hash(TOKEN))] = WorkerGrant(
        tenant_id=TENANT_A, inbox_keys=()
    )
    with pytest.raises(service.WorkerGrantRefused):
        subject.resolve_worker(worker_request(keys.RESERVED_DOCUMENT_ID), caller=WORKER)
    assert reader.grant_lookups == [] and sts.calls == []


@pytest.mark.parametrize(
    "caller",
    [
        API_NARROW,
        API,
        STEPS,
        # Worker access among others is still not the worker.
        CallerGrant(service="isolation", access=frozenset(StorageAccess)),
    ],
)
def test_resolve_worker_serves_only_the_worker(caller: CallerGrant) -> None:
    subject, reader, sts = worker_resolver()
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve_worker(worker_request(), caller=caller)
    assert reader.grant_lookups == [] and sts.calls == []


@pytest.mark.parametrize("access", list(StorageAccess))
def test_resolve_never_serves_the_worker(access: StorageAccess) -> None:
    subject, reader, sts = worker_resolver()
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(request(access=access, source="worker.job-1"), caller=WORKER)
    assert reader.asked == [] and sts.calls == []


def test_no_one_is_issued_worker_access_by_name() -> None:
    subject, _, sts = worker_resolver()
    everything = CallerGrant(service="api", access=frozenset(REQUESTABLE_ACCESS))
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve(request(access=StorageAccess.WORKER), caller=everything)
    assert sts.calls == []


COMPANION_UPLOAD = uuid.UUID("c0000000-0000-4000-8000-000000000001")
REPLACEMENT_UPLOAD = uuid.UUID("c0000000-0000-4000-8000-000000000002")
OTHER_BATCH = uuid.UUID("b0000000-0000-4000-8000-000000000002")


@pytest.mark.parametrize(
    "inbox_keys",
    [
        ("quarantine/x.pdf",),
        # Beside the PDF's own upload, too: one bad key refuses the row.
        (keys.inbox_key(BATCH, DOCUMENT), "inbox/*"),
        # The document's ID in two batches: a PDF has one upload.
        (keys.inbox_key(BATCH, DOCUMENT), keys.inbox_key(OTHER_BATCH, DOCUMENT)),
    ],
)
def test_a_grant_row_that_is_not_one_the_pipeline_wrote_is_refused(
    inbox_keys: tuple[str, ...],
) -> None:
    subject, _, sts = worker_resolver(inbox_keys=inbox_keys)
    with pytest.raises(service.StorageProfileInvalid):
        subject.resolve_worker(worker_request(), caller=WORKER)
    assert sts.calls == []


@pytest.mark.parametrize(
    "companions", [(), (COMPANION_UPLOAD,), (COMPANION_UPLOAD, REPLACEMENT_UPLOAD)]
)
def test_the_workers_credentials_reach_the_pdfs_upload_and_no_companion_upload(
    companions: tuple[uuid.UUID, ...],
) -> None:
    """Owner, 2026-11-27. The grant's row lists every clean inbox file of the document. The
    worker task reads the PDF only, so its policy names the PDF's upload only: a companion
    file's upload, first or replacement, is left out, and the row is served all the same."""
    listed = (keys.inbox_key(BATCH, DOCUMENT), *[keys.inbox_key(BATCH, f) for f in companions])
    subject, _, sts = worker_resolver(inbox_keys=listed)
    subject.resolve_worker(worker_request(), caller=WORKER)

    policy = json.loads(sts.calls[0]["Policy"])
    resources = {r for s in policy["Statement"] for r in _as_list(s["Resource"])}
    inbox = {r for r in resources if "/inbox/" in r}
    assert inbox == {f"arn:aws:s3:::assay-dev-t-aaaaaaaa/inbox/{BATCH}/{DOCUMENT}"}
    for file in companions:
        assert str(file) not in sts.calls[0]["Policy"]


def test_a_document_whose_pdf_is_not_listed_gets_no_inbox_object_at_all() -> None:
    subject, _, sts = worker_resolver(inbox_keys=(keys.inbox_key(BATCH, COMPANION_UPLOAD),))
    subject.resolve_worker(worker_request(), caller=WORKER)
    assert "/inbox/" not in sts.calls[0]["Policy"]


def test_a_worker_request_carries_no_tenant_and_a_plausible_token() -> None:
    body = {"document_id": str(DOCUMENT), "attempt": 1, "token": TOKEN}
    assert WorkerResolveRequest.model_validate(body).token.get_secret_value() == TOKEN
    assert TOKEN not in repr(WorkerResolveRequest.model_validate(body))
    for bad in (
        body | {"tenant_id": str(TENANT_B)},
        body | {"access": "pipeline"},
        body | {"token": "short"},
        body | {"token": "has:colon" + "A" * 40},
        body | {"attempt": 0},
        {"document_id": str(DOCUMENT), "attempt": 1},
    ):
        with pytest.raises(ValueError):
            WorkerResolveRequest.model_validate(bad)


def worker_body(**changes: Any) -> dict[str, Any]:
    return {"document_id": str(DOCUMENT), "attempt": 1, "token": TOKEN} | changes


def test_handler_serves_the_worker_route(caplog: pytest.LogCaptureFixture) -> None:
    subject, _, _ = worker_resolver()
    caplog.set_level(logging.INFO)
    response = tss_handler.handle(
        event(worker_body(), user_arn=WORKER_CALLER, resource="/resolve-worker"), SETTINGS, subject
    )
    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["access"] == "worker" and body["document_id"] == str(DOCUMENT)
    assert body["tenant_id"] == str(TENANT_A)
    # The token and the credentials are never logged; the document and attempt are.
    assert TOKEN not in caplog.text and "secret-from-sts" not in caplog.text
    record = caplog.records[-1]
    assert record.document_id == str(DOCUMENT) and record.attempt == 1  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("request_event", "status", "error"),
    [
        # Every other caller is refused on the worker's route...
        (event(worker_body(), resource="/resolve-worker"), 403, "access_not_allowed"),
        (
            event(worker_body(), user_arn=STEPS_CALLER, resource="/resolve-worker"),
            403,
            "access_not_allowed",
        ),
        (
            event(worker_body(), user_arn=None, resource="/resolve-worker"),
            403,
            "caller_not_allowed",
        ),
        # ...and the worker is refused on everyone else's.
        (
            event(good_body(source_identity="worker.x"), user_arn=WORKER_CALLER),
            403,
            "access_not_allowed",
        ),
        (
            event(good_body(source_identity="worker.x", access="pipeline"), user_arn=WORKER_CALLER),
            403,
            "access_not_allowed",
        ),
        (
            event(
                worker_body(token=TOKEN + "x"), user_arn=WORKER_CALLER, resource="/resolve-worker"
            ),
            403,
            "worker_grant_refused",
        ),
        (
            event(worker_body(attempt=2), user_arn=WORKER_CALLER, resource="/resolve-worker"),
            403,
            "worker_grant_refused",
        ),
        (
            event(
                worker_body(tenant_id=str(TENANT_B)),
                user_arn=WORKER_CALLER,
                resource="/resolve-worker",
            ),
            400,
            "invalid_request",
        ),
    ],
)
def test_worker_route_refusals(
    request_event: dict[str, Any], status: int, error: str, caplog: pytest.LogCaptureFixture
) -> None:
    subject, _, sts = worker_resolver()
    caplog.set_level(logging.INFO)
    response = tss_handler.handle(request_event, SETTINGS, subject)
    assert response["statusCode"] == status
    assert json.loads(response["body"]) == {"error": error}
    assert sts.calls == []
    assert TOKEN not in caplog.text


def test_client_sends_a_worker_request_to_its_own_route(monkeypatch: pytest.MonkeyPatch) -> None:
    subject, _, _ = worker_resolver()
    wire = subject.resolve_worker(worker_request(), caller=WORKER).to_wire()
    tss = client()
    seen: list[tuple[str, bytes]] = []

    def fake_signed(path: str, body: bytes) -> Any:
        seen.append((path, body))
        return object()

    monkeypatch.setattr(tss, "signed_request", fake_signed)
    monkeypatch.setattr(tss, "send", lambda _request: wire)
    context = tss.resolve_worker(DOCUMENT, 1, TOKEN)
    assert seen[0][0] == "/resolve-worker"
    assert json.loads(seen[0][1]) == {"document_id": str(DOCUMENT), "attempt": 1, "token": TOKEN}
    assert context.access is StorageAccess.WORKER and context.document_id == DOCUMENT


# --- The client tries again when a call never reached the TSS (2026-11-25) ----------------------


class Gateway:
    """Stands in for urlopen: answers with each queued response in turn."""

    def __init__(self, *answers: tuple[int, dict[str, Any]] | dict[str, Any]) -> None:
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, request: Any, timeout: float) -> Any:
        import io
        import urllib.error
        from email.message import Message

        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, dict):
            return io.BytesIO(json.dumps(answer).encode())
        status, body = answer
        raise urllib.error.HTTPError(
            request.full_url, status, "error", Message(), io.BytesIO(json.dumps(body).encode())
        )


def retrying_client(
    monkeypatch: pytest.MonkeyPatch, gateway: Gateway
) -> tuple[TssClient, list[float]]:
    import urllib.request

    session = boto3.Session(
        aws_access_key_id="AKIAFAKE", aws_secret_access_key="fake", region_name=REGION
    )
    waits: list[float] = []
    tss = TssClient(
        "https://abc123.execute-api.us-east-1.amazonaws.com/v1",
        region=REGION,
        session=session,
        sleep=waits.append,
    )
    monkeypatch.setattr(urllib.request, "urlopen", gateway)
    return tss, waits


# What API Gateway answered on 2026-11-25 when Lambda throttled the TSS's function.
THROTTLED = (500, {"message": "Internal server error"})
ISSUED = {"ok": True}


def test_a_call_that_lambda_throttled_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    gateway = Gateway(THROTTLED, THROTTLED, ISSUED)
    tss, waits = retrying_client(monkeypatch, gateway)
    caplog.set_level(logging.WARNING)
    assert tss.send(tss.signed_request("/resolve", b"{}")) == ISSUED
    assert gateway.calls == 3 and len(waits) == 2
    # Short waits that grow, each within its jitter.
    assert 0.2 <= waits[0] <= 0.6 and 0.4 <= waits[1] <= 1.2
    # A warning each time, never an error: nothing failed.
    assert [r.levelname for r in caplog.records] == ["WARNING", "WARNING"]
    assert caplog.records[0].status == 500  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "answer",
    [
        (429, {"message": "Too Many Requests"}),
        (502, {"message": "Internal server error"}),
        (503, {"message": "Service Unavailable"}),
        (504, {"message": "Endpoint request timed out"}),
        (500, {}),
    ],
)
def test_api_gateways_own_answers_are_tried_again(
    monkeypatch: pytest.MonkeyPatch, answer: tuple[int, dict[str, Any]]
) -> None:
    gateway = Gateway(answer, ISSUED)
    tss, waits = retrying_client(monkeypatch, gateway)
    assert tss.send(tss.signed_request("/resolve", b"{}")) == ISSUED
    assert gateway.calls == 2 and len(waits) == 1


@pytest.mark.parametrize(
    "answer",
    [
        (403, {"error": "access_not_allowed"}),
        (403, {"error": "worker_grant_refused"}),
        (403, {"Message": "User is not authorized to perform: execute-api:Invoke"}),
        (404, {"error": "no_storage_for_tenant"}),
        (409, {"error": "storage_not_active"}),
        (400, {"error": "invalid_request"}),
        # The TSS's own 500s: a fault that asking again will not cure.
        (500, {"error": "tenant_role_refused"}),
        (500, {"error": "storage_profile_invalid"}),
        (500, {"error": "internal_error"}),
    ],
)
def test_the_tsss_own_answers_are_never_tried_again(
    monkeypatch: pytest.MonkeyPatch, answer: tuple[int, dict[str, Any]]
) -> None:
    gateway = Gateway(answer, ISSUED)
    tss, waits = retrying_client(monkeypatch, gateway)
    with pytest.raises(TssRequestError) as refused:
        tss.send(tss.signed_request("/resolve", b"{}"))
    assert refused.value.status == answer[0] and refused.value.transient is False
    assert gateway.calls == 1 and waits == []


def test_after_five_tries_the_last_answer_is_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = Gateway(*[THROTTLED] * 6)
    tss, waits = retrying_client(monkeypatch, gateway)
    with pytest.raises(TssRequestError) as refused:
        tss.send(tss.signed_request("/resolve", b"{}"))
    assert (refused.value.status, refused.value.code) == (500, "Internal server error")
    assert refused.value.transient is True
    assert gateway.calls == 5 and len(waits) == 4
    assert sum(waits) < 10  # well inside a Lambda function's time


def test_a_call_that_took_too_long_is_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 504 after API Gateway's 29 seconds: another try would outlast the caller."""
    import itertools
    import time

    gateway = Gateway((504, {"message": "Endpoint request timed out"}), ISSUED)
    tss, waits = retrying_client(monkeypatch, gateway)
    # The clock the client reads: the call began at 0 and came back 29.5 seconds later.
    calls = itertools.count()
    monkeypatch.setattr(time, "monotonic", lambda: 0.0 if next(calls) == 0 else 29.5)
    with pytest.raises(TssRequestError) as refused:
        tss.send(tss.signed_request("/resolve", b"{}"))
    assert refused.value.status == 504
    assert gateway.calls == 1 and waits == []
