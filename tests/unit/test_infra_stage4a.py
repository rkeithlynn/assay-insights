"""Stage 4a's infrastructure (build step 6, second half; owner, 2026-11-30): the embedding
model's permission (P1 to P3), the S3 Vectors endpoint's policy (N1), the spend alarm, and
the stack's `embeddingModel` setting. No tenant content goes to the embedding model in 4a.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pulumi
import pytest
import yaml  # type: ignore[import-untyped]

from assay_infra import config as infra_config
from assay_infra import isolation, pipeline, vectors
from assay_infra.config import (
    EmbeddingModel,
    build_embedding,
    build_models,
)
from assay_infra.provisioning import VECTOR_SETTINGS_ACTIONS
from assay_tss import policies
from assay_tss.naming import tenant_pattern
from tests.unit.conftest import (
    ACCOUNT_ID,
    BEDROCK_ENDPOINT,
    EMBEDDING_MODEL_ID,
    EMBEDDING_PRICE,
    REGION,
    foundation_model_arn,
    profile_arn,
    profile_models,
    registered,
)
from tests.unit.test_infra_pipeline import (
    ANSWERS,
    CATALOG,
    EMBEDDING,
    INGEST_PROFILES,
    LARGE,
    SMALL,
    _one,
    _ready,
    _stack,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PREFIX = "assay-dev"
ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role"
WORKER = f"{ROLE}/worker-task"
TENANT = f"{ROLE}/{PREFIX}-tenant"
PROVISIONING = f"{ROLE}/provisioning-task"
RUNNER = f"{ROLE}/isolation-runner"
MODEL_ARN = foundation_model_arn(EMBEDDING_MODEL_ID)
# Tenant resources, by the one name pattern every tenant policy uses (`tenant_pattern`).
TENANT_VECTOR_BUCKETS = f"arn:aws:s3vectors:{REGION}:{ACCOUNT_ID}:bucket/{tenant_pattern(PREFIX)}"
TENANT_INDEXES = f"{TENANT_VECTOR_BUCKETS}/index/*"


def entry(profile: str = SMALL) -> dict[str, Any]:
    # Since the catalog deploy an entry has a name of its own (its spend alarm's) and says
    # whether its tool is strict.
    return {
        "name": f"Model {profile}",
        "profileId": profile,
        "jobs": ["ingest", "query"],
        "priceIn": "1",
        "priceOut": "5",
        "strictTools": True,
    }


EMBEDDING_ENTRY = {"name": "Example Embeddings", "modelId": EMBEDDING_MODEL_ID, "priceIn": "0.02"}


# --- Stack config: embeddingModel ----------------------------------------------------------------


def test_the_embedding_model_is_a_name_a_model_id_and_a_price() -> None:
    assert build_embedding(EMBEDDING_ENTRY) == EmbeddingModel(
        name="Example Embeddings", model_id=EMBEDDING_MODEL_ID, price_in="0.02"
    )
    # Blank until the owner sets it: read as blank, not as zero.
    assert build_embedding(EMBEDDING_ENTRY | {"priceIn": ""}).price_in == ""
    assert (
        build_embedding({k: v for k, v in EMBEDDING_ENTRY.items() if k != "priceIn"}).price_in == ""
    )


@pytest.mark.parametrize(
    "model_id",
    ["", "us.example.embed-v1", "global.example.embed-v1", "Example.Embed", "x", "has space"],
)
def test_the_embedding_model_is_named_by_its_own_id_never_a_profiles(model_id: str) -> None:
    """It has no inference profile: that is the named exception (BUILD_SPEC.md section 2). A
    profile ID here would be a model that routes to other Regions."""
    with pytest.raises(ValueError, match="modelId"):
        build_embedding(EMBEDDING_ENTRY | {"modelId": model_id})


@pytest.mark.parametrize("raw", [None, [], "model", {"modelId": EMBEDDING_MODEL_ID}])
def test_an_embedding_model_that_is_not_one_is_refused(raw: Any) -> None:
    with pytest.raises(ValueError, match="embeddingModel"):
        build_embedding(raw)


@pytest.mark.parametrize("price", ["free", "-0.02", "NaN"])
def test_the_embedding_models_price_is_a_number_of_zero_or_more(price: str) -> None:
    with pytest.raises(ValueError, match="embeddingModel priceIn"):
        build_embedding(EMBEDDING_ENTRY | {"priceIn": price})


def test_the_program_stops_while_the_embedding_models_price_is_blank() -> None:
    """The spend alarm prices its tokens, so a preview stops until the owner has set the
    price: the alarm is never built without it."""
    with pytest.raises(ValueError, match="priceIn of embeddingModel"):
        build_models([entry()], SMALL, SMALL, "20", EMBEDDING_ENTRY | {"priceIn": ""})
    models = build_models([entry()], SMALL, SMALL, "20", EMBEDDING_ENTRY)
    assert models.embedding == EmbeddingModel("Example Embeddings", EMBEDDING_MODEL_ID, "0.02")
    # It is no catalog entry: no tenant is given it and none selects it.
    assert models.catalog_profiles == (SMALL,) and EMBEDDING_MODEL_ID not in models.ingest_profiles


def test_the_spend_alarms_do_not_limit_the_catalog() -> None:
    """Until the catalog deploy one alarm read every model, and a CloudWatch alarm on an
    expression takes ten metrics: four catalog models beside the embedding model, and a fifth
    was refused. Each model has its own alarm now (owner, 2026-12-04): two metrics a catalog
    model and one for the embedding model's tokens in, however many models there are."""
    four = [entry(f"us.example.model-{n}") for n in range(4)]
    assert (
        len(
            build_models(
                four, four[0]["profileId"], four[0]["profileId"], "20", EMBEDDING_ENTRY
            ).catalog
        )
        == 4
    )
    five = [*four, entry("us.example.model-4")]
    built = build_models(five, five[0]["profileId"], five[0]["profileId"], "20", EMBEDDING_ENTRY)
    assert len(built.catalog) == 5
    alarms = pipeline.bedrock_spend_alarms(built.catalog, built.embedding)
    assert [len(alarm.metrics) for alarm in alarms] == [2, 2, 2, 2, 2, 1]
    assert len({alarm.slug for alarm in alarms}) == 6


def test_the_embedding_model_may_not_also_be_a_catalog_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two refusals stand in the way, and each is met by name (owner, 2026-12-04).

    A catalog profile is a `us.` inference profile, and the embedding model's ID may not be
    one: so the first rule already refuses a catalog profile as the embedding model, and no
    stack config can reach the second. The second is the one this test is named for: with
    the first taken away, the same config is refused as a catalog profile."""
    same = EMBEDDING_ENTRY | {"modelId": SMALL}
    with pytest.raises(ValueError) as first:
        build_models([entry()], SMALL, SMALL, "20", same)
    assert str(first.value) == (
        "embeddingModel modelId must be the model's own ID, not an inference profile's"
    )
    # No ID is both: what the catalog admits, the embedding model's rule refuses.
    assert infra_config._PROFILE_ID.match(SMALL) and not infra_config._EMBEDDING_MODEL_ID.match(
        SMALL
    )
    assert infra_config._EMBEDDING_MODEL_ID.match(EMBEDDING_MODEL_ID)
    assert not infra_config._PROFILE_ID.match(EMBEDDING_MODEL_ID)

    monkeypatch.setattr(infra_config, "_EMBEDDING_MODEL_ID", infra_config._PROFILE_ID)
    with pytest.raises(ValueError) as second:
        build_models([entry()], SMALL, SMALL, "20", same)
    assert str(second.value) == "embeddingModel modelId is also an aiModels profileId"


def test_the_stacks_config_names_the_embedding_model_and_leaves_its_price_to_the_owner() -> None:
    """`embeddingModel` is in the development stack's config with a name and a model ID. The
    price is the owner's to enter: whatever is there is blank or a number, never a default
    written by the build."""
    config = yaml.safe_load((REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8"))
    raw = config["config"]["assay-platform:embeddingModel"]
    assert set(raw) == {"name", "modelId", "priceIn"}
    model = build_embedding(raw)
    assert model.name and not model.model_id.startswith(("us.", "global."))
    # Not among aiModels: it has no profile, and tenants are never offered it.
    listed = {m["profileId"] for m in config["config"]["assay-platform:aiModels"]}
    assert model.model_id not in listed
    assert int(config["config"]["assay-platform:vectorDimensions"]) == 1024


# --- P1 to P3: the embedding model, for the worker task, through the endpoint --------------------


def test_the_embedding_statement_is_one_action_one_model_through_the_endpoint() -> None:
    assert pipeline.embedding_statement("CallEmbeddingModel", MODEL_ARN, BEDROCK_ENDPOINT) == {
        "Sid": "CallEmbeddingModel",
        "Effect": "Allow",
        "Action": "bedrock:InvokeModel",
        "Resource": MODEL_ARN,
        "Condition": {"StringEquals": {"aws:SourceVpce": BEDROCK_ENDPOINT}},
    }
    # This Region's model, named in full: not the model in any other Region, no wildcard.
    assert f"arn:aws:bedrock:{REGION}::foundation-model/{EMBEDDING_MODEL_ID}" == MODEL_ARN


@pytest.mark.parametrize(
    "arn",
    [
        "*",
        "arn:aws:bedrock:*::foundation-model/*",
        f"arn:aws:bedrock:{REGION}::foundation-model/*",
        profile_arn(SMALL),
        "",
    ],
)
def test_the_embedding_statement_refuses_anything_but_a_model_named_in_full(arn: str) -> None:
    with pytest.raises(pipeline.BedrockProfileError):
        pipeline.embedding_statement("CallEmbeddingModel", arn, BEDROCK_ENDPOINT)
    with pytest.raises(pipeline.BedrockProfileError):
        pipeline.bedrock_endpoint_policy(
            worker_role=WORKER, profiles=INGEST_PROFILES, embedding_model=arn
        )


def test_bedrocks_listing_of_the_embedding_model_is_checked_before_it_reaches_a_policy() -> None:
    assert (
        pipeline.embedding_model_arn(model_id=EMBEDDING_MODEL_ID, region=REGION, arn=MODEL_ARN)
        == MODEL_ARN
    )
    for wrong in (
        foundation_model_arn("example.another-model"),
        MODEL_ARN.replace(REGION, "eu-west-1"),
        profile_arn(SMALL),
        "",
    ):
        with pytest.raises(pipeline.BedrockProfileError):
            pipeline.embedding_model_arn(model_id=EMBEDDING_MODEL_ID, region=REGION, arn=wrong)


def test_the_worker_role_gains_the_embedding_statement_and_nothing_else() -> None:
    arguments: dict[str, Any] = {
        "db_user": "arn:db/app_worker",
        "textract_endpoint": "vpce-0textract0000000",
        "bedrock_endpoint": BEDROCK_ENDPOINT,
        "bedrock_profiles": INGEST_PROFILES,
    }
    before = json.loads(pipeline.worker_role_policy(**arguments))
    after = json.loads(pipeline.worker_role_policy(**arguments, embedding_model=MODEL_ARN))
    assert after["Statement"][:-1] == before["Statement"]
    assert after["Statement"][-1] == pipeline.embedding_statement(
        "CallEmbeddingModel", MODEL_ARN, BEDROCK_ENDPOINT
    )
    actions = {
        action
        for statement in after["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
    }
    # The same three actions as before: one more resource for one of them. No S3 Vectors
    # permission: vectors are written with TSS-issued tenant credentials only.
    assert actions == {"rds-db:connect", "textract:DetectDocumentText", "bedrock:InvokeModel"}
    text = json.dumps(after)
    for other in ("s3vectors", "InvokeModelWithResponseStream", "bedrock:*", "kms:", '"s3:'):
        assert other not in text, other


def test_the_bedrock_endpoint_admits_the_embedding_model_for_the_worker_task_alone() -> None:
    before = json.loads(
        pipeline.bedrock_endpoint_policy(worker_role=WORKER, profiles=INGEST_PROFILES)
    )
    after = json.loads(
        pipeline.bedrock_endpoint_policy(
            worker_role=WORKER, profiles=INGEST_PROFILES, embedding_model=MODEL_ARN
        )
    )
    assert after["Statement"][:-1] == before["Statement"]
    assert after["Statement"][-1] == {
        "Sid": "WorkerTaskCallsEmbeddingModel",
        "Effect": "Allow",
        "Principal": "*",
        "Action": "bedrock:InvokeModel",
        "Resource": MODEL_ARN,
        "Condition": {"ArnEquals": {"aws:PrincipalArn": WORKER}},
    }
    text = json.dumps(after)
    for other in ("InvokeModelWithResponseStream", "bedrock:*", "global.", ANSWERS, RUNNER):
        assert other not in text, other
    # Every statement is for the one role.
    for statement in after["Statement"]:
        assert statement["Condition"] == {"ArnEquals": {"aws:PrincipalArn": WORKER}}


def test_the_isolation_runner_holds_the_workers_embedding_statement_word_for_word() -> None:
    """P2: so that the endpoint's policy is the only thing left that can refuse the runner."""
    policy = json.loads(
        isolation.runner_role_policy(
            region=REGION,
            account_id=ACCOUNT_ID,
            name_prefix=PREFIX,
            log_group="arn:logs",
            db_user="arn:db/app_tenant",
            tenant_role=TENANT,
            textract_endpoint="vpce-0textract0000000",
            bedrock_endpoint=BEDROCK_ENDPOINT,
            bedrock_profiles=INGEST_PROFILES,
            embedding_model=MODEL_ARN,
        )
    )
    by_sid = {s["Sid"]: s for s in policy["Statement"]}
    worker = pipeline.embedding_statement("CallEmbeddingModel", MODEL_ARN, BEDROCK_ENDPOINT)
    mine = by_sid["ProbeBedrockEndpointEmbeddingModel"]
    assert {k: v for k, v in mine.items() if k != "Sid"} == {
        k: v for k, v in worker.items() if k != "Sid"
    }
    # And one S3 Vectors call on a resource that is no tenant's (N1): reading the settings
    # of an index that does not exist. It can read nothing.
    check = by_sid["ProbeVectorsEndpointPolicy"]
    assert check == {
        "Sid": "ProbeVectorsEndpointPolicy",
        "Effect": "Allow",
        "Action": "s3vectors:GetIndex",
        "Resource": (
            f"arn:aws:s3vectors:{REGION}:{ACCOUNT_ID}:bucket/{PREFIX}-endpoint-policy-check"
            "/index/check"
        ),
    }
    # The runner's vector data actions are as they were: three, on tenant indexes.
    assert by_sid["ProbeTenantVectors"]["Action"] == list(vectors.RUNNER_VECTOR_ACTIONS)
    assert "s3vectors:PutVectors" not in json.dumps(policy)


# --- N1: the S3 Vectors endpoint -----------------------------------------------------------------


def endpoint_policy(**changes: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "region": REGION,
        "account_id": ACCOUNT_ID,
        "name_prefix": PREFIX,
        "tenant_role": TENANT,
        "provisioning_role": PROVISIONING,
        "isolation_role": RUNNER,
    }
    document: dict[str, Any] = json.loads(
        vectors.s3vectors_endpoint_policy(**(arguments | changes))
    )
    return document


def test_the_s3_vectors_endpoint_names_who_may_do_what_word_for_word() -> None:
    assert endpoint_policy()["Statement"] == [
        {
            "Sid": "TenantSessionsUseTheirIndex",
            "Effect": "Allow",
            "Principal": "*",
            "Action": [
                "s3vectors:GetIndex",
                "s3vectors:GetVectors",
                "s3vectors:QueryVectors",
                "s3vectors:ListVectors",
                "s3vectors:PutVectors",
                # Since 2026-12-22 (owner's decision 1c of 2026-12-21): the sweeper's
                # cleanup session removes an earlier attempt's vectors.
                "s3vectors:DeleteVectors",
            ],
            "Resource": TENANT_INDEXES,
            "Condition": {"ArnEquals": {"aws:PrincipalArn": TENANT}},
        },
        {
            "Sid": "ProvisioningManagesTenantVectorBuckets",
            "Effect": "Allow",
            "Principal": "*",
            "Action": list(VECTOR_SETTINGS_ACTIONS),
            "Resource": [TENANT_VECTOR_BUCKETS, TENANT_INDEXES],
            "Condition": {"ArnEquals": {"aws:PrincipalArn": PROVISIONING}},
        },
        {
            "Sid": "ProvisioningListsVectorBuckets",
            "Effect": "Allow",
            "Principal": "*",
            "Action": "s3vectors:ListVectorBuckets",
            "Resource": "*",
            "Condition": {"ArnEquals": {"aws:PrincipalArn": PROVISIONING}},
        },
        {
            "Sid": "IsolationRunnerIsRefusedByTheVectorBucket",
            "Effect": "Allow",
            "Principal": "*",
            "Action": ["s3vectors:ListVectors", "s3vectors:GetVectors", "s3vectors:QueryVectors"],
            "Resource": TENANT_INDEXES,
            "Condition": {"ArnEquals": {"aws:PrincipalArn": RUNNER}},
        },
    ]


def test_only_a_tenant_session_deletes_through_the_endpoint_and_every_statement_names_a_role() -> (
    None
):
    """Until 2026-12-22 nobody deleted a vector through the endpoint. Since the owner's
    decision 1c (2026-12-21) a tenant session may: which kind of session carries the
    action is the storage service's (`vector_cleanup` alone). The provisioning role and
    the isolation runner's own role still may not."""
    policy = endpoint_policy()
    text = json.dumps(policy)
    assert "s3vectors:*" not in text
    deleting = [s["Sid"] for s in policy["Statement"] if "DeleteVectors" in json.dumps(s["Action"])]
    assert deleting == ["TenantSessionsUseTheirIndex"]
    for statement in policy["Statement"]:
        assert statement["Effect"] == "Allow"
        [role] = statement["Condition"]["ArnEquals"].values()
        assert role in (TENANT, PROVISIONING, RUNNER)
    # The worker task's own role is not in it: it writes vectors with a tenant session.
    assert WORKER not in text


def test_the_endpoint_covers_everything_a_session_policy_or_the_provisioning_role_may_ask() -> None:
    """Narrower than allow-everything, and no narrower than what already works: every vector
    action a session policy can carry, and every S3 Vectors action of the provisioning role's
    own IAM policy, on the same resources."""
    by_sid = {s["Sid"]: s for s in endpoint_policy()["Statement"]}
    tenant = set(by_sid["TenantSessionsUseTheirIndex"]["Action"])
    for access_actions in (
        policies.VECTOR_READ,
        policies.VECTOR_PUT,
        policies.WORKER_VECTOR_ACTIONS,
    ):
        assert set(access_actions) <= tenant
    assert set(by_sid["ProvisioningManagesTenantVectorBuckets"]["Action"]) == set(
        VECTOR_SETTINGS_ACTIONS
    )
    # The provisioning role is given no vector data action here either.
    provisioning = json.dumps(
        [by_sid["ProvisioningManagesTenantVectorBuckets"], by_sid["ProvisioningListsVectorBuckets"]]
    )
    for action in policies.VECTOR_DATA_ACTIONS:
        assert action not in provisioning, action


def test_a_stack_with_no_isolation_runner_admits_no_runner() -> None:
    policy = endpoint_policy(isolation_role=None)
    assert [s["Sid"] for s in policy["Statement"]] == [
        "TenantSessionsUseTheirIndex",
        "ProvisioningManagesTenantVectorBuckets",
        "ProvisioningListsVectorBuckets",
    ]


def test_the_endpoint_check_resource_is_no_tenants_and_is_not_covered_by_the_policy() -> None:
    """What the isolation run asks for, to see that the policy is in effect: the runner's IAM
    policy allows it, and no statement of the endpoint's policy covers it."""
    import fnmatch

    arn = vectors.endpoint_check_index_arn(region=REGION, account_id=ACCOUNT_ID, name_prefix=PREFIX)
    assert vectors.endpoint_check_bucket(PREFIX) == f"{PREFIX}-endpoint-policy-check"
    for statement in endpoint_policy()["Statement"]:
        resources = statement["Resource"]
        for resource in resources if isinstance(resources, list) else [resources]:
            if resource == "*":
                # Listing vector buckets only, and for the provisioning role only.
                assert statement["Action"] == "s3vectors:ListVectorBuckets"
                continue
            assert not fnmatch.fnmatchcase(arn, resource), resource
    assert vectors.ENDPOINT_CHECK_ACTION == "s3vectors:GetIndex"


def test_nothing_in_the_project_can_create_a_vector_bucket_of_the_endpoint_checks_name() -> None:
    """The isolation role may read the settings of one index in that bucket (owner,
    2026-11-30), which reads nothing only while there is no such bucket. Three things keep it
    so from this side: the platform program creates no vector bucket at all; a tenant's vector
    bucket never has that name; and the one role that creates vector buckets may create none
    of that name. (In AWS, `check_deployment.py` and the isolation run look for it.)"""
    import fnmatch
    import uuid

    from assay_tss import naming
    from tests.unit.test_infra_tenancy import provisioning_policy

    check = vectors.endpoint_check_bucket(PREFIX)
    check_arn = f"arn:aws:s3vectors:{REGION}:{ACCOUNT_ID}:bucket/{check}"

    # 1. Only the tenant program creates a vector bucket, and it names it by the tenant's ID.
    creators = [
        path.relative_to(REPO_ROOT).as_posix()
        for tree in ("infra", "tss", "api", "workers", "db", "scripts")
        for path in sorted((REPO_ROOT / tree).rglob("*.py"))
        if "VectorsVectorBucket(" in path.read_text(encoding="utf-8")
        or "create_vector_bucket" in path.read_text(encoding="utf-8")
    ]
    assert creators == ["tss/assay_tss/provision/program.py"]
    tenant_program = (REPO_ROOT / creators[0]).read_text(encoding="utf-8")
    assert "vector_bucket_name = naming.vector_bucket_name(s.name_prefix, tenant_id)" in (
        tenant_program
    )

    # 2. No tenant's name is the check's: a tenant's has `-t-` and eight hex digits, and the
    # check's does not match the one pattern every tenant policy uses.
    assert not fnmatch.fnmatchcase(check, tenant_pattern(PREFIX))
    for _ in range(50):
        tenant = uuid.uuid4()
        assert naming.vector_bucket_name(PREFIX, tenant) != check
        assert fnmatch.fnmatchcase(
            naming.vector_bucket_name(PREFIX, tenant), tenant_pattern(PREFIX)
        )

    # 3. The provisioning role: every statement that allows it to create a vector bucket names
    # tenant vector buckets only, and none of them covers the check's.
    creating = [
        statement
        for statement in provisioning_policy()["Statement"]
        if statement["Effect"] == "Allow"
        and any(
            fnmatch.fnmatchcase("s3vectors:CreateVectorBucket", action)
            for action in (
                statement["Action"]
                if isinstance(statement["Action"], list)
                else [statement["Action"]]
            )
        )
    ]
    assert creating
    for statement in creating:
        resources = statement["Resource"]
        for resource in resources if isinstance(resources, list) else [resources]:
            assert not fnmatch.fnmatchcase(check_arn, resource), resource
            assert not fnmatch.fnmatchcase(f"{check_arn}/index/check", resource), resource


def test_the_program_gives_the_s3_vectors_endpoint_that_policy() -> None:
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    start = program.index('f"{prefix}-s3vectors-endpoint-policy"')
    block = program[start : program.index("\n)\n", start)]
    assert 'vpc_endpoint_id=network.interface_endpoints["s3vectors"].id' in block
    assert "s3vectors_endpoint_policy(" in block
    assert "tenant_role=storage.tenant_role.arn" in block
    assert "provisioning_role=provisioning.task_role.arn" in block
    # The runner is admitted only on a stack that has one.
    assert "if config.tenancy.isolation_tests else None" in block
    # The embedding model is read from Bedrock once, for the ID in stack config, and its ARN
    # goes to the worker's permission, the runner's and the endpoint's policy.
    assert program.count("aws.bedrockfoundation.get_model_output(") == 1
    assert "model_id=embedding_model_id" in program
    assert program.count("embedding_model_arn=embedding_arn") == 2
    assert "embedding_model=embedding_arn" in program


# --- The spend alarm ------------------------------------------------------------------------------


def test_the_spend_alarm_prices_the_embedding_models_tokens_in() -> None:
    metrics, expression = pipeline.bedrock_spend_metrics(CATALOG, EMBEDDING)
    before, was = pipeline.bedrock_spend_metrics(CATALOG)
    assert metrics[:-1] == before
    assert metrics[-1] == ("tokens_in_embedding", "InputTokenCount", EMBEDDING_MODEL_ID)
    assert expression == was.replace(
        ") / 1000000", f" + FILL(tokens_in_embedding, 0) * {EMBEDDING_PRICE}) / 1000000"
    )
    assert len(metrics) == 7
    # The catalog deploy: the embedding model has an alarm of its own, which reads that
    # one metric.
    assert pipeline.bedrock_spend_alarms(CATALOG, EMBEDDING)[-1].metrics == (
        ("tokens_in_embedding", "InputTokenCount", EMBEDDING_MODEL_ID),
    )
    # No output tokens: an embedding has none.
    assert ("OutputTokenCount", EMBEDDING_MODEL_ID) not in {(m, model) for _, m, model in metrics}


@pulumi.runtime.test
def test_the_deployed_worker_has_the_statement_the_size_and_the_alarm() -> Any:
    p = _stack("s4a")

    def check(_: list[Any]) -> None:
        policy = json.loads(
            _one("aws:iam/rolePolicy:RolePolicy", "s4a-pipeline-worker-task-policy")["policy"]
        )
        assert policy["Statement"][-1] == pipeline.embedding_statement(
            "CallEmbeddingModel", MODEL_ARN, BEDROCK_ENDPOINT
        )
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "s4a-pipeline-worker-task")
        [container] = json.loads(task["containerDefinitions"])
        environment = {item["name"]: item["value"] for item in container["environment"]}
        assert environment["VECTOR_DIMENSIONS"] == "1024"
        # No model ID in the task's environment: the task learns its models from the database.
        assert EMBEDDING_MODEL_ID not in json.dumps(environment)
        # The catalog deploy: one spend alarm a model. The embedding model's reads its
        # tokens in, once; no other alarm reads the embedding model.
        embedding_alarm = _one(
            "aws:cloudwatch/metricAlarm:MetricAlarm",
            "s4a-pipeline-bedrock-spend-day-example-embeddings-alarm",
        )
        models = [
            query["metric"]["dimensions"]["ModelId"]
            for _name, alarm in registered(
                "aws:cloudwatch/metricAlarm:MetricAlarm", "s4a-pipeline-bedrock-spend-day"
            )
            for query in alarm["metricQueries"]
            if query.get("metric")
        ]
        assert [
            query["metric"]["dimensions"]["ModelId"]
            for query in embedding_alarm["metricQueries"]
            if query.get("metric")
        ] == [EMBEDDING_MODEL_ID]
        assert models.count(EMBEDDING_MODEL_ID) == 1
        assert sorted(set(models) - {EMBEDDING_MODEL_ID}) == sorted({SMALL, LARGE, ANSWERS})

    return _ready(p).apply(check)


def test_a_worker_task_without_the_index_size_does_not_deploy() -> None:
    environment = dict.fromkeys(pipeline.WORKER_VARIABLES, "x")
    assert "VECTOR_DIMENSIONS" in pipeline.WORKER_VARIABLES
    del environment["VECTOR_DIMENSIONS"]
    with pytest.raises(pipeline.WorkerEnvironmentError, match="VECTOR_DIMENSIONS"):
        pipeline.worker_container_definitions(
            image="image", log_group="logs", region=REGION, environment=environment
        )


def test_no_models_listing_reaches_a_policy_unchecked() -> None:
    """A profile's model in this Region is not the embedding model's listing."""
    assert foundation_model_arn(SMALL.removeprefix("us.")) in profile_models(SMALL)
    with pytest.raises(pipeline.BedrockProfileError):
        pipeline.embedding_model_arn(
            model_id=EMBEDDING_MODEL_ID, region=REGION, arn=foundation_model_arn(SMALL)
        )
