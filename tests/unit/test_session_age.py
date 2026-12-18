"""One setting drives a session's two limits (owner, 2026-12-13): the app clients' refresh
token lifetime and the age beyond which the API refuses a tenant token. It stays at 8
hours. And the tenant pool's MFA switch."""

from __future__ import annotations

from pathlib import Path

import pytest

from assay_api.settings import Settings, SettingsError
from assay_infra import auth
from assay_infra.api import TASK_VARIABLES
from assay_infra.config import AuthConfig
from tests.unit.test_api_settings import environment

REPO_ROOT = Path(__file__).resolve().parents[2]


def read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def test_the_refresh_lifetime_stays_at_eight_hours_and_is_the_one_setting() -> None:
    assert auth.REFRESH_TOKEN_HOURS == 8
    # The app clients' refresh tokens last that long ...
    assert "refresh_token_validity=REFRESH_TOKEN_HOURS" in read("infra/assay_infra/auth.py")
    # ... and the API task is handed the same number, in seconds, as its session limit.
    api = read("infra/assay_infra/api.py")
    assert "session_max_age_hours: int = REFRESH_TOKEN_HOURS" in api
    assert '"SESSION_MAX_AGE_SECONDS": str(session_max_age_hours * 3600)' in api
    assert "SESSION_MAX_AGE_SECONDS" in TASK_VARIABLES
    # The number is written once: nowhere else in the program or the API.
    for path in ("infra/assay_infra/api.py", "infra/__main__.py", "api/assay_api/security.py"):
        assert "28800" not in read(path) and "8 * 3600" not in read(path), path


def test_the_api_reads_its_session_limit_and_does_not_start_without_it() -> None:
    assert Settings.from_env(environment()).session_max_age_seconds == 28_800
    assert (
        Settings.from_env(environment(SESSION_MAX_AGE_SECONDS="3600")).session_max_age_seconds
        == 3600
    )
    missing = environment()
    del missing["SESSION_MAX_AGE_SECONDS"]
    with pytest.raises(SettingsError, match="SESSION_MAX_AGE_SECONDS"):
        Settings.from_env(missing)
    for bad in ("0", "-1", "eight hours", "1.5"):
        with pytest.raises(SettingsError, match="SESSION_MAX_AGE_SECONDS"):
            Settings.from_env(environment(SESSION_MAX_AGE_SECONDS=bad))


def test_the_access_token_and_the_idle_timeout_are_as_they_were() -> None:
    """Not changed by this decision: 60-minute access and ID tokens; the idle timeout is the
    stack's `portalIdleTimeoutMinutes`."""
    assert (auth.ACCESS_TOKEN_MINUTES, auth.ID_TOKEN_MINUTES) == (60, 60)


def test_the_tenant_pool_requires_mfa_only_when_the_stack_says_so() -> None:
    assert AuthConfig(tenant_domain_prefix="t", platform_domain_prefix="p").tenant_mfa_required is (
        False
    )
    source = read("infra/assay_infra/auth.py")
    assert 'mfa="ON" if cfg.tenant_mfa_required else "OPTIONAL"' in source
    # The platform pool requires it whatever the stack says.
    assert source.count('mfa="ON",') == 1
    config = read("infra/assay_infra/config.py")
    assert 'tenant_mfa_required=bool(conf.get_bool("tenantMfaRequired"))' in config
