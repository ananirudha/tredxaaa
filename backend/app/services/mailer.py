"""Outgoing email. Uses SMTP when configured; otherwise logs that a message was not sent.

Message bodies can contain one-time links, so they are never written to logs.
"""

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger("tradexa.mail")

# Tests replace this list to capture outgoing mail.
outbox: list[EmailMessage] | None = None


def send_email(to: str, subject: str, body: str) -> bool:
    settings = get_settings()
    message = EmailMessage()
    message["To"] = to
    message["From"] = settings.mail_from or "no-reply@localhost"
    message["Subject"] = subject
    message.set_content(body)

    if outbox is not None:
        outbox.append(message)
        return True
    if not settings.smtp_host or not settings.mail_from:
        logger.warning("Email not sent (SMTP_HOST and MAIL_FROM not configured): subject=%r", subject)
        return False
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        smtp.starttls()
        if settings.smtp_user and settings.smtp_password:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(message)
    return True
