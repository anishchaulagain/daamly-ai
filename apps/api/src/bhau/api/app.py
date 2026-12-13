"""The FastAPI application.

Everything long-lived is built once at startup and hung on ``app.state``: the
database engine, the job registry, and the pipeline with its collaborators
already wired. Routes then take what they need as dependencies rather than
reaching for module-level singletons, which is what lets a test swap the
pipeline for a fake without touching the routes.

The service starts whether or not a model key is configured. An empty key
means the vision and verdict stages are unavailable, which the pipeline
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

from bhau.core.db import create_all, create_db_engine, create_session_factory
from bhau.core.settings import Settings, get_settings
from bhau.reason.verdict import VerdictClient
from bhau.scan.pipeline import ScanPipeline
from bhau.search.fetch import Fetcher
from bhau.search.searxng import SearxngClient
from bhau.search.stage import SearchStage
from bhau.search.stores.booksmandala import BooksMandalaAdapter
from bhau.search.stores.neostore import NeoStoreAdapter
from bhau.vision.client import VisionClient

from .progress import JobRegistry
from .routes import auth, scans

logger = logging.getLogger(__name__)

# The preference order the registry falls back to before it has fetched a
# catalogue. Observed free on OpenRouter in December 2026; the registry
# replaces them at runtime, which is the point of having one.
FALLBACK_VISION_MODELS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-31b-it:free",
    "meta/muse-ember-1.1:free",
]

FALLBACK_TEXT_MODELS = [
    "google/gemma-4-31b-it:free",
    "deepseek/deepseek-v4:free",
]


def build_pipeline(settings: Settings, sessions: sessionmaker[Session]) -> ScanPipeline:
    """Wire the stages into a pipeline.

    OCR is left out here on purpose. PaddleOCR loads about 130MB of models on
    first use, and loading it at import would make every test and every boot
    pay for a stage most requests do not reach. It is attached by the worker
    that actually runs scans.
    """
    fetcher = Fetcher()

    search = SearchStage(
        metasearch=SearxngClient(settings.searxng_url),
        fetcher=fetcher,
        adapters=[NeoStoreAdapter(), BooksMandalaAdapter()],
    )

    return ScanPipeline(
        sessions,
        vision=VisionClient(settings.openrouter_api_key, FALLBACK_VISION_MODELS),
        search=search,
        verdict=VerdictClient(settings.openrouter_api_key, FALLBACK_TEXT_MODELS)
        if settings.models_available
        else None,
        daily_limit=settings.daily_request_limit,
    )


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

    if owns_engine:
        engine = create_db_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessions = create_session_factory(engine)

        # Until there is a Postgres container and a migration history, the
        # schema is created on boot. A no-op against a database that already
        # has it, and the line that goes when Alembic arrives.
        create_all(engine)

    if not hasattr(app.state, "jobs"):
        app.state.jobs = JobRegistry()

    if not hasattr(app.state, "pipeline"):
        app.state.pipeline = build_pipeline(settings, app.state.sessions)

        if not settings.models_available:
            logger.warning("BHAU_OPENROUTER_API_KEY is not set: scans will fail at identification")

    yield

    if owns_engine:
        app.state.engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    sessions: sessionmaker[Session] | None = None,
    pipeline: ScanPipeline | None = None,
    jobs: JobRegistry | None = None,
) -> FastAPI:
    """Build the application.

    The keyword arguments exist for tests. Supplying one skips the
    corresponding construction in the lifespan; supplying none gives the
    production wiring.
    """
    config = settings or get_settings()

    app = FastAPI(
        title="Bhau",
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

    if sessions is not None:
        app.state.sessions = sessions
    if pipeline is not None:
        app.state.pipeline = pipeline
    if jobs is not None:
        app.state.jobs = jobs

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
