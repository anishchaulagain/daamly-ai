"""Fixtures for the HTTP layer.

The app is built with an in-memory database and a fake pipeline. Nothing here
loads a model, reaches a network, or needs a container -- these tests are
about the request and the response, and anything slower than that stops being
run on every save.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from bhau.api.app import create_app
from bhau.core.models import ScanStatus
from bhau.core.scoping import owned_session, unscoped_session
from bhau.core.settings import Settings
from bhau.core.storage import LocalBlobStore
from bhau.extract.query import ProductQuery
from bhau.jobs.board import MemoryJobBoard
from bhau.reason.verdict import Verdict
from bhau.scan.pipeline import ScanReport, StageEvent
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker


class FakePipeline:
    """Stands in for the real scan.

    Records what it was asked to do and reports whatever it was told to, so a
    route test can exercise a cached scan, a quota refusal or an unreadable
    file without any of the seven stages existing.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, int]] = []
        self.resumed: list[tuple[uuid.UUID, uuid.UUID, bytes]] = []
        self.raises: Exception | None = None
        self.report: ScanReport | None = None
        self.events: list[StageEvent] = []

    def run(
        self,
        user_id: uuid.UUID,
        data: bytes,
        filename: str | None = None,
        on_progress: object = None,
    ) -> ScanReport:
        self.calls.append((user_id, len(data)))

        if self.raises is not None:
            raise self.raises

        if callable(on_progress):
            for event in self.events:
                on_progress(event)

        return self.report or ScanReport(
            scan_id=uuid.uuid4(),
            status=ScanStatus.COMPLETE,
            query=ProductQuery(brand="Dell", model="Vostro 15 3520"),
            verdict=Verdict(),
        )

    def resume(
        self,
        user_id: uuid.UUID,
        scan_id: uuid.UUID,
        data: bytes,
        on_progress: object = None,
    ) -> ScanReport:
        self.resumed.append((user_id, scan_id, data))
        if self.raises is not None:
            raise self.raises
        return self.report or ScanReport(scan_id=scan_id, status=ScanStatus.COMPLETE)


@pytest.fixture
def pipeline() -> FakePipeline:
    return FakePipeline()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="sqlite://",
        max_upload_bytes=1024 * 1024,
    )


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path / "uploads")


@pytest.fixture
def app(
    factory: sessionmaker[Session],
    pipeline: FakePipeline,
    settings: Settings,
    store: LocalBlobStore,
) -> FastAPI:
    return create_app(
        settings,
        sessions=factory,
        pipeline=pipeline,  # type: ignore[arg-type]
        jobs=MemoryJobBoard(),
        store=store,
    )


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as started:
        yield started


@pytest.fixture
def credentials() -> dict[str, str]:
    return {"email": "sita@example.com", "password": "a long enough password"}


@pytest.fixture
def token(client: TestClient, credentials: dict[str, str]) -> str:
    response = client.post("/auth/register", json=credentials)
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


@pytest.fixture
def user_id(client: TestClient, token: str) -> uuid.UUID:
    """Whose account the signed-in fixtures belong to."""
    return user_of(client, token)


@pytest.fixture
def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def signed_in(client: TestClient, auth_headers: dict[str, str]) -> TestClient:
    client.headers.update(auth_headers)
    return client


def user_of(client: TestClient, token: str) -> uuid.UUID:
    """The account a token belongs to, read back out of the database."""
    from bhau.core.auth import hash_token
    from bhau.core.models import ApiSession
    from sqlalchemy import select

    factory = client.app.state.sessions  # type: ignore[attr-defined]

    with unscoped_session(factory) as session:
        row = session.execute(
            select(ApiSession).where(ApiSession.token_hash == hash_token(token))
        ).scalar_one()
        return row.user_id


def seed_user(client: TestClient, email: str) -> str:
    """Register a second account and return its token."""
    response = client.post(
        "/auth/register", json={"email": email, "password": "another long password"}
    )
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


__all__ = ["FakePipeline", "owned_session", "seed_user", "user_of"]
