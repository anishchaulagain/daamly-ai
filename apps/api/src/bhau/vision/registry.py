"""Runtime resolution of which vision models to use.

This sits between a third-party list that changes without warning and a
pipeline that has to keep working. Its failure behavior therefore matters more
than its happy path: the registry's job is to always hand back *something*
worth trying, even when OpenRouter is unreachable and the cache is empty.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence

import httpx

from .catalog import DEFAULT_PREFERENCES, ModelInfo, parse_catalog, select_vision_models

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# How long a fetched catalog stays fresh.
#
# Six hours. Model availability churns over days and weeks, not minutes, so
# refreshing harder would add latency to uploads without catching anything
# sooner that matters.
CATALOG_TTL_SECONDS = 6 * 60 * 60


class ModelRegistry:
    """Resolves and caches the list of usable vision models."""

    def __init__(
        self,
        api_key: str = "",
        http: httpx.Client | None = None,
        *,
        preferences: Sequence[str] = DEFAULT_PREFERENCES,
        select: Callable[[list[ModelInfo], Sequence[str]], list[str]] = select_vision_models,
        ttl_seconds: float = CATALOG_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 15.0,
    ) -> None:
        self._api_key = api_key
        self._http = http or httpx.Client(base_url=OPENROUTER_BASE_URL, timeout=timeout)
        self._preferences = list(preferences)
        self._select = select
        self._ttl = ttl_seconds
        self._clock = clock

        self._cached: list[str] | None = None
        self._fetched_at: float = 0.0

    def models(self, *, force_refresh: bool = False) -> list[str]:
        """Usable vision models, best first.

        Never raises. A catalog that cannot be fetched falls back to the last
        known-good list, and failing that, to the configured preferences --
        because a stale guess is better than refusing every upload.
        """
        if force_refresh or self._is_stale():
            self._refresh()

        if self._cached:
            return list(self._cached)

        logger.warning(
            "no catalog available; falling back to %d configured model(s)",
            len(self._preferences),
        )
        return list(self._preferences)

    def _is_stale(self) -> bool:
        if self._cached is None:
            return True
        return (self._clock() - self._fetched_at) >= self._ttl

    def _refresh(self) -> None:
        try:
            payload = self._fetch_catalog()
        except (httpx.HTTPError, ValueError) as exc:
            # Keep serving whatever we last resolved. A transient outage at
            # OpenRouter is no reason to stop using models we know work.
            logger.warning("catalog refresh failed, keeping cached models: %s", exc)
            return

        selected = self._select(parse_catalog(payload), self._preferences)

        if not selected:
            # A well-formed response can still be useless -- every free vision
            # model could go paid on the same day.
            logger.warning("catalog contained no usable models")
            return

        self._cached = selected
        self._fetched_at = self._clock()
        logger.info("resolved %d model(s); preferred: %s", len(selected), selected[0])

    def _fetch_catalog(self) -> dict[str, object]:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        response = self._http.get("/models", headers=headers)
        response.raise_for_status()

        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"expected a JSON object, got {type(payload).__name__}")
        return payload
