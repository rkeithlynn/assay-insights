"""The API task role's Bedrock permission for answering questions (owner, 2026-12-07)."""

from __future__ import annotations

from collections.abc import Sequence

from assay_infra.pipeline import (
    BedrockProfile,
    BedrockProfileError,
    _json,
    bedrock_statements,
    embedding_statement,
)


def api_query_policy(
    query_profiles: Sequence[BedrockProfile], embedding_model: str, bedrock_endpoint: str
) -> str:
    """The API task role's Bedrock permission (owner, 2026-12-07): `InvokeModel` on its query
    profiles (and their models where a profile routes a call, only through that profile)
    and on the embedding model, only through the VPC's `bedrock-runtime` endpoint. No
    streaming call, no other model."""
    if not query_profiles:
        raise BedrockProfileError("the API's query policy needs at least one query profile")
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                *bedrock_statements("ApiCallsQueryModels", query_profiles, bedrock_endpoint),
                embedding_statement("ApiCallsEmbeddingModel", embedding_model, bedrock_endpoint),
            ],
        }
    )
