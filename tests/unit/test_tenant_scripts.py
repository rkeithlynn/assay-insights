"""scripts/add_tenant.py and scripts/run_isolation.py: the parts that need no AWS."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from assay_tss.provision.task import ProvisionRequest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
TENANT = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
OPERATOR = "arn:aws:sts::000000000000:assumed-role/Admin/someone"


def load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


add_tenant = load("add_tenant")
run_isolation = load("run_isolation")


def test_execution_names_identify_the_tenant_and_fit_the_limit() -> None:
    name = add_tenant.execution_name(TENANT, dt.datetime(2026, 11, 23, 16, 5, 9, tzinfo=dt.UTC))
    assert name == f"t-{TENANT}-20261123160509"
    assert name.startswith(add_tenant.execution_prefix(TENANT))
    assert len(name) <= 80  # Step Functions' limit


def test_new_request_is_what_the_provisioning_task_accepts() -> None:
    request = add_tenant.new_request(
        tenant_id=TENANT,
        name="Isolation Test A",
        admin_name="Ada Admin",
        admin_email="ada@example.test",
        principal=OPERATOR,
    )
    parsed = ProvisionRequest.model_validate(request)
    assert parsed.tenant_id == TENANT
    assert parsed.retry is False
    assert (parsed.actor.role, parsed.actor.principal) == ("operator", OPERATOR)
    assert parsed.first_admin.email == "ada@example.test"


def test_retry_reuses_the_last_request_and_records_who_retried() -> None:
    first = add_tenant.new_request(
        tenant_id=TENANT,
        name="Isolation Test A",
        admin_name="Ada Admin",
        admin_email="ada@example.test",
        principal="arn:aws:sts::000000000000:assumed-role/Admin/first-operator",
    )
    again = add_tenant.retry_request(first, OPERATOR)
    parsed = ProvisionRequest.model_validate(again)
    assert parsed.retry is True
    assert parsed.actor.principal == OPERATOR
    assert (parsed.tenant_id, parsed.name, parsed.first_admin) == (
        TENANT,
        "Isolation Test A",
        ProvisionRequest.model_validate(first).first_admin,
    )
    assert first["retry"] is False  # the original is not changed


def test_isolation_tenants_come_as_two_different_ids() -> None:
    other = uuid.uuid4()
    assert run_isolation.parse_tenants(f" {TENANT} , {other} ") == (TENANT, other)
    for bad in (str(TENANT), f"{TENANT},{TENANT}", f"{TENANT},{other},{uuid.uuid4()}", ""):
        with pytest.raises(ValueError, match="tenant ID"):
            run_isolation.parse_tenants(bad)


def test_isolation_report_passes_only_when_the_runner_says_ok(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = {
        "ok": False,
        "passed": 1,
        "failed": 1,
        "skipped": 0,
        "tests": [
            {"test": "test_a", "outcome": "passed", "detail": ""},
            {"test": "test_b", "outcome": "failed", "detail": "expected access denied"},
        ],
    }
    assert run_isolation.report(result) is False
    printed = capsys.readouterr().out
    assert "PASS  test_a" in printed and "FAIL  test_b" in printed
    assert "expected access denied" in printed
    assert "1 passed, 1 failed, 0 skipped" in printed
    assert run_isolation.report({"ok": True, "passed": 2, "tests": []}) is True


# --- The provisioning role's probe, as run_isolation.py starts and reads it ------------------


def probe_line(check: str, *, ok: bool, outcome: str = "denied") -> str:
    return json.dumps(
        {
            "time": "2026-11-23T23:00:00+00:00",
            "level": "INFO",
            "message": "probe",
            "check": check,
            "tenant_id": str(TENANT),
            "expected": "denied",
            "outcome": outcome,
            "ok": ok,
        }
    )


def test_probe_task_is_started_with_the_probe_command_and_both_tenants() -> None:
    other = uuid.uuid4()
    overrides = run_isolation.probe_overrides((TENANT, other))
    [container] = overrides["containerOverrides"]
    assert container["name"] == "provision"
    assert container["environment"] == [
        {"name": "PROVISION_COMMAND", "value": "probe"},
        {"name": "PROBE_TENANTS", "value": f"{TENANT},{other}"},
    ]


def test_probe_results_are_read_from_the_tasks_log_lines() -> None:
    messages = [
        "not json",
        json.dumps({"message": "probe finished", "checks": 2, "failed": 0}),
        probe_line("read an object", ok=True),
        probe_line("list vectors", ok=False, outcome="allowed"),
    ]
    checks = run_isolation.probe_checks(messages)
    assert [c["check"] for c in checks] == ["read an object", "list vectors"]


def test_probe_report_passes_only_with_results_all_ok_and_exit_code_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = run_isolation.probe_checks([probe_line("read an object", ok=True)])
    bad = run_isolation.probe_checks(
        [
            probe_line("read an object", ok=True),
            probe_line("list vectors", ok=False, outcome="allowed"),
        ]
    )
    assert run_isolation.report_probe(good, 0) is True
    assert run_isolation.report_probe(bad, 1) is False
    printed = capsys.readouterr().out
    assert "FAIL  provisioning role, tenant aaaaaaaa: list vectors" in printed
    assert "(expected denied, was allowed)" in printed
    # No results is never a pass, and neither is a task that failed for another reason.
    assert run_isolation.report_probe([], 0) is False
    assert run_isolation.report_probe(good, 1) is False
    assert run_isolation.report_probe(good, None) is False


def cases_line(outcome: str, *, expected: str = "versioning:never_enabled") -> str:
    return json.dumps(
        {
            "message": "probe",
            "check": "cases bucket: versioning was never on",
            "tenant_id": str(TENANT),
            "expected": expected,
            "outcome": outcome,
            "ok": outcome == expected,
        }
    )


@pytest.mark.parametrize("outcome", ["error:NoSuchBucket", "denied"])
def test_a_cases_bucket_that_did_not_answer_is_said_with_what_to_do(
    capsys: pytest.CaptureFixture[str], outcome: str
) -> None:
    """Since 2026-12-27 each tenant has a cases bucket, made when its stack is next run. Its
    settings are read by the provisioning role's probe alone. A bucket that is not there
    answers that it does not exist, or (through the VPC's S3 endpoint) a refusal: either
    way the report says what to run."""
    checks = run_isolation.probe_checks(
        [probe_line("read an object", ok=True), cases_line(outcome)]
    )
    assert run_isolation.report_probe(checks, 1) is False
    printed = capsys.readouterr().out
    assert run_isolation.NO_CASES_BUCKET_YET in printed
    assert "uv run scripts/update_tenants.py --preview" in printed


def test_the_line_about_a_cases_bucket_is_said_only_for_that(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for lines in (
        # Another check that failed.
        [probe_line("list vectors", ok=False, outcome="allowed")],
        # A cases bucket that answered, with a setting that is not as written.
        [cases_line("versioning:enabled")],
        # A cases check that expects a refusal and was allowed.
        [
            json.dumps(
                {
                    "message": "probe",
                    "check": "cases bucket: write an object",
                    "tenant_id": str(TENANT),
                    "expected": "denied",
                    "outcome": "allowed",
                    "ok": False,
                }
            )
        ],
        # The archive bucket's own check, refused.
        [
            json.dumps(
                {
                    "message": "probe",
                    "check": "archive bucket: has no lifecycle rule",
                    "tenant_id": str(TENANT),
                    "expected": "lifecycle:none",
                    "outcome": "denied",
                    "ok": False,
                }
            )
        ],
    ):
        assert run_isolation.report_probe(run_isolation.probe_checks(lines), 1) is False
        assert run_isolation.NO_CASES_BUCKET_YET not in capsys.readouterr().out
    # Everything passed: nothing is said.
    passed = run_isolation.probe_checks([cases_line("versioning:never_enabled")])
    assert run_isolation.report_probe(passed, 0) is True
    assert run_isolation.NO_CASES_BUCKET_YET not in capsys.readouterr().out


# --- The worker task's probe, as run_isolation.py starts and reads it ------------------------


def worker_line(check: str, *, ok: bool, outcome: str = "denied") -> str:
    return json.dumps(
        {
            "level": "INFO",
            "message": "probe",
            "check": check,
            "expected": "denied",
            "outcome": outcome,
            "ok": ok,
        }
    )


def test_worker_probe_is_started_with_the_probe_command_and_its_cases() -> None:
    cases = {"own": {"document_id": str(TENANT), "attempt": 1, "token": "t" * 43}}
    [container] = run_isolation.worker_overrides(cases)["containerOverrides"]
    assert container["name"] == "worker"
    assert container["environment"][0] == {"name": "WORKER_COMMAND", "value": "probe"}
    assert container["environment"][1]["name"] == "PROBE_CASES"
    assert json.loads(container["environment"][1]["value"]) == cases


def test_worker_probe_lines_carry_checks_and_the_ready_signal() -> None:
    ready = json.dumps({"message": "probe", "signal": "ready_for_end", "document_id": "d"})
    messages = [
        "not json",
        json.dumps({"message": "worker finished"}),
        worker_line("storage: the other tenant's document", ok=True),
        ready,
    ]
    entries = run_isolation.worker_entries(messages)
    assert len(entries) == 2
    assert any(e.get("signal") == run_isolation.WORKER_READY_FOR_END for e in entries)
    # The signal is the probe's own word for it.
    from assay_workers.worker import probe

    assert run_isolation.WORKER_READY_FOR_END == probe.READY_FOR_END
    assert run_isolation.WORKER_CONTAINER == "worker"


def test_worker_probe_report_passes_only_with_results_all_ok_and_exit_code_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ready = json.dumps({"message": "probe", "signal": "ready_for_end"})
    good = run_isolation.worker_entries([worker_line("a check", ok=True), ready])
    bad = run_isolation.worker_entries(
        [worker_line("a check", ok=True), worker_line("storage: x", ok=False, outcome="allowed")]
    )
    assert run_isolation.report_worker_probe(good, 0) is True
    assert run_isolation.report_worker_probe(bad, 1) is False
    assert run_isolation.report_worker_probe(good, 1) is False
    printed = capsys.readouterr().out
    assert "FAIL  worker task: storage: x (expected denied, was allowed)" in printed
    # No results is never a pass: a task that never ran proves nothing.
    assert run_isolation.report_worker_probe([], 0) is False
    assert run_isolation.report_worker_probe(run_isolation.worker_entries([ready]), 0) is False


# --- The fixed prompt's marker (stage 3a) --------------------------------------------------------


class FakeLogs:
    """CloudWatch Logs, as the marker search uses it: groups, and the lines in each."""

    def __init__(self, groups: dict[str, list[tuple[int, str]]]) -> None:
        self.groups = groups
        self.searched: list[tuple[str, int, str]] = []

    def get_paginator(self, operation: str) -> FakeLogs:
        self.operation = operation
        return self

    def paginate(self, **arguments: object) -> list[dict[str, object]]:
        if self.operation == "describe_log_groups":
            names = sorted(self.groups)
            # Two pages: the search must read them all.
            return [
                {"logGroups": [{"logGroupName": n} for n in names[:2]]},
                {"logGroups": [{"logGroupName": n} for n in names[2:]]},
            ]
        group, since, pattern = (
            str(arguments["logGroupName"]),
            int(str(arguments["startTime"])),
            str(arguments["filterPattern"]),
        )
        self.searched.append((group, since, pattern))
        term = pattern.strip('"')
        events = [{"message": m} for at, m in self.groups[group] if at >= since and term in m]
        return [{"events": []}, {"events": events}]


def test_the_marker_is_32_hexadecimal_characters_and_new_each_run() -> None:
    from assay_workers.worker import probe

    first, second = run_isolation.new_marker(), run_isolation.new_marker()
    assert first != second
    # What the probe accepts as a marker, and nothing else goes into its prompt.
    assert probe.MARKER.fullmatch(first) and probe.MARKER.fullmatch(second)


def test_every_log_group_of_the_stack_is_searched_for_the_marker() -> None:
    marker = run_isolation.new_marker()
    logs = FakeLogs(
        {
            "/aws/lambda/assay-dev-pipeline-steps": [(2000, "probe finished")],
            "/aws/ecs/assay-dev-pipeline-worker": [(2000, '{"message": "probe", "ok": true}')],
            "/aws/rds/cluster/assay-dev-db/postgresql": [(2000, "ERROR: permission denied")],
            "aws-waf-logs-assay-dev-edge": [],
            # Another stack's, and the account's own: not this stack's to search.
            "/aws/lambda/assay-staging-tss": [(2000, marker)],
            "/aws/apigateway/welcome": [(2000, marker)],
        }
    )
    groups = run_isolation.stack_log_groups(logs, "assay-dev")
    assert groups == [
        "/aws/ecs/assay-dev-pipeline-worker",
        "/aws/lambda/assay-dev-pipeline-steps",
        "/aws/rds/cluster/assay-dev-db/postgresql",
        "aws-waf-logs-assay-dev-edge",
    ]
    assert run_isolation.groups_with_marker(logs, groups, marker, 1000) == []
    # Each group, since the run began, for the marker as a phrase.
    assert logs.searched == [(group, 1000, f'"{marker}"') for group in groups]
    assert run_isolation.report_marker(groups, []) is True


def test_a_marker_in_any_log_line_of_the_run_fails_the_search(
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = run_isolation.new_marker()
    logs = FakeLogs(
        {
            "/aws/ecs/assay-dev-pipeline-worker": [(2000, f'{{"prompt": "Marker: {marker}"}}')],
            "/aws/lambda/assay-dev-tss": [(500, marker)],
            "/aws/rds/cluster/assay-dev-db/postgresql": [(2000, "nothing")],
        }
    )
    groups = run_isolation.stack_log_groups(logs, "assay-dev")
    # The worker's line is found. The other group's is from before this run began (another
    # run's marker would be another marker anyway).
    found = run_isolation.groups_with_marker(logs, groups, marker, 1000)
    assert found == ["/aws/ecs/assay-dev-pipeline-worker"]
    assert run_isolation.report_marker(groups, found) is False
    assert "FAIL" in capsys.readouterr().out
    # A search that looked nowhere proves nothing, and does not pass.
    assert run_isolation.report_marker([], []) is False


def test_the_marker_reaches_the_task_and_never_the_lambda() -> None:
    source = (SCRIPTS / "run_isolation.py").read_text(encoding="utf-8")
    # Added to the cases after the Lambda has answered, and sent to no Lambda.
    fixture = source.index('{"action": "worker_fixture", **names}')
    added = source.index('cases["marker"] = marker')
    assert fixture < added
    assert source.count("marker") > 5
    for payload in source.split("invoke_runner(")[1:]:
        assert "marker" not in payload.split(")")[0]


# --- Endpoint policies take effect some minutes after they are set (2026-11-29) ------------------

IN_EFFECT, ALLOWED = "refused_by_endpoint_policy", "allowed"


class Endpoints:
    """The isolation Lambda's `endpoint_policies` action: each endpoint answers `allowed`
    until its policy has been set for long enough, on a clock the test moves."""

    def __init__(self, **in_effect_after: float | None) -> None:
        self.in_effect_after = in_effect_after
        self.now = 0.0
        self.asked: list[tuple[float, list[str]]] = []
        self.said: list[str] = []

    def ask(self, endpoints: list[str]) -> dict[str, str]:
        self.asked.append((self.now, list(endpoints)))
        answers = {}
        for endpoint in endpoints:
            after = self.in_effect_after[endpoint]
            answers[endpoint] = IN_EFFECT if after is not None and self.now >= after else ALLOWED
        return answers

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def wait(self, **limits: float) -> bool:
        return bool(
            run_isolation.wait_for_endpoint_policies(
                self.ask, clock=lambda: self.now, sleep=self.sleep, say=self.said.append, **limits
            )
        )


def test_policies_already_in_effect_cost_one_question_and_no_wait() -> None:
    endpoints = Endpoints(bedrock=0, s3vectors=0, textract=0)
    assert endpoints.wait() is True
    assert endpoints.asked == [(0.0, ["bedrock", "s3vectors", "textract"])]
    assert endpoints.now == 0.0
    assert endpoints.said == [
        "PASS  the bedrock endpoint's policy is in effect: refused at once",
        "PASS  the s3vectors endpoint's policy is in effect: refused at once",
        "PASS  the textract endpoint's policy is in effect: refused at once",
    ]


def test_a_policy_that_was_just_set_is_waited_for_and_the_wait_is_reported() -> None:
    """As on 2026-11-29: the Bedrock endpoint answered the isolation role for some minutes
    after its policy was set. The wait asks every 20 seconds, only of the endpoint that has
    not refused yet, and says how long it took and how many answered (billed) calls it made."""
    endpoints = Endpoints(bedrock=250, s3vectors=0, textract=0)
    assert endpoints.wait() is True
    # Textract and S3 Vectors refused at once and were not asked again; Bedrock was asked
    # until it refused.
    assert endpoints.asked[0] == (0.0, ["bedrock", "s3vectors", "textract"])
    assert all(asked == ["bedrock"] for _at, asked in endpoints.asked[1:])
    assert [at for at, _asked in endpoints.asked] == [float(n * 20) for n in range(14)]
    assert endpoints.said == [
        "PASS  the s3vectors endpoint's policy is in effect: refused at once",
        "PASS  the textract endpoint's policy is in effect: refused at once",
        "An endpoint policy is not in effect yet: bedrock (allowed). Asking again every "
        "20 seconds, for at most 15 min 0 s ...",
        "PASS  the bedrock endpoint's policy is in effect: refused after 4 min 20 s of waiting; "
        "13 of this run's calls through it were answered first, each one billed",
    ]


def test_a_refusal_that_has_not_appeared_by_the_limit_fails() -> None:
    """A policy that never refuses is a loosened policy, or none: the run must fail, not wait
    for ever and not pass."""
    endpoints = Endpoints(bedrock=None, s3vectors=0, textract=0)
    assert endpoints.wait() is False
    assert endpoints.now <= run_isolation.ENDPOINT_POLICY_LIMIT_SECONDS == 900
    assert endpoints.said[-1] == (
        "FAIL  the bedrock endpoint's policy did not refuse the isolation role within "
        "15 min 0 s (the last answer was allowed)"
    )
    # A shorter limit, as stated: one question at the start, and no more after it.
    short = Endpoints(bedrock=None, s3vectors=None, textract=None)
    assert short.wait(limit=30, interval=20) is False
    assert [at for at, _asked in short.asked] == [0.0, 20.0]
    assert len([line for line in short.said if line.startswith("FAIL")]) == 3


@pytest.mark.parametrize(
    "answer", ["refused:AccessDeniedException", "refused:ThrottlingException", "error:X", ""]
)
def test_only_the_endpoint_policys_own_refusal_counts(answer: str) -> None:
    """A refusal for another reason (the role's own policy not there yet, throttling), no
    answer, or an answer the Lambda did not give: none of them shows the endpoint policy in
    effect."""
    said: list[str] = []
    now = [0.0]

    def ask(endpoints: list[str]) -> dict[str, str]:
        # (The S3 Vectors endpoint, asked since stage 4a, refuses as Textract's does here.)
        return {
            "textract": IN_EFFECT,
            "s3vectors": IN_EFFECT,
            **({"bedrock": answer} if answer else {}),
        }

    def sleep(seconds: float) -> None:
        now[0] += seconds

    waited = run_isolation.wait_for_endpoint_policies(
        ask, clock=lambda: now[0], sleep=sleep, say=said.append, limit=60, interval=20
    )
    assert waited is False
    assert said[-1].endswith(f"(the last answer was {answer or 'no_answer'})")
    # Nothing was answered, so nothing is called billed.
    assert not [line for line in said if "billed" in line]


def test_nothing_else_runs_until_the_endpoint_policies_are_in_effect() -> None:
    source = (SCRIPTS / "run_isolation.py").read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    wait = main.index("run_endpoint_policies(session, args.stack)")
    # First, and a failure returns before any test, probe or task is started.
    for later in ("run_tests(", "run_probe(", "run_worker_probe(", "run_cognito_clients("):
        assert wait < main.index(later), later
    assert main.index("return 1", wait) < main.index("run_tests(")
    # The wake script runs the isolation suite through this script, so it waits too, and its
    # deployment check comes after.
    wake = (SCRIPTS / "dev_sleep.py").read_text(encoding="utf-8")
    assert 'WAKE_CHECKS = ("migrate.py", "run_isolation.py", "check_deployment.py")' in wake


def test_the_lambda_says_a_policy_is_in_effect_only_for_the_endpoints_own_refusal() -> None:
    from botocore.exceptions import ClientError, EndpointConnectionError

    from tests.isolation import endpoint_policies

    def refusing(code: str, message: str) -> None:
        raise ClientError({"Error": {"Code": code, "Message": message}}, "Converse")

    def unreachable() -> None:
        raise EndpointConnectionError(endpoint_url="https://bedrock-runtime")

    # AWS's own words, as CloudTrail kept them on 2026-11-29.
    by_endpoint = (
        "User: arn:aws:sts::000000000000:assumed-role/x/y is not authorized to perform: "
        "bedrock:InvokeModel on resource: arn:aws:bedrock:us-east-1:000000000000:"
        "inference-profile/us.example because no VPC endpoint policy allows the "
        "bedrock:InvokeModel action"
    )
    by_role = by_endpoint.replace("VPC endpoint policy", "identity-based policy")
    answer = endpoint_policies.answer
    assert answer(lambda: refusing("AccessDeniedException", by_endpoint)) == IN_EFFECT
    assert answer(lambda: refusing("AccessDeniedException", by_role)) == (
        "refused:AccessDeniedException"
    )
    assert answer(lambda: refusing("ThrottlingException", by_endpoint)) == (
        "refused:ThrottlingException"
    )
    assert answer(unreachable) == "error:EndpointConnectionError"
    assert answer(lambda: None) == ALLOWED
    assert (endpoint_policies.IN_EFFECT, endpoint_policies.ALLOWED) == (
        run_isolation.POLICY_IN_EFFECT,
        run_isolation.POLICY_NOT_IN_EFFECT,
    )
    assert tuple(sorted(endpoint_policies.ENDPOINTS)) == run_isolation.ENDPOINT_POLICIES
    with pytest.raises(ValueError, match="no such endpoint"):
        endpoint_policies.check(["s3"], region="us-east-1", profile="us.example")
    # The runner's action is this module's, and runs no test.
    runner = (SCRIPTS.parent / "tests" / "isolation" / "runner.py").read_text(encoding="utf-8")
    assert 'ENDPOINT_POLICIES_ACTION = "endpoint_policies"' in runner
    assert run_isolation.ENDPOINT_POLICIES_ACTION == "endpoint_policies"


# --- The vector bucket the S3 Vectors endpoint is asked about must not exist (2026-11-30) --------

CHECK_BUCKET = "assay-dev-endpoint-policy-check"


class VectorBuckets:
    """S3 Vectors' listing of vector buckets by prefix, with the caller's own credentials."""

    def __init__(self, *names: str) -> None:
        self.names = names
        self.asked: list[dict[str, str]] = []

    def list_vector_buckets(self, **request: str) -> dict[str, Any]:
        self.asked.append(request)
        found = [name for name in self.names if name.startswith(request["prefix"])]
        return {"vectorBuckets": [{"vectorBucketName": name} for name in found]}


def test_the_run_begins_only_when_no_vector_bucket_has_the_endpoint_checks_name() -> None:
    said: list[str] = []
    absent = VectorBuckets("assay-dev-t-0a1b2c3d-vectors", f"{CHECK_BUCKET}-2")
    assert run_isolation.report_endpoint_check_bucket(absent, CHECK_BUCKET, said.append) is True
    assert absent.asked == [{"prefix": CHECK_BUCKET}]
    assert said == [
        f"PASS  no vector bucket named {CHECK_BUCKET} exists (the S3 Vectors endpoint check's "
        "resource)"
    ]

    said.clear()
    there = VectorBuckets(CHECK_BUCKET)
    assert run_isolation.report_endpoint_check_bucket(there, CHECK_BUCKET, said.append) is False
    assert len(said) == 1 and said[0].startswith(f"FAIL  a vector bucket named {CHECK_BUCKET}")

    # A stack deployed before the program named the bucket: nothing can be said, and nothing
    # is listed.
    said.clear()
    unasked = VectorBuckets()
    assert run_isolation.report_endpoint_check_bucket(unasked, "", said.append) is False
    assert unasked.asked == [] and said[0].startswith("FAIL  the stack has no output")


def test_the_vector_bucket_check_is_the_first_thing_a_run_does() -> None:
    from assay_infra import vectors

    assert vectors.endpoint_check_bucket("assay-dev") == CHECK_BUCKET
    source = (SCRIPTS / "run_isolation.py").read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    first = main.index("run_endpoint_check_bucket(session, args.stack)")
    assert first < main.index("run_endpoint_policies(session, args.stack)")
    assert first < main.index("run_tests(") < main.index("run_worker_probe(")
    assert "return 1" in main[first : main.index("run_endpoint_policies(session, args.stack)")]
    # The name comes from the stack's own output, the one the program exports.
    assert run_isolation.ENDPOINT_CHECK_OUTPUT == "vectors_endpoint_check_bucket"
    program = (SCRIPTS.parent / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert (
        'pulumi.export("vectors_endpoint_check_bucket", endpoint_check_bucket(prefix))' in program
    )
