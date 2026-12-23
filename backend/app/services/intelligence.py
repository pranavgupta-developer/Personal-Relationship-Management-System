from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Contact,
    FollowUpRecommendation,
    ImportantEvent,
    Interaction,
    User,
)
from app.services.events import safe_zoneinfo

RICH_CHANNELS = {"call", "meeting", "video_conference", "video", "in_person"}


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_effective_interval_days(contact: Contact) -> int:
    """Resolve the active follow-up interval from contact override or category default."""
    if contact.custom_interval_days and contact.custom_interval_days > 0:
        return contact.custom_interval_days
    if contact.category and contact.category.default_interval_days > 0:
        return contact.category.default_interval_days
    return 30


def detect_missing_fields(contact: Contact) -> list[str]:
    """Identify valuable relationship fields that are not yet filled in."""
    missing: list[str] = []
    if not contact.email and not contact.phone:
        missing.append("email or phone")
    if not contact.birthday:
        missing.append("birthday")
    if not contact.company and not contact.organization:
        missing.append("company / organization")
    if not contact.designation:
        missing.append("designation / role")
    if not contact.how_we_met and not contact.where_we_met:
        missing.append("how or where you met")
    if not contact.interests and not contact.hobbies:
        missing.append("interests or hobbies")
    if not contact.timezone:
        missing.append("timezone")
    return missing


def recommend_reconnection_interval(contact: Contact, interactions: list[Interaction]) -> int:
    """Recommend a suitable follow-up interval (in days) deterministically from importance & cadence."""
    base = get_effective_interval_days(contact)
    # Importance scaling: importance 5 tightens interval slightly; importance 1-2 relaxes it
    importance_factor = {5: 0.75, 4: 0.9, 3: 1.0, 2: 1.25, 1: 1.5}.get(contact.importance_level, 1.0)
    target = round(base * importance_factor)

    if len(interactions) >= 3:
        ordered = sorted((_as_utc(i.occurred_at) for i in interactions if i.occurred_at), reverse=True)
        gaps = [
            max(1, (ordered[idx] - ordered[idx + 1]).days)
            for idx in range(len(ordered) - 1)
        ]
        if gaps:
            hist_med = median(gaps[:6])
            target = round((target * 0.65) + (hist_med * 0.35))

    return max(5, min(90, int(target)))


def compute_engagement_metrics(
    contact: Contact,
    interactions: list[Interaction],
    now: datetime | None = None,
) -> tuple[float, dict[str, Any], str]:
    """
    Deterministically compute a transparent 0-100 engagement score, breakdown, and status.
    Criteria:
      - Recency (0-45): decay curve relative to effective_interval_days
      - Frequency in last 90 days (0-30): observed vs expected cadence
      - Depth & Planning (0-25): rich channels, notes, and scheduled next interaction
    """
    ref_now = now or datetime.now(timezone.utc)
    interval_days = get_effective_interval_days(contact)
    ordered = sorted(
        (i for i in interactions if i.occurred_at is not None),
        key=lambda x: _as_utc(x.occurred_at) or ref_now,
        reverse=True,
    )

    last_dt = _as_utc(ordered[0].occurred_at) if ordered else _as_utc(contact.last_interaction_at)
    days_since_last: int | None = None
    if last_dt is not None:
        days_since_last = max(0, (ref_now - last_dt).days)

    # 1. Recency (0-45)
    if days_since_last is None:
        recency_score = 8.0
    elif days_since_last <= interval_days:
        recency_score = 45.0 - (days_since_last / max(1, interval_days)) * 12.0
    elif days_since_last <= interval_days * 2:
        over = (days_since_last - interval_days) / max(1, interval_days)
        recency_score = max(10.0, 33.0 - over * 23.0)
    else:
        over_beyond = (days_since_last - interval_days * 2) / max(1, interval_days)
        recency_score = max(0.0, 10.0 - over_beyond * 5.0)

    # 2. Frequency 90d (0-30)
    window_start = ref_now - timedelta(days=90)
    recent_interactions = [i for i in ordered if (_as_utc(i.occurred_at) or ref_now) >= window_start]
    expected_90d = max(1.0, 90.0 / max(1, interval_days))
    freq_ratio = min(1.5, len(recent_interactions) / expected_90d)
    frequency_score = min(30.0, freq_ratio * 22.0)

    # 3. Depth & Planning (0-25)
    depth_score = 0.0
    if recent_interactions:
        rich_count = sum(1 for i in recent_interactions if i.interaction_type in RICH_CHANNELS or i.channel in RICH_CHANNELS)
        noted_count = sum(1 for i in recent_interactions if i.notes_enc)
        depth_score += min(12.0, (rich_count / len(recent_interactions)) * 12.0)
        depth_score += min(8.0, (noted_count / len(recent_interactions)) * 8.0)
    if contact.next_planned_interaction_at and _as_utc(contact.next_planned_interaction_at) >= ref_now - timedelta(days=1):
        depth_score += 5.0

    total = round(min(100.0, max(0.0, recency_score + frequency_score + depth_score)), 1)

    # Status classification
    if days_since_last is None:
        age_days = (ref_now - (_as_utc(contact.created_at) or ref_now)).days
        if age_days <= 7:
            status = "active"
        elif age_days <= interval_days:
            status = "needs_attention"
        else:
            status = "inactive"
    elif days_since_last <= interval_days:
        status = "active"
    elif days_since_last <= int(interval_days * 1.5):
        status = "needs_attention"
    elif days_since_last <= interval_days * 3:
        status = "inactive"
    else:
        status = "dormant"

    breakdown = {
        "recency_score": round(recency_score, 1),
        "recency_max": 45,
        "frequency_score": round(frequency_score, 1),
        "frequency_max": 30,
        "depth_score": round(depth_score, 1),
        "depth_max": 25,
        "days_since_last_interaction": days_since_last,
        "effective_interval_days": interval_days,
        "interactions_last_90d": len(recent_interactions),
        "expected_interactions_90d": round(expected_90d, 1),
    }
    return total, breakdown, status


def recalculate_contact_metrics(db: Session, contact: Contact, now: datetime | None = None) -> Contact:
    """Recalculate last_interaction_at, engagement score, and status for a contact."""
    interactions = list(
        db.scalars(
            select(Interaction)
            .where(Interaction.contact_id == contact.id)
            .order_by(Interaction.occurred_at.desc())
        )
    )
    if interactions:
        contact.last_interaction_at = interactions[0].occurred_at
    else:
        contact.last_interaction_at = None

    score, breakdown, status = compute_engagement_metrics(contact, interactions, now=now)
    contact.engagement_score = score
    contact.engagement_breakdown = breakdown
    contact.relationship_status = status
    db.flush()
    return contact


def _next_occurrence(event_date: date, is_recurring_annual: bool, today: date) -> date:
    if not is_recurring_annual:
        return event_date
    for year in (today.year, today.year + 1):
        try:
            candidate = event_date.replace(year=year)
        except ValueError:
            # Handle Feb 29 on non-leap years cleanly on Feb 28
            candidate = date(year, 2, 28)
        if candidate >= today:
            return candidate
    return event_date


def refresh_follow_ups_for_user(db: Session, user: User, today: date | None = None) -> list[FollowUpRecommendation]:
    """
    Deterministically evaluate contacts, interactions, and upcoming events to generate
    reasoned follow-up recommendations without creating duplicate pending items.
    """
    now_utc = datetime.now(timezone.utc)
    ref_today = today or now_utc.astimezone(safe_zoneinfo(user.timezone)).date()

    contacts = list(
        db.scalars(
            select(Contact)
            .options(joinedload(Contact.category))
            .where(Contact.user_id == user.id, Contact.is_archived.is_(False))
        )
    )
    existing_recs = list(
        db.scalars(
            select(FollowUpRecommendation).where(
                FollowUpRecommendation.user_id == user.id,
                FollowUpRecommendation.status.in_(["pending", "snoozed"]),
            )
        )
    )
    # Reactivate snoozed recommendations whose snooze window has elapsed
    for rec in existing_recs:
        if rec.status == "snoozed" and rec.snoozed_until and rec.snoozed_until <= ref_today:
            rec.status = "pending"
            rec.recommended_for_date = ref_today
            rec.snoozed_until = None

    active_keys = {
        (rec.contact_id, rec.reason_code)
        for rec in existing_recs
        if rec.status in ("pending", "snoozed")
    }

    upcoming_events = list(
        db.scalars(
            select(ImportantEvent).where(
                ImportantEvent.user_id == user.id,
                ImportantEvent.contact_id.is_not(None),
            )
        )
    )

    created_recs: list[FollowUpRecommendation] = []
    for contact in contacts:
        recalculate_contact_metrics(db, contact, now=now_utc)
        interval = get_effective_interval_days(contact)
        days_since = contact.engagement_breakdown.get("days_since_last_interaction")

        # 1. Overdue interval or never contacted
        if days_since is not None and days_since >= interval:
            key = (contact.id, "overdue_interval")
            if key not in active_keys:
                overdue_by = days_since - interval
                priority = "high" if (contact.importance_level >= 4 or overdue_by >= interval // 2) else "medium"
                reason = (
                    f"Consider contacting {contact.full_name}. Your last recorded interaction was "
                    f"{days_since} days ago, and your preferred follow-up interval is {interval} days."
                )
                rec = FollowUpRecommendation(
                    user_id=user.id,
                    contact_id=contact.id,
                    reason_code="overdue_interval",
                    reason_text=reason,
                    priority=priority,
                    recommended_for_date=ref_today,
                    status="pending",
                    suggested_channel=contact.preferred_channel,
                )
                db.add(rec)
                created_recs.append(rec)
                active_keys.add(key)

        elif days_since is None:
            age_days = (now_utc - (_as_utc(contact.created_at) or now_utc)).days
            if age_days >= 2 and (contact.id, "milestone_reconnect") not in active_keys:
                rec = FollowUpRecommendation(
                    user_id=user.id,
                    contact_id=contact.id,
                    reason_code="milestone_reconnect",
                    reason_text=(
                        f"You added {contact.full_name} without any logged interactions yet. "
                        f"Send an initial {contact.preferred_channel} message or log your last conversation."
                    ),
                    priority="medium" if contact.importance_level >= 3 else "low",
                    recommended_for_date=ref_today,
                    status="pending",
                    suggested_channel=contact.preferred_channel,
                )
                db.add(rec)
                created_recs.append(rec)
                active_keys.add((contact.id, "milestone_reconnect"))

        # 2. Post-meeting follow-up within last 3 days with follow_up_action
        recent_meeting = db.scalar(
            select(Interaction)
            .where(
                Interaction.contact_id == contact.id,
                Interaction.interaction_type.in_(["meeting", "video_conference", "call"]),
                Interaction.occurred_at >= now_utc - timedelta(days=3),
            )
            .order_by(Interaction.occurred_at.desc())
        )
        if recent_meeting and recent_meeting.follow_up_action:
            later_touch = db.scalar(
                select(Interaction).where(
                    Interaction.contact_id == contact.id,
                    Interaction.occurred_at > recent_meeting.occurred_at,
                )
            )
            key = (contact.id, "post_meeting")
            if not later_touch and key not in active_keys:
                rec = FollowUpRecommendation(
                    user_id=user.id,
                    contact_id=contact.id,
                    reason_code="post_meeting",
                    reason_text=(
                        f"Follow up with {contact.full_name} after your recent {recent_meeting.interaction_type.replace('_', ' ')}: "
                        f"\"{recent_meeting.follow_up_action}\"."
                    ),
                    priority="high",
                    recommended_for_date=ref_today,
                    status="pending",
                    suggested_channel=contact.preferred_channel,
                )
                db.add(rec)
                created_recs.append(rec)
                active_keys.add(key)

    # 3. Upcoming event within 7 days
    contacts_by_id = {c.id: c for c in contacts}
    for event in upcoming_events:
        if not event.contact_id or event.contact_id not in contacts_by_id:
            continue
        contact = contacts_by_id[event.contact_id]
        occ = _next_occurrence(event.event_date, event.is_recurring_annual, ref_today)
        days_until = (occ - ref_today).days
        if 0 <= days_until <= 7:
            key = (contact.id, "upcoming_event")
            if key not in active_keys:
                when_label = "today" if days_until == 0 else ("tomorrow" if days_until == 1 else f"in {days_until} days")
                rec = FollowUpRecommendation(
                    user_id=user.id,
                    contact_id=contact.id,
                    reason_code="upcoming_event",
                    reason_text=f"{event.title} is {when_label} ({occ.isoformat()}). Reach out with a personalized note.",
                    priority="high" if days_until <= 2 else "medium",
                    recommended_for_date=occ if days_until <= 1 else ref_today,
                    status="pending",
                    suggested_channel=contact.preferred_channel,
                )
                db.add(rec)
                created_recs.append(rec)
                active_keys.add(key)

    db.commit()
    return created_recs
