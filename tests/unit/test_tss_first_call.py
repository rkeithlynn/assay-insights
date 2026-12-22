"""The storage function's first call (owner, 2026-12-21: the free fix).

On 2026-12-20 an execution environment's first call took 7 seconds and every later one
under a tenth of a second. Two things, and neither changes what a request may do:

1. every "storage context issued" line says what the request's parts took, as numbers;
2. when Lambda loads the function, it makes what the first request would have made and
   opens the database connection, waits a bounded time for it, and never fails.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from typing import Any

import pytest
from pydantic import SecretStr

from assay_tss import handler as tss_handler
from assay_tss import service
from assay_tss.models import WorkerResolveRequest
from tests.unit.test_tss_service import (
    SETTINGS,
    TENANT_A,
    event,
    good_body,
    profile,
    resolver,
)

PARTS = ("state_ms", "db_ms", "sts_ms", "total_ms")


def issued(caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
    [record] = [r for r in caplog.records if r.getMessage() == "storage context issued"]
    return record.__dict__


# --- The timings ------------------------------------------------------------------------------


def test_the_issued_line_says_what_each_part_took_as_whole_numbers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    with caplog.at_level(logging.INFO):
        response = tss_handler.handle(
            event(good_body()), SETTINGS, subject, {"state_ms": 40}, first_call=True
        )
    assert response["statusCode"] == 200
    line = issued(caplog)
    for part in PARTS:
        assert isinstance(line[part], int) and not isinstance(line[part], bool)
        assert line[part] >= 0
    assert line["state_ms"] == 40
    # The whole of it holds what the state took before the request itself was handled.
    assert line["total_ms"] >= line["state_ms"]
    assert line["first_call"] is True


def test_the_parts_are_the_database_read_and_the_role_assumed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each part is measured around its own call, on a clock the test moves."""
    now = [100.0]
    monkeypatch.setattr(service, "_clock", lambda: now[0])
    subject, reader, sts = resolver(profile(TENANT_A))
    read, assume = reader.profile, sts.assume_role

    def slow_read(tenant_id: uuid.UUID) -> Any:
        now[0] += 0.250
        return read(tenant_id)

    def slow_assume(**kwargs: Any) -> Any:
        now[0] += 1.5
        return assume(**kwargs)

    monkeypatch.setattr(reader, "profile", slow_read)
    monkeypatch.setattr(sts, "assume_role", slow_assume)
    timings: service.Timings = {}
    from tests.unit.test_tss_service import request

    subject.resolve(
        request(source="pipeline.job-1"), caller=SETTINGS.callers["steps-role-9z"], timings=timings
    )
    assert timings == {"db_ms": 250, "sts_ms": 1500}


def test_a_request_that_keeps_no_timings_is_answered_as_before() -> None:
    subject, _, sts = resolver(profile(TENANT_A))
    from tests.unit.test_tss_service import request

    context = subject.resolve(
        request(source="pipeline.job-1"), caller=SETTINGS.callers["steps-role-9z"]
    )
    assert context.tenant_id == TENANT_A and len(sts.calls) == 1


def test_a_refused_request_is_timed_as_far_as_it_got() -> None:
    """A refusal before the database is asked has no part at all; nothing is invented."""
    subject, _, _ = resolver(profile(TENANT_A))
    timings: service.Timings = {}
    request = WorkerResolveRequest(document_id=uuid.uuid4(), attempt=1, token=SecretStr("t" * 43))
    with pytest.raises(service.AccessNotAllowed):
        subject.resolve_worker(request, caller=SETTINGS.callers["steps-role-9z"], timings=timings)
    assert timings == {}


def test_the_timings_are_numbers_and_hold_nothing_of_the_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    with caplog.at_level(logging.INFO):
        tss_handler.handle(event(good_body()), SETTINGS, subject, {"state_ms": 1}, first_call=False)
    line = issued(caplog)
    said = json.dumps({k: line[k] for k in (*PARTS, "first_call")})
    assert "secret" not in said and "token" not in said
    assert line["first_call"] is False


# --- The handler: the environment's first request ------------------------------------------------


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """The module as Lambda finds it when it loads: nothing made, nothing answered."""
    for name in ("_resolver", "_settings", "_engine"):
        monkeypatch.setattr(tss_handler, name, None)
    monkeypatch.setattr(tss_handler, "_answered", False)
    return monkeypatch


def test_only_an_environments_first_request_is_called_its_first(
    fresh: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    subject, _, _ = resolver(profile(TENANT_A))
    fresh.setattr(tss_handler, "_state", lambda: (SETTINGS, subject))
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            assert tss_handler.handler(event(good_body()), None)["statusCode"] == 200
    firsts = [
        r.__dict__["first_call"]
        for r in caplog.records
        if r.getMessage() == "storage context issued"
    ]
    assert firsts == [True, False, False]


def test_a_first_request_that_fails_is_still_the_first(fresh: pytest.MonkeyPatch) -> None:
    def boom() -> None:
        raise RuntimeError("password=hunter2")

    fresh.setattr(tss_handler, "_state", boom)
    assert tss_handler.handler(event(good_body()), None)["statusCode"] == 500
    assert tss_handler._answered is True


# --- The start-up --------------------------------------------------------------------------------


class Engine:
    """Stands in for the database engine: counts connections opened, each after a wait."""

    def __init__(self, gate: threading.Event | None = None, error: Exception | None = None) -> None:
        self.opened = 0
        self.gate = gate
        self.error = error

    def connect(self) -> Engine:
        if self.gate is not None:
            self.gate.wait(10)
        if self.error is not None:
            raise self.error
        self.opened += 1
        return self

    def __enter__(self) -> Engine:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def warmed_with(fresh: pytest.MonkeyPatch, engine: Engine) -> None:
    subject, _, _ = resolver(profile(TENANT_A))

    def state() -> Any:
        fresh.setattr(tss_handler, "_engine", engine)
        return SETTINGS, subject

    fresh.setattr(tss_handler, "_state", state)


def test_the_start_up_opens_the_database_connection_and_says_how_long_it_took(
    fresh: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    engine = Engine()
    warmed_with(fresh, engine)
    with caplog.at_level(logging.INFO):
        report = tss_handler.warm()
    assert engine.opened == 1
    assert report["connected"] is True and "error" not in report
    assert isinstance(report["state_ms"], int) and isinstance(report["connect_ms"], int)
    [line] = [r for r in caplog.records if r.getMessage() == "warmed at start-up"]
    assert line.__dict__["connected"] is True


def test_a_connection_slower_than_the_wait_does_not_hold_the_start_up(
    fresh: pytest.MonkeyPatch,
) -> None:
    gate = threading.Event()
    engine = Engine(gate=gate)
    warmed_with(fresh, engine)
    try:
        report = tss_handler.warm(wait_seconds=0.05)
        # The start-up went on without it; the connection is still being made.
        assert report["connected"] is False and engine.opened == 0
    finally:
        gate.set()


@pytest.mark.parametrize("where", ["state", "connection"])
def test_a_start_up_that_cannot_warm_never_raises_and_names_the_error_only(
    fresh: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, where: str
) -> None:
    secret = RuntimeError("password=hunter2 host=db.internal")
    if where == "state":

        def boom() -> None:
            raise secret

        fresh.setattr(tss_handler, "_state", boom)
    else:
        warmed_with(fresh, Engine(error=secret))
    with caplog.at_level(logging.INFO):
        report = tss_handler.warm()
    assert report["connected"] is False and report["error"] == "RuntimeError"
    said = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "hunter2" not in said and "db.internal" not in said


def test_the_wait_fits_inside_the_ten_seconds_lambda_gives_a_start_up() -> None:
    assert 0 < tss_handler.WARM_WAIT_SECONDS <= 5


def test_the_module_warms_only_when_lambda_loads_it() -> None:
    """Importing it anywhere else (a test, a script, another image) opens nothing: the one
    call of `warm` at the module's end stands under Lambda's own environment variable."""
    import inspect

    source = inspect.getsource(tss_handler)
    assert source.count("warm()") == 1
    tail = source[source.rindex("if os.environ.get(LAMBDA_NAME_VARIABLE):") :]
    assert tail.strip().endswith("warm()")
    assert tss_handler.LAMBDA_NAME_VARIABLE == "AWS_LAMBDA_FUNCTION_NAME"


def test_warming_asks_the_database_for_nothing_and_aws_for_nothing_new() -> None:
    """It opens the pool's connection and gives it back: no statement, no tenant, and no
    AWS call the first request would not have made."""
    import inspect

    source = inspect.getsource(tss_handler._open_connection) + inspect.getsource(tss_handler.warm)
    for word in ("execute", "assume_role", "get_caller_identity", "tenant"):
        assert word not in source
