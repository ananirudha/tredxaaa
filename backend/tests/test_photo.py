import struct
import zlib
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import auth_headers, make_user


def tiny_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


async def test_upload_and_fetch_photo(
    client: httpx.AsyncClient, db: AsyncSession, settings: object
) -> None:
    user = await make_user(db)
    headers = await auth_headers(client)
    data = tiny_png()
    response = await client.post(
        "/api/users/me/photo", files={"file": ("me.png", data, "image/png")}, headers=headers
    )
    assert response.status_code == 200, response.text
    url = response.json()["photo_url"]
    assert url.startswith(f"/api/users/{user.id}/photo")

    await db.refresh(user)
    assert user.photo_path and user.photo_path.endswith(".png")
    assert user.photo_path != "me.png"  # random name, never the client's

    photo = await client.get(url, headers=headers)
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/png"
    assert photo.content == data
    assert (await client.get(url)).status_code == 401  # auth required

    me = await client.get("/api/users/me", headers=headers)
    assert me.json()["photo_url"] == url


async def test_photo_type_checked_by_content(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    headers = await auth_headers(client)
    for name, content, ctype in (
        ("evil.png", b"<?php echo 'hi'; ?>", "image/png"),
        ("pic.gif", b"GIF89a" + b"\x00" * 20, "image/gif"),
        ("doc.pdf", b"%PDF-1.7\n", "application/pdf"),
    ):
        response = await client.post(
            "/api/users/me/photo", files={"file": (name, content, ctype)}, headers=headers
        )
        assert response.status_code == 415, name
        assert response.json()["error"]["code"] == "UNSUPPORTED_PHOTO_TYPE"


async def test_photo_size_limit(
    client: httpx.AsyncClient, db: AsyncSession, settings: object
) -> None:
    await make_user(db)
    headers = await auth_headers(client)
    upload_dir = Path(settings.UPLOAD_DIR)
    before = set(upload_dir.glob("*"))
    big = b"\xff\xd8\xff\xe0" + b"\x00" * (1024 * 1024)
    response = await client.post(
        "/api/users/me/photo", files={"file": ("big.jpg", big, "image/jpeg")}, headers=headers
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PHOTO_TOO_LARGE"
    assert set(upload_dir.glob("*")) == before  # partial file removed


async def test_webp_and_jpeg_accepted(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    headers = await auth_headers(client)
    webp = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 32
    for name, content in (("a.webp", webp), ("b.jpg", jpeg)):
        response = await client.post(
            "/api/users/me/photo",
            files={"file": (name, content, "application/octet-stream")},
            headers=headers,
        )
        assert response.status_code == 200, name
