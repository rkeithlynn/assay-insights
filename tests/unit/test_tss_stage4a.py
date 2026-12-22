"""Vectors in the Tenant Storage Service's policies and keys (build step 6, second half,
stage 4a; owner, 2026-11-30).

- **P4.** A worker session writes vectors to its tenant's one index and does nothing else with
  vectors. Its object access is still its one document's exact keys.
- **N2.** No session policy carries `DeleteVectors`, the pipeline's included: superseded
  vectors are kept, and nothing deletes one.
- A vector's key is a document, an attempt and a chunk number: IDs and numbers only.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from assay_tss import keys, policies
from assay_tss.models import REQUESTABLE_ACCESS, StorageAccess
from tests.unit.test_tss_policies import (
    ACCOUNT,
    BATCH,
    DOC_1,
    DOC_2,
    REGION,
    TENANT_A,
    TENANT_B,
    actions,
    as_list,
    profile,
    statements,
    worker_policy,
)

VECTOR_ACTIONS = {
    "s3vectors:GetIndex",
    "s3vectors:GetVectors",
    "s3vectors:QueryVectors",
    "s3vectors:ListVectors",
    "s3vectors:PutVectors",
    "s3vectors:DeleteVectors",
}
DELETE = "s3vectors:DeleteVectors"


def vector_statements(policy: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in policy["Statement"] if any(a.startswith("s3vectors:") for a in actions(s))]


# --- P4: the worker writes vectors, and nothing else ---------------------------------------------


def test_a_worker_session_writes_vectors_to_its_tenants_index_and_nothing_else() -> None:
    a = profile(TENANT_A)
    [statement] = vector_statements(worker_policy())
    assert statement == {
        "Effect": "Allow",
        "Action": ["s3vectors:PutVectors"],
        "Resource": a.vector_index_arn(ACCOUNT),
    }
    assert statement["Resource"] == (
        f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{a.vector_bucket}/index/documents"
    )
    # No reading, querying or listing a vector, no deleting one, not even the index's own
    # settings.
    allowed = set().union(*(actions(s) for s in worker_policy()["Statement"]))
    assert allowed & VECTOR_ACTIONS == {"s3vectors:PutVectors"}
    assert not any(action.endswith("*") for action in allowed)


def test_a_worker_sessions_vector_access_is_its_own_tenants_index_only() -> None:
    a, b = profile(TENANT_A), profile(TENANT_B)
    mine = json.dumps(worker_policy())
    assert a.vector_bucket in mine
    assert b.vector_bucket not in mine and str(TENANT_B) not in mine
    [theirs] = vector_statements(worker_policy(tenant=TENANT_B))
    assert theirs["Resource"] == b.vector_index_arn(ACCOUNT)
    # The index itself, named in full: no wildcard, and not the vector bucket.
    [statement] = vector_statements(worker_policy())
    assert "*" not in statement["Resource"]
    assert statement["Resource"].endswith("/index/documents")


def test_the_vector_statement_is_the_same_for_every_document_of_a_tenant() -> None:
    """This is the part of a worker's credentials that is not scoped to its document: S3
    Vectors has no permission narrower than an index (owner, 2026-11-30). Said here so that
    nobody reads the policy as narrower than it is."""
    assert vector_statements(worker_policy(DOC_1)) == vector_statements(worker_policy(DOC_2))
    assert str(DOC_1) not in json.dumps(vector_statements(worker_policy(DOC_1)))


def test_a_worker_sessions_object_access_is_still_its_documents_exact_keys() -> None:
    a = profile(TENANT_A)
    bucket = f"arn:aws:s3:::{a.bucket}"
    policy = worker_policy()
    objects = {
        r
        for s in policy["Statement"]
        for r in as_list(s["Resource"])
        if r.startswith("arn:aws:s3:::")
    }
    assert objects == {
        f"{bucket}/inbox/{BATCH}/{DOC_1}",
        f"{bucket}/originals/{DOC_1}.pdf",
        f"{bucket}/derived/text/{DOC_1}.json",
        f"{bucket}/derived/fields/{DOC_1}.json",
    }
    everything = {r for s in policy["Statement"] for r in as_list(s["Resource"])}
    assert everything - objects == {a.kms_key_arn, a.vector_index_arn(ACCOUNT)}
    assert "*" not in json.dumps(policy)
    assert "rekognition" not in json.dumps(policy)


def test_the_worker_policy_still_allows_nothing_the_role_template_does_not() -> None:
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    template_allows = set().union(*(actions(s) for s in statements(template, "Allow")))
    allowed = set().union(*(actions(s) for s in worker_policy()["Statement"]))
    assert allowed <= template_allows
    assert not allowed & set(policies.TENANT_DENIED_ACTIONS)


def test_the_worker_policy_with_its_vector_statement_fits_the_sts_limit() -> None:
    text = policies.worker_session_policy_json(
        profile(TENANT_A),
        document_id=DOC_1,
        inbox_keys=[keys.inbox_key(BATCH, DOC_1)],
        account_id=ACCOUNT,
    )
    assert len(text) <= policies.SESSION_POLICY_MAX_CHARS
    assert "s3vectors:PutVectors" in text


def test_the_worker_policy_cannot_be_built_without_the_account_of_its_index() -> None:
    """No default: a worker's policy with no vector statement would be a silent change."""
    import inspect

    for function in (policies.worker_session_policy, policies.worker_session_policy_json):
        parameter = inspect.signature(function).parameters["account_id"]
        assert parameter.default is inspect.Parameter.empty
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


# --- N2: nothing deletes a vector ----------------------------------------------------------------


@pytest.mark.parametrize(
    "access", [a for a in REQUESTABLE_ACCESS if a is not StorageAccess.VECTOR_CLEANUP]
)
def test_no_session_policy_but_the_cleanup_sessions_carries_delete_vectors(
    access: StorageAccess,
) -> None:
    """Since 2026-12-22 one kind of session removes vectors: the sweeper's
    (`vector_cleanup`; owner's decision 1c of 2026-12-21), held word for word in
    `test_stale_vectors.py`. Every other kind is as it was."""
    session = policies.session_policy(access, profile(TENANT_A), account_id=ACCOUNT)
    allowed = set().union(*(actions(s) for s in session["Statement"]))
    assert DELETE not in allowed
    assert DELETE not in set().union(*(actions(s) for s in worker_policy()["Statement"]))


def test_a_pipeline_session_reads_and_writes_vectors_and_deletes_none() -> None:
    a = profile(TENANT_A)
    session = policies.session_policy(StorageAccess.PIPELINE, a, account_id=ACCOUNT)
    [statement] = vector_statements(session)
    assert actions(statement) == VECTOR_ACTIONS - {DELETE}
    assert statement["Resource"] == a.vector_index_arn(ACCOUNT)


def test_only_a_pipeline_or_a_worker_session_writes_a_vector() -> None:
    a = profile(TENANT_A)
    for access in (StorageAccess.READ, StorageAccess.UPLOAD):
        session = policies.session_policy(access, a, account_id=ACCOUNT)
        allowed = set().union(*(actions(s) for s in session["Statement"]))
        assert "s3vectors:PutVectors" not in allowed
    read = policies.session_policy(StorageAccess.READ, a, account_id=ACCOUNT)
    [statement] = vector_statements(read)
    assert actions(statement) == set(policies.VECTOR_READ)


def test_the_role_template_is_unchanged_and_still_bounds_every_session() -> None:
    """The tenant role's own template still names deleting a vector: nothing was taken from
    the role, and no tenant stack changes. No session policy passes it on."""
    template = policies.tenant_role_policy(region=REGION, account_id=ACCOUNT)
    [vectors] = [s for s in statements(template, "Allow") if s["Sid"] == "TenantVectors"]
    assert actions(vectors) == VECTOR_ACTIONS


# --- A vector's key ------------------------------------------------------------------------------


def test_a_vectors_key_is_its_document_its_attempt_and_its_chunk() -> None:
    assert keys.vector_key(DOC_1, 1, 0) == f"{DOC_1}/1/000000"
    assert keys.vector_key(DOC_1, 12, 345) == f"{DOC_1}/12/000345"
    assert keys.vector_key(DOC_1, 1, keys.MAX_CHUNK_NUMBER) == f"{DOC_1}/1/999999"
    # A second attempt's vectors never have the first's keys: it overwrites nothing.
    assert keys.vector_key(DOC_1, 1, 0) != keys.vector_key(DOC_1, 2, 0)
    assert keys.vector_key(DOC_1, 1, 0) != keys.vector_key(DOC_2, 1, 0)


def test_the_storage_context_builds_the_same_key() -> None:
    from tests.unit.test_tss_keys import context  # the key tests' own storage context

    ctx = context(StorageAccess.WORKER)
    assert ctx.vector_key(DOC_1, 3, 7) == keys.vector_key(DOC_1, 3, 7)
    with pytest.raises(keys.ReservedId):
        ctx.vector_key(keys.RESERVED_DOCUMENT_ID, 1, 0)


@pytest.mark.parametrize(
    ("attempt", "chunk"),
    [(0, 0), (-1, 0), (1, -1), (1, 1_000_000), (True, 0), (1, True), (1.0, 0), (1, "0"), ("1", 0)],
)
def test_a_vector_key_takes_whole_numbers_only(attempt: Any, chunk: Any) -> None:
    with pytest.raises(keys.InvalidKeyPart):
        keys.vector_key(DOC_1, attempt, chunk)


def test_a_vector_key_takes_a_uuid_and_never_the_reserved_one() -> None:
    with pytest.raises(keys.InvalidKeyPart):
        keys.vector_key("not-a-uuid", 1, 0)  # type: ignore[arg-type]
    with pytest.raises(keys.ReservedId):
        keys.vector_key(keys.RESERVED_DOCUMENT_ID, 1, 0)


def test_a_vector_key_is_read_back_and_nothing_else_is() -> None:
    key = keys.vector_key(DOC_1, 4, 21)
    assert keys.parse_vector_key(key) == (DOC_1, 4, 21)
    for other in (
        "",
        str(DOC_1),
        f"{DOC_1}/4",
        f"{DOC_1}/4/21",  # not six digits
        f"{DOC_1}/0/000021",  # no attempt 0
        f"{DOC_1}/04/000021",
        f"{DOC_1}/4/000021/x",
        f"x/{DOC_1}/4/000021",
        f"{DOC_1}/4/00002a",
        f"{str(DOC_1).upper()}/4/000021",
        "invoice.pdf/1/000000",
    ):
        assert keys.parse_vector_key(other) is None, other


def test_the_isolation_fixtures_vector_key_is_no_chunks_key() -> None:
    """The one vector the isolation tests keep in a test tenant's index is under the reserved
    document ID: it reads as no chunk, and the builder never makes it."""
    key = keys.isolation_fixture_vector_key()
    assert key == f"{keys.RESERVED_DOCUMENT_ID}/1/000000"
    assert keys.parse_vector_key(key) is None
    assert uuid.UUID(key.split("/")[0]) == keys.RESERVED_DOCUMENT_ID
