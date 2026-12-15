"""Operator commands. Run with: uv run tradexa --help

These are how the C&F review partner, its reviewers and platform administrators are set up.
Nothing here invents company details: every name and email comes from the operator.
"""

import uuid

import typer
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import Company, CompanyKind, MemberRole
from app.services import auth as auth_service

cli = typer.Typer(no_args_is_help=True, help="Tradexa operator commands.")


@cli.command("create-company")
def create_company(
    kind: CompanyKind = typer.Option(..., help="IMPORTER, CNF, EXPORTER or PLATFORM"),
    name: str = typer.Option(..., help="Registered business name, exactly as it should appear."),
    contact_email: str | None = typer.Option(None),
    contact_phone: str | None = typer.Option(None),
    country: str | None = typer.Option(None, help="Two-letter country code, e.g. BD"),
) -> None:
    """Create a company record (for example the C&F review partner)."""
    with SessionLocal() as db:
        company = Company(
            kind=kind,
            name=name.strip(),
            contact_email=contact_email,
            contact_phone=contact_phone,
            country=country.upper() if country else None,
        )
        db.add(company)
        db.commit()
        typer.echo(f"Created {kind.value} company {company.name!r} with id {company.id}")


@cli.command("list-companies")
def list_companies(kind: CompanyKind | None = typer.Option(None)) -> None:
    with SessionLocal() as db:
        stmt = select(Company).where(Company.deleted_at.is_(None)).order_by(Company.created_at)
        if kind:
            stmt = stmt.where(Company.kind == kind)
        for company in db.scalars(stmt):
            typer.echo(f"{company.id}  {company.kind.value:<9} {company.name or '(no name yet)'}")


@cli.command("invite")
def invite(
    company_id: uuid.UUID = typer.Option(...),
    email: str = typer.Option(...),
    role: MemberRole = typer.Option(
        ..., help="CNF_REVIEWER, PLATFORM_ADMIN, IMPORTER_OWNER or IMPORTER_STAFF"
    ),
) -> None:
    """Invite a person into a company. Prints the one-time link so it can be shared if email is not set up."""
    with SessionLocal() as db:
        company = db.get(Company, company_id)
        if company is None or company.deleted_at is not None:
            raise typer.BadParameter("Company not found.")
        invitation, token = auth_service.create_invitation(
            db, company=company, email=email, role=role, invited_by=None, meta=None
        )
        sent = auth_service.send_invitation_email(company, invitation, token)
        link = f"{get_settings().app_base_url.rstrip('/')}/?invite_token={token}"
        typer.echo(f"Invitation created for {invitation.email} as {role.value}.")
        typer.echo("Email sent." if sent else "Email is not configured; share this one-time link privately:")
        if not sent:
            typer.echo(link)


@cli.command("worker")
def worker(
    once: bool = typer.Option(False, help="Process what is due now, then exit."),
    interval: float = typer.Option(3.0, help="Seconds to wait when the queue is empty."),
) -> None:
    """Run the AI document processing worker. Safe to run several at once."""
    import logging
    import time

    from app.services import ai_processing

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not get_settings().ai_configured:
        typer.echo("ANTHROPIC_API_KEY is not set: queued documents will be cancelled, not sent.")
    with SessionLocal() as db:
        ai_processing.recover_stuck_jobs(db)
    while True:
        with SessionLocal() as db:
            done = ai_processing.process_due_jobs(db)
        if once:
            typer.echo(f"Processed {done} job(s).")
            return
        if done == 0:
            time.sleep(interval)


def _minor(amount: str | None) -> int | None:
    """'1200' or '1,200.50' in major units -> minor units."""
    if amount is None:
        return None
    from decimal import Decimal, InvalidOperation

    try:
        value = Decimal(amount.replace(",", "").strip())
    except InvalidOperation as exc:
        raise typer.BadParameter(f"Not an amount: {amount!r}") from exc
    return int((value * 100).to_integral_value())


@cli.command("review-settings")
def review_settings(
    partner_company_id: uuid.UUID | None = typer.Option(
        None, help="The CNF company that does human reviews."
    ),
    price_per_document: str | None = typer.Option(None, help="Price for one document, in major units."),
    price_full_set: str | None = typer.Option(None, help="Price for a shipment's full set, in major units."),
    currency: str | None = typer.Option(None, help="Three-letter code. Default BDT."),
    payment_instructions: str | None = typer.Option(
        None, help="Shown to importers while payment is pending (how and where to pay)."
    ),
    turnaround_note: str | None = typer.Option(None, help="For example: usually within one business day."),
    access_days: int | None = typer.Option(None, help="Days the reviewer can open the documents. Default 7."),
    no_per_document: bool = typer.Option(False, help="Stop offering single-document review."),
    no_full_set: bool = typer.Option(False, help="Stop offering full-set review."),
) -> None:
    """Show or change the human review settings. With no options, prints the current settings."""
    from app.services import reviews

    clear = set()
    if no_per_document:
        clear.add("price_per_document_minor")
    if no_full_set:
        clear.add("price_full_set_minor")
    changes = {
        "partner_company_id": partner_company_id,
        "price_per_document_minor": _minor(price_per_document),
        "price_full_set_minor": _minor(price_full_set),
        "currency": currency,
        "payment_instructions": payment_instructions,
        "turnaround_note": turnaround_note,
        "access_days": access_days,
    }
    with SessionLocal() as db:
        if any(v is not None for v in changes.values()) or clear:
            try:
                reviews.configure(db, **changes, clear=clear)
            except ValueError as exc:
                raise typer.BadParameter(str(exc)) from exc
        row = reviews.settings_row(db)
        if row is None:
            typer.echo("Human review is not configured.")
            return
        partner = db.get(Company, row.partner_company_id) if row.partner_company_id else None

        def money(v):
            return reviews.format_money(v, row.currency) if v else "not offered"

        typer.echo(f"Partner:          {partner.name if partner else '(not set)'}")
        typer.echo(f"Per document:     {money(row.price_per_document_minor)}")
        typer.echo(f"Full set:         {money(row.price_full_set_minor)}")
        typer.echo(f"Document access:  {row.access_days} days")
        typer.echo(f"Turnaround note:  {row.turnaround_note or '(none)'}")
        typer.echo(f"Payment info:     {row.payment_instructions or '(none)'}")
        offer = reviews.offer(db)
        typer.echo("Importers can order reviews." if offer.available else f"Not available: {offer.reason}")


@cli.command("list-reviews")
def list_reviews(status: str | None = typer.Option(None, help="For example PAYMENT_PENDING")) -> None:
    from app.models import ReviewStatus
    from app.services import reviews

    with SessionLocal() as db:
        for r in reviews.list_for_admin(db, ReviewStatus(status) if status else None):
            price = reviews.format_money(r.price.amount_minor, r.price.currency)
            typer.echo(f"{r.id}  {r.reference:<16} {r.status.value:<16} {price:>10}  {r.shipment_reference}")


@cli.command("confirm-review-payment")
def confirm_review_payment(
    request_id: uuid.UUID = typer.Option(..., help="Review id from list-reviews."),
    payment_reference: str = typer.Option(..., help="Receipt or transaction id of the payment you received."),
) -> None:
    """Record a payment you received. This sends the review to the partner's reviewers."""
    from app.core.errors import AppError
    from app.services import reviews

    with SessionLocal() as db:
        req = reviews.find_for_admin(db, request_id=request_id)
        if req is None:
            raise typer.BadParameter("Review not found.")
        try:
            out = reviews.confirm_payment(db, req, payment_reference, actor_user_id=None, meta=None)
        except AppError as exc:
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(f"{out.reference} is now {out.status.value}.")


@cli.command("cancel-review")
def cancel_review(
    request_id: uuid.UUID = typer.Option(...),
    reason: str | None = typer.Option(None),
) -> None:
    from app.core.errors import AppError
    from app.services import reviews

    with SessionLocal() as db:
        req = reviews.find_for_admin(db, request_id=request_id)
        if req is None:
            raise typer.BadParameter("Review not found.")
        try:
            out = reviews.cancel_by_admin(db, req, reason, actor_user_id=None, meta=None)
        except AppError as exc:
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(f"{out.reference} is now {out.status.value}.")


if __name__ == "__main__":
    cli()
