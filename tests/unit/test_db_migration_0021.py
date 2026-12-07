"""Migration 0021 (owner, 2026-12-04): a field's cited page, a quote found by its words,
and two more reason codes. Tried as each role against a real PostgreSQL, never only as a
superuser.

1. `extracted_fields.page_cited`: the page the model gave for a field, where code set
   another. Empty, or a page number that is not the row's own page.
2. `extracted_fields.quote_by_words`: the quote is on its page by its words. Never true on
   a row that says its quote is not on the page.
3. `platform.ingestion_events_v` shows `sha1_signature_does_not_hold` and
   `signature_check_failed` among the signature check's reason codes. Nothing else of the
   view changes.

The worker writes the two columns and cannot read them. A tenant's role reads them for its
own tenant. No master role reads either.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, APP_WORKER, PLATFORM_READER, PLATFORM_WRITER
from assay_schemas.signing import SIGNATURE_WHY_CODES
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import db as db  # a database of that module's own
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import _admin, worker
from tests.unit.test_db_worker_stage3 import PART, PERMISSION, ROW_SECURITY, World, bound
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

NEW_CODE = "sha1_signature_does_not_hold"
NEW_CODES = (NEW_CODE, "signature_check_failed", "digest_kind_not_checked")
# A field's row as the worker writes it: its page, whether it is grounded and why not, and the
# two new columns.
FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by, not_grounded_why, quote_by_words, page_cited) VALUES (%s, %s, %s, %s, %s, "
    "'\"A value\"'::jsonb, %s, 0.95, '1', 'profile', %s, NULL, false, %s, %s, %s, %s)"
)
# The same row from a worker of before this revision: it names neither column.
FIELD_BEFORE = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by, not_grounded_why) VALUES (%s, %s, %s, 1, %s, '\"A value\"'::jsonb, 2, 0.95, "
    "'1', 'profile', true, NULL, false, 'quote', NULL)"
)


def stored(db: TestDb, document: uuid.UUID) -> dict[str, tuple[object, ...]]:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT field, page_no, page_cited, quote_by_words FROM assay.extracted_fields "
            "WHERE document_id = %s AND field LIKE 'p21_%%'",
            (document,),
        ).fetchall()
    return {field: (page, cited, by_words) for field, page, cited, by_words in rows}


# --- 1 and 2. The two columns --------------------------------------------------------------------


def test_the_worker_writes_the_cited_page_and_the_quote_by_words_for_its_own_attempt(
    db: TestDb, world: World
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        # (field, page, grounded, by, why, by words, cited)
        for row in (
            # Cited to page 1; its quote is on page 2, as written.
            ("p21_moved", 2, True, "quote", None, False, 1),
            # The same, and the quote is on page 2 by its words.
            ("p21_moved_by_words", 2, True, "quote", None, True, 1),
            # On the page it was cited to, by its words.
            ("p21_by_words", 2, True, "quote", None, True, None),
            # Moved, and the quote there does not confirm the value: not grounded.
            ("p21_moved_value", 2, False, None, "value_not_in_quote", True, 1),
            # Nothing to say: as every row was before.
            ("p21_plain", 1, True, "quote", None, False, None),
        ):
            name, page, grounded, by, why, by_words, cited = row
            conn.execute(
                FIELD,
                (part, s.tenant_a, world.a1, 1, name, page, grounded, by, why, by_words, cited),
            )
        # A worker from before this revision names neither column: both take their defaults.
        conn.execute(FIELD_BEFORE, (part, s.tenant_a, world.a1, "p21_before"))
        # Its policy still binds every row to its own tenant, document and attempt.
        for tenant, document, attempt in (
            (s.tenant_a, world.a2, 1),
            (s.tenant_b, world.b1, 1),
            (s.tenant_a, world.a1, 2),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(
                    FIELD,
                    (part, tenant, document, attempt, "p21_other", 2, True, "quote", None, True, 1),
                )
    assert stored(db, world.a1) == {
        "p21_moved": (2, 1, False),
        "p21_moved_by_words": (2, 1, True),
        "p21_by_words": (2, None, True),
        "p21_moved_value": (2, 1, True),
        "p21_plain": (1, None, False),
        "p21_before": (2, None, False),
    }


@pytest.mark.parametrize(
    ("page", "cited"),
    [
        (2, 2),  # the row's own page is not "another page"
        (2, 0),  # no such page
        (2, -1),
        (None, 1),  # a row with no page has none to have been moved to
    ],
)
def test_the_cited_page_is_a_page_number_that_is_not_the_rows_own(
    db: TestDb, world: World, page: int | None, cited: int
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(
                FIELD,
                (part, s.tenant_a, world.a1, 1, "refused", page, True, "quote", None, False, cited),
            )
    # The table has forced row-level security: the error names the constraint and no value.
    assert "ck_extracted_fields_page_cited" in str(refused.value)
    assert "A value" not in str(refused.value)


def test_the_cited_page_is_a_whole_number_and_never_text(db: TestDb, world: World) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.DataError):
            conn.execute(
                FIELD.replace("%s, %s)", "%s, 'page one')"),
                (part, s.tenant_a, world.a1, 1, "refused", 2, True, "quote", None, False),
            )


@pytest.mark.parametrize("why", ["quote_not_on_page", "quote_and_value"])
def test_a_row_whose_quote_is_not_on_the_page_cannot_say_it_was_found_by_its_words(
    db: TestDb, world: World, why: str
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(
                FIELD,
                (part, s.tenant_a, world.a1, 1, "refused", 1, False, None, why, True, None),
            )
    assert "ck_extracted_fields_quote_by_words" in str(refused.value)
    assert "A value" not in str(refused.value)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT page_cited FROM assay.extracted_fields",
        "SELECT quote_by_words FROM assay.extracted_fields",
        "UPDATE assay.extracted_fields SET page_cited = NULL",
        "UPDATE assay.extracted_fields SET quote_by_words = true",
    ],
)
def test_the_worker_cannot_read_or_change_either_column(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_a_tenants_role_reads_both_columns_for_its_own_tenant_only(
    db: TestDb, world: World
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        conn.execute(
            FIELD,
            (part, s.tenant_a, world.a1, 1, "p21_seen", 2, True, "quote", None, True, 1),
        )
    query = "SELECT page_cited, quote_by_words FROM assay.extracted_fields WHERE field = 'p21_seen'"
    with as_role(db, APP_TENANT, tenant=s.tenant_a) as conn:
        assert (1, True) in conn.execute(query).fetchall()
    with as_role(db, APP_TENANT, tenant=s.tenant_b) as conn:
        assert conn.execute(query).fetchall() == []


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER])
@pytest.mark.parametrize("column", ["page_cited", "quote_by_words"])
def test_no_master_role_reads_either_column(db: TestDb, role: str, column: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT {column} FROM assay.extracted_fields")


# --- 3. The master step view's reason codes ------------------------------------------------------


def test_the_view_shows_the_new_reason_code_and_every_other_as_before(
    db: TestDb, world: World
) -> None:
    """Every fixed code is shown, each as itself: the view's list and the code's are one."""
    s = db.seed
    codes = sorted(SIGNATURE_WHY_CODES)
    assert len(codes) == 25 and set(NEW_CODES) <= set(codes)
    query = "SELECT signature_why FROM platform.ingestion_events_v WHERE document_id = %s"
    with as_role(db, PLATFORM_READER) as conn:
        already = conn.execute(query, (world.a2,)).fetchall()
    assert all(code is None for (code,) in already)
    for code in [*codes, "sha1_signature_does_not_hold ", "signature_check_fails"]:
        _admin(
            db,
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
            "VALUES (%s, %s, 'signers', 'continue', %s::jsonb)",
            s.tenant_a,
            world.a2,
            json.dumps({"signature_why": code}),
        )
    with as_role(db, PLATFORM_READER) as conn:
        shown = conn.execute(query, (world.a2,)).fetchall()
    # The 24, and nothing for a value that is not exactly one of them.
    assert sorted(code for (code,) in shown if code is not None) == codes
    assert sum(1 for (code,) in shown if code is None) == len(already) + 2


# --- The migration -------------------------------------------------------------------------------


def definition(name: str) -> str:
    with psycopg.connect(_conninfo(name)) as conn:
        row = conn.execute(
            "SELECT pg_get_viewdef('platform.ingestion_events_v'::regclass, true)"
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_migration_0021_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0020")
        before, view_before = state(name), definition(name)
        _migrate(name, "0021")
        after, view_after = state(name), definition(name)

        # Two columns of one table: a page number that may be empty and has no default, and
        # a true or false that is false unless said.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("extracted_fields", "page_cited", "YES", None),
            ("extracted_fields", "quote_by_words", "NO", "false"),
        }
        assert set(before["shape"]) <= set(after["shape"])

        # Constraints: one for each column, and no other constraint's words change.
        was = {str(key): str(text) for key, text in before["constraints"]}
        now = {str(key): str(text) for key, text in after["constraints"]}
        assert set(now) - set(was) == {
            "ck_extracted_fields_page_cited",
            "ck_extracted_fields_quote_by_words",
        }
        assert {key: now[key] for key in was} == was
        cited = now["ck_extracted_fields_page_cited"]
        assert "page_cited >= 1" in cited and "page_cited <> page_no" in cited
        by_words = now["ck_extracted_fields_quote_by_words"]
        assert "'value_not_in_quote'" in by_words
        assert "'quote_not_on_page'" not in by_words and "'quote_and_value'" not in by_words

        # Column grants: the worker's INSERT on the two columns, and a tenant role's own
        # table-level rights showing for them. Nothing for a master role, the view's owner or
        # the lookup role.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row for row in gained if row[0] == APP_WORKER} == {
            (APP_WORKER, "extracted_fields", "page_cited", "INSERT"),
            (APP_WORKER, "extracted_fields", "quote_by_words", "INSERT"),
        }
        assert {row[1:3] for row in gained if row[0] == APP_TENANT} == {
            ("extracted_fields", "page_cited"),
            ("extracted_fields", "quote_by_words"),
        }
        others = {
            row for row in gained if row[0] not in (APP_WORKER, APP_TENANT, "migrator", "postgres")
        }
        assert others == set()
        assert set(before["columns"]) <= set(after["columns"])

        # The view: the same columns in the same order, the same owner, grant and options.
        assert after["view"] == before["view"]
        assert after["view_meta"] == before["view_meta"]
        # Its definition differs by the one code in the list, and by nothing else.
        gone = view_after
        for code in NEW_CODES:
            assert code not in view_before and view_after.count(code) == 1
            gone = gone.replace(f", '{code}'::text", "")
        assert gone == view_before

        # Nothing else changes: no table grant, function, routine grant, policy, trigger,
        # forced row-level security or role membership.
        for key in before:
            if key not in ("shape", "constraints", "columns"):
                assert after[key] == before[key], key

        _migrate(name, "0020", down=True)
        assert state(name) == before and definition(name) == view_before
        _migrate(name, "0021")
        assert state(name) == after and definition(name) == view_after
    finally:
        _drop_database(name)


def test_a_downgrade_drops_the_columns_and_keeps_every_row() -> None:
    """Nothing refuses it: a row's two new values go with their columns, and an event that
    holds the new reason code then reads as nothing in the view."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0021")
        tenant, document, part = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        with psycopg.connect(_conninfo(name), autocommit=True) as conn:
            conn.execute("SET session_replication_role = replica")
            conn.execute(
                "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, "
                "field, value, page_no, schema_version, grounded, grounded_by, quote_by_words, "
                "page_cited) VALUES (%s, %s, %s, 1, 'kept', '\"A value\"'::jsonb, 2, '1', true, "
                "'quote', true, 1)",
                (part, tenant, document),
            )
            conn.execute(
                "INSERT INTO assay.document_events (tenant_id, document_id, step, status, "
                "detail) VALUES (%s, %s, 'signers', 'continue', %s::jsonb)",
                (tenant, document, json.dumps({"signature_why": NEW_CODE})),
            )
        _migrate(name, "0020", down=True)
        with psycopg.connect(_conninfo(name), autocommit=True) as conn:
            conn.execute("SET session_replication_role = replica")
            assert conn.execute(
                "SELECT field, page_no FROM assay.extracted_fields WHERE document_id = %s",
                (document,),
            ).fetchall() == [("kept", 2)]
            assert conn.execute(
                "SELECT signature_why FROM platform.ingestion_events_v WHERE document_id = %s",
                (document,),
            ).fetchall() == [(None,)]
    finally:
        _drop_database(name)
