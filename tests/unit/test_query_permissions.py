"""The query's permissions (owner, 2026-12-07): the API task role's Bedrock policy, the
Bedrock endpoint's policy with the API role, the stack setting, and the storage service's
`chat` access. Made-up ARNs: no model ID is written here."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

from assay_api.routes.chat import S3ChatLog
from assay_infra.config import (
    ApiConfig,
    CatalogModel,
    ModelsConfig,
    no_api_query_models_setting,
    validate_api_query,
)
from assay_infra.pipeline import BedrockProfile, BedrockProfileError, bedrock_endpoint_policy
from assay_infra.query_policy import api_query_policy
from assay_tss import keys
from assay_tss.models import REQUESTABLE_ACCESS, StorageAccess
from assay_tss.policies import session_policy
from tests.unit.step6 import context
from tests.unit.test_tss_policies import profile as tss_profile

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = "123456789012"
ENDPOINT = "vpce-0123456789abcdef0"
QUERY = BedrockProfile(
    arn=f"arn:aws:bedrock:us-east-1:{ACCOUNT}:inference-profile/us.example.query-model",
    model_arns=(
        "arn:aws:bedrock:us-east-1::foundation-model/example.query-model",
        "arn:aws:bedrock:us-west-2::foundation-model/example.query-model",
    ),
)
INGEST = BedrockProfile(
    arn=f"arn:aws:bedrock:us-east-1:{ACCOUNT}:inference-profile/us.example.ingest-model",
    model_arns=("arn:aws:bedrock:us-east-2::foundation-model/example.ingest-model",),
)
EMBED = "arn:aws:bedrock:us-east-1::foundation-model/example.embed-model"
WORKER = f"arn:aws:iam::{ACCOUNT}:role/assay-dev-pipeline-worker-task-role"
API = f"arn:aws:iam::{ACCOUNT}:role/assay-dev-api-task-role"


def statements(policy: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = json.loads(policy)["Statement"]
    return found


def resources(statement: dict[str, Any]) -> set[str]:
    value = statement["Resource"]
    return {value} if isinstance(value, str) else set(value)


def test_the_api_may_invoke_only_its_query_models_through_the_endpoint() -> None:
    found = statements(api_query_policy([QUERY], EMBED, ENDPOINT))
    assert {s["Action"] for s in found} == {"bedrock:InvokeModel"}
    assert all(s["Effect"] == "Allow" for s in found)
    assert all(s["Condition"]["StringEquals"]["aws:SourceVpce"] == ENDPOINT for s in found)
    allowed = set().union(*(resources(s) for s in found))
    assert allowed == {QUERY.arn, *QUERY.model_arns, EMBED}
    # The models in the profile's Regions only through that profile.
    for s in found:
        if resources(s) <= set(QUERY.model_arns):
            assert s["Condition"]["StringEquals"]["bedrock:InferenceProfileArn"] == QUERY.arn
    text = json.dumps(found)
    assert "InvokeModelWithResponseStream" not in text and INGEST.arn not in text
    with pytest.raises(BedrockProfileError):
        api_query_policy([], EMBED, ENDPOINT)


def test_the_endpoint_admits_exactly_the_worker_and_the_api_roles() -> None:
    found = statements(
        bedrock_endpoint_policy(
            worker_role=WORKER,
            profiles=[INGEST],
            embedding_model=EMBED,
            api_role=API,
            query_profiles=[QUERY],
        )
    )
    principals = {s["Condition"]["ArnEquals"]["aws:PrincipalArn"] for s in found}
    assert principals == {WORKER, API}
    assert {s["Action"] for s in found} == {"bedrock:InvokeModel"}
    by_api = set().union(
        *(resources(s) for s in found if s["Condition"]["ArnEquals"]["aws:PrincipalArn"] == API)
    )
    assert by_api == {QUERY.arn, *QUERY.model_arns, EMBED}
    # The worker's statements are as they were without the API.
    alone = statements(
        bedrock_endpoint_policy(worker_role=WORKER, profiles=[INGEST], embedding_model=EMBED)
    )
    assert [s for s in found if s["Condition"]["ArnEquals"]["aws:PrincipalArn"] == WORKER] == alone
    with pytest.raises(BedrockProfileError):
        bedrock_endpoint_policy(
            worker_role=WORKER, profiles=[INGEST], embedding_model=EMBED, api_role=API
        )


def catalog(*jobs: tuple[str, tuple[str, ...]]) -> ModelsConfig:
    return ModelsConfig(
        default_ingest_model=jobs[0][0],
        default_query_model=jobs[0][0],
        catalog_profiles=tuple(p for p, _ in jobs),
        catalog=tuple(
            CatalogModel(
                profile_id=p, jobs=j, price_in="1", price_out="1", name=p, strict_tools=False
            )
            for p, j in jobs
        ),
    )


def test_the_api_query_profiles_must_be_catalog_query_models_named_once() -> None:
    models = catalog(
        ("us.example.query-model", ("query",)), ("us.example.ingest-model", ("ingest",))
    )
    ok = ApiConfig(review_many_max=50, query_profiles=("us.example.query-model",))
    assert validate_api_query(ok, models) is ok
    for bad in (
        ("us.example.ingest-model",),
        ("us.example.missing",),
        ("us.example.query-model",) * 2,
    ):
        with pytest.raises(ValueError, match="apiQueryModels"):
            validate_api_query(ApiConfig(review_many_max=50, query_profiles=bad), models)
    # Since 2026-12-13 (owner) the API's profiles are the catalog's query models, and the
    # list `apiQueryModels` is no longer a setting: a stack that still has it is told so.
    assert models.query_profiles == ("us.example.query-model",)
    no_api_query_models_setting(None)
    with pytest.raises(ValueError, match="no longer a setting"):
        no_api_query_models_setting(["us.example.query-model"])


def test_the_dev_stack_lets_the_api_call_every_catalog_query_model() -> None:
    config = yaml.safe_load((REPO_ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8"))[
        "config"
    ]
    # The list is gone (owner, 2026-12-13): the API may call every entry with the query job.
    assert "assay-platform:apiQueryModels" not in config
    catalog_query = [
        m["profileId"] for m in config["assay-platform:aiModels"] if "query" in m["jobs"]
    ]
    assert len(catalog_query) == len(config["assay-platform:aiModels"]) == 5
    # The cap per question is the stack's, a dollar.
    assert config["assay-platform:questionCostCap"] == "1.00"


def test_the_chat_access_writes_under_chat_only() -> None:
    assert StorageAccess.CHAT in REQUESTABLE_ACCESS
    ctx = context(uuid.uuid4(), StorageAccess.CHAT)
    profile = tss_profile(uuid.uuid4())
    policy = session_policy(StorageAccess.CHAT, profile, account_id=ACCOUNT)
    found = policy["Statement"]
    assert found == [
        {
            "Effect": "Allow",
            "Action": ["s3:PutObject"],
            "Resource": f"arn:aws:s3:::{profile.bucket}/{keys.CHAT_PREFIX}*",
        },
        {"Effect": "Allow", "Action": ["kms:GenerateDataKey"], "Resource": profile.kms_key_arn},
    ]
    with pytest.raises(ValueError, match="CHAT context"):
        S3ChatLog().put(context(uuid.uuid4(), StorageAccess.READ), "chat/a/b.json", b"{}")
    with pytest.raises(ValueError, match="CHAT context"):
        S3ChatLog().put(ctx, "originals/x.pdf", b"{}")
