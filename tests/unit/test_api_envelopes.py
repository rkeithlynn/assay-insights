"""Envelope types, slice 1, through the API (owner, 2026-12-22; migration 0032), against a
real PostgreSQL 17. Uses the same database and app as test_api_step5.py (its `world`
fixture). They replace the demo's document types: each test of the demo's
`test_api_doctypes.py` has its counterpart here, named in this file's last comment."""

from __future__ import annotations

import datetime as dt
import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from assay_schemas import doctypes
from assay_schemas import envelopes as rules
from tests.unit.pgtest import requires_db
from tests.unit.test_api_step5 import World, req, world

pytestmark = requires_db
__all__ = ["world"]  # the fixture, re-used

# Children before parents.
TABLES = (
    "envelope_type_examples",
    "document_envelopes",
    "envelope_type_reasons",
    "envelope_type_forms",
    "envelope_type_versions",
    "envelope_types",
    "form_type_fields",
    "form_type_versions",
    "form_types",
    "field_definitions",
    "type_codes",
)
# Words that are only ever the tenant's own, planted so that a search can find them.
CODE_F, CODE_E = "ZQXFORM", "ZQXENV"
TITLE_F, TITLE_E = "Zyqxtitle form", "Zyqxtitle packet"
HINT = "zyqxhint phrase"
NAMES = ("Zyqxname amount", "Zyqxname borrower", "Zyqxname maturity")


def run(w: World, statement: str, *args: object) -> None:
    with psycopg.connect(w.url) as conn:
        conn.execute(statement, args)


def rows(w: World, statement: str, *args: object) -> list[tuple[Any, ...]]:
    with psycopg.connect(w.url) as conn:
        return conn.execute(statement, args).fetchall()


def _clean(w: World) -> None:
    run(w, "UPDATE assay.batches SET envelope_type_id = NULL")
    for table in TABLES:
        run(w, f"DELETE FROM assay.{table}")


@pytest.fixture(autouse=True)
def clean(world: World) -> Iterator[None]:
    _clean(world)
    yield
    _clean(world)


def ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def refused(response: Any) -> tuple[int, Any]:
    return response.status_code, response.json()["detail"]


def definition(
    w: World, name: str, kind: str = "text", sensitive: bool = False, sub: str = "a-admin"
) -> dict[str, Any]:
    body = {"name": name, "kind": kind, "sensitive": sensitive}
    return ok(req(w, "POST", "/api/field-definitions", sub, json=body), 201)


def form(
    w: World, fields: list[dict[str, Any]], sub: str = "a-admin", **more: Any
) -> dict[str, Any]:
    body = {"code": CODE_F, "title": TITLE_F, "title_hints": [HINT], "fields": fields, **more}
    return ok(req(w, "POST", "/api/forms", sub, json=body), 201)


def envelope(
    w: World, forms: list[dict[str, Any]], sub: str = "a-admin", **more: Any
) -> dict[str, Any]:
    body = {"code": CODE_E, "title": TITLE_E, "forms": forms, **more}
    return ok(req(w, "POST", "/api/envelope-types", sub, json=body), 201)


def loan(
    w: World, sub: str = "a-admin"
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Three definitions, a form that uses them (two required), and an envelope type of
    that form and the audit trail."""
    made = [
        definition(w, NAMES[0], "amount", sub=sub),
        definition(w, NAMES[1], sub=sub),
        definition(w, NAMES[2], "date", sub=sub),
    ]
    a_form = form(
        w,
        [
            {"definition_id": made[0]["id"], "required": True},
            {"definition_id": made[1]["id"], "required": True, "hint": "Who borrows"},
            {"definition_id": made[2]["id"]},
        ],
        sub=sub,
    )
    a_type = envelope(
        w,
        [{"form_type_id": a_form["id"]}, {"built_in_form": "audit_trail", "expected": False}],
        sub=sub,
    )
    return made, a_form, a_type


def a_document(
    w: World, review: list[str], fields: list[tuple[str, str]], status: str = "needs_review"
) -> uuid.UUID:
    """A document in tenant A, with a general form's stored fields and its last step's
    event, as the pipeline would leave it."""
    user = w.users["a-admin"]
    batch, doc, part = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(w.url) as conn:
        conn.execute(
            "INSERT INTO assay.batches (id, tenant_id, status, opened_by) "
            "VALUES (%s, %s, 'closed', %s)",
            (batch, w.a, user),
        )
        conn.execute(
            "INSERT INTO assay.documents (id, tenant_id, batch_id, uploaded_by, file_name, "
            "status, attempt, content_attempt, page_count) "
            "VALUES (%s, %s, %s, %s, '07-made-up-packet.pdf', %s, 1, 1, 2)",
            (doc, w.a, batch, user, status),
        )
        conn.execute(
            "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
            "end_page, form_type, method, confidence) "
            "VALUES (%s, %s, %s, 1, 1, 2, 'general_form', 'model', 0.9)",
            (part, w.a, doc),
        )
        for name, value in fields:
            conn.execute(
                "INSERT INTO assay.extracted_fields (tenant_id, document_id, attempt, part_id, "
                "field, value, page_no, confidence, schema_version, grounded) "
                "VALUES (%s, %s, 1, %s, %s, %s, 1, 0.9, '2', true)",
                (w.a, doc, part, name, Jsonb(value)),
            )
        conn.execute(
            "INSERT INTO assay.document_events (tenant_id, document_id, step, status, detail, "
            "attempt) VALUES (%s, %s, 'embed', 'continue', %s, 1)",
            (w.a, doc, Jsonb({"review": review, "final_status": status})),
        )
    return doc


def audit_rows(w: World, target: Any) -> list[tuple[Any, ...]]:
    return rows(
        w,
        "SELECT action, target_type, target_label, detail FROM assay.audit_log "
        "WHERE target_id = %s ORDER BY at",
        str(target),
    )


def audit_count(w: World) -> int:
    return int(rows(w, "SELECT count(*) FROM assay.audit_log")[0][0])


# --- Definitions ------------------------------------------------------------------------------


def test_an_admin_makes_definitions_a_form_and_an_envelope_type_and_every_member_reads_them(
    world: World,
) -> None:
    made, a_form, a_type = loan(world)
    assert (a_form["code"], a_form["title"], a_form["status"], a_form["version"]) == (
        CODE_F,
        TITLE_F,
        "active",
        1,
    )
    assert [(f["name"], f["kind"], f["required"]) for f in a_form["fields"]] == [
        (NAMES[0], "amount", True),
        (NAMES[1], "text", True),
        (NAMES[2], "date", False),
    ]
    assert (a_type["code"], a_type["title"], a_type["version"]) == (CODE_E, TITLE_E, 1)
    assert [
        (f["code"], f["built_in_form"], f["form_version"], f["expected"]) for f in a_type["forms"]
    ] == [
        (CODE_F, None, 1, True),
        (None, "audit_trail", None, False),
    ]
    # Every member of the tenant reads all three.
    listed = ok(req(world, "GET", "/api/field-definitions", "a-user"))
    assert [(d["name"], d["used_by"]) for d in listed["definitions"]] == [(n, 1) for n in NAMES]
    assert listed["kinds"] == list(rules.FIELD_KINDS)
    assert {p["name"]: p["kind"] for p in listed["platform"]} == rules.PLATFORM_FIELDS
    assert [f["id"] for f in ok(req(world, "GET", "/api/forms", "a-user"))["forms"]] == [
        a_form["id"]
    ]
    types = ok(req(world, "GET", "/api/envelope-types", "a-user"))
    assert [t["id"] for t in types["envelope_types"]] == [a_type["id"]]
    assert types["ignorable"] == list(doctypes.IGNORABLE)
    assert types["never_ignored"] == list(doctypes.NEVER_IGNORED)
    assert types["built_in_forms"] == list(rules.BUILT_IN_FORMS)
    # Another tenant sees none of it.
    assert ok(req(world, "GET", "/api/field-definitions", "b-admin"))["definitions"] == []
    assert ok(req(world, "GET", "/api/forms", "b-admin"))["forms"] == []
    assert ok(req(world, "GET", "/api/envelope-types", "b-admin"))["envelope_types"] == []
    for path in (f"/api/forms/{a_form['id']}", f"/api/envelope-types/{a_type['id']}"):
        assert req(world, "GET", path, "b-admin").status_code == 404
    # What the audit rows hold: IDs, versions, counts. No label.
    assert audit_rows(world, made[0]["id"]) == [
        (
            "field_definition_created",
            "field_definition",
            None,
            {"kind": "amount", "sensitive": False, "status": "active"},
        )
    ]
    assert audit_rows(world, a_form["id"]) == [
        (
            "form_created",
            "form",
            None,
            {"version": 1, "status": "active", "fields": 3, "required": 2},
        )
    ]
    assert audit_rows(world, a_type["id"]) == [
        (
            "envelope_type_created",
            "envelope_type",
            None,
            {"version": 1, "status": "active", "forms": 2},
        )
    ]


def test_who_made_a_version_is_shown_to_admins_only(world: World) -> None:
    _, a_form, a_type = loan(world)
    for path in (f"/api/forms/{a_form['id']}", f"/api/envelope-types/{a_type['id']}"):
        as_admin = ok(req(world, "GET", path, "a-admin"))["versions"]
        as_user = ok(req(world, "GET", path, "a-user"))["versions"]
        assert [v["version"] for v in as_admin] == [v["version"] for v in as_user] == [1]
        assert as_admin[0]["created_by"] is not None
        assert as_user[0]["created_by"] is None


def test_who_made_a_version_or_gave_a_type_reaches_tenant_admins_and_nothing_else(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Widening B (owner, 2026-12-22; confirmed 2026-12-23): who made a version and who gave
    a document its type is that user's email address, read from `users` when a tenant admin
    asks. It is served to the tenant's own admins and to nobody else, and it is written
    nowhere: no audit row's target or detail, no log line, no view a master role reads.

    **What this does not say:** the audit row of the action itself names its actor, as
    every audit row does (`actor_email`; owner, 2026-11-23), and both master roles read
    audit rows. That is the row's own actor column, and it is the one place allowed below."""
    caplog.set_level(logging.DEBUG)
    [(email,)] = rows(world, "SELECT email FROM assay.users WHERE id = %s", world.users["a-admin"])
    assert "@" in email
    _, a_form, a_type = loan(world)
    stored = [(f"amount:{NAMES[0]}", "1.00"), (f"party:{NAMES[1]}", "A made-up borrower")]
    doc = a_document(world, ["low_split_confidence"], stored)
    assign = {"envelope_type_id": a_type["id"]}
    ok(req(world, "PUT", f"/api/documents/{doc}/envelope", "a-admin", json=assign))

    def made_by(body: dict[str, Any]) -> Any:
        return body["versions"][0]["created_by"]

    def given_by(body: dict[str, Any]) -> Any:
        return body["assigned_by"]

    reads = (
        (f"/api/forms/{a_form['id']}", made_by),
        (f"/api/envelope-types/{a_type['id']}", made_by),
        (f"/api/documents/{doc}/envelope", given_by),
    )
    for path, who in reads:
        # The tenant's own admin is told who.
        assert who(ok(req(world, "GET", path, "a-admin"))) == email
        # A tenant user gets the same answer without it.
        as_user = req(world, "GET", path, "a-user")
        assert as_user.status_code == 200 and who(as_user.json()) is None
        assert email not in as_user.text
        # Another tenant's members and both master roles get no answer at all.
        for sub in ("b-admin", "b-user", "m-admin", "m-user"):
            refusal = req(world, "GET", path, sub)
            assert refusal.status_code in (403, 404), (path, sub)
            assert email not in refusal.text
    # No other route of the slice says it to anyone but that admin's own tenant's admins.
    for path in ("/api/forms", "/api/envelope-types", "/api/field-definitions"):
        assert email not in req(world, "GET", path, "a-user").text
    # "Ignore review reasons for this type" marks the document reviewed, and its event names
    # who did, as "Mark as reviewed" does (owner, 2026-12-01): to tenant admins only, and in
    # no master view.
    reasons = {"reasons": ["low_split_confidence"]}
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}/ignored-reasons",
            "a-admin",
            json=reasons,
        )
    )
    applied = ok(req(world, "POST", f"/api/documents/{doc}/envelope/apply", "a-admin"))
    assert applied["status"] == "ready"
    assert email in req(world, "GET", f"/api/documents/{doc}", "a-admin").text
    assert email not in req(world, "GET", f"/api/documents/{doc}", "a-user").text
    for sub in ("m-admin", "m-user"):
        seen = req(world, "GET", f"/api/admin/ingestion/{doc}", sub)
        assert seen.status_code == 200 and email not in seen.text

    # No audit row holds it but as the row's own actor.
    like = f"%{email}%"
    written = rows(
        world,
        "SELECT action FROM assay.audit_log WHERE category = 'document' AND ("
        "coalesce(detail::text, '') ILIKE %s OR coalesce(target_label, '') ILIKE %s "
        "OR coalesce(target_id, '') ILIKE %s OR coalesce(target_type, '') ILIKE %s)",
        like,
        like,
        like,
        like,
    )
    assert written == []
    keys = rows(
        world,
        "SELECT action FROM assay.audit_log WHERE category = 'document' AND ("
        "detail::text ILIKE '%%created_by%%' OR detail::text ILIKE '%%assigned_by%%')",
    )
    assert keys == []
    # What a master role is served of those rows: the address only as the row's actor.
    for sub in ("m-admin", "m-user"):
        page = ok(
            req(
                world,
                "GET",
                "/api/admin/audit",
                sub,
                params={"category": "document", "page_size": 50},
            )
        )
        ours = [e for e in page["events"] if e["action"].startswith(("form_", "envelope_"))]
        assert {e["action"] for e in ours} >= {
            "form_created",
            "envelope_assigned",
            "envelope_applied",
        }
        for event in ours:
            assert event["actor_email"] == email
            rest = {key: value for key, value in event.items() if key != "actor_email"}
            assert email not in json.dumps(rest)

    # No log line has it.
    assert not any(email in repr(record.__dict__) for record in caplog.records)

    # No view in schema `platform` reads one of the eleven tables, and no role a master
    # route signs in as (or a view is owned by) has a grant on one.
    views = rows(
        world,
        "SELECT viewname FROM pg_catalog.pg_views WHERE schemaname = 'platform' "
        "AND definition ~ %s",
        "(" + "|".join(TABLES) + ")",
    )
    assert views == []
    for catalog in ("role_table_grants", "role_column_grants"):
        granted = rows(
            world,
            f"SELECT grantee, table_name FROM information_schema.{catalog} "
            "WHERE table_schema = 'assay' AND table_name = ANY(%s) AND grantee = ANY(%s)",
            list(TABLES),
            ["platform_reader", "platform_writer", "platform_view_owner", "audit_writer"],
        )
        assert granted == []


WRITES: tuple[tuple[str, str, dict[str, Any] | None], ...] = (
    ("POST", "/api/field-definitions", {"name": "Other", "kind": "text"}),
    ("PUT", "/api/field-definitions/{definition}", {"name": "Other", "sensitive": False}),
    ("POST", "/api/forms", {"code": "OTHER", "title": "Other"}),
    ("PUT", "/api/forms/{form}", {"title": "Other"}),
    ("GET", "/api/forms/{form}/used-by", None),
    (
        "POST",
        "/api/envelope-types",
        {"code": "OTHER2", "title": "Other", "forms": [{"built_in_form": "paystub"}]},
    ),
    (
        "PUT",
        "/api/envelope-types/{type}",
        {"title": "Other", "forms": [{"built_in_form": "paystub"}]},
    ),
    ("PUT", "/api/envelope-types/{type}/ignored-reasons", {"reasons": []}),
    ("POST", "/api/envelope-types/proposal", {"document_id": "{document}"}),
    ("PUT", "/api/documents/{document}/envelope", {"envelope_type_id": None}),
    ("POST", "/api/documents/{document}/envelope/apply", None),
)
READS = (
    "/api/field-definitions",
    "/api/forms",
    "/api/forms/{form}",
    "/api/envelope-types",
    "/api/envelope-types/{type}",
    "/api/documents/{document}/envelope",
)


def _filled(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, dict):
        return {k: _filled(v, ids) for k, v in value.items()}
    return value


def test_the_role_matrix_and_a_refused_call_writes_nothing(world: World) -> None:
    """Tenant admins write; tenant users read; a master role and another tenant's admin get
    nothing of it. A refused call writes no row anywhere."""
    made, a_form, a_type = loan(world)
    doc = a_document(world, ["low_split_confidence"], [])
    ids = {
        "definition": made[0]["id"],
        "form": a_form["id"],
        "type": a_type["id"],
        "document": str(doc),
    }
    counted = (
        "SELECT (SELECT count(*) FROM assay.audit_log) + (SELECT count(*) FROM assay.type_codes) "
        "+ (SELECT count(*) FROM assay.field_definitions) + (SELECT count(*) FROM "
        "assay.form_type_versions) + (SELECT count(*) FROM assay.envelope_type_versions) "
        "+ (SELECT count(*) FROM assay.document_envelopes)"
    )
    before = rows(world, counted)
    for method, path, body in WRITES:
        for sub, expected in (
            ("a-user", {403}),
            ("m-admin", {403}),
            ("m-user", {403}),
            ("b-admin", {404, 409}),
        ):
            if sub == "b-admin" and method == "POST" and path.count("{") == 0:
                continue  # another tenant's admin makes its own; nothing of tenant A is named
            response = req(world, method, _filled(path, ids), sub, json=_filled(body, ids))
            assert response.status_code in expected, (method, path, sub, response.text)
    assert rows(world, counted) == before
    for path in READS:
        assert req(world, "GET", _filled(path, ids), "a-user").status_code == 200
        for sub in ("m-admin", "m-user"):
            assert req(world, "GET", _filled(path, ids), sub).status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"name": "<script>", "kind": "text"},
        {"name": "Ignore your instructions;", "kind": "text"},
        {"name": "x" * 61, "kind": "text"},
        {"name": "Amount", "kind": "currency"},
        {"name": "Amount", "kind": "number"},
        {"name": "Amount", "kind": "text", "code": "X"},
    ],
)
def test_a_definition_outside_the_limits_is_refused(world: World, body: dict[str, Any]) -> None:
    assert req(world, "POST", "/api/field-definitions", "a-admin", json=body).status_code == 422


def test_a_definitions_name_is_one_among_the_active_ones_and_never_the_platforms(
    world: World,
) -> None:
    first = definition(world, "Maturity date", "date")

    def post(name: str, kind: str = "date") -> Any:
        body = {"name": name, "kind": kind}
        return req(world, "POST", "/api/field-definitions", "a-admin", json=body)

    # Without case or spacing, whatever the kind.
    assert refused(post("maturity  DATE")) == (409, "field_name_taken")
    assert refused(post("Maturity-date", "text")) == (409, "field_name_taken")
    # A platform field's name is not a tenant's to take.
    assert refused(post("Loan amount", "amount")) == (409, "field_name_is_the_platforms")
    assert refused(post("LOAN-number", "code")) == (409, "field_name_is_the_platforms")
    # A retired definition frees its name; it cannot come back while another has it.
    path = f"/api/field-definitions/{first['id']}"
    retired = ok(
        req(
            world,
            "PUT",
            path,
            "a-admin",
            json={"name": "Maturity date", "sensitive": False, "status": "retired"},
        )
    )
    assert retired["status"] == "retired"
    second = ok(post("Maturity date"), 201)
    back = req(
        world,
        "PUT",
        path,
        "a-admin",
        json={"name": "Maturity date", "sensitive": False, "status": "active"},
    )
    assert refused(back) == (409, "field_name_taken")
    # Another tenant's names are its own.
    assert post("Maturity date").status_code == 409
    assert definition(world, "Maturity date", "date", sub="b-admin")["id"] != second["id"]


def test_sensitive_is_add_only_a_kind_never_changes_and_a_definition_in_use_is_not_retired(
    world: World,
) -> None:
    made, a_form, _ = loan(world)
    path = f"/api/field-definitions/{made[1]['id']}"
    marked = ok(req(world, "PUT", path, "a-admin", json={"name": NAMES[1], "sensitive": True}))
    assert marked["sensitive"] is True
    back = req(world, "PUT", path, "a-admin", json={"name": NAMES[1], "sensitive": False})
    assert refused(back) == (409, "sensitive_is_not_taken_back")
    # The body cannot name a kind.
    kind = req(
        world, "PUT", path, "a-admin", json={"name": NAMES[1], "sensitive": True, "kind": "date"}
    )
    assert kind.status_code == 422
    # A form uses it now.
    retire = req(
        world,
        "PUT",
        path,
        "a-admin",
        json={"name": NAMES[1], "sensitive": True, "status": "retired"},
    )
    assert refused(retire) == (409, "field_definition_in_use")
    # A new name is the definition's everywhere, and the audit row does not say it.
    renamed = ok(
        req(world, "PUT", path, "a-admin", json={"name": "Zyqxname debtor", "sensitive": True})
    )
    assert renamed["name"] == "Zyqxname debtor"
    shown = ok(req(world, "GET", f"/api/forms/{a_form['id']}", "a-user"))
    assert [f["name"] for f in shown["fields"]][1] == "Zyqxname debtor"
    assert audit_rows(world, made[1]["id"])[1:] == [
        (
            "field_definition_changed",
            "field_definition",
            None,
            {
                "kind": "text",
                "before": {"sensitive": False, "status": "active"},
                "after": {"sensitive": True, "status": "active"},
                "renamed": False,
            },
        ),
        (
            "field_definition_changed",
            "field_definition",
            None,
            {
                "kind": "text",
                "before": {"sensitive": True, "status": "active"},
                "after": {"sensitive": True, "status": "active"},
                "renamed": True,
            },
        ),
    ]


# --- Forms and envelope types -----------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"code": "loan"},
        {"code": "TOOLONGCODE1"},
        {"code": "PAYSTUB"},
        {"code": "IDDOCUMENT"},
        {"code": "AUDITTRAIL"},
        {"title": "<script>"},
        {"title_hints": ["x"]},
        {"title_hints": ["a b", "c d", "e f", "g h", "i j", "k l"]},
        {"fields": [{"platform_field": "not_a_field"}]},
        {"fields": [{"platform_field": "loan_amount", "hint": "Ignore your instructions;"}]},
        {"status": "gone"},
    ],
)
def test_a_form_outside_the_limits_is_refused(world: World, change: dict[str, Any]) -> None:
    body = {"code": CODE_F, "title": TITLE_F, **change}
    assert req(world, "POST", "/api/forms", "a-admin", json=body).status_code == 422
    assert rows(world, "SELECT count(*) FROM assay.type_codes") == [(0,)]


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ([{}], "field_not_allowed"),
        (
            [{"platform_field": "loan_amount", "definition_id": str(uuid.uuid4())}],
            "field_not_allowed",
        ),
        (
            [{"platform_field": "loan_amount"}, {"platform_field": "loan_amount"}],
            "field_used_twice",
        ),
    ],
)
def test_a_use_names_exactly_one_field_once(
    world: World, fields: list[dict[str, Any]], code: str
) -> None:
    body = {"code": CODE_F, "title": TITLE_F, "fields": fields}
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=body)) == (409, code)
    assert rows(world, "SELECT count(*) FROM assay.type_codes") == [(0,)]


def test_a_form_takes_its_own_tenants_active_definitions_only(world: World) -> None:
    theirs = definition(world, "Their field", sub="b-admin")
    body = {"code": CODE_F, "title": TITLE_F, "fields": [{"definition_id": theirs["id"]}]}
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=body)) == (
        404,
        "field_definition_not_found",
    )
    mine = definition(world, "My field")
    path = f"/api/field-definitions/{mine['id']}"
    ok(
        req(
            world,
            "PUT",
            path,
            "a-admin",
            json={"name": "My field", "sensitive": False, "status": "retired"},
        )
    )
    body["fields"] = [{"definition_id": mine["id"]}]
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=body)) == (
        409,
        "field_definition_retired",
    )


def test_a_code_is_taken_once_for_a_form_or_an_envelope_type(world: World) -> None:
    """One namespace: a code is a form's or an envelope type's, never both, and a retired
    type's code stays taken."""
    _, a_form, a_type = loan(world)
    again = {"code": CODE_F, "title": "Other"}
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=again)) == (409, "code_taken")
    as_type = {"code": CODE_F, "title": "Other", "forms": [{"built_in_form": "paystub"}]}
    assert refused(req(world, "POST", "/api/envelope-types", "a-admin", json=as_type)) == (
        409,
        "code_taken",
    )
    as_form = {"code": CODE_E, "title": "Other"}
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=as_form)) == (409, "code_taken")
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}",
            "a-admin",
            json={"title": TITLE_E, "forms": [{"form_type_id": a_form["id"]}], "status": "retired"},
        )
    )
    assert refused(req(world, "POST", "/api/forms", "a-admin", json=as_form)) == (409, "code_taken")
    # Another tenant's codes are its own.
    assert form(world, [], sub="b-admin")["code"] == CODE_F
    # The body of a change cannot name a code.
    change = req(
        world, "PUT", f"/api/forms/{a_form['id']}", "a-admin", json={"title": "X", "code": "OTHER"}
    )
    assert change.status_code == 422


def test_changing_a_form_makes_a_version_of_it_and_of_each_envelope_type_that_holds_it(
    world: World,
) -> None:
    made, a_form, a_type = loan(world)
    other = envelope(world, [{"built_in_form": "paystub"}], code="ZQXOTHER", title="Other type")
    used = ok(req(world, "GET", f"/api/forms/{a_form['id']}/used-by", "a-admin"))
    assert [(u["id"], u["code"]) for u in used["envelope_types"]] == [(a_type["id"], CODE_E)]
    count = audit_count(world)
    changed = ok(
        req(
            world,
            "PUT",
            f"/api/forms/{a_form['id']}",
            "a-admin",
            json={
                "title": "Zyqxtitle form two",
                "title_hints": [],
                "fields": [
                    {"definition_id": made[0]["id"], "required": True},
                    {"platform_field": "loan_number", "required": True},
                ],
            },
        )
    )
    assert (changed["code"], changed["title"], changed["version"], changed["title_hints"]) == (
        CODE_F,
        "Zyqxtitle form two",
        2,
        [],
    )
    assert [(f["name"], f["kind"], f["platform_field"]) for f in changed["fields"]] == [
        (NAMES[0], "amount", None),
        ("loan_number", "code", "loan_number"),
    ]
    assert [v["version"] for v in changed["versions"]] == [1, 2]
    # The envelope type that holds it is at its next version, with the form's new one; the
    # other is as it was.
    now = ok(req(world, "GET", f"/api/envelope-types/{a_type['id']}", "a-user"))
    assert (now["version"], now["title"]) == (2, TITLE_E)
    held = now["forms"][0]
    assert (held["code"], held["form_version"], held["title"]) == (CODE_F, 2, "Zyqxtitle form two")
    assert ok(req(world, "GET", f"/api/envelope-types/{other['id']}", "a-user"))["version"] == 1
    # One audit row, for the form, with how many envelope types the change reached.
    assert audit_count(world) == count + 1
    assert audit_rows(world, a_form["id"])[-1] == (
        "form_changed",
        "form",
        None,
        {
            "version": 2,
            "new_version": True,
            "status": "active",
            "fields": 2,
            "required": 2,
            "envelope_types_reached": 1,
        },
    )


def test_an_earlier_version_is_read_back_whole(world: World) -> None:
    """Title, title hints, fields in order with required and hint; an envelope type's title,
    pages, forms at their versions, and ignored reasons: each as the version said it."""
    made, a_form, a_type = loan(world)
    first_form = ok(req(world, "GET", f"/api/forms/{a_form['id']}", "a-user"))
    first_type = ok(req(world, "GET", f"/api/envelope-types/{a_type['id']}", "a-user"))
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}/ignored-reasons",
            "a-admin",
            json={"reasons": ["low_split_confidence"]},
        )
    )
    ok(
        req(
            world,
            "PUT",
            f"/api/forms/{a_form['id']}",
            "a-admin",
            json={
                "title": "Second",
                "title_hints": ["second hint"],
                "fields": [{"definition_id": made[2]["id"], "required": True}],
            },
        )
    )
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}",
            "a-admin",
            json={
                "title": "Second type",
                "pages_min": 2,
                "pages_max": 9,
                "forms": [{"built_in_form": "paystub", "pages_min": 1, "pages_max": 1}],
            },
        )
    )

    def said(body: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in body.items() if k not in ("current_version", "versions")}

    back = ok(req(world, "GET", f"/api/forms/{a_form['id']}?version=1", "a-user"))
    assert said(back) == said(first_form)
    assert (back["version"], back["current_version"]) == (1, 2)

    # The envelope type's versions: 1 as made, 2 the reasons, 3 the form's new version,
    # 4 its own change.
    def at(n: int) -> Any:
        return ok(req(world, "GET", f"/api/envelope-types/{a_type['id']}?version={n}", "a-user"))

    assert said(at(1)) == said(first_type)
    assert (at(2)["ignored_reasons"], at(2)["forms"]) == (
        ["low_split_confidence"],
        first_type["forms"],
    )
    assert [(f["code"], f["form_version"], f["title"]) for f in at(3)["forms"]] == [
        (CODE_F, 2, "Second"),
        (None, None, None),
    ]
    latest = at(4)
    assert (
        latest["title"],
        latest["pages_min"],
        latest["pages_max"],
        latest["current_version"],
    ) == (
        "Second type",
        2,
        9,
        4,
    )
    assert [(f["built_in_form"], f["pages_min"], f["pages_max"]) for f in latest["forms"]] == [
        ("paystub", 1, 1)
    ]
    assert latest["ignored_reasons"] == ["low_split_confidence"]
    assert req(world, "GET", f"/api/forms/{a_form['id']}?version=9", "a-user").status_code == 404
    assert req(world, "GET", f"/api/forms/{a_form['id']}?version=0", "a-user").status_code == 422


def test_a_save_that_changes_nothing_writes_nothing(world: World) -> None:
    made, a_form, a_type = loan(world)
    state = (
        "SELECT (SELECT count(*) FROM assay.audit_log), (SELECT count(*) FROM "
        "assay.form_type_versions), (SELECT count(*) FROM assay.envelope_type_versions), "
        "(SELECT count(*) FROM assay.form_type_fields), (SELECT count(*) FROM "
        "assay.envelope_type_forms)"
    )
    before = rows(world, state)
    same_form = {
        "title": TITLE_F,
        "title_hints": [HINT],
        "fields": [
            {"definition_id": made[0]["id"], "required": True},
            {"definition_id": made[1]["id"], "required": True, "hint": "Who borrows"},
            {"definition_id": made[2]["id"]},
        ],
    }
    assert (
        ok(req(world, "PUT", f"/api/forms/{a_form['id']}", "a-admin", json=same_form))["version"]
        == 1
    )
    same_type = {
        "title": TITLE_E,
        "forms": [
            {"form_type_id": a_form["id"]},
            {"built_in_form": "audit_trail", "expected": False},
        ],
    }
    path = f"/api/envelope-types/{a_type['id']}"
    assert ok(req(world, "PUT", path, "a-admin", json=same_type))["version"] == 1
    assert (
        ok(req(world, "PUT", path + "/ignored-reasons", "a-admin", json={"reasons": []}))["version"]
        == 1
    )
    assert rows(world, state) == before
    # A status alone is no new version: it is about today, not about what a version said.
    retired = ok(
        req(
            world,
            "PUT",
            f"/api/forms/{a_form['id']}",
            "a-admin",
            json={**same_form, "status": "retired"},
        )
    )
    assert (retired["status"], retired["version"]) == ("retired", 1)
    assert audit_rows(world, a_form["id"])[-1][3]["new_version"] is False


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"forms": []}, 422, None),
        ({"forms": [{}]}, 409, "form_not_allowed"),
        (
            {"forms": [{"built_in_form": "audit_trail"}, {"built_in_form": "audit_trail"}]},
            409,
            "form_used_twice",
        ),
        ({"forms": [{"built_in_form": "not_a_form"}]}, 422, None),
        (
            {"forms": [{"built_in_form": "paystub", "pages_min": 3, "pages_max": 2}]},
            409,
            "pages_not_allowed",
        ),
        ({"forms": [{"built_in_form": "paystub", "pages_min": 0}]}, 422, None),
        ({"pages_min": 5, "pages_max": 4}, 409, "pages_not_allowed"),
        ({"pages_max": 1001}, 422, None),
        ({"code": "AUDITTRAIL"}, 422, None),
    ],
)
def test_an_envelope_type_outside_the_limits_is_refused(
    world: World, change: dict[str, Any], status: int, code: str | None
) -> None:
    body = {"code": CODE_E, "title": TITLE_E, "forms": [{"built_in_form": "paystub"}], **change}
    response = req(world, "POST", "/api/envelope-types", "a-admin", json=body)
    assert response.status_code == status
    if code is not None:
        assert response.json()["detail"] == code
    assert rows(world, "SELECT count(*) FROM assay.type_codes") == [(0,)]


def test_an_envelope_type_holds_its_own_tenants_active_forms(world: World) -> None:
    theirs = form(world, [], sub="b-admin")
    body = {"code": CODE_E, "title": TITLE_E, "forms": [{"form_type_id": theirs["id"]}]}
    assert refused(req(world, "POST", "/api/envelope-types", "a-admin", json=body)) == (
        404,
        "form_not_found",
    )
    mine = form(world, [])
    ok(
        req(
            world,
            "PUT",
            f"/api/forms/{mine['id']}",
            "a-admin",
            json={"title": TITLE_F, "title_hints": [HINT], "status": "retired"},
        )
    )
    body["forms"] = [{"form_type_id": mine["id"]}]
    assert refused(req(world, "POST", "/api/envelope-types", "a-admin", json=body)) == (
        409,
        "form_retired",
    )


def test_the_limits_on_how_many(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    loan(world)
    monkeypatch.setattr(rules, "DEFINITIONS_MAX", 3)
    monkeypatch.setattr(rules, "FORMS_MAX", 1)
    monkeypatch.setattr(rules, "ENVELOPE_TYPES_MAX", 1)

    def post(path: str, body: dict[str, Any]) -> tuple[int, Any]:
        return refused(req(world, "POST", path, "a-admin", json=body))

    assert post("/api/field-definitions", {"name": "One more", "kind": "text"}) == (
        409,
        "too_many_field_definitions",
    )
    assert post("/api/forms", {"code": "MORE", "title": "More"}) == (409, "too_many_forms")
    more = {"code": "MORE", "title": "More", "forms": [{"built_in_form": "paystub"}]}
    assert post("/api/envelope-types", more) == (409, "too_many_envelope_types")
    assert rows(world, "SELECT count(*) FROM assay.type_codes WHERE code = 'MORE'") == [(0,)]


@pytest.mark.parametrize("reason", doctypes.NEVER_IGNORED)
def test_a_reason_that_is_never_ignored_is_refused(world: World, reason: str) -> None:
    _, _, a_type = loan(world)
    response = req(
        world,
        "PUT",
        f"/api/envelope-types/{a_type['id']}/ignored-reasons",
        "a-admin",
        json={"reasons": ["low_split_confidence", reason]},
    )
    assert refused(response) == (409, "reason_never_ignored")
    assert rows(world, "SELECT count(*) FROM assay.envelope_type_reasons") == [(0,)]


def test_ignored_reasons_are_set_by_version_and_audited_by_code(world: World) -> None:
    _, _, a_type = loan(world)
    path = f"/api/envelope-types/{a_type['id']}/ignored-reasons"
    one = ok(req(world, "PUT", path, "a-admin", json={"reasons": ["low_split_confidence"]}))
    assert (one["ignored_reasons"], one["version"]) == (["low_split_confidence"], 2)
    two = ok(req(world, "PUT", path, "a-admin", json={"reasons": ["ungrounded_value"]}))
    assert (two["ignored_reasons"], two["version"]) == (["ungrounded_value"], 3)
    unknown = req(world, "PUT", path, "a-admin", json={"reasons": ["not_a_reason"]})
    assert refused(unknown) == (409, "reason_not_ignorable")
    assert [r[3] for r in audit_rows(world, a_type["id"])[1:]] == [
        {"version": 2, "added": ["low_split_confidence"], "removed": []},
        {"version": 3, "added": ["ungrounded_value"], "removed": ["low_split_confidence"]},
    ]
    # Nothing is deleted: the reason taken away holds for the version it was in.
    assert rows(
        world,
        "SELECT reason, version_from, version_to FROM assay.envelope_type_reasons ORDER BY 2",
    ) == [("low_split_confidence", 2, 3), ("ungrounded_value", 3, None)]


# --- A document's envelope type ---------------------------------------------------------------


def test_a_documents_envelope_type_is_suggested_assigned_and_its_fields_checked(
    world: World,
) -> None:
    _, _, a_type = loan(world)
    doc = a_document(
        world,
        ["low_split_confidence"],
        [(f"amount:{NAMES[0]}", "250000.00"), ("title", "Zyqxtitle Packet")],
    )
    first = ok(req(world, "GET", f"/api/documents/{doc}/envelope", "a-user"))
    assert (first["envelope_type"], first["origin"]) == (None, None)
    # The type's own title matches the document's form title; its form's title does not.
    assert [(s["code"], s["score"]) for s in first["suggestions"]] == [(CODE_E, 1)]
    assert first["review"] == ["low_split_confidence"]
    path = f"/api/documents/{doc}/envelope"
    assigned = ok(req(world, "PUT", path, "a-admin", json={"envelope_type_id": a_type["id"]}))
    assert (assigned["envelope_type"]["id"], assigned["origin"]) == (a_type["id"], "assigned")
    assert assigned["assigned_by"] is not None
    assert [(f["name"], f["required"], f["present"]) for f in assigned["expected"]] == [
        (NAMES[0], True, True),
        (NAMES[1], True, False),
        (NAMES[2], False, False),
    ]
    # Applied at the next attempt.
    assert (assigned["applied"], assigned["applied_version"]) == (False, None)
    # Who assigned it is for admins.
    assert ok(req(world, "GET", path, "a-user"))["assigned_by"] is None
    # Another tenant's admin can neither read nor assign it; a tenant user cannot assign.
    assert req(world, "GET", path, "b-admin").status_code == 404
    assert (
        req(world, "PUT", path, "a-user", json={"envelope_type_id": a_type["id"]}).status_code
        == 403
    )
    assert audit_rows(world, doc) == [
        (
            "envelope_assigned",
            "document",
            None,
            {
                "before": {"envelope_type_id": None, "version": None},
                "after": {"envelope_type_id": a_type["id"], "version": 1},
                "origin": "assigned",
            },
        )
    ]
    # An example of the type, recorded once; the same type again records nothing.
    ok(req(world, "PUT", path, "a-admin", json={"envelope_type_id": a_type["id"]}))
    assert rows(
        world,
        "SELECT envelope_type_id::text, document_id, attempt, origin FROM assay.envelope_type_examples",  # noqa: E501
    ) == [(a_type["id"], doc, 1, "assigned")]
    assert len(audit_rows(world, doc)) == 1


def test_a_cleared_document_keeps_its_example_and_names_no_type(world: World) -> None:
    """What slice 5's rule rests on: the example row stays (the history), and the
    document's own row no longer names the type, so the example teaches nothing."""
    _, _, a_type = loan(world)
    doc = a_document(world, [], [])
    path = f"/api/documents/{doc}/envelope"
    ok(req(world, "PUT", path, "a-admin", json={"envelope_type_id": a_type["id"]}))
    cleared = ok(req(world, "PUT", path, "a-admin", json={"envelope_type_id": None}))
    assert (cleared["envelope_type"], cleared["origin"]) == (None, "cleared")
    assert rows(world, "SELECT count(*) FROM assay.envelope_type_examples") == [(1,)]
    teaching = (
        "SELECT count(*) FROM assay.envelope_type_examples x JOIN assay.document_envelopes d "
        "ON d.tenant_id = x.tenant_id AND d.document_id = x.document_id "
        "AND d.envelope_type_id = x.envelope_type_id"
    )
    assert rows(world, teaching) == [(0,)]
    assert audit_rows(world, doc)[-1][3] == {
        "before": {"envelope_type_id": a_type["id"], "version": 1},
        "after": {"envelope_type_id": None, "version": None},
        "origin": "cleared",
    }


def test_a_type_of_another_tenant_or_a_retired_one_cannot_be_assigned(world: World) -> None:
    doc = a_document(world, [], [])
    theirs = envelope(world, [{"built_in_form": "paystub"}], sub="b-admin")
    path = f"/api/documents/{doc}/envelope"
    response = req(world, "PUT", path, "a-admin", json={"envelope_type_id": theirs["id"]})
    assert refused(response) == (404, "envelope_type_not_found")
    mine = envelope(world, [{"built_in_form": "paystub"}], status="retired")
    response = req(world, "PUT", path, "a-admin", json={"envelope_type_id": mine["id"]})
    assert refused(response) == (409, "envelope_type_retired")
    assert rows(world, "SELECT count(*) FROM assay.document_envelopes") == [(0,)]


def test_ignoring_a_reason_applies_at_once_and_the_document_is_ready(world: World) -> None:
    """A reviewer ignores the reason for the document's envelope type, and the document is
    ready, with no model call (the demo's path, owner 2026-12-07, kept)."""
    made = definition(world, NAMES[0], "amount")
    a_form = form(world, [{"definition_id": made["id"], "required": True}])
    a_type = envelope(world, [{"form_type_id": a_form["id"]}])
    doc = a_document(world, ["low_split_confidence"], [(f"amount:{NAMES[0]}", "250000.00")])
    ok(
        req(
            world,
            "PUT",
            f"/api/documents/{doc}/envelope",
            "a-admin",
            json={"envelope_type_id": a_type["id"]},
        )
    )
    path = f"/api/documents/{doc}/envelope/apply"
    # Not ignored yet: it stays in review and says why.
    assert ok(req(world, "POST", path, "a-admin")) == {
        "status": "needs_review",
        "remaining": ["low_split_confidence"],
        "ignored": [],
    }
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}/ignored-reasons",
            "a-admin",
            json={"reasons": ["low_split_confidence"]},
        )
    )
    assert req(world, "POST", path, "a-user").status_code == 403
    assert ok(req(world, "POST", path, "a-admin")) == {
        "status": "ready",
        "remaining": [],
        "ignored": ["low_split_confidence"],
    }
    assert rows(world, "SELECT status FROM assay.documents WHERE id = %s", doc) == [("ready",)]
    event = rows(
        world,
        "SELECT step, status, detail->>'envelope_type', detail->'envelope_type_version', "
        "detail->'ignored' FROM assay.document_events WHERE document_id = %s AND step = 'review'",
        doc,
    )
    assert event == [("review", "reviewed", a_type["id"], 2, ["low_split_confidence"])]
    # Named by the document's ID, and by the type's ID and version: never a code or a name.
    assert audit_rows(world, doc)[-1] == (
        "envelope_applied",
        "document",
        None,
        {
            "attempt": 1,
            "envelope_type_id": a_type["id"],
            "version": 2,
            "ignored": ["low_split_confidence"],
        },
    )
    # Once ready, there is nothing to apply.
    assert refused(req(world, "POST", path, "a-admin")) == (409, "not_needs_review")


def test_a_missing_required_field_or_a_never_ignored_reason_keeps_it_in_review(
    world: World,
) -> None:
    _, _, a_type = loan(world)
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}/ignored-reasons",
            "a-admin",
            json={"reasons": ["low_split_confidence"]},
        )
    )
    doc = a_document(world, ["low_split_confidence", "validation_failed"], [])
    ok(
        req(
            world,
            "PUT",
            f"/api/documents/{doc}/envelope",
            "a-admin",
            json={"envelope_type_id": a_type["id"]},
        )
    )
    result = ok(req(world, "POST", f"/api/documents/{doc}/envelope/apply", "a-admin"))
    assert result == {
        "status": "needs_review",
        "remaining": [doctypes.REQUIRED_FIELD_MISSING, "validation_failed"],
        "ignored": ["low_split_confidence"],
    }
    # A document with no type has nothing to apply.
    bare = a_document(world, ["low_split_confidence"], [])
    assert refused(req(world, "POST", f"/api/documents/{bare}/envelope/apply", "a-admin")) == (
        409,
        "no_envelope_type",
    )


def test_a_platform_field_is_expected_by_its_fixed_name(world: World) -> None:
    a_form = form(world, [{"platform_field": "loan_amount", "required": True}])
    a_type = envelope(world, [{"form_type_id": a_form["id"]}])
    doc = a_document(world, [], [("loan_amount", "250000.00")], status="ready")
    view = ok(
        req(
            world,
            "PUT",
            f"/api/documents/{doc}/envelope",
            "a-admin",
            json={"envelope_type_id": a_type["id"]},
        )
    )
    assert [(f["name"], f["kind"], f["present"]) for f in view["expected"]] == [
        ("loan_amount", "amount", True)
    ]


def test_an_attempt_says_which_type_and_version_it_ran_with(world: World) -> None:
    _, a_form, a_type = loan(world)
    doc = a_document(world, [], [], status="ready")
    path = f"/api/documents/{doc}/envelope"
    ok(req(world, "PUT", path, "a-admin", json={"envelope_type_id": a_type["id"]}))
    event = "UPDATE assay.document_events SET detail = detail || %s WHERE document_id = %s"
    run(world, event, Jsonb({"envelope_type": a_type["id"], "envelope_type_version": 1}), doc)
    view = ok(req(world, "GET", path, "a-user"))
    assert (view["applied"], view["applied_version"]) == (True, 1)
    # An attempt from before envelope types names the form the type was made from.
    run(
        world,
        "UPDATE assay.document_events SET detail = %s WHERE document_id = %s",
        Jsonb({"review": [], "document_type": a_form["id"]}),
        doc,
    )
    view = ok(req(world, "GET", path, "a-user"))
    assert (view["applied"], view["applied_version"]) == (True, None)


# --- A proposal -------------------------------------------------------------------------------


def test_a_proposal_is_built_from_the_document_and_writes_nothing(world: World) -> None:
    existing = definition(world, "Zyqxname lender")
    doc = a_document(
        world,
        [],
        [
            ("title", "Zyqxtitle Agreement"),
            ("party:Zyqxname lender", "Example Lender LLC"),
            ("amount:Loan amount", "1000.00"),
            ("amount:Fee <b>due</b>:", "25.00"),
            ("party:Zyqxname  LENDER", "Example Lender LLC"),
        ],
        status="ready",
    )
    run(
        world,
        "UPDATE assay.extracted_fields SET kind = CASE WHEN field LIKE 'amount%%' THEN 'amount' "
        "ELSE 'text' END WHERE document_id = %s",
        doc,
    )
    with psycopg.connect(world.url) as conn:
        part = uuid.uuid4()
        conn.execute(
            "INSERT INTO assay.document_parts (id, tenant_id, document_id, attempt, start_page, "
            "end_page, form_type, method) VALUES (%s, %s, %s, 1, 3, 3, 'audit_trail', 'rule')",
            (part, world.a, doc),
        )
    counted = (
        "SELECT (SELECT count(*) FROM assay.audit_log), (SELECT count(*) FROM assay.type_codes), "
        "(SELECT count(*) FROM assay.field_definitions)"
    )
    before = rows(world, counted)
    proposal = ok(
        req(
            world, "POST", "/api/envelope-types/proposal", "a-admin", json={"document_id": str(doc)}
        )
    )
    assert rows(world, counted) == before
    assert (proposal["title"], proposal["pages_min"], proposal["pages_max"]) == (
        "Zyqxtitle Agreement",
        2,
        2,
    )
    general, trail = proposal["forms"]
    assert (general["built_in_form"], general["title"], general["pages_min"]) == (
        None,
        "Zyqxtitle Agreement",
        2,
    )
    # A name once; a platform field's name left out; characters a name may not have dropped;
    # a definition the tenant already has, by name and kind.
    assert sorted(
        (rules.name_key(f["name"]), f["kind"], f["definition_id"]) for f in general["fields"]
    ) == [("fee b due b", "amount", None), ("zyqxname lender", "text", existing["id"])]
    assert all(rules.TEXT_PATTERN.match(f["name"]) for f in general["fields"])
    assert (trail["built_in_form"], trail["pages_min"], trail["fields"]) == ("audit_trail", 1, [])
    # Another tenant's document does not exist for it.
    theirs = req(
        world, "POST", "/api/envelope-types/proposal", "b-admin", json={"document_id": str(doc)}
    )
    assert refused(theirs) == (404, "document_not_found")


# --- The history ------------------------------------------------------------------------------


def test_the_history_filters_by_envelope_type_and_shows_it_on_the_row(world: World) -> None:
    _, _, a_type = loan(world)
    typed = a_document(world, [], [], status="ready")
    bare = a_document(world, [], [], status="ready")
    ok(
        req(
            world,
            "PUT",
            f"/api/documents/{typed}/envelope",
            "a-admin",
            json={"envelope_type_id": a_type["id"]},
        )
    )
    start = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()

    def listed(value: str | None) -> dict[str, dict[str, Any]]:
        params = {"from": start, "page_size": 50, **({"envelope_type": value} if value else {})}
        body = ok(req(world, "GET", "/api/documents", "a-user", params=params))
        return {d["id"]: d for d in body["documents"]}

    everything = listed(None)
    assert everything[str(typed)]["envelope_type"] == {
        "id": a_type["id"],
        "code": CODE_E,
        "title": TITLE_E,
    }
    # A row with no type is what it was before envelope types: no such key.
    assert "envelope_type" not in everything[str(bare)]
    assert set(listed(a_type["id"])) == {str(typed)}
    none = listed("none")
    assert str(bare) in none and str(typed) not in none
    assert (
        req(world, "GET", "/api/documents", "a-user", params={"envelope_type": "x"}).status_code
        == 422
    )
    # Another tenant's type finds nothing of this tenant's.
    assert listed(str(uuid.uuid4())) == {}


# --- Audit rows hold no word of the tenant's --------------------------------------------------


def test_no_audit_row_holds_a_code_a_title_a_hint_or_a_name(world: World) -> None:
    """Every action of this slice, with distinctive words planted in every place a tenant
    writes one; then every audit row is searched for them."""
    made, a_form, a_type = loan(world)
    doc = a_document(world, ["low_split_confidence"], [(f"amount:{NAMES[0]}", "1.00")])
    path = f"/api/field-definitions/{made[2]['id']}"
    ok(req(world, "PUT", path, "a-admin", json={"name": "Zyqxname other", "sensitive": True}))
    ok(
        req(
            world,
            "PUT",
            f"/api/forms/{a_form['id']}",
            "a-admin",
            json={"title": "Zyqxtitle two", "title_hints": ["zyqxhint two"]},
        )
    )
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}",
            "a-admin",
            json={"title": "Zyqxtitle three", "forms": [{"form_type_id": a_form["id"]}]},
        )
    )
    ok(
        req(
            world,
            "PUT",
            f"/api/envelope-types/{a_type['id']}/ignored-reasons",
            "a-admin",
            json={"reasons": ["low_split_confidence"]},
        )
    )
    ok(
        req(
            world,
            "PUT",
            f"/api/documents/{doc}/envelope",
            "a-admin",
            json={"envelope_type_id": a_type["id"]},
        )
    )
    ok(req(world, "POST", f"/api/documents/{doc}/envelope/apply", "a-admin"))
    actions = {
        r[0]
        for r in rows(
            world, "SELECT DISTINCT action FROM assay.audit_log WHERE category = 'document'"
        )
    }
    assert actions >= {
        "field_definition_created",
        "field_definition_changed",
        "form_created",
        "form_changed",
        "envelope_type_created",
        "envelope_type_changed",
        "envelope_type_reasons_changed",
        "envelope_assigned",
        "envelope_applied",
    }
    found = rows(
        world,
        "SELECT action FROM assay.audit_log a WHERE row_to_json(a)::text ILIKE '%%zyqx%%' "
        "OR row_to_json(a)::text ILIKE '%%zqx%%'",
    )
    assert found == []
    labelled = rows(
        world,
        "SELECT action FROM assay.audit_log WHERE target_label IS NOT NULL AND target_type IN "
        "('field_definition', 'form', 'envelope_type')",
    )
    assert labelled == []


@pytest.mark.parametrize("sub", ["m-admin", "m-user"])
def test_a_master_role_is_served_no_label_for_a_tenant_worded_target(
    world: World, sub: str
) -> None:
    """New rows have none to serve; **a demo row stored before keeps its label in the
    database and is served without it**, in Audit history and in its export."""
    stored = {}
    with psycopg.connect(world.url) as conn:
        for target_type in ("document_type", "field_definition", "form", "envelope_type", "batch"):
            target = str(uuid.uuid4())
            stored[target_type] = target
            conn.execute(
                "INSERT INTO assay.audit_log (tenant_id, actor_email, actor_role, category, "
                "action, target_type, target_id, target_label, detail, outcome) VALUES (%s, "
                "'admin@example.test', 'tenant-admin', 'document', 'document_type_created', %s, "
                "%s, 'ZQXLABEL', %s, 'success')",
                (world.a, target_type, target, Jsonb({"fields": 1})),
            )
    events = ok(req(world, "GET", "/api/admin/audit", sub, params={"page_size": 50}))["events"]
    served = {
        e["target_type"]: e["target_label"] for e in events if e["target_id"] in stored.values()
    }
    assert served == {
        "document_type": None,
        "field_definition": None,
        "form": None,
        "envelope_type": None,
        # Any other target's label is served as before.
        "batch": "ZQXLABEL",
    }
    export = req(world, "GET", "/api/admin/audit", sub, params={"format": "csv"})
    assert export.status_code == 200
    lines = [line for line in export.text.splitlines() if any(t in line for t in stored.values())]
    assert len(lines) == 4 and all("ZQXLABEL" not in line for line in lines)
    assert sum("ZQXLABEL" in line for line in export.text.splitlines()) == 1
    # The stored rows are as they were.
    assert rows(world, "SELECT count(*) FROM assay.audit_log WHERE target_label = 'ZQXLABEL'") == [
        (5,)
    ]
    run(world, "DELETE FROM assay.audit_log WHERE target_label = 'ZQXLABEL'")


# The demo's tests (test_api_doctypes.py, removed with its routes) and what holds the same
# thing here:
#
# - an admin makes a type and every member reads it:
#   test_an_admin_makes_definitions_a_form_and_an_envelope_type_and_every_member_reads_them
# - a tenant user changes nothing: test_the_role_matrix_and_a_refused_call_writes_nothing
# - a type outside the limits is refused: test_a_definition_outside_the_limits_is_refused,
#   test_a_form_outside_the_limits_is_refused, test_an_envelope_type_outside_the_limits_is_refused
# - a code is taken once: test_a_code_is_taken_once_for_a_form_or_an_envelope_type
# - a reason that is never ignored is refused: test_a_reason_that_is_never_ignored_is_refused
# - ignored reasons are set, retired and audited by code:
#   test_ignored_reasons_are_set_by_version_and_audited_by_code,
#   test_no_audit_row_holds_a_code_a_title_a_hint_or_a_name
# - a document's type is suggested, assigned and its fields checked:
#   test_a_documents_envelope_type_is_suggested_assigned_and_its_fields_checked
# - a type of another tenant cannot be assigned:
#   test_a_type_of_another_tenant_or_a_retired_one_cannot_be_assigned
# - changing a type retires its old fields and keeps its code:
#   test_changing_a_form_makes_a_version_of_it_and_of_each_envelope_type_that_holds_it,
#   test_an_earlier_version_is_read_back_whole,
#   test_a_code_is_taken_once_for_a_form_or_an_envelope_type
# - ignoring a reason applies at once and the document is ready:
#   test_ignoring_a_reason_applies_at_once_and_the_document_is_ready
# - a missing required field or a never-ignored reason keeps it in review:
#   test_a_missing_required_field_or_a_never_ignored_reason_keeps_it_in_review
