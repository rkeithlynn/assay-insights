"""scripts/check_deployment.py: zero data retention (owner, 2026-12-01).

The account's Bedrock data-retention mode must read `none` in every Region the stack names,
and each catalog model that Bedrock's models endpoint lists must allow `none`. A model the
endpoint does not list "cannot be read", which is said and is no failure. Nothing is changed:
the owner sets the mode.

No test here reaches AWS: every answer is a stand-in's.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from botocore.credentials import Credentials
from botocore.exceptions import EndpointConnectionError

from tests.unit.test_check_deployment import SCRIPT, Fake, not_found, script  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
HOME = "aa-north-1"  # made-up Regions: none is written in the script, so any will do
OTHER = "aa-north-2"
THIRD = "bb-south-1"
SET_AT = dt.datetime(2026, 12, 1, 23, 8, 32, tzinfo=dt.UTC)
NONE = {"mode": "none", "updatedAt": SET_AT}

# Made-up models, in the forms Bedrock's two listings use.
SMALL = "example.small-4-5-20251001-v1:0"
MIDDLE = "example.middle-4-6"
LARGE = "example.large-4-6-v1"
EMBED = "example.embed-text-v2:0"
EVERY_MODE = ["provider_data_share", "none", "aws_review", "default"]


def control(**by_region: Any) -> Any:
    """A Bedrock control-plane client a Region, each with its own canned answer."""
    fakes = {
        name.replace("_", "-"): Fake(get_account_data_retention=answer)
        for name, answer in by_region.items()
    }
    return fakes, lambda region: fakes[region]


def listed(*models: dict[str, Any], status: int = 200, **more: Any) -> Any:
    body = json.dumps({"object": "list", "data": list(models), **more}).encode()
    return lambda: (status, body)


def entry(name: str, modes: Any = EVERY_MODE, **more: Any) -> dict[str, Any]:
    """One model as the models endpoint lists it. Its own effective mode reads `none`, from
    the account, as it does in dev since the owner set that endpoint's setting to none
    (2026-12-06)."""
    retention = {"allowed_modes": modes, "mode": "none", "source": "account"}
    return {
        "id": name,
        "object": "model",
        "status": "available",
        "data_retention": retention,
    } | more


def catalog(module: ModuleType) -> list[Any]:
    return [
        module.CatalogModel("Small", SMALL, (HOME, OTHER, THIRD)),
        module.CatalogModel("Middle", MIDDLE, (HOME, OTHER, THIRD)),
        module.CatalogModel("Embedding", EMBED, (HOME,)),
    ]


# --- The account's mode, a Region --------------------------------------------------------------


def test_none_in_every_named_region_passes_and_each_is_asked_in_its_own_region(
    script: ModuleType,  # noqa: F811
) -> None:
    fakes, bedrock_in = control(aa_north_1=NONE, aa_north_2=NONE)
    passed, lines = script.retention_modes_report(bedrock_in, (HOME, OTHER), (HOME, OTHER))
    assert passed
    assert lines == [
        "Bedrock data retention (the account's mode, a Region):",
        f"  ok: {HOME}: none, set 2026-12-01 23:08:32 UTC",
        f"  ok: {OTHER}: none, set 2026-12-01 23:08:32 UTC",
    ]
    # Read, once a Region, and nothing else of Bedrock was called: nothing is set.
    for fake in fakes.values():
        assert fake.calls == [("get_account_data_retention", {})]


@pytest.mark.parametrize("mode", ["inherit", "default", "aws_review", "provider_data_share", None])
def test_any_other_mode_in_a_named_region_fails(script: ModuleType, mode: Any) -> None:  # noqa: F811
    """`inherit` is what a Region nobody set reads, and falls back to each model's default."""
    _, bedrock_in = control(aa_north_1=NONE, aa_north_2={"mode": mode} if mode else {})
    passed, lines = script.retention_modes_report(bedrock_in, (HOME, OTHER), ())
    assert not passed
    assert lines[1].startswith(f"  ok: {HOME}: none")
    assert lines[2] == f"  FAILED: {OTHER}: {mode} (it must be none)."


def test_a_region_that_cannot_be_read_fails_and_is_said_apart_from_a_wrong_mode(
    script: ModuleType,  # noqa: F811
) -> None:
    """Not read is not "not none": the two fail in different words, and the Region after a
    refusal is still read."""
    _, bedrock_in = control(
        aa_north_1=not_found("AccessDeniedException"), aa_north_2={"mode": "inherit"}
    )
    passed, lines = script.retention_modes_report(bedrock_in, (HOME, OTHER), ())
    assert not passed
    assert lines[1:] == [
        f"  FAILED: {HOME}: could not be read (AccessDeniedException).",
        f"  FAILED: {OTHER}: inherit (it must be none).",
    ]


def test_a_region_a_profile_routes_to_that_the_stack_does_not_name_is_not_checked(
    script: ModuleType,  # noqa: F811
) -> None:
    """The third Region of the `us.` profiles in dev: this account can neither read nor set
    it. It is said every time, never asked, and neither passes nor fails the check."""
    fakes, bedrock_in = control(aa_north_1=NONE, aa_north_2=NONE)
    routed = (HOME, OTHER, THIRD, THIRD)
    passed, lines = script.retention_modes_report(bedrock_in, (HOME, OTHER), routed)
    assert passed
    assert lines[3:] == [
        f"  not checked: {THIRD}: a catalog inference profile may route a call there, "
        "and the stack's zeroDataRetentionRegions does not name it."
    ]
    assert set(fakes) == {HOME, OTHER}  # a client for the third Region was never asked for


@pytest.mark.parametrize(
    ("setting", "wrong"),
    [
        (None, "names no Regions"),
        ("", "names no Regions"),
        (" , ", "names no Regions"),
        (f"{HOME},not a region", "is not a list of Regions"),
        (f"{HOME},{HOME}", "is not a list of Regions"),
        (f"{HOME};{OTHER}", "is not a list of Regions"),
        (OTHER, f"does not include the stack's own Region ({HOME})"),
    ],
)
def test_a_setting_that_names_no_usable_regions_is_refused(
    script: ModuleType,  # noqa: F811
    setting: str | None,
    wrong: str,
) -> None:
    names, problem = script.retention_regions(setting, HOME)
    assert names == () and problem is not None and wrong in problem


def test_the_setting_is_a_list_of_regions_with_the_stacks_own_among_them(
    script: ModuleType,  # noqa: F811
) -> None:
    assert script.retention_regions(f"{HOME}, {OTHER}", HOME) == ((HOME, OTHER), None)
    assert script.retention_regions(HOME, HOME) == ((HOME,), None)


# --- Which listed name is a catalog model's ----------------------------------------------------


@pytest.mark.parametrize(
    ("model_id", "names", "expected"),
    [
        # The model's own ID.
        (MIDDLE, ["example.middle-4-6"], "example.middle-4-6"),
        # Without its release date, version and revision, in any combination.
        (SMALL, ["example.small-4-5"], "example.small-4-5"),
        (LARGE, ["example.large-4-6"], "example.large-4-6"),
        (EMBED, ["example.embed-text-v2"], "example.embed-text-v2"),
        (EMBED, ["example.embed-text"], "example.embed-text"),
        # Never a model whose name only begins the same way: 4 is not 4.6, 5 is not 5.5.
        (LARGE, ["example.large-4", "example.large"], None),
        ("example.large-5-5-20260915-v1:0", ["example.large-5"], None),
        (MIDDLE, ["example.middle-4-6-1", "example.middle-4-60", "ample.middle-4-6"], None),
        # A date is eight digits, and a version begins with v.
        ("example.small-4-5-2025-v1:0", ["example.small-4-5"], None),
        ("example.small-4-5-beta", ["example.small-4-5"], None),
        # Of two names that fit, the longer: the more exact.
        ("example.large-5-5-20260915-v1:0", ["example.large-5", "example.large-5-5"],
         "example.large-5-5"),
        (SMALL, ["example.small-4-5", "example.small-4-5-20251001"], "example.small-4-5-20251001"),
        (SMALL, [], None),
    ],
)  # fmt: skip
def test_a_catalog_model_is_found_under_its_own_name_and_no_other_models(
    script: ModuleType,  # noqa: F811
    model_id: str,
    names: list[str],
    expected: str | None,
) -> None:
    assert script.listed_as(model_id, names) == expected


# --- Whether each listed catalog model allows `none` -------------------------------------------


def test_a_listed_model_that_allows_none_passes_and_one_not_listed_cannot_be_read(
    script: ModuleType,  # noqa: F811
) -> None:
    """Dev, on 2026-12-01: one of four catalog models is listed. "Cannot be read" is not
    "does not allow", and is no failure."""
    listing = listed(entry("example.small-4-5"), entry("other.model", ["aws_review"]))
    passed, lines = script.model_modes_report(listing, catalog(script), HOME)
    assert passed
    assert lines == [
        f"Bedrock models that allow zero data retention (the models endpoint, {HOME}):",
        "  ok: Small: allows none (listed as example.small-4-5)",
        "  cannot be read: Middle: the models endpoint does not list it.",
        "  cannot be read: Embedding: the models endpoint does not list it.",
    ]


@pytest.mark.parametrize(
    ("modes", "said"),
    [
        (["provider_data_share", "aws_review"], "it allows only aws_review, provider_data_share."),
        (["default"], "it allows only default."),
        ([], "it allows only no mode."),
        (["None"], "it allows only None."),  # the exact word, or it is not allowed
    ],
)
def test_a_listed_catalog_model_that_does_not_allow_none_fails(
    script: ModuleType,  # noqa: F811
    modes: list[str],
    said: str,
) -> None:
    listing = listed(entry("example.small-4-5"), entry("example.middle-4-6", modes))
    passed, lines = script.model_modes_report(listing, catalog(script), HOME)
    assert not passed
    assert lines[1] == "  ok: Small: allows none (listed as example.small-4-5)"
    assert lines[2] == f"  FAILED: Middle: listed as example.middle-4-6; {said}"


@pytest.mark.parametrize(
    "broken",
    [
        {"data_retention": None},
        {"data_retention": {"mode": "none"}},
        {"data_retention": {"allowed_modes": "none"}},
        {"data_retention": ["none"]},
    ],
)
def test_a_listed_model_without_its_allowed_modes_fails(
    script: ModuleType,  # noqa: F811
    broken: dict[str, Any],
) -> None:
    """Listed, and nothing shows that it allows `none`: that is not "cannot be read"."""
    listing = listed(entry("example.small-4-5", **broken))
    passed, lines = script.model_modes_report(listing, catalog(script), HOME)
    assert not passed
    assert lines[1] == "  FAILED: Small: listed as example.small-4-5, without its allowed modes."


def test_the_endpoints_own_mode_and_a_models_status_are_not_judged(
    script: ModuleType,  # noqa: F811
) -> None:
    """The models endpoint keeps an account setting of its own, for calls made through it,
    and a model's `mode` there follows that one (it read `default` in dev while the account
    read `none`). In this part only `allowed_modes` counts; the endpoint's own setting and each
    model's effective mode are judged by parts of their own (Q13, 2026-12-06)."""
    for mode in ("default", "inherit", "none", "aws_review"):
        model = entry("example.small-4-5")
        model["data_retention"]["mode"] = mode
        assert script.model_modes_report(listed(model), catalog(script), HOME)[0] is True
    unavailable = entry("example.small-4-5", ["aws_review"], status="unavailable")
    assert script.model_modes_report(listed(unavailable), catalog(script), HOME)[0] is False


@pytest.mark.parametrize(
    ("listing", "said"),
    [
        (listed(status=403), "could not be read (HTTP 403)"),
        (listed(status=404), "could not be read (HTTP 404)"),
        (lambda: (200, b"not json"), "is not in the form this check reads"),
        (lambda: (200, b"[]"), "is not in the form this check reads"),
        (lambda: (200, b'{"object": "list"}'), "is not in the form this check reads"),
        (lambda: (200, b'{"data": [{"object": "model"}]}'), "is not in the form this check reads"),
        (listed(entry("example.small-4-5"), has_more=True), "more than the one page this reads"),
    ],
)
def test_a_listing_that_cannot_be_read_fails_and_names_no_model(
    script: ModuleType,  # noqa: F811
    listing: Any,
    said: str,
) -> None:
    """An error is not an answer: with no listing every model would read "cannot be read",
    and the check would pass on nothing."""
    passed, lines = script.model_modes_report(listing, catalog(script), HOME)
    assert not passed
    assert len(lines) == 2 and lines[1].startswith("  FAILED: ") and said in lines[1]


def test_an_endpoint_that_does_not_answer_fails(script: ModuleType) -> None:  # noqa: F811
    def no_answer() -> tuple[int, bytes]:
        raise EndpointConnectionError(endpoint_url="https://example.invalid")

    passed, lines = script.model_modes_report(no_answer, catalog(script), HOME)
    assert not passed
    assert lines[1] == "  FAILED: the models endpoint could not be read (EndpointConnectionError)."


# --- The catalog, as Bedrock lists it ----------------------------------------------------------


def model_arn(region: str, model_id: str) -> str:
    return f"arn:aws:bedrock:{region}::foundation-model/{model_id}"


def profiles(**listings: list[str]) -> Fake:
    def listing(**request: Any) -> dict[str, Any]:
        arns = listings[request["inferenceProfileIdentifier"].replace(".", "_").replace("-", "_")]
        return {"models": [{"modelArn": arn} for arn in arns]}

    return Fake(get_inference_profile=listing)


CONFIGURED = [
    {"name": "Small", "profileId": "zz.small", "jobs": ["ingest"], "priceIn": "1"},
    {"name": "Middle", "profileId": "zz.middle"},
]
EMBEDDING = {"name": "Embedding", "modelId": EMBED, "priceIn": "0.02"}


def test_the_catalog_is_read_from_bedrocks_own_listing_of_each_profile(
    script: ModuleType,  # noqa: F811
) -> None:
    """A profile ID is not a model ID. The model, and the Regions a call may be served in,
    are what Bedrock lists for the profile; the embedding model is called where it is."""
    bedrock = profiles(
        zz_small=[model_arn(region, SMALL) for region in (OTHER, HOME, THIRD)],
        zz_middle=[model_arn(HOME, MIDDLE), model_arn(OTHER, MIDDLE)],
    )
    assert script.catalog_models(bedrock, CONFIGURED, EMBEDDING, HOME) == [
        script.CatalogModel("Small", SMALL, (HOME, OTHER, THIRD)),
        script.CatalogModel("Middle", MIDDLE, (HOME, OTHER)),
        script.CatalogModel("Embedding", EMBED, (HOME,)),
    ]
    assert [call[1] for call in bedrock.calls] == [
        {"inferenceProfileIdentifier": "zz.small"},
        {"inferenceProfileIdentifier": "zz.middle"},
    ]


@pytest.mark.parametrize(
    "arns",
    [
        [],
        [model_arn(HOME, SMALL), model_arn(OTHER, MIDDLE)],  # two models under one profile
        [model_arn(HOME, SMALL), "arn:aws:bedrock:aa-north-1:111122223333:custom-model/x"],
        [model_arn(HOME, "*")],
    ],
)
def test_a_profile_listing_that_is_not_one_model_stops_the_check(
    script: ModuleType,  # noqa: F811
    arns: list[str],
) -> None:
    bedrock = profiles(zz_small=arns, zz_middle=[model_arn(HOME, MIDDLE)])
    with pytest.raises(ValueError, match="is not one model"):
        script.catalog_models(bedrock, CONFIGURED, EMBEDDING, HOME)


# --- Both parts, together ----------------------------------------------------------------------


def both(
    module: ModuleType, *, modes: dict[str, Any], listing: Any, setting: str | None
) -> tuple[bool, str, dict[str, Fake]]:
    fakes = {
        region: Fake(
            get_account_data_retention=answer,
            get_inference_profile={
                "models": [{"modelArn": model_arn(r, SMALL)} for r in (HOME, OTHER, THIRD)]
            },
        )
        for region, answer in modes.items()
    }

    # Setup only (2026-12-06): the models endpoint, in any Region, reads its own account
    # setting as none and lists what `listing` lists.
    def endpoint(region: str, path: str) -> tuple[int, bytes]:
        if path == module.DATA_RETENTION_PATH:
            return 200, b'{"mode": "none"}'
        return listing()  # type: ignore[no-any-return]

    passed, lines = module.data_retention_report(
        lambda region: fakes[region],
        listing,
        endpoint=endpoint,
        region=HOME,
        regions_setting=setting,
        models=CONFIGURED[:1],
        embedding=EMBEDDING,
    )
    return passed, "\n".join(lines), fakes


GOOD_LISTING = listed(entry("example.small-4-5"))
# The passing verdict for `both` with every named Region at none (R1, 2026-12-02; Q13,
# 2026-12-06: it also names the models endpoint's own setting and the effective modes).
VERDICT = (
    f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME} and "
    f"{OTHER}; the models endpoint's own account setting reads none in {HOME} and {OTHER}; "
    "1 catalog model the models endpoint lists allows none; the effective mode of every "
    f"catalog model the models endpoint lists reads none (1 in {HOME} and 1 in {OTHER}). "
    f"Not tested: {THIRD}, where a catalog inference profile may route a call; the catalog "
    f"models the endpoint does not list (1 in {HOME} and 1 in {OTHER})."
)
BAD_LISTING = listed(entry("example.small-4-5", ["aws_review"]))
EVERYWHERE = {HOME: NONE, OTHER: NONE}


@pytest.mark.parametrize(
    ("modes", "listing", "setting", "expected"),
    [
        (EVERYWHERE, GOOD_LISTING, f"{HOME},{OTHER}", True),
        ({HOME: NONE, OTHER: {"mode": "inherit"}}, GOOD_LISTING, f"{HOME},{OTHER}", False),
        (EVERYWHERE, BAD_LISTING, f"{HOME},{OTHER}", False),
        ({HOME: {"mode": "default"}, OTHER: NONE}, BAD_LISTING, f"{HOME},{OTHER}", False),
        (EVERYWHERE, listed(status=500), f"{HOME},{OTHER}", False),
        (EVERYWHERE, GOOD_LISTING, None, False),
        (EVERYWHERE, GOOD_LISTING, OTHER, False),
    ],
)
def test_both_parts_must_hold_and_both_are_always_reported(
    script: ModuleType,  # noqa: F811
    modes: dict[str, Any],
    listing: Any,
    setting: str | None,
    expected: bool,
) -> None:
    passed, text, _ = both(script, modes=modes, listing=listing, setting=setting)
    assert passed is expected
    # One failure never hides the other: both sections are there either way.
    assert "Bedrock data retention (the account's mode, a Region):" in text
    assert "Bedrock models that allow zero data retention" in text
    assert ("Bedrock data retention: ok." in text) is expected
    assert ("No document content may go to Bedrock" in text) is not expected


def test_the_whole_report_as_dev_gave_it(script: ModuleType) -> None:  # noqa: F811
    passed, text, fakes = both(
        script, modes=EVERYWHERE, listing=GOOD_LISTING, setting=f"{HOME},{OTHER}"
    )
    assert passed
    assert text.splitlines() == [
        "Bedrock data retention (the account's mode, a Region):",
        f"  ok: {HOME}: none, set 2026-12-01 23:08:32 UTC",
        f"  ok: {OTHER}: none, set 2026-12-01 23:08:32 UTC",
        f"  not checked: {THIRD}: a catalog inference profile may route a call there, "
        "and the stack's zeroDataRetentionRegions does not name it.",
        "",
        # Q13 (owner, 2026-12-06): the models endpoint's own account setting, a Region.
        "Bedrock data retention (the models endpoint's own account setting, a Region):",
        f"  ok: {HOME}: none",
        f"  ok: {OTHER}: none",
        f"  not readable: {THIRD}: a catalog inference profile may route a call there, and the "
        "stack's zeroDataRetentionRegions does not name it, so it is not asked.",
        "",
        f"Bedrock models that allow zero data retention (the models endpoint, {HOME}):",
        "  ok: Small: allows none (listed as example.small-4-5)",
        "  cannot be read: Embedding: the models endpoint does not list it.",
        "",
        # Q13: each listed catalog model's effective mode, a Region.
        "Bedrock models' effective data-retention mode (the models endpoint, a Region):",
        f"  ok: {HOME}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {HOME}: Embedding: the models endpoint does not list it.",
        f"  ok: {OTHER}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {OTHER}: Embedding: the models endpoint does not list it.",
        f"  not readable: {THIRD}: a catalog inference profile may route a call there, and the "
        "stack's zeroDataRetentionRegions does not name it, so it is not asked.",
        "",
        # R1 (owner, 2026-12-02): the verdict says only what was tested.
        VERDICT,
    ]
    # Read-only: the two reads, and nothing that sets a mode.
    for fake in fakes.values():
        assert {name for name, _ in fake.calls} <= {
            "get_account_data_retention",
            "get_inference_profile",
        }


def test_a_setting_that_names_no_regions_asks_no_region_and_still_reads_the_models(
    script: ModuleType,  # noqa: F811
) -> None:
    passed, text, fakes = both(script, modes=EVERYWHERE, listing=GOOD_LISTING, setting="")
    assert not passed
    assert "  FAILED: the stack's config names no Regions (zeroDataRetentionRegions)." in text
    assert "ok: Small: allows none" in text
    assert all(name != "get_account_data_retention" for f in fakes.values() for name, _ in f.calls)


# --- The request to the models endpoint --------------------------------------------------------


def test_the_listing_is_one_signed_get_with_the_callers_own_credentials(
    script: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Any] = []

    class Reply:
        status_code = 200
        content = b'{"data": []}'

    class Http:
        def __init__(self, **settings: Any) -> None:
            assert settings == {"timeout": script.MODELS_TIMEOUT_SECONDS}

        def send(self, request: Any) -> Reply:
            sent.append(request)
            return Reply()

    class Session:
        def get_credentials(self) -> Credentials:
            return Credentials("AKIDEXAMPLE", "secret", "session-token")

    monkeypatch.setattr(script, "URLLib3Session", Http)
    assert script.models_listing(Session(), HOME)() == (200, b'{"data": []}')
    [request] = sent
    assert request.method == "GET" and request.body is None
    assert request.url == f"https://bedrock-mantle.{HOME}.api.aws/v1/models"
    # Signed for that service in that Region, with the session's own credentials.
    authorization = request.headers["Authorization"]
    assert authorization.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert f"/{HOME}/bedrock-mantle/aws4_request" in authorization
    assert request.headers["X-Amz-Security-Token"] == "session-token"


# --- The script, the stack's config and the rest of the project --------------------------------


def test_the_check_is_part_of_the_ai_services_check_in_every_mode() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    first = main.index("ai_services_report(")
    retention = main.index("data_retention_report(")
    joined = main.index("ai_ok = ai_ok and retention_ok")
    # After the opt-out and logging check, and before the first place a mode can end.
    assert first < retention < joined < main.index("if args.ai_services:")
    assert joined < main.index("return 0 if ai_ok else 1")
    # It reads the stack's own settings, by their names in stack config.
    assert "regions_setting=stack_values(args.stack).get(RETENTION_REGIONS_KEY)" in main
    assert "models=objects[CATALOG_KEY]" in main and "embedding=objects[EMBEDDING_KEY]" in main


def test_the_script_sets_nothing_and_names_no_region_and_no_model() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    # Read-only: the owner sets the mode. The script never does, by either way in.
    assert "put_account_data_retention" not in source
    assert 'method="GET"' in source
    for method in ("PUT", "POST", "PATCH", "DELETE"):
        assert f'method="{method}"' not in source
    # No identifiers in code: the Regions and the models are the stack's and Bedrock's.
    assert re.search(r"\b[a-z]{2}-(north|south|east|west|central)[a-z]*-[0-9]\b", source) is None
    assert "anthropic" not in source and "titan" not in source.lower()


def test_the_dev_stack_names_its_regions_and_the_script_reads_that_setting(
    script: ModuleType,  # noqa: F811
) -> None:
    config = yaml.safe_load((REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8"))
    values = config["config"]
    setting = values[f"assay-platform:{script.RETENTION_REGIONS_KEY}"]
    names, problem = script.retention_regions(setting, values["aws:region"])
    assert problem is None
    assert len(names) == 2 and names[0] == values["aws:region"]
    # The catalog the check reads is the stack's own.
    assert isinstance(values[f"assay-platform:{script.CATALOG_KEY}"], list)
    assert "modelId" in values[f"assay-platform:{script.EMBEDDING_KEY}"]


def test_nothing_else_in_the_project_calls_the_models_endpoint() -> None:
    """Nothing of this build sends a model request through that endpoint: every call is on
    `bedrock-runtime`. Only the two scripts read it (and, on the owner's request, set its
    account setting to none). If anything else reaches it, this fails."""
    found = []
    for folder in ("api", "db", "infra", "schemas", "scripts", "tss", "workers", "portal/src"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if path.suffix not in {".py", ".ts", ".tsx", ".yaml", ".yml", ".json"}:
                continue
            if "node_modules" in path.parts or not path.is_file():
                continue
            if "bedrock-mantle" in path.read_text(encoding="utf-8", errors="replace"):
                found.append(path.relative_to(REPO_ROOT).as_posix())
    # P3 (shown 2026-12-06): and the owner's own script that reads that endpoint's account
    # setting and, on request, sets it to none. It sends no model request either.
    # Sorted: a folder's files come in the file system's own order, which differs between
    # machines (CI found it, 2026-12-06).
    assert sorted(found) == ["scripts/check_deployment.py", "scripts/data_retention.py"]


# --- The verdict says only what was tested (owner, 2026-12-02) ---------------------------------
#
# It used to end "No request or response is stored by Bedrock", which is more than the check
# sees: a Region a profile may route to is not checked, and a model the endpoint does not
# list cannot be read.


def test_the_passing_verdict_names_what_was_tested_and_what_was_not(
    script: ModuleType,  # noqa: F811
) -> None:
    passed, text, _ = both(
        script, modes=EVERYWHERE, listing=GOOD_LISTING, setting=f"{HOME},{OTHER}"
    )
    assert passed
    assert text.splitlines()[-1] == VERDICT


@pytest.mark.parametrize("claim", ["is stored", "not stored", "nothing is", "No request", "retain"])
def test_no_verdict_claims_that_nothing_is_stored(script: ModuleType, claim: str) -> None:  # noqa: F811
    for listing, setting in ((GOOD_LISTING, f"{HOME},{OTHER}"), (BAD_LISTING, f"{HOME},{OTHER}")):
        _, text, _ = both(script, modes=EVERYWHERE, listing=listing, setting=setting)
        assert claim not in text.splitlines()[-1]


def test_the_verdict_counts_and_names_exactly_what_the_report_above_it_says(
    script: ModuleType,  # noqa: F811
) -> None:
    models = catalog(script)  # Small and Middle route to three Regions; the embedding to one
    lines = [
        "Bedrock models that allow zero data retention (the models endpoint, x):",
        "  ok: Small: allows none (listed as example.small-4-5)",
        "  ok: Middle: allows none (listed as example.middle-4-6)",
        "  cannot be read: Embedding: the models endpoint does not list it.",
    ]
    assert script.tested_verdict((HOME, OTHER), models, lines) == (
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME} and "
        f"{OTHER}; 2 catalog models the models endpoint lists allow none. Not tested: "
        f"{THIRD}, where a catalog inference profile may route a call; 1 catalog model the "
        "endpoint does not list."
    )
    # Every Region a profile routes to is named, and every model is listed: nothing untested
    # is left to say, and nothing more is claimed for it.
    everything = script.tested_verdict(
        (HOME, OTHER, THIRD),
        models,
        [line.replace("  cannot be read: ", "  ok: ") for line in lines],
    )
    assert everything == (
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME}, "
        f"{OTHER} and {THIRD}; 3 catalog models the models endpoint lists allow none."
    )
    # No model listed at all: said as none tested, and all of them as not tested.
    nothing = script.tested_verdict((HOME,), models[2:], [lines[0], lines[3]])
    assert nothing == (
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME}; "
        "0 catalog models the models endpoint lists allow none. Not tested: 1 catalog model "
        "the endpoint does not list."
    )
