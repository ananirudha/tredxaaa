"""C&F workspace: the private importer ↔ agent chat per order, clearance cases and overview,
clients, document sharing between all three parties of an order, and document reviews."""

from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApplicationStatus,
    Conversation,
    ConversationKind,
    ConversationParticipant,
    Message,
    Notification,
    Role,
    VerificationStatus,
)
from tests.conftest import auth_headers, make_application, make_user
from tests.trade_helpers import (
    INVOICE_LINES,
    PACKING_LINES,
    PDF,
    Parties,
    accepted_assignment,
    confirm_exporter,
    create_request,
    make_pdf,
    setup_parties,
    upload,
)


async def _order_with_agent(
    client: httpx.AsyncClient, p: Parties, **overrides: Any
) -> tuple[str, str]:
    """An import request with a confirmed exporter and an accepted agent: (request, assignment)."""
    request = await create_request(client, p.importer_h, **overrides)
    await confirm_exporter(client, p, request["id"])
    assignment_id = await accepted_assignment(client, p, request["id"])
    return request["id"], assignment_id


async def _second_agent(client: httpx.AsyncClient, db: AsyncSession) -> dict[str, str]:
    agent = await make_user(
        db,
        "agent2@example.com",
        role=Role.CNF_AGENT,
        status=VerificationStatus.VERIFIED,
        company_name="Other C&F",
    )
    await make_application(
        db,
        agent,
        status=ApplicationStatus.APPROVED,
        reference="TRX-2026-910002",
        customs_station="Chattogram Custom House",
    )
    return await auth_headers(client, "agent2@example.com")


async def _exporter_upload(
    client: httpx.AsyncClient, p: Parties, request_id: str, label: str, content: bytes = PDF
) -> dict[str, Any]:
    response = await client.post(
        "/api/exporter/documents/upload",
        data={"import_request_id": request_id, "document_type": label},
        files={"file": ("doc.pdf", content, "application/pdf")},
        headers=p.exporter_h,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_accepting_opens_one_private_chat_per_order(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    first, first_assignment = await _order_with_agent(client, p)
    second, second_assignment = await _order_with_agent(client, p, title="Polyester yarn")

    chats = list(
        await db.scalars(
            select(Conversation).where(Conversation.kind == ConversationKind.ASSIGNMENT)
        )
    )
    assert len(chats) == 2
    by_assignment = {str(c.assignment_id): c for c in chats}
    assert str(by_assignment[first_assignment].import_request_id) == first
    assert str(by_assignment[second_assignment].import_request_id) == second
    for chat in chats:
        members = set(
            await db.scalars(
                select(ConversationParticipant.user_id).where(
                    ConversationParticipant.conversation_id == chat.id
                )
            )
        )
        assert members == {p.importer.id, p.agent.id}  # never the exporter, never a group
        system = await db.scalar(select(Message.body).where(Message.conversation_id == chat.id))
        assert system is not None and "this order only" in system

    # The importer ↔ exporter chat is untouched and has no agent.
    order_chat = await client.post(
        "/api/conversations",
        json={"kind": "IMPORT_REQUEST", "import_request_id": first},
        headers=p.importer_h,
    )
    assert {x["role"] for x in order_chat.json()["participants"]} == {"Importer", "Exporter"}

    # Messages in one order's chat don't appear in the other.
    first_chat = str(by_assignment[first_assignment].id)
    sent = await client.post(
        f"/api/conversations/{first_chat}/messages", json={"body": "BL copy?"}, headers=p.agent_h
    )
    assert sent.status_code == 201
    other = await client.get(
        f"/api/conversations/{by_assignment[second_assignment].id}/messages", headers=p.importer_h
    )
    assert "BL copy?" not in [m["body"] for m in other.json()["items"]]
    # The exporter can't read the importer ↔ agent chat.
    assert (
        await client.get(f"/api/conversations/{first_chat}/messages", headers=p.exporter_h)
    ).status_code == 404

    listing = await client.get("/api/conversations", headers=p.agent_h)
    references = {c["import_request"]["reference"] for c in listing.json() if c["import_request"]}
    assert len(references) == 2


async def test_cases_overview_and_clients_are_scoped_to_the_agent(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    empty = await client.get("/api/cnf/overview", headers=p.agent_h)
    assert empty.json()["stats"]["active_cases"] == 0 and empty.json()["recent_activity"] == []

    request_id, assignment_id = await _order_with_agent(client, p)
    overview = (await client.get("/api/cnf/overview", headers=p.agent_h)).json()
    assert overview["stats"]["clients"] == 1 and overview["stats"]["active_cases"] == 1
    assert overview["stats"]["pending_document_reviews"] == 2  # the two required documents
    assert any(t["page"] == "Documents" for t in overview["tasks"])

    page = (await client.get("/api/cnf/cases?status=ACTIVE", headers=p.agent_h)).json()
    assert page["total"] == 1
    case = page["items"][0]
    assert case["case_status"] == "DOCUMENT_REVIEW"
    assert case["exporter_company"] == "Shenzhen Exports Co"
    assert case["conversation_id"] is not None
    assert (await client.get("/api/cnf/cases?q=nothing-like-this", headers=p.agent_h)).json()[
        "total"
    ] == 0

    clients = (await client.get("/api/cnf/clients", headers=p.agent_h)).json()
    assert [c["company"] for c in clients] == ["Dhaka Imports Ltd"]
    detail = await client.get(f"/api/cnf/clients/{p.importer.id}", headers=p.agent_h)
    assert detail.json()["cases"][0]["order"]["id"] == request_id

    # Another agent sees nothing of it.
    other = await _second_agent(client, db)
    assert (await client.get("/api/cnf/cases", headers=other)).json()["total"] == 0
    assert (await client.get(f"/api/cnf/cases/{assignment_id}", headers=other)).status_code == 404
    assert (
        await client.get(f"/api/cnf/cases/{assignment_id}/documents", headers=other)
    ).status_code == 404
    assert (await client.get(f"/api/cnf/clients/{p.importer.id}", headers=other)).status_code == 404
    # Importers and exporters don't get the agent workspace.
    assert (await client.get("/api/cnf/overview", headers=p.importer_h)).status_code == 403


async def test_three_party_sharing(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    request = await create_request(client, p.importer_h)
    await confirm_exporter(client, p, request["id"])
    pi = await _exporter_upload(client, p, request["id"], "Proforma Invoice (PI)")

    # Before the agent accepts, the agent isn't a party.
    early = await client.post(
        f"/api/documents/{pi['id']}/share",
        json={"recipient_id": str(p.agent.id)},
        headers=p.exporter_h,
    )
    assert early.status_code == 422

    assignment_id = await accepted_assignment(client, p, request["id"])
    targets = (await client.get("/api/documents/share-targets", headers=p.exporter_h)).json()
    roles = {party["role"] for party in targets[0]["parties"]}
    assert roles == {"Importer", "C&F Agent"}

    # Exporter -> agent.
    shared = await client.post(
        f"/api/documents/{pi['id']}/share",
        json={"recipient_id": str(p.agent.id)},
        headers=p.exporter_h,
    )
    assert shared.status_code == 201, shared.text
    note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.agent.id, Notification.kind == "document_shared"
        )
    )
    assert note is not None and note.link == {
        "page": "Documents",
        "id": request["id"],
        "action": "shared",
    }
    workspace = (
        await client.get(f"/api/cnf/cases/{assignment_id}/documents", headers=p.agent_h)
    ).json()
    exporter_docs = [d for d in workspace["documents"] if d["origin"] == "EXPORTER"]
    assert [d["document_type"] for d in exporter_docs] == ["Proforma Invoice (PI)"]
    downloaded = await client.get(
        f"/api/documents/shared/{exporter_docs[0]['share_id']}/download", headers=p.agent_h
    )
    assert downloaded.status_code == 200 and downloaded.content == PDF
    # The agent never reads the exporter document directly.
    assert (
        await client.get(f"/api/exporter/documents/{pi['id']}", headers=p.agent_h)
    ).status_code in (403, 404)

    # Importer -> agent (recorded even though the agent can already read importer documents).
    importer_docs = (
        await client.get(f"/api/import-requests/{request['id']}/documents", headers=p.importer_h)
    ).json()
    invoice = importer_docs["documents"][0]
    to_agent = await client.post(
        f"/api/documents/{invoice['id']}/share",
        json={"recipient_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    assert to_agent.status_code == 201

    # The agent can't share the importer's documents as its own.
    assert (
        await client.post(
            f"/api/documents/{invoice['id']}/share",
            json={"recipient_id": str(p.exporter.id)},
            headers=p.agent_h,
        )
    ).status_code == 404

    # Agent -> exporter: a clearance record.
    detail = await client.post(
        f"/api/assignments/{assignment_id}/clearance-documents",
        data={"document_type": "Duty/Tax Payment Challan"},
        files={"file": ("challan.pdf", PDF, "application/pdf")},
        headers=p.agent_h,
    )
    assert detail.status_code == 200, detail.text
    shareable = (
        await client.get(
            f"/api/documents/shareable?import_request_id={request['id']}", headers=p.agent_h
        )
    ).json()
    assert [d["source"] for d in shareable] == ["CLEARANCE"]
    record = shareable[0]
    to_exporter = await client.post(
        f"/api/clearance-documents/{record['document_id']}/share",
        json={"recipient_id": str(p.exporter.id), "note": "Duty paid"},
        headers=p.agent_h,
    )
    assert to_exporter.status_code == 201, to_exporter.text
    assert to_exporter.json()["source"] == "CLEARANCE"
    got = await client.get(
        f"/api/documents/shared/{to_exporter.json()['id']}/download", headers=p.exporter_h
    )
    assert got.status_code == 200 and got.content == PDF
    # Only to parties of this order; the same record can't be shared twice to the same company.
    assert (
        await client.post(
            f"/api/clearance-documents/{record['document_id']}/share",
            json={"recipient_id": str(p.exporter.id)},
            headers=p.agent_h,
        )
    ).status_code == 409
    assert (
        await client.post(
            f"/api/clearance-documents/{record['document_id']}/share",
            json={"recipient_id": str(p.admin.id)},
            headers=p.agent_h,
        )
    ).status_code == 422
    other = await _second_agent(client, db)
    assert (
        await client.post(
            f"/api/clearance-documents/{record['document_id']}/share",
            json={"recipient_id": str(p.exporter.id)},
            headers=other,
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/documents/shared/{to_exporter.json()['id']}/download", headers=other
        )
    ).status_code == 404
    # Revoked: the recipient is refused, the record itself stays with the agent.
    await client.patch(
        f"/api/documents/shared/{to_exporter.json()['id']}/revoke", headers=p.agent_h
    )
    assert (
        await client.get(
            f"/api/documents/shared/{to_exporter.json()['id']}/download", headers=p.exporter_h
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/assignments/{assignment_id}/clearance-documents/{record['document_id']}/file",
            headers=p.agent_h,
        )
    ).status_code == 200


async def test_document_review_and_corrections(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    request_id, assignment_id = await _order_with_agent(client, p)
    pi = await _exporter_upload(client, p, request_id, "Proforma Invoice (PI)")
    await client.post(
        f"/api/documents/{pi['id']}/share",
        json={"recipient_id": str(p.agent.id)},
        headers=p.exporter_h,
    )
    workspace = (
        await client.get(f"/api/cnf/cases/{assignment_id}/documents", headers=p.agent_h)
    ).json()
    assert workspace["can_review"] is True
    assert (
        all(d["needs_review"] for d in workspace["documents"]) and len(workspace["documents"]) == 3
    )
    shared_pi = next(d for d in workspace["documents"] if d["origin"] == "EXPORTER")
    version_id = shared_pi["current_version"]["id"]

    missing = await client.post(
        f"/api/cnf/cases/{assignment_id}/reviews",
        json={"version_id": version_id, "status": "CORRECTION_REQUIRED"},
        headers=p.agent_h,
    )
    assert missing.status_code == 422 and "comment" in missing.json()["error"]["fields"]
    review = await client.post(
        f"/api/cnf/cases/{assignment_id}/reviews",
        json={
            "version_id": version_id,
            "status": "CORRECTION_REQUIRED",
            "comment": "HS code differs from the invoice.",
        },
        headers=p.agent_h,
    )
    assert review.status_code == 201, review.text
    note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.exporter.id, Notification.kind == "document_review"
        )
    )
    assert note is not None and note.title == "Correction required: Proforma Invoice (PI)"
    assert "HS code differs" in note.body
    listing = await client.get(
        f"/api/exporter/documents?import_request_id={request_id}", headers=p.exporter_h
    )
    own = next(d for d in listing.json()["documents"] if d["origin"] == "OWN")
    assert own["status"] == "RESUBMISSION_REQUIRED"

    # Importer documents are reviewed too; the importer is notified.
    invoice = next(d for d in workspace["documents"] if d["origin"] == "IMPORTER")
    ok = await client.post(
        f"/api/cnf/cases/{assignment_id}/reviews",
        json={"version_id": invoice["current_version"]["id"], "status": "REVIEWED"},
        headers=p.agent_h,
    )
    assert ok.status_code == 201
    assert (
        await db.scalar(
            select(func.count()).where(
                Notification.recipient_id == p.importer.id, Notification.kind == "document_review"
            )
        )
        == 1
    )

    # A new importer version needs a fresh review; the earlier review stays on v1.
    replaced = await upload(
        client, p.importer_h, request_id, invoice["document_type"], replace=invoice["document_id"]
    )
    assert replaced.status_code == 200, replaced.text
    again = (
        await client.get(f"/api/cnf/cases/{assignment_id}/documents", headers=p.agent_h)
    ).json()
    updated = next(d for d in again["documents"] if d["document_id"] == invoice["document_id"])
    assert updated["needs_review"] is True and updated["current_version"]["version"] == 2
    assert updated["versions"][1]["reviews"][0]["status"] == "REVIEWED"

    # Versions of other orders, or unshared exporter documents, can't be reviewed.
    other_request, _ = await _order_with_agent(client, p, title="Other goods")
    foreign = await _exporter_upload(client, p, other_request, "Proforma Invoice (PI)")
    assert (
        await client.post(
            f"/api/cnf/cases/{assignment_id}/reviews",
            json={"version_id": foreign["current_version"]["id"], "status": "REVIEWED"},
            headers=p.agent_h,
        )
    ).status_code == 404


async def test_built_in_bill_of_entry_draft_uses_shared_exporter_documents(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    """Without an external AI service the built-in drafter fills the Bill of Entry from the
    importer's documents, the exporter documents shared with the agent and the order record;
    unknown fields stay pending and disagreeing documents are flagged."""
    p = await setup_parties(client, db)
    request_id, assignment_id = await _order_with_agent(client, p)
    invoice = await upload(
        client, p.importer_h, request_id, "Commercial Invoice", make_pdf(INVOICE_LINES)
    )
    assert invoice.status_code == 200, invoice.text
    packing = await _exporter_upload(
        client,
        p,
        request_id,
        "Packing List",
        make_pdf([line.replace("20 MT", "18 MT") for line in PACKING_LINES]),
    )
    draft_url = f"/api/assignments/{assignment_id}/bill-of-entry"

    async def generate() -> dict[str, Any]:
        queued = await client.post(f"{draft_url}/ai-draft", headers=p.agent_h)
        assert queued.status_code in (200, 201, 202), queued.text
        drafts = (await client.get(draft_url, headers=p.agent_h)).json()
        latest: dict[str, Any] = max(drafts, key=lambda d: d["version"])
        return latest

    # Not shared yet: only the importer's invoice is used.
    first = await generate()
    assert first["kind"] == "AI_DRAFT"
    assert {d["party"] for d in first["based_on"]} == {"IMPORTER"}
    fields = {f["key"]: f for f in first["fields"]}
    assert fields["invoiceNumber"]["value"] == "CI-2026-0457"
    assert fields["invoiceNumber"]["sourceDocument"] == "Commercial Invoice"
    assert fields["currency"]["value"] == "USD"
    assert fields["customsOffice"]["sourceDocument"] == "Order record"
    assert fields["packages"]["value"] == ""  # nothing shows it: pending, not invented
    pending = {m["field"] for m in first["missing_information"]}
    assert {"Number and kind of packages", "Incoterms"} <= pending

    shared = await client.post(
        f"/api/documents/{packing['id']}/share",
        json={"recipient_id": str(p.agent.id)},
        headers=p.exporter_h,
    )
    assert shared.status_code == 201, shared.text
    second = await generate()
    assert [d["fileName"] for d in second["based_on"] if d["party"] == "EXPORTER"] == ["doc.pdf"]
    fields = {f["key"]: f for f in second["fields"]}
    assert fields["packages"]["value"] == "400"
    assert fields["packages"]["sourceDocument"] == "Packing List (exporter)"
    assert fields["netWeight"]["value"]
    flagged = {i["field"] for i in second["inconsistencies"]}
    assert "Quantity and unit" in flagged  # invoice 20 MT vs packing list 18 MT

    # A revoked share is no longer used.
    revoked = await client.patch(
        f"/api/documents/shared/{shared.json()['id']}/revoke", headers=p.exporter_h
    )
    assert revoked.status_code in (200, 204), revoked.text
    third = await generate()
    assert {d["party"] for d in third["based_on"]} == {"IMPORTER"}
