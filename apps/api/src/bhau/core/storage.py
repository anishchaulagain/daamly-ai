"""Where original uploads are kept.

The database records an upload's ``storage_key`` and never its bytes. The
bytes live here, so a scan that stopped early can be retried without asking
for the file again, and a real upload can become an eval case.

Two backends: MinIO (or any S3 API) for anything deployed, and a directory
for development without Docker. ``BHAU_STORAGE_BACKEND`` chooses; empty
keeps nothing, which is how this ran before uploads were stored.
"""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path
from typing import Protocol

from minio import Minio
from minio.error import S3Error

from .settings import Settings

logger = logging.getLogger(__name__)

# Keys are built here from ids and hashes, never from a filename, but are
# still checked: a key that could climb out of the storage directory is a
# bug worth failing loudly on.
_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.-]*$")


class BlobNotFoundError(LookupError):
    """Nothing is stored under that key."""


class StorageError(RuntimeError):
    """The store could not be reached or refused the operation."""


class BlobStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes:
        """Raises BlobNotFoundError or StorageError."""
        ...

    def exists(self, key: str) -> bool: ...


def upload_key(user_id: object, sha256: str) -> str:
    """Per user, so one account's files can be removed without touching
    another's -- even when both uploaded the same photo."""
    return f"uploads/{user_id}/{sha256}"


def _checked(key: str) -> str:
    if not _SAFE_KEY.match(key) or ".." in key.split("/"):
        raise ValueError(f"unsafe storage key: {key!r}")
    return key


class LocalBlobStore:
    """Files under a directory. For development, not for a deployment: the
    files sit beside the code and are lost with the machine."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, key: str) -> Path:
        return self._root / _checked(key)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and renamed, so a crash mid-write never
        # leaves half a file under the real key.
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(data)
        partial.replace(path)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise BlobNotFoundError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()


class S3BlobStore:
    """MinIO, or anything else that speaks the S3 API."""

    def __init__(self, client: Minio, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        # Created on first use rather than at startup, so the API starts
        # even while MinIO is still coming up; only storing waits for it.
        if self._bucket_ready:
            return
        if not self._client.bucket_exists(self._bucket):
            self._client.make_bucket(self._bucket)
            logger.info("created storage bucket %s", self._bucket)
        self._bucket_ready = True

    def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            self._ensure_bucket()
            self._client.put_object(
                self._bucket,
                _checked(key),
                io.BytesIO(data),
                length=len(data),
                content_type=content_type,
            )
        except (S3Error, OSError) as exc:
            raise StorageError(f"could not store {key}: {exc}") from exc

    def get(self, key: str) -> bytes:
        try:
            self._ensure_bucket()
            response = self._client.get_object(self._bucket, _checked(key))
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchObject"}:
                raise BlobNotFoundError(key) from exc
            raise StorageError(f"could not read {key}: {exc}") from exc
        except OSError as exc:
            raise StorageError(f"could not read {key}: {exc}") from exc

        try:
            return bytes(response.read())
        finally:
            response.close()
            response.release_conn()

    def exists(self, key: str) -> bool:
        try:
            self._ensure_bucket()
            self._client.stat_object(self._bucket, _checked(key))
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchObject"}:
                return False
            raise StorageError(f"could not check {key}: {exc}") from exc
        except OSError as exc:
            raise StorageError(f"could not check {key}: {exc}") from exc
        return True


def build_blob_store(settings: Settings) -> BlobStore | None:
    """The configured store, or ``None`` to keep nothing."""
    backend = settings.storage_backend
    if backend == "local":
        return LocalBlobStore(Path(settings.storage_dir))
    if backend == "s3":
        client = Minio(
            settings.s3_endpoint,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            secure=settings.s3_secure,
            region=settings.s3_region or None,
        )
        return S3BlobStore(client, settings.s3_bucket)
    return None
