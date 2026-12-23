from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Contact, FollowUpRecommendation, Interaction, User
from app.schemas import FollowUpAction, FollowUpOut
from app.security import encrypt_text
from app.services.audit import track_analytics_event
from app.services.intelligence import recalculate_contact_metrics, refresh_follow_ups_for_user

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])


def serialize_follow_up(rec: FollowUpRecommendation) -> FollowUpOut:
    contact = rec.contact
    return FollowUpOut(
        id=rec.id,
        contact_id=rec.contact_id,
        contact_name=contact.full_name if contact else "Unknown",
        contact_company=contact.company if contact else None,
        contact_category=contact.category.name if contact and contact.category else None,
        reason_code=rec.reason_code,
        reason_text=rec.reason_text,
        priority=rec.priority,
        recommended_for_date=rec.recommended_for_date,
        snoozed_until=rec.snoozed_until,
        status=rec.status,
        suggested_channel=rec.suggested_channel,
        engagement_score=contact.engagement_score if contact else 0.0,
        resolved_at=rec.resolved_at,
        created_at=rec.created_at,
    )


@router.get("", response_model=list[FollowUpOut])
def list_follow_ups(
    status_filter: str | None = Query(default="active", alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FollowUpOut]:
    stmt = (
        select(FollowUpRecommendation)
        .options(joinedload(FollowUpRecommendation.contact).joinedload(Contact.category))
        .where(FollowUpRecommendation.user_id == current_user.id)
    )
    if status_filter == "active":
        stmt = stmt.where(FollowUpRecommendation.status.in_(["pending", "snoozed", "rescheduled"]))
    elif status_filter and status_filter != "all":
        stmt = stmt.where(FollowUpRecommendation.status == status_filter)

    items = list(db.scalars(stmt))
    priority_rank = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda r: (r.status != "pending", priority_rank.get(r.priority, 1), r.recommended_for_date))
    return [serialize_follow_up(r) for r in items]


@router.post("/refresh", response_model=list[FollowUpOut])
def refresh_follow_ups(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FollowUpOut]:
    refresh_follow_ups_for_user(db, current_user)
    return list_follow_ups(status_filter="active", db=db, current_user=current_user)


@router.patch("/{recommendation_id}", response_model=FollowUpOut)
def act_on_follow_up(
    recommendation_id: uuid.UUID,
    payload: FollowUpAction,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FollowUpOut:
    rec = db.scalar(
        select(FollowUpRecommendation)
        .options(joinedload(FollowUpRecommendation.contact).joinedload(Contact.category))
        .where(
            FollowUpRecommendation.id == recommendation_id,
            FollowUpRecommendation.user_id == current_user.id,
        )
    )
    if not rec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Follow-up recommendation not found.")

    now = datetime.now(timezone.utc)
    today = date.today()

    if payload.action == "complete":
        rec.status = "completed"
        rec.resolved_at = now
        track_analytics_event(db, "follow_up_completed", user_id=current_user.id)
        if payload.log_interaction and rec.contact:
            db.add(
                Interaction(
                    user_id=current_user.id,
                    contact_id=rec.contact_id,
                    interaction_type="message" if rec.suggested_channel in ("message", "whatsapp", "linkedin") else "call",
                    channel=rec.suggested_channel,
                    subject="Follow-up completed",
                    notes_enc=encrypt_text(payload.interaction_notes or f"Completed follow-up: {rec.reason_text}"),
                    occurred_at=now,
                    source="manual",
                )
            )
            db.flush()
            recalculate_contact_metrics(db, rec.contact, now=now)
    elif payload.action == "snooze":
        days = payload.snooze_days or 3
        rec.status = "snoozed"
        rec.snoozed_until = today + timedelta(days=days)
        rec.recommended_for_date = rec.snoozed_until
    elif payload.action == "reschedule":
        if not payload.reschedule_date:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="reschedule_date is required.")
        rec.status = "rescheduled"
        rec.recommended_for_date = payload.reschedule_date
        rec.snoozed_until = payload.reschedule_date
    elif payload.action == "dismiss":
        rec.status = "dismissed"
        rec.resolved_at = now
    elif payload.action == "reprioritize":
        if not payload.priority:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="priority is required.")
        rec.priority = payload.priority

    db.commit()
    db.refresh(rec)
    return serialize_follow_up(rec)
