"""Bedrock is the worker task's and the API task's, and no other role's.

The VPC's `bedrock-runtime` endpoint admits two roles, each by its ARN, for one action
(`bedrock:InvokeModel`):

- the pipeline's worker task, for the catalog's ingest inference profiles with their models
  (build step 6, second half, stage 3a) and for the embedding model (stage 4a);
- the API task, for the catalog's query inference profiles with their models (every model
  with the `query` job since 2026-12-13) and for the embedding model (the demo's head 1,
  2026-12-07).

This Lambda's role is neither. Its own IAM policy *allows* the same calls the worker makes,
statement for statement (owner, 2026-11-28, P4): so the endpoint's policy is the only thing
left that can refuse it, and each test requires that refusal by name.

**What these tests show, and what they do not.** They make one call each as this role and
require the endpoint's refusal. They read neither the endpoint's policy nor the roles it
admits: that the API task's statements admit that role and no other is held by the policy's
own unit tests and by the API role's checks in the isolation run (`tests/isolation/
api_bedrock.py`).

What is sent, if the endpoint's policy were ever loosened, is the fixed sentence below:
nothing of any tenant's. The profile it is sent to is the stack's default ingest model, from
the function's environment (stack config): no model is named here.

The worker's own side (its one call works; the streaming call, the `global.` form of its
profile, the model's bare ID and the document's storage credentials are refused) is tried by
its probe, as the worker task (`assay_workers.worker.probe`).

This Lambda's role holds the worker's statement for the embedding model too (owner,
2026-11-30, P2): the endpoint's policy must refuse that call in the same way. What would be
sent is one fixed sentence; the model is named by the function's environment (stack config
`embeddingModel`).
"""

from __future__ import annotations

import json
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


def test_the_bedrock_endpoint_refuses_a_role_that_is_not_the_worker_task_or_the_api_task(
    env: Env,
) -> None:
    bedrock: Any = boto3.client("bedrock-runtime", region_name=env.region, config=CONFIG)
    with pytest.raises(ClientError) as refused:
        bedrock.converse(**fixed_request(env.bedrock_probe_profile))
    error = refused.value.response.get("Error", {})
    assert error.get("Code") == "AccessDeniedException", error.get("Code")
    # This role's own policy allows the call, so the refusal has to be the endpoint's, and
    # AWS says which policy refused.
    assert "VPC endpoint policy" in str(error.get("Message")), error.get("Message")


def fixed_embedding_request(model_id: str, dimensions: int) -> dict[str, Any]:
    """The whole of what this test would send the embedding model."""
    return {
        "modelId": model_id,
        "contentType": "application/json",
        "accept": "application/json",
        "body": json.dumps({"inputText": PROMPT, "dimensions": dimensions, "normalize": True}),
    }


def test_the_bedrock_endpoint_refuses_the_embedding_model_to_a_role_it_does_not_admit(
    env: Env,
) -> None:
    bedrock: Any = boto3.client("bedrock-runtime", region_name=env.region, config=CONFIG)
    with pytest.raises(ClientError) as refused:
        bedrock.invoke_model(
            **fixed_embedding_request(env.bedrock_embed_model, env.vector_dimensions)
        )
    error = refused.value.response.get("Error", {})
    assert error.get("Code") == "AccessDeniedException", error.get("Code")
    # This role's own policy allows the call, so the refusal has to be the endpoint's.
    assert "VPC endpoint policy" in str(error.get("Message")), error.get("Message")


def test_the_embedding_request_this_test_sends_is_a_fixed_sentence(env: Env) -> None:
    request = fixed_embedding_request(env.bedrock_embed_model, env.vector_dimensions)
    assert set(request) == {"modelId", "contentType", "accept", "body"}
    assert json.loads(request["body"]) == {
        "inputText": PROMPT,
        "dimensions": env.vector_dimensions,
        "normalize": True,
    }
    # The model's own ID: it has no inference profile (BUILD_SPEC.md section 2).
    assert request["modelId"] == env.bedrock_embed_model
    assert not request["modelId"].startswith(("us.", "global."))
    sent = str(request)
    for value in (str(env.tenant_a), str(env.tenant_b), env.name_prefix, env.account_id):
        assert value not in sent


def test_the_request_this_test_sends_is_a_fixed_sentence(env: Env) -> None:
    request = fixed_request(env.bedrock_probe_profile)
    assert set(request) == {"modelId", "messages", "inferenceConfig"}
    assert request["messages"] == [{"role": "user", "content": [{"text": PROMPT}]}]
    # A `us.` inference profile, as every model call here must be (BUILD_SPEC.md section 2).
    assert request["modelId"].startswith("us.")
    sent = str(request)
    for value in (str(env.tenant_a), str(env.tenant_b), env.name_prefix, env.account_id):
        assert value not in sent
