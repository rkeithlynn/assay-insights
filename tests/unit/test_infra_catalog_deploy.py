"""The catalog deploy in the Pulumi program (owner, 2026-12-04).

- Every `aiModels` entry says whether its tool is strict (`strictTools`), with no default; an
  entry may carry `longPromptTokens`. Two more models are in the development stack's config.
- **Nothing of a permission is written by hand**: the worker task's role, the isolation
  runner's role and the Bedrock endpoint's policy are built from the entries with the `ingest`
  job and Bedrock's own listing of each profile, as before. With five such entries they hold
  five profiles and their models; a test holds each policy under IAM's size limit.
- **One spend alarm for each model**, and one on the worker's own total. The catalog's size
  is no longer limited by an alarm.
"""

from __future__ import annotations

import json
import runpy
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any

import pulumi
import pytest
import yaml  # type: ignore[import-untyped]

from assay_infra import config as infra_config
from assay_infra import pipeline
from assay_infra.config import CatalogModel, EmbeddingModel, build_models, model_slug
from tests.unit.conftest import (
    BEDROCK_ENDPOINT,
    REGION,
    REGISTERED,
    after_settled,
    profile_arn,
    profile_models,
    registered,
    require_settled,
)
from tests.unit.test_infra_pipeline import TOPIC, _one, _ready, _stack
from tests.unit.test_infra_program import (
    PROGRAM,
    STACK_CONFIG,
    _set_stack_config,
)
from tests.unit.test_infra_program import as_the_configs_stack as as_the_configs_stack
from tests.unit.test_infra_program import no_network as no_network

REPO_ROOT = Path(__file__).resolve().parents[2]
ALARM = "aws:cloudwatch/metricAlarm:MetricAlarm"
FILTER = "aws:cloudwatch/logMetricFilter:LogMetricFilter"
ROLE_POLICY = "aws:iam/rolePolicy:RolePolicy"
ENDPOINT_POLICY = "aws:ec2/vpcEndpointPolicy:VpcEndpointPolicy"
# IAM's limits (IAM and AWS STS quotas; VPC endpoint policies): the inline policies of one
# role together, and one endpoint policy, in characters. IAM does not count white space.
ROLE_INLINE_LIMIT = 10_240
ENDPOINT_POLICY_LIMIT = 20_480

SMALL = "us.example.small-v1:0"
EMBEDDING_ENTRY = {"name": "Example Embeddings", "modelId": "example.embed-v1:0", "priceIn": "0.02"}


def entry(profile: str = SMALL, **changes: object) -> dict[str, object]:
    made: dict[str, object] = {
        "name": f"Model {profile.split('.')[-1]}",
        "profileId": profile,
        "jobs": ["ingest", "query"],
        "priceIn": "1.10",
        "priceOut": "5.50",
        "strictTools": True,
        **changes,
    }
    return {key: value for key, value in made.items() if value is not ...}


def stack_config() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    return document


def committed_stack_config() -> dict[str, Any]:
    """The stack's config as Git has it at `HEAD`. The file in the working tree is not the
    same thing: asleep, its `sleep` line reads "true" there and is never committed so."""
    git = shutil.which("git")
    assert git is not None
    shown = subprocess.run(
        [git, "show", f"HEAD:{STACK_CONFIG.relative_to(REPO_ROOT).as_posix()}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    document: dict[str, Any] = yaml.safe_load(shown.stdout.decode("utf-8"))["config"]
    return document


def size(policy: str) -> int:
    """A policy's size as IAM counts it: its characters without white space."""
    return len("".join(policy.split()))


# --- Stack config: the mark, the threshold, the names ---------------------------------------------


@pytest.mark.parametrize("strict", [True, False])
def test_every_entry_says_whether_its_tool_is_strict(strict: bool) -> None:
    models = build_models([entry(strictTools=strict)], SMALL, SMALL, "20", EMBEDDING_ENTRY)
    assert models.catalog[0].strict_tools is strict
    assert models.catalog[0].long_prompt_tokens is None


@pytest.mark.parametrize("given", [..., None, "true", "false", 1, 0, "", "yes"])
def test_an_entry_that_does_not_say_stops_config_loading_with_words_that_say_what_to_set(
    given: object,
) -> None:
    """No default: a model added without that decision fails `pulumi preview`. A word in
    quotes is not a decision either."""
    with pytest.raises(ValueError) as refused:
        build_models([entry(strictTools=given)], SMALL, SMALL, "20", EMBEDDING_ENTRY)
    message = str(refused.value)
    assert "strictTools" in message and SMALL in message
    assert "say true" in message and "or false" in message and "no default" in message


@pytest.mark.parametrize("threshold", [10_000, 100_000, 1_000_000])
def test_an_entry_may_carry_the_prompt_tokens_above_which_aws_charges_more(
    threshold: int,
) -> None:
    models = build_models([entry(longPromptTokens=threshold)], SMALL, SMALL, "20", EMBEDDING_ENTRY)
    assert models.catalog[0].long_prompt_tokens == threshold


@pytest.mark.parametrize("threshold", [9_999, 0, -1, "100000", 100000.0, True, [100000]])
def test_a_threshold_is_a_whole_number_of_at_least_ten_thousand(threshold: object) -> None:
    with pytest.raises(ValueError, match="longPromptTokens") as refused:
        build_models([entry(longPromptTokens=threshold)], SMALL, SMALL, "20", EMBEDDING_ENTRY)
    assert "at least 10000" in str(refused.value) and "left out" in str(refused.value)


def test_a_models_name_is_what_its_alarm_is_named_after() -> None:
    assert model_slug("Claude Haiku 4.5") == "claude-haiku-4-5"
    assert model_slug("  Amazon Titan Text Embeddings V2 ") == "amazon-titan-text-embeddings-v2"
    two = [entry(SMALL, name="Model 4.5"), entry("us.example.other-v1", name="model 4-5")]
    for catalog, message in (
        ([entry(name="")], "aiModels name"),
        ([entry(name=...)], "aiModels name"),
        ([entry(name="---")], "aiModels name"),
        ([entry(name="x" * 101)], "aiModels name"),
        (two, "two names that read alike"),
        ([entry(name="example embeddings")], "embeddingModel name reads like"),
    ):
        with pytest.raises(ValueError, match=message):
            build_models(catalog, SMALL, SMALL, "20", EMBEDDING_ENTRY)


def test_the_alarms_no_longer_limit_how_many_models_the_catalog_has() -> None:
    """Before, one alarm read every model, and an alarm on an expression takes ten metrics:
    four chat models beside the embedding model, and a fifth was refused. Each model has its
    own alarm now."""
    many = [entry(f"us.example.model-{n}-v1", name=f"Model {n}") for n in range(25)]
    models = build_models(many, many[0]["profileId"], many[0]["profileId"], "20", EMBEDDING_ENTRY)  # type: ignore[arg-type]
    assert len(models.catalog) == 25
    alarms = pipeline.bedrock_spend_alarms(models.catalog, models.embedding)
    assert len(alarms) == 26 and len({a.slug for a in alarms}) == 26
    assert max(len(a.metrics) for a in alarms) == 2
    source = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    assert "SPEND_ALARM_MAX" not in source and "takes ten metrics" not in source


# --- The development stack's config ---------------------------------------------------------------


def test_the_development_stack_has_five_models_and_each_says_its_mark() -> None:
    config = stack_config()
    models = {m["name"]: m for m in config["assay-platform:aiModels"]}
    assert list(models) == [
        "Claude Haiku 4.5",
        "Claude Sonnet 4.6",
        "Claude Opus 4.6",
        "Claude Haiku 5.5",
        "Claude Sonnet 5.5",
    ]
    # The owner's decision of 2026-12-04: the mark stays on for the three there, and the two
    # newer models run without it.
    assert {name: m["strictTools"] for name, m in models.items()} == {
        "Claude Haiku 4.5": True,
        "Claude Sonnet 4.6": True,
        "Claude Opus 4.6": True,
        "Claude Haiku 5.5": False,
        "Claude Sonnet 5.5": False,
    }
    # One model has a higher price for long prompts; no other entry carries a threshold.
    assert {name: m.get("longPromptTokens") for name, m in models.items()} == {
        "Claude Haiku 4.5": None,
        "Claude Sonnet 4.6": None,
        "Claude Opus 4.6": None,
        "Claude Haiku 5.5": 100_000,
        "Claude Sonnet 5.5": None,
    }
    assert {name: (m["priceIn"], m["priceOut"]) for name, m in models.items()} == {
        "Claude Haiku 4.5": ("1.10", "5.50"),
        "Claude Sonnet 4.6": ("3.30", "16.50"),
        "Claude Opus 4.6": ("5.50", "27.50"),
        "Claude Haiku 5.5": ("0.11", "0.55"),
        "Claude Sonnet 5.5": ("2.20", "11.00"),
    }
    # The Envelope summary's job (owner, 2026-12-27): the two newer models have it too.
    assert {name: m["jobs"] for name, m in models.items()} == {
        "Claude Haiku 4.5": ["ingest", "query"],
        "Claude Sonnet 4.6": ["ingest", "query"],
        "Claude Opus 4.6": ["ingest", "query"],
        "Claude Haiku 5.5": ["ingest", "query", "summary"],
        "Claude Sonnet 5.5": ["ingest", "query", "summary"],
    }
    assert all(str(m["profileId"]).startswith("us.") for m in models.values())


def test_new_tenants_start_on_the_fourth_entry_for_both_and_no_other_setting_changed() -> None:
    """New tenants default to the catalog's fourth entry for both jobs (owner, 2026-12-13;
    before that the first for ingest and the second for query). A tenant that exists
    keeps its selection: the defaults are given only to a tenant that has none."""
    config = stack_config()
    profiles = [m["profileId"] for m in config["assay-platform:aiModels"]]
    assert config["assay-platform:defaultIngestModel"] == profiles[3]
    assert config["assay-platform:defaultQueryModel"] == profiles[3]
    assert config["assay-platform:bedrockDailySpendAlarm"] == "20"
    # Awake as committed: the sleep line is the sleep script's to change, never a commit's.
    # In the working tree it reads "true" while the stack is asleep (owner, 2026-12-04).
    assert committed_stack_config()["assay-platform:sleep"] == "false"
    assert config["assay-platform:sleep"] in ("true", "false")
    built = build_models(
        config["assay-platform:aiModels"],
        config["assay-platform:defaultIngestModel"],
        config["assay-platform:defaultQueryModel"],
        config["assay-platform:bedrockDailySpendAlarm"],
        config["assay-platform:embeddingModel"],
    )
    assert len(built.ingest_profiles) == 5


def test_no_profile_of_a_new_model_is_written_in_code() -> None:
    """A model's ID is stack config's. The two new entries' profile IDs appear in the stack's
    config file and in no source file."""
    new = [m["profileId"] for m in stack_config()["assay-platform:aiModels"]][3:]
    assert len(new) == 2
    for folder in ("api", "db", "infra", "schemas", "scripts", "tss", "workers", "portal/src"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if path.suffix not in {".py", ".ts", ".tsx", ".json"} or "node_modules" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for profile in new:
                assert profile not in text and profile.removeprefix("us.") not in text, path


# --- One alarm for each model, and the worker's total ---------------------------------------------


def test_each_model_has_its_own_alarm_inputs() -> None:
    catalog = (
        CatalogModel(
            profile_id=SMALL,
            jobs=("ingest", "query"),
            price_in="1.10",
            price_out="5.50",
            name="Example Small 1.0",
            strict_tools=True,
        ),
        CatalogModel(
            profile_id="us.example.answers-v1",
            jobs=("query",),
            price_in="2.20",
            price_out="11.00",
            name="Example Answers",
            strict_tools=False,
        ),
    )
    embedding = EmbeddingModel(
        name="Example Embeddings", model_id="example.embed-v1:0", price_in="0.02"
    )
    small, answers, embed = pipeline.bedrock_spend_alarms(catalog, embedding)
    assert (small.slug, small.label) == ("example-small-1-0", "Example Small 1.0")
    assert small.metrics == (
        ("tokens_in_0", "InputTokenCount", SMALL),
        ("tokens_out_0", "OutputTokenCount", SMALL),
    )
    assert (
        small.expression == "(FILL(tokens_in_0, 0) * 1.10 + FILL(tokens_out_0, 0) * 5.50) / 1000000"
    )
    # A model for questions only has its alarm too: by profile, whoever called.
    assert answers.slug == "example-answers"
    assert answers.expression == (
        "(FILL(tokens_in_0, 0) * 2.20 + FILL(tokens_out_0, 0) * 11.00) / 1000000"
    )
    # The embedding model: tokens in alone, under its model ID.
    assert (embed.slug, embed.metrics) == (
        "example-embeddings",
        (("tokens_in_embedding", "InputTokenCount", "example.embed-v1:0"),),
    )
    assert embed.expression == "(FILL(tokens_in_embedding, 0) * 0.02) / 1000000"
    # A million tokens in and out of a model cost its two prices.
    dollars = small.expression.replace("FILL(tokens_in_0, 0)", "1000000").replace(
        "FILL(tokens_out_0, 0)", "1000000"
    )
    assert dollars == "(1000000 * 1.10 + 1000000 * 5.50) / 1000000"


@pulumi.runtime.test
def test_the_pipeline_has_one_spend_alarm_a_model_and_none_for_them_all() -> Any:
    p = _stack("cd1")

    def check(_: list[Any]) -> None:
        alarms = {inputs["name"]: inputs for _n, inputs in registered(ALARM, "cd1-pipeline")}
        spend = {name for name in alarms if "-bedrock-spend-day" in name}
        assert spend == {
            "cd1-pipeline-bedrock-spend-day-example-small-1-0",
            "cd1-pipeline-bedrock-spend-day-example-large",
            "cd1-pipeline-bedrock-spend-day-example-answers",
            "cd1-pipeline-bedrock-spend-day-example-embeddings",
        }
        # The alarm that read every model is gone.
        assert "cd1-pipeline-bedrock-spend-day" not in alarms
        for name in spend:
            alarm = alarms[name]
            queries = alarm["metricQueries"]
            metrics = [q for q in queries if q.get("metric")]
            assert 1 <= len(metrics) <= 2
            assert len({q["metric"]["dimensions"]["ModelId"] for q in metrics}) == 1
            for query in metrics:
                assert query["metric"]["namespace"] == "AWS/Bedrock"
                assert (query["metric"]["stat"], query["metric"]["period"]) == ("Sum", 86400)
                assert query["returnData"] is False
            [priced] = [q for q in queries if q.get("expression")]
            assert priced["returnData"] is True and priced["id"] == "spend"
            assert alarm["threshold"] == 20
            assert alarm["comparisonOperator"] == "GreaterThanThreshold"
            assert alarm["evaluationPeriods"] == 1
            assert alarm["treatMissingData"] == "notBreaching"
            assert alarm["alarmActions"] == [TOPIC]
            assert not alarm.get("okActions") and not alarm.get("insufficientDataActions")
        large = alarms["cd1-pipeline-bedrock-spend-day-example-large"]
        [expression] = [q["expression"] for q in large["metricQueries"] if q.get("expression")]
        assert (
            expression == "(FILL(tokens_in_0, 0) * 3.30 + FILL(tokens_out_0, 0) * 16.50) / 1000000"
        )
        assert set(p.bedrock_spend_alarms) == {
            s.removeprefix("cd1-pipeline-bedrock-spend-day-") for s in spend
        }

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_the_workers_own_total_is_a_metric_from_its_log_and_one_alarm_on_a_day() -> Any:
    p = _stack("cd2")

    def check(_: list[Any]) -> None:
        metric_filter = _one(FILTER, "cd2-pipeline-worker-billed-cost")
        assert metric_filter["pattern"] == '{ $.message = "billed call" }'
        transformation = metric_filter["metricTransformation"]
        assert transformation["name"] == "worker-billed-cost"
        assert transformation["namespace"] == "Assay/Pipeline"
        # The cost the line carries, in US dollars; nothing when no call was billed.
        assert transformation["value"] == "$.cost" and transformation["defaultValue"] == "0"
        assert not transformation.get("dimensions")
        # On the worker's own log group, beside the filter that counts its errors.
        errors = _one(FILTER, "cd2-pipeline-worker-errors")
        assert metric_filter["logGroupName"] == errors["logGroupName"]

        alarm = _one(ALARM, "cd2-pipeline-worker-spend-day-alarm")
        assert alarm["name"] == "cd2-pipeline-worker-spend-day"
        assert (alarm["namespace"], alarm["metricName"]) == ("Assay/Pipeline", "worker-billed-cost")
        assert (alarm["statistic"], alarm["period"]) == ("Sum", 86400)
        assert alarm["threshold"] == 20 and alarm["evaluationPeriods"] == 1
        assert alarm["comparisonOperator"] == "GreaterThanThreshold"
        assert alarm["treatMissingData"] == "notBreaching"
        assert alarm["alarmActions"] == [TOPIC]
        assert not alarm.get("okActions") and not alarm.get("insufficientDataActions")
        assert not alarm.get("dimensions")
        # Every alarm of the component still notifies the alarms topic, these among them.
        for _name, inputs in registered(ALARM, "cd2-pipeline"):
            assert inputs["alarmActions"] == [TOPIC], inputs["name"]

    return _ready(p).apply(check)


# --- Permissions: built from config and Bedrock's listing, and under IAM's limits ----------------


def real_ingest_profiles() -> list[pipeline.BedrockProfile]:
    config = stack_config()
    models = build_models(
        config["assay-platform:aiModels"],
        config["assay-platform:defaultIngestModel"],
        config["assay-platform:defaultQueryModel"],
    )
    return [
        pipeline.bedrock_profile(
            profile_id=profile,
            region=REGION,
            arn=profile_arn(profile),
            model_arns=profile_models(profile),
        )
        for profile in models.ingest_profiles
    ]


def test_five_ingest_models_make_one_statement_for_the_profiles_and_one_a_profile() -> None:
    """The statements as the program builds them for the development stack's five ingest
    models, with the mocks' listing (each profile in three Regions). No statement is written
    for a model by hand: the same function made them for three."""
    profiles = real_ingest_profiles()
    assert len(profiles) == 5
    statements = pipeline.bedrock_statements("CallIngestModels", profiles, BEDROCK_ENDPOINT)
    assert [s["Sid"] for s in statements] == [
        "CallIngestModelsThroughProfiles",
        *[f"CallIngestModelsInRegionsOfProfile{n}" for n in range(1, 6)],
    ]
    assert {s["Action"] for s in statements} == {"bedrock:InvokeModel"}
    assert {s["Effect"] for s in statements} == {"Allow"}
    through, *regions = statements
    assert sorted(through["Resource"]) == sorted(p.arn for p in profiles)  # type: ignore[call-overload]
    assert through["Condition"] == {"StringEquals": {"aws:SourceVpce": BEDROCK_ENDPOINT}}
    for statement, profile in zip(regions, sorted(profiles, key=lambda p: p.arn), strict=True):
        # The profile's own model in each Region it lists, and only when called through it.
        assert statement["Resource"] == list(profile.model_arns) and len(profile.model_arns) == 3
        assert statement["Condition"] == {
            "StringEquals": {
                "aws:SourceVpce": BEDROCK_ENDPOINT,
                "bedrock:InferenceProfileArn": profile.arn,
            }
        }
    everything = json.dumps(statements)
    assert "*" not in everything and "global." not in everything
    assert "InvokeModelWithResponseStream" not in everything


def test_the_endpoints_policy_admits_the_five_profiles_and_their_models_for_one_role() -> None:
    profiles = real_ingest_profiles()
    role = "arn:aws:iam::123456789012:role/assay-dev-pipeline-worker-task-role-0a1b2c3"
    embedding = "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0"
    policy = json.loads(
        pipeline.bedrock_endpoint_policy(
            worker_role=role, profiles=profiles, embedding_model=embedding
        )
    )
    ingest, embed = policy["Statement"]
    assert ingest["Sid"] == "WorkerTaskCallsIngestModels"
    assert (ingest["Action"], ingest["Principal"]) == ("bedrock:InvokeModel", "*")
    assert ingest["Condition"] == {"ArnEquals": {"aws:PrincipalArn": role}}
    # Five profiles and fifteen models (three Regions each), each named in full.
    assert len(ingest["Resource"]) == 20
    assert sum(":inference-profile/" in r for r in ingest["Resource"]) == 5
    assert sum("::foundation-model/" in r for r in ingest["Resource"]) == 15
    assert embed["Sid"] == "WorkerTaskCallsEmbeddingModel" and embed["Resource"] == embedding


@pulumi.runtime.test
def test_every_roles_policies_and_every_endpoint_policy_stay_under_iams_limits(
    no_network: None, as_the_configs_stack: None, capsys: pytest.CaptureFixture[str]
) -> Any:
    """The whole program with the development stack's config: five ingest models. The inline
    policies of each role together stay under 10,240 characters, and each VPC endpoint's
    policy under 20,480. The mocks' ARNs are as long as real ones (the same forms, twelve-digit
    account, the profile IDs of the stack's config)."""
    _set_stack_config()
    start = len(REGISTERED)
    program = runpy.run_path(str(PROGRAM), run_name="__main__")

    def check(_: list[Any]) -> None:
        require_settled()
        entries = REGISTERED[start:]
        by_role: dict[str, int] = {}
        sizes: dict[str, int] = {}
        for kind, name, inputs in entries:
            if kind == ROLE_POLICY:
                by_role[str(inputs["role"])] = by_role.get(str(inputs["role"]), 0) + size(
                    inputs["policy"]
                )
                sizes[name] = size(inputs["policy"])
        assert len(by_role) > 10
        for role, total in by_role.items():
            assert total <= ROLE_INLINE_LIMIT, (role, total)
        endpoints = {
            name: size(inputs["policy"])
            for kind, name, inputs in entries
            if kind == ENDPOINT_POLICY
        }
        assert "assay-dev-bedrock-endpoint-policy" in endpoints
        for name, characters in endpoints.items():
            assert characters <= ENDPOINT_POLICY_LIMIT, (name, characters)

        # The two that grow with the catalog, with room to spare: said for the record.
        worker = sizes["assay-dev-pipeline-worker-task-policy"]
        runner = sizes["assay-dev-isolation-tests-policy"]
        bedrock = endpoints["assay-dev-bedrock-endpoint-policy"]
        print(f"POLICY SIZES worker={worker} isolation={runner} bedrock_endpoint={bedrock}")
        print(f"ROLE TOTALS largest={max(by_role.values())} roles={len(by_role)}")
        assert worker < ROLE_INLINE_LIMIT // 2 and runner < ROLE_INLINE_LIMIT
        assert bedrock < ENDPOINT_POLICY_LIMIT // 4

        # Both roles hold the same Bedrock statements, for the five ingest profiles.
        policies = {
            name: json.loads(inputs["policy"])
            for kind, name, inputs in entries
            if kind == ROLE_POLICY
        }
        for name, prefix in (
            ("assay-dev-pipeline-worker-task-policy", "CallIngestModels"),
            ("assay-dev-isolation-tests-policy", "ProbeBedrockEndpoint"),
        ):
            sids = [
                s["Sid"]
                for s in policies[name]["Statement"]
                if s["Sid"].startswith(prefix) and "Embedding" not in s["Sid"]
            ]
            assert sids == [
                f"{prefix}ThroughProfiles",
                *[f"{prefix}InRegionsOfProfile{n}" for n in range(1, 6)],
            ]
        # Six alarms on spend by model (five models and the embedding model), and the
        # worker's total. The one alarm for them all is gone.
        alarms = {inputs["name"] for kind, _n, inputs in entries if kind == ALARM}
        assert {a for a in alarms if "spend-day" in a} == {
            "assay-dev-pipeline-bedrock-spend-day-claude-haiku-4-5",
            "assay-dev-pipeline-bedrock-spend-day-claude-sonnet-4-6",
            "assay-dev-pipeline-bedrock-spend-day-claude-opus-4-6",
            "assay-dev-pipeline-bedrock-spend-day-claude-haiku-5-5",
            "assay-dev-pipeline-bedrock-spend-day-claude-sonnet-5-5",
            "assay-dev-pipeline-bedrock-spend-day-amazon-titan-text-embeddings-v2",
            "assay-dev-pipeline-worker-spend-day",
        }

    return after_settled(
        program["edge"].distribution.id,
        program["edge"].load_balancer_ingress.id,
        program["seed"].function.id,
        program["api"].service.id,
        program["auth_events"].consumer_function.id,
    ).apply(check)


def test_the_cost_of_the_alarms_is_small_and_said() -> None:
    """AWS's Price List: an alarm costs by the metrics it reads, a custom metric by the month.
    For the development stack: eleven alarm metrics for the six model alarms, one for the
    worker's total, and one custom metric."""
    config = stack_config()
    models = build_models(
        config["assay-platform:aiModels"],
        config["assay-platform:defaultIngestModel"],
        config["assay-platform:defaultQueryModel"],
        config["assay-platform:bedrockDailySpendAlarm"],
        config["assay-platform:embeddingModel"],
    )
    alarms = pipeline.bedrock_spend_alarms(models.catalog, models.embedding)
    alarm_metrics = sum(len(a.metrics) for a in alarms) + 1
    assert (len(alarms), alarm_metrics) == (6, 12)
    # $0.10 an alarm metric and $0.30 a custom metric, a month.
    assert alarm_metrics * Decimal("0.10") + Decimal("0.30") == Decimal("1.50")
    assert infra_config.MIN_LONG_PROMPT_TOKENS == 10_000
