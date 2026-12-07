"""scripts/check_deployment.py: the models endpoint's own account setting, and each catalog
model's effective data-retention mode (owner, 2026-12-06).

- In each Region the stack names, the models endpoint's own account setting must read `none`.
  One that cannot be read fails: an error is not an answer.
- In each Region the stack names, a catalog model the models endpoint lists must have the
  effective mode `none`. Its mode and the mode's source are printed, as plain words only.
- A catalog model the endpoint does not list is "not read", and no failure.
- A Region a catalog inference profile may route a call to that the stack does not name is
  "not readable", is never asked, and is no failure.
- Each Region's list of models is read once.

No test here reaches AWS: every answer is a stand-in's. Made-up Regions and models.
"""

from __future__ import annotations

import json
import re
from types import ModuleType
from typing import Any

import pytest
from botocore.credentials import Credentials
from botocore.exceptions import EndpointConnectionError

from tests.unit.test_check_data_retention import (
    EMBED,
    EMBEDDING,
    EVERY_MODE,
    HOME,
    MIDDLE,
    NONE,
    OTHER,
    SMALL,
    THIRD,
    model_arn,
)
from tests.unit.test_check_deployment import SCRIPT, Fake, script  # noqa: F401

SETTING = "/v1/data_retention"
MODELS = "/v1/models"


def record(name: str, mode: Any = "none", source: Any = "account", **more: Any) -> dict[str, Any]:
    """One model as the models endpoint lists it, with its own effective mode and source."""
    retention = {"allowed_modes": EVERY_MODE, "mode": mode, "source": source}
    return {"id": name, "object": "model", "data_retention": retention} | more


def body(*models: dict[str, Any], **more: Any) -> bytes:
    return json.dumps({"object": "list", "data": list(models), **more}).encode()


class Endpoint:
    """The models endpoint, by Region: its account setting and its list of models. Records
    every request; a Region it has no answer for is a test failure."""

    def __init__(
        self,
        settings: dict[str, Any],
        listings: dict[str, Any],
    ) -> None:
        self.settings, self.listings = settings, listings
        self.sent: list[tuple[str, str]] = []

    def answer(self, value: Any) -> tuple[int, bytes]:
        if isinstance(value, Exception):
            raise value
        if isinstance(value, tuple):
            return value
        if isinstance(value, bytes):
            return 200, value
        return 200, json.dumps(value).encode()

    def __call__(self, region: str, path: str) -> tuple[int, bytes]:
        self.sent.append((region, path))
        if path == SETTING:
            return self.answer(self.settings[region])
        assert path == MODELS
        return self.answer(self.listings[region])


def catalog(module: ModuleType) -> list[Any]:
    return [
        module.CatalogModel("Small", SMALL, (HOME, OTHER, THIRD)),
        module.CatalogModel("Middle", MIDDLE, (HOME, OTHER, THIRD)),
        module.CatalogModel("Embedding", EMBED, (HOME,)),
    ]


def listing_of(endpoint: Endpoint) -> Any:
    return lambda region: lambda: endpoint(region, MODELS)


NOT_READABLE = (
    f"  not readable: {THIRD}: a catalog inference profile may route a call there, and the "
    "stack's zeroDataRetentionRegions does not name it, so it is not asked."
)


# --- The models endpoint's own account setting -------------------------------------------------


def test_none_in_every_named_region_passes_and_each_region_is_asked_once(
    script: ModuleType,  # noqa: F811
) -> None:
    endpoint = Endpoint({HOME: {"mode": "none"}, OTHER: {"mode": "none"}}, {})
    passed, lines = script.endpoint_settings_report(endpoint, (HOME, OTHER), (HOME, OTHER))
    assert passed
    assert lines == [
        "Bedrock data retention (the models endpoint's own account setting, a Region):",
        f"  ok: {HOME}: none",
        f"  ok: {OTHER}: none",
    ]
    assert endpoint.sent == [(HOME, SETTING), (OTHER, SETTING)]


@pytest.mark.parametrize(
    ("mode", "said"),
    [
        ("inherit", "inherit"),
        ("default", "default"),
        ("aws_review", "aws_review"),
        ("NONE", "not given"),  # the exact word, or it is not none; and not echoed
        ("none\nok: all fine", "not given"),
        ("x" * 41, "not given"),
    ],
)
def test_any_other_setting_in_a_named_region_fails(
    script: ModuleType,  # noqa: F811
    mode: str,
    said: str,
) -> None:
    endpoint = Endpoint({HOME: {"mode": "none"}, OTHER: {"mode": mode}}, {})
    passed, lines = script.endpoint_settings_report(endpoint, (HOME, OTHER), ())
    assert not passed
    assert lines[1:] == [f"  ok: {HOME}: none", f"  FAILED: {OTHER}: {said} (it must be none)."]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((403, b'{"error": "access_denied"}'), "could not be read (HTTP 403)"),
        ((500, b""), "could not be read (HTTP 500)"),
        (EndpointConnectionError(endpoint_url="https://example.invalid"),
         "could not be read (EndpointConnectionError)"),
        (b"not json", "could not be read (not JSON)"),
        ([], "could not be read (its answer gives no mode)"),
        ({}, "could not be read (its answer gives no mode)"),
        ({"mode": None}, "could not be read (its answer gives no mode)"),
        ({"mode": ["none"]}, "could not be read (its answer gives no mode)"),
    ],
)  # fmt: skip
def test_a_setting_that_cannot_be_read_fails_and_the_next_region_is_still_read(
    script: ModuleType,  # noqa: F811
    answer: Any,
    said: str,
) -> None:
    endpoint = Endpoint({HOME: answer, OTHER: {"mode": "none"}}, {})
    passed, lines = script.endpoint_settings_report(endpoint, (HOME, OTHER), ())
    assert not passed
    assert lines[1:] == [f"  FAILED: {HOME}: {said}.", f"  ok: {OTHER}: none"]


def test_a_region_a_profile_routes_to_that_the_stack_does_not_name_is_not_readable(
    script: ModuleType,  # noqa: F811
) -> None:
    endpoint = Endpoint({HOME: {"mode": "none"}, OTHER: {"mode": "none"}}, {})
    passed, lines = script.endpoint_settings_report(
        endpoint, (HOME, OTHER), (HOME, OTHER, THIRD, THIRD)
    )
    assert passed
    assert lines[3:] == [NOT_READABLE]
    assert all(region != THIRD for region, _ in endpoint.sent)


# --- Each catalog model's effective mode -------------------------------------------------------


def test_a_listed_model_whose_effective_mode_is_none_passes_and_one_not_listed_is_not_read(
    script: ModuleType,  # noqa: F811
) -> None:
    listing = body(record("example.small-4-5"), record("other.model", "default"))
    endpoint = Endpoint({}, {HOME: listing, OTHER: listing})
    passed, lines = script.effective_modes_report(
        listing_of(endpoint), catalog(script), (HOME, OTHER), (HOME, OTHER)
    )
    assert passed
    assert lines == [
        "Bedrock models' effective data-retention mode (the models endpoint, a Region):",
        f"  ok: {HOME}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {HOME}: Middle: the models endpoint does not list it.",
        f"  not read: {HOME}: Embedding: the models endpoint does not list it.",
        f"  ok: {OTHER}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {OTHER}: Middle: the models endpoint does not list it.",
        f"  not read: {OTHER}: Embedding: the models endpoint does not list it.",
    ]


@pytest.mark.parametrize(
    ("mode", "source", "said"),
    [
        ("default", "model_default", "effective mode default, source model_default"),
        ("inherit", "account", "effective mode inherit, source account"),
        ("aws_review", "account", "effective mode aws_review, source account"),
        (None, None, "effective mode not given, source not given"),
        ("None", "account", "effective mode not given, source account"),
    ],
)
def test_a_listed_model_whose_effective_mode_is_not_none_fails_in_that_region_only(
    script: ModuleType,  # noqa: F811
    mode: Any,
    source: Any,
    said: str,
) -> None:
    good = body(record("example.small-4-5"))
    bad = body(record("example.small-4-5", mode, source))
    endpoint = Endpoint({}, {HOME: good, OTHER: bad})
    passed, lines = script.effective_modes_report(
        listing_of(endpoint), catalog(script)[:1], (HOME, OTHER), ()
    )
    assert not passed
    assert lines[1:] == [
        f"  ok: {HOME}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  FAILED: {OTHER}: Small: {said} (it must be none; listed as example.small-4-5).",
    ]


@pytest.mark.parametrize(
    "broken",
    [
        {"data_retention": None},
        {"data_retention": ["none"]},
        {"data_retention": {"allowed_modes": ["none"]}},
    ],
)
def test_a_listed_model_without_its_effective_mode_fails(
    script: ModuleType,  # noqa: F811
    broken: dict[str, Any],
) -> None:
    endpoint = Endpoint({}, {HOME: body(record("example.small-4-5") | broken)})
    passed, lines = script.effective_modes_report(
        listing_of(endpoint), catalog(script)[:1], (HOME,), ()
    )
    assert not passed
    assert lines[1] == (
        f"  FAILED: {HOME}: Small: effective mode not given, source not given "
        "(it must be none; listed as example.small-4-5)."
    )


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((403, b"{}"), "the models endpoint could not be read (HTTP 403)"),
        (EndpointConnectionError(endpoint_url="https://example.invalid"),
         "the models endpoint could not be read (EndpointConnectionError)"),
        (b"not json", "the models endpoint could not be read (not JSON)"),
        (b"[]", "the models endpoint's answer is not in the form this check reads"),
        (b'{"object": "list"}', "the models endpoint's answer is not in the form this check reads"),
        (b'{"data": [{"object": "model"}]}',
         "the models endpoint's answer is not in the form this check reads"),
        (body(record("example.small-4-5"), has_more=True),
         "the models endpoint lists more than the one page this reads"),
    ],
)  # fmt: skip
def test_a_listing_that_cannot_be_read_fails_and_names_no_model(
    script: ModuleType,  # noqa: F811
    answer: Any,
    said: str,
) -> None:
    endpoint = Endpoint({}, {HOME: body(record("example.small-4-5")), OTHER: answer})
    passed, lines = script.effective_modes_report(
        listing_of(endpoint), catalog(script)[:1], (HOME, OTHER), ()
    )
    assert not passed
    assert lines[1].startswith(f"  ok: {HOME}: Small: ")
    assert lines[2:] == [f"  FAILED: {OTHER}: {said}."]


def test_an_unnamed_region_is_not_readable_never_asked_and_no_failure(
    script: ModuleType,  # noqa: F811
) -> None:
    listing = body(record("example.small-4-5"))
    endpoint = Endpoint({}, {HOME: listing, OTHER: listing})
    routed = (HOME, OTHER, THIRD)
    passed, lines = script.effective_modes_report(
        listing_of(endpoint), catalog(script)[:1], (HOME, OTHER), routed
    )
    assert passed
    assert lines[-1] == NOT_READABLE
    assert all(region != THIRD for region, _ in endpoint.sent)


def test_nothing_the_endpoint_sends_is_printed_but_plain_words(script: ModuleType) -> None:  # noqa: F811
    """A mode or a source that is not a plain word is printed as "not given"."""
    hostile = [
        "none\n  ok: everything is fine",
        "<script>alert(1)</script>",
        "Default",
        "provider-data-share",
        "x" * 41,
        "",
        42,
        {"mode": "none"},
    ]
    for value in hostile:
        endpoint = Endpoint(
            {HOME: {"mode": value}},
            {HOME: body(record("example.small-4-5", value, value))},
        )
        _, settings = script.endpoint_settings_report(endpoint, (HOME,), ())
        _, effective = script.effective_modes_report(
            listing_of(endpoint), catalog(script)[:1], (HOME,), ()
        )
        for line in settings[1:] + effective[1:]:
            assert "\n" not in line
            if isinstance(value, str) and value:
                assert value not in line
        assert "not given" in effective[1]


def test_the_safe_word_rule(script: ModuleType) -> None:  # noqa: F811
    for word in ("none", "default", "model_default", "account", "aws_review", "a" * 40):
        assert script.safe_word(word) == word
    odd: tuple[Any, ...] = ("None", "a-b", "a b", "a1", "", "a" * 41, None, 1, ["none"])
    for value in odd:
        assert script.safe_word(value) == "not given"


# --- Read once a Region ------------------------------------------------------------------------


def test_read_once_asks_once_and_keeps_an_error_too(script: ModuleType) -> None:  # noqa: F811
    asked: list[int] = []

    def answer() -> tuple[int, bytes]:
        asked.append(1)
        return 200, b"{}"

    once = script.read_once(answer)
    assert once() == once() == (200, b"{}")
    assert asked == [1]

    def no_answer() -> tuple[int, bytes]:
        asked.append(2)
        raise EndpointConnectionError(endpoint_url="https://example.invalid")

    failing = script.read_once(no_answer)
    for _ in range(2):
        with pytest.raises(EndpointConnectionError):
            failing()
    assert asked == [1, 2]


# --- Every part, together ----------------------------------------------------------------------


def report(
    module: ModuleType,
    *,
    endpoint: Endpoint,
    setting: str | None = f"{HOME},{OTHER}",
    control: dict[str, Any] | None = None,
) -> tuple[bool, list[str], dict[str, Fake], list[str]]:
    """The whole retention report: the catalog is Small (routed to the three Regions) and the
    embedding model (the stack's Region). The stack Region's list comes through `listing`,
    which records each time it is asked."""
    fakes = {
        region: Fake(
            get_account_data_retention=answer,
            get_inference_profile={
                "models": [{"modelArn": model_arn(r, SMALL)} for r in (HOME, OTHER, THIRD)]
            },
        )
        for region, answer in (control or {HOME: NONE, OTHER: NONE}).items()
    }
    listed: list[str] = []

    def listing() -> tuple[int, bytes]:
        listed.append(HOME)
        return endpoint(HOME, MODELS)

    passed, lines = module.data_retention_report(
        lambda region: fakes[region],
        listing,
        endpoint=endpoint,
        region=HOME,
        regions_setting=setting,
        models=[{"name": "Small", "profileId": "zz.small"}],
        embedding=EMBEDDING,
    )
    return passed, lines, fakes, listed


DEV_LISTING = body(record("example.small-4-5"), record("other.model", "default"))


def test_the_whole_report_as_dev_reads_on_2026_12_06(script: ModuleType) -> None:  # noqa: F811
    """Both settings read none in both named Regions; the one listed catalog model reads
    none, source account; the embedding model is not listed; the third Region is not named.
    It passes, and says what was not tested."""
    endpoint = Endpoint(
        {HOME: {"mode": "none"}, OTHER: {"mode": "none"}},
        {HOME: DEV_LISTING, OTHER: DEV_LISTING},
    )
    passed, lines, fakes, listed = report(script, endpoint=endpoint)
    assert passed
    assert lines == [
        "Bedrock data retention (the account's mode, a Region):",
        f"  ok: {HOME}: none, set 2026-12-01 23:08:32 UTC",
        f"  ok: {OTHER}: none, set 2026-12-01 23:08:32 UTC",
        f"  not checked: {THIRD}: a catalog inference profile may route a call there, "
        "and the stack's zeroDataRetentionRegions does not name it.",
        "",
        "Bedrock data retention (the models endpoint's own account setting, a Region):",
        f"  ok: {HOME}: none",
        f"  ok: {OTHER}: none",
        NOT_READABLE,
        "",
        f"Bedrock models that allow zero data retention (the models endpoint, {HOME}):",
        "  ok: Small: allows none (listed as example.small-4-5)",
        "  cannot be read: Embedding: the models endpoint does not list it.",
        "",
        "Bedrock models' effective data-retention mode (the models endpoint, a Region):",
        f"  ok: {HOME}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {HOME}: Embedding: the models endpoint does not list it.",
        f"  ok: {OTHER}: Small: effective mode none, source account (listed as example.small-4-5)",
        f"  not read: {OTHER}: Embedding: the models endpoint does not list it.",
        NOT_READABLE,
        "",
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME} and "
        f"{OTHER}; the models endpoint's own account setting reads none in {HOME} and {OTHER}; "
        "1 catalog model the models endpoint lists allows none; the effective mode of every "
        f"catalog model the models endpoint lists reads none (1 in {HOME} and 1 in {OTHER}). "
        f"Not tested: {THIRD}, where a catalog inference profile may route a call; the catalog "
        f"models the endpoint does not list (1 in {HOME} and 1 in {OTHER}).",
    ]
    # Each Region's list read once: the stack Region's through `listing`, for both parts that
    # need it, and the other named Region's through the endpoint. The third is never asked.
    assert listed == [HOME]
    assert sorted(endpoint.sent) == sorted(
        [(HOME, SETTING), (OTHER, SETTING), (HOME, MODELS), (OTHER, MODELS)]
    )
    # Read-only.
    for fake in fakes.values():
        assert {name for name, _ in fake.calls} <= {
            "get_account_data_retention",
            "get_inference_profile",
        }


@pytest.mark.parametrize(
    ("settings", "listings", "failed"),
    [
        # The models endpoint's own account setting reads inherit in one named Region.
        ({HOME: {"mode": "none"}, OTHER: {"mode": "inherit"}}, None,
         f"  FAILED: {OTHER}: inherit (it must be none)."),
        # It cannot be read.
        ({HOME: (403, b"{}"), OTHER: {"mode": "none"}}, None,
         f"  FAILED: {HOME}: could not be read (HTTP 403)."),
        # A listed catalog model's effective mode reads default in the other named Region.
        (None, {HOME: DEV_LISTING, OTHER: body(record("example.small-4-5", "default",
                                                       "model_default"))},
         f"  FAILED: {OTHER}: Small: effective mode default, source model_default "
         "(it must be none; listed as example.small-4-5)."),
        # The other named Region's list cannot be read.
        (None, {HOME: DEV_LISTING, OTHER: (500, b"")},
         f"  FAILED: {OTHER}: the models endpoint could not be read (HTTP 500)."),
    ],
)  # fmt: skip
def test_either_new_part_failing_fails_the_whole_check_and_every_part_is_still_reported(
    script: ModuleType,  # noqa: F811
    settings: dict[str, Any] | None,
    listings: dict[str, Any] | None,
    failed: str,
) -> None:
    endpoint = Endpoint(
        settings or {HOME: {"mode": "none"}, OTHER: {"mode": "none"}},
        listings or {HOME: DEV_LISTING, OTHER: DEV_LISTING},
    )
    passed, lines, _, _ = report(script, endpoint=endpoint)
    assert not passed
    assert failed in lines
    for heading in (
        "Bedrock data retention (the account's mode, a Region):",
        "Bedrock data retention (the models endpoint's own account setting, a Region):",
        f"Bedrock models that allow zero data retention (the models endpoint, {HOME}):",
        "Bedrock models' effective data-retention mode (the models endpoint, a Region):",
    ):
        assert heading in lines
    assert lines[-1] == (
        "Bedrock data retention: FAILED. No document content may go to Bedrock until every "
        "part above is ok."
    )


def test_unlisted_models_and_an_unnamed_region_alone_never_fail_the_check(
    script: ModuleType,  # noqa: F811
) -> None:
    """No catalog model listed anywhere: everything is "not read" or "not readable", the
    settings read none, and the check passes, saying that nothing of the models was tested."""
    empty = body(record("other.model", "default"))
    endpoint = Endpoint(
        {HOME: {"mode": "none"}, OTHER: {"mode": "none"}}, {HOME: empty, OTHER: empty}
    )
    passed, lines, _, _ = report(script, endpoint=endpoint)
    assert passed
    assert lines[-1] == (
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME} and "
        f"{OTHER}; the models endpoint's own account setting reads none in {HOME} and {OTHER}; "
        "0 catalog models the models endpoint lists allow none; the effective mode of every "
        f"catalog model the models endpoint lists reads none (0 in {HOME} and 0 in {OTHER}). "
        f"Not tested: {THIRD}, where a catalog inference profile may route a call; the catalog "
        f"models the endpoint does not list (2 in {HOME} and 2 in {OTHER})."
    )


def test_a_setting_that_names_no_regions_fails_every_region_part_and_asks_no_region(
    script: ModuleType,  # noqa: F811
) -> None:
    endpoint = Endpoint({}, {HOME: DEV_LISTING})
    passed, lines, _, listed = report(script, endpoint=endpoint, setting="")
    assert not passed
    wrong = "  FAILED: the stack's config names no Regions (zeroDataRetentionRegions)."
    assert lines.count(wrong) == 3
    # The stack Region's list is still read, once, for the allowed modes; nothing else.
    assert listed == [HOME]
    assert endpoint.sent == [(HOME, MODELS)]


@pytest.mark.parametrize("claim", ["is stored", "not stored", "nothing is", "No request", "retain"])
def test_no_verdict_claims_that_nothing_is_stored(script: ModuleType, claim: str) -> None:  # noqa: F811
    for other in (DEV_LISTING, body(record("example.small-4-5", "default"))):
        endpoint = Endpoint(
            {HOME: {"mode": "none"}, OTHER: {"mode": "none"}}, {HOME: DEV_LISTING, OTHER: other}
        )
        _, lines, _, _ = report(script, endpoint=endpoint)
        assert claim not in lines[-1]


def test_without_the_new_parts_the_verdict_is_as_it_was(script: ModuleType) -> None:  # noqa: F811
    lines = [
        "Bedrock models that allow zero data retention (the models endpoint, x):",
        "  ok: Small: allows none (listed as example.small-4-5)",
        "  cannot be read: Embedding: the models endpoint does not list it.",
    ]
    models = catalog(script)
    assert script.tested_verdict((HOME, OTHER), models, lines) == (
        f"Bedrock data retention: ok. Tested: the account's mode reads none in {HOME} and "
        f"{OTHER}; 1 catalog model the models endpoint lists allows none. Not tested: "
        f"{THIRD}, where a catalog inference profile may route a call; 1 catalog model the "
        "endpoint does not list."
    )


# --- The request, and main's wiring ------------------------------------------------------------


def test_the_endpoint_is_signed_gets_with_the_callers_own_credentials(
    script: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Any] = []

    class Reply:
        status_code = 200
        content = b'{"mode": "none"}'

    class Http:
        def __init__(self, **settings: Any) -> None:
            assert settings == {"timeout": script.MODELS_TIMEOUT_SECONDS}

        def send(self, request: Any) -> Reply:
            sent.append(request)
            return Reply()

    class Session:
        def get_credentials(self) -> Credentials:
            return Credentials("AKIDEXAMPLE", "secret", "session-token")

    monkeypatch.setattr(script, "URLLib3Session", Http)
    get = script.models_endpoint(Session())
    assert get(OTHER, SETTING) == (200, b'{"mode": "none"}')
    assert get(HOME, MODELS) == (200, b'{"mode": "none"}')
    assert [(r.method, r.body, r.url) for r in sent] == [
        ("GET", None, f"https://bedrock-mantle.{OTHER}.api.aws{SETTING}"),
        ("GET", None, f"https://bedrock-mantle.{HOME}.api.aws{MODELS}"),
    ]
    for request, region in zip(sent, (OTHER, HOME), strict=True):
        authorization = request.headers["Authorization"]
        assert authorization.startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
        assert f"/{region}/bedrock-mantle/aws4_request" in authorization
        assert request.headers["X-Amz-Security-Token"] == "session-token"


def test_main_hands_the_report_the_endpoint_reader() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    call = main[main.index("data_retention_report(") : main.index("ai_ok = ai_ok and retention_ok")]
    assert "models_listing(session, region)" in call
    assert "endpoint=models_endpoint(session)" in call
    # The two new paths are this script's own, and the requests are GETs only.
    assert re.search(r'DATA_RETENTION_PATH = "/v1/data_retention"', source)
    assert "put_account_data_retention" not in source
    for method in ("PUT", "POST", "PATCH", "DELETE"):
        assert f'method="{method}"' not in source
