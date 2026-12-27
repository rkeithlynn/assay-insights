"""The worker probe's checks for a draft package's read (temporary packages, slice 3,
part 1): they pass on a correct system, and each fails when what it guards is broken.

The probe holds a document's grant and no package's. So a package's read must be refused
three ways: by name on everyone's route, and twice by the grant lookup on its own.
"""

from __future__ import annotations

import uuid
from typing import Any

from assay_tss.client import TssRequestError
from assay_tss.models import StorageAccess
from tests.unit.pgtest import requires_db
from tests.unit.test_worker_probe import WORKER, FakeTss, World, failed
from tests.unit.test_worker_probe import world as world  # a fixture

pytestmark = requires_db

BY_NAME = "/resolve refuses the worker (case_read)"
UNDER_ITS_GRANT = "/resolve-worker reads no package under its document's grant"
UNDER_NO_GRANT = "/resolve-worker reads no package under a token no grant has"
PACKAGE_CHECKS = (BY_NAME, UNDER_ITS_GRANT, UNDER_NO_GRANT)


def test_the_three_checks_pass_on_a_correct_system_and_each_is_a_refusal(world: World) -> None:
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == []
    found = {c.name: (c.expected, c.outcome) for c in checks if c.name in PACKAGE_CHECKS}
    assert found == dict.fromkeys(PACKAGE_CHECKS, ("refused", "refused"))


def test_a_storage_service_that_reads_a_package_for_a_documents_grant_fails_both_lookups(
    world: World,
) -> None:
    class Lax(FakeTss):
        def resolve_package_worker(self, package_id: uuid.UUID, token: str) -> Any:
            return object()

    lax = Lax(world.worker_tss._resolver, WORKER)
    problems = failed(world.probe(world.prepare(), tss=lax).run())
    assert [p for p in problems if p.startswith(UNDER_ITS_GRANT)]
    assert [p for p in problems if p.startswith(UNDER_NO_GRANT)]
    assert not [p for p in problems if p.startswith(BY_NAME)]


def test_a_storage_service_that_issues_a_packages_read_by_name_fails_its_check(
    world: World,
) -> None:
    class Lax(FakeTss):
        def resolve(self, tenant_id: uuid.UUID, access: StorageAccess, identity: str) -> Any:
            if access is StorageAccess.CASE_READ:
                return object()
            return super().resolve(tenant_id, access, identity)

    lax = Lax(world.worker_tss._resolver, WORKER)
    problems = failed(world.probe(world.prepare(), tss=lax).run())
    assert [p for p in problems if p.startswith(BY_NAME)]
    assert not [p for p in problems if p.startswith("/resolve-worker reads no package")]


def test_a_refusal_for_another_reason_is_not_taken_for_the_grant_lookups(world: World) -> None:
    """Only the storage service's own "no such grant" counts. A route that refuses the
    worker altogether, or an error, fails the two checks by name: the check would
    otherwise pass with the lookup never reached."""

    class Elsewhere(FakeTss):
        def resolve_package_worker(self, package_id: uuid.UUID, token: str) -> Any:
            raise TssRequestError(403, "access_not_allowed")

    tss = Elsewhere(world.worker_tss._resolver, WORKER)
    checks = world.probe(world.prepare(), tss=tss).run()
    outcomes = {c.name: c.outcome for c in checks if c.name in PACKAGE_CHECKS}
    assert outcomes[UNDER_ITS_GRANT] == outcomes[UNDER_NO_GRANT] == "error:403:access_not_allowed"
    assert outcomes[BY_NAME] == "refused"
