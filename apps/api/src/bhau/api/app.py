"""The FastAPI application.

Everything long-lived is built once at startup and hung on ``app.state``: the
database engine, the job registry, and the pipeline with its collaborators
already wired. Routes then take what they need as dependencies rather than
reaching for module-level singletons, which is what lets a test swap the
pipeline for a fake without touching the routes.

The service starts whether or not a model provider is configured. Without
one the vision and verdict stages are unavailable, which the pipeline
already handles -- a scan fails at identification with a sentence saying so.
Refusing to boot would turn a missing environment variable into an outage of
the parts that still work, including every scan already stored.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session, sessionmaker

from bhau.core.db import create_db_engine, create_session_factory, migrate
from bhau.core.ratelimit import RateLimiter, build_rate_limiter
from bhau.core.settings import Settings, get_settings
from bhau.core.storage import BlobStore, build_blob_store
from bhau.jobs import JobBoard, ScanRunner, build_job_board, build_runner
from bhau.llm.factory import build_model_setup
from bhau.observe.logs import configure_logging
from bhau.observe.tracing import configure_tracing
from bhau.scan.pipeline import ScanPipeline
from bhau.scan.wiring import build_pipeline

from .routes import auth, scans

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build what the process needs, unless it was handed in.

    Anything already on ``app.state`` is left alone, which is how a test
    supplies an in-memory database and a fake pipeline without the app
    reaching for a Postgres that is not there. The check is per-item rather
    than all-or-nothing so a test can replace just the pipeline and still get
    a real job registry.
    """
    settings = getattr(app.state, "settings", None) or get_settings()
    owns_engine = not hasattr(app.state, "sessions")

    configure_logging(settings.log_format)
    configure_tracing()

    if owns_engine:
        engine = create_db_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessions = create_session_factory(engine)

        if settings.migrate_on_start:
            migrate(engine)

    if not hasattr(app.state, "store"):
        app.state.store = build_blob_store(settings)

    if not hasattr(app.state, "jobs"):
        app.state.jobs = build_job_board(settings)

    if not hasattr(app.state, "pipeline"):
        models = build_model_setup(settings)
        app.state.pipeline = build_pipeline(settings, app.state.sessions, models, app.state.store)

        if models.available:
            logger.info(
                "models: %s, vision %s, text %s",
                settings.llm_provider,
                models.vision_model,
                models.text_model,
            )
        else:
            logger.warning("scans will fail at identification: %s", models.problem)

    if not hasattr(app.state, "runner"):
        app.state.runner = build_runner(
            settings, app.state.pipeline, app.state.jobs, app.state.store
        )
        if settings.scan_worker:
            logger.info("scans run on the worker; start it with `npm run worker`")

    yield

    if owns_engine:
        app.state.engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    sessions: sessionmaker[Session] | None = None,
    pipeline: ScanPipeline | None = None,
    jobs: JobBoard | None = None,
    runner: ScanRunner | None = None,
    rate_limiter: RateLimiter | None = None,
    store: BlobStore | None = None,
) -> FastAPI:
    """Build the application.

    The keyword arguments exist for tests. Supplying one skips the
    corresponding construction in the lifespan; supplying none gives the
    production wiring.
    """
    config = settings or get_settings()

    app = FastAPI(
        title="Daamly",
        description="What it is, where to buy it, and what it should actually cost in Nepal.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    app.state.settings = config
    # Per app, not per module: two apps in one process (tests) must not
    # share counts.
    app.state.rate_limiter = rate_limiter or build_rate_limiter(config)

    if sessions is not None:
        app.state.sessions = sessions
    if pipeline is not None:
        app.state.pipeline = pipeline
    if jobs is not None:
        app.state.jobs = jobs
    if store is not None:
        app.state.store = store
    if runner is not None:
        app.state.runner = runner

    app.include_router(auth.router)
    app.include_router(scans.router)

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, str]:
        """Whether the service is up.

        Deliberately does not touch the database. A health check that fails
        when Postgres is slow takes the service out of rotation at exactly the
        moment the remaining instances can least afford the extra load.
        """
        return {"status": "ok"}

    return app


app = create_app()
