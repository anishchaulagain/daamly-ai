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
from bhau.core.ratelimit import MemoryRateLimiter, RateLimiter
from bhau.core.settings import Settings, get_settings
from bhau.core.storage import BlobStore, build_blob_store
from bhau.extract.reader import TextReader
from bhau.llm.factory import ModelSetup, build_model_setup
from bhau.llm.pricing import PriceBook
from bhau.observe.logs import configure_logging
from bhau.observe.recorder import RecordingProvider
from bhau.observe.tracing import configure_tracing
from bhau.ocr.engine import PaddleEngine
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


def build_pipeline(
    settings: Settings,
    sessions: sessionmaker[Session],
    models: ModelSetup | None = None,
    store: BlobStore | None = None,
) -> ScanPipeline:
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

    models = models or build_model_setup(settings)
    unavailable = models.problem or "No model provider is configured"

    # Every model call is recorded: a model_calls row with tokens and cost,
    # a span, and a log line.
    provider = (
        RecordingProvider(models.provider, sessions, PriceBook(settings.model_prices))
        if models.provider is not None
        else None
    )

    return ScanPipeline(
        sessions,
        vision=VisionClient(provider, models.vision_model, unavailable=unavailable),
        search=search,
        ocr_engine=PaddleEngine(),
        verdict=VerdictClient(provider, models.text_model, unavailable=unavailable)
        if models.available
        else None,
        # Reads PDF quotations, which have no image for the vision model.
        # Built even without a provider, like the vision client, so a
        # quotation scan reports the missing setting rather than failing
        # later as an unidentified product.
        reader=TextReader(provider, models.text_model, unavailable=unavailable),
        daily_limit=settings.daily_request_limit,
        store=store,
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
        app.state.jobs = JobRegistry()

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

    yield

    if owns_engine:
        app.state.engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    sessions: sessionmaker[Session] | None = None,
    pipeline: ScanPipeline | None = None,
    jobs: JobRegistry | None = None,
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
    app.state.rate_limiter = rate_limiter or MemoryRateLimiter()

    if sessions is not None:
        app.state.sessions = sessions
    if pipeline is not None:
        app.state.pipeline = pipeline
    if jobs is not None:
        app.state.jobs = jobs
    if store is not None:
        app.state.store = store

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
