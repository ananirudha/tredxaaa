"""Runs the cross-document checks for a shipment and applies the results.

A document is VERIFIED only when it was read by AI and took part in at least one passing check
with no open problems. Readiness and the Documents review stage follow from that. C&F clearance
is never touched here: passing checks does not clear goods through customs.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.models import (
    Document,
    DocumentExtraction,
    DocumentType,
    DocumentVersion,
    EventSource,
    FindingAcknowledgement,
    FindingSeverity,
    MilestoneStatus,
    ProcessingStatus,
    Shipment,
    ShipmentMilestone,
    TimelineStage,
    VerificationFinding,
    VerificationRun,
    VerificationStatus,
)
from app.services import activity, audit
from app.services.verification_rules import DocInput, FieldValue, run_checks

RULES_VERSION = "2026.12.1"


def now() -> datetime:
    return datetime.now(UTC)


def latest_run(db: Session, shipment_id: uuid.UUID) -> VerificationRun | None:
    return db.scalar(
        select(VerificationRun)
        .where(VerificationRun.shipment_id == shipment_id)
        .order_by(VerificationRun.created_at.desc())
        .limit(1)
    )


def verify_shipment(
    db: Session, shipment: Shipment, trigger: str, user_id: uuid.UUID | None = None
) -> VerificationRun:
    docs = db.scalars(
        select(Document).where(Document.shipment_id == shipment.id, Document.deleted_at.is_(None))
    ).all()
    types = {t.id: t for t in db.scalars(select(DocumentType))}
    readable = [d for d in docs if d.current_version_id and d.processing_status == ProcessingStatus.PROCESSED]
    extractions = {
        e.document_version_id: e
        for e in db.scalars(
            select(DocumentExtraction).where(
                DocumentExtraction.document_version_id.in_(
                    [d.current_version_id for d in readable] or [uuid.uuid4()]
                )
            )
        )
    }
    inputs = [
        DocInput(
            document_id=str(d.id),
            version_id=str(d.current_version_id),
            type_code=types[d.document_type_id].code,
            type_name=types[d.document_type_id].name,
            fields={
                f["key"]: FieldValue(value=f["value"], page=f.get("page"), quote=f.get("quote"))
                for f in extractions[d.current_version_id].fields
            },
        )
        for d in readable
        if d.current_version_id in extractions
    ]
    results = run_checks(
        inputs, {"hs_code": shipment.hs_code, "port_of_discharge": shipment.port_of_discharge}
    )
    # fingerprint -> accepted in a human review? Importer acceptances only clear "needs a check";
    # a mismatch is cleared only by the C&F reviewer in a paid review.
    acknowledged = dict(
        db.execute(
            select(
                FindingAcknowledgement.fingerprint, FindingAcknowledgement.review_request_id.is_not(None)
            ).where(FindingAcknowledgement.shipment_id == shipment.id)
        ).all()
    )
    previous = latest_run(db, shipment.id)

    run = VerificationRun(
        company_id=shipment.company_id,
        shipment_id=shipment.id,
        trigger=trigger,
        triggered_by_user_id=user_id,
        rules_version=RULES_VERSION,
        document_version_ids=[i.version_id for i in inputs],
        created_at=now(),
    )
    counts = {"PASS": 0, "NEEDS_REVIEW": 0, "MISMATCH": 0, "ACKNOWLEDGED": 0}
    per_doc: dict[str, list[tuple[FindingSeverity, bool]]] = {}
    for position, result in enumerate(results):
        fingerprint = result.fingerprint()
        is_ack = fingerprint in acknowledged and (
            result.severity == FindingSeverity.NEEDS_REVIEW
            or (result.severity == FindingSeverity.MISMATCH and acknowledged[fingerprint])
        )
        counts["ACKNOWLEDGED" if is_ack else result.severity] += 1
        run.findings.append(
            VerificationFinding(
                position=position,
                check_code=result.check_code,
                field_label=result.field_label,
                severity=FindingSeverity(result.severity),
                title=result.title,
                message=result.message,
                evidence=[e.__dict__ for e in result.evidence],
                document_ids=result.document_ids,
                fingerprint=fingerprint,
                acknowledged=is_ack,
            )
        )
        for doc_id in result.document_ids:
            per_doc.setdefault(doc_id, []).append((FindingSeverity(result.severity), is_ack))
    run.summary = {**counts, "documents_compared": len(inputs)}
    db.add(run)

    for doc in docs:
        status = _document_status(doc, per_doc.get(str(doc.id), []))
        doc.verification_status = status
        if doc.current_version_id:
            version = db.get(DocumentVersion, doc.current_version_id)
            if version is not None:
                version.verification_status = status
    db.flush()
    _update_documents_review(db, shipment, counts["MISMATCH"])

    changed = previous is None or {k: previous.summary.get(k) for k in counts} != counts
    if changed and results:
        problems = counts["MISMATCH"] + counts["NEEDS_REVIEW"]
        activity.record(
            db,
            company_id=shipment.company_id,
            event_type="verification.completed",
            description=(
                f"Document checks for {shipment.reference}: "
                + (
                    f"{counts['MISMATCH']} mismatch(es), {counts['NEEDS_REVIEW']} to check"
                    if problems
                    else f"{counts['PASS'] + counts['ACKNOWLEDGED']} checks passed"
                )
            ),
            actor_label="Tradexa checks",
            shipment_id=shipment.id,
            target_type="shipment",
            target_id=shipment.id,
            notify=("HIGH", "Document mismatch found")
            if counts["MISMATCH"] > (previous.summary.get("MISMATCH", 0) if previous else 0)
            else None,
            details=counts,
        )
    db.commit()
    return run


def _document_status(doc: Document, results: list[tuple[FindingSeverity, bool]]) -> VerificationStatus:
    if doc.processing_status != ProcessingStatus.PROCESSED:
        return VerificationStatus.NOT_VERIFIED
    if any(sev == FindingSeverity.MISMATCH and not ack for sev, ack in results):
        return VerificationStatus.MISMATCH_DETECTED
    if any(sev == FindingSeverity.NEEDS_REVIEW and not ack for sev, ack in results):
        return VerificationStatus.NEEDS_REVIEW
    if results:
        return VerificationStatus.VERIFIED
    # Read, but nothing to compare it with yet.
    return VerificationStatus.PENDING


def _update_documents_review(db: Session, shipment: Shipment, mismatches: int) -> None:
    from app.services import documents as document_service
    from app.services import shipments as shipment_service

    readiness = document_service.compute_readiness(db, shipment)
    stage = db.scalar(
        select(ShipmentMilestone).where(
            ShipmentMilestone.shipment_id == shipment.id,
            ShipmentMilestone.stage == TimelineStage.DOCUMENTS_REVIEW,
        )
    )
    if stage is None:
        return
    complete = readiness.needed > 0 and readiness.ready == readiness.needed and mismatches == 0
    if complete and stage.status != MilestoneStatus.COMPLETED:
        shipment_service._set_milestone(
            db,
            stage,
            MilestoneStatus.COMPLETED,
            note="All needed documents passed Tradexa's cross-document checks",
            source=EventSource.SYSTEM,
            actor_user_id=None,
            occurred_at=now(),
        )
        activity.record(
            db,
            company_id=shipment.company_id,
            event_type="timeline.stage_updated",
            description=f"Documents review completed for {shipment.reference}",
            actor_label="Tradexa checks",
            shipment_id=shipment.id,
            target_type="shipment",
            target_id=shipment.id,
            details={"stage": TimelineStage.DOCUMENTS_REVIEW.value, "status": "COMPLETED"},
        )
    elif not complete and stage.status == MilestoneStatus.COMPLETED:
        # Only the checks complete this stage, so they reopen it when documents change.
        shipment_service._set_milestone(
            db,
            stage,
            MilestoneStatus.IN_PROGRESS,
            note="Reopened: documents changed or a check no longer passes",
            source=EventSource.SYSTEM,
            actor_user_id=None,
            occurred_at=now(),
        )


def reverify(db: Session, shipment_id: uuid.UUID, trigger: str, user_id: uuid.UUID | None = None) -> None:
    shipment = db.get(Shipment, shipment_id)
    if shipment is not None and shipment.archived_at is None:
        verify_shipment(db, shipment, trigger, user_id)


# ---------- API helpers ----------


def run_out(run: VerificationRun | None, db: Session | None = None) -> dict:
    if run is None:
        return {"run": None, "findings": []}
    accepted: dict[str, tuple[str, str | None]] = {}
    if db is not None:
        from app.models import ReviewRequest

        for fp, note, ref in db.execute(
            select(FindingAcknowledgement.fingerprint, FindingAcknowledgement.note, ReviewRequest.reference)
            .outerjoin(ReviewRequest, ReviewRequest.id == FindingAcknowledgement.review_request_id)
            .where(FindingAcknowledgement.shipment_id == run.shipment_id)
        ):
            accepted[fp] = (note, ref)
    return {
        "run": {
            "id": run.id,
            "created_at": run.created_at,
            "trigger": run.trigger,
            "rules_version": run.rules_version,
            "summary": run.summary,
        },
        "findings": [
            {
                "id": f.id,
                "check_code": f.check_code,
                "field_label": f.field_label,
                "severity": f.severity,
                "title": f.title,
                "message": f.message,
                "evidence": f.evidence,
                "document_ids": f.document_ids,
                "acknowledged": f.acknowledged,
                "accepted_note": accepted[f.fingerprint][0]
                if f.acknowledged and f.fingerprint in accepted
                else None,
                "accepted_in_review": accepted[f.fingerprint][1]
                if f.acknowledged and f.fingerprint in accepted
                else None,
            }
            for f in run.findings
        ],
    }


def get_for_shipment(db: Session, principal: Principal, shipment_id: uuid.UUID) -> dict:
    from app.services import shipments as shipment_service

    shipment = shipment_service.get_owned(db, principal, shipment_id)
    return run_out(latest_run(db, shipment.id), db)


def run_manually(db: Session, principal: Principal, shipment_id: uuid.UUID) -> dict:
    from app.services import shipments as shipment_service

    shipment = shipment_service.get_owned(db, principal, shipment_id)
    shipment_service._ensure_editable(shipment)
    return run_out(verify_shipment(db, shipment, "manual", principal.user.id), db)


def acknowledge(
    db: Session, principal: Principal, finding_id: uuid.UUID, note: str, meta: RequestMeta
) -> dict:
    from app.services import shipments as shipment_service

    row = db.execute(
        select(VerificationFinding, VerificationRun)
        .join(VerificationRun, VerificationRun.id == VerificationFinding.run_id)
        .where(VerificationFinding.id == finding_id, VerificationRun.company_id == principal.company_id)
    ).first()
    if row is None:
        raise not_found("Finding")
    finding, run = row
    shipment = shipment_service.get_owned(db, principal, run.shipment_id)
    shipment_service._ensure_editable(shipment)
    latest = latest_run(db, shipment.id)
    if latest is None or latest.id != run.id:
        raise AppError(409, "stale_finding", "The checks have run again since. Refresh and try again.")
    if finding.severity != FindingSeverity.NEEDS_REVIEW:
        raise AppError(
            409,
            "cannot_acknowledge",
            "Only 'needs a check' results can be accepted. "
            "A mismatch needs a corrected document or a human review.",
        )
    note = note.strip()
    if not note:
        raise AppError(422, "note_required", "Add a short note saying why this is fine.")
    exists = db.scalar(
        select(FindingAcknowledgement).where(
            FindingAcknowledgement.shipment_id == shipment.id,
            FindingAcknowledgement.fingerprint == finding.fingerprint,
        )
    )
    if exists is None:
        db.add(
            FindingAcknowledgement(
                company_id=principal.company_id,
                shipment_id=shipment.id,
                fingerprint=finding.fingerprint,
                check_code=finding.check_code,
                note=note[:1000],
                acknowledged_by_user_id=principal.user.id,
                acknowledged_at=now(),
            )
        )
    audit.record(
        db,
        "verification.finding_acknowledged",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
        details={"check": finding.check_code},
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="verification.finding_acknowledged",
        description=f"{finding.field_label} on {shipment.reference} accepted after review",
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
    )
    db.flush()
    return run_out(verify_shipment(db, shipment, "acknowledgement", principal.user.id), db)
