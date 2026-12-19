"""Shared setup for trade workflow tests: verified parties, requests, uploads, AI mocks."""

import json
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApplicationStatus,
    PlatformSetting,
    Role,
    User,
    VerificationStatus,
)
from tests.conftest import (  # noqa: F401 - re-exported for test modules
    BOE_URL,
    REVIEW_URL,
    VERIFY_URL,
    FakeServices,
    auth_headers,
    make_application,
    make_user,
)

PDF = b"%PDF-1.7\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
REQUIRED = ["COMMERCIAL_INVOICE", "PACKING_LIST"]


@dataclass
class Parties:
    importer: User
    agent: User
    exporter: User
    admin: User
    importer_h: dict[str, str]
    agent_h: dict[str, str]
    exporter_h: dict[str, str]
    admin_h: dict[str, str]


async def setup_parties(client: httpx.AsyncClient, db: AsyncSession) -> Parties:
    importer = await make_user(
        db, "importer@example.com", role=Role.IMPORTER, company_name="Dhaka Imports Ltd"
    )
    agent = await make_user(
        db,
        "agent@example.com",
        role=Role.CNF_AGENT,
        status=VerificationStatus.VERIFIED,
        company_name="Eastern C&F",
    )
    await make_application(
        db,
        agent,
        status=ApplicationStatus.APPROVED,
        reference="TRX-2026-910001",
        customs_station="Chattogram Custom House",
        district="Chattogram",
    )
    exporter = await make_user(
        db, "exporter@example.com", role=Role.EXPORTER, company_name="Shenzhen Exports Co"
    )
    admin = await make_user(db, "admin@tradexa.local", role=Role.ADMINISTRATOR)
    # Fewer required documents keep the tests short.
    db.add(PlatformSetting(key="trade_required_documents", value=REQUIRED))
    await db.commit()
    return Parties(
        importer,
        agent,
        exporter,
        admin,
        await auth_headers(client, "importer@example.com"),
        await auth_headers(client, "agent@example.com"),
        await auth_headers(client, "exporter@example.com"),
        await auth_headers(client, "admin@tradexa.local"),
    )


async def create_request(
    client: httpx.AsyncClient, headers: dict[str, str], **overrides: Any
) -> dict[str, Any]:
    body = {
        "title": "Cotton yarn, 20 tonnes",
        "hs_code": "5205.11",
        "quantity": "20",
        "unit": "MT",
        "origin_country": "China",
        "port_of_entry": "Chattogram",
        **overrides,
    }
    response = await client.post("/api/import-requests", json=body, headers=headers)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def upload(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    request_id: str,
    document_type: str,
    content: bytes = PDF,
    filename: str = "invoice.pdf",
    replace: str | None = None,
) -> httpx.Response:
    data = {"document_type": document_type}
    if replace:
        data["replace_document_id"] = replace
    return await client.post(
        f"/api/import-requests/{request_id}/documents",
        data=data,
        files={"file": (filename, content, "application/pdf")},
        headers=headers,
    )


async def upload_required(
    client: httpx.AsyncClient, headers: dict[str, str], request_id: str
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for label in ("Commercial Invoice", "Packing List"):
        response = await upload(client, headers, request_id, label)
        assert response.status_code == 200, response.text
        body = response.json()
    return body


def verified(issues: list[dict[str, Any]] | None = None, status: str = "Verified") -> Any:
    return {
        "status": status,
        "verificationId": "ver-1",
        "identifiedDocumentType": "Commercial Invoice",
        "issues": issues or [],
        "missingDocuments": [],
    }


ISSUE = {
    "id": "iss-1",
    "field": "Invoice value",
    "extractedValue": "USD 10,000",
    "expectedValue": "USD 12,000",
    "explanation": "The invoice value doesn't match the LC.",
    "page": 1,
}


def dumps(value: Any) -> str:
    return json.dumps(value)
