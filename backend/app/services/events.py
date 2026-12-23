from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import Contact, ImportantEvent, ReminderNotification, User
from app.services.email import send_email


HOLIDAY_PRESETS = [
    ("New Year's Day", "national_holiday", date(2026, 1, 1), "Start of the calendar year — great moment for warm check-ins."),
    ("Republic Day (India)", "national_holiday", date(2026, 1, 26), "Indian national holiday."),
    ("International Women's Day", "festival", date(2026, 3, 8), "Celebrate leaders, mentors, and colleagues."),
    ("Independence Day (US)", "national_holiday", date(2026, 7, 4), "US national holiday."),
    ("Independence Day (India)", "national_holiday", date(2026, 8, 15), "Indian national holiday."),
    ("Diwali", "festival", date(2026, 11, 8), "Festival of Lights — ideal for greetings to friends and professional contacts."),
    ("Thanksgiving", "festival", date(2026, 11, 26), "Gratitude outreach to mentors, partners, and close connections."),
    ("Christmas", "festival", date(2026, 12, 25), "Holiday wishes and year-end reconnection."),
]


def safe_zoneinfo(tz_name: str | None) -> ZoneInfo:
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            pass
    return ZoneInfo("UTC")


def compute_next_occurrence(event_date: date, is_recurring_annual: bool, today: date | None = None) -> tuple[date, int]:
    """Compute the next occurrence date and days until that occurrence."""
    ref_today = today or date.today()
    if not is_recurring_annual:
        return event_date, (event_date - ref_today).days

    for year in (ref_today.year, ref_today.year + 1):
        try:
            candidate = event_date.replace(year=year)
        except ValueError:
            candidate = date(year, 2, 28)
        if candidate >= ref_today:
            return candidate, (candidate - ref_today).days
    return event_date, (event_date - ref_today).days


def sync_contact_date_events(db: Session, user: User, contact: Contact) -> None:
    """Keep auto-managed birthday and anniversary events synchronized with contact fields."""
    managed_specs = [
        ("birthday", contact.birthday, f"{contact.full_name}'s Birthday", "Annual birthday reminder."),
        ("wedding_anniversary", contact.anniversary, f"{contact.full_name}'s Anniversary", "Annual anniversary reminder."),
    ]
    for ev_type, target_date, title, desc in managed_specs:
        existing = db.scalar(
            select(ImportantEvent).where(
                ImportantEvent.user_id == user.id,
                ImportantEvent.contact_id == contact.id,
                ImportantEvent.event_type == ev_type,
            )
        )
        if target_date is not None:
            if existing:
                existing.event_date = target_date
                existing.title = title
                existing.timezone = contact.timezone or user.timezone
                existing.is_recurring_annual = True
            else:
                db.add(
                    ImportantEvent(
                        user_id=user.id,
                        contact_id=contact.id,
                        event_type=ev_type,
                        title=title,
                        description=desc,
                        event_date=target_date,
                        timezone=contact.timezone or user.timezone,
                        is_recurring_annual=True,
                        reminder_days_before=[7, 1, 0],
                    )
                )
        elif existing:
            db.delete(existing)
    db.flush()


def seed_holiday_presets(db: Session, user: User) -> int:
    """Idempotently seed standard festivals and national holidays for the user."""
    existing_titles = set(
        db.scalars(
            select(ImportantEvent.title).where(
                ImportantEvent.user_id == user.id,
                ImportantEvent.is_holiday_preset.is_(True),
            )
        )
    )
    created = 0
    for title, ev_type, ev_date, desc in HOLIDAY_PRESETS:
        if title in existing_titles:
            continue
        db.add(
            ImportantEvent(
                user_id=user.id,
                contact_id=None,
                event_type=ev_type,
                title=title,
                description=desc,
                event_date=ev_date,
                timezone=user.timezone,
                is_recurring_annual=(ev_type == "national_holiday" or title in {"New Year's Day", "International Women's Day", "Christmas"}),
                reminder_days_before=[7, 1],
                is_holiday_preset=True,
            )
        )
        created += 1
    db.commit()
    return created


def process_event_reminders(db: Session, user: User, horizon_days: int = 14) -> list[ReminderNotification]:
    """
    Generate timezone-aware reminders for upcoming events within horizon_days.
    Database unique constraint (user_id, event_id, occurrence_date, lead_days) guarantees
    no duplicate reminders are ever created.
    """
    events = list(
        db.scalars(
            select(ImportantEvent)
            .options(joinedload(ImportantEvent.contact))
            .where(ImportantEvent.user_id == user.id)
        )
    )
    now_utc = datetime.now(timezone.utc)
    created: list[ReminderNotification] = []

    for ev in events:
        tz_name = ev.timezone or (ev.contact.timezone if ev.contact else None) or user.timezone
        tz = safe_zoneinfo(tz_name)
        local_today = now_utc.astimezone(tz).date()
        occ_date, days_until = compute_next_occurrence(ev.event_date, ev.is_recurring_annual, today=local_today)

        if days_until < 0 or days_until > horizon_days:
            continue

        lead_list = ev.reminder_days_before if ev.reminder_days_before else [7, 1, 0]
        for lead_days in sorted(set(int(d) for d in lead_list if 0 <= int(d) <= 60), reverse=True):
            trigger_local_date = occ_date - timedelta(days=lead_days)
            if trigger_local_date > local_today:
                continue
            # Schedule at event_time or user's default reminder hour in the target timezone
            reminder_t = ev.event_time or time(hour=user.default_reminder_hour, minute=0)
            scheduled_local = datetime.combine(trigger_local_date, reminder_t, tzinfo=tz)
            scheduled_utc = scheduled_local.astimezone(timezone.utc)

            if lead_days == 0:
                lead_label = "Today"
            elif lead_days == 1:
                lead_label = "Tomorrow"
            else:
                lead_label = f"In {lead_days} days"

            title = f"{ev.title} ({lead_label})"
            body = (
                f"{ev.title} falls on {occ_date.isoformat()} ({tz_name}). "
                f"Consider preparing or sending a personalized message."
            )

            existing = db.scalar(
                select(ReminderNotification).where(
                    ReminderNotification.user_id == user.id,
                    ReminderNotification.event_id == ev.id,
                    ReminderNotification.occurrence_date == occ_date,
                    ReminderNotification.lead_days == lead_days,
                )
            )
            if existing:
                continue

            notif = ReminderNotification(
                user_id=user.id,
                event_id=ev.id,
                contact_id=ev.contact_id,
                occurrence_date=occ_date,
                lead_days=lead_days,
                scheduled_for=scheduled_utc,
                title=title,
                body=body,
                status="sent" if scheduled_utc <= now_utc else "pending",
                delivered_at=now_utc if scheduled_utc <= now_utc else None,
            )
            try:
                with db.begin_nested():
                    db.add(notif)
                    db.flush()
                created.append(notif)
                if notif.status == "sent" and (user.notification_preferences or {}).get("email_reminders", True):
                    send_email(
                        db,
                        user_id=user.id,
                        recipient_email=user.email,
                        category="reminder",
                        subject=f"KithAI Reminder: {title}",
                        body_text=body,
                    )
            except IntegrityError:
                # Deduplicated cleanly by database constraint
                continue

    db.commit()
    return created
