from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Contact, FollowUpRecommendation, Interaction, User
from app.schemas import InteractionCreate, InteractionOut, InteractionUpdate
from app.security import decrypt_text, encrypt_text
from app.services.intelligence import recalculate_contact_metrics, refresh_follow_ups_for_user

router = APIRouter(prefix="/interactions", tags=["interactions"])


def _serialize_interaction(item: Interaction) -> InteractionOut:
    return InteractionOut(
        id=item.id,
        contact_id=item.contact_id,
        contact_name=item.contact.full_name if item.contact else None,
        interaction_type=item.interaction_type,
        channel=item.channel,
        subject=item.subject,
        notes=decrypt_text(item.notes_enc),
        follow_up_action=item.follow_up_action,
        occurred_at=item.occurred_at,
        duration_minutes=item.duration_minutes,
        source=item.source,
        created_at=item.created_at,
    )


@router.get("", response_model=list[InteractionOut])
def list_interactions(
    contact_id: uuid.UUID | None = Query(default=None),
    interaction_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[InteractionOut]:
    stmt = (
        select(Interaction)
        .options(joinedload(Interaction.contact))
        .where(Interaction.user_id == current_user.id)
    )
    if contact_id:
        stmt = stmt.where(Interaction.contact_id == contact_id)
    if interaction_type:
        stmt = stmt.where(Interaction.interaction_type == interaction_type)
    stmt = stmt.order_by(Interaction.occurred_at.desc()).limit(limit)
    items = list(db.scalars(stmt))
    return [_serialize_interaction(i) for i in items]


@router.post("", response_model=InteractionOut, status_code=status.HTTP_201_CREATED)
def create_interaction(
    payload: InteractionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> InteractionOut:
    contact = db.scalar(
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.id == payload.contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    occurred_at = payload.occurred_at or datetime.now(timezone.utc)
    item = Interaction(
        user_id=current_user.id,
        contact_id=contact.id,
        interaction_type=payload.interaction_type,
        channel=payload.channel,
        subject=payload.subject,
        notes_enc=encrypt_text(payload.notes),
        follow_up_action=payload.follow_up_action,
        occurred_at=occurred_at,
        duration_minutes=payload.duration_minutes,
        source="manual",
    )
    db.add(item)
    db.flush()

    # Resolve pending overdue recommendations automatically when an interaction is logged
    pending_overdue = list(
        db.scalars(
            select(FollowUpRecommendation).where(
                FollowUpRecommendation.user_id == current_user.id,
                FollowUpRecommendation.contact_id == contact.id,
                FollowUpRecommendation.status == "pending",
                FollowUpRecommendation.reason_code.in_(["overdue_interval", "milestone_reconnect"]),
            )
        )
    )
    for rec in pending_overdue:
        rec.status = "completed"
        rec.resolved_at = datetime.now(timezone.utc)

    recalculate_contact_metrics(db, contact)
    db.commit()
    refresh_follow_ups_for_user(db, current_user)

    loaded = db.scalar(
        select(Interaction).options(joinedload(Interaction.contact)).where(Interaction.id == item.id)
    )
    return _serialize_interaction(loaded or item)


@router.patch("/{interaction_id}", response_model=InteractionOut)
def update_interaction(
    interaction_id: uuid.UUID,
    payload: InteractionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> InteractionOut:
    item = db.scalar(
        select(Interaction)
        .options(joinedload(Interaction.contact))
        .where(Interaction.id == interaction_id, Interaction.user_id == current_user.id)
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interaction not found.")

    data = payload.model_dump(exclude_unset=True)
    if "notes" in data:
        item.notes_enc = encrypt_text(data.pop("notes"))
    for k, v in data.items():
        setattr(item, k, v)
    db.flush()
    if item.contact:
        recalculate_contact_metrics(db, item.contact)
    db.commit()
    db.refresh(item)
    return _serialize_interaction(item)


@router.delete("/{interaction_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_interaction(
    interaction_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    item = db.scalar(
        select(Interaction)
        .options(joinedload(Interaction.contact))
        .where(Interaction.id == interaction_id, Interaction.user_id == current_user.id)
    )
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interaction not found.")
    contact = item.contact
    db.delete(item)
    db.flush()
    if contact:
        recalculate_contact_metrics(db, contact)
    db.commit()
