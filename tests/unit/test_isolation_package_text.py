"""A refused read counts only on an object that is there (owner, 2026-12-28).

The first run of the isolation checks for a package's text failed in AWS: the session that
removes it may list its one key, nothing was there, and S3 answered "no such key". These tests
hold what replaced it: who may not read what was read from a package is tried on the objects
the worker's probe has just written, in both test tenants, and an answer for a key that is not
there never passes as a refusal."""

from __future__ import annotations

import ast
import dataclasses
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from assay_tss import keys, naming
from assay_tss.models import StorageAccess, StorageContext
from assay_workers.worker import probe as worker_probe
from tests.isolation import worker_fixture
from tests.isolation.conftest import refused_read
from tests.unit.pgtest import requires_db
from tests.unit.step6 import PREFIX
from tests.unit.test_tenant_scripts import run_isolation
from tests.unit.test_worker_probe import RUNNER, FakeTss, PolicyS3, World, failed
from tests.unit.test_worker_probe import world as world  # a fixture

READ_WORDS = "is not authorized to perform: s3:GetObject because no session policy allows it"
LIST_WORDS = "is not authorized to perform: s3:ListBucket because no session policy allows it"
WRITES_THEIRS = "storage: writes the other test tenant's package's text, under that package's grant"
READS_CASES = "storage: reading in its tenant's cases bucket"
THEIR_FILE = "storage: a package's file in the other tenant's bucket"


# The four kinds of session the checks ask for, which the program gives the isolation runner for
# the two test tenants (`RUNNER_ACCESS` in infra/__main__.py; read below).
ASKED = (
    StorageAccess.CASE_TEXT_REMOVE,
    StorageAccess.CASE_TEXT_READ,
    StorageAccess.CASE_COMMENTARY,
    StorageAccess.CASE_SUMMARY,
)


def error(code: str, message: str = "") -> Callable[[], object]:
    def call() -> object:
        raise ClientError({"Error": {"Code": code, "Message": message}}, "GetObject")

    return call


class ListingS3(PolicyS3):
    """`PolicyS3`, with the listing a session's policy allows for exactly one prefix, and S3's
    answers to a caller that has it: "no such key" for a key that is not there."""

    def _may_list(self, bucket: str, prefix: str) -> bool:
        for statement in self._policy["Statement"]:
            if "s3:ListBucket" in statement["Action"]:
                resources = statement["Resource"]
                resources = resources if isinstance(resources, list) else [resources]
                allowed = statement["Condition"]["StringEquals"]["s3:prefix"]
                if f"arn:aws:s3:::{bucket}" in resources and prefix in (
                    allowed if isinstance(allowed, list) else [allowed]
                ):
                    return True
        return False

    def get_object(self, *, Bucket: str, Key: str, VersionId: str | None = None) -> dict[str, Any]:
        if (Bucket, Key) not in self._objects and self._may_list(Bucket, Key):
            error("NoSuchKey", "The specified key does not exist.")()
        return super().get_object(Bucket=Bucket, Key=Key, VersionId=VersionId)

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        try:
            self.get_object(Bucket=Bucket, Key=Key)
        except ClientError as exc:
            # A HEAD has no body: a status, and no words.
            missing = exc.response["Error"]["Code"] == "NoSuchKey"
            error("404" if missing else "403")()
        return {}

    def list_objects_v2(self, *, Bucket: str, Prefix: str, MaxKeys: int) -> dict[str, Any]:
        if not self._may_list(Bucket, Prefix):
            error("AccessDenied", LIST_WORDS)()
        found = sorted(k for b, k in self._objects if b == Bucket and k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in found[:MaxKeys]]}


def text_checks(
    world: World, cases: dict[str, Any], *, more: dict[str, Any] | None = None
) -> list[dict[str, str]]:
    """The checks, with `more` (a statement) added to every session's policy if given."""

    def api(ctx: StorageContext) -> ListingS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        if more is not None:
            policy = {"Statement": [*policy["Statement"], more]}
        return ListingS3(policy, world.objects)

    # As the program has it: each limited to the two test tenants.
    both = frozenset({world.tenant_a, world.tenant_b})
    runner = dataclasses.replace(
        RUNNER, access=RUNNER.access | set(ASKED), tenants=dict.fromkeys(ASKED, both)
    )
    return worker_fixture.package_text_checks(
        FakeTss(world.runner_tss._resolver, runner),  # type: ignore[arg-type]
        "isolation",
        {
            world.tenant_a: uuid.UUID(cases["package"]["package_id"]),
            world.tenant_b: uuid.UUID(cases["other_tenant_package"]["package_id"]),
        },
        s3=api,
    )


def broken(checks: list[dict[str, str]]) -> dict[str, str]:
    return {c["check"]: c["outcome"] for c in checks if c["outcome"] != c["expected"]}


@requires_db
def test_every_refusal_is_tried_on_an_object_the_probe_wrote_in_both_tenants(
    world: World,
) -> None:
    cases = world.prepare()
    assert failed(world.probe(cases).run()) == []
    checks = text_checks(world, cases)
    assert broken(checks) == {}
    names = [c["check"] for c in checks]
    assert len(names) == len(set(names)) == 22
    for tenant_id in (world.tenant_a, world.tenant_b):
        mine = [
            c["check"].removesuffix(f" (tenant {tenant_id.hex[:8]})")
            for c in checks
            if c["check"].endswith(f"(tenant {tenant_id.hex[:8]})")
        ]
        assert mine == [
            "the session that removes it sees it",
            "the session that removes it is refused reading it",
            "the session that removes it is refused its metadata",
            "a commentary's session is refused reading it",
            "a commentary's session is refused the other tenant's",
            "a summary's session is refused reading it",
            "a summary's session is refused the other tenant's",
            "a session for another package's text is refused reading it",
            "a session for another package's text is refused the other tenant's",
            "the session that removes it removes it",
            "the session that removes it sees it gone",
        ]
    # Every refusal comes before either removal: each was tried while both objects were there.
    removed = [i for i, name in enumerate(names) if "removes it removes it" in name]
    refusals = [i for i, name in enumerate(names) if "refused" in name]
    assert max(refusals) < min(removed)
    for tenant_id, case in (
        (world.tenant_a, "package"),
        (world.tenant_b, "other_tenant_package"),
    ):
        key = keys.cases_text_key(uuid.UUID(cases[case]["package_id"]))
        assert (naming.cases_bucket_name(PREFIX, tenant_id), key) not in world.objects


@requires_db
def test_with_no_object_there_nothing_passes_as_a_refusal(world: World) -> None:
    """What happened in AWS on 2026-12-28, for each kind of session: nobody wrote the text."""
    wrong = broken(text_checks(world, world.prepare()))
    own, theirs = "is refused reading it", "is refused the other tenant's"
    for name, outcome in wrong.items():
        if "removes it is refused reading" in name:
            assert outcome == "error:NoSuchKey"
        elif "its metadata" in name:
            assert outcome == "error:404"
        elif own in name or theirs in name:
            assert outcome == "denied:s3:ListBucket"
        else:
            assert "sees it (" in name and outcome == "gone"
    assert sum("refused" in name for name in wrong) == 16


@requires_db
@pytest.mark.parametrize("whose", ["package", "other_tenant_package"])
def test_a_session_that_could_read_the_text_fails_by_name(world: World, whose: str) -> None:
    cases = world.prepare()
    world.probe(cases).run()
    tenant_id = world.tenant_a if whose == "package" else world.tenant_b
    bucket = naming.cases_bucket_name(PREFIX, tenant_id)
    key = keys.cases_text_key(uuid.UUID(cases[whose]["package_id"]))
    more = {"Action": ["s3:GetObject"], "Resource": [f"arn:aws:s3:::{bucket}/{key}"]}
    wrong = broken(text_checks(world, cases, more=more))
    assert set(wrong.values()) == {"allowed"}
    # Its own tenant's five, and the three kinds of session of the other tenant.
    own = [n for n in wrong if n.endswith(f"(tenant {tenant_id.hex[:8]})")]
    assert (len(own), len(wrong)) == (5, 8)


# --- The probe's own two reads in a cases bucket, and the object it writes for tenant B ----------


@requires_db
def test_the_probes_two_refused_reads_are_of_objects_that_are_there(world: World) -> None:
    cases = world.prepare()
    by_name = {c.name: (c.expected, c.outcome) for c in world.probe(cases).run()}
    assert by_name[READS_CASES] == ("denied:s3:GetObject", "denied:s3:GetObject")
    assert by_name[THEIR_FILE] == ("denied", "denied")
    assert by_name[WRITES_THEIRS] == ("allowed", "allowed")
    # With the fixture packages' files gone, both reads say so and neither passes.
    again = world.prepare()
    for tenant_id, case in (
        (world.tenant_a, "package"),
        (world.tenant_b, "other_tenant_package"),
    ):
        file = keys.cases_upload_key(
            uuid.UUID(again[case]["package_id"]), uuid.UUID(again[case]["file_id"])
        )
        world.objects.remove((naming.cases_bucket_name(PREFIX, tenant_id), file))
    problems = failed(world.probe(again).run())
    assert f"{READS_CASES}: expected denied:s3:GetObject, was denied:s3:ListBucket" in problems
    assert f"{THEIR_FILE}: expected denied, was denied:s3:ListBucket" in problems


@requires_db
def test_the_other_tenants_fixture_package_is_withdrawn_afterwards(world: World) -> None:
    cases = world.prepare()
    package = uuid.UUID(cases["other_tenant_package"]["package_id"])
    asked = "SELECT tenant_id, status FROM assay.packages WHERE id = %s"
    assert world.db.row(asked, package) == (world.tenant_b, "ready")
    world.db.execute("DELETE FROM assay.package_reads WHERE package_id = %s", package)
    worker_fixture.cleanup(world.db.app_tenant, world.tenant_a, world.tenant_b)
    assert world.db.row(asked, package) == (world.tenant_b, "withdrawn")
    assert world.db.row(
        "SELECT count(*) FROM assay.package_grants WHERE package_id = %s AND ended_at IS NULL",
        package,
    ) == (0,)


@requires_db
def test_the_probe_logs_no_token_of_the_other_tenants_package(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    cases = world.prepare()
    with caplog.at_level("INFO"):
        world.probe(cases).run()
    said = repr([record.__dict__ for record in caplog.records])
    assert cases["other_tenant_package"]["token"] not in said


@requires_db
def test_the_fixture_still_fits_in_a_tasks_overrides(world: World) -> None:
    """ECS takes at most 8,192 characters of overrides, and the third package's grant is in
    them now."""
    cases = json.dumps(world.prepare(), separators=(",", ":"))
    assert len(json.dumps(cases)) < 6000


# --- What a refusal is ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "named", "outcome"),
    [
        (lambda: {}, True, "allowed"),
        (error("NoSuchKey"), True, "error:NoSuchKey"),
        (error("404"), False, "error:404"),
        (error("AccessDenied", LIST_WORDS), True, "denied:s3:ListBucket"),
        (error("AccessDenied", LIST_WORDS), False, "denied:s3:ListBucket"),
        (error("AccessDenied", READ_WORDS), True, "denied:s3:GetObject"),
        (error("AccessDenied", "Access Denied"), True, "denied:no_reason"),
        (error("AccessDenied", "Access Denied"), False, "denied"),
        (error("403"), False, "denied"),
    ],
)
def test_a_refusal_is_named_and_a_missing_key_is_none(
    call: Callable[[], object], named: bool, outcome: str
) -> None:
    assert worker_fixture.refusal(call, named=named) == outcome


@pytest.mark.parametrize(
    ("call", "named", "holds"),
    [
        (error("AccessDenied", READ_WORDS), True, True),
        (error("AccessDenied", "with an explicit deny in a resource-based policy"), False, True),
        (error("AccessDenied", "with an explicit deny in a resource-based policy"), True, False),
        (error("AccessDenied", LIST_WORDS), True, False),
        (error("AccessDenied", LIST_WORDS), False, False),
        (error("NoSuchKey"), True, False),
        (error("NoSuchKey"), False, False),
        (error("NoSuchBucket"), False, False),
        (lambda: {}, True, False),
    ],
)
def test_the_lambdas_refused_read_takes_nothing_but_a_refused_read(
    call: Callable[[], object], named: bool, holds: bool
) -> None:
    if holds:
        refused_read(call, "the read", named=named)
        return
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        refused_read(call, "the read", named=named)


def test_no_isolation_test_asks_for_a_refused_read_in_any_other_way() -> None:
    """In the two files on cases buckets, `get_object` stands in a positive control or in
    `refused_read`, and nowhere in `refused`, which any access denied would satisfy."""
    for name in ("test_cases.py", "test_packages.py"):
        tree = ast.parse(Path("tests/isolation", name).read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        reads = {
            helper: [
                call.lineno
                for call in calls
                if isinstance(call.func, ast.Name)
                and call.func.id == helper
                and any(
                    isinstance(n, ast.Attribute) and n.attr == "get_object" for n in ast.walk(call)
                )
            ]
            for helper in ("refused", "refused_read")
        }
        assert reads["refused"] == [] and reads["refused_read"], name


# --- The run -------------------------------------------------------------------------------------


def test_the_run_prints_each_check_and_fails_on_one_that_did_not_hold(
    capsys: pytest.CaptureFixture[str],
) -> None:
    good = {"check": "x (tenant 1)", "expected": "denied", "outcome": "denied"}
    bad = good | {"outcome": "error:NoSuchKey"}
    assert run_isolation.report_package_text_checks([good, good]) is True
    assert run_isolation.report_package_text_checks([good, bad]) is False
    assert run_isolation.report_package_text_checks([]) is False
    said = capsys.readouterr().out.splitlines()
    assert said[0].startswith("PASS  ") and said[2] == "2 of 2 held"
    assert said[4].startswith("FAIL  ") and said[4].endswith(
        "(expected denied, was error:NoSuchKey)"
    )
    assert said[-1] == "0 of 0 held"


def test_the_checks_are_part_of_the_probes_section_and_come_before_the_cleanup() -> None:
    source = Path("scripts/run_isolation.py").read_text(encoding="utf-8")
    body = source[source.index("def run_worker_probe(") : source.index("def run_cognito_clients(")]
    asked = body.index("report_package_text_checks(answer")
    assert "and read_back" in body[asked:].splitlines()[0]
    assert asked < body.index('"action": "worker_cleanup"')


def test_the_runner_has_every_kind_of_session_the_checks_ask_for_already() -> None:
    program = Path("infra/__main__.py").read_text(encoding="utf-8")
    given = program[program.index("RUNNER_ACCESS = (") :]
    given = given[: given.index(")")]
    for access in ASKED:
        assert f'"{access.value}"' in given


def test_the_probe_writes_fixed_words_for_the_other_tenants_package_too() -> None:
    assert set(json.loads(worker_probe.PACKAGE_TEXT)) == {"isolation_test_fixture"}
