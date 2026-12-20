"""File storage for uploads: local disk in development and tests, an S3-compatible private
bucket in production (Render's disk is wiped on every deploy).

Keys are relative, slash-separated paths such as photos/<hex>.png or
applications/<application_id>/<kind>-<hex>.pdf. Files are only ever served through the API.
"""

from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Protocol

import anyio
import anyio.to_thread

from app.config import Settings, get_settings

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client


class StorageError(Exception):
    pass


class StorageNotFound(StorageError):
    pass


class Storage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...


def check_key(key: str) -> str:
    """A relative path without '..', backslashes or empty parts."""
    path = PurePosixPath(key)
    if (
        not key
        or "\\" in key
        or "\x00" in key
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in key.split("/"))
    ):
        raise StorageError("invalid storage key")
    return key


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        check_key(key)
        root = self.root.resolve()
        path = (root / key).resolve()
        if not path.is_relative_to(root) or path == root:
            raise StorageError("storage key resolves outside the upload folder")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = anyio.Path(self._path(key))
        await path.parent.mkdir(parents=True, exist_ok=True)
        await path.write_bytes(data)

    async def get(self, key: str) -> bytes:
        path = anyio.Path(self._path(key))
        if not await path.is_file():
            raise StorageNotFound(key)
        return await path.read_bytes()

    async def delete(self, key: str) -> None:
        await anyio.Path(self._path(key)).unlink(missing_ok=True)


class S3Storage:
    """boto3 is synchronous, so every call runs in a worker thread."""

    def __init__(self, client: "S3Client | Any", bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        check_key(key)
        await anyio.to_thread.run_sync(
            lambda: self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
            )
        )

    async def get(self, key: str) -> bytes:
        check_key(key)

        def read() -> bytes:
            try:
                response = self.client.get_object(Bucket=self.bucket, Key=key)
            except Exception as exc:
                code = getattr(exc, "response", {}).get("Error", {}).get("Code")
                if code in ("NoSuchKey", "404", "NotFound"):
                    raise StorageNotFound(key) from exc
                raise
            body: bytes = response["Body"].read()
            return body

        return await anyio.to_thread.run_sync(read)

    async def delete(self, key: str) -> None:
        check_key(key)
        await anyio.to_thread.run_sync(
            lambda: self.client.delete_object(Bucket=self.bucket, Key=key)
        )


def build_storage(settings: Settings) -> Storage:
    if settings.STORAGE_BACKEND == "s3":
        import boto3
        from botocore.config import Config

        secret = settings.S3_SECRET_ACCESS_KEY
        client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            region_name=settings.S3_REGION or None,
            # Supabase Storage (and most non-AWS S3 APIs) only accept path-style URLs.
            config=Config(s3={"addressing_style": "path"}) if settings.S3_ENDPOINT_URL else None,
        )
        return S3Storage(client, settings.S3_BUCKET or "")
    return LocalStorage(settings.UPLOAD_DIR)


@lru_cache
def get_storage() -> Storage:
    return build_storage(get_settings())
