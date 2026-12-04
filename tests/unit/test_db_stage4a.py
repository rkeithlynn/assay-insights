"""Migration 0016 (build step 6, second half, stage 4a): the embedding model, the `chunks`
table and the worker's final status. Tried as each role against a real PostgreSQL. Never only
as a superuser.

- `pipeline.worker_embed_model()` answers a bound worker session with the catalog's one active
  embedding model, and with nothing unless exactly one is active. The worker still reads no
  catalog table. The model has the job `embed` alone, and can be in no tenant's list.
- An embedding call's usage row is for that model only, under the step `embed`. A row of
  either job that names the other's model is refused.
- `app_worker`, bound to one attempt of one document, may insert that attempt's `chunks` rows
  and nothing else's, and reads none. `app_tenant` reads its own tenant's and writes none: a
  chunk row is what a search hit will be checked against, so only a bound worker writes one.
- A worker may set `ready` or `needs_review` only with the content pointer at its bound
  attempt. Every other role, and every other status, is left alone.
- `pages.search_tsv` stays empty: the worker is granted nothing on it (owner's decision 4).
- The master step view shows an `embed` event's counts, as numbers, and nothing else of it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from psycopg import errors

from assay_db.models import Chunk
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
from tests.unit.test_db_worker import _admin, _bind, _claim, worker
from tests.unit.test_db_worker_stage3 import (
    PERMISSION,
    PROFILE,
    ROW_SECURITY,
    World,
    add_model,
    bound,
    count,
)
from tests.unit.test_db_worker_stage3 import world as world

pytestmark = requires_db

FUNCTION = "pipeline.worker_embed_model()"
# Not a model's ID: an embedding model that exists in no catalog but this module's.
EMBED = "example.embed-one-v1:0"
FINAL_STATUS = "final status"
# Planted in a failing insert: no error may carry it.
MARKER = "ZZ-MARKER-4a7c"
DIGEST = "ab" * 32


@pytest.fixture(scope="module")
def db(db: TestDb) -> Iterator[TestDb]:
    """A database of this module's own, migrated and seeded like the session's: these tests
    add models and chunks, and other modules count the shared database's rows."""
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


def add_embed_model(
    db: TestDb, *, status: str = "active", price_in: str = "0.02", name: str = EMBED
) -> uuid.UUID:
    return add_model(db, name, jobs=("embed",), status=status, price_in=price_in, price_out="0")


@pytest.fixture
def embed(db: TestDb) -> uuid.UUID:
    """Exactly one active embedding model: whatever earlier tests left is retired first."""
    _admin(db, "UPDATE assay.ai_models SET status = 'retired' WHERE 'embed' = ANY (jobs)")
    return add_embed_model(db)


def embed_model_of(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(
        "SELECT model_id, bedrock_model_id, price_in FROM pipeline.worker_embed_model()"
    ).fetchall()


# --- pipeline.worker_embed_model() ---------------------------------------------------------------


def test_the_worker_learns_the_platforms_embedding_model(
    db: TestDb, world: World, embed: uuid.UUID
) -> None:
    s = db.seed
    with worker(db) as conn:
        assert embed_model_of(conn) == []  # not bound: no grant, no model
        bound(db, conn, world.a1, s.tenant_a)
        ((model, bedrock_model_id, price_in),) = embed_model_of(conn)
    assert model == embed
    assert bedrock_model_id.startswith(EMBED) and not bedrock_model_id.startswith("us.")
    assert price_in == Decimal("0.02")
    # The platform's, not a tenant's: another tenant's worker gets the very same model.
    with worker(db) as conn:
        bound(db, conn, world.b1, s.tenant_b)
        ((other, _, _),) = embed_model_of(conn)
    assert other == embed


@pytest.mark.parametrize("case", ["none", "not_active", "two_active", "an_ingest_model_only"])
def test_there_is_no_embedding_model_unless_exactly_one_is_active(
    db: TestDb, world: World, embed: uuid.UUID, case: str
) -> None:
    """No fallback, and no choosing between two: either would be a guess about which model
    filled the tenants' vector indexes."""
    if case == "two_active":
        add_embed_model(db, name="example.embed-two-v1:0")
    else:
        _admin(db, "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", embed)
    if case == "an_ingest_model_only":
        add_model(db, PROFILE, jobs=("ingest",))
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        assert embed_model_of(conn) == []
        # And with no embedding model, no embedding call can be recorded.
        with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
            conn.execute(EMBED_CALL, call(db.seed.tenant_a, world.a1, embed))
    assert count(db, "ai_usage", world.a1) == 0


def test_a_grant_that_ended_has_no_embedding_model(
    db: TestDb, world: World, embed: uuid.UUID
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        assert len(embed_model_of(conn)) == 1
        _admin(
            db, "UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", world.a1
        )
        assert embed_model_of(conn) == []


@pytest.mark.parametrize("role", [APP_TENANT, PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER])
def test_no_other_role_may_ask_for_the_embedding_model(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM pipeline.worker_embed_model()")


def test_the_function_is_a_locked_down_security_definer_of_the_lookup_role(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            "SELECT p.proowner::regrole::text, p.prosecdef, p.proconfig::text, p.provolatile "
            "FROM pg_proc p WHERE p.oid = %s::regprocedure",
            (FUNCTION,),
        ).fetchone()
    assert row == (PIPELINE_LOOKUP, True, '{"search_path=pg_catalog, pg_temp"}', "s")


def test_the_worker_still_reads_no_catalog_table(
    db: TestDb, world: World, embed: uuid.UUID
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        for table in ("ai_models", "tenant_models"):
            with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
                conn.execute(f"SELECT count(*) FROM assay.{table}")  # nosec B608


def test_an_embedding_model_is_that_alone_and_is_in_no_tenants_list(
    db: TestDb, embed: uuid.UUID
) -> None:
    """The model embeds and does nothing else, and it is the platform's: `tenant_models` has
    no job `embed`, so no tenant can be given it and none can select it."""
    for jobs in (["embed", "ingest"], ["embed", "query"], ["ingest", "embed", "query"]):
        with (
            psycopg.connect(db.url) as conn,
            pytest.raises(errors.CheckViolation, match="ck_ai_models_embed_alone"),
        ):
            conn.execute(
                "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, "
                "status, strict_tools) VALUES ('Both', %s, %s, 1, 1, 'active', false)",
                (f"example.both-{uuid.uuid4().hex[:8]}", jobs),
            )
    with (
        psycopg.connect(db.url) as conn,
        pytest.raises(errors.CheckViolation, match="ck_tenant_models_job"),
    ):
        conn.execute(
            "INSERT INTO assay.tenant_models (tenant_id, model_id, job) VALUES (%s, %s, 'embed')",
            (db.seed.tenant_a, embed),
        )
    with (
        psycopg.connect(db.url) as conn,
        pytest.raises(errors.CheckViolation, match="ck_ai_models_jobs"),
    ):
        conn.execute(
            "INSERT INTO assay.ai_models (name, profile_id, jobs, price_in, price_out, status, "
            "strict_tools) VALUES ('Other', 'example.other-job', ARRAY['translate'], 1, 1, "
            "'active', true)"
        )


# --- An embedding call's usage row ---------------------------------------------------------------

EMBED_CALL = (
    "INSERT INTO assay.ai_usage (tenant_id, job, service, operation, model_id, model_version, "
    "step, document_id, attempt, page_no, input_tokens, output_tokens, cost, request_id) "
    "VALUES (%s, %s, 'bedrock', %s, %s, 'model', %s, %s, %s, 1, 310, 0, 0.000007, 'req-e')"
)


def call(
    tenant: uuid.UUID,
    document: uuid.UUID,
    model: uuid.UUID | None,
    *,
    job: str = "embed",
    operation: str | None = "InvokeModel",
    step: str | None = "embed",
    attempt: int = 1,
) -> tuple[Any, ...]:
    return (tenant, job, operation, model, step, document, attempt)


def test_the_worker_records_an_embedding_call_for_the_embedding_model(
    db: TestDb, world: World, embed: uuid.UUID
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(EMBED_CALL, call(s.tenant_a, world.a1, embed))
        # Its tenant's ingest model is recorded as before, beside it.
        conn.execute(
            EMBED_CALL,
            call(
                s.tenant_a,
                world.a1,
                world.model_a,
                job="ingest",
                operation="Converse",
                step="split",
            ),
        )
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT service, job, operation, model_id, step, attempt, input_tokens, "
            "output_tokens, cost, at_estimated FROM assay.ai_usage WHERE document_id = %s "
            "ORDER BY job",
            (world.a1,),
        ).fetchall()
    assert rows == [
        ("bedrock", "embed", "InvokeModel", embed, "embed", 1, 310, 0, Decimal("0.000007"), False),
        (
            "bedrock",
            "ingest",
            "Converse",
            world.model_a,
            "split",
            1,
            310,
            0,
            Decimal("0.000007"),
            False,
        ),
    ]


@pytest.mark.parametrize(
    "case",
    [
        "a_model_in_no_catalog",
        "its_tenants_ingest_model_as_an_embedding",
        "the_embedding_model_as_an_ingest_call",
        "another_step",
        "no_step",
        "no_operation",
        "no_model",
        "another_attempt",
        "its_tenants_other_document",
        "the_other_tenants_document",
    ],
)
def test_an_embedding_row_is_for_the_embedding_model_the_embed_step_and_its_own_attempt(
    db: TestDb, world: World, embed: uuid.UUID, case: str
) -> None:
    s = db.seed
    rows = {
        "a_model_in_no_catalog": None,  # a foreign key would refuse it too: see below
        "its_tenants_ingest_model_as_an_embedding": call(s.tenant_a, world.a1, world.model_a),
        "the_embedding_model_as_an_ingest_call": call(
            s.tenant_a, world.a1, embed, job="ingest", operation="Converse", step="split"
        ),
        "another_step": call(s.tenant_a, world.a1, embed, step="extract"),
        "no_step": call(s.tenant_a, world.a1, embed, step=None),
        "no_operation": call(s.tenant_a, world.a1, embed, operation=None),
        "no_model": call(s.tenant_a, world.a1, None),
        "another_attempt": call(s.tenant_a, world.a1, embed, attempt=2),
        "its_tenants_other_document": call(s.tenant_a, world.a2, embed),
        "the_other_tenants_document": call(s.tenant_b, world.b1, embed),
    }
    row = rows[case]
    if row is None:
        # Another embedding model, in the catalog and not active: row security names no such
        # model as the platform's, whatever the foreign key thinks of it.
        row = call(s.tenant_a, world.a1, add_embed_model(db, status="retired"))
    refusal = (errors.InsufficientPrivilege, errors.CheckViolation)
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(refusal) as refused:
            conn.execute(EMBED_CALL, row)
    if case != "no_model":
        # A Bedrock row with no model is refused by the table's own shape before any policy.
        assert ROW_SECURITY in str(refused.value)
    for document in (world.a1, world.a2, world.b1):
        assert count(db, "ai_usage", document) == 0


# --- chunks ------------------------------------------------------------------------------------

CHUNK = (
    "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, char_start, "
    "char_end, word_start, word_end, text_sha256, chunking) "
    "VALUES (%s, %s, %s, %s, 1, 0, 1200, 0, 180, %s, 1)"
)


def chunk(
    tenant: uuid.UUID,
    document: uuid.UUID,
    *,
    attempt: int = 1,
    number: int = 0,
    digest: str = DIGEST,
) -> tuple[Any, ...]:
    return (tenant, document, attempt, number, digest)


def test_the_worker_writes_its_attempts_chunks_and_no_others(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(CHUNK, chunk(s.tenant_a, world.a1))
        conn.execute(CHUNK, chunk(s.tenant_a, world.a1, number=1))
        for other in (
            chunk(s.tenant_a, world.a2),
            chunk(s.tenant_b, world.b1),
            chunk(s.tenant_a, world.a1, attempt=2),
            # Its own document under another tenant's ID.
            chunk(s.tenant_b, world.a1),
        ):
            with pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
                conn.execute(CHUNK, other)
    assert count(db, "chunks", world.a1) == 2
    assert count(db, "chunks", world.a2) == count(db, "chunks", world.b1) == 0
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT attempt, chunk_no, page_no, char_start, char_end, word_start, word_end, "
            "text_sha256, chunking FROM assay.chunks WHERE document_id = %s ORDER BY chunk_no",
            (world.a1,),
        ).fetchall()
    assert rows == [(1, 0, 1, 0, 1200, 0, 180, DIGEST, 1), (1, 1, 1, 0, 1200, 0, 180, DIGEST, 1)]


def test_an_unbound_worker_writes_no_chunk(db: TestDb, world: World) -> None:
    with worker(db) as conn, pytest.raises(errors.InsufficientPrivilege, match=ROW_SECURITY):
        conn.execute(CHUNK, chunk(db.seed.tenant_a, world.a1))
    assert count(db, "chunks", world.a1) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT count(*) FROM assay.chunks",
        "SELECT text_sha256 FROM assay.chunks",
        "UPDATE assay.chunks SET text_sha256 = repeat('0', 64)",
        "DELETE FROM assay.chunks",
        "INSERT INTO assay.chunks (id, tenant_id, document_id, attempt, chunk_no, page_no, "
        "char_start, char_end, text_sha256, chunking) "
        "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 1, 0, 1, 0, 1, "
        "repeat('0', 64), 1)",
    ],
)
def test_the_worker_cannot_read_change_or_delete_a_chunk(
    db: TestDb, world: World, statement: str
) -> None:
    """Insert-only, by column: not even the row's own ID is the worker's to choose."""
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        conn.execute(CHUNK, chunk(db.seed.tenant_a, world.a1))
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(statement)


def test_a_tenants_role_reads_its_own_chunks_and_writes_none(db: TestDb, world: World) -> None:
    """Only a bound worker session writes a chunk row: it is what a search hit is checked
    against. The API and the pipeline's functions, which sign in as `app_tenant`, read."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(CHUNK, chunk(s.tenant_a, world.a1))
    with worker(db) as conn:
        bound(db, conn, world.b1, s.tenant_b)
        conn.execute(CHUNK, chunk(s.tenant_b, world.b1))
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        seen = conn.execute("SELECT DISTINCT tenant_id FROM assay.chunks").fetchall()
        assert seen == [(s.tenant_a,)]
        assert conn.execute(
            "SELECT count(*) FROM assay.chunks WHERE document_id = %s", (world.b1,)
        ).fetchone() == (0,)
    with as_role(db, APP_TENANT) as conn:
        # No tenant set: no row.
        assert conn.execute("SELECT count(*) FROM assay.chunks").fetchone() == (0,)
    for statement, params in (
        (CHUNK, chunk(s.tenant_a, world.a1, number=7)),
        ("UPDATE assay.chunks SET chunking = 2 WHERE document_id = %s", (world.a1,)),
        ("DELETE FROM assay.chunks WHERE document_id = %s", (world.a1,)),
    ):
        with (
            as_role(db, APP_TENANT, s.tenant_a) as conn,
            pytest.raises(errors.InsufficientPrivilege, match=PERMISSION),
        ):
            conn.execute(statement, params)
    assert count(db, "chunks", world.a1) == 1


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER])
def test_no_other_role_reads_chunks_and_no_master_view_has_them(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
        conn.execute("SELECT count(*) FROM assay.chunks")
    with psycopg.connect(db.url) as conn:
        views = conn.execute(
            "SELECT viewname, definition FROM pg_views WHERE schemaname = 'platform'"
        ).fetchall()
    assert views
    for name, definition in views:
        # No view reads the table. (The step view's `chunks` column is a count that an
        # `embed` event holds; it reads `document_events`.)
        assert "assay.chunks" not in definition and " chunks " not in definition, name
        assert "text_sha256" not in definition, name
        assert "search_tsv" not in definition, name


def test_a_chunk_row_holds_numbers_and_a_digest_and_no_text() -> None:
    """The model itself: nothing a page's words could be put in."""
    columns = {column.name: column.type.python_type for column in Chunk.__table__.columns}
    assert columns == {
        "id": uuid.UUID,
        "tenant_id": uuid.UUID,
        "document_id": uuid.UUID,
        "attempt": int,
        "chunk_no": int,
        "page_no": int,
        "char_start": int,
        "char_end": int,
        "word_start": int,
        "word_end": int,
        "text_sha256": str,
        "chunking": int,
    }


@pytest.mark.parametrize(
    "values",
    [
        "1, 0, 0, 0, 5, 0, 1, %s, 1",  # page 0
        "1, 0, 1, 5, 5, 0, 1, %s, 1",  # no characters
        "1, 0, 1, 0, 5, 3, 1, %s, 1",  # words backwards
        "1, 0, 1, 0, 5, 0, NULL, %s, 1",  # half a word range
        "1, 0, 1, 0, 5, 0, 1, %s, 0",  # no chunking version
        "1, -1, 1, 0, 5, 0, 1, %s, 1",  # a chunk before the first
    ],
)
def test_a_chunk_row_that_cannot_be_is_refused_and_its_error_names_no_value(
    db: TestDb, world: World, values: str
) -> None:
    s = db.seed
    statement = (
        "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, page_no, "
        f"char_start, char_end, word_start, word_end, text_sha256, chunking) "
        f"VALUES (%s, %s, {values})"  # nosec B608
    )
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.CheckViolation) as refused:
            conn.execute(statement, (s.tenant_a, world.a1, DIGEST))
        # A digest that is not one, carrying a marker: the error may not quote it (the
        # database's own log keeps errors; question B of stage 3).
        with pytest.raises(errors.CheckViolation) as not_a_digest:
            conn.execute(CHUNK, chunk(s.tenant_a, world.a1, digest=MARKER))
    for error in (refused.value, not_a_digest.value):
        assert MARKER not in str(error) and DIGEST not in str(error)
        assert error.diag.message_detail is None or MARKER not in error.diag.message_detail
    assert count(db, "chunks", world.a1) == 0


def test_a_chunk_number_is_used_once_an_attempt(db: TestDb, world: World) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(CHUNK, chunk(s.tenant_a, world.a1))
        with pytest.raises(errors.UniqueViolation) as twice:
            conn.execute(CHUNK, chunk(s.tenant_a, world.a1, digest="cd" * 32))
    assert "cd" * 32 not in str(twice.value)
    assert count(db, "chunks", world.a1) == 1


# --- pages.search_tsv stays empty ----------------------------------------------------------------


def test_the_worker_is_granted_nothing_on_search_tsv(db: TestDb, world: World) -> None:
    """Owner's decision 4 (2026-11-30): `pages.search_tsv` stays empty in stage 4, and whole
    page text remains only in tenant-encrypted storage. The worker, which holds the text,
    cannot put any of it into that column."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute(
                "INSERT INTO assay.pages (tenant_id, document_id, attempt, page_no, "
                "text_source, quality_score, char_count, search_tsv) "
                "VALUES (%s, %s, 1, 1, 'native', 1.0, 5, to_tsvector('simple', %s))",
                (s.tenant_a, world.a1, MARKER),
            )
        with pytest.raises(errors.InsufficientPrivilege, match=PERMISSION):
            conn.execute("UPDATE assay.pages SET search_tsv = to_tsvector('simple', 'x')")
    with psycopg.connect(db.url) as conn:
        granted = conn.execute(
            "SELECT privilege_type FROM information_schema.column_privileges "
            "WHERE grantee = %s AND table_schema = 'assay' AND table_name = 'pages' "
            "AND column_name = 'search_tsv'",
            (APP_WORKER,),
        ).fetchall()
    assert granted == []


# --- The final status ----------------------------------------------------------------------------

POINTER = (
    "UPDATE assay.documents SET content_attempt = %s, text_version_id = 'text-v', "
    "fields_version_id = 'fields-v' WHERE id = %s"
)
STATUS = "UPDATE assay.documents SET status = %s WHERE id = %s"
BOTH = (
    "UPDATE assay.documents SET status = %s, completed_at = now(), content_attempt = 1, "
    "text_version_id = 'text-v', fields_version_id = 'fields-v' WHERE id = %s"
)


def status_of(db: TestDb, document: uuid.UUID) -> tuple[Any, ...]:
    with psycopg.connect(db.url) as conn:
        row = conn.execute(
            "SELECT status, content_attempt FROM assay.documents WHERE id = %s", (document,)
        ).fetchone()
    assert row is not None
    return tuple(row)


@pytest.mark.parametrize("final", ["ready", "needs_review"])
def test_a_worker_sets_a_final_status_only_with_the_pointer_at_its_attempt(
    db: TestDb, world: World, final: str
) -> None:
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        # No content pointer: this attempt's content was never made the document's.
        with pytest.raises(errors.InsufficientPrivilege, match=FINAL_STATUS):
            conn.execute(STATUS, (final, world.a1))
        assert status_of(db, world.a1) == ("processing", None)
        # The pointer and the status in one statement, as the task's last write does it.
        conn.execute(BOTH, (final, world.a1))
    assert status_of(db, world.a1) == (final, 1)


def test_the_pointer_set_first_and_the_status_after_is_accepted_too(
    db: TestDb, world: World
) -> None:
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        conn.execute(POINTER, (1, world.a1))
        conn.execute(STATUS, ("ready", world.a1))
    assert status_of(db, world.a1) == ("ready", 1)


def test_a_pointer_at_an_earlier_attempt_is_not_this_attempts_content(
    db: TestDb, world: World
) -> None:
    """A second attempt may not call the document finished on the first attempt's content."""
    s = db.seed
    with worker(db) as conn:
        bound(db, conn, world.a1, s.tenant_a)
        conn.execute(POINTER, (1, world.a1))
    _admin(db, "UPDATE assay.worker_grants SET ended_at = now() WHERE document_id = %s", world.a1)
    _admin(db, "UPDATE assay.documents SET attempt = 2 WHERE id = %s", world.a1)
    token = _claim(db, s.tenant_a, world.a1, attempt=2)
    assert token
    with worker(db) as conn:
        _bind(conn, world.a1, 2, token)
        for final in ("ready", "needs_review"):
            with pytest.raises(errors.InsufficientPrivilege, match=FINAL_STATUS):
                conn.execute(STATUS, (final, world.a1))
    assert status_of(db, world.a1) == ("processing", 1)


@pytest.mark.parametrize("status", ["failed", "on_hold"])
def test_a_worker_still_fails_or_holds_a_document_with_no_pointer(
    db: TestDb, world: World, status: str
) -> None:
    """The guard is about the two final statuses and nothing else: a document that fails or is
    held at inspection has no content, and never had to."""
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        conn.execute(
            "UPDATE assay.documents SET status = %s, error_code = 'pdf_unreadable', "
            "completed_at = now() WHERE id = %s",
            (status, world.a1),
        )
    assert status_of(db, world.a1) == (status, None)


def test_the_status_guard_leaves_every_other_role_alone(db: TestDb, world: World) -> None:
    """`app_tenant` (the API's "Mark as reviewed", the failure handler, the fixture) sets a
    status as it always could: the guard is the worker's."""
    s = db.seed
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        conn.execute(STATUS, ("needs_review", world.a1))
        conn.execute(STATUS, ("ready", world.a1))
        conn.commit()
    assert status_of(db, world.a1) == ("ready", None)


def test_the_two_refusals_read_apart(db: TestDb, world: World) -> None:
    """The pointer's guard says "the bound attempt" and the status guard "a final status":
    the probe tells them apart by those words."""
    with worker(db) as conn:
        bound(db, conn, world.a1, db.seed.tenant_a)
        with pytest.raises(errors.InsufficientPrivilege) as pointer:
            conn.execute(POINTER, (2, world.a1))
        with pytest.raises(errors.InsufficientPrivilege) as final:
            conn.execute(STATUS, ("ready", world.a1))
    assert "bound attempt" in str(pointer.value) and "final status" not in str(pointer.value)
    assert "final status" in str(final.value) and "bound attempt" not in str(final.value)


# --- The master step view ------------------------------------------------------------------------


def test_the_master_view_shows_an_embed_events_counts_and_nothing_else(
    db: TestDb, world: World
) -> None:
    s = db.seed
    detail = {
        "chunks": 14,
        "model_calls": 14,
        "model_retries": 2,
        "pages_indexed": 3,
        "input_tokens": 4100,
        "review": ["not_a_reason"],
        "note": MARKER,
    }
    for step, values in (
        ("embed", detail),
        ("extract", {"chunks": 9, "model_calls": 4, "model_retries": 0, "review": []}),
        ("embed", {"chunks": "many", "model_calls": -1, "model_retries": 1.5}),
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
            "SELECT step, chunks, model_calls, model_retries, review_reasons "
            "FROM platform.ingestion_events_v WHERE document_id = %s ORDER BY at",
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
        # An embed event: its three counts. No count of reasons for review: it records none.
        ("embed", 14, 14, 2, None),
        # `chunks` is an embed event's column only; an extract event's calls are as before.
        ("extract", None, 4, 0, 0),
        # Only a plain whole number is shown.
        ("embed", None, None, None, None),
    ]
    # Migration 0019 added `stamps` after it.
    assert columns[-3:] == ["chunks", "stamps", "signature_why"]
    assert "detail" not in columns
    assert MARKER not in str(everything)


# --- The migration -------------------------------------------------------------------------------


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
        "constraints": "SELECT conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
        "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = 'assay' ORDER BY 1",
        "triggers": "SELECT tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t "
        "WHERE NOT tgisinternal ORDER BY 1",
        "pointer_guard": "SELECT pg_get_functiondef("
        "'assay.worker_content_pointer_guard()'::regprocedure)",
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


def test_migration_0016_gains_exactly_what_was_approved_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0015")
        before = state(name)
        _migrate(name, "0016")
        after = state(name)

        # Two functions more: the lookup, and the status guard.
        assert set(after["functions"]) - set(before["functions"]) == {
            ("pipeline", "worker_embed_model"),
            ("assay", "worker_final_status_guard"),
        }
        assert set(before["functions"]) <= set(after["functions"])
        gained_routines = set(after["routines"]) - set(before["routines"])
        assert {row for row in gained_routines if row[0] != "postgres"} == {
            (APP_WORKER, "worker_embed_model", "EXECUTE"),
            (PIPELINE_LOOKUP, "worker_embed_model", "EXECUTE"),
            # The trigger's function: its owner's alone. No role is granted it.
            ("migrator", "worker_final_status_guard", "EXECUTE"),
        }
        assert set(before["routines"]) <= set(after["routines"])

        # Column privileges: the worker's eleven insert columns of `chunks`, and the master
        # reader's one new column of its step view. Nothing on `pages`, nothing for the lookup
        # role, nothing else.
        gained = set(after["columns"]) - set(before["columns"])
        assert set(before["columns"]) <= set(after["columns"])
        worker_gained = {row[1:] for row in gained if row[0] == APP_WORKER}
        assert worker_gained == {
            ("chunks", column, "INSERT")
            for column in (
                "tenant_id",
                "document_id",
                "attempt",
                "chunk_no",
                "page_no",
                "char_start",
                "char_end",
                "word_start",
                "word_end",
                "text_sha256",
                "chunking",
            )
        }
        assert {row[1:] for row in gained if row[0] == PLATFORM_READER} == {
            ("ingestion_events_v", "chunks", "SELECT")
        }
        assert not [row for row in gained if row[0] == PIPELINE_LOOKUP]
        assert not [row for row in gained if row[1] == "pages"]
        others = {
            row
            for row in gained
            if row[0] not in (APP_WORKER, PLATFORM_READER, APP_TENANT, "migrator", "postgres")
            # The view's owner holds its own view's columns, as it does every column's.
            and not (row[0] == "platform_view_owner" and row[1] == "ingestion_events_v")
        }
        assert others == set()
        # `app_tenant`: SELECT on the new table, and nothing else new anywhere.
        tenant_gained = {row[1:] for row in gained if row[0] == APP_TENANT}
        assert {row[0] for row in tenant_gained} == {"chunks"}
        assert {row[2] for row in tenant_gained} == {"SELECT"}
        gained_tables = set(after["tables"]) - set(before["tables"])
        assert {row for row in gained_tables if row[0] == APP_TENANT} == {
            (APP_TENANT, "chunks", "SELECT")
        }
        assert not [
            row
            for row in gained_tables
            if row[0] in (APP_WORKER, PLATFORM_READER, PLATFORM_WRITER, TSS, AUDIT_WRITER)
        ]

        # Policies: two on `chunks`, and the worker's usage policy replaced by one that admits
        # an embedding row. Every other policy is word for word what it was.
        def named(
            snapshot: dict[str, list[tuple[object, ...]]],
        ) -> dict[tuple[object, object], Any]:
            return {(row[0], row[1]): row for row in snapshot["policies"]}

        was, now = named(before), named(after)
        assert set(now) - set(was) == {
            ("chunks", "app_tenant_own_tenant"),
            ("chunks", "app_worker_bound_insert"),
        }
        assert now[("chunks", "app_tenant_own_tenant")][2] == "SELECT"
        assert now[("chunks", "app_worker_bound_insert")][2] == "INSERT"
        changed = {key for key in was if was[key] != now[key]}
        assert changed == {("ai_usage", "app_worker_model_rows")}
        usage = now[("ai_usage", "app_worker_model_rows")]
        assert usage[2:5] == ("INSERT", "RESTRICTIVE", "{app_worker}")
        assert "worker_embed_model" in str(usage[6]) and "worker_model" in str(usage[6])

        # One table more, with forced row-level security like every tenant table.
        assert set(after["forced"]) - set(before["forced"]) == {("chunks", True, True)}
        # One trigger more; the pointer's guard and its trigger are untouched.
        new_triggers = set(after["triggers"]) - set(before["triggers"])
        assert [row[0] for row in new_triggers] == ["worker_final_status_guard"]
        assert "BEFORE UPDATE OF status ON assay.documents" in str(next(iter(new_triggers))[1])
        assert set(before["triggers"]) <= set(after["triggers"])
        assert after["pointer_guard"] == before["pointer_guard"]
        # The view: the same columns in the same order, and one more at the end. Same owner,
        # same grants, same options.
        assert after["view"][:-1] == before["view"]
        assert after["view"][-1] == ("chunks", "integer")
        assert after["view_meta"] == before["view_meta"]
        # No role and no membership changes.
        assert after["members"] == before["members"]

        # Down again: exactly as it was at 0015. And up again: exactly as at 0016.
        _migrate(name, "0015", down=True)
        assert state(name) == before
        _migrate(name, "0016")
        assert state(name) == after
    finally:
        _drop_database(name)
