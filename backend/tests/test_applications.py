import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ApplicationDocument, AuditLog, BusinessApplication, Role, VerificationStatus
from app.schemas.application import today_bd
from tests.conftest import Mailbox, auth_headers, make_user
from tests.test_photo import tiny_png

BASE = "/api/applications/me"

PDF = b"%PDF-1.7\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
ZIP = b"PK\x03\x04\x14\x00\x00\x00\x08\x00" + b"\x00" * 64

PERSONAL = {
    "contact_name": "Rahim Uddin",
    "contact_email": "rahim@dhakatrade.com",
    "contact_phone": "01712 345678",
    "designation": "Managing Director",
}
BUSINESS = {
    "company_name": "Dhaka Trade Imports Ltd.",
    "business_type": "Private limited company",
    "address": "House 12, Road 4, Gulshan",
    "district": "Dhaka",
    "city": "Dhaka",
    "country": "Bangladesh",
    "business_phone": "029123456",
    "website": "https://dhakatrade.com.bd",
}


def days(n: int) -> str:
    return (today_bd() + timedelta(days=n)).isoformat()


def importer_legal(**overrides: Any) -> dict[str, Any]:
    return {
        "licence_number": "IRC-2026-1842",
        "licence_registration_date": days(-365),
        "licence_expiry_date": days(365),
        "trade_licence_number": "TRAD/DSCC/12345",
        "etin_number": "1234 5678 9012",
        "bin_vat_number": "000123456-0101",
        **overrides,
    }


def agent_legal(**overrides: Any) -> dict[str, Any]:
    return {
        "licence_number": "CNF/CHT/0042",
        "licence_issue_date": days(-200),
        "licence_expiry_date": days(500),
        "issuing_authority": "Chattogram Custom House",
        "customs_station": "Chattogram",
        "trade_licence_number": "TRAD/CCC/777",
        "etin_number": "987654321098",
        **overrides,
    }


async def applicant(
    client: httpx.AsyncClient,
    db: AsyncSession,
    email: str = "rahim@example.com",
    role: Role = Role.IMPORTER,
) -> dict[str, str]:
    await make_user(db, email, role=role, status=VerificationStatus.PENDING_VERIFICATION)
    return await auth_headers(client, email)


async def upload(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    kind: str,
    content: bytes = PDF,
    name: str = "doc.pdf",
    ctype: str = "application/pdf",
) -> httpx.Response:
    return await client.post(
        f"{BASE}/documents/{kind}", files={"file": (name, content, ctype)}, headers=headers
    )


async def fill_steps(
    client: httpx.AsyncClient, headers: dict[str, str], role: Role = Role.IMPORTER
) -> dict[str, Any]:
    assert (await client.put(f"{BASE}/personal", json=PERSONAL, headers=headers)).status_code == 200
    business = BUSINESS if role is not Role.CNF_AGENT else {**BUSINESS, "business_phone": None}
    response = await client.put(f"{BASE}/business", json=business, headers=headers)
    assert response.status_code == 200, response.text
    legal = agent_legal() if role is Role.CNF_AGENT else importer_legal()
    response = await client.put(f"{BASE}/legal", json=legal, headers=headers)
    assert response.status_code == 200, response.text
    for kind in ("LICENCE", "TRADE_LICENCE", "ETIN"):
        response = await upload(client, headers, kind)
        assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# ---- draft ---------------------------------------------------------------------


async def test_draft_is_created_and_prefilled(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    response = await client.get(BASE, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "DRAFT"
    assert body["account_type"] == "Importer"
    assert body["contact_name"] == "Rahim Uddin"
    assert body["contact_email"] == "rahim@example.com"
    assert body["country"] == "Bangladesh"
    assert body["completed_steps"] == []
    assert body["can_pay"] is False
    assert body["documents"] == [] and body["payment"] is None
    assert body["reference"] is None and body["submitted_at"] is None
    assert body["fee_amount"] == 100000 and body["fee_currency"] == "BDT"

    again = await client.get(BASE, headers=headers)
    assert again.json()["id"] == body["id"]
    count = await db.scalar(select(func.count()).select_from(BusinessApplication))
    assert count == 1
    audits = await db.scalar(select(func.count()).where(AuditLog.action == "application.created"))
    assert audits == 1


async def test_staff_and_anonymous_are_refused(client: httpx.AsyncClient, db: AsyncSession) -> None:
    assert (await client.get(BASE)).status_code == 401
    await make_user(db, "admin@tradexa.local", role=Role.ADMINISTRATOR)
    await make_user(db, "dev@tradexa.local", role=Role.DEVELOPER)
    for email in ("admin@tradexa.local", "dev@tradexa.local"):
        headers = await auth_headers(client, email)
        response = await client.get(BASE, headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "FORBIDDEN"
        put = await client.put(f"{BASE}/personal", json=PERSONAL, headers=headers)
        assert put.status_code == 403


# ---- steps ---------------------------------------------------------------------


async def test_each_step_saves(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    personal = await client.put(f"{BASE}/personal", json=PERSONAL, headers=headers)
    assert personal.status_code == 200, personal.text
    assert personal.json()["contact_phone"] == "+8801712345678"  # stored as E.164
    assert personal.json()["completed_steps"] == [2]

    business = await client.put(f"{BASE}/business", json=BUSINESS, headers=headers)
    assert business.status_code == 200, business.text
    assert business.json()["website"] == "https://dhakatrade.com.bd"
    assert business.json()["completed_steps"] == [2, 3]

    legal = await client.put(f"{BASE}/legal", json=importer_legal(), headers=headers)
    assert legal.status_code == 200, legal.text
    body = legal.json()
    assert body["etin_number"] == "123456789012"
    assert body["bin_vat_number"] == "0001234560101"  # digits only
    assert body["completed_steps"] == [2, 3, 4]

    stored = await db.scalar(select(BusinessApplication))
    assert stored is not None
    await db.refresh(stored)
    assert stored.company_name == "Dhaka Trade Imports Ltd."


@pytest.mark.parametrize(
    ("step", "payload", "field", "message"),
    [
        (
            "personal",
            {**PERSONAL, "contact_phone": "01212345678"},
            "contact_phone",
            "Enter a valid Bangladeshi mobile number",
        ),
        (
            "personal",
            {**PERSONAL, "contact_name": "R2D2"},
            "contact_name",
            "can only contain letters",
        ),
        (
            "business",
            {**BUSINESS, "website": "https://example"},
            "website",
            "Enter a full website address",
        ),
        ("business", {**BUSINESS, "district": "Dhaka 1"}, "district", "can only contain letters"),
        ("business", {**BUSINESS, "address": "Road"}, "address", "at least 5 characters"),
        (
            "business",
            {**BUSINESS, "business_phone": "12345"},
            "business_phone",
            "Enter a valid phone number",
        ),
        (
            "legal",
            importer_legal(etin_number="12345678901"),
            "etin_number",
            "exactly 12 digits",
        ),
        (
            "legal",
            importer_legal(licence_registration_date=days(1)),
            "licence_registration_date",
            "cannot be in the future",
        ),
        (
            "legal",
            importer_legal(licence_registration_date=days(-800), licence_expiry_date=days(-1)),
            "licence_expiry_date",
            "This licence has expired. Renew it before registering.",
        ),
        (
            "legal",
            importer_legal(bin_vat_number="1234567890"),
            "bin_vat_number",
            "9 or 13 digits",
        ),
        (
            "legal",
            importer_legal(licence_number="A!"),
            "licence_number",
            "4–30 characters",  # noqa: RUF001 - same text as the frontend
        ),
    ],
)
async def test_field_errors_use_api_field_names(
    client: httpx.AsyncClient,
    db: AsyncSession,
    step: str,
    payload: dict[str, Any],
    field: str,
    message: str,
) -> None:
    headers = await applicant(client, db)
    response = await client.put(f"{BASE}/{step}", json=payload, headers=headers)
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert field in error["fields"], error
    assert message in error["fields"][field]


async def test_business_phone_required_for_importer(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    headers = await applicant(client, db)
    response = await client.put(
        f"{BASE}/business", json={**BUSINESS, "business_phone": ""}, headers=headers
    )
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == {
        "business_phone": "Enter the business contact number."
    }


async def test_importer_legal_rules(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    missing = await client.put(
        f"{BASE}/legal", json=importer_legal(licence_registration_date=None), headers=headers
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["fields"] == {
        "licence_registration_date": "Select the IRC registration date."
    }

    before_start = await client.put(
        f"{BASE}/legal",
        json=importer_legal(licence_registration_date=days(-10), licence_expiry_date=days(-20)),
        headers=headers,
    )
    assert before_start.status_code == 422  # expired, and before the registration date

    # The expiry date is optional for importers/exporters; C&F-only fields are dropped.
    response = await client.put(
        f"{BASE}/legal",
        json=importer_legal(
            licence_expiry_date="", issuing_authority="Someone", customs_station="Benapole"
        ),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["licence_expiry_date"] is None
    assert body["issuing_authority"] is None and body["customs_station"] is None
    assert 4 in body["completed_steps"]


async def test_agent_legal_rules(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db, "agent@example.com", Role.CNF_AGENT)
    bare = {
        "licence_number": "CNF/CHT/0042",
        "trade_licence_number": "TRAD/CCC/777",
        "etin_number": "987654321098",
        "licence_registration_date": days(-30),
    }
    response = await client.put(f"{BASE}/legal", json=bare, headers=headers)
    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {
        "issuing_authority",
        "licence_issue_date",
        "licence_expiry_date",
        "customs_station",
    }

    after = await client.put(
        f"{BASE}/legal",
        json=agent_legal(licence_issue_date=days(-10), licence_expiry_date=days(-10)),
        headers=headers,
    )
    assert after.status_code == 422
    assert "licence_expiry_date" in after.json()["error"]["fields"]

    ok = await client.put(
        f"{BASE}/legal", json=agent_legal(licence_registration_date=days(-30)), headers=headers
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["licence_registration_date"] is None  # importer/exporter-only field dropped
    assert body["issuing_authority"] == "Chattogram Custom House"

    # C&F agents have no business phone or website.
    business = await client.put(
        f"{BASE}/business",
        json={**BUSINESS, "business_phone": "", "website": "https://cnf.com.bd"},
        headers=headers,
    )
    assert business.status_code == 200, business.text
    assert business.json()["business_phone"] is None and business.json()["website"] is None
    assert business.json()["account_type"] == "C&F Agent"


# ---- documents -----------------------------------------------------------------


async def test_pdf_jpg_png_accepted(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    cases = [
        ("LICENCE", PDF, "../../etc/my licence.pdf", "application/pdf"),
        ("trade_licence", JPEG, "trade.jpg", "application/octet-stream"),  # case-insensitive
        ("ETIN", tiny_png(), "tin.png", "image/png"),
    ]
    for kind, content, name, ctype in cases:
        response = await upload(client, headers, kind, content, name, ctype)
        assert response.status_code == 200, response.text
        assert "storage_key" not in response.text
    documents = {d["kind"]: d for d in response.json()["documents"]}
    assert documents["LICENCE"]["filename"] == "my licence.pdf"
    assert documents["LICENCE"]["content_type"] == "application/pdf"
    assert documents["TRADE_LICENCE"]["content_type"] == "image/jpeg"
    assert documents["ETIN"]["content_type"] == "image/png"
    assert documents["ETIN"]["size"] == len(tiny_png())
    assert 5 in response.json()["completed_steps"]

    stored = await db.scalar(
        select(ApplicationDocument).where(ApplicationDocument.original_filename == "my licence.pdf")
    )
    assert stored is not None
    assert re.fullmatch(r"applications/[0-9a-f-]{36}/licence-[0-9a-f]{32}\.pdf", stored.storage_key)
    assert len(stored.sha256) == 64


@pytest.mark.parametrize(
    ("content", "name", "status", "code"),
    [
        (ZIP, "licence.pdf", 415, "UNSUPPORTED_DOCUMENT_TYPE"),  # a ZIP renamed to .pdf
        (b"GIF89a" + b"\x00" * 20, "x.png", 415, "UNSUPPORTED_DOCUMENT_TYPE"),
        (b"", "empty.pdf", 400, "EMPTY_DOCUMENT"),
    ],
)
async def test_bad_documents_rejected(
    client: httpx.AsyncClient,
    db: AsyncSession,
    content: bytes,
    name: str,
    status: int,
    code: str,
) -> None:
    headers = await applicant(client, db)
    response = await upload(client, headers, "LICENCE", content, name)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert "file" in response.json()["error"]["fields"]


async def test_document_size_limit(
    client: httpx.AsyncClient, db: AsyncSession, settings: Any
) -> None:
    headers = await applicant(client, db)
    limit = settings.MAX_DOCUMENT_BYTES
    assert limit == 10 * 1024 * 1024
    upload_dir = Path(settings.UPLOAD_DIR)
    before = {p for p in upload_dir.rglob("*") if p.is_file()}

    too_big = await upload(client, headers, "LICENCE", b"%PDF-" + b"\x00" * (limit - 4))
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "DOCUMENT_TOO_LARGE"
    assert {p for p in upload_dir.rglob("*") if p.is_file()} == before

    exact = await upload(client, headers, "LICENCE", b"%PDF-" + b"\x00" * (limit - 5))
    assert exact.status_code == 200, exact.text

    other = await client.put(f"{BASE}/personal", content=b"x" * (3 * 1024 * 1024), headers=headers)
    assert other.status_code == 413  # the default 2 MB limit still applies elsewhere
    assert other.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_unknown_kind(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    assert (await upload(client, headers, "PASSPORT")).status_code == 404


async def test_replacing_a_document_deletes_the_old_file(
    client: httpx.AsyncClient, db: AsyncSession, settings: Any
) -> None:
    headers = await applicant(client, db)
    assert (await upload(client, headers, "LICENCE")).status_code == 200
    first = await db.scalar(select(ApplicationDocument))
    assert first is not None
    old_path = Path(settings.UPLOAD_DIR) / first.storage_key
    assert old_path.is_file()

    response = await upload(client, headers, "LICENCE", JPEG, "new.jpg", "image/jpeg")
    assert response.status_code == 200
    rows = list(await db.scalars(select(ApplicationDocument)))
    assert len(rows) == 1
    await db.refresh(rows[0])
    assert rows[0].content_type == "image/jpeg"
    assert not old_path.exists()
    assert (Path(settings.UPLOAD_DIR) / rows[0].storage_key).is_file()


async def test_download_and_delete_own_document(
    client: httpx.AsyncClient, db: AsyncSession, settings: Any
) -> None:
    headers = await applicant(client, db)
    await upload(client, headers, "ETIN", PDF, "e-TIN certificate.pdf")
    response = await client.get(f"{BASE}/documents/ETIN", headers=headers)
    assert response.status_code == 200
    assert response.content == PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="e-TIN certificate.pdf"'
    )
    assert (await client.get(f"{BASE}/documents/ETIN")).status_code == 401

    # Another applicant only ever reaches their own application.
    other = await applicant(client, db, "karim@example.com")
    assert (await client.get(f"{BASE}/documents/ETIN", headers=other)).status_code == 404

    stored = await db.scalar(select(ApplicationDocument))
    assert stored is not None
    path = Path(settings.UPLOAD_DIR) / stored.storage_key
    deleted = await client.delete(f"{BASE}/documents/ETIN", headers=headers)
    assert deleted.status_code == 204
    assert not path.exists()
    assert (await client.get(f"{BASE}/documents/ETIN", headers=headers)).status_code == 404
    assert (await client.delete(f"{BASE}/documents/ETIN", headers=headers)).status_code == 404


async def test_upload_rate_limit(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    for _ in range(20):
        assert (await upload(client, headers, "BIN")).status_code == 200
    limited = await upload(client, headers, "BIN")
    assert limited.status_code == 429


# ---- submission ----------------------------------------------------------------


async def test_submit_requires_payment_then_locks(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    headers = await applicant(client, db)
    early = await client.post(f"{BASE}/submit", headers=headers)
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "APPLICATION_INCOMPLETE"

    body = await fill_steps(client, headers)
    assert body["completed_steps"] == [2, 3, 4, 5] and body["can_pay"] is True
    unpaid = await client.post(f"{BASE}/submit", headers=headers)
    assert unpaid.status_code == 409
    assert unpaid.json()["error"]["code"] == "PAYMENT_REQUIRED"

    paid = await client.post(f"{BASE}/payments", json={"method": "bKash"}, headers=headers)
    assert paid.json()["status"] == "SUCCEEDED"
    submitted = await client.post(f"{BASE}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    assert result["status"] == "SUBMITTED"
    assert re.fullmatch(rf"TRX-{result['submitted_at'][:4]}-\d{{6}}", result["reference"])
    assert result["can_pay"] is False

    mail = mailbox.last("rahim@example.com")
    assert mail.template == "application_received.html"
    assert mail.context["reference"] == result["reference"]
    from app.services.email_service import render

    text = render("application_received.txt", {"subject": mail.subject, **mail.context})
    assert result["reference"] in text and "24 hours" in text

    user = await db.scalar(select(BusinessApplication))
    assert user is not None
    me = await client.get("/api/users/me", headers=headers)
    assert me.json()["company"] == "Dhaka Trade Imports Ltd."
    assert me.json()["phone"] == "+8801712345678"
    assert me.json()["verification_status"] == "PENDING_VERIFICATION"
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "application.submitted"))
    assert audit is not None and audit.details["reference"] == result["reference"]

    locked = {
        "code": "APPLICATION_LOCKED",
        "message": "Your application has already been submitted.",
    }
    again = await client.post(f"{BASE}/submit", headers=headers)
    assert again.status_code == 409
    assert {k: again.json()["error"][k] for k in ("code", "message")} == locked
    for response in (
        await client.put(f"{BASE}/personal", json=PERSONAL, headers=headers),
        await upload(client, headers, "BIN"),
        await client.delete(f"{BASE}/documents/LICENCE", headers=headers),
    ):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "APPLICATION_LOCKED"
    # Still readable.
    assert (await client.get(BASE, headers=headers)).json()["reference"] == result["reference"]


async def test_references_are_sequential(client: httpx.AsyncClient, db: AsyncSession) -> None:
    references = []
    for email in ("first@example.com", "second@example.com"):
        headers = await applicant(client, db, email)
        await fill_steps(client, headers)
        await client.post(f"{BASE}/payments", json={"method": "Nagad"}, headers=headers)
        response = await client.post(f"{BASE}/submit", headers=headers)
        assert response.status_code == 200, response.text
        references.append(response.json()["reference"])
    first, second = (int(ref.rsplit("-", 1)[1]) for ref in references)
    assert second == first + 1


# ---- admin -----------------------------------------------------------------------


async def test_admin_reads_application_and_documents(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    headers = await applicant(client, db, "agent@example.com", Role.CNF_AGENT)
    await fill_steps(client, headers, Role.CNF_AGENT)
    await client.post(f"{BASE}/payments", json={"method": "Debit/Credit card"}, headers=headers)
    await client.post(f"{BASE}/submit", headers=headers)
    me = await client.get("/api/users/me", headers=headers)
    user_id = me.json()["id"]

    await make_user(db, "admin@tradexa.local", role=Role.ADMINISTRATOR)
    admin = await auth_headers(client, "admin@tradexa.local")
    response = await client.get(f"/api/admin/users/{user_id}/application", headers=admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "SUBMITTED" and body["account_type"] == "C&F Agent"
    assert body["customs_station"] == "Chattogram"
    assert {d["kind"] for d in body["documents"]} == {"LICENCE", "TRADE_LICENCE", "ETIN"}
    assert [p["method"] for p in body["payments"]] == ["Debit/Credit card"]
    assert body["user_id"] == user_id
    assert "storage_key" not in response.text

    download = await client.get(
        f"/api/admin/users/{user_id}/application/documents/LICENCE", headers=admin
    )
    assert download.status_code == 200 and download.content == PDF
    assert download.headers["content-disposition"].startswith("attachment;")
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "admin.document_viewed"))
    assert audit is not None and str(audit.target_user_id) == user_id
    assert audit.details["kind"] == "LICENCE"

    listing = await client.get("/api/admin/users", params={"q": "agent"}, headers=admin)
    item = listing.json()["items"][0]
    assert item["application_status"] == "SUBMITTED"
    assert item["application_reference"] == body["reference"]

    approve = await client.post(f"/api/admin/users/{user_id}/approve", headers=admin)
    assert approve.status_code == 200, approve.text
    assert approve.json()["application_status"] == "APPROVED"

    # Not for applicants, and not for developers.
    for path in ("application", "application/documents/LICENCE"):
        url = f"/api/admin/users/{user_id}/{path}"
        assert (await client.get(url, headers=headers)).status_code in (401, 403)
    await make_user(db, "dev@tradexa.local", role=Role.DEVELOPER)
    dev = await auth_headers(client, "dev@tradexa.local")
    assert (
        await client.get(f"/api/admin/users/{user_id}/application", headers=dev)
    ).status_code == 403


async def test_admin_application_not_found(client: httpx.AsyncClient, db: AsyncSession) -> None:
    applicant_user = await make_user(
        db, "new@example.com", status=VerificationStatus.PENDING_VERIFICATION
    )
    await make_user(db, "admin@tradexa.local", role=Role.ADMINISTRATOR)
    admin = await auth_headers(client, "admin@tradexa.local")
    response = await client.get(f"/api/admin/users/{applicant_user.id}/application", headers=admin)
    assert response.status_code == 404
