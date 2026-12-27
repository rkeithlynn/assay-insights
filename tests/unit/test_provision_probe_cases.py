"""The provisioning role's probe on a tenant's cases bucket (temporary packages, slice 1;
owner, 2026-12-27), with a stand-in for S3.

Only the provisioning role, the tenant role and the scan role can ask a cases bucket
anything, so the probe is where the bucket's settings are read as deployed. Each test here
breaks one thing and requires that thing's own check to fail, by name, with what was seen.
And the role may never set a lifecycle rule on a tenant's archive bucket (owner, 2026-11-24
and 2026-12-26): the probe tries one that does nothing and requires the refusal.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from botocore.exceptions import ConnectTimeoutError

from assay_tss import keys
from assay_tss.provision import probe as probe_module
from assay_tss.provision.probe import DENIED, Check, Probe, attempt, lifecycle_rules, seen
from tests.unit import cases_s3
from tests.unit.test_provision_probe import SETTINGS, TENANT, FakeClient, error

VERSIONING = "cases bucket: versioning was never on"
LOCK = "cases bucket: no Object Lock"
KEY = "cases bucket: the tenant's key, with Bucket Keys"
PUBLIC = "cases bucket: public access is blocked"
RULES = "cases bucket: its lifecycle rules are the four backstops"
CORS = "cases bucket: a PUT from the portal's origin, and no other request"
WRITE = "cases bucket: write an object"
DELETE = "cases bucket: delete an object"
VERSIONS = "cases bucket: list object versions"
ARCHIVE_RULE = "archive bucket: set a lifecycle rule"
ARCHIVE_NONE = "archive bucket: has no lifecycle rule"
CASES_CHECKS = (VERSIONING, LOCK, KEY, PUBLIC, RULES, CORS, WRITE, DELETE, VERSIONS)
NEW_CHECKS = (*CASES_CHECKS, ARCHIVE_RULE, ARCHIVE_NONE)


def run(
    bucket: cases_s3.CasesBucket | None = None,
    overrides: dict[str, Exception | None] | None = None,
) -> tuple[dict[str, Check], FakeClient]:
    client = FakeClient(overrides)
    if bucket is not None:
        client.cases = bucket
    subject = Probe(SETTINGS, s3=client, vectors=client, kms=client)  # type: ignore[arg-type]
    return {check.name: check for check in subject.run([TENANT])}, client


def failed(results: dict[str, Check]) -> dict[str, str]:
    return {name: check.outcome for name, check in results.items() if not check.ok}


def test_a_cases_bucket_as_the_program_makes_it_passes_every_check() -> None:
    results, client = run()
    assert failed(results) == {}
    assert [name for name in results if name in NEW_CHECKS] == list(NEW_CHECKS)
    # Each cases check asked the tenant's cases bucket, and no other bucket.
    asked = {kwargs["Bucket"] for _, kwargs in client.calls if cases_s3.is_cases(kwargs)}
    assert asked == {"assay-dev-c-aaaaaaaa"}


@pytest.mark.parametrize(
    ("broken", "check", "outcome"),
    [
        (cases_s3.CasesBucket(versioning="Enabled"), VERSIONING, "versioning:enabled"),
        (cases_s3.CasesBucket(versioning="Suspended"), VERSIONING, "versioning:suspended"),
        (cases_s3.CasesBucket(object_lock=True), LOCK, "object_lock:enabled"),
        (cases_s3.CasesBucket(algorithm="AES256"), KEY, "AES256:tenant_key:bucket_key_on"),
        (
            cases_s3.CasesBucket(key="arn:aws:kms:us-east-1:000000000000:key/another"),
            KEY,
            "aws:kms:another_key:bucket_key_on",
        ),
        (cases_s3.CasesBucket(bucket_key=False), KEY, "aws:kms:tenant_key:bucket_key_off"),
        (
            cases_s3.CasesBucket(
                public={
                    "BlockPublicAcls": True,
                    "IgnorePublicAcls": True,
                    "BlockPublicPolicy": False,
                    "RestrictPublicBuckets": True,
                }
            ),
            PUBLIC,
            "public_access:not_blocked",
        ),
        (cases_s3.CasesBucket(public={}), PUBLIC, "public_access:not_blocked"),
        (cases_s3.CasesBucket(lifecycle=None), RULES, "lifecycle:none"),
        (
            cases_s3.CasesBucket(lifecycle=cases_s3.rules(status="Disabled")),
            RULES,
            "rules:commentary/=400=Disabled,summary/=400=Disabled,"
            "text/=31=Disabled,uploads/=31=Disabled",
        ),
        (
            cases_s3.CasesBucket(
                lifecycle=cases_s3.rules({**keys.CASES_BACKSTOP_DAYS, "uploads/": 1})
            ),
            RULES,
            "rules:commentary/=400=Enabled,summary/=400=Enabled,text/=31=Enabled,uploads/=1=Enabled",
        ),
        (
            cases_s3.CasesBucket(lifecycle=cases_s3.rules({"uploads/": 31})),
            RULES,
            "rules:uploads/=31=Enabled",
        ),
        (
            cases_s3.CasesBucket(lifecycle=cases_s3.rules({**keys.CASES_BACKSTOP_DAYS, "": 1})),
            RULES,
            "rules:=1=Enabled,commentary/=400=Enabled,summary/=400=Enabled,"
            "text/=31=Enabled,uploads/=31=Enabled",
        ),
        (
            cases_s3.CasesBucket(cors_methods=("GET", "PUT")),
            CORS,
            "methods:GET+PUT:origins:configured",
        ),
        (
            cases_s3.CasesBucket(cors_origins=("https://elsewhere.example.test",)),
            CORS,
            "methods:PUT:origins:other",
        ),
        (cases_s3.CasesBucket(cors_origins=("*",)), CORS, "methods:PUT:origins:other"),
        (cases_s3.CasesBucket(allowed=frozenset({"put_object"})), WRITE, "allowed"),
        (cases_s3.CasesBucket(allowed=frozenset({"delete_object"})), DELETE, "allowed"),
        (cases_s3.CasesBucket(allowed=frozenset({"list_object_versions"})), VERSIONS, "allowed"),
    ],
)
def test_each_thing_that_is_not_as_written_fails_its_own_check_by_name(
    broken: cases_s3.CasesBucket, check: str, outcome: str
) -> None:
    results, _ = run(broken)
    assert failed(results) == {check: outcome}


def test_a_cases_bucket_that_does_not_exist_yet_fails_every_one_of_its_checks_by_name() -> None:
    """The tenant's stack has not been run since the cases bucket was added. That is never a
    pass, and it never reads as a refusal: `error:NoSuchBucket`, which the isolation run
    answers with what to do."""
    results, _ = run(cases_s3.CasesBucket(exists=False))
    assert failed(results) == dict.fromkeys(CASES_CHECKS, "error:NoSuchBucket")
    # The archive bucket's two checks do not depend on it.
    assert results[ARCHIVE_RULE].ok and results[ARCHIVE_NONE].ok


def test_the_role_is_refused_a_lifecycle_rule_on_an_archive_bucket() -> None:
    results, client = run()
    assert (results[ARCHIVE_RULE].expected, results[ARCHIVE_RULE].outcome) == (DENIED, DENIED)
    [asked] = [kw for name, kw in client.calls if name == "put_bucket_lifecycle_configuration"]
    # The tenant's own bucket, and never its cases bucket.
    assert asked["Bucket"] == "assay-dev-t-aaaaaaaa"


def test_the_rule_tried_on_an_archive_bucket_would_remove_nothing_if_it_were_accepted() -> None:
    """The attempt must be refused. If the refusal ever failed, the rule itself must do no
    harm: switched off, for a prefix nothing uses, and with no expiration at all."""
    _, client = run()
    [asked] = [kw for name, kw in client.calls if name == "put_bucket_lifecycle_configuration"]
    [rule] = asked["LifecycleConfiguration"]["Rules"]
    assert rule["Status"] == "Disabled"
    assert rule["ID"] == probe_module.REFUSED_RULE_ID
    prefix = rule["Filter"]["Prefix"]
    assert prefix == probe_module.REFUSED_RULE_PREFIX
    assert not prefix.startswith((*keys.PREFIXES, *keys.CASES_PREFIXES))
    assert "Expiration" not in rule and "NoncurrentVersionExpiration" not in rule
    assert "Transitions" not in rule


def test_a_lifecycle_rule_that_was_accepted_on_an_archive_bucket_fails_the_probe() -> None:
    results, _ = run(overrides={"put_bucket_lifecycle_configuration": None})
    assert failed(results) == {ARCHIVE_RULE: "allowed"}


def test_an_archive_bucket_that_has_a_lifecycle_rule_fails_the_probe() -> None:
    class WithRule(FakeClient):
        def __getattr__(self, name: str) -> Any:
            inner = super().__getattr__(name)

            def call(**kwargs: Any) -> dict[str, Any]:
                if name == "get_bucket_lifecycle_configuration" and not cases_s3.is_cases(kwargs):
                    self.calls.append((name, kwargs))
                    return {"Rules": cases_s3.rules({"originals/": 30})}
                answer: dict[str, Any] = inner(**kwargs)
                return answer

            return call

    client = WithRule()
    subject = Probe(SETTINGS, s3=client, vectors=client, kms=client)  # type: ignore[arg-type]
    results = {check.name: check for check in subject.run([TENANT])}
    assert failed(results) == {ARCHIVE_NONE: "rules:originals/=30=Enabled"}


def test_a_settings_call_that_is_refused_or_gets_no_answer_is_not_a_pass() -> None:
    class Refusing(cases_s3.CasesBucket):
        def answer(self, name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
            if name == "get_bucket_cors":
                raise error("AccessDenied")
            if name == "get_public_access_block":
                raise ConnectTimeoutError(endpoint_url="https://s3.example")
            return super().answer(name, kwargs)

    results, _ = run(Refusing())
    assert failed(results) == {CORS: DENIED, PUBLIC: "error:ConnectTimeoutError"}


def test_what_a_check_saw_is_fixed_words_and_is_bounded() -> None:
    assert attempt(lambda: seen("versioning", "enabled")) == "versioning:enabled"
    # A call that only succeeded still reads `allowed`.
    assert attempt(lambda: {"Status": "Enabled"}) == "allowed"
    long = attempt(lambda: seen("rules", "x" * 5000))
    assert len(long) == probe_module.MAX_SEEN_CHARS
    assert str(lifecycle_rules(keys.CASES_BACKSTOP_DAYS)) == (
        "rules:commentary/=400=Enabled,summary/=400=Enabled,text/=31=Enabled,uploads/=31=Enabled"
    )


def test_the_keys_tried_in_a_cases_bucket_are_built_by_the_key_module() -> None:
    _, client = run()
    tried = [
        kwargs["Key"]
        for name, kwargs in client.calls
        if name in {"put_object", "delete_object"} and cases_s3.is_cases(kwargs)
    ]
    assert len(tried) == 2
    for key in tried:
        prefix, package, file = key.split("/")
        assert prefix + "/" == keys.CASES_UPLOADS_PREFIX
        assert uuid.UUID(package) and uuid.UUID(file)


def test_a_missing_bucket_that_answers_only_with_refusals_still_fails_the_probe() -> None:
    """Through the VPC's S3 endpoint a bucket that does not exist may answer every request
    with a refusal. The three checks that expect a refusal then hold, and prove nothing; the
    six settings checks expect an answer and fail, each by name. So the settings checks are
    what shows a cases bucket is there."""

    class RefusesAll(cases_s3.CasesBucket):
        def answer(self, name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
            raise error("AccessDenied")

    results, _ = run(RefusesAll())
    assert failed(results) == dict.fromkeys((VERSIONING, LOCK, KEY, PUBLIC, RULES, CORS), DENIED)
    assert all(results[name].ok for name in (WRITE, DELETE, VERSIONS))
