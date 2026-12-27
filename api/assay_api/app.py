"""The FastAPI application. Every route is under /api (BUILD_SPEC.md section 10)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from assay_api.auth import TokenVerifier
from assay_api.bedrock import BotoBedrock
from assay_api.database import Databases
from assay_api.query import S3VectorIndex
from assay_api.routes import (
    admin,
    analyses,
    audit,
    auth_events,
    batches,
    billing,
    chat,
    document_actions,
    documents,
    envelopes,
    health,
    ingestion,
    limits,
    me,
    models,
    packages,
    profile,
    retention,
    summaries,
    users,
)
from assay_api.routes.analyses import Analysing
from assay_api.routes.chat import Answering
from assay_api.routes.summaries import Summarising
from assay_api.services import (
    CognitoAdmin,
    LambdaCognitoAdmin,
    Provisioning,
    StepFunctionsProvisioning,
)
from assay_api.settings import Settings
from assay_api.storage import IngestQueue, SqsIngestQueue, Storage, TssStorage

API_PREFIX = "/api"


def create_app(
    *,
    verifier: TokenVerifier,
    databases: Databases,
    cognito: CognitoAdmin,
    provisioning: Provisioning,
    # Build step 6. Left out only by tests that never reach a batch or document route.
    storage: Storage | None = None,
    ingest: IngestQueue | None = None,
    # The platform's page ceiling (stack config `textMaxPages`). Left out only by tests that
    # never reach a limits route, which refuses to answer without it.
    text_max_pages: int | None = None,
    # The most documents one request may mark as reviewed (stack config
    # `reviewManyMax`). Left out only by tests that never reach that route, which
    # refuses to answer without it.
    review_many_max: int | None = None,
    # The query (owner, 2026-12-07). Left out by tests that never ask a question, and when
    # the stack gives the API no query profile: asking then answers 503.
    answering: Answering | None = None,
    # Contract Analysis (owner, 2026-12-25). Left out by tests that never run one, and when
    # the stack gives the API no query profile: its routes then answer 503.
    analysing: Analysing | None = None,
    # The Envelope summary (owner, 2026-12-27). Left out by tests that never make one, and
    # when the stack gives the API no profile it may call: its routes then answer 503.
    summarising: Summarising | None = None,
    # The longest a tenant session may last, from its sign-in (owner, 2026-12-13): the
    # refresh lifetime. Left out by tests that do not look at a session's age.
    session_max_age_seconds: int | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        databases.dispose()

    app = FastAPI(
        title="Assay Insights API",
        version="0.1.0",
        # The portal's API client is generated from this schema. No interactive docs.
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.verifier = verifier
    app.state.databases = databases
    app.state.cognito = cognito
    app.state.provisioning = provisioning
    app.state.storage = storage
    app.state.ingest = ingest
    app.state.text_max_pages = text_max_pages
    app.state.session_max_age_seconds = session_max_age_seconds
    app.state.review_many_max = review_many_max
    app.state.answering = answering
    app.state.analysing = analysing
    app.state.summarising = summarising
    for router in (
        health.router,
        me.router,
        auth_events.router,
        users.router,
        admin.router,
        audit.router,
        models.router,
        limits.router,
        profile.router,
        batches.router,
        documents.router,
        document_actions.router,
        ingestion.router,
        chat.router,
        analyses.router,
        summaries.router,
        retention.router,
        packages.router,
        envelopes.router,
        billing.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


def app_from_env() -> FastAPI:
    settings = Settings.from_env()
    region = settings.db.region
    return create_app(
        verifier=TokenVerifier(settings.pools),
        databases=Databases.for_target(settings.db),
        cognito=LambdaCognitoAdmin(settings.cognito_admin_function, region=region),
        provisioning=StepFunctionsProvisioning(settings.provisioning_state_machine, region=region),
        storage=TssStorage(settings.tss_endpoint_url, region=region),
        ingest=SqsIngestQueue(settings.ingest_queue_url, region=region),
        text_max_pages=settings.text_max_pages,
        review_many_max=settings.review_many_max,
        session_max_age_seconds=settings.session_max_age_seconds,
        answering=(
            Answering(
                bedrock=BotoBedrock(region=region),
                index=S3VectorIndex(),
                profiles=frozenset(settings.query_profiles),
                dimensions=settings.vector_dimensions,
                question_cost_cap=settings.question_cost_cap,
            )
            if settings.query_profiles and settings.vector_dimensions
            else None
        ),
        analysing=(
            Analysing(
                bedrock=BotoBedrock(region=region),
                profiles=frozenset(settings.query_profiles),
                default_profile=settings.analysis_default_profile,
                cost_cap=settings.analysis_cost_cap,
            )
            if settings.query_profiles
            else None
        ),
        summarising=(
            Summarising(
                bedrock=BotoBedrock(region=region),
                profiles=frozenset(settings.query_profiles),
                cost_cap=settings.summary_cost_cap,
            )
            if settings.query_profiles
            else None
        ),
    )
