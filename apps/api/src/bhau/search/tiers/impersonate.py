"""Fetch tier 2 -- a browser-compatible TLS handshake.

Since mid-2025, edge protection commonly decides whether to answer by
fingerprinting the TLS handshake (JA3/JA4). The decision is made before a
single request header is read, so no amount of header tuning gets past it; a
plain Python client is simply recognised as one and refused.

Measured against the live sites this project targets, this tier turns
olizstore.com from HTTP 403 into HTTP 200. It changes nothing for
smartdoko.com, whose 520 is a genuine origin failure, and nothing for sites
that render their prices in the browser -- those need tier 3.

**On honesty.** The impersonation is at the transport layer only. The TLS
profile makes our handshake compatible with what the edge expects; it is not a
claim to be a person in a browser. Every request still carries the DaamlyBot
User-Agent, so an operator can see exactly who is calling and rate-limit or
contact us specifically. We do not use this tier to get past a robots.txt
refusal -- the fetcher never escalates past one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol, cast

from bhau.search.fetch import USER_AGENT, FetchTier

logger = logging.getLogger(__name__)

# Which browser's TLS profile to present.
DEFAULT_IMPERSONATION = "chrome"

DEFAULT_TIMEOUT = 30.0


class ImpersonationUnavailableError(RuntimeError):
    """curl_cffi is not installed."""


class _Session(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


def _default_session() -> _Session:
    from curl_cffi import requests

    # curl_cffi types its get() with a stricter signature than the Protocol
    # here describes, so the compatibility is asserted rather than checked.
    # The Protocol exists so tests can substitute a fake, not to re-type the
    # library.
    return cast(_Session, requests.Session())


def make_impersonate_runner(
    session: _Session | None = None,
    *,
    impersonate: str = DEFAULT_IMPERSONATION,
    timeout: float = DEFAULT_TIMEOUT,
    _import_session: Callable[[], _Session] = _default_session,
) -> Callable[[str, FetchTier], tuple[int, str]]:
    """Build a tier runner that fetches with a browser TLS profile.

    Register the result with :class:`~bhau.search.fetch.Fetcher` as the
    IMPERSONATE tier.

    Raises:
        ImpersonationUnavailableError: curl_cffi is not installed.
    """
    if session is None:
        try:
            session = _import_session()
        except ImportError as exc:
            raise ImpersonationUnavailableError(
                "The impersonation tier needs curl_cffi. Install it with "
                "'uv add curl-cffi', or leave this tier unregistered to fetch "
                "with a plain client only."
            ) from exc

    active = session

    def run(url: str, tier: FetchTier) -> tuple[int, str]:
        try:
            response = active.get(
                url,
                impersonate=impersonate,
                timeout=timeout,
                headers={"User-Agent": USER_AGENT},
            )
        except Exception as exc:
            # Reported as a refusal rather than raised: the fetcher should move
            # to the next tier, and a caller comparing several stores should
            # lose one store rather than the whole comparison.
            logger.info("impersonation tier failed for %s: %s", url, exc)
            return 0, ""

        return int(response.status_code), response.text or ""

    return run
