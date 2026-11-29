"""Bedrock is the worker task's alone (build step 6, second half, stage 3a).

The VPC's `bedrock-runtime` endpoint admits one role, the pipeline's worker task, one action
and the catalog's ingest inference profiles with their models. This Lambda's role is not that
role, and its own IAM policy *allows* the same call the worker makes, statement for statement
(owner, 2026-11-28, P4): so the endpoint's policy is the only thing left that can refuse it,
and the test requires that refusal by name.

What is sent, if the endpoint's policy were ever loosened, is the fixed sentence below:
nothing of any tenant's. The profile it is sent to is the stack's default ingest model, from
the function's environment (stack config): no model is named here.

The worker's own side (its one call works; the streaming call, the `global.` form of its
profile, the model's bare ID and the document's storage credentials are refused) is tried by
its probe, as the worker task (`assay_workers.worker.probe`).
"""

from __future__ import annotations

from typing import Any

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError

from tests.isolation.conftest import Env

# Fail fast: an endpoint that cannot be reached must not look like a refusal.
CONFIG = Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 1})
PROMPT = "This is a connectivity check. Reply with the single word: ok"
MAX_TOKENS = 16


def fixed_request(profile: str) -> dict[str, Any]:
    """The whole of what this test would send a model."""
    return {
        "modelId": profile,
        "messages": [{"role": "user", "content": [{"text": PROMPT}]}],
        "inferenceConfig": {"maxTokens": MAX_TOKENS},
    }


def test_the_bedrock_endpoint_refuses_every_role_but_the_worker_task(env: Env) -> None:
    bedrock: Any = boto3.client("bedrock-runtime", region_name=env.region, config=CONFIG)
    with pytest.raises(ClientError) as refused:
        bedrock.converse(**fixed_request(env.bedrock_probe_profile))
    error = refused.value.response.get("Error", {})
    assert error.get("Code") == "AccessDeniedException", error.get("Code")
    # This role's own policy allows the call, so the refusal has to be the endpoint's, and
    # AWS says which policy refused.
    assert "VPC endpoint policy" in str(error.get("Message")), error.get("Message")


def test_the_request_this_test_sends_is_a_fixed_sentence(env: Env) -> None:
    request = fixed_request(env.bedrock_probe_profile)
    assert set(request) == {"modelId", "messages", "inferenceConfig"}
    assert request["messages"] == [{"role": "user", "content": [{"text": PROMPT}]}]
    # A `us.` inference profile, as every model call here must be (BUILD_SPEC.md section 2).
    assert request["modelId"].startswith("us.")
    sent = str(request)
    for value in (str(env.tenant_a), str(env.tenant_b), env.name_prefix, env.account_id):
        assert value not in sent
