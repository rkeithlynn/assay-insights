"""Migration 0015 (build step 6, second half, stage 3b): a text step's version in a column
of its own, the worker's lookup of an earlier attempt's text version, what the lookup role
gains for it (two columns, and not `detail`), the fields version required by the pointer's
guard, and the master step view's counts for steps 6 to 8.

Against a real PostgreSQL 17, signed in as each role.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    AUDIT_WRITER,
    PIPELINE_LOOKUP,
    PLATFORM_READER,
    PLATFORM_WRITER,
    TSS,
)
from assay_workers.worker import db as worker_db
from tests.unit.pgtest import (
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    requires_db,
)
from tests.unit.step6 import Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start, typed_pdf
from tests.unit.test_worker_step6 import claimed, step

pytestmark = requires_db

FUNCTION = "pipeline.worker_text_version()"
# Every column of `document_events` the lookup role may read: `tenant_id`, `document_id` and
# `step` since 0008, `attempt` since 0011, and the two this migration adds. Not `detail`: the
# owner refused that grant (2026-11-29), and `text_version_id` is the column built instead.
LOOKUP_EVENT_COLUMNS = {
    "tenant_id",
    "document_id",
    "step",
    "attempt",
    "status",
    "text_version_id",
}
# Every other column of the table: each is refused to the lookup role.
NOT_FOR_THE_LOOKUP = {"id", "at", "detail"}
GAINED = {
    ("document_events", "status", "SELECT"),
    ("document_events", "text_version_id", "SELECT"),
}
STEP_COUNT_COLUMNS = (
    "parts",
    "signers",
    "signing_events",
    "fields",
    "fields_flagged",
    "model_calls",
    "model_retries",
    "review_reasons",
)


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


def text_passed(
    w: World,
    tenant: uuid.UUID,
    document: uuid.UUID,
    attempt: int,
    version: str,
    status: str = "continue",
) -> None:
    # As the worker's text step writes it: the version in the event's own column for a
    # result that passed (the table's check allows it on no other event), and in `detail`.
    passed = status == "continue" and version != ""
    w.db.execute(
        "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, "
        "attempt, text_version_id) VALUES (%s, %s, 'text', %s, %s, %s, %s)",
        tenant,
        document,
        status,
        json.dumps({"pages": 3, "version_id": version}),
        attempt,
        version if passed else None,
    )


def next_attempt(w: World, b: Any, document: uuid.UUID, attempt: int) -> Any:
    w.db.execute(
        "UPDATE assay.documents SET attempt = %s, sha256 = NULL WHERE id = %s", attempt, document
    )
    assert step(w, "fingerprint", b.tenant_id, document, attempt=attempt) == {"outcome": "continue"}
    return claimed(w, b.tenant_id, document)


def answer(w: World, job: Any | None) -> list[tuple[Any, ...]]:
    """What the function answers a worker session: bound to `job`, or not bound at all."""
    with w.db.worker_connection() as conn:
        if job is not None:
            worker_db.bind(conn, job)
        rows = conn.execute(f"SELECT * FROM {FUNCTION}").fetchall()
        conn.rollback()
        return rows


# --- What the function answers -------------------------------------------------------------------


def test_it_answers_with_the_latest_earlier_attempts_text_version_and_nothing_else(
    w: World,
) -> None:
    document, b, first = start(w, typed_pdf())
    tenant = b.tenant_id

    # Not bound: nothing.
    assert answer(w, None) == []
    # The first attempt has no earlier one, also once its own text step has passed: the
    # function never answers with the attempt in progress.
    assert answer(w, first) == []
    text_passed(w, tenant, document, 1, "version-of-attempt-1")
    assert answer(w, first) == []

    second = next_attempt(w, b, document, 2)
    assert answer(w, second) == [("version-of-attempt-1",)]
    # One column, a text: the version and nothing else (no attempt number, no detail).
    with w.db.worker_connection() as conn:
        worker_db.bind(conn, second)
        cursor = conn.execute(f"SELECT * FROM {FUNCTION}")
        assert [column.name for column in cursor.description or []] == ["version_id"]
        conn.rollback()
    # The superseded attempt's session cannot even bind any more.
    assert answer_after_end(w, first) == "refused"

    # A text step of the second attempt that did not pass, is running, or passed with no
    # version in its column (only in its `detail`, as an event written before this migration
    # has it), is not an answer for the third.
    text_passed(w, tenant, document, 2, "version-of-a-failed-step", status="failed")
    text_passed(w, tenant, document, 2, "version-of-a-running-step", status="running")
    text_passed(w, tenant, document, 2, "version-of-an-error", status="error")
    text_passed(w, tenant, document, 2, "", status="continue")
    third = next_attempt(w, b, document, 3)
    assert answer(w, third) == [("version-of-attempt-1",)]
    # Once the second attempt's text step has passed, the third gets the later of the two.
    text_passed(w, tenant, document, 2, "version-of-attempt-2")
    assert answer(w, third) == [("version-of-attempt-2",)]
    # A later attempt's event is never an answer for an earlier one. (None exists for a live
    # grant, since a grant is live only for the document's current attempt.)
    text_passed(w, tenant, document, 4, "version-of-a-later-attempt")
    assert answer(w, third) == [("version-of-attempt-2",)]

    # Another step's event with a version (the fields object's, at `extract`) is not text.
    w.db.execute(
        "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, attempt) "
        "VALUES (%s, %s, 'extract', 'continue', %s, 2)",
        tenant,
        document,
        json.dumps({"version_id": "a-fields-version"}),
    )
    assert answer(w, third) == [("version-of-attempt-2",)]

    # When the grant has ended, nothing.
    assert step(w, "release", tenant, document) == {"worker_started": False}
    assert answer_after_end(w, third) == "refused"


def answer_after_end(w: World, job: Any) -> str:
    """A session cannot even bind to an ended grant."""
    with w.db.worker_connection() as conn:
        try:
            worker_db.bind(conn, job)
        except worker_db.GrantRefused:
            return "refused"
        return str(conn.execute(f"SELECT * FROM {FUNCTION}").fetchall())


def test_it_never_answers_with_another_documents_text(w: World) -> None:
    """Two documents of one tenant and one of another, each with an earlier attempt whose
    text step passed. Each session gets its own document's version only."""
    own, b, _ = start(w, typed_pdf())
    sibling, sibling_b, _ = start(w, typed_pdf())
    other, other_b, _ = start(w, typed_pdf(), tenant="b")
    text_passed(w, b.tenant_id, own, 1, "own-version")
    text_passed(w, sibling_b.tenant_id, sibling, 1, "sibling-version")
    text_passed(w, other_b.tenant_id, other, 1, "other-tenant-version")
    assert answer(w, next_attempt(w, b, own, 2)) == [("own-version",)]
    assert answer(w, next_attempt(w, sibling_b, sibling, 2)) == [("sibling-version",)]
    assert answer(w, next_attempt(w, other_b, other, 2)) == [("other-tenant-version",)]


def test_a_grant_that_ends_while_the_session_is_connected_ends_the_answers(w: World) -> None:
    document, b, _ = start(w, typed_pdf())
    text_passed(w, b.tenant_id, document, 1, "a-version")
    job = next_attempt(w, b, document, 2)
    with w.db.worker_connection() as conn:
        worker_db.bind(conn, job)
        assert conn.execute(f"SELECT * FROM {FUNCTION}").fetchall() == [("a-version",)]
        conn.rollback()
        assert step(w, "release", b.tenant_id, document) == {"worker_started": False}
        assert conn.execute(f"SELECT * FROM {FUNCTION}").fetchall() == []
        conn.rollback()


# --- Who may call it, and what its owner may read ------------------------------------------------


def test_the_function_is_a_locked_down_security_definer_of_the_lookup_role(step6_db: Db) -> None:
    with psycopg.connect(step6_db.url) as conn:
        row = conn.execute(
            "SELECT p.prosecdef, p.proowner::regrole::text, p.proconfig, p.proacl::text, "
            "p.provolatile, pg_get_function_result(p.oid) FROM pg_proc p "
            "WHERE p.oid = %s::regprocedure",
            (FUNCTION,),
        ).fetchone()
    assert row is not None
    definer, owner, config, acl, volatility, result = row
    assert definer is True and owner == PIPELINE_LOOKUP and volatility == "s"
    assert config == ["search_path=pg_catalog, pg_temp"]
    assert result == "TABLE(version_id text)"
    # Its owner and the worker, and nobody else: nothing for PUBLIC.
    grantees = {entry.split("=")[0] for entry in acl.strip("{}").split(",")}
    assert grantees == {PIPELINE_LOOKUP, APP_WORKER}


@pytest.mark.parametrize("role", [APP_TENANT, PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER])
def test_no_other_role_may_call_it(step6_db: Db, role: str) -> None:
    with psycopg.connect(step6_db.url) as conn:
        conn.execute(f"SET ROLE {role}")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {FUNCTION}")


def test_the_lookup_role_reads_six_columns_of_document_events_and_no_other(w: World) -> None:
    """The owner's condition (2026-11-29): the exact columns the lookup role has on the table
    the new function reads, with a test that it can read no others. Tried as the role
    itself, column by column, on a table that has rows. **It cannot read `detail`**, which
    also holds who opened a PDF: the text version has a column of its own for that reason."""
    document, b, _ = start(w, typed_pdf())
    text_passed(w, b.tenant_id, document, 1, "a-version")
    with psycopg.connect(w.db.url) as conn:
        columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'assay' AND table_name = 'document_events'"
            ).fetchall()
        }
    assert columns == LOOKUP_EVENT_COLUMNS | NOT_FOR_THE_LOOKUP

    def as_lookup(statement: str) -> list[tuple[Any, ...]]:
        with psycopg.connect(w.db.url) as conn:
            conn.execute(f"SET ROLE {PIPELINE_LOOKUP}")
            return conn.execute(statement).fetchall()

    for column in sorted(columns):
        statement = f"SELECT {column} FROM assay.document_events LIMIT 1"
        if column in LOOKUP_EVENT_COLUMNS:
            assert as_lookup(statement), column
        else:
            with pytest.raises(errors.InsufficientPrivilege):
                as_lookup(statement)
    # Not the whole row, and nothing but reading.
    for statement in (
        "SELECT * FROM assay.document_events LIMIT 1",
        "SELECT e::text FROM assay.document_events e LIMIT 1",
        "SELECT detail ->> 'version_id' FROM assay.document_events LIMIT 1",
        "SELECT detail ->> 'viewer' FROM assay.document_events WHERE step = 'viewed'",
        "UPDATE assay.document_events SET status = 'continue'",
        "DELETE FROM assay.document_events",
        "INSERT INTO assay.document_events (tenant_id, document_id, step, status) "
        f"VALUES ('{b.tenant_id}', '{document}', 'text', 'continue')",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            as_lookup(statement)
    # And it cannot sign in at all: only the functions it owns read with its rights.
    with psycopg.connect(w.db.url) as conn:
        login = conn.execute(
            "SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (PIPELINE_LOOKUP,)
        ).fetchone()
    assert login == (False,)


def test_the_worker_still_reads_no_events_detail_and_no_text_pointer(w: World) -> None:
    """What the lookup function is for: `app_worker` reads neither."""
    _document, _b, job = start(w, typed_pdf())
    for statement in (
        "SELECT detail FROM assay.document_events",
        "SELECT text_version_id FROM assay.document_events",
        "SELECT content_attempt FROM assay.documents",
        "SELECT text_version_id FROM assay.documents",
    ):
        with w.db.worker_connection() as conn:
            worker_db.bind(conn, job)
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)
            conn.rollback()


# --- The column itself: a text step's result, and nothing else ----------------------------------


def test_only_a_text_steps_result_may_carry_a_text_version(w: World) -> None:
    document, b, job = start(w, typed_pdf())

    def insert(step_name: str, status: str, version: str | None) -> None:
        w.db.execute(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, "
            "text_version_id) VALUES (%s, %s, %s, %s, %s)",
            b.tenant_id,
            document,
            step_name,
            status,
            version,
        )

    insert("text", "continue", "a-version")  # the one shape that may have it
    insert("text", "running", None)
    insert("extract", "continue", None)
    for step_name, status, version in (
        ("extract", "continue", "a-fields-version"),  # another step's event
        ("viewed", "pdf_url", "x"),
        ("text", "running", "a-version"),  # a text step that has not passed
        ("text", "failed", "a-version"),
        ("text", "error", "a-version"),
        ("text", "continue", ""),  # an empty version is no version
    ):
        with pytest.raises(errors.CheckViolation):
            insert(step_name, status, version)

    # The worker writes it with its text step's result, for its bound document, and cannot
    # read it back.
    with w.db.worker_connection() as conn:
        worker_db.bind(conn, job)
        conn.execute(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, attempt, "
            "text_version_id) VALUES (%s, %s, 'text', 'continue', 1, 'written-by-the-worker')",
            (b.tenant_id, document),
        )
        conn.commit()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT text_version_id FROM assay.document_events")
        conn.rollback()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(
                "UPDATE assay.document_events SET text_version_id = 'changed' "
                "WHERE document_id = %s",
                (document,),
            )
        conn.rollback()
    assert w.db.row(
        "SELECT count(*) FROM assay.document_events WHERE document_id = %s "
        "AND text_version_id = 'written-by-the-worker'",
        document,
    ) == (1,)


def test_no_master_role_and_no_master_view_shows_the_text_version(w: World) -> None:
    document, b, _ = start(w, typed_pdf())
    text_passed(w, b.tenant_id, document, 1, "a-version-no-master-sees")
    with psycopg.connect(w.db.url) as conn:
        conn.execute(f"SET ROLE {PLATFORM_READER}")
        names = [
            column.name
            for column in conn.execute(
                "SELECT * FROM platform.ingestion_events_v LIMIT 0"
            ).description
            or []
        ]
        shown = conn.execute(
            "SELECT v::text FROM platform.ingestion_events_v v WHERE document_id = %s", (document,)
        ).fetchall()
    assert "text_version_id" not in names and "detail" not in names
    assert "a-version-no-master-sees" not in str(shown)
    for role in (PLATFORM_READER, PLATFORM_WRITER, "platform_view_owner"):
        with psycopg.connect(w.db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT text_version_id FROM assay.document_events")


# --- The pointer's guard: the fields version is required ---------------------------------------


def test_the_worker_sets_the_pointer_only_with_its_text_version_and_its_fields_version(
    w: World,
) -> None:
    """Since stage 3b `extract` moves the pointer to the attempt's text and fields together,
    and the guard requires both: the fields version as the text version has been required
    since 0012. Not NULL, not empty."""
    document, _b, job = start(w, typed_pdf())

    def pointer() -> tuple[object, ...] | None:
        return w.db.row(
            "SELECT content_attempt, text_version_id, fields_version_id FROM assay.documents "
            "WHERE id = %s",
            document,
        )

    refused = (
        # No fields version: the row's is NULL, and a pointer without one is not whole.
        ("content_attempt = 1, text_version_id = 't'", ()),
        ("content_attempt = 1, text_version_id = 't', fields_version_id = NULL", ()),
        ("content_attempt = 1, text_version_id = 't', fields_version_id = ''", ()),
        # No text version, as before.
        ("content_attempt = 1, fields_version_id = 'f'", ()),
        ("content_attempt = 1, text_version_id = '', fields_version_id = 'f'", ()),
        # Another attempt, as before.
        ("content_attempt = 2, text_version_id = 't', fields_version_id = 'f'", ()),
        ("content_attempt = NULL, text_version_id = 't', fields_version_id = 'f'", ()),
        # Either version alone.
        ("text_version_id = 't'", ()),
        ("fields_version_id = 'f'", ()),
    )
    with w.db.worker_connection() as conn:
        worker_db.bind(conn, job)
        for assignment, _ in refused:
            with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
                conn.execute(f"UPDATE assay.documents SET {assignment} WHERE id = %s", (document,))
            conn.rollback()
        assert pointer() == (None, None, None)
        conn.execute(
            "UPDATE assay.documents SET content_attempt = 1, text_version_id = 't', "
            "fields_version_id = 'f' WHERE id = %s",
            (document,),
        )
        conn.commit()
        assert pointer() == (1, "t", "f")
        # Once whole, it cannot be made less: neither version may be taken away again.
        for assignment in (
            "fields_version_id = NULL",
            "fields_version_id = ''",
            "text_version_id = NULL",
        ):
            with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
                conn.execute(f"UPDATE assay.documents SET {assignment} WHERE id = %s", (document,))
            conn.rollback()
        # Columns the guard does not watch are the worker's to set as before.
        conn.execute("UPDATE assay.documents SET page_count = 3 WHERE id = %s", (document,))
        conn.commit()
    assert pointer() == (1, "t", "f")


# --- The master step view: counts only -----------------------------------------------------------


def test_the_master_view_shows_the_new_steps_counts_and_nothing_else_of_their_events(
    w: World,
) -> None:
    document, b, _ = start(w, typed_pdf())

    def add(name: str, detail: dict[str, Any]) -> None:
        w.db.execute(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
            "VALUES (%s, %s, %s, 'continue', %s)",
            b.tenant_id,
            document,
            name,
            json.dumps(detail),
        )

    add(
        "split",
        {
            "parts": 3,
            "pages_by_rule": 2,
            "pages_by_model": 1,
            "model_calls": 1,
            "model_retries": 0,
            "review": ["low_split_confidence"],
        },
    )
    add(
        "signers",
        {
            "audit_trail": True,
            "signers": 1,
            "signing_events": 2,
            "values_dropped": 1,
            "signature_check": "not_available",
            "model_calls": 1,
            "model_retries": 1,
            "review": [],
        },
    )
    add(
        "extract",
        {
            "parts": 2,
            "fields": 14,
            "fields_flagged": 3,
            "model_calls": 2,
            "model_retries": 0,
            "review": ["low_confidence", "ungrounded_value"],
            "field_threshold": 0.7,
            "version_id": "a-fields-object-version",
        },
    )
    # Values that are not plain whole numbers are not shown at all, whatever they hold; and
    # a count under another step's name is not that step's.
    add("extract", {"fields": "14; DROP TABLE x", "fields_flagged": -1, "review": "all of it"})
    add("text", {"pages": 3, "parts": 9, "fields": 9, "model_calls": 9, "review": ["x"]})

    with psycopg.connect(w.db.url) as conn:
        conn.execute(f"SET ROLE {PLATFORM_READER}")
        cursor = conn.execute(
            "SELECT * FROM platform.ingestion_events_v WHERE document_id = %s "
            "AND step IN ('split', 'signers', 'extract', 'text') AND status = 'continue' "
            "ORDER BY at",
            (document,),
        )
        names = [column.name for column in cursor.description or []]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        text = conn.execute(
            "SELECT v::text FROM platform.ingestion_events_v v WHERE document_id = %s", (document,)
        ).fetchall()
    # Migration 0016 added one column after them: an `embed` event's `chunks`. Migration
    # 0019 added one more: a `signers` event's `stamps`.
    assert names[-11:-3] == list(STEP_COUNT_COLUMNS)
    assert names[-3:] == ["chunks", "stamps", "signature_why"]
    counts = [{c: row[c] for c in STEP_COUNT_COLUMNS} for row in rows]
    nothing = dict.fromkeys(STEP_COUNT_COLUMNS)
    assert counts == [
        nothing | {"parts": 3, "model_calls": 1, "model_retries": 0, "review_reasons": 1},
        nothing
        | {
            "signers": 1,
            "signing_events": 2,
            "model_calls": 1,
            "model_retries": 1,
            "review_reasons": 0,
        },
        nothing
        | {
            "fields": 14,
            "fields_flagged": 3,
            "model_calls": 2,
            "model_retries": 0,
            "review_reasons": 2,
        },
        nothing,
        nothing,
    ]
    # Counts only: no reason's code, no version, no state of the signature check.
    shown = "\n".join(row[0] for row in text)
    for hidden in (
        "low_split_confidence",
        "ungrounded_value",
        "not_available",
        "a-fields-object-version",
        "DROP TABLE",
    ):
        assert hidden not in shown, hidden


# --- The migration itself ------------------------------------------------------------------------


def test_migration_0015_gains_exactly_what_was_approved_and_goes_down_and_up_cleanly() -> None:
    def state(name: str) -> dict[str, list[tuple[object, ...]]]:
        queries = {
            "functions": "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace WHERE n.nspname IN ('pipeline', 'assay') ORDER BY 1, 2",
            "policies": "SELECT tablename, policyname, cmd, permissive, roles::text, qual, "
            "with_check FROM pg_policies WHERE schemaname = 'assay' ORDER BY 1, 2",
            "columns": "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges WHERE table_schema IN ('assay', "
            "'platform', 'pipeline') ORDER BY 1, 2, 3, 4",
            "tables": "SELECT grantee, table_name, privilege_type "
            "FROM information_schema.table_privileges WHERE table_schema IN ('assay', "
            "'platform', 'pipeline') ORDER BY 1, 2, 3",
            "routines": "SELECT grantee, routine_name, privilege_type "
            "FROM information_schema.routine_privileges WHERE routine_schema IN ('assay', "
            "'pipeline', 'auth_events') ORDER BY 1, 2, 3",
            "members": "SELECT r.rolname, m.rolname FROM pg_auth_members a "
            "JOIN pg_roles r ON r.oid = a.roleid JOIN pg_roles m ON m.oid = a.member "
            "WHERE m.rolname !~ '^pg_' ORDER BY 1, 2",
            "shape": "SELECT table_name, column_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'assay' ORDER BY 1, 2",
            "constraints": "SELECT conname FROM pg_constraint c JOIN pg_namespace n "
            "ON n.oid = c.connamespace WHERE n.nspname = 'assay' ORDER BY 1",
            "triggers": "SELECT tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t "
            "WHERE NOT tgisinternal ORDER BY 1",
            "guard": "SELECT pg_get_functiondef("
            "'assay.worker_content_pointer_guard()'::regprocedure)",
            "guard_meta": "SELECT p.proowner::regrole::text, p.proacl::text FROM pg_proc p "
            "WHERE p.oid = 'assay.worker_content_pointer_guard()'::regprocedure",
            "view": "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'platform' AND table_name = 'ingestion_events_v' "
            "ORDER BY ordinal_position",
            "view_meta": "SELECT c.relowner::regrole::text, c.relacl::text, c.reloptions::text "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'platform' AND c.relname = 'ingestion_events_v'",
            "forced": "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'assay' "
            "AND c.relkind = 'r' ORDER BY 1",
        }
        with psycopg.connect(_conninfo(name)) as conn:
            return {key: conn.execute(query).fetchall() for key, query in queries.items()}

    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0014")
        before = state(name)
        _migrate(name, "0015")
        after = state(name)

        # One function more.
        assert set(after["functions"]) - set(before["functions"]) == {
            ("pipeline", "worker_text_version")
        }
        assert set(before["functions"]) <= set(after["functions"])
        # Who may run it: its owner and the worker.
        gained_routines = set(after["routines"]) - set(before["routines"])
        assert {row for row in gained_routines if row[0] != "postgres"} == {
            (APP_WORKER, "worker_text_version", "EXECUTE"),
            (PIPELINE_LOOKUP, "worker_text_version", "EXECUTE"),
        }
        assert set(before["routines"]) <= set(after["routines"])

        # Column privileges. The lookup role: two columns of `document_events`, `status` and
        # `text_version_id`, and not `detail`. The master reader: the eight new columns of its
        # step view. Nothing else is granted by the migration.
        gained = set(after["columns"]) - set(before["columns"])
        assert set(before["columns"]) <= set(after["columns"])
        assert {row[1:] for row in gained if row[0] == PIPELINE_LOOKUP} == GAINED
        assert ("document_events", "detail", "SELECT") not in {
            row[1:] for row in after["columns"] if row[0] == PIPELINE_LOOKUP
        }
        view_columns = {("ingestion_events_v", column, "SELECT") for column in STEP_COUNT_COLUMNS}
        assert {row[1:] for row in gained if row[0] == PLATFORM_READER} == view_columns
        # The new column is covered by what two roles already held on the whole table: the
        # tenant role reads and writes its tenant's events, and the worker inserts its
        # document's. The worker gains no way to read it.
        assert {row[1:] for row in gained if row[0] == APP_TENANT} == {
            ("document_events", "text_version_id", privilege)
            for privilege in ("SELECT", "INSERT", "UPDATE")
        }
        assert {row[1:] for row in gained if row[0] == APP_WORKER} == {
            ("document_events", "text_version_id", "INSERT")
        }
        for role in (PLATFORM_WRITER, TSS, AUDIT_WRITER):
            assert not [row for row in gained if row[0] == role], role
        # The view's owner holds every privilege on its own view's new columns, as on the
        # old, and gains nothing on the table.
        owner_gained = {row[1:] for row in gained if row[0] == "platform_view_owner"}
        assert {row[0] for row in owner_gained} <= {"ingestion_events_v"}

        # No table privilege, policy, membership or trigger changed.
        for unchanged in ("tables", "policies", "members", "triggers"):
            assert after[unchanged] == before[unchanged], unchanged
        assert after["forced"] == before["forced"]
        # One column and one check more, on `document_events`.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("document_events", "text_version_id", "YES", None)
        }
        assert set(before["shape"]) <= set(after["shape"])
        assert set(after["constraints"]) - set(before["constraints"]) == {
            ("ck_document_events_text_version_id",)
        }
        assert set(before["constraints"]) <= set(after["constraints"])
        # The guard: the same function, owner and grants; its body now refuses a pointer
        # with no fields version.
        assert after["guard_meta"] == before["guard_meta"]
        assert "fields_version_id IS NULL" not in str(before["guard"])
        assert "fields_version_id IS NULL" in str(after["guard"])

        # The view: the same columns, then the eight counts, all integers; the same owner,
        # the same one grant, still a security barrier.
        assert after["view"][: len(before["view"])] == before["view"]
        assert after["view"][len(before["view"]) :] == [
            (column, "integer") for column in STEP_COUNT_COLUMNS
        ]
        assert after["view_meta"] == before["view_meta"]
        assert "security_barrier=true" in str(after["view_meta"])

        _migrate(name, "0014", down=True)
        assert state(name) == before
        _migrate(name, "0015")
        assert state(name) == after
    finally:
        _drop_database(name)
