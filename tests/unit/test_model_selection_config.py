"""Model selection in stack config, the seed script and the API's settings (owner,
2026-12-13): retiring by `retired: true`, the long-prompt prices, the cap per question, the
API's query profiles taken from the catalog, and the API role's sixteen simulator checks."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

from assay_api.settings import Settings, SettingsError
from assay_infra import config as infra_config
from assay_infra.config import ApiConfig, build_models, validate_api
from assay_infra.pipeline import BedrockProfile, bedrock_endpoint_policy
from assay_infra.query_policy import api_query_policy
from tests.isolation import api_bedrock
from tests.unit.test_api_settings import environment
from tests.unit.test_isolation_api_bedrock import FakeIam
from tests.unit.test_seed_script import seed

REPO_ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = REPO_ROOT / "infra" / "Pulumi.dev.yaml"
EMBEDDING = {"name": "Example Embeddings", "modelId": "example.embed-v1:0", "priceIn": "0.02"}
ONE, TWO = "us.example.one-v1", "us.example.two-v1"
ACCOUNT = "123456789012"
ENDPOINT = "vpce-0123456789abcdef0"
EMBED_ARN = "arn:aws:bedrock:us-east-1::foundation-model/example.embed-model"
API_ROLE = f"arn:aws:iam::{ACCOUNT}:role/assay-dev-api-task-role"
WORKER_ROLE = f"arn:aws:iam::{ACCOUNT}:role/assay-dev-pipeline-worker-task-role"


def entry(profile: str, **changes: object) -> dict[str, object]:
    return {
        "name": f"Model {profile.split('.')[-1]}",
        "profileId": profile,
        "jobs": ["ingest", "query"],
        "priceIn": "1.10",
        "priceOut": "5.50",
        "strictTools": True,
        **changes,
    }


def built(*entries: dict[str, object], ingest: str = ONE, query: str = ONE) -> Any:
    return build_models(list(entries), ingest, query, "20", EMBEDDING)


def stack() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    return document


# --- Stack config --------------------------------------------------------------------------------


def test_an_entry_may_say_it_is_retired() -> None:
    models = built(entry(ONE), entry(TWO, retired=True))
    assert [m.retired for m in models.catalog] == [False, True]
    assert built(entry(ONE, retired=False)).catalog[0].retired is False
    for odd in ("true", 1):
        with pytest.raises(ValueError, match=r"retired .* must be true or false"):
            built(entry(ONE, retired=odd))


@pytest.mark.parametrize("which", ["ingest", "query"])
def test_a_new_tenant_is_never_started_on_a_retired_model(which: str) -> None:
    name = "defaultIngestModel" if which == "ingest" else "defaultQueryModel"
    with pytest.raises(ValueError, match=f"{name} must not be an aiModels entry that says retired"):
        built(entry(ONE), entry(TWO, retired=True), **{which: TWO})


def test_a_retired_entry_keeps_its_permission_and_its_place_until_it_is_removed() -> None:
    """The seed retires the model; the entry's permissions and alarm go only with the entry.
    So the program still counts a retired entry among the profiles the worker and the API
    may call."""
    models = built(entry(ONE), entry(TWO, retired=True))
    assert models.ingest_profiles == (ONE, TWO)
    assert models.query_profiles == (ONE, TWO)


def test_the_long_prompt_prices_go_together_and_need_a_threshold() -> None:
    priced = built(
        entry(ONE, longPromptTokens=100_000, longPromptPriceIn="0.55", longPromptPriceOut="2.75")
    ).catalog[0]
    assert (priced.long_price_in, priced.long_price_out) == ("0.55", "2.75")
    assert built(entry(ONE)).catalog[0].long_price_in == ""
    with pytest.raises(ValueError, match="go together"):
        built(entry(ONE, longPromptTokens=100_000, longPromptPriceIn="0.55"))
    with pytest.raises(ValueError, match="need its longPromptTokens"):
        built(entry(ONE, longPromptPriceIn="0.55", longPromptPriceOut="2.75"))
    with pytest.raises(ValueError, match=r"longPromptPriceOut .* must be zero or more"):
        built(entry(ONE, longPromptTokens=100_000, longPromptPriceIn="1", longPromptPriceOut="-1"))


def test_the_apis_query_profiles_are_the_catalogs_query_models() -> None:
    models = built(
        entry(ONE), entry(TWO, jobs=["ingest"]), entry("us.example.three-v1", jobs=["query"])
    )
    assert models.query_profiles == (ONE, "us.example.three-v1")
    assert models.ingest_profiles == (ONE, TWO)


def test_the_cap_per_question_is_a_dollar_unless_the_stack_says_otherwise() -> None:
    assert infra_config.DEFAULT_QUESTION_COST_CAP == "1.00"
    assert infra_config.question_cost_cap_setting(None) == "1.00"
    assert infra_config.question_cost_cap_setting("  ") == "1.00"
    assert infra_config.question_cost_cap_setting("0.25") == "0.25"
    assert ApiConfig(review_many_max=50).question_cost_cap == "1.00"
    for bad in ("0", "0.001", "-1", "101", "a dollar", "NaN"):
        with pytest.raises(ValueError, match="questionCostCap"):
            infra_config.question_cost_cap_setting(bad)
        with pytest.raises(ValueError, match="questionCostCap"):
            validate_api(ApiConfig(review_many_max=50, question_cost_cap=bad))


def test_the_dev_stack_as_the_owner_decided_it() -> None:
    config = stack()
    by_name = {m["name"]: m for m in config["assay-platform:aiModels"]}
    # New tenants start on Claude Haiku 5.5 for both jobs.
    haiku = by_name["Claude Haiku 5.5"]
    assert config["assay-platform:defaultIngestModel"] == haiku["profileId"]
    assert config["assay-platform:defaultQueryModel"] == haiku["profileId"]
    # Its long-prompt prices are stored beside its threshold: five times its ordinary ones.
    assert haiku["longPromptTokens"] == 100_000
    assert (haiku["longPromptPriceIn"], haiku["longPromptPriceOut"]) == ("0.55", "2.75")
    assert Decimal(haiku["longPromptPriceIn"]) == 5 * Decimal(haiku["priceIn"])
    assert Decimal(haiku["longPromptPriceOut"]) == 5 * Decimal(haiku["priceOut"])
    # No other entry has a threshold or a long-prompt price, and none is retired.
    for name, model in by_name.items():
        assert "retired" not in model
        if name != "Claude Haiku 5.5":
            assert not {"longPromptTokens", "longPromptPriceIn", "longPromptPriceOut"} & set(model)
    assert config["assay-platform:questionCostCap"] == "1.00"
    models = build_models(
        config["assay-platform:aiModels"],
        config["assay-platform:defaultIngestModel"],
        config["assay-platform:defaultQueryModel"],
        config["assay-platform:bedrockDailySpendAlarm"],
        config["assay-platform:embeddingModel"],
    )
    assert len(models.query_profiles) == 5 and set(models.query_profiles) == set(
        models.ingest_profiles
    )


# --- The API role's permission with five query models ----------------------------------------


def profile(n: int) -> BedrockProfile:
    return BedrockProfile(
        arn=f"arn:aws:bedrock:us-east-1:{ACCOUNT}:inference-profile/us.example.model-{n}",
        model_arns=tuple(
            f"arn:aws:bedrock:{region}::foundation-model/example.model-{n}"
            for region in ("us-east-1", "us-east-2", "us-west-2")
        ),
    )


FIVE = [profile(n) for n in range(1, 6)]


def test_the_api_role_may_invoke_each_query_model_through_the_endpoint_and_nothing_streams() -> (
    None
):
    policy = json.loads(api_query_policy(FIVE, EMBED_ARN, ENDPOINT))
    statements = policy["Statement"]
    # One statement for the five profiles, one a profile for its models, one for the
    # embedding model.
    assert [s["Sid"] for s in statements] == [
        "ApiCallsQueryModelsThroughProfiles",
        *[f"ApiCallsQueryModelsInRegionsOfProfile{n}" for n in range(1, 6)],
        "ApiCallsEmbeddingModel",
    ]
    for statement in statements:
        assert statement["Effect"] == "Allow"
        assert statement["Action"] == "bedrock:InvokeModel"
        assert statement["Condition"]["StringEquals"]["aws:SourceVpce"] == ENDPOINT
    assert set(statements[0]["Resource"]) == {p.arn for p in FIVE}
    for n, statement in enumerate(statements[1:6]):
        assert set(statement["Resource"]) == set(FIVE[n].model_arns)
        assert statement["Condition"]["StringEquals"]["bedrock:InferenceProfileArn"] == FIVE[n].arn
    assert "Stream" not in json.dumps(policy)
    # Under IAM's limit for a role's policy, with room to spare.
    assert len("".join(api_query_policy(FIVE, EMBED_ARN, ENDPOINT).split())) < 6_000


def test_the_endpoint_admits_the_five_query_models_for_the_api_role_alone() -> None:
    policy = json.loads(
        bedrock_endpoint_policy(
            worker_role=WORKER_ROLE,
            profiles=FIVE,
            embedding_model=EMBED_ARN,
            api_role=API_ROLE,
            query_profiles=FIVE,
        )
    )
    by_sid = {s["Sid"]: s for s in policy["Statement"]}
    api = by_sid["ApiTaskCallsQueryModels"]
    assert api["Action"] == "bedrock:InvokeModel"
    assert set(api["Resource"]) == {p.arn for p in FIVE} | {a for p in FIVE for a in p.model_arns}
    assert api_role_of(api) == API_ROLE
    assert api_role_of(by_sid["ApiTaskCallsEmbeddingModel"]) == API_ROLE
    # Two roles in all, as before: the worker task and the API task.
    assert {api_role_of(s) for s in policy["Statement"]} == {WORKER_ROLE, API_ROLE}
    assert len("".join(json.dumps(policy).split())) < 20_480


def api_role_of(statement: dict[str, Any]) -> str:
    found = json.dumps(statement)
    roles = {role for role in (API_ROLE, WORKER_ROLE) if role in found}
    assert len(roles) == 1, statement
    return roles.pop()


def test_the_isolation_run_judges_sixteen_checks_for_five_query_models() -> None:
    """Three a query profile and one for the embedding model. With every catalog model a
    query model there is no other catalog model left to refuse."""
    arns = [p.arn for p in FIVE]

    def as_built(action: str, resource: str, endpoint: str) -> bool:
        return (
            action == api_bedrock.INVOKE and resource in {*arns, EMBED_ARN} and endpoint == ENDPOINT
        )

    checks = api_bedrock.run(
        FakeIam(as_built),
        role_arn="arn:aws:iam::123456789012:role/assay-dev-api-task-role",
        endpoint=ENDPOINT,
        query_profiles=arns,
        other_profiles=arns,
        embedding_model=EMBED_ARN,
    )
    assert len(checks) == 16 and all(check.ok for check in checks)
    assert [c.expected for c in checks] == ["allowed", "denied", "denied"] * 5 + ["allowed"]
    assert not [c for c in checks if "another catalog model" in c.check]
    # A catalog model without the query job is still judged, and must be refused.
    ingest_only = "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.example.ingest"
    more = api_bedrock.run(
        FakeIam(as_built),
        role_arn="arn:aws:iam::123456789012:role/assay-dev-api-task-role",
        endpoint=ENDPOINT,
        query_profiles=arns,
        other_profiles=[*arns, ingest_only],
        embedding_model=EMBED_ARN,
    )
    assert len(more) == 17 and more[-1].expected == "denied" and more[-1].ok


# --- The API's settings ---------------------------------------------------------------------------


def test_the_api_reads_the_cap_from_its_environment() -> None:
    assert Settings.from_env(environment()).question_cost_cap is None
    assert Settings.from_env(environment(QUESTION_COST_CAP="1.00")).question_cost_cap == Decimal(
        "1.00"
    )
    for bad in ("0", "-1", "a dollar", "NaN", "Infinity"):
        with pytest.raises(SettingsError, match="QUESTION_COST_CAP"):
            Settings.from_env(environment(QUESTION_COST_CAP=bad))


# --- The seed script -----------------------------------------------------------------------------

CONFIG = [
    {
        "name": "Kept",
        "profileId": "us.example.kept-v1",
        "jobs": ["ingest", "query"],
        "priceIn": "1.10",
        "priceOut": "5.50",
        "strictTools": True,
    },
    {
        "name": "Going",
        "profileId": "us.example.going-v1",
        "jobs": ["ingest", "query"],
        "priceIn": "0.11",
        "priceOut": "0.55",
        "strictTools": False,
        "longPromptTokens": 100_000,
        "longPromptPriceIn": "0.55",
        "longPromptPriceOut": "2.75",
        "retired": True,
    },
]


class FakeLambda:
    def __init__(self, in_use: list[dict[str, str]]) -> None:
        self.in_use = in_use
        self.asked: list[dict[str, Any]] = []

    def invoke(self, **request: Any) -> dict[str, Any]:
        payload = json.loads(request["Payload"])
        self.asked.append(payload)

        class Body:
            def __init__(self, body: bytes) -> None:
                self.body = body

            def read(self) -> bytes:
                return self.body

        return {
            "Payload": Body(
                json.dumps({"command": "models_in_use", "in_use": self.in_use}).encode()
            )
        }


def test_the_seed_passes_the_mark_and_the_long_prompt_prices_on() -> None:
    script = seed()
    kept, going = script.catalog_from_config(CONFIG)
    assert (kept["retired"], kept["long_price_in"], kept["long_price_out"]) == (None, None, None)
    assert (going["retired"], going["long_price_in"], going["long_price_out"]) == (
        True,
        "0.55",
        "2.75",
    )


@pytest.mark.parametrize("missing", ["longPromptPriceIn", "longPromptPriceOut"])
def test_the_seed_stops_on_a_threshold_without_its_two_prices(missing: str) -> None:
    script = seed()
    going = {key: value for key, value in CONFIG[1].items() if key != missing}
    with pytest.raises(script.SeedFailed, match=f"Going {missing}"):
        script.catalog_from_config([CONFIG[0], going])


def test_a_retired_model_is_sent_no_test_call(capsys: pytest.CaptureFixture[str]) -> None:
    from tests.unit.test_seed_script import FakeBedrock, FakeSession, tool_call

    script = seed()
    bedrock = FakeBedrock([tool_call()])
    script.check_models(FakeSession(bedrock), script.catalog_from_config(CONFIG))
    assert [request["modelId"] for request in bedrock.requests] == ["us.example.kept-v1"]
    assert "no test call: Going (us.example.going-v1) is retired" in capsys.readouterr().out


def test_the_seed_stops_and_names_each_tenant_that_still_selects_a_retired_model() -> None:
    script = seed()
    models = script.catalog_from_config(CONFIG)
    selected = [
        {
            "tenant_id": "11111111-1111-4111-8111-111111111111",
            "tenant_name": "Example Lender",
            "profile_id": "us.example.going-v1",
            "job": "query",
        }
    ]
    lam = FakeLambda(selected)
    with pytest.raises(script.SeedFailed, match="model_in_use") as refused:
        script.refuse_models_in_use(lam, "seed-fn", models)
    said = str(refused.value)
    assert "tenant 11111111-1111-4111-8111-111111111111 (Example Lender), query model" in said
    assert "us.example.going-v1" in said and "Nothing was changed" in said
    # Only the entries that say retired are asked about.
    assert lam.asked == [{"command": "models_in_use", "profiles": ["us.example.going-v1"]}]
    # Nobody selects it: the seed goes on. No entry says retired: nothing is asked.
    script.refuse_models_in_use(FakeLambda([]), "seed-fn", models)
    idle = FakeLambda([])
    script.refuse_models_in_use(idle, "seed-fn", models[:1])
    assert idle.asked == []
