"""Document data extraction for the verification detail panel.

No extraction service is configured yet, so the default extractor reports that it is not
available. A real extractor only has to implement ``extract`` and be returned by
``get_extractor``; administrators always compare documents with the entered data themselves.
"""

from typing import Any, Protocol

from app.models import BusinessApplication


class DocumentExtractor(Protocol):
    async def extract(self, application: BusinessApplication) -> dict[str, Any]: ...


class NoopExtractor:
    async def extract(self, application: BusinessApplication) -> dict[str, Any]:
        return {
            "available": False,
            "message": "Automatic document checks are not available. "
            "Compare each document with the details the applicant entered.",
            "fields": [],
        }


def get_extractor() -> DocumentExtractor:
    return NoopExtractor()
