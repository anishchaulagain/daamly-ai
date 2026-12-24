"""Limiting how fast anyone can try passwords or open accounts.

Sign-in is the one endpoint where a script beats a person: it can try a
thousand passwords a minute, and each costs a deliberately slow hash. Sign-up
is the cheap way to get a fresh daily allowance of model requests. Both are
limited here, before any of that work is done.

Two keys are counted for sign-in. Per client address catches one machine
trying many accounts. Per account catches many machines trying one account,
which an address limit cannot see -- and it counts failures only, so the owner
signing in normally is never the one locked out.

The counts live in this process. That is enough for one API process; when
scans move to a worker with several API processes (Phase 8), they move to
Redis behind the same interface.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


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


class NoRateLimiter:
    """Allows everything. For tests that are not about limiting."""

    def check(self, rule: Rule, key: str) -> Decision:
        return Decision(allowed=True)

    def hit(self, rule: Rule, key: str) -> Decision:
        return Decision(allowed=True)

    def reset(self, rule: Rule, key: str) -> None:
        return None


def wait_in_words(seconds: int) -> str:
    """'a minute', '12 minutes' -- never '719 seconds'."""
    minutes = math.ceil(seconds / 60)
    return "a minute" if minutes <= 1 else f"{minutes} minutes"
