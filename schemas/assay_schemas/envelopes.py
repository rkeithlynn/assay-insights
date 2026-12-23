"""Envelope types, slice 1: the model (owner, 2026-12-22; migration 0032).

A tenant admin defines **field definitions** (a name and a kind, shared by every form that
uses them), **forms** (a code, a title, title hints and the fields a form uses, each optional
unless marked required) and **envelope types** (a code, a title, an ordered set of forms and
the reasons for review the type ignores). An admin gives a document an envelope type, or
chooses one for a batch at upload; every such act is recorded as an example.

**What a document's type does to it is what the demo's did** (`assay_schemas.doctypes`, whose
rules for a missing required field and an ignored reason are unchanged and are used as they
are): nothing of this slice is sent to a model and no model is called.

Everything a tenant writes here (titles, hints, names) is the tenant's own data and wording.
It never goes into an instruction, an event or an audit row a master role reads: IDs,
versions, counts and codes from fixed lists only. **A type's code is the tenant's wording
too** (owner, 2026-12-22): it is in no audit row.

The lists here are frozen in migration 0032 as well; a test holds the two alike.
"""

from __future__ import annotations

from assay_schemas import doctypes, extraction

# The kinds a field definition may be: the six stored kinds (`number` of the demo is
# `integer`; owner, 2026-12-22).
FIELD_KINDS: tuple[str, ...] = (
    extraction.TEXT,
    extraction.DATE,
    extraction.AMOUNT,
    extraction.INTEGER,
    extraction.CODE,
    extraction.PERCENT,
)

# The forms with fields of the platform's own, and the forms an envelope type may hold beside
# a tenant's: the built-in forms keep the codes they have. A tenant's code is capitals and
# digits only, so it can never equal one.
PLATFORM_FORMS: tuple[str, ...] = ("loan_application", "paystub", "id_document")
BUILT_IN_FORMS: tuple[str, ...] = (*PLATFORM_FORMS, extraction.AUDIT_TRAIL, extraction.GENERAL_FORM)
# Refused as a tenant's code (owner, 2026-12-22): they read as a built-in form without its
# underscore, so a code in a log could be taken for one.
LOOK_ALIKE_CODES: tuple[str, ...] = ("PAYSTUB", "IDDOCUMENT", "AUDITTRAIL")


def _platform_fields() -> dict[str, str]:
    """Every field of the built-in forms, by its fixed name, with its one kind."""
    out: dict[str, str] = {}
    for form in PLATFORM_FORMS:
        for name, kind in extraction.FORMS[form].kinds.items():
            if out.setdefault(name, kind) != kind:  # pragma: no cover - held by a test
                raise ValueError(f"{name} has two kinds")
    return out


# The platform's own field definitions: a tenant's form may use one, read-only. Not rows: a
# form names one by its fixed name.
PLATFORM_FIELDS: dict[str, str] = _platform_fields()
# Those the built-in forms mask stay masked wherever they are used.
PLATFORM_SENSITIVE: frozenset[str] = frozenset(
    name for form in PLATFORM_FORMS for name in extraction.FORMS[form].sensitive
)

# What a code is taken for.
CODE_KINDS: tuple[str, ...] = ("form", "envelope")
STATUSES: tuple[str, ...] = ("active", "retired")
# How a document came to have its envelope type. `cleared`: an admin took the type away.
# `recognised` joins with recognition (slice 5).
ORIGINS: tuple[str, ...] = ("assigned", "upload", "cleared")
# An example is a type a person gave: never `cleared`.
EXAMPLE_ORIGINS: tuple[str, ...] = ("assigned", "upload")

# Limits (the demo's, with the new ones the owner approved on 2026-12-22).
CODE_PATTERN = doctypes.CODE_PATTERN
TEXT_PATTERN = doctypes.TEXT_PATTERN
TITLE_MAX = doctypes.TITLE_MAX
HINT_MIN, HINT_MAX, HINTS_MAX = doctypes.HINT_MIN, doctypes.HINT_MAX, doctypes.HINTS_MAX
FIELD_NAME_MAX = doctypes.FIELD_NAME_MAX
FIELD_HINT_MAX = doctypes.FIELD_HINT_MAX
FORM_FIELDS_MAX = doctypes.FIELDS_MAX
FORMS_MAX = 50
ENVELOPE_TYPES_MAX = 50
DEFINITIONS_MAX = 200
ENVELOPE_FORMS_MAX = 20
PAGES_MAX = 1000


def name_key(name: str) -> str:
    """A definition's name as it is compared: without case, and with everything that is not
    a letter or a digit a space. "Loan amount", "loan_amount" and "LOAN-AMOUNT" are one."""
    return " ".join(doctypes.words(name))


# A platform field's name as a tenant's name would be compared with it.
PLATFORM_NAME_KEYS: frozenset[str] = frozenset(name_key(name) for name in PLATFORM_FIELDS)


def code_allowed(code: str) -> bool:
    """A code a tenant may take: 1 to 10 capitals and digits, and not a look-alike."""
    return bool(CODE_PATTERN.match(code)) and code not in LOOK_ALIKE_CODES


def envelope_code_for(form_code: str, taken: set[str] | frozenset[str]) -> str:
    """The code migration 0032 gives the envelope type made from a demo type, whose own code
    stays with the form (owner, 2026-12-22): `E` before the form's code where that fits and
    is free, otherwise `E` and the first free number. Never changed afterwards."""
    first = f"E{form_code}"
    if len(first) <= 10 and first not in taken and code_allowed(first):
        return first
    n = 1
    while f"E{n}" in taken:
        n += 1
    return f"E{n}"
