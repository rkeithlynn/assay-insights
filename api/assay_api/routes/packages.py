"""Temporary packages (owner, 2026-12-27): a draft loan package's files, uploaded to be
analysed or summarised before signing.

**Who** (owner, 2026-12-28): tenant admins and tenant users make packages. A tenant user
sees and withdraws only the packages they made; another user's answers 404, as one that is
not there. A tenant admin sees and withdraws all of the tenant's (`only_own`).

**Nothing uploaded here is ever kept as a document.** A package's files go to the tenant's
cases bucket, never to the archive bucket; they are in no ingestion history and in no
search; and they are removed when the package ends or the tenant's file period is over
(`assay_db.packages`).

- `POST /packages`: makes a package with all its files and answers one upload link a file.
  For each file the browser says what it is (a kind from a short list), its media type
  (PDF, JPEG or PNG), its size and its SHA-256. **It sends no file name**: the browser keeps
  the names. A link is signed for that file's exact size, type and SHA-256, so the bucket
  accepts only that content, for 15 minutes at most.
- `GET /packages`: the tenant's latest packages, by state and counts, and whether each
  one's files have been read: a page can use a package once they have.
- `GET /packages/{id}`: one package: its state and each file's kind, size, verdict and
  removal times.
- `POST /packages/{id}/withdraw`: takes a package back. Its files are removed by the next
  sweep, within about five minutes.

**No route returns a file, a link to read one, or a key.** Nothing reads an uploaded file
before its scan verdict is clean, and in this slice nothing reads one at all.

What is checked by code about a file's kind: the media type it may have (a draft envelope
is a PDF). Whether the bytes are what the media type says is checked when the file is first
opened, in the sandbox, by the slice that reads it.

The API asks the storage service for a `case_upload` context bound to the new package, and
for nothing else of a cases bucket. A package made and a package withdrawn each write an
audit row (category `document`) with IDs, counts and fixed codes.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections import Counter
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import status as http
from pydantic import BaseModel, ConfigDict, Field, model_serializer

from assay_api.requestinfo import request_info
from assay_api.security import Caller, TenantMember
from assay_api.storage import PackageStorage, package_upload_link
from assay_db import audit, packages
from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess

router = APIRouter()
log = logging.getLogger(__name__)

ADMIN = "tenant-admin"

FileKind = Literal["envelope", "application", "paystub", "id_front", "id_back", "other"]
MediaType = Literal["application/pdf", "image/jpeg", "image/png"]
PackageStatus = Literal["uploading", "ready", "refused", "withdrawn", "expired"]
# How the read of a ready package's files ended; nothing while none has.
ReadOutcome = Literal["read", "failed"]
FileStatus = Literal["registered", "clean", "infected", "unscanned", "no_verdict"]


def storage(request: Request) -> PackageStorage:
    value: PackageStorage | None = request.app.state.storage
    if value is None:
        raise HTTPException(status_code=http.HTTP_503_SERVICE_UNAVAILABLE, detail="no_storage")
    return value


StorageDep = Annotated[PackageStorage, Depends(storage)]


def only_own(caller: Caller) -> uuid.UUID | None:
    """Whose packages the caller may reach: their own, or all of the tenant's (nothing) for
    a tenant admin. Every read of a package on a tenant route goes through it."""
    return None if caller.account.role == ADMIN else caller.account.user_id


def made_by_another(caller: Caller, created_by: uuid.UUID) -> dict[str, str]:
    """For an audit row about a package someone else made: that person's user ID. The row
    of a package made has its maker as the actor, and so has a row the maker writes."""
    return {} if created_by == caller.account.user_id else {"package_made_by": str(created_by)}


class PackageFileIn(BaseModel):
    """One file as the browser registers it. No name: unknown keys are refused."""

    model_config = ConfigDict(extra="forbid")

    kind: FileKind
    media_type: MediaType
    size_bytes: int = Field(gt=0, le=packages.MAX_PDF_BYTES)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PackageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[PackageFileIn] = Field(min_length=1, max_length=packages.MAX_FILES)


class PackageUploadOut(BaseModel):
    url: str
    headers: dict[str, str]
    expires_at: dt.datetime


class PackageNewFileOut(BaseModel):
    id: uuid.UUID
    kind: FileKind
    # As registered: the browser finds its own file by it (a package has no content twice).
    sha256: str
    upload: PackageUploadOut


class PackageCreated(BaseModel):
    id: uuid.UUID
    status: PackageStatus
    # How many days this package's files are kept at most; 0: removed once read, while the
    # text read from them stays until the package ends (a day).
    file_days: int
    links_expire_at: dt.datetime
    files: list[PackageNewFileOut]


class PackageFileOut(BaseModel):
    id: uuid.UUID
    kind: FileKind
    media_type: MediaType
    size_bytes: int
    status: FileStatus
    verdict_at: dt.datetime | None
    removed_at: dt.datetime | None
    seen_gone_at: dt.datetime | None


class PackageOut(BaseModel):
    id: uuid.UUID
    status: PackageStatus
    reason: str | None
    read: ReadOutcome | None
    created_at: dt.datetime
    file_days: int
    links_expire_at: dt.datetime
    ended_at: dt.datetime | None
    emptied_at: dt.datetime | None
    files: list[PackageFileOut]


class PackageSummary(BaseModel):
    id: uuid.UUID
    status: PackageStatus
    reason: str | None
    read: ReadOutcome | None
    created_at: dt.datetime
    ended_at: dt.datetime | None
    emptied_at: dt.datetime | None
    files: int
    # Who made it, for a tenant admin and a package that is not their own.
    made_by: str | None = None
    # True for a package still ready whose uploaded files are gone, because they had been
    # read. Left out otherwise.
    files_removed: bool | None = None

    @model_serializer(mode="wrap")
    def _only_what_applies(self, handler):  # type: ignore[no-untyped-def]
        out = handler(self)
        for key in ("made_by", "files_removed"):
            if out.get(key) is None:
                out.pop(key, None)
        return out


class PackageList(BaseModel):
    packages: list[PackageSummary]


def _error(status_code: int, code: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=code)


def _audit(
    caller: Caller, request: Request, action: str, package_id: uuid.UUID, detail: dict[str, Any]
) -> None:
    account = caller.account
    audit.write(
        caller.conn,
        tenant_id=account.tenant_id,
        actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
        category=packages.AUDIT_CATEGORY,
        action=action,
        target_type=packages.TARGET,
        target_id=str(package_id),
        target_label=None,
        detail=detail,
        request=request_info(request),
    )


def _out(caller: Caller, package_id: uuid.UUID) -> PackageOut:
    row = packages.get(caller.conn, package_id, made_by=only_own(caller))
    if row is None:
        raise _error(http.HTTP_404_NOT_FOUND, "package_not_found")
    files = packages.files_of(caller.conn, package_id)
    return PackageOut(
        id=row.id,
        status=row.status,
        reason=row.reason,
        read=cast("ReadOutcome | None", packages.read_outcome(caller.conn, package_id)),
        created_at=row.created_at,
        file_days=row.file_days,
        links_expire_at=row.links_expire_at,
        ended_at=row.ended_at,
        emptied_at=row.emptied_at,
        files=[
            PackageFileOut(
                id=f.id,
                kind=f.kind,
                media_type=f.media_type,
                size_bytes=f.size_bytes,
                status=f.status,
                verdict_at=f.verdict_at,
                removed_at=f.removed_at,
                seen_gone_at=f.seen_gone_at,
            )
            for f in files
        ],
    )


@router.post("/packages", response_model=PackageCreated, status_code=http.HTTP_201_CREATED)
def create_package(
    body: PackageIn, caller: TenantMember, store: StorageDep, request: Request
) -> PackageCreated:
    new = [
        packages.NewFile(
            kind=f.kind, media_type=f.media_type, size_bytes=f.size_bytes, sha256=f.sha256
        )
        for f in body.files
    ]
    try:
        packages.check_files(new)
    except packages.PackageError as exc:
        raise _error(http.HTTP_422_UNPROCESSABLE_ENTITY, exc.code) from None

    tenant_id = caller.account.tenant_id
    package_id = uuid.uuid4()
    try:
        ctx = store.package(
            tenant_id, StorageAccess.CASE_UPLOAD, f"package-{package_id.hex[:16]}", package_id
        )
    except TssRequestError:
        log.exception("no package upload context", extra={"tenant_id": str(tenant_id)})
        raise _error(http.HTTP_502_BAD_GATEWAY, "storage_unavailable") from None

    now = dt.datetime.now(dt.UTC)
    created = packages.create(
        caller.conn,
        tenant_id=tenant_id,
        user_id=caller.account.user_id,
        package_id=package_id,
        files=new,
        key_for=ctx.cases_upload_key,
        now=now,
    )
    out: list[PackageNewFileOut] = []
    for given, registered in zip(body.files, created.files, strict=True):
        link = package_upload_link(
            ctx,
            registered.file_id,
            content_type=registered.media_type,
            size_bytes=registered.size_bytes,
            sha256_hex=registered.sha256,
            now=now,
        )
        out.append(
            PackageNewFileOut(
                id=registered.file_id,
                kind=given.kind,
                sha256=registered.sha256,
                upload=PackageUploadOut(
                    url=link.url, headers=link.headers, expires_at=link.expires_at
                ),
            )
        )
    _audit(
        caller,
        request,
        packages.CREATED,
        package_id,
        {
            "files": len(new),
            "kinds": dict(sorted(Counter(f.kind for f in new).items())),
            "file_days": created.file_days,
        },
    )
    return PackageCreated(
        id=package_id,
        status="uploading",
        file_days=created.file_days,
        links_expire_at=created.links_expire_at,
        files=out,
    )


@router.get("/packages", response_model=PackageList)
def list_packages(caller: TenantMember) -> PackageList:
    own = only_own(caller)
    return PackageList(
        packages=[
            PackageSummary(
                id=r.id,
                status=r.status,
                reason=r.reason,
                read=r.read,
                created_at=r.created_at,
                ended_at=r.ended_at,
                emptied_at=r.emptied_at,
                files=r.files,
                made_by=(
                    r.made_by_email
                    if own is None and r.created_by != caller.account.user_id
                    else None
                ),
                files_removed=True if r.status == packages.READY and r.files_removed else None,
            )
            for r in packages.recent(caller.conn, made_by=own)
        ]
    )


@router.get("/packages/{package_id}", response_model=PackageOut)
def get_package(package_id: uuid.UUID, caller: TenantMember) -> PackageOut:
    return _out(caller, package_id)


@router.post("/packages/{package_id}/withdraw", response_model=PackageOut)
def withdraw_package(package_id: uuid.UUID, caller: TenantMember, request: Request) -> PackageOut:
    row = packages.lock(caller.conn, package_id, made_by=only_own(caller))
    if row is None:
        raise _error(http.HTTP_404_NOT_FOUND, "package_not_found")
    if not packages.withdraw(caller.conn, package_id, dt.datetime.now(dt.UTC)):
        raise _error(http.HTTP_409_CONFLICT, "package_ended")
    _audit(
        caller,
        request,
        packages.WITHDRAWN_ACTION,
        package_id,
        {"before": row.status, **made_by_another(caller, row.created_by)},
    )
    return _out(caller, package_id)
