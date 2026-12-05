"""Migration 0019: the signature stamps on the pages, and the envelope stamp (owner,
2026-12-01 and 2026-12-02). Tried as each role against a real PostgreSQL. Never only as a
superuser.

- `app_worker`, bound to one attempt of one document, may insert that attempt's
  `signature_stamps` rows and nothing else's, and reads none (G1).
- `app_tenant` reads its own tenant's rows and writes none (G2).
- No other role reads the table, and no view in schema `platform` has a row, a name, a time or
  an ID. The master step view gains one count, `stamps`, for a `signers` event (G3).
- **A stamp is never a signer.** `signers` and its sources are untouched (D1): a worker's
  signer row is still the audit trail's alone.
- What each kind of stamp may hold is checked by the database, and a failing insert's error
  names no value.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.models import SIGNER_SOURCES, SignatureStamp, Signer
from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    AUDIT_WRITER,
    PIPELINE_LOOKUP,
    PLATFORM_READER,
    PLATFORM_WRITER,
    TSS,
)
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    _seed,
    as_role,
    requires_db,
)
from tests.unit.test_db_stage4a import state
from tests.unit.test_db_worker import _admin, worker
from tests.unit.test_db_worker_stage3 import PERMISSION, ROW_SECURITY, World, bound, count
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

# Planted in a failing insert: no error may carry it.
MARKER = "ZZ-MARKER-19c4"
NAME = "Jane Testperson"
WRITTEN = "Nov 2, 2026 09:05 EST"
AT = dt.datetime(2026, 11, 2, 14, 5, tzinfo=dt.UTC)
ENVELOPE = "0f0e0d0c-0000-4000-8000-00000000abcd"

SIGNATURE = (
    "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
    "platform, name, time_written, stamp_time, char_start, char_end, word_start, word_end, "
    "text_layer_match, signer_id, comparison) "
    "VALUES (%s, %s, %s, %s, 'signature', 'acrobat_sign', %s, %s, %s, 40, 78, 7, 12, %s, %s, %s)"
)
ENVELOPE_STAMP = (
    "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
    "envelope_id, char_start, char_end, comparison) "
    "VALUES (%s, %s, %s, %s, 'envelope_id', %s, 0, 49, %s)"
)
SIGNER = (
    "INSERT INTO assay.signers (id, tenant_id, document_id, attempt, source, name, signed_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s)"
)


@pytest.fixture(scope="module")
def db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own, migrated and seeded like the session's: these tests
    add stamps and signers, and other modules count the shared database's rows."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        first = _bootstrap_as_master(name)
        _migrate(name)
        url = _conninfo(name)
        yield TestDb(
            name=name,
            url=url,
            seed=_seed(url),
            roles_after_failed_attempt=db.roles_after_failed_attempt,
            first_bootstrap=first,
        )
    finally:
        _drop_database(name)


def signature(
    tenant: uuid.UUID,
    document: uuid.UUID,
    *,
    attempt: int = 1,
    page: int = 1,
    name: str | None = NAME,
    written: str | None = WRITTEN,
    at: dt.datetime | None = AT,
    layer: str | None = None,
    signer: uuid.UUID | None = None,
    comparison: str | None = None,
) -> tuple[Any, ...]:
    return (tenant, document, attempt, page, name, written, at, layer, signer, comparison)


def envelope(
    tenant: uuid.UUID,
    document: uuid.UUID,
    *,
    attempt: int = 1,
    page: int = 1,
    identifier: str | None = ENVELOPE,
    comparison: str | None = None,
) -> tuple[Any, ...]:
    return (tenant, document, attempt, page, identifier, comparison)


# --- The worker: its own attempt's rows, and no others -------------------------------------------


def test_the_worker_writes_its_attempts_stamps_and_no_others(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(SIGNATURE, signature(s.tenant_a, world.a1))
        conn.execute(SIGNATURE, signature(s.tenant_a, world.a1, page=2, at=None))
        conn.execute(ENVELOPE_STAMP, envelope(s.tenant_a, world.a1))
        for statement, other in (
            (SIGNATURE, signature(s.tenant_a, world.a2)),
            (SIGNATURE, signature(s.tenant_b, world.b1)),
            (SIGNATURE, signature(s.tenant_a, world.a1, attempt=2)),
            # Its own document under another tenant's ID.
            (SIGNATURE, signature(s.tenant_b, world.a1)),
            (ENVELOPE_STAMP, envelope(s.tenant_a, world.a2)),
            (ENVELOPE_STAMP, envelope(s.tenant_b, world.b1)),
            (ENVELOPE_STAMP, envelope(s.tenant_a, world.a1, attempt=2)),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(statement, other)
    assert count(db, "signature_stamps", world.a1) == 3
    assert count(db, "signature_stamps", world.a2) == 0
    assert count(db, "signature_stamps", world.b1) == 0
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT attempt, page_no, kind, platform, name, time_written, stamp_time, "
            "envelope_id, char_start, char_end, word_start, word_end, text_layer_match, "
            "signer_id, comparison FROM assay.signature_stamps WHERE document_id = %s "
            "ORDER BY kind DESC, page_no",
            (world.a1,),
        ).fetchall()
    assert rows == [
        (1, 1, "signature", "acrobat_sign", NAME, WRITTEN, AT, None, 40, 78, 7, 12) + (None,) * 3,
        # A time whose zone is not read: kept as the page writes it, with no instant.
        (1, 2, "signature", "acrobat_sign", NAME, WRITTEN, None, None, 40, 78, 7, 12) + (None,) * 3,
        (1, 1, "envelope_id", None, None, None, None, ENVELOPE, 0, 49, None, None) + (None,) * 3,
    ]


def test_an_unbound_worker_writes_no_stamp(db: TestDb, world: World) -> None:
    with worker(db) as conn, pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
        conn.execute(SIGNATURE, signature(db.seed.tenant_a, world.a1))
    assert count(db, "signature_stamps", world.a1) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT count(*) FROM assay.signature_stamps",
        "SELECT name FROM assay.signature_stamps",
        "SELECT envelope_id FROM assay.signature_stamps",
        "UPDATE assay.signature_stamps SET name = 'Someone Else'",
        "UPDATE assay.signature_stamps SET comparison = 'agrees'",
        "DELETE FROM assay.signature_stamps",
        # Not even the row's own ID is the worker's to choose.
        "INSERT INTO assay.signature_stamps (id, tenant_id, document_id, attempt, page_no, kind, "
        "envelope_id, char_start, char_end) VALUES (gen_random_uuid(), gen_random_uuid(), "
        "gen_random_uuid(), 1, 1, 'envelope_id', 'ISOLATION-TEST', 0, 1)",
    ],
)
def test_the_worker_cannot_read_change_or_delete_a_stamp(
    db: TestDb, world: World, statement: str
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        conn.execute(SIGNATURE, signature(db.seed.tenant_a, world.a1))
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


# --- A tenant's role reads; nobody else does -----------------------------------------------------


def test_a_tenants_role_reads_its_own_stamps_and_writes_none(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(SIGNATURE, signature(s.tenant_a, world.a1))
    with worker(db) as conn:
        bound(db, conn, world.b1, s.tenant_b)
        conn.execute(SIGNATURE, signature(s.tenant_b, world.b1, name="Other Tenant's Signer"))
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        seen = conn.execute("SELECT DISTINCT tenant_id FROM assay.signature_stamps").fetchall()
        assert seen == [(s.tenant_a,)]
        assert conn.execute(
            "SELECT count(*) FROM assay.signature_stamps WHERE document_id = %s", (world.b1,)
        ).fetchone() == (0,)
        names = conn.execute("SELECT name FROM assay.signature_stamps").fetchall()
        assert ("Other Tenant's Signer",) not in names and (NAME,) in names
    with as_role(db, APP_TENANT) as conn:
        # No tenant set: no row.
        assert conn.execute("SELECT count(*) FROM assay.signature_stamps").fetchone() == (0,)
    for statement, params in (
        (SIGNATURE, signature(s.tenant_a, world.a1, page=7)),
        ("UPDATE assay.signature_stamps SET name = 'x' WHERE document_id = %s", (world.a1,)),
        ("DELETE FROM assay.signature_stamps WHERE document_id = %s", (world.a1,)),
    ):
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege, match=PERMISSION),
        ):
            conn.execute(statement, params)
    assert count(db, "signature_stamps", world.a1) == 1


@pytest.mark.parametrize(
    "role", [PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER, PIPELINE_LOOKUP]
)
def test_no_other_role_reads_stamps_and_no_master_view_has_them(db: TestDb, role: str) -> None:
    if role != PIPELINE_LOOKUP:  # the lookup role cannot sign in at all
        with (
            as_role(db, role) as conn,
            pytest.raises(errors.InsufficientPrivilege, match=PERMISSION),
        ):
            conn.execute("SELECT count(*) FROM assay.signature_stamps")
    with psycopg.connect(db.url) as conn:
        granted = conn.execute(
            "SELECT privilege_type FROM information_schema.table_privileges "
            "WHERE table_schema = 'assay' AND table_name = 'signature_stamps' AND grantee = %s",
            (role,),
        ).fetchall()
        columns = conn.execute(
            "SELECT privilege_type FROM information_schema.column_privileges "
            "WHERE table_schema = 'assay' AND table_name = 'signature_stamps' AND grantee = %s",
            (role,),
        ).fetchall()
        views = conn.execute(
            "SELECT viewname, definition FROM pg_views WHERE schemaname = 'platform'"
        ).fetchall()
    assert granted == [] and columns == []
    assert views
    for name, definition in views:
        # No view reads the table. (The step view's `stamps` column is a count that a
        # `signers` event holds; it reads `document_events`.)
        assert "signature_stamps" not in definition, name
        assert "time_written" not in definition and "stamp_time" not in definition, name


# --- A stamp is never a signer (D1) --------------------------------------------------------------


def test_a_stamp_is_no_source_of_a_signer(db: TestDb, world: World) -> None:
    """`signers` and its sources are as they were: a worker's signer is the audit trail's,
    and no source is a stamp's."""
    assert set(SIGNER_SOURCES) == {"audit_trail", "companion"}
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for source in ("page_stamp", "stamp", "signature_stamp"):
            # Refused before any check is looked at: the worker's policy admits the audit
            # trail's source alone.
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(SIGNER, (uuid.uuid4(), s.tenant_a, world.a1, 1, source, NAME, AT))
    # And no role may store one: the table's own check knows no such source.
    for source in ("page_stamp", "stamp"):
        with pytest.raises(errors.CheckViolation):
            _admin(
                db,
                "INSERT INTO assay.signers (tenant_id, document_id, attempt, source, name) "
                "VALUES (%s, %s, 1, %s, %s)",
                s.tenant_a,
                world.a1,
                source,
                NAME,
            )
    assert count(db, "signers", world.a1) == 0


def test_a_stamp_row_has_no_column_a_signer_or_a_signing_event_reads() -> None:
    """The models themselves: a stamp's time is in `signature_stamps` alone, and a signer has
    no column for a stamp."""
    stamp = {column.name for column in SignatureStamp.__table__.columns}
    assert stamp == {
        "id",
        "tenant_id",
        "document_id",
        "attempt",
        "page_no",
        "kind",
        "platform",
        "name",
        "time_written",
        "stamp_time",
        "envelope_id",
        "char_start",
        "char_end",
        "word_start",
        "word_end",
        "text_layer_match",
        "signer_id",
        "comparison",
    }
    signer = {column.name for column in Signer.__table__.columns}
    assert not {name for name in signer if "stamp" in name}


def test_a_stamp_points_only_at_a_signer_of_its_own_document_and_attempt(
    db: TestDb, world: World
) -> None:
    s = db.seed
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a2, s.tenant_a)
        conn.execute(SIGNER, (theirs, s.tenant_a, world.a2, 1, "audit_trail", NAME, AT))
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(SIGNER, (mine, s.tenant_a, world.a1, 1, "audit_trail", NAME, AT))
        conn.execute(SIGNATURE, signature(s.tenant_a, world.a1, signer=mine, comparison="agrees"))
        # Another document's signer, and a signer that does not exist.
        for other in (theirs, uuid.uuid4()):
            with pytest.raises(errors.ForeignKeyViolation) as refused:
                conn.execute(
                    SIGNATURE,
                    signature(s.tenant_a, world.a1, signer=other, comparison="agrees"),
                )
            assert NAME not in str(refused.value) and str(other) not in str(refused.value)
    assert count(db, "signature_stamps", world.a1) == 1


# --- What a stamp row may hold -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statement", "values"),
    [
        # A signature stamp: a name and the time as written, each of bounded length.
        (SIGNATURE, {"name": None}),
        (SIGNATURE, {"name": ""}),
        (SIGNATURE, {"name": MARKER + "x" * 80}),
        (SIGNATURE, {"written": None}),
        (SIGNATURE, {"written": MARKER + "9" * 64}),
        # Its comparison is one of the four a signature stamp can have.
        (SIGNATURE, {"comparison": "envelope"}),
        (SIGNATURE, {"comparison": MARKER}),
        (SIGNATURE, {"layer": MARKER}),
        (SIGNATURE, {"page": 0}),
        # A stamp that was matched to no signer points at none: `who` has no signer.
        (SIGNATURE, {"signer": "a signer", "comparison": "who"}),
        (SIGNATURE, {"signer": "a signer", "comparison": None}),
        # An envelope stamp: an identifier of letters, digits and hyphens, and nothing more.
        (ENVELOPE_STAMP, {"identifier": None}),
        (ENVELOPE_STAMP, {"identifier": "short"}),
        (ENVELOPE_STAMP, {"identifier": MARKER + " with spaces"}),
        (ENVELOPE_STAMP, {"identifier": "A" * 101}),
        (ENVELOPE_STAMP, {"comparison": "who"}),
        (ENVELOPE_STAMP, {"comparison": "when"}),
        (ENVELOPE_STAMP, {"comparison": "not_comparable"}),
    ],
)
def test_a_stamp_row_that_cannot_be_is_refused_and_its_error_names_no_value(
    db: TestDb, world: World, statement: str, values: dict[str, Any]
) -> None:
    s = db.seed
    signer = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(SIGNER, (signer, s.tenant_a, world.a1, 1, "audit_trail", NAME, AT))
        if values.get("signer") == "a signer":
            values = values | {"signer": signer}
        make = signature if statement is SIGNATURE else envelope
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(statement, make(s.tenant_a, world.a1, **values))
    # The database's own log keeps errors (question B of stage 3): none may quote a value.
    error = refused.value
    assert MARKER not in str(error) and NAME not in str(error) and WRITTEN not in str(error)
    assert error.diag.message_detail is None or MARKER not in error.diag.message_detail
    assert count(db, "signature_stamps", world.a1) == 0


@pytest.mark.parametrize(
    "statement",
    [
        # A signature stamp with an envelope ID, and an envelope stamp with a name, a time, a
        # platform or a signer: each kind holds its own values only.
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "platform, name, time_written, envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, "
        "'signature', 'acrobat_sign', 'Jane Testperson', 'Nov 2, 2026 09:05 EST', "
        "'0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "name, envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, 'envelope_id', "
        "'Jane Testperson', '0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "stamp_time, envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, 'envelope_id', "
        "now(), '0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "platform, envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, 'envelope_id', "
        "'acrobat_sign', '0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5)",
        # A signature stamp with no platform; a platform that is not one that is read; a kind
        # that is neither.
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "name, time_written, char_start, char_end) VALUES (%s, %s, 1, 1, 'signature', "
        "'Jane Testperson', 'Nov 2, 2026 09:05 EST', 0, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "platform, name, time_written, char_start, char_end) VALUES (%s, %s, 1, 1, 'signature', "
        "'docusign', 'Jane Testperson', 'Nov 2, 2026 09:05 EST', 0, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, 'signer', "
        "'0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5)",
        # A slice of no characters, and half a word range.
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "envelope_id, char_start, char_end) VALUES (%s, %s, 1, 1, 'envelope_id', "
        "'0f0e0d0c-0000-4000-8000-00000000abcd', 5, 5)",
        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, page_no, kind, "
        "envelope_id, char_start, char_end, word_start) VALUES (%s, %s, 1, 1, 'envelope_id', "
        "'0f0e0d0c-0000-4000-8000-00000000abcd', 0, 5, 3)",
    ],
)
def test_each_kind_of_stamp_holds_its_own_values_only(
    db: TestDb, world: World, statement: str
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.CheckViolation):
            conn.execute(statement, (s.tenant_a, world.a1))
    assert count(db, "signature_stamps", world.a1) == 0


@pytest.mark.parametrize("comparison", [None, "agrees", "who", "when", "not_comparable"])
def test_a_signature_stamp_takes_each_of_its_comparisons(
    db: TestDb, world: World, comparison: str | None
) -> None:
    s = db.seed
    signer = uuid.uuid4()
    matched = comparison in ("agrees", "when", "not_comparable")
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(SIGNER, (signer, s.tenant_a, world.a1, 1, "audit_trail", NAME, AT))
        conn.execute(
            SIGNATURE,
            signature(
                s.tenant_a,
                world.a1,
                signer=signer if matched else None,
                comparison=comparison,
                layer="same" if matched else "absent",
            ),
        )
        conn.execute(
            ENVELOPE_STAMP,
            envelope(s.tenant_a, world.a1, comparison="agrees" if matched else "envelope"),
        )
    assert count(db, "signature_stamps", world.a1) == 2


# --- The master step view ------------------------------------------------------------------------


def test_the_master_view_shows_a_signers_events_count_of_stamps_and_nothing_else(
    db: TestDb, world: World
) -> None:
    s = db.seed
    for step, values in (
        (
            "signers",
            {
                "signers": 1,
                "signing_events": 1,
                "stamps": 3,
                "stamp_pages": 2,
                "stamps_who_disagree": 1,
                "envelope_stamps": 2,
                "review": ["signers_disagree"],
                "note": MARKER,
                "name": NAME,
            },
        ),
        # `stamps` is a signers event's column only.
        ("extract", {"stamps": 9, "fields": 4}),
        # Only a plain whole number is shown.
        ("signers", {"stamps": "many"}),
        ("signers", {"stamps": -1}),
        ("signers", {"stamps": [NAME]}),
        # An event from before stamps were read has no count.
        ("signers", {"signers": 1, "signing_events": 1}),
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
            "SELECT step, stamps, signers, review_reasons FROM platform.ingestion_events_v "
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
        ("signers", 3, 1, 1),
        ("extract", None, None, None),
        ("signers", None, None, None),
        ("signers", None, None, None),
        ("signers", None, None, None),
        ("signers", None, 1, None),
    ]
    assert columns[-3:] == ["chunks", "stamps", "signature_why"]
    assert "detail" not in columns
    # Counts only: no name, no note, and none of the event's other counts of stamps.
    assert MARKER not in str(everything) and NAME not in str(everything)
    assert not {name for name in columns if name.startswith("stamp_") or "envelope" in name}


# --- The migration -------------------------------------------------------------------------------


def test_migration_0019_gains_exactly_what_was_approved_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0018")
        before = state(name)
        _migrate(name, "0019")
        after = state(name)

        # No function, no routine grant, no trigger, no role and no membership changes.
        for same in ("functions", "routines", "triggers", "members", "pointer_guard"):
            assert after[same] == before[same], same

        # G1: the worker's seventeen insert columns of `signature_stamps`. Not `id`.
        gained = set(after["columns"]) - set(before["columns"])
        assert set(before["columns"]) <= set(after["columns"])
        assert {row[1:] for row in gained if row[0] == APP_WORKER} == {
            ("signature_stamps", column, "INSERT")
            for column in (
                "tenant_id",
                "document_id",
                "attempt",
                "page_no",
                "kind",
                "platform",
                "name",
                "time_written",
                "stamp_time",
                "envelope_id",
                "char_start",
                "char_end",
                "word_start",
                "word_end",
                "text_layer_match",
                "signer_id",
                "comparison",
            )
        }
        # G3: the master reader's one new column of its step view.
        assert {row[1:] for row in gained if row[0] == PLATFORM_READER} == {
            ("ingestion_events_v", "stamps", "SELECT")
        }
        # G2: `app_tenant` reads the new table, and gains nothing else anywhere.
        tenant_gained = {row[1:] for row in gained if row[0] == APP_TENANT}
        assert {row[0] for row in tenant_gained} == {"signature_stamps"}
        assert {row[2] for row in tenant_gained} == {"SELECT"}
        others = {
            row
            for row in gained
            if row[0] not in (APP_WORKER, PLATFORM_READER, APP_TENANT, "migrator", "postgres")
            # The view's owner holds its own view's columns, as it does every column's.
            and not (row[0] == "platform_view_owner" and row[1] == "ingestion_events_v")
        }
        assert others == set()
        # Nothing new on `signers`, for anyone (D1).
        assert not [row for row in gained if row[1] in ("signers", "signing_events")]
        gained_tables = set(after["tables"]) - set(before["tables"])
        assert {row for row in gained_tables if row[0] == APP_TENANT} == {
            (APP_TENANT, "signature_stamps", "SELECT")
        }
        assert not [
            row
            for row in gained_tables
            if row[0]
            in (APP_WORKER, PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER, PIPELINE_LOOKUP)
        ]

        # Policies: two on the new table. Every other policy is word for word what it was,
        # the worker's signer policy among them.
        def named(
            snapshot: dict[str, list[tuple[object, ...]]],
        ) -> dict[tuple[object, object], Any]:
            return {(row[0], row[1]): row for row in snapshot["policies"]}

        was, now = named(before), named(after)
        assert set(now) - set(was) == {
            ("signature_stamps", "app_tenant_own_tenant"),
            ("signature_stamps", "app_worker_bound_insert"),
        }
        assert now[("signature_stamps", "app_tenant_own_tenant")][2] == "SELECT"
        assert now[("signature_stamps", "app_worker_bound_insert")][2] == "INSERT"
        assert {key for key in was if was[key] != now[key]} == set()

        # One table more, with forced row-level security like every tenant table.
        assert set(after["forced"]) - set(before["forced"]) == {("signature_stamps", True, True)}
        # Every constraint that was there is as it was: the sources of a signer among them.
        assert set(before["constraints"]) <= set(after["constraints"])
        new_constraints = {row[0] for row in set(after["constraints"]) - set(before["constraints"])}
        assert all("signature_stamps" in str(name_) for name_ in new_constraints)
        assert set(before["shape"]) <= set(after["shape"])
        assert {row[0] for row in set(after["shape"]) - set(before["shape"])} == {
            "signature_stamps"
        }
        # The view: the same columns in the same order, and one more at the end. Same owner,
        # same grants, same options.
        assert after["view"][:-1] == before["view"]
        assert after["view"][-1] == ("stamps", "integer")
        assert after["view_meta"] == before["view_meta"]

        # Down again: exactly as it was at 0018. And up again: exactly as at 0019.
        _migrate(name, "0018", down=True)
        assert state(name) == before
        _migrate(name, "0019")
        assert state(name) == after
    finally:
        _drop_database(name)
