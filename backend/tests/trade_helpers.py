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


def make_pdf(*pages: list[str]) -> bytes:
    """A real text PDF (Helvetica, one text line per entry) for verification tests."""

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    count = len(pages)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids ["
        + b" ".join(f"{3 + 2 * i} 0 R".encode() for i in range(count))
        + f"] /Count {count} >>".encode(),
    ]
    font = 3 + 2 * count
    for i, lines in enumerate(pages):
        stream = "BT /F1 11 Tf 14 TL 50 800 Td " + " ".join(f"({esc(t)}) '" for t in lines)
        data = (stream + " ET").encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        )
        objects.append(f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


INVOICE_LINES = [
    "COMMERCIAL INVOICE",
    "Invoice No: CI-2026-0457",
    "Invoice Date: 12/02/2026",
    "Seller: Shenzhen Exports Co., Ltd",
    "Buyer: Dhaka Imports Ltd",
    "L/C No: LC-889201",
    "HS Code: 5205.11",
    "Country of Origin: China",
    "Total Quantity: 20 MT",
    "Total Amount: USD 12,000.00",
]
PACKING_LINES = [
    "PACKING LIST",
    "Packing List No: PL-2026-0457",
    "Date: 12/02/2026",
    "Exporter: Shenzhen Exports Co., Ltd",
    "Consignee: Dhaka Imports Ltd",
    "Total Quantity: 20 MT",
    "Number of Packages: 400",
    "Gross Weight: 20,400 KG",
    "Net Weight: 20,000 KG",
]


async def confirm_exporter(client: httpx.AsyncClient, p: Parties, request_id: str) -> None:
    linked = await client.post(
        f"/api/import-requests/{request_id}/exporter",
        json={"exporter_id": str(p.exporter.id)},
        headers=p.importer_h,
    )
    assert linked.status_code == 200, linked.text
    confirmed = await client.post(
        f"/api/exporter/import-requests/{request_id}/confirm", headers=p.exporter_h
    )
    assert confirmed.status_code in (200, 204), confirmed.text


async def accepted_assignment(client: httpx.AsyncClient, p: Parties, request_id: str) -> str:
    """Upload the required documents, authorize the agent and accept: the assignment id."""
    await upload_required(client, p.importer_h, request_id)
    assigned = await client.post(
        f"/api/import-requests/{request_id}/assignment",
        json={"agent_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    assert assigned.status_code == 200, assigned.text
    assignment_id = str(assigned.json()["id"])
    accepted = await client.post(f"/api/assignments/{assignment_id}/accept", headers=p.agent_h)
    assert accepted.status_code == 200, accepted.text
    return assignment_id
