"""Migration 0008 (build step 6): batch_files, the pipeline lookups, duplicates, the step view."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from assay_db.roles import APP_TENANT, PIPELINE_LOOKUP, PLATFORM_READER, PLATFORM_WRITER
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

pytestmark = requires_db

# function -> the one role, besides the owner, that may execute it. The last four are
# migration 0010's (the worker's attempt grant); tests/unit/test_db_worker.py covers them.
FUNCTIONS = {
    "tenant_for_upload": APP_TENANT,
    "tenants_with_work": APP_TENANT,
    "bound_tenant": "app_worker",
    "bound_document": "app_worker",
    # Migration 0012: the attempt of the grant the session presented.
    "bound_attempt": "app_worker",
    # Migration 0013: the page limit of the grant's tenant.
    "worker_limits": "app_worker",
    # Migration 0014: the selected ingest model of the grant's tenant.
    "worker_model": "app_worker",
    # Migration 0015: the text version an earlier attempt of the grant's document wrote.
    "worker_text_version": "app_worker",
    # Migration 0016: the platform's one embedding model.
    "worker_embed_model": "app_worker",
    # Migration 0032 (owner, 2026-12-22; `worker_document_type()` of 0026 before it): the
    # grant's document's envelope type, its version, its required fields and the reasons
    # it ignores.
    "worker_envelope_type": "app_worker",
    # Migration 0031 (owner, 2026-12-22): which tenants have stale vectors to remove.
    # Tenant IDs only, for the sweeper.
    "stale_vector_tenants": APP_TENANT,
    # Migration 0037 (owner, 2026-12-27): whose a package file's key is, and which
    # tenants have package work. Tenant IDs only.
    "tenant_for_package_upload": APP_TENANT,
    "tenants_with_package_work": APP_TENANT,
    "bind_worker": "app_worker",
    "worker_grant": "tss",
    # Migration 0038 (owner, 2026-12-27): the tenant of a live grant of a ready package.
    "package_grant": "tss",
    # Migration 0041 (owner, 2026-12-27): whether a tenant has a ready package with an ID.
    "package_is_ready": "tss",
    # Migration 0039 (owner, 2026-12-27): the worker's session bound to one ready package.
    "bind_package_worker": "app_worker",
    "bound_package_tenant": "app_worker",
    "bound_package": "app_worker",
    # Migration 0040 (owner, 2026-12-27): which tenants have a ready package. Tenant IDs
    # only, for the sweeper.
    "tenants_with_ready_packages": APP_TENANT,
    # Migration 0044 (owner, 2026-12-27): which tenants have a commentary or a summary of a
    # draft package past its period. Tenant IDs only, for the sweeper.
    "tenants_with_records_past_period": APP_TENANT,
}


def _file(
    db: TestDb, tenant: uuid.UUID, user: uuid.UUID, batch: uuid.UUID
) -> tuple[uuid.UUID, str]:
    file_id = uuid.uuid4()
    key = f"inbox/{batch}/{file_id}"
    with psycopg.connect(db.url) as conn:
        conn.execute(
            "INSERT INTO assay.batch_files (id, tenant_id, batch_id, kind, file_name, base_name, "
            "size_bytes, sha256, s3_key, content_type, registered_by) VALUES "
            "(%s, %s, %s, 'companion', 'secret-name.json', 'secret-name', 10, %s, %s, "
            "'application/json', %s)",
            (file_id, tenant, batch, "a" * 64, key, user),
        )
    return file_id, key


def test_the_lookups_are_locked_down_security_definers(db: TestDb) -> None:
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT p.proname, p.prosecdef, p.proconfig, r.rolname, p.proacl::text "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_roles r ON r.oid = p.proowner WHERE n.nspname = 'pipeline'"
        ).fetchall()
    assert {r[0] for r in rows} == set(FUNCTIONS)
    for name, definer, config, owner, acl in rows:
        assert definer, name
        assert config == ["search_path=pg_catalog, pg_temp"], name
        assert owner == PIPELINE_LOOKUP, name
        # EXECUTE for one role only (and the owner); not PUBLIC.
        grantees = {entry.split("=")[0] for entry in acl.strip("{}").split(",")}
        assert grantees == {FUNCTIONS[name], PIPELINE_LOOKUP}, (name, acl)


@pytest.mark.parametrize("role", [PLATFORM_READER, PLATFORM_WRITER, "audit_writer", "tss"])
def test_no_other_role_may_call_the_lookups(db: TestDb, role: str) -> None:
    with as_role(db, role) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT pipeline.tenant_for_upload('inbox/x/y')")


def test_the_lookup_owner_reads_only_the_columns_the_lookups_need(db: TestDb) -> None:
    expected = {
        # document_id, attempt and worker_grants: migration 0010.
        "batch_files": {"tenant_id", "s3_key", "status", "registered_at", "document_id"},
        "batches": {"tenant_id", "status", "opened_at"},
        # `content_attempt` since migration 0031 (owner, 2026-12-22), for
        # `stale_vector_tenants()`: an attempt before it has vectors to remove.
        "documents": {"id", "tenant_id", "status", "queued_at", "attempt", "content_attempt"},
        # Migration 0031: which attempts have chunks, and which were already removed. IDs
        # and an attempt number: no digest, no place on a page, no count.
        "chunks": {"tenant_id", "document_id", "attempt"},
        "vector_removals": {"tenant_id", "document_id", "attempt"},
        # Migration 0037: a package's state and times, and a file's key. No kind, no
        # size, no digest, no verdict.
        # `id` since migration 0038: `package_grant()` finds a grant's package by it.
        "packages": {"tenant_id", "status", "created_at", "emptied_at", "id"},
        "package_files": {"tenant_id", "s3_key"},
        # Migration 0038: what `package_grant()` reads of a grant. Not its ID or when it
        # was made.
        "package_grants": {"tenant_id", "package_id", "token_hash", "expires_at", "ended_at"},
        # `attempt` since migration 0011: a document counts as started only if its current
        # attempt has a `start` event.
        # `status` and `text_version_id` since migration 0015 (owner, 2026-11-29), for
        # `worker_text_version()`: whether an attempt's text step passed, and the S3 version
        # it wrote, in a column of its own. Not `detail` (the owner refused that grant), not
        # `id`, not `at` (tests/unit/test_db_stage3b.py tries each).
        "document_events": {
            "tenant_id",
            "document_id",
            "step",
            "attempt",
            "status",
            "text_version_id",
        },
        "worker_grants": {
            "tenant_id",
            "document_id",
            "attempt",
            "token_hash",
            "expires_at",
            "ended_at",
        },
        # Migration 0013: the tenant's page limit and its ceiling, for `worker_limits()`
        # (the owner approved the grant on 2026-11-28). No name and no status.
        # Migration 0014 (P9, approved 2026-11-28): `extraction_model`, the tenant's selected
        # ingest model, for `worker_model()`. Not the answer model.
        # Migration 0044: the two periods, for `tenants_with_records_past_period()`.
        "tenants": {
            "id",
            "max_pages",
            "max_pages_ceiling",
            "extraction_model",
            "commentary_retention_days",
            "summary_retention_days",
        },
        # Migration 0044: IDs, a time and an object's key, which is IDs too. No count, no
        # code, no model and no person.
        "analyses": {"tenant_id", "id", "package_id", "requested_at", "result_key"},
        "envelope_summaries": {"tenant_id", "id", "package_id", "requested_at", "result_key"},
        "record_removals": {"tenant_id", "kind", "record_id"},
        # Migration 0014 (P9): what `worker_model()` reads of the catalog and of which models
        # a tenant may use. No model name, no `enabled_by`.
        "tenant_models": {"tenant_id", "model_id", "job"},
        # Migration 0022 (the catalog deploy; owner, 2026-12-04): a model's two request
        # settings, which `worker_model()` now answers with.
        "ai_models": {
            "id",
            "profile_id",
            "price_in",
            "price_out",
            "jobs",
            "status",
            "strict_tools",
            "long_prompt_tokens",
            # Migration 0028 (owner, 2026-12-13): the two long-prompt prices.
            "long_price_in",
            "long_price_out",
        },
        # Migration 0032 (owner, 2026-12-22): what `worker_envelope_type()` reads. No
        # code, title, hint or kind.
        "field_definitions": {"tenant_id", "id", "name"},
        "form_type_fields": {
            "tenant_id",
            "form_type_id",
            "definition_id",
            "platform_field",
            "required",
            "position",
            "version_from",
            "version_to",
        },
        "envelope_types": {"tenant_id", "id", "status", "version"},
        "envelope_type_forms": {
            "tenant_id",
            "envelope_type_id",
            "form_type_id",
            "form_version",
            "position",
            "version_to",
        },
        "envelope_type_reasons": {"tenant_id", "envelope_type_id", "reason", "version_to"},
        "document_envelopes": {"tenant_id", "document_id", "envelope_type_id"},
    }
    with psycopg.connect(db.url) as conn:
        rows = conn.execute(
            "SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'assay' "
            "AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped "
            "AND has_column_privilege(%s, c.oid, a.attname, 'SELECT')",
            (PIPELINE_LOOKUP,),
        ).fetchall()
        writes = conn.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'assay' AND (has_table_privilege(%s, c.oid, 'INSERT') "
            "OR has_any_column_privilege(%s, c.oid, 'UPDATE'))",
            (PIPELINE_LOOKUP, PIPELINE_LOOKUP),
        ).fetchone()
    found: dict[str, set[str]] = {}
    for table, column in rows:
        found.setdefault(table, set()).add(column)
    assert found == expected
    assert "file_name" not in found["batch_files"]
    assert writes == (0,)


def test_tenant_for_upload_answers_with_the_tenant_only(db: TestDb) -> None:
    s = db.seed
    _, key = _file(db, s.tenant_a, s.user_a, s.batch_a)
    with as_role(db, APP_TENANT) as conn:  # no tenant set: the lookup is all it can do
        assert conn.execute("SELECT pipeline.tenant_for_upload(%s)", (key,)).fetchone() == (
            s.tenant_a,
        )
        assert conn.execute("SELECT pipeline.tenant_for_upload('inbox/nothing')").fetchone() == (
            None,
        )
        # And without a tenant it still sees no row of its own accord.
        assert conn.execute("SELECT count(*) FROM assay.batch_files").fetchone() == (0,)


def test_batch_files_belong_to_one_tenant(db: TestDb) -> None:
    s = db.seed
    _file(db, s.tenant_b, s.user_b, s.batch_b)
    with as_role(db, APP_TENANT, s.tenant_a) as conn:
        names = {r[0] for r in conn.execute("SELECT DISTINCT tenant_id FROM assay.batch_files")}
        assert names <= {s.tenant_a}
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("DELETE FROM assay.batch_files")


def test_one_original_per_hash_in_a_tenant_but_never_across_tenants(db: TestDb) -> None:
    """Condition (g) at the database: the index is per tenant."""
    s = db.seed
    sha = "b" * 64
    with psycopg.connect(db.url) as conn:
        for tenant, user, batch in (
            (s.tenant_a, s.user_a, s.batch_a),
            (s.tenant_b, s.user_b, s.batch_b),
        ):
            conn.execute(
                "INSERT INTO assay.documents (tenant_id, batch_id, uploaded_by, file_name, sha256, "
                "status) VALUES (%s, %s, %s, 'x.pdf', %s, 'processing')",
                (tenant, batch, user, sha),
            )
        with pytest.raises(errors.UniqueViolation):
            conn.execute(
                "INSERT INTO assay.documents (tenant_id, batch_id, uploaded_by, file_name, sha256, "
                "status) VALUES (%s, %s, %s, 'y.pdf', %s, 'processing')",
                (s.tenant_a, s.batch_a, s.user_a, sha),
            )


def test_the_master_step_view_has_no_viewer_and_no_detail(db: TestDb) -> None:
    s = db.seed
    with psycopg.connect(db.url) as conn:
        for step, detail in (
            ("scan", '{"result": "NO_THREATS_FOUND", "error": null}'),
            ("viewed", '{"viewer": "someone@example.test", "ip_address": "198.51.100.7"}'),
        ):
            conn.execute(
                "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
                "VALUES (%s, %s, %s, 'x', %s)",
                (s.tenant_a, s.doc_a, step, detail),
            )
    with as_role(db, PLATFORM_READER) as conn:
        description = conn.execute("SELECT * FROM platform.ingestion_events_v LIMIT 0").description
        columns = [d.name for d in description or []]
        rows = conn.execute(
            "SELECT step FROM platform.ingestion_events_v WHERE document_id = %s", (s.doc_a,)
        ).fetchall()
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM assay.document_events")
    assert columns == [
        "document_id",
        "tenant_id",
        "step",
        "status",
        "at",
        "error_code",
        "error_type",
        # Migration 0012 (owner decision C, 2026-11-27): a `text` event's page counts, so the
        # master view's Text line shows how many pages could not be read. Counts only.
        "pages",
        "pages_native",
        "pages_ocr",
        "pages_unread",
        # Migration 0013 (owner, 2026-11-28): the limit an `inspect` event held a document to
        # when it was rejected for its page count. A number only.
        "page_limit",
        # Migration 0015 (owner's decision 10): what steps 6 to 8 did. Counts only.
        "parts",
        "signers",
        "signing_events",
        "fields",
        "fields_flagged",
        "model_calls",
        "model_retries",
        "review_reasons",
        # Migration 0016 (owner, 2026-11-30, P8): an `embed` event's passages. A count only.
        "chunks",
        # Migration 0019 (G3): a `signers` event's signature stamps. A count only.
        "stamps",
        # Migration 0020 (owner, 2026-12-03): a `signers` event's reason code for the
        # signature check's answer. One of a fixed set of codes, never text.
        "signature_why",
    ]
    assert ("viewed",) not in rows and ("scan",) in rows


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("AccessDenied", "AccessDenied"),
        ("States.Timeout", "States.Timeout"),
        ("Lambda.TooManyRequestsException", "Lambda.TooManyRequestsException"),
        # Anything that is not a plain name is never shown, whatever wrote it.
        ("Access Denied: s3://bucket/originals/x.pdf", None),
        ("x\nJane Smith", None),
        ("A" * 65, None),
        ("", None),
        (None, None),
    ],
)
def test_the_master_step_view_shows_only_a_plain_error_type(
    db: TestDb, stored: str | None, shown: str | None
) -> None:
    """Migration 0009: one more value from `detail`, and only if it is a name."""
    s = db.seed
    with psycopg.connect(db.url) as conn:
        conn.execute("DELETE FROM assay.document_events WHERE step = 'failed'")
        conn.execute(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail) "
            "VALUES (%s, %s, 'failed', 'failed', %s)",
            (
                s.tenant_a,
                s.doc_a,
                json.dumps({"error": "fingerprint_failed", "error_type": stored}),
            ),
        )
    with as_role(db, PLATFORM_READER) as conn:
        row = conn.execute(
            "SELECT error_code, error_type FROM platform.ingestion_events_v "
            "WHERE document_id = %s AND step = 'failed'",
            (s.doc_a,),
        ).fetchone()
    assert row == ("fingerprint_failed", shown)


# Everything that says who may read what, except the view's own column list.
PRIVILEGES = {
    "view": "SELECT pg_get_userbyid(c.relowner), c.relacl::text, c.reloptions::text "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'platform' AND c.relname = 'ingestion_events_v'",
    "policies": "SELECT schemaname, tablename, policyname, roles::text, cmd, qual, with_check "
    "FROM pg_policies ORDER BY 1, 2, 3",
    "tables": "SELECT grantee, table_schema, table_name, privilege_type FROM "
    "information_schema.role_table_grants ORDER BY 1, 2, 3, 4",
    "columns": "SELECT grantee, table_schema, table_name, column_name, privilege_type FROM "
    "information_schema.column_privileges ORDER BY 1, 2, 3, 4, 5",
    "members": "SELECT roleid::regrole::text, member::regrole::text, inherit_option, "
    "set_option FROM pg_auth_members ORDER BY 1, 2",
}


def _privileges(name: str) -> dict[str, list[tuple[object, ...]]]:
    with psycopg.connect(_conninfo(name)) as conn:
        return {key: conn.execute(query).fetchall() for key, query in PRIVILEGES.items()}


def test_migration_0009_adds_one_column_and_changes_no_owner_grant_or_policy(db: TestDb) -> None:
    """Up and down: the view keeps its owner, options and grants; the only new column
    privileges are on `error_type` of that view."""
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0008")
        before = _privileges(name)
        assert before["view"][0][0] == "platform_view_owner"
        _migrate(name, "0009")
        after = _privileges(name)
        assert {k: v for k, v in after.items() if k != "columns"} == {
            k: v for k, v in before.items() if k != "columns"
        }
        added = set(after["columns"]) - set(before["columns"])
        assert set(before["columns"]) <= set(after["columns"])
        assert added and all(
            row[1:4] == ("platform", "ingestion_events_v", "error_type")
            and row[0] in {"platform_reader", "platform_view_owner"}
            for row in added
        ), added
        _migrate(name, "0008", down=True)
        assert _privileges(name) == before
    finally:
        _drop_database(name)


def test_discarded_is_a_document_status(db: TestDb) -> None:
    s = db.seed
    with psycopg.connect(db.url) as conn:
        conn.execute(
            "INSERT INTO assay.documents (tenant_id, batch_id, uploaded_by, file_name, status) "
            "VALUES (%s, %s, %s, 'z.pdf', 'discarded')",
            (s.tenant_a, s.batch_a, s.user_a),
        )
