"""`update_tenants.py` lets a tenant stack's AWS provider move to the locked version, alone
(owner, 2026-12-21).

After `pulumi-aws` moved from 7.55.0 to 7.56.0 every tenant's preview showed "update aws
(pulumi:providers:aws) [version]" and nothing else, and the guard refused all six as
unexpected. The provider's `version` is now an allowed change: the provider's own, that one
property, and nothing beside it on the provider.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from assay_tss.provision import program, update
from assay_tss.provision.stack import PlannedChange
from tests.unit.test_update_tenants import STEP_6, change

PROVIDER_TYPE = "pulumi:providers:aws"


def provider(*diffs: str, op: str = "update", type_: str = PROVIDER_TYPE, name: str = "aws") -> Any:
    return change(name, op, *diffs, type_=type_)


def test_the_providers_version_alone_is_allowed() -> None:
    moved = provider("version")
    assert update.unexpected([moved]) == []
    # And beside the two changes build step 6 allowed, each judged by itself.
    assert update.unexpected([*STEP_6, moved]) == []


@pytest.mark.parametrize(
    "refused",
    [
        provider("version", "region"),
        provider("region"),
        provider("version", "defaultTags"),
        provider("version", "assumeRole"),
        provider("version", "endpoints"),
        # An update that changes nothing is no version change.
        provider(),
        provider("version", op="replace"),
        provider("version", op="delete"),
        provider("version", op="create"),
        provider("version", op="create-replacement"),
        # Another resource that is named as the provider is.
        provider("version", type_="aws:s3/bucketV2:BucketV2"),
        provider("version", type_="pulumi:providers:awsx"),
        provider("version", type_="pulumi:providers:random"),
        # The provider under another name, and another provider.
        provider("version", name="default_7_56_0"),
        provider("version", name="aws-east"),
    ],
)
def test_anything_else_of_a_provider_is_refused(refused: PlannedChange) -> None:
    assert update.unexpected([refused]) == [refused]
    # And it refuses the tenant even beside an allowed version change.
    assert refused in update.unexpected([provider("version"), refused])


def test_a_version_change_admits_no_other_resources_change() -> None:
    """ "Alone": what else a provider's move could bring is still judged by itself."""
    for other in (
        change("bucket-policy", "update", "policy"),
        change("key", "update", "policy"),
        change("vector-index", "replace"),
        change("bucket", "update", "tags"),
        change("malware-protection", "update", "role"),
    ):
        assert update.unexpected([provider("version"), other]) == [other]


def test_the_allowed_list_is_exactly_these_three_and_the_cases_buckets_creations() -> None:
    assert dict(update.ALLOWED_CHANGES) == {
        ("bucket-cors", "create"): None,
        ("malware-protection", "update"): frozenset({"protectedResource"}),
        ("aws", "update"): frozenset({"version"}),
        # The cases bucket (owner, 2026-12-27): eight resources, each created and no more.
        ("cases-bucket", "create"): None,
        ("cases-bucket-ownership", "create"): None,
        ("cases-bucket-public-access", "create"): None,
        ("cases-bucket-encryption", "create"): None,
        ("cases-bucket-policy", "create"): None,
        ("cases-bucket-lifecycle", "create"): None,
        ("cases-bucket-cors", "create"): None,
        ("cases-malware-protection", "create"): None,
    }
    assert (update.PROVIDER, update.PROVIDER_TYPE) == ("aws", PROVIDER_TYPE)


def test_the_name_is_the_tenant_programs_own_provider() -> None:
    """The program makes one explicit AWS provider, under the name the guard allows."""
    import inspect

    assert f'aws.Provider("{update.PROVIDER}"' in inspect.getsource(program)


class Stacks:
    def __init__(self, changes: list[PlannedChange]) -> None:
        self.changes = changes
        self.applied: list[list[str]] = []

    def plan(self, tenant_id: uuid.UUID) -> list[PlannedChange]:
        return self.changes

    def apply(self, tenant_id: uuid.UUID, urns: Any) -> Any:
        self.applied.append(list(urns))
        raise RuntimeError("the names are not checked in this test")


def test_the_update_targets_the_provider_and_nothing_else() -> None:
    moved = provider("version")
    stacks = Stacks([moved])
    # The stand-in stops after the apply was asked for: what matters is what it was given.
    assert update.update_tenant(None, stacks, uuid.uuid4(), apply=True) is False  # type: ignore[arg-type]
    assert stacks.applied == [[moved.urn]]


def test_a_preview_of_a_version_change_applies_nothing_and_ends_well() -> None:
    stacks = Stacks([provider("version")])
    assert update.update_tenant(None, stacks, uuid.uuid4(), apply=False) is True  # type: ignore[arg-type]
    assert stacks.applied == []


def test_a_refused_provider_change_applies_nothing() -> None:
    stacks = Stacks([provider("version", "region")])
    assert update.update_tenant(None, stacks, uuid.uuid4(), apply=True) is False  # type: ignore[arg-type]
    assert stacks.applied == []
