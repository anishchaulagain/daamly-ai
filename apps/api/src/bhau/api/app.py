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
from bhau.extract.reader import TextReader
from bhau.ocr.engine import PaddleEngine
from bhau.reason.verdict import VerdictClient
from bhau.scan.pipeline import ScanPipeline
from bhau.search.fetch import Fetcher
from bhau.search.searxng import SearxngClient
from bhau.search.stage import SearchStage
from bhau.search.stores.booksmandala import BooksMandalaAdapter
from bhau.search.stores.neostore import NeoStoreAdapter
from bhau.vision.catalog import select_text_models
from bhau.vision.client import VisionClient
from bhau.vision.registry import ModelRegistry

from .progress import JobRegistry
from .routes import auth, scans

logger = logging.getLogger(__name__)

# Preferences, not a model list. Both registries resolve the real list from
# OpenRouter's catalogue on boot and again every six hours, keeping these only
# for the first call and for an outage.
#
# The distinction is not academic. An earlier version of this file passed a
# fixed list straight to the clients, and one of the two ids in it --
# deepseek/deepseek-v4:free -- had stopped existing: every verdict request
# returned "not a valid model ID" and every scan lost its explanation. That is
# exactly what the registry was written to prevent, and it was not plugged in.
PREFERRED_VISION_MODELS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-31b-it:free",
    "meta/muse-ember-1.1:free",
]

PREFERRED_TEXT_MODELS = [
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
]


def build_pipeline(settings: Settings, sessions: sessionmaker[Session]) -> ScanPipeline:
    """Wire the stages into a pipeline.

    OCR is attached. ``PaddleEngine`` loads its models lazily on first use, so
    constructing one costs nothing at boot -- and without it the capacities
    printed on a product never reach the query, which leaves matching with no
    variant to constrain on. A scan for a 16GB machine then rates 8GB
    listings a 90% match, which is the precise failure Stage 5 exists to
    prevent.
    """
    fetcher = Fetcher()

    search = SearchStage(
        metasearch=SearxngClient(settings.searxng_url),
        fetcher=fetcher,
        adapters=[NeoStoreAdapter(), BooksMandalaAdapter()],
    )

    vision_models = ModelRegistry(settings.openrouter_api_key, preferences=PREFERRED_VISION_MODELS)
    text_models = ModelRegistry(
        settings.openrouter_api_key,
        preferences=PREFERRED_TEXT_MODELS,
        select=select_text_models,
    )

    return ScanPipeline(
        sessions,
        vision=VisionClient(settings.openrouter_api_key, registry=vision_models),
        search=search,
        ocr_engine=PaddleEngine(),
        verdict=VerdictClient(settings.openrouter_api_key, registry=text_models)
        if settings.models_available
        else None,
        # Reads PDF quotations, which have no image for the vision model. It
        # shares the text registry: same free models, same failover.
        reader=TextReader(settings.openrouter_api_key, registry=text_models)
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
