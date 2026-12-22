"""Migration 0031: typed values beside the stored text, the worker's two column grants, and
the record of stale vectors removed (owner, 2026-12-21, decisions 1c and 1d). Tried as each
role against a real PostgreSQL.

**The measurement on made-up values** (the owner's condition before typed values are
applied): `MADE_UP` is every form of value the pipeline stores and a set of values nothing
should store, each with what the database must read from it. A value that cannot be read
gives NULL, and **no value refuses its row**.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db import typed
from assay_db.roles import APP_TENANT, APP_WORKER
from assay_schemas.extraction import FORMS, STORED_FORM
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
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

REPO_ROOT = Path(__file__).resolve().parents[2]

D = dt.date
N = Decimal

# (kind, the stored text, masked) -> what is read as a number, and as a date.
MADE_UP: list[tuple[str | None, Any, bool, Decimal | None, dt.date | None]] = [
    # Amounts, in the stored form: digits, a point, the decimals the page shows.
    ("amount", "250000.00", False, N("250000.00"), None),
    ("amount", "250000", False, N("250000"), None),
    ("amount", "-1000.00", False, N("-1000.00"), None),
    ("amount", "0", False, N("0"), None),
    ("amount", "0.5", False, N("0.5"), None),
    ("amount", "9" * 400, False, N("9" * 400), None),
    (
        "amount",
        "123456789012345678901234567890.123456789",
        False,
        N("123456789012345678901234567890.123456789"),
        None,
    ),
    # Amounts kept as the page writes them: not read.
    ("amount", "$250,000.00", False, None, None),
    ("amount", "250,000.00", False, None, None),
    ("amount", "(1,000.00)", False, None, None),
    ("amount", "EUR 1,000.00", False, None, None),
    ("amount", "1.000,00", False, None, None),
    ("amount", "about 5000", False, None, None),
    ("amount", "1000.00-", False, None, None),
    ("amount", "1e5", False, None, None),
    ("amount", ".5", False, None, None),
    ("amount", "5.", False, None, None),
    ("amount", "+5", False, None, None),
    ("amount", "--5", False, None, None),
    ("amount", " 5", False, None, None),
    ("amount", "5\n", False, None, None),
    ("amount", "NaN", False, None, None),
    ("amount", "Infinity", False, None, None),
    ("amount", "", False, None, None),
    ("amount", "\u0665\u0660", False, None, None),  # digits of another script
    # Whole numbers.
    ("integer", "360", False, N("360"), None),
    ("integer", "-12", False, N("-12"), None),
    ("integer", "360.0", False, None, None),
    ("integer", "360 months", False, None, None),
    ("integer", "30 years", False, None, None),
    ("integer", "1,200", False, None, None),
    # Percentages: the page's number, never divided by a hundred.
    ("percent", "7.25", False, N("7.25"), None),
    ("percent", "6.000", False, N("6.000"), None),
    ("percent", "5", False, N("5"), None),
    ("percent", "7.25%", False, None, None),
    ("percent", "(6%)", False, None, None),
    # Dates, in the stored form and a day of the calendar.
    ("date", "2026-10-15", False, None, D(2026, 10, 15)),
    ("date", "2024-02-29", False, None, D(2024, 2, 29)),
    ("date", "2000-02-29", False, None, D(2000, 2, 29)),
    ("date", "0001-01-01", False, None, D(1, 1, 1)),
    ("date", "9999-12-31", False, None, D(9999, 12, 31)),
    # In the stored form's shape, and no day of the calendar: not read, and not refused.
    ("date", "2026-02-30", False, None, None),
    ("date", "2025-02-29", False, None, None),
    ("date", "1900-02-29", False, None, None),
    ("date", "2026-04-31", False, None, None),
    ("date", "2026-13-01", False, None, None),
    ("date", "2026-00-10", False, None, None),
    ("date", "2026-10-00", False, None, None),
    ("date", "2026-10-32", False, None, None),
    ("date", "0000-01-01", False, None, None),
    # Dates kept as the page writes them.
    ("date", "10/15/2026", False, None, None),
    ("date", "10/15/26", False, None, None),
    ("date", "October 15, 2026", False, None, None),
    ("date", "20261015", False, None, None),
    ("date", "2026-10-15T00:00:00", False, None, None),
    ("date", "2026-1-5", False, None, None),
    ("date", " 2026-10-15", False, None, None),
    ("date", "mid October", False, None, None),
    ("date", "", False, None, None),
    # A masked value holds its last four characters only: never read, whatever they are.
    ("amount", "1111", True, None, None),
    ("integer", "2222", True, None, None),
    ("date", "2026-10-15", True, None, None),
    # Text and codes have no typed form.
    ("text", "250000.00", False, None, None),
    ("text", "2026-10-15", False, None, None),
    ("code", "360", False, None, None),
    ("code", "2026-10-15", False, None, None),
    # A row with no kind, and values that are not strings.
    (None, "250000.00", False, None, None),
    (None, "2026-10-15", False, None, None),
    ("amount", 250000, False, None, None),
    ("amount", None, False, None, None),
    ("amount", ["250000.00"], False, None, None),
    ("amount", {"value": "250000.00"}, False, None, None),
    ("date", 20261015, False, None, None),
    ("integer", True, False, None, None),
]


def _part(conn: psycopg.Connection, db: TestDb, form_type: str = "general_form") -> uuid.UUID:
    part = uuid.uuid4()
    conn.execute(
        "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, end_page, "
        "form_type, method, attempt) VALUES (%s, %s, %s, 1, 1, %s, 'rule', 1)",
        (part, db.seed.tenant_a, db.seed.doc_a, form_type),
    )
    return part


FIELD = (
    "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, attempt, field, value, "
    "schema_version, masked, kind) VALUES (%s, %s, %s, 1, %s, %s::jsonb, '2', %s, %s) "
    "RETURNING value_number, value_date, value"
)


def _stored(conn: psycopg.Connection, db: TestDb, part: uuid.UUID, case: tuple[Any, ...]) -> Any:
    kind, value, masked, _, _ = case
    return conn.execute(
        FIELD,
        (db.seed.tenant_a, part, db.seed.doc_a, "made_up", json.dumps(value), masked, kind),
    ).fetchone()


# --- The measurement --------------------------------------------------------------------------


def test_every_made_up_value_is_read_as_expected_and_none_refuses_its_row(db: TestDb) -> None:
    read_number = read_date = unread = 0
    with as_role(db, APP_TENANT, db.seed.tenant_a) as conn:
        part = _part(conn, db)
        for case in MADE_UP:
            kind, value, masked, number, date = case
            # No value refuses its row: the insert itself never raises.
            got_number, got_date, got_value = _stored(conn, db, part, case)
            assert (got_number, got_date) == (number, date), (kind, value, masked)
            # The stored text is untouched: it stays the contract.
            assert got_value == value
            read_number += got_number is not None
            read_date += got_date is not None
            unread += got_number is None and got_date is None
    # The measurement's own figures, held so that a change to the list is deliberate.
    assert (len(MADE_UP), read_number, read_date, unread) == (74, 12, 5, 57)


def test_a_number_is_read_with_the_decimals_the_page_shows(db: TestDb) -> None:
    """`250000.00` and `250000` are the same number and keep their own text."""
    with as_role(db, APP_TENANT, db.seed.tenant_a) as conn:
        part = _part(conn, db)
        two = _stored(conn, db, part, ("amount", "250000.00", False, None, None))[0]
        none = _stored(conn, db, part, ("amount", "250000", False, None, None))[0]
    assert two == none and str(two) == "250000.00" and str(none) == "250000"


def test_what_is_read_is_exactly_what_the_stored_form_admits() -> None:
    """A value is read as a number or a date only if it is in its kind's stored form
    (`STORED_FORM`), and every value of the list that is in the form and unmasked is read
    unless it is a date that is no day."""
    for kind, value, masked, number, date in MADE_UP:
        if not isinstance(value, str) or kind is None or kind not in STORED_FORM or masked:
            assert number is None and date is None
            continue
        in_form = STORED_FORM[kind].fullmatch(value) is not None and value.isascii()
        if kind == "date":
            assert (date is not None) <= in_form
        else:
            assert (number is not None) == in_form, (kind, value)


def test_nothing_writes_a_typed_value(db: TestDb) -> None:
    """They are generated: PostgreSQL refuses a value given for one, from any role."""
    with as_role(db, APP_TENANT, db.seed.tenant_a) as conn:
        part = _part(conn, db)
        row = (db.seed.tenant_a, part, db.seed.doc_a)
        for column, value in (("value_number", "5"), ("value_date", "'2026-01-01'")):
            with pytest.raises(errors.GeneratedAlways), conn.transaction():
                conn.execute(
                    "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, "
                    f"attempt, field, schema_version, {column}) "
                    f"VALUES (%s, %s, %s, 1, 'x', '2', {value})",
                    row,
                )


def test_a_kind_that_is_not_one_of_the_six_is_refused(db: TestDb) -> None:
    assert typed.KINDS == ("text", "date", "amount", "integer", "code", "percent")
    with as_role(db, APP_TENANT, db.seed.tenant_a) as conn:
        part = _part(conn, db)
        with pytest.raises(errors.CheckViolation, match="ck_extracted_fields_kind"):
            _stored(conn, db, part, ("number", "5", False, None, None))


def test_every_kind_a_form_gives_a_field_is_one_of_the_six() -> None:
    assert {kind for spec in FORMS.values() for kind in spec.kinds.values()} <= set(typed.KINDS)


# --- The rows there were ------------------------------------------------------------------------


def test_the_migration_and_the_models_read_a_value_the_same_way() -> None:
    path = next((REPO_ROOT / "db/assay_db/migrations/versions").glob("0031_*.py"))
    spec = importlib.util.spec_from_file_location("revision_0031", path)
    assert spec is not None and spec.loader is not None
    frozen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(frozen)

    assert " ".join(frozen.VALUE_NUMBER.split()) == " ".join(typed.VALUE_NUMBER.split())
    assert " ".join(frozen.VALUE_DATE.split()) == " ".join(typed.VALUE_DATE.split())
    assert frozen.KIND_CHECK == typed.KIND_CHECK
    # And its frozen lists of names are today's forms'.
    for form_type, form in FORMS.items():
        if form.kinds:
            assert frozen.KIND_OF[form_type] == dict(form.kinds), form_type
    assert frozen.KIND_OF["audit_trail"] == {"envelope_id": "code"}


def test_rows_stored_before_it_get_their_kind_and_their_typed_value() -> None:
    """A database at 0030 with field rows of every form: after 0031 each row has the kind of
    its form's field, a general form's by the name before its label, and its typed value;
    a name no list has stays without a kind. No stored value changes."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0030")
        url = _conninfo(name)
        rows = [
            ("loan_application", "loan_amount", "250000.00", False, "amount"),
            ("loan_application", "loan_term_months", "360", False, "integer"),
            ("loan_application", "interest_rate", "6.125", False, "percent"),
            ("loan_application", "application_date", "2026-10-28", False, "date"),
            ("loan_application", "applicant_ssn", "6789", True, "code"),
            ("paystub", "net_pay", "3000.00", False, "amount"),
            ("id_document", "expiry_date", "2032-03-15", False, "date"),
            ("general_form", "amount: Principal: the sum", "40000.00", False, "amount"),
            ("general_form", "date: Maturity", "10/15/26", False, "date"),
            ("general_form", "rate: Annual percentage rate", "31.5", False, "percent"),
            ("general_form", "party: Lender", "Example Lending, LLC", False, "text"),
            ("general_form", "reference_number: Account", "1111", True, "code"),
            ("audit_trail", "envelope_id", "TEST-ENVELOPE-1", False, "code"),
            ("general_form", "a_name_no_list_has: Label", "5", False, None),
            ("loan_application", "amount", "5", False, None),
        ]
        with psycopg.connect(url, autocommit=True) as conn:
            tenant, doc = _tenant_and_document(conn)
            for form_type, field, value, masked, _ in rows:
                part = uuid.uuid4()
                conn.execute(
                    "INSERT INTO assay.document_parts (id, tenant_id, document_id, start_page, "
                    "end_page, form_type, method, attempt) "
                    "VALUES (%s, %s, %s, 1, 1, %s, 'rule', 1)",
                    (part, tenant, doc, form_type),
                )
                conn.execute(
                    "INSERT INTO assay.extracted_fields (tenant_id, part_id, document_id, attempt, "
                    "field, value, schema_version, masked) VALUES (%s, %s, %s, 1, %s, "
                    "to_jsonb(%s::text), '2', %s)",
                    (tenant, part, doc, field, value, masked),
                )
        _migrate(name, "0031")
        with psycopg.connect(url) as conn:
            got = {
                r[0]: r[1:]
                for r in conn.execute(
                    "SELECT field, kind, value #>> '{}', value_number, value_date "
                    "FROM assay.extracted_fields"
                )
            }
            leftover = conn.execute(
                "SELECT policyname FROM pg_policies WHERE policyname LIKE 'migrator%'"
            ).fetchall()
        for _, field, value, _, kind in rows:
            assert got[field][:2] == (kind, value), field
        assert got["loan_amount"][2:] == (N("250000.00"), None)
        assert got["loan_term_months"][2:] == (N("360"), None)
        assert got["interest_rate"][2:] == (N("6.125"), None)
        assert got["application_date"][2:] == (None, D(2026, 10, 28))
        assert got["amount: Principal: the sum"][2:] == (N("40000.00"), None)
        # Kept as the page writes it, and a masked value: a kind, and nothing read.
        assert got["date: Maturity"][2:] == (None, None)
        assert got["applicant_ssn"][2:] == (None, None)
        # The two policies the migration gave itself are gone.
        assert leftover == []
    finally:
        _drop_database(name)


def _tenant_and_document(conn: psycopg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    tenant, user, batch, doc = (uuid.uuid4() for _ in range(4))
    conn.execute(
        "INSERT INTO assay.tenants (id, name, kind, status) VALUES (%s, 'T', 'business', 'active')",
        (tenant,),
    )
    conn.execute(
        "INSERT INTO assay.users (id, tenant_id, cognito_sub, email, name, role, status) "
        "VALUES (%s, %s, %s, 'u@example.test', 'U', 'tenant-admin', 'active')",
        (user, tenant, str(uuid.uuid4())),
    )
    conn.execute(
        "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
        "VALUES (%s, %s, 'closed', %s)",
        (batch, tenant, user),
    )
    conn.execute(
        "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, status) "
        "VALUES (%s, %s, %s, %s, 'made-up.pdf', 'ready')",
        (doc, tenant, batch, user),
    )
    return tenant, doc


# --- The worker's two grants -------------------------------------------------------------------


def test_the_worker_may_write_a_kind_and_a_duration_and_read_neither(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        granted = {
            (row[0], row[1], row[2])
            for row in conn.execute(
                "SELECT table_name, column_name, privilege_type "
                "FROM information_schema.column_privileges WHERE table_schema = 'assay' "
                "AND grantee = %s AND table_name IN ('extracted_fields', 'ai_usage') "
                "AND column_name IN ('kind', 'duration_ms', 'value_number', 'value_date')",
                (APP_WORKER,),
            )
        }
    assert granted == {
        ("extracted_fields", "kind", "INSERT"),
        ("ai_usage", "duration_ms", "INSERT"),
    }
    for table, column in (("extracted_fields", "kind"), ("ai_usage", "duration_ms")):
        with as_role(db, APP_WORKER) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"SELECT {column} FROM assay.{table}")
        with as_role(db, APP_WORKER) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"UPDATE assay.{table} SET {column} = NULL")


def test_no_master_role_lookup_role_or_view_has_a_kind_or_a_typed_value(db: TestDb) -> None:
    names = ["kind", "value_number", "value_date"]
    with psycopg.connect(db.url) as conn:
        in_views = conn.execute(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns "
            "WHERE table_schema <> 'assay' AND table_name <> 'signature_stamps' "
            "AND (column_name = ANY(%s) OR table_name = 'vector_removals')",
            (names,),
        ).fetchall()
    assert in_views == []
    for role in ("platform_reader", "platform_view_owner", "pipeline_lookup", "audit_writer"):
        for column in names:
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT {column} FROM assay.extracted_fields")
    for role in ("platform_reader", "platform_view_owner", "audit_writer", APP_WORKER):
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT vectors FROM assay.vector_removals")


# --- The record of removals, and which tenants have vectors to remove ----------------------------


def _chunks(
    conn: psycopg.Connection, tenant: uuid.UUID, doc: uuid.UUID, attempt: int, n: int
) -> None:
    for chunk in range(n):
        conn.execute(
            "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
            "char_start, char_end, text_sha256, chunking) VALUES (%s, %s, %s, %s, 1, 0, 1, %s, 1)",
            (tenant, doc, attempt, chunk, "0" * 64),
        )


def _stale(db: TestDb, tenant: uuid.UUID | None = None) -> set[uuid.UUID]:
    with as_role(db, APP_TENANT, tenant) as conn:
        return {r[0] for r in conn.execute("SELECT pipeline.stale_vector_tenants()")}


def test_a_tenant_is_listed_only_while_a_ready_document_has_an_earlier_attempts_vectors(
    db: TestDb,
) -> None:
    s = db.seed
    with psycopg.connect(db.url, autocommit=True) as conn:
        before = conn.execute(
            "SELECT status, content_attempt, attempt FROM assay.documents WHERE id = %s", (s.doc_a,)
        ).fetchone()
        assert before is not None
        try:
            conn.execute("DELETE FROM assay.vector_removals WHERE document_id = %s", (s.doc_a,))
            conn.execute("DELETE FROM assay.chunks WHERE document_id = %s", (s.doc_a,))
            # The content attempt's own vectors alone: nothing to remove.
            conn.execute(
                "UPDATE assay.documents SET status = 'ready', content_attempt = 2, attempt = 2 "
                "WHERE id = %s",
                (s.doc_a,),
            )
            _chunks(conn, s.tenant_a, s.doc_a, 2, 3)
            assert s.tenant_a not in _stale(db)
            # An earlier attempt's: listed, for a session with no tenant set (the lookup).
            _chunks(conn, s.tenant_a, s.doc_a, 1, 2)
            assert s.tenant_a in _stale(db)
            assert s.tenant_b not in _stale(db)
            # Not while the document is not ready.
            for status in ("processing", "needs_review", "failed"):
                conn.execute(
                    "UPDATE assay.documents SET status = %s WHERE id = %s", (status, s.doc_a)
                )
                assert s.tenant_a not in _stale(db), status
            conn.execute("UPDATE assay.documents SET status = 'ready' WHERE id = %s", (s.doc_a,))
            # And no longer once the removal is recorded.
            conn.execute(
                "INSERT INTO assay.vector_removals (tenant_id, document_id, attempt, vectors) "
                "VALUES (%s, %s, 1, 2)",
                (s.tenant_a, s.doc_a),
            )
            assert s.tenant_a not in _stale(db)
        finally:
            conn.execute("DELETE FROM assay.vector_removals WHERE document_id = %s", (s.doc_a,))
            conn.execute("DELETE FROM assay.chunks WHERE document_id = %s", (s.doc_a,))
            conn.execute(
                "UPDATE assay.documents SET status = %s, content_attempt = %s, attempt = %s "
                "WHERE id = %s",
                (before[0], before[1], before[2], s.doc_a),
            )


def test_the_lookup_answers_tenant_ids_and_nothing_else_and_only_the_tenant_role_may_ask(
    db: TestDb,
) -> None:
    with psycopg.connect(db.url) as conn:
        result, owner, definer, config = conn.execute(
            "SELECT pg_get_function_result(p.oid), r.rolname, p.prosecdef, p.proconfig::text "
            "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'pipeline' AND p.proname = 'stale_vector_tenants'"
        ).fetchone()  # type: ignore[misc]
        grantees = {
            r[0]
            for r in conn.execute(
                "SELECT grantee FROM information_schema.routine_privileges "
                "WHERE routine_schema = 'pipeline' AND routine_name = 'stale_vector_tenants'"
            )
        }
    assert (result, owner, definer) == ("SETOF uuid", "pipeline_lookup", True)
    assert config == '{"search_path=pg_catalog, pg_temp"}'
    assert grantees == {APP_TENANT, "pipeline_lookup"}
    for role in ("platform_reader", "platform_writer", "audit_writer", APP_WORKER, "tss"):
        with psycopg.connect(db.url) as conn:
            conn.execute(f"SET ROLE {role}")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("SELECT pipeline.stale_vector_tenants()")


def test_a_tenant_adds_and_reads_its_own_removals_and_changes_or_deletes_none(db: TestDb) -> None:
    s = db.seed
    row = "INSERT INTO assay.vector_removals (tenant_id, document_id, attempt, vectors) VALUES "
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(row + "(%s, %s, 7, 12)", (s.tenant_a, s.doc_a))
        assert conn.execute(
            "SELECT attempt, vectors, removed_at IS NOT NULL FROM assay.vector_removals "
            "WHERE document_id = %s AND attempt = 7",
            (s.doc_a,),
        ).fetchone() == (7, 12, True)
        # Once for an attempt.
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            conn.execute(row + "(%s, %s, 7, 12)", (s.tenant_a, s.doc_a))
        # Never another tenant's row, and never another tenant's document.
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            conn.execute(row + "(%s, %s, 1, 1)", (s.tenant_b, s.doc_b))
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            conn.execute(row + "(%s, %s, 1, 1)", (s.tenant_a, s.doc_b))
        for bad in ("(%s, %s, 0, 1)", "(%s, %s, 8, 0)"):
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(row + bad, (s.tenant_a, s.doc_a))
        for statement in (
            "UPDATE assay.vector_removals SET vectors = 1",
            "DELETE FROM assay.vector_removals",
        ):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement)
    with as_role(db, APP_TENANT, s.tenant_b) as conn:
        assert conn.execute("SELECT count(*) FROM assay.vector_removals").fetchone() == (0,)
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM assay.vector_removals WHERE document_id = %s", (s.doc_a,))


def test_the_removals_table_is_under_forced_row_level_security(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        assert conn.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE oid = 'assay.vector_removals'::regclass"
        ).fetchone() == (True, True)


# --- The migration as a whole --------------------------------------------------------------------

NEW_COLUMNS = {
    ("extracted_fields", "kind"),
    ("extracted_fields", "value_number"),
    ("extracted_fields", "value_date"),
    ("vector_removals", "tenant_id"),
    ("vector_removals", "document_id"),
    ("vector_removals", "attempt"),
    ("vector_removals", "vectors"),
    ("vector_removals", "removed_at"),
}


def test_migration_0031_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0030")
        before = state(name)
        _migrate(name, "0031")
        after = state(name)

        assert {row[:2] for row in set(after["shape"]) - set(before["shape"])} == NEW_COLUMNS
        assert set(before["shape"]) <= set(after["shape"])
        assert set(before["constraints"]) <= set(after["constraints"])
        assert {row[0] for row in set(after["constraints"]) - set(before["constraints"])} == {
            "ck_extracted_fields_kind",
            "ck_vector_removals_attempt",
            "ck_vector_removals_vectors",
            "fk_vector_removals_tenant_id_documents",
            "fk_vector_removals_tenant_id_tenants",
            "pk_vector_removals",
        }
        # One function more, three policies more, and no policy of the migration's own left.
        assert set(after["functions"]) - set(before["functions"]) == {
            ("pipeline", "stale_vector_tenants")
        }
        assert {row[:2] for row in set(after["policies"]) - set(before["policies"])} == {
            ("chunks", "pipeline_lookup_read"),
            ("vector_removals", "app_tenant_own_tenant"),
            ("vector_removals", "pipeline_lookup_read"),
        }
        assert set(before["policies"]) <= set(after["policies"])
        # What each role gained by column: the worker its two, the lookup role its seven.
        by_column = {
            row
            for row in set(after["columns"]) - set(before["columns"])
            if row[0] in (APP_WORKER, "pipeline_lookup")
        }
        assert by_column == {
            (APP_WORKER, "extracted_fields", "kind", "INSERT"),
            (APP_WORKER, "ai_usage", "duration_ms", "INSERT"),
            ("pipeline_lookup", "chunks", "tenant_id", "SELECT"),
            ("pipeline_lookup", "chunks", "document_id", "SELECT"),
            ("pipeline_lookup", "chunks", "attempt", "SELECT"),
            ("pipeline_lookup", "vector_removals", "tenant_id", "SELECT"),
            ("pipeline_lookup", "vector_removals", "document_id", "SELECT"),
            ("pipeline_lookup", "vector_removals", "attempt", "SELECT"),
            ("pipeline_lookup", "documents", "content_attempt", "SELECT"),
        }
        # On a table: the tenant role's read and insert of the new table, and nothing else.
        assert {
            row for row in set(after["tables"]) - set(before["tables"]) if row[0] != "migrator"
        } == {
            (APP_TENANT, "vector_removals", "INSERT"),
            (APP_TENANT, "vector_removals", "SELECT"),
        }
        assert {
            row
            for row in set(after["routines"]) - set(before["routines"])
            if row[0] not in ("migrator", "postgres")
        } == {
            (APP_TENANT, "stale_vector_tenants", "EXECUTE"),
            ("pipeline_lookup", "stale_vector_tenants", "EXECUTE"),
        }
        for key in ("members", "triggers", "pointer_guard", "view", "view_meta"):
            assert after[key] == before[key], key

        _migrate(name, "0030", down=True)
        assert state(name) == before
        _migrate(name, "0031")
        assert state(name) == after
    finally:
        _drop_database(name)
