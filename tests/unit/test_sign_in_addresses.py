"""Our own addresses for the pools' sign-in pages (owner, 2026-12-18).

Each user pool's managed login pages are also served at a name of ours: a Cognito custom
domain under a second certificate, beside the prefix domain, which stays until the owner has
verified the switch. The portal is sent to the new address.

What is held here:

- the two names come from stack config and fit what Cognito asks of a custom domain;
- the certificate lists exactly those two names, cannot be exported, and is waited for;
- each pool has its custom domain at managed login version 2, with A and AAAA alias records
  to the distribution Cognito makes;
- the portal's content security policy and its config follow the domains themselves;
- **the minimum TLS** (way B): the program sends none, because the locked provider has no
  argument for one, and the deployment check and the isolation run each fail unless a
  domain reads `TLS_V1_2_2021` or stricter;
- every new read-only check, by the name of what it refuses.
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pulumi
import pulumi_aws as aws
import pytest
import yaml  # type: ignore[import-untyped]

from assay_infra import signin
from assay_infra.config import SignInConfig, build_dns, build_sign_in
from assay_infra.signin import SignInCertificate
from tests.isolation import cognito_clients
from tests.unit.conftest import (
    REGION,
    SIGN_IN,
    SIGN_IN_CERTIFICATE,
    after_settled,
    registered,
)
from tests.unit.test_infra_edge import _edge, _ready

ROOT = Path(__file__).resolve().parents[2]
DNS = build_dns("dev.example.test", "dev.example.test", "admin.dev.example.test")
TENANT = "signin.dev.example.test"
PLATFORM = "admin-signin.dev.example.test"

DOMAIN = "aws:cognito/userPoolDomain:UserPoolDomain"
RECORD = "aws:route53/record:Record"


def script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"{name}_sign_in", ROOT / "scripts" / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- The names, from stack config ----------------------------------------------------------------


def test_the_two_names_are_accepted_and_normalised() -> None:
    cfg = build_sign_in(DNS, "SignIn.Dev.Example.Test.", PLATFORM)
    assert cfg == SignInConfig(tenant_host=TENANT, platform_host=PLATFORM)
    assert cfg.hosts == [TENANT, PLATFORM]


@pytest.mark.parametrize(
    ("tenant", "platform", "why"),
    [
        ("signin.other.test", PLATFORM, "not inside hosted zone"),
        ("dev.example.test", PLATFORM, "is a portal host"),
        (TENANT, "admin.dev.example.test", "is a portal host"),
        ("a.signin.dev.example.test", PLATFORM, "one label under a portal host"),
        ("signin.api.dev.example.test", PLATFORM, "one label under a portal host"),
        (TENANT, TENANT, "must differ"),
        # One under each portal host: both parents have an address, but the two are not at
        # the same level.
        (TENANT, "signin.admin.dev.example.test", "same level"),
        ("*.dev.example.test", PLATFORM, "lower-case DNS label"),
        ("sign_in.dev.example.test", PLATFORM, "lower-case DNS label"),
        ("-signin.dev.example.test", PLATFORM, "lower-case DNS label"),
    ],
)
def test_a_name_cognito_would_refuse_or_that_is_not_ours_stops_the_program(
    tenant: str, platform: str, why: str
) -> None:
    with pytest.raises(ValueError, match=why):
        build_sign_in(DNS, tenant, platform)


def test_the_dev_stack_names_both_and_they_pass_its_own_rules() -> None:
    config = yaml.safe_load((ROOT / "infra" / "Pulumi.dev.yaml").read_text(encoding="utf-8"))[
        "config"
    ]
    dns = build_dns(
        config["assay-platform:hostedZone"],
        config["assay-platform:tenantHost"],
        config["assay-platform:adminHost"],
    )
    cfg = build_sign_in(
        dns,
        config["assay-platform:tenantSignInHost"],
        config["assay-platform:platformSignInHost"],
    )
    # Each one label under the zone's own name, which the tenant portal is served at.
    assert all(host.partition(".")[2] == dns.tenant_host for host in cfg.hosts)
    # The prefix domains went on 2026-12-19 (owner), and their two keys with them.
    assert "assay-platform:tenantAuthDomainPrefix" not in config
    assert "assay-platform:platformAuthDomainPrefix" not in config


def test_no_address_is_written_in_the_program() -> None:
    """Working rule: no hostname in code. The names are stack config."""
    for name in ("signin.py", "auth.py", "edge.py", "config.py"):
        source = (ROOT / "infra" / "assay_infra" / name).read_text(encoding="utf-8")
        assert "assayinsights" not in source, name
    assert "assayinsights" not in (ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")


# --- The certificate -----------------------------------------------------------------------------


@pulumi.runtime.test
def test_the_certificate_lists_exactly_the_two_names_and_cannot_be_exported() -> Any:
    made = SignInCertificate("s1", zone_id="Z123", hosts=[TENANT, PLATFORM])

    def check(arns: list[Any]) -> None:
        certificate_arn, issued_arn = arns
        [(_name, cert)] = registered("aws:acm/certificate:Certificate", "s1-")
        assert [cert["domainName"], *cert["subjectAlternativeNames"]] == [TENANT, PLATFORM]
        assert cert["validationMethod"] == "DNS"
        assert cert["options"] == {
            "certificateTransparencyLoggingPreference": "ENABLED",
            "export": "DISABLED",
        }
        records = registered(RECORD, "s1-validation-")
        assert sorted(i["name"] for _, i in records) == sorted(
            f"_token.{host}." for host in (TENANT, PLATFORM)
        )
        assert all(i["zoneId"] == "Z123" and i["allowOverwrite"] is False for _, i in records)
        # Issuance is waited for: the waiter names the certificate and both records, and
        # what the pools are handed is the waiter's answer.
        [(_waiter, waiter)] = registered(
            "aws:acm/certificateValidation:CertificateValidation", "s1-"
        )
        assert waiter["certificateArn"] == certificate_arn == issued_arn
        assert len(waiter["validationRecordFqdns"]) == 2

    return after_settled(made.certificate.arn, made.issued_arn).apply(check)


@pytest.mark.parametrize("hosts", [[], ["*.dev.example.test"], [TENANT, "*.dev.example.test"]])
def test_no_wildcard_and_no_empty_certificate(hosts: list[str]) -> None:
    with pytest.raises(ValueError, match="sign-in"):
        SignInCertificate("s2", zone_id="Z123", hosts=hosts)


def test_a_domain_is_made_only_once_the_certificate_is_issued() -> None:
    """The program hands the pools the waiter's ARN, not the certificate's own: the waiter
    resolves only when ACM has issued the certificate."""
    program = (ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert "sign_in_certificate_arn=sign_in_certificate.issued_arn," in program
    assert "return self.validation.certificate_arn" in inspect.getsource(SignInCertificate)
    assert "hosts=config.sign_in.hosts" in program


# --- The domains, their records, and what the portal is told -------------------------------------


@pulumi.runtime.test
def test_each_pool_has_its_own_address_with_a_and_aaaa_records_to_cognitos_distribution() -> Any:
    edge = _edge("s3")

    def check(_ready_values: list[Any]) -> None:
        for kind, host in (("tenant", SIGN_IN.tenant_host), ("platform", SIGN_IN.platform_host)):
            [(name, domain)] = registered(DOMAIN, f"s3-auth-{kind}-sign-in-domain")
            assert domain["domain"] == host
            assert domain["certificateArn"] == SIGN_IN_CERTIFICATE
            assert domain["managedLoginVersion"] == signin.MANAGED_LOGIN_VERSION == 2
            records = registered(RECORD, f"s3-auth-{kind}-sign-in-")
            assert sorted(i["type"] for _, i in records) == ["A", "AAAA"]
            for _, record in records:
                assert record["name"] == host
                assert record["zoneId"] == "Z123"
                # An alias to the distribution Cognito made for this domain, and no address
                # of our own.
                assert record["aliases"] == [
                    {
                        "name": f"{name}.cloudfront.test",
                        "zoneId": "Z2FDTNDATAQYW2",
                        "evaluateTargetHealth": False,
                    }
                ]
                assert "records" not in record and "ttl" not in record

    return _ready(edge).apply(check)


@pulumi.runtime.test
def test_the_program_sends_no_tls_setting_because_the_provider_has_none() -> Any:
    """Way B (owner, 2026-12-18). What is sent for a custom domain is exactly these four
    inputs. **If this test fails because the provider has gained an argument for the
    security policy, set it in the program**: the checks then confirm it, where today they
    are all that holds it."""
    edge = _edge("s4")
    accepted = set(inspect.signature(aws.cognito.UserPoolDomainArgs.__init__).parameters)
    assert not {name for name in accepted if "security" in name or "tls" in name}, accepted

    def check(_ready_values: list[Any]) -> None:
        for kind in ("tenant", "platform"):
            [(_name, domain)] = registered(DOMAIN, f"s4-auth-{kind}-sign-in-domain")
            assert set(domain) == {"domain", "certificateArn", "userPoolId", "managedLoginVersion"}

    return _ready(edge).apply(check)


def test_what_a_domain_must_read_is_the_same_in_the_program_and_both_checks() -> None:
    assert signin.ACCEPTED_TLS == ("TLS_V1_3_2025", "TLS_V1_2_2021")
    assert cognito_clients.ACCEPTED_TLS == signin.ACCEPTED_TLS
    assert script("check_deployment").ACCEPTED_TLS == signin.ACCEPTED_TLS
    assert "TLS_V1" not in signin.ACCEPTED_TLS
    assert cognito_clients.MANAGED_LOGIN_VERSION == signin.MANAGED_LOGIN_VERSION


@pulumi.runtime.test
def test_the_portal_is_sent_to_the_new_addresses_and_the_policy_admits_them_alone() -> Any:
    edge = _edge("s5")

    def check(values: list[Any]) -> None:
        [(_name, policy)] = registered(
            "aws:cloudfront/responseHeadersPolicy:ResponseHeadersPolicy", "s5-edge-headers"
        )
        csp = policy["securityHeadersConfig"]["contentSecurityPolicy"]["contentSecurityPolicy"]
        directives = dict(d.split(" ", 1) for d in csp.split("; "))
        assert directives["connect-src"].split() == [
            "'self'",
            f"https://cognito-idp.{REGION}.amazonaws.com",
            f"https://{SIGN_IN.platform_host}",
            f"https://{SIGN_IN.tenant_host}",
            f"https://*.s3.{REGION}.amazonaws.com",
        ]
        assert "amazoncognito" not in csp

    return _ready(edge).apply(check)


def test_the_policy_and_the_portals_config_follow_the_domains_not_the_config() -> None:
    """So that neither changes before Cognito has made a pool's address: an update that
    fails at a domain leaves the portal on the address that works."""
    source = (ROOT / "infra" / "assay_infra" / "edge.py").read_text(encoding="utf-8")
    assert "auth.tenant.sign_in_domain.domain, auth.platform.sign_in_domain.domain" in source
    assert "tenant_sign_in=auth.tenant.sign_in_domain.domain," in source
    assert "*auth.tenant.sign_in_records," in source
    assert "*auth.platform.sign_in_records," in source
    # The prefix domains are no longer what the portal or the policy is built from.
    assert ".domain.domain" not in source
    assert "amazoncognito.com" not in source.split('"""', 2)[2].replace("`amazoncognito.com`", "")


def test_the_stack_says_what_the_checks_compare_with() -> None:
    program = (ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    for output in ("tenant_sign_in_host", "platform_sign_in_host", "sign_in_certificate_arn"):
        assert f'pulumi.export("{output}"' in program
    # The prefix domains went on 2026-12-19 (owner), and the two outputs that named them.
    assert "login_domain" not in program


# --- The isolation run's checks ------------------------------------------------------------------

POOLS = {"tenant": ("pool-t", TENANT), "platform": ("pool-p", PLATFORM)}
CERTIFICATE = "arn:aws:acm:us-east-1:000000000000:certificate/sign-in"


def description(pool_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "UserPoolId": pool_id,
        "Status": "ACTIVE",
        "CustomDomainConfig": {"CertificateArn": CERTIFICATE, "SecurityPolicy": "TLS_V1_2_2021"},
        "ManagedLoginVersion": 2,
        **changes,
    }


class Cognito:
    """Stands in for Cognito's two reads. `domains`: a host's description, or none."""

    def __init__(
        self,
        domains: dict[str, dict[str, Any]],
        custom: dict[str, str | None],
        prefix: dict[str, str] | None = None,
    ) -> None:
        self.domains = domains
        self.custom = custom
        # What each pool names under `Domain`: its prefix domain, while it has one.
        self.prefix = prefix or {}
        self.calls: list[str] = []

    def describe_user_pool(self, *, UserPoolId: str) -> dict[str, Any]:
        self.calls.append("describe_user_pool")
        pool: dict[str, Any] = {"Id": UserPoolId}
        if self.custom.get(UserPoolId):
            pool["CustomDomain"] = self.custom[UserPoolId]
        if self.prefix.get(UserPoolId):
            pool["Domain"] = self.prefix[UserPoolId]
        return {"UserPool": pool}

    def describe_user_pool_domain(self, *, Domain: str) -> dict[str, Any]:
        self.calls.append("describe_user_pool_domain")
        return {"DomainDescription": self.domains.get(Domain, {})}


def as_deployed(**changes: Any) -> Cognito:
    """Both pools as the stack says; `changes` are made to the tenant pool's domain."""
    return Cognito(
        {TENANT: description("pool-t", **changes), PLATFORM: description("pool-p")},
        {"pool-t": TENANT, "pool-p": PLATFORM},
    )


def published(host: str, **changes: Any) -> dict[str, Any]:
    return {
        "issuer": "https://cognito-idp.us-east-1.amazonaws.com/pool",
        "jwks_uri": "https://cognito-idp.us-east-1.amazonaws.com/pool/.well-known/jwks.json",
        "authorization_endpoint": f"https://{host}/oauth2/authorize",
        "token_endpoint": f"https://{host}/oauth2/token",
        "userinfo_endpoint": f"https://{host}/oauth2/userInfo",
        "revocation_endpoint": f"https://{host}/oauth2/revoke",
        "end_session_endpoint": f"https://{host}/logout",
        **changes,
    }


def pages(**tenant_changes: Any) -> cognito_clients.Published:
    hosts = {"pool-t": TENANT, "pool-p": PLATFORM}

    def read(region: str, pool_id: str) -> dict[str, Any]:
        assert region == "us-east-1"
        changes = tenant_changes if pool_id == "pool-t" else {}
        return published(hosts[pool_id], **changes)

    return read


def outcomes(cognito: Cognito, read: cognito_clients.Published | None = None) -> dict[str, str]:
    checks = cognito_clients.deployed_sign_in(
        cognito, POOLS, certificate=CERTIFICATE, region="us-east-1", published=read or pages()
    )
    assert len(checks) == 6
    return {c.check: c.outcome for c in checks if not c.ok}


IS_THE_STACKS = (
    "tenant pool: its sign-in address is the stack's, active, under the stack's certificate, "
    "at managed login version 2"
)
TLS = "tenant pool: its sign-in address has a minimum TLS of TLS_V1_2_2021 or stricter"
PUBLISHES = "tenant pool: the sign-in and token addresses it publishes are on its sign-in address"


def test_three_checks_a_pool_all_pass_as_deployed_and_only_read() -> None:
    cognito = as_deployed()
    checks = cognito_clients.deployed_sign_in(
        cognito, POOLS, certificate=CERTIFICATE, region="us-east-1", published=pages()
    )
    assert [c.check for c in checks] == [
        IS_THE_STACKS.replace("tenant", "platform"),
        TLS.replace("tenant", "platform"),
        PUBLISHES.replace("tenant", "platform"),
        IS_THE_STACKS,
        TLS,
        PUBLISHES,
    ]
    assert all(c.ok for c in checks)
    assert [c.expected for c in checks[:3]] == [
        "as_the_stack_says",
        "TLS_V1_2_2021_or_stricter",
        "on_its_sign_in_address",
    ]
    # What each domain reads is said beside its check, and never judged.
    assert checks[1].note == "it reads TLS_V1_2_2021"
    assert set(cognito.calls) == {"describe_user_pool", "describe_user_pool_domain"}


@pytest.mark.parametrize(
    ("changes", "outcome"),
    [
        ({"UserPoolId": "pool-x"}, "the domain is another pool's"),
        ({"Status": "CREATING"}, "status CREATING"),
        ({"Status": "FAILED"}, "status FAILED"),
        (
            {"CustomDomainConfig": {"CertificateArn": "arn:other", "SecurityPolicy": "x"}},
            "another certificate",
        ),
        ({"ManagedLoginVersion": 1}, "managed login version 1"),
    ],
)
def test_a_domain_that_is_not_as_the_stack_says_fails_by_name(
    changes: dict[str, Any], outcome: str
) -> None:
    failed = outcomes(as_deployed(**changes))
    assert failed[IS_THE_STACKS] == outcome
    assert all("platform" not in name for name in failed)


def test_a_domain_still_being_made_is_not_waited_for_and_each_domain_is_read_once() -> None:
    """The provider waits for a new domain during the update. Here a domain that is not
    active yet fails by name at once: no loop, no second read of the same domain."""
    cognito = as_deployed(Status="CREATING")
    assert outcomes(cognito) == {IS_THE_STACKS: "status CREATING"}
    assert cognito.calls.count("describe_user_pool_domain") == 2
    assert "sleep" not in inspect.getsource(cognito_clients.deployed_sign_in)


def test_a_pool_with_no_such_domain_or_another_one_fails_by_name() -> None:
    missing = Cognito({PLATFORM: description("pool-p")}, {"pool-t": None, "pool-p": PLATFORM})
    failed = outcomes(missing)
    assert failed[IS_THE_STACKS] == "the pool names no custom domain; no such domain"
    assert failed[TLS] == "reads:nothing"

    other = as_deployed()
    other.custom["pool-t"] = "elsewhere.example.test"
    assert outcomes(other) == {IS_THE_STACKS: "the pool names elsewhere.example.test"}


@pytest.mark.parametrize(
    ("policy", "outcome"),
    [
        ("TLS_V1_2_2021", None),
        ("TLS_V1_3_2025", None),
        ("TLS_V1", "reads:TLS_V1"),
        ("TLS_V1_1_2016", "reads:TLS_V1_1_2016"),
        (None, "reads:nothing"),
        ("", "reads:nothing"),
    ],
)
def test_the_tls_check_passes_only_on_the_two_accepted_policies(
    policy: str | None, outcome: str | None
) -> None:
    """Way B: this is what holds the minimum TLS. A domain that does not say fails."""
    custom: dict[str, Any] = {"CertificateArn": CERTIFICATE}
    if policy is not None:
        custom["SecurityPolicy"] = policy
    failed = outcomes(as_deployed(CustomDomainConfig=custom))
    assert failed == ({} if outcome is None else {TLS: outcome})


def test_an_address_published_on_the_prefix_domain_or_not_at_all_fails_by_name() -> None:
    prefix = "https://assay.auth.us-east-1.amazoncognito.test"
    failed = outcomes(as_deployed(), pages(token_endpoint=f"{prefix}/oauth2/token"))
    assert failed == {PUBLISHES: "token_endpoint is on assay.auth.us-east-1.amazoncognito.test"}

    failed = outcomes(as_deployed(), pages(authorization_endpoint=None))
    assert failed == {PUBLISHES: "authorization_endpoint is not published"}

    # Any other published address counts too; plain http is not the address.
    failed = outcomes(as_deployed(), pages(end_session_endpoint=f"{prefix}/logout"))
    assert failed[PUBLISHES].startswith("end_session_endpoint is on ")
    failed = outcomes(as_deployed(), pages(token_endpoint=f"http://{TENANT}/oauth2/token"))
    assert failed == {PUBLISHES: f"token_endpoint is on {TENANT}"}


def test_a_page_that_cannot_be_read_fails_and_stops_nothing_else() -> None:
    def unreadable(region: str, pool_id: str) -> dict[str, Any]:
        raise TimeoutError("no answer")

    failed = outcomes(as_deployed(), unreadable)
    assert failed == {
        PUBLISHES: "could not be read: TimeoutError",
        PUBLISHES.replace("tenant", "platform"): "could not be read: TimeoutError",
    }


def test_the_published_page_is_the_pools_own_and_is_read_with_no_credentials() -> None:
    source = inspect.getsource(cognito_clients.published_configuration)
    assert "/.well-known/openid-configuration" in source
    assert "cognito-idp.{region}.amazonaws.com/{pool_id}" in source
    assert "Authorization" not in source and "boto3" not in source


def test_the_run_makes_the_six_checks_only_when_the_stack_names_the_addresses() -> None:
    """Read from the source: `run` adds them when it is given both, and the isolation script
    hands it the stack's three outputs."""
    run = inspect.getsource(cognito_clients.run)
    assert "if sign_in is not None and sign_in_certificate:" in run
    assert run.count("deployed_sign_in(") == 1
    isolation = (ROOT / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    assert 'f"{kind}_sign_in_host"' in isolation
    assert '"sign_in_certificate_arn"' in isolation
    # The replica's checks alone are as they were: no deployed address is read there.
    assert "sign_in" not in inspect.getsource(script("run_isolation").run_replica_only)


# --- The deployment check ------------------------------------------------------------------------

OUTPUTS = {
    "tenant_sign_in_host": TENANT,
    "platform_sign_in_host": PLATFORM,
    "tenant_user_pool_id": "pool-t",
    "platform_user_pool_id": "pool-p",
    "sign_in_certificate_arn": CERTIFICATE,
}


def report(cognito: Cognito, **kwargs: Any) -> tuple[bool, list[str]]:
    resolve = kwargs.pop("resolve", lambda host: True)
    outputs = kwargs.pop("outputs", OUTPUTS)
    result: tuple[bool, list[str]] = script("check_deployment").sign_in_report(
        cognito, outputs, resolve
    )
    return result


def test_the_deployment_check_passes_on_both_domains_as_deployed() -> None:
    passed, lines = report(as_deployed())
    assert passed
    assert lines == [
        "Our own sign-in addresses:",
        f"  ok      platform pool, {PLATFORM}: active, the stack's pool and certificate, "
        "managed login version 2, minimum TLS TLS_V1_2_2021, resolves, and the pool has no "
        "prefix domain.",
        f"  ok      tenant pool, {TENANT}: active, the stack's pool and certificate, "
        "managed login version 2, minimum TLS TLS_V1_2_2021, resolves, and the pool has no "
        "prefix domain.",
    ]


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"UserPoolId": "pool-x"}, "the domain is not the stack's pool's"),
        ({"Status": "UPDATING"}, "its status is UPDATING"),
        (
            {"CustomDomainConfig": {"CertificateArn": "x", "SecurityPolicy": "TLS_V1_3_2025"}},
            "it is not under the stack's sign-in certificate",
        ),
        ({"ManagedLoginVersion": 1}, "managed login version 1"),
        (
            {"CustomDomainConfig": {"CertificateArn": CERTIFICATE, "SecurityPolicy": "TLS_V1"}},
            "its minimum TLS reads TLS_V1, not TLS_V1_2_2021 or stricter",
        ),
        (
            {"CustomDomainConfig": {"CertificateArn": CERTIFICATE}},
            "its minimum TLS reads nothing, not TLS_V1_2_2021 or stricter",
        ),
    ],
)
def test_the_deployment_check_fails_by_name(changes: dict[str, Any], problem: str) -> None:
    passed, lines = report(as_deployed(**changes))
    assert not passed
    assert lines[2] == f"  FAILED  tenant pool, {TENANT}: {problem}."
    assert lines[1].startswith("  ok      platform pool")


def test_the_deployment_check_fails_on_a_missing_domain_and_on_a_name_that_does_not_resolve() -> (
    None
):
    missing = Cognito({PLATFORM: description("pool-p")}, {})
    passed, lines = report(missing)
    assert not passed
    assert lines[2] == f"  FAILED  tenant pool, {TENANT}: Cognito has no domain of that name."

    passed, lines = report(as_deployed(), resolve=lambda host: host != PLATFORM)
    assert not passed
    assert lines[1] == f"  FAILED  platform pool, {PLATFORM}: the name does not resolve."
    assert lines[2].startswith("  ok      tenant pool")


# --- No prefix domain is left (owner, 2026-12-19) ------------------------------------------------

PREFIX = "assay-test-tenant"


def with_prefix(described: dict[str, Any] | None) -> Cognito:
    """Both pools as deployed, and the tenant pool naming a prefix under `Domain`, which
    Cognito describes as given (or not at all)."""
    domains = {TENANT: description("pool-t"), PLATFORM: description("pool-p")}
    if described is not None:
        domains[PREFIX] = described
    return Cognito(domains, {"pool-t": TENANT, "pool-p": PLATFORM}, {"pool-t": PREFIX})


def test_a_pool_that_still_has_its_prefix_domain_fails_the_deployment_check_by_name() -> None:
    """As both pools were until 2026-12-19: the prefix domain is the pool's own, with no
    certificate of ours."""
    left = {"UserPoolId": "pool-t", "Status": "ACTIVE", "ManagedLoginVersion": 2}
    passed, lines = report(with_prefix(left))
    assert not passed
    assert lines[2] == (
        f"  FAILED  tenant pool, {TENANT}: the pool still has the prefix domain {PREFIX}."
    )
    assert lines[1].startswith("  ok      platform pool")
    assert lines[1].endswith("resolves, and the pool has no prefix domain.")


@pytest.mark.parametrize(
    "described",
    [
        # Cognito knows no domain of that name: whatever the pool put there is no address.
        None,
        {},
        # A custom domain, under a certificate: not a prefix domain.
        description("pool-t"),
        # Another pool's domain (a prefix someone else took after ours was deleted).
        {"UserPoolId": "pool-of-someone-else", "Status": "ACTIVE"},
    ],
)
def test_only_a_prefix_domain_of_the_pools_own_counts_as_one(
    described: dict[str, Any] | None,
) -> None:
    passed, lines = report(with_prefix(described))
    assert passed, lines
    assert script("check_deployment").prefix_domain_left(with_prefix(described), "pool-t") is None


def test_a_pool_that_cannot_be_read_fails_the_deployment_check_by_name() -> None:
    from botocore.exceptions import ClientError

    cognito = as_deployed()

    def refused(*, UserPoolId: str) -> dict[str, Any]:
        raise ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "DescribeUserPool")

    cognito.describe_user_pool = refused  # type: ignore[method-assign]
    passed, lines = report(cognito)
    assert not passed
    assert lines[2] == (
        f"  FAILED  tenant pool, {TENANT}: the pool could not be read (ResourceNotFoundException)."
    )


def test_the_program_refuses_a_stack_that_still_names_a_prefix_domain() -> None:
    """Read from the source: the refusal is made where the stack's config is loaded, for
    both keys, and the program has no prefix domain and no output that names one."""
    from assay_infra import config as config_module

    assert config_module.PREFIX_DOMAIN_KEYS == (
        "tenantAuthDomainPrefix",
        "platformAuthDomainPrefix",
    )
    load = inspect.getsource(config_module.load_config)
    assert "no_prefix_domains({key: conf.get(key) for key in PREFIX_DOMAIN_KEYS})" in load
    auth_source = (ROOT / "infra" / "assay_infra" / "auth.py").read_text(encoding="utf-8")
    assert auth_source.count("aws.cognito.UserPoolDomain(") == 1
    assert "domain_prefix" not in auth_source
    # The branding waits for the pool's one domain.
    assert "depends_on=[self.sign_in_domain]" in auth_source


def test_the_deployment_check_fails_on_a_stack_that_does_not_name_the_addresses_yet() -> None:
    cognito = as_deployed()
    outputs = {k: v for k, v in OUTPUTS.items() if k != "sign_in_certificate_arn"}
    passed, lines = report(cognito, outputs=outputs)
    assert not passed
    assert "the stack has no output sign_in_certificate_arn" in lines[1]
    assert cognito.calls == []


def test_a_failed_sign_in_part_fails_the_deployment_check_whatever_else_passed() -> None:
    """Read from the source: its own return, like the vector bucket's, so that the script's
    last line is as it was."""
    source = (ROOT / "scripts" / "check_deployment.py").read_text(encoding="utf-8")
    main = source[source.index("def main() -> int:") :]
    assert 'sign_in_ok, lines = sign_in_report(client("cognito-idp"), outputs)' in main
    own_return = (
        "    if not sign_in_ok:\n        # The same: a return of its own.\n        return 1\n"
    )
    last_line = "    return 0 if passed and reservations_ok and logging_ok and ai_ok else 1\n"
    assert own_return + last_line in main
    # After the two modes that need no deployed stack.
    assert main.index("if args.before_deploy:") < main.index("sign_in_report(")
