"""Cognito and API components, using Pulumi mocks (no AWS calls, no JWKS fetch)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pulumi
import pulumi_aws as aws
import pytest

from assay_infra import auth as auth_module
from assay_infra import invitation
from assay_infra.api import (
    TASK_VARIABLES,
    ApiService,
    TaskEnvironmentError,
    api_task_role,
    check_environment,
    container_definitions,
    task_role_policy,
)
from assay_infra.auth import CLIENT_WRITE_ATTRIBUTES, Auth, canonical_jwks, jwks_url
from assay_infra.branding import Asset, asset_problems
from assay_infra.config import AuthConfig, build_dns, no_prefix_domains
from assay_infra.database import Database
from assay_infra.network import Network
from tests.unit.conftest import (
    ACCOUNT_ID,
    REGION,
    SIGN_IN,
    SIGN_IN_ARGS,
    SIGN_IN_CERTIFICATE,
    after_settled,
    registered,
)
from tests.unit.test_infra_data import DB, NET

AUTH_EVENT_TRIGGER = f"arn:aws:lambda:{REGION}:{ACCOUNT_ID}:function:auth-event-trigger"
COGNITO_ADMIN_API = f"arn:aws:lambda:{REGION}:{ACCOUNT_ID}:function:cognito-admin-api"
STATE_MACHINE = f"arn:aws:states:{REGION}:{ACCOUNT_ID}:stateMachine:provision"
CERTIFICATE = f"arn:aws:acm:{REGION}:{ACCOUNT_ID}:certificate/validated"
ALARM_TOPIC = f"arn:aws:sns:{REGION}:{ACCOUNT_ID}:alarms"
TSS_ENDPOINT = f"https://tss.execute-api.{REGION}.amazonaws.com/v1"
INGEST_QUEUE = f"arn:aws:sqs:{REGION}:{ACCOUNT_ID}:ingest"
INGEST_QUEUE_URL = f"https://sqs.{REGION}.amazonaws.com/{ACCOUNT_ID}/ingest"

REPO_ROOT = Path(__file__).resolve().parents[2]
DNS = build_dns("example.test", "example.test", "admin.example.test")
AUTH = AuthConfig()
FAKE_JWKS = json.dumps(
    {"keys": [{"alg": "RS256", "e": "AQAB", "kid": "k1", "kty": "RSA", "n": "n1", "use": "sig"}]}
)


def _stack(
    prefix: str, *, sleeping: bool = False
) -> tuple[Auth, ApiService, list[tuple[str, str]]]:
    fetched: list[tuple[str, str]] = []

    def fake_fetch(region: str, pool_id: str) -> str:
        fetched.append((region, pool_id))
        return FAKE_JWKS

    network = Network(prefix, cfg=NET, region=REGION, account_id=ACCOUNT_ID)
    database = Database(f"{prefix}-db", cfg=DB, network=network, account_id=ACCOUNT_ID)
    auth = Auth(
        f"{prefix}-auth",
        cfg=AUTH,
        dns=DNS,
        **SIGN_IN_ARGS,
        region=REGION,
        account_id=ACCOUNT_ID,
        repo_root=REPO_ROOT,
        auth_event_lambda_arn=AUTH_EVENT_TRIGGER,
        jwks_fetcher=fake_fetch,
    )
    logs = aws.s3.Bucket(f"{prefix}-logs-standin")
    task_role = api_task_role(f"{prefix}-api", account_id=ACCOUNT_ID, region=REGION)
    api = ApiService(
        f"{prefix}-api",
        repo_root=REPO_ROOT,
        region=REGION,
        account_id=ACCOUNT_ID,
        network=network,
        database=database,
        database_name=DB.database_name,
        auth=auth,
        cognito_admin_function_arn=COGNITO_ADMIN_API,
        state_machine_arn=STATE_MACHINE,
        task_role=task_role,
        tss_endpoint_url=TSS_ENDPOINT,
        ingest_queue_arn=INGEST_QUEUE,
        ingest_queue_url=INGEST_QUEUE_URL,
        certificate_arn=CERTIFICATE,
        access_logs_bucket=logs.bucket,
        access_logs_ready=logs,
        alarm_topic_arn=ALARM_TOPIC,
        text_max_pages=1000,
        review_many_max=50,
        sleeping=sleeping,
    )
    return auth, api, fetched


def _one(type_token: str, name: str) -> dict[str, Any]:
    matches = [inputs for n, inputs in registered(type_token) if n == name]
    assert len(matches) == 1, f"{type_token} {name}: {len(matches)} registered"
    return matches[0]


def _after_everything(auth: Auth, api: ApiService) -> pulumi.Output[list[Any]]:
    return after_settled(
        auth.tenant.branding.id,
        auth.platform.branding.id,
        *[g.id for g in auth.tenant.groups + auth.platform.groups],
        auth.tenant_jwks,
        auth.platform_jwks,
        api.service.id,
        api.task_definition.container_definitions,
        api.task_role_policy.policy,
        *[r.id for r in api.security_group_rules],
        api.server_errors_alarm.id,
        api.listener.id,
        api.load_balancer.id,
    )


# --- Cognito ----------------------------------------------------------------------------


@pulumi.runtime.test
def test_tenant_pool() -> Any:
    auth, api, _ = _stack("c1")

    def check(_: list[Any]) -> None:
        pool = _one("aws:cognito/userPool:UserPool", "c1-auth-tenant-pool")
        assert pool["userPoolTier"] == "ESSENTIALS"
        assert pool["deletionProtection"] == "ACTIVE"
        assert pool["mfaConfiguration"] == "OPTIONAL"
        assert pool["softwareTokenMfaConfiguration"] == {"enabled": True}
        assert pool["usernameAttributes"] == ["email"]
        assert pool["adminCreateUserConfig"]["allowAdminCreateUserOnly"] is True
        assert pool["passwordPolicy"]["temporaryPasswordValidityDays"] == 7
        # The tenant pool's links to the portal's set-up page (owner, 2026-12-21).
        _assert_only_the_invitation(pool, DNS.tenant_host, SIGN_IN.tenant_host, setup_page=True)
        assert pool["accountRecoverySetting"] == {
            "recoveryMechanisms": [{"name": "verified_email", "priority": 1}]
        }
        assert pool["emailConfiguration"] == {"emailSendingAccount": "COGNITO_DEFAULT"}
        [attribute] = pool["schemas"]
        assert attribute["name"] == "tenant_id"
        assert attribute["mutable"] is False
        assert attribute["developerOnlyAttribute"] is False
        config = pool["lambdaConfig"]["preTokenGenerationConfig"]
        assert config["lambdaVersion"] == "V2_0"
        assert config["lambdaArn"].endswith("c1-auth-pre-token-fn")
        assert "device_configuration" not in pool and "deviceConfiguration" not in pool
        groups = sorted(
            i["name"] for n, i in registered("aws:cognito/userGroup:UserGroup", "c1-auth-tenant-")
        )
        assert groups == ["tenant-admin", "tenant-user"]

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_platform_pool_requires_mfa_and_has_no_tenant_attribute() -> Any:
    auth, api, _ = _stack("c2")

    def check(_: list[Any]) -> None:
        pool = _one("aws:cognito/userPool:UserPool", "c2-auth-platform-pool")
        assert pool["userPoolTier"] == "ESSENTIALS"
        assert pool["mfaConfiguration"] == "ON"
        assert pool["softwareTokenMfaConfiguration"] == {"enabled": True}
        assert pool["adminCreateUserConfig"]["allowAdminCreateUserOnly"] is True
        assert pool["emailConfiguration"] == {"emailSendingAccount": "COGNITO_DEFAULT"}
        _assert_only_the_invitation(pool, DNS.admin_host, SIGN_IN.platform_host)
        assert not pool.get("schemas")
        # No pre-token trigger: only the audit triggers both pools share.
        assert "preTokenGenerationConfig" not in pool["lambdaConfig"]
        groups = sorted(
            i["name"] for n, i in registered("aws:cognito/userGroup:UserGroup", "c2-auth-platform-")
        )
        assert groups == ["master-admin", "master-user"]

    return _after_everything(auth, api).apply(check)


def _auth_only(prefix: str, cfg: AuthConfig) -> Auth:
    return Auth(
        f"{prefix}-auth",
        cfg=cfg,
        dns=DNS,
        **SIGN_IN_ARGS,
        region=REGION,
        account_id=ACCOUNT_ID,
        repo_root=REPO_ROOT,
        auth_event_lambda_arn=AUTH_EVENT_TRIGGER,
        jwks_fetcher=lambda region, pool_id: FAKE_JWKS,
    )


def _clients_ready(auth: Auth) -> pulumi.Output[list[Any]]:
    return after_settled(
        auth.tenant.client.id, auth.platform.client.id, auth.tenant.pool.id, auth.platform.pool.id
    )


@pulumi.runtime.test
def test_rotation_is_switched_on_per_client_with_custom_auth_as_its_only_flow() -> Any:
    """Owner decision, 2026-11-25, step 1: the tenant client only. Rotation on means the
    refresh flow is gone (Cognito refuses both together) and ALLOW_CUSTOM_AUTH is the only
    flow: an empty list would still accept an SRP sign-in."""
    auth = _auth_only("r1", AuthConfig(tenant_refresh_rotation=True))

    def check(_: list[Any]) -> None:
        tenant = _one("aws:cognito/userPoolClient:UserPoolClient", "r1-auth-tenant-client")
        assert tenant["explicitAuthFlows"] == ["ALLOW_CUSTOM_AUTH"]
        assert tenant["refreshTokenRotation"] == {
            "feature": "ENABLED",
            "retryGracePeriodSeconds": 10,
        }
        # The platform client is not mentioned at all: exactly as it was.
        platform = _one("aws:cognito/userPoolClient:UserPoolClient", "r1-auth-platform-client")
        assert platform["explicitAuthFlows"] == ["ALLOW_REFRESH_TOKEN_AUTH"]
        assert platform.get("refreshTokenRotation") is None
        # Sessions still end 8 hours after the sign-in, and tokens can still be revoked.
        assert (tenant["refreshTokenValidity"], tenant["enableTokenRevocation"]) == (8, True)

    return _clients_ready(auth).apply(check)


@pulumi.runtime.test
def test_the_way_back_switches_rotation_off_explicitly_and_restores_the_refresh_flow() -> Any:
    """`tenantRefreshTokenRotation: "false"`: rotation is sent as DISABLED, not left out, so
    Cognito is never asked for the refresh flow while it still has rotation on."""
    auth = _auth_only("r2", AuthConfig(tenant_refresh_rotation=False))

    def check(_: list[Any]) -> None:
        tenant = _one("aws:cognito/userPoolClient:UserPoolClient", "r2-auth-tenant-client")
        assert tenant["explicitAuthFlows"] == ["ALLOW_REFRESH_TOKEN_AUTH"]
        assert tenant["refreshTokenRotation"] == {"feature": "DISABLED"}

    return _clients_ready(auth).apply(check)


def test_a_client_never_has_an_empty_flow_list() -> None:
    """The isolation run's probe (2026-11-25): Cognito stores an empty list and still accepts
    an SRP sign-in against the client."""
    for rotation in (True, False, None):
        assert auth_module.explicit_auth_flows(rotation)
    assert auth_module.explicit_auth_flows(True) == ["ALLOW_CUSTOM_AUTH"]
    assert auth_module.explicit_auth_flows(False) == ["ALLOW_REFRESH_TOKEN_AUTH"]
    assert auth_module.explicit_auth_flows(None) == ["ALLOW_REFRESH_TOKEN_AUTH"]
    assert auth_module.refresh_token_rotation(None) is None


@pulumi.runtime.test
def test_no_pool_has_a_custom_auth_trigger() -> Any:
    """What keeps ALLOW_CUSTOM_AUTH safe: custom auth cannot start in a pool that has no
    define, create or verify auth-challenge trigger. Neither pool may ever get one."""
    auth = _auth_only(
        "r3",
        AuthConfig(tenant_refresh_rotation=True, platform_refresh_rotation=True),
    )
    forbidden = {"defineAuthChallenge", "createAuthChallenge", "verifyAuthChallengeResponse"}

    def check(_: list[Any]) -> None:
        pools = registered("aws:cognito/userPool:UserPool", "r3-")
        assert len(pools) == 2
        for name, pool in pools:
            triggers = set(pool.get("lambdaConfig") or {})
            assert not (triggers & forbidden), name
        # The names in the program are the same three, in the provider's spelling.
        assert {
            "".join(part.title() if i else part for i, part in enumerate(name.split("_")))
            for name in auth_module.CUSTOM_AUTH_TRIGGERS
        } == forbidden

    return _clients_ready(auth).apply(check)


def test_the_user_pool_code_never_names_a_custom_auth_trigger_argument() -> None:
    """The same rule, read from the source: the three trigger arguments appear only in the
    list of what is forbidden."""
    source = (REPO_ROOT / "infra/assay_infra/auth.py").read_text(encoding="utf-8")
    for name in auth_module.CUSTOM_AUTH_TRIGGERS:
        assert source.count(name) == 1, name
        assert f"{name}=" not in source


@pulumi.runtime.test
def test_app_clients_are_public_pkce_clients_with_the_specified_lifetimes() -> Any:
    auth, api, _ = _stack("c3")

    def check(_: list[Any]) -> None:
        for kind, host in (("tenant", "example.test"), ("platform", "admin.example.test")):
            client = _one("aws:cognito/userPoolClient:UserPoolClient", f"c3-auth-{kind}-client")
            assert client["generateSecret"] is False
            assert client["allowedOauthFlows"] == ["code"]
            assert client["allowedOauthFlowsUserPoolClient"] is True
            assert client["supportedIdentityProviders"] == ["COGNITO"]
            assert client["explicitAuthFlows"] == ["ALLOW_REFRESH_TOKEN_AUTH"]
            assert client["callbackUrls"] == [f"https://{host}/auth/callback"]
            assert client["logoutUrls"] == [f"https://{host}/"]
            assert (client["accessTokenValidity"], client["refreshTokenValidity"]) == (60, 8)
            assert client["tokenValidityUnits"] == {
                "accessToken": "minutes",
                "idToken": "minutes",
                "refreshToken": "hours",
            }
            assert client["enableTokenRevocation"] is True
            assert client["preventUserExistenceErrors"] == "ENABLED"
            # Never empty (that would mean every attribute), never the tenant ID.
            assert client["writeAttributes"] == ["name"]
            assert "aws.cognito.signin.user.admin" in client["allowedOauthScopes"]
        tenant_reads = _one("aws:cognito/userPoolClient:UserPoolClient", "c3-auth-tenant-client")
        assert "custom:tenant_id" in tenant_reads["readAttributes"]

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_managed_login_domains_and_branding() -> Any:
    auth, api, _ = _stack("c4")

    def check(_: list[Any]) -> None:
        for kind in ("tenant", "platform"):
            # The pool's own sign-in address (owner, 2026-12-18): a custom domain under the
            # sign-in certificate, at managed login version 2. It is the pool's only domain:
            # the prefix domain went on 2026-12-19 (owner).
            own = _one(
                "aws:cognito/userPoolDomain:UserPoolDomain", f"c4-auth-{kind}-sign-in-domain"
            )
            host = SIGN_IN.tenant_host if kind == "tenant" else SIGN_IN.platform_host
            assert own["domain"] == host
            assert own["certificateArn"] == SIGN_IN_CERTIFICATE
            assert own["managedLoginVersion"] == 2
            client = _one("aws:cognito/userPoolClient:UserPoolClient", f"c4-auth-{kind}-client")
            assert own["userPoolId"] == client["userPoolId"]
            domains = [
                n
                for n, _ in registered("aws:cognito/userPoolDomain:UserPoolDomain")
                if n.startswith(f"c4-auth-{kind}-")
            ]
            assert domains == [f"c4-auth-{kind}-sign-in-domain"]
            branding = _one(
                "aws:cognito/managedLoginBranding:ManagedLoginBranding", f"c4-auth-{kind}-branding"
            )
            # The provider takes settings or Cognito defaults, never both.
            assert "useCognitoProvidedValues" not in branding
            settings = json.loads(branding["settings"])
            assert settings["components"]["primaryButton"]["lightMode"]["defaults"] == {
                "backgroundColor": "14213dff",
                "textColor": "ffffffff",
            }
            categories = sorted(a["category"] for a in branding["assets"])
            assert categories == ["FAVICON_SVG", "FORM_LOGO"]
            for asset in branding["assets"]:
                assert (asset["extension"], asset["colorMode"]) == ("SVG", "LIGHT")
                # What is actually uploaded passes every check in assay_infra.branding.
                uploaded = Asset(
                    path="uploaded",
                    category=asset["category"],
                    extension=asset["extension"],
                    color_mode=asset["colorMode"],
                    content=base64.b64decode(asset["bytes"]),
                )
                assert asset_problems(uploaded) == []
            logo = next(a for a in branding["assets"] if a["category"] == "FORM_LOGO")
            assert 'viewBox="0 -10 520 140"' in base64.b64decode(logo["bytes"]).decode()

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_pre_token_trigger_outside_the_vpc_reads_only_its_pool() -> Any:
    auth, api, _ = _stack("c5")

    def check(_: list[Any]) -> None:
        function = _one("aws:lambda/function:Function", "c5-auth-pre-token-fn")
        assert function["architectures"] == ["x86_64"]
        assert function["packageType"] == "Image"
        assert function["timeout"] == 5
        assert "vpcConfig" not in function
        permission = _one("aws:lambda/permission:Permission", "c5-auth-pre-token-tenant-invoke")
        assert permission["principal"] == "cognito-idp.amazonaws.com"
        assert permission["sourceArn"].endswith("c5-auth-tenant-pool")
        assert permission["sourceAccount"] == ACCOUNT_ID
        policy = json.loads(
            _one("aws:iam/rolePolicy:RolePolicy", "c5-auth-pre-token-tenant-policy")["policy"]
        )
        cognito = [s for s in policy["Statement"] if s["Sid"] == "ReadMfaSettings"]
        assert cognito == [
            {
                "Sid": "ReadMfaSettings",
                "Effect": "Allow",
                "Action": "cognito-idp:AdminGetUser",
                "Resource": f"arn:aws:mock:{REGION}:{ACCOUNT_ID}:c5-auth-tenant-pool",
            }
        ]
        # Only the tenant pool has the trigger.
        assert [n for n, _ in registered("aws:lambda/permission:Permission", "c5-")] == [
            "c5-auth-pre-token-tenant-invoke"
        ]

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_jwks_is_fetched_for_each_pool_and_given_to_the_task() -> Any:
    auth, api, fetched = _stack("c6")

    def check(args: list[Any]) -> None:
        assert sorted(fetched) == [
            (REGION, "c6-auth-platform-pool-id"),
            (REGION, "c6-auth-tenant-pool-id"),
        ]
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "c6-api-task")
        [container] = json.loads(task["containerDefinitions"])
        env = {e["name"]: e["value"] for e in container["environment"]}
        assert env["COGNITO_TENANT_JWKS"] == FAKE_JWKS
        assert env["COGNITO_PLATFORM_JWKS"] == FAKE_JWKS
        assert env["COGNITO_TENANT_POOL_ID"] == "c6-auth-tenant-pool-id"
        assert env["COGNITO_TENANT_CLIENT_ID"] == "c6-auth-tenant-client-id"
        assert env["COGNITO_PLATFORM_CLIENT_ID"] == "c6-auth-platform-client-id"
        assert env["DB_NAME"] == DB.database_name
        assert env["AWS_REGION"] == REGION

    return _after_everything(auth, api).apply(check)


# --- API --------------------------------------------------------------------------------


@pulumi.runtime.test
def test_api_task_is_x86_fargate_non_root_and_read_only() -> Any:
    auth, api, _ = _stack("a1")

    def check(_: list[Any]) -> None:
        task = _one("aws:ecs/taskDefinition:TaskDefinition", "a1-api-task")
        assert (task["cpu"], task["memory"]) == ("512", "1024")
        assert task["requiresCompatibilities"] == ["FARGATE"]
        assert task["networkMode"] == "awsvpc"
        assert task["runtimePlatform"] == {
            "cpuArchitecture": "X86_64",
            "operatingSystemFamily": "LINUX",
        }
        [container] = json.loads(task["containerDefinitions"])
        assert container["user"] == "10001:10001"
        assert container["readonlyRootFilesystem"] is True
        assert container["privileged"] is False
        assert container["linuxParameters"] == {"capabilities": {"add": [], "drop": ["ALL"]}}
        assert container["image"].endswith("@sha256:" + "0" * 64)
        assert container["logConfiguration"]["logDriver"] == "awslogs"
        service = _one("aws:ecs/service:Service", "a1-api-service")
        assert service["desiredCount"] == 1
        assert service["launchType"] == "FARGATE"
        assert service["networkConfiguration"]["assignPublicIp"] is False
        assert service["networkConfiguration"]["subnets"] == ["a1-app-use1-az2-id"]
        assert service["enableExecuteCommand"] is False
        assert service["deploymentCircuitBreaker"] == {"enable": True, "rollback": True}

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_load_balancer_is_internal_https_only_and_reached_only_through_the_edge() -> Any:
    auth, api, _ = _stack("a2")

    def check(_: list[Any]) -> None:
        alb = _one("aws:lb/loadBalancer:LoadBalancer", "a2-api-alb")
        assert alb["internal"] is True
        assert alb["loadBalancerType"] == "application"
        assert sorted(alb["subnets"]) == ["a2-app-use1-az2-id", "a2-app-use1-az4-id"]
        assert alb["dropInvalidHeaderFields"] is True
        assert alb["accessLogs"]["enabled"] is True
        assert alb["accessLogs"]["prefix"] == "alb"
        # HTTPS only, with the validated certificate; no plain-HTTP listener.
        [(name, listener)] = registered("aws:lb/listener:Listener", "a2-")
        assert name == "a2-api-https"
        assert (listener["port"], listener["protocol"]) == (443, "HTTPS")
        assert listener["certificateArn"] == CERTIFICATE
        assert listener["sslPolicy"] == "ELBSecurityPolicy-TLS13-1-2-2021-06"
        # No inbound rule on the load balancer's group here: the edge adds CloudFront's.
        ingress = registered("aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule", "a2-")
        alb_ingress = [i for _, i in ingress if i["securityGroupId"] == "a2-api-alb-sg-id"]
        assert alb_ingress == []
        # The task's port is open to the load balancer only.
        task_in = [i for _, i in ingress if i["securityGroupId"] == "a2-api-task-sg-id"]
        assert [(i["fromPort"], i["referencedSecurityGroupId"]) for i in task_in] == [
            (8000, "a2-api-alb-sg-id")
        ]
        api_rules = registered(
            "aws:vpc/securityGroupIngressRule:SecurityGroupIngressRule", "a2-api-"
        )
        assert api_rules and all("cidrIpv4" not in i for _, i in api_rules)
        tg = _one("aws:lb/targetGroup:TargetGroup", "a2-api-tg")
        assert tg["targetType"] == "ip"
        assert tg["healthCheck"]["path"] == "/api/health"

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_task_role_has_exactly_its_four_permissions() -> Any:
    """Build step 6 added the fourth: sending ingest jobs. The TSS's invoke grant is attached
    by TenantStorage (assay_infra.tss), with the API's caller access."""
    auth, api, _ = _stack("a3")

    def check(_: list[Any]) -> None:
        policy = json.loads(_one("aws:iam/rolePolicy:RolePolicy", "a3-api-task-policy")["policy"])
        connect, cognito, provision, ingest = policy["Statement"]
        assert (ingest["Action"], ingest["Resource"]) == ("sqs:SendMessage", INGEST_QUEUE)
        assert connect["Action"] == "rds-db:connect"
        prefix = f"arn:aws:rds-db:{REGION}:{ACCOUNT_ID}:dbuser:cluster-MOCKRESOURCEID/"
        assert connect["Resource"] == [
            f"{prefix}app_tenant",
            f"{prefix}platform_reader",
            f"{prefix}platform_writer",
        ]
        assert (cognito["Action"], cognito["Resource"]) == (
            "lambda:InvokeFunction",
            COGNITO_ADMIN_API,
        )
        assert (provision["Action"], provision["Resource"]) == (
            "states:StartExecution",
            STATE_MACHINE,
        )
        assert {s["Effect"] for s in policy["Statement"]} == {"Allow"}

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_app_clients_may_write_only_the_display_name() -> Any:
    """Owner condition 1: the access token carries aws.cognito.signin.user.admin, so a user
    can call UpdateUserAttributes on themselves. Neither client may write email or
    custom:tenant_id; tests/isolation/cognito_clients.py tries it against Cognito."""
    auth, api, _ = _stack("c7")

    def check(_: list[Any]) -> None:
        assert CLIENT_WRITE_ATTRIBUTES == ("name",)
        for kind in ("tenant", "platform"):
            client = _one("aws:cognito/userPoolClient:UserPoolClient", f"c7-auth-{kind}-client")
            assert client["writeAttributes"] == ["name"], kind
            assert "aws.cognito.signin.user.admin" in client["allowedOauthScopes"]

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_both_pools_queue_sign_ins_and_password_resets() -> Any:
    auth, api, _ = _stack("c8")

    def check(_: list[Any]) -> None:
        for kind in ("tenant", "platform"):
            pool = _one("aws:cognito/userPool:UserPool", f"c8-auth-{kind}-pool")
            config = pool["lambdaConfig"]
            assert config["postAuthentication"] == AUTH_EVENT_TRIGGER, kind
            assert config["postConfirmation"] == AUTH_EVENT_TRIGGER, kind
        platform = _one("aws:cognito/userPool:UserPool", "c8-auth-platform-pool")
        assert "preTokenGenerationConfig" not in platform["lambdaConfig"]

    return _after_everything(auth, api).apply(check)


@pulumi.runtime.test
def test_api_5xx_alarm_notifies_the_topic() -> Any:
    auth, api, _ = _stack("a4")

    def check(_: list[Any]) -> None:
        alarm = _one("aws:cloudwatch/metricAlarm:MetricAlarm", "a4-api-5xx-alarm")
        assert alarm["alarmActions"] == [ALARM_TOPIC]
        metrics = {q["metric"]["metricName"] for q in alarm["metricQueries"] if q.get("metric")}
        assert metrics == {"HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count"}

    return _after_everything(auth, api).apply(check)


# The container definition exactly as ECS stored it after the first deploy (revision 1):
# the fields it adds to what was sent. Sending them too keeps the preview clean.
ECS_STORED_FIELDS = {
    "cpu": 0,
    "portMappings": [{"containerPort": 8000, "hostPort": 8000, "protocol": "tcp"}],
    "mountPoints": [],
    "volumesFrom": [],
    "systemControls": [],
    "linuxParameters": {"capabilities": {"add": [], "drop": ["ALL"]}},
}


def _task_environment(**overrides: str) -> dict[str, str]:
    env = {name: f"value-of-{name}" for name in TASK_VARIABLES}
    env["COGNITO_TENANT_JWKS"] = FAKE_JWKS
    env["COGNITO_PLATFORM_JWKS"] = FAKE_JWKS
    env.update(overrides)
    return env


def test_container_definition_is_written_as_ecs_stores_it() -> None:
    [container] = json.loads(
        container_definitions(
            image="repo@sha256:x", log_group="g", region=REGION, environment=_task_environment()
        )
    )
    for field, stored in ECS_STORED_FIELDS.items():
        assert container[field] == stored, field


@pytest.mark.parametrize(
    "jwks",
    [
        "",
        "not json",
        "{}",
        '{"keys": []}',
        '{"keys": [{"kid": "k", "kty": "RSA", "alg": "RS256"}]}',  # no use, n or e
        '{"keys": [{"kid": "k", "kty": "EC", "alg": "ES256", "use": "sig"}]}',
        "[]",
    ],
)
@pytest.mark.parametrize("name", ["COGNITO_TENANT_JWKS", "COGNITO_PLATFORM_JWKS"])
def test_task_definition_is_never_built_without_signing_keys(name: str, jwks: str) -> None:
    with pytest.raises(TaskEnvironmentError):
        check_environment(_task_environment(**{name: jwks}))
    with pytest.raises(TaskEnvironmentError):
        container_definitions(
            image="i", log_group="g", region=REGION, environment=_task_environment(**{name: jwks})
        )


@pytest.mark.parametrize("name", TASK_VARIABLES)
def test_task_definition_needs_every_variable(name: str) -> None:
    env = _task_environment()
    del env[name]
    with pytest.raises(TaskEnvironmentError, match=name):
        check_environment(env)


def test_a_complete_environment_passes() -> None:
    check_environment(_task_environment())


def test_task_role_policy_sorts_resources() -> None:
    policy = json.loads(
        task_role_policy(
            ["b", "a"], cognito_admin_function="f", state_machine="m", ingest_queue="q"
        )
    )
    assert policy["Statement"][0]["Resource"] == ["a", "b"]
    # Build step 6: the ingest queue, send only.
    assert policy["Statement"][-1] == {
        "Sid": "QueueIngestJobs",
        "Effect": "Allow",
        "Action": "sqs:SendMessage",
        "Resource": "q",
    }


# --- Helpers ------------------------------------------------------------------------------

# Pool inputs that hold message text, the invitation apart. Cognito validates them only at
# deploy time. None of them may be set: verification and reset codes keep Cognito's text.
MESSAGE_INPUTS = (
    "emailVerificationMessage",
    "emailVerificationSubject",
    "smsAuthenticationMessage",
    "smsVerificationMessage",
    "verificationMessageTemplate",
)


def _assert_only_the_invitation(
    pool: dict[str, Any], host: str, sign_in_host: str, *, setup_page: bool = False
) -> None:
    """The invitation is the pool's one custom message (owner, 2026-12-14): the owner's text,
    with this pool's own portal address, its own temporary-password days and (owner,
    2026-12-19) its own sign-in host, and all three fields given (the provider sends each,
    set or not, and "" fails: the failed first `pulumi up` of step 3). Until 2026-12-14 this
    helper required that there was none."""
    assert pool["emailConfiguration"]["emailSendingAccount"] == "COGNITO_DEFAULT"
    # Since 2026-12-21 (owner) the tenant pool's invitation is the set-up one: its link goes
    # to the portal's set-up page, and it names no sign-in host.
    written = (
        invitation.write_setup(f"https://{host}/", 7)
        if setup_page
        else invitation.write(f"https://{host}/", 7, sign_in_host)
    )
    assert pool["adminCreateUserConfig"] == {
        "allowAdminCreateUserOnly": True,
        "inviteMessageTemplate": {
            "emailMessage": written.email_message,
            "emailSubject": written.email_subject,
            "smsMessage": written.sms_message,
        },
    }
    assert f'<a href="https://{host}/">https://{host}/</a>' in written.email_message
    if setup_page:
        # The portal's own page names the entry, so the email names no sign-in host.
        assert f'<a href="https://{host}/setup">https://{host}/setup</a>' in written.email_message
        assert 'Your app will list it as "Assay Insights" with your email' in written.email_message
        assert sign_in_host not in written.email_message
    else:
        assert f'Your app will list it as "{sign_in_host}" followed' in written.email_message
    for name in MESSAGE_INPUTS:
        assert name not in pool, name
    # Without an SMS configuration no SMS can be sent: the SMS text is stored and never used.
    assert "smsConfiguration" not in pool


def test_canonical_jwks_keeps_only_public_signing_keys() -> None:
    document = {
        "keys": [
            {"kid": "b", "kty": "RSA", "alg": "RS256", "use": "sig", "n": "nb", "e": "AQAB"},
            {
                "kid": "a",
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "n": "na",
                "e": "AQAB",
                "x": 1,
            },
            {"kid": "enc", "kty": "RSA", "alg": "RSA-OAEP", "use": "enc", "n": "n", "e": "AQAB"},
        ]
    }
    result = json.loads(canonical_jwks(document))
    assert [k["kid"] for k in result["keys"]] == ["a", "b"]
    assert set(result["keys"][0]) == {"alg", "e", "kid", "kty", "n", "use"}
    with pytest.raises(ValueError, match="no RS256 signing key"):
        canonical_jwks({"keys": []})


def test_jwks_url() -> None:
    assert jwks_url("us-east-1", "us-east-1_Abc") == (
        "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Abc/.well-known/jwks.json"
    )


@pytest.mark.parametrize("key", ["tenantAuthDomainPrefix", "platformAuthDomainPrefix"])
def test_a_stack_that_still_names_a_prefix_domain_is_refused(key: str) -> None:
    """The two prefix domains went on 2026-12-19 (owner), and their rules with them: a
    leftover key stops the preview, so nobody takes it for an address that exists."""
    with pytest.raises(ValueError, match=f"{key} is no longer a setting"):
        no_prefix_domains({key: "assay-test"})
    with pytest.raises(ValueError, match="no longer a setting"):
        no_prefix_domains({key: ""})
    no_prefix_domains({})
    no_prefix_domains({"tenantAuthDomainPrefix": None, "platformAuthDomainPrefix": None})
