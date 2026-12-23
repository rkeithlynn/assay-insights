"""An envelope type chosen for a batch at upload (owner, 2026-12-22: tenant admins only),
through the API, against a real PostgreSQL 17. Uses the same database and app as
test_api_step6.py (its `w` fixture, with its stand-in storage)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from tests.unit import envelope_rows as rows
from tests.unit.pgtest import requires_db
from tests.unit.step6 import Db
from tests.unit.test_api_step6 import World, fresh_batch, register, w

pytestmark = requires_db
__all__ = ["w"]  # the fixture, re-used


@pytest.fixture(autouse=True)
def clean(step6_db: Db) -> Iterator[None]:
    yield
    with psycopg.connect(step6_db.url) as conn:
        rows.clear(conn)


def a_type(w: World, code: str = "EPACKET", sub: str = "a-admin", **more: Any) -> dict[str, Any]:
    body = {
        "code": code,
        "title": "Made-up packet",
        "forms": [{"built_in_form": "paystub"}],
        **more,
    }
    response = w.req("POST", "/api/envelope-types", sub, json=body)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


def choose(w: World, batch: dict[str, Any], type_id: str | None, sub: str = "a-admin") -> Any:
    path = f"/api/batches/{batch['id']}/envelope-type"
    return w.req("PUT", path, sub, json={"envelope_type_id": type_id})


def envelopes_of(w: World, batch: dict[str, Any]) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT f.file_name, a.envelope_type_id::text, a.origin FROM assay.batch_files f "
        "LEFT JOIN assay.document_envelopes a ON a.document_id = f.document_id "
        "WHERE f.batch_id = %s AND f.kind = 'pdf' ORDER BY f.file_name",
        batch["id"],
    )


def audit(w: World, target: Any, action: str) -> list[dict[str, Any]]:
    return [
        r[0]
        for r in w.db.rows(
            "SELECT detail FROM assay.audit_log WHERE target_id = %s AND action = %s "
            "AND target_label IS NULL ORDER BY at",
            str(target),
            action,
        )
    ]


def test_a_batchs_documents_take_the_type_chosen_for_it(w: World) -> None:
    made = a_type(w)
    batch = fresh_batch(w)
    # A batch with none is what it was before envelope types: no such key.
    assert "envelope_type_id" not in batch
    [early] = register(w, batch["id"], [("early.pdf", b"%PDF early")]).json()["files"]
    assert envelopes_of(w, batch) == [("early.pdf", None, None)]

    chosen = choose(w, batch, made["id"])
    assert chosen.json() == {"batch_id": batch["id"], "envelope_type_id": made["id"]}
    # The document already in the batch takes it, and so does one registered afterwards.
    [late] = register(w, batch["id"], [("late.pdf", b"%PDF late"), ("late.json", b"{}")]).json()[
        "files"
    ][:1]
    assert envelopes_of(w, batch) == [
        ("early.pdf", made["id"], "upload"),
        ("late.pdf", made["id"], "upload"),
    ]
    shown = w.req("GET", f"/api/batches/{batch['id']}", "a-admin").json()
    assert shown["envelope_type_id"] == made["id"]
    # Each is an example of the type, and each has its own audit row; the batch has one.
    assert w.db.rows(
        "SELECT origin, attempt, count(*) FROM assay.envelope_type_examples GROUP BY 1, 2"
    ) == [("upload", 1, 2)]
    after = {"envelope_type_id": made["id"], "version": 1}
    for registered in (early, late):
        assert audit(w, registered["id"], "envelope_assigned") == [
            {
                "before": {"envelope_type_id": None, "version": None},
                "after": after,
                "origin": "upload",
            }
        ]
    assert audit(w, batch["id"], "batch_envelope_chosen") == [
        {
            "before": {"envelope_type_id": None},
            "after": {"envelope_type_id": made["id"]},
            "documents": 1,
        }
    ]
    # The same choice again writes nothing.
    assert choose(w, batch, made["id"]).status_code == 200
    assert len(audit(w, batch["id"], "batch_envelope_chosen")) == 1


def test_clearing_the_batchs_type_leaves_a_type_an_admin_gave_by_hand(w: World) -> None:
    made, other = a_type(w), a_type(w, "EOTHER")
    batch = fresh_batch(w)
    assert choose(w, batch, made["id"]).status_code == 200
    files = register(w, batch["id"], [("a.pdf", b"%PDF a"), ("b.pdf", b"%PDF b")]).json()["files"]
    by_hand = w.req(
        "PUT",
        f"/api/documents/{files[1]['id']}/envelope",
        "a-admin",
        json={"envelope_type_id": other["id"]},
    )
    assert by_hand.status_code == 200, by_hand.text
    assert choose(w, batch, None).status_code == 200
    assert envelopes_of(w, batch) == [
        ("a.pdf", None, "cleared"),
        ("b.pdf", other["id"], "assigned"),
    ]
    assert "envelope_type_id" not in w.req("GET", f"/api/batches/{batch['id']}", "a-admin").json()
    assert audit(w, batch["id"], "batch_envelope_chosen")[-1] == {
        "before": {"envelope_type_id": made["id"]},
        "after": {"envelope_type_id": None},
        "documents": 1,
    }
    # A document registered now has none.
    register(w, batch["id"], [("c.pdf", b"%PDF c")])
    assert envelopes_of(w, batch)[-1] == ("c.pdf", None, None)


def test_only_the_admin_who_opened_the_batch_chooses_and_only_an_active_type_of_the_tenant(
    w: World,
) -> None:
    made = a_type(w)
    theirs = a_type(w, sub="b-admin")
    retired = a_type(w, "EGONE", status="retired")
    batch = fresh_batch(w)
    # Tenant admins only (owner, 2026-12-22): a tenant user, a master role and another
    # tenant's admin choose nothing; nor does another admin of the same tenant.
    assert choose(w, batch, made["id"], "a-user").status_code == 403
    assert choose(w, batch, made["id"], "m-admin").status_code == 403
    assert choose(w, batch, made["id"], "b-admin").json() == {"detail": "batch_not_found"}
    assert choose(w, batch, made["id"], "a-admin2").json() == {"detail": "not_batch_owner"}
    assert (choose(w, batch, theirs["id"]).status_code, choose(w, batch, theirs["id"]).json()) == (
        404,
        {"detail": "envelope_type_not_found"},
    )
    assert choose(w, batch, retired["id"]).json() == {"detail": "envelope_type_retired"}
    assert w.db.rows("SELECT envelope_type_id FROM assay.batches WHERE id = %s", batch["id"]) == [
        (None,)
    ]
    assert audit(w, batch["id"], "batch_envelope_chosen") == []
    # A batch that is no longer open takes none.
    assert w.req("DELETE", f"/api/batches/{batch['id']}", "a-admin").status_code == 204
    assert choose(w, batch, made["id"]).json() == {"detail": "batch_not_open"}


def test_a_type_retired_after_it_was_chosen_gives_new_documents_none(w: World) -> None:
    made = a_type(w)
    batch = fresh_batch(w)
    assert choose(w, batch, made["id"]).status_code == 200
    retire = w.req(
        "PUT",
        f"/api/envelope-types/{made['id']}",
        "a-admin",
        json={
            "title": "Made-up packet",
            "forms": [{"built_in_form": "paystub"}],
            "status": "retired",
        },
    )
    assert retire.status_code == 200, retire.text
    register(w, batch["id"], [("after.pdf", b"%PDF after")])
    assert envelopes_of(w, batch) == [("after.pdf", None, None)]
