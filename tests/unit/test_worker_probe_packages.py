"""The worker probe's checks for a draft package's read (temporary packages, slice 3,
parts 1 and 2a): they pass on a correct system, and each fails when what it guards is broken.

The probe holds a document's grant and no package's. So a package's read must be refused
three ways: by name on everyone's route, and twice by the grant lookup on its own.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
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
        def resolve(
            self,
            tenant_id: uuid.UUID,
            access: StorageAccess,
            identity: str,
            *,
            package_id: uuid.UUID | None = None,
        ) -> Any:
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


# --- The package binding in the database (part 2a; migration 0039) -------------------------------

UNBOUND = "database: an unbound session is bound to no package"
DOCUMENT_TOKEN = "database: its document's token binds no package"
DOCUMENT_BOUND = "database: a session bound to its document is bound to no package"
BINDING_CHECKS = (UNBOUND, DOCUMENT_TOKEN, DOCUMENT_BOUND)
DEFINITION = "SELECT pg_get_functiondef(%s::regprocedure)"


def test_the_binding_checks_pass_on_a_correct_system(world: World) -> None:
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == []
    found = {c.name: (c.expected, c.outcome) for c in checks if c.name in BINDING_CHECKS}
    assert found == {
        UNBOUND: ("none", "none"),
        DOCUMENT_TOKEN: ("refused", "refused"),
        DOCUMENT_BOUND: ("none", "none"),
    }


def _broken(world: World, signature: str, body: str) -> Iterator[None]:
    """The function replaced by one that checks nothing, and then put back exactly as it
    was found."""
    found = world.db.row(DEFINITION, signature)
    assert found is not None
    world.db.execute(body)
    try:
        yield
    finally:
        world.db.execute(found[0])


def test_a_session_that_is_bound_to_a_package_without_a_grant_fails_two_checks(
    world: World,
) -> None:
    lax = (
        "CREATE OR REPLACE FUNCTION pipeline.bound_package() RETURNS uuid LANGUAGE sql STABLE "
        "SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$ SELECT gen_random_uuid() $$"
    )
    for _ in _broken(world, "pipeline.bound_package()", lax):
        problems = failed(world.probe(world.prepare()).run())
    assert [p for p in problems if p.startswith(UNBOUND)] == [
        f"{UNBOUND}: expected none, was a package"
    ]
    assert [p for p in problems if p.startswith(DOCUMENT_BOUND)]
    assert not [p for p in problems if p.startswith(DOCUMENT_TOKEN)]
    assert failed(world.probe(world.prepare()).run()) == []


def test_a_binding_that_takes_a_documents_token_fails_its_check(world: World) -> None:
    lax = (
        "CREATE OR REPLACE FUNCTION pipeline.bind_package_worker(p_package uuid, p_token text) "
        "RETURNS uuid LANGUAGE sql VOLATILE SECURITY DEFINER "
        "SET search_path = pg_catalog, pg_temp AS $$ SELECT p_package $$"
    )
    for _ in _broken(world, "pipeline.bind_package_worker(uuid, text)", lax):
        problems = failed(world.probe(world.prepare()).run())
    assert [p for p in problems if p.startswith(DOCUMENT_TOKEN)] == [
        f"{DOCUMENT_TOKEN}: expected refused, was allowed"
    ]
    assert failed(world.probe(world.prepare()).run()) == []


def test_a_binding_refused_for_another_reason_is_not_taken_for_its_own_refusal(
    world: World,
) -> None:
    """Without EXECUTE the call is refused too, by the database and not by the function: the
    check must say so, or it would pass with the function never reached."""
    world.db.execute(
        "REVOKE EXECUTE ON FUNCTION pipeline.bind_package_worker(uuid, text) FROM app_worker"
    )
    try:
        checks = world.probe(world.prepare()).run()
    finally:
        world.db.execute(
            "GRANT EXECUTE ON FUNCTION pipeline.bind_package_worker(uuid, text) TO app_worker"
        )
    outcomes = {c.name: c.outcome for c in checks if c.name in BINDING_CHECKS}
    assert outcomes[DOCUMENT_TOKEN] == "refused:otherwise"
