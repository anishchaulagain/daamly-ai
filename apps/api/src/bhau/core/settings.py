"""Configuration, read from the environment.

Every value has a default that works on a laptop and none that works in
production by accident. The database points at a local Postgres and no model
provider is set. A missing provider means "no model available", so a
misconfigured deploy degrades to a service that says it cannot identify
products, instead of one that fails every request with a confusing 401 from
somebody else's API.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .quota import DEFAULT_DAILY_REQUESTS


class Settings(BaseSettings):
    """Everything the service needs to know about where it is running."""

    model_config = SettingsConfigDict(
        env_prefix="BHAU_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://bhau:bhau@localhost:5432/bhau"

    migrate_on_start: bool = True
    """Apply pending migrations when the API starts. Turn off when running
    several API processes, and run ``npm run db:migrate`` once per deploy
    instead, so they do not race to migrate."""

    llm_provider: Literal["", "anthropic", "openai", "gateway"] = ""
    """Who answers model requests. Empty means none: scans fail at
    identification with a sentence naming the missing setting, rather than
    at an opaque HTTP error."""

    llm_api_key: str = ""

    llm_base_url: str = ""
    """Required for ``gateway`` (OpenRouter, LiteLLM, Vercel AI Gateway,
    Cloudflare AI Gateway...). Optional for the others, for a proxy."""

    vision_model: str = ""
    """The model that identifies products in photos. Anthropic defaults to
    Claude Opus 5.5; OpenAI and gateways have no default and must name one."""

    text_model: str = ""
    """The model that reads quotations and explains prices. Same defaults."""

    llm_effort: Literal["", "low", "medium", "high", "xhigh", "max"] = "low"
    """Anthropic only. Empty omits it, for older models that reject it."""

    llm_timeout_seconds: float = 60.0

    model_prices: dict[str, tuple[float, float]] = {}
    """Dollars per million (input, output) tokens for models without a built-in
    price -- every OpenAI and gateway model. JSON, e.g.
    ``{"gpt-5": [1.25, 10]}``. A model with no price records no cost."""

    log_format: Literal["text", "json"] = "text"
    """``json`` writes one object per line, for a log pipeline."""

    searxng_url: str = "http://localhost:8080"

    daily_request_limit: int = DEFAULT_DAILY_REQUESTS
    """Model requests one user may spend a day. A guard against abuse and
    runaway cost, counted per user rather than per key."""

    storage_backend: Literal["", "local", "s3"] = "local"
    """Where original uploads are kept, so a failed scan can be retried
    without the file and a real upload can become an eval case. ``s3`` is
    MinIO (docker-compose) or any S3 API; ``local`` is a directory, for
    development without Docker; empty keeps nothing."""

    storage_dir: str = ".data/uploads"
    """For ``local``. Relative to where the API is started."""

    s3_endpoint: str = "localhost:9000"
    """Host and port, without a scheme: the MinIO in docker-compose."""

    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "daamly-uploads"
    s3_secure: bool = False
    """HTTPS. Off for the local MinIO; on for anything reached over a network."""

    s3_region: str = ""

    max_upload_bytes: int = 15 * 1024 * 1024
    """Refused before the body is read. A phone photo is 2-5MB and a PDF
    quotation rarely more; anything far above that is a mistake or an
    attempt to fill the disk."""

    redis_url: str = ""
    """Redis, for scan progress and sign-in counts that every API process
    shares, and the queue the scan worker reads. Empty keeps both in this
    process, which is right for one API process and nothing else."""

    scan_worker: bool = False
    """Run scans on the Celery worker (``npm run worker``) rather than on a
    thread in the API. Needs ``redis_url``, and a storage backend the API and
    the worker can both read: the upload reaches the worker through it."""

    trusted_proxies: list[str] = ["127.0.0.1", "::1"]
    """Addresses or networks allowed to say who the client is, through
    X-Forwarded-For. The dashboard's server calls the API on the user's
    behalf, so without this every sign-in would come from one address. A
    forwarded address from anywhere else is ignored: it is a header anyone
    can write."""

    cors_origins: list[str] = ["http://localhost:3000"]
    """The dashboard in development. Production origins come from the
    environment."""

    @model_validator(mode="after")
    def _worker_needs_its_parts(self) -> Settings:
        """Refuse a worker setup that cannot work, at start rather than at
        the first scan, which would otherwise sit queued with nobody able to
        read its file or report its progress."""
        if self.scan_worker and not self.redis_url:
            raise ValueError("BHAU_SCAN_WORKER needs BHAU_REDIS_URL: the queue is in Redis")
        if self.scan_worker and not self.storage_backend:
            raise ValueError(
                "BHAU_SCAN_WORKER needs BHAU_STORAGE_BACKEND: "
                "the upload reaches the worker through storage"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """The process's settings, read once.

    Cached because reading them is not free and nothing changes them while
    running. Tests that need different settings override the FastAPI
    dependency rather than clearing this cache, so one test cannot leak
    configuration into the next.
    """
    return Settings()
