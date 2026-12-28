"""Migration 0036 (owner, 2026-12-27): the Envelope summary's model designation, its record
and its retention setting.

- What the revision freezes is what the models say.
- **It gains exactly what was built**: one table under forced row-level security with one
  policy, two columns of `tenants` and one of `ai_usage`, the checks, and for `app_tenant`
  SELECT and INSERT on the table and UPDATE of the two columns. No function, trigger, view
  or role membership. It goes down and up cleanly.
- As the tenant's own role: a summary's record is written for its own tenant only, read by
  its own tenant only, and never changed or deleted. Its checks hold.
- A tenant's summary model must be an active catalog model, for every role.
- The period's limits hold for every role (the API's tests try the tenant's own role).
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
from sqlalchemy import CheckConstraint

from assay_db import models
from assay_db.roles import (
    APP_TENANT,
    APP_WORKER,
    AUDIT_WRITER,
    MIGRATOR,
    PLATFORM_READER,
    PLATFORM_WRITER,
    TSS,
)
from assay_schemas import summary as rules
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
from tests.unit.test_db_migration_0033 import forget, model
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

REVISION = (
    Path(__file__).resolve().parents[2] / "db/assay_db/migrations/versions/0036_envelope_summary.py"
)
RECORD = json.dumps(
    {
        "wording_version": 1,
        "given": 3,
        "shown": 2,
        "by_topic": {"parties": 1, "payments": 1},
        "dropped": {"wording": 1},
        "places_corrected": 0,
    }
)
INSERT = (
    "INSERT INTO assay.envelope_summaries (id, tenant_id, document_id, attempt, requested_by, "
    "status, model_id, pages, statements_given, statements_shown, record, wording_version, "
    "error_code) VALUES (%s, %s, %s, 1, %s, %s, %s, 4, %s, %s, %s::jsonb, 1, %s)"
)


def revision() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0036", REVISION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_what_the_revision_freezes_is_what_the_models_say() -> None:
    frozen = revision()
    assert (frozen.revision, frozen.down_revision) == ("0036", "0035")
    assert frozen.RETENTION_MOST == models.SUMMARY_RETENTION_MOST == 396
    assert models.SUMMARY_JOB == "summary"
    assert models.TENANT_JOBS == ("ingest", "query", "summary")
    assert models.CATALOG_JOBS == ("ingest", "query", "summary", "embed")
    assert models.SUMMARY_STATUSES == ("complete", "failed")
    for job in models.TENANT_JOBS:
        assert f"'{job}'" in frozen.TENANT_JOBS
    for job in models.CATALOG_JOBS:
        assert f"'{job}'" in frozen.MODEL_JOBS
    for job in models.USAGE_JOBS:
        assert f"'{job}'" in frozen.USAGE_JOBS
    # The table is the model's.
    table = models.EnvelopeSummary.__table__
    assert models.EnvelopeSummary.__tablename__ == frozen.SUMMARIES == "envelope_summaries"
    assert {c.name for c in table.columns} == {
        "id",
        "tenant_id",
        "document_id",
        "attempt",
        "requested_by",
        "requested_at",
        "status",
        "model_id",
        "pages",
        "statements_given",
        "statements_shown",
        "record",
        "wording_version",
        "error_code",
        "duration_ms",
        # Since 0043, for the summary of a draft package: which one, and where its words are.
        # IDs only.
        "package_id",
        "result_key",
    }
    # No column can hold a summary's words: text columns are the status, a fixed code, and
    # since 0043 the key of a package's summary, which the database holds to its two IDs.
    assert {c.name for c in table.columns if c.type.python_type is str} == {
        "status",
        "error_code",
        "result_key",
    }
    held = [
        str(c.sqltext)
        for c in models.EnvelopeSummary.__table_args__
        if isinstance(c, CheckConstraint) and c.name is not None and "result_key" in str(c.name)
    ]
    assert len(held) == 1
    assert held[0].endswith(
        "ELSE result_key = 'summary/' || package_id::text || '/' || id::text || '.json' END"
    )


def test_migration_0036_gains_exactly_what_was_built_and_goes_down_and_up() -> None:
    frozen = revision()
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0035")
        before = state(name)
        _migrate(name, "0036")
        after = state(name)

        changed = {key for key in before if before[key] != after[key]}
        assert changed == {"policies", "columns", "tables", "shape", "constraints", "forced"}

        def gained(key: str) -> set[tuple[object, ...]]:
            return set(after[key]) - set(before[key])

        def lost(key: str) -> set[tuple[object, ...]]:
            return set(before[key]) - set(after[key])

        # One table, forced, with one policy: the tenant's own rows.
        assert gained("forced") == {("envelope_summaries", True, True)} and not lost("forced")
        [policy] = gained("policies")
        assert policy[:5] == (
            "envelope_summaries",
            "app_tenant_own_tenant",
            "ALL",
            "PERMISSIVE",
            "{app_tenant}",
        )
        assert not lost("policies")

        # Table grants: the tenant's role reads and adds; nobody else but the table's owner.
        others = {row for row in gained("tables") if row[0] != MIGRATOR}
        assert others == {
            (APP_TENANT, "envelope_summaries", "SELECT"),
            (APP_TENANT, "envelope_summaries", "INSERT"),
        }
        assert not lost("tables")

        # Column grants. `app_tenant` may set its two new columns of `tenants`. What else
        # shows is what a table-level grant held since 0001 already covers: `app_tenant`
        # reads its own table and `tenants`; `platform_reader` reads `tenants`;
        # `platform_writer` reads and changes `tenants`; all three reach `ai_usage` as before.
        columns = {row for row in gained("columns") if row[0] != MIGRATOR}
        assert not lost("columns")
        assert {row for row in columns if row[3] == "UPDATE" and row[0] == APP_TENANT} == {
            (APP_TENANT, "tenants", "summary_model", "UPDATE"),
            (APP_TENANT, "tenants", "summary_retention_days", "UPDATE"),
            (APP_TENANT, "ai_usage", "summary_id", "UPDATE"),
        }
        assert {(row[0], row[1]) for row in columns} <= {
            (APP_TENANT, "envelope_summaries"),
            (APP_TENANT, "tenants"),
            (APP_TENANT, "ai_usage"),
            (PLATFORM_READER, "tenants"),
            (PLATFORM_WRITER, "tenants"),
            (PLATFORM_WRITER, "ai_usage"),
            (PLATFORM_READER, "ai_usage"),
            ("platform_view_owner", "ai_usage"),
            ("platform_view_owner", "tenants"),
        }
        for role in (APP_WORKER, TSS, AUDIT_WRITER, "pipeline_lookup"):
            assert not [row for row in columns if row[0] == role], role
        # No role but the tenant's has any column of the new table.
        assert {row[0] for row in columns if row[1] == "envelope_summaries"} == {APP_TENANT}

        # The shape: the table's columns, two of `tenants`, one of `ai_usage`.
        new_columns = {(row[0], row[1]) for row in gained("shape")}
        assert {pair for pair in new_columns if pair[0] != "envelope_summaries"} == {
            ("tenants", "summary_model"),
            ("tenants", "summary_retention_days"),
            ("ai_usage", "summary_id"),
        }
        assert not lost("shape")

        names_gained = {str(row[0]) for row in gained("constraints")}
        assert {
            "ck_tenants_summary_retention_days",
            "fk_tenants_summary_model_ai_models",
            frozen.SELECTABLE_FK,
            "ck_ai_usage_summary",
            "ck_envelope_summaries_status",
            "ck_envelope_summaries_counts",
            "ck_envelope_summaries_record",
            "ck_envelope_summaries_outcome",
            "pk_envelope_summaries",
        } <= names_gained
        # Three existing checks are rewritten, each with one more job, and nothing else of
        # what existed is touched.
        assert {str(row[0]) for row in lost("constraints")} == {
            "ck_ai_models_jobs",
            "ck_tenant_models_job",
            "ck_ai_usage_job",
        }
        for key in (
            "functions",
            "routines",
            "members",
            "triggers",
            "pointer_guard",
            "view",
            "view_meta",
        ):
            assert before[key] == after[key], key

        _migrate(name, "0035", down=True)
        assert state(name) == before
        _migrate(name, "0036")
        assert state(name) == after
    finally:
        _drop_database(name)


def test_the_tenants_role_writes_and_reads_its_own_records_and_no_other(db: TestDb) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            mine = uuid.uuid4()
            conn.execute(
                INSERT,
                (mine, s.tenant_a, s.doc_a, s.user_a, "complete", model_id, 3, 2, RECORD, None),
            )
            assert conn.execute("SELECT count(*) FROM assay.envelope_summaries").fetchone() == (1,)
            stored = conn.execute(
                "SELECT record FROM assay.envelope_summaries WHERE id = %s", (mine,)
            ).fetchone()
            assert stored is not None and rules.recorded(stored[0]) is not None
            # Never changed, never deleted.
            for statement in (
                "UPDATE assay.envelope_summaries SET statements_shown = 1",
                "DELETE FROM assay.envelope_summaries",
            ):
                with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                    conn.execute(statement)
            # A row for another tenant, or of another tenant's document, is refused.
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(
                    INSERT,
                    (
                        uuid.uuid4(),
                        s.tenant_b,
                        s.doc_b,
                        s.user_b,
                        "complete",
                        model_id,
                        3,
                        2,
                        RECORD,
                        None,
                    ),
                )
            with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
                conn.execute(
                    INSERT,
                    (
                        uuid.uuid4(),
                        s.tenant_a,
                        s.doc_b,
                        s.user_a,
                        "complete",
                        model_id,
                        3,
                        2,
                        RECORD,
                        None,
                    ),
                )
            # The other tenant sees nothing of it, inside the same transaction.
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_b),))
            assert conn.execute("SELECT count(*) FROM assay.envelope_summaries").fetchone() == (0,)
    finally:
        forget(db, model_id)


@pytest.mark.parametrize(
    ("status", "given", "shown", "record", "error"),
    [
        ("made", 3, 2, RECORD, None),  # a status of no list
        ("complete", 3, 0, RECORD, None),  # complete with nothing shown
        ("complete", 3, 2, RECORD, "model_not_answered"),  # complete with an error
        ("failed", 3, 0, RECORD, None),  # failed with no code
        ("failed", 3, 1, RECORD, "no_statement_shown"),  # failed with something shown
        ("failed", 3, 0, RECORD, "The model said: sign it"),  # words where a code belongs
        ("complete", 2, 3, RECORD, None),  # more shown than given
        ("complete", 3, 2, '["a list"]', None),  # a record that is no object
        ("complete", 3, 2, '"The borrower is ..."', None),  # a record that is a text
    ],
)
def test_a_record_that_does_not_hold_together_is_refused(
    db: TestDb, status: str, given: int, shown: int, record: str, error: str | None
) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn, pytest.raises(errors.CheckViolation):
            conn.execute(
                INSERT,
                (
                    uuid.uuid4(),
                    s.tenant_a,
                    s.doc_a,
                    s.user_a,
                    status,
                    model_id,
                    given,
                    shown,
                    record,
                    error,
                ),
            )
    finally:
        forget(db, model_id)


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER, APP_WORKER, TSS, AUDIT_WRITER])
def test_no_other_role_reads_or_writes_a_summarys_record(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn:
        for statement in (
            "SELECT count(*) FROM assay.envelope_summaries",
            "DELETE FROM assay.envelope_summaries",
            "UPDATE assay.envelope_summaries SET pages = 1",
        ):
            with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement)


def test_no_view_of_schema_platform_reads_the_new_table_or_the_period(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        views = conn.execute(
            "SELECT viewname, definition FROM pg_views WHERE schemaname = 'platform'"
        ).fetchall()
    assert views
    for name, definition in views:
        assert "envelope_summaries" not in definition, name
        assert "summary_retention_days" not in definition, name
        assert "summary_id" not in definition, name


def test_a_tenants_summary_model_is_an_active_catalog_model_for_every_role(db: TestDb) -> None:
    s = db.seed
    active, retired = model(db), model(db, status="retired")
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
                conn.execute("UPDATE assay.tenants SET summary_model = %s", (retired,))
            with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
                conn.execute("UPDATE assay.tenants SET summary_model = %s", (uuid.uuid4(),))
            changed = conn.execute("UPDATE assay.tenants SET summary_model = %s", (active,))
            assert changed.rowcount == 1  # its own row, and no other tenant's
            conn.commit()
        # Once selected, the model cannot be retired, by any role.
        for role in (None, MIGRATOR):
            with (
                psycopg.connect(_conninfo(db.name, role) if role else db.url) as conn,
                pytest.raises((errors.ForeignKeyViolation, errors.InsufficientPrivilege)),
            ):
                conn.execute(
                    "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", (active,)
                )
        with psycopg.connect(db.url) as conn:
            other = conn.execute(
                "SELECT summary_model FROM assay.tenants WHERE id = %s", (s.tenant_b,)
            ).fetchone()
        assert other == (None,)
    finally:
        with psycopg.connect(db.url) as conn:
            conn.execute(
                "UPDATE assay.tenants SET summary_model = NULL WHERE id = %s", (s.tenant_a,)
            )
        forget(db, active, retired)


def test_every_tenant_starts_at_thirteen_months_and_the_limits_hold_for_every_role(
    db: TestDb,
) -> None:
    s = db.seed
    with psycopg.connect(db.url) as conn:
        days = conn.execute("SELECT DISTINCT summary_retention_days FROM assay.tenants").fetchall()
    assert days == [(396,)]
    for role, tenant in ((APP_TENANT, s.tenant_a), (PLATFORM_WRITER, None)):
        with as_role(db, role, tenant) as conn:
            for value in (0, 397, -1):
                with pytest.raises(errors.CheckViolation), conn.transaction():
                    conn.execute(
                        "UPDATE assay.tenants SET summary_retention_days = %s WHERE id = %s",
                        (value, s.tenant_a),
                    )
            for value in (1, 396, 30):
                conn.execute(
                    "UPDATE assay.tenants SET summary_retention_days = %s WHERE id = %s",
                    (value, s.tenant_a),
                )
    # The tenant's role reaches its own row only.
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        changed = conn.execute(
            "UPDATE assay.tenants SET summary_retention_days = 10 WHERE id = %s", (s.tenant_b,)
        )
        assert changed.rowcount == 0


def test_a_job_of_no_list_is_still_refused_everywhere(db: TestDb) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with psycopg.connect(db.url) as conn:
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(
                    "UPDATE assay.ai_models SET jobs = ARRAY['summaries'] WHERE id = %s",
                    (model_id,),
                )
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO assay.tenant_models (tenant_id, model_id, job) "
                    "VALUES (%s, %s, 'analysis')",
                    (s.tenant_a, model_id),
                )
            # The job itself is accepted in all three places.
            conn.execute(
                "UPDATE assay.ai_models SET jobs = ARRAY['query', 'summary'] WHERE id = %s",
                (model_id,),
            )
            conn.execute(
                "INSERT INTO assay.tenant_models (tenant_id, model_id, job) "
                "VALUES (%s, %s, 'summary')",
                (s.tenant_a, model_id),
            )
            conn.execute(
                "INSERT INTO assay.ai_usage (tenant_id, job, model_id, input_tokens, "
                "output_tokens, cost, summary_id) VALUES (%s, 'summary', %s, 1, 1, 0, %s)",
                (s.tenant_a, model_id, uuid.uuid4()),
            )
            conn.rollback()
    finally:
        with psycopg.connect(db.url) as conn:
            conn.execute("DELETE FROM assay.tenant_models WHERE model_id = %s", (model_id,))
        forget(db, model_id)
