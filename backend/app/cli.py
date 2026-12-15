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


if __name__ == "__main__":
    cli()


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
