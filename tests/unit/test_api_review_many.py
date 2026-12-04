"""Mark reviewed for many documents (owner, 2026-12-03), through the API against a real
PostgreSQL.

    POST /documents/reviewed   {"documents": [{"id": ..., "attempt": ...}, ...]}

Tenant admins only, one transaction. Each document goes with the attempt its row showed when
the list was loaded. Of the documents named:

- one that needs review at that attempt is marked (`marked`), with its own audit row and its
  own event, as the single route writes them;
- one that does not need review is skipped (`not_needs_review`);
- one whose attempt has moved on since the list was loaded is skipped (`attempt_changed`);
- one whose PDF was changed after it was digitally signed is refused (`signature_modified`),
  by the server: it is marked in its own panel, one at a time;
- one that is no document of this tenant is `not_found`.

The answer counts each. The most documents a request may name is a setting of the stack
(`reviewManyMax`), handed to the API: no such number is in the code.

The history's rows carry what the screen needs for it: each row's attempt, and why it needs
review (codes), with a filter by reason. Every name and value here is made up.
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from assay_api.app import create_app
from assay_api.auth import TokenVerifier
from assay_api.database import Databases
from assay_api.routes import document_actions
from assay_db import audit, batches
from assay_tss import keys
from tests.unit.fakes import FakeCognito, FakeProvisioning
from tests.unit.pgtest import requires_db
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_api_step6 import PLATFORM, TENANT, World

pytestmark = requires_db

# What the test's app was given as `reviewManyMax`. Not the stack's value: any number shows
# that the setting, and nothing in the code, is the limit.
MOST = 6
URL = "/api/documents/reviewed"
MISSING = "00000000-0000-4000-8000-0000000000bb"


def app_with(db: Db, most: int | None) -> TestClient:
    return TestClient(
        create_app(
            verifier=TokenVerifier([TENANT.settings, PLATFORM.settings]),
            databases=Databases(
                tenant_engine=db.app_tenant,
                platform_engine=db.platform_reader,
                writer_engine=db.platform_writer,
            ),
            cognito=FakeCognito(),
            provisioning=FakeProvisioning(),
            storage=FakeStorage(),
            ingest=FakeQueue(),
            review_many_max=most,
        )
    )


@pytest.fixture(scope="module")
def w(step6_db: Db) -> Iterator[World]:
    with app_with(step6_db, MOST) as client:
        yield World(db=step6_db, client=client, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture(scope="module")
def batch_ids(w: World) -> dict[str, uuid.UUID]:
    made = {}
    for tenant, sub in (("a", "a-admin"), ("b", "b-admin")):
        made[tenant] = uuid.uuid4()
        w.db.execute(
            "INSERT INTO assay.batches (id, tenant_id, opened_by, status) "
            "VALUES (%s, %s, %s, 'closed')",
            made[tenant],
            w.db.tenants[tenant],
            w.db.users[sub],
        )
    return made


def make(
    w: World,
    batch_ids: dict[str, uuid.UUID],
    *,
    tenant: str = "a",
    status: str = "needs_review",
    attempt: int = 1,
    review: Any = ("ungrounded_value",),
    name: str = "made-up.pdf",
) -> str:
    """A document as the pipeline leaves one: its status, its attempt, and its attempt's
    final step with the reasons for review that made the status."""
    document = uuid.uuid4()
    sub = "a-admin" if tenant == "a" else "b-admin"
    w.db.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status, "
        "attempt, content_attempt) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        document,
        w.db.tenants[tenant],
        batch_ids[tenant],
        w.db.users[sub],
        name,
        status,
        attempt,
        attempt,
    )
    if review is not None:
        event(w, tenant, document, attempt, list(review) if isinstance(review, tuple) else review)
    return str(document)


def event(w: World, tenant: str, document: uuid.UUID | str, attempt: int, review: Any) -> None:
    w.db.execute(
        "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, "
        "attempt) VALUES (%s, %s, 'embed', 'continue', %s::jsonb, %s)",
        w.db.tenants[tenant],
        document,
        json.dumps({"chunks": 3, "review": review}),
        attempt,
    )


def status_of(w: World, document: str) -> str:
    row = w.db.row("SELECT status FROM assay.documents WHERE id = %s", document)
    assert row is not None
    return str(row[0])


def audits(w: World, document: str) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT action, actor_email, actor_role, detail, host(ip_address), user_agent "
        "FROM assay.audit_log WHERE category = 'document' AND target_id = %s ORDER BY at",
        document,
    )


def reviews(w: World, document: str) -> list[tuple[Any, ...]]:
    return w.db.rows(
        "SELECT status, attempt, detail FROM assay.document_events "
        "WHERE document_id = %s AND step = 'review' ORDER BY at",
        document,
    )


def ask(w: World, documents: list[tuple[str, int]], sub: str = "a-admin") -> Any:
    body = {"documents": [{"id": document, "attempt": attempt} for document, attempt in documents]}
    return w.req("POST", URL, sub, json=body)


# --- What happens to each document ----------------------------------------------------------------


def test_those_that_need_review_are_marked_and_the_rest_are_skipped_each_by_its_cause(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    needs = make(w, batch_ids, review=("ungrounded_value", "pages_unread"))
    ready = make(w, batch_ids, status="ready", review=())
    moved = make(w, batch_ids, attempt=2)  # the list showed attempt 1; it was processed again
    signed = make(w, batch_ids, review=("signature_modified", "ungrounded_value"))
    other = make(w, batch_ids, tenant="b")  # another tenant's: it does not exist here

    response = ask(w, [(needs, 1), (ready, 1), (moved, 1), (signed, 1), (other, 1), (MISSING, 1)])
    assert response.status_code == 200, response.text
    assert response.json() == {
        "documents": [
            {"id": needs, "result": "marked"},
            {"id": ready, "result": "not_needs_review"},
            {"id": moved, "result": "attempt_changed"},
            {"id": signed, "result": "signature_modified"},
            {"id": other, "result": "not_found"},
            {"id": MISSING, "result": "not_found"},
        ],
        "counts": {
            "marked": 1,
            "not_needs_review": 1,
            "attempt_changed": 1,
            "signature_modified": 1,
            "not_found": 2,
        },
    }
    # Only the one that was marked changed.
    assert [status_of(w, d) for d in (needs, ready, moved, signed, other)] == [
        "ready",
        "ready",
        "needs_review",
        "needs_review",
        "needs_review",
    ]
    # Its own audit row, as the single route writes one: the admin, the attempt, the reasons'
    # codes, and that it was one of six.
    [(action, email, role, detail, ip, agent)] = audits(w, needs)
    assert (action, email, role) == ("marked_reviewed", "a-admin@example.test", "tenant-admin")
    assert (ip, agent) == ("198.51.100.7", "pytest-browser")
    assert detail == {
        "before": {"status": "needs_review"},
        "after": {"status": "ready"},
        "attempt": 1,
        "reasons": ["ungrounded_value", "pages_unread"],
        "several": 6,
    }
    # Its own event, stamped with the attempt that was marked, naming who marked it.
    assert reviews(w, needs) == [
        (
            "reviewed",
            1,
            {
                "user_id": str(w.db.users["a-admin"]),
                "viewer": "a-admin@example.test",
                "several": 6,
            },
        )
    ]
    # Nothing was written for a document that was not marked.
    for document in (ready, moved, signed, other):
        assert audits(w, document) == [] and reviews(w, document) == []
    # No file name anywhere in what was written.
    assert "made-up" not in json.dumps(detail)


def test_several_are_marked_at_once_each_with_its_own_row_and_event(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    documents = [make(w, batch_ids, review=("no_text",)) for _ in range(3)]
    response = ask(w, [(d, 1) for d in documents])
    assert response.json()["counts"] == {
        "marked": 3,
        "not_needs_review": 0,
        "attempt_changed": 0,
        "signature_modified": 0,
        "not_found": 0,
    }
    for document in documents:
        assert status_of(w, document) == "ready"
        [(action, _email, _role, detail, *_)] = audits(w, document)
        assert action == "marked_reviewed"
        assert (detail["attempt"], detail["reasons"], detail["several"]) == (1, ["no_text"], 3)
        assert len(reviews(w, document)) == 1
    # A second request for the same documents marks nothing: none needs review any more.
    again = ask(w, [(d, 1) for d in documents])
    assert again.json()["counts"]["not_needs_review"] == 3 and again.json()["counts"]["marked"] == 0
    assert all(len(audits(w, d)) == 1 for d in documents)


@pytest.mark.parametrize(("stored", "sent"), [(2, 1), (3, 2), (1, 2)])
def test_a_document_whose_attempt_is_not_the_one_the_list_showed_is_skipped(
    w: World, batch_ids: dict[str, uuid.UUID], stored: int, sent: int
) -> None:
    """Owner, 2026-12-03: the request carries each document's attempt. What the person saw
    is no longer what would be marked, so nothing is."""
    document = make(w, batch_ids, attempt=stored)
    response = ask(w, [(document, sent)])
    assert response.json()["documents"] == [{"id": document, "result": "attempt_changed"}]
    assert status_of(w, document) == "needs_review"
    assert audits(w, document) == [] and reviews(w, document) == []
    # With the attempt its row shows now, it is marked.
    assert ask(w, [(document, stored)]).json()["counts"]["marked"] == 1
    assert status_of(w, document) == "ready"
    assert reviews(w, document)[0][1] == stored


def test_only_the_attempts_own_reasons_count_and_only_what_looks_like_a_code(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    # An earlier attempt's PDF check said "modified"; the attempt the document is at does not.
    document = make(w, batch_ids, attempt=2, review=("ungrounded_value",))
    event(w, "a", document, 1, ["signature_modified"])
    assert ask(w, [(document, 2)]).json()["documents"][0]["result"] == "marked"
    [(_a, _e, _r, detail, *_)] = audits(w, document)
    assert detail["reasons"] == ["ungrounded_value"]
    # Whatever wrote the list, only codes are read from it.
    odd = make(w, batch_ids, review=["no_text", "Not A Code", 7, {"x": 1}, "x" * 41])
    assert ask(w, [(odd, 1)]).json()["documents"][0]["result"] == "marked"
    assert audits(w, odd)[0][3]["reasons"] == ["no_text"]
    # A document with no final-step event (processed before that step existed) has none.
    bare = make(w, batch_ids, review=None)
    assert ask(w, [(bare, 1)]).json()["documents"][0]["result"] == "marked"
    assert audits(w, bare)[0][3]["reasons"] == []


def test_the_refusal_for_a_changed_pdf_is_the_servers_and_the_single_route_still_marks_it(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    signed = make(w, batch_ids, review=("signature_modified",))
    # Alone in its request, or among others: never here.
    assert ask(w, [(signed, 1)]).json()["counts"] == {
        "marked": 0,
        "not_needs_review": 0,
        "attempt_changed": 0,
        "signature_modified": 1,
        "not_found": 0,
    }
    assert status_of(w, signed) == "needs_review"
    # In its own panel, one at a time, it is marked, and the row says why it needed review.
    assert w.req("POST", f"/api/documents/{signed}/reviewed", "a-admin").status_code == 204
    assert status_of(w, signed) == "ready"
    [(action, _email, _role, detail, *_)] = audits(w, signed)
    assert action == "marked_reviewed"
    assert detail == {
        "before": {"status": "needs_review"},
        "after": {"status": "ready"},
        "attempt": 1,
        "reasons": ["signature_modified"],
    }
    assert reviews(w, signed)[0][2] == {
        "user_id": str(w.db.users["a-admin"]),
        "viewer": "a-admin@example.test",
    }


def test_the_reserved_document_is_not_found_and_never_reaches_a_row(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    document = make(w, batch_ids)
    response = ask(w, [(str(keys.RESERVED_DOCUMENT_ID), 1), (document, 1)])
    assert [d["result"] for d in response.json()["documents"]] == ["not_found", "marked"]
    alone = ask(w, [(str(keys.RESERVED_DOCUMENT_ID), 1)])
    assert alone.status_code == 200 and alone.json()["counts"]["not_found"] == 1


# --- The limit is a setting -----------------------------------------------------------------------


def test_the_most_documents_a_request_may_name_is_the_setting(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    documents = [make(w, batch_ids) for _ in range(MOST + 1)]
    over = ask(w, [(d, 1) for d in documents])
    assert (over.status_code, over.json()["detail"]) == (422, "too_many_documents")
    assert all(status_of(w, d) == "needs_review" for d in documents)
    # Exactly the setting is taken.
    assert ask(w, [(d, 1) for d in documents[:MOST]]).json()["counts"]["marked"] == MOST
    # Another app, another setting: two documents are too many for a limit of one.
    with app_with(w.db, 1) as client:
        strict = World(db=w.db, client=client, storage=FakeStorage(), queue=FakeQueue())
        more = [make(w, batch_ids), make(w, batch_ids)]
        refused = ask(strict, [(d, 1) for d in more])
        assert (refused.status_code, refused.json()["detail"]) == (422, "too_many_documents")
        assert ask(strict, [(more[0], 1)]).json()["counts"]["marked"] == 1


def test_an_api_that_was_given_no_limit_does_not_answer(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    document = make(w, batch_ids)
    with app_with(w.db, None) as client:
        bare = World(db=w.db, client=client, storage=FakeStorage(), queue=FakeQueue())
        with pytest.raises(RuntimeError, match="not configured"):
            ask(bare, [(document, 1)])
    assert status_of(w, document) == "needs_review"


def test_no_limit_is_written_in_the_code() -> None:
    """Owner, 2026-12-03: the limit is a setting, not a number in code."""
    for module in (document_actions, batches):
        source = Path(str(module.__file__)).read_text(encoding="utf-8")
        name = "mark_many_reviewed" if module is document_actions else "mark_reviewed_many"
        start = source.index(f"def {name}")
        assert re.search(r"\b(?:50|100|200|500)\b", source[start:]) is None
    assert "review_many_max" in Path(str(document_actions.__file__)).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"documents": []}, None),
        ({}, None),
        ({"documents": [{"id": MISSING}]}, None),  # no attempt
        ({"documents": [{"id": MISSING, "attempt": 0}]}, None),
        ({"documents": [{"id": "not-an-id", "attempt": 1}]}, None),
        (
            {"documents": [{"id": MISSING, "attempt": 1}, {"id": MISSING, "attempt": 2}]},
            "document_named_twice",
        ),
    ],
)
def test_a_request_that_is_not_a_list_of_documents_with_attempts_is_refused(
    w: World, body: dict[str, Any], detail: str | None
) -> None:
    response = w.req("POST", URL, "a-admin", json=body)
    assert response.status_code == 422, response.text
    if detail is not None:
        assert response.json()["detail"] == detail


# --- One transaction ------------------------------------------------------------------------------


def test_everything_or_nothing_a_failure_part_way_marks_no_document(
    w: World, batch_ids: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    documents = [make(w, batch_ids) for _ in range(3)]
    real, calls = audit.write, []

    def fails_on_the_second(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("target_id"))
        if len(calls) == 2:
            raise RuntimeError("the audit row could not be written")
        return real(*args, **kwargs)

    monkeypatch.setattr(audit, "write", fails_on_the_second)
    with pytest.raises(RuntimeError, match="audit row"):
        ask(w, [(d, 1) for d in documents])
    monkeypatch.undo()
    # The first document's mark, event and audit row went with the rest.
    for document in documents:
        assert status_of(w, document) == "needs_review"
        assert audits(w, document) == [] and reviews(w, document) == []


# --- Who may --------------------------------------------------------------------------------------


@pytest.mark.parametrize("sub", ["a-user", "m-admin", "m-user", "s-admin"])
def test_only_a_tenant_admin_of_an_active_tenant_may_ask(
    w: World, batch_ids: dict[str, uuid.UUID], sub: str
) -> None:
    document = make(w, batch_ids)
    response = ask(w, [(document, 1)], sub)
    assert response.status_code == 403, response.text
    assert status_of(w, document) == "needs_review"
    assert audits(w, document) == [] and reviews(w, document) == []


def test_another_tenants_admin_finds_none_of_them_and_changes_nothing(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    documents = [make(w, batch_ids) for _ in range(2)]
    response = ask(w, [(d, 1) for d in documents], "b-admin")
    assert response.status_code == 200
    assert response.json()["counts"] == {
        "marked": 0,
        "not_needs_review": 0,
        "attempt_changed": 0,
        "signature_modified": 0,
        "not_found": 2,
    }
    assert all(status_of(w, d) == "needs_review" for d in documents)
    assert all(audits(w, d) == [] and reviews(w, d) == [] for d in documents)


def test_no_token_no_answer(w: World) -> None:
    response = w.client.post(URL, json={"documents": [{"id": MISSING, "attempt": 1}]})
    assert response.status_code == 401


# --- The history's rows, and the filter by reason -------------------------------------------------


def rows_for(w: World, query: str, sub: str = "a-user") -> dict[str, dict[str, Any]]:
    response = w.req("GET", f"/api/documents?page_size=50&{query}", sub)
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()["documents"]}


def test_each_row_carries_its_attempt_and_why_it_needs_review(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    needs = make(w, batch_ids, attempt=3, review=("ungrounded_value", "no_signer_read"))
    event(w, "a", needs, 2, ["pages_unread"])  # an earlier attempt's reasons are not this one's
    marked = make(w, batch_ids, status="ready", review=("ungrounded_value",))  # marked since
    odd = make(w, batch_ids, review=["no_text", "Not A Code", 7])
    bare = make(w, batch_ids, review=None)
    for sub in ("a-user", "a-admin"):
        rows = rows_for(w, f"batch_id={batch_ids['a']}&status=needs_review&status=ready", sub)
        assert (rows[needs]["attempt"], rows[needs]["review"]) == (
            3,
            ["ungrounded_value", "no_signer_read"],
        )
        # A document that does not need review has no reason here, whatever its attempt
        # recorded.
        assert (rows[marked]["status"], rows[marked]["review"]) == ("ready", [])
        assert rows[odd]["review"] == ["no_text"]
        assert (rows[bare]["attempt"], rows[bare]["review"]) == (1, [])
    # Codes only: nothing else of an event is in a row.
    assert set(rows[needs]) >= {"attempt", "review"}
    assert "detail" not in rows[needs] and "chunks" not in json.dumps(rows[needs])


def test_the_documents_detail_is_as_it_was(w: World, batch_ids: dict[str, uuid.UUID]) -> None:
    """The row gained its reasons; the detail (and so the diagnostic file) gained nothing."""
    document = make(w, batch_ids)
    detail = w.req("GET", f"/api/documents/{document}", "a-admin").json()
    assert "review" not in detail
    assert detail["attempt"] == 1


def test_the_reason_filter_shows_what_needs_review_for_that_reason(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    unread = make(w, batch_ids, review=("pages_unread", "ungrounded_value"))
    other = make(w, batch_ids, review=("ungrounded_value",))
    done = make(w, batch_ids, status="ready", review=("pages_unread",))  # marked since
    earlier = make(w, batch_ids, attempt=2, review=("ungrounded_value",))
    event(w, "a", earlier, 1, ["pages_unread"])
    theirs = make(w, batch_ids, tenant="b", review=("pages_unread",))

    found = rows_for(w, "reason=pages_unread")
    assert unread in found
    assert not {other, done, earlier, theirs} & set(found)
    assert all(row["status"] == "needs_review" for row in found.values())
    assert all("pages_unread" in row["review"] for row in found.values())
    # With the other filters, as any filter joins them.
    assert set(rows_for(w, f"reason=pages_unread&batch_id={batch_ids['a']}")) == set(found)
    assert rows_for(w, "reason=pages_unread&status=ready") == {}
    # The total is the filtered total.
    page = w.req("GET", "/api/documents?reason=pages_unread", "a-user").json()
    assert page["total"] == len(found)
    # A reason nobody has.
    assert rows_for(w, "reason=envelope_ids_disagree") == {}
    # Tenant B sees its own, and nothing of A's.
    assert set(rows_for(w, "reason=pages_unread", "b-user")) == {theirs}


@pytest.mark.parametrize("reason", ["Pages Unread", "x" * 41, "a-b", "", "1; DROP TABLE x"])
def test_a_reason_that_is_not_a_code_is_refused(w: World, reason: str) -> None:
    response = w.req("GET", "/api/documents", "a-user", params={"reason": reason})
    assert response.status_code == 422, response.text


def test_the_export_takes_the_filter_and_its_audit_row_names_it(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    unread = make(w, batch_ids, review=("pages_unread",), name="unread-one.pdf")
    make(w, batch_ids, review=("ungrounded_value",), name="other-one.pdf")
    response = w.req("GET", "/api/documents?format=csv&reason=pages_unread", "a-user")
    assert response.status_code == 200, response.text
    table = list(csv.DictReader(io.StringIO(response.text)))
    names = {row["file_name"] for row in table}
    assert "unread-one.pdf" in names and "other-one.pdf" not in names
    assert {row["status"] for row in table} == {"needs_review"}
    [(detail,)] = w.db.rows(
        "SELECT detail FROM assay.audit_log WHERE action = 'exported' "
        "AND target_type = 'ingestion_history' ORDER BY at DESC LIMIT 1"
    )
    assert detail["filters"]["reason"] == "pages_unread"
    assert detail["rows"] == len(table)
    assert unread not in json.dumps(detail) and "unread-one" not in json.dumps(detail)
    # With no reason asked for, the row says so.
    assert w.req("GET", "/api/documents?format=csv", "a-user").status_code == 200
    [(plain,)] = w.db.rows(
        "SELECT detail FROM assay.audit_log WHERE action = 'exported' "
        "AND target_type = 'ingestion_history' ORDER BY at DESC LIMIT 1"
    )
    assert plain["filters"]["reason"] is None


def test_the_master_view_has_no_reason_and_no_filter_by_one(
    w: World, batch_ids: dict[str, uuid.UUID]
) -> None:
    make(w, batch_ids, review=("pages_unread",))
    page = w.req("GET", "/api/admin/ingestion?reason=pages_unread", "m-user").json()
    assert page["documents"], "the unknown parameter filters nothing"
    assert all("review" not in row and "attempt" not in row for row in page["documents"])
