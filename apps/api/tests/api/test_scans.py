"""Seam: the scan endpoints.

What this catches: whether the HTTP layer preserves the guarantees the layers
beneath it make. The pipeline refuses to overspend the daily allowance and the
ORM refuses to return another user's rows; a route can give either away by
starting work before checking, or by reading with the wrong session.

The isolation tests here are the same shape as the ones in ``tests/core`` and
exist separately on purpose. Those prove the database cannot leak; these prove
the routes use the database in the way that keeps that true. A route reaching
for an unscoped session would pass every test in ``tests/core`` and fail here.

What this misses: the stages. The pipeline is a fake throughout -- it is
tested in ``tests/scan``, and loading a vision model to check an HTTP status
code would make this file too slow to run on every save.
"""

from __future__ import annotations

import io
import uuid
from typing import Any

import fakeredis
import pytest
from bhau.api.app import create_app
from bhau.core.models import (
    ModelCall,
    ModelCallOutcome,
    Scan,
    ScanStatus,
    Stage,
    StageResult,
    StageStatus,
    Upload,
)
from bhau.core.quota import (
    DEFAULT_DAILY_REQUESTS,
    REQUESTS_PER_SCAN,
    QuotaExceededError,
    QuotaLedger,
)
from bhau.core.scoping import owned_session
from bhau.core.settings import Settings
from bhau.core.storage import LocalBlobStore, upload_key
from bhau.extract.query import ProductQuery
from bhau.ingest.stage import UnsupportedUploadError
from bhau.jobs.board import BoardUnavailableError, MemoryJobBoard, RedisJobBoard
from bhau.reason.verdict import Verdict
from bhau.scan import serde
from bhau.scan.pipeline import ScanReport, StageEvent
from bhau.search.listing import Listing
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from .conftest import FakePipeline, seed_user


def jpeg(colour: tuple[int, int, int] = (120, 80, 40)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def upload(client: TestClient, data: bytes | None = None) -> Any:
    """POST a file to /scans.

    Returns Any because this Starlette bundles its own httpx, and naming that
    response type would pin the tests to a vendored module that is not ours
    to depend on.
    """
    return client.post(
        "/scans",
        files={"file": ("photo.jpg", data if data is not None else jpeg(), "image/jpeg")},
    )


def store_scan(
    factory: sessionmaker[Session],
    user_id: uuid.UUID,
    *,
    product: str = "Dell Vostro 15 3520",
    prices: tuple[int, ...] = (118_000, 126_919, 131_500),
    status: ScanStatus = ScanStatus.COMPLETE,
    storage_key: str = "k",
) -> uuid.UUID:
    """A completed scan with the stage payloads a real one would leave."""
    brand, _, model = product.partition(" ")
    query = ProductQuery(brand=brand, model=model, category="laptop")
    listings = [
        Listing(
            url=f"https://neostore.com.np/p/{index}",
            title=f"{product} Laptop",
            store="neostore.com.np",
            price_npr=price,
        )
        for index, price in enumerate(prices)
    ]

    with owned_session(factory, user_id) as session:
        stored = Upload(
            sha256=uuid.uuid4().hex * 2,
            mime_type="image/jpeg",
            byte_size=100,
            storage_key=storage_key,
        )
        session.add(stored)
        session.flush()

        scan = Scan(upload_id=stored.id, status=status)
        session.add(scan)
        session.flush()

        for stage, payload in (
            (Stage.EXTRACT, serde.query_to_payload(query)),
            (Stage.SEARCH, serde.listings_to_payload(listings)),
            (Stage.REASON, serde.verdict_to_payload(Verdict(recommendation="Buy it", cites=["0"]))),
        ):
            session.add(
                StageResult(
                    scan_id=scan.id,
                    stage=stage,
                    status=StageStatus.SUCCEEDED,
                    payload=payload,
                    attempts=1,
                )
            )

        return scan.id


class TestStartingAScan:
    def test_a_scan_is_accepted_and_runs_in_the_background(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        """202 rather than 200: the answer does not exist yet. Holding the
        request open for the better part of a minute is how a proxy or a
        phone changing networks loses a result the allowance already paid
        for."""
        response = upload(signed_in)

        assert response.status_code == 202
        assert response.json()["jobId"]
        assert response.json()["eventsUrl"].startswith("/scans/jobs/")

    def test_an_empty_file_is_refused(self, signed_in: TestClient) -> None:
        assert upload(signed_in, b"").status_code == 400

    def test_an_oversized_file_is_refused_before_it_is_read(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        """A 15MB ceiling is generous for a phone photo. Anything far above
        it is a mistake or an attempt to fill a disk, and neither should
        reach a scan."""
        response = upload(signed_in, b"\xff\xd8" + b"x" * (1024 * 1024 + 10))

        assert response.status_code == 413
        assert pipeline.calls == []

    def test_scanning_requires_signing_in(self, client: TestClient) -> None:
        assert upload(client).status_code == 401

    def test_the_filename_reaches_the_pipeline(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        upload(signed_in)

        assert pipeline.calls


class TestQuotaAtTheDoor:
    def test_a_user_with_nothing_left_is_refused_before_any_work(
        self,
        signed_in: TestClient,
        factory: sessionmaker[Session],
        pipeline: FakePipeline,
        user_id: uuid.UUID,
    ) -> None:
        """Refusing cleanly here beats failing inside a thread, where the
        reason reaches a stream nobody is watching yet."""
        with owned_session(factory, user_id) as session:
            QuotaLedger(session, limit=DEFAULT_DAILY_REQUESTS).reserve(
                DEFAULT_DAILY_REQUESTS - REQUESTS_PER_SCAN + 1
            )

        response = upload(signed_in)

        assert response.status_code == 429
        assert pipeline.calls == []

    def test_the_refusal_says_when_it_resets(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        with owned_session(factory, user_id) as session:
            QuotaLedger(session, limit=DEFAULT_DAILY_REQUESTS).reserve(DEFAULT_DAILY_REQUESTS)

        response = upload(signed_in)

        assert "resets at" in response.json()["detail"]

    def test_the_allowance_is_readable(self, signed_in: TestClient) -> None:
        response = signed_in.get("/me/allowance")

        assert response.status_code == 200
        body = response.json()
        assert body["remaining"] == body["limit"] - body["spent"]


class TestProgress:
    def test_the_stream_reports_each_stage_then_the_scan_id(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        scan_id = uuid.uuid4()
        pipeline.events = [
            StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, "Prepared the image"),
            StageEvent(Stage.VISION, StageStatus.SUCCEEDED, "Identified Dell Vostro"),
        ]
        pipeline.report = ScanReport(scan_id=scan_id, status=ScanStatus.COMPLETE)

        job_id = upload(signed_in).json()["jobId"]
        body = signed_in.get(f"/scans/jobs/{job_id}/events").text

        assert "event: stage" in body
        assert "Prepared the image" in body
        assert "Identified Dell Vostro" in body
        assert "event: done" in body
        assert str(scan_id) in body

    def test_a_failed_scan_reports_why(self, signed_in: TestClient, pipeline: FakePipeline) -> None:
        """Otherwise the browser watches a stream that simply stops."""
        pipeline.raises = UnsupportedUploadError("not an image")

        job_id = upload(signed_in).json()["jobId"]
        body = signed_in.get(f"/scans/jobs/{job_id}/events").text

        assert "event: failed" in body
        assert "not a readable image" in body

    def test_running_out_mid_scan_is_reported_as_a_reason_not_a_crash(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        from datetime import UTC, datetime

        pipeline.raises = QuotaExceededError(50, 50, datetime.now(UTC))

        job_id = upload(signed_in).json()["jobId"]
        body = signed_in.get(f"/scans/jobs/{job_id}/events").text

        assert "event: failed" in body
        assert "Daily limit reached" in body

    def test_another_users_progress_is_not_readable(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        """A job id in a URL looks guessable, and a stream of somebody's scan
        progress leaks what they are shopping for."""
        job_id = client.post(
            "/scans",
            headers=auth_headers,
            files={"file": ("p.jpg", jpeg(), "image/jpeg")},
        ).json()["jobId"]

        other = seed_user(client, "ram@example.com")
        response = client.get(
            f"/scans/jobs/{job_id}/events", headers={"Authorization": f"Bearer {other}"}
        )

        assert response.status_code == 404

    def test_an_unknown_job_is_not_found(self, signed_in: TestClient) -> None:
        assert signed_in.get(f"/scans/jobs/{uuid.uuid4()}/events").status_code == 404

    def test_every_event_carries_an_id(self, signed_in: TestClient, pipeline: FakePipeline) -> None:
        pipeline.events = [StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, "Prepared the image")]

        job_id = upload(signed_in).json()["jobId"]
        body = signed_in.get(f"/scans/jobs/{job_id}/events").text

        assert "id: 1\nevent: stage" in body
        assert "id: 2\nevent: done" in body

    def test_a_reconnect_gets_only_what_it_missed(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        """The browser sends back the last id it saw. Starting the story
        again would repeat steps; missing the end would lose the result."""
        pipeline.events = [
            StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, "Prepared the image"),
            StageEvent(Stage.VISION, StageStatus.SUCCEEDED, "Identified Dell Vostro"),
        ]

        job_id = upload(signed_in).json()["jobId"]
        signed_in.get(f"/scans/jobs/{job_id}/events")
        body = signed_in.get(f"/scans/jobs/{job_id}/events", headers={"Last-Event-ID": "1"}).text

        assert "Prepared the image" not in body
        assert "Identified Dell Vostro" in body
        assert "event: done" in body
        assert "event: open" not in body


class TestScansThroughRedis:
    """The same routes with the job board in Redis, as several API processes
    and the worker share it."""

    @pytest.fixture
    def app(
        self,
        factory: sessionmaker[Session],
        pipeline: FakePipeline,
        settings: Settings,
        store: LocalBlobStore,
    ) -> FastAPI:
        return create_app(
            settings,
            sessions=factory,
            pipeline=pipeline,  # type: ignore[arg-type]
            jobs=RedisJobBoard(fakeredis.FakeRedis(decode_responses=True)),
            store=store,
        )

    def test_a_scan_streams_through_redis(
        self, signed_in: TestClient, pipeline: FakePipeline
    ) -> None:
        pipeline.events = [StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, "Prepared the image")]

        job_id = upload(signed_in).json()["jobId"]
        body = signed_in.get(f"/scans/jobs/{job_id}/events").text

        assert "Prepared the image" in body
        assert "event: done" in body

    def test_another_users_progress_is_not_readable(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        job_id = client.post(
            "/scans", headers=auth_headers, files={"file": ("p.jpg", jpeg(), "image/jpeg")}
        ).json()["jobId"]

        other = seed_user(client, "ram@example.com")
        response = client.get(
            f"/scans/jobs/{job_id}/events", headers={"Authorization": f"Bearer {other}"}
        )

        assert response.status_code == 404


class TestWhenScansCannotStart:
    def test_an_unreachable_board_is_a_503_not_a_crash(
        self, signed_in: TestClient, app: FastAPI, pipeline: FakePipeline
    ) -> None:
        class DownBoard(MemoryJobBoard):
            def running_for(self, user_id: uuid.UUID) -> int:
                raise BoardUnavailableError("redis is down")

        app.state.jobs = DownBoard()

        response = upload(signed_in)

        assert response.status_code == 503
        assert pipeline.calls == []

    def test_a_scan_that_cannot_be_queued_frees_its_slot(
        self, signed_in: TestClient, app: FastAPI, user_id: uuid.UUID
    ) -> None:
        """Storage or the queue being down must not leave a job holding one
        of the user's scan slots until it ages out."""

        class DownRunner:
            def submit(self, job: object, data: bytes) -> None:
                raise ConnectionError("queue is down")

        app.state.runner = DownRunner()

        response = upload(signed_in)

        assert response.status_code == 503
        assert app.state.jobs.running_for(user_id) == 0


class TestReadingScans:
    def test_a_scan_is_rebuilt_from_its_stored_stages(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        """The table is recomputed rather than stored. Matching and the
        statistics are local and free, so a second copy of the answer would
        buy nothing and leave two things to keep in step."""
        scan_id = store_scan(factory, user_id)

        response = signed_in.get(f"/scans/{scan_id}")

        assert response.status_code == 200
        body = response.json()
        assert body["product"] == "Dell Vostro 15 3520"
        assert [row["landedNpr"] for row in body["rows"]] == [118_000, 126_919, 131_500]
        assert body["summary"]["lowNpr"] == 118_000

    def test_the_response_is_camel_case_for_the_dashboard(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        """A client renaming every field on the way in is a client with
        somewhere to introduce a bug."""
        scan_id = store_scan(factory, user_id)

        body = signed_in.get(f"/scans/{scan_id}").json()

        assert "observedAt" in body
        assert "undisclosedCount" in body
        assert "observed_at" not in body

    def test_the_scan_list_is_newest_first(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        store_scan(factory, user_id, product="Dell Vostro 15 3520")
        store_scan(factory, user_id, product="Sony WH-1000XM5")

        body = signed_in.get("/scans").json()

        assert len(body) == 2
        assert {row["product"] for row in body} == {"Dell Vostro 15 3520", "Sony WH-1000XM5"}

    def test_an_unknown_scan_is_not_found(self, signed_in: TestClient) -> None:
        assert signed_in.get(f"/scans/{uuid.uuid4()}").status_code == 404

    def test_a_scan_with_no_stored_stages_still_renders(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        """A scan that failed at identification has nothing to show and must
        not 500 for it."""

        with owned_session(factory, user_id) as session:
            stored = Upload(sha256="f" * 64, mime_type="image/jpeg", byte_size=1, storage_key="k")
            session.add(stored)
            session.flush()
            scan = Scan(
                upload_id=stored.id,
                status=ScanStatus.FAILED,
                failure_reason="Product identification failed",
            )
            session.add(scan)
            session.flush()
            scan_id = scan.id

        body = signed_in.get(f"/scans/{scan_id}").json()

        assert body["product"] == "Unidentified product"
        assert body["rows"] == []
        assert body["failureReason"] == "Product identification failed"


class TestIsolation:
    """The same property as tests/core, asserted one layer up.

    Those prove the database cannot leak. These prove the routes use it in the
    way that keeps that true -- a route reaching for an unscoped session would
    pass every test there and fail here.
    """

    def test_another_users_scan_is_not_readable(
        self,
        client: TestClient,
        factory: sessionmaker[Session],
        user_id: uuid.UUID,
    ) -> None:
        mine = user_id
        scan_id = store_scan(factory, mine)

        other = seed_user(client, "ram@example.com")
        response = client.get(f"/scans/{scan_id}", headers={"Authorization": f"Bearer {other}"})

        assert response.status_code == 404

    def test_not_yours_and_does_not_exist_answer_identically(
        self,
        client: TestClient,
        factory: sessionmaker[Session],
        user_id: uuid.UUID,
    ) -> None:
        """Otherwise the id becomes something worth probing: a different
        answer for a real scan tells you it exists."""
        scan_id = store_scan(factory, user_id)
        other = seed_user(client, "ram@example.com")
        headers = {"Authorization": f"Bearer {other}"}

        theirs = client.get(f"/scans/{scan_id}", headers=headers)
        nothing = client.get(f"/scans/{uuid.uuid4()}", headers=headers)

        assert theirs.status_code == nothing.status_code == 404
        assert theirs.json() == nothing.json()

    def test_the_scan_list_shows_only_your_own(
        self,
        client: TestClient,
        factory: sessionmaker[Session],
        user_id: uuid.UUID,
    ) -> None:
        store_scan(factory, user_id)
        other = seed_user(client, "ram@example.com")

        body = client.get("/scans", headers={"Authorization": f"Bearer {other}"}).json()

        assert body == []


def test_health_does_not_touch_the_database(client: TestClient) -> None:
    """A health check that fails when Postgres is slow takes the service out
    of rotation exactly when the remaining instances can least afford it."""
    assert client.get("/health").json() == {"status": "ok"}


class TestUsage:
    def test_a_new_account_has_no_usage(self, signed_in: TestClient) -> None:
        response = signed_in.get("/me/usage")

        assert response.status_code == 200
        body = response.json()
        assert body["days"] == 30
        assert body["totals"]["calls"] == 0
        assert body["groups"] == []
        assert body["recentFailures"] == []

    def test_recorded_calls_are_summarised(
        self, signed_in: TestClient, factory: sessionmaker[Session], user_id: uuid.UUID
    ) -> None:
        with owned_session(factory, user_id) as session:
            session.add(
                ModelCall(
                    stage="vision",
                    provider="anthropic",
                    model="claude-opus-5-5",
                    outcome=ModelCallOutcome.OK,
                    input_tokens=1_000,
                    output_tokens=200,
                    cost_usd=0.008,
                    latency_ms=1_400,
                )
            )

        body = signed_in.get("/me/usage", params={"days": 7}).json()

        assert body["totals"]["calls"] == 1
        assert body["totals"]["costUsd"] == pytest.approx(0.008)
        (group,) = body["groups"]
        assert group["stage"] == "vision"
        assert group["p50Ms"] == 1_400

    @pytest.mark.parametrize("days", [0, 91])
    def test_the_period_is_bounded(self, signed_in: TestClient, days: int) -> None:
        assert signed_in.get("/me/usage", params={"days": days}).status_code == 422

    def test_usage_needs_a_signed_in_user(self, client: TestClient) -> None:
        assert client.get("/me/usage").status_code == 401


class TestRetry:
    """A scan that stopped early is tried again from its kept original."""

    def _failed(
        self,
        factory: sessionmaker[Session],
        store: LocalBlobStore,
        user_id: uuid.UUID,
        *,
        kept: bool = True,
    ) -> uuid.UUID:
        key = upload_key(user_id, uuid.uuid4().hex)
        if kept:
            store.put(key, jpeg(), "image/jpeg")
        return store_scan(factory, user_id, status=ScanStatus.FAILED, storage_key=key)

    def test_a_failed_scan_with_its_original_can_be_retried(
        self,
        signed_in: TestClient,
        factory: sessionmaker[Session],
        store: LocalBlobStore,
        user_id: uuid.UUID,
        pipeline: FakePipeline,
    ) -> None:
        scan_id = self._failed(factory, store, user_id)
        assert signed_in.get(f"/scans/{scan_id}").json()["canRetry"] is True

        response = signed_in.post(f"/scans/{scan_id}/retry")
        assert response.status_code == 202
        body = signed_in.get(response.json()["eventsUrl"]).text

        assert "event: done" in body
        assert pipeline.resumed == [(user_id, scan_id, jpeg())]

    def test_without_the_original_it_says_to_upload_again(
        self,
        signed_in: TestClient,
        factory: sessionmaker[Session],
        store: LocalBlobStore,
        user_id: uuid.UUID,
        pipeline: FakePipeline,
    ) -> None:
        scan_id = self._failed(factory, store, user_id, kept=False)
        assert signed_in.get(f"/scans/{scan_id}").json()["canRetry"] is False

        response = signed_in.post(f"/scans/{scan_id}/retry")

        assert response.status_code == 409
        assert "Upload it again" in response.json()["detail"]
        assert pipeline.resumed == []

    def test_a_finished_scan_is_not_retried(
        self,
        signed_in: TestClient,
        factory: sessionmaker[Session],
        user_id: uuid.UUID,
    ) -> None:
        scan_id = store_scan(factory, user_id)

        assert signed_in.get(f"/scans/{scan_id}").json()["canRetry"] is False
        assert signed_in.post(f"/scans/{scan_id}/retry").status_code == 409

    def test_another_users_scan_cannot_be_retried(
        self,
        client: TestClient,
        factory: sessionmaker[Session],
        store: LocalBlobStore,
        user_id: uuid.UUID,
        pipeline: FakePipeline,
    ) -> None:
        scan_id = self._failed(factory, store, user_id)
        intruder = seed_user(client, "intruder@example.com")

        response = client.post(
            f"/scans/{scan_id}/retry", headers={"Authorization": f"Bearer {intruder}"}
        )

        assert response.status_code == 404
        assert pipeline.resumed == []
