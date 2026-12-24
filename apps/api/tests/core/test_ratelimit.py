"""The sliding window, and working out who the client is."""

from __future__ import annotations

from collections.abc import Callable

import fakeredis
import pytest
from bhau.api.deps import client_address
from bhau.core.ratelimit import (
    MemoryRateLimiter,
    RateLimiter,
    RedisRateLimiter,
    Rule,
    build_rate_limiter,
    wait_in_words,
)
from bhau.core.settings import Settings
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from starlette.requests import Request

RULE = Rule("test", limit=3, window_seconds=60)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


MakeLimiter = Callable[[Clock], RateLimiter]


@pytest.fixture(params=["memory", "redis"])
def make(request: pytest.FixtureRequest) -> MakeLimiter:
    if request.param == "memory":
        return lambda clock: MemoryRateLimiter(clock=clock)
    client = fakeredis.FakeRedis(decode_responses=True)
    return lambda clock: RedisRateLimiter(client, clock=clock)


class TestWindow:
    """Both limiters count the same window the same way."""

    def test_allows_up_to_the_limit_then_refuses(self, make: MakeLimiter) -> None:
        limiter = make(Clock())
        assert [limiter.hit(RULE, "a").allowed for _ in range(4)] == [True, True, True, False]

    def test_says_how_long_until_the_oldest_hit_expires(self, make: MakeLimiter) -> None:
        clock = Clock()
        limiter = make(clock)
        limiter.hit(RULE, "a")
        clock.now += 20
        limiter.hit(RULE, "a")
        limiter.hit(RULE, "a")
        assert limiter.hit(RULE, "a").retry_after_seconds == 40

    def test_hits_age_out_of_the_window(self, make: MakeLimiter) -> None:
        clock = Clock()
        limiter = make(clock)
        for _ in range(3):
            limiter.hit(RULE, "a")
        clock.now += 61
        assert limiter.hit(RULE, "a").allowed

    def test_refused_hits_do_not_extend_the_lock(self, make: MakeLimiter) -> None:
        clock = Clock()
        limiter = make(clock)
        for _ in range(3):
            limiter.hit(RULE, "a")
        for _ in range(50):
            clock.now += 1
            limiter.hit(RULE, "a")
        clock.now = 1_000 + 61
        assert limiter.hit(RULE, "a").allowed

    def test_keys_and_rules_are_counted_apart(self, make: MakeLimiter) -> None:
        limiter = make(Clock())
        other = Rule("other", limit=3, window_seconds=60)
        for _ in range(3):
            limiter.hit(RULE, "a")
        assert limiter.hit(RULE, "b").allowed
        assert limiter.hit(other, "a").allowed

    def test_check_does_not_count(self, make: MakeLimiter) -> None:
        limiter = make(Clock())
        for _ in range(10):
            assert limiter.check(RULE, "a").allowed

    def test_reset_clears_a_key(self, make: MakeLimiter) -> None:
        limiter = make(Clock())
        for _ in range(3):
            limiter.hit(RULE, "a")
        limiter.reset(RULE, "a")
        assert limiter.hit(RULE, "a").allowed


class TestMemoryLimiter:
    def test_memory_is_bounded_by_forgetting_the_least_recent_key(self) -> None:
        limiter = MemoryRateLimiter(max_keys=2, clock=Clock())
        for _ in range(3):
            limiter.hit(RULE, "a")
        limiter.hit(RULE, "b")
        limiter.hit(RULE, "c")
        assert limiter.hit(RULE, "a").allowed


class TestRedisLimiter:
    def test_api_processes_share_one_count(self) -> None:
        """The reason it exists: a guesser spreading tries across several
        API processes still meets one limit."""
        server = fakeredis.FakeServer()
        clock = Clock()
        first = RedisRateLimiter(
            fakeredis.FakeRedis(server=server, decode_responses=True), clock=clock
        )
        second = RedisRateLimiter(
            fakeredis.FakeRedis(server=server, decode_responses=True), clock=clock
        )

        first.hit(RULE, "a")
        second.hit(RULE, "a")
        first.hit(RULE, "a")

        assert not second.hit(RULE, "a").allowed

    def test_reads_the_time_from_redis_by_default(self) -> None:
        limiter = RedisRateLimiter(fakeredis.FakeRedis(decode_responses=True))
        assert [limiter.hit(RULE, "a").allowed for _ in range(4)] == [True, True, True, False]

    def test_keys_expire_with_their_window(self) -> None:
        client = fakeredis.FakeRedis(decode_responses=True)
        RedisRateLimiter(client, clock=Clock()).hit(RULE, "a")
        assert 0 < client.ttl("bhau:ratelimit:test:a") <= RULE.window_seconds

    def test_an_unreachable_redis_lets_people_in(self) -> None:
        """Locking everyone out while Redis restarts would do an attacker's
        work for them."""
        # A real client pointed at a port nothing listens on.
        client = Redis(port=1, socket_connect_timeout=0.2, retry=Retry(NoBackoff(), 0))
        limiter = RedisRateLimiter(client, clock=Clock())

        assert limiter.hit(RULE, "a").allowed
        assert limiter.check(RULE, "a").allowed
        limiter.reset(RULE, "a")


class TestBuilding:
    def test_memory_without_redis(self) -> None:
        assert isinstance(build_rate_limiter(Settings(database_url="sqlite://")), MemoryRateLimiter)

    def test_redis_when_configured(self) -> None:
        settings = Settings(database_url="sqlite://", redis_url="redis://localhost:6379/0")
        assert isinstance(build_rate_limiter(settings), RedisRateLimiter)


def test_waits_are_given_in_minutes() -> None:
    assert wait_in_words(30) == "a minute"
    assert wait_in_words(61) == "2 minutes"
    assert wait_in_words(900) == "15 minutes"


def request(peer: str, *forwarded: str) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


class TestClientAddress:
    settings = Settings(database_url="sqlite://", trusted_proxies=["127.0.0.1", "10.0.0.0/8"])

    def test_the_peer_is_the_client_when_it_is_not_a_proxy(self) -> None:
        assert client_address(request("203.0.113.9", "198.51.100.1"), self.settings) == (
            "203.0.113.9"
        )

    def test_a_trusted_proxy_passes_on_the_address_it_saw(self) -> None:
        assert client_address(request("127.0.0.1", "198.51.100.1"), self.settings) == (
            "198.51.100.1"
        )

    def test_addresses_written_by_the_client_are_ignored(self) -> None:
        # The client wrote "1.1.1.1"; our proxy appended the real address.
        spoofed = request("127.0.0.1", "1.1.1.1, 198.51.100.1")
        assert client_address(spoofed, self.settings) == "198.51.100.1"

    def test_a_chain_of_trusted_proxies_is_walked_past(self) -> None:
        chained = request("127.0.0.1", "198.51.100.1, 10.1.2.3")
        assert client_address(chained, self.settings) == "198.51.100.1"

    def test_a_trusted_proxy_without_the_header_is_the_client(self) -> None:
        assert client_address(request("127.0.0.1"), self.settings) == "127.0.0.1"
