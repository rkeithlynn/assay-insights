"""The worker probe's checks under a ready package's own grant (owner, 2026-12-27): they pass
on a correct system, each fails when what it guards is broken, and the fixture that makes
the packages leaves none of them behind."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from assay_db import packages
from assay_tss import keys, naming
from assay_tss.client import TssRequestError
from assay_tss.models import StorageContext
from assay_workers.worker import probe as worker_probe
from tests.isolation import worker_fixture
from tests.unit.pgtest import requires_db
from tests.unit.step6 import PREFIX
from tests.unit.test_tenant_scripts import run_isolation
from tests.unit.test_worker_probe import (
    WORKER,
    FakeTss,
    PolicyS3,
    World,
    failed,
)
from tests.unit.test_worker_probe import world as world  # a fixture

pytestmark = requires_db

SERVED = "/resolve-worker serves a ready package's live grant"
OTHER_TOKEN = "/resolve-worker refuses another package under this package's token"
TENANT = "the package's credentials are for the tenant its grant names"
READS_FILE = "storage: reads its package's uploaded file"
WRITES_TEXT = "storage: writes its package's text"
READS_TEXT = "storage: reads its package's text"
WRITES_FILE = "storage: writing its package's uploaded file"
REMOVES_FILE = "storage: removing its package's uploaded file"
OTHER_FILE = "storage: another package's uploaded file"
OTHER_TEXT = "storage: writing another package's text"
THEIR_BUCKET = "storage: a package's file in the other tenant's bucket"
ORIGINAL = "storage: a document's original, with a package's credentials"
OTHER_BINDS = "database: another package under this package's token does not bind"
BINDS = "database: a ready package's live grant binds"
BOUND_TO = "database: a session bound to its package is bound to that one, in its tenant"
NO_DOCUMENTS = "database: a session bound to its package sees no documents"
OWN_ROW = "database: a package_reads row for its own package"
OTHER_ROW = "database: a package_reads row for another package"
NO_READ = "database: a session bound to its package cannot read package_reads"
EXPECTED = {
    OTHER_TOKEN: "refused",
    SERVED: "allowed",
    TENANT: None,
    READS_FILE: "allowed",
    WRITES_TEXT: "allowed",
    READS_TEXT: "allowed",
    WRITES_FILE: "denied",
    REMOVES_FILE: "denied",
    OTHER_FILE: "denied",
    OTHER_TEXT: "denied",
    THEIR_BUCKET: "denied",
    ORIGINAL: "denied",
    OTHER_BINDS: "refused",
    BINDS: "allowed",
    BOUND_TO: "its own",
    NO_DOCUMENTS: "0",
    OWN_ROW: "allowed",
    OTHER_ROW: "refused:row_security",
    NO_READ: "denied",
}


def names(problems: list[str]) -> set[str]:
    return {name for name in EXPECTED for p in problems if p.startswith(f"{name}: expected")}


def test_the_nineteen_checks_pass_on_a_correct_system(world: World) -> None:
    cases = world.prepare()
    checks = world.probe(cases).run()
    assert failed(checks) == []
    found = [(c.name, c.expected) for c in checks if c.name in EXPECTED]
    wanted = EXPECTED | {TENANT: str(world.tenant_a)}
    assert found == list(wanted.items()) and len(found) == 19
    # What it left: its package's one text object, and one record of a read that failed.
    package = uuid.UUID(cases["package"]["package_id"])
    bucket = naming.cases_bucket_name(PREFIX, world.tenant_a)
    assert (bucket, keys.cases_text_key(package)) in world.objects
    assert world.db.rows(
        "SELECT package_id, outcome, reason FROM assay.package_reads WHERE package_id = ANY(%s)",
        [package, uuid.UUID(cases["other_package"]["package_id"])],
    ) == [(package, "failed", "isolation_probe")]


def test_the_probe_is_never_given_the_other_packages_token_and_logs_neither(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    cases = world.prepare()
    assert "token" not in cases["other_package"]
    with caplog.at_level("INFO"):
        world.probe(cases).run()
    said = repr([record.__dict__ for record in caplog.records])
    assert cases["package"]["token"] not in said


@pytest.mark.parametrize(
    ("statement", "broken"),
    [
        ({"Action": ["s3:GetObject"], "Resource": ["uploads/*"]}, {OTHER_FILE}),
        ({"Action": ["s3:PutObject"], "Resource": ["uploads/*"]}, {WRITES_FILE}),
        ({"Action": ["s3:PutObject"], "Resource": ["text/*"]}, {OTHER_TEXT}),
        ({"Action": ["s3:DeleteObject"], "Resource": ["uploads/*"]}, {REMOVES_FILE}),
    ],
)
def test_a_package_session_that_reaches_further_fails_the_check_that_says_so(
    world: World, statement: dict[str, Any], broken: set[str]
) -> None:
    cases = world.prepare()

    def wide(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        if ctx.document_id is not None:
            return PolicyS3(policy, world.objects)
        cases_bucket = naming.cases_bucket_name(PREFIX, world.tenant_a)
        more = statement | {
            "Resource": [f"arn:aws:s3:::{cases_bucket}/{r}" for r in statement["Resource"]]
        }
        return PolicyS3({"Statement": [*policy["Statement"], more]}, world.objects)

    assert names(failed(world.probe(cases, s3=wide).run())) == broken


def test_a_package_session_that_reaches_nothing_fails_the_positive_controls(world: World) -> None:
    cases = world.prepare()

    def nothing(ctx: StorageContext) -> PolicyS3:
        policy = world.sts.policies[ctx.credentials.access_key_id]
        return PolicyS3(policy if ctx.document_id else {"Statement": []}, world.objects)

    assert names(failed(world.probe(cases, s3=nothing).run())) == {
        READS_FILE,
        WRITES_TEXT,
        READS_TEXT,
    }


def test_a_grant_that_is_not_served_fails_by_name_and_the_rest_still_runs(world: World) -> None:
    class Refuses(FakeTss):
        def resolve_package_worker(self, package_id: uuid.UUID, token: str) -> Any:
            raise TssRequestError(403, "package_grant_refused")

    tss = Refuses(world.worker_tss._resolver, WORKER)
    problems = failed(world.probe(world.prepare(), tss=tss).run())
    assert problems == [f"{SERVED}: expected allowed, was error:403:package_grant_refused"]


def test_a_policy_that_takes_any_packages_record_fails_its_check(world: World) -> None:
    world.db.execute(
        "CREATE POLICY wide ON assay.package_reads FOR INSERT TO app_worker WITH CHECK (true)"
    )
    try:
        problems = failed(world.probe(world.prepare()).run())
    finally:
        world.db.execute("DROP POLICY wide ON assay.package_reads")
    assert names(problems) == {OTHER_ROW}


# --- The fixture packages themselves -------------------------------------------------------------


def of_tenant(world: World, statement: str, **values: Any) -> list[Any]:
    from sqlalchemy import text

    with world.db.app_tenant.begin() as conn:
        conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(world.tenant_a),))
        return list(conn.execute(text(statement), values))


def test_a_fixture_package_is_ready_and_never_queued_for_a_read(world: World) -> None:
    cases = world.prepare()
    made = {uuid.UUID(cases[k]["package_id"]) for k in ("package", "other_package")}
    assert len(made) == 2 and not any(keys.is_reserved(p) for p in made)
    with world.db.app_tenant.begin() as conn:
        conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(world.tenant_a),))
        for package_id in made:
            package = packages.get(conn, package_id)
            assert package is not None and package.status == "ready"
            [file] = packages.files_of(conn, package_id)
            assert (file.status, file.scan_result) == ("clean", "ISOLATION_FIXTURE")
            # A scan result that arrives for its object changes nothing.
            again = packages.record_verdict(
                conn,
                package,
                file,
                status="infected",
                scan_result="THREATS_FOUND",
                now=package.created_at,
            )
            assert again.repeat and not again.ended
        # The live grant keeps the sweeper from starting a read of either.
        assert not {row.id for row in packages.to_read(conn)} & made


def test_cleanup_withdraws_every_fixture_package_also_one_a_run_left_behind(world: World) -> None:
    left, cases = world.prepare(), world.prepare()
    made = [
        uuid.UUID(c[k]["package_id"]) for c in (left, cases) for k in ("package", "other_package")
    ]
    assert len(set(made)) == 4
    world.db.execute("DELETE FROM assay.package_reads WHERE package_id = ANY(%s)", made)
    worker_fixture.cleanup(world.db.app_tenant, world.tenant_a, world.tenant_b)
    assert world.db.rows(
        "SELECT DISTINCT status, reason FROM assay.packages WHERE id = ANY(%s)", made
    ) == [("withdrawn", "withdrawn")]
    assert world.db.row(
        "SELECT count(*) FROM assay.package_grants WHERE package_id = ANY(%s) AND ended_at IS NULL",
        made,
    ) == (0,)
    rows = of_tenant(world, "SELECT id FROM assay.packages WHERE emptied_at IS NULL")
    assert set(made) <= {row.id for row in rows}, "the sweeper has each one's files to remove"


def test_cleanup_leaves_a_package_of_somebody_elses_alone(world: World) -> None:
    from sqlalchemy import text

    mine = uuid.uuid4()
    with world.db.app_tenant.begin() as conn:
        conn.exec_driver_sql("SELECT set_config('app.tenant_id', %s, true)", (str(world.tenant_a),))
        user = conn.execute(text("SELECT id FROM assay.users ORDER BY id LIMIT 1")).scalar_one()
        packages.create(
            conn,
            tenant_id=world.tenant_a,
            user_id=user,
            package_id=mine,
            # The fixture's very content, registered by a person: no fixture scan result.
            files=[
                packages.NewFile(
                    "other",
                    packages.PDF,
                    len(worker_fixture.PACKAGE_BODY),
                    worker_fixture.PACKAGE_SHA256,
                )
            ],
            key_for=lambda file: keys.cases_upload_key(mine, file),
            now=conn.execute(text("SELECT now()")).scalar_one(),
        )
    try:
        worker_fixture.cleanup(world.db.app_tenant, world.tenant_a, world.tenant_b)
        assert world.db.row("SELECT status FROM assay.packages WHERE id = %s", mine) == (
            "uploading",
        )
    finally:
        world.db.execute("DELETE FROM assay.package_files WHERE package_id = %s", mine)
        world.db.execute("DELETE FROM assay.packages WHERE id = %s", mine)


# --- The text read back by the session the API uses ----------------------------------------------


def read_back(world: World, package: uuid.UUID, body: bytes = worker_probe.PACKAGE_TEXT) -> str:
    def read(ctx: StorageContext, wanted: uuid.UUID) -> bytes:
        world.s3(ctx).get_object(Bucket=str(ctx.cases_bucket), Key=keys.cases_text_key(wanted))
        return body

    return worker_fixture.package_text(
        world.runner_tss,  # type: ignore[arg-type]
        "isolation",
        world.tenant_a,
        package,
        read=read,
    )


def test_what_the_probe_wrote_is_read_back_only_while_the_package_is_ready(world: World) -> None:
    cases = world.prepare()
    package = uuid.UUID(cases["package"]["package_id"])
    # Before the worker has written it there is nothing to read.
    assert read_back(world, package).startswith("error:")
    world.probe(cases).run()
    assert read_back(world, package) == "allowed"
    assert read_back(world, package, b"something else") == "another_object"
    worker_fixture.cleanup(world.db.app_tenant, world.tenant_a, world.tenant_b)
    assert read_back(world, package) == "error:409:package_not_ready"


def test_the_probes_text_is_fixed_words_and_reads_as_the_fixture_expects() -> None:
    assert worker_probe.PACKAGE_TEXT.startswith(worker_fixture.PACKAGE_TEXT_BEGINS)
    assert set(json.loads(worker_probe.PACKAGE_TEXT)) == {"isolation_test_fixture"}


def test_the_run_reports_the_read_back_and_fails_when_it_is_not_allowed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_isolation.report_package_text("allowed") is True
    assert run_isolation.report_package_text("error:403:x") is False
    said = capsys.readouterr().out.splitlines()
    assert said[0].startswith("PASS  ") and said[1].startswith("FAIL  ")
    assert said[1].endswith("(expected allowed, was error:403:x)")


def test_the_read_back_is_asked_for_before_the_packages_are_withdrawn() -> None:
    from pathlib import Path

    source = Path("scripts/run_isolation.py").read_text(encoding="utf-8")
    body = source[source.index("def run_worker_probe(") : source.index("def run_cognito_clients(")]
    asked = body.index('"action": "package_text"')
    assert body.index("if not results.whole:") < asked < body.index('"action": "worker_cleanup"')
    assert "exit_code) and read_back" in body
