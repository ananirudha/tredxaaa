from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.services.storage import (
    LocalStorage,
    S3Storage,
    StorageError,
    StorageNotFound,
    build_storage,
    check_key,
)


async def test_local_storage_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    await storage.put("applications/abc/licence-1.pdf", b"%PDF-1.7", "application/pdf")
    assert (tmp_path / "applications" / "abc" / "licence-1.pdf").read_bytes() == b"%PDF-1.7"
    assert await storage.get("applications/abc/licence-1.pdf") == b"%PDF-1.7"
    await storage.delete("applications/abc/licence-1.pdf")
    await storage.delete("applications/abc/licence-1.pdf")  # deleting twice is fine
    with pytest.raises(StorageNotFound):
        await storage.get("applications/abc/licence-1.pdf")


@pytest.mark.parametrize(
    "key",
    ["", "../secret", "photos/../../etc/passwd", "/etc/passwd", "a//b", "a\\b", "./a", "a/."],
)
async def test_keys_outside_the_folder_are_rejected(tmp_path: Path, key: str) -> None:
    storage = LocalStorage(tmp_path / "uploads")
    with pytest.raises(StorageError):
        await storage.put(key, b"x", "text/plain")
    with pytest.raises(StorageError):
        await storage.get(key)


def test_check_key_accepts_nested_relative_paths() -> None:
    assert check_key("photos/0a1b.png") == "photos/0a1b.png"


class FakeS3:
    """Just enough of the boto3 S3 client to test key handling, no network."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> None:
        self.objects[(Bucket, Key)] = (Body, ContentType)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            error = Exception("missing")
            error.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise error

        class Body:
            def __init__(self, data: bytes) -> None:
                self.data = data

            def read(self) -> bytes:
                return self.data

        return {"Body": Body(self.objects[(Bucket, Key)][0])}

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)


async def test_s3_storage_uses_bucket_and_key() -> None:
    client = FakeS3()
    storage = S3Storage(client, "tradexa-private")
    await storage.put("photos/ab.png", b"png", "image/png")
    assert client.objects[("tradexa-private", "photos/ab.png")] == (b"png", "image/png")
    assert await storage.get("photos/ab.png") == b"png"
    await storage.delete("photos/ab.png")
    with pytest.raises(StorageNotFound):
        await storage.get("photos/ab.png")
    with pytest.raises(StorageError):
        await storage.put("../escape", b"x", "text/plain")


def test_build_storage_picks_backend(tmp_path: Path) -> None:
    local = build_storage(Settings(UPLOAD_DIR=tmp_path))
    assert isinstance(local, LocalStorage)
    s3 = build_storage(
        Settings(
            STORAGE_BACKEND="s3",
            S3_BUCKET="b",
            S3_ACCESS_KEY_ID="k",
            S3_SECRET_ACCESS_KEY="s",
            S3_ENDPOINT_URL="https://example.r2.cloudflarestorage.com",
            S3_REGION="auto",
        )
    )
    assert isinstance(s3, S3Storage) and s3.bucket == "b"


def test_production_refuses_local_storage() -> None:
    with pytest.raises(ValueError, match="STORAGE_BACKEND=local"):
        Settings(ENV="production")
    assert Settings(ENV="production", ALLOW_LOCAL_STORAGE_IN_PRODUCTION=True).is_production
    with pytest.raises(ValueError, match="S3_BUCKET"):
        Settings(STORAGE_BACKEND="s3")


def test_database_url_is_converted_to_asyncpg() -> None:
    settings = Settings(DATABASE_URL="postgres://u:p@host:5432/db?sslmode=require")
    assert settings.DATABASE_URL == "postgresql+asyncpg://u:p@host:5432/db?ssl=require"
    other = Settings(DATABASE_URL="postgresql://u:p@host/db")
    assert other.DATABASE_URL == "postgresql+asyncpg://u:p@host/db"


def test_frontend_origin_accepts_a_list() -> None:
    settings = Settings(FRONTEND_ORIGIN="http://localhost:8443, https://tredxaaa.vercel.app/")
    assert settings.frontend_origins == ["http://localhost:8443", "https://tredxaaa.vercel.app"]
