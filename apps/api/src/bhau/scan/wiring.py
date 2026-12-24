"""Building a scan pipeline with everything it needs.

Shared by the API, which runs scans on its own threads by default, and the
Celery worker, which runs them when ``BHAU_SCAN_WORKER`` is on. Both must
build the same pipeline, so there is one place that does.
"""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from bhau.core.settings import Settings
from bhau.core.storage import BlobStore
from bhau.extract.reader import TextReader
from bhau.llm.factory import ModelSetup, build_model_setup
from bhau.llm.pricing import PriceBook
from bhau.observe.recorder import RecordingProvider
from bhau.ocr.engine import PaddleEngine
from bhau.reason.verdict import VerdictClient
from bhau.scan.pipeline import ScanPipeline
from bhau.search.fetch import Fetcher
from bhau.search.searxng import SearxngClient
from bhau.search.stage import SearchStage
from bhau.search.stores.booksmandala import BooksMandalaAdapter
from bhau.search.stores.itti import IttiAdapter
from bhau.search.stores.neostore import NeoStoreAdapter
from bhau.vision.client import VisionClient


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
        adapters=[NeoStoreAdapter(), IttiAdapter(), BooksMandalaAdapter()],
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
