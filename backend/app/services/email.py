from __future__ import annotations

import smtplib
import uuid
from email.message import EmailMessage

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailDeliveryLog


def send_email(
    db: Session,
    *,
    recipient_email: str,
    category: str,
    subject: str,
    body_text: str,
    user_id: uuid.UUID | None = None,
) -> EmailDeliveryLog:
    """
    Deliver transactional or notification email via configured Resend API or SMTP,
    or record to local_outbox when no external mail provider is configured.
    Never fabricates external provider success when delivery fails.
    """
    preview = body_text[:1000]
    provider = "local_outbox"
    status = "sent"
    error_message: str | None = None

    if settings.resend_api_key:
        provider = "resend"
        try:
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {settings.resend_api_key}"},
                json={
                    "from": settings.smtp_from_email,
                    "to": [recipient_email],
                    "subject": subject,
                    "text": body_text,
                },
                timeout=10.0,
            )
            resp.raise_for_status()
        except Exception as exc:
            status = "failed"
            error_message = str(exc)[:500]
    elif settings.smtp_host:
        provider = "smtp"
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = settings.smtp_from_email
            msg["To"] = recipient_email
            msg.set_content(body_text)

            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
                server.starttls()
                if settings.smtp_username and settings.smtp_password:
                    server.login(settings.smtp_username, settings.smtp_password)
                server.send_message(msg)
        except Exception as exc:
            status = "failed"
            error_message = str(exc)[:500]

    log = EmailDeliveryLog(
        user_id=user_id,
        recipient_email=recipient_email,
        category=category,
        subject=subject,
        body_preview=preview,
        provider=provider,
        status=status,
        error_message=error_message,
        attempts=1,
    )
    db.add(log)
    db.flush()
    return log
