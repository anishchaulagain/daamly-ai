"""One way to connect to Redis, so every part that uses it agrees."""

from __future__ import annotations

from redis import Redis
from redis.backoff import ExponentialBackoff
from redis.retry import Retry


def redis_client(url: str) -> Redis:
    """A client for ``url``. Connecting is lazy: nothing is reached until the
    first command, so building one costs nothing at start.

    Strings rather than bytes back, since everything stored is text. The read
    timeout sits above the longest blocking read the job board makes (a
    heartbeat interval), or every quiet stretch of a scan would read as a
    dead connection.

    Two quick retries ride out a blip; more would leave a request hanging
    for seconds when Redis is properly down, which is worse than the clear
    refusal the callers give.
    """
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=30,
        health_check_interval=30,
        retry=Retry(ExponentialBackoff(cap=0.5, base=0.05), 2),
    )
