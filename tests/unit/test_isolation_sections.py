"""The isolation run's sections and their outcomes (owner, 2026-12-19).

Two faults of the script, each seen once in a wake:

- 2026-12-18: the provisioning probe's 28 results were in its log, and the run said "0
  passed, 0 failed". A probe's results are now whole only when its own last line is read and
  counts what was read; until then the log is read again, for a bounded time; and results
  that are not whole are a failed section, by name.
- 2026-12-19: IAM throttled the policy simulator at its last decision, the run ended in a
  traceback, and the marker search never ran. Throttling is now waited out with a bound, a
  decision never is, and a section that cannot finish says so by name while the others run.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests.isolation import api_bedrock
from tests.unit.test_isolation_api_bedrock import EMBED, ENDPOINT, OTHER, QUERY, ROLE, as_built
from tests.unit.test_tenant_scripts import SCRIPTS, probe_line, run_isolation, worker_line

FINISHED = "probe finished"


def finished(checks: int, failed: int = 0) -> str:
    return json.dumps({"message": FINISHED, "checks": checks, "failed": failed})


def client_error(code: str, operation: str, message: str = "Rate exceeded") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


class Clock:
    """A clock the test moves: every pause is recorded and adds to the time."""

    def __init__(self) -> None:
        self.now = 0.0
        self.pauses: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds


# --- A log stream is read until its token repeats ------------------------------------------------


class PagedLogs:
    """CloudWatch Logs' GetLogEvents: pages in order, each with the token of the next, and
    the last token again at the end of the stream, as AWS documents."""

    def __init__(self, pages: list[list[str]]) -> None:
        self.pages = pages
        self.calls: list[str | None] = []

    def get_log_events(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["startFromHead"] is True
        token = kwargs.get("nextToken")
        self.calls.append(token)
        index = 0 if token is None else int(token)
        if index >= len(self.pages):
            return {"events": [], "nextForwardToken": token}
        return {
            "events": [{"message": message} for message in self.pages[index]],
            "nextForwardToken": str(index + 1),
        }


def test_an_empty_page_is_not_the_end_of_a_log_stream() -> None:
    """The fault of 2026-12-18: the first page came back empty with the results behind it."""
    logs = PagedLogs([[], ["a", "b"], [], ["c"]])
    assert run_isolation.log_messages(logs, "group", "stream") == ["a", "b", "c"]
    # Read until the token repeats: every page, and one more call that says so.
    assert logs.calls == [None, "1", "2", "3", "4"]


def test_a_stream_with_nothing_in_it_ends_at_once() -> None:
    logs = PagedLogs([])

    def get_log_events(**kwargs: Any) -> dict[str, Any]:
        logs.calls.append(kwargs.get("nextToken"))
        return {"events": [], "nextForwardToken": "f/0"}

    logs.get_log_events = get_log_events  # type: ignore[method-assign]
    assert run_isolation.log_messages(logs, "group", "stream") == []
    assert logs.calls == [None, "f/0"]


def test_a_stream_that_never_ends_is_not_read_for_ever() -> None:
    class Endless:
        calls = 0

        def get_log_events(self, **kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return {"events": [{"message": "x"}], "nextForwardToken": str(self.calls)}

    logs = Endless()
    with pytest.raises(run_isolation.NotFinished, match="was not read whole"):
        run_isolation.log_messages(logs, "group", "stream")
    assert logs.calls == run_isolation.LOG_PAGES_MAX


# --- A probe's results are whole only with its own last line -------------------------------------


def reads(*answers: list[str]) -> tuple[Callable[[], list[str]], list[int]]:
    """A log that answers each read in turn, and the last answer from then on."""
    made: list[int] = []

    def read() -> list[str]:
        made.append(1)
        return answers[min(len(made), len(answers)) - 1]

    return read, made


def wait(read: Callable[[], list[str]], clock: Clock) -> Any:
    return run_isolation.wait_for_probe_results(read, clock=clock, sleep=clock.sleep)


def test_results_that_are_there_at_once_cost_one_read_and_no_wait() -> None:
    clock = Clock()
    read, made = reads([probe_line("a", ok=True), probe_line("b", ok=True), finished(2)])
    results = wait(read, clock)
    assert results.whole and (results.read, results.counted) == (2, 2)
    assert len(made) == 1 and clock.pauses == [] and results.waited == 0


def test_results_that_arrive_late_are_waited_for_and_the_wait_is_said() -> None:
    """The run of 2026-12-18, as it would go now: nothing at first, then all of it."""
    clock = Clock()
    whole = [*(probe_line(f"check {n}", ok=True) for n in range(28)), finished(28)]
    read, made = reads([], [], whole)
    results = wait(read, clock)
    assert results.whole and results.read == 28
    assert len(made) == 3 and clock.pauses == [5, 5] and results.waited == 10
    said: list[str] = []
    run_isolation.say_probe_wait("provisioning role", results, said.append)
    assert said == [
        "NOTE  provisioning role: its results were read whole after 10 seconds (3 reads of its log)"
    ]
    # Nothing is said of results that were there at once.
    at_once, _ = reads(whole)
    run_isolation.say_probe_wait("provisioning role", wait(at_once, Clock()), said.append)
    assert len(said) == 1


def test_some_results_without_the_last_line_are_not_whole() -> None:
    """Half a log is no result: the lines can arrive in more than one batch."""
    clock = Clock()
    read, made = reads(
        [probe_line("a", ok=True)],
        [probe_line("a", ok=True), probe_line("b", ok=True)],
        [probe_line("a", ok=True), probe_line("b", ok=True), finished(2)],
    )
    results = wait(read, clock)
    assert results.whole and len(made) == 3


def test_a_last_line_that_counts_more_than_was_read_is_not_whole() -> None:
    clock = Clock()
    read, _ = reads([probe_line("a", ok=True), finished(2)])
    results = wait(read, clock)
    assert not results.whole
    assert results.missing == "1 result lines, where the probe's last line counts 2"


def test_the_wait_has_a_bound() -> None:
    clock = Clock()
    read, made = reads([])
    results = wait(read, clock)
    assert not results.whole
    assert results.missing == '0 result lines and no "probe finished" line'
    # Every 5 seconds, and never past 2 minutes.
    assert run_isolation.PROBE_RESULTS_LIMIT_SECONDS == 120
    assert run_isolation.PROBE_RESULTS_POLL_SECONDS == 5
    assert set(clock.pauses) == {5} and clock.now == 120 and len(made) == 25


def test_the_worker_probes_results_are_counted_the_same_way() -> None:
    messages = [worker_line("x", ok=True), worker_line("y", ok=True), finished(2)]
    assert run_isolation.probe_count(messages) == (2, 2)
    # A ready signal is the probe's line and no result; other lines are not the probe's.
    ready = json.dumps({"message": "probe", "signal": "ready_for_end"})
    assert run_isolation.probe_count([ready, "not json", "[1]", *messages]) == (2, 2)
    assert run_isolation.probe_count([worker_line("x", ok=True)]) == (1, None)


def test_the_last_line_is_each_probes_own() -> None:
    """The words the script waits for are the words both probes log, with their count."""
    provision = (SCRIPTS.parent / "tss" / "assay_tss" / "provision" / "__main__.py").read_text(
        encoding="utf-8"
    )
    worker = (SCRIPTS.parent / "workers" / "assay_workers" / "worker" / "probe.py").read_text(
        encoding="utf-8"
    )
    assert run_isolation.PROBE_FINISHED == FINISHED
    assert 'log.info("probe finished", extra={"checks": len(results)' in provision
    assert 'log.info("probe finished", extra={"checks": len(checks)' in worker


def test_a_stream_that_does_not_exist_yet_has_no_lines_yet() -> None:
    class Missing(Exception):
        pass

    class Logs:
        class exceptions:
            ResourceNotFoundException = Missing

        def get_log_events(self, **kwargs: Any) -> dict[str, Any]:
            raise Missing

    assert run_isolation.stream_reader(Logs(), "group", "stream")() == []


def test_results_that_were_not_read_are_a_failure_by_name_with_the_reason() -> None:
    clock = Clock()
    read, _ = reads([])
    line = run_isolation.results_not_whole(
        run_isolation.PROVISIONING_SECTION,
        wait(read, clock),
        {"stoppedReason": "Essential container in task exited"},
        0,
        "log stream s in g",
    )
    assert line == (
        "FAIL  the provisioning role's probe: its results were not read whole. The task "
        "stopped (exit code 0; Essential container in task exited), and after 2 min 0 s and "
        '25 reads its log had 0 result lines and no "probe finished" line. Nothing is known '
        "of what it found. See log stream s in g."
    )


def test_a_probe_with_no_results_is_never_reported_as_nothing_passed_and_nothing_failed() -> None:
    """Both probes go through the wait, and neither reaches its totals without whole
    results."""
    source = (SCRIPTS / "run_isolation.py").read_text(encoding="utf-8")
    for start, end, report in (
        ("def run_probe(", "# --- The worker task's probe", "return report_probe("),
        ("def run_worker_probe(", "def run_cognito_clients(", "return report_worker_probe("),
    ):
        body = source[source.index(start) : source.index(end)]
        waited = body.index("results = wait_for_probe_results(")
        refused = body.index("if not results.whole:")
        assert waited < refused < body.index("return False", refused) < body.index(report)
        assert body.count(report) == 1
        assert "wrote no results" not in body


# --- The policy simulator: throttling is waited out, a decision never is -------------------------


class ThrottledIam:
    """IAM's simulator: it throttles the calls whose number is in `throttled` (from 1), and
    answers the rest as the role as built would be answered."""

    def __init__(self, throttled: set[int], code: str = "Throttling") -> None:
        self.throttled, self.code = throttled, code
        self.calls: list[tuple[str, str, str]] = []

    def simulate_principal_policy(self, **kwargs: Any) -> dict[str, Any]:
        [action], [resource] = kwargs["ActionNames"], kwargs["ResourceArns"]
        endpoint = kwargs["ContextEntries"][0]["ContextKeyValues"][0]
        self.calls.append((action, resource, endpoint))
        if len(self.calls) in self.throttled:
            raise client_error(self.code, "SimulatePrincipalPolicy")
        allowed = as_built(action, resource, endpoint)
        return {"EvaluationResults": [{"EvalDecision": "allowed" if allowed else "implicitDeny"}]}


def judge(iam: Any, clock: Clock) -> list[api_bedrock.Check]:
    return api_bedrock.run(
        iam,
        role_arn=ROLE,
        endpoint=ENDPOINT,
        query_profiles=[QUERY],
        other_profiles=[QUERY, OTHER],
        embedding_model=EMBED,
        pause=clock.sleep,
    )


@pytest.mark.parametrize("code", sorted(api_bedrock.THROTTLING))
def test_a_throttled_decision_is_asked_for_again_after_a_pause(code: str) -> None:
    """The run of 2026-12-19: the embedding model's decision, the fourth here, throttled."""
    clock = Clock()
    iam = ThrottledIam({4, 5}, code)
    checks = judge(iam, clock)
    assert len(checks) == 5 and all(c.ok for c in checks)
    # Two throttled tries of that one decision, then its answer: seven calls for five checks.
    assert len(iam.calls) == 7 and iam.calls[3] == iam.calls[4] == iam.calls[5]
    assert clock.pauses == [2, 4]


def test_a_decision_is_never_asked_for_twice() -> None:
    clock = Clock()
    iam = ThrottledIam(set())
    judge(iam, clock)
    assert len(iam.calls) == len(set(iam.calls)) == 5 and clock.pauses == []
    # Also when it is the wrong one: a role that allows too much is asked once a check.
    wrong = ThrottledIam(set())

    def allows_everything(**kwargs: Any) -> dict[str, Any]:
        wrong.calls.append(("a", "r", "e"))
        return {"EvaluationResults": [{"EvalDecision": "allowed"}]}

    wrong.simulate_principal_policy = allows_everything  # type: ignore[method-assign]
    checks = judge(wrong, clock)
    assert [c.ok for c in checks] == [True, False, False, True, False]
    assert len(wrong.calls) == 5 and clock.pauses == []


def test_the_throttling_wait_has_a_bound_and_then_the_section_did_not_finish() -> None:
    clock = Clock()
    iam = ThrottledIam(set(range(4, 100)))
    with pytest.raises(api_bedrock.Throttled) as stopped:
        judge(iam, clock)
    # Six tries of the one decision, a minute of pauses, and no seventh.
    assert api_bedrock.THROTTLE_PAUSES == (2.0, 4.0, 8.0, 16.0, 30.0)
    assert clock.pauses == [2, 4, 8, 16, 30] and len(iam.calls) == 3 + 6
    assert stopped.value.at == "api role: the embedding model through the endpoint"
    assert (stopped.value.tries, stopped.value.seconds) == (6, 60)
    # The decisions IAM did give stand, and the one it never gave is no check at all.
    assert len(stopped.value.checks) == 3 and all(c.ok for c in stopped.value.checks)
    assert stopped.value.at not in [c.check for c in stopped.value.checks]


@pytest.mark.parametrize("code", ["AccessDenied", "NoSuchEntity", "InvalidInput", "ServiceFailure"])
def test_no_other_error_is_tried_again(code: str) -> None:
    clock = Clock()
    iam = ThrottledIam({1}, code)
    with pytest.raises(ClientError):
        judge(iam, clock)
    assert len(iam.calls) == 1 and clock.pauses == []


@pytest.mark.parametrize(
    ("answer", "decision"),
    [
        ({"EvaluationResults": [{"EvalDecision": "allowed"}]}, "allowed"),
        ({"EvaluationResults": [{"EvalDecision": "implicitDeny"}]}, "denied"),
        ({"EvaluationResults": [{"EvalDecision": "explicitDeny"}]}, "denied"),
        ({"EvaluationResults": []}, "no_decision"),
        ({}, "no_decision"),
        ({"EvaluationResults": [{}]}, "no_decision"),
        ({"EvaluationResults": [{"EvalDecision": "Allowed"}]}, "no_decision"),
    ],
)
def test_only_iams_own_words_are_a_decision(answer: dict[str, Any], decision: str) -> None:
    assert api_bedrock.read(answer) == decision


def test_an_answer_with_no_decision_fails_a_check_that_expects_a_refusal() -> None:
    """Before, an empty answer read as "denied", and passed every check that expects one."""
    clock = Clock()
    iam = ThrottledIam(set())
    iam.simulate_principal_policy = lambda **kwargs: {  # type: ignore[method-assign]
        "EvaluationResults": []
    }
    checks = judge(iam, clock)
    assert len(checks) == 5 and not any(c.ok for c in checks)
    assert {c.outcome for c in checks} == {"no_decision"}


# --- Sections: an error in one does not stop the next, and is never a traceback ------------------


def test_a_section_that_raises_did_not_finish_and_the_others_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    said: list[str] = []
    outcomes = run_isolation.Outcomes(said.append)
    ran: list[str] = []

    def throttled() -> bool:
        ran.append("api")
        raise client_error("Throttling", "SimulatePrincipalPolicy", "secret-token-in-a-message")

    def marker() -> bool:
        ran.append("marker")
        return True

    assert outcomes.run(run_isolation.TESTS_SECTION, lambda: True) is True
    assert outcomes.run(run_isolation.PROVISIONING_SECTION, lambda: False) is False
    assert outcomes.run(run_isolation.API_SECTION, throttled) is False
    assert outcomes.run(run_isolation.MARKER_SECTION, marker) is True
    assert ran == ["api", "marker"]
    assert said == [
        "\nNOT FINISHED  the API role's Bedrock permission: Throttling from SimulatePrincipalPolicy"
    ]
    assert not outcomes.ok
    outcomes.report()
    assert said[1:] == [
        "\nSections:",
        "  not run         no vector bucket has the endpoint check's name",
        "  not run         the endpoint policies are in effect",
        "  passed          the isolation Lambda's tests",
        "  FAILED          the provisioning role's probe",
        "  not run         the worker task's probe",
        "  not run         the Cognito checks",
        "  DID NOT FINISH  the API role's Bedrock permission",
        "  passed          the marker search",
    ]
    # Never a traceback, and never an error's own message: it can repeat a request.
    printed = capsys.readouterr()
    assert "Traceback" not in printed.out + printed.err + "".join(said)
    assert "secret-token" not in "".join(said)


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (ValueError("token=abc"), "ValueError"),
        (KeyError("taskArn"), "KeyError"),
        (
            client_error("AccessDeniedException", "RunTask", "x"),
            "AccessDeniedException from RunTask",
        ),
        (
            run_isolation.NotFinished("the isolation Lambda failed on worker_fixture"),
            "the isolation Lambda failed on worker_fixture",
        ),
    ],
)
def test_an_error_is_said_by_its_kind_and_never_by_its_message(error: Exception, said: str) -> None:
    assert run_isolation.why(error) == said


def test_only_a_run_of_all_passed_sections_is_ok() -> None:
    outcomes = run_isolation.Outcomes(lambda line: None)
    assert not outcomes.ok  # nothing was run
    for name in run_isolation.SECTIONS:
        assert outcomes.run(name, lambda: True)
    assert outcomes.ok
    for state in (False, None):
        again = run_isolation.Outcomes(lambda line: None)
        for name in run_isolation.SECTIONS:
            again.run(name, lambda: True)

        def last(state: bool | None = state) -> bool:
            if state is None:
                raise RuntimeError("x")
            return state

        again.run(run_isolation.MARKER_SECTION, last)
        assert not again.ok


def test_an_interrupt_is_not_swallowed() -> None:
    outcomes = run_isolation.Outcomes(lambda line: None)

    def interrupted() -> bool:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        outcomes.run(run_isolation.TESTS_SECTION, interrupted)


def test_a_throttled_simulator_is_said_by_name_with_the_decisions_it_did_give(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    done = [api_bedrock.Check("api role: a question", "allowed", "allowed")]

    def run(iam: Any, **kwargs: Any) -> list[api_bedrock.Check]:
        stopped = api_bedrock.Throttled("api role: the embedding model through the endpoint", 6, 60)
        stopped.checks = done
        raise stopped

    monkeypatch.setattr(run_isolation.api_bedrock, "run", run)
    monkeypatch.setattr(
        run_isolation, "pulumi", lambda *args, **kwargs: '["p"]' if "--json" in args else "x"
    )

    class Session:
        def client(self, name: str) -> object:
            return object()

    said: list[str] = []
    outcomes = run_isolation.Outcomes(said.append)
    passed = outcomes.run(
        run_isolation.API_SECTION,
        lambda: run_isolation.run_api_bedrock(Session(), "org/project/dev"),
    )
    assert passed is False and outcomes.states[run_isolation.API_SECTION] == "DID NOT FINISH"
    assert said == [
        "\nNOT FINISHED  the API role's Bedrock permission: IAM throttled the policy simulator "
        '6 times in 1 min 0 s at "api role: the embedding model through the endpoint", and gave '
        "no decision. 1 decisions were made before it; the rest were not asked for"
    ]
    printed = capsys.readouterr().out
    assert "PASS  api role: a question (expected allowed, was allowed)" in printed
    assert "1 passed, 0 failed" in printed


def test_the_runs_last_lines_are_the_sections_and_then_the_verdict() -> None:
    source = (SCRIPTS / "run_isolation.py").read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    after_gates = main[main.index("marker, since_ms = new_marker()") :]
    # Every section runs through the outcomes, in the run's order, with nothing between
    # them that could return early.
    order = [
        after_gates.index(f"outcomes.run({name}")
        if f"outcomes.run({name}" in after_gates
        else after_gates.index(f"outcomes.run(\n        {name}")
        for name in (
            "TESTS_SECTION",
            "PROVISIONING_SECTION",
            "WORKER_SECTION",
            "COGNITO_SECTION",
            "API_SECTION",
            "MARKER_SECTION",
        )
    ]
    assert order == sorted(order)
    sections = after_gates[: after_gates.index("outcomes.report()")]
    assert "return" not in sections
    tail = after_gates[after_gates.index("outcomes.report()") :]
    assert tail.index("outcomes.report()") < tail.index("Isolation tests did not all pass.")
    assert tail.index("return 1") < tail.index("Every isolation test passed.")
    # A gate that fails says so in the same list, with the rest "not run".
    gates = main[: main.index("marker, since_ms = new_marker()")]
    assert gates.count("outcomes.report()\n        return 1") == 2
    assert len(run_isolation.SECTIONS) == 8 == len(set(run_isolation.SECTIONS))
