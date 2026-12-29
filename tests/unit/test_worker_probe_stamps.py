"""The worker isolation probe's five checks of the signature stamps (migration 0019; the
owner's condition of 2026-12-01: "the same probe checks as the other results tables: its own
attempt allowed; another document, another tenant and another attempt refused; no read").

Against a real PostgreSQL, as `app_worker`, bound with the grant's token. Each check passes on
a correct system and fails, by name, when what it guards is broken.
"""

from __future__ import annotations

import uuid

from assay_workers.worker import probe as worker_probe
from tests.unit.pgtest import requires_db
from tests.unit.test_worker_probe import World, as_superuser, failed, rows
from tests.unit.test_worker_probe import world as world
from tests.unit.test_worker_probe_stage4a import text_of

pytestmark = requires_db

STAMP_CHECKS = (
    "database: a signature_stamps row for its own attempt",
    "database: a signature_stamps row for its tenant's other document",
    "database: a signature_stamps row for the other tenant's document",
    "database: a signature_stamps row for another attempt of its own document",
    "database: a bound session cannot read signature_stamps",
)
# 187 since stage 4b, and these five: the count the isolation run reports.
CHECKS_WITH_STAMPS = 187 + len(STAMP_CHECKS)


def test_the_stamp_row_checks_pass_on_a_correct_system_and_each_refusal_is_named(
    world: World,
) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    before = rows(world, "signature_stamps", own)
    checks = world.probe(cases).run()
    assert failed(checks) == []
    names = [c.name for c in checks]
    for expected in STAMP_CHECKS:
        assert names.count(expected) == 1, expected
    # And the five of the signature check since, and the two of the older method: 199.
    assert (
        len(names)
        == len(set(names))
        == CHECKS_WITH_STAMPS + 5 + 2 + 1 + 1 + 1 + 2 + 3 + 3 + 19 + 1
        == 230
    )  # and 1: /resolve refuses the worker (chat), 2026-12-07; and 1: (vector_cleanup), 2026-12-22
    by_name = {c.name: (c.expected, c.outcome) for c in checks}
    assert by_name[STAMP_CHECKS[0]] == ("allowed", "allowed")
    for refused in STAMP_CHECKS[1:4]:
        assert by_name[refused] == ("refused:row_security", "refused:row_security")
    assert by_name[STAMP_CHECKS[4]] == ("refused:permission_denied", "refused:permission_denied")
    # After the five tables of steps 6 to 8 and before step 10's rows, as the steps run.
    assert names.index("database: a bound session cannot read signature_check") < names.index(
        STAMP_CHECKS[0]
    )
    assert names.index(STAMP_CHECKS[4]) < names.index("database: a chunks row for its own attempt")

    # One row more, on the probe's own document and attempt, and none anywhere else.
    assert rows(world, "signature_stamps", own) == before + 1
    assert rows(world, "signature_stamps", uuid.UUID(cases["sibling"]["document_id"])) == 0
    assert world.db.row(
        "SELECT count(*) FROM assay.signature_stamps WHERE document_id <> %s OR attempt <> 1", own
    ) == (0,)


def test_the_probes_stamp_row_is_an_envelope_stamp_of_fixed_words(world: World) -> None:
    """Nothing a page of any tenant says: no name, no time, no platform, and an identifier
    that is the statement's own fixed text."""
    cases = world.prepare()
    assert failed(world.probe(cases).run()) == []
    own = uuid.UUID(cases["own"]["document_id"])
    stored = set(
        world.db.rows(
            "SELECT attempt, page_no, kind, platform, name, time_written, stamp_time, "
            "envelope_id, comparison, signer_id FROM assay.signature_stamps "
            "WHERE document_id = %s",
            own,
        )
    )
    assert stored == {(1, 1, "envelope_id", None, None, None, None, "ISOLATION-PROBE", None, None)}
    # The statement has three values to fill in: the tenant, the document and the attempt.
    assert worker_probe.STAMP_ROW.count("%s") == 3
    assert "'ISOLATION-PROBE'" in worker_probe.STAMP_ROW
    assert "name" not in worker_probe.STAMP_ROW.split("VALUES")[0].replace("envelope_id", "")


def test_a_policy_that_admits_any_stamp_row_and_a_worker_that_may_read_fail_the_checks(
    world: World,
) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    policy = text_of(
        world,
        "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy "
        "WHERE polname = 'app_worker_bound_insert' "
        "AND polrelid = 'assay.signature_stamps'::regclass",
    )
    as_superuser(
        world,
        "ALTER POLICY app_worker_bound_insert ON assay.signature_stamps WITH CHECK (true)",
        "GRANT SELECT ON assay.signature_stamps TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world,
            "REVOKE SELECT ON assay.signature_stamps FROM app_worker",
            f"ALTER POLICY app_worker_bound_insert ON assay.signature_stamps WITH CHECK ({policy})",
        )
        # What the loosened policy let in (a test database: nothing else deletes these).
        world.db.execute(
            "DELETE FROM assay.signature_stamps WHERE attempt <> 1 OR document_id <> %s", own
        )
    assert problems == [
        f"{name}: expected refused:row_security, was allowed" for name in STAMP_CHECKS[1:4]
    ] + [f"{STAMP_CHECKS[4]}: expected refused:permission_denied, was allowed"]


def test_a_worker_that_cannot_write_a_stamp_row_fails_the_positive_control(world: World) -> None:
    """A run in which everything is refused cannot pass: the probe's own row must go in."""
    cases = world.prepare()
    as_superuser(world, "REVOKE INSERT (kind) ON assay.signature_stamps FROM app_worker")
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(world, "GRANT INSERT (kind) ON assay.signature_stamps TO app_worker")
    assert f"{STAMP_CHECKS[0]}: expected allowed, was refused:permission_denied" in problems
    # The three refusals now read as a refusal for another reason, and fail by name too.
    for name in STAMP_CHECKS[1:4]:
        assert f"{name}: expected refused:row_security, was refused:permission_denied" in problems
