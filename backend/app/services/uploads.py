"""Shared upload handling for trade files: the same checks as registration documents
(magic bytes, size limit, streaming, SHA-256), with cleanup if the transaction rolls back."""

import hashlib
import secrets
from dataclasses import dataclass

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db import on_rollback
from app.services.application_service import _CHUNK, _sniff, sanitize_filename
from app.services.storage import StorageError, StorageNotFound, get_storage


@dataclass(frozen=True)
class StoredUpload:
    key: str
    filename: str
    content_type: str
    size: int
    sha256: str


def _limit_text(limit: int) -> str:
    megabytes = limit / (1024 * 1024)
    return f"{megabytes:.0f} MB" if megabytes >= 1 else f"{limit // 1024} KB"


async def store_upload(
    db: AsyncSession, upload: UploadFile, *, key_prefix: str, max_bytes: int
) -> StoredUpload:
    head = await upload.read(8)
    if not head:
        message = "This file is empty. Choose another file."
        raise AppError(400, "EMPTY_DOCUMENT", message, {"file": message})
    detected = _sniff(head)
    if detected is None:
        message = "Choose a PDF, JPG or PNG file."
        raise AppError(415, "UNSUPPORTED_DOCUMENT_TYPE", message, {"file": message})
    ext, media_type = detected
    digest = hashlib.sha256(head)
    data = bytearray(head)
    while chunk := await upload.read(_CHUNK):
        if len(data) + len(chunk) > max_bytes:
            message = f"The file must be {_limit_text(max_bytes)} or smaller."
            raise AppError(413, "DOCUMENT_TOO_LARGE", message, {"file": message})
        digest.update(chunk)
        data += chunk
    storage = get_storage()
    key = f"{key_prefix}-{secrets.token_hex(16)}.{ext}"
    await storage.put(key, bytes(data), media_type)

    async def remove_new() -> None:
        await storage.delete(key)

    on_rollback(db, remove_new)
    return StoredUpload(
        key=key,
        filename=sanitize_filename(upload.filename, ext),
        content_type=media_type,
        size=len(data),
        sha256=digest.hexdigest(),
    )


async def read_file(key: str) -> bytes:
    try:
        return await get_storage().get(key)
    except (StorageNotFound, StorageError):
        raise AppError(404, "NOT_FOUND", "This file is no longer available.") from None
