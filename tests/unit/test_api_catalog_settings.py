"""A catalog model's two request settings in the API (the catalog deploy; owner, 2026-12-04).

`GET /admin/tenants/{id}/models` answers both master roles with the catalog, and each model
there now also says whether its tool is marked strict and, where it has one, its long-prompt
threshold: two settings of the catalog, with nothing of any tenant's. **A tenant's own routes
answer with neither.** Nothing writes either through the API: they are stack config's.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from tests.unit.pgtest import requires_db
from tests.unit.test_api_step5 import HAIKU, OPUS, SONNET, World, req, world

pytestmark = requires_db
__all__ = ["world"]  # the fixture, re-used

SETTINGS = ("strict_tools", "long_prompt_tokens")


@pytest.fixture
def opus_without_the_mark(world: World) -> Iterator[None]:
    """One model of the test catalog as a newer model is configured, for one test."""
    with psycopg.connect(world.url) as conn:
        conn.execute(
            "UPDATE assay.ai_models SET strict_tools = false, long_prompt_tokens = 100000 "
            "WHERE id = %s",
            (OPUS,),
        )
    try:
        yield
    finally:
        with psycopg.connect(world.url) as conn:
            conn.execute(
                "UPDATE assay.ai_models SET strict_tools = true, long_prompt_tokens = NULL "
                "WHERE id = %s",
                (OPUS,),
            )


@pytest.mark.parametrize("role", ["m-admin", "m-user"])
def test_both_master_roles_see_each_models_mark_and_threshold(
    world: World, opus_without_the_mark: None, role: str
) -> None:
    body = req(world, "GET", f"/api/admin/tenants/{world.a}/models", role).json()
    by_id = {m["id"]: m for m in body["catalog"]}
    assert {key: (m["strict_tools"], m["long_prompt_tokens"]) for key, m in by_id.items()} == {
        str(HAIKU): (True, None),
        str(SONNET): (True, None),
        str(OPUS): (False, 100_000),
    }
    # The answer is the catalog and the tenant's lists, as before: no other key anywhere.
    assert set(body) == {"catalog", "available", "selected"}
    for entry in body["catalog"]:
        assert set(entry) == {
            "id",
            "name",
            "profile_id",
            "jobs",
            "price_in",
            "price_out",
            *SETTINGS,
        }


def keys_of(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for inner in value.values() for key in keys_of(inner)}
    if isinstance(value, list):
        return {key for inner in value for key in keys_of(inner)}
    return set()


def test_a_tenants_own_settings_show_neither(world: World, opus_without_the_mark: None) -> None:
    """The tenant's Settings shows a model's name and prices, and nothing new: neither value
    is anywhere in what a tenant admin is answered with, also for a model that has both."""
    made = req(
        world,
        "PUT",
        f"/api/admin/tenants/{world.a}/models",
        "m-admin",
        json={"ingest": [str(HAIKU), str(OPUS)], "query": [str(SONNET)]},
    )
    assert made.status_code == 200
    try:
        body = req(world, "GET", "/api/settings/models", "a-admin").json()
        assert str(OPUS) in {m["id"] for m in body["available"]["ingest"]}
        assert not keys_of(body) & set(SETTINGS)
        chosen = req(
            world,
            "PUT",
            "/api/settings/models",
            "a-admin",
            json={"ingest_model": str(HAIKU), "query_model": str(SONNET)},
        )
        assert chosen.status_code == 200 and not keys_of(chosen.json()) & set(SETTINGS)
    finally:
        req(
            world,
            "PUT",
            f"/api/admin/tenants/{world.a}/models",
            "m-admin",
            json={"ingest": [str(HAIKU)], "query": [str(SONNET)]},
        )


@pytest.mark.parametrize(
    "body",
    [
        {"ingest": [str(HAIKU)], "query": [str(SONNET)], "strict_tools": False},
        {"ingest": [str(HAIKU)], "query": [str(SONNET)], "long_prompt_tokens": 100000},
    ],
)
def test_no_route_takes_either_setting(world: World, body: dict[str, Any]) -> None:
    """The two settings are stack config's, loaded by the seed. A request that names one is
    refused whole, and the catalog is as it was."""
    refused = req(world, "PUT", f"/api/admin/tenants/{world.a}/models", "m-admin", json=body)
    assert refused.status_code == 422
    with psycopg.connect(world.url) as conn:
        rows = conn.execute(
            "SELECT strict_tools, long_prompt_tokens FROM assay.ai_models WHERE id = ANY(%s)",
            ([HAIKU, SONNET, OPUS],),
        ).fetchall()
    assert rows == [(True, None)] * 3


def test_the_api_description_names_the_two_values_for_master_roles_only() -> None:
    import json
    from pathlib import Path

    document = json.loads(
        (Path(__file__).resolve().parents[2] / "portal" / "src" / "api" / "openapi.json").read_text(
            encoding="utf-8"
        )
    )
    schemas = document["components"]["schemas"]
    assert set(SETTINGS) <= set(schemas["AdminCatalogModel"]["properties"])
    assert set(SETTINGS) <= set(schemas["AdminCatalogModel"]["required"])
    assert schemas["TenantModels"]["properties"]["catalog"]["items"] == {
        "$ref": "#/components/schemas/AdminCatalogModel"
    }
    # What a tenant is answered with has neither.
    for name in ("AvailableModel", "SettingsModels"):
        assert not set(SETTINGS) & set(schemas[name].get("properties", {})), name
    holders = {
        name
        for name, schema in schemas.items()
        if set(SETTINGS) & set(schema.get("properties", {}))
    }
    assert holders == {"AdminCatalogModel"}
