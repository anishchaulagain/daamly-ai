"""Self-hosted metasearch via SearXNG.

The broad net. Store adapters know exactly where to look on nine sites;
SearXNG finds the listing on the tenth that nobody wrote an adapter for.

Self-hosted deliberately: no API key, no per-query bill, and no third party
told what our users photographed.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://localhost:8080"

# No engines named by default: the instance's own configuration decides.
#
# This used to be ("google", "bing", "duckduckgo", "brave"). On a home IP
# Google answers 403, Brave 429 and DuckDuckGo a CAPTCHA within a handful of
# scans, so the hardcoded list collapsed to Bing alone -- 10 results, one on a
# Nepali site. The instance's defaults on the same query returned 35, fifteen
# of them Nepali, from engines this list never asked for. Which engines are
# answering changes by the hour; that belongs in infra/searxng/settings.yml,
# where it can be changed without a deploy.
DEFAULT_ENGINES: tuple[str, ...] = ()

DEFAULT_RESULT_LIMIT = 20


class SearxngNotConfiguredError(Exception):
    """The instance answered, but not with JSON."""


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One result from metasearch."""

    url: str
    title: str
    snippet: str = ""
    engine: str = ""


class SearxngClient:
    """Queries a SearXNG instance for product listings."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        http: httpx.Client | None = None,
        *,
        engines: Sequence[str] = DEFAULT_ENGINES,
        timeout: float = 15.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = http or httpx.Client(base_url=self._base_url, timeout=timeout)
        self._engines = list(engines)

    def search(self, query: str, *, limit: int = DEFAULT_RESULT_LIMIT) -> list[SearchResult]:
        """Search for a query.

        Returns an empty list when the instance is unreachable or answers with
        nonsense. Metasearch is one lane of two: losing it should cost breadth,
        not the whole scan, because the store adapters still have something to
        say.

        Raises:
            SearxngNotConfiguredError: the instance returned HTML, meaning JSON
                output has not been enabled. That is a setup mistake worth
                surfacing rather than swallowing.
        """
        try:
            response = self._http.get(
                "/search",
                params={
                    "q": query,
                    "format": "json",
                    # Omitted entirely when empty: an empty "engines" value is
                    # not the same as none, and SearXNG reads it as a request
                    # for no engines at all.
                    **({"engines": ",".join(self._engines)} if self._engines else {}),
                },
            )
        except httpx.HTTPError as exc:
            logger.warning("SearXNG unreachable: %s", exc)
            return []

        if response.status_code >= 400:
            logger.warning("SearXNG returned HTTP %d", response.status_code)
            return []

        payload = self._parse(response)
        if payload is None:
            return []

        return self._results(payload, limit)

    def _parse(self, response: httpx.Response) -> dict[str, Any] | None:
        content_type = response.headers.get("content-type", "")

        if "html" in content_type.lower():
            # SearXNG serves HTML by default; JSON has to be enabled in
            # settings.yml. Naming that explicitly turns a baffling parse
            # failure into a one-line fix.
            raise SearxngNotConfiguredError(
                f"{self._base_url} returned HTML, not JSON. Enable the json "
                "format in SearXNG's settings.yml:\n"
                "  search:\n    formats:\n      - html\n      - json"
            )

        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("SearXNG returned unparseable JSON: %s", exc)
            return None

        if not isinstance(payload, dict):
            logger.warning("SearXNG returned %s, expected an object", type(payload).__name__)
            return None

        return payload

    def _results(self, payload: dict[str, Any], limit: int) -> list[SearchResult]:
        out: list[SearchResult] = []
        seen: set[str] = set()

        for entry in payload.get("results", []):
            if not isinstance(entry, dict):
                continue

            url = entry.get("url")
            if not _is_linkable(url):
                # Seen live: 42 of 62 listings in one scan arrived as
                # "http:///go/v1/..." -- an engine's redirect path with no
                # host. A row that cannot link to its seller fails the one
                # thing every row must do, has no store to attribute it to,
                # and still entered matching and the price statistics. The
                # engine responsible varied by the minute, so the guard is
                # here at the boundary rather than per engine.
                logger.info("dropped a result with no usable host: %r", str(url)[:80])
                continue

            if url in seen:
                # Metasearch aggregates engines, so one listing arrives several
                # times. Counting it twice would skew every price statistic
                # computed downstream.
                continue

            seen.add(url)
            out.append(
                SearchResult(
                    url=url,
                    title=entry.get("title") or "",
                    snippet=entry.get("content") or "",
                    engine=entry.get("engine") or "",
                )
            )

            if len(out) >= limit:
                break

        return out


def _is_linkable(url: object) -> TypeGuard[str]:
    """Whether a result URL can be opened, and attributed to a store.

    An absolute http(s) URL with a host. Relative paths, scheme-only URLs and
    anything not a string all fail.
    """
    if not isinstance(url, str) or not url:
        return False

    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)
