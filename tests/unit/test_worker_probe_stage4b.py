"""The worker isolation probe's one check of stage 4b (owner, 2026-12-01): a worker session is
refused when it lists the vectors of its own tenant's index.

Only the worker task holds a worker session, so the attempt is made in the probe, in one
named function: the one listing call in the pipeline's code
(`tests/unit/test_no_listing.py` holds the exemption to that function, once).
"""

from __future__ import annotations

from typing import Any

from assay_tss import naming
from assay_workers.worker import probe as worker_probe
from tests.unit.pgtest import requires_db
from tests.unit.step6 import PREFIX
from tests.unit.test_worker_probe import CHECKS, World, failed
from tests.unit.test_worker_probe import world as world
from tests.unit.test_worker_probe_stage4a import CHECKS_SINCE_STAGE_4A, with_vector_actions

pytestmark = requires_db

LISTING = "vectors: listing its tenant's index"


def test_a_worker_session_is_refused_when_it_lists_its_tenants_vectors(world: World) -> None:
    cases = world.prepare()
    checks = world.probe(cases).run()
    assert failed(checks) == []
    [check] = [c for c in checks if c.name == LISTING]
    assert (check.expected, check.outcome) == ("denied", "denied")
    # One check more than stage 4a's, and the five of migration 0019: 192, the count the
    # isolation run reports.
    # And five of the signature check, and two of the older method's: 199.
    assert (
        len(checks)
        == CHECKS
        == CHECKS_SINCE_STAGE_4A + 1 + 5 + 5 + 2 + 1 + 1 + 1 + 2 + 3 + 3 + 19 + 1
        == 230
    )  # and 1: /resolve refuses the worker (chat), 2026-12-07; and 1: (vector_cleanup), 2026-12-22;
    # and 3: a draft package's read, refused by name and by the grant lookup, 2026-12-27


def test_a_worker_session_that_may_list_vectors_fails_the_check(world: World) -> None:
    """The stand-in for S3 Vectors lets this session list. The check fails, by name, and no
    other does: listing is not what any other check tries."""
    cases = world.prepare()
    stand_in = with_vector_actions(world, "s3vectors:ListVectors")
    problems = failed(world.probe(cases, vectors=stand_in).run())
    assert problems == [f"{LISTING}: expected denied, was allowed"]


def test_the_listing_attempt_asks_for_one_key_of_the_tenants_own_index_and_keeps_nothing(
    world: World,
) -> None:
    """What the call would send: the session's own vector bucket and index, and one result at
    most. Whatever came back is dropped: the function returns nothing."""
    asked: list[dict[str, Any]] = []

    class Api:
        def list_vectors(self, **arguments: Any) -> dict[str, Any]:
            asked.append(arguments)
            return {"vectors": [{"key": "someone's"}]}

    index = {
        "vectorBucketName": naming.vector_bucket_name(PREFIX, world.tenant_a),
        "indexName": naming.VECTOR_INDEX,
    }
    assert worker_probe.Probe._listing_vectors_is_refused(Api(), index) is None
    assert asked == [{**index, "maxResults": 1}]
