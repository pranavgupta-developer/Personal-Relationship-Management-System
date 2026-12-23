from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import (
    Contact,
    ImportantEvent,
    Interaction,
    MessageDraft,
    RelationshipCategory,
    User,
)
from app.routers.contacts import serialize_contact
from app.schemas import (
    ContactInsightsOut,
    DraftGenerateRequest,
    DraftOut,
    DraftUpdateRequest,
    InsightsOverviewOut,
)
from app.security import encrypt_text
from app.services.ai_assistant import generate_contact_insights, generate_personalized_draft
from app.services.intelligence import (
    detect_missing_fields,
    get_effective_interval_days,
    recalculate_contact_metrics,
    recommend_reconnection_interval,
)

router = APIRouter(tags=["ai-and-insights"])


def _serialize_draft(draft: MessageDraft) -> DraftOut:
    return DraftOut(
        id=draft.id,
        contact_id=draft.contact_id,
        contact_name=draft.contact.full_name if draft.contact else None,
        event_id=draft.event_id,
        occasion=draft.occasion,
        tone=draft.tone,
        subject=draft.subject,
        body=draft.body,
        context_used=draft.context_used or [],
        generation_mode=draft.generation_mode,
        status=draft.status,
        approved_at=draft.approved_at,
        sent_at=draft.sent_at,
        created_at=draft.created_at,
    )


@router.get("/ai/drafts", response_model=list[DraftOut])
def list_drafts(
    status_filter: str | None = Query(default=None, alias="status"),
    contact_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DraftOut]:
    stmt = (
        select(MessageDraft)
        .options(joinedload(MessageDraft.contact))
        .where(MessageDraft.user_id == current_user.id)
    )
    if status_filter:
        stmt = stmt.where(MessageDraft.status == status_filter)
    if contact_id:
        stmt = stmt.where(MessageDraft.contact_id == contact_id)
    stmt = stmt.order_by(MessageDraft.created_at.desc())
    return [_serialize_draft(d) for d in db.scalars(stmt)]


@router.post("/ai/drafts/generate", response_model=DraftOut, status_code=status.HTTP_201_CREATED)
def generate_draft(
    payload: DraftGenerateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DraftOut:
    contact = db.scalar(
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.id == payload.contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    event = None
    if payload.event_id:
        event = db.scalar(
            select(ImportantEvent).where(
                ImportantEvent.id == payload.event_id,
                ImportantEvent.user_id == current_user.id,
            )
        )

    result = generate_personalized_draft(
        db=db,
        contact=contact,
        occasion=payload.occasion,
        tone=payload.tone,
        event=event,
        extra_goal=payload.extra_goal,
    )

    draft = MessageDraft(
        user_id=current_user.id,
        contact_id=contact.id,
        event_id=event.id if event else None,
        occasion=payload.occasion,
        tone=payload.tone,
        subject=result["subject"],
        body=result["body"],
        context_used=result["context_used"],
        generation_mode=result["generation_mode"],
        status="draft",
    )
    db.add(draft)
    db.commit()
    loaded = db.scalar(
        select(MessageDraft).options(joinedload(MessageDraft.contact)).where(MessageDraft.id == draft.id)
    )
    return _serialize_draft(loaded or draft)


@router.patch("/ai/drafts/{draft_id}", response_model=DraftOut)
def update_draft(
    draft_id: uuid.UUID,
    payload: DraftUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DraftOut:
    draft = db.scalar(
        select(MessageDraft)
        .options(joinedload(MessageDraft.contact))
        .where(MessageDraft.id == draft_id, MessageDraft.user_id == current_user.id)
    )
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")

    if payload.subject is not None:
        draft.subject = payload.subject
    draft.body = payload.body
    if payload.tone is not None:
        draft.tone = payload.tone
    db.commit()
    db.refresh(draft)
    return _serialize_draft(draft)


@router.post("/ai/drafts/{draft_id}/approve", response_model=DraftOut)
def approve_draft(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DraftOut:
    draft = db.scalar(
        select(MessageDraft)
        .options(joinedload(MessageDraft.contact))
        .where(MessageDraft.id == draft_id, MessageDraft.user_id == current_user.id)
    )
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")
    draft.status = "approved"
    draft.approved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(draft)
    return _serialize_draft(draft)


@router.post("/ai/drafts/{draft_id}/mark-sent", response_model=DraftOut)
def mark_draft_sent(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DraftOut:
    draft = db.scalar(
        select(MessageDraft)
        .options(joinedload(MessageDraft.contact).joinedload(Contact.category))
        .where(MessageDraft.id == draft_id, MessageDraft.user_id == current_user.id)
    )
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")
    if draft.status != "approved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit approval is required before marking a message as sent.",
        )

    now = datetime.now(timezone.utc)
    draft.status = "sent"
    draft.sent_at = now
    if draft.contact:
        db.add(
            Interaction(
                user_id=current_user.id,
                contact_id=draft.contact_id,
                interaction_type="email" if draft.contact.preferred_channel == "email" else "message",
                channel=draft.contact.preferred_channel,
                subject=draft.subject or draft.occasion,
                notes_enc=encrypt_text(draft.body),
                occurred_at=now,
                source="manual",
            )
        )
        db.flush()
        recalculate_contact_metrics(db, draft.contact, now=now)
    db.commit()
    db.refresh(draft)
    return _serialize_draft(draft)


@router.get("/ai/insights/{contact_id}", response_model=ContactInsightsOut)
def get_contact_insights(
    contact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactInsightsOut:
    contact = db.scalar(
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.id == contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    interactions = list(
        db.scalars(
            select(Interaction)
            .where(Interaction.contact_id == contact.id)
            .order_by(Interaction.occurred_at.desc())
        )
    )
    ai_data = generate_contact_insights(db, contact)
    return ContactInsightsOut(
        contact_id=contact.id,
        contact_name=contact.full_name,
        engagement_score=contact.engagement_score,
        engagement_breakdown=contact.engagement_breakdown or {},
        relationship_status=contact.relationship_status,
        effective_interval_days=get_effective_interval_days(contact),
        recommended_interval_days=recommend_reconnection_interval(contact, interactions),
        interaction_summary=ai_data["summary"],
        conversation_starters=ai_data["starters"],
        missing_fields=detect_missing_fields(contact),
        context_used=ai_data["context_used"],
        generation_mode=ai_data["generation_mode"],
    )


@router.get("/insights/overview", response_model=InsightsOverviewOut)
def get_insights_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> InsightsOverviewOut:
    contacts = list(
        db.scalars(
            select(Contact)
            .options(joinedload(Contact.category))
            .where(Contact.user_id == current_user.id, Contact.is_archived.is_(False))
        )
    )
    categories = list(
        db.scalars(
            select(RelationshipCategory).where(RelationshipCategory.user_id == current_user.id)
        )
    )
    active = sum(1 for c in contacts if c.relationship_status == "active")
    needs_att = sum(1 for c in contacts if c.relationship_status == "needs_attention")
    inactive = sum(1 for c in contacts if c.relationship_status == "inactive")
    dormant = sum(1 for c in contacts if c.relationship_status == "dormant")
    avg_score = round(sum(c.engagement_score for c in contacts) / len(contacts), 1) if contacts else 0.0

    cat_dist = []
    for cat in categories:
        cat_contacts = [c for c in contacts if c.category_id == cat.id]
        cat_avg = round(sum(c.engagement_score for c in cat_contacts) / len(cat_contacts), 1) if cat_contacts else 0.0
        cat_dist.append(
            {
                "category_id": str(cat.id),
                "name": cat.name,
                "default_interval_days": cat.default_interval_days,
                "color_token": cat.color_token,
                "count": len(cat_contacts),
                "avg_engagement_score": cat_avg,
            }
        )

    inactive_contacts = [
        serialize_contact(c)
        for c in sorted(
            [c for c in contacts if c.relationship_status in ("inactive", "dormant", "needs_attention")],
            key=lambda x: (x.engagement_score, -x.importance_level),
        )[:12]
    ]

    missing_info = []
    for c in contacts:
        missing = detect_missing_fields(c)
        if missing:
            missing_info.append(
                {
                    "contact_id": str(c.id),
                    "full_name": c.full_name,
                    "missing_fields": missing,
                }
            )

    return InsightsOverviewOut(
        total_contacts=len(contacts),
        active_count=active,
        needs_attention_count=needs_att,
        inactive_count=inactive,
        dormant_count=dormant,
        average_engagement_score=avg_score,
        category_distribution=cat_dist,
        inactive_contacts=inactive_contacts,
        contacts_missing_info=missing_info[:15],
    )
