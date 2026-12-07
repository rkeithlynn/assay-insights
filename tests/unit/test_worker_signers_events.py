"""An audit trail's answer that names a signer and no event is asked once more, and kept
(owner, 2026-12-02), through the worker, against a real PostgreSQL.

What was seen: file 33 in dev ended Needs review because the model's one answer had both
signers and an empty list of events. Measured on the made-up certificates, about one answer
in ten is like that, whatever the number of signers and whether or not the page lists its
events. The instructions make a signer's signed time an event, so such an answer lacks what
they ask for.

- It is asked once more. A second answer with events takes its place.
- **It is never lost.** If the second answer has no event either, is unusable, or cannot be
  sent, the first stands: its signers are stored, and `no_signing_event_read` is raised as
  before. It is never turned into `validation_failed`.
- Still at most two calls a question, each billed and recorded.
- An answer with an event, and an answer with no signer at all, are asked once.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from assay_schemas.extraction import AuditTrail
from assay_workers.worker import run as worker_run
from assay_workers.worker import signers
from assay_workers.worker.budget import Budget, CostCapReached
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import Call, audit_trail, prose, reads_the_package
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World, doc, review_reasons
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, model_rows, package, pdf
from tests.unit.test_worker_step6 import deps_for

pytestmark = requires_db


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


def no_events(call: Call) -> dict[str, Any]:
    """The signer, and an empty list of events: what file 33's answer was."""
    return audit_trail(call) | {"events": []}


def nobody(call: Call) -> dict[str, Any]:
    return {"envelope_id": "", "signers": [], "events": []}


def unusable(call: Call) -> Any:
    return prose()


def processed(
    w: World, tmp_path: Path, engines: list[Any], answers: list[Any], **options: Any
) -> tuple[uuid.UUID, Any]:
    doc_id, b, job = start(w, pdf(package()))
    models = reads_the_package(record_signing=answers)
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models, **options)
    assert worker_run.run(job, deps) == "continue"
    return doc_id, models


def signers_calls(w: World, doc_id: uuid.UUID) -> int:
    """The usage rows of the signers step: one for each call that returned."""
    return [row[0] for row in model_rows(w, doc_id)].count("signers")


def stored(w: World, doc_id: uuid.UUID) -> tuple[list[str], list[tuple[Any, ...]]]:
    names = [
        row[0] for row in w.db.rows("SELECT name FROM assay.signers WHERE document_id = %s", doc_id)
    ]
    events = w.db.rows(
        "SELECT event, host(ip_address), auth_method FROM assay.signing_events "
        "WHERE document_id = %s",
        doc_id,
    )
    return names, events


def test_the_rule_is_a_signer_and_no_event_at_all() -> None:
    def trail(**changes: Any) -> AuditTrail:
        signer = {"name": "Jane Testperson", "email": "", "signed_at": ""}
        event = {
            "signer": 1,
            "event": "Signed",
            "occurred_at": "",
            "ip_address": "",
            "auth_method": "",
        }
        given = {"envelope_id": "", "signers": [signer], "events": [event]} | changes
        return AuditTrail.model_validate(given)

    assert signers._no_event(trail(events=[])) is True
    # An answer with an event, whatever it is about, is whole as far as this rule goes.
    assert signers._no_event(trail()) is False
    # No signer at all is another matter (`no_signer_read`): it is not asked again.
    assert signers._no_event(trail(signers=[], events=[])) is False
    assert signers._no_event(trail(signers=[])) is False


def test_an_answer_with_a_signer_and_no_event_is_asked_once_more_and_the_second_is_kept(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, models = processed(w, tmp_path, engines, [no_events, audit_trail])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 1)
    assert (result["model_calls"], result["model_retries"]) == (2, 1)
    assert result["review"] == []
    # The event came with its address and its authentication: what the first answer lost.
    assert stored(w, doc_id) == (["Jane Testperson"], [("Signed", "198.51.100.7", "email")])
    assert doc(w, doc_id)[0] == "ready" and review_reasons(w, doc_id) == []
    # Both calls were made with the same question, and each has its usage row.
    first, second = models.of("record_signing")
    assert (first.system, first.tool, first.max_tokens) == (
        second.system,
        second.tool,
        second.max_tokens,
    )
    assert first.pages == second.pages
    assert signers_calls(w, doc_id) == 2


def test_two_answers_with_no_event_keep_the_signer_and_raise_the_flag_as_before(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, models = processed(w, tmp_path, engines, [no_events, no_events])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 0)
    assert (result["model_calls"], result["model_retries"]) == (2, 1)
    # Never `validation_failed`: the answer was usable, and its signer is stored.
    assert result["review"] == ["no_signing_event_read"]
    assert stored(w, doc_id) == (["Jane Testperson"], [])
    assert doc(w, doc_id)[0] == "needs_review"
    assert review_reasons(w, doc_id) == ["no_signing_event_read"]
    # At most two calls a question.
    assert len(models.of("record_signing")) == 2 and signers_calls(w, doc_id) == 2


def test_a_second_try_that_is_unusable_does_not_cost_the_first_answer(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, _models = processed(w, tmp_path, engines, [no_events, unusable])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 0)
    assert (result["model_calls"], result["model_retries"]) == (2, 1)
    assert result["review"] == ["no_signing_event_read"]
    assert stored(w, doc_id) == (["Jane Testperson"], [])


def test_an_unusable_first_try_and_then_no_event_keeps_the_second(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, models = processed(w, tmp_path, engines, [unusable, no_events])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 0)
    assert (result["model_calls"], result["model_retries"]) == (2, 1)
    assert result["review"] == ["no_signing_event_read"]
    assert len(models.of("record_signing")) == 2


def test_a_complete_answer_is_never_replaced_by_a_later_one(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """An answer with its event is asked once: the second entry is never used."""
    doc_id, models = processed(w, tmp_path, engines, [audit_trail, no_events])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 1)
    assert (result["model_calls"], result["model_retries"]) == (1, 0)
    assert len(models.of("record_signing")) == 1 and signers_calls(w, doc_id) == 1


def test_an_answer_with_no_signer_at_all_is_not_asked_again(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    doc_id, models = processed(w, tmp_path, engines, [nobody, audit_trail])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (0, 0)
    assert (result["model_calls"], result["model_retries"]) == (1, 0)
    assert result["review"] == ["no_signer_read", "no_signing_event_read"]
    assert len(models.of("record_signing")) == 1


def test_a_second_try_the_cost_cap_has_no_room_for_leaves_the_first_answer(
    w: World, tmp_path: Path, engines: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap has no room for the second call: it is not sent, the signer is kept, and the
    missing event is flagged as before."""
    state = {"refuse": False}

    def first(call: Call) -> dict[str, Any]:
        state["refuse"] = True
        return no_events(call)

    reserve = Budget.reserve

    def no_room_once(self: Budget, worst: Decimal) -> Decimal:
        # The one reservation after the first answer is the second try's.
        if state["refuse"]:
            state["refuse"] = False
            raise CostCapReached
        return reserve(self, worst)

    monkeypatch.setattr(Budget, "reserve", no_room_once)
    doc_id, models = processed(w, tmp_path, engines, [first, audit_trail])
    result = detail(w, doc_id, "signers")
    assert (result["signers"], result["signing_events"]) == (1, 0)
    assert (result["model_calls"], result["model_retries"]) == (1, 0)
    assert result["review"] == ["no_signing_event_read"]
    assert stored(w, doc_id) == (["Jane Testperson"], [])
    assert len(models.of("record_signing")) == 1 and signers_calls(w, doc_id) == 1
