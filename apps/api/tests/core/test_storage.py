"""Keeping original uploads."""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Any

import pytest
from bhau.core.settings import Settings
from bhau.core.storage import (
    BlobNotFoundError,
    LocalBlobStore,
    S3BlobStore,
    StorageError,
    build_blob_store,
    upload_key,
)
from minio.error import S3Error


class TestLocal:
    def test_what_is_put_can_be_read_back(self, tmp_path: Path) -> None:
        store = LocalBlobStore(tmp_path)
        store.put("uploads/u/abc", b"photo", "image/jpeg")

        assert store.exists("uploads/u/abc")
        assert store.get("uploads/u/abc") == b"photo"

    def test_a_missing_key_is_reported_as_missing(self, tmp_path: Path) -> None:
        store = LocalBlobStore(tmp_path)
        assert not store.exists("uploads/u/none")
        with pytest.raises(BlobNotFoundError):
            store.get("uploads/u/none")

    def test_no_partial_file_is_left_behind(self, tmp_path: Path) -> None:
        LocalBlobStore(tmp_path).put("uploads/u/abc", b"photo", "image/jpeg")
        assert [p.name for p in (tmp_path / "uploads" / "u").iterdir()] == ["abc"]

    @pytest.mark.parametrize("key", ["../escape", "uploads/../../escape", "/absolute", ""])
    def test_a_key_that_could_leave_the_directory_is_refused(
        self, tmp_path: Path, key: str
    ) -> None:
        with pytest.raises(ValueError, match="unsafe"):
            LocalBlobStore(tmp_path).put(key, b"x", "image/jpeg")


def test_keys_are_per_user() -> None:
    alice, bob = uuid.uuid4(), uuid.uuid4()
    assert upload_key(alice, "abc") != upload_key(bob, "abc")
    assert upload_key(alice, "abc") == f"uploads/{alice}/abc"


def s3_error(code: str) -> S3Error:
    return S3Error(None, code, "message", "resource", "request", "host")  # type: ignore[arg-type]


class FakeMinio:
    """Enough of the MinIO client to test the store against."""

    def __init__(self, *, fail_with: str | None = None) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.buckets: set[str] = set()
        self.bucket_checks = 0
        self.fail_with = fail_with

    def bucket_exists(self, bucket: str) -> bool:
        self.bucket_checks += 1
        return bucket in self.buckets

    def make_bucket(self, bucket: str) -> None:
        self.buckets.add(bucket)

    def put_object(
        self, bucket: str, key: str, data: io.BytesIO, length: int, content_type: str
    ) -> None:
        if self.fail_with:
            raise s3_error(self.fail_with)
        self.objects[key] = (data.read(length), content_type)

    def get_object(self, bucket: str, key: str) -> Any:
        if self.fail_with:
            raise s3_error(self.fail_with)
        if key not in self.objects:
            raise s3_error("NoSuchKey")
        return Response(self.objects[key][0])

    def stat_object(self, bucket: str, key: str) -> None:
        if key not in self.objects:
            raise s3_error("NoSuchKey")


class Response:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.released = False

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        return None

    def release_conn(self) -> None:
        self.released = True


class TestS3:
    def test_the_bucket_is_created_once_on_first_use(self) -> None:
        client = FakeMinio()
        store = S3BlobStore(client, "uploads")  # type: ignore[arg-type]

        store.put("a", b"1", "image/jpeg")
        store.put("b", b"2", "image/jpeg")

        assert client.buckets == {"uploads"}
        assert client.bucket_checks == 1

    def test_round_trip_keeps_the_content_type(self) -> None:
        client = FakeMinio()
        store = S3BlobStore(client, "uploads")  # type: ignore[arg-type]
        store.put("uploads/u/abc", b"%PDF", "application/pdf")

        assert store.get("uploads/u/abc") == b"%PDF"
        assert client.objects["uploads/u/abc"][1] == "application/pdf"
        assert store.exists("uploads/u/abc")
        assert not store.exists("uploads/u/other")

    def test_a_missing_object_is_reported_as_missing(self) -> None:
        store = S3BlobStore(FakeMinio(), "uploads")  # type: ignore[arg-type]
        with pytest.raises(BlobNotFoundError):
            store.get("uploads/u/none")

    def test_any_other_failure_is_a_storage_error(self) -> None:
        store = S3BlobStore(FakeMinio(fail_with="AccessDenied"), "uploads")  # type: ignore[arg-type]
        with pytest.raises(StorageError, match="AccessDenied"):
            store.put("uploads/u/abc", b"x", "image/jpeg")


class TestChoosingAStore:
    def test_local_is_a_directory(self, tmp_path: Path) -> None:
        settings = Settings(
            database_url="sqlite://", storage_backend="local", storage_dir=str(tmp_path)
        )
        assert isinstance(build_blob_store(settings), LocalBlobStore)

    def test_s3_is_minio(self) -> None:
        settings = Settings(
            database_url="sqlite://",
            storage_backend="s3",
            s3_access_key="key",
            s3_secret_key="secret",
        )
        assert isinstance(build_blob_store(settings), S3BlobStore)

    def test_empty_keeps_nothing(self) -> None:
        assert build_blob_store(Settings(database_url="sqlite://", storage_backend="")) is None
