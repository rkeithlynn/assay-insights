"""Migration 0014 (build step 6, second half, stage 3a): the worker's model, and what the
worker may write for steps 6 to 8. Tried as each role against a real PostgreSQL. Never only as
a superuser.

- `pipeline.worker_model()` answers with the selected ingest model of the grant's tenant, and
  with nothing unless that model is selected, available to the tenant, active and an ingest
  model. The worker still reads no catalog table.
- A model call's usage row is for that model only, with its job, operation and step named.
- `app_worker`, bound to one attempt of one document, may insert that attempt's parts,
  fields, signers, signing events and signature check, and nothing else's. It reads none.
- A failing insert's error names no value (the database's own log keeps errors).
- The fields object's version is a third pointer column, under the trigger of 0012.
- The master view counts the parts of a document's current content only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, APP_WORKER, PLATFORM_READER, PLATFORM_WRITER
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
from tests.unit.test_db_worker import _admin, _bind, _claim, _document, worker

pytestmark = requires_db

ROW_SECURITY = "row-level security"
PERMISSION = "permission denied"
# Not a model's ID: profiles that exist in no catalog but this module's.
PROFILE = "us.example.ingest-one-v1:0"
OTHER_PROFILE = "us.example.ingest-two-v1:0"
# Planted in every value of a failing insert: no error may carry it.
MARKER = "ZZ-MARKER-7f3a"
STAGE_3_TABLES = (
    "document_parts",
    "extracted_fields",
    "signers",
    "signing_events",
    "signature_check",
)


@pytest.fixture(scope="module")
def db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own, migrated and seeded like the session's: these tests
    give tenants models and documents parts, and other modules count the shared database's
    rows. (The session's is still asked for: it resets the server and creates the roles.)"""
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


def add_model(
    db: TestDb,
    profile: str,
    *,
    jobs: tuple[str, ...] = ("ingest", "query"),
    status: str = "active",
    price_in: str = "1.10",
    price_out: str = "5.50",
) -> uuid.UUID:
    model = uuid.uuid4()
    _admin(
        db,
        "INSERT INTO assay.ai_models (id, name, profile_id, jobs, price_in, price_out, status, "
        "strict_tools) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        model,
        f"Model {model}",
        f"{profile}-{model.hex[:8]}",
        list(jobs),
        price_in,
        price_out,
        status,
        # Migration 0022: a chat model's tool is marked strict here; an embedding model
        # is sent no tool.
        "embed" not in jobs,
    )
    return model


def choose(
    db: TestDb,
    tenant: uuid.UUID,
    model: uuid.UUID | None,
    *,
    available: tuple[str, ...] = ("ingest",),
) -> None:
    """The tenant's selected ingest model, and the jobs the model is available to it for."""
    _admin(db, "DELETE FROM assay.tenant_models WHERE tenant_id = %s", tenant)
    _admin(db, "UPDATE assay.tenants SET extraction_model = %s WHERE id = %s", model, tenant)
    if model is not None:
        for job in available:
            _admin(
                db,
                "INSERT INTO assay.tenant_models (tenant_id, model_id, job) VALUES (%s, %s, %s)",
                tenant,
                model,
                job,
            )


@dataclass(frozen=True)
class World:
    """Two processing documents in tenant A and one in tenant B; each tenant with its own
    selected ingest model, and a third model in the catalog that nobody selected."""

    a1: uuid.UUID
    a2: uuid.UUID
    b1: uuid.UUID
    model_a: uuid.UUID
    model_b: uuid.UUID
    unselected: uuid.UUID


@pytest.fixture
def world(db: TestDb) -> World:
    """Fresh documents and models for each test; earlier tests' grants end, so every worker
    slot is free."""
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE ended_at IS NULL")
    s = db.seed
    model_a, model_b = add_model(db, PROFILE), add_model(db, OTHER_PROFILE, price_in="3.30")
    choose(db, s.tenant_a, model_a)
    choose(db, s.tenant_b, model_b)
    return World(
        a1=_document(db, s.tenant_a, s.user_a, s.batch_a),
        a2=_document(db, s.tenant_a, s.user_a, s.batch_a, companion=False),
        b1=_document(db, s.tenant_b, s.user_b, s.batch_b),
        model_a=model_a,
        model_b=model_b,
        unselected=add_model(db, PROFILE),
    )


def bound(db: TestDb, conn: psycopg.Connection, document: uuid.UUID, tenant: uuid.UUID) -> None:
    token = _claim(db, tenant, document)
    assert token
    _bind(conn, document, 1, token)


def count(db: TestDb, table: str, document: uuid.UUID) -> int:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            f"SELECT count(*) FROM assay.{table} WHERE document_id = %s",  # nosec B608
            (document,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def model_of(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT model_id, profile_id, price_in, price_out FROM pipeline.worker_model()"
    ).fetchall()


# --- pipeline.worker_model() ---------------------------------------------------------------------


def test_the_worker_learns_its_tenants_selected_ingest_model(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        assert model_of(conn) == []  # not bound: no grant, no model
        bound(db, conn, world.a1, s.tenant_a)
        ((model, profile, price_in, price_out),) = model_of(conn)
    assert model == world.model_a
    assert profile.startswith(PROFILE)
    assert (price_in, price_out) == (Decimal("1.10"), Decimal("5.50"))

    # The model is the grant's tenant's, never another tenant's.
    with worker(db) as conn:
        bound(db, conn, world.b1, s.tenant_b)
        ((model, profile, price_in, _price_out),) = model_of(conn)
    assert model == world.model_b
    assert profile.startswith(OTHER_PROFILE) and price_in == Decimal("3.30")


@pytest.mark.parametrize(
    "case",
    ["not_selected", "not_available", "available_for_query_only", "not_active", "not_ingest"],
)
def test_there_is_no_model_unless_it_is_selected_available_active_and_for_ingest(
    db: TestDb, world: World, case: str
) -> None:
    """Each condition alone is enough to leave the worker with no model: there is no
    fallback."""
    s = db.seed
    if case == "not_selected":
        choose(db, s.tenant_a, None)
    elif case == "not_available":
        choose(db, s.tenant_a, world.model_a, available=())
    elif case == "available_for_query_only":
        choose(db, s.tenant_a, world.model_a, available=("query",))
    elif case == "not_active":
        # Since migration 0028 (owner, 2026-12-13) the database refuses the selection
        # itself: a tenant's row cannot name a model that is not active, so the worker
        # can never be asked about one.
        retired = add_model(db, PROFILE, status="retired")
        with pytest.raises(
            errors.ForeignKeyViolation, match="fk_tenants_extraction_model_selectable"
        ):
            choose(db, s.tenant_a, retired)
        # `choose` cleared the tenant's available models before it was refused, and the
        # selection is as it was: selected, and not available.
    else:
        choose(db, s.tenant_a, add_model(db, PROFILE, jobs=("query",)))
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        assert model_of(conn) == []
        # And with no model, no model call can be recorded.
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(MODEL_CALL, call(s.tenant_a, world.a1, world.model_a))
    assert count(db, "ai_usage", world.a1) == 0


def test_a_grant_that_ended_has_no_model(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        assert len(model_of(conn)) == 1
        _admin(
            db, "UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", world.a1
        )
        assert model_of(conn) == []


@pytest.mark.parametrize("table", ["ai_models", "tenant_models", "tenants"])
def test_the_worker_still_reads_no_catalog_table(db: TestDb, world: World, table: str) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        for statement in (f"SELECT * FROM assay.{table}", f"SELECT count(*) FROM assay.{table}"):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(statement)


@pytest.mark.parametrize("role", [APP_TENANT, PLATFORM_READER, PLATFORM_WRITER, "tss"])
def test_no_other_role_may_ask_for_a_workers_model(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM pipeline.worker_model()")


# --- A model call's usage row --------------------------------------------------------------------

MODEL_CALL = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, document_id, attempt, page_no, input_tokens, output_tokens, cost, request_id) "
    "VALUES (%s, %s, 'bedrock', %s, %s, 'profile', %s, %s, %s, 1, 120, 30, 0.000297, 'req-1')"
)


def call(
    tenant: uuid.UUID,
    document: uuid.UUID,
    model: uuid.UUID | None,
    *,
    job: str = "ingest",
    operation: str | None = "Converse",
    step: str | None = "split",
    attempt: int = 1,
) -> tuple[Any, ...]:
    return (tenant, job, operation, model, step, document, attempt)


def test_the_worker_records_a_call_to_its_tenants_selected_model(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(MODEL_CALL, call(s.tenant_a, world.a1, world.model_a))
        conn.execute(MODEL_CALL, call(s.tenant_a, world.a1, world.model_a, step="extract"))
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT service, job, operation, model_id, step, attempt, input_tokens, "
            "output_tokens, cost, at_estimated FROM assay.ai_usage WHERE document_id = %s "
            "ORDER BY step",
            (world.a1,),
        ).fetchall()
    assert rows == [
        (
            "bedrock",
            "ingest",
            "Converse",
            world.model_a,
            step,
            1,
            120,
            30,
            Decimal("0.000297"),
            False,
        )
        for step in ("extract", "split")
    ]


def test_a_model_call_is_for_the_selected_model_with_its_job_operation_and_step(
    db: TestDb, world: World
) -> None:
    """Each of these is one thing wrong with an otherwise good row, and row security refuses
    each. A check that passes on NULL would let the nameless ones through."""
    s, a1 = db.seed, world.a1
    with worker(db) as conn:
        bound(db, conn, a1, s.tenant_a)
        for name, values in (
            ("a catalog model nobody selected", call(s.tenant_a, a1, world.unselected)),
            ("the other tenant's selected model", call(s.tenant_a, a1, world.model_b)),
            ("a model that is in no catalog", call(s.tenant_a, a1, uuid.uuid4())),
            ("the query job", call(s.tenant_a, a1, world.model_a, job="query")),
            ("no operation", call(s.tenant_a, a1, world.model_a, operation=None)),
            ("no step", call(s.tenant_a, a1, world.model_a, step=None)),
            ("a sibling document", call(s.tenant_a, world.a2, world.model_a)),
            ("another tenant's document", call(s.tenant_b, world.b1, world.model_b)),
            ("another tenant's ID", call(s.tenant_b, a1, world.model_a)),
            ("a later attempt", call(s.tenant_a, a1, world.model_a, attempt=2)),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(MODEL_CALL, values)
            assert name
        # Leaving `service` out means Bedrock (the column's default): the same rule.
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(
                "INSERT INTO assay.ai_usage (tenant_id, job, model_id, document_id, attempt, "
                "input_tokens, output_tokens, cost) VALUES (%s, 'ingest', %s, %s, 1, 1, 1, 0)",
                (s.tenant_a, world.unselected, a1),
            )
    for document in (world.a1, world.a2, world.b1):
        assert count(db, "ai_usage", document) == 0


def test_a_textract_row_is_as_it_was_and_cannot_name_a_model(db: TestDb, world: World) -> None:
    s = db.seed
    textract = (
        "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, document_id, attempt, "
        "page_no, input_tokens, output_tokens, units, unit, unit_price, cost{column}) "
        "VALUES (%s, 'ingest', 'textract', 'DetectDocumentText', %s, 1, 1, 0, 0, 1, 'page', "
        "0.0015, 0.0015{value})"
    )
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(textract.format(column="", value=""), (s.tenant_a, world.a1))
        # The table's own rule (migration 0012): a Textract row names no model.
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                textract.format(column=", model_id", value=", %s"),
                (s.tenant_a, world.a1, world.model_a),
            )
        # A step is a short lower-case name, whoever writes it.
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                textract.format(column=", step", value=", %s"), (s.tenant_a, world.a1, "Text; --")
            )
    assert count(db, "ai_usage", world.a1) == 1


# --- Parts, fields, signers, signing events and the signature check ------------------------------

PART = (
    "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
    "end_page, form_type, method, confidence) "
    "VALUES (%s, %s, %s, %s, 1, 2, 'LoanApplication', 'model', 0.9)"
)
FIELD = (
    "INSERT INTO assay.extracted_fields (part_id, tenant_id, document_id, attempt, field, value, "
    "page_no, confidence, schema_version, model_version, grounded, text_layer_match, masked) "
    "VALUES (%s, %s, %s, %s, 'borrower_name', '\"A Borrower\"'::jsonb, 1, 0.95, '1', 'profile', "
    "true, 'same', false)"
)
SIGNER = (
    "INSERT INTO assay.signers (id, tenant_id, document_id, attempt, name, email, source) "
    "VALUES (%s, %s, %s, %s, 'A Signer', 'signer@example.test', 'audit_trail')"
)
EVENT = (
    "INSERT INTO assay.signing_events (signer_id, tenant_id, document_id, attempt, event, "
    "occurred_at, ip_address, auth_method) "
    "VALUES (%s, %s, %s, %s, 'signed', now(), '192.0.2.1', 'email')"
)
SIGNATURE = (
    "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, envelope_id, "
    "result, signatures) VALUES (%s, %s, %s, NULL, NULL, 'none', 0)"
)
# table -> (statement, whether its first value is an ID: the row's own, or its parent's)
STATEMENTS: dict[str, tuple[str, bool]] = {
    "document_parts": (PART, True),
    "extracted_fields": (FIELD, True),
    "signers": (SIGNER, True),
    "signing_events": (EVENT, True),
    "signature_check": (SIGNATURE, False),
}


def values(table: str, tenant: uuid.UUID, document: uuid.UUID, attempt: int = 1) -> tuple[Any, ...]:
    """A row for (tenant, document, attempt). Where the statement starts with an ID, a new
    one: row security is checked before a foreign key, so a refusal never depends on it."""
    _statement, has_id = STATEMENTS[table]
    return ((uuid.uuid4(),) if has_id else ()) + (tenant, document, attempt)


def test_the_worker_writes_its_own_attempts_rows(db: TestDb, world: World) -> None:
    s, a1 = db.seed, world.a1
    part, signer = uuid.uuid4(), uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, a1, 1))
        conn.execute(FIELD, (part, s.tenant_a, a1, 1))
        conn.execute(FIELD, (part, s.tenant_a, a1, 1))
        conn.execute(SIGNER, (signer, s.tenant_a, a1, 1))
        conn.execute(EVENT, (signer, s.tenant_a, a1, 1))
        # An event whose signer is not known is still an event.
        conn.execute(EVENT, (None, s.tenant_a, a1, 1))
        conn.execute(SIGNATURE, (s.tenant_a, a1, 1))
    assert [count(db, table, a1) for table in STAGE_3_TABLES] == [1, 2, 1, 2, 1]


@pytest.mark.parametrize("table", STAGE_3_TABLES)
def test_the_worker_writes_no_row_for_anything_but_its_bound_attempt(
    db: TestDb, world: World, table: str
) -> None:
    """Another document of its tenant, another tenant's document, another tenant's ID on its
    own document, and another attempt of its own document: each refused by row security."""
    s = db.seed
    statement, _has_id = STATEMENTS[table]
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for name, row in (
            ("a sibling document", values(table, s.tenant_a, world.a2)),
            ("another tenant's document", values(table, s.tenant_b, world.b1)),
            ("another tenant's ID", values(table, s.tenant_b, world.a1)),
            ("a later attempt", values(table, s.tenant_a, world.a1, 2)),
            ("an attempt that cannot be", values(table, s.tenant_a, world.a1, 7)),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(statement, row)
            assert name
    for document in (world.a1, world.a2, world.b1):
        assert count(db, table, document) == 0


@pytest.mark.parametrize("table", STAGE_3_TABLES)
def test_a_session_with_no_live_grant_writes_nothing(db: TestDb, world: World, table: str) -> None:
    s = db.seed
    statement, _has_id = STATEMENTS[table]
    with worker(db) as conn:
        # Never bound.
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(statement, values(table, s.tenant_a, world.a1))
        bound(db, conn, world.a1, s.tenant_a)
        _admin(
            db, "UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", world.a1
        )
        # Bound, and the grant ended while it was connected.
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(statement, values(table, s.tenant_a, world.a1))
        # "Process again" moved the document on: the old attempt's session writes nothing.
    with worker(db) as conn:
        bound(db, conn, world.a2, s.tenant_a)
        _admin(db, "UPDATE assay.documents SET attempt = 2 WHERE id = %s", world.a2)
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(statement, values(table, s.tenant_a, world.a2))
    assert count(db, table, world.a1) == 0 and count(db, table, world.a2) == 0


@pytest.mark.parametrize("table", STAGE_3_TABLES)
def test_the_worker_can_read_change_or_remove_no_row_of_the_five_tables(
    db: TestDb, world: World, table: str
) -> None:
    s = db.seed
    statement, _has_id = STATEMENTS[table]
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for attempt in (
            f"SELECT * FROM assay.{table}",
            f"SELECT count(*) FROM assay.{table}",
            f"UPDATE assay.{table} SET attempt = 1",
            f"DELETE FROM assay.{table}",
            f"TRUNCATE assay.{table}",
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(attempt)
        # Not even the ID of the row it is writing: it makes those itself.
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement + " RETURNING id", values(table, s.tenant_a, world.a1))
    assert count(db, table, world.a1) == 0


def test_the_worker_writes_no_companion_signer(db: TestDb, world: World) -> None:
    """Companion signers are the companion step's rows, read through `companion_attempt`: a
    worker that could write one could put a signer of its making among them."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(
                SIGNER.replace("'audit_trail'", "'companion'"),
                (uuid.uuid4(), s.tenant_a, world.a1, 1),
            )
    assert count(db, "signers", world.a1) == 0


def test_a_field_belongs_to_a_part_of_its_own_document_and_attempt(
    db: TestDb, world: World
) -> None:
    """The worker cannot read parts, so it cannot find another document's. If it had one's
    ID all the same, the foreign key refuses: a field can never sit under another document's
    form, nor under another attempt's."""
    s = db.seed
    siblings, earlier, signer = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _admin(db, PART, siblings, s.tenant_a, world.a2, 1)
    _admin(db, "UPDATE assay.documents SET attempt = 2 WHERE id = %s", world.a1)
    _admin(db, PART, earlier, s.tenant_a, world.a1, 1)
    _admin(db, SIGNER, signer, s.tenant_a, world.a1, 1)
    token = _claim(db, s.tenant_a, world.a1, attempt=2)
    assert token
    with worker(db) as conn:
        _bind(conn, world.a1, 2, token)
        for part in (siblings, earlier, uuid.uuid4()):
            with pytest.raises(errors.ForeignKeyViolation):
                conn.execute(FIELD, (part, s.tenant_a, world.a1, 2))
        # A signing event's signer, likewise.
        with pytest.raises(errors.ForeignKeyViolation):
            conn.execute(EVENT, (signer, s.tenant_a, world.a1, 2))
    assert count(db, "extracted_fields", world.a1) == 0
    assert count(db, "signing_events", world.a1) == 0


def test_one_signature_check_an_attempt_and_never_the_word_valid(db: TestDb, world: World) -> None:
    s = db.seed
    check = (
        "INSERT INTO assay.signature_check (tenant_id, document_id, attempt, intact, result, "
        "signatures) VALUES (%s, %s, 1, %s, %s, %s)"
    )
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for intact, result, signatures in (
            # Not one of the four results.
            (True, "valid", 1),
            (True, "trusted", 1),
            (True, "verified", 1),
            # `intact` must say what `result` says.
            (None, "not_modified", 1),
            (False, "not_modified", 1),
            (True, "modified", 1),
            (True, "none", 0),
            (False, "unchecked", 1),
            (None, "none", -1),
        ):
            with pytest.raises(errors.CheckViolation):
                conn.execute(check, (s.tenant_a, world.a1, intact, result, signatures))
        conn.execute(check, (s.tenant_a, world.a1, False, "modified", 2))
        with pytest.raises(errors.UniqueViolation):
            conn.execute(check, (s.tenant_a, world.a1, None, "unchecked", 1))
    assert count(db, "signature_check", world.a1) == 1


def test_a_fields_text_layer_flag_is_one_of_two_words(db: TestDb, world: World) -> None:
    s = db.seed
    part = uuid.uuid4()
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(PART, (part, s.tenant_a, world.a1, 1))
        with pytest.raises(errors.CheckViolation):
            conn.execute(FIELD.replace("'same'", "'differs'"), (part, s.tenant_a, world.a1, 1))
        for flag in ("'same'", "'absent'", "NULL"):
            conn.execute(FIELD.replace("'same'", flag), (part, s.tenant_a, world.a1, 1))
    assert count(db, "extracted_fields", world.a1) == 3


# --- What a refused insert says ------------------------------------------------------------------


def error_text(exc: psycopg.Error) -> str:
    """Everything of an error that PostgreSQL would also write to its own log."""
    diag = exc.diag
    parts = (
        str(exc),
        diag.message_primary,
        diag.message_detail,
        diag.message_hint,
        diag.context,
        diag.internal_query,
    )
    return "\n".join(part for part in parts if part)


def test_a_refused_insert_names_no_value(db: TestDb, world: World) -> None:
    """The cluster's log keeps every error (BUILD_SPEC.md section 14, question B). A value a
    model returned could reach that log through an error that quotes it, so each way an
    insert of the worker's can fail on these tables is tried with a marker in every value,
    and the error must not carry it. (Row security is forced on each table, which is why
    PostgreSQL leaves the row out of a failed check's and a duplicate key's detail.)

    Not covered here, on purpose: a value that is not of its column's type (an address that is
    not an address, a date that is not a date) is quoted in the message itself. Such values
    are checked and typed in code before they are sent; that is stage 3b's own test."""
    s, a1 = db.seed, world.a1
    part = uuid.uuid4()
    marked = f"'{MARKER}'"
    field = FIELD.replace("'borrower_name'", marked).replace(
        "'\"A Borrower\"'::jsonb", f"'\"{MARKER}\"'::jsonb"
    )
    part_row = PART.replace("'LoanApplication'", marked)
    signer = SIGNER.replace("'A Signer'", marked).replace("'signer@example.test'", marked)
    failures: list[tuple[str, type[psycopg.Error], str, tuple[Any, ...]]] = [
        # A check: a confidence out of range.
        ("check", errors.CheckViolation, field.replace("0.95", "7"), (part, s.tenant_a, a1, 1)),
        # A missing value.
        (
            "not null",
            errors.NotNullViolation,
            field.replace("'1', 'profile'", "NULL, 'profile'"),
            (part, s.tenant_a, a1, 1),
        ),
        # A foreign key: no such part.
        ("foreign key", errors.ForeignKeyViolation, field, (uuid.uuid4(), s.tenant_a, a1, 1)),
        # A duplicate key: the same part twice.
        ("duplicate", errors.UniqueViolation, part_row, (part, s.tenant_a, a1, 1)),
        # Row security: another attempt.
        ("row security", errors.InsufficientPrivilege, signer, (uuid.uuid4(), s.tenant_a, a1, 2)),
        # A method that is not one of the two.
        (
            "enumeration",
            errors.CheckViolation,
            part_row.replace("'model'", marked),
            (uuid.uuid4(), s.tenant_a, a1, 1),
        ),
        # Text where a number belongs is the one kind left out (see above); a number out of
        # range names only the type.
        (
            "out of range",
            errors.NumericValueOutOfRange,
            field.replace("1, 0.95", "99999999999, 0.95"),
            (part, s.tenant_a, a1, 1),
        ),
    ]
    seen = []
    with worker(db) as conn:
        bound(db, conn, a1, s.tenant_a)
        conn.execute(part_row, (part, s.tenant_a, a1, 1))
        for name, expected, statement, row in failures:
            with pytest.raises(expected) as refused:
                conn.execute(statement, row)
            text = error_text(refused.value)
            assert MARKER not in text, (name, text)
            seen.append(name)
    assert len(seen) == len(failures)


# --- The fields object's version -----------------------------------------------------------------


def pointer(db: TestDb, document: uuid.UUID) -> tuple[Any, ...]:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            "SELECT content_attempt, text_version_id, fields_version_id FROM assay.documents "
            "WHERE id = %s",
            (document,),
        ).fetchone()
    assert row is not None
    return tuple(row)


def test_the_fields_version_is_set_with_the_content_pointer_for_the_bound_attempt(
    db: TestDb, world: World
) -> None:
    s, a1 = db.seed, world.a1
    with worker(db) as conn:
        bound(db, conn, a1, s.tenant_a)
        # Alone, while the content is not this attempt's: refused.
        with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
            conn.execute("UPDATE assay.documents SET fields_version_id = 'f' WHERE id = %s", (a1,))
        for attempt, text, fields in ((2, "v", "f"), (None, "v", "f"), (1, "", "f"), (1, "v", "")):
            with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
                conn.execute(
                    "UPDATE assay.documents SET content_attempt = %s, text_version_id = %s, "
                    "fields_version_id = %s WHERE id = %s",
                    (attempt, text, fields, a1),
                )
        assert pointer(db, a1) == (None, None, None)
        conn.execute(
            "UPDATE assay.documents SET content_attempt = 1, text_version_id = 'v', "
            "fields_version_id = 'f' WHERE id = %s",
            (a1,),
        )
        assert pointer(db, a1) == (1, "v", "f")
        # The content is this attempt's now: the fields version may move, never to nothing
        # written as an empty string.
        conn.execute("UPDATE assay.documents SET fields_version_id = 'f2' WHERE id = %s", (a1,))
        with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
            conn.execute("UPDATE assay.documents SET fields_version_id = '' WHERE id = %s", (a1,))
        assert pointer(db, a1) == (1, "v", "f2")
        # It reads the one new column, and still neither of the other two.
        assert conn.execute("SELECT fields_version_id FROM assay.documents").fetchall() == [("f2",)]
        for column in ("content_attempt", "text_version_id"):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(f"SELECT {column} FROM assay.documents")


def test_stage_2s_statement_no_longer_moves_the_pointer_without_a_fields_version(
    db: TestDb, world: World
) -> None:
    """Until stage 3b the text step moved the pointer with this statement, and migration
    0014 let the fields version stay empty for it. Since stage 3b `extract` moves the pointer
    with all three, and migration 0015's guard requires the fields version as it requires
    the text version (owner, 2026-11-29): the old statement is refused."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match="bound attempt"):
            conn.execute(
                "UPDATE assay.documents SET content_attempt = 1, text_version_id = 'v' "
                "WHERE id = %s",
                (world.a1,),
            )
    assert pointer(db, world.a1) == (None, None, None)


def test_the_worker_sets_no_other_documents_fields_version(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        for other in (world.a2, world.b1):
            changed = conn.execute(
                "UPDATE assay.documents SET content_attempt = 1, text_version_id = 'v', "
                "fields_version_id = 'f' WHERE id = %s RETURNING id",
                (other,),
            ).fetchall()
            assert changed == []  # row security shows it no such row
            assert pointer(db, other) == (None, None, None)


def test_the_guard_still_holds_only_the_worker(db: TestDb, world: World) -> None:
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(
            "UPDATE assay.documents SET content_attempt = NULL, fields_version_id = '' "
            "WHERE id = %s",
            (world.a1,),
        )


# --- The master view -----------------------------------------------------------------------------


def part_count(db: TestDb, document: uuid.UUID) -> int:
    with as_role(db, PLATFORM_READER) as conn:
        row = conn.execute(
            "SELECT part_count FROM platform.platform_ingestion_v WHERE document_id = %s",
            (document,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_the_master_view_counts_the_parts_of_the_current_content_only(
    db: TestDb, world: World
) -> None:
    s, a1 = db.seed, world.a1
    for attempt, parts in ((1, 2), (2, 1), (3, 4)):
        for _ in range(parts):
            _admin(db, PART, uuid.uuid4(), s.tenant_a, a1, attempt)
    # No content yet (an attempt in progress has written parts, and nothing points at them).
    assert part_count(db, a1) == 0
    for attempt, parts in ((1, 2), (2, 1), (3, 4)):
        _admin(db, "UPDATE assay.documents SET content_attempt = %s WHERE id = %s", attempt, a1)
        assert part_count(db, a1) == parts
    # The other documents are not counted with it.
    assert part_count(db, world.a2) == 0 and part_count(db, world.b1) == 0


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER])
@pytest.mark.parametrize("table", STAGE_3_TABLES)
def test_no_master_role_reads_a_form_a_field_or_a_signer(db: TestDb, role: str, table: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT * FROM assay.{table}")


def test_no_platform_view_shows_a_field_a_form_type_or_a_signer(db: TestDb) -> None:
    """Master views show counts only (owner's decision 10). No view in schema `platform` has
    a column of the five tables' content, and the view owner can read none of it."""
    content = {
        "extracted_fields": {"field", "value", "page_no", "confidence", "grounded", "masked"},
        "document_parts": {"form_type", "start_page", "end_page", "method", "confidence"},
        "signers": {"name", "email", "phone", "location", "signed_at"},
        "signing_events": {"event", "occurred_at", "ip_address", "auth_method"},
        "signature_check": {"intact", "envelope_id", "result", "signatures"},
    }
    with psycopg.connect(db.url) as conn:
        readable = conn.execute(
            "SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'assay' "
            "AND c.relname = ANY(%s) AND a.attnum > 0 AND NOT a.attisdropped "
            "AND has_column_privilege('platform_view_owner', c.oid, a.attname, 'SELECT')",
            (list(content),),
        ).fetchall()
    found: dict[str, set[str]] = {}
    for table, column in readable:
        found.setdefault(table, set()).add(column)
    # What the part count needs, and nothing of any other table.
    assert found == {"document_parts": {"tenant_id", "document_id", "attempt"}}
    for table, columns in content.items():
        assert not (found.get(table, set()) & columns), table


# --- The migration itself ------------------------------------------------------------------------


def test_migration_0014_goes_down_and_up_again_cleanly() -> None:
    def state(name: str) -> dict[str, list[tuple[object, ...]]]:
        queries = {
            "functions": "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid = p.pronamespace WHERE n.nspname IN ('pipeline', 'assay') ORDER BY 1, 2",
            "policies": "SELECT tablename, policyname, cmd, permissive FROM pg_policies "
            "WHERE schemaname = 'assay' ORDER BY 1, 2",
            "columns": "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges WHERE table_schema IN ('assay', "
            "'platform') AND grantee IN ('app_worker', 'app_tenant', 'pipeline_lookup', "
            "'platform_reader', 'platform_view_owner', 'platform_writer') ORDER BY 1, 2, 3, 4",
            "shape": "SELECT table_name, column_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'assay' ORDER BY 1, 2",
            "constraints": "SELECT conname FROM pg_constraint c JOIN pg_namespace n "
            "ON n.oid = c.connamespace WHERE n.nspname = 'assay' ORDER BY 1",
            "indexes": "SELECT indexname FROM pg_indexes WHERE schemaname = 'assay' ORDER BY 1",
            "triggers": "SELECT tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t "
            "WHERE NOT tgisinternal ORDER BY 1",
            "guard": "SELECT pg_get_functiondef("
            "'assay.worker_content_pointer_guard()'::regprocedure)",
            "view": "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'platform' AND table_name = 'platform_ingestion_v' "
            "ORDER BY ordinal_position",
            "view_meta": "SELECT c.relowner::regrole::text, c.relacl::text, c.reloptions::text "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'platform' AND c.relname = 'platform_ingestion_v'",
            "view_text": "SELECT pg_get_viewdef('platform.platform_ingestion_v'::regclass)",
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
        _migrate(name, "0013")
        before = state(name)
        _migrate(name, "0014")
        after = state(name)

        assert set(after["functions"]) - set(before["functions"]) == {("pipeline", "worker_model")}
        assert set(before["functions"]) <= set(after["functions"])
        # Seven policies more, and none less: the worker's insert policy on each of the five
        # tables, the restrictive one on its usage rows, and the lookup owner's read of
        # `tenant_models`.
        assert set(before["policies"]) <= set(after["policies"])
        assert set(after["policies"]) - set(before["policies"]) == {
            *(
                (table, "app_worker_bound_insert", "INSERT", "PERMISSIVE")
                for table in STAGE_3_TABLES
            ),
            ("ai_usage", "app_worker_model_rows", "INSERT", "RESTRICTIVE"),
            ("tenant_models", "pipeline_lookup_read", "SELECT", "PERMISSIVE"),
        }
        gained = set(after["columns"]) - set(before["columns"])
        assert set(before["columns"]) <= set(after["columns"])
        worker_gained = {row[1:] for row in gained if row[0] == APP_WORKER}
        assert {row for row in worker_gained if row[2] != "INSERT"} == {
            ("documents", "fields_version_id", "SELECT"),
            ("documents", "fields_version_id", "UPDATE"),
        }
        assert {row[0] for row in worker_gained if row[2] == "INSERT"} == {
            *STAGE_3_TABLES,
            "ai_usage",
        }
        assert {row[1] for row in worker_gained if row[0] == "ai_usage"} == {"model_id", "step"}
        assert {row[1:] for row in gained if row[0] == "pipeline_lookup"} == {
            ("tenants", "extraction_model", "SELECT"),
            *(("tenant_models", column, "SELECT") for column in ("tenant_id", "model_id", "job")),
            *(
                ("ai_models", column, "SELECT")
                for column in ("id", "profile_id", "price_in", "price_out", "jobs", "status")
            ),
        }
        assert {row[1:] for row in gained if row[0] == "platform_view_owner"} == {
            ("documents", "content_attempt", "SELECT"),
            ("document_parts", "attempt", "SELECT"),
        }
        # No master role gained a column of any table, and the view is the same view: its
        # columns, owner, grants and options as before; only what it counts changed.
        assert {row for row in gained if row[0] in (PLATFORM_READER, PLATFORM_WRITER)} == set()
        assert after["view"] == before["view"]
        assert after["view_meta"] == before["view_meta"]
        assert "security_barrier=true" in str(after["view_meta"])
        assert after["view_text"] != before["view_text"]
        assert "content_attempt" in str(after["view_text"])
        # Row security is still enabled and forced on every table that had it.
        assert after["forced"] == before["forced"]
        forced = {row[0]: row[1:] for row in after["forced"]}
        for table in (*STAGE_3_TABLES, "ai_usage", "documents", "tenant_models", "tenants"):
            assert forced[table] == (True, True), table
        assert set(before["triggers"]) != set(after["triggers"])
        assert "fields_version_id" in str(after["triggers"])
        assert "fields_version_id" in str(after["guard"])

        _migrate(name, "0013", down=True)
        assert state(name) == before
        _migrate(name, "0014")
        assert state(name) == after
    finally:
        _drop_database(name)
