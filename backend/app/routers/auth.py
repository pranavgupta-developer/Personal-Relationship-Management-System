from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user, seed_user_defaults
from app.models import User
from app.schemas import AuthTokenOut, UserLogin, UserOut, UserRegister, UserUpdate
from app.security import create_access_token, hash_password, verify_password
from app.seed import seed_demo_network
from app.services.events import seed_holiday_presets

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=AuthTokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegister, db: Session = Depends(get_db)) -> AuthTokenOut:
    existing = db.scalar(select(User).where(User.email == payload.email.lower()))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        timezone=payload.timezone or "Asia/Kolkata",
    )
    db.add(user)
    db.flush()
    seed_user_defaults(db, user)
    db.commit()
    db.refresh(user)

    if payload.seed_sample_data:
        seed_demo_network(db, user)
    else:
        seed_holiday_presets(db, user)

    token = create_access_token(str(user.id))
    return AuthTokenOut(access_token=token, user=UserOut.model_validate(user))


@router.post("/login", response_model=AuthTokenOut)
def login(payload: UserLogin, db: Session = Depends(get_db)) -> AuthTokenOut:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    token = create_access_token(str(user.id))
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
    db.commit()
    db.refresh(current_user)
    return UserOut.model_validate(current_user)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    db.delete(current_user)
    db.commit()
