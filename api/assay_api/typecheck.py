"""Contract Analysis: a group of documents checked against one of the tenant's envelope
types (owner, 2026-12-27).

The person running an analysis may choose an envelope type. Code then says two things of the
group, and nothing else:

- **which of the type's forms are present**: a built-in form when a document of the group
  has a part of that fixed type; one of the tenant's own forms when a form title read from
  a document of the group holds every word of the form's title or of one of its title hints
  (the rule a document's pane already uses to suggest a type);
- **which required fields of the type's forms are filled**: a field is filled when a value
  was stored for a document of the group under a name or a label that holds every word of
  the field's name (the rule the pipeline's last step uses for a missing required field).

**By code alone.** Nothing of a tenant's type goes to a model, and no model is asked. A
form's title, a title hint and a field's name are the tenant's own wording: they are matched
as data, by whole words, and are never an instruction, a pattern or a statement. The result
is kept with the commentary in the tenant's bucket and in no database row.

What it does not do: it does not recognise a form by anything but a stored title; it does
not say which of the tenant's forms a stored value belongs to (a required field is looked
for among every value stored for the group); and it does not say that a value is right.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from assay_schemas import analysis as rules
from assay_schemas import doctypes
from assay_schemas.extraction import GENERAL_FORM

PRESENT, NOT_FOUND = "present", "not_found"
FILLED, NOT_FILLED = "filled", "not_filled"


@dataclass(frozen=True)
class FormOfType:
    """One form of an envelope type at the type's version. `built_in`: its fixed type, for a
    built-in form; otherwise the tenant's own form, with its title, its title hints and the
    names of its required fields."""

    position: int
    title: str
    hints: tuple[str, ...]
    built_in: str | None
    expected: bool
    required: tuple[str, ...]


@dataclass(frozen=True)
class TypeOfEnvelope:
    envelope_type_id: str
    version: int
    code: str
    title: str
    forms: tuple[FormOfType, ...]


@dataclass(frozen=True)
class StoredValue:
    """One value the pipeline stored for a document of the group, by where it is: the
    document's place in the analysis's list, its page, the fixed type of the form it was
    read from, and its name and label. `title`: the value itself, only for a general form's
    title. No other value is read."""

    document: int
    page: int | None
    form_type: str
    name: str
    label: str
    title: str | None = None


@dataclass(frozen=True)
class DocForms:
    """A document of the group and the fixed types of the forms found in it."""

    document: int
    forms: tuple[str, ...]


def name_and_label(field: str) -> tuple[str, str]:
    """A stored field's name and its label (a general form's field is `name: label`)."""
    name, _, label = field.partition(":")
    return name.strip(), label.strip()


def _holds(phrase: str, seen: str) -> bool:
    """Every word of the phrase is a word of what was seen, in any order."""
    want = doctypes.words(phrase)
    have = set(doctypes.words(seen))
    return bool(want) and all(word in have for word in want)


def _titled(form: FormOfType, stored: Sequence[StoredValue]) -> list[int]:
    """The documents with a form title that holds the form's title or one of its hints."""
    phrases = [form.title, *form.hints]
    found: list[int] = []
    for value in stored:
        if value.form_type != GENERAL_FORM or value.title is None:
            continue
        if value.document in found:
            continue
        if any(_holds(phrase, value.title) for phrase in phrases):
            found.append(value.document)
    return sorted(found)


def _places(name: str, stored: Sequence[StoredValue]) -> tuple[bool, list[dict[str, int]]]:
    """Whether a value was stored under the field's name, and where: a place once, in the
    group's order. A value stored with no page is a value all the same, with no place."""
    found = False
    places: list[dict[str, int]] = []
    for value in stored:
        if not (
            doctypes.matches(name, value.name)
            or (value.label and doctypes.matches(name, value.label))
        ):
            continue
        found = True
        if value.page is None:
            continue
        place = {"document": value.document, "page": value.page}
        if place not in places:
            places.append(place)
    places.sort(key=lambda p: (p["document"], p["page"]))
    return found, places[: rules.MAX_FIELD_PLACES]


def check(
    of_type: TypeOfEnvelope, docs: Sequence[DocForms], stored: Sequence[StoredValue]
) -> rules.TypeCheck:
    """The group checked against the type: each form present or not found, each required
    field filled or not filled."""
    forms: list[dict[str, object]] = []
    fields: list[dict[str, object]] = []
    forms_missing = fields_missing = 0
    for form in of_type.forms:
        if form.built_in is not None:
            holders = sorted(d.document for d in docs if form.built_in in d.forms)
        else:
            holders = _titled(form, stored)
        state = PRESENT if holders else NOT_FOUND
        if form.expected and not holders:
            forms_missing += 1
        forms.append(
            {
                "position": form.position,
                "title": form.title,
                "built_in": form.built_in,
                "expected": form.expected,
                "state": state,
                "documents": holders,
            }
        )
        seen: set[str] = set()
        for name in form.required:
            key = " ".join(doctypes.words(name))
            if not key or key in seen or len(fields) >= rules.MAX_CHECKED_FIELDS:
                continue
            seen.add(key)
            found, places = _places(name, stored)
            if not found:
                fields_missing += 1
            fields.append(
                {
                    "form": form.position,
                    "name": name,
                    "state": FILLED if found else NOT_FILLED,
                    "places": places,
                }
            )
    return rules.TypeCheck.model_validate(
        {
            "version": rules.TYPE_CHECK_VERSION,
            "envelope_type_id": of_type.envelope_type_id,
            "envelope_type_version": of_type.version,
            "code": of_type.code,
            "title": of_type.title,
            "forms": forms,
            "fields": fields,
            "forms_missing": forms_missing,
            "fields_missing": fields_missing,
        }
    )
