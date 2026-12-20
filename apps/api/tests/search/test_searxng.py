"""Seam: SearxngClient.search().

What this catches: discovery of listings on sites we never wrote an adapter
for. SearXNG is self-hosted metasearch -- no API key, no per-query bill -- so
it is the broad net, and store adapters are the precise ones.

What this misses: result quality. Whether the engine surfaces the right
product is a function of the query, which Stage 3 builds.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from bhau.search.searxng import SearxngClient, SearxngNotConfiguredError

BASE = "http://localhost:8080"


def payload(*results: dict[str, Any]) -> dict[str, Any]:
    return {"query": "test", "number_of_results": len(results), "results": list(results)}


def result(
    url: str = "https://smartdoko.com/product/1",
    title: str = "Dell Vostro 15 3520",
    content: str = "NPR 55,999",
    engine: str = "google",
) -> dict[str, Any]:
    return {"url": url, "title": title, "content": content, "engine": engine}


def client(handler: Any, **kwargs: Any) -> SearxngClient:
    return SearxngClient(
        base_url=BASE,
        http=httpx.Client(transport=httpx.MockTransport(handler), base_url=BASE),
        **kwargs,
    )


class TestSearching:
    def test_returns_parsed_results(self) -> None:
        c = client(lambda request: httpx.Response(200, json=payload(result())))

        found = c.search("Dell Vostro 3520 price in Nepal")

        assert len(found) == 1
        assert found[0].url == "https://smartdoko.com/product/1"
        assert found[0].title == "Dell Vostro 15 3520"

    def test_requests_json_rather_than_html(self) -> None:
        """SearXNG serves HTML by default. Asking for anything else wastes a
        request and a parse."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json=payload())

        client(handler).search("laptop")

        assert seen["params"]["format"] == "json"
        assert seen["params"]["q"] == "laptop"

    def test_duplicate_urls_are_collapsed(self) -> None:
        """Metasearch aggregates engines, so the same listing arrives several
        times. Counting it twice would skew every price statistic computed
        downstream."""
        c = client(
            lambda request: httpx.Response(
                200, json=payload(result(engine="google"), result(engine="bing"))
            )
        )

        assert len(c.search("laptop")) == 1

    def test_the_result_limit_is_respected(self) -> None:
        many = payload(*[result(url=f"https://smartdoko.com/p/{i}") for i in range(50)])
        c = client(lambda request: httpx.Response(200, json=many))

        assert len(c.search("laptop", limit=5)) == 5

    def test_results_without_a_url_are_dropped(self) -> None:
        """Some engines return advisory rows that are not links."""
        c = client(
            lambda request: httpx.Response(200, json=payload({"title": "no link here"}, result()))
        )

        assert len(c.search("laptop")) == 1


class TestConfiguration:
    def test_an_html_response_names_the_actual_problem(self) -> None:
        """The single most common SearXNG setup mistake.

        JSON output is disabled by default and has to be enabled in
        settings.yml. Without a specific error, this surfaces as a confusing
        parse failure rather than a one-line fix.
        """
        c = client(
            lambda request: httpx.Response(
                200, text="<html><body>results</body></html>", headers={"content-type": "text/html"}
            )
        )

        with pytest.raises(SearxngNotConfiguredError) as excinfo:
            c.search("laptop")

        assert "json" in str(excinfo.value).lower()

    def test_configured_engines_are_passed_through(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json=payload())

        client(handler, engines=("google", "bing")).search("laptop")

        assert seen["params"]["engines"] == "google,bing"


class TestFailure:
    def test_an_unavailable_instance_yields_no_results(self) -> None:
        """Search is one lane of two. Losing it should cost breadth, not the
        whole scan -- the store adapters still have something to say."""
        c = client(lambda request: httpx.Response(503, text="unavailable"))

        assert c.search("laptop") == []

    def test_malformed_json_yields_no_results(self) -> None:
        c = client(
            lambda request: httpx.Response(
                200, text="{not json", headers={"content-type": "application/json"}
            )
        )

        assert c.search("laptop") == []

    def test_a_network_error_yields_no_results(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to host")

        assert client(handler).search("laptop") == []


class TestUnlinkableResults:
    """Seen live: 42 of 62 listings in one scan arrived as
    "http:///go/v1/AdSTt2zw..." -- an engine's redirect path with no host.

    Every one entered matching and the price statistics with an empty store
    name, and none could link to a seller -- the one thing every row must do.
    Which engine did it changed by the minute, so the guard sits at the
    boundary.
    """

    @pytest.mark.parametrize(
        "url",
        [
            "http:///go/v1/AdSTt2zwUyRHayfyIAELW4M3tXOHqvwUcD0vPMcZg2Tf",
            "/go/v1/AdSTt2zwUyRHayfyIAELW4M3",
            "https://",
            "javascript:void(0)",
            "ftp://smartdoko.com/file",
            "",
        ],
    )
    def test_a_result_with_no_usable_host_is_dropped(self, url: str) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload(result(url=url), result()))

        urls = [found.url for found in client(handler).search("dell vostro")]

        assert urls == ["https://smartdoko.com/product/1"]

    def test_a_non_string_url_is_dropped_rather_than_crashing(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload({"url": 42, "title": "x"}, result()))

        assert len(client(handler).search("dell vostro")) == 1

    def test_ordinary_store_urls_are_kept(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=payload(
                    result(url="https://www.daraz.com.np/products/dell-i123.html"),
                    result(url="http://neostore.com.np/p/1?ref=x"),
                ),
            )

        assert len(client(handler).search("dell vostro")) == 2


class TestEngineSelection:
    def test_no_engines_are_named_by_default(self) -> None:
        """The instance's configuration decides. A hardcoded list collapsed
        to Bing alone once Google, Brave and DuckDuckGo blocked the
        instance -- 10 results, one Nepali -- while the instance's own
        defaults returned 35, fifteen Nepali."""
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json=payload(result()))

        client(handler).search("laptop")

        assert "engines" not in seen["params"]
