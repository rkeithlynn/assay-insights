"""The tenant pool's MFA switch, set for dev (owner, 2026-12-14).

`tenantMfaRequired: "true"` makes the tenant user pool itself require MFA. It was set only
after an isolation run had shown the move on the replica pool (seven checks, on fee8b9f).
The switch must change one setting of that one pool and nothing else: a user pool cannot be
replaced, because it holds the users.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pulumi
import yaml  # type: ignore[import-untyped]

from assay_infra.auth import Auth
from assay_infra.config import AuthConfig
from tests.unit.conftest import (
    ACCOUNT_ID,
    CREATED,
    REGION,
    SIGN_IN_ARGS,
    after_settled,
    registered,
)
from tests.unit.test_infra_auth_api import AUTH_EVENT_TRIGGER, DNS, FAKE_JWKS

REPO_ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = REPO_ROOT / "infra" / "Pulumi.dev.yaml"
POOL = "aws:cognito/userPool:UserPool"


def test_the_dev_stack_requires_mfa_at_the_tenant_pool() -> None:
    config = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    # Written as the text Pulumi reads as true, and as a real key: not in a comment.
    assert config["assay-platform:tenantMfaRequired"] == "true"


def _auth(prefix: str, *, required: bool) -> Auth:
    return Auth(
        f"{prefix}-auth",
        cfg=AuthConfig(
            tenant_domain_prefix="t-login",
            platform_domain_prefix="p-login",
            tenant_mfa_required=required,
        ),
        dns=DNS,
        **SIGN_IN_ARGS,
        region=REGION,
        account_id=ACCOUNT_ID,
        repo_root=REPO_ROOT,
        auth_event_lambda_arn=AUTH_EVENT_TRIGGER,
        jwks_fetcher=lambda region, pool_id: FAKE_JWKS,
    )


def _by_name(prefix: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Every resource of this test that the mocks were given under a prefix, of whatever
    type, by its name without the prefix. The prefix is taken out of its inputs too (a
    trigger's ARN holds its function's name), so it must be a word found nowhere else."""
    found = {}
    for type_token in sorted({resource.pulumi_resource_type for resource in CREATED}):
        for name, inputs in registered(type_token, f"{prefix}-"):
            plain = json.loads(json.dumps(inputs, sort_keys=True, default=str).replace(prefix, "X"))
            found[name.removeprefix(f"{prefix}-")] = (type_token, plain)
    return found


@pulumi.runtime.test
def test_the_switch_changes_one_setting_of_the_tenant_pool_and_nothing_else() -> Any:
    optional = _auth("mfaopt", required=False)
    required = _auth("mfareq", required=True)

    def check(_: list[Any]) -> None:
        before, after = _by_name("mfaopt"), _by_name("mfareq")
        # The same resources either way: none added, none removed.
        assert sorted(before) == sorted(after)
        # The comparison is not vacuous: both pools, the tenant pool's client, domain and
        # branding, and the pre-token trigger are all among what is compared.
        assert {
            "auth-tenant-pool",
            "auth-platform-pool",
            "auth-tenant-client",
            "auth-tenant-domain",
            "auth-tenant-branding",
            "auth-pre-token-fn",
        } <= set(before)
        changed = {name for name in before if before[name] != after[name]}
        assert changed == {"auth-tenant-pool"}
        was, now = before["auth-tenant-pool"][1], after["auth-tenant-pool"][1]
        differing = {key for key in was.keys() | now.keys() if was.get(key) != now.get(key)}
        assert differing == {"mfaConfiguration"}
        assert (was["mfaConfiguration"], now["mfaConfiguration"]) == ("OPTIONAL", "ON")
        # The authenticator app stays the one factor, and the pool's schema (which can never
        # change) and its deletion protection are as they were.
        assert now["softwareTokenMfaConfiguration"] == {"enabled": True}
        assert now["schemas"] == was["schemas"]
        assert now["deletionProtection"] == "ACTIVE"

    return after_settled(optional.tenant_jwks, required.tenant_jwks).apply(check)


@pulumi.runtime.test
def test_the_platform_pool_requires_mfa_whatever_the_switch_says() -> Any:
    optional = _auth("platopt", required=False)
    required = _auth("platreq", required=True)

    def check(_: list[Any]) -> None:
        for prefix in ("platopt", "platreq"):
            [(name, pool)] = registered(POOL, f"{prefix}-auth-platform-pool")
            assert name == f"{prefix}-auth-platform-pool"
            assert pool["mfaConfiguration"] == "ON"

    return after_settled(optional.tenant_jwks, required.tenant_jwks).apply(check)


def test_a_user_pool_is_protected_so_a_replacement_is_refused() -> None:
    """Pulumi refuses to delete, and so to replace, a protected resource. Both pools are
    made with that option, and with Cognito's own deletion protection."""
    source = (REPO_ROOT / "infra" / "assay_infra" / "auth.py").read_text(encoding="utf-8")
    assert "protected = pulumi.ResourceOptions(parent=self, protect=True)" in source
    pool = source[source.index("self.pool = aws.cognito.UserPool(") :]
    pool = pool[: pool.index("opts=protected,") + len("opts=protected,")]
    assert 'deletion_protection="ACTIVE"' in pool and "mfa_configuration=spec.mfa" in pool
