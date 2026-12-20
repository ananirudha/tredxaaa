"""Human document checking: requester -> administrator -> assigned C&F agent -> administrator ->
requester, with the revision loop, several files at once, a C&F agent as the requester, and
the permission, fee and duplicate rules enforced by the server."""

from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApplicationStatus,
    HumanCheckEvent,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    Role,
    TradeDocumentVersion,
    VerificationStatus,
)
from tests.test_exporter_workspace import _exporter_upload, _order
from tests.trade_helpers import (
    PDF,
    Parties,
    accepted_assignment,
    auth_headers,
    create_request,
    make_application,
    make_user,
    setup_parties,
    upload,
    upload_required,
)

FEE = 125_000  # 1,250 BDT in poisha
CORRECTED = b"%PDF-1.7\n% corrected by the checker\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"


async def _checker(client: httpx.AsyncClient, db: AsyncSession) -> tuple[Any, dict[str, str]]:
    """A second approved C&F agent: the one the administrator assigns."""
    checker = await make_user(
        db,
        "checker@example.com",
        role=Role.CNF_AGENT,
        status=VerificationStatus.VERIFIED,
        company_name="Padma C&F Experts",
    )
    await make_application(
        db,
        checker,
        status=ApplicationStatus.APPROVED,
        reference="TRX-2026-910002",
        customs_station="Benapole Custom House",
    )
    return checker, await auth_headers(client, "checker@example.com")


async def _document_ids(client: httpx.AsyncClient, p: Parties, request_id: str) -> list[str]:
    listed = await client.get(f"/api/import-requests/{request_id}/documents", headers=p.importer_h)
    assert listed.status_code == 200, listed.text
    return [d["id"] for d in listed.json()["documents"]]


async def _submit(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    document_ids: list[str],
    *,
    expected_total: int | None = None,
    key: str | None = None,
    **extra: Any,
) -> httpx.Response:
    body = {
        "document_ids": document_ids,
        "method": "bKash",
        "expected_total": FEE * len(document_ids) if expected_total is None else expected_total,
        **extra,
    }
    headers = {**headers, **({"Idempotency-Key": key} if key else {})}
    return await client.post("/api/human-checks", json=body, headers=headers)


async def _notifications(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> list[dict[str, Any]]:
    response = await client.get("/api/notifications", headers=headers)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def _assign(
    client: httpx.AsyncClient, p: Parties, request_id: str, agent_id: Any, **extra: Any
) -> httpx.Response:
    return await client.post(
        f"/api/admin/human-checks/{request_id}/assign",
        json={"agent_id": str(agent_id), **extra},
        headers=p.admin_h,
    )


async def test_full_workflow_with_revision(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    checker, checker_h = await _checker(client, db)
    order = await create_request(client, p.importer_h)
    response = await upload(client, p.importer_h, order["id"], "Commercial Invoice")
    assert response.status_code == 200, response.text
    [document_id] = await _document_ids(client, p, order["id"])

    config = await client.get("/api/human-checks/config", headers=p.importer_h)
    assert config.json()["fee_per_file"] == FEE
    assert config.json()["payment_test_mode"] is True
    quote = await client.post(
        "/api/human-checks/quote", json={"document_ids": [document_id]}, headers=p.importer_h
    )
    assert quote.status_code == 200, quote.text
    assert quote.json()["total"] == FEE

    # Submit -> paid (mock provider: recorded as a test payment) -> Awaiting Assignment.
    submitted = await _submit(client, p.importer_h, [document_id])
    assert submitted.status_code == 201, submitted.text
    body = submitted.json()
    assert body["total"] == FEE and body["payment_status"] == "SUCCEEDED"
    assert body["payment_is_test"] is True
    [request] = body["requests"]
    request_id = request["id"]
    assert request["reference"].startswith("HCR-")
    assert request["status"] == "AWAITING_ASSIGNMENT"
    assert [e["status"] for e in request["events"]] == ["SUBMITTED", "AWAITING_ASSIGNMENT"]
    assert request["corrected_file"] is None
    payment = await db.scalar(select(Payment).where(Payment.purpose == PaymentPurpose.HUMAN_CHECK))
    assert payment is not None and payment.amount_minor == FEE and payment.is_test

    # The administrator is notified and sees it in the queue.
    assert any(
        n["kind"] == "human_check_submitted" for n in await _notifications(client, p.admin_h)
    )
    queue = await client.get("/api/admin/human-checks", headers=p.admin_h)
    assert queue.status_code == 200, queue.text
    [row] = queue.json()["items"]
    assert row["requester_role"] == "Importer" and row["fee"] == FEE
    assert row["import_request_reference"] == order["reference"]
    assert queue.json()["counts"]["AWAITING_ASSIGNMENT"] == 1
    original = await client.get(f"/api/admin/human-checks/{request_id}/original", headers=p.admin_h)
    assert original.status_code == 200 and original.content == PDF

    # Assign to the checker with a deadline.
    agents = await client.get(
        f"/api/admin/human-checks/{request_id}/eligible-agents", headers=p.admin_h
    )
    assert {a["id"] for a in agents.json()} == {str(p.agent.id), str(checker.id)}
    assigned = await _assign(client, p, request_id, checker.id, deadline="2099-01-31")
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["status"] == "ASSIGNED"
    assert assigned.json()["assigned_agent"] == "Padma C&F Experts"
    again = await _assign(client, p, request_id, p.agent.id)
    assert again.status_code == 409  # no duplicate assignment

    # Only the assigned agent sees the assignment and can open the original.
    [task] = (await client.get("/api/human-check-assignments", headers=checker_h)).json()
    assert task["reference"].startswith("HCA-") and task["requester_role"] == "Importer"
    assert task["can_start"] is True
    assert (await client.get("/api/human-check-assignments", headers=p.agent_h)).json() == []
    other = await client.get(
        f"/api/human-check-assignments/{task['id']}/original", headers=p.agent_h
    )
    assert other.status_code == 404
    assert any(n["kind"] == "human_check_assigned" for n in await _notifications(client, checker_h))
    opened = await client.get(
        f"/api/human-check-assignments/{task['id']}/original", headers=checker_h
    )
    assert opened.status_code == 200 and opened.content == PDF

    started = await client.post(
        f"/api/human-check-assignments/{task['id']}/start", headers=checker_h
    )
    assert started.json()["status"] == "UNDER_REVIEW"

    async def send(notes: str, content: bytes = CORRECTED) -> httpx.Response:
        return await client.post(
            f"/api/human-check-assignments/{task['id']}/returns",
            data={"notes": notes},
            files={"file": ("invoice-corrected.pdf", content, "application/pdf")},
            headers=checker_h,
        )

    returned = await send("Fixed the invoice value and the missing L/C number.")
    assert returned.status_code == 200, returned.text
    assert returned.json()["status"] == "SUBMITTED_TO_ADMIN"
    assert (await send("Second file before a decision")).status_code == 409

    # Not visible to the requester yet.
    mine = (await client.get(f"/api/human-checks/{request_id}", headers=p.importer_h)).json()
    assert mine["status"] == "SUBMITTED_TO_ADMIN" and mine["corrected_file"] is None
    early = await client.get(f"/api/human-checks/{request_id}/corrected", headers=p.importer_h)
    assert early.status_code == 404

    # Administrator asks for more corrections.
    detail = (await client.get(f"/api/admin/human-checks/{request_id}", headers=p.admin_h)).json()
    assert detail["can_decide"] is True
    first_return = detail["returns"][0]
    assert first_return["notes"].startswith("Fixed the invoice value")
    file = await client.get(
        f"/api/admin/human-checks/{request_id}/returns/{first_return['id']}/file",
        headers=p.admin_h,
    )
    assert file.status_code == 200 and file.content == CORRECTED
    revision = await client.post(
        f"/api/admin/human-checks/{request_id}/returns/{first_return['id']}/request-revision",
        json={"reason": "The HS code on page 2 is still wrong."},
        headers=p.admin_h,
    )
    assert revision.status_code == 200, revision.text
    assert revision.json()["status"] == "REVISION_REQUIRED"
    task_now = (
        await client.get(f"/api/human-check-assignments/{task['id']}", headers=checker_h)
    ).json()
    assert task_now["returns"][0]["decision"] == "REVISION_REQUESTED"
    assert task_now["returns"][0]["decision_note"] == "The HS code on page 2 is still wrong."
    assert task_now["can_submit"] is True

    second = await send("Corrected the HS code as well.", CORRECTED + b"% v2\n")
    assert second.status_code == 200, second.text
    detail = (await client.get(f"/api/admin/human-checks/{request_id}", headers=p.admin_h)).json()
    assert [r["version"] for r in detail["returns"]] == [1, 2]
    accepted = await client.post(
        f"/api/admin/human-checks/{request_id}/returns/{detail['returns'][1]['id']}/accept",
        json={"note": "Looks good."},
        headers=p.admin_h,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "COMPLETED"

    # The requester is notified and can download both files.
    notes = await _notifications(client, p.importer_h)
    completed = [n for n in notes if n["kind"] == "human_check_completed"]
    assert len(completed) == 1
    assert completed[0]["body"].startswith(
        "Your human document checking request has been completed"
    )
    assert completed[0]["link"] == {"page": "Documents", "id": order["id"]}
    mine = (await client.get(f"/api/human-checks/{request_id}", headers=p.importer_h)).json()
    assert mine["status"] == "COMPLETED"
    # The requester's history never names the checker or quotes the administrator's notes.
    history_text = " ".join(e["note"] for e in mine["events"])
    assert "Padma" not in history_text and "HS code" not in history_text
    assert mine["corrected_file"]["filename"] == "invoice-corrected.pdf"
    corrected = await client.get(f"/api/human-checks/{request_id}/corrected", headers=p.importer_h)
    assert corrected.status_code == 200 and corrected.content == CORRECTED + b"% v2\n"
    kept = await client.get(f"/api/human-checks/{request_id}/original", headers=p.importer_h)
    assert kept.status_code == 200 and kept.content == PDF
    # The Document Center record itself is untouched: still one version.
    versions = await db.scalar(select(func.count()).select_from(TradeDocumentVersion))
    assert versions == 1
    # The agent sees the decision; their access to the original ended with the work.
    task_now = (
        await client.get(f"/api/human-check-assignments/{task['id']}", headers=checker_h)
    ).json()
    assert task_now["status"] == "COMPLETED" and task_now["returns"][1]["decision"] == "ACCEPTED"
    gone = await client.get(
        f"/api/human-check-assignments/{task['id']}/original", headers=checker_h
    )
    assert gone.status_code == 404
    history = list(
        await db.scalars(select(HumanCheckEvent.to_status).order_by(HumanCheckEvent.created_at))
    )
    assert [h.value for h in history] == [
        "SUBMITTED",
        "AWAITING_ASSIGNMENT",
        "ASSIGNED",
        "UNDER_REVIEW",
        "SUBMITTED_TO_ADMIN",
        "REVISION_REQUIRED",
        "SUBMITTED_TO_ADMIN",
        "COMPLETED",
    ]


async def test_multiple_files_fee_and_duplicates(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    order = await create_request(client, p.importer_h)
    await upload_required(client, p.importer_h, order["id"])
    await upload(client, p.importer_h, order["id"], "Commercial Invoice", filename="invoice-p2.pdf")
    ids = await _document_ids(client, p, order["id"])
    assert len(ids) == 3

    quote = await client.post(
        "/api/human-checks/quote", json={"document_ids": ids}, headers=p.importer_h
    )
    assert quote.json()["total"] == 3 * FEE and quote.json()["file_count"] == 3

    # The fee comes from the server: a different total or a client-supplied fee is refused.
    wrong = await _submit(client, p.importer_h, ids, expected_total=FEE)
    assert wrong.status_code == 409 and wrong.json()["error"]["code"] == "FEE_MISMATCH"
    sneaky = await client.post(
        "/api/human-checks",
        json={"document_ids": ids, "method": "bKash", "expected_total": 0, "fee": 0},
        headers=p.importer_h,
    )
    assert sneaky.status_code == 422

    first = await _submit(client, p.importer_h, ids, key="hc-batch-1")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["total"] == 3 * FEE and body["file_count"] == 3
    assert len({r["reference"] for r in body["requests"]}) == 3
    assert all(r["fee"] == FEE for r in body["requests"])
    payments = list(
        await db.scalars(select(Payment).where(Payment.purpose == PaymentPurpose.HUMAN_CHECK))
    )
    assert len(payments) == 1 and payments[0].amount_minor == 3 * FEE

    # Same key: the same submission, not a second charge. New key, same files: refused.
    replay = await _submit(client, p.importer_h, ids, key="hc-batch-1")
    assert replay.status_code == 201 and replay.json()["id"] == body["id"]
    duplicate = await _submit(client, p.importer_h, ids[:1], key="hc-batch-2")
    assert (
        duplicate.status_code == 409
        and duplicate.json()["error"]["code"] == "DUPLICATE_HUMAN_CHECK"
    )
    assert await db.scalar(select(func.count()).select_from(Payment)) == 1

    listed = await client.get(
        "/api/human-checks", params={"import_request_id": order["id"]}, headers=p.importer_h
    )
    assert len(listed.json()) == 3


async def test_payment_failure_cancels_and_allows_retry(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    order = await create_request(client, p.importer_h)
    await upload(client, p.importer_h, order["id"], "Commercial Invoice")
    ids = await _document_ids(client, p, order["id"])
    failed = await _submit(client, p.importer_h, ids, simulate_failure=True)
    assert failed.status_code == 402
    mine = (await client.get("/api/human-checks", headers=p.importer_h)).json()
    assert [r["status"] for r in mine] == ["CANCELLED"]
    assert mine[0]["payment_status"] == "FAILED"
    queue = (await client.get("/api/admin/human-checks", headers=p.admin_h)).json()
    cancelled_id = queue["items"][0]["id"]
    blocked = await _assign(client, p, cancelled_id, p.agent.id)
    assert blocked.status_code == 409
    retry = await _submit(client, p.importer_h, ids)
    assert retry.status_code == 201, retry.text
    statuses = {payment.status for payment in await db.scalars(select(Payment))}
    assert statuses == {PaymentStatus.FAILED, PaymentStatus.SUCCEEDED}


async def test_exporter_as_requester(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    checker, checker_h = await _checker(client, db)
    _, order_id = await _order(client, p)
    uploaded = await _exporter_upload(client, p, order_id, "Proforma Invoice (PI)")
    assert uploaded.status_code in (200, 201), uploaded.text
    document_id = uploaded.json()["id"]

    submitted = await _submit(client, p.exporter_h, [document_id])
    assert submitted.status_code == 201, submitted.text
    [request] = submitted.json()["requests"]
    request_id = request["id"]
    row = (await client.get("/api/admin/human-checks", headers=p.admin_h)).json()["items"][0]
    assert row["requester_role"] == "Exporter"
    assert row["requester_company"] == "Shenzhen Exports Co"

    agents = (
        await client.get(f"/api/admin/human-checks/{request_id}/eligible-agents", headers=p.admin_h)
    ).json()
    assert {a["id"] for a in agents} == {str(p.agent.id), str(checker.id)}
    assigned = await _assign(client, p, request_id, checker.id)
    assert assigned.status_code == 200, assigned.text
    [task] = (await client.get("/api/human-check-assignments", headers=checker_h)).json()
    assert task["requester_role"] == "Exporter"
    returned = await client.post(
        f"/api/human-check-assignments/{task['id']}/returns",
        data={"notes": "PI totals now match the order."},
        files={"file": ("pi-corrected.pdf", CORRECTED, "application/pdf")},
        headers=checker_h,
    )
    assert returned.status_code == 200, returned.text
    return_id = returned.json()["returns"][0]["id"]
    done = await client.post(
        f"/api/admin/human-checks/{request_id}/returns/{return_id}/accept",
        json={},
        headers=p.admin_h,
    )
    assert done.status_code == 200, done.text
    notes = await _notifications(client, p.exporter_h)
    completed = [n for n in notes if n["kind"] == "human_check_completed"]
    assert completed and completed[0]["link"] == {"page": "Documents", "id": order_id}
    corrected = await client.get(f"/api/human-checks/{request_id}/corrected", headers=p.exporter_h)
    assert corrected.status_code == 200 and corrected.content == CORRECTED
    # The importer of the order can't see the exporter's request, nor send the exporter's file.
    mine = await client.get(f"/api/human-checks/{request_id}", headers=p.importer_h)
    assert mine.status_code == 404
    assert (await _submit(client, p.importer_h, [document_id])).status_code == 404


async def test_cnf_agents_cannot_request_but_can_run_ai_check(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    order = await create_request(client, p.importer_h)
    await accepted_assignment(client, p, order["id"])
    ids = await _document_ids(client, p, order["id"])

    # Human checking is for importers and exporters only.
    refused = await _submit(client, p.agent_h, ids[:1])
    assert refused.status_code == 403
    assert (await client.get("/api/human-checks/config", headers=p.agent_h)).status_code == 200
    assert (await client.get("/api/human-checks", headers=p.agent_h)).status_code == 403

    # AI Check on an importer document of the accepted case.
    check = await client.post(f"/api/cnf/documents/{ids[0]}/ai-check", headers=p.agent_h)
    assert check.status_code == 202, check.text
    listed = await client.get(f"/api/import-requests/{order['id']}/documents", headers=p.importer_h)
    verified = next(d for d in listed.json()["documents"] if d["id"] == ids[0])
    assert verified["verification"] is not None
    # Not for the importer through this route, nor for a document outside the agent's cases.
    assert (
        await client.post(f"/api/cnf/documents/{ids[0]}/ai-check", headers=p.importer_h)
    ).status_code == 404
    other = await create_request(client, p.importer_h)
    await upload(client, p.importer_h, other["id"], "Commercial Invoice")
    [outside] = await _document_ids(client, p, other["id"])
    assert (
        await client.post(f"/api/cnf/documents/{outside}/ai-check", headers=p.agent_h)
    ).status_code == 404


async def test_permissions_and_withdrawal(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    checker, checker_h = await _checker(client, db)
    order = await create_request(client, p.importer_h)
    await upload(client, p.importer_h, order["id"], "Commercial Invoice")
    ids = await _document_ids(client, p, order["id"])

    # Other users can't send someone else's document: another importer, the order's exporter
    # (404, not theirs); a C&F agent can't request human checks at all (403).
    other_importer = await make_user(db, "other@example.com", role=Role.IMPORTER, company_name="X")
    other_h = await auth_headers(client, "other@example.com")
    assert other_importer
    for headers in (other_h, p.exporter_h):
        response = await _submit(client, headers, ids)
        assert response.status_code == 404, response.text
    assert (await _submit(client, p.agent_h, ids)).status_code == 403

    submitted = await _submit(client, p.importer_h, ids)
    request_id = submitted.json()["requests"][0]["id"]
    for path in ("", "/original", "/corrected"):
        response = await client.get(f"/api/human-checks/{request_id}{path}", headers=other_h)
        assert response.status_code == 404
    # Business users can't reach the administrator endpoints.
    for headers in (p.importer_h, checker_h):
        assert (await client.get("/api/admin/human-checks", headers=headers)).status_code == 403
        assert (
            await _assign(
                client, Parties(**{**p.__dict__, "admin_h": headers}), request_id, checker.id
            )
        ).status_code == 403
    # Only approved C&F agents can be assigned.
    assert (await _assign(client, p, request_id, p.exporter.id)).status_code == 422
    assert (
        await _assign(client, p, request_id, checker.id, deadline="2001-01-01")
    ).status_code == 422

    assigned = await _assign(client, p, request_id, checker.id)
    assignment_id = assigned.json()["assignments"][0]["id"]
    # Withdraw: the agent loses access, the request goes back to the queue.
    withdrawn = await client.post(
        f"/api/admin/human-checks/{request_id}/unassign",
        json={"reason": "Agent unavailable this week."},
        headers=p.admin_h,
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "AWAITING_ASSIGNMENT"
    assert (
        await client.get(f"/api/human-check-assignments/{assignment_id}", headers=checker_h)
    ).status_code == 404
    late = await client.post(
        f"/api/human-check-assignments/{assignment_id}/returns",
        data={"notes": "Too late"},
        files={"file": ("x.pdf", CORRECTED, "application/pdf")},
        headers=checker_h,
    )
    assert late.status_code == 404
    reassigned = await _assign(client, p, request_id, p.agent.id)
    assert reassigned.status_code == 200, reassigned.text
    assert [a["status"] for a in reassigned.json()["assignments"]] == ["CANCELLED", "ACTIVE"]

    # The agent's upload is validated like every other trade upload.
    [task] = (await client.get("/api/human-check-assignments", headers=p.agent_h)).json()
    bad = await client.post(
        f"/api/human-check-assignments/{task['id']}/returns",
        data={"notes": "Corrected"},
        files={"file": ("evil.pdf", b"MZ\x90\x00not a pdf", "application/pdf")},
        headers=p.agent_h,
    )
    assert bad.status_code == 415
    no_notes = await client.post(
        f"/api/human-check-assignments/{task['id']}/returns",
        data={"notes": " "},
        files={"file": ("x.pdf", CORRECTED, "application/pdf")},
        headers=p.agent_h,
    )
    assert no_notes.status_code == 422


@pytest.mark.parametrize("missing", ["method", "expected_total", "document_ids"])
async def test_submit_validation(client: httpx.AsyncClient, db: AsyncSession, missing: str) -> None:
    p = await setup_parties(client, db)
    body = {"document_ids": [], "method": "bKash", "expected_total": 0}
    body.pop(missing)
    response = await client.post("/api/human-checks", json=body, headers=p.importer_h)
    assert response.status_code == 422
