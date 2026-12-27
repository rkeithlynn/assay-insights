"""The API: FastAPI on ECS Fargate behind an internal Application Load Balancer.

BUILD_SPEC.md section 4, item 6. One task (0.5 vCPU, 1 GB, X86_64) in the workload subnet,
running as a non-root user with a read-only root filesystem. The load balancer spans the two
app subnets (it needs two zones).

The load balancer listens on HTTPS only, with the portal hosts' certificate, and its security
group admits only CloudFront's VPC origin (the rule is added by `assay_infra.edge`). Its
access logs go to the edge's logging bucket.

The task signs in to Aurora with IAM database authentication as `app_tenant` (tenant
routes), `platform_reader` (admin reads) and `platform_writer` (admin changes). Its only other
AWS permissions: invoke the API's Cognito admin function, start the tenant provisioning
state machine, and (build step 6) send ingest jobs to the pipeline's queue. The TSS grants it
`execute-api:Invoke` as caller `api`, with UPLOAD and READ access only. Every call goes
through an interface endpoint whose policy names this role.

The task role is created before the TSS (`api_task_role`), which must name it as a caller.
It has an alias to its place under this component, where it was created in build step 3,
so Pulumi keeps the same role instead of replacing it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pulumi
import pulumi_aws as aws

from assay_infra.auth import REFRESH_TOKEN_HOURS, Auth, canonical_jwks
from assay_infra.database import Database, db_user_arn
from assay_infra.images import WORKSPACE_MANIFESTS, ContainerImage
from assay_infra.network import Network

APP_TENANT_DB_USER = "app_tenant"  # assay_db.roles.APP_TENANT
PLATFORM_READER_DB_USER = "platform_reader"  # assay_db.roles.PLATFORM_READER
PLATFORM_WRITER_DB_USER = "platform_writer"  # assay_db.roles.PLATFORM_WRITER
API_DB_USERS = (APP_TENANT_DB_USER, PLATFORM_READER_DB_USER, PLATFORM_WRITER_DB_USER)

DOCKERFILE = "api/Dockerfile"
# The image ships the TSS client and the shared schemas too (build step 6).
IMAGE_TREES = ("db/assay_db", "api/assay_api", "schemas/assay_schemas", "tss/assay_tss")

CONTAINER_NAME = "api"
CONTAINER_PORT = 8000  # assay_api.__main__.PORT
CONTAINER_USER = "10001:10001"  # api/Dockerfile
TASK_CPU = "512"
TASK_MEMORY = "1024"
HEALTH_PATH = "/api/health"
TLS_POLICY = "ELBSecurityPolicy-TLS13-1-2-2021-06"
ACCESS_LOG_PREFIX = "alb"
# API 5xx alarm: this many server errors (target or load balancer) in five minutes.
SERVER_ERRORS_THRESHOLD = 5

# The variables assay_api.settings.Settings.from_env reads (DB_CA_BUNDLE is in the image).
JWKS_VARIABLES = ("COGNITO_TENANT_JWKS", "COGNITO_PLATFORM_JWKS")
TASK_VARIABLES = (
    "AWS_REGION",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "COGNITO_TENANT_POOL_ID",
    "COGNITO_TENANT_CLIENT_ID",
    "COGNITO_PLATFORM_POOL_ID",
    "COGNITO_PLATFORM_CLIENT_ID",
    "COGNITO_ADMIN_FUNCTION",
    "PROVISIONING_STATE_MACHINE_ARN",
    "TSS_ENDPOINT_URL",
    "INGEST_QUEUE_URL",
    # The platform's own page ceiling (stack config `textMaxPages`): the most a master admin
    # may set as a tenant's ceiling.
    "TEXT_MAX_PAGES",
    # The most documents one request may mark as reviewed (stack config `reviewManyMax`).
    "REVIEW_MANY_MAX",
    # The longest a tenant session may last from its sign-in (owner, 2026-12-13): the app
    # clients' refresh token lifetime, from the same one setting.
    "SESSION_MAX_AGE_SECONDS",
    *JWKS_VARIABLES,
)
LOG_RETENTION_DAYS = 30


def _json(document: object) -> str:
    return json.dumps(document, separators=(",", ":"))


def _ecs_tasks_trust(account_id: str, region: str) -> str:
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                    "Condition": {
                        "StringEquals": {"aws:SourceAccount": account_id},
                        "ArnLike": {"aws:SourceArn": f"arn:aws:ecs:{region}:{account_id}:*"},
                    },
                }
            ],
        }
    )


def execution_role_policy(*, repository: str, log_group: str) -> str:
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    # GetAuthorizationToken does not support resource scoping.
                    "Sid": "EcrAuth",
                    "Effect": "Allow",
                    "Action": "ecr:GetAuthorizationToken",
                    "Resource": "*",
                },
                {
                    "Sid": "EcrPull",
                    "Effect": "Allow",
                    "Action": [
                        "ecr:BatchCheckLayerAvailability",
                        "ecr:BatchGetImage",
                        "ecr:GetDownloadUrlForLayer",
                    ],
                    "Resource": repository,
                },
                {
                    "Sid": "Logs",
                    "Effect": "Allow",
                    "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                    "Resource": f"{log_group}:*",
                },
            ],
        }
    )


def task_role_policy(
    db_users: list[str], *, cognito_admin_function: str, state_machine: str, ingest_queue: str
) -> str:
    return _json(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "ConnectAsApiRoles",
                    "Effect": "Allow",
                    "Action": "rds-db:connect",
                    "Resource": sorted(db_users),
                },
                {
                    "Sid": "CognitoAdminForUserChanges",
                    "Effect": "Allow",
                    "Action": "lambda:InvokeFunction",
                    "Resource": cognito_admin_function,
                },
                {
                    "Sid": "StartTenantProvisioning",
                    "Effect": "Allow",
                    "Action": "states:StartExecution",
                    "Resource": state_machine,
                },
                {
                    "Sid": "QueueIngestJobs",
                    "Effect": "Allow",
                    "Action": "sqs:SendMessage",
                    "Resource": ingest_queue,
                },
            ],
        }
    )


COMPONENT_TYPE = "assay:compute:ApiService"
TASK_ROLE_DESCRIPTION = "API task: database sign-in, Cognito admin calls, tenant provisioning"


def api_task_role(name: str, *, account_id: pulumi.Input[str], region: str) -> aws.iam.Role:
    """The API's task role, created before the TSS (which names it as a caller).

    Until build step 6 it was a child of the ApiService component `name`; the alias tells
    Pulumi it is that same role, so it is not replaced. Name, description and trust policy
    are unchanged.
    """
    trust = pulumi.Output.from_input(account_id).apply(lambda acct: _ecs_tasks_trust(acct, region))
    return aws.iam.Role(
        f"{name}-task-role",
        description=TASK_ROLE_DESCRIPTION,
        assume_role_policy=trust,
        opts=pulumi.ResourceOptions(
            aliases=[pulumi.Alias(parent=pulumi.create_urn(name, COMPONENT_TYPE))]
        ),
    )


class TaskEnvironmentError(ValueError):
    """The API task would start without what it needs. Fails the preview or the update."""


def check_environment(environment: Mapping[str, str]) -> None:
    """Every variable the API reads is set, and both JWKS hold an RS256 signing key.

    The JWKS is read from Cognito at `pulumi up`. A task given an empty one could verify no
    token, so the task definition is never built with one.
    """
    missing = [name for name in TASK_VARIABLES if not environment.get(name)]
    if missing:
        raise TaskEnvironmentError(f"API task environment lacks {', '.join(missing)}")
    for name in JWKS_VARIABLES:
        try:
            canonical_jwks(json.loads(environment[name]))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise TaskEnvironmentError(f"{name} holds no usable signing key: {exc}") from None


def container_definitions(
    *, image: str, log_group: str, region: str, environment: Mapping[str, str]
) -> str:
    check_environment(environment)
    # Written exactly as ECS stores a container definition: under awsvpc it sets hostPort
    # to containerPort, and it adds cpu 0 and empty mountPoints, volumesFrom,
    # systemControls and capabilities.add. Leaving them out made every preview replace the
    # task definition (after the first deploy of step 3). The task's CPU is set on the
    # task definition; 0 here means the container has no reservation of its own.
    return json.dumps(
        [
            {
                "name": CONTAINER_NAME,
                "image": image,
                "cpu": 0,
                "essential": True,
                "user": CONTAINER_USER,
                "readonlyRootFilesystem": True,
                "privileged": False,
                "portMappings": [
                    {
                        "containerPort": CONTAINER_PORT,
                        "hostPort": CONTAINER_PORT,
                        "protocol": "tcp",
                    }
                ],
                "environment": [{"name": k, "value": v} for k, v in sorted(environment.items())],
                "linuxParameters": {"capabilities": {"add": [], "drop": ["ALL"]}},
                "mountPoints": [],
                "volumesFrom": [],
                "systemControls": [],
                "logConfiguration": {
                    "logDriver": "awslogs",
                    "options": {
                        "awslogs-group": log_group,
                        "awslogs-region": region,
                        "awslogs-stream-prefix": CONTAINER_NAME,
                        "mode": "non-blocking",
                    },
                },
            }
        ],
        sort_keys=True,
    )


class ApiService(pulumi.ComponentResource):
    def __init__(
        self,
        name: str,
        *,
        repo_root: Path,
        region: str,
        account_id: pulumi.Input[str],
        network: Network,
        database: Database,
        database_name: str,
        auth: Auth,
        cognito_admin_function_arn: pulumi.Input[str],
        state_machine_arn: pulumi.Input[str],
        # Build step 6: the role made by `api_task_role`, the TSS's private API, and the
        # pipeline's ingest queue.
        task_role: aws.iam.Role,
        tss_endpoint_url: pulumi.Input[str],
        ingest_queue_arn: pulumi.Input[str],
        ingest_queue_url: pulumi.Input[str],
        # The validated certificate for the portal hosts, and the edge's logging bucket.
        certificate_arn: pulumi.Input[str],
        access_logs_bucket: pulumi.Input[str],
        access_logs_ready: pulumi.Resource,
        alarm_topic_arn: pulumi.Input[str],
        # Stack config `textMaxPages`: the platform's page ceiling, for the limits routes.
        text_max_pages: int,
        # Stack config `reviewManyMax`: the most documents one request may mark as
        # reviewed.
        review_many_max: int,
        aws_profile: str | None = None,
        # Sleep (stack config `sleep`, dev only; owner, 2026-11-28): no task runs, and the
        # 5xx alarm's actions are off, because a load balancer with no target answers 503.
        sleeping: bool = False,
        # The query (owner, 2026-12-07): the profile IDs the API may call (every catalog
        # model with the `query` job; owner, 2026-12-13), and the role's Bedrock policy for
        # them and the embedding model, built by the program. Both or neither.
        query_profile_ids: tuple[str, ...] = (),
        query_policy: pulumi.Input[str] | None = None,
        # The most one question may cost, in US dollars (stack config `questionCostCap`;
        # owner, 2026-12-13). Handed to the task with the query profiles.
        question_cost_cap: str | None = None,
        # Contract Analysis (owner, 2026-12-25): the one profile allowed until a tenant's
        # admin chooses, and the most one analysis may cost. Given with the query profiles.
        analysis_default_profile: str | None = None,
        analysis_cost_cap: str | None = None,
        # The Envelope summary (owner, 2026-12-27): the most one summary may cost. Given
        # with the query profiles.
        summary_cost_cap: str | None = None,
        # The refresh token lifetime in hours (assay_infra.auth.REFRESH_TOKEN_HOURS): the
        # one setting that drives both the app clients and the API's refusal of a
        # tenant token whose sign-in is older (owner, 2026-12-13).
        session_max_age_hours: int = REFRESH_TOKEN_HOURS,
        vector_dimensions: int | None = None,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(COMPONENT_TYPE, name, None, opts)
        if bool(query_profile_ids) != (query_policy is not None):
            raise ValueError("the API's query profiles and its query policy go together")
        child = pulumi.ResourceOptions(parent=self)
        account = pulumi.Output.from_input(account_id)

        self.image = ContainerImage(
            name,
            repo_root=repo_root,
            dockerfile=DOCKERFILE,
            files=WORKSPACE_MANIFESTS,
            trees=IMAGE_TREES,
            region=region,
            account_id=account_id,
            aws_profile=aws_profile,
            opts=child,
        )

        self.log_group = aws.cloudwatch.LogGroup(
            f"{name}-logs",
            name=f"/aws/ecs/{name}",
            retention_in_days=LOG_RETENTION_DAYS,
            opts=child,
        )

        # --- IAM ------------------------------------------------------------------------
        trust = account.apply(lambda acct: _ecs_tasks_trust(acct, region))
        self.execution_role = aws.iam.Role(
            f"{name}-execution-role",
            description="API task execution: pull the image, write logs",
            assume_role_policy=trust,
            opts=child,
        )
        aws.iam.RolePolicy(
            f"{name}-execution-policy",
            role=self.execution_role.id,
            policy=pulumi.Output.all(
                repository=self.image.repository.arn, log_group=self.log_group.arn
            ).apply(lambda a: execution_role_policy(**a)),
            opts=child,
        )
        self.task_role = task_role
        self.task_role_policy = aws.iam.RolePolicy(
            f"{name}-task-policy",
            role=self.task_role.id,
            policy=pulumi.Output.all(
                db_users=pulumi.Output.all(
                    *[
                        db_user_arn(region, account_id, database.cluster_resource_id, user)
                        for user in API_DB_USERS
                    ]
                ),
                cognito_admin_function=cognito_admin_function_arn,
                state_machine=state_machine_arn,
                ingest_queue=ingest_queue_arn,
            ).apply(
                lambda a: task_role_policy(
                    list(a["db_users"]),
                    cognito_admin_function=a["cognito_admin_function"],
                    state_machine=a["state_machine"],
                    ingest_queue=a["ingest_queue"],
                )
            ),
            opts=child,
        )

        # The query's Bedrock permission, in a policy of its own (owner, 2026-12-07).
        self.query_policy = (
            aws.iam.RolePolicy(
                f"{name}-query-policy",
                role=self.task_role.id,
                policy=query_policy,
                opts=child,
            )
            if query_policy is not None
            else None
        )

        # --- Security groups --------------------------------------------------------------
        self.alb_security_group = aws.ec2.SecurityGroup(
            f"{name}-alb-sg",
            vpc_id=network.vpc.id,
            # A security group's description cannot change without replacing the group, so
            # this one keeps its build step 3 text. Its only inbound rule now admits CloudFront's
            # VPC origin (assay_infra.edge).
            description="API load balancer: no inbound until the CloudFront VPC origin exists",
            tags={"Name": f"{name}-alb"},
            opts=child,
        )
        self.task_security_group = aws.ec2.SecurityGroup(
            f"{name}-task-sg",
            vpc_id=network.vpc.id,
            description="API task: its port from the API load balancer only",
            tags={"Name": f"{name}-task"},
            opts=child,
        )
        self.security_group_rules: list[pulumi.CustomResource] = [
            aws.vpc.SecurityGroupEgressRule(
                f"{name}-alb-out-task",
                security_group_id=self.alb_security_group.id,
                description="To the API task",
                ip_protocol="tcp",
                from_port=CONTAINER_PORT,
                to_port=CONTAINER_PORT,
                referenced_security_group_id=self.task_security_group.id,
                opts=child,
            ),
            aws.vpc.SecurityGroupIngressRule(
                f"{name}-task-in-alb",
                security_group_id=self.task_security_group.id,
                description="From the API load balancer",
                ip_protocol="tcp",
                from_port=CONTAINER_PORT,
                to_port=CONTAINER_PORT,
                referenced_security_group_id=self.alb_security_group.id,
                opts=child,
            ),
        ]

        # --- Load balancer ----------------------------------------------------------------
        self.load_balancer = aws.lb.LoadBalancer(
            f"{name}-alb",
            name=name,
            internal=True,
            load_balancer_type="application",
            subnets=[s.id for s in network.app_subnets],
            security_groups=[self.alb_security_group.id],
            drop_invalid_header_fields=True,
            enable_deletion_protection=True,
            idle_timeout=120,
            access_logs=aws.lb.LoadBalancerAccessLogsArgs(
                bucket=access_logs_bucket, prefix=ACCESS_LOG_PREFIX, enabled=True
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[access_logs_ready]),
        )
        self.target_group = aws.lb.TargetGroup(
            f"{name}-tg",
            name=name,
            target_type="ip",
            protocol="HTTP",
            port=CONTAINER_PORT,
            vpc_id=network.vpc.id,
            deregistration_delay=30,
            health_check=aws.lb.TargetGroupHealthCheckArgs(
                path=HEALTH_PATH,
                protocol="HTTP",
                matcher="200",
                interval=15,
                timeout=5,
                healthy_threshold=2,
                unhealthy_threshold=3,
            ),
            opts=child,
        )
        # HTTPS only. CloudFront checks the certificate against the viewer's Host header,
        # which the /api/* behaviour forwards; the certificate covers both portal hosts.
        self.listener = aws.lb.Listener(
            f"{name}-https",
            load_balancer_arn=self.load_balancer.arn,
            port=443,
            protocol="HTTPS",
            ssl_policy=TLS_POLICY,
            certificate_arn=certificate_arn,
            default_actions=[
                aws.lb.ListenerDefaultActionArgs(
                    type="forward", target_group_arn=self.target_group.arn
                )
            ],
            opts=child,
        )

        # --- Task and service -------------------------------------------------------------
        self.cluster = aws.ecs.Cluster(
            f"{name}-cluster",
            name=name,
            settings=[aws.ecs.ClusterSettingArgs(name="containerInsights", value="enabled")],
            opts=child,
        )
        environment = pulumi.Output.all(
            DB_HOST=database.endpoint,
            DB_PORT=database.port.apply(str),
            COGNITO_TENANT_POOL_ID=auth.tenant.pool.id,
            COGNITO_TENANT_CLIENT_ID=auth.tenant.client.id,
            COGNITO_TENANT_JWKS=auth.tenant_jwks,
            COGNITO_PLATFORM_POOL_ID=auth.platform.pool.id,
            COGNITO_PLATFORM_CLIENT_ID=auth.platform.client.id,
            COGNITO_PLATFORM_JWKS=auth.platform_jwks,
            COGNITO_ADMIN_FUNCTION=cognito_admin_function_arn,
            PROVISIONING_STATE_MACHINE_ARN=state_machine_arn,
            TSS_ENDPOINT_URL=tss_endpoint_url,
            INGEST_QUEUE_URL=ingest_queue_url,
        ).apply(
            lambda env: {
                **env,
                "AWS_REGION": region,
                "DB_NAME": database_name,
                "TEXT_MAX_PAGES": str(text_max_pages),
                "REVIEW_MANY_MAX": str(review_many_max),
                "SESSION_MAX_AGE_SECONDS": str(session_max_age_hours * 3600),
                **(
                    {
                        "QUERY_PROFILES": ",".join(query_profile_ids),
                        "VECTOR_DIMENSIONS": str(vector_dimensions),
                        **(
                            {"QUESTION_COST_CAP": question_cost_cap}
                            if question_cost_cap is not None
                            else {}
                        ),
                        **(
                            {"ANALYSIS_DEFAULT_PROFILE": analysis_default_profile}
                            if analysis_default_profile
                            else {}
                        ),
                        **(
                            {"ANALYSIS_COST_CAP": analysis_cost_cap}
                            if analysis_cost_cap is not None
                            else {}
                        ),
                        **(
                            {"SUMMARY_COST_CAP": summary_cost_cap}
                            if summary_cost_cap is not None
                            else {}
                        ),
                    }
                    if query_profile_ids
                    else {}
                ),
            }
        )
        self.task_definition = aws.ecs.TaskDefinition(
            f"{name}-task",
            family=name,
            cpu=TASK_CPU,
            memory=TASK_MEMORY,
            network_mode="awsvpc",
            requires_compatibilities=["FARGATE"],
            runtime_platform=aws.ecs.TaskDefinitionRuntimePlatformArgs(
                cpu_architecture="X86_64", operating_system_family="LINUX"
            ),
            execution_role_arn=self.execution_role.arn,
            task_role_arn=self.task_role.arn,
            container_definitions=pulumi.Output.all(
                image=self.image.image_uri, log_group=self.log_group.name, environment=environment
            ).apply(lambda a: container_definitions(region=region, **a)),
            opts=child,
        )
        self.service = aws.ecs.Service(
            f"{name}-service",
            name=name,
            cluster=self.cluster.arn,
            task_definition=self.task_definition.arn,
            desired_count=0 if sleeping else 1,
            launch_type="FARGATE",
            platform_version="LATEST",
            network_configuration=aws.ecs.ServiceNetworkConfigurationArgs(
                subnets=[network.workload_subnet.id],
                security_groups=[network.workload_security_group.id, self.task_security_group.id],
                assign_public_ip=False,
            ),
            load_balancers=[
                aws.ecs.ServiceLoadBalancerArgs(
                    target_group_arn=self.target_group.arn,
                    container_name=CONTAINER_NAME,
                    container_port=CONTAINER_PORT,
                )
            ],
            health_check_grace_period_seconds=60,
            deployment_minimum_healthy_percent=100,
            deployment_maximum_percent=200,
            deployment_circuit_breaker=aws.ecs.ServiceDeploymentCircuitBreakerArgs(
                enable=True, rollback=True
            ),
            enable_execute_command=False,
            propagate_tags="SERVICE",
            wait_for_steady_state=False,
            opts=pulumi.ResourceOptions(
                parent=self, depends_on=[self.listener, self.task_role_policy]
            ),
        )

        # Section 4, item 9: alarm on the API's server errors.
        self.server_errors_alarm = aws.cloudwatch.MetricAlarm(
            f"{name}-5xx-alarm",
            name=f"{name}-5xx",
            alarm_description="The API returned server errors (5xx) through its load balancer.",
            alarm_actions=[alarm_topic_arn],
            # Asleep, the alarm still evaluates and still names the topic; it only sends
            # nothing. Awake, this is the default the alarm always had.
            actions_enabled=not sleeping,
            metric_queries=[
                aws.cloudwatch.MetricAlarmMetricQueryArgs(
                    id="errors",
                    expression="FILL(target, 0) + FILL(balancer, 0)",
                    label="API 5xx responses",
                    return_data=True,
                ),
                *[
                    aws.cloudwatch.MetricAlarmMetricQueryArgs(
                        id=query_id,
                        metric=aws.cloudwatch.MetricAlarmMetricQueryMetricArgs(
                            namespace="AWS/ApplicationELB",
                            metric_name=metric,
                            dimensions={"LoadBalancer": self.load_balancer.arn_suffix},
                            stat="Sum",
                            period=300,
                        ),
                    )
                    for query_id, metric in (
                        ("target", "HTTPCode_Target_5XX_Count"),
                        ("balancer", "HTTPCode_ELB_5XX_Count"),
                    )
                ],
            ],
            evaluation_periods=1,
            threshold=SERVER_ERRORS_THRESHOLD,
            comparison_operator="GreaterThanOrEqualToThreshold",
            treat_missing_data="notBreaching",
            opts=child,
        )

        self.register_outputs(
            {
                "load_balancer_dns_name": self.load_balancer.dns_name,
                "cluster_name": self.cluster.name,
                "service_name": self.service.name,
            }
        )
