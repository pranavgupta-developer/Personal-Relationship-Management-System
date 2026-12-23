from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import (
    Contact,
    EmailDeliveryLog,
    FollowUpRecommendation,
    ImportantEvent,
    User,
)
from app.routers.contacts import serialize_contact
from app.routers.events import serialize_event
from app.routers.follow_ups import serialize_follow_up
from app.schemas import DailyBriefingOut, EmailDeliveryOut
from app.services.billing import require_plan_feature
from app.services.email import send_email
from app.services.events import safe_zoneinfo
from app.services.intelligence import refresh_follow_ups_for_user

router = APIRouter(tags=["briefing-and-notifications"])


def _build_daily_briefing(db: Session, user: User) -> DailyBriefingOut:
    refresh_follow_ups_for_user(db, user)
    now = datetime.now(timezone.utc)
    tz_name = user.timezone or "UTC"
    local_today = now.astimezone(safe_zoneinfo(tz_name)).date()

    pending_recs = list(
        db.scalars(
            select(FollowUpRecommendation)
            .options(joinedload(FollowUpRecommendation.contact).joinedload(Contact.category))
            .where(
                FollowUpRecommendation.user_id == user.id,
                FollowUpRecommendation.status == "pending",
            )
        )
    )
    priority_rank = {"high": 0, "medium": 1, "low": 2}
    pending_recs.sort(key=lambda r: (priority_rank.get(r.priority, 1), r.recommended_for_date))
    due_today = [r for r in pending_recs if r.recommended_for_date <= local_today]
    overdue_count = sum(1 for r in pending_recs if r.reason_code == "overdue_interval")

    events = list(
        db.scalars(
            select(ImportantEvent)
            .options(joinedload(ImportantEvent.contact))
            .where(ImportantEvent.user_id == user.id)
        )
    )
    serialized_evs = [serialize_event(ev, today=local_today) for ev in events]
    birthdays = [e for e in serialized_evs if e.event_type == "birthday" and 0 <= e.days_until <= 14]
    anniversaries = [
        e
        for e in serialized_evs
        if e.event_type in ("wedding_anniversary", "work_anniversary") and 0 <= e.days_until <= 14
    ]

    important_contacts = list(
        db.scalars(
            select(Contact)
            .options(joinedload(Contact.category))
            .where(
                Contact.user_id == user.id,
                Contact.is_archived.is_(False),
                Contact.importance_level >= 4,
            )
            .order_by(Contact.engagement_score.asc())
            .limit(5)
        )
    )

    activities: list[str] = []
    if due_today:
        activities.append(f"Reach out to {due_today[0].contact.full_name} ({due_today[0].suggested_channel}) to resolve your top priority follow-up.")
    if birthdays:
        activities.append(f"Prepare birthday wishes for {birthdays[0].title} ({birthdays[0].next_occurrence.isoformat()}).")
    if anniversaries:
        activities.append(f"Send an anniversary note for {anniversaries[0].title}.")
    if not activities:
        activities.append("Your core relationships are up to date — log any recent informal chats or review missing contact details.")

    summary_text = (
        f"Good morning, {user.full_name}. Today ({local_today.isoformat()}, {tz_name}) you have "
        f"{len(due_today)} prioritized follow-up(s) ({overdue_count} overdue), "
        f"{len(birthdays)} upcoming birthday(s), and {len(anniversaries)} upcoming anniversary(s)."
    )

    return DailyBriefingOut(
        date=local_today.isoformat(),
        timezone=tz_name,
        summary_text=summary_text,
        people_to_contact=[serialize_follow_up(r) for r in due_today[:8]],
        upcoming_birthdays=birthdays,
        upcoming_anniversaries=anniversaries,
        overdue_follow_ups_count=overdue_count,
        important_connections=[serialize_contact(c) for c in important_contacts],
        suggested_activities=activities,
    )


@router.get("/briefing/daily", response_model=DailyBriefingOut)
def get_daily_briefing(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DailyBriefingOut:
    return _build_daily_briefing(db, current_user)


@router.post("/briefing/send-email", response_model=EmailDeliveryOut)
def email_daily_briefing(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EmailDeliveryOut:
    require_plan_feature(db, current_user, "allow_email_briefings", "Email Daily Briefings")
    briefing = _build_daily_briefing(db, current_user)
    lines = [briefing.summary_text, "", "Top Actions:"]
    for item in briefing.people_to_contact[:5]:
        lines.append(f"- {item.contact_name}: {item.reason_text}")
    if briefing.upcoming_birthdays:
        lines.append("")
        lines.append("Upcoming Birthdays:")
        for b in briefing.upcoming_birthdays:
            lines.append(f"- {b.title} ({b.next_occurrence.isoformat()})")

    log = send_email(
        db,
        user_id=current_user.id,
        recipient_email=current_user.email,
        category="daily_briefing",
        subject=f"KithAI Daily Relationship Briefing — {briefing.date}",
        body_text="\n".join(lines),
    )
    db.commit()
    db.refresh(log)
    return EmailDeliveryOut.model_validate(log)


@router.get("/notifications/emails", response_model=list[EmailDeliveryOut])
def list_my_email_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[EmailDeliveryOut]:
    logs = list(
        db.scalars(
            select(EmailDeliveryLog)
            .where(EmailDeliveryLog.user_id == current_user.id)
            .order_by(EmailDeliveryLog.created_at.desc())
            .limit(50)
        )
    )
    return [EmailDeliveryOut.model_validate(l) for l in logs]
