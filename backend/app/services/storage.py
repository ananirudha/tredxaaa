"""Private document storage.

Files are never reachable through a public URL. Downloads go through a short-lived signed link:
a presigned URL for S3-compatible storage, or a signed token served by this API for local storage.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.core.config import get_settings


class StorageError(Exception):
    pass


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str) -> bytes: ...

    def download_url(self, key: str, filename: str, content_type: str, seconds: int) -> str | None:
        """A presigned URL, or None when the API must serve the file itself."""
        ...


def content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "").replace("\\", "") or "document"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


class LocalStorage:
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StorageError("Invalid storage key.")
        return path

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise StorageError("File is missing from storage.") from exc

    def download_url(self, key: str, filename: str, content_type: str, seconds: int) -> str | None:
        return None


class S3Storage:
    def __init__(self) -> None:
        import boto3

        s = get_settings()
        if not (s.storage_bucket and s.storage_access_key and s.storage_secret_key):
            raise RuntimeError(
                "STORAGE_BUCKET, STORAGE_ACCESS_KEY and STORAGE_SECRET_KEY are required for s3."
            )
        self.bucket = s.storage_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=s.storage_endpoint or None,
            aws_access_key_id=s.storage_access_key,
            aws_secret_access_key=s.storage_secret_key,
            region_name=s.storage_region or None,
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        # Encryption at rest is the bucket's default encryption setting (see README).
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:  # noqa: BLE001 - boto raises many types
            raise StorageError("File is missing from storage.") from exc

    def download_url(self, key: str, filename: str, content_type: str, seconds: int) -> str | None:
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": content_disposition(filename),
                "ResponseContentType": content_type,
            },
            ExpiresIn=seconds,
        )


@lru_cache
def get_storage() -> Storage:
    settings = get_settings()
    if settings.storage_backend == "s3":
        return S3Storage()
    if settings.is_production:
        raise RuntimeError(
            "Local file storage is for development only. Set STORAGE_BACKEND=s3 in production."
        )
    return LocalStorage(settings.storage_local_path)
