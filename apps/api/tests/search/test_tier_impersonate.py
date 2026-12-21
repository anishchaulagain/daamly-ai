"""Seam: the TLS-impersonating fetch tier.

What this catches: that tier 2 is wired correctly and still identifies us.
Measured against the live sites, this tier turns olizstore.com from HTTP 403
into HTTP 200 -- its refusal was a TLS fingerprint check, decided before any
request header was read.

What this misses: whether a given site's protection yields. Only a live
request answers that, and the integration test below is the one that does.
"""

from __future__ import annotations

from typing import Any

import pytest
from bhau.search.fetch import USER_AGENT, FetchTier
from bhau.search.tiers.impersonate import (
    DEFAULT_IMPERSONATION,
    ImpersonationUnavailableError,
    make_impersonate_runner,
)


class FakeSession:
    """Stands in for curl_cffi, recording how it was called."""

    def __init__(self, status: int = 200, text: str = "<html>ok</html>") -> None:
        self.status = status
        self.text = text
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"url": url, **kwargs})
        return type("Response", (), {"status_code": self.status, "text": self.text})()


def test_the_runner_returns_status_and_body() -> None:
    runner = make_impersonate_runner(session=FakeSession(200, "<html>real</html>"))

    status, html = runner("https://olizstore.com/", FetchTier.IMPERSONATE)

    assert status == 200
    assert "real" in html


def test_a_browser_tls_profile_is_used() -> None:
    """The whole point of the tier. Without impersonation the handshake is
    recognisably a Python client and the request is refused before any header
    is read."""
    session = FakeSession()
    make_impersonate_runner(session=session)("https://olizstore.com/", FetchTier.IMPERSONATE)

    assert session.calls[0]["impersonate"] == DEFAULT_IMPERSONATION


def test_we_still_say_who_we_are() -> None:
    """Impersonation is at the transport layer only.

    The TLS profile makes the handshake compatible with what the site's edge
    expects; it is not a claim to be a human in a browser. The User-Agent still
    identifies DaamlyBot, so an operator can see exactly who is calling and
    rate-limit or contact us specifically.
    """
    session = FakeSession()
    make_impersonate_runner(session=session)("https://olizstore.com/", FetchTier.IMPERSONATE)

    assert session.calls[0]["headers"]["User-Agent"] == USER_AGENT


def test_a_transport_failure_is_reported_as_a_refusal() -> None:
    """A tier that cannot run must let the fetcher move on, not crash the
    scan."""

    class ExplodingSession:
        def get(self, url: str, **kwargs: Any) -> Any:
            raise OSError("connection reset")

    runner = make_impersonate_runner(session=ExplodingSession())

    status, html = runner("https://olizstore.com/", FetchTier.IMPERSONATE)

    assert status == 0
    assert html == ""


def test_a_missing_dependency_is_named_clearly() -> None:
    """curl_cffi is optional. If it is absent the message should say so rather
    than surfacing as an opaque ImportError mid-scan."""
    with pytest.raises(ImpersonationUnavailableError) as excinfo:
        make_impersonate_runner(session=None, _import_session=_raise_import_error)

    assert "curl" in str(excinfo.value).lower()


def _raise_import_error() -> Any:
    raise ImportError("No module named 'curl_cffi'")


@pytest.mark.integration
def test_it_unblocks_a_site_that_refuses_a_plain_client() -> None:
    """The measurement this tier exists for.

    olizstore.com answers a plain httpx request with 403 and this one with
    200. If that stops being true, the tier has stopped earning its cost.
    """
    import httpx

    plain = httpx.get(
        "https://olizstore.com/",
        headers={"User-Agent": USER_AGENT},
        timeout=30,
        follow_redirects=True,
    )
    assert plain.status_code == 403, "site no longer refuses plain clients"

    status, html = make_impersonate_runner()("https://olizstore.com/", FetchTier.IMPERSONATE)

    assert status == 200
    assert len(html) > 10_000
