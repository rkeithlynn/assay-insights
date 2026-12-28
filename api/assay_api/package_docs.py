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
- **Nothing of the barcode but the name is compared.** Its dates are in the object and are
  not facts here.
- The pages of an ID's front and back are the pages looked at for a machine-readable zone.

This module is Contract Analysis's. The Envelope summary reads a package through
`package_envelope`, and imports nothing of this one.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from assay_api import analysis, query
from assay_api.package_text import ID_BACK, ID_FRONT, files_of
from assay_schemas.extraction import (
    AMOUNT,
    DATE,
    FORMS,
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
        )
        form = KIND_FORMS.get(file.kind)
        # Only the form its kind is read as: a file never says another form of itself.
        if form is not None and file.head.get("form_type") == form:
            doc.forms = (form,)
            doc.facts.extend(_facts(form, file.head.get("fields"), len(file.pages)))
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
        docs.append(doc)
    return docs
