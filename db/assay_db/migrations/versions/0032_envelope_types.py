"""Envelope types, slice 1: field definitions, forms and envelope types, with versions.

Revision ID: 0032
Revises: 0031

Owner, 2026-12-22 (`proposals/envelope-types-slice-1.md`, approved with the changes of its
part 14).

1. **Eleven tables**, each with `tenant_id` and forced row-level security, in place of the
   demo's four (`0026`):
   - `type_codes`: a code a tenant has taken, for a form or for an envelope type. One
     namespace; insert-only.
   - `field_definitions`: a field of the tenant, shared by every form that uses it.
   - `form_types`, `form_type_versions`, `form_type_fields`: a form, what each of its
     versions says of it, and its uses of fields by version.
   - `envelope_types`, `envelope_type_versions`, `envelope_type_forms`,
     `envelope_type_reasons`: the same for an envelope type, with its forms in order and the
     reasons for review it ignores.
   - `document_envelopes`: a document's envelope type as it stands.
   - `envelope_type_examples`: a document a person gave a type. Insert-only.
   And `batches.envelope_type_id`: a type chosen for a batch at upload.
2. **An earlier version is read back whole.** What a version says is stored by version: a
   title, title hints and total pages in the version's own row; fields, forms and ignored
   reasons as rows that hold from `version_from` until `version_to`.
3. **The database holds the version rules, for every role** (triggers): a type is made at
   version 1; its version rises by exactly one; a transaction cannot end with a version that
   has no row of its own; a version's row is written once, for the current version, and
   never changed; a range row begins at the current version; **`version_to` is set once, to
   the current version, and nothing else of a range row ever changes.** And: a definition's
   `sensitive` never goes back to false.
4. `app_tenant` reads and adds in its own tenant; it updates only a status, a version
   pointer, a `version_to`, a definition's name, `sensitive` and status, and a document's
   assignment; **it deletes nothing, and no code or kind is in any UPDATE grant.**
5. `pipeline.worker_envelope_type()` replaces `pipeline.worker_document_type()`: for a bound
   worker session, its document's active envelope type, that type's version, the names of
   the required fields of its forms and the reasons it ignores. The same owner
   (`pipeline_lookup`), search path and grant (`app_worker`) as its predecessor; the worker
   reads none of the tables.
6. **The demo's rows are moved**, then its four tables and its function are dropped.
   `migrator` sees no tenant's rows, so for the move it gives itself policies on the tables
   it reads and writes **and drops every one before it ends**. Row-level security is never
   switched off. A demo type becomes a form with the same ID and code at version 1, and an
   envelope type of that one form with a code of its own (`E` before the form's code where
   that fits and is free, else `E` and a number). Fields that are not retired become field
   definitions (one for each different name and kind in the tenant; `number` becomes
   `integer`) and the form's uses of them; ignored reasons that are not retired become the
   envelope type's; an assignment becomes the document's row and, where it names a type, an
   example. The move logs counts only.

No master role and no view in schema `platform` has any of it.

**The downgrade** puts the demo's four tables and its function back (as `0026` made them)
and moves the rows back. It is refused while an envelope type holds anything but exactly one
of the tenant's forms, or a form uses one of the platform's fields: the demo's tables cannot
hold either.
"""

from __future__ import annotations

import importlib.util
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

log = logging.getLogger("alembic.runtime.migration")

# Frozen with this revision on purpose. Role names match assay_db.roles; the lists match
# assay_schemas.envelopes and assay_db.models (a test holds the three alike).
OWNER = "pipeline_lookup"
WORKER = "app_worker"
TENANT = "app_tenant"
MIGRATOR = "migrator"

IGNORABLE = (
    "signature_unchecked",
    "signing_times_disagree",
    "low_split_confidence",
    "ungrounded_value",
    "value_under_another_label",
    "role_term_differs",
    "value_beside_a_blank",
)
KINDS = ("text", "date", "amount", "integer", "code", "percent")
STATUSES = ("active", "retired")
CODE_KINDS = ("form", "envelope")
BUILT_IN_FORMS = ("loan_application", "paystub", "id_document", "audit_trail", "general_form")
LOOK_ALIKE_CODES = ("PAYSTUB", "IDDOCUMENT", "AUDITTRAIL")
ORIGINS = ("assigned", "upload", "cleared")
EXAMPLE_ORIGINS = ("assigned", "upload")
PLATFORM_FIELDS = (
    "applicant_name",
    "applicant_date_of_birth",
    "applicant_ssn",
    "applicant_address",
    "applicant_phone",
    "applicant_email",
    "co_applicant_name",
    "employer_name",
    "annual_income",
    "monthly_income",
    "loan_number",
    "loan_amount",
    "loan_term_months",
    "interest_rate",
    "loan_purpose",
    "property_address",
    "application_date",
    "bank_account_number",
    "bank_routing_number",
    "employee_name",
    "employee_ssn",
    "pay_period_start",
    "pay_period_end",
    "pay_date",
    "gross_pay",
    "deductions",
    "net_pay",
    "ytd_gross_pay",
    "ytd_net_pay",
    "deposit_account_number",
    "full_name",
    "document_type",
    "document_number",
    "date_of_birth",
    "issue_date",
    "expiry_date",
    "issuing_authority",
    "address",
)
NAME_KEY = "btrim(regexp_replace(lower(name), '[^0-9a-z]+', ' ', 'g'))"
PAGES = (
    "(pages_min IS NULL OR pages_min BETWEEN 1 AND 1000) AND "
    "(pages_max IS NULL OR pages_max BETWEEN 1 AND 1000) AND "
    "(pages_min IS NULL OR pages_max IS NULL OR pages_min <= pages_max)"
)
RANGE = "version_from >= 1 AND (version_to IS NULL OR version_to > version_from)"

TABLES = (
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
DEMO_TABLES = (
    "document_types",
    "document_type_fields",
    "document_type_reasons",
    "document_type_assignments",
)
OWN = "tenant_id = assay.current_tenant_id()"
TENANT_POLICY = "app_tenant_own_tenant"
LOOKUP_POLICY = "pipeline_lookup_read"
# app_tenant's grants: SELECT and INSERT; UPDATE by column only; no DELETE. No code, kind,
# key or version's own row is ever changed in place.
TENANT_GRANTS = {
    "type_codes": "SELECT, INSERT",
    "field_definitions": "SELECT, INSERT, UPDATE (name, sensitive, status, updated_at)",
    "form_types": "SELECT, INSERT, UPDATE (status, version)",
    "form_type_versions": "SELECT, INSERT",
    "form_type_fields": "SELECT, INSERT, UPDATE (version_to)",
    "envelope_types": "SELECT, INSERT, UPDATE (status, version)",
    "envelope_type_versions": "SELECT, INSERT",
    "envelope_type_forms": "SELECT, INSERT, UPDATE (version_to)",
    "envelope_type_reasons": "SELECT, INSERT, UPDATE (version_to)",
    "document_envelopes": (
        "SELECT, INSERT, UPDATE (envelope_type_id, origin, assigned_by, assigned_at)"
    ),
    "envelope_type_examples": "SELECT, INSERT",
}
# What worker_envelope_type() reads, and nothing else of these tables.
LOOKUP_COLUMNS = {
    "field_definitions": "tenant_id, id, name",
    "form_type_fields": (
        "tenant_id, form_type_id, definition_id, platform_field, required, position, "
        "version_from, version_to"
    ),
    "envelope_types": "tenant_id, id, status, version",
    "envelope_type_forms": (
        "tenant_id, envelope_type_id, form_type_id, form_version, position, version_to"
    ),
    "envelope_type_reasons": "tenant_id, envelope_type_id, reason, version_to",
    "document_envelopes": "tenant_id, document_id, envelope_type_id",
}

OLD_FUNCTION = "pipeline.worker_document_type()"
FUNCTION = "pipeline.worker_envelope_type()"
WORKER_ENVELOPE_TYPE = """
CREATE FUNCTION pipeline.worker_envelope_type()
RETURNS TABLE (
    envelope_type_id uuid, version integer, required_fields text[], ignored_reasons text[]
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT t.id,
           t.version,
           ARRAY(
               SELECT COALESCE(fd.name, f.platform_field)
               FROM assay.envelope_type_forms ef
               JOIN assay.form_type_fields f
                 ON f.tenant_id = ef.tenant_id AND f.form_type_id = ef.form_type_id
                AND f.version_from <= ef.form_version
                AND (f.version_to IS NULL OR f.version_to > ef.form_version)
               LEFT JOIN assay.field_definitions fd
                 ON fd.tenant_id = f.tenant_id AND fd.id = f.definition_id
               WHERE ef.tenant_id = t.tenant_id AND ef.envelope_type_id = t.id
                 AND ef.version_to IS NULL AND f.required
               ORDER BY ef.position, f.position, 1
           ),
           ARRAY(
               SELECT r.reason FROM assay.envelope_type_reasons r
               WHERE r.tenant_id = t.tenant_id AND r.envelope_type_id = t.id
                 AND r.version_to IS NULL
               ORDER BY r.reason
           )
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    JOIN assay.document_envelopes a
      ON a.tenant_id = g.tenant_id AND a.document_id = g.document_id
    JOIN assay.envelope_types t ON t.tenant_id = a.tenant_id AND t.id = a.envelope_type_id
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt
      AND t.status = 'active'
$$
"""

# --- The version rules, held by the database for every role -------------------------------------
#
# Each function runs as whoever writes the row (no SECURITY DEFINER): it reads the row's own
# type, which that role sees under its own policy. The names in TG_ARGV are this file's own.

GUARDS = (
    """
CREATE FUNCTION assay.type_version_rises() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.version <> 1 THEN
            RAISE EXCEPTION 'a type is made at version 1' USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.version <> OLD.version AND NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'a version rises by exactly one' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
""",
    """
CREATE FUNCTION assay.type_version_is_recorded() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    found boolean;
BEGIN
    EXECUTE format(
        'SELECT EXISTS (SELECT 1 FROM assay.%I v WHERE v.tenant_id = $1 AND v.%I = $2 '
        'AND v.version = $3)', TG_ARGV[0], TG_ARGV[1])
    INTO found USING NEW.tenant_id, NEW.id, NEW.version;
    IF NOT found THEN
        RAISE EXCEPTION 'a version has no row of its own' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END $$
""",
    """
CREATE FUNCTION assay.current_type_version(parent text, tenant uuid, type_id uuid)
RETURNS integer
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    current integer;
BEGIN
    EXECUTE format('SELECT version FROM assay.%I WHERE tenant_id = $1 AND id = $2', parent)
    INTO current USING tenant, type_id;
    RETURN current;
END $$
""",
    """
CREATE FUNCTION assay.version_row_is_written_once() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    current integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'a version''s row is never changed' USING ERRCODE = 'check_violation';
    END IF;
    current := assay.current_type_version(
        TG_ARGV[0], NEW.tenant_id, (to_jsonb(NEW) ->> TG_ARGV[1])::uuid);
    IF current IS NULL OR NEW.version <> current THEN
        RAISE EXCEPTION 'a version''s row is written for the current version'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
""",
    """
CREATE FUNCTION assay.range_row_follows_its_type() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    current integer;
BEGIN
    current := assay.current_type_version(
        TG_ARGV[0], NEW.tenant_id, (to_jsonb(NEW) ->> TG_ARGV[1])::uuid);
    IF TG_OP = 'INSERT' THEN
        IF current IS NULL OR NEW.version_from <> current OR NEW.version_to IS NOT NULL THEN
            RAISE EXCEPTION 'a row begins at its type''s current version'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.version_to IS NOT NULL THEN
        RAISE EXCEPTION 'version_to is set once' USING ERRCODE = 'check_violation';
    END IF;
    IF (to_jsonb(NEW) - 'version_to') <> (to_jsonb(OLD) - 'version_to') THEN
        RAISE EXCEPTION 'only version_to of a row ever changes'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.version_to IS NULL OR current IS NULL OR NEW.version_to <> current THEN
        RAISE EXCEPTION 'version_to is its type''s current version'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
""",
    """
CREATE FUNCTION assay.sensitive_is_add_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF OLD.sensitive AND NOT NEW.sensitive THEN
        RAISE EXCEPTION 'sensitive is never taken back' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind <> OLD.kind THEN
        RAISE EXCEPTION 'a definition''s kind never changes' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
""",
)
GUARD_FUNCTIONS = (
    "assay.type_version_rises()",
    "assay.type_version_is_recorded()",
    "assay.current_type_version(text, uuid, uuid)",
    "assay.version_row_is_written_once()",
    "assay.range_row_follows_its_type()",
    "assay.sensitive_is_add_only()",
)
# (a type's table, its versions' table, the column that names the type, its range tables)
TYPES = (
    ("form_types", "form_type_versions", "form_type_id", ("form_type_fields",)),
    (
        "envelope_types",
        "envelope_type_versions",
        "envelope_type_id",
        ("envelope_type_forms", "envelope_type_reasons"),
    ),
)


def _triggers() -> list[str]:
    out = [
        "CREATE TRIGGER sensitive_is_add_only BEFORE UPDATE ON assay.field_definitions "
        "FOR EACH ROW EXECUTE FUNCTION assay.sensitive_is_add_only()"
    ]
    for parent, versions, column, ranges in TYPES:
        out.append(
            f"CREATE TRIGGER type_version_rises BEFORE INSERT OR UPDATE ON assay.{parent} "
            "FOR EACH ROW EXECUTE FUNCTION assay.type_version_rises()"
        )
        out.append(
            f"CREATE CONSTRAINT TRIGGER type_version_is_recorded AFTER INSERT OR UPDATE "
            f"ON assay.{parent} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            f"EXECUTE FUNCTION assay.type_version_is_recorded('{versions}', '{column}')"
        )
        out.append(
            f"CREATE TRIGGER version_row_is_written_once BEFORE INSERT OR UPDATE "
            f"ON assay.{versions} FOR EACH ROW "
            f"EXECUTE FUNCTION assay.version_row_is_written_once('{parent}', '{column}')"
        )
        for table in ranges:
            out.append(
                f"CREATE TRIGGER range_row_follows_its_type BEFORE INSERT OR UPDATE "
                f"ON assay.{table} FOR EACH ROW "
                f"EXECUTE FUNCTION assay.range_row_follows_its_type('{parent}', '{column}')"
            )
    return out


# --- The demo's rows --------------------------------------------------------------------------

MOVE_POLICY = "migrator_moves_types_0032"
MOVE_READS = (*DEMO_TABLES, "documents")
MOVE = """
DO $$
DECLARE
    t record;
    f record;
    a record;
    v_kind text;
    v_slot text;
    v_name text;
    v_suffix text;
    v_definition uuid;
    v_definitions jsonb := '{}';
    v_envelope uuid;
    v_code text;
    v_n integer;
BEGIN
    IF EXISTS (SELECT 1 FROM assay.document_types
               WHERE code IN ('PAYSTUB', 'IDDOCUMENT', 'AUDITTRAIL')) THEN
        RAISE EXCEPTION '0032: a document type has a code that is reserved from now on';
    END IF;

    -- Every form's code first, so that no envelope type is given a code a form has.
    FOR t IN SELECT * FROM assay.document_types ORDER BY tenant_id, created_at, id LOOP
        INSERT INTO assay.type_codes (tenant_id, code, kind, created_at)
        VALUES (t.tenant_id, t.code, 'form', t.created_at);
        INSERT INTO assay.form_types (id, tenant_id, code, status, version, created_by, created_at)
        VALUES (t.id, t.tenant_id, t.code, t.status, 1, t.created_by, t.created_at);
        INSERT INTO assay.form_type_versions
            (tenant_id, form_type_id, version, title, title_hints, created_by, created_at)
        VALUES (t.tenant_id, t.id, 1, t.title, t.title_hints, t.created_by, t.created_at);
        FOR f IN
            SELECT * FROM assay.document_type_fields
            WHERE tenant_id = t.tenant_id AND type_id = t.id AND retired_at IS NULL
            ORDER BY position, name, id
        LOOP
            v_kind := CASE f.kind WHEN 'number' THEN 'integer' ELSE f.kind END;
            -- One definition for one name and kind in the tenant.
            v_slot := t.tenant_id || '|' || v_kind || '|'
                || btrim(regexp_replace(lower(f.name), '[^0-9a-z]+', ' ', 'g'));
            v_definition := (v_definitions ->> v_slot)::uuid;
            IF v_definition IS NULL THEN
                -- The same name with another kind is a definition of its own. An active name
                -- is one definition, so its kind is written after its name.
                v_name := f.name;
                v_n := 1;
                WHILE EXISTS (
                    SELECT 1 FROM assay.field_definitions d
                    WHERE d.tenant_id = t.tenant_id
                      AND btrim(regexp_replace(lower(d.name), '[^0-9a-z]+', ' ', 'g'))
                        = btrim(regexp_replace(lower(v_name), '[^0-9a-z]+', ' ', 'g'))
                ) LOOP
                    v_n := v_n + 1;
                    v_suffix := ' (' || v_kind
                        || CASE WHEN v_n > 2 THEN ' ' || v_n ELSE '' END || ')';
                    v_name := left(f.name, 60 - char_length(v_suffix)) || v_suffix;
                END LOOP;
                INSERT INTO assay.field_definitions (tenant_id, name, kind, created_by, created_at)
                VALUES (t.tenant_id, v_name, v_kind, t.created_by, f.created_at)
                RETURNING id INTO v_definition;
                v_definitions := v_definitions || jsonb_build_object(v_slot, v_definition);
            END IF;
            INSERT INTO assay.form_type_fields
                (tenant_id, form_type_id, definition_id, required, hint, position, version_from)
            VALUES (t.tenant_id, t.id, v_definition, f.required, f.hint, f.position, 1);
        END LOOP;
    END LOOP;

    FOR t IN SELECT * FROM assay.document_types ORDER BY tenant_id, created_at, id LOOP
        -- The form keeps the demo's code; the envelope type gets E before it where that
        -- fits and is free, and otherwise E and a number.
        v_code := 'E' || t.code;
        v_n := 0;
        WHILE char_length(v_code) > 10 OR EXISTS (
            SELECT 1 FROM assay.type_codes c WHERE c.tenant_id = t.tenant_id AND c.code = v_code
        ) LOOP
            v_n := v_n + 1;
            v_code := 'E' || v_n;
        END LOOP;
        INSERT INTO assay.type_codes (tenant_id, code, kind, created_at)
        VALUES (t.tenant_id, v_code, 'envelope', t.created_at);
        INSERT INTO assay.envelope_types (tenant_id, code, status, version, created_by, created_at)
        VALUES (t.tenant_id, v_code, t.status, 1, t.created_by, t.created_at)
        RETURNING id INTO v_envelope;
        INSERT INTO assay.envelope_type_versions
            (tenant_id, envelope_type_id, version, title, created_by, created_at)
        VALUES (t.tenant_id, v_envelope, 1, t.title, t.created_by, t.created_at);
        INSERT INTO assay.envelope_type_forms
            (tenant_id, envelope_type_id, position, form_type_id, form_version, expected,
             version_from)
        VALUES (t.tenant_id, v_envelope, 0, t.id, 1, true, 1);
        INSERT INTO assay.envelope_type_reasons (tenant_id, envelope_type_id, reason, version_from)
        SELECT DISTINCT r.tenant_id, v_envelope, r.reason, 1
        FROM assay.document_type_reasons r
        WHERE r.tenant_id = t.tenant_id AND r.type_id = t.id AND r.retired_at IS NULL;
        FOR a IN
            SELECT s.*, d.attempt FROM assay.document_type_assignments s
            JOIN assay.documents d ON d.tenant_id = s.tenant_id AND d.id = s.document_id
            WHERE s.tenant_id = t.tenant_id AND s.type_id = t.id
        LOOP
            INSERT INTO assay.document_envelopes
                (tenant_id, document_id, envelope_type_id, origin, assigned_by, assigned_at)
            VALUES (a.tenant_id, a.document_id, v_envelope, 'assigned', a.assigned_by,
                    a.assigned_at);
            INSERT INTO assay.envelope_type_examples
                (tenant_id, envelope_type_id, document_id, attempt, origin, added_by, added_at)
            VALUES (a.tenant_id, v_envelope, a.document_id, greatest(a.attempt, 1), 'assigned',
                    a.assigned_by, a.assigned_at);
        END LOOP;
    END LOOP;

    -- A document an admin had cleared keeps that it was cleared.
    INSERT INTO assay.document_envelopes
        (tenant_id, document_id, envelope_type_id, origin, assigned_by, assigned_at)
    SELECT s.tenant_id, s.document_id, NULL, 'cleared', s.assigned_by, s.assigned_at
    FROM assay.document_type_assignments s WHERE s.type_id IS NULL;
END $$
"""
MOVED = (
    "SELECT t.tenant_id, "
    "(SELECT count(*) FROM assay.form_types x WHERE x.tenant_id = t.tenant_id), "
    "(SELECT count(*) FROM assay.field_definitions x WHERE x.tenant_id = t.tenant_id), "
    "(SELECT count(*) FROM assay.form_type_fields x WHERE x.tenant_id = t.tenant_id), "
    "(SELECT count(*) FROM assay.document_envelopes x WHERE x.tenant_id = t.tenant_id) "
    "FROM (SELECT DISTINCT tenant_id FROM assay.form_types) t ORDER BY 1"
)

# The way back: refused where the demo's tables cannot hold what there is.
CANNOT_GO_BACK = (
    "SELECT (SELECT count(*) FROM assay.form_type_fields WHERE platform_field IS NOT NULL) + "
    "(SELECT count(*) FROM assay.envelope_types e WHERE (SELECT count(*) FROM "
    "assay.envelope_type_forms f WHERE f.tenant_id = e.tenant_id AND f.envelope_type_id = e.id "
    "AND f.version_to IS NULL AND f.form_type_id IS NOT NULL) <> 1 OR EXISTS (SELECT 1 FROM "
    "assay.envelope_type_forms f WHERE f.tenant_id = e.tenant_id AND f.envelope_type_id = e.id "
    "AND f.version_to IS NULL AND f.built_in_form IS NOT NULL)) + "
    "(SELECT count(*) FROM (SELECT f.form_type_id FROM assay.envelope_type_forms f "
    "WHERE f.version_to IS NULL AND f.form_type_id IS NOT NULL "
    "GROUP BY f.tenant_id, f.form_type_id HAVING count(*) > 1) twice)"
)
MOVE_BACK = (
    """
INSERT INTO assay.document_types
    (id, tenant_id, code, title, title_hints, status, created_by, created_at)
SELECT t.id, t.tenant_id, t.code, v.title, v.title_hints, t.status, t.created_by, t.created_at
FROM assay.form_types t
JOIN assay.form_type_versions v
  ON v.tenant_id = t.tenant_id AND v.form_type_id = t.id AND v.version = t.version
""",
    """
INSERT INTO assay.document_type_fields (tenant_id, type_id, name, kind, required, hint, position)
SELECT f.tenant_id, f.form_type_id, d.name,
       CASE d.kind WHEN 'integer' THEN 'number' ELSE d.kind END, f.required, f.hint, f.position
FROM assay.form_type_fields f
JOIN assay.field_definitions d ON d.tenant_id = f.tenant_id AND d.id = f.definition_id
WHERE f.version_to IS NULL
""",
    """
INSERT INTO assay.document_type_reasons (tenant_id, type_id, reason)
SELECT r.tenant_id, ef.form_type_id, r.reason
FROM assay.envelope_type_reasons r
JOIN assay.envelope_type_forms ef
  ON ef.tenant_id = r.tenant_id AND ef.envelope_type_id = r.envelope_type_id
 AND ef.version_to IS NULL
WHERE r.version_to IS NULL
""",
    """
INSERT INTO assay.document_type_assignments
    (tenant_id, document_id, type_id, assigned_by, assigned_at)
SELECT a.tenant_id, a.document_id, ef.form_type_id, a.assigned_by, a.assigned_at
FROM assay.document_envelopes a
LEFT JOIN assay.envelope_type_forms ef
  ON ef.tenant_id = a.tenant_id AND ef.envelope_type_id = a.envelope_type_id
 AND ef.version_to IS NULL
""",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _fk(table: str, column: str, parent: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", column],
        [f"assay.{parent}.tenant_id", f"assay.{parent}.id"],
        name=op.f(f"fk_{table}_tenant_id_{column}_{parent}"),
    )


def _named_fk(
    table: str, short: str, columns: list[str], parent: str, parent_columns: list[str]
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", *columns],
        [f"assay.{parent}.tenant_id", *(f"assay.{parent}.{c}" for c in parent_columns)],
        name=op.f(f"fk_{table}_{short}"),
    )


def _uq(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


def _table(name: str, *items: Any) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        *items,
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["assay.tenants.id"], name=op.f(f"fk_{name}_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        schema="assay",
    )


def _now() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _type_table(name: str, kind: str) -> None:
    _table(
        name,
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("code_kind", sa.Text(), server_default=kind, nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        _now(),
        _ck(name, "code_kind", f"code_kind = '{kind}'"),
        _ck(name, "status", _in("status", STATUSES)),
        _ck(name, "version", "version >= 1"),
        _named_fk(name, "code", ["code", "code_kind"], "type_codes", ["code", "kind"]),
        _fk(name, "created_by", "users"),
        _uq(name, "tenant_id", "id"),
        _uq(name, "tenant_id", "code"),
    )


def _range_columns() -> list[Any]:
    return [
        sa.Column("version_from", sa.Integer(), nullable=False),
        sa.Column("version_to", sa.Integer(), nullable=True),
    ]


def _create_tables() -> None:
    false, true = sa.text("false"), sa.text("true")
    _table(
        "type_codes",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        _now(),
        _ck("type_codes", "code", "code ~ '^[A-Z0-9]{1,10}$'"),
        _ck(
            "type_codes",
            "reserved",
            "code NOT IN (" + ", ".join(f"'{c}'" for c in LOOK_ALIKE_CODES) + ")",
        ),
        _ck("type_codes", "kind", _in("kind", CODE_KINDS)),
        _uq("type_codes", "tenant_id", "code"),
        _uq("type_codes", "tenant_id", "code", "kind"),
    )
    _table(
        "field_definitions",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("sensitive", sa.Boolean(), server_default=false, nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        _now(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        _ck("field_definitions", "name", "char_length(name) BETWEEN 1 AND 60"),
        _ck("field_definitions", "kind", _in("kind", KINDS)),
        _ck("field_definitions", "status", _in("status", STATUSES)),
        _fk("field_definitions", "created_by", "users"),
        _uq("field_definitions", "tenant_id", "id"),
    )
    op.create_index(
        "uq_field_definitions_active_name",
        "field_definitions",
        ["tenant_id", sa.text(NAME_KEY)],
        unique=True,
        schema="assay",
        postgresql_where=sa.text("status = 'active'"),
    )
    _type_table("form_types", "form")
    _table(
        "form_type_versions",
        sa.Column("form_type_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "title_hints",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        _now(),
        _ck("form_type_versions", "version", "version >= 1"),
        _ck("form_type_versions", "title", "char_length(title) BETWEEN 1 AND 80"),
        _ck("form_type_versions", "title_hints", "cardinality(title_hints) <= 5"),
        _fk("form_type_versions", "form_type_id", "form_types"),
        _fk("form_type_versions", "created_by", "users"),
        _uq("form_type_versions", "tenant_id", "form_type_id", "version"),
    )
    _table(
        "form_type_fields",
        sa.Column("form_type_id", sa.UUID(), nullable=False),
        sa.Column("definition_id", sa.UUID(), nullable=True),
        sa.Column("platform_field", sa.Text(), nullable=True),
        sa.Column("required", sa.Boolean(), server_default=false, nullable=False),
        sa.Column("hint", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        *_range_columns(),
        _ck(
            "form_type_fields",
            "one_field",
            "(definition_id IS NULL) <> (platform_field IS NULL)",
        ),
        _ck(
            "form_type_fields",
            "platform_field",
            "platform_field IS NULL OR " + _in("platform_field", PLATFORM_FIELDS),
        ),
        _ck("form_type_fields", "hint", "hint IS NULL OR char_length(hint) <= 120"),
        _ck("form_type_fields", "position", "position >= 0"),
        _ck("form_type_fields", "versions", RANGE),
        _fk("form_type_fields", "form_type_id", "form_types"),
        _named_fk("form_type_fields", "definition", ["definition_id"], "field_definitions", ["id"]),
    )
    _type_table("envelope_types", "envelope")
    _table(
        "envelope_type_versions",
        sa.Column("envelope_type_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("pages_min", sa.Integer(), nullable=True),
        sa.Column("pages_max", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        _now(),
        _ck("envelope_type_versions", "version", "version >= 1"),
        _ck("envelope_type_versions", "title", "char_length(title) BETWEEN 1 AND 80"),
        _ck("envelope_type_versions", "pages", PAGES),
        _named_fk(
            "envelope_type_versions",
            "envelope_type",
            ["envelope_type_id"],
            "envelope_types",
            ["id"],
        ),
        _fk("envelope_type_versions", "created_by", "users"),
        _uq("envelope_type_versions", "tenant_id", "envelope_type_id", "version"),
    )
    _table(
        "envelope_type_forms",
        sa.Column("envelope_type_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("form_type_id", sa.UUID(), nullable=True),
        sa.Column("form_version", sa.Integer(), nullable=True),
        sa.Column("built_in_form", sa.Text(), nullable=True),
        sa.Column("expected", sa.Boolean(), server_default=true, nullable=False),
        sa.Column("pages_min", sa.Integer(), nullable=True),
        sa.Column("pages_max", sa.Integer(), nullable=True),
        *_range_columns(),
        _ck(
            "envelope_type_forms",
            "one_form",
            "(form_type_id IS NOT NULL AND form_version IS NOT NULL AND built_in_form IS NULL) "
            "OR (form_type_id IS NULL AND form_version IS NULL AND built_in_form IS NOT NULL)",
        ),
        _ck("envelope_type_forms", "built_in_form", _in("built_in_form", BUILT_IN_FORMS)),
        _ck("envelope_type_forms", "position", "position >= 0"),
        _ck("envelope_type_forms", "pages", PAGES),
        _ck("envelope_type_forms", "versions", RANGE),
        _named_fk(
            "envelope_type_forms", "envelope_type", ["envelope_type_id"], "envelope_types", ["id"]
        ),
        _named_fk(
            "envelope_type_forms",
            "form_version",
            ["form_type_id", "form_version"],
            "form_type_versions",
            ["form_type_id", "version"],
        ),
    )
    _table(
        "envelope_type_reasons",
        sa.Column("envelope_type_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        *_range_columns(),
        _ck("envelope_type_reasons", "reason", _in("reason", IGNORABLE)),
        _ck("envelope_type_reasons", "versions", RANGE),
        _named_fk(
            "envelope_type_reasons",
            "envelope_type",
            ["envelope_type_id"],
            "envelope_types",
            ["id"],
        ),
    )
    _table(
        "document_envelopes",
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("envelope_type_id", sa.UUID(), nullable=True),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("assigned_by", sa.UUID(), nullable=True),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        _ck("document_envelopes", "origin", _in("origin", ORIGINS)),
        _ck(
            "document_envelopes",
            "cleared",
            "(origin = 'cleared') = (envelope_type_id IS NULL)",
        ),
        _fk("document_envelopes", "document_id", "documents"),
        _named_fk(
            "document_envelopes", "envelope_type", ["envelope_type_id"], "envelope_types", ["id"]
        ),
        _fk("document_envelopes", "assigned_by", "users"),
        _uq("document_envelopes", "tenant_id", "document_id"),
    )
    _table(
        "envelope_type_examples",
        sa.Column("envelope_type_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("added_by", sa.UUID(), nullable=True),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        _ck("envelope_type_examples", "origin", _in("origin", EXAMPLE_ORIGINS)),
        _ck("envelope_type_examples", "attempt", "attempt >= 1"),
        _named_fk(
            "envelope_type_examples",
            "envelope_type",
            ["envelope_type_id"],
            "envelope_types",
            ["id"],
        ),
        _fk("envelope_type_examples", "document_id", "documents"),
        _fk("envelope_type_examples", "added_by", "users"),
    )


def _revision_0026() -> Any:
    """The demo's own revision, loaded from its file beside this one."""
    path = Path(__file__).with_name("0026_document_types.py")
    spec = importlib.util.spec_from_file_location("assay_db_revision_0026", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("revision 0026 cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    _create_tables()
    op.add_column(
        "batches", sa.Column("envelope_type_id", sa.UUID(), nullable=True), schema="assay"
    )
    op.create_foreign_key(
        "fk_batches_envelope_type",
        "batches",
        "envelope_types",
        ["tenant_id", "envelope_type_id"],
        ["tenant_id", "id"],
        source_schema="assay",
        referent_schema="assay",
    )
    for table in TABLES:
        op.create_index(
            op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False, schema="assay"
        )
        op.execute(f"ALTER TABLE assay.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE assay.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {TENANT_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {TENANT} USING ({OWN}) WITH CHECK ({OWN})"
        )
        op.execute(f"GRANT {TENANT_GRANTS[table]} ON assay.{table} TO {TENANT}")
    for table, columns in LOOKUP_COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON assay.{table} TO {OWNER}")
        op.execute(
            f"CREATE POLICY {LOOKUP_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {OWNER} USING (true)"
        )
    for guard in GUARDS:
        op.execute(guard)
    for function in GUARD_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO {TENANT}")
    for trigger in _triggers():
        op.execute(trigger)

    # The demo's rows, under policies of this revision's own, each dropped before it ends.
    for table in MOVE_READS:
        op.execute(
            f"CREATE POLICY {MOVE_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {MIGRATOR} USING (true)"
        )
    for table in TABLES:
        op.execute(
            f"CREATE POLICY {MOVE_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {MIGRATOR} USING (true) WITH CHECK (true)"
        )
    op.execute(MOVE)
    # The version rules are checked now, while the rows can still be seen.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for tenant, forms, definitions, uses, documents in op.get_bind().execute(sa.text(MOVED)):
        log.info(
            "0032: a tenant's document types moved: %s forms and envelope types, %s field "
            "definitions, %s uses of them, %s documents with a type or cleared (tenant %s)",
            forms,
            definitions,
            uses,
            documents,
            tenant,
        )
    for table in (*TABLES, *MOVE_READS):
        op.execute(f"DROP POLICY {MOVE_POLICY} ON assay.{table}")

    op.execute(WORKER_ENVELOPE_TYPE)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")

    # The demo's function and tables go: everything they held is in the new ones.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION {OLD_FUNCTION}")
    op.execute("RESET ROLE")
    for table in reversed(DEMO_TABLES):
        op.drop_table(table, schema="assay")


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        op.execute(
            f"CREATE POLICY {MOVE_POLICY} ON assay.{table} AS PERMISSIVE FOR SELECT "
            f"TO {MIGRATOR} USING (true)"
        )
    if bind.execute(sa.text(CANNOT_GO_BACK)).scalar_one():
        raise RuntimeError(
            "0032 cannot be undone: an envelope type holds something other than exactly one "
            "of the tenant's forms, or a form uses a field of the platform's own"
        )
    # The demo's tables and function, exactly as 0026 made them.
    _revision_0026().upgrade()
    for table in DEMO_TABLES:
        op.execute(
            f"CREATE POLICY {MOVE_POLICY} ON assay.{table} AS PERMISSIVE FOR ALL "
            f"TO {MIGRATOR} USING (true) WITH CHECK (true)"
        )
    for statement in MOVE_BACK:
        op.execute(statement)
    for table in (*DEMO_TABLES, *TABLES):
        op.execute(f"DROP POLICY {MOVE_POLICY} ON assay.{table}")

    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")
    op.drop_constraint("fk_batches_envelope_type", "batches", schema="assay", type_="foreignkey")
    op.drop_column("batches", "envelope_type_id", schema="assay")
    for table in reversed(TABLES):
        op.drop_table(table, schema="assay")
    for function in reversed(GUARD_FUNCTIONS):
        op.execute(f"DROP FUNCTION {function}")
