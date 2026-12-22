"""Who may reach S3 Vectors through the VPC's endpoint (owner, 2026-11-30, N1).

The `s3vectors` interface endpoint has existed since build step 2 with the default policy,
which allows everything. Since stage 4a the pipeline's worker task writes vectors through it,
so its policy now names who may do what, as the Textract and Bedrock endpoints' policies do:

- **A tenant session** (the tenant role, which only the Tenant Storage Service can assume):
  read an index's settings; get, query, list and put vectors. On tenant vector indexes only.
  Not `DeleteVectors`: nothing deletes a vector (superseded vectors are kept), so the action
  is not open through the endpoint to anyone.
- **The provisioning role**: the settings actions its own IAM policy has, on tenant vector
  buckets and their indexes, and listing vector buckets. No vector data action.
- **The isolation test runner** (development stacks only): the three vector data actions its
  own IAM policy allows it, on tenant indexes. It is admitted here on purpose, so that each
  tenant's vector bucket policy stays the thing that refuses it, and the test shows that.

Nobody else, and nothing on any other resource. That last part is what the isolation run
uses to see that the policy is in effect: the runner's own IAM policy allows it to read the
settings of one index that does not exist, in a vector bucket that is no tenant's
(`endpoint_check_index_arn`), and the endpoint must refuse that call by its policy's own
words. A VPC endpoint's policy takes minutes to take effect after it is set, and no check
that depends on it runs before then (`scripts/run_isolation.py`).

Never deleted or recreated: without a policy resource an endpoint allows everything.
"""

from __future__ import annotations

import json

from assay_infra.provisioning import VECTOR_SETTINGS_ACTIONS
from assay_tss import policies
from assay_tss.naming import tenant_pattern

# What the isolation runner's own IAM policy allows it on tenant vector indexes
# (`assay_infra.isolation.PROBE_VECTOR_ACTIONS`): each must be refused by the vector bucket.
RUNNER_VECTOR_ACTIONS = ("s3vectors:ListVectors", "s3vectors:GetVectors", "s3vectors:QueryVectors")
# A tenant session through the endpoint: everything a session policy may carry. Deleting
# is among it since 2026-12-21 (owner): one kind of session, the sweeper's
# `vector_cleanup`, may remove an earlier attempt's vectors. The endpoint cannot tell one
# tenant session from another (each is the tenant role); the session's own policy does, and
# no other kind's carries the action.
TENANT_VECTOR_ACTIONS = (*policies.VECTOR_READ, *policies.VECTOR_PUT, *policies.VECTOR_DELETE)
LIST_VECTOR_BUCKETS = "s3vectors:ListVectorBuckets"
# The one call the isolation runner makes to see that this policy is in effect, and the
# resource it makes it on: no tenant's (the name fits no tenant bucket's pattern), and never
# created. Before the policy is in effect S3 Vectors answers that there is no such bucket.
ENDPOINT_CHECK_ACTION = "s3vectors:GetIndex"
ENDPOINT_CHECK_BUCKET_SUFFIX = "-endpoint-policy-check"
ENDPOINT_CHECK_INDEX = "check"


def endpoint_check_bucket(name_prefix: str) -> str:
    return f"{name_prefix}{ENDPOINT_CHECK_BUCKET_SUFFIX}"


def endpoint_check_index_arn(*, region: str, account_id: str, name_prefix: str) -> str:
    return (
        f"arn:aws:s3vectors:{region}:{account_id}:bucket/{endpoint_check_bucket(name_prefix)}"
        f"/index/{ENDPOINT_CHECK_INDEX}"
    )


def s3vectors_endpoint_policy(
    *,
    region: str,
    account_id: str,
    name_prefix: str,
    tenant_role: str,
    provisioning_role: str,
    isolation_role: str | None = None,
) -> str:
    pattern = tenant_pattern(name_prefix)
    bucket = f"arn:aws:s3vectors:{region}:{account_id}:bucket/{pattern}"
    index = f"{bucket}/index/*"
    if endpoint_check_bucket(name_prefix).startswith(f"{name_prefix}-t-"):
        raise ValueError("the endpoint check's bucket name must be no tenant's")

    def by(role: str) -> dict[str, object]:
        return {"ArnEquals": {"aws:PrincipalArn": role}}

    statements: list[dict[str, object]] = [
        {
            "Sid": "TenantSessionsUseTheirIndex",
            "Effect": "Allow",
            "Principal": "*",
            "Action": list(TENANT_VECTOR_ACTIONS),
            "Resource": index,
            "Condition": by(tenant_role),
        },
        {
            "Sid": "ProvisioningManagesTenantVectorBuckets",
            "Effect": "Allow",
            "Principal": "*",
            "Action": list(VECTOR_SETTINGS_ACTIONS),
            "Resource": [bucket, index],
            "Condition": by(provisioning_role),
        },
        {
            # Listing has no resource to scope to.
            "Sid": "ProvisioningListsVectorBuckets",
            "Effect": "Allow",
            "Principal": "*",
            "Action": LIST_VECTOR_BUCKETS,
            "Resource": "*",
            "Condition": by(provisioning_role),
        },
    ]
    if isolation_role is not None:
        statements.append(
            {
                "Sid": "IsolationRunnerIsRefusedByTheVectorBucket",
                "Effect": "Allow",
                "Principal": "*",
                "Action": list(RUNNER_VECTOR_ACTIONS),
                "Resource": index,
                "Condition": by(isolation_role),
            }
        )
    return json.dumps({"Version": "2012-10-17", "Statement": statements}, separators=(",", ":"))
