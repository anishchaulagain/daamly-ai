"""The sliding window, and working out who the client is."""

from __future__ import annotations

from bhau.api.deps import client_address
from bhau.core.ratelimit import MemoryRateLimiter, Rule, wait_in_words
from bhau.core.settings import Settings
from starlette.requests import Request

RULE = Rule("test", limit=3, window_seconds=60)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class TestWindow:
    def test_allows_up_to_the_limit_then_refuses(self) -> None:
        limiter = MemoryRateLimiter(clock=Clock())
        assert [limiter.hit(RULE, "a").allowed for _ in range(4)] == [True, True, True, False]

    def test_says_how_long_until_the_oldest_hit_expires(self) -> None:
        clock = Clock()
        limiter = MemoryRateLimiter(clock=clock)
        limiter.hit(RULE, "a")
        clock.now += 20
        limiter.hit(RULE, "a")
        limiter.hit(RULE, "a")
        assert limiter.hit(RULE, "a").retry_after_seconds == 40

    def test_hits_age_out_of_the_window(self) -> None:
        clock = Clock()
        limiter = MemoryRateLimiter(clock=clock)
        for _ in range(3):
            limiter.hit(RULE, "a")
        clock.now += 61
        assert limiter.hit(RULE, "a").allowed

    def test_refused_hits_do_not_extend_the_lock(self) -> None:
        clock = Clock()
        limiter = MemoryRateLimiter(clock=clock)
        for _ in range(3):
            limiter.hit(RULE, "a")
        for _ in range(50):
            clock.now += 1
            limiter.hit(RULE, "a")
        clock.now = 1_000 + 61
        assert limiter.hit(RULE, "a").allowed

    def test_keys_and_rules_are_counted_apart(self) -> None:
        limiter = MemoryRateLimiter(clock=Clock())
        other = Rule("other", limit=3, window_seconds=60)
        for _ in range(3):
            limiter.hit(RULE, "a")
        assert limiter.hit(RULE, "b").allowed
        assert limiter.hit(other, "a").allowed

    def test_check_does_not_count(self) -> None:
        limiter = MemoryRateLimiter(clock=Clock())
        for _ in range(10):
            assert limiter.check(RULE, "a").allowed

    def test_reset_clears_a_key(self) -> None:
        limiter = MemoryRateLimiter(clock=Clock())
        for _ in range(3):
            limiter.hit(RULE, "a")
        limiter.reset(RULE, "a")
        assert limiter.hit(RULE, "a").allowed

    def test_memory_is_bounded_by_forgetting_the_least_recent_key(self) -> None:
        limiter = MemoryRateLimiter(max_keys=2, clock=Clock())
        for _ in range(3):
            limiter.hit(RULE, "a")
        limiter.hit(RULE, "b")
        limiter.hit(RULE, "c")
        assert limiter.hit(RULE, "a").allowed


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
