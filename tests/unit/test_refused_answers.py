"""A fixed code for each answer a step refuses, and nothing of the answer (owner,
2026-12-05).

A step that asks a model keeps nothing of an answer it refuses: it asks once more, and
after a second refusal the form has no fields and the document needs review. Why an answer
was refused could not be seen anywhere (on a real document one answer of a table page was
refused, and nothing recorded by which check).

Now each refused answer leaves one code from a fixed list (`assay_schemas.evidence.
RefusedCode`): in the step's event, a code to a count (`answers_refused`), and from there
in the document's diagnostic file, for tenant admins. **Never a word of the answer**: a
reply's shape is all that is read of a reply, and of an error only its kind.

No call is made: a stand-in answers in the model's place. Every name and number is made up.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest

from assay_schemas import evidence as shapes
from assay_schemas.evidence import REFUSED_CODES, RefusedAnswer, StepRefusals, refused_answers
from assay_schemas.extraction import FORMS, AuditTrail, PageAssignments
from assay_workers.worker import ask, split
from assay_workers.worker import run as worker_run
from assay_workers.worker.model import Reply
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import loan_application, reads_the_package
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import (  # noqa: F401
    BAD_REPLIES,
    _field,
    detail,
    engines,
    package,
    pdf,
    w,
)
from tests.unit.test_worker_step6 import deps_for

# Planted in an answer that is refused: it may be in nothing that is kept.
PLANTED = "ZZ-REFUSED-05 Jane Testperson"


def reply(*, stop: str = "tool_use", calls: int = 1, other: int = 0) -> Reply:
    return Reply(
        stop_reason=stop,
        calls=tuple({"fields": [], "note": PLANTED} for _ in range(calls)),
        other_calls=other,
        input_tokens=10,
        output_tokens=10,
        request_id=None,
    )


# --- A reply that is not one finished call of the tool ---------------------------------------


@pytest.mark.parametrize(
    ("given", "code"),
    [
        (reply(stop="end_turn", calls=0), "no_tool_call"),
        (reply(stop="refusal", calls=0), "no_tool_call"),
        (reply(stop="max_tokens", calls=0), "cut_at_output_cap"),
        # Cut at the cap in the middle of a call: the cap is still why.
        (reply(stop="max_tokens", calls=1), "cut_at_output_cap"),
        (reply(calls=2), "several_tool_calls"),
        (reply(calls=1, other=1), "another_tool"),
        (reply(calls=0, other=1), "another_tool"),
        (reply(stop="end_turn", calls=1), "not_stopped_for_the_call"),
    ],
)
def test_why_a_reply_is_no_answer_is_read_from_its_shape_alone(given: Reply, code: str) -> None:
    assert given.single_call is None
    assert ask.reply_refusal(given) == code and code in REFUSED_CODES


# --- One finished call the tool's class or the step refuses ----------------------------------

LOAN = FORMS["loan_application"].model
TOO_MANY = [_field(name="loan_purpose", value=f"purpose {n}") for n in range(61)]


@pytest.mark.parametrize(
    ("model", "given", "code"),
    [
        (LOAN, {"fields": [_field()], "also": PLANTED}, "unknown_key"),
        (LOAN, {"fields": [_field(sql=PLANTED)]}, "unknown_key"),
        (LOAN, {}, "missing_key"),
        (LOAN, {"fields": [{"name": "applicant_name", "value": PLANTED}]}, "missing_key"),
        (LOAN, {"fields": [_field(page="one")]}, "wrong_type"),
        (LOAN, {"fields": PLANTED}, "wrong_type"),
        (LOAN, {"fields": [_field(confidence="high")]}, "wrong_type"),
        (LOAN, {"fields": [_field(name=PLANTED)]}, "name_not_in_list"),
        (LOAN, {"fields": [_field(value=PLANTED * 40)]}, "text_too_long"),
        (LOAN, {"fields": [_field(quote="")]}, "text_empty"),
        (LOAN, {"fields": TOO_MANY}, "list_too_long"),
        (LOAN, {"fields": [_field(confidence=1.5)]}, "number_out_of_range"),
        (LOAN, {"fields": [_field(page=0)]}, "number_out_of_range"),
        (PageAssignments, {"pages": [{"page": 1, "form_type": PLANTED}]}, "name_not_in_list"),
        (AuditTrail, {"envelope_id": "x", "signers": [], "events": [{"signer": 99}]}, None),
    ],
)
def test_why_a_class_refused_an_answer_is_the_kind_of_its_first_objection(
    model: Any, given: dict[str, Any], code: str | None
) -> None:
    with pytest.raises(ValueError) as refusal:
        model.model_validate(given)
    found = ask.check_refusal(refusal.value)
    assert found in REFUSED_CODES
    assert code is None or found == code
    # Nothing of what the model wrote is in the code.
    assert PLANTED not in found and "Jane" not in found


def test_a_long_list_of_fields_is_the_refusal_a_table_page_can_meet() -> None:
    """A form's answer holds at most 60 fields: the 61st refuses the whole answer, and now
    says so."""
    with pytest.raises(ValueError) as refusal:
        LOAN.model_validate({"fields": TOO_MANY})
    assert ask.check_refusal(refusal.value) == "list_too_long"
    LOAN.model_validate({"fields": TOO_MANY[:60]})


def test_the_splits_own_refusal_has_its_own_code() -> None:
    answer = {
        "pages": [{"page": 2, "form_type": "general_form", "confidence": 1.0, "evidence": ""}]
    }
    with pytest.raises(ValueError) as refusal:
        split._check({1: "A page"}, answer)
    assert isinstance(refusal.value, ask.Refused)
    assert ask.check_refusal(refusal.value) == "pages_not_those_shown"


def test_any_other_refusal_of_a_step_has_a_code_and_no_words() -> None:
    assert ask.check_refusal(ValueError(f"the answer said {PLANTED}")) == "refused_by_step"
    # A step can name only a code from the list.
    with pytest.raises(RuntimeError):
        ask.Refused(PLANTED)
    assert str(ask.Refused("pages_not_those_shown")) == "pages_not_those_shown"


def test_the_codes_are_exactly_these_and_every_kind_of_refusal_maps_into_them() -> None:
    assert set(get_args(shapes.RefusedCode)) == {
        "no_tool_call",
        "several_tool_calls",
        "another_tool",
        "cut_at_output_cap",
        "not_stopped_for_the_call",
        "unknown_key",
        "missing_key",
        "wrong_type",
        "name_not_in_list",
        "text_too_long",
        "text_empty",
        "list_too_long",
        "number_out_of_range",
        "refused_by_schema",
        "pages_not_those_shown",
        "refused_by_step",
    }
    assert set(ask._SCHEMA_REFUSALS.values()) <= REFUSED_CODES
    assert set(get_args(shapes.RefusedStep)) == {"split", "signers", "extract"}


def test_refusals_are_counted_by_code_and_an_answer_kept_is_not_one() -> None:
    answers: list[ask.Answer[Any]] = [
        ask.Answer(value=None, calls=2, retries=1, refused=["wrong_type", "no_tool_call"]),
        ask.Answer(value=object(), calls=2, retries=1, refused=["wrong_type"]),
        # Kept, and asked once more for being incomplete: not refused.
        ask.Answer(value=object(), calls=2, retries=1),
        ask.Answer(skipped=True),
    ]
    assert ask.refused_counts(answers) == {"no_tool_call": 1, "wrong_type": 2}
    assert ask.refused_counts([]) == {}
    assert list(ask.refused_counts(answers)) == sorted(ask.refused_counts(answers))


# --- The stored count, as it may be sent ------------------------------------------------------


def test_a_stored_count_is_sent_only_as_codes_and_numbers() -> None:
    assert refused_answers({}) == []
    assert refused_answers({"wrong_type": 2, "another_tool": 1}) == [
        {"code": "another_tool", "count": 1},
        {"code": "wrong_type", "count": 2},
    ]
    bad: object
    for bad in (
        None,
        [],
        "wrong_type",
        {"wrong_type": 0},
        {"wrong_type": "2"},
        {"wrong_type": True},
        {"wrong_type": 1.5},
        {PLANTED: 1},
        {"wrong_type": PLANTED},
        {"wrong_type": {"count": 1}},
        {1: 1},
    ):
        assert refused_answers(bad) is None, bad
    with pytest.raises(ValueError):
        RefusedAnswer.model_validate({"code": "wrong_type", "count": 1, "answer": PLANTED})
    with pytest.raises(ValueError):
        StepRefusals.model_validate({"attempt": 1, "step": "embed", "refused": []})
    # No field of either class can hold free text.
    for record in (RefusedAnswer, StepRefusals):
        for name, info in record.model_fields.items():
            assert info.annotation is not str, name


# --- Through the steps, against PostgreSQL ------------------------------------------------------

REFUSED_AS = {
    "prose": "no_tool_call",
    "cut off at the token cap": "cut_at_output_cap",
    "declined": "no_tool_call",
    "two calls of the tool": "several_tool_calls",
    "another tool": "another_tool",
    "an extra key": "unknown_key",
    "an extra key in a field": "unknown_key",
    "a wrong type": "wrong_type",
    "a name the form does not have": "name_not_in_list",
    "not an object": "wrong_type",
}


@requires_db
def test_every_kind_of_unusable_answer_has_a_code() -> None:
    assert set(REFUSED_AS) == set(BAD_REPLIES)


@requires_db
@pytest.mark.parametrize("kind", list(BAD_REPLIES))
def test_an_answer_refused_twice_leaves_its_code_twice_in_the_steps_event(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
    kind: str,
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    models = reads_the_package(record_loan_application=BAD_REPLIES[kind])
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "extract")
    assert result["answers_refused"] == {REFUSED_AS[kind]: 2}
    assert result["review"] == ["validation_failed"] and result["model_retries"] == 1
    # The steps that refused nothing say so, each in its own event.
    assert detail(w, doc_id, "split")["answers_refused"] == {}
    assert detail(w, doc_id, "signers")["answers_refused"] == {}


@requires_db
def test_a_refused_first_answer_and_a_good_second_leaves_one_code_and_no_review(
    w: World,  # noqa: F811
    tmp_path: Path,
    engines: list[Any],  # noqa: F811
) -> None:
    doc_id, b, job = start(w, pdf(package()))
    planted = {"fields": [_field(value=PLANTED)], "also": PLANTED}
    models = reads_the_package(record_loan_application=[lambda call: planted, loan_application])
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    result = detail(w, doc_id, "extract")
    assert result["answers_refused"] == {"unknown_key": 1}
    assert (result["review"], result["model_retries"], result["fields"]) == ([], 1, 14)
    # Nothing of the refused answer is in any event of the document.
    stored = w.db.rows(
        "SELECT COALESCE(detail::text, '') FROM assay.document_events WHERE document_id = %s",
        doc_id,
    )
    assert stored and all(PLANTED not in text and "Jane" not in text for (text,) in stored)
