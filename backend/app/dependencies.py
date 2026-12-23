from __future__ import annotations

import uuid
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import IntegrationConnection, RelationshipCategory, User
from app.security import decode_access_token
from app.services.billing import get_or_create_user_subscription

bearer_scheme = HTTPBearer(auto_error=False)


DEFAULT_CATEGORIES = [
    ("Close Professional", "close-professional", 10, 1.5, "indigo"),
    ("Professional Acquaintance", "professional-acquaintance", 30, 1.0, "sky"),
    ("Mentor", "mentor", 21, 1.6, "amber"),
    ("Friend", "friend", 14, 1.4, "emerald"),
    ("Family", "family", 7, 1.8, "rose"),
    ("Recruiter / Opportunity", "recruiter", 45, 1.1, "violet"),
    ("Professor / Academic", "professor", 30, 1.3, "teal"),
]

SUPPORTED_PROVIDERS = [
    "google_calendar",
    "gmail",
    "google_contacts",
    "outlook",
    "whatsapp",
    "linkedin",
]


def seed_user_defaults(db: Session, user: User) -> None:
    """Create default relationship categories, integration records, and Free plan subscription."""
    for name, slug, interval, weight, color in DEFAULT_CATEGORIES:
        db.add(
            RelationshipCategory(
                user_id=user.id,
                name=name,
                slug=slug,
                default_interval_days=interval,
                importance_weight=weight,
                color_token=color,
                is_system=True,
            )
        )
    for provider in SUPPORTED_PROVIDERS:
        db.add(
            IntegrationConnection(
                user_id=user.id,
                provider=provider,
                status="disconnected",
                scopes=[],
                auto_sync_enabled=False,
            )
        )
    db.flush()
    get_or_create_user_subscription(db, user)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT token, token_version, and load the authenticated User."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials required.",
        )
    payload = decode_access_token(credentials.credentials)
    if not payload or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
        )
    try:
        user_uuid = uuid.UUID(payload["sub"])
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token subject.",
        ) from exc

    user = db.scalar(select(User).where(User.id == user_uuid))
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found.",
        )
    token_ver = payload.get("tv")
    if token_ver is not None and int(token_ver) != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been signed out. Please sign in again.",
        )
    return user


def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    """Require administrative role for platform-wide BI and operations endpoints."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )
    return current_user
