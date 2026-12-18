"""Migration 0026: document types (owner, 2026-12-07; head 2 of the demo).

Against a real PostgreSQL 17, signed in as each role itself. The tenant role reads, adds and
changes its own types and deletes nothing; a type's code never changes; the platform's never
list is refused by the database; another tenant's types are invisible and cannot be assigned;
the worker reads only its bound document's type, through its lookup.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import errors

from assay_db import models
from assay_db.roles import APP_TENANT
from assay_schemas import doctypes
from tests.unit.pgtest import TestDb, _conninfo, as_role, requires_db
from tests.unit.test_db_worker import _admin, _bind, _claim, _document, worker

pytestmark = requires_db

MIGRATION = importlib.import_module("assay_db.migrations.versions.0026_document_types")


def test_the_ceiling_is_one_list_in_code_in_the_model_and_in_the_migration() -> None:
    assert models.DOCUMENT_TYPE_IGNORABLE == doctypes.IGNORABLE == MIGRATION.IGNORABLE
    assert not set(doctypes.IGNORABLE) & set(doctypes.NEVER_IGNORED)
    # The owner's never list (BUILD_SPEC.md section 14), and a missing required field.
    for reason in (
        "signature_modified",
        "envelope_ids_disagree",
        "signers_disagree",
        "no_text",
        "pages_unread",
        "validation_failed",
        "extraction_incomplete",
        "page_text_truncated",
        doctypes.REQUIRED_FIELD_MISSING,
    ):
        assert reason in doctypes.NEVER_IGNORED
    assert models.DOCUMENT_FIELD_KINDS == doctypes.FIELD_KINDS == MIGRATION.KINDS


@contextmanager
def committed(db: TestDb, tenant: uuid.UUID) -> Iterator[psycopg.Connection]:
    """A transaction as app_tenant in `tenant` that commits (as_role rolls back)."""
    with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
        yield conn


def _type(conn: psycopg.Connection, tenant: uuid.UUID, code: str = "LOAN") -> uuid.UUID:
    row = conn.execute(
        "INSERT INTO assay.document_types (tenant_id, code, title, title_hints) "
        "VALUES (%s, %s, 'Loan packet', ARRAY['loan packet']) RETURNING id",
        (tenant, code),
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row[0]))


def _clear(db: TestDb) -> None:
    for table in reversed(MIGRATION.TABLES):
        _admin(db, f"DELETE FROM assay.{table}")


def test_a_tenant_makes_and_changes_its_types_and_deletes_nothing(db: TestDb) -> None:
    _clear(db)
    s = db.seed
    with committed(db, s.tenant_a) as conn:
        type_id = _type(conn, s.tenant_a)
        conn.execute(
            "UPDATE assay.document_types SET title = 'Loan file', status = 'retired' WHERE id = %s",
            (type_id,),
        )
        conn.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, required, "
            "position) VALUES (%s, %s, 'Loan amount', 'amount', true, 0)",
            (s.tenant_a, type_id),
        )
    for table in MIGRATION.TABLES:
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege),
        ):
            conn.execute(f"DELETE FROM assay.{table}")
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("UPDATE assay.document_types SET code = 'OTHER' WHERE id = %s", (type_id,))
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(
            "UPDATE assay.document_types SET tenant_id = %s WHERE id = %s", (s.tenant_b, type_id)
        )


EXPECTED_UPDATE_COLUMNS = {
    "document_types": {"title", "title_hints", "status", "updated_at"},
    "document_type_fields": {"retired_at"},
    "document_type_reasons": {"retired_at"},
    "document_type_assignments": {"type_id", "assigned_by", "assigned_at"},
}


def test_the_tenant_role_updates_only_these_columns_and_never_a_code(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT table_name, privilege_type, column_name "
            "FROM information_schema.column_privileges "
            "WHERE grantee = %s AND table_schema = 'assay' AND table_name = ANY(%s)",
            (APP_TENANT, list(MIGRATION.TABLES)),
        ).fetchall()
        table_level = conn.execute(
            "SELECT table_name, privilege_type FROM information_schema.table_privileges "
            "WHERE grantee = %s AND table_schema = 'assay' AND table_name = ANY(%s)",
            (APP_TENANT, list(MIGRATION.TABLES)),
        ).fetchall()
    for table in MIGRATION.TABLES:
        updatable = {c for t, p, c in rows if t == table and p == "UPDATE"}
        assert updatable == EXPECTED_UPDATE_COLUMNS[table], table
        assert {p for t, p in table_level if t == table} == {"SELECT", "INSERT"}, table
    for table, never in (
        ("document_types", "code"),
        ("document_type_fields", "name"),
        ("document_type_fields", "kind"),
        ("document_type_fields", "required"),
        ("document_type_reasons", "reason"),
        ("document_type_assignments", "document_id"),
    ):
        assert never not in EXPECTED_UPDATE_COLUMNS[table]
        assert (table, "UPDATE", never) not in set(rows)
        assert (table, "UPDATE", "tenant_id") not in set(rows)


@pytest.mark.parametrize("reason", doctypes.NEVER_IGNORED)
def test_a_reason_that_is_never_ignored_cannot_be_stored(db: TestDb, reason: str) -> None:
    _clear(db)
    s = db.seed
    with committed(db, s.tenant_a) as conn:
        type_id = _type(conn, s.tenant_a)
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason) "
            "VALUES (%s, %s, %s)",
            (s.tenant_a, type_id, reason),
        )


@pytest.mark.parametrize("reason", doctypes.IGNORABLE)
def test_each_ignorable_reason_can_be_stored(db: TestDb, reason: str) -> None:
    _clear(db)
    s = db.seed
    with committed(db, s.tenant_a) as conn:
        type_id = _type(conn, s.tenant_a)
        conn.execute(
            "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason) "
            "VALUES (%s, %s, %s)",
            (s.tenant_a, type_id, reason),
        )


def test_another_tenants_types_are_invisible_and_cannot_be_assigned(db: TestDb) -> None:
    _clear(db)
    s = db.seed
    with committed(db, s.tenant_b) as conn:
        b_type = _type(conn, s.tenant_b)
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        for table in MIGRATION.TABLES:
            assert conn.execute(f"SELECT count(*) FROM assay.{table}").fetchone() == (0,)
    # The composite key refuses a type of another tenant; the policy refuses the row itself.
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO assay.document_type_assignments (tenant_id, document_id, type_id) "
            "VALUES (%s, %s, %s)",
            (s.tenant_a, s.doc_a, b_type),
        )
    with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, position) "
            "VALUES (%s, %s, 'x', 'text', 0)",
            (s.tenant_b, b_type),
        )


def test_the_worker_reads_its_bound_documents_type_and_nothing_else(db: TestDb) -> None:
    _clear(db)
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    s = db.seed
    mine = _document(db, s.tenant_a, s.user_a, s.batch_a)
    other = _document(db, s.tenant_a, s.user_a, s.batch_a)
    with committed(db, s.tenant_a) as conn:
        type_id = _type(conn, s.tenant_a)
        other_type = _type(conn, s.tenant_a, "OTHER")
        for name, required, position in (("Loan amount", True, 1), ("Borrower", True, 0)):
            conn.execute(
                "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, "
                "required, position) VALUES (%s, %s, %s, 'text', %s, %s)",
                (s.tenant_a, type_id, name, required, position),
            )
        conn.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, required, "
            "position, retired_at) VALUES (%s, %s, 'Gone', 'text', true, 2, now())",
            (s.tenant_a, type_id),
        )
        conn.execute(
            "INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, position) "
            "VALUES (%s, %s, 'Optional', 'text', 3)",
            (s.tenant_a, type_id),
        )
        conn.execute(
            "INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason) "
            "VALUES (%s, %s, 'low_split_confidence')",
            (s.tenant_a, type_id),
        )
        for doc, kind in ((mine, type_id), (other, other_type)):
            conn.execute(
                "INSERT INTO assay.document_type_assignments (tenant_id, document_id, type_id) "
                "VALUES (%s, %s, %s)",
                (s.tenant_a, doc, kind),
            )
    token = _claim(db, s.tenant_a, mine)
    assert token is not None
    with worker(db) as conn:
        assert conn.execute("SELECT * FROM pipeline.worker_document_type()").fetchall() == []
        _bind(conn, mine, 1, token)
        assert conn.execute("SELECT * FROM pipeline.worker_document_type()").fetchall() == [
            (type_id, ["Borrower", "Loan amount"], ["low_split_confidence"])
        ]
        for table in MIGRATION.TABLES:
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(f"SELECT 1 FROM assay.{table}")
    # A retired type is no type.
    _admin(db, "UPDATE assay.document_types SET status = 'retired' WHERE id = %s", type_id)
    with worker(db) as conn:
        _bind(conn, mine, 1, token)
        assert conn.execute("SELECT * FROM pipeline.worker_document_type()").fetchall() == []
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    _clear(db)
    # The shared database's later tests count documents: these two go again.
    for table in ("worker_grants", "document_events", "batch_files"):
        _admin(db, f"DELETE FROM assay.{table} WHERE document_id IN (%s, %s)", mine, other)
    _admin(db, "DELETE FROM assay.documents WHERE id IN (%s, %s)", mine, other)


def test_matching_by_name_is_code_only() -> None:
    stored = frozenset({"loan_amount", "title", "Account holder"})
    assert doctypes.missing(["Loan amount", "Account holder", "Borrower"], stored) == ["Borrower"]
    assert doctypes.matches("account holder", "Primary account holder")
    assert not doctypes.matches("", "anything")
    assert doctypes.ignored(
        {"low_split_confidence", "no_text", "ungrounded_value"},
        ("low_split_confidence", "no_text"),
    ) == {"low_split_confidence"}
    assert doctypes.suggestion_score(["loan packet"], "Loan packet", ["01-loan-packet-x.pdf"]) == 2
    assert doctypes.suggestion_score(["receipt"], "Payment receipt", ["01-loan-packet.pdf"]) == 0
