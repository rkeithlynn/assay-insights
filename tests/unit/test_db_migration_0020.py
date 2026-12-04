"""Migration 0020 (owner, 2026-12-03): signatures made by an older method, and two reason
codes. Tried as each role against a real PostgreSQL, never only as a superuser.

1. `signature_check.result` gains `older_method` and `unchanged_sha1`. `intact` is empty
   for both: that column is for a signature checked the stronger way.
2. `platform.ingestion_events_v` gains `signature_why`, for a `signers` event only, shown
   only if the stored value is one of the fixed codes.
3. `extracted_fields.not_grounded_why`: which grounding rule refused a value, as one of
   three codes, for a field that is not grounded. The worker writes it and cannot read it.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from assay_db.models import SIGNATURE_RESULTS
from assay_db.roles import APP_TENANT, APP_WORKER, PLATFORM_READER, PLATFORM_WRITER
from assay_schemas.extraction import NOT_GROUNDED_WHYS
from assay_schemas.signing import SIGNATURE_STATE_WHYS, SIGNATURE_WHY_CODES
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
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

MARKER = "ZZ-MARKER-20a7"
CHECK = (
    "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, result, "
    "signatures) VALUES (%s, %s, 1, %s, %s, %s)"
)
FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked, "
    "grounded_by, not_grounded_why) VALUES (%s, %s, %s, %s, %s, '\"A value\"'::jsonb, 1, 0.95, "
    "'1', 'profile', %s, NULL, false, %s, %s)"
)


# --- 1. The signature check's results ------------------------------------------------------------


def test_the_results_are_the_four_and_the_two_for_an_older_method() -> None:
    assert SIGNATURE_RESULTS == (
        "none",
        "not_modified",
        "modified",
        "unchecked",
        "older_method",
        "unchanged_sha1",
    )
    assert set(SIGNATURE_STATE_WHYS) == set(SIGNATURE_RESULTS)


@pytest.mark.parametrize("result", ["older_method", "unchanged_sha1"])
def test_an_older_methods_result_is_stored_and_is_never_intact(
    db: TestDb, world: World, result: str
) -> None:
    """`intact` says a signature was checked the stronger way and holds, or does not. An
    older method's answer is neither: the database refuses it either word."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for intact in (True, False):
            with pytest.raises(errors.CheckViolation) as refused:
                conn.execute(CHECK, (s.tenant_a, world.a1, intact, result, 1))
            assert "ck_signature_check_result_shape" in str(refused.value)
        conn.execute(CHECK, (s.tenant_a, world.a1, None, result, 1))
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT result, intact, signatures FROM assay.signature_check WHERE document_id = %s",
            (world.a1,),
        ).fetchall()
    assert rows == [(result, None, 1)]


def test_the_earlier_results_keep_their_shape_and_no_other_word_is_a_result(
    db: TestDb, world: World
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for intact, result in (
            (True, "valid"),
            (True, "trusted"),
            (True, "verified"),
            (None, "sha1"),
            (None, "unchanged"),
            (None, "not_modified"),
            (True, "modified"),
            (True, "none"),
            (False, "unchecked"),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(CHECK, (s.tenant_a, world.a1, intact, result, 1))
        conn.execute(CHECK, (s.tenant_a, world.a1, True, "not_modified", 1))


# --- 2. The master step view's reason code -------------------------------------------------------


def test_the_master_view_shows_a_signers_events_reason_code_and_nothing_else_of_it(
    db: TestDb, world: World
) -> None:
    s = db.seed
    for step, values in (
        ("signers", {"signature_check": "unchecked", "signature_why": "readers_disagree"}),
        ("signers", {"signature_check": "older_method", "signature_why": "signed_attributes"}),
        ("signers", {"signature_check": "modified", "signature_why": "sha1_digest_differs"}),
        # A signers event with no reason.
        ("signers", {"signature_check": "not_modified", "note": MARKER}),
        # Not one of the fixed codes: nothing is shown, whatever was stored.
        ("signers", {"signature_why": MARKER}),
        ("signers", {"signature_why": "READERS_DISAGREE"}),
        ("signers", {"signature_why": ["readers_disagree"]}),
        ("signers", {"signature_why": 7}),
        # Another step's event has no such column.
        ("extract", {"signature_why": "readers_disagree"}),
    ):
        _admin(
            db,
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
            "VALUES (%s, %s, %s, 'continue', %s::jsonb)",
            s.tenant_a,
            world.a1,
            step,
            json.dumps(values),
        )
    with as_role(db, PLATFORM_READER) as conn:
        rows = conn.execute(
            "SELECT step, signature_why FROM platform.ingestion_events_v "
            "WHERE document_id = %s ORDER BY at",
            (world.a1,),
        ).fetchall()
        columns = [
            column.name
            for column in conn.execute(
                "SELECT * FROM platform.ingestion_events_v WHERE false"
            ).description
            or ()
        ]
        everything = conn.execute(
            "SELECT * FROM platform.ingestion_events_v WHERE document_id = %s", (world.a1,)
        ).fetchall()
    assert rows == [
        ("signers", "readers_disagree"),
        ("signers", "signed_attributes"),
        ("signers", "sha1_digest_differs"),
        ("signers", None),
        ("signers", None),
        ("signers", None),
        ("signers", None),
        ("signers", None),
        ("extract", None),
    ]
    assert columns[-3:] == ["chunks", "stamps", "signature_why"] and "detail" not in columns
    assert MARKER not in str(everything)


def test_the_view_knows_exactly_the_codes_the_check_can_give(db: TestDb, world: World) -> None:
    """Every fixed code is shown, each as itself: the view's list and the code's are one."""
    s = db.seed
    codes = sorted(SIGNATURE_WHY_CODES)
    assert len(codes) == 25  # 22 until migration 0021 (owner, 2026-12-04)
    for code in codes:
        _admin(
            db,
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
            "VALUES (%s, %s, 'signers', 'continue', %s::jsonb)",
            s.tenant_a,
            world.a2,
            json.dumps({"signature_why": code}),
        )
    with as_role(db, PLATFORM_READER) as conn:
        shown = conn.execute(
            "SELECT signature_why FROM platform.ingestion_events_v WHERE document_id = %s",
            (world.a2,),
        ).fetchall()
    assert sorted(code for (code,) in shown) == codes


def test_the_master_writer_still_reads_nothing_of_the_view(db: TestDb) -> None:
    with as_role(db, PLATFORM_WRITER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT signature_why FROM platform.ingestion_events_v")


# --- 3. Why a field is not grounded --------------------------------------------------------------


def stored(db: TestDb, document: uuid.UUID) -> dict[str, tuple[object, object]]:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT field, grounded, not_grounded_why FROM assay.extracted_fields "
            "WHERE document_id = %s AND field LIKE 'why_%%'",
            (document,),
        ).fetchall()
    return {field: (grounded, why) for field, grounded, why in rows}


def test_the_worker_says_which_rule_refused_each_field_that_is_not_grounded(
    db: TestDb, world: World
) -> None:
    assert NOT_GROUNDED_WHYS == ("quote_not_on_page", "value_not_in_quote", "quote_and_value")
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        for code in NOT_GROUNDED_WHYS:
            conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, f"why_{code}", False, None, code))
        # A grounded field has no reason; neither has one a worker from before the column
        # wrote, nor one no rule was applied to.
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "why_grounded", True, "quote", None))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "why_unsaid", False, None, None))
        conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "why_unjudged", None, None, None))
        # Its policy still binds every row to its own tenant, document and attempt.
        for tenant, document, attempt in (
            (s.tenant_a, world.a2, 1),
            (s.tenant_b, world.b1, 1),
            (s.tenant_a, world.a1, 2),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(
                    FIELD,
                    (part, tenant, document, attempt, "why_other", False, None, "quote_and_value"),
                )
    assert stored(db, world.a1) == {
        "why_quote_not_on_page": (False, "quote_not_on_page"),
        "why_value_not_in_quote": (False, "value_not_in_quote"),
        "why_quote_and_value": (False, "quote_and_value"),
        "why_grounded": (True, None),
        "why_unsaid": (False, None),
        "why_unjudged": (None, None),
    }


@pytest.mark.parametrize(
    ("grounded", "by", "why"),
    [
        # Not one of the three codes: never text.
        (False, None, "The quote was not found on page 1"),
        (False, None, "quote"),
        (False, None, ""),
        (False, None, "QUOTE_NOT_ON_PAGE"),
        # A grounded field was refused by nothing, however it was grounded.
        (True, "quote", "value_not_in_quote"),
        (True, "page", "quote_not_on_page"),
        # A field no rule was applied to has no reason either.
        (None, None, "quote_and_value"),
    ],
)
def test_the_column_holds_one_of_three_codes_and_only_for_a_field_that_is_not_grounded(
    db: TestDb, world: World, grounded: bool | None, by: str | None, why: str
) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(FIELD, (part, s.tenant_a, world.a1, 1, "refused", grounded, by, why))
    # The table has forced row-level security: the error names the constraint and no value.
    assert "ck_extracted_fields_not_grounded_why" in str(refused.value)
    assert "A value" not in str(refused.value) and "page 1" not in str(refused.value)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT not_grounded_why FROM assay.extracted_fields",
        "UPDATE assay.extracted_fields SET not_grounded_why = 'quote_and_value'",
    ],
)
def test_the_worker_cannot_read_or_change_the_column(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_a_tenants_role_reads_the_column_for_its_own_tenant_only(db: TestDb, world: World) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        conn.execute(
            FIELD, (part, s.tenant_a, world.a1, 1, "why_seen", False, None, "quote_and_value")
        )
    query = "SELECT not_grounded_why FROM assay.extracted_fields WHERE field = 'why_seen'"
    with as_role(db, APP_TENANT, tenant=s.tenant_a) as conn:
        assert ("quote_and_value",) in conn.execute(query).fetchall()
    with as_role(db, APP_TENANT, tenant=s.tenant_b) as conn:
        assert conn.execute(query).fetchall() == []


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER])
def test_no_master_role_reads_the_column(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT not_grounded_why FROM assay.extracted_fields")


# --- The migration -------------------------------------------------------------------------------


def test_migration_0020_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0019")
        before = state(name)
        _migrate(name, "0020")
        after = state(name)

        # One column of a table, which may be empty and has no default.
        assert set(after["shape"]) - set(before["shape"]) == {
            ("extracted_fields", "not_grounded_why", "YES", None)
        }
        assert set(before["shape"]) <= set(after["shape"])

        # Constraints: one more, and the signature check's two with their new words.
        was = {str(name): str(text) for name, text in before["constraints"]}
        now = {str(name): str(text) for name, text in after["constraints"]}
        assert set(now) - set(was) == {"ck_extracted_fields_not_grounded_why"}
        assert set(was) <= set(now)
        changed = {key for key in was if was[key] != now[key]}
        assert changed == {"ck_signature_check_result", "ck_signature_check_result_shape"}
        for word in SIGNATURE_RESULTS:
            assert f"'{word}'" in str(now["ck_signature_check_result"])
        assert "'older_method'" not in str(was["ck_signature_check_result"])
        shape = str(now["ck_signature_check_result_shape"])
        # `intact` is true for `not_modified` alone, and false for `modified` alone.
        assert shape.count("intact IS TRUE") == 1 and shape.count("intact IS FALSE") == 1
        assert shape.index("'older_method'") > shape.index("intact IS FALSE")
        assert shape.index("'unchanged_sha1'") > shape.index("intact IS FALSE")
        why = str(now["ck_extracted_fields_not_grounded_why"])
        assert "grounded IS FALSE" in why
        for code in NOT_GROUNDED_WHYS:
            assert f"'{code}'" in why

        # Column grants: the worker's INSERT on the new column, and the master reader's one
        # new column of its step view.
        gained = set(after["columns"]) - set(before["columns"])
        assert {row for row in gained if row[0] == APP_WORKER} == {
            (APP_WORKER, "extracted_fields", "not_grounded_why", "INSERT")
        }
        assert {row[1:] for row in gained if row[0] == PLATFORM_READER} == {
            ("ingestion_events_v", "signature_why", "SELECT")
        }
        others = {
            row
            for row in gained
            if row[0] not in (APP_WORKER, PLATFORM_READER, APP_TENANT, "migrator", "postgres")
            # The view's owner holds its own view's columns, as it does every column's.
            and not (row[0] == "platform_view_owner" and row[1] == "ingestion_events_v")
        }
        assert others == set()
        assert {row[1:3] for row in gained if row[0] == APP_TENANT} == {
            ("extracted_fields", "not_grounded_why")
        }
        assert set(before["columns"]) <= set(after["columns"])

        # The view: one text column more, at the end; the same owner, grant and options.
        assert after["view"] == [*before["view"], ("signature_why", "text")]
        assert after["view_meta"] == before["view_meta"]

        # Nothing else changes: no table grant, function, routine grant, policy, trigger,
        # forced row-level security or role membership.
        for key in before:
            if key not in ("shape", "constraints", "columns", "view"):
                assert after[key] == before[key], key

        _migrate(name, "0019", down=True)
        assert state(name) == before
        _migrate(name, "0020")
        assert state(name) == after
    finally:
        _drop_database(name)


def test_a_downgrade_is_refused_while_a_row_holds_a_new_result() -> None:
    """Said in the migration: a check is validated against every row, so going back with an
    older method's result stored is refused by the database, and nothing is lost."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0020")
        from tests.unit.pgtest import _conninfo

        with psycopg.connect(_conninfo(name), autocommit=True) as conn:
            tenant, document = uuid.uuid4(), uuid.uuid4()
            conn.execute("SET session_replication_role = replica")
            conn.execute(
                "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, "
                "result, signatures) VALUES (%s, %s, 1, NULL, 'unchanged_sha1', 1)",
                (tenant, document),
            )
        with pytest.raises(Exception, match="ck_signature_check_result"):
            _migrate(name, "0019", down=True)
    finally:
        _drop_database(name)
