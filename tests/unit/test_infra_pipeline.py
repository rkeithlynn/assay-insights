"""The ingestion pipeline's infrastructure, build step 6 (Pulumi mocks).

What it must never get: an S3, KMS or AI-service permission of its own (tenant data is
reached only with TSS-issued credentials), a queue anyone may send to, a state machine that
logs execution data, or an alarm that notifies no one.

The worker task (second half) on top of that: a role that may only sign in as `app_worker`,
a container with exactly three capabilities on a read-only root filesystem, and a state
machine that may pass only the worker's two roles.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pulumi
import pulumi_aws as aws
import pytest

from assay_infra import alerts, pipeline
from assay_infra.api import api_task_role
from assay_infra.auth_events import sqs_endpoint_policy
from assay_infra.config import CatalogModel, ChunkConfig, EmbeddingModel
from assay_infra.database import Database
from assay_infra.network import Network, states_endpoint_policy
from tests.unit.conftest import (
    ACCOUNT_ID,
    BEDROCK_ENDPOINT,
    EMBEDDING_MODEL_ID,
    EMBEDDING_PRICE,
    REGION,
    after_settled,
    foundation_model_arn,
    profile_arn,
    profile_models,
    registered,
)
from tests.unit.test_infra_data import DB, NET

REPO_ROOT = Path(__file__).resolve().parents[2]
TOPIC = f"arn:aws:sns:{REGION}:{ACCOUNT_ID}:alarms"
NOTICES = f"arn:aws:sns:{REGION}:{ACCOUNT_ID}:security-notices"
NOTICES_KEY = f"arn:aws:kms:{REGION}:{ACCOUNT_ID}:key/notices"
TSS = f"https://tss.execute-api.{REGION}.amazonaws.com/v1"
ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role"


def _one(type_token: str, name: str) -> dict[str, Any]:
    matches = [inputs for n, inputs in registered(type_token) if n == name]
    assert len(matches) == 1, f"{type_token} {name}: {len(matches)} registered"
    return matches[0]


TEXTRACT_ENDPOINT = "vpce-0textract0000000"
TEST_PRICE = "0.0100"
# Stage 3a. Stand-ins: profiles that exist in no catalog but these tests', with made-up
# prices. Two ingest models and one that is for questions only.
SMALL, LARGE, ANSWERS = (
    "us.example.ingest-small-v1:0",
    "us.example.ingest-large-v1",
    "us.example.answers-v1",
)
# Since the catalog deploy each has a name (its spend alarm's) and says whether its tool is
# strict; the second has a long-prompt threshold. Made up, like the profiles.
CATALOG = (
    CatalogModel(
        profile_id=SMALL,
        jobs=("ingest", "query"),
        price_in="1.10",
        price_out="5.50",
        name="Example Small 1.0",
        strict_tools=True,
    ),
    CatalogModel(
        profile_id=LARGE,
        jobs=("ingest",),
        price_in="3.30",
        price_out="16.50",
        name="Example Large",
        strict_tools=False,
        long_prompt_tokens=100_000,
    ),
    CatalogModel(
        profile_id=ANSWERS,
        jobs=("query",),
        price_in="5.50",
        price_out="27.50",
        name="Example Answers",
        strict_tools=True,
    ),
)
# Stage 4a: the stand-in embedding model the component is given.
EMBEDDING = EmbeddingModel(
    name="Example Embeddings", model_id=EMBEDDING_MODEL_ID, price_in=EMBEDDING_PRICE
)
INGEST_PROFILES = [
    pipeline.bedrock_profile(
        profile_id=profile,
        region=REGION,
        arn=profile_arn(profile),
        model_arns=profile_models(profile),
    )
    for profile in (SMALL, LARGE)
]


def _stack(
    prefix: str, *, scan_reserved: int | None = None, sleeping: bool = False, **settings: Any
) -> pipeline.Pipeline:
    """`settings`: stage 3b's stack settings, for the tests that set them
    (`test_infra_stage3b.py`), and stage 4b's chunk sizes (`test_infra_stage4b.py`); by
    default they are as the development stack has them."""
    stage_3b: dict[str, Any] = {
        "field_confidence_threshold": "0.7",
        "split_confidence_threshold": "0.7",
        "attempt_cost_cap": "3",
        "chunks": ChunkConfig(target_chars=1200, max_chars=1600, overlap_chars=200, version=1),
        **settings,
    }
    network = Network(prefix, cfg=NET, region=REGION, account_id=ACCOUNT_ID)
    database = Database(f"{prefix}-db", cfg=DB, network=network, account_id=ACCOUNT_ID)
    return pipeline.Pipeline(
        f"{prefix}-pipeline",
        repo_root=REPO_ROOT,
        region=REGION,
        account_id=ACCOUNT_ID,
        name_prefix=prefix,
        network=network,
        database=database,
        database_name=DB.database_name,
        roles=pipeline.pipeline_roles(f"{prefix}-pipeline", ACCOUNT_ID, REGION),
        tss_endpoint_url=TSS,
        api_task_role=api_task_role(f"{prefix}-api", account_id=ACCOUNT_ID, region=REGION),
        alarm_topic_arn=TOPIC,
        security_topic_arn=NOTICES,
        notices_key_arn=NOTICES_KEY,
        scan_reserved_concurrency=scan_reserved,
        # Step 5 (stage 2). The price here is a stand-in: the real one is the owner's, in
        # stack config.
        text_quality_threshold="0.90",
        text_max_pages=1000,
        textract_price_per_page=TEST_PRICE,
        textract_daily_pages_alarm=2000,
        textract_endpoint_id=TEXTRACT_ENDPOINT,
        bedrock_endpoint_id=BEDROCK_ENDPOINT,
        bedrock_profiles=INGEST_PROFILES,
        catalog=CATALOG,
        bedrock_daily_spend_alarm="20",
        # Stage 4a: a stand-in embedding model, and the size of the tenants' vector indexes.
        embedding=EMBEDDING,
        embedding_model_arn=foundation_model_arn(EMBEDDING_MODEL_ID),
        vector_dimensions=1024,
        sleeping=sleeping,
        **stage_3b,
    )


def _policy(type_token: str, name: str) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(_one(type_token, name)["policy"])
    return document


ROLE_POLICY = "aws:iam/rolePolicy:RolePolicy"
ALARM = "aws:cloudwatch/metricAlarm:MetricAlarm"
# Tenant data and AI services: reached only with TSS-issued credentials, never by a role.
FORBIDDEN_SERVICES = ("s3:", "s3vectors:", "kms:", "bedrock:", "textract:", "rekognition:")
QUEUE_POLICY = "aws:sqs/queuePolicy:QueuePolicy"


def _ready(p: pipeline.Pipeline) -> pulumi.Output[list[Any]]:
    # Every resource the tests read, so none is checked before it is registered.
    return after_settled(
        p.state_machine.id,
        p.state_machine_policy.id,
        p.ingest_queue.id,
        p.ingest_policy.id,
        p.scan_dlq_policy.id,
        p.scan_target.id,
        p.scan_retries.id,
        p.starter_source.id,
        p.schedule.id,
        p.schedule_policy.id,
        p.worker_task_definition.id,
        p.worker_policy.id,
        p.worker_cluster.id,
        p.worker_execution_role.id,
        *[f.id for f in p.functions.values()],
        *[a.id for a in p.alarms],
    )


def _actions(policy: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for statement in policy["Statement"]:
        action = statement["Action"]
        out |= set(action if isinstance(action, list) else [action])
    return out


@pulumi.runtime.test
def test_no_function_has_any_storage_or_ai_permission_of_its_own() -> Any:
    p = _stack("pl1")

    def check(_: list[Any]) -> None:
        for function in pipeline.FUNCTIONS:
            policy = json.loads(
                _one("aws:iam/rolePolicy:RolePolicy", f"pl1-pipeline-{function}-policy")["policy"]
            )
            # One exception, the scan function's only: the security-notice topic's key, and
            # only through SNS (it encrypts the notice). Checked on its own, then set aside.
            notice_key = [
                s for s in policy["Statement"] if s.get("Sid") == "NoticeKeyThroughSnsOnly"
            ]
            # And since temporary packages (2026-12-27) the cases function's: a threat
            # in a draft package is a security notice too.
            assert len(notice_key) == (1 if function in ("scan", "cases") else 0), function
            for statement in notice_key:
                assert statement == {
                    "Sid": "NoticeKeyThroughSnsOnly",
                    "Effect": "Allow",
                    "Action": ["kms:GenerateDataKey*", "kms:Decrypt"],
                    "Resource": NOTICES_KEY,
                    "Condition": {
                        "StringEquals": {"kms:ViaService": f"sns.{REGION}.amazonaws.com"}
                    },
                }
            rest = {**policy, "Statement": [s for s in policy["Statement"] if s not in notice_key]}
            actions = _actions(rest)
            for forbidden in FORBIDDEN_SERVICES:
                assert not any(a.startswith(forbidden) for a in actions), (function, forbidden)
            # Only the scan function publishes, and only to the security-notice topic.
            publish = [s for s in policy["Statement"] if s["Action"] == "sns:Publish"]
            assert [s["Resource"] for s in publish] == (
                [NOTICES] if function in ("scan", "cases") else []
            )
            assert not any(a.startswith("sns:") and a != "sns:Publish" for a in actions)
            assert "rds-db:connect" in actions
            db = next(s for s in policy["Statement"] if s["Action"] == "rds-db:connect")
            assert db["Resource"].endswith("/app_tenant"), function

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_each_function_gets_only_its_own_queue_and_state_machine_actions() -> Any:
    p = _stack("pl2")

    def check(_: list[Any]) -> None:
        def actions(function: str) -> set[str]:
            return _actions(_policy(ROLE_POLICY, f"pl2-pipeline-{function}-policy"))

        common = {"logs:CreateLogStream", "logs:PutLogEvents", "rds-db:connect"}
        assert actions("steps") - common <= {a for a in actions("steps") if a.startswith("ec2:")}
        assert "sqs:SendMessage" in actions("scan") and "sqs:SendMessage" in actions("sweeper")
        assert "states:StartExecution" in actions("starter")
        assert "sqs:ReceiveMessage" in actions("starter")
        for function in ("scan", "steps", "sweeper"):
            assert "states:StartExecution" not in actions(function)
        assert "sqs:SendMessage" not in actions("steps")

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_functions_run_in_the_vpc_as_x86_64_images() -> Any:
    p = _stack("pl3")

    def check(_: list[Any]) -> None:
        for function, spec in pipeline.FUNCTIONS.items():
            fn = _one("aws:lambda/function:Function", f"pl3-pipeline-{function}-fn")
            assert fn["architectures"] == ["x86_64"]
            assert fn["packageType"] == "Image"
            assert fn["imageConfig"]["commands"] == [spec.handler]
            assert fn["vpcConfig"]["subnetIds"]
            assert fn["environment"]["variables"]["TSS_ENDPOINT_URL"] == TSS
            assert fn["loggingConfig"]["logFormat"] == "JSON"
        steps = _one("aws:lambda/function:Function", "pl3-pipeline-steps-fn")
        assert steps["ephemeralStorage"]["size"] >= 1024  # a 100 MB PDF in /tmp
        # The claim step's cap and the grant's lifetime: the task's timeout and a margin.
        variables = steps["environment"]["variables"]
        assert variables["WORKER_MAX_PER_TENANT"] == "5"
        assert int(variables["WORKER_GRANT_SECONDS"]) > pipeline.WORKER_TIMEOUT_SECONDS

    return _ready(p).apply(check)


RESERVED = "reservedConcurrentExecutions"


@pulumi.runtime.test
def test_only_the_scan_function_is_capped_and_only_when_the_stack_says_so() -> Any:
    """Owner decision, 2026-11-25. The scan function is the one whose overflow is safe:
    Lambda queues scan results and retries them for an hour, then the dead-letter queue has
    them. Every other function here is called synchronously, and a throttled step fails its
    document, so none of them is ever capped."""
    capped = _stack("plc", scan_reserved=50)
    plain = _stack("plu")

    def check(_: list[Any]) -> None:
        for function in pipeline.FUNCTIONS:
            fn = _one("aws:lambda/function:Function", f"plc-pipeline-{function}-fn")
            assert fn.get(RESERVED) == (50 if function == "scan" else None), function
            assert (
                _one("aws:lambda/function:Function", f"plu-pipeline-{function}-fn").get(RESERVED)
                is None
            ), function
        # What makes the cap safe: the scan function's events are kept an hour, then go to
        # its dead-letter queue.
        retries = _one(
            "aws:lambda/functionEventInvokeConfig:FunctionEventInvokeConfig",
            "plc-pipeline-scan-retries",
        )
        assert retries["maximumEventAgeInSeconds"] == 3600
        assert retries["destinationConfig"]["onFailure"]["destination"]

    return after_settled(_ready(capped), _ready(plain)).apply(check)


def test_the_two_reservations_are_set_together_and_the_tss_covers_the_scan_function() -> None:
    from assay_infra.config import PipelineConfig, validate_pipeline

    decided = PipelineConfig(scan_reserved_concurrency=50, tss_reserved_concurrency=300)
    assert validate_pipeline(decided) is decided
    # Neither: a stack in an account whose quota has not been raised yet.
    assert validate_pipeline(PipelineConfig()).scan_reserved_concurrency is None
    for scan, tss, message in (
        (50, None, "together"),
        (None, 300, "together"),
        (0, 300, "scanReservedConcurrency"),
        (50, 901, "tssReservedConcurrency"),
        (300, 50, "at least scanReservedConcurrency"),
    ):
        with pytest.raises(ValueError, match=message):
            validate_pipeline(
                PipelineConfig(scan_reserved_concurrency=scan, tss_reserved_concurrency=tss)
            )


def test_the_dev_stack_sets_the_decided_reservations() -> None:
    """50 for the scan function and 300 for the TSS (owner, 2026-11-25), in stack config, and
    the deployment check measures a stack that sets neither against the same two numbers."""
    text = (REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8")
    assert 'assay-platform:scanReservedConcurrency: "50"' in text
    assert 'assay-platform:tssReservedConcurrency: "300"' in text
    script = (REPO_ROOT / "scripts" / "check_deployment.py").read_text(encoding="utf-8")
    assert 'DECIDED = {"scan": 50, "tss": 300}' in script


@pulumi.runtime.test
def test_only_the_named_senders_may_queue_ingest_jobs() -> Any:
    p = _stack("pl4")

    def check(_: list[Any]) -> None:
        policy = json.loads(
            _one("aws:sqs/queuePolicy:QueuePolicy", "pl4-pipeline-ingest-policy")["policy"]
        )
        deny = policy["Statement"][0]
        assert deny["Effect"] == "Deny" and deny["Action"] == ["sqs:SendMessage"]
        senders = deny["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
        assert sorted(senders) == sorted(
            [
                f"{ROLE}/pl4-api-task-role-a1b2c3d",
                f"{ROLE}/pl4-pipeline-cases-role-a1b2c3d",
                f"{ROLE}/pl4-pipeline-scan-role-a1b2c3d",
                f"{ROLE}/pl4-pipeline-sweeper-role-a1b2c3d",
            ]
        )
        assert policy["Statement"][1]["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
        queue = _one("aws:sqs/queue:Queue", "pl4-pipeline-ingest")
        assert queue["sqsManagedSseEnabled"] is True
        assert json.loads(queue["redrivePolicy"])["maxReceiveCount"] == 5

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_scan_results_come_from_guardduty_about_tenant_buckets_only() -> Any:
    p = _stack("pl5")

    def check(_: list[Any]) -> None:
        rule = _one("aws:cloudwatch/eventRule:EventRule", "pl5-pipeline-scan-results")
        pattern = json.loads(rule["eventPattern"])
        assert pattern == {
            "source": ["aws.guardduty"],
            "detail-type": ["GuardDuty Malware Protection Object Scan Result"],
            "detail": {"s3ObjectDetails": {"bucketName": [{"prefix": "pl5-t-"}]}},
        }
        target = _one("aws:cloudwatch/eventTarget:EventTarget", "pl5-pipeline-scan-target")
        assert target["deadLetterConfig"]["arn"].endswith("pl5-pipeline-scan-dlq")
        retries = _one(
            "aws:lambda/functionEventInvokeConfig:FunctionEventInvokeConfig",
            "pl5-pipeline-scan-retries",
        )
        assert retries["destinationConfig"]["onFailure"]["destination"].endswith(
            "pl5-pipeline-scan-dlq"
        )
        dlq = json.loads(
            _one("aws:sqs/queuePolicy:QueuePolicy", "pl5-pipeline-scan-dlq-policy")["policy"]
        )
        assert dlq["Statement"][0]["Principal"] == {"Service": "events.amazonaws.com"}
        assert "aws:SourceArn" in dlq["Statement"][0]["Condition"]["ArnEquals"]

    return _ready(p).apply(check)


def _definition(prefix: str) -> dict[str, Any]:
    sm = _one("aws:sfn/stateMachine:StateMachine", f"{prefix}-pipeline-sfn")
    definition: dict[str, Any] = json.loads(sm["definition"])
    return definition


@pulumi.runtime.test
def test_the_state_machine_never_logs_execution_data_and_only_runs_its_steps() -> Any:
    p = _stack("pl6")

    def check(_: list[Any]) -> None:
        sm = _one("aws:sfn/stateMachine:StateMachine", "pl6-pipeline-sfn")
        assert sm["type"] == "STANDARD"
        # Errors only, and never the execution's data: the grant's token is in that data.
        assert sm["loggingConfiguration"]["includeExecutionData"] is False
        assert sm["loggingConfiguration"]["level"] == "ERROR"
        states = _definition("pl6")["States"]
        resources = {s.get("Resource") for s in states.values() if s["Type"] == "Task"}
        assert resources == {
            "arn:aws:states:::lambda:invoke",
            "arn:aws:states:::ecs:runTask.sync",
        }
        # A failure names its step (fixed text), and passes the error's name, never its Cause.
        assert states["Fingerprint"]["Catch"][0]["Next"] == "FingerprintFailed"
        assert states["FingerprintFailed"] == {
            "Type": "Pass",
            "Result": "fingerprint",
            "ResultPath": "$.failed_step",
            "Next": "Failed",
        }
        payload = states["Failed"]["Parameters"]["Payload"]
        assert payload["failed_step.$"] == "$.failed_step"
        assert payload["error_type.$"] == "$.error.Error"
        assert not any("Cause" in str(v) or v == "$.error" for v in payload.values())
        # Every Lambda step's catch goes through a Pass state that names it. The worker
        # task's goes through `release` first, whose own catch does the same.
        for name, state in states.items():
            for catch in state.get("Catch", []):
                assert catch["ResultPath"] == "$.error", name
                if name == "Worker":
                    assert catch["Next"] == "ReleaseAfterFailure"
                    continue
                assert states[catch["Next"]]["Type"] == "Pass", name
                assert states[catch["Next"]]["Next"] == "Failed", name
        named = {s["Result"] for s in states.values() if s["Type"] == "Pass"}
        assert named == {"fingerprint", "claim", "worker", "companion"}
        from assay_workers.steps import PIPELINE_STEPS

        assert named <= PIPELINE_STEPS
        # Step 9 runs before the claim (stage 4b), and its failure names it. The release is
        # the last thing an execution does after a task that ended well.
        assert states["Outcome"]["Choices"][0]["Next"] == "Companion"
        assert states["Companion"]["Parameters"]["Payload"]["step"] == "companion"
        assert states["Companion"]["Next"] == "Claim"
        assert states["Companion"]["Catch"][0]["Next"] == "CompanionFailed"
        assert states["Release"]["Next"] == "Done"
        # Every Lambda step is told which attempt its execution was started for.
        for name, state in states.items():
            if state.get("Resource") == "arn:aws:states:::lambda:invoke":
                assert state["Parameters"]["Payload"]["attempt.$"] == "$.attempt", name

    return _ready(p).apply(check)


def test_only_the_scan_function_publishes_security_notices() -> None:
    """Owner decision 4 (second half): a second topic, apart from the alarms, with its own
    endpoint policy statement."""
    scan_role = f"{ROLE}/assay-dev-pipeline-scan-role"
    topic = json.loads(alerts.security_topic_policy(topic=NOTICES, publisher=scan_role))
    only, tls = topic["Statement"]
    assert only == {
        "Sid": "OnlyTheScanFunctionPublishes",
        "Effect": "Deny",
        "Principal": "*",
        "Action": "sns:Publish",
        "Resource": NOTICES,
        "Condition": {"ArnNotEquals": {"aws:PrincipalArn": scan_role}},
    }
    assert tls["Effect"] == "Deny" and tls["Condition"] == {
        "Bool": {"aws:SecureTransport": "false"}
    }
    # No Allow at all: the scan role's own policy is what lets it publish.
    assert all(s["Effect"] == "Deny" for s in topic["Statement"])

    endpoint = json.loads(alerts.sns_endpoint_policy(topic=NOTICES, publisher=scan_role))
    assert endpoint["Statement"] == [
        {
            "Sid": "ScanFunctionPublishesSecurityNotices",
            "Effect": "Allow",
            "Principal": "*",
            "Action": "sns:Publish",
            "Resource": NOTICES,
            "Condition": {"ArnEquals": {"aws:PrincipalArn": scan_role}},
        }
    ]


@pulumi.runtime.test
def test_security_notices_have_their_own_topic_and_sender_and_no_address_until_one_is_set() -> Any:
    network = Network("sn1", cfg=NET, region=REGION, account_id=ACCOUNT_ID)
    roles = pipeline.pipeline_roles("sn1-pipeline", ACCOUNT_ID, REGION)

    def build(name: str, email: str) -> alerts.SecurityNotices:
        return alerts.SecurityNotices(
            name,
            email=email,
            key_id="key-id",
            publisher_role_arn=roles.scan.arn,
            sns_endpoint_id=network.interface_endpoints["sns"].id,
        )

    blank = build("sn1-notices", "")
    named = build("sn1-notices-b", "security@example.test")

    def check(_: list[Any]) -> None:
        topic = _one("aws:sns/topic:Topic", "sn1-notices-topic")
        assert topic["displayName"] == "Assay Insights security notices"
        assert topic["kmsMasterKeyId"] == "key-id"
        assert _one("aws:sns/topicPolicy:TopicPolicy", "sn1-notices-topic-policy")
        endpoint = _one(
            "aws:ec2/vpcEndpointPolicy:VpcEndpointPolicy", "sn1-notices-sns-endpoint-policy"
        )
        assert endpoint["vpcEndpointId"] == "sn1-sns-id"
        subscriptions = dict(registered("aws:sns/topicSubscription:TopicSubscription", "sn1-"))
        assert set(subscriptions) == {"sn1-notices-b-email"}
        assert subscriptions["sn1-notices-b-email"]["endpoint"] == "security@example.test"
        assert blank.subscription is None and named.subscription is not None

    return after_settled(
        blank.topic.arn, blank.policy.id, blank.endpoint_policy.id, named.topic.arn
    ).apply(check)


def test_the_scan_function_is_told_the_security_topic() -> None:
    policy = json.loads(
        pipeline.function_role_policy(
            "scan",
            log_group="arn:log",
            db_user="arn:db/app_tenant",
            ingest_queue="arn:ingest",
            scan_dlq="arn:dlq",
            state_machine="arn:sm",
            security_topic=NOTICES,
            notices_key=NOTICES_KEY,
            region=REGION,
        )
    )
    sids = [s["Sid"] for s in policy["Statement"]]
    assert "PublishSecurityNotices" in sids and "NoticeKeyThroughSnsOnly" in sids
    for function in ("steps", "starter", "sweeper"):
        other = pipeline.function_role_policy(
            function,
            log_group="arn:log",
            db_user="arn:db/app_tenant",
            ingest_queue="arn:ingest",
            scan_dlq="arn:dlq",
            state_machine="arn:sm",
            security_topic=NOTICES,
            notices_key=NOTICES_KEY,
            region=REGION,
        )
        assert "sns:" not in other and "kms:" not in other


@pulumi.runtime.test
def test_the_worker_task_gets_three_values_and_its_result_is_discarded() -> Any:
    p = _stack("pl10")

    def check(_: list[Any]) -> None:
        states = _definition("pl10")["States"]
        worker = states["Worker"]
        assert worker["Resource"] == "arn:aws:states:::ecs:runTask.sync"
        parameters = worker["Parameters"]
        assert parameters["LaunchType"] == "FARGATE"
        assert parameters["NetworkConfiguration"]["AwsvpcConfiguration"]["AssignPublicIp"] == (
            "DISABLED"
        )
        [override] = parameters["Overrides"]["ContainerOverrides"]
        assert override["Name"] == pipeline.WORKER_CONTAINER
        # The document, the attempt and the token. No tenant: the worker never names one.
        assert override["Environment"] == [
            {"Name": "DOCUMENT_ID", "Value.$": "$.document_id"},
            {"Name": "ATTEMPT", "Value.$": "States.Format('{}', $.claim.result.attempt)"},
            {"Name": "WORKER_TOKEN", "Value.$": "$.claim.result.token"},
        ]
        assert "tenant" not in json.dumps(override).lower()
        # The task's description repeats the overrides: it is not kept in the state.
        assert worker["ResultPath"] is None
        assert worker["TimeoutSeconds"] == pipeline.WORKER_TIMEOUT_SECONDS
        # The token leaves the state as soon as the task is over, either way.
        for release in ("Release", "ReleaseAfterFailure"):
            assert states[release]["ResultPath"] == "$.claim"
            assert states[release]["Parameters"]["Payload"]["step"] == "release"
        assert worker["Next"] == "Release"

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_a_document_waits_for_a_slot_or_for_capacity_and_never_fails_for_either() -> Any:
    p = _stack("pl11")

    def check(_: list[Any]) -> None:
        definition = _definition("pl11")
        states = definition["States"]
        # No slot free: wait and claim again.
        waits = {c["StringEquals"]: c["Next"] for c in states["Claimed"]["Choices"]}
        assert waits == {"claimed": "Worker", "wait": "WaitForSlot"}
        assert states["WaitForSlot"] == {
            "Type": "Wait",
            "Seconds": pipeline.SLOT_WAIT_SECONDS,
            "Next": "Claim",
        }
        # The task failed. Only if it actually started is that the document's failure.
        started = states["WorkerStarted"]
        assert started["Choices"] == [
            {
                "Variable": "$.claim.result.worker_started",
                "BooleanEquals": True,
                "Next": "WorkerFailed",
            }
        ]
        assert started["Default"] == "WaitForCapacity"
        assert states["WaitForCapacity"] == {
            "Type": "Wait",
            "Seconds": pipeline.CAPACITY_WAIT_SECONDS,
            "Next": "Claim",
        }
        # The RunTask call itself is retried first.
        [retry] = states["Worker"]["Retry"]
        assert "ECS.AmazonECSException" in retry["ErrorEquals"]
        # No path from a wait to `Failed`: only the execution's own timeout ends the waiting,
        # and that leaves the document `processing`.
        assert states["WaitForSlot"]["Next"] == states["WaitForCapacity"]["Next"] == "Claim"
        assert definition["TimeoutSeconds"] == pipeline.EXECUTION_TIMEOUT_SECONDS
        # Within a Standard execution's 25,000 history events, at about 13 a wait.
        loops = pipeline.EXECUTION_TIMEOUT_SECONDS / pipeline.SLOT_WAIT_SECONDS
        assert loops * 13 < 25_000

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_the_state_machine_may_pass_only_the_workers_two_roles() -> Any:
    p = _stack("pl12")

    def check(_: list[Any]) -> None:
        policy = _policy(ROLE_POLICY, "pl12-pipeline-sfn-policy")
        by_sid = {s["Sid"]: s for s in policy["Statement"]}
        assert _actions(policy) - {a for a in _actions(policy) if a.startswith("logs:")} == {
            "lambda:InvokeFunction",
            "ecs:RunTask",
            "ecs:StopTask",
            "ecs:DescribeTasks",
            "iam:PassRole",
            "events:PutTargets",
            "events:PutRule",
            "events:DescribeRule",
        }
        passed = by_sid["PassTheWorkerTaskRoles"]
        assert len(passed["Resource"]) == 2 and "*" not in json.dumps(passed["Resource"])
        assert all("worker" in arn for arn in passed["Resource"])
        assert passed["Condition"] == {
            "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}
        }
        run = by_sid["RunTheWorkerTask"]
        assert run["Resource"].endswith(":task-definition/pl12-pipeline-worker:*")
        assert "ecs:cluster" in run["Condition"]["ArnEquals"]
        assert by_sid["WatchAndStopIt"]["Resource"].endswith(":task/pl12-pipeline-worker/*")
        assert by_sid["TaskStateChangeRule"]["Resource"].endswith(
            ":rule/StepFunctionsGetEventsForECSTaskRule"
        )

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_the_worker_role_signs_in_as_app_worker_and_has_exactly_one_textract_action() -> Any:
    """Stage 2 (owner, 2026-11-27, permission 1): `textract:DetectDocumentText`, only through
    the VPC's Textract endpoint. Nothing else of its own: no storage, no key, no queue, not
    even logs (the task's execution role writes them).

    Stage 3a (owner, 2026-11-28, P1 to P3) adds exactly one more action,
    `bedrock:InvokeModel`, in the statements `test_the_worker_calls_only_the_catalogs_ingest_
    models_through_the_endpoint` holds word for word. Until then this test required the two
    actions and the two statements alone, and no `bedrock:` action at all."""
    p = _stack("pl13")

    def check(_: list[Any]) -> None:
        policy = _policy(ROLE_POLICY, "pl13-pipeline-worker-task-policy")
        assert _actions(policy) == {
            "rds-db:connect",
            "textract:DetectDocumentText",
            "bedrock:InvokeModel",
        }
        statement, textract, *bedrock = policy["Statement"]
        # Stage 4a (owner, 2026-11-30, P1): and one statement more, for the embedding model.
        assert bedrock == [
            *pipeline.bedrock_statements("CallIngestModels", INGEST_PROFILES, BEDROCK_ENDPOINT),
            pipeline.embedding_statement(
                "CallEmbeddingModel", foundation_model_arn(EMBEDDING_MODEL_ID), BEDROCK_ENDPOINT
            ),
        ]
        assert statement["Resource"].endswith("/app_worker")
        assert not statement["Resource"].endswith("/app_tenant")
        # Exactly that statement: the one operation, and only through the endpoint.
        assert textract == {
            "Sid": "ReadPagesWithTextract",
            "Effect": "Allow",
            "Action": "textract:DetectDocumentText",
            "Resource": "*",
            "Condition": {"StringEquals": {"aws:SourceVpce": TEXTRACT_ENDPOINT}},
        }
        # Every other service is still out, as it is for every Lambda role.
        for forbidden in FORBIDDEN_SERVICES:
            if forbidden not in ("textract:", "bedrock:"):
                assert not any(a.startswith(forbidden) for a in _actions(policy)), forbidden
        role = _one("aws:iam/role:Role", "pl13-pipeline-worker-task-role")
        trust = json.loads(role["assumeRolePolicy"])
        assert trust["Statement"][0]["Principal"] == {"Service": "ecs-tasks.amazonaws.com"}
        execution = _policy(ROLE_POLICY, "pl13-pipeline-worker-execution-policy")
        assert _actions(execution) == {
            "ecr:GetAuthorizationToken",
            "ecr:BatchCheckLayerAvailability",
            "ecr:BatchGetImage",
            "ecr:GetDownloadUrlForLayer",
            "logs:CreateLogStream",
            "logs:PutLogEvents",
        }

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_the_worker_container_has_three_capabilities_and_a_read_only_root() -> Any:
    p = _stack("pl14")

    def check(_: list[Any]) -> None:
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "pl14-pipeline-worker-task")
        assert task["requiresCompatibilities"] == ["FARGATE"]
        assert task["runtimePlatform"]["cpuArchitecture"] == "X86_64"
        assert task["networkMode"] == "awsvpc"
        [container] = json.loads(task["containerDefinitions"])
        assert container["readonlyRootFilesystem"] is True
        assert container["privileged"] is False
        assert container["user"] == "0:0"
        capabilities = container["linuxParameters"]["capabilities"]
        assert capabilities["add"] == []
        dropped = set(capabilities["drop"])
        # Everything but the three the sandbox needs to start and stop its child.
        assert set(pipeline.ALL_CAPABILITIES) - dropped == {"SETUID", "SETGID", "KILL"}
        assert {"NET_RAW", "NET_ADMIN", "SYS_ADMIN", "SYS_PTRACE", "DAC_OVERRIDE", "CHOWN"} <= (
            dropped
        )
        assert container["mountPoints"] == [
            {"sourceVolume": "work", "containerPath": "/work", "readOnly": False}
        ]
        names = {e["name"] for e in container["environment"]}
        assert names == set(pipeline.WORKER_VARIABLES)
        # Nothing about any document or tenant, and no credentials, in the definition.
        assert not names & {"DOCUMENT_ID", "ATTEMPT", "WORKER_TOKEN", "TENANT_ID"}
        assert container["logConfiguration"]["options"]["awslogs-group"] == (
            "/aws/ecs/pl14-pipeline-worker"
        )

    return _ready(p).apply(check)


def test_the_worker_definition_refuses_a_missing_setting() -> None:
    import pytest

    environment = {name: "x" for name in pipeline.WORKER_VARIABLES}
    del environment["TSS_ENDPOINT_URL"]
    with pytest.raises(pipeline.WorkerEnvironmentError, match="TSS_ENDPOINT_URL"):
        pipeline.worker_container_definitions(
            image="i", log_group="g", region=REGION, environment=environment
        )


def test_the_dockerfile_and_the_sandbox_agree_on_the_user() -> None:
    from assay_workers.sandbox import runner

    dockerfile = (REPO_ROOT / pipeline.WORKER_DOCKERFILE).read_text(encoding="utf-8")
    assert f"--gid {runner.SANDBOX_GID} sandbox" in dockerfile
    assert f"--uid {runner.SANDBOX_UID} --gid sandbox" in dockerfile
    assert "USER 0:0" in dockerfile and pipeline.WORKER_USER == "0:0"
    assert f"install -d -m 0755 /opt/rds-ca {pipeline.WORK_DIR}" in dockerfile


@pulumi.runtime.test
def test_every_alarm_notifies_the_alarm_topic() -> Any:
    p = _stack("pl7")

    def check(_: list[Any]) -> None:
        alarms = registered("aws:cloudwatch/metricAlarm:MetricAlarm", "pl7-pipeline")
        names = {inputs["name"] for _name, inputs in alarms}
        assert {"pl7-pipeline-ingest-dlq-depth", "pl7-pipeline-scan-dlq-depth"} <= names
        assert {"pl7-pipeline-executionsfailed", "pl7-pipeline-executionstimedout"} <= names
        for function in pipeline.FUNCTIONS:
            assert {f"pl7-pipeline-{function}-errors", f"pl7-pipeline-{function}-failed"} <= names
        assert "pl7-pipeline-worker-errors" in names
        assert "pl7-pipeline-textract-pages-day" in names
        # The catalog deploy: one spend alarm for each model, and the worker's own total.
        assert {
            "pl7-pipeline-bedrock-spend-day-example-small-1-0",
            "pl7-pipeline-bedrock-spend-day-example-large",
            "pl7-pipeline-bedrock-spend-day-example-answers",
            "pl7-pipeline-bedrock-spend-day-example-embeddings",
            "pl7-pipeline-worker-spend-day",
        } <= names
        assert "pl7-pipeline-bedrock-spend-day" not in names
        for _name, inputs in alarms:
            assert inputs["alarmActions"] == [TOPIC], inputs["name"]

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_the_spend_guard_counts_textract_pages_in_a_day_across_the_account() -> Any:
    """Owner, 2026-11-27 (addition 2). Textract has no pages metric; one successful
    DetectDocumentText call is one page, whoever in the account made it."""
    p = _stack("pl15")

    def check(_: list[Any]) -> None:
        alarm = _one(
            "aws:cloudwatch/metricAlarm:MetricAlarm", "pl15-pipeline-textract-pages-day-alarm"
        )
        assert (alarm["namespace"], alarm["metricName"]) == (
            "AWS/Textract",
            "SuccessfulRequestCount",
        )
        # The operation only: no tenant, role or function in the dimensions.
        assert alarm["dimensions"] == {"Operation": "DetectDocumentText"}
        assert (alarm["statistic"], alarm["period"], alarm["evaluationPeriods"]) == (
            "Sum",
            86400,
            1,
        )
        assert alarm["threshold"] == 2000
        assert alarm["comparisonOperator"] == "GreaterThanThreshold"
        # No call at all is not an alarm.
        assert alarm["treatMissingData"] == "notBreaching"
        assert alarm["alarmActions"] == [TOPIC]

    return _ready(p).apply(check)


def test_the_textract_endpoint_admits_one_role_and_one_action() -> None:
    worker = f"arn:aws:iam::{ACCOUNT_ID}:role/x-pipeline-worker-task-role"
    policy = json.loads(pipeline.textract_endpoint_policy(worker_role=worker))
    assert policy["Statement"] == [
        {
            "Sid": "WorkerTaskReadsPages",
            "Effect": "Allow",
            "Principal": "*",
            "Action": "textract:DetectDocumentText",
            "Resource": "*",
            "Condition": {"ArnEquals": {"aws:PrincipalArn": worker}},
        }
    ]
    text = json.dumps(policy)
    # Not the operations that keep results on AWS's side or read forms and tables.
    for other in ("StartDocument", "AnalyzeDocument", "GetDocument", "textract:*"):
        assert other not in text


def test_the_program_gives_the_textract_endpoint_that_policy_and_names_no_other_role() -> None:
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    start = program.index('f"{prefix}-textract-endpoint-policy"')
    block = program[start : program.index(")\n", start + 400)]
    assert 'vpc_endpoint_id=network.interface_endpoints["textract"].id' in block
    assert "textract_endpoint_policy(worker_role=arn)" in block
    assert "pipeline_role.worker.arn" in block and "isolation" not in block
    # The worker's permission and the isolation probe's are tied to the same endpoint.
    assert program.count('textract_endpoint_id=network.interface_endpoints["textract"].id') == 2


def test_no_lambda_or_other_role_in_the_pipeline_module_gets_textract() -> None:
    """`textract:` appears in one statement builder, used by the worker task's policy (and
    by the isolation probe, in its own module), and in the endpoint's policy."""
    source = (REPO_ROOT / "infra" / "assay_infra" / "pipeline.py").read_text(encoding="utf-8")
    assert source.count('"textract:DetectDocumentText"') == 1
    assert source.count("textract_statement(") == 2  # its definition and the worker's policy
    for function in pipeline.FUNCTIONS:
        policy = json.loads(
            pipeline.function_role_policy(
                function,
                log_group="arn:logs",
                db_user="arn:db/app_tenant",
                ingest_queue="arn:queue",
                scan_dlq="arn:dlq",
                state_machine="arn:sfn",
                security_topic=NOTICES,
                notices_key=NOTICES_KEY,
                region=REGION,
            )
        )
        assert "textract" not in json.dumps(policy), function


def test_the_worker_task_gets_the_text_steps_settings_from_stack_config_only() -> None:
    """No price, threshold or page limit in the program: each is a required stack config
    key, and the task does not start without it."""
    from assay_infra.config import TextConfig, validate_text

    assert {"TEXT_QUALITY_THRESHOLD", "TEXT_MAX_PAGES", "TEXTRACT_PRICE_PER_PAGE"} <= set(
        pipeline.WORKER_VARIABLES
    )
    good = TextConfig(
        quality_threshold="0.90",
        max_pages=1000,
        textract_price_per_page=TEST_PRICE,
        textract_daily_pages_alarm=2000,
    )
    assert validate_text(good) is good
    import dataclasses

    import pytest

    for change, message in (
        ({"textract_price_per_page": ""}, "textractPricePerPage is not set"),
        ({"textract_price_per_page": "  "}, "textractPricePerPage is not set"),
        ({"textract_price_per_page": "cheap"}, "textractPricePerPage must be a number"),
        ({"textract_price_per_page": "-0.01"}, "textractPricePerPage must be zero or more"),
        ({"textract_price_per_page": "NaN"}, "textractPricePerPage must be zero or more"),
        ({"quality_threshold": "0"}, "textQualityThreshold"),
        ({"quality_threshold": "1.01"}, "textQualityThreshold"),
        ({"quality_threshold": "high"}, "textQualityThreshold must be a number"),
        ({"max_pages": 0}, "textMaxPages"),
        ({"max_pages": 3001}, "textMaxPages"),
        ({"textract_daily_pages_alarm": 0}, "textractDailyPagesAlarm"),
    ):
        with pytest.raises(ValueError, match=message):
            validate_text(dataclasses.replace(good, **change))
    for path in (REPO_ROOT / "infra").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "0.0015" not in source, path.name
    config = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    for key in ("textQualityThreshold", "textMaxPages", "textractDailyPagesAlarm"):
        assert f'conf.require("{key}")' in config or f'conf.require_int("{key}")' in config, key
    stack = (REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8")
    for key in (
        "textractPricePerPage",
        "textQualityThreshold",
        "textMaxPages",
        "textractDailyPagesAlarm",
    ):
        assert f"assay-platform:{key}:" in stack, key


# --- Bedrock (stage 3a; owner, 2026-11-28: P1 to P5 and the spend alarm) ------------------------

VIA_ENDPOINT = {"aws:SourceVpce": BEDROCK_ENDPOINT}


def test_the_worker_calls_only_the_catalogs_ingest_models_through_the_endpoint() -> None:
    """The statements, word for word. One for the profiles in this Region; one a profile for
    its models in the Regions the profile lists, which holds only for a call made through
    that profile; every one only through the VPC's endpoint."""
    statements = pipeline.bedrock_statements("CallIngestModels", INGEST_PROFILES, BEDROCK_ENDPOINT)
    assert statements == [
        {
            "Sid": "CallIngestModelsThroughProfiles",
            "Effect": "Allow",
            "Action": "bedrock:InvokeModel",
            "Resource": [profile_arn(LARGE), profile_arn(SMALL)],
            "Condition": {"StringEquals": VIA_ENDPOINT},
        },
        {
            "Sid": "CallIngestModelsInRegionsOfProfile1",
            "Effect": "Allow",
            "Action": "bedrock:InvokeModel",
            "Resource": sorted(profile_models(LARGE)),
            "Condition": {
                "StringEquals": {
                    **VIA_ENDPOINT,
                    "bedrock:InferenceProfileArn": profile_arn(LARGE),
                }
            },
        },
        {
            "Sid": "CallIngestModelsInRegionsOfProfile2",
            "Effect": "Allow",
            "Action": "bedrock:InvokeModel",
            "Resource": sorted(profile_models(SMALL)),
            "Condition": {
                "StringEquals": {
                    **VIA_ENDPOINT,
                    "bedrock:InferenceProfileArn": profile_arn(SMALL),
                }
            },
        },
    ]
    text = json.dumps(statements)
    # Not the streaming call, not another action, no wildcard, no `global.` profile, and
    # nothing of the model that is in the catalog for questions only.
    for other in (
        "InvokeModelWithResponseStream",
        "bedrock:*",
        "Converse",
        "InvokeAgent",
        "Guardrail",
        "global.",
        "*",
        ANSWERS,
        ANSWERS.removeprefix("us."),
    ):
        assert other not in text, other
    # A model is never allowed by itself: each model statement names the one profile a call
    # must have come through, and a model of one profile is in no other's statement.
    for statement in statements[1:]:
        condition = statement["Condition"]
        assert isinstance(condition, dict)
        assert set(condition["StringEquals"]) == {"aws:SourceVpce", "bedrock:InferenceProfileArn"}
    assert not set(profile_models(LARGE)) & set(profile_models(SMALL))
    # Three Regions a profile, as Bedrock lists them: the count is the listing's, not code's.
    resources = [s["Resource"] for s in statements[1:]]
    assert [len(r) for r in resources if isinstance(r, list)] == [3, 3]


def test_the_ingest_profiles_are_the_catalogs_ingest_models() -> None:
    from assay_infra.config import ModelsConfig

    models = ModelsConfig(
        default_ingest_model=SMALL,
        default_query_model=ANSWERS,
        catalog_profiles=(SMALL, LARGE, ANSWERS),
        catalog=CATALOG,
        bedrock_daily_spend_alarm="20",
    )
    assert models.ingest_profiles == (SMALL, LARGE)


def test_a_profiles_listing_is_checked_before_it_reaches_a_policy() -> None:
    def listed(**changes: Any) -> pipeline.BedrockProfile:
        values: dict[str, Any] = {
            "profile_id": SMALL,
            "region": REGION,
            "arn": profile_arn(SMALL),
            "model_arns": profile_models(SMALL),
            **changes,
        }
        return pipeline.bedrock_profile(**values)

    profile = listed()
    assert profile.arn == profile_arn(SMALL)
    assert profile.model_arns == tuple(sorted(profile_models(SMALL)))
    # Listed twice is listed once.
    twice = listed(model_arns=profile_models(SMALL) * 2)
    assert twice == profile
    model = profile_models(SMALL)[0]
    changes: tuple[dict[str, Any], ...] = (
        # Another profile's listing, or this profile somewhere else.
        {"arn": profile_arn(LARGE)},
        {"arn": profile_arn(SMALL).replace(REGION, "us-west-2")},
        {"arn": profile_arn(SMALL).replace("inference-profile/us.", "inference-profile/global.")},
        {"arn": profile_arn(SMALL).replace("inference-profile", "application-inference-profile")},
        {"arn": "*"},
        # No model, a wildcard, a model in an account, something that is not a model.
        {"model_arns": []},
        {"model_arns": [model, "*"]},
        {"model_arns": ["arn:aws:bedrock:*::foundation-model/*"]},
        {"model_arns": [model.replace("::", f":{ACCOUNT_ID}:")]},
        {"model_arns": [model.replace("foundation-model", "custom-model")]},
        {"model_arns": [profile_arn(SMALL)]},
    )
    for change in changes:
        with pytest.raises(pipeline.BedrockProfileError):
            listed(**change)
    # No ingest profile at all is refused, not written as a statement with no resource.
    with pytest.raises(pipeline.BedrockProfileError):
        pipeline.bedrock_statements("X", [], BEDROCK_ENDPOINT)
    with pytest.raises(pipeline.BedrockProfileError):
        pipeline.bedrock_endpoint_policy(worker_role="arn", profiles=[])


def test_the_bedrock_endpoint_admits_one_role_one_action_and_the_ingest_models() -> None:
    worker = f"arn:aws:iam::{ACCOUNT_ID}:role/x-pipeline-worker-task-role"
    policy = json.loads(
        pipeline.bedrock_endpoint_policy(worker_role=worker, profiles=INGEST_PROFILES)
    )
    assert policy["Statement"] == [
        {
            "Sid": "WorkerTaskCallsIngestModels",
            "Effect": "Allow",
            "Principal": "*",
            "Action": "bedrock:InvokeModel",
            "Resource": sorted(
                [
                    profile_arn(SMALL),
                    profile_arn(LARGE),
                    *profile_models(SMALL),
                    *profile_models(LARGE),
                ]
            ),
            "Condition": {"ArnEquals": {"aws:PrincipalArn": worker}},
        }
    ]
    text = json.dumps(policy)
    for other in ("InvokeModelWithResponseStream", "bedrock:*", '"*"]', "global.", ANSWERS):
        assert other not in text, other
    assert text.count('"Resource"') == 1 and '"Resource": "*"' not in text


def test_the_program_reads_the_profiles_from_bedrock_and_gives_the_endpoint_that_policy() -> None:
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    start = program.index('f"{prefix}-bedrock-endpoint-policy"')
    block = program[start : program.index("\n)\n", start)]
    assert "vpc_endpoint_id=bedrock_endpoint_id" in block
    assert "bedrock_endpoint_policy(**a)" in block
    assert "worker_role=pipeline_role.worker.arn" in block and "isolation" not in block
    assert 'bedrock_endpoint_id = network.interface_endpoints["bedrock-runtime"].id' in program
    # The worker's permission, the isolation probe's and the endpoint's policy are built from
    # one listing, of the profile IDs in stack config.
    # Two listings since 2026-12-07 (owner): the ingest profiles, and the API's query
    # profiles (the catalog's query models since 2026-12-13), each of the profile IDs in
    # stack config.
    assert program.count("aws.bedrock.get_inference_profile_output(") == 2
    assert "for profile_id in config.models.ingest_profiles" in program
    assert "for profile_id in config.api.query_profiles" in program
    assert program.count("bedrock_profiles=ingest_profiles") == 2
    assert program.count("bedrock_endpoint_id=bedrock_endpoint_id") == 2
    # The profile the isolation test tries is the stack's, too.
    assert "bedrock_probe_profile=config.models.default_ingest_model" in program


def test_no_model_and_no_region_list_is_written_in_the_infrastructure_code() -> None:
    """Model IDs and inference profiles come from stack config; the Regions a profile routes
    to come from Bedrock's listing of it."""
    vendors = ("anthropic", "claude", "haiku", "sonnet", "opus", "amazon.nova", "amazon.titan")
    for path in sorted((REPO_ROOT / "infra").rglob("*.py")):
        if ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        # (Comments name this repository's CLAUDE.md, which is a file and not a model.)
        source = path.read_text(encoding="utf-8").lower().replace("claude.md", "")
        for vendor in vendors:
            assert vendor not in source, (path.name, vendor)
        for region in ("us-east-2", "us-west-2"):
            assert region not in source, (path.name, region)
    module = (REPO_ROOT / "infra" / "assay_infra" / "pipeline.py").read_text(encoding="utf-8")
    assert module.count('"bedrock:InvokeModel"') == 1


def test_no_lambda_in_the_pipeline_gets_a_bedrock_permission() -> None:
    for function in pipeline.FUNCTIONS:
        policy = pipeline.function_role_policy(
            function,
            log_group="arn:logs",
            db_user="arn:db/app_tenant",
            ingest_queue="arn:queue",
            scan_dlq="arn:dlq",
            state_machine="arn:sfn",
            security_topic=NOTICES,
            notices_key=NOTICES_KEY,
            region=REGION,
        )
        assert "bedrock" not in policy, function
    source = (REPO_ROOT / "infra" / "assay_infra" / "pipeline.py").read_text(encoding="utf-8")
    # Its definition, the worker's policy, and nothing else in this module.
    assert source.count("bedrock_statements(") == 2


@pulumi.runtime.test
def test_the_spend_guard_prices_the_catalogs_tokens_in_a_day_across_the_account() -> Any:
    """Owner, 2026-11-28: an alarm at `bedrockDailySpendAlarm` US dollars in 24 hours, for
    every caller in the account, at the catalog's prices. An alert only.

    Since the catalog deploy (owner, 2026-12-04): **one alarm for each model**, named after
    it, in place of the one alarm that read them all."""
    p = _stack("pl16")

    def check(_: list[Any]) -> None:
        names = {inputs["name"] for _n, inputs in registered(ALARM, "pl16-pipeline")}
        assert "pl16-pipeline-bedrock-spend-day" not in names
        expected = [
            # Tokens in and tokens out of every model in the catalog, the questions-only one
            # too: by profile ID, with no tenant, role or function in the dimensions.
            (
                "example-small-1-0",
                SMALL,
                "FILL(tokens_in_0, 0) * 1.10 + FILL(tokens_out_0, 0) * 5.50",
            ),
            ("example-large", LARGE, "FILL(tokens_in_0, 0) * 3.30 + FILL(tokens_out_0, 0) * 16.50"),
            (
                "example-answers",
                ANSWERS,
                "FILL(tokens_in_0, 0) * 5.50 + FILL(tokens_out_0, 0) * 27.50",
            ),
            # Stage 4a: the embedding model's tokens in, under its model ID.
            ("example-embeddings", EMBEDDING_MODEL_ID, "FILL(tokens_in_embedding, 0) * 0.02"),
        ]
        for slug, called_as, priced in expected:
            alarm = _one(ALARM, f"pl16-pipeline-bedrock-spend-day-{slug}-alarm")
            assert alarm["name"] == f"pl16-pipeline-bedrock-spend-day-{slug}"
            queries = alarm["metricQueries"]
            metrics = [q for q in queries if q.get("metric")]
            if called_as == EMBEDDING_MODEL_ID:
                wanted = [("tokens_in_embedding", "InputTokenCount", {"ModelId": called_as})]
            else:
                wanted = [
                    (f"tokens_{way}_0", f"{name}TokenCount", {"ModelId": called_as})
                    for way, name in (("in", "Input"), ("out", "Output"))
                ]
            assert [
                (q["id"], q["metric"]["metricName"], q["metric"]["dimensions"]) for q in metrics
            ] == wanted
            for query in metrics:
                assert query["metric"]["namespace"] == "AWS/Bedrock"
                assert (query["metric"]["stat"], query["metric"]["period"]) == ("Sum", 86400)
                assert query["returnData"] is False
            [spend] = [q for q in queries if q.get("expression")]
            assert spend["returnData"] is True
            # Dollars: each count times its price for a million tokens. A model nobody
            # called has no data point, and counts as nothing.
            assert spend["expression"] == f"({priced}) / 1000000"
            assert alarm["threshold"] == 20
            assert alarm["comparisonOperator"] == "GreaterThanThreshold"
            assert alarm["evaluationPeriods"] == 1
            assert alarm["treatMissingData"] == "notBreaching"
            assert alarm["alarmActions"] == [TOPIC]
            # An alert only: it has no other action.
            assert not alarm.get("okActions") and not alarm.get("insufficientDataActions")
        # Every term the one alarm priced is priced by exactly one alarm now.
        assert len({slug for slug, _c, _p in expected}) == 4
        assert {n for n in names if "-bedrock-spend-day-" in n} == {
            f"pl16-pipeline-bedrock-spend-day-{slug}" for slug, _c, _p in expected
        }

    return _ready(p).apply(check)


def test_the_spend_expression_gives_dollars() -> None:
    """A million tokens in and a million out of one model cost its two prices."""
    metrics, expression = pipeline.bedrock_spend_metrics(CATALOG[:1])
    assert metrics == [
        ("tokens_in_0", "InputTokenCount", SMALL),
        ("tokens_out_0", "OutputTokenCount", SMALL),
    ]
    for name, _metric, _profile in metrics:
        expression = expression.replace(f"FILL({name}, 0)", "1000000")
    assert expression == "(1000000 * 1.10 + 1000000 * 5.50) / 1000000"


def test_the_catalog_and_the_spend_alarm_come_from_stack_config_only() -> None:
    from assay_infra.config import build_models

    def entry(profile: str, **changes: object) -> dict[str, object]:
        return {
            "name": "A model",
            "profileId": profile,
            "jobs": ["ingest", "query"],
            "priceIn": "1.10",
            "priceOut": "5.50",
            # The catalog deploy: every entry says whether its tool is strict.
            "strictTools": True,
            **changes,
        }

    catalog = [entry(SMALL), entry(ANSWERS, jobs=["query"], name="A model for answers")]
    models = build_models(catalog, SMALL, ANSWERS, "20")
    assert models.bedrock_daily_spend_alarm == "20"
    assert models.ingest_profiles == (SMALL,)
    assert [(m.profile_id, m.jobs, m.price_in, m.price_out) for m in models.catalog] == [
        (SMALL, ("ingest", "query"), "1.10", "5.50"),
        (ANSWERS, ("query",), "1.10", "5.50"),
    ]
    for arguments, message in (
        (([entry(SMALL, jobs=[])], SMALL, SMALL, "20"), "jobs"),
        (([entry(SMALL, jobs=["ingest", "embed"])], SMALL, SMALL, "20"), "jobs"),
        (([entry(SMALL, jobs="ingest")], SMALL, SMALL, "20"), "jobs"),
        (([entry(SMALL, jobs=["ingest", "ingest"])], SMALL, SMALL, "20"), "jobs"),
        (([entry(SMALL, priceIn="cheap")], SMALL, SMALL, "20"), "priceIn"),
        (([entry(SMALL, priceOut="-1")], SMALL, SMALL, "20"), "priceOut"),
        (([entry(SMALL, priceOut="NaN")], SMALL, SMALL, "20"), "priceOut"),
        # The default ingest model must be an ingest model.
        ((catalog, ANSWERS, ANSWERS, "20"), "defaultIngestModel"),
        # The alarm: a number of dollars, in range, with every price set.
        ((catalog, SMALL, ANSWERS, ""), "bedrockDailySpendAlarm must be a number"),
        ((catalog, SMALL, ANSWERS, "twenty"), "bedrockDailySpendAlarm must be a number"),
        ((catalog, SMALL, ANSWERS, "0"), "bedrockDailySpendAlarm must be between"),
        ((catalog, SMALL, ANSWERS, "-5"), "bedrockDailySpendAlarm must be between"),
        ((catalog, SMALL, ANSWERS, "NaN"), "bedrockDailySpendAlarm must be between"),
        ((catalog, SMALL, ANSWERS, "1000000"), "bedrockDailySpendAlarm must be between"),
        (([entry(SMALL, priceIn="")], SMALL, SMALL, "20"), "needs the priceIn and priceOut"),
        (([entry(SMALL, priceOut=None)], SMALL, SMALL, "20"), "needs the priceIn and priceOut"),
    ):
        with pytest.raises(ValueError, match=message):
            build_models(*arguments)
    # The alarms do not limit the catalog (the catalog deploy): each model has its own. Six
    # models, where the one alarm that read them all had room for five.
    six = [entry(f"us.example.model-{n}", name=f"Model {n}") for n in range(6)]
    assert len(build_models(six, "us.example.model-0", "us.example.model-0", "20").catalog) == 6
    # Blank prices are still accepted where no alarm is asked for (scripts/seed.py refuses
    # to load such a catalog).
    assert build_models([entry(SMALL, priceIn="")], SMALL, SMALL).catalog[0].price_in == ""

    config = (REPO_ROOT / "infra" / "assay_infra" / "config.py").read_text(encoding="utf-8")
    assert 'conf.require("bedrockDailySpendAlarm")' in config
    stack = (REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8")
    assert 'assay-platform:bedrockDailySpendAlarm: "20"' in stack
    for path in (REPO_ROOT / "infra").rglob("*.py"):
        if "__pycache__" not in path.parts:
            assert "bedrock_daily_spend_alarm=20" not in path.read_text(encoding="utf-8")


def test_the_database_logs_errors_without_their_detail() -> None:
    """Owner, 2026-11-29: `log_error_verbosity` is `terse`, so the cluster's log, which is
    exported to CloudWatch, keeps no DETAIL or CONTEXT line of an error."""
    source = (REPO_ROOT / "infra" / "assay_infra" / "database.py").read_text(encoding="utf-8")
    from assay_infra import database

    assert (database.LOG_ERROR_VERBOSITY, database.TERSE) == ("log_error_verbosity", "terse")
    assert 'name=LOG_ERROR_VERBOSITY, value=TERSE, apply_method="immediate"' in source


@pulumi.runtime.test
def test_the_sweeper_runs_every_five_minutes() -> Any:
    p = _stack("pl8")

    def check(_: list[Any]) -> None:
        schedule = _one("aws:scheduler/schedule:Schedule", "pl8-pipeline-sweep")
        assert schedule["scheduleExpression"] == "rate(5 minutes)"
        assert schedule["target"]["arn"].endswith("pl8-pipeline-sweeper-fn")
        policy = json.loads(
            _one("aws:iam/rolePolicy:RolePolicy", "pl8-pipeline-sweep-schedule-policy")["policy"]
        )
        assert _actions(policy) == {"lambda:InvokeFunction"}

    return _ready(p).apply(check)


@pulumi.runtime.test
def test_api_task_role_keeps_its_name_description_and_trust() -> Any:
    """Condition (h): the role moved out of ApiService, with an alias to its old parent, so
    the preview shows no replacement. Its name, description and trust policy are as before;
    the preview against the real stack is the proof."""
    role = api_task_role("pl9-api", account_id=ACCOUNT_ID, region=REGION)
    assert isinstance(role, aws.iam.Role)

    def check(_: Any) -> None:
        [inputs] = [i for n, i in registered("aws:iam/role:Role") if n == "pl9-api-task-role"]
        assert inputs["description"] == (
            "API task: database sign-in, Cognito admin calls, tenant provisioning"
        )
        trust = json.loads(inputs["assumeRolePolicy"])
        assert trust["Statement"][0]["Principal"] == {"Service": "ecs-tasks.amazonaws.com"}

    return after_settled(role.id).apply(check)


# --- Endpoint policies (pure) -----------------------------------------------------------------


def test_the_sqs_endpoint_names_every_queue_and_sender() -> None:
    policy = json.loads(
        sqs_endpoint_policy(
            queue="arn:auth",
            trigger_role="arn:trigger",
            grants=[
                ("PipelineQueuesIngestJobs", "arn:ingest", ["arn:scan", "arn:api", "arn:sweeper"])
            ],
        )
    )
    by_sid = {s["Sid"]: s for s in policy["Statement"]}
    assert set(by_sid) == {"TriggerQueuesAuthEvents", "PipelineQueuesIngestJobs"}
    ingest = by_sid["PipelineQueuesIngestJobs"]
    assert ingest["Resource"] == "arn:ingest" and ingest["Action"] == ["sqs:SendMessage"]
    assert ingest["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": ["arn:api", "arn:scan", "arn:sweeper"]}
    }
    # Unchanged from build step 5: one sender, written as a string.
    assert by_sid["TriggerQueuesAuthEvents"]["Condition"] == {
        "ArnEquals": {"aws:PrincipalArn": "arn:trigger"}
    }


def test_the_states_endpoint_lets_only_the_starter_start_the_pipeline() -> None:
    policy = json.loads(
        states_endpoint_policy(
            state_machine="arn:provision",
            callers=["arn:api", "arn:seed"],
            pipeline_state_machine="arn:pipeline",
            pipeline_callers=["arn:starter"],
        )
    )
    first, second = policy["Statement"]
    assert first["Sid"] == "StartTenantProvisioning" and first["Resource"] == "arn:provision"
    assert second == {
        "Sid": "StartDocumentIngestion",
        "Effect": "Allow",
        "Principal": "*",
        "Action": "states:StartExecution",
        "Resource": "arn:pipeline",
        "Condition": {"ArnEquals": {"aws:PrincipalArn": "arn:starter"}},
    }
