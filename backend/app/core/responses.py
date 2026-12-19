"""Responses for files served from memory (uploads live in storage, not on local disk)."""

from urllib.parse import quote

from fastapi import Response


def attachment(data: bytes, content_type: str, filename: str) -> Response:
    """A download: Content-Disposition attachment with an ASCII fallback and RFC 5987 name."""
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "") or "document"
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    return Response(
        data,
        media_type=content_type,
        headers={"Content-Disposition": disposition, "Cache-Control": "private, no-store"},
    )
