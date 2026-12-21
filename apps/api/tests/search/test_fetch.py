"""Seam: Fetcher.get().

What this catches: how we behave toward the sites we depend on, and how we
escalate when a simple request is refused. Two very different concerns share
this seam because they share a decision point -- whether to make a request at
all, and if so, how.

Conduct is not incidental here. The project's stated policy is public pages
only, robots.txt respected, rate-limited per domain, identifying user-agent.
These tests are what make that policy real rather than aspirational.

What this misses: whether a given site's anti-bot actually yields to tier
escalation. Only a live request can answer that.
"""

from __future__ import annotations

import httpx
import pytest
from bhau.search.fetch import (
    USER_AGENT,
    BlockedByRobotsError,
    Fetcher,
    FetchTier,
)

ROBOTS_ALLOW_ALL = "User-agent: *\nAllow: /\n"
ROBOTS_DENY_ALL = "User-agent: *\nDisallow: /\n"
ROBOTS_DENY_SEARCH = "User-agent: *\nDisallow: /search\n"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def transport(
    robots: str = ROBOTS_ALLOW_ALL,
    page_status: int = 200,
    page_body: str = "<html>ok</html>",
    on_request: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if on_request is not None:
            on_request.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(page_status, text=page_body)

    return httpx.MockTransport(handler)


def fetcher(
    robots: str = ROBOTS_ALLOW_ALL,
    page_status: int = 200,
    page_body: str = "<html>ok</html>",
    on_request: list[httpx.Request] | None = None,
    **kwargs: object,
) -> Fetcher:
    # A fake clock by default. Without it the rate limiter sleeps for real, and
    # any test making two requests to one host costs a couple of seconds --
    # which is how a fast unit suite quietly becomes a slow one.
    #
    # Clock and sleep are set together: a real clock paired with a fake sleep
    # would never advance, and the limiter would wait forever.
    if "clock" not in kwargs:
        fake = FakeClock()
        kwargs["clock"] = fake
        kwargs["sleep"] = fake.sleep

    return Fetcher(
        http=httpx.Client(transport=transport(robots, page_status, page_body, on_request)),
        **kwargs,  # type: ignore[arg-type]
    )


class TestRobots:
    def test_a_disallowed_path_is_not_fetched(self) -> None:
        seen: list[httpx.Request] = []
        f = fetcher(robots=ROBOTS_DENY_ALL, on_request=seen)

        with pytest.raises(BlockedByRobotsError):
            f.get("https://smartdoko.com/product/123")

        assert not any(r.url.path != "/robots.txt" for r in seen)

    def test_an_allowed_path_is_fetched(self) -> None:
        f = fetcher(robots=ROBOTS_DENY_SEARCH)

        result = f.get("https://smartdoko.com/product/123")

        assert result.status == 200

    def test_rules_are_applied_per_path_not_per_site(self) -> None:
        """A site that disallows /search usually still allows product pages.
        Treating one Disallow as a site-wide ban would drop a usable source."""
        f = fetcher(robots=ROBOTS_DENY_SEARCH)

        with pytest.raises(BlockedByRobotsError):
            f.get("https://smartdoko.com/search?q=laptop")

    def test_robots_is_fetched_once_per_host(self) -> None:
        """Re-fetching robots.txt before every page would triple our request
        count against sites we are trying to be light on."""
        seen: list[httpx.Request] = []
        f = fetcher(on_request=seen)

        f.get("https://smartdoko.com/a")
        f.get("https://smartdoko.com/b")
        f.get("https://smartdoko.com/c")

        assert sum(1 for r in seen if r.url.path == "/robots.txt") == 1

    def test_an_unreachable_robots_file_allows_fetching(self) -> None:
        """A missing robots.txt means no restrictions were published.

        Refusing to fetch would make us stricter than the standard and would
        silently drop every site that does not publish one.
        """

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            return httpx.Response(200, text="<html>ok</html>")

        f = Fetcher(http=httpx.Client(transport=httpx.MockTransport(handler)))

        assert f.get("https://smartdoko.com/product/1").status == 200


class TestRateLimiting:
    def test_consecutive_requests_to_one_host_are_spaced(self) -> None:
        clock = FakeClock()
        f = fetcher(clock=clock, sleep=clock.sleep, min_interval=2.0)

        f.get("https://smartdoko.com/a")
        f.get("https://smartdoko.com/b")

        assert clock.slept, "second request should have waited"
        assert clock.slept[0] == pytest.approx(2.0)

    def test_different_hosts_do_not_block_each_other(self) -> None:
        """Rate limiting is politeness toward one site, not a global throttle.
        Serialising across hosts would make a nine-store search needlessly
        slow."""
        clock = FakeClock()
        f = fetcher(clock=clock, sleep=clock.sleep, min_interval=2.0)

        f.get("https://smartdoko.com/a")
        f.get("https://olizstore.com/b")

        assert clock.slept == []

    def test_no_wait_when_enough_time_has_already_passed(self) -> None:
        clock = FakeClock()
        f = fetcher(clock=clock, sleep=clock.sleep, min_interval=2.0)

        f.get("https://smartdoko.com/a")
        clock.now += 5.0
        f.get("https://smartdoko.com/b")

        assert clock.slept == []


class TestContentSignals:
    def test_signals_are_read_from_the_site_robots_file(self) -> None:
        """Surfaced from the fetcher because that is the only place robots.txt
        is read, and re-fetching it elsewhere would double our requests
        against sites we are trying to be light on."""
        f = fetcher(robots=("User-agent: *\nContent-Signal: search=yes,ai-input=no\nAllow: /\n"))

        f.get("https://smartdoko.com/a")

        assert f.content_signals("smartdoko.com").allows_ai_input is False

    def test_a_site_with_no_signal_restricts_nothing(self) -> None:
        f = fetcher()
        f.get("https://smartdoko.com/a")

        assert f.content_signals("smartdoko.com").allows_ai_input is True

    def test_signals_for_an_unvisited_host_restrict_nothing(self) -> None:
        """Asking before fetching must not imply a restriction."""
        assert fetcher().content_signals("never-visited.com").allows_ai_input is True


class TestIdentification:
    def test_requests_carry_an_identifying_user_agent(self) -> None:
        """Anonymous scraping gives a site operator no way to contact us or
        rate-limit us specifically. Ours says who we are."""
        seen: list[httpx.Request] = []
        fetcher(on_request=seen).get("https://smartdoko.com/a")

        page = next(r for r in seen if r.url.path != "/robots.txt")

        assert page.headers["user-agent"] == USER_AGENT
        assert "daamly" in USER_AGENT.lower()


class TestTierEscalation:
    def test_a_simple_site_is_not_charged_for_a_browser(self) -> None:
        """Browser rendering costs seconds and hundreds of megabytes. A site
        that answers a plain GET must never reach it."""
        used: list[FetchTier] = []
        f = fetcher(tiers={FetchTier.BROWSER: _recording_tier(used)})

        result = f.get("https://smartdoko.com/a")

        assert result.tier_used is FetchTier.SIMPLE
        assert used == []

    def test_an_anti_bot_refusal_escalates(self) -> None:
        """403 from a plain request is the signature of TLS fingerprinting,
        which a different client may get past."""
        used: list[FetchTier] = []
        f = fetcher(
            page_status=403,
            tiers={FetchTier.IMPERSONATE: _recording_tier(used, body="<html>real</html>")},
        )

        result = f.get("https://daraz.com.np/products/x")

        assert result.tier_used is FetchTier.IMPERSONATE
        assert "real" in result.html

    def test_escalation_stops_at_the_configured_ceiling(self) -> None:
        """An adapter that declares it will not use a browser must not get one
        behind its back."""
        used: list[FetchTier] = []
        f = fetcher(
            page_status=403,
            tiers={FetchTier.BROWSER: _recording_tier(used)},
            max_tier=FetchTier.IMPERSONATE,
        )

        result = f.get("https://daraz.com.np/products/x")

        assert used == []
        assert result.status == 403

    def test_an_adapter_can_start_above_the_simple_tier(self) -> None:
        """Known-protected sites should not waste a doomed plain request."""
        used: list[FetchTier] = []
        f = fetcher(tiers={FetchTier.IMPERSONATE: _recording_tier(used)})

        result = f.get("https://daraz.com.np/x", min_tier=FetchTier.IMPERSONATE)

        assert result.tier_used is FetchTier.IMPERSONATE
        assert used == [FetchTier.IMPERSONATE]

    def test_a_404_does_not_escalate(self) -> None:
        """The page is genuinely absent. Retrying with heavier machinery finds
        the same nothing, more slowly."""
        used: list[FetchTier] = []
        f = fetcher(page_status=404, tiers={FetchTier.IMPERSONATE: _recording_tier(used)})

        result = f.get("https://smartdoko.com/gone")

        assert used == []
        assert result.status == 404


def _recording_tier(log: list[FetchTier], body: str = "<html>tier</html>"):  # type: ignore[no-untyped-def]
    def run(url: str, tier: FetchTier) -> tuple[int, str]:
        log.append(tier)
        return 200, body

    return run
