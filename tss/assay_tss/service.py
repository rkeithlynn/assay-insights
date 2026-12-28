"""`resolve`: one tenant's storage context, with 15-minute credentials for nothing else.

Runs in the TSS Lambda, the only principal the tenant role trusts. For each request it:

1. reads the tenant's `tenant_storage` row as database role `tss` (the only reader), with
   `app.tenant_id` set, so row-level security returns that tenant's row or nothing;
2. checks the row against what provisioning must have written (the configured tenant role,
   and the names derived from the tenant ID), so a changed row cannot point at another
   tenant's resources;
3. assumes the tenant role for 900 seconds with the session tags `tenant_id`, `bucket` and
   `vector_bucket`, the caller's source identity, and a session policy that names the exact
   bucket, key, index and face collection.

Tag values and resource names come from the row, never from the caller.

`resolve_worker` (build step 6, second half) serves the pipeline's worker task, which opens
tenants' PDFs and so is trusted least. It names no tenant. It presents a document ID, an
attempt and the one-time token Step Functions gave that task; the tenant comes from the
grant's database row (`pipeline.worker_grant`, migration 0010), and only while the grant is
live: not ended, not expired, for the document's current attempt, with the document still
`processing`. The credentials reach that one document's keys and nothing else
(`policies.worker_session_policy`): in the inbox, the PDF's upload only. The grant's row also
lists the document's companion uploads, and they are left out of the policy
(`policies.worker_pdf_upload_keys`). `resolve` never serves a worker, and `resolve_worker`
serves no one else.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from botocore.exceptions import ClientError

from assay_tss import keys, naming, policies
from assay_tss.models import (
    CREDENTIAL_SECONDS,
    PACKAGE_ACCESS,
    PACKAGE_RECORD_ACCESS,
    PACKAGE_RECORD_REMOVAL,
    Credentials,
    IsolationMode,
    PackageWorkerRequest,
    ResolveRequest,
    StorageAccess,
    StorageContext,
    StorageStatus,
    TenantStorageProfile,
    WorkerResolveRequest,
    check_source_identity,
    source_identity,
)

if TYPE_CHECKING:
    from mypy_boto3_sts import STSClient
    from sqlalchemy import Engine


class TssError(Exception):
    """A refused request. `status` is the HTTP status; `code` is safe to return."""

    status = 500
    code = "internal_error"


class CallerNotAllowed(TssError):
    status = 403
    code = "caller_not_allowed"


class SourceIdentityMismatch(TssError):
    status = 403
    code = "source_identity_mismatch"


class UnknownTenant(TssError):
    status = 404
    code = "no_storage_for_tenant"


class StorageNotActive(TssError):
    status = 409
    code = "storage_not_active"


class StorageProfileInvalid(TssError):
    status = 500
    code = "storage_profile_invalid"


class TenantRoleRefused(TssError):
    """STS would not let the TSS assume the tenant role: a deployment fault, not a caller's."""

    status = 500
    code = "tenant_role_refused"


class AccessNotAllowed(TssError):
    status = 403
    code = "access_not_allowed"


class PackageMismatch(TssError):
    """A package was named for an access that is bound to none, or not named for one
    that is (`case_upload`, `case_remove`)."""

    status = 400
    code = "package_mismatch"


class TenantNotAllowed(TssError):
    """The caller may ask for this access for named tenants only, and this is not one of
    them (owner, 2026-12-22). Said before any tenant is looked up, so it reads the same for
    a tenant that exists and for one that does not."""

    status = 403
    code = "tenant_not_allowed"


class WorkerGrantRefused(TssError):
    """No live grant matches what the worker presented. Deliberately says no more than that:
    a wrong token, an ended or expired grant, another attempt and an unknown document all
    look the same to the caller."""

    status = 403
    code = "worker_grant_refused"


class PackageGrantRefused(TssError):
    """No live grant of a ready package matches what the worker presented. It says no more
    than that: a wrong token, an ended or expired grant, a package that is not ready (still
    uploading, refused, withdrawn, expired) and an unknown package all look the same."""

    status = 403
    code = "package_grant_refused"


class PackageNotReady(TssError):
    """What was read from a package was asked for, and no `ready` package of that tenant has
    that ID. It says no more than that: a package that is uploading, refused, withdrawn or
    expired, another tenant's and an unknown one all look the same."""

    status = 409
    code = "package_not_ready"


# The pipeline's worker task, as its grant of accesses names it: worker access and nothing
# else. It is the one caller that is issued anything against a grant: a document's attempt,
# and (temporary packages, slice 3) a ready package's read.
WORKER_ONLY = frozenset({StorageAccess.WORKER})


@dataclass(frozen=True)
class CallerGrant:
    """What one caller role may ask for: its service name and the accesses it may use.

    `tenants` limits an access to named tenants (owner, 2026-12-22): an access that is a
    key of it is issued for those tenants and for no other; an access that is not a key is
    issued for any tenant, as before. The isolation runner's `vector_cleanup` is so
    limited, to the two test tenants."""

    service: str
    access: frozenset[StorageAccess]
    tenants: Mapping[StorageAccess, frozenset[uuid.UUID]] = field(default_factory=dict)


def parse_callers(raw: str) -> dict[str, CallerGrant]:
    """`TSS_CALLERS`: {"<role name>": {"service": "<name>", "access": ["read", ...]}}.

    An entry may also have `"tenants": {"<access>": ["<tenant id>", ...]}`: that access,
    which must be one of the entry's own, is then issued for those tenants only. An empty
    list is "for no tenant", never "for any"."""
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise ValueError("TSS_CALLERS must be a JSON object of role name to grant")
    callers: dict[str, CallerGrant] = {}
    for role, grant in document.items():
        if not (
            isinstance(role, str)
            and isinstance(grant, dict)
            and {"service", "access"} <= set(grant) <= {"service", "access", "tenants"}
            and isinstance(grant["service"], str)
            and isinstance(grant["access"], list)
            and grant["access"]
        ):
            raise ValueError(f"TSS_CALLERS entry for {role!r} must be {{service, access}}")
        access = frozenset(StorageAccess(a) for a in grant["access"])
        callers[role] = CallerGrant(
            service=grant["service"],
            access=access,
            tenants=_tenant_limits(role, grant.get("tenants", {}), access),
        )
    return callers


def _tenant_limits(
    role: str, raw: object, access: frozenset[StorageAccess]
) -> dict[StorageAccess, frozenset[uuid.UUID]]:
    """An entry's `tenants`, checked: a map from one of the entry's own accesses to a list
    of tenant IDs. Anything else is refused, so that a misspelt limit never reads as none."""
    if not isinstance(raw, dict):
        raise ValueError(f"TSS_CALLERS entry for {role!r}: tenants must be an object")
    limits: dict[StorageAccess, frozenset[uuid.UUID]] = {}
    for name, ids in raw.items():
        limited = StorageAccess(name)
        if limited not in access or limited is StorageAccess.WORKER:
            raise ValueError(f"TSS_CALLERS entry for {role!r}: tenants names another access")
        if not (isinstance(ids, list) and all(isinstance(i, str) for i in ids)):
            raise ValueError(f"TSS_CALLERS entry for {role!r}: tenants must list tenant IDs")
        limits[limited] = frozenset(uuid.UUID(i) for i in ids)
    return limits


@dataclass(frozen=True)
class ServiceSettings:
    region: str
    name_prefix: str
    tenant_role_arn: str
    # IAM role name of each allowed caller -> its service name and allowed accesses.
    callers: Mapping[str, CallerGrant]

    @property
    def account_id(self) -> str:
        # arn:aws:iam::<account>:role/<name>
        return self.tenant_role_arn.split(":")[4]

    @classmethod
    def from_env(cls) -> ServiceSettings:
        return cls(
            region=os.environ["AWS_REGION"],
            name_prefix=naming.check_prefix(os.environ["NAME_PREFIX"]),
            tenant_role_arn=os.environ["TENANT_ROLE_ARN"],
            callers=parse_callers(os.environ["TSS_CALLERS"]),
        )


@dataclass(frozen=True)
class WorkerGrant:
    """A live grant: the tenant its row names, and its document's clean inbox keys (the
    PDF's upload and any companion file's; the worker's policy takes the PDF's only)."""

    tenant_id: uuid.UUID
    inbox_keys: tuple[str, ...]


def token_hash(token: str) -> str:
    """As assay_db.grants.token_hash: the only form of a token the database holds."""
    return hashlib.sha256(token.encode()).hexdigest()


class StorageReader(Protocol):
    def profile(self, tenant_id: uuid.UUID) -> TenantStorageProfile | None: ...

    def worker_grant(
        self, document_id: uuid.UUID, attempt: int, token_sha256: str
    ) -> WorkerGrant | None: ...

    def package_grant(self, package_id: uuid.UUID, token_sha256: str) -> uuid.UUID | None: ...

    def package_ready(self, tenant_id: uuid.UUID, package_id: uuid.UUID) -> bool: ...


class DbStorageReader:
    """Reads `tenant_storage` as database role `tss`, one tenant per transaction."""

    QUERY = (
        "SELECT tenant_id, mode, bucket, prefix, kms_key_arn, role_arn, vector_bucket, "
        "vector_index, region, version, status FROM assay.tenant_storage WHERE tenant_id = :tid"
    )

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def profile(self, tenant_id: uuid.UUID) -> TenantStorageProfile | None:
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(
                text("SELECT pg_catalog.set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            row = conn.execute(text(self.QUERY), {"tid": tenant_id}).mappings().one_or_none()
        if row is None:
            return None
        try:
            return TenantStorageProfile.model_validate(dict(row))
        except ValueError as exc:
            raise StorageProfileInvalid(str(exc)) from None

    GRANT_QUERY = (
        "SELECT tenant_id, inbox_keys FROM pipeline.worker_grant(:document, :attempt, :hash)"
    )

    def worker_grant(
        self, document_id: uuid.UUID, attempt: int, token_sha256: str
    ) -> WorkerGrant | None:
        """The live grant for this document, attempt and token, or None. No tenant is set:
        the lookup answers with a tenant ID and inbox keys (IDs only) and nothing else."""
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            row = conn.execute(
                text(self.GRANT_QUERY),
                {"document": document_id, "attempt": attempt, "hash": token_sha256},
            ).one_or_none()
        if row is None:
            return None
        return WorkerGrant(tenant_id=row.tenant_id, inbox_keys=tuple(row.inbox_keys or ()))

    PACKAGE_GRANT_QUERY = "SELECT pipeline.package_grant(:package, :hash)"

    def package_grant(self, package_id: uuid.UUID, token_sha256: str) -> uuid.UUID | None:
        """The tenant of the live grant for this package and token, if the package is
        ready; or None. No tenant is set: the lookup answers with a tenant ID alone."""
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            tenant = conn.execute(
                text(self.PACKAGE_GRANT_QUERY), {"package": package_id, "hash": token_sha256}
            ).scalar_one_or_none()
        return tenant if isinstance(tenant, uuid.UUID) else None

    PACKAGE_READY_QUERY = "SELECT pipeline.package_is_ready(:tenant, :package)"

    def package_ready(self, tenant_id: uuid.UUID, package_id: uuid.UUID) -> bool:
        """Whether this tenant has a `ready` package with this ID (migration 0041)."""
        from sqlalchemy import text

        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            ready = conn.execute(
                text(self.PACKAGE_READY_QUERY), {"tenant": tenant_id, "package": package_id}
            ).scalar_one_or_none()
        return ready is True


def caller_service(user_arn: str | None, callers: Mapping[str, CallerGrant]) -> CallerGrant:
    """The grant of the IAM role that signed the request, from API Gateway."""
    # arn:aws:sts::<account>:assumed-role/<role name>/<session name>
    parts = (user_arn or "").split(":", 5)
    if len(parts) == 6 and parts[2] == "sts" and parts[5].startswith("assumed-role/"):
        segments = parts[5].split("/")
        if len(segments) == 3 and segments[1] in callers:
            return callers[segments[1]]
    raise CallerNotAllowed("the calling role is not a known TSS caller")


# What a request's parts took, in whole milliseconds, for the function's log: `db_ms` (the
# database reads, with the connection when it had to be made) and `sts_ms` (assuming the
# tenant's role). Numbers only.
Timings = dict[str, int]
# Kept with a request's timings, though it is no time: STS's `PackedPolicySize` for the
# session it issued, a whole number of percent. A session over 100 is refused by STS.
PACKED_POLICY_PERCENT = "packed_policy_percent"


def _clock() -> float:
    return time.monotonic()


@contextmanager
def timed(timings: Timings | None, part: str) -> Iterator[None]:
    """Add how long the block took to `timings[part]`; nothing if no timings are kept."""
    started = _clock()
    try:
        yield
    finally:
        if timings is not None:
            took = max(0, int((_clock() - started) * 1000))
            timings[part] = timings.get(part, 0) + took


class Resolver:
    def __init__(self, settings: ServiceSettings, reader: StorageReader, sts: STSClient) -> None:
        self._settings = settings
        self._reader = reader
        self._sts = sts

    def _checked_profile(
        self, tenant_id: uuid.UUID, timings: Timings | None = None
    ) -> TenantStorageProfile:
        s = self._settings
        with timed(timings, "db_ms"):
            profile = self._reader.profile(tenant_id)
        if profile is None:
            raise UnknownTenant("no storage for this tenant")
        if profile.status is not StorageStatus.ACTIVE:
            raise StorageNotActive("this tenant's storage is not active")
        expected = {
            "tenant_id": tenant_id,
            "mode": IsolationMode.DEDICATED,
            "role_arn": s.tenant_role_arn,
            "bucket": naming.bucket_name(s.name_prefix, tenant_id),
            "vector_bucket": naming.vector_bucket_name(s.name_prefix, tenant_id),
            "vector_index": naming.VECTOR_INDEX,
            "region": s.region,
        }
        wrong = sorted(k for k, v in expected.items() if getattr(profile, k) != v)
        key_prefix = f"arn:aws:kms:{s.region}:{s.account_id}:key/"
        if not profile.kms_key_arn.startswith(key_prefix):
            wrong.append("kms_key_arn")
        if wrong:
            raise StorageProfileInvalid(f"tenant_storage row has unexpected {', '.join(wrong)}")
        return profile

    def resolve(
        self, request: ResolveRequest, *, caller: CallerGrant, timings: Timings | None = None
    ) -> StorageContext:
        """`caller` comes from the signing IAM role, never from the request."""
        claimed, _job = check_source_identity(request.source_identity)
        if claimed != caller.service:
            raise SourceIdentityMismatch("source identity must start with the caller's service")
        # A worker never names a tenant, and no one names worker access: `resolve_worker`.
        if StorageAccess.WORKER in caller.access or request.access is StorageAccess.WORKER:
            raise AccessNotAllowed("worker access is issued only against an attempt grant")
        # And no one names a package's read: `resolve_package_worker`, against a grant.
        if request.access is StorageAccess.CASE_READ:
            raise AccessNotAllowed("a package is read only against a package grant")
        if request.access not in caller.access:
            raise AccessNotAllowed(f"{caller.service} may not ask for {request.access.value}")
        # An access limited to named tenants: refused for any other, before a tenant is
        # looked up.
        allowed = caller.tenants.get(request.access)
        if allowed is not None and request.tenant_id not in allowed:
            raise TenantNotAllowed(
                f"{caller.service} may not ask for {request.access.value} for that tenant"
            )
        bound = request.access in (
            *PACKAGE_ACCESS,
            *PACKAGE_RECORD_ACCESS,
            *PACKAGE_RECORD_REMOVAL,
        )
        if bound != (request.package_id is not None):
            raise PackageMismatch("a package is named for the accesses bound to one, and no other")
        # The isolation tests' own prefix: for a caller limited to named tenants (the
        # runner, for the two test tenants) and for no other.
        reserved = request.package_id is not None and keys.is_reserved(request.package_id)
        if reserved and allowed is None:
            raise AccessNotAllowed("the reserved isolation-test ID is no package's")
        # What was read from a package is read back only while the package is `ready`: every
        # file scanned clean, and not ended since. The database says so, never the caller.
        # The reserved ID is no package's and has no text object (the isolation runner's).
        if (
            request.access is StorageAccess.CASE_TEXT_READ
            and request.package_id is not None
            and not reserved
        ):
            with timed(timings, "db_ms"):
                ready = self._reader.package_ready(request.tenant_id, request.package_id)
            if not ready:
                raise PackageNotReady("no ready package of this tenant has this ID")
        profile = self._checked_profile(request.tenant_id, timings)
        if request.package_id is not None and request.access in PACKAGE_RECORD_ACCESS:
            policy = policies.package_record_policy_json(
                request.access, profile, package_id=request.package_id
            )
        elif request.package_id is not None and request.access in PACKAGE_RECORD_REMOVAL:
            policy = policies.package_record_removal_policy_json(
                request.access, profile, package_id=request.package_id
            )
        elif request.package_id is not None:
            # Bound to one package of the tenant's cases bucket (the request's own
            # check: a package is named for these two accesses and for no other).
            policy = policies.package_session_policy_json(
                request.access, profile, package_id=request.package_id
            )
        else:
            policy = policies.session_policy_json(
                request.access, profile, account_id=self._settings.account_id
            )
        return self._issue(
            profile,
            access=request.access,
            identity=request.source_identity,
            policy=policy,
            package_id=request.package_id,
            timings=timings,
        )

    def resolve_worker(
        self,
        request: WorkerResolveRequest,
        *,
        caller: CallerGrant,
        timings: Timings | None = None,
    ) -> StorageContext:
        """Credentials for one document, for the tenant its live grant names.

        `caller` comes from the signing IAM role. The tenant comes from the grant's row.
        """
        if caller.access != frozenset({StorageAccess.WORKER}):
            raise AccessNotAllowed(f"{caller.service} is not the pipeline's worker")
        if keys.is_reserved(request.document_id):
            raise WorkerGrantRefused("the reserved isolation-test document ID is never processed")
        with timed(timings, "db_ms"):
            grant = self._reader.worker_grant(
                request.document_id,
                request.attempt,
                token_hash(request.token.get_secret_value()),
            )
        if grant is None:
            raise WorkerGrantRefused("no live grant for this document, attempt and token")
        profile = self._checked_profile(grant.tenant_id, timings)
        try:
            # The row lists every clean inbox file of the document. The worker gets the PDF's
            # upload only: a companion file's is left out (owner, 2026-11-27).
            policy = policies.worker_session_policy_json(
                profile,
                document_id=request.document_id,
                inbox_keys=policies.worker_pdf_upload_keys(request.document_id, grant.inbox_keys),
                # For the ARN of the tenant's vector index, which the task writes to (stage 4a).
                account_id=self._settings.account_id,
            )
        except ValueError as exc:
            # The grant's row names something that is not an upload key, or two uploads
            # under the document's own ID.
            raise StorageProfileInvalid(f"worker grant row: {exc}") from None
        return self._issue(
            profile,
            access=StorageAccess.WORKER,
            identity=source_identity(
                caller.service, f"{request.document_id.hex[:12]}-a{request.attempt}"
            ),
            policy=policy,
            document_id=request.document_id,
            timings=timings,
        )

    def resolve_package_worker(
        self,
        request: PackageWorkerRequest,
        *,
        caller: CallerGrant,
        timings: Timings | None = None,
    ) -> StorageContext:
        """Credentials to read one ready package, for the tenant its live grant names.

        `caller` comes from the signing IAM role. The tenant comes from the grant's row,
        which answers only while the package is `ready`: every file scanned clean. So no
        reading session exists for a package whose scan verdicts are not all clean.
        """
        if caller.access != WORKER_ONLY:
            raise AccessNotAllowed(f"{caller.service} is not the pipeline's worker")
        if keys.is_reserved(request.package_id):
            raise PackageGrantRefused("the reserved isolation-test ID is no package's")
        with timed(timings, "db_ms"):
            tenant_id = self._reader.package_grant(
                request.package_id, token_hash(request.token.get_secret_value())
            )
        if tenant_id is None:
            raise PackageGrantRefused("no live grant of a ready package for this token")
        profile = self._checked_profile(tenant_id, timings)
        return self._issue(
            profile,
            access=StorageAccess.CASE_READ,
            identity=source_identity(caller.service, f"{request.package_id.hex[:12]}-pkg"),
            policy=policies.package_read_policy_json(profile, package_id=request.package_id),
            package_id=request.package_id,
            timings=timings,
        )

    def _issue(
        self,
        profile: TenantStorageProfile,
        *,
        access: StorageAccess,
        identity: str,
        policy: str,
        document_id: uuid.UUID | None = None,
        package_id: uuid.UUID | None = None,
        timings: Timings | None = None,
    ) -> StorageContext:
        try:
            with timed(timings, "sts_ms"):
                response = self._sts.assume_role(
                    RoleArn=profile.role_arn,
                    RoleSessionName=f"t-{profile.tenant_id.hex[:8]}-{access.value}",
                    DurationSeconds=CREDENTIAL_SECONDS,
                    Tags=policies.session_tags(profile),  # type: ignore[arg-type]
                    SourceIdentity=identity,
                    Policy=policy,
                )
        except ClientError as exc:
            # STS's own words go to the log, where they name the refused action. The
            # caller gets only the code.
            reason = exc.response.get("Error", {})
            raise TenantRoleRefused(
                f"{reason.get('Code', 'unknown')}: {reason.get('Message', '')}"
            ) from exc
        # How full STS says the session's packed policy and tags are, in percent of its limit
        # (owner's fourth tag, 2026-12-27: a tag counts toward it). A number, for the log.
        packed = response.get("PackedPolicySize")
        if timings is not None and isinstance(packed, int) and not isinstance(packed, bool):
            timings[PACKED_POLICY_PERCENT] = packed
        creds: Any = response["Credentials"]
        return StorageContext(
            tenant_id=profile.tenant_id,
            access=access,
            source_identity=identity,
            document_id=document_id,
            package_id=package_id,
            region=profile.region,
            bucket=profile.bucket,
            kms_key_arn=profile.kms_key_arn,
            vector_bucket=profile.vector_bucket,
            vector_index=profile.vector_index,
            face_collection=profile.face_collection,
            credentials=Credentials(
                access_key_id=creds["AccessKeyId"],
                secret_access_key=creds["SecretAccessKey"],
                session_token=creds["SessionToken"],
                expiration=creds["Expiration"],
            ),
        )
