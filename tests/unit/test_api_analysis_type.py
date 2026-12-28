"""Contract Analysis through the API: a group checked against one of the tenant's envelope
types (owner, 2026-12-27). Against a real PostgreSQL, with the type made through the
tenant's own routes and the documents as the pipeline leaves them. Everything is made up.

- The person running the analysis chooses the type; a tenant user may.
- Code says which forms are present and which required fields are filled. **The model's
  request holds nothing of the type.**
- The type's titles and names are the tenant's wording: in the commentary, in the tenant's
  bucket, and in no row of the analysis, the usage or the audit trail. The audit row has
  the type's ID, its version and two counts.
- Another tenant's type, a retired one and an unknown one stop the analysis before
  anything is read or asked.
- An analysis with no type chosen is exactly what it was.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from assay_api import analysis
from assay_schemas import analysis as rules
from tests.unit.pgtest import requires_db
from tests.unit.test_api_analyses import (  # noqa: F401
    World,
    _as_it_was,
    _seed,
    everything_stored,
    made_up,
    tool_reply,
    w,
)

pytestmark = requires_db

NOTE = "SYNTHETIC TEST DOCUMENT - not a real note. Assay Insights build checks."
# The tenant's own wording, each word of it found nowhere else.
TYPE_TITLE = "Qorvath closing set"
FORM_TITLE = "Qorvath note"
HINT = "Vellmark promissory"
REQUIRED = ("Zentrobor borrower", "Maturity plindate")
OPTIONAL = "Wexfen rider"
WORDING = ("Qorvath", "Vellmark", "Zentrobor", "plindate", "Wexfen", "EQORV", "QORVN")


def fact(name: str, value: str, page: int = 1) -> analysis.Fact:
    return analysis.Fact("general_form", name, value, None, None, page)


def ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture(scope="module")
def typed(w: World) -> Iterator[dict[str, Any]]:  # noqa: F811
    """Tenant A's envelope type: its own form (two required fields, one optional), a loan
    application, a pay stub, and an identity document that is not expected. And a note of
    tenant A whose stored title and labels fit the form."""
    made = [
        ok(
            w.req(
                "POST",
                "/api/field-definitions",
                "a-admin",
                json={"name": name, "kind": "text", "sensitive": False},
            ),
            201,
        )
        for name in (*REQUIRED, OPTIONAL)
    ]
    form = ok(
        w.req(
            "POST",
            "/api/forms",
            "a-admin",
            json={
                "code": "QORVN",
                "title": FORM_TITLE,
                "title_hints": [HINT],
                "fields": [
                    {"definition_id": made[0]["id"], "required": True},
                    {"definition_id": made[1]["id"], "required": True},
                    {"definition_id": made[2]["id"]},
                    {"platform_field": "loan_amount", "required": True},
                ],
            },
        ),
        201,
    )
    envelope = ok(
        w.req(
            "POST",
            "/api/envelope-types",
            "a-admin",
            json={
                "code": "EQORV",
                "title": TYPE_TITLE,
                "forms": [
                    {"form_type_id": form["id"]},
                    {"built_in_form": "loan_application"},
                    {"built_in_form": "paystub"},
                    {"built_in_form": "id_document", "expected": False},
                ],
            },
        ),
        201,
    )
    note_text = "\n".join([NOTE, "VELLMARK PROMISSORY NOTE", "Borrower: Mara Testperson"])
    w.docs["note"] = _seed(
        w.db,
        w.texts,
        "a",
        "note-private-name.pdf",
        (
            note_text,
            [
                fact("title", "Vellmark Promissory Note"),
                fact("party: Zentrobor borrower name", "Mara Testperson"),
            ],
            ("general_form",),
        ),
    )
    other = ok(
        w.req(
            "POST",
            "/api/envelope-types",
            "b-admin",
            json={"code": "EOTHER", "title": "Other", "forms": [{"built_in_form": "paystub"}]},
        ),
        201,
    )
    yield {"envelope": envelope, "form": form, "other": other}


def run(w: World, names: list[str], type_id: Any, sub: str = "a-user") -> Any:  # noqa: F811
    return w.run(names, sub, envelope_type_id=str(type_id))


def test_the_group_is_checked_form_by_form_and_field_by_field(
    w: World,  # noqa: F811
    typed: dict[str, Any],
) -> None:
    body = ok(run(w, ["application", "note"], typed["envelope"]["id"]))
    checked = body["type_check"]
    assert (checked["code"], checked["title"], checked["envelope_type_version"]) == (
        "EQORV",
        TYPE_TITLE,
        1,
    )
    assert checked["envelope_type_id"] == typed["envelope"]["id"]
    assert [
        (f["position"], f["title"], f["built_in"], f["expected"], f["state"], f["documents"])
        for f in checked["forms"]
    ] == [
        (1, FORM_TITLE, None, True, "present", [2]),
        (2, "", "loan_application", True, "present", [1]),
        (3, "", "paystub", True, "not_found", []),
        (4, "", "id_document", False, "not_found", []),
    ]
    # Only required fields are listed. The platform's field is filled by the application.
    assert [(f["form"], f["name"], f["state"], f["places"]) for f in checked["fields"]] == [
        (1, REQUIRED[0], "filled", [{"document": 2, "page": 1}]),
        (1, REQUIRED[1], "not_filled", []),
        (1, "loan_amount", "filled", [{"document": 1, "page": 1}]),
    ]
    assert (checked["forms_missing"], checked["fields_missing"]) == (1, 1)
    # The check adds no finding and takes none away.
    plain = ok(w.run(["application", "note"]))
    assert body["findings"] == plain["findings"] and plain["type_check"] is None
    assert body["check_version"] == plain["check_version"] == rules.CHECK_VERSION


def test_the_model_is_sent_nothing_of_the_type(w: World, typed: dict[str, Any]) -> None:  # noqa: F811
    ok(run(w, ["application", "stub"], typed["envelope"]["id"]))
    with_type = json.dumps(w.bedrock.sent[-1], ensure_ascii=False)
    ok(w.run(["application", "stub"]))
    without = json.dumps(w.bedrock.sent[-1], ensure_ascii=False)
    # The marker of each call is its own; everything else is the same request.
    assert len(with_type) == len(without)
    for word in (*WORDING, typed["envelope"]["id"], typed["form"]["id"]):
        assert word not in with_type


def test_the_tenants_wording_is_in_the_commentary_and_in_no_row(
    w: World,  # noqa: F811
    typed: dict[str, Any],
) -> None:
    before = everything_stored(w)
    body = ok(run(w, ["application", "note"], typed["envelope"]["id"], "a-admin"))
    [stored] = [
        json.loads(raw)
        for (_bucket, key), raw in w.log.objects.items()
        if key.endswith(f"{body['id']}.json")
    ]
    assert stored["type_check"] == body["type_check"]
    assert stored["type_check"]["version"] == rules.TYPE_CHECK_VERSION
    added = everything_stored(w).replace(before, "")
    for word in WORDING:
        assert word not in added, word
    [detail] = w.db.rows(
        "SELECT detail FROM assay.audit_log WHERE action = 'contract_analysis_run' "
        "AND target_id = %s",
        body["id"],
    )
    assert {
        k: detail[0][k]
        for k in ("envelope_type", "envelope_type_version", "forms_missing", "fields_missing")
    } == {
        "envelope_type": typed["envelope"]["id"],
        "envelope_type_version": 1,
        "forms_missing": 1,
        "fields_missing": 1,
    }
    # Read back, it is the same check; for a tenant user too.
    for sub in ("a-admin", "a-user"):
        again = ok(w.req("GET", f"/api/analyses/{body['id']}", sub))
        assert again["type_check"] == body["type_check"]


def test_an_analysis_with_no_type_is_what_it_was(w: World, typed: dict[str, Any]) -> None:  # noqa: F811
    body = ok(w.run(["application", "stub"]))
    assert body["type_check"] is None
    [stored] = [
        json.loads(raw)
        for (_bucket, key), raw in w.log.objects.items()
        if key.endswith(f"{body['id']}.json")
    ]
    assert "type_check" not in stored
    [detail] = w.db.rows(
        "SELECT detail FROM assay.audit_log WHERE action = 'contract_analysis_run' "
        "AND target_id = %s",
        body["id"],
    )
    assert set(detail[0]) == {
        "documents",
        "pages",
        "findings",
        "model",
        "model_answered",
        "status",
        "check_version",
    }


def test_a_type_that_is_not_the_tenants_own_active_one_stops_the_analysis(
    w: World,  # noqa: F811
    typed: dict[str, Any],
) -> None:
    before = everything_stored(w)
    reads = len(w.texts.readers)
    for type_id, expected in (
        (typed["other"]["id"], (404, "envelope_type_not_found")),
        (uuid.uuid4(), (404, "envelope_type_not_found")),
    ):
        refused = run(w, ["application"], type_id)
        assert (refused.status_code, refused.json()["detail"]) == expected
    assert run(w, ["application"], "not-an-id").status_code == 422
    # Retired: not offered, and refused if asked for all the same.
    retired = ok(
        w.req(
            "POST",
            "/api/envelope-types",
            "a-admin",
            json={
                "code": "ERETIRED",
                "title": "Retired",
                "forms": [{"built_in_form": "paystub"}],
                "status": "retired",
            },
        ),
        201,
    )
    refused = run(w, ["application"], retired["id"])
    assert (refused.status_code, refused.json()["detail"]) == (409, "envelope_type_retired")
    # Nothing was read, asked or recorded for any of them.
    assert w.bedrock.sent == [] and len(w.texts.readers) == reads
    after = everything_stored(w)
    assert "contract_analysis_run" not in after.replace(before, "")
    assert after.count('"action": "contract_analysis_run"') == before.count(
        '"action": "contract_analysis_run"'
    )
    # No master role runs an analysis, with a type or without.
    for sub in ("m-admin", "m-user"):
        assert run(w, ["application"], typed["envelope"]["id"], sub).status_code == 403


def test_the_check_records_the_types_version_of_its_day(
    w: World,  # noqa: F811
    typed: dict[str, Any],
) -> None:
    first = ok(run(w, ["application"], typed["envelope"]["id"]))
    assert first["type_check"]["envelope_type_version"] == 1
    changed = ok(
        w.req(
            "PUT",
            f"/api/envelope-types/{typed['envelope']['id']}",
            "a-admin",
            json={"title": TYPE_TITLE, "forms": [{"built_in_form": "loan_application"}]},
        )
    )
    assert changed["version"] == 2
    try:
        second = ok(run(w, ["application"], typed["envelope"]["id"]))
        assert second["type_check"]["envelope_type_version"] == 2
        assert [f["built_in"] for f in second["type_check"]["forms"]] == ["loan_application"]
        assert (
            second["type_check"]["forms_missing"],
            second["type_check"]["fields"],
        ) == (0, [])
        # The earlier analysis still says what it was checked against.
        again = ok(w.req("GET", f"/api/analyses/{first['id']}"))
        assert again["type_check"] == first["type_check"]
    finally:
        ok(
            w.req(
                "PUT",
                f"/api/envelope-types/{typed['envelope']['id']}",
                "a-admin",
                json={
                    "title": TYPE_TITLE,
                    "forms": [
                        {"form_type_id": typed["form"]["id"]},
                        {"built_in_form": "loan_application"},
                        {"built_in_form": "paystub"},
                        {"built_in_form": "id_document", "expected": False},
                    ],
                },
            )
        )


def test_a_stored_check_that_is_not_whole_is_not_sent_in_part(
    w: World,  # noqa: F811
    typed: dict[str, Any],
) -> None:
    body = ok(run(w, ["application", "note"], typed["envelope"]["id"]))
    [(place, raw)] = [
        (k, v) for k, v in w.log.objects.items() if k[1].endswith(f"{body['id']}.json")
    ]
    stored = json.loads(raw)
    for broken in (
        {**stored["type_check"], "extra": "x"},
        # A document that is not in the analysis's list.
        {
            **stored["type_check"],
            "forms": [{**stored["type_check"]["forms"][0], "documents": [9]}],
        },
    ):
        w.log.objects[place] = json.dumps({**stored, "type_check": broken}).encode()
        again = ok(w.req("GET", f"/api/analyses/{body['id']}"))
        assert again["type_check"] is None
        # The findings and the overview are untouched by it.
        assert again["overview"] == body["overview"]
    w.log.objects[place] = raw


def test_the_made_up_documents_say_they_are(w: World) -> None:  # noqa: F811
    assert made_up().NOTE in made_up().application()[0]
    assert NOTE.startswith("SYNTHETIC TEST DOCUMENT")
    assert tool_reply([])["stopReason"] == "tool_use"
