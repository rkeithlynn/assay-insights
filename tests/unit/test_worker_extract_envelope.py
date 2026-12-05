"""A general form's reference number that is the document's envelope ID is stored whole
(owner, 2026-12-04).

The exception to masking of 2026-12-01 (`extract.stored_whole`) looked only at the forms
the extract step reads. The envelope ID is read and stored whole by the signers step: an
audit trail's, as a field of the trail, and an envelope stamp read by rule from the pages.
So a general form that prints the envelope ID as a reference number kept only its last
four characters beside the same ID stored whole.

Now the signers step hands the extract step the envelope IDs it stored, in the task's
memory, and `stored_whole` counts them among the document's whole identifiers:

- an audit trail's envelope ID only where it is on the trail's own pages (grounded);
- an envelope stamp read by rule;
- compared as codes, and for a general form's reference number only: a tax ID and a bank
  number stay masked whatever they equal;
- with nothing handed on, nothing is stored whole for them, and nothing fails.

Every text here is made up.
"""

from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_workers.worker import context, extract, signers
from assay_workers.worker import run as worker_run
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, FakeModels, audit_trail, loan_application
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_extract_fixes import grounding_rows, one
from tests.unit.test_worker_stage2 import every_stored_value, start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    detail,
    engines,
    fields_object,
    note,
    package,
    parts,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

LOAN = "TEST-ENV"
# What the made-up package's audit trail prints as its envelope ID for this loan number.
ENVELOPE = str(uuid.uuid5(uuid.NAMESPACE_URL, LOAN))
# The same identifier as another page writes it: in capitals. Compared as codes.
AS_PRINTED = ENVELOPE.upper()


def statement_page() -> list[str]:
    return [
        *note(),
        "ACCOUNT STATEMENT",
        f"Envelope reference: {AS_PRINTED}",
        "Statement number: REF-000777",
    ]


def application_page() -> list[str]:
    [page] = package(loan=LOAN)[:1]
    return [*page, f"Deposit account: {ENVELOPE}", f"Tax ID: {ENVELOPE}"]


def trail_page() -> list[str]:
    [page] = package(loan=LOAN)[2:3]
    assert f"Envelope ID: {ENVELOPE}" in page
    return page


def statement(call: Call) -> dict[str, Any]:
    [page] = call.pages

    def ref(label: str, value: str, quote: str) -> dict[str, Any]:
        return one("reference_number", value, quote, page) | {"label": label}

    return {
        "fields": [
            ref("Envelope reference", AS_PRINTED, f"Envelope reference: {AS_PRINTED}"),
            ref("Statement number", "REF-000777", "Statement number: REF-000777"),
        ]
    }


def application(call: Call) -> dict[str, Any]:
    [page] = call.pages
    fields = [f | {"page": page} for f in loan_application(call)["fields"]]
    # A bank number and a tax ID that happen to equal the envelope ID: sensitive, whatever
    # they equal.
    fields.append(one("bank_account_number", ENVELOPE, f"Deposit account: {ENVELOPE}", page))
    fields.append(one("applicant_ssn", ENVELOPE, f"Tax ID: {ENVELOPE}", page))
    return {"fields": fields}


def models(**more: Any) -> FakeModels:
    return FakeModels(
        answers={
            "record_general_form": statement,
            "record_loan_application": application,
            "record_signing": audit_trail,
            **more,
        }
    )


LAST_FOUR = ENVELOPE[-4:]


# --- An audit trail's envelope ID -----------------------------------------------------------------


@requires_db
@pytest.mark.parametrize("order", ["statement first", "trail first", "statement between"])
def test_a_reference_number_that_is_the_trails_envelope_id_is_stored_whole(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    order: str,
) -> None:
    """Whatever the order of the forms: the signers step has read every audit trail before
    the extract step reads a form."""
    pages = {
        "statement first": [statement_page(), application_page(), trail_page()],
        "trail first": [trail_page(), application_page(), statement_page()],
        "statement between": [application_page(), statement_page(), trail_page()],
    }[order]
    doc_id, b, job = start(w, pdf(pages))
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models())
    assert worker_run.run(job, deps) == "continue"
    assert sorted(p[3] for p in parts(w, doc_id)) == [
        "audit_trail",
        "general_form",
        "loan_application",
    ]

    rows = grounding_rows(w, doc_id)
    # The audit trail's envelope ID, stored whole and grounded by the signers step, as before.
    assert rows["envelope_id"][:2] == (ENVELOPE, True) and rows["envelope_id"][3] is False
    # The general form's reference number that equals it, as a code, is whole too.
    assert rows["reference_number: Envelope reference"] == (AS_PRINTED, True, "quote", False)
    # Every other reference number keeps its last four characters.
    assert rows["reference_number: Statement number"] == ("0777", True, "quote", True)
    # Never a bank number or a tax ID: masked, though each equals the envelope ID.
    assert rows["bank_account_number"] == (LAST_FOUR, True, "quote", True)
    assert rows["applicant_ssn"] == (LAST_FOUR, True, "quote", True)

    assert detail(w, doc_id, "extract")["fields_unmasked"] == 1
    general = next(
        p for p in fields_object(w, b, doc_id)["parts"] if p["form_type"] == "general_form"
    )
    kept = {f["label"]: (f["sensitive"], f["unmasked"]) for f in general["fields"]}
    assert kept == {"Envelope reference": (False, True), "Statement number": (True, False)}
    # The masked reference number is whole in the fields object, and in no table.
    assert "REF-000777" not in every_stored_value(w)


@requires_db
def test_an_envelope_id_the_trail_does_not_print_stores_nothing_whole(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """The model gives an envelope ID that is not on the audit trail's pages: it is kept as
    the trail's field, marked not grounded, and is no reason to store anything whole."""
    made_up = "ENV-NOT-PRINTED-0001"

    def trail(call: Call) -> dict[str, Any]:
        return audit_trail(call) | {"envelope_id": made_up}

    def reference(call: Call) -> dict[str, Any]:
        [page] = call.pages
        field = one("reference_number", made_up, f"Reference: {made_up}", page)
        return {"fields": [field | {"label": "Reference"}]}

    pages = [[*note(), "ACCOUNT STATEMENT", f"Reference: {made_up}"], trail_page()]
    doc_id, b, job = start(w, pdf(pages))
    answers = models(record_signing=trail, record_general_form=reference)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=answers)
    assert worker_run.run(job, deps) == "continue"
    rows = grounding_rows(w, doc_id)
    assert rows["envelope_id"][:2] == (made_up, False)
    assert rows["reference_number: Reference"] == ("0001", True, "quote", True)
    assert detail(w, doc_id, "extract")["fields_unmasked"] == 0


# --- An envelope stamp read by rule ---------------------------------------------------------------

STAMPED = "0f0e0d0c-0000-4000-8000-00000000abcd"
STAMP = f"Envelope ID: {STAMPED}"


def stamped_reference(call: Call) -> dict[str, Any]:
    [page] = call.pages
    return {
        "fields": [
            one("reference_number", STAMPED, STAMP, page) | {"label": "Envelope ID"},
            one("reference_number", "REF-000777", "Statement number: REF-000777", page)
            | {"label": "Statement number"},
        ]
    }


@requires_db
def test_a_reference_number_that_is_an_envelope_stamp_is_stored_whole(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    """No audit trail at all: the envelope ID is the stamp an e-signing service puts at the
    top of each page, read by rule, and stored whole in `signature_stamps`."""
    pages = [[STAMP, *note(), "ACCOUNT STATEMENT", "Statement number: REF-000777"]]
    doc_id, b, job = start(w, pdf(pages))
    answers = FakeModels(answers={"record_general_form": stamped_reference})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=answers)
    assert worker_run.run(job, deps) == "continue"
    assert [p[3] for p in parts(w, doc_id)] == ["general_form"]
    assert detail(w, doc_id, "signers")["envelope_stamps"] == 1
    assert w.db.rows(
        "SELECT envelope_id FROM assay.signature_stamps WHERE document_id = %s", doc_id
    ) == [(STAMPED,)]
    rows = grounding_rows(w, doc_id)
    assert rows["reference_number: Envelope ID"] == (STAMPED, True, "quote", False)
    assert rows["reference_number: Statement number"] == ("0777", True, "quote", True)
    assert detail(w, doc_id, "extract")["fields_unmasked"] == 1


@requires_db
def test_with_no_audit_trail_and_no_stamp_it_stays_masked_as_before(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf([statement_page()]))
    answers = FakeModels(answers={"record_general_form": statement})
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=answers)
    assert worker_run.run(job, deps) == "continue"
    rows = grounding_rows(w, doc_id)
    masked = (AS_PRINTED[-4:], True, "quote", True)
    assert rows["reference_number: Envelope reference"] == masked
    assert detail(w, doc_id, "extract")["fields_unmasked"] == 0


# --- The rule itself, and what is handed on -------------------------------------------------------


def found(name: str, value: str, *, sensitive: bool, label: str | None = None) -> extract.Found:
    return extract.Found(
        name=name,
        label=label,
        value=value,
        page=1,
        confidence=0.9,
        quote=value,
        grounded=True,
        text_layer_match=None,
        sensitive=sensitive,
    )


def part(form_type: str, page: int) -> context.Part:
    return context.Part(
        id=uuid.uuid4(),
        start_page=page,
        end_page=page,
        form_type=form_type,
        method="rule",
        confidence=None,
    )


def results() -> list[tuple[context.Part, list[extract.Found]]]:
    return [
        (
            part("general_form", 1),
            [
                found("reference_number", "AB 12-34.56/78", sensitive=True, label="Envelope"),
                found("reference_number", "REF-000777", sensitive=True, label="Statement"),
            ],
        ),
        (
            part("loan_application", 2),
            [
                found("bank_account_number", "ab12345678", sensitive=True),
                found("applicant_ssn", "ab12345678", sensitive=True),
            ],
        ),
        (part("paystub", 3), [found("employee_ssn", "ab12345678", sensitive=True)]),
        (part("id_document", 4), [found("document_number", "ab12345678", sensitive=True)]),
    ]


def test_an_envelope_id_reaches_a_general_forms_reference_number_and_no_other_name() -> None:
    out, changed = extract.stored_whole(results(), ["ab12345678"])
    assert changed == 1
    whole = [(p.form_type, f.field) for p, fields in out for f in fields if f.unmasked]
    assert whole == [("general_form", "reference_number: Envelope")]
    still = [f.field for _p, fields in out for f in fields if f.sensitive]
    assert still == [
        "reference_number: Statement",
        "bank_account_number",
        "applicant_ssn",
        "employee_ssn",
        "document_number",
    ]


def test_it_is_compared_as_a_code_and_never_from_a_part_of_one() -> None:
    for same in ("AB12345678", "ab-1234-5678", "ab 12.34 (56) 78"):
        assert extract.stored_whole(results(), [same])[1] == 1, same
    for other in ("ab1234567", "ab123456789", "12345678", "REF", ""):
        assert extract.stored_whole(results(), [other])[1] == 0, other


def test_with_nothing_handed_on_nothing_is_stored_whole_and_nothing_fails() -> None:
    """A task whose signers step handed nothing on (a repeated task, a document with no
    envelope ID): as before this change."""
    assert extract.stored_whole(results())[1] == 0
    assert extract.stored_whole(results(), ())[1] == 0
    source = dataclasses.fields(context.Source)
    [handed] = [f for f in source if f.name == "envelope_ids"]
    assert handed.default == ()


def test_the_signers_step_hands_on_only_what_it_stored_whole() -> None:
    """Read from the source: the envelope stamps read by rule, and an audit trail's envelope
    ID only where it is on the trail's pages; handed on after the rows are written."""
    import inspect

    code = inspect.getsource(signers.signers)
    assert "s.kind == ENVELOPE and s.envelope_id is not None" in code
    assert "if on_page is not None:\n            envelope_ids.append(trail.envelope_id)" in code
    written = code.index("event(conn, doc, STEP, CONTINUE, detail)")
    assert code.index("source.envelope_ids = tuple(envelope_ids)") > written
    assert "stored_whole(results, source.envelope_ids)" in inspect.getsource(extract.extract)
