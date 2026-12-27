"""Migration 0033 (owner, 2026-12-25): Contract Analysis.

Four tables and one column of `ai_usage`, tried as each role against a real PostgreSQL.

- The tenant role allows models and writes an analysis for its own tenant only, with one
  default at most; it deletes nothing, and an analysis, its documents and its findings are
  written once.
- **A model a tenant allows cannot be retired, by any role**, as a selected model cannot.
- A finding's row holds a code from the fixed lists and evidence that is an object.
- A usage row of the job `analysis` names its analysis, and no other row does.
- No master role, no lookup role, the worker and no view in schema `platform` has any of it.
- The migration gains exactly this, and goes down and up cleanly.
"""

from __future__ import annotations

import importlib.util
import json
import uuid
from pathlib import Path
from types import ModuleType

import psycopg
import pytest
from psycopg import errors

from assay_db import models
from assay_db.roles import APP_TENANT, APP_WORKER, MIGRATOR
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
from tests.unit.test_db_migration_0028 import MODEL
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

REVISION = (
    Path(__file__).resolve().parents[2]
    / "db/assay_db/migrations/versions/0033_contract_analysis.py"
)


def revision() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0033", REVISION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TABLES = ("tenant_analysis_models", "analyses", "analysis_documents", "analysis_findings")
ALLOW = (
    "INSERT INTO assay.tenant_analysis_models (tenant_id, model_id, selectable_id, allowed, "
    "is_default) VALUES (%s, %s, %s, %s, %s)"
)
ANALYSIS = (
    "INSERT INTO assay.analyses (id, tenant_id, requested_by, status, model_id, documents, "
    "pages, findings, findings_code, findings_model, check_version, result_key) "
    "VALUES (%s, %s, %s, 'complete', %s, 1, 3, 1, 1, 0, 1, 'chat/analysis/x.json')"
)
FINDING = (
    "INSERT INTO assay.analysis_findings (tenant_id, analysis_id, seq, code, subject, kind, "
    "source, evidence, check_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, 1)"
)
EVIDENCE = json.dumps({"source": "code", "places": [{"document": 1, "page": 1}]})
USAGE = (
    "INSERT INTO assay.ai_usage (tenant_id, job, model_id, analysis_id, document_id, "
    "input_tokens, output_tokens, cost, service, operation, step) "
    "VALUES (%s, %s, %s, %s, %s, 10, 5, 0.001, 'bedrock', 'Converse', %s)"
)


def model(db: TestDb, status: str = "active") -> uuid.UUID:
    """A catalog model of the test's own. `ai_models` has no row-level security, and the
    tests that use one take it away again."""
    model_id = uuid.uuid4()
    with psycopg.connect(db.url) as conn:
        conn.execute(MODEL, (model_id, "A model", f"us.example.m-{model_id.hex[:12]}", status))
    return model_id


def forget(db: TestDb, *model_ids: uuid.UUID) -> None:
    with psycopg.connect(db.url) as conn:
        conn.execute("DELETE FROM assay.ai_models WHERE id = ANY(%s)", (list(model_ids),))


def analysis(conn: psycopg.Connection, db: TestDb, model_id: uuid.UUID) -> uuid.UUID:
    s = db.seed
    analysis_id = uuid.uuid4()
    conn.execute(ANALYSIS, (analysis_id, s.tenant_a, s.user_a, model_id))
    conn.execute(
        "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, document_id, "
        "attempt) VALUES (%s, %s, 1, %s, 1)",
        (s.tenant_a, analysis_id, s.doc_a),
    )
    conn.execute(
        FINDING,
        (
            s.tenant_a,
            analysis_id,
            1,
            "name_differs",
            "applicant_name",
            "conflict",
            "code",
            EVIDENCE,
        ),
    )
    return analysis_id


def test_the_frozen_lists_are_the_models_and_the_schemas() -> None:
    frozen = revision()
    # The lists as 0033 froze them: the first fourteen codes and the first twelve subjects.
    # Migration 0035 added to both, and its own test holds the whole lists.
    assert models.ANALYSIS_FINDING_CODES[:14] == frozen.CODES
    assert models.ANALYSIS_SUBJECTS[:12] == frozen.SUBJECTS
    assert frozen.TABLES == TABLES


def test_a_tenant_allows_models_for_itself_with_one_default(db: TestDb) -> None:
    s = db.seed
    one, two = model(db), model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            conn.execute(ALLOW, (s.tenant_a, one, one, True, True))
            conn.execute(ALLOW, (s.tenant_a, two, two, True, False))
            # A second default is refused; so is a default that is not allowed, an allowed
            # row that does not reference the model, and a row for another tenant.
            for statement, values, refusal in (
                (
                    "UPDATE assay.tenant_analysis_models SET is_default = true "
                    "WHERE tenant_id = %s AND model_id = %s",
                    (s.tenant_a, two),
                    errors.UniqueViolation,
                ),
                (
                    "UPDATE assay.tenant_analysis_models SET allowed = false, selectable_id = "
                    "NULL WHERE tenant_id = %s AND model_id = %s",
                    (s.tenant_a, one),
                    errors.CheckViolation,
                ),
                (
                    "UPDATE assay.tenant_analysis_models SET selectable_id = NULL "
                    "WHERE tenant_id = %s AND model_id = %s",
                    (s.tenant_a, two),
                    errors.CheckViolation,
                ),
                (ALLOW, (s.tenant_b, one, one, True, False), errors.InsufficientPrivilege),
                (
                    "DELETE FROM assay.tenant_analysis_models WHERE tenant_id = %s",
                    (s.tenant_a,),
                    errors.InsufficientPrivilege,
                ),
                (
                    "UPDATE assay.tenant_analysis_models SET model_id = %s WHERE tenant_id = %s",
                    (two, s.tenant_a),
                    errors.InsufficientPrivilege,
                ),
            ):
                with pytest.raises(refusal), conn.transaction():
                    conn.execute(statement, values)
            # The default moves in one statement each way; a model no longer allowed keeps
            # its row.
            conn.execute(
                "UPDATE assay.tenant_analysis_models SET allowed = false, is_default = false, "
                "selectable_id = NULL WHERE tenant_id = %s AND model_id = %s",
                (s.tenant_a, one),
            )
            conn.execute(
                "UPDATE assay.tenant_analysis_models SET is_default = true "
                "WHERE tenant_id = %s AND model_id = %s",
                (s.tenant_a, two),
            )
            assert conn.execute(
                "SELECT model_id, allowed, is_default FROM assay.tenant_analysis_models "
                "ORDER BY allowed"
            ).fetchall() == [(one, False, False), (two, True, True)]
            # Another tenant's session sees none of it.
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_b),))
            assert conn.execute("SELECT count(*) FROM assay.tenant_analysis_models").fetchone() == (
                0,
            )
    finally:
        forget(db, one, two)


@pytest.mark.parametrize("role", [None, MIGRATOR])
def test_a_model_a_tenant_allows_cannot_be_retired_by_any_role(
    db: TestDb, role: str | None
) -> None:
    """`migrator`, which loads the catalog, sees no tenant's row: the referential check is
    made past row-level security all the same."""
    s = db.seed
    allowed, idle, retired = model(db), model(db), model(db, "retired")
    retire = "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s"
    try:
        with psycopg.connect(db.url) as conn:
            conn.execute(ALLOW, (s.tenant_a, allowed, allowed, True, True))
            # A retired model cannot be allowed at all.
            with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
                conn.execute(ALLOW, (s.tenant_a, retired, retired, True, False))
        with psycopg.connect(_conninfo(db.name, role)) as conn:
            if role == MIGRATOR:
                assert conn.execute(
                    "SELECT count(*) FROM assay.tenant_analysis_models"
                ).fetchone() == (0,)
            with pytest.raises(
                errors.ForeignKeyViolation, match="fk_tenant_analysis_models_selectable"
            ):
                conn.execute(retire, (allowed,))
            conn.rollback()
            assert conn.execute(retire, (idle,)).rowcount == 1
            conn.commit()
        with psycopg.connect(db.url) as conn:
            # Once no tenant allows it, it can be retired, and its row stays.
            conn.execute(
                "UPDATE assay.tenant_analysis_models SET allowed = false, is_default = false, "
                "selectable_id = NULL WHERE model_id = %s",
                (allowed,),
            )
            assert conn.execute(retire, (allowed,)).rowcount == 1
            assert conn.execute(
                "SELECT allowed FROM assay.tenant_analysis_models WHERE model_id = %s", (allowed,)
            ).fetchone() == (False,)
    finally:
        with psycopg.connect(db.url) as conn:
            conn.execute(
                "DELETE FROM assay.tenant_analysis_models WHERE model_id = ANY(%s)",
                ([allowed, idle, retired],),
            )
        forget(db, allowed, idle, retired)


def test_an_analysis_is_written_once_for_its_own_tenant(db: TestDb) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            analysis_id = analysis(conn, db, model_id)
            for statement in (
                "UPDATE assay.analyses SET findings = 0",
                "UPDATE assay.analysis_documents SET attempt = 2",
                "UPDATE assay.analysis_findings SET code = 'other_concern'",
                "DELETE FROM assay.analyses",
                "DELETE FROM assay.analysis_documents",
                "DELETE FROM assay.analysis_findings",
            ):
                with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                    conn.execute(statement)
            # Another tenant's document, user or analysis is no part of it.
            for statement, values, refusal in (
                (
                    "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, "
                    "document_id, attempt) VALUES (%s, %s, 2, %s, 1)",
                    (s.tenant_a, analysis_id, s.doc_b),
                    errors.ForeignKeyViolation,
                ),
                (
                    ANALYSIS,
                    (uuid.uuid4(), s.tenant_a, s.user_b, model_id),
                    errors.ForeignKeyViolation,
                ),
                (
                    ANALYSIS,
                    (uuid.uuid4(), s.tenant_b, s.user_b, model_id),
                    errors.InsufficientPrivilege,
                ),
                (
                    "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, "
                    "document_id, attempt) VALUES (%s, %s, 1, %s, 1)",
                    (s.tenant_b, analysis_id, s.doc_b),
                    errors.InsufficientPrivilege,
                ),
            ):
                with pytest.raises(refusal), conn.transaction():
                    conn.execute(statement, values)
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_b),))
            for table in TABLES[1:]:
                assert conn.execute(f"SELECT count(*) FROM assay.{table}").fetchone() == (0,)
    finally:
        forget(db, model_id)


@pytest.mark.parametrize(
    "values",
    [
        ("an_invented_code", "applicant_name", "conflict", "code", EVIDENCE),
        ("name_differs", "the applicant's name", "conflict", "code", EVIDENCE),
        ("name_differs", "applicant_name", "determination", "code", EVIDENCE),
        ("name_differs", "applicant_name", "conflict", "person", EVIDENCE),
        ("name_differs", "applicant_name", "conflict", "code", '"a sentence"'),
        ("name_differs", "applicant_name", "conflict", "code", "[1, 2]"),
    ],
)
def test_a_findings_row_holds_fixed_codes_and_an_object(
    db: TestDb, values: tuple[str, ...]
) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            analysis_id = analysis(conn, db, model_id)
            with pytest.raises(errors.CheckViolation):
                conn.execute(FINDING, (s.tenant_a, analysis_id, 2, *values))
    finally:
        forget(db, model_id)


@pytest.mark.parametrize(
    "bad",
    [
        "findings = 2",
        "documents = 13",
        "documents = 0",
        "status = 'running'",
        "result_key = NULL",
        "error_code = 'record_not_stored'",
        "dropped = '[]'::jsonb",
        "check_version = 0",
    ],
)
def test_an_analysis_rows_counts_and_outcome_agree(db: TestDb, bad: str) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with psycopg.connect(db.url) as conn:
            analysis_id = uuid.uuid4()
            conn.execute(ANALYSIS, (analysis_id, s.tenant_a, s.user_a, model_id))
            with pytest.raises(errors.CheckViolation):
                conn.execute(f"UPDATE assay.analyses SET {bad} WHERE id = %s", (analysis_id,))
            conn.rollback()
    finally:
        forget(db, model_id)


def test_a_usage_row_of_the_job_names_its_analysis_and_no_other_row_does(db: TestDb) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            analysis_id = analysis(conn, db, model_id)
            conn.execute(USAGE, (s.tenant_a, "analysis", model_id, analysis_id, None, "analysis"))
            for job, of, document in (
                ("analysis", None, None),
                ("query", analysis_id, None),
                ("analysis", analysis_id, s.doc_a),
            ):
                with pytest.raises(errors.CheckViolation), conn.transaction():
                    conn.execute(USAGE, (s.tenant_a, job, model_id, of, document, job))
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(USAGE, (s.tenant_a, "contract", model_id, None, None, "x"))
        # The worker's INSERT is by column, and it gains none.
        with as_role(db, APP_WORKER) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO assay.ai_usage (tenant_id, job, analysis_id) "
                "VALUES (%s, 'analysis', %s)",
                (s.tenant_a, uuid.uuid4()),
            )
    finally:
        forget(db, model_id)


def test_no_master_role_lookup_role_worker_or_view_has_any_of_it(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        assert (
            conn.execute(
                "SELECT table_schema, table_name, column_name FROM information_schema.columns "
                "WHERE table_schema <> 'assay' AND (table_name = ANY(%s) "
                "OR column_name = 'analysis_id')",
                (list(TABLES),),
            ).fetchall()
            == []
        )
        # No view anywhere reads one of the four tables or the new column.
        assert (
            conn.execute(
                "SELECT view_schema, view_name, table_name "
                "FROM information_schema.view_table_usage "
                "WHERE table_schema = 'assay' AND table_name = ANY(%s)",
                (list(TABLES),),
            ).fetchall()
            == []
        )
        assert (
            conn.execute(
                "SELECT view_name FROM information_schema.view_column_usage WHERE table_schema = "
                "'assay' AND table_name = 'ai_usage' AND column_name = 'analysis_id'"
            ).fetchall()
            == []
        )
        grants = conn.execute(
            "SELECT grantee, table_name, privilege_type FROM information_schema.table_privileges "
            "WHERE table_schema = 'assay' AND table_name = ANY(%s) "
            "AND grantee NOT IN ('migrator', 'postgres') ORDER BY 1, 2, 3",
            (list(TABLES),),
        ).fetchall()
        by_column = conn.execute(
            "SELECT grantee, table_name, column_name, privilege_type "
            "FROM information_schema.column_privileges WHERE table_schema = 'assay' "
            "AND table_name = ANY(%s) AND privilege_type = 'UPDATE' "
            "AND grantee NOT IN ('migrator', 'postgres') ORDER BY 1, 2, 3",
            (list(TABLES),),
        ).fetchall()
    assert grants == sorted(
        (APP_TENANT, table, privilege) for table in TABLES for privilege in ("INSERT", "SELECT")
    )
    assert by_column == [
        (APP_TENANT, "tenant_analysis_models", column, "UPDATE")
        for column in ("allowed", "is_default", "selectable_id", "updated_at")
    ]
    for role in (
        "platform_reader",
        "platform_writer",
        "platform_view_owner",
        "pipeline_lookup",
        "audit_writer",
        "tss",
        APP_WORKER,
    ):
        for table in TABLES:
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(f"SELECT * FROM assay.{table}")
        if role not in ("platform_writer",):
            with psycopg.connect(db.url) as conn:
                conn.execute(f"SET ROLE {role}")
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute("SELECT analysis_id FROM assay.ai_usage")


def test_migration_0033_gains_exactly_this_and_goes_down_and_up_cleanly() -> None:
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0032")
        before = state(name)
        _migrate(name, "0033")
        after = state(name)

        new_columns = set(after["shape"]) - set(before["shape"])
        assert {row[0] for row in new_columns} == {*TABLES, "ai_usage"}
        assert {row[1] for row in new_columns if row[0] == "ai_usage"} == {"analysis_id"}
        assert set(before["shape"]) <= set(after["shape"])
        # One check of `ai_usage` is replaced (its jobs gain one); every other constraint
        # that was there is there.
        gone = set(before["constraints"]) - set(after["constraints"])
        assert {row[0] for row in gone} == {"ck_ai_usage_job"}
        gained = {
            str(row[0]): str(row[1])
            for row in set(after["constraints"]) - set(before["constraints"])
        }
        assert "'analysis'" in gained["ck_ai_usage_job"]
        assert {n for n in gained if "ai_usage" in n} == {"ck_ai_usage_job", "ck_ai_usage_analysis"}
        assert gained["fk_tenant_analysis_models_selectable"] == (
            "FOREIGN KEY (selectable_id) REFERENCES assay.ai_models(selectable_id)"
        )
        # The four tables are forced, each with the tenant's one policy; no other policy,
        # function, trigger, membership or routine grant changes.
        assert set(after["forced"]) - set(before["forced"]) == {(t, True, True) for t in TABLES}
        new_policies = set(after["policies"]) - set(before["policies"])
        assert {(row[0], row[1], row[4]) for row in new_policies} == {
            (t, "app_tenant_own_tenant", "{app_tenant}") for t in TABLES
        }
        assert set(before["policies"]) <= set(after["policies"])
        for key in ("functions", "routines", "members", "triggers", "pointer_guard", "view"):
            assert after[key] == before[key], key
        assert after["view_meta"] == before["view_meta"]
        # Table grants: the tenant's on the four, and nobody else's.
        new_grants = {
            row
            for row in set(after["tables"]) - set(before["tables"])
            if row[0] not in ("postgres", MIGRATOR)
        }
        assert new_grants == {
            (APP_TENANT, t, privilege) for t in TABLES for privilege in ("INSERT", "SELECT")
        }
        # Nobody whose grant on `ai_usage` is by column gains the new one.
        gained_columns = {
            row for row in set(after["columns"]) - set(before["columns"]) if row[1] == "ai_usage"
        }
        assert {row[2] for row in gained_columns} == {"analysis_id"}
        assert APP_WORKER not in {row[0] for row in gained_columns}

        _migrate(name, "0032", down=True)
        assert state(name) == before
        _migrate(name, "0033")
        assert state(name) == after
    finally:
        _drop_database(name)
