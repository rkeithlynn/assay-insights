"""Row-level security in Aurora, as `app_tenant` (BUILD_SPEC.md section 6, rule 5).

With `app.tenant_id` set to one tenant, the other tenant's rows cannot be read or written.
Nothing is committed: every transaction is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from psycopg import errors
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from tests.isolation import analysis_seed, envelope_seed, package_seed
from tests.isolation.conftest import Env

AsTenant = Callable[[uuid.UUID | None], Connection]

# Tenant tables app_tenant may read. Each must show no row of another tenant.
READABLE_TABLES = ("users", "batches", "documents", "pages", "chat_conversations", "fraud_scores")


def _pairs(env: Env) -> list[tuple[uuid.UUID, uuid.UUID]]:
    return [(env.tenant_a, env.tenant_b), (env.tenant_b, env.tenant_a)]


def test_a_tenant_sees_only_its_own_tenant_row(env: Env, as_tenant: AsTenant) -> None:
    for own, other in _pairs(env):
        conn = as_tenant(own)
        assert conn.execute(text("SELECT id FROM assay.tenants")).scalars().all() == [own]
        found = conn.execute(text("SELECT id FROM assay.tenants WHERE id = :id"), {"id": other})
        assert found.all() == []


def test_a_tenant_sees_its_own_users_and_not_the_others(env: Env, as_tenant: AsTenant) -> None:
    for own, other in _pairs(env):
        conn = as_tenant(own)
        tenants = conn.execute(text("SELECT DISTINCT tenant_id FROM assay.users")).scalars().all()
        # Provisioning inserted the first admin, so each tenant has at least one user.
        assert tenants == [own]
        count = conn.execute(
            text("SELECT count(*) FROM assay.users WHERE tenant_id = :id"), {"id": other}
        ).scalar_one()
        assert count == 0


@pytest.mark.parametrize("table", READABLE_TABLES)
def test_no_table_shows_another_tenants_rows(env: Env, as_tenant: AsTenant, table: str) -> None:
    assert table in READABLE_TABLES  # the name goes into SQL; it is one of ours
    for own, other in _pairs(env):
        conn = as_tenant(own)
        count = conn.execute(
            text(f"SELECT count(*) FROM assay.{table} WHERE tenant_id = :id"),
            {"id": other},
        ).scalar_one()
        assert count == 0


def test_a_tenant_cannot_insert_rows_for_another(env: Env, as_tenant: AsTenant) -> None:
    for own, other in _pairs(env):
        conn = as_tenant(own)
        with pytest.raises(ProgrammingError) as raised:
            conn.execute(
                text("INSERT INTO assay.batches (tenant_id, opened_by) VALUES (:tid, :uid)"),
                {"tid": other, "uid": uuid.uuid4()},
            )
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege)
        assert "row-level security" in str(raised.value.orig)


def test_a_tenant_cannot_write_the_other_tenants_audit_rows(env: Env, as_tenant: AsTenant) -> None:
    for own, other in _pairs(env):
        conn = as_tenant(own)
        with pytest.raises(ProgrammingError) as raised:
            conn.execute(
                text(
                    "INSERT INTO assay.audit_log (tenant_id, category, action, outcome) "
                    "VALUES (:tid, 'tenant', 'isolation_probe', 'success')"
                ),
                {"tid": other},
            )
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


def test_a_tenant_cannot_read_or_change_another_tenants_page_limit(
    env: Env, as_tenant: AsTenant
) -> None:
    """The tenant page limit (migration 0013): a tenant admin's role sees and changes its own
    tenant's `max_pages`, and the other tenant's row is not there to read or to change."""
    for own, other in _pairs(env):
        conn = as_tenant(own)
        rows = conn.execute(
            text("SELECT id, max_pages, max_pages_ceiling FROM assay.tenants")
        ).all()
        assert [row.id for row in rows] == [own]
        assert 1 <= rows[0].max_pages <= rows[0].max_pages_ceiling
        changed = conn.execute(
            text("UPDATE assay.tenants SET max_pages = 1 WHERE id = :id"), {"id": other}
        )
        assert changed.rowcount == 0
        # The positive control, so that a refusal of everything cannot pass: its own row
        # takes the update (to the value it already has; and nothing here is committed).
        kept = conn.execute(
            text("UPDATE assay.tenants SET max_pages = :pages WHERE id = :id"),
            {"pages": rows[0].max_pages, "id": own},
        )
        assert kept.rowcount == 1


def test_a_tenant_cannot_change_its_own_ceiling(env: Env, as_tenant: AsTenant) -> None:
    """Only the master admin's role sets a tenant's ceiling."""
    for own, _other in _pairs(env):
        conn = as_tenant(own)
        with pytest.raises(ProgrammingError) as raised:
            conn.execute(
                text("UPDATE assay.tenants SET max_pages_ceiling = 1000 WHERE id = :id"),
                {"id": own},
            )
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


def test_chunks_show_no_other_tenants_rows_and_are_not_written_as_a_tenant(
    env: Env, as_tenant: AsTenant
) -> None:
    """`chunks` (migration 0016): a tenant's role reads its own tenant's rows and none of the
    other's, and writes none at all. Only the worker task writes a chunk row, bound to one
    document and one attempt: the row is what a search hit is checked against. (The worker's
    side, and its own row as the positive control, are its probe's.)"""
    for own, other in _pairs(env):
        conn = as_tenant(own)
        # The read itself is allowed, so a refusal of everything cannot pass for isolation.
        own_rows = conn.execute(
            text("SELECT count(*) FROM assay.chunks WHERE tenant_id = :id"), {"id": own}
        ).scalar_one()
        assert own_rows >= 0
        count = conn.execute(
            text("SELECT count(*) FROM assay.chunks WHERE tenant_id = :id"), {"id": other}
        ).scalar_one()
        assert count == 0
        for tenant in (own, other):
            with pytest.raises(ProgrammingError) as raised, conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO assay.chunks (tenant_id, document_id, attempt, chunk_no, "
                        "page_no, char_start, char_end, text_sha256, chunking) "
                        "VALUES (:tid, :doc, 1, 0, 1, 0, 1, :sha, 1)"
                    ),
                    {"tid": tenant, "doc": uuid.uuid4(), "sha": "0" * 64},
                )
            assert isinstance(raised.value.orig, errors.InsufficientPrivilege)
            assert "permission denied" in str(raised.value.orig)


def test_signature_stamps_show_no_other_tenants_rows_and_are_not_written_as_a_tenant(
    env: Env, as_tenant: AsTenant
) -> None:
    """`signature_stamps` (migration 0019): a tenant's role reads its own tenant's rows and
    none of the other's, and writes none at all. Only the worker task writes a stamp row,
    bound to one document and one attempt. (The worker's side, and its own row as the
    positive control, are its probe's.)"""
    for own, other in _pairs(env):
        conn = as_tenant(own)
        # The read itself is allowed, so a refusal of everything cannot pass for isolation.
        own_rows = conn.execute(
            text("SELECT count(*) FROM assay.signature_stamps WHERE tenant_id = :id"),
            {"id": own},
        ).scalar_one()
        assert own_rows >= 0
        count = conn.execute(
            text("SELECT count(*) FROM assay.signature_stamps WHERE tenant_id = :id"),
            {"id": other},
        ).scalar_one()
        assert count == 0
        for tenant in (own, other):
            with pytest.raises(ProgrammingError) as raised, conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO assay.signature_stamps (tenant_id, document_id, attempt, "
                        "page_no, kind, envelope_id, char_start, char_end) "
                        "VALUES (:tid, :doc, 1, 1, 'envelope_id', 'ISOLATION-TEST', 0, 1)"
                    ),
                    {"tid": tenant, "doc": uuid.uuid4()},
                )
            assert isinstance(raised.value.orig, errors.InsufficientPrivilege)
            assert "permission denied" in str(raised.value.orig)


def test_no_tenant_set_shows_nothing(as_tenant: AsTenant) -> None:
    conn = as_tenant(None)
    assert conn.execute(text("SELECT count(*) FROM assay.tenants")).scalar_one() == 0
    assert conn.execute(text("SELECT count(*) FROM assay.users")).scalar_one() == 0


def test_app_tenant_cannot_read_tenant_storage(env: Env, as_tenant: AsTenant) -> None:
    """Only the TSS's database role may read where a tenant's data lives."""
    conn = as_tenant(env.tenant_a)
    with pytest.raises(ProgrammingError) as raised:
        conn.execute(text("SELECT bucket FROM assay.tenant_storage"))
    assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


def test_a_tenant_cannot_read_the_usage_totals(env: Env, as_tenant: AsTenant) -> None:
    """Billing's view (owner, 2026-12-07; migration 0027) is the master roles' alone."""
    conn = as_tenant(env.tenant_a)
    with pytest.raises(ProgrammingError) as raised:
        conn.execute(text("SELECT count(*) FROM platform.ai_usage_totals_v"))
    assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


# --- Envelope types, slice 1 (owner, 2026-12-22; migration 0032) -----------------------------

ENVELOPE_TABLES = (
    "type_codes",
    "field_definitions",
    "form_types",
    "form_type_versions",
    "form_type_fields",
    "envelope_types",
    "envelope_type_versions",
    "envelope_type_forms",
    "envelope_type_reasons",
    "document_envelopes",
    "envelope_type_examples",
)


@pytest.mark.parametrize("table", ENVELOPE_TABLES)
def test_envelope_type_tables_show_no_other_tenants_rows(
    env: Env, as_tenant: AsTenant, table: str
) -> None:
    assert table in ENVELOPE_TABLES  # the name goes into SQL; it is one of ours
    for own, other in _pairs(env):
        count = (
            as_tenant(own)
            .execute(
                text(f"SELECT count(*) FROM assay.{table} WHERE tenant_id = :id"), {"id": other}
            )
            .scalar_one()
        )
        assert count == 0


def test_a_tenant_cannot_take_a_code_or_make_a_definition_for_another(
    env: Env, as_tenant: AsTenant
) -> None:
    for own, other in _pairs(env):
        for statement in (
            "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (:tid, 'ISOTEST', 'form')",
            "INSERT INTO assay.field_definitions (tenant_id, name, kind) "
            "VALUES (:tid, 'Isolation test', 'text')",
        ):
            with pytest.raises(ProgrammingError) as raised:
                as_tenant(own).execute(text(statement), {"tid": other})
            assert isinstance(raised.value.orig, errors.InsufficientPrivilege)
            assert "row-level security" in str(raised.value.orig)


# What the tenant's role has no grant for: a code, a kind and a version's own row are never
# changed, and nothing is deleted.
ENVELOPE_NEVER = (
    "UPDATE assay.type_codes SET code = 'OTHER'",
    "UPDATE assay.form_types SET code = 'OTHER'",
    "UPDATE assay.envelope_types SET code = 'OTHER'",
    "UPDATE assay.field_definitions SET kind = 'date'",
    "UPDATE assay.form_type_versions SET title = 'Other'",
    "UPDATE assay.envelope_type_versions SET title = 'Other'",
    "UPDATE assay.form_type_fields SET required = false",
    *(f"DELETE FROM assay.{table}" for table in ENVELOPE_TABLES),
)


def test_a_code_and_a_version_never_change_and_nothing_is_deleted(
    env: Env, as_tenant: AsTenant
) -> None:
    for statement in ENVELOPE_NEVER:
        with pytest.raises(ProgrammingError) as raised:
            as_tenant(env.tenant_a).execute(text(statement))
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege), statement


def _an_envelope_type(conn: Connection, tenant: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A form and an envelope type at version 1, in a transaction that is rolled back."""
    ids = {}
    for kind, table, versions, column in (
        ("form", "form_types", "form_type_versions", "form_type_id"),
        ("envelope", "envelope_types", "envelope_type_versions", "envelope_type_id"),
    ):
        code = f"ISOTEST{kind[0].upper()}"
        conn.execute(
            text(
                "INSERT INTO assay.type_codes (tenant_id, code, kind) VALUES (:tid, :code, :kind)"
            ),
            {"tid": tenant, "code": code, "kind": kind},
        )
        ids[kind] = conn.execute(
            text(f"INSERT INTO assay.{table} (tenant_id, code) VALUES (:tid, :code) RETURNING id"),
            {"tid": tenant, "code": code},
        ).scalar_one()
        conn.execute(
            text(
                f"INSERT INTO assay.{versions} (tenant_id, {column}, version, title) "
                "VALUES (:tid, :id, 1, 'Isolation test')"
            ),
            {"tid": tenant, "id": ids[kind]},
        )
    return ids["form"], ids["envelope"]


def test_an_envelope_type_cannot_ignore_a_reason_that_is_never_ignored(
    env: Env, as_tenant: AsTenant
) -> None:
    """The platform's ceiling in the database: nothing is committed."""
    conn = as_tenant(env.tenant_a)
    _, envelope = _an_envelope_type(conn, env.tenant_a)
    with pytest.raises(IntegrityError) as raised:
        conn.execute(
            text(
                "INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, "
                "version_from) VALUES (:tid, :type, 'signature_modified', 1)"
            ),
            {"tid": env.tenant_a, "type": envelope},
        )
    assert isinstance(raised.value.orig, errors.CheckViolation)


# The version rules, tried as the tenant's role: each statement must be refused by the
# database itself.
VERSION_RULES = (
    "UPDATE assay.form_types SET version = version + 2 WHERE id = :form",
    "UPDATE assay.envelope_types SET version = version + 2 WHERE id = :envelope",
    "INSERT INTO assay.form_type_versions (tenant_id, form_type_id, version, title) "
    "VALUES (:tid, :form, 2, 'Next')",
    "INSERT INTO assay.form_type_fields (tenant_id, form_type_id, platform_field, position, "
    "version_from) VALUES (:tid, :form, 'loan_amount', 0, 2)",
    "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
    "built_in_form, version_from, version_to) VALUES (:tid, :envelope, 0, 'paystub', 1, 2)",
)


def test_the_database_holds_the_version_rules_for_the_tenants_role(
    env: Env, as_tenant: AsTenant
) -> None:
    for statement in VERSION_RULES:
        conn = as_tenant(env.tenant_a)
        form, envelope = _an_envelope_type(conn, env.tenant_a)
        with pytest.raises(IntegrityError) as raised:
            conn.execute(text(statement), {"tid": env.tenant_a, "form": form, "envelope": envelope})
        assert isinstance(raised.value.orig, errors.CheckViolation), statement
    # And a version with no row of its own cannot be committed.
    conn = as_tenant(env.tenant_a)
    form, _ = _an_envelope_type(conn, env.tenant_a)
    conn.execute(text("UPDATE assay.form_types SET version = 2 WHERE id = :id"), {"id": form})
    with pytest.raises(IntegrityError) as raised:
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert isinstance(raised.value.orig, errors.CheckViolation)


# --- The same tables, asked of real rows (owner, 2026-12-23) ---------------------------------
#
# Each test tenant holds one row in every one of the eleven tables, written once by
# `envelope_seed` (the `envelope_rows` fixture). Until then the checks above were true of
# empty tables, whatever the policies said.


@pytest.mark.parametrize("table", ENVELOPE_TABLES)
def test_each_tenant_has_envelope_rows_and_sees_only_its_own(
    env: Env, as_tenant: AsTenant, envelope_rows: None, table: str
) -> None:
    assert table in ENVELOPE_TABLES  # the name goes into SQL; it is one of ours
    for own, other in _pairs(env):
        conn = as_tenant(own)
        tenants = (
            conn.execute(text(f"SELECT DISTINCT tenant_id FROM assay.{table}")).scalars().all()
        )
        # It has rows of the table, and every row it sees is its own. The other tenant has
        # rows of it too: the same line holds for it, with the pair the other way round.
        assert tenants == [own], table
        count = conn.execute(
            text(f"SELECT count(*) FROM assay.{table} WHERE tenant_id = :id"), {"id": other}
        ).scalar_one()
        assert count == 0, table


# The seed's rows a session can name by something fixed: the table, the column, the value.
SEEDED = (
    ("field_definitions", "name", envelope_seed.FIELD_NAME),
    ("form_types", "code", envelope_seed.FORM_CODE),
    ("envelope_types", "code", envelope_seed.ENVELOPE_CODE),
)
# A change the tenant's role holds the grant for, tried on a row of the other tenant.
REACHES = {
    "field_definitions": "UPDATE assay.field_definitions SET status = 'active' WHERE id = :id",
    "form_types": "UPDATE assay.form_types SET status = 'active' WHERE id = :id",
    "envelope_types": "UPDATE assay.envelope_types SET status = 'active' WHERE id = :id",
}


def _seeded(conn: Connection) -> dict[str, uuid.UUID]:
    """The IDs of the session's own tenant's seeded rows."""
    found = {}
    for table, column, value in SEEDED:
        ids = (
            conn.execute(
                text(f"SELECT id FROM assay.{table} WHERE {column} = :value"), {"value": value}
            )
            .scalars()
            .all()
        )
        # Exactly its own: a second one would be another tenant's seeded row.
        assert len(ids) == 1, table
        found[table] = ids[0]
    return found


def test_a_tenant_cannot_read_or_change_another_tenants_envelope_rows_by_their_ids(
    env: Env, as_tenant: AsTenant, envelope_rows: None
) -> None:
    for own, other in _pairs(env):
        theirs = _seeded(as_tenant(other))
        conn = as_tenant(own)
        assert set(theirs.values()).isdisjoint(_seeded(conn).values())
        for table, row_id in theirs.items():
            seen = conn.execute(
                text(f"SELECT count(*) FROM assay.{table} WHERE id = :id"), {"id": row_id}
            ).scalar_one()
            assert seen == 0, table
            # The statement is allowed, and finds no row to change.
            assert conn.execute(text(REACHES[table]), {"id": row_id}).rowcount == 0, table


def test_a_tenant_cannot_use_another_tenants_form_or_envelope_type(
    env: Env, as_tenant: AsTenant, envelope_rows: None
) -> None:
    """A row of its own that names the other tenant's form, and its own document given the
    other tenant's envelope type: each is refused by the database, whose foreign keys carry
    the tenant. Nothing is committed."""
    for own, other in _pairs(env):
        theirs = _seeded(as_tenant(other))
        mine = _seeded(as_tenant(own))
        attempts = (
            (
                "INSERT INTO assay.envelope_type_forms (tenant_id, envelope_type_id, position, "
                "form_type_id, form_version, version_from) "
                "VALUES (:tid, :envelope, 1, :form, 1, 1)",
                {"tid": own, "envelope": mine["envelope_types"], "form": theirs["form_types"]},
            ),
            (
                "UPDATE assay.document_envelopes SET envelope_type_id = :envelope "
                "WHERE document_id = :document",
                {
                    "envelope": theirs["envelope_types"],
                    "document": envelope_seed.document_id(own),
                },
            ),
        )
        for statement, values in attempts:
            with pytest.raises(IntegrityError) as raised:
                as_tenant(own).execute(text(statement), values)
            assert isinstance(raised.value.orig, errors.ForeignKeyViolation), statement


# --- Contract Analysis (migration 0033; owner, 2026-12-25) ---------------------------------------
#
# Each test tenant holds a row in every one of the four tables, written once by
# `analysis_seed` (the `analysis_rows` fixture): an analysis that failed before any model
# was called, its one document, one finding of code's own, and a model it does not allow.

ANALYSIS_TABLES = (
    "tenant_analysis_models",
    "analyses",
    "analysis_documents",
    "analysis_findings",
)


@pytest.mark.parametrize("table", ANALYSIS_TABLES)
def test_each_tenant_has_analysis_rows_and_sees_only_its_own(
    env: Env, as_tenant: AsTenant, analysis_rows: None, table: str
) -> None:
    assert table in ANALYSIS_TABLES  # the name goes into SQL; it is one of ours
    for own, other in _pairs(env):
        conn = as_tenant(own)
        tenants = (
            conn.execute(text(f"SELECT DISTINCT tenant_id FROM assay.{table}")).scalars().all()
        )
        # It has rows of the table, and every row it sees is its own. The other tenant has
        # rows of it too: the same line holds for it, with the pair the other way round.
        assert tenants == [own], table
        count = conn.execute(
            text(f"SELECT count(*) FROM assay.{table} WHERE tenant_id = :id"), {"id": other}
        ).scalar_one()
        assert count == 0, table


# Where the other tenant's seeded analysis would show, by its ID.
ANALYSIS_BY_ID = (
    ("analyses", "id"),
    ("analysis_documents", "analysis_id"),
    ("analysis_findings", "analysis_id"),
)
# The one change the tenant's role holds a grant for in the four tables: which models it
# allows. Tried on the other tenant's rows.
DISALLOW = (
    "UPDATE assay.tenant_analysis_models SET allowed = false, selectable_id = NULL, "
    "is_default = false, updated_at = now() WHERE tenant_id = :id"
)


def test_a_tenant_cannot_read_or_change_another_tenants_analysis_rows(
    env: Env, as_tenant: AsTenant, analysis_rows: None
) -> None:
    for own, other in _pairs(env):
        theirs = analysis_seed.analysis_id(other)
        assert theirs != analysis_seed.analysis_id(own)
        # The other tenant sees its own seeded analysis in each table: what follows is not
        # true of rows that are not there.
        for table, column in ANALYSIS_BY_ID:
            seen = (
                as_tenant(other)
                .execute(
                    text(f"SELECT count(*) FROM assay.{table} WHERE {column} = :id"),
                    {"id": theirs},
                )
                .scalar_one()
            )
            assert seen == 1, table
        conn = as_tenant(own)
        for table, column in ANALYSIS_BY_ID:
            seen = conn.execute(
                text(f"SELECT count(*) FROM assay.{table} WHERE {column} = :id"), {"id": theirs}
            ).scalar_one()
            assert seen == 0, table
        # The statement is allowed, and finds no row of the other tenant to change.
        assert conn.execute(text(DISALLOW), {"id": other}).rowcount == 0


def test_a_tenant_cannot_write_an_analysis_row_for_another(
    env: Env, as_tenant: AsTenant, analysis_rows: None
) -> None:
    """Each of the four tables refuses a row that names another tenant, by row-level
    security. The values are the session's own tenant's, so nothing else stands in the way."""
    for own, other in _pairs(env):
        mine = as_tenant(own)
        user = mine.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
        model = mine.execute(
            text("SELECT id FROM assay.ai_models ORDER BY id LIMIT 1")
        ).scalar_one()
        values = {
            "tid": other,
            "user": user,
            "model": model,
            "analysis": analysis_seed.analysis_id(own),
            "document": analysis_seed.document_id(own),
        }
        for statement in (
            "INSERT INTO assay.tenant_analysis_models (tenant_id, model_id, allowed) "
            "VALUES (:tid, :model, false)",
            "INSERT INTO assay.analyses (tenant_id, requested_by, status, model_id, documents, "
            "pages, check_version, error_code) "
            "VALUES (:tid, :user, 'failed', :model, 1, 0, 1, 'isolation_test')",
            "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, document_id, "
            "attempt) VALUES (:tid, :analysis, 2, :document, 1)",
            "INSERT INTO assay.analysis_findings (tenant_id, analysis_id, seq, code, subject, "
            "kind, source, evidence, check_version) VALUES (:tid, :analysis, 2, "
            "'other_concern', 'other', 'concern', 'code', CAST('{}' AS jsonb), 1)",
        ):
            with pytest.raises(ProgrammingError) as raised:
                as_tenant(own).execute(text(statement), values)
            assert isinstance(raised.value.orig, errors.InsufficientPrivilege), statement
            assert "row-level security" in str(raised.value.orig), statement


def test_a_tenant_cannot_use_another_tenants_analysis_or_document(
    env: Env, as_tenant: AsTenant, analysis_rows: None
) -> None:
    """A finding or a document row of its own that names the other tenant's analysis, and
    its own analysis given the other tenant's document: each is refused by the database,
    whose foreign keys carry the tenant. Nothing is committed."""
    for own, other in _pairs(env):
        attempts = (
            (
                "INSERT INTO assay.analysis_findings (tenant_id, analysis_id, seq, code, "
                "subject, kind, source, evidence, check_version) VALUES (:tid, :analysis, 2, "
                "'other_concern', 'other', 'concern', 'code', CAST('{}' AS jsonb), 1)",
                {"tid": own, "analysis": analysis_seed.analysis_id(other)},
            ),
            (
                "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, "
                "document_id, attempt) VALUES (:tid, :analysis, 2, :document, 1)",
                {
                    "tid": own,
                    "analysis": analysis_seed.analysis_id(other),
                    "document": analysis_seed.document_id(own),
                },
            ),
            (
                "INSERT INTO assay.analysis_documents (tenant_id, analysis_id, seq, "
                "document_id, attempt) VALUES (:tid, :analysis, 2, :document, 1)",
                {
                    "tid": own,
                    "analysis": analysis_seed.analysis_id(own),
                    "document": analysis_seed.document_id(other),
                },
            ),
        )
        for statement, values in attempts:
            with pytest.raises(IntegrityError) as raised:
                as_tenant(own).execute(text(statement), values)
            assert isinstance(raised.value.orig, errors.ForeignKeyViolation), statement


# What the tenant's role has no grant for: an analysis, its documents and its findings are
# never changed, a model row never changes whose it is, and nothing is deleted.
ANALYSIS_NEVER = (
    "UPDATE assay.analyses SET status = 'complete'",
    "UPDATE assay.analyses SET findings = 0",
    "UPDATE assay.analysis_documents SET attempt = 2",
    "UPDATE assay.analysis_findings SET code = 'name_differs'",
    "UPDATE assay.analysis_findings SET evidence = CAST('{}' AS jsonb)",
    "UPDATE assay.tenant_analysis_models SET model_id = model_id",
    "UPDATE assay.tenant_analysis_models SET tenant_id = tenant_id",
    *(f"DELETE FROM assay.{table}" for table in ANALYSIS_TABLES),
)


def test_an_analysis_never_changes_and_nothing_of_it_is_deleted(
    env: Env, as_tenant: AsTenant, analysis_rows: None
) -> None:
    for statement in ANALYSIS_NEVER:
        with pytest.raises(ProgrammingError) as raised:
            as_tenant(env.tenant_a).execute(text(statement))
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege), statement


# --- Draft packages and the Envelope summary (migrations 0036 to 0044) ---------------------------
#
# Each test tenant holds a row in every one of the six tables, written once by `package_seed`
# (the `package_rows` fixture): a package that has ended and been emptied, its one file, its
# ended grant, the record of a read, a summary that was not made, and a removal's record.

PACKAGE_TABLES = (
    "packages",
    "package_files",
    "package_grants",
    "package_reads",
    "envelope_summaries",
    "record_removals",
)


@pytest.mark.parametrize("table", PACKAGE_TABLES)
def test_each_tenant_has_package_rows_and_sees_only_its_own(
    env: Env, as_tenant: AsTenant, package_rows: None, table: str
) -> None:
    assert table in PACKAGE_TABLES  # the name goes into SQL; it is one of ours
    column = "id" if table == "packages" else "package_id"
    for own, other in _pairs(env):
        theirs = {"tenant": other, "package": package_seed.package_id(other)}
        # The other tenant has the row: what follows is not true of a row that is not there.
        found = text(f"SELECT count(*) FROM assay.{table} WHERE {column} = :package")
        assert as_tenant(other).execute(found, theirs).scalar_one() >= 1, table
        conn = as_tenant(own)
        tenants = (
            conn.execute(text(f"SELECT DISTINCT tenant_id FROM assay.{table}")).scalars().all()
        )
        assert tenants == [own], table
        assert conn.execute(found, theirs).scalar_one() == 0, table


# Every change the tenant's role holds a grant for in the six tables, tried on the other
# tenant's rows: each is allowed as a statement and finds nothing to change.
PACKAGE_CHANGES = (
    "UPDATE assay.packages SET status = 'ready', reason = NULL, ended_at = NULL, "
    "emptied_at = NULL WHERE id = :package",
    "UPDATE assay.package_files SET status = 'clean', removed_at = NULL, seen_gone_at = NULL "
    "WHERE package_id = :package",
    "UPDATE assay.package_grants SET ended_at = NULL WHERE package_id = :package",
)


def test_a_tenant_changes_nothing_of_another_tenants_package(
    env: Env, as_tenant: AsTenant, package_rows: None
) -> None:
    for own, other in _pairs(env):
        for statement in PACKAGE_CHANGES:
            changed = as_tenant(own).execute(
                text(statement), {"package": package_seed.package_id(other)}
            )
            assert changed.rowcount == 0, statement


# A row in each of the six for the tenant `:tid`, of the package `:package`.
PACKAGE_INSERTS = (
    "INSERT INTO assay.package_files (id, tenant_id, package_id, kind, media_type, size_bytes, "
    "sha256, s3_key) VALUES (:id, :tid, :package, 'other', 'application/pdf', 1, :hash, :key)",
    "INSERT INTO assay.package_grants (tenant_id, package_id, token_hash, expires_at) "
    "VALUES (:tid, :package, :hash, now())",
    "INSERT INTO assay.package_reads (tenant_id, package_id, outcome) "
    "VALUES (:tid, :package, 'read')",
    "INSERT INTO assay.envelope_summaries (tenant_id, package_id, requested_by, status, "
    "model_id, pages, wording_version, error_code) "
    "VALUES (:tid, :package, :user, 'failed', :model, 0, 1, 'isolation_test')",
    "INSERT INTO assay.record_removals (tenant_id, kind, record_id, package_id) "
    "VALUES (:tid, 'commentary', :id, :package)",
)
A_PACKAGE = (
    "INSERT INTO assay.packages (tenant_id, created_by, file_days, links_expire_at) "
    "VALUES (:tid, :user, 1, now())"
)


def _package_values(
    as_tenant: AsTenant, own: uuid.UUID, tid: uuid.UUID, package: uuid.UUID
) -> dict[str, object]:
    mine = as_tenant(own)
    new = uuid.uuid4()
    return {
        "tid": tid,
        "package": package,
        "id": new,
        "key": f"uploads/{package}/{new}",
        "hash": new.hex * 2,
        "user": mine.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one(),
        "model": mine.execute(
            text("SELECT id FROM assay.ai_models ORDER BY id LIMIT 1")
        ).scalar_one(),
    }


def test_a_tenant_cannot_write_a_package_row_for_another(
    env: Env, as_tenant: AsTenant, package_rows: None
) -> None:
    """Each of the six tables refuses a row that names another tenant, by row-level
    security."""
    for own, other in _pairs(env):
        values = _package_values(as_tenant, own, other, package_seed.package_id(own))
        for statement in (A_PACKAGE, *PACKAGE_INSERTS):
            with pytest.raises(ProgrammingError) as raised:
                as_tenant(own).execute(text(statement), values)
            assert isinstance(raised.value.orig, errors.InsufficientPrivilege), statement
            assert "row-level security" in str(raised.value.orig), statement


def test_a_tenant_cannot_use_another_tenants_package(
    env: Env, as_tenant: AsTenant, package_rows: None
) -> None:
    """A row of its own that names the other tenant's package is refused by the database,
    whose foreign keys carry the tenant; an analysis of it too. Nothing is committed."""
    analysis = (
        "INSERT INTO assay.analyses (tenant_id, requested_by, status, model_id, documents, "
        "pages, check_version, error_code, package_id) "
        "VALUES (:tid, :user, 'failed', :model, 1, 0, 1, 'isolation_test', :package)"
    )
    for own, other in _pairs(env):
        values = _package_values(as_tenant, own, own, package_seed.package_id(other))
        for statement in (*PACKAGE_INSERTS, analysis):
            with pytest.raises(IntegrityError) as raised:
                as_tenant(own).execute(text(statement), values)
            assert isinstance(raised.value.orig, errors.ForeignKeyViolation), statement


# What the tenant's role has no grant for: whose a package is and how long its files are
# kept, what a file is and where, a grant's end moved, any change of a read's, a summary's
# or a removal's record; and nothing is deleted.
PACKAGE_NEVER = (
    "UPDATE assay.packages SET file_days = 30",
    "UPDATE assay.packages SET tenant_id = tenant_id",
    "UPDATE assay.packages SET links_expire_at = now()",
    "UPDATE assay.package_files SET kind = 'envelope'",
    "UPDATE assay.package_files SET s3_key = s3_key",
    "UPDATE assay.package_grants SET expires_at = now()",
    "UPDATE assay.package_grants SET token_hash = token_hash",
    "UPDATE assay.package_reads SET outcome = 'read'",
    "UPDATE assay.envelope_summaries SET status = 'complete'",
    "UPDATE assay.envelope_summaries SET result_key = NULL",
    "UPDATE assay.record_removals SET removed_at = now()",
    *(f"DELETE FROM assay.{table}" for table in PACKAGE_TABLES),
)


def test_what_is_recorded_of_a_package_never_changes_and_nothing_is_deleted(
    env: Env, as_tenant: AsTenant, package_rows: None
) -> None:
    for statement in PACKAGE_NEVER:
        with pytest.raises(ProgrammingError) as raised:
            as_tenant(env.tenant_a).execute(text(statement))
        assert isinstance(raised.value.orig, errors.InsufficientPrivilege), statement


# --- A tenant's profile (migration 0029; owner, 2026-12-13) --------------------------------------

# Every database role but the tenant's own and the tables' owner (assay_db.roles).
NOT_THE_TENANTS_OWN = (
    "app_worker",
    "platform_reader",
    "platform_writer",
    "platform_view_owner",
    "pipeline_lookup",
    "audit_writer",
    "auth_event_recorder",
    "tss",
)


def test_a_tenant_reads_and_changes_its_own_profile_and_not_the_others(
    env: Env, as_tenant: AsTenant
) -> None:
    """One profile a tenant: its own is the only row there is for it, to read or to change."""
    for own, other in _pairs(env):
        conn = as_tenant(own)
        rows = conn.execute(text("SELECT tenant_id, display_name FROM assay.tenant_profile")).all()
        assert [row.tenant_id for row in rows] == [own]
        assert rows[0].display_name
        count = conn.execute(
            text("SELECT count(*) FROM assay.tenant_profile WHERE tenant_id = :id"), {"id": other}
        ).scalar_one()
        assert count == 0
        changed = conn.execute(
            text("UPDATE assay.tenant_profile SET display_name = 'Taken' WHERE tenant_id = :id"),
            {"id": other},
        )
        assert changed.rowcount == 0
        # The positive control, so that a refusal of everything cannot pass: its own row
        # takes the update (to the name it already has; and nothing here is committed).
        kept = conn.execute(
            text("UPDATE assay.tenant_profile SET display_name = :name WHERE tenant_id = :id"),
            {"name": rows[0].display_name, "id": own},
        )
        assert kept.rowcount == 1


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO assay.tenant_profile (tenant_id, display_name) "
        "VALUES (gen_random_uuid(), 'Isolation test')",
        "DELETE FROM assay.tenant_profile",
        "UPDATE assay.tenant_profile SET tenant_id = gen_random_uuid()",
        "UPDATE assay.tenant_profile SET country = 'US'",
        # The legal name is the master admin's to change, never the tenant's own.
        "UPDATE assay.tenants SET name = 'Renamed by itself'",
    ],
)
def test_a_tenant_adds_and_removes_no_profile_and_never_changes_its_key_or_its_legal_name(
    env: Env, as_tenant: AsTenant, statement: str
) -> None:
    with pytest.raises(ProgrammingError) as raised:
        as_tenant(env.tenant_a).execute(text(statement))
    assert isinstance(raised.value.orig, errors.InsufficientPrivilege)


@pytest.mark.parametrize("role", NOT_THE_TENANTS_OWN)
def test_no_role_but_the_tenants_own_can_read_an_ein(as_tenant: AsTenant, role: str) -> None:
    """Read from the deployed database's own grants: no master role, view owner, lookup role
    or worker has the `ein` column, or the table. (Any role may ask what another may do.)"""
    row = (
        as_tenant(None)
        .execute(
            text(
                "SELECT has_column_privilege(:role, 'assay.tenant_profile', 'ein', 'SELECT'), "
                "has_column_privilege(:role, 'assay.tenant_profile', 'ein', 'UPDATE'), "
                "has_table_privilege(:role, 'assay.tenant_profile', 'SELECT')"
            ),
            {"role": role},
        )
        .one()
    )
    assert tuple(row) == (False, False, False), role


def test_what_master_roles_read_of_a_profile_has_the_last_four_digits_and_no_ein(
    as_tenant: AsTenant,
) -> None:
    conn = as_tenant(None)
    columns = (
        conn.execute(
            text(
                "SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'platform' "
                "AND c.relname = 'tenant_profiles_v' AND a.attnum > 0 AND NOT a.attisdropped"
            )
        )
        .scalars()
        .all()
    )
    assert "ein_last4" in columns and "display_name" in columns
    assert "ein" not in columns
    # And the view is not the tenant role's to read: master roles only.
    with pytest.raises(ProgrammingError) as raised:
        conn.execute(text("SELECT count(*) FROM platform.tenant_profiles_v"))
    assert isinstance(raised.value.orig, errors.InsufficientPrivilege)
