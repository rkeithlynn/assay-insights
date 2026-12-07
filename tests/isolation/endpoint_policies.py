"""Whether the VPC endpoint policies that must refuse this Lambda's role are in effect yet.

A VPC endpoint's policy does not take effect the moment it is set. On 2026-11-29 the Bedrock
endpoint's policy was created at 14:33:44 UTC; this role's call through the endpoint was
still answered at 14:37:22, and the endpoint was refusing by 14:40:20 (CloudTrail). The
isolation tests ran in between, and one of them failed for it.

So before the tests run, `scripts/run_isolation.py` asks this module, through the runner's
`endpoint_policies` action, whether each endpoint refuses this role yet, and waits, up to a
stated limit, until it does. The tests themselves are unchanged: each still makes its call
once and requires the refusal.

What is sent is exactly what the tests send, and nothing of any tenant's: a blank picture to
Textract (`test_textract.blank_png`) and one fixed sentence to Bedrock
(`test_bedrock.fixed_request`). **An answered call is a billed call** (a Textract page, a few
Bedrock tokens) with no `ai_usage` row: it happens only while a policy that was just set is
not yet in effect.

**The S3 Vectors endpoint** (stage 4a; owner, 2026-11-30, N1). Its policy covers tenant
vector buckets only. This role's own IAM policy allows it to read the settings of one index
that does not exist, in a vector bucket that is no tenant's, so the endpoint's policy is what
must refuse that call. While the policy is not in effect yet, S3 Vectors answers that there
is no such bucket: nothing is read, and nothing is billed.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

# The endpoint refused the call, and said that its policy was why.
IN_EFFECT = "refused_by_endpoint_policy"
ALLOWED = "allowed"
# AWS's words when a VPC endpoint's policy is what refused.
ENDPOINT_POLICY_WORDS = "VPC endpoint policy"
ACCESS_DENIED = "AccessDeniedException"


def answer(call: Callable[[], object]) -> str:
    """How one call through an endpoint was answered: `refused_by_endpoint_policy` (the
    policy is in effect), `allowed` (it is not), `refused:<code>` for a refusal that was not
    the endpoint policy's, or `error:<type>` when no answer came. Only the first counts as
    the policy being in effect."""
    try:
        call()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        code = str(error.get("Code", ""))
        if code == ACCESS_DENIED and ENDPOINT_POLICY_WORDS in str(error.get("Message", "")):
            return IN_EFFECT
        return f"refused:{code}"
    except BotoCoreError as exc:
        return f"error:{type(exc).__name__}"
    return ALLOWED


def textract(region: str) -> str:
    from tests.isolation import test_textract

    client: Any = boto3.client("textract", region_name=region, config=test_textract.CONFIG)
    picture = test_textract.blank_png()
    return answer(lambda: client.detect_document_text(Document={"Bytes": picture}))


def bedrock(region: str, profile: str) -> str:
    from tests.isolation import test_bedrock

    client: Any = boto3.client("bedrock-runtime", region_name=region, config=test_bedrock.CONFIG)
    return answer(lambda: client.converse(**test_bedrock.fixed_request(profile)))


def s3vectors(region: str, bucket: str, index: str) -> str:
    from tests.isolation import test_bedrock

    client: Any = boto3.client("s3vectors", region_name=region, config=test_bedrock.CONFIG)
    return answer(lambda: client.get_index(vectorBucketName=bucket, indexName=index))


ENDPOINTS = ("bedrock", "s3vectors", "textract")


def check(
    endpoints: Iterable[str],
    *,
    region: str,
    profile: str,
    vectors_bucket: str = "",
    vectors_index: str = "",
) -> dict[str, str]:
    """One call through each named endpoint. An endpoint that is not one of the three is
    refused here, not tried."""
    answers = {}
    for endpoint in sorted(set(endpoints)):
        if endpoint == "bedrock":
            answers[endpoint] = bedrock(region, profile)
        elif endpoint == "textract":
            answers[endpoint] = textract(region)
        elif endpoint == "s3vectors":
            answers[endpoint] = s3vectors(region, vectors_bucket, vectors_index)
        else:
            raise ValueError("no such endpoint policy to check")
    return answers


def handle(event: dict[str, Any]) -> dict[str, Any]:
    """The runner's `endpoint_policies` action."""
    asked = event.get("endpoints") or list(ENDPOINTS)
    return {
        "ok": True,
        "answers": check(
            [str(name) for name in asked],
            region=os.environ["AWS_REGION"],
            profile=os.environ["BEDROCK_PROBE_PROFILE"],
            vectors_bucket=os.environ["VECTORS_ENDPOINT_CHECK_BUCKET"],
            vectors_index=os.environ["VECTORS_ENDPOINT_CHECK_INDEX"],
        ),
    }
