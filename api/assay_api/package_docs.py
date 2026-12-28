"""A draft package's files as the documents Contract Analysis reads (owner, 2026-12-27).

`docs_of` turns a package's text object (`package_text.files_of`) into the engine's own
documents (`analysis.Doc`), so that Contract Analysis's checks in code, and its one model
call, read a draft package exactly as they read stored documents.

- **One file is one document of the analysis**, in the object's order, under its kind in
  fixed words where a stored document's file name stands.
- **The values code may compare** are the ones it may compare for a stored document:
  grounded, not masked, not flagged as under another label, a field of the form's own
  schema, on a page the file has. A value's number or date is read from its stored form as
  the database reads a stored document's (`assay_db.typed`): what cannot be read is none,
  and never refuses a file. A field that is not usable is left out singly.
- **A file is read as the form its kind says and no other**: a file never says another
  form of itself.
- **The name in the barcode on the back of an ID** (`analysis.BARCODE_NAME`) joins the
  names that must be the applicant's: the application, the pay stub, the front of the ID,
  and the barcode. It is used only where the read says a license's barcode was read, the
  name is plain printable text, and the card does not say the name was cut short (a
  truncated name would disagree with the whole one for no reason).
- **The barcode's date of birth and expiry date** (owner, 2026-12-28) are facts too, each
  only as a day of the calendar in its stored form: the first is compared with the front of
  the ID and the application, the second is read by the expiry check. A name that was cut
  short does not take the dates with it. **Nothing else of the barcode is a fact**: not its
  issue date, not its issuer.
- **The envelope is one file of several forms**, which its read told apart
  (`package_extract.envelope`): each is a form of that one document, with its values, as a
  stored document's forms are. What the read says of a form is checked like every other
  value of the object; one that is not of the shape the read writes is left out singly.
  An envelope whose forms were not told apart has none here, and `envelope_forms` says so.
- **The form a file's kind says stands beside what was read** (`Doc.kind_form`), so that a
  name that could not be read is never taken for one that agrees.
- The pages of an ID's front and back are the pages looked at for a machine-readable zone.

This module is Contract Analysis's. The Envelope summary reads a package through
`package_envelope`, and imports nothing of this one.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from assay_api import analysis, query, typecheck
from assay_api.package_text import ENVELOPE, ID_BACK, ID_FRONT, PackageFile, files_of
from assay_schemas.extraction import (
    AMOUNT,
    AUDIT_TRAIL,
    DATE,
    FORMS,
    GENERAL_FORM,
    ID_DOCUMENT,
    INTEGER,
    LOAN_APPLICATION,
    PAYSTUB,
    PERCENT,
    STORED_FORM,
)

# The form each kind of file is read as (`package_read.KIND_TITLES`: a test holds the two
# alike).
KIND_FORMS: Mapping[str, str] = {
    "application": LOAN_APPLICATION,
    "paystub": PAYSTUB,
    "id_front": ID_DOCUMENT,
}
# What the read says of a barcode it read (`package_read.READ`: the same test).
BARCODE_READ = "read"
MAX_NAME_CHARS = 200


def _number(kind: str | None, value: str) -> Decimal | None:
    if kind in (AMOUNT, PERCENT, INTEGER) and STORED_FORM[kind].fullmatch(value):
        return Decimal(value)
    return None


def _date(kind: str | None, value: str) -> dt.date | None:
    if kind != DATE or not STORED_FORM[DATE].fullmatch(value):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:  # 2026-02-30: no day of the calendar
        return None


def _facts(form: str, fields: Any, pages: int) -> list[analysis.Fact]:
    """The values code may compare, of one file read as `form`."""
    if not isinstance(fields, list):
        return []
    kinds = FORMS[form].kinds
    found: list[analysis.Fact] = []
    for entry in fields:
        if not isinstance(entry, dict):
            continue
        name, value, page = entry.get("name"), entry.get("value"), entry.get("page")
        if not isinstance(name, str) or name not in kinds:
            continue
        if not isinstance(value, str) or not value:
            continue
        if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= pages:
            continue
        if entry.get("grounded") is not True or entry.get("masked") is not False:
            continue
        if entry.get("label_check") in query.FLAGGED_LABEL_CHECKS:
            continue
        kind = kinds[name]
        found.append(
            analysis.Fact(
                form=form,
                name=name,
                value=value,
                number=_number(kind, value),
                date=_date(kind, value),
                page=page,
            )
        )
    return found


def barcode_name(kind: str, head: Mapping[str, Any]) -> str | None:
    """The name a license's barcode gave, where it may be compared: the read says a
    license's barcode was read, the name is plain printable text of a name's length, and
    the card does not say it was cut short."""
    if kind != ID_BACK or head.get("barcode") != BARCODE_READ:
        return None
    card = head.get("license")
    if not isinstance(card, dict) or card.get("name_truncated") is not False:
        return None
    name = card.get("full_name")
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME_CHARS or not name.isprintable():
        return None
    return name


def barcode_dates(kind: str, head: Mapping[str, Any]) -> list[tuple[str, str, dt.date]]:
    """The date of birth and the expiry date a license's barcode gave: each one's name as a
    fact, its stored form and the day. A date that is no day of the calendar is left out."""
    card = head.get("license")
    if kind != ID_BACK or head.get("barcode") != BARCODE_READ or not isinstance(card, dict):
        return []
    found: list[tuple[str, str, dt.date]] = []
    for key, name in (
        ("date_of_birth", analysis.BARCODE_BIRTH_DATE),
        ("expiry_date", analysis.BARCODE_EXPIRY_DATE),
    ):
        value = card.get(key)
        if not isinstance(value, str):
            continue
        day = _date(DATE, value)
        if day is not None:
            found.append((name, value, day))
    return found


class NoEnvelopeFile(ValueError):
    """The package has no envelope: there is nothing to hold against an envelope type."""


class FormsNotToldApart(ValueError):
    """The package's envelope was read, and the forms inside it were not told apart."""


@dataclass(frozen=True)
class EnvelopePart:
    """One form inside an envelope: its fixed type, its pages within the file, and what was
    read of it, unchecked."""

    form_type: str
    first: int
    last: int
    fields: Any


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parts_of(file: PackageFile) -> list[EnvelopePart] | None:
    """The forms inside an envelope file, in its order; None if they were not told apart."""
    said = file.head.get("parts")
    if file.kind != ENVELOPE or not isinstance(said, list):
        return None
    found: list[EnvelopePart] = []
    for part in said:
        if not isinstance(part, dict):
            continue
        form = part.get("form_type")
        first, last = _whole(part.get("start_page")), _whole(part.get("end_page"))
        if not isinstance(form, str) or (form not in FORMS and form != AUDIT_TRAIL):
            continue
        if first is None or last is None or not 1 <= first <= last <= len(file.pages):
            continue
        found.append(EnvelopePart(form, first, last, part.get("fields")))
    return found


def envelope_forms(
    raw: bytes, package_id: uuid.UUID
) -> tuple[list[typecheck.DocForms], list[typecheck.StoredValue]]:
    """What an envelope type is held against, of a draft package: the forms inside its
    envelope, and the names and labels under which a value was read there. **The envelope
    alone**: a pay stub added beside it is not a form of the envelope. Raises
    `NoEnvelopeFile`, or `FormsNotToldApart`."""
    envelopes = [file for file in files_of(raw, package_id) if file.kind == ENVELOPE]
    if not envelopes:
        raise NoEnvelopeFile
    forms: list[typecheck.DocForms] = []
    names: list[typecheck.StoredValue] = []
    for file in envelopes:
        parts = parts_of(file)
        if parts is None:
            raise FormsNotToldApart
        forms.append(
            typecheck.DocForms(file.seq, tuple(dict.fromkeys(part.form_type for part in parts)))
        )
        for part in parts:
            for entry in part.fields if isinstance(part.fields, list) else []:
                if not isinstance(entry, dict):
                    continue
                name, label, value = entry.get("name"), entry.get("label"), entry.get("value")
                if not isinstance(name, str) or not isinstance(value, str) or not value:
                    continue
                page = _whole(entry.get("page"))
                titled = (
                    part.form_type == GENERAL_FORM
                    and name == "title"
                    and entry.get("masked") is False
                )
                names.append(
                    typecheck.StoredValue(
                        document=file.seq,
                        page=page if page is not None and page in file.pages else None,
                        form_type=part.form_type,
                        name=name,
                        label=label if isinstance(label, str) else "",
                        title=value if titled else None,
                    )
                )
    return forms, names


def docs_of(raw: bytes, package_id: uuid.UUID) -> list[analysis.Doc]:
    """The package's files as an analysis's documents. Raises
    `package_text.NotAPackageText`."""
    docs: list[analysis.Doc] = []
    for file in files_of(raw, package_id):
        doc = analysis.Doc(
            seq=file.seq,
            document_id=file.file_id,
            file_name=file.name,
            pages=file.pages,
            ocr_pages=file.ocr_pages,
            kind_form=ID_DOCUMENT if file.kind == ID_BACK else KIND_FORMS.get(file.kind),
            id_back=file.kind == ID_BACK,
        )
        form = KIND_FORMS.get(file.kind)
        # Only the form its kind is read as: a file never says another form of itself.
        if form is not None and file.head.get("form_type") == form:
            doc.forms = (form,)
            doc.facts.extend(_facts(form, file.head.get("fields"), len(file.pages)))
        parts = parts_of(file) or []
        if parts:
            doc.forms = tuple(dict.fromkeys(part.form_type for part in parts))
            for part in parts:
                if part.form_type in KIND_FORMS.values():
                    doc.facts.extend(_facts(part.form_type, part.fields, len(file.pages)))
            doc.id_pages = tuple(
                page
                for part in parts
                if part.form_type == ID_DOCUMENT
                for page in range(part.first, part.last + 1)
            )
        if file.kind in (ID_FRONT, ID_BACK):
            if not doc.forms:
                doc.forms = (ID_DOCUMENT,)
            doc.id_pages = tuple(sorted(file.pages))
        said = barcode_name(file.kind, file.head)
        if said is not None and file.pages:
            doc.facts.append(
                analysis.Fact(
                    form=ID_DOCUMENT,
                    name=analysis.BARCODE_NAME,
                    value=said,
                    number=None,
                    date=None,
                    page=1,
                )
            )
        if file.pages:
            doc.facts.extend(
                analysis.Fact(ID_DOCUMENT, name, value, None, day, 1)
                for name, value, day in barcode_dates(file.kind, file.head)
            )
        docs.append(doc)
    return docs
