"""assay-platform Pulumi program.

Build order follows BUILD_SPEC.md section 4. Implemented so far: 1 (DNS and certificate),
2 (network), 3 (database, with the migration Lambda), 4 (Cognito, with the audit triggers),
5 (the Tenant Storage Service, with tenant provisioning), 6 (the API), 7 (the edge), 8 (the
pipeline, build step 6 first half: scan routing, the ingest queue, fingerprint) and the
alarms of 9.
"""

from pathlib import Path

import pulumi
import pulumi_aws as aws

from assay_infra.alerts import Alerts, SecurityNotices
from assay_infra.api import ApiService, api_task_role
from assay_infra.auth import Auth
from assay_infra.auth_events import AuthEvents
from assay_infra.cognito_admin import CognitoAdminApi
from assay_infra.config import load_config
from assay_infra.database import Database
from assay_infra.dns import DnsAndCertificate
from assay_infra.edge import Edge, EdgeLogs
from assay_infra.images import WORKSPACE_MANIFESTS, ContainerImage
from assay_infra.isolation import SERVICE_NAME as ISOLATION_SERVICE
from assay_infra.isolation import IsolationRunner, runner_role
from assay_infra.migrations import MigrationRunner
from assay_infra.network import Network, states_endpoint_policy
from assay_infra.pipeline import (
    CASES_SERVICE,
    SCAN_SERVICE,
    STEPS_SERVICE,
    SWEEPER_SERVICE,
    WORKER_SERVICE,
    BedrockProfile,
    Pipeline,
    bedrock_endpoint_policy,
    bedrock_profile,
    embedding_model_arn,
    pipeline_roles,
    textract_endpoint_policy,
)
from assay_infra.provisioning import Provisioning
from assay_infra.query_policy import api_query_policy
from assay_infra.seed import SeedFunction
from assay_infra.signin import SignInCertificate
from assay_infra.tss import TenantStorage, TssCaller
from assay_infra.vectors import endpoint_check_bucket, s3vectors_endpoint_policy

REPO_ROOT = Path(__file__).resolve().parent.parent

# The in-VPC Lambda image for the auth-event consumer and the seed function.
OPS_DOCKERFILE = "api/lambda.Dockerfile"
OPS_SOURCES = (
    "api/assay_api/__init__.py",
    "api/assay_api/auth_event_consumer.py",
    "api/assay_api/seed.py",
    "api/assay_api/services.py",
    "api/assay_api/tenants.py",
    "api/assay_api/users.py",
)

config = load_config()
prefix = config.name_prefix
account_id = aws.get_caller_identity_output().account_id
aws_profile = pulumi.Config("aws").get("profile")
default_models = (config.models.default_ingest_model, config.models.default_query_model)

edge_dns = DnsAndCertificate("edge", zone_name=config.dns.hosted_zone, hosts=config.dns.hosts)
certificate = edge_dns.validated()
# Our own sign-in addresses (owner, 2026-12-18): a second certificate, for exactly the two
# sign-in hosts. Each pool's custom domain is created once ACM has issued it.
sign_in_certificate = SignInCertificate(
    "sign-in", zone_id=edge_dns.zone.zone_id, hosts=config.sign_in.hosts
)

network = Network(prefix, cfg=config.network, region=config.region, account_id=account_id)

database = Database(f"{prefix}-db", cfg=config.database, network=network, account_id=account_id)

migrations = MigrationRunner(
    f"{prefix}-db-migrate",
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    network=network,
    database=database,
    database_name=config.database.database_name,
    aws_profile=aws_profile,
    sleeping=config.sleeping,
)

alerts = Alerts(
    f"{prefix}-alarms",
    email=config.alerts.email,
    region=config.region,
    account_id=account_id,
)

# Sign-ins and password resets (section 7a). The trigger exists before the pools name it.
auth_events = AuthEvents(
    f"{prefix}-auth-events",
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    network=network,
    alarm_topic_arn=alerts.topic.arn,
    aws_profile=aws_profile,
)

auth = Auth(
    f"{prefix}-auth",
    cfg=config.auth,
    dns=config.dns,
    sign_in=config.sign_in,
    zone_id=edge_dns.zone.zone_id,
    sign_in_certificate_arn=sign_in_certificate.issued_arn,
    region=config.region,
    account_id=account_id,
    repo_root=REPO_ROOT,
    auth_event_lambda_arn=auth_events.trigger_function.arn,
    aws_profile=aws_profile,
)
auth_events.attach(f"{prefix}-auth-events-tenant", auth.tenant.pool, account_id)
auth_events.attach(f"{prefix}-auth-events-platform", auth.platform.pool, account_id)

ops_image = ContainerImage(
    f"{prefix}-ops",
    repo_root=REPO_ROOT,
    dockerfile=OPS_DOCKERFILE,
    files=(*WORKSPACE_MANIFESTS, *OPS_SOURCES),
    trees=("db/assay_db",),
    region=config.region,
    account_id=account_id,
    lambda_pull=True,
    aws_profile=aws_profile,
)
auth_events.add_consumer(
    image_uri=ops_image.image_uri,
    database=database,
    database_name=config.database.database_name,
    pool_ids=(auth.tenant.pool.id, auth.platform.pool.id),
)

# Every TSS caller's role exists before the TSS does, which names each one with the
# accesses it may ask for (build step 6). The API signs upload and view links; the pipeline's
# functions get pipeline access; the isolation test runner (development stacks only) tries
# all three.
api_name = f"{prefix}-api"
api_role = api_task_role(api_name, account_id=account_id, region=config.region)
pipeline_name = f"{prefix}-pipeline"
pipeline_role = pipeline_roles(pipeline_name, account_id, config.region)
PIPELINE_ACCESS = ("pipeline",)
tss_callers: dict[str, TssCaller] = {
    # The API: upload and view links, and since 2026-12-07 the chat log (`chat`: write under
    # chat/ only).
    # And since temporary packages (2026-12-27) `case_upload`: write under one package's
    # prefix of the tenant's cases bucket, to sign that package's upload links.
    "api": TssCaller(  # assay_api.storage.SERVICE
        # And since Contract Analysis and the Envelope summary take a draft package
        # (2026-12-27): what was read from a ready one (`case_text_read`), that package's
        # commentaries (`case_commentary`) and its summaries (`case_summary`), each a session
        # of its own for one package. No uploaded file, no removal.
        role=api_role,
        access=(
            "read",
            "upload",
            "chat",
            "case_upload",
            "case_text_read",
            "case_commentary",
            "case_summary",
        ),
    ),
    SCAN_SERVICE: TssCaller(role=pipeline_role.scan, access=PIPELINE_ACCESS),
    STEPS_SERVICE: TssCaller(role=pipeline_role.steps, access=PIPELINE_ACCESS),
    # The sweeper also removes an earlier attempt's vectors (owner, 2026-12-21): the one
    # caller of the pipeline that may ask for `vector_cleanup`.
    # And an ended package's uploaded files (2026-12-27): `case_remove`, for one package
    # at a time.
    # And what was read from such a package (slice 3): `case_text_remove`, its one object.
    SWEEPER_SERVICE: TssCaller(
        role=pipeline_role.sweeper,
        # And a draft's commentary or Envelope summary whose period is over: each kind by a
        # session of its own, one package at a time.
        access=(
            *PIPELINE_ACCESS,
            "vector_cleanup",
            "case_remove",
            "case_text_remove",
            "case_commentary_remove",
            "case_summary_remove",
        ),
    ),
    # The function that records scan verdicts for cases buckets: it removes a refused
    # package's files, and can ask for nothing else. No pipeline access.
    CASES_SERVICE: TssCaller(role=pipeline_role.cases, access=("case_remove", "case_text_remove")),
    # The worker task (build step 6, second half): its own route, /resolve-worker, against
    # an attempt grant, for one document's keys. It can never name a tenant.
    WORKER_SERVICE: TssCaller(role=pipeline_role.worker, access=("worker",)),
}
isolation_name = f"{prefix}-isolation-tests"
# What the isolation runner may ask the storage service for: every access a caller may name.
RUNNER_ACCESS = (
    "pipeline",
    "read",
    "upload",
    "chat",
    "vector_cleanup",
    # Temporary packages, slice 2: the run writes one object under the isolation
    # tests' own prefix of a test tenant's cases bucket and removes it.
    "case_upload",
    "case_remove",
    # Slice 3: the run shows that the session removes its own text key and no other.
    "case_text_remove",
    # The API's three for a draft package: what each reads and writes, and nothing else.
    "case_text_read",
    "case_commentary",
    "case_summary",
    # The two that remove such a record: each its own prefix, and no read of either.
    "case_commentary_remove",
    "case_summary_remove",
)
if config.tenancy.isolation_tests:
    tss_callers[ISOLATION_SERVICE] = TssCaller(
        role=runner_role(isolation_name, account_id),
        # `vector_cleanup` too, since 2026-12-21: the run shows that it removes a fixture
        # vector of its own tenant and none of the other tenant's.
        access=RUNNER_ACCESS,
        # **Only for the two isolation test tenants, every one of its accesses** (owner,
        # 2026-12-22): the storage service refuses the runner a session of any kind for any
        # other tenant. Until then only the run's own event named the two tenants.
        tenants={access: config.tenancy.isolation_tenant_ids for access in RUNNER_ACCESS},
    )

storage = TenantStorage(
    f"{prefix}-tss",
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    name_prefix=prefix,
    network=network,
    database=database,
    database_name=config.database.database_name,
    break_glass_principal_arn=config.tenancy.break_glass_principal_arn,
    alarm_topic_arn=alerts.topic.arn,
    callers=tss_callers,
    reserved_concurrency=config.pipeline.tss_reserved_concurrency,
    aws_profile=aws_profile,
)

provisioning = Provisioning(
    f"{prefix}-provision",
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    name_prefix=prefix,
    network=network,
    database=database,
    database_name=config.database.database_name,
    auth=auth,
    storage=storage,
    vector_dimensions=config.tenancy.vector_dimensions,
    default_tags=config.tenancy.default_tags,
    default_models=default_models,
    default_summary_model=config.models.default_summary_model,
    upload_origins=[f"https://{config.dns.tenant_host}"],
    scan_inbox_only=config.tenancy.scan_inbox_only,
    # Every KMS key this program creates outside the provisioning component. Add a new
    # one here: the provisioning role is denied tagging the keys in this list.
    platform_key_arns=[database.key.arn, alerts.key.arn],
    alarm_topic_arn=alerts.topic.arn,
    aws_profile=aws_profile,
)

# The API's Cognito admin function: the step 4 image, its own role and operations.
cognito_admin_api = CognitoAdminApi(
    f"{prefix}-cognito-admin-api",
    image_uri=provisioning.invite_image.image_uri,
    auth=auth,
    account_id=account_id,
)

edge_logs = EdgeLogs(f"{prefix}-edge-logs", region=config.region, account_id=account_id)

# Security notices (a quarantined upload), apart from the alarms: their own topic, published
# to by the scan function only, through the VPC's SNS endpoint (build step 6, second half).
security_notices = SecurityNotices(
    f"{prefix}-security-notices",
    email=config.alerts.security_notice_email,
    key_id=alerts.key.key_id,
    publisher_role_arn=pipeline_role.scan.arn,
    # A threat in a draft package is a security notice too.
    also_publisher_role_arns=[pipeline_role.cases.arn],
    sns_endpoint_id=network.interface_endpoints["sns"].id,
)


# The catalog's ingest profiles, as Bedrock lists them now: each profile's ARN and its model
# in every Region the profile may route to (stage 3a). The worker task's Bedrock permission,
# the isolation probe's and the endpoint's policy are built from this listing and the profile
# IDs in stack config; no model ID and no Region list is in code.
ingest_profiles: pulumi.Output[list[BedrockProfile]] = pulumi.Output.all(
    *[
        aws.bedrock.get_inference_profile_output(inference_profile_id=profile_id)
        for profile_id in config.models.ingest_profiles
    ]
).apply(
    lambda listed: [
        bedrock_profile(
            profile_id=profile_id,
            region=config.region,
            arn=found.inference_profile_arn,
            model_arns=[model.model_arn for model in found.models],
        )
        for profile_id, found in zip(config.models.ingest_profiles, listed, strict=True)
    ]
)
bedrock_endpoint_id = network.interface_endpoints["bedrock-runtime"].id
# The profiles the API may call to answer questions (owner, 2026-12-07): every catalog model
# with the `query` job (owner, 2026-12-13), as Bedrock lists them now, like the ingest profiles.
query_profiles: pulumi.Output[list[BedrockProfile]] = pulumi.Output.all(
    *[
        aws.bedrock.get_inference_profile_output(inference_profile_id=profile_id)
        for profile_id in config.api.query_profiles
    ]
).apply(
    lambda listed: [
        bedrock_profile(
            profile_id=profile_id,
            region=config.region,
            arn=found.inference_profile_arn,
            model_arns=[model.model_arn for model in found.models],
        )
        for profile_id, found in zip(config.api.query_profiles, listed, strict=True)
    ]
)
# The embedding model (stage 4a; stack config `embeddingModel`), as Bedrock lists it now. It
# has no inference profile, so it is named by its model ID and called in this Region. Its ARN
# goes into the worker task's permission, the isolation probe's and the endpoint's policy.
embedding = config.models.embedding
if embedding is None:
    raise ValueError("embeddingModel is not set")
embedding_model_id = embedding.model_id
embedding_arn: pulumi.Output[str] = aws.bedrockfoundation.get_model_output(
    model_id=embedding_model_id
).apply(
    lambda found: embedding_model_arn(
        model_id=embedding_model_id, region=config.region, arn=found.model_arn
    )
)

# The ingestion pipeline (section 8; build step 6, first half).
pipeline = Pipeline(
    pipeline_name,
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    name_prefix=prefix,
    network=network,
    database=database,
    database_name=config.database.database_name,
    roles=pipeline_role,
    tss_endpoint_url=storage.endpoint_url,
    api_task_role=api_role,
    alarm_topic_arn=alerts.topic.arn,
    security_topic_arn=security_notices.topic.arn,
    notices_key_arn=alerts.key.arn,
    text_quality_threshold=config.text.quality_threshold,
    text_max_pages=config.text.max_pages,
    textract_price_per_page=config.text.textract_price_per_page,
    textract_daily_pages_alarm=config.text.textract_daily_pages_alarm,
    textract_endpoint_id=network.interface_endpoints["textract"].id,
    bedrock_endpoint_id=bedrock_endpoint_id,
    bedrock_profiles=ingest_profiles,
    catalog=config.models.catalog,
    bedrock_daily_spend_alarm=config.models.bedrock_daily_spend_alarm,
    embedding=embedding,
    embedding_model_arn=embedding_arn,
    vector_dimensions=config.tenancy.vector_dimensions,
    field_confidence_threshold=config.extract.field_confidence_threshold,
    split_confidence_threshold=config.extract.split_confidence_threshold,
    attempt_cost_cap=config.extract.attempt_cost_cap,
    chunks=config.chunks,
    default_date_order=config.extract.default_date_order,
    worker_timeout_seconds=config.extract.worker_timeout_minutes * 60,
    worker_grant_seconds=config.extract.worker_grant_minutes * 60,
    worker_max_per_tenant=config.pipeline.worker_max_per_tenant,
    stale_vector_removal=config.pipeline.stale_vector_removal,
    scan_reserved_concurrency=config.pipeline.scan_reserved_concurrency,
    aws_profile=aws_profile,
    sleeping=config.sleeping,
)
# Through the Textract endpoint: the worker task's role and DetectDocumentText, nothing else.
# Never deleted or recreated: without a policy resource an endpoint allows everything.
aws.ec2.VpcEndpointPolicy(
    f"{prefix}-textract-endpoint-policy",
    vpc_endpoint_id=network.interface_endpoints["textract"].id,
    policy=pipeline_role.worker.arn.apply(lambda arn: textract_endpoint_policy(worker_role=arn)),
)
# Through the Bedrock endpoint: the worker task's role, InvokeModel, the catalog's ingest
# profiles and their models, and since stage 4a the embedding model; nothing else. It had the
# default policy until stage 3a.
# Never deleted or recreated: without a policy resource an endpoint allows everything.
aws.ec2.VpcEndpointPolicy(
    f"{prefix}-bedrock-endpoint-policy",
    vpc_endpoint_id=bedrock_endpoint_id,
    policy=pulumi.Output.all(
        worker_role=pipeline_role.worker.arn,
        profiles=ingest_profiles,
        embedding_model=embedding_arn,
        api_role=api_role.arn if config.api.query_profiles else None,
        query_profiles=query_profiles,
    ).apply(lambda a: bedrock_endpoint_policy(**a)),
)
# Through the S3 Vectors endpoint (stage 4a, N1): tenant sessions on tenant indexes, the
# provisioning role's settings actions, the isolation runner's three probe actions; nothing
# else, and nothing on any other resource. It had the default policy until now.
# Never deleted or recreated: without a policy resource an endpoint allows everything.
aws.ec2.VpcEndpointPolicy(
    f"{prefix}-s3vectors-endpoint-policy",
    vpc_endpoint_id=network.interface_endpoints["s3vectors"].id,
    policy=pulumi.Output.all(
        account_id=account_id,
        tenant_role=storage.tenant_role.arn,
        provisioning_role=provisioning.task_role.arn,
        isolation_role=(
            tss_callers[ISOLATION_SERVICE].role.arn if config.tenancy.isolation_tests else None
        ),
    ).apply(lambda a: s3vectors_endpoint_policy(region=config.region, name_prefix=prefix, **a)),
)

api = ApiService(
    api_name,
    repo_root=REPO_ROOT,
    region=config.region,
    account_id=account_id,
    network=network,
    database=database,
    database_name=config.database.database_name,
    auth=auth,
    cognito_admin_function_arn=cognito_admin_api.function.arn,
    state_machine_arn=provisioning.state_machine.arn,
    task_role=api_role,
    tss_endpoint_url=storage.endpoint_url,
    ingest_queue_arn=pipeline.ingest_queue.arn,
    ingest_queue_url=pipeline.ingest_queue.url,
    certificate_arn=certificate.certificate_arn,
    access_logs_bucket=edge_logs.bucket.bucket,
    access_logs_ready=edge_logs.policy,
    alarm_topic_arn=alerts.topic.arn,
    text_max_pages=config.text.max_pages,
    review_many_max=config.api.review_many_max,
    aws_profile=aws_profile,
    sleeping=config.sleeping,
    query_profile_ids=config.api.query_profiles,
    question_cost_cap=config.api.question_cost_cap,
    analysis_default_profile=config.api.analysis_default_profile,
    analysis_cost_cap=config.api.analysis_cost_cap,
    summary_cost_cap=config.api.summary_cost_cap,
    query_policy=(
        pulumi.Output.all(
            profiles=query_profiles, embedding=embedding_arn, endpoint=bedrock_endpoint_id
        ).apply(lambda a: api_query_policy(a["profiles"], a["embedding"], a["endpoint"]))
        if config.api.query_profiles
        else None
    ),
    vector_dimensions=config.tenancy.vector_dimensions,
)

seed = SeedFunction(
    f"{prefix}-seed",
    image_uri=ops_image.image_uri,
    region=config.region,
    account_id=account_id,
    network=network,
    database=database,
    database_name=config.database.database_name,
    cognito_admin_function=cognito_admin_api.function,
    state_machine=provisioning.state_machine,
    default_models=default_models,
    default_summary_model=config.models.default_summary_model,
)

# What may be called through the VPC's endpoints, by whom.
provisioning.lambda_endpoint_access(
    [
        (
            "ApiAndSeedManageTenantUsers",
            cognito_admin_api.function.arn,
            [api.task_role.arn, seed.role.arn],
        )
    ]
)
aws.ec2.VpcEndpointPolicy(
    f"{prefix}-states-endpoint-policy",
    vpc_endpoint_id=network.interface_endpoints["states"].id,
    policy=pulumi.Output.all(
        state_machine=provisioning.state_machine.arn,
        api=api.task_role.arn,
        seed=seed.role.arn,
        pipeline=pipeline.state_machine.arn,
        packages=pipeline.package_state_machine.arn,
        starter=pipeline_role.starter.arn,
    ).apply(
        lambda a: states_endpoint_policy(
            state_machine=a["state_machine"],
            callers=[a["api"], a["seed"]],
            pipeline_state_machine=a["pipeline"],
            pipeline_callers=[a["starter"]],
            package_state_machine=a["packages"],
        )
    ),
)
# Every queue a workload in the VPC sends to (build step 6): the auth-event trigger's, and
# the ingest queue, for its four senders. The starter reads it through its event source
# mapping, which the Lambda service polls outside the VPC.
auth_events.sqs_endpoint_access(
    [
        (
            "PipelineQueuesIngestJobs",
            pipeline.ingest_queue.arn,
            [
                api_role.arn,
                pipeline_role.scan.arn,
                pipeline_role.sweeper.arn,
                pipeline_role.cases.arn,
            ],
        )
    ]
)

edge = Edge(
    f"{prefix}-edge",
    repo_root=REPO_ROOT,
    region=config.region,
    dns=config.dns,
    zone_id=edge_dns.zone.zone_id,
    certificate_arn=certificate.certificate_arn,
    network=network,
    auth=auth,
    load_balancer=api.load_balancer,
    load_balancer_security_group=api.alb_security_group,
    logs=edge_logs,
    waf_rate_limit=config.edge.waf_rate_limit,
    portal_idle_minutes=config.edge.portal_idle_minutes,
    aws_profile=aws_profile,
)

if config.tenancy.isolation_tests:
    isolation = IsolationRunner(
        isolation_name,
        role=tss_callers[ISOLATION_SERVICE].role,
        repo_root=REPO_ROOT,
        region=config.region,
        account_id=account_id,
        name_prefix=prefix,
        network=network,
        database=database,
        database_name=config.database.database_name,
        tss_endpoint_url=storage.endpoint_url,
        tenant_role_arn=storage.tenant_role.arn,
        invite_function_arn=provisioning.invite_function.arn,
        api_cognito_function_arn=cognito_admin_api.function.arn,
        textract_endpoint_id=network.interface_endpoints["textract"].id,
        bedrock_endpoint_id=bedrock_endpoint_id,
        bedrock_profiles=ingest_profiles,
        bedrock_probe_profile=config.models.default_ingest_model,
        embedding_model_arn=embedding_arn,
        embedding_model_id=embedding_model_id,
        vector_dimensions=config.tenancy.vector_dimensions,
        ingest_queue_url=pipeline.ingest_queue.url,
        aws_profile=aws_profile,
    )
    pulumi.export("isolation_function_name", isolation.function.name)

# The vector bucket the isolation run asks the S3 Vectors endpoint about. It is no tenant's and
# is never created: scripts/check_deployment.py and scripts/run_isolation.py read the name and
# fail if a vector bucket of that name exists (owner, 2026-11-30).
pulumi.export("vectors_endpoint_check_bucket", endpoint_check_bucket(prefix))
# Whether the stack is asleep (stack config `sleep`, dev only): scripts/dev_sleep.py reads it.
pulumi.export("sleeping", config.sleeping)
# Read by scripts/dev_sleep.py, which reports the schedules' state and whether the database
# has paused.
pulumi.export("db_cluster_identifier", database.cluster.cluster_identifier)
pulumi.export("schedule_names", [pipeline.schedule.name, migrations.schedule.name])
pulumi.export("hosted_zone_id", edge_dns.zone.zone_id)
pulumi.export("name_servers", edge_dns.zone.name_servers)
pulumi.export("certificate_arn", edge_dns.certificate.arn)
pulumi.export("vpc_id", network.vpc.id)
pulumi.export("workload_subnet_id", network.workload_subnet.id)
pulumi.export("db_cluster_endpoint", database.endpoint)
pulumi.export("db_cluster_resource_id", database.cluster_resource_id)
pulumi.export("db_master_secret_arn", database.master_secret_arn)
pulumi.export("migrate_function_name", migrations.function.name)
pulumi.export("tenant_user_pool_id", auth.tenant.pool.id)
pulumi.export("tenant_app_client_id", auth.tenant.client.id)
# The tenant pool's set-up client (owner, 2026-12-21): the isolation run reads what the
# deployed one allows.
pulumi.export("tenant_setup_client_id", auth.tenant_setup_client.id)
# Whether each app client is meant to have refresh-token rotation on (the isolation run
# checks the deployed clients against these).
pulumi.export("tenant_refresh_token_rotation", bool(config.auth.tenant_refresh_rotation))
pulumi.export("platform_refresh_token_rotation", bool(config.auth.platform_refresh_rotation))
# Whether the tenant pool is meant to require MFA (the isolation run compares it with the
# deployed pool).
pulumi.export("tenant_mfa_required", config.auth.tenant_mfa_required)
# Each pool's own sign-in address and the certificate both are under (the deployment check
# and the isolation run compare the deployed domains with these).
pulumi.export("tenant_sign_in_host", auth.tenant.sign_in_domain.domain)
pulumi.export("platform_sign_in_host", auth.platform.sign_in_domain.domain)
pulumi.export("sign_in_certificate_arn", sign_in_certificate.certificate.arn)
pulumi.export("platform_user_pool_id", auth.platform.pool.id)
pulumi.export("platform_app_client_id", auth.platform.client.id)
pulumi.export("pre_token_function_name", auth.pre_token.function.name)
pulumi.export("auth_events_queue_url", auth_events.queue.url)
pulumi.export("auth_events_dlq_url", auth_events.dead_letter_queue.url)
pulumi.export("api_load_balancer_dns_name", api.load_balancer.dns_name)
pulumi.export("api_target_group_arn", api.target_group.arn)
pulumi.export("api_cluster_name", api.cluster.name)
pulumi.export("api_service_name", api.service.name)
# For the isolation run's judgement of the API role's Bedrock permission (owner, 2026-12-07).
pulumi.export("api_task_role_arn", api_role.arn)
pulumi.export("bedrock_endpoint_id", bedrock_endpoint_id)
pulumi.export("api_query_profile_arns", query_profiles.apply(lambda ps: [p.arn for p in ps]))
pulumi.export("ingest_profile_arns", ingest_profiles.apply(lambda ps: [p.arn for p in ps]))
pulumi.export("embedding_model_arn", embedding_arn)
pulumi.export("alarm_topic_arn", alerts.topic.arn)
pulumi.export("security_notice_topic_arn", security_notices.topic.arn)
pulumi.export("tss_endpoint_url", storage.endpoint_url)
pulumi.export("tss_function_name", storage.function.name)
pulumi.export("tenant_role_arn", storage.tenant_role.arn)
pulumi.export("break_glass_role_arn", storage.break_glass.role.arn)
pulumi.export("provisioning_state_machine_arn", provisioning.state_machine.arn)
pulumi.export("provisioning_role_arn", provisioning.task_role.arn)
# The GuardDuty scan role, and whether its object access stops at inbox/ (stack config
# malwareScanInboxOnly): what the role's deployed policy is compared with.
pulumi.export("malware_scan_role_name", provisioning.scan_role.name)
pulumi.export("malware_scan_inbox_only", config.tenancy.scan_inbox_only)
pulumi.export("tenant_state_bucket", provisioning.state_bucket.bucket)
pulumi.export("cognito_admin_function_name", provisioning.invite_function.name)
pulumi.export("cognito_admin_api_function_name", cognito_admin_api.function.name)
pulumi.export("seed_function_name", seed.function.name)
pulumi.export("portal_bucket", edge.portal_bucket.bucket)
pulumi.export("distribution_id", edge.distribution.id)
pulumi.export("distribution_domain", edge.distribution.domain_name)
# Read by scripts/run_isolation.py, which runs the provisioning task's probe command.
pulumi.export("provisioning_cluster_name", provisioning.cluster.name)
pulumi.export("provisioning_task_definition_arn", provisioning.task_definition.arn)
pulumi.export("provisioning_log_group", provisioning.log_group.name)
pulumi.export("workload_security_group_id", network.workload_security_group.id)
pulumi.export("ingest_queue_url", pipeline.ingest_queue.url)
pulumi.export("ingest_dlq_url", pipeline.ingest_dlq.url)
pulumi.export("scan_dlq_url", pipeline.scan_dlq.url)
pulumi.export("pipeline_state_machine_arn", pipeline.state_machine.arn)
pulumi.export("pipeline_packages_state_machine_arn", pipeline.package_state_machine.arn)
pulumi.export("pipeline_function_names", {k: f.name for k, f in pipeline.functions.items()})
# Read by scripts/run_isolation.py, which runs the worker task's probe command.
pulumi.export("worker_cluster_name", pipeline.worker_cluster.name)
pulumi.export("worker_task_definition_arn", pipeline.worker_task_definition.arn)
pulumi.export("worker_log_group", pipeline.worker_log_group.name)
