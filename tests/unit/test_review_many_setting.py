"""`reviewManyMax` (owner, 2026-12-03): the most documents one request may mark as reviewed
is a setting of the stack, not a number in code. Stack config, validated by the Pulumi
program, handed to the API task's environment as `REVIEW_MANY_MAX`, read by the API at
startup."""

from __future__ import annotations

from pathlib import Path

import pytest

from assay_api import ingestion_read
from assay_api.settings import Settings, SettingsError
from assay_infra import config
from assay_infra.api import TASK_VARIABLES, TaskEnvironmentError, check_environment
from tests.unit.test_api_settings import environment
from tests.unit.test_infra_auth_api import _task_environment

ROOT = Path(__file__).resolve().parents[2]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_the_stack_must_set_it_and_dev_sets_it_to_one_page_of_the_list() -> None:
    assert 'conf.require_int("reviewManyMax")' in read("infra/assay_infra/config.py")
    assert 'assay-platform:reviewManyMax: "50"' in read("infra/Pulumi.dev.yaml")
    # The screen selects from one page of the history, and a page has at most this many
    # rows: the dev stack's value is that number.
    assert ingestion_read.MAX_PAGE_SIZE == ingestion_read.PAGE_SIZE == 50


@pytest.mark.parametrize("value", [1, 50, 500])
def test_a_value_within_its_range_is_taken(value: int) -> None:
    assert config.validate_api(config.ApiConfig(review_many_max=value)).review_many_max == value


@pytest.mark.parametrize("value", [0, -1, 501, 10_000])
def test_a_value_outside_its_range_fails_the_preview(value: int) -> None:
    assert config.REVIEW_MANY_MAX_RANGE == (1, 500)
    with pytest.raises(ValueError, match="reviewManyMax"):
        config.validate_api(config.ApiConfig(review_many_max=value))


def test_the_program_hands_it_to_the_api_task() -> None:
    assert "REVIEW_MANY_MAX" in TASK_VARIABLES
    assert "review_many_max=config.api.review_many_max" in read("infra/__main__.py")
    assert '"REVIEW_MANY_MAX": str(review_many_max)' in read("infra/assay_infra/api.py")
    # A task definition is never built without it.
    env = _task_environment()
    del env["REVIEW_MANY_MAX"]
    with pytest.raises(TaskEnvironmentError, match="REVIEW_MANY_MAX"):
        check_environment(env)


def test_the_api_reads_it_at_startup_and_passes_it_to_the_app() -> None:
    assert Settings.from_env(environment(REVIEW_MANY_MAX="50")).review_many_max == 50
    assert Settings.from_env(environment(REVIEW_MANY_MAX="7")).review_many_max == 7
    assert "review_many_max=settings.review_many_max" in read("api/assay_api/app.py")


@pytest.mark.parametrize("value", ["", "0", "-3", "many", "5.5", " 50"])
def test_the_api_does_not_start_with_a_value_that_is_no_whole_number(value: str) -> None:
    with pytest.raises(SettingsError):
        Settings.from_env(environment(REVIEW_MANY_MAX=value))


def test_the_api_does_not_start_without_it() -> None:
    env = environment()
    env.pop("REVIEW_MANY_MAX", None)
    with pytest.raises(SettingsError):
        Settings.from_env(env)
