"""The infrastructure of temporary packages, slice 2 (owner, 2026-12-27): the function that
records scan verdicts for cases buckets, with a role of its own; who may ask the storage
service for a package's two kinds of session; and the second role that may publish a
security notice.

Each of these is a widening, listed for the owner's decision with the change.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pulumi

from assay_infra import alerts, pipeline
from assay_infra.network import Network
from tests.unit.conftest import ACCOUNT_ID, REGION, after_settled, registered
from tests.unit.test_infra_data import NET
from tests.unit.test_infra_pipeline import (
    ALARM,
    FORBIDDEN_SERVICES,
    NOTICES,
    NOTICES_KEY,
    REPO_ROOT,
    ROLE,
    ROLE_POLICY,
    _actions,
    _one,
    _policy,
    _ready,
    _stack,
)

MAIN = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")


def role_policy(function: str, **changes: str) -> dict[str, Any]:
    values = {
        "log_group": "arn:log",
        "db_user": "arn:db/app_tenant",
        "ingest_queue": "arn:ingest",
        "scan_dlq": "arn:scan-dlq",
        "state_machine": "arn:sm",
        "security_topic": NOTICES,
        "notices_key": NOTICES_KEY,
        "region": REGION,
        "cases_dlq": "arn:cases-dlq",
        **changes,
    }
    document: dict[str, Any] = json.loads(pipeline.function_role_policy(function, **values))
    return document


# --- The function's own role ---------------------------------------------------------------------


def test_the_cases_functions_role_has_exactly_these_statements() -> None:
    policy = role_policy("cases")
    assert [s["Sid"] for s in policy["Statement"]][-3:] == [
        "FailedEventsToTheDeadLetterQueue",
        "PublishSecurityNotices",
        "NoticeKeyThroughSnsOnly",
    ]
    # Before those three: its log group, a network interface in the VPC, the database, and
    # since 2026-12-28 the ingest queue, for the read of a package that is ready.
    assert len(policy["Statement"]) == 7
    by_sid = {s["Sid"]: s for s in policy["Statement"]}
    # Its own dead-letter queue, and no other queue: not the scan function's, not ingest.
    assert by_sid["FailedEventsToTheDeadLetterQueue"]["Resource"] == "arn:cases-dlq"
    text = json.dumps(policy)
    assert "arn:scan-dlq" not in text and "arn:sm" not in text
    assert by_sid["QueueIngestJobs"] == {
        "Sid": "QueueIngestJobs",
        "Effect": "Allow",
        "Action": ["sqs:SendMessage"],
        "Resource": "arn:ingest",
    }
    others = [s for s in policy["Statement"] if s["Sid"] != "QueueIngestJobs"]
    assert "arn:ingest" not in json.dumps(others)
    assert by_sid["PublishSecurityNotices"] == {
        "Sid": "PublishSecurityNotices",
        "Effect": "Allow",
        "Action": "sns:Publish",
        "Resource": NOTICES,
    }
    assert by_sid["NoticeKeyThroughSnsOnly"]["Condition"] == {
        "StringEquals": {"kms:ViaService": f"sns.{REGION}.amazonaws.com"}
    }
    # It signs in to the database as the tenant role, as every pipeline function does.
    db = next(s for s in policy["Statement"] if s["Action"] == "rds-db:connect")
    assert db["Resource"] == "arn:db/app_tenant"
    # No storage, key or AI action of its own (the notice key, through SNS, set aside): a
    # package's files are reached only with the storage service's session.
    rest = {
        **policy,
        "Statement": [s for s in policy["Statement"] if s is not by_sid["NoticeKeyThroughSnsOnly"]],
    }
    actions = _actions(rest)
    for forbidden in FORBIDDEN_SERVICES:
        assert not any(a.startswith(forbidden) for a in actions), forbidden
    assert "states:StartExecution" not in actions and "sqs:ReceiveMessage" not in actions


def test_the_scan_functions_role_is_as_it_was() -> None:
    """The cases function's queue is its own argument: the scan function's policy does not
    change by a character, with or without it."""
    assert role_policy("scan") == role_policy("scan", cases_dlq="")
    scan = role_policy("scan")
    assert "arn:cases-dlq" not in json.dumps(scan)
    failed = next(s for s in scan["Statement"] if s["Sid"] == "FailedEventsToTheDeadLetterQueue")
    assert failed["Resource"] == "arn:scan-dlq"
    for function in ("steps", "starter", "sweeper"):
        text = json.dumps(role_policy(function))
        assert "sns:" not in text and "kms:" not in text and "arn:cases-dlq" not in text


# --- Which events reach it -----------------------------------------------------------------------


def test_cases_results_and_archive_results_never_reach_the_same_function() -> None:
    cases = json.loads(pipeline.cases_event_pattern("assay-dev"))
    scan = json.loads(pipeline.scan_event_pattern("assay-dev"))
    assert cases == {
        "source": ["aws.guardduty"],
        "detail-type": ["GuardDuty Malware Protection Object Scan Result"],
        "detail": {"s3ObjectDetails": {"bucketName": [{"prefix": "assay-dev-c-"}]}},
    }
    assert scan["detail"] == {"s3ObjectDetails": {"bucketName": [{"prefix": "assay-dev-t-"}]}}
    [c] = cases["detail"]["s3ObjectDetails"]["bucketName"]
    [t] = scan["detail"]["s3ObjectDetails"]["bucketName"]
    # Neither prefix begins the other: no bucket's result matches both rules.
    assert not c["prefix"].startswith(t["prefix"]) and not t["prefix"].startswith(c["prefix"])


@pulumi.runtime.test
def test_the_cases_function_has_its_own_rule_queue_and_alarms_and_is_not_capped() -> Any:
    p = _stack("pk1", scan_reserved=50)

    def check(_: list[Any]) -> None:
        rule = _one("aws:cloudwatch/eventRule:EventRule", "pk1-pipeline-cases-results")
        assert json.loads(rule["eventPattern"]) == json.loads(pipeline.cases_event_pattern("pk1"))
        target = _one("aws:cloudwatch/eventTarget:EventTarget", "pk1-pipeline-cases-target")
        assert target["deadLetterConfig"]["arn"].endswith("pk1-pipeline-cases-dlq")
        assert target["arn"].endswith("pk1-pipeline-cases") or "cases" in target["arn"]
        retries = _one(
            "aws:lambda/functionEventInvokeConfig:FunctionEventInvokeConfig",
            "pk1-pipeline-cases-retries",
        )
        assert retries["destinationConfig"]["onFailure"]["destination"].endswith(
            "pk1-pipeline-cases-dlq"
        )
        dlq = _policy("aws:sqs/queuePolicy:QueuePolicy", "pk1-pipeline-cases-dlq-policy")
        allow, tls = dlq["Statement"]
        assert allow["Principal"] == {"Service": "events.amazonaws.com"}
        # Only this rule's undelivered events, never the scan rule's.
        assert allow["Condition"]["ArnEquals"]["aws:SourceArn"].endswith("cases-results")
        assert tls["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
        queue = _one("aws:sqs/queue:Queue", "pk1-pipeline-cases-dlq")
        assert queue["sqsManagedSseEnabled"] is True
        # The scan function's rule still goes to the scan function and its own queue.
        scan_target = _one("aws:cloudwatch/eventTarget:EventTarget", "pk1-pipeline-scan-target")
        assert scan_target["deadLetterConfig"]["arn"].endswith("pk1-pipeline-scan-dlq")
        assert scan_target["arn"] != target["arn"]

        fn = _one("aws:lambda/function:Function", "pk1-pipeline-cases-fn")
        assert fn["imageConfig"]["commands"] == ["assay_workers.cases.handler"]
        assert fn["environment"]["variables"]["SECURITY_TOPIC_ARN"] == NOTICES
        # Only the scan function is capped (owner, 2026-11-25): this one is not.
        assert fn.get("reservedConcurrentExecutions", -1) == -1
        role = _policy(ROLE_POLICY, "pk1-pipeline-cases-policy")
        failed = next(
            s for s in role["Statement"] if s["Sid"] == "FailedEventsToTheDeadLetterQueue"
        )
        assert failed["Resource"].endswith("pk1-pipeline-cases-dlq")

        alarms = {name for name, _ in registered(ALARM, "pk1-")}
        assert {
            "pk1-pipeline-cases-errors-alarm",
            "pk1-pipeline-cases-failed-alarm",
            "pk1-pipeline-cases-dlq-depth-alarm",
        } <= alarms

    return after_settled(
        _ready(p),
        p.cases_rule.id,
        p.cases_target.id,
        p.cases_retries.id,
        p.cases_dlq_policy.id,
    ).apply(check)


# --- Who may publish a security notice -----------------------------------------------------------


def test_a_second_role_may_publish_security_notices_and_no_third() -> None:
    scan = f"{ROLE}/assay-dev-pipeline-scan-role"
    cases = f"{ROLE}/assay-dev-pipeline-cases-role"
    topic = json.loads(alerts.security_topic_policy(topic=NOTICES, publisher=scan, also=[cases]))
    only, tls = topic["Statement"]
    assert only["Effect"] == "Deny" and only["Action"] == "sns:Publish"
    assert only["Condition"] == {"ArnNotEquals": {"aws:PrincipalArn": sorted([scan, cases])}}
    assert all(s["Effect"] == "Deny" for s in topic["Statement"])
    assert tls["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}

    endpoint = json.loads(alerts.sns_endpoint_policy(topic=NOTICES, publisher=scan, also=[cases]))
    [allow] = endpoint["Statement"]
    assert (allow["Action"], allow["Resource"]) == ("sns:Publish", NOTICES)
    assert allow["Condition"] == {"ArnEquals": {"aws:PrincipalArn": sorted([scan, cases])}}

    # With no second role each policy is written exactly as it was before.
    for build in (alerts.security_topic_policy, alerts.sns_endpoint_policy):
        assert build(topic=NOTICES, publisher=scan, also=[]) == build(topic=NOTICES, publisher=scan)
        assert f'"aws:PrincipalArn":"{scan}"' in build(topic=NOTICES, publisher=scan).replace(
            ": ", ":"
        )


@pulumi.runtime.test
def test_the_deployed_topic_and_endpoint_admit_the_two_roles() -> Any:
    network = Network("pk2", cfg=NET, region=REGION, account_id=ACCOUNT_ID)
    roles = pipeline.pipeline_roles("pk2-pipeline", ACCOUNT_ID, REGION)
    notices = alerts.SecurityNotices(
        "pk2-notices",
        email="",
        key_id="key-id",
        publisher_role_arn=roles.scan.arn,
        also_publisher_role_arns=[roles.cases.arn],
        sns_endpoint_id=network.interface_endpoints["sns"].id,
    )

    def check(_: list[Any]) -> None:
        topic = _policy("aws:sns/topicPolicy:TopicPolicy", "pk2-notices-topic-policy")
        admitted = topic["Statement"][0]["Condition"]["ArnNotEquals"]["aws:PrincipalArn"]
        assert sorted(admitted) == [
            f"{ROLE}/pk2-pipeline-cases-role-a1b2c3d",
            f"{ROLE}/pk2-pipeline-scan-role-a1b2c3d",
        ]
        endpoint = _policy(
            "aws:ec2/vpcEndpointPolicy:VpcEndpointPolicy", "pk2-notices-sns-endpoint-policy"
        )
        [allow] = endpoint["Statement"]
        assert sorted(allow["Condition"]["ArnEquals"]["aws:PrincipalArn"]) == sorted(admitted)

    return after_settled(notices.topic.arn, notices.policy.id, notices.endpoint_policy.id).apply(
        check
    )


def test_the_program_names_the_cases_role_as_the_one_more_publisher() -> None:
    assert MAIN.count("also_publisher_role_arns=[pipeline_role.cases.arn],") == 1
    assert MAIN.count("also_publisher_role_arns") == 1


# --- Who may ask the storage service for a package's sessions ------------------------------------


def callers() -> dict[str, tuple[str, ...]]:
    """Each storage caller's accesses, read from the program's own text."""
    block = MAIN[
        MAIN.index("tss_callers: dict[str, TssCaller] = {") : MAIN.index("isolation_name =")
    ]
    block = re.sub(r"#[^\n]*", "", block)
    block = block.replace("*PIPELINE_ACCESS", '"pipeline"').replace(
        "PIPELINE_ACCESS", '("pipeline",)'
    )
    found = re.findall(
        r'("api"|[A-Z_]+_SERVICE):\s*TssCaller\(\s*role=[\w.]+,\s*access=(\([^)]*\))', block
    )
    return {name.strip('"'): tuple(re.findall(r'"(\w+)"', access)) for name, access in found}


def test_each_caller_may_ask_for_exactly_these_sessions() -> None:
    assert callers() == {
        # Head 46: and the three sessions for what the platform made from a package.
        "api": (
            "read",
            "upload",
            "chat",
            "case_upload",
            "case_text_read",
            "case_commentary",
            "case_summary",
        ),
        "SCAN_SERVICE": ("pipeline",),
        "STEPS_SERVICE": ("pipeline",),
        # Head 41: each also removes what was read from a package, with a session of its own.
        # Head 49: and a draft's commentary or summary past its period, each kind its own.
        "SWEEPER_SERVICE": (
            "pipeline",
            "vector_cleanup",
            "case_remove",
            "case_text_remove",
            "case_commentary_remove",
            "case_summary_remove",
        ),
        "CASES_SERVICE": ("case_remove", "case_text_remove"),
        "WORKER_SERVICE": ("worker",),
    }


def test_no_caller_both_writes_and_removes_a_packages_files() -> None:
    """The API writes a package's files and can remove none; the two functions that remove
    them can write none. Only the isolation runner holds both, for the two test tenants."""
    for name, access in callers().items():
        assert not {"case_upload", "case_remove"} <= set(access), name
    # The worker task reaches no package yet: reading one is a later slice's widening.
    assert "case_upload" not in MAIN[MAIN.index("WORKER_SERVICE: TssCaller") :].split(")")[0]
    assert pipeline.CASES_SERVICE == "cases"
    assert set(pipeline.FUNCTIONS) == {"scan", "starter", "steps", "sweeper", "cases"}
