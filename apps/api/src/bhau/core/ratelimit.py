"""Limiting how fast anyone can try passwords or open accounts.

Sign-in is the one endpoint where a script beats a person: it can try a
thousand passwords a minute, and each costs a deliberately slow hash. Sign-up
is the cheap way to get a fresh daily allowance of model requests. Both are
limited here, before any of that work is done.

Two keys are counted for sign-in. Per client address catches one machine
trying many accounts. Per account catches many machines trying one account,
which an address limit cannot see -- and it counts failures only, so the owner
signing in normally is never the one locked out.

The counts live in this process unless Redis is configured. One process
needs nothing more; several behind a load balancer each count separately, so
a script spreading its guesses across them gets several times the limit --
which is what ``RedisRateLimiter`` is for.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

if TYPE_CHECKING:
    from redis import Redis

    from .settings import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Rule:
    """At most ``limit`` hits per ``window_seconds``, per key."""

    name: str
    limit: int
    window_seconds: int


# Generous for a person, who mistypes a password a few times and is done,
# and slow for a script.
LOGIN_PER_ADDRESS = Rule("login-address", limit=30, window_seconds=15 * 60)
LOGIN_FAILURES_PER_ACCOUNT = Rule("login-account", limit=10, window_seconds=15 * 60)
REGISTER_PER_ADDRESS = Rule("register-address", limit=5, window_seconds=60 * 60)


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    retry_after_seconds: int = 0


class RateLimiter(Protocol):
    def check(self, rule: Rule, key: str) -> Decision:
        """Whether one more hit would be allowed, without counting it."""
        ...

    def hit(self, rule: Rule, key: str) -> Decision:
        """Count a hit, and say whether it was allowed. A refused hit is
        not counted, so hammering a locked key does not extend the lock."""
        ...

    def reset(self, rule: Rule, key: str) -> None: ...


class MemoryRateLimiter:
    """A sliding window per key, held in this process.

    Bounded: past ``max_keys`` the least recently used key is forgotten, so a
    flood of made-up addresses cannot grow memory without limit. Forgetting a
    key only ever errs towards letting someone in.
    """

    def __init__(
        self, *, max_keys: int = 50_000, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._hits: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()

    def _window(self, rule: Rule, key: str, now: float) -> deque[float]:
        slot = (rule.name, key)
        hits = self._hits.get(slot)
        if hits is None:
            hits = deque()
            self._hits[slot] = hits
            while len(self._hits) > self._max_keys:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(slot)

        cutoff = now - rule.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()
        return hits

    def _decide(self, rule: Rule, hits: deque[float], now: float) -> Decision:
        if len(hits) < rule.limit:
            return Decision(allowed=True)
        # Allowed again once the oldest hit in the window expires.
        wait = hits[0] + rule.window_seconds - now
        return Decision(allowed=False, retry_after_seconds=max(1, math.ceil(wait)))

    def check(self, rule: Rule, key: str) -> Decision:
        with self._lock:
            now = self._clock()
            return self._decide(rule, self._window(rule, key, now), now)

    def hit(self, rule: Rule, key: str) -> Decision:
        with self._lock:
            now = self._clock()
            hits = self._window(rule, key, now)
            decision = self._decide(rule, hits, now)
            if decision.allowed:
                hits.append(now)
            return decision

    def reset(self, rule: Rule, key: str) -> None:
        with self._lock:
            self._hits.pop((rule.name, key), None)


class RedisRateLimiter:
    """The same sliding window, in Redis, shared by every API process.

    One sorted set per key, scored by when each hit happened. Time is read
    from Redis rather than from this process, so API processes on machines
    whose clocks disagree still count one window.

    Checking and counting are two round trips, not one script, so processes
    racing on the same key can let a hit or two past the limit. Against a
    password guesser making thirty tries in fifteen minutes that is noise,
    and it keeps the limiter to commands any Redis -- and fakeredis -- has.

    If Redis cannot be reached, sign-in is allowed and the failure logged.
    A limiter that locks everyone out while Redis restarts does the
    attacker's work for them.
    """

    def __init__(
        self,
        client: Redis,
        *,
        prefix: str = "bhau:ratelimit",
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._redis = client
        self._prefix = prefix
        self._clock = clock or self._server_time

    def _server_time(self) -> float:
        seconds, micros = self._redis.time()
        return float(seconds) + micros / 1_000_000

    def _key(self, rule: Rule, key: str) -> str:
        return f"{self._prefix}:{rule.name}:{key}"

    def _window(self, rule: Rule, key: str, now: float) -> tuple[int, float | None]:
        """How many hits are in the window, and when the oldest happened."""
        name = self._key(rule, key)
        with self._redis.pipeline() as pipe:
            pipe.zremrangebyscore(name, "-inf", now - rule.window_seconds)
            pipe.zcard(name)
            pipe.zrange(name, 0, 0, withscores=True)
            _, count, oldest = pipe.execute()
        return int(count), (float(oldest[0][1]) if oldest else None)

    def _decide(self, rule: Rule, count: int, oldest: float | None, now: float) -> Decision:
        if count < rule.limit or oldest is None:
            return Decision(allowed=True)
        wait = oldest + rule.window_seconds - now
        return Decision(allowed=False, retry_after_seconds=max(1, math.ceil(wait)))

    def check(self, rule: Rule, key: str) -> Decision:
        from redis import RedisError

        try:
            now = self._clock()
            return self._decide(rule, *self._window(rule, key, now), now)
        except RedisError as exc:
            # A line, not a traceback: while Redis is down this happens on
            # every sign-in.
            logger.warning("rate limit check failed open for %s: %s", rule.name, exc)
            return Decision(allowed=True)

    def hit(self, rule: Rule, key: str) -> Decision:
        from redis import RedisError

        try:
            now = self._clock()
            decision = self._decide(rule, *self._window(rule, key, now), now)
            if decision.allowed:
                name = self._key(rule, key)
                with self._redis.pipeline() as pipe:
                    # A unique member: two hits in the same microsecond are
                    # still two hits.
                    pipe.zadd(name, {f"{now}:{uuid4().hex}": now})
                    pipe.expire(name, rule.window_seconds)
                    pipe.execute()
            return decision
        except RedisError as exc:
            # A line, not a traceback: while Redis is down this happens on
            # every sign-in.
            logger.warning("rate limit hit failed open for %s: %s", rule.name, exc)
            return Decision(allowed=True)

    def reset(self, rule: Rule, key: str) -> None:
        from redis import RedisError

        try:
            self._redis.delete(self._key(rule, key))
        except RedisError as exc:
            # A line, not a traceback: while Redis is down this happens on
            # every sign-in.
            logger.warning("rate limit reset failed for %s: %s", rule.name, exc)


class NoRateLimiter:
    """Allows everything. For tests that are not about limiting."""

    def check(self, rule: Rule, key: str) -> Decision:
        return Decision(allowed=True)

    def hit(self, rule: Rule, key: str) -> Decision:
        return Decision(allowed=True)

    def reset(self, rule: Rule, key: str) -> None:
        return None


def build_rate_limiter(settings: Settings) -> RateLimiter:
    """Shared through Redis when it is configured; this process's otherwise."""
    if not settings.redis_url:
        return MemoryRateLimiter()

    from .redis_client import redis_client

    return RedisRateLimiter(redis_client(settings.redis_url))


def wait_in_words(seconds: int) -> str:
    """'a minute', '12 minutes' -- never '719 seconds'."""
    minutes = math.ceil(seconds / 60)
    return "a minute" if minutes <= 1 else f"{minutes} minutes"
