from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AnalyticsEvent, AuditLog


def log_audit_event(
    db: Session,
    action: str,
    user_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    request: Request | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Persist a security/compliance audit log entry without raising on failure."""
    ip = None
    if request is not None:
        forwarded = request.headers.get("x-forwarded-for")
        ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else None)

    db.add(
        AuditLog(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            ip_address=ip,
            metadata_json=metadata or {},
        )
    )


def track_analytics_event(
    db: Session,
    event_name: str,
    user_id: uuid.UUID | None = None,
    properties: dict[str, Any] | None = None,
) -> None:
    """Record a privacy-conscious product analytics event (no PII values)."""
    db.add(
        AnalyticsEvent(
            user_id=user_id,
            event_name=event_name,
            properties=properties or {},
        )
    )
