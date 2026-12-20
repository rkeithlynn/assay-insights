"""A tenant's profile (owner, 2026-12-13): its display name, EIN, United States address,
phone number and three contact email addresses.

- `GET /settings/profile` and `PUT` (tenant admin): the caller's tenant's own profile, as
  `app_tenant`, so only its tenant's row exists for it. **The EIN is answered in full here,
  to the tenant's admins, and nowhere else.** A tenant user sees the display name (`GET
  /me`) and nothing more of the profile. The tenant admin edits the display name; **the
  legal name is not theirs to change**.
- `GET /admin/tenants/{id}/profile` (both master roles): the profile as master roles see it,
  from `platform.tenant_profiles_v`: **everything but the EIN**, whose last four digits
  stand in its place.
- `PUT /admin/tenants/{id}/name` (master admin): the tenant's legal name (`tenants.name`).

**The three email addresses are stored only.** There is no mail service: nothing is sent to
them, and no address is confirmed.

Every change writes an audit row (category `tenant`; `profile_changed` or `renamed`) with
the changed values before and after. **An EIN is never in an audit row**: its last four
digits are, under `ein_last4`. A request that changes nothing writes none. Nothing of a
profile is logged: a refusal is a code.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from assay_api.database import Databases
from assay_api.requestinfo import request_info
from assay_api.security import MasterAdmin, PlatformMember, TenantAdmin
from assay_db import audit, tenants

router = APIRouter()

PROFILE_CHANGED = "profile_changed"
RENAMED = "renamed"
COUNTRY = "US"
# The longest value a request may give for any one field: a bound on what is read at all.
MAX_INPUT = 400
MAX_DISPLAY_NAME = 200
MAX_ADDRESS_LINE = 100
MAX_CITY = 60
MAX_EMAIL = 254
# An employer identification number as the IRS writes it. A Social Security number's form
# (three digits, two, four) does not fit, and is refused by its own code.
EIN = re.compile(r"[0-9]{2}-[0-9]{7}")
SSN_SHAPE = re.compile(r"[0-9]{3}-[0-9]{2}-[0-9]{4}")
ZIP = re.compile(r"[0-9]{5}(-[0-9]{4})?")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# United States Postal Service abbreviations: the states, the District of Columbia, the
# territories and the three military "states".
STATES = frozenset(
    {
        "AL",
        "AK",
        "AZ",
        "AR",
        "CA",
        "CO",
        "CT",
        "DE",
        "FL",
        "GA",
        "HI",
        "ID",
        "IL",
        "IN",
        "IA",
        "KS",
        "KY",
        "LA",
        "ME",
        "MD",
        "MA",
        "MI",
        "MN",
        "MS",
        "MO",
        "MT",
        "NE",
        "NV",
        "NH",
        "NJ",
        "NM",
        "NY",
        "NC",
        "ND",
        "OH",
        "OK",
        "OR",
        "PA",
        "RI",
        "SC",
        "SD",
        "TN",
        "TX",
        "UT",
        "VT",
        "VA",
        "WA",
        "WV",
        "WI",
        "WY",
        "DC",
        "AS",
        "GU",
        "MP",
        "PR",
        "VI",
        "AA",
        "AE",
        "AP",
    }
)
# The columns a tenant admin edits, in the order the page shows them.
EDITABLE = (
    "display_name",
    "ein",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "zip",
    "phone",
    "primary_email",
    "billing_email",
    "alerts_email",
)
EMAILS = ("primary_email", "billing_email", "alerts_email")
# Built from the fixed names above; every value is a bound parameter.
UPDATE = (
    "UPDATE assay.tenant_profile SET "  # noqa: S608  # nosec B608
    + ", ".join(f"{name} = :{name}" for name in EDITABLE)
    + ", updated_at = now(), updated_by = :user WHERE tenant_id = :tenant"
)


def databases(request: Request) -> Databases:
    dbs: Databases = request.app.state.databases
    return dbs


Dbs = Annotated[Databases, Depends(databases)]


class ProfileOut(BaseModel):
    """A tenant's profile, as its own admins see it."""

    legal_name: str
    display_name: str
    # In full: this answer goes to the tenant's own admins only.
    ein: str | None
    ein_last4: str | None
    address_line1: str | None
    address_line2: str | None
    city: str | None
    state: str | None
    zip: str | None
    country: str
    phone: str | None
    primary_email: str | None
    billing_email: str | None
    alerts_email: str | None
    updated_at: dt.datetime | None


class ProfileForAdmins(BaseModel):
    """A tenant's profile, as master roles see it: no EIN, its last four digits only."""

    legal_name: str
    display_name: str
    ein_last4: str | None
    address_line1: str | None
    address_line2: str | None
    city: str | None
    state: str | None
    zip: str | None
    country: str
    phone: str | None
    primary_email: str | None
    billing_email: str | None
    alerts_email: str | None
    updated_at: dt.datetime | None


Text = Annotated[str | None, Field(default=None, max_length=MAX_INPUT)]


class ProfileIn(BaseModel):
    """Every value the page shows, as the admin left it. An empty value clears the field."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=MAX_INPUT)
    ein: Text
    address_line1: Text
    address_line2: Text
    city: Text
    state: Text
    zip: Text
    phone: Text
    primary_email: Text
    billing_email: Text
    alerts_email: Text


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_INPUT)


def _invalid(code: str) -> HTTPException:
    return HTTPException(status_code=422, detail=code)


def _plain(value: str | None) -> str | None:
    """One line of plain text: spacing collapsed, nothing if nothing is left. A control
    character anywhere refuses the value."""
    if value is None:
        return None
    if any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in value):
        raise _invalid("profile_value_invalid")
    cleaned = " ".join(value.split())
    return cleaned or None


def phone_number(value: str | None) -> str | None:
    """A United States phone number as `+1` and ten digits, however it was typed: spaces,
    hyphens, dots and brackets are dropped, and a leading `+1` or `1` is the country code."""
    if value is None:
        return None
    if re.fullmatch(r"[0-9+(). -]+", value) is None:
        raise _invalid("phone_invalid")
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01" or "+" in value.lstrip()[1:]:
        raise _invalid("phone_invalid")
    return f"+1{digits}"


def cleaned(body: ProfileIn) -> dict[str, str | None]:
    """The request's values as they are stored, or a refusal by a code that names the field's
    kind. No value is ever part of such a refusal."""
    values: dict[str, str | None] = {name: _plain(getattr(body, name)) for name in EDITABLE}
    display = values["display_name"]
    if display is None or len(display) > MAX_DISPLAY_NAME:
        raise _invalid("display_name_invalid")
    ein = values["ein"]
    if ein is not None and EIN.fullmatch(ein) is None:
        # Said apart: a Social Security number does not belong here at all.
        raise _invalid("ein_is_ssn" if SSN_SHAPE.fullmatch(ein) else "ein_invalid")
    for name in ("address_line1", "address_line2"):
        line = values[name]
        if line is not None and len(line) > MAX_ADDRESS_LINE:
            raise _invalid("address_invalid")
    if values["address_line2"] is not None and values["address_line1"] is None:
        raise _invalid("address_invalid")
    if values["city"] is not None and len(values["city"]) > MAX_CITY:
        raise _invalid("address_invalid")
    state = values["state"]
    if state is not None:
        values["state"] = state = state.upper()
        if state not in STATES:
            raise _invalid("state_invalid")
    zip_code = values["zip"]
    if zip_code is not None and ZIP.fullmatch(zip_code) is None:
        raise _invalid("zip_invalid")
    values["phone"] = phone_number(values["phone"])
    for name in EMAILS:
        address = values[name]
        if address is not None and (len(address) > MAX_EMAIL or EMAIL.fullmatch(address) is None):
            raise _invalid("email_invalid")
    return values


def last4(ein: str | None) -> str | None:
    return None if ein is None else ein[-4:]


def for_audit(values: dict[str, Any]) -> dict[str, Any]:
    """Profile values as an audit row may hold them: the EIN as its last four digits."""
    shown = {name: value for name, value in values.items() if name != "ein"}
    if "ein" in values:
        shown["ein_last4"] = last4(values["ein"])
    return shown


# --- The tenant's own -----------------------------------------------------------------------

OWN = (
    "SELECT p.display_name, p.ein, p.ein_last4, p.address_line1, p.address_line2, p.city, "
    "p.state, p.zip, p.country, p.phone, p.primary_email, p.billing_email, p.alerts_email, "
    "p.updated_at, t.name AS legal_name FROM assay.tenant_profile p "
    "JOIN assay.tenants t ON t.id = p.tenant_id WHERE p.tenant_id = :id"
)


def _own(conn: Connection, tenant_id: uuid.UUID, *, lock: bool = False) -> Any:
    row = conn.execute(text(OWN + (" FOR UPDATE OF p" if lock else "")), {"id": tenant_id})
    found = row.one_or_none()
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="profile_not_found")
    return found


def _out(row: Any) -> ProfileOut:
    return ProfileOut(
        legal_name=row.legal_name,
        display_name=row.display_name,
        ein=row.ein,
        ein_last4=row.ein_last4,
        address_line1=row.address_line1,
        address_line2=row.address_line2,
        city=row.city,
        state=row.state,
        zip=row.zip,
        country=row.country,
        phone=row.phone,
        primary_email=row.primary_email,
        billing_email=row.billing_email,
        alerts_email=row.alerts_email,
        updated_at=row.updated_at,
    )


@router.get("/settings/profile", response_model=ProfileOut)
def settings_profile(caller: TenantAdmin) -> ProfileOut:
    return _out(_own(caller.conn, caller.account.tenant_id))


@router.put("/settings/profile", response_model=ProfileOut)
def set_profile(body: ProfileIn, caller: TenantAdmin, request: Request) -> ProfileOut:
    account = caller.account
    values = cleaned(body)
    row = _own(caller.conn, account.tenant_id, lock=True)
    before = {name: getattr(row, name) for name in EDITABLE}
    changed = [name for name in EDITABLE if before[name] != values[name]]
    if changed:
        caller.conn.execute(
            text(UPDATE), {**values, "user": account.user_id, "tenant": account.tenant_id}
        )
        audit.write(
            caller.conn,
            tenant_id=account.tenant_id,
            actor=audit.AuditActor(role=account.role, user_id=account.user_id, email=account.email),
            category="tenant",
            action=PROFILE_CHANGED,
            target_type="tenant",
            target_id=str(account.tenant_id),
            target_label=account.tenant_name,
            detail={
                # Names only, the EIN among them when it changed, even if its last four
                # digits did not.
                "changed": changed,
                "before": for_audit({name: before[name] for name in changed}),
                "after": for_audit({name: values[name] for name in changed}),
            },
            request=request_info(request),
        )
    return _out(_own(caller.conn, account.tenant_id))


# --- Master roles ---------------------------------------------------------------------------

FOR_ADMINS = (
    "SELECT t.name AS legal_name, p.display_name, p.ein_last4, p.address_line1, "
    "p.address_line2, p.city, p.state, p.zip, p.country, p.phone, p.primary_email, "
    "p.billing_email, p.alerts_email, p.updated_at FROM assay.tenants t "
    "LEFT JOIN platform.tenant_profiles_v p ON p.tenant_id = t.id "
    "WHERE t.id = :id AND t.kind = 'business'"
)


def _for_admins(conn: Connection, tenant_id: uuid.UUID) -> ProfileForAdmins:
    row = conn.execute(text(FOR_ADMINS), {"id": tenant_id}).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_not_found")
    return ProfileForAdmins(
        legal_name=row.legal_name,
        # A tenant with no profile row yet shows under its legal name.
        display_name=row.display_name or row.legal_name,
        ein_last4=row.ein_last4,
        address_line1=row.address_line1,
        address_line2=row.address_line2,
        city=row.city,
        state=row.state,
        zip=row.zip,
        country=row.country or COUNTRY,
        phone=row.phone,
        primary_email=row.primary_email,
        billing_email=row.billing_email,
        alerts_email=row.alerts_email,
        updated_at=row.updated_at,
    )


@router.get("/admin/tenants/{tenant_id}/profile", response_model=ProfileForAdmins)
def tenant_profile(tenant_id: uuid.UUID, caller: PlatformMember) -> ProfileForAdmins:
    return _for_admins(caller.conn, tenant_id)


@router.put("/admin/tenants/{tenant_id}/name", response_model=ProfileForAdmins)
def set_legal_name(
    tenant_id: uuid.UUID, body: NameIn, caller: MasterAdmin, dbs: Dbs, request: Request
) -> ProfileForAdmins:
    """The tenant's legal name: a master admin's to change, never the tenant's own. The
    display name is the tenant's, and is not touched."""
    try:
        name = tenants.check_name(body.name, "tenant name")
    except ValueError:
        raise _invalid("tenant_name_invalid") from None
    account = caller.account
    with dbs.platform_writer() as writer:
        row = writer.execute(
            text("SELECT name FROM assay.tenants WHERE id = :id AND kind = 'business' FOR UPDATE"),
            {"id": tenant_id},
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="tenant_not_found")
        if row.name != name:
            writer.execute(
                text("UPDATE assay.tenants SET name = :name WHERE id = :id"),
                {"name": name, "id": tenant_id},
            )
            audit.write(
                writer,
                tenant_id=tenant_id,
                actor=audit.AuditActor(
                    role=account.role, user_id=account.user_id, email=account.email
                ),
                category="tenant",
                action=RENAMED,
                target_type="tenant",
                target_id=str(tenant_id),
                target_label=name,
                detail={"before": {"name": row.name}, "after": {"name": name}},
                request=request_info(request),
            )
    with dbs.platform() as reader:
        return _for_admins(reader, tenant_id)
