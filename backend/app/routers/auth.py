from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user, seed_user_defaults
from app.models import AuthToken, User
from app.schemas import (
    AuthTokenOut,
    ForgotPasswordRequest,
    GoogleAuthRequest,
    ResetPasswordRequest,
    UserLogin,
    UserOut,
    UserRegister,
    UserUpdate,
    VerifyEmailRequest,
)
from app.security import (
    create_access_token,
    hash_opaque_token,
    hash_password,
    verify_password,
)
from app.seed import seed_demo_network
from app.services.audit import log_audit_event, track_analytics_event
from app.services.email import send_email
from app.services.events import seed_holiday_presets
from app.services.rate_limit import client_ip, rate_limiter

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_verification_token(db: Session, user: User) -> str:
    raw_token = secrets.token_urlsafe(32)
    db.add(
        AuthToken(
            user_id=user.id,
            token_type="email_verify",
            token_hash=hash_opaque_token(raw_token),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=48),
        )
    )
    verify_url = f"{settings.app_base_url}/?verifyToken={raw_token}"
    send_email(
        db,
        user_id=user.id,
        recipient_email=user.email,
        category="verification",
        subject="Verify your KithAI email address",
        body_text=(
            f"Hi {user.full_name},\n\n"
            f"Welcome to KithAI! Please verify your email address using this link or token:\n"
            f"{verify_url}\n\nToken: {raw_token}\n"
        ),
    )
    return raw_token


@router.post("/register", response_model=AuthTokenOut, status_code=status.HTTP_201_CREATED)
def register(
    payload: UserRegister,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthTokenOut:
    rate_limiter.check("auth_register", client_ip(request), settings.rate_limit_auth_per_min)

    existing = db.scalar(select(User).where(User.email == payload.email.lower()))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    now = datetime.now(timezone.utc)
    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        timezone=payload.timezone or "Asia/Kolkata",
        preferred_language=payload.preferred_language or "en",
        privacy_consent_at=now if payload.privacy_consent else None,
    )
    db.add(user)
    db.flush()
    seed_user_defaults(db, user)
    raw_verify = _issue_verification_token(db, user)
    track_analytics_event(db, "user_registered", user_id=user.id, properties={"timezone": user.timezone})
    log_audit_event(db, "user.register", user_id=user.id, resource_type="user", resource_id=str(user.id), request=request)
    db.commit()
    db.refresh(user)

    if payload.seed_sample_data:
        seed_demo_network(db, user)
    else:
        seed_holiday_presets(db, user)

    token = create_access_token(str(user.id), token_version=user.token_version)
    return AuthTokenOut(
        access_token=token,
        user=UserOut.model_validate(user),
        verification_token_preview=raw_verify if settings.environment != "production" else None,
    )


@router.post("/login", response_model=AuthTokenOut)
def login(
    payload: UserLogin,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthTokenOut:
    rate_limiter.check("auth_login", client_ip(request), settings.rate_limit_auth_per_min)

    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        log_audit_event(
            db,
            "user.login_failed",
            request=request,
            metadata={"email": payload.email.lower()},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    log_audit_event(db, "user.login", user_id=user.id, resource_type="user", resource_id=str(user.id), request=request)
    track_analytics_event(db, "user_login", user_id=user.id)
    db.commit()

    token = create_access_token(str(user.id), token_version=user.token_version)
    return AuthTokenOut(access_token=token, user=UserOut.model_validate(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Revoke all active JWT tokens for this user by incrementing token_version."""
    current_user.token_version += 1
    log_audit_event(db, "user.logout", user_id=current_user.id, request=request)
    db.commit()


@router.post("/verify-email")
def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    tok = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_opaque_token(payload.token),
            AuthToken.token_type == "email_verify",
        )
    )
    if not tok or tok.used_at is not None or tok.expires_at < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification token is invalid or expired.",
        )
    user = db.scalar(select(User).where(User.id == tok.user_id))
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    user.email_verified = True
    tok.used_at = now
    log_audit_event(db, "user.email_verified", user_id=user.id, request=request)
    db.commit()
    return {"status": "verified"}


@router.post("/resend-verification")
def resend_verification(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str | None]:
    if current_user.email_verified:
        return {"status": "already_verified", "token_preview": None}
    raw_verify = _issue_verification_token(db, current_user)
    db.commit()
    return {
        "status": "sent",
        "token_preview": raw_verify if settings.environment != "production" else None,
    }


@router.post("/forgot-password")
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str | None]:
    rate_limiter.check("auth_forgot", client_ip(request), settings.rate_limit_auth_per_min)
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    preview: str | None = None
    if user:
        raw_reset = secrets.token_urlsafe(32)
        db.add(
            AuthToken(
                user_id=user.id,
                token_type="password_reset",
                token_hash=hash_opaque_token(raw_reset),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
            )
        )
        reset_url = f"{settings.app_base_url}/?resetToken={raw_reset}"
        send_email(
            db,
            user_id=user.id,
            recipient_email=user.email,
            category="password_reset",
            subject="Reset your KithAI password",
            body_text=(
                f"Hi {user.full_name},\n\n"
                f"Use this link or token to reset your KithAI password (valid for 2 hours):\n"
                f"{reset_url}\n\nToken: {raw_reset}\n"
            ),
        )
        log_audit_event(db, "user.password_reset_requested", user_id=user.id, request=request)
        db.commit()
        if settings.environment != "production":
            preview = raw_reset

    return {
        "status": "if_account_exists_email_sent",
        "reset_token_preview": preview,
    }


@router.post("/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    tok = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_opaque_token(payload.token),
            AuthToken.token_type == "password_reset",
        )
    )
    if not tok or tok.used_at is not None or tok.expires_at < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset token is invalid or expired.",
        )
    user = db.scalar(select(User).where(User.id == tok.user_id))
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    user.password_hash = hash_password(payload.new_password)
    user.token_version += 1  # Invalidate existing sessions
    tok.used_at = now
    log_audit_event(db, "user.password_reset_completed", user_id=user.id, request=request)
    db.commit()
    return {"status": "password_updated"}


@router.post("/google", response_model=AuthTokenOut)
def google_sign_in(
    payload: GoogleAuthRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthTokenOut:
    """Verify a Google ID token when PRM_GOOGLE_OAUTH_CLIENT_ID is configured."""
    if not settings.google_oauth_client_id:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Google Sign-In is not configured on this server (set PRM_GOOGLE_OAUTH_CLIENT_ID).",
        )

    try:
        resp = httpx.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": payload.id_token},
            timeout=10.0,
        )
        resp.raise_for_status()
        info = resp.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token verification failed.",
        ) from exc

    if info.get("aud") != settings.google_oauth_client_id or info.get("email_verified") != "true":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token audience or email verification check failed.",
        )

    email = str(info["email"]).lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user:
        user = User(
            email=email,
            full_name=str(info.get("name") or email.split("@")[0]),
            password_hash=hash_password(secrets.token_urlsafe(32)),
            email_verified=True,
            privacy_consent_at=datetime.now(timezone.utc),
        )
        db.add(user)
        db.flush()
        seed_user_defaults(db, user)
        seed_holiday_presets(db, user)
        track_analytics_event(db, "user_registered", user_id=user.id, properties={"provider": "google"})

    log_audit_event(db, "user.google_login", user_id=user.id, request=request)
    db.commit()
    db.refresh(user)
    token = create_access_token(str(user.id), token_version=user.token_version)
    return AuthTokenOut(access_token=token, user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)


@router.patch("/me", response_model=UserOut)
def update_me(
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UserOut:
    if payload.full_name is not None:
        current_user.full_name = payload.full_name.strip()
    if payload.timezone is not None:
        current_user.timezone = payload.timezone.strip()
    if payload.default_reminder_hour is not None:
        current_user.default_reminder_hour = payload.default_reminder_hour
    if payload.preferred_language is not None:
        current_user.preferred_language = payload.preferred_language.strip()
    if payload.default_tone is not None:
        current_user.default_tone = payload.default_tone.strip()
    if payload.notification_preferences is not None:
        current_user.notification_preferences = {
            **(current_user.notification_preferences or {}),
            **payload.notification_preferences,
        }
    if payload.ai_preferences is not None:
        current_user.ai_preferences = {
            **(current_user.ai_preferences or {}),
            **payload.ai_preferences,
        }
    db.commit()
    db.refresh(current_user)
    return UserOut.model_validate(current_user)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    log_audit_event(db, "user.account_deleted", user_id=current_user.id, request=request)
    db.delete(current_user)
    db.commit()
