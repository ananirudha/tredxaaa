"""Outgoing email: Jinja2 templates rendered and sent with aiosmtplib after commit."""

import asyncio
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import aiosmtplib
import structlog
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import after_commit

log = structlog.get_logger(__name__)

_TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "email"
_env = Environment(
    loader=FileSystemLoader(_TEMPLATES),
    autoescape=select_autoescape(["html"]),
    enable_async=False,
)

# Keeps references to in-flight send tasks so they are not garbage-collected.
_pending: set[asyncio.Task[None]] = set()


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    template: str
    context: dict[str, Any]


def render(template: str, context: dict[str, Any]) -> str:
    return _env.get_template(template).render(**context)


def _build(mail: OutgoingEmail) -> EmailMessage:
    settings = get_settings()
    message = EmailMessage()
    message["From"] = settings.MAIL_FROM
    message["To"] = mail.to
    message["Subject"] = mail.subject
    context = {"subject": mail.subject, **mail.context}
    message.set_content(render(mail.template.replace(".html", ".txt"), context))
    message.add_alternative(render(mail.template, context), subtype="html")
    return message


async def deliver(mail: OutgoingEmail) -> None:
    settings = get_settings()
    try:
        await aiosmtplib.send(
            _build(mail),
            hostname=settings.SMTP_HOST,
            port=settings.SMTP_PORT,
            username=settings.SMTP_USERNAME,
            password=settings.SMTP_PASSWORD.get_secret_value() if settings.SMTP_PASSWORD else None,
            start_tls=settings.SMTP_STARTTLS,
            timeout=15,
        )
        log.info("email_sent", template=mail.template)
    except Exception as exc:
        log.error("email_send_failed", template=mail.template, error_type=type(exc).__name__)


async def dispatch(mail: OutgoingEmail) -> None:
    """Send in the background so the HTTP response does not wait for SMTP.

    Tests replace this function to capture mail instead.
    """
    task = asyncio.create_task(deliver(mail))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


def queue(db: AsyncSession, to: str, subject: str, template: str, **context: Any) -> None:
    """Send this email once the current transaction commits."""
    mail = OutgoingEmail(to=to, subject=subject, template=template, context=context)

    async def send() -> None:
        # Looked up at call time so tests can swap `dispatch`.
        from app.services import email_service

        await email_service.dispatch(mail)

    after_commit(db, send)
