"""Global search across the importer's own records. Every query is scoped to the caller's company."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.models import (
    ClearanceCase,
    Document,
    DocumentType,
    DocumentVersion,
    ImportRequest,
    Order,
    Shipment,
)
from app.schemas.notifications import SearchResponse, SearchResult

PER_TYPE = 5


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search(db: Session, principal: Principal, query: str) -> SearchResponse:
    term = " ".join(query.split())[:100]
    pattern = _like(term)
    cid = principal.company_id

    def match(*cols):
        return or_(*(c.ilike(pattern, escape="\\") for c in cols))

    results: list[SearchResult] = []
    for s in db.scalars(
        select(Shipment)
        .where(
            Shipment.company_id == cid,
            Shipment.archived_at.is_(None),
            match(Shipment.reference, Shipment.title, Shipment.hs_code, Shipment.product_description),
        )
        .order_by(Shipment.created_at.desc())
        .limit(PER_TYPE)
    ):
        results.append(
            SearchResult(
                type="shipment",
                id=s.id,
                reference=s.reference,
                title=s.title,
                subtitle=s.status.value.replace("_", " ").capitalize(),
                shipment_id=s.id,
                page="Shipments",
            )
        )
    for o in db.scalars(
        select(Order)
        .where(
            Order.company_id == cid,
            match(Order.reference, Order.title, Order.exporter_name, Order.proforma_number, Order.hs_code),
        )
        .order_by(Order.created_at.desc())
        .limit(PER_TYPE)
    ):
        results.append(
            SearchResult(
                type="order",
                id=o.id,
                reference=o.reference,
                title=o.title,
                subtitle=o.exporter_name,
                shipment_id=o.shipment_id,
                page="Orders",
            )
        )
    for r in db.scalars(
        select(ImportRequest)
        .where(
            ImportRequest.company_id == cid,
            match(ImportRequest.reference, ImportRequest.title, ImportRequest.hs_code),
        )
        .order_by(ImportRequest.created_at.desc())
        .limit(PER_TYPE)
    ):
        results.append(
            SearchResult(
                type="import_request",
                id=r.id,
                reference=r.reference,
                title=r.title,
                subtitle=r.status.value.capitalize(),
                shipment_id=None,
                page="Requests",
            )
        )
    for doc, type_name, filename, ref in db.execute(
        select(Document, DocumentType.name, DocumentVersion.original_filename, Shipment.reference)
        .join(DocumentType, DocumentType.id == Document.document_type_id)
        .join(Shipment, Shipment.id == Document.shipment_id)
        .outerjoin(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .where(
            Document.company_id == cid,
            Document.deleted_at.is_(None),
            match(DocumentType.name, DocumentVersion.original_filename, Document.issuer, Shipment.reference),
        )
        .order_by(Document.created_at.desc())
        .limit(PER_TYPE)
    ).all():
        results.append(
            SearchResult(
                type="document",
                id=doc.id,
                reference=ref,
                title=type_name,
                subtitle=filename,
                shipment_id=doc.shipment_id,
                page="Documents",
            )
        )
    for c, ref in db.execute(
        select(ClearanceCase, Shipment.reference)
        .join(Shipment, Shipment.id == ClearanceCase.shipment_id)
        .where(
            ClearanceCase.company_id == cid,
            match(
                ClearanceCase.reference,
                ClearanceCase.agent_name,
                ClearanceCase.bill_of_entry_number,
                ClearanceCase.release_order_number,
            ),
        )
        .order_by(ClearanceCase.opened_at.desc())
        .limit(PER_TYPE)
    ).all():
        results.append(
            SearchResult(
                type="clearance",
                id=c.id,
                reference=c.reference,
                title=f"Clearance for {ref}",
                subtitle=c.agent_name,
                shipment_id=c.shipment_id,
                page="Clearance",
            )
        )
    return SearchResponse(query=term, results=results)
