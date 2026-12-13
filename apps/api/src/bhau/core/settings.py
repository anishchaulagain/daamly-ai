"""Configuration, read from the environment.

Every value has a default that works on a laptop and none that works in
production by accident. The database points at a local Postgres, the model
key is empty, and an empty key is treated as "no model available" rather than
as a key -- so a misconfigured deploy degrades to a service that cannot
identify products, instead of one that fails every request with a confusing
401 from somebody else's API.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from .quota import FREE_TIER_DAILY_REQUESTS


class Settings(BaseSettings):
    """Everything the service needs to know about where it is running."""

    model_config = SettingsConfigDict(
        env_prefix="BHAU_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://bhau:bhau@localhost:5432/bhau"

    openrouter_api_key: str = ""
    """Empty means the vision and verdict stages are unavailable, which the
    pipeline already handles -- the scan fails at identification with a
    sentence saying so, rather than at an opaque HTTP error."""

    searxng_url: str = "http://localhost:8080"

    daily_request_limit: int = FREE_TIER_DAILY_REQUESTS
    """Raise to 1000 once $10 of lifetime credit has been bought. Per user,
    not per key."""

    max_upload_bytes: int = 15 * 1024 * 1024
    """Refused before the body is read. A phone photo is 2-5MB and a PDF
    quotation rarely more; anything far above that is a mistake or an
    attempt to fill the disk."""

    cors_origins: list[str] = ["http://localhost:3000"]
    """The dashboard in development. Production origins come from the
    environment."""

    @property
    def models_available(self) -> bool:
        return bool(self.openrouter_api_key)


@lru_cache
def get_settings() -> Settings:
    """The process's settings, read once.

    Cached because reading them is not free and nothing changes them while
    running. Tests that need different settings override the FastAPI
    dependency rather than clearing this cache, so one test cannot leak
    configuration into the next.
    """
    return Settings()
