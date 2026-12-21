"""Fetching pages from Nepali retailers.

Two concerns meet here because they share one decision point -- whether to
make a request at all, and if so, how.

**Conduct.** The project fetches public pages only, respects robots.txt,
rate-limits per domain, and identifies itself. The goal is to send traffic to
Nepali retailers, not to burden them, so these are enforced here rather than
left to each adapter to remember.

**Escalation.** Since mid-2025 Cloudflare and similar services fingerprint the
TLS handshake, so a plain client is refused before any JavaScript runs. Heavier
clients get past that, but cost seconds and hundreds of megabytes. Each tier is
therefore used only when the one below it has actually been refused.
"""

from __future__ import annotations

import logging
import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum
from urllib.parse import urlparse

import httpx

from .signals import ContentSignals, parse_content_signals

logger = logging.getLogger(__name__)

# Identifies us to site operators.
#
# Anonymous scraping leaves an operator no way to contact us or to rate-limit
# us specifically; they can only block broadly. Saying who we are is both more
# honest and more practical.
USER_AGENT = (
    "DaamlyBot/0.1 (+https://github.com/anishchaulagain/"
    "product-discovery-and-price-intelligence-system) price-comparison for Nepal"
)

# Minimum seconds between requests to one host.
DEFAULT_MIN_INTERVAL = 2.0

# Statuses that suggest the *client* was refused rather than the page being
# absent. These are worth retrying with a different client; a 404 is not.
_ESCALATE_ON = frozenset({403, 429, 503})


class FetchTier(IntEnum):
    """How hard we are willing to work to load a page."""

    SIMPLE = 1
    """A plain HTTP client. Fast, cheap, and enough for most Nepali sites."""

    IMPERSONATE = 2
    """A client that mimics a browser's TLS fingerprint."""

    BROWSER = 3
    """A real headless browser. Seconds per page and hundreds of megabytes."""


class FetchError(Exception):
    """A page could not be fetched."""


class BlockedByRobotsError(FetchError):
    """The site's robots.txt disallows this path.

    Not retried at a higher tier. Escalating past a published preference would
    be exactly the behaviour robots.txt exists to prevent.
    """


@dataclass(frozen=True, slots=True)
class FetchResult:
    """One fetched page."""

    url: str
    status: int
    html: str
    tier_used: FetchTier


# A tier implementation: given a URL, return (status, body).
TierRunner = Callable[[str, FetchTier], tuple[int, str]]


class Fetcher:
    """Fetches pages politely, escalating only when refused.

    Tiers above SIMPLE are injected rather than imported. Keeping curl_cffi and
    Playwright out of this module means the test suite -- and any process that
    only ever touches simple sites -- never pays for them.
    """

    def __init__(
        self,
        http: httpx.Client | None = None,
        *,
        tiers: dict[FetchTier, TierRunner] | None = None,
        max_tier: FetchTier = FetchTier.BROWSER,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 20.0,
    ) -> None:
        self._http = http or httpx.Client(timeout=timeout, follow_redirects=True)
        self._tiers = tiers or {}
        self._max_tier = max_tier
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep

        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._signals: dict[str, ContentSignals] = {}
        self._last_request_at: dict[str, float] = {}

    def content_signals(self, host: str) -> ContentSignals:
        """What a host has published about machine use of its content.

        Surfaced here because this is the only place robots.txt is read, and
        fetching it again elsewhere would double our request count against
        sites we are trying to be light on.

        A host not yet visited returns empty signals, which grant and restrict
        nothing -- asking before fetching must not imply a restriction.
        """
        return self._signals.get(host, ContentSignals())

    def get(self, url: str, min_tier: FetchTier = FetchTier.SIMPLE) -> FetchResult:
        """Fetch a page, escalating tiers only if refused.

        Raises:
            BlockedByRobotsError: the site disallows this path.
        """
        host = urlparse(url).netloc

        if not self._allowed(url, host):
            raise BlockedByRobotsError(f"robots.txt disallows {url}")

        self._wait_for_turn(host)

        last: FetchResult | None = None

        for tier in FetchTier:
            if tier < min_tier or tier > self._max_tier:
                continue
            if not self._tier_available(tier):
                continue

            status, html = self._run_tier(url, tier)
            last = FetchResult(url=url, status=status, html=html, tier_used=tier)

            if status not in _ESCALATE_ON:
                return last

            logger.info("tier %s refused with HTTP %d for %s", tier.name, status, url)

        if last is None:
            raise FetchError(
                f"no fetch tier available for {url} "
                f"(min={min_tier.name}, max={self._max_tier.name})"
            )

        # Every available tier was refused. Report the last refusal rather than
        # raising: a caller comparing nine stores should lose one store, not
        # the whole comparison.
        return last

    def _tier_available(self, tier: FetchTier) -> bool:
        """Whether this tier can actually run.

        An unconfigured tier is skipped rather than treated as a refusal --
        otherwise its empty result would overwrite the real response from the
        tier below, and the caller would see status 0 instead of the 403 that
        actually explains what happened.
        """
        return tier is FetchTier.SIMPLE or tier in self._tiers

    def _run_tier(self, url: str, tier: FetchTier) -> tuple[int, str]:
        if tier is FetchTier.SIMPLE:
            response = self._http.get(url, headers={"User-Agent": USER_AGENT})
            return response.status_code, response.text

        return self._tiers[tier](url, tier)

    def _wait_for_turn(self, host: str) -> None:
        """Space requests to one host.

        Per host, not globally: this is politeness toward a single site, and
        serialising across hosts would make a nine-store search needlessly
        slow for no one's benefit.
        """
        last = self._last_request_at.get(host)
        now = self._clock()

        if last is not None:
            elapsed = now - last
            if elapsed < self._min_interval:
                self._sleep(self._min_interval - elapsed)

        self._last_request_at[host] = self._clock()

    def _allowed(self, url: str, host: str) -> bool:
        parser = self._robots_for(host, url)
        if parser is None:
            # Nothing published means no restrictions. Refusing here would make
            # us stricter than the standard and drop every site without a
            # robots.txt.
            return True
        return parser.can_fetch(USER_AGENT, url)

    def _robots_for(self, host: str, url: str) -> urllib.robotparser.RobotFileParser | None:
        """Fetch and cache a host's robots.txt.

        Cached per host because re-fetching before every page would multiply
        our request count against sites we are trying to be light on.
        """
        if host in self._robots:
            return self._robots[host]

        scheme = urlparse(url).scheme or "https"
        parser: urllib.robotparser.RobotFileParser | None = None

        try:
            response = self._http.get(
                f"{scheme}://{host}/robots.txt", headers={"User-Agent": USER_AGENT}
            )
            if response.status_code == 200:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(response.text.splitlines())
                # Parsed from the same body, so the signals cost no extra
                # request.
                self._signals[host] = parse_content_signals(response.text)
        except httpx.HTTPError as exc:
            logger.info("could not read robots.txt for %s: %s", host, exc)

        self._robots[host] = parser
        return parser
