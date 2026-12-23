from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import (
    Contact,
    FollowUpRecommendation,
    ImportantEvent,
    Interaction,
    MessageDraft,
    ReminderNotification,
    User,
)
from app.routers.contacts import serialize_contact
from app.routers.events import serialize_event
from app.routers.follow_ups import serialize_follow_up
from app.schemas import DashboardOut
from app.services.events import process_event_reminders, safe_zoneinfo
from app.services.intelligence import refresh_follow_ups_for_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
def get_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DashboardOut:
    # Ensure fresh deterministic state on dashboard view
    process_event_reminders(db, current_user)
    refresh_follow_ups_for_user(db, current_user)

    now = datetime.now(timezone.utc)
    today = now.astimezone(safe_zoneinfo(current_user.timezone)).date()

    contacts = list(
        db.scalars(
            select(Contact)
            .options(joinedload(Contact.category))
            .where(Contact.user_id == current_user.id, Contact.is_archived.is_(False))
        )
    )
    important_count = sum(1 for c in contacts if c.importance_level >= 4)
    inactive_list = [c for c in contacts if c.relationship_status in ("inactive", "dormant")]

    recently_contacted = sorted(
        [c for c in contacts if c.last_interaction_at is not None],
        key=lambda c: c.last_interaction_at or now,
        reverse=True,
    )[:6]

    pending_recs = list(
        db.scalars(
            select(FollowUpRecommendation)
            .options(joinedload(FollowUpRecommendation.contact).joinedload(Contact.category))
            .where(
                FollowUpRecommendation.user_id == current_user.id,
                FollowUpRecommendation.status == "pending",
            )
        )
    )
    priority_rank = {"high": 0, "medium": 1, "low": 2}
    pending_recs.sort(key=lambda r: (priority_rank.get(r.priority, 1), r.recommended_for_date))

    due_today = [r for r in pending_recs if r.recommended_for_date <= today]
    overdue = [r for r in pending_recs if r.reason_code == "overdue_interval"]

    events = list(
        db.scalars(
            select(ImportantEvent)
            .options(joinedload(ImportantEvent.contact))
            .where(ImportantEvent.user_id == current_user.id)
        )
    )
    upcoming_events = [
        ev_out
        for ev_out in (serialize_event(ev, today=today) for ev in events)
        if 0 <= ev_out.days_until <= 30
    ]
    upcoming_events.sort(key=lambda e: e.days_until)

    pending_drafts = db.scalar(
        select(func.count(MessageDraft.id)).where(
            MessageDraft.user_id == current_user.id,
            MessageDraft.status == "draft",
        )
    )
    unread_reminders = db.scalar(
        select(func.count(ReminderNotification.id)).where(
            ReminderNotification.user_id == current_user.id,
            ReminderNotification.status.in_(["pending", "sent"]),
        )
    )

    # Weekly networking activity (last 8 weeks)
    interactions = list(
        db.scalars(
            select(Interaction).where(
                Interaction.user_id == current_user.id,
                Interaction.occurred_at >= now - timedelta(days=56),
            )
        )
    )
    weekly_activity = []
    for w in range(7, -1, -1):
        week_end = today - timedelta(days=w * 7)
        week_start = week_end - timedelta(days=6)
        count = sum(
            1
            for ix in interactions
            if week_start <= ix.occurred_at.date() <= week_end
        )
        weekly_activity.append(
            {
                "label": week_start.strftime("%b %d"),
                "count": count,
            }
        )

    # Engagement distribution across bands
    engagement_trends = [
        {"band": "Thriving (75-100)", "count": sum(1 for c in contacts if c.engagement_score >= 75)},
        {"band": "Healthy (50-74)", "count": sum(1 for c in contacts if 50 <= c.engagement_score < 75)},
        {"band": "Needs Attention (25-49)", "count": sum(1 for c in contacts if 25 <= c.engagement_score < 50)},
        {"band": "At Risk (0-24)", "count": sum(1 for c in contacts if c.engagement_score < 25)},
    ]

    return DashboardOut(
        total_contacts=len(contacts),
        important_relationships=important_count,
        people_to_contact_today=len(due_today),
        overdue_follow_ups=len(overdue),
        upcoming_events_count=len(upcoming_events),
        inactive_relationships=len(inactive_list),
        pending_drafts=int(pending_drafts or 0),
        unread_reminders=int(unread_reminders or 0),
        daily_actions=[serialize_follow_up(r) for r in pending_recs[:8]],
        upcoming_events=upcoming_events[:8],
        recently_contacted=[serialize_contact(c) for c in recently_contacted],
        inactive_contacts=[serialize_contact(c) for c in inactive_list[:6]],
        weekly_activity=weekly_activity,
        engagement_trends=engagement_trends,
    )
