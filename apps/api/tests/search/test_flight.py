"""Reading JSON out of a Next.js flight payload."""

from __future__ import annotations

import json

from bhau.search.flight import find_objects, flight_payload


def page(*chunks: str) -> str:
    scripts = "".join(
        f"<script>self.__next_f.push([1,{json.dumps(chunk)}])</script>" for chunk in chunks
    )
    return f"<html><body>{scripts}</body></html>"


class TestPayload:
    def test_chunks_are_joined_in_order(self) -> None:
        assert flight_payload(page("ab", "cd")) == "abcd"

    def test_escapes_are_decoded(self) -> None:
        assert flight_payload(page('say "hi"\n')) == 'say "hi"\n'

    def test_a_page_without_a_payload_has_an_empty_one(self) -> None:
        assert flight_payload("<html><body><p>hi</p></body></html>") == ""


class TestFindingObjects:
    def test_an_object_split_across_chunks_is_found(self) -> None:
        payload = flight_payload(page('1:[{"id":1,"na', 'me":"Vivobook"}]'))

        found = list(find_objects(payload, '{"id":', lambda o: "name" in o))

        assert found == [{"id": 1, "name": "Vivobook"}]

    def test_nested_objects_are_found_too(self) -> None:
        payload = '{"id":1,"items":[{"id":2,"name":"inner"}]}'

        found = list(find_objects(payload, '{"id":', lambda o: o.get("name") == "inner"))

        assert found == [{"id": 2, "name": "inner"}]

    def test_text_that_only_looks_like_an_object_is_skipped(self) -> None:
        payload = '{"id": broken {"id":3,"name":"ok"}'

        found = list(find_objects(payload, '{"id":', lambda o: True))

        assert found == [{"id": 3, "name": "ok"}]
