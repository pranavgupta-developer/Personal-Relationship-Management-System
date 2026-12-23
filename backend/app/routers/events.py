from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Contact, ImportantEvent, ReminderNotification, User
from app.schemas import EventCreate, EventOut, EventUpdate, ReminderOut, ReminderUpdate
from app.services.events import (
    compute_next_occurrence,
    process_event_reminders,
    seed_holiday_presets,
)

router = APIRouter(tags=["events"])


def serialize_event(ev: ImportantEvent, today: date | None = None) -> EventOut:
    occ, days_until = compute_next_occurrence(ev.event_date, ev.is_recurring_annual, today=today)
    return EventOut(
        id=ev.id,
        contact_id=ev.contact_id,
        contact_name=ev.contact.full_name if ev.contact else None,
        event_type=ev.event_type,
        title=ev.title,
        description=ev.description,
        event_date=ev.event_date,
        next_occurrence=occ,
        days_until=days_until,
        event_time=ev.event_time,
        timezone=ev.timezone,
        is_recurring_annual=ev.is_recurring_annual,
        reminder_days_before=ev.reminder_days_before or [7, 1, 0],
        is_holiday_preset=ev.is_holiday_preset,
        created_at=ev.created_at,
    )


@router.get("/events", response_model=list[EventOut])
def list_events(
    upcoming_days: int | None = Query(default=None, ge=0, le=366),
    event_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[EventOut]:
    stmt = (
        select(ImportantEvent)
        .options(joinedload(ImportantEvent.contact))
        .where(ImportantEvent.user_id == current_user.id)
    )
    if event_type:
        stmt = stmt.where(ImportantEvent.event_type == event_type)
    events = list(db.scalars(stmt))
    serialized = [serialize_event(ev) for ev in events]
    if upcoming_days is not None:
        serialized = [e for e in serialized if 0 <= e.days_until <= upcoming_days]
    serialized.sort(key=lambda e: (e.days_until < 0, e.days_until, e.title))
    return serialized


@router.post("/events", response_model=EventOut, status_code=status.HTTP_201_CREATED)
def create_event(
    payload: EventCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EventOut:
    contact = None
    if payload.contact_id:
        contact = db.scalar(
            select(Contact).where(Contact.id == payload.contact_id, Contact.user_id == current_user.id)
        )
        if not contact:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    ev = ImportantEvent(
        user_id=current_user.id,
        contact_id=payload.contact_id,
        event_type=payload.event_type,
        title=payload.title.strip(),
        description=payload.description,
        event_date=payload.event_date,
        event_time=payload.event_time,
        timezone=payload.timezone or (contact.timezone if contact else None) or current_user.timezone,
        is_recurring_annual=payload.is_recurring_annual,
        reminder_days_before=payload.reminder_days_before,
    )
    db.add(ev)
    db.commit()
    process_event_reminders(db, current_user)
    loaded = db.scalar(
        select(ImportantEvent).options(joinedload(ImportantEvent.contact)).where(ImportantEvent.id == ev.id)
    )
    return serialize_event(loaded or ev)


@router.patch("/events/{event_id}", response_model=EventOut)
def update_event(
    event_id: uuid.UUID,
    payload: EventUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EventOut:
    ev = db.scalar(
        select(ImportantEvent)
        .options(joinedload(ImportantEvent.contact))
        .where(ImportantEvent.id == event_id, ImportantEvent.user_id == current_user.id)
    )
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")

    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(ev, k, v)
    db.commit()
    process_event_reminders(db, current_user)
    db.refresh(ev)
    return serialize_event(ev)


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    ev = db.scalar(
        select(ImportantEvent).where(ImportantEvent.id == event_id, ImportantEvent.user_id == current_user.id)
    )
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")
    db.delete(ev)
    db.commit()


@router.post("/events/seed-holidays")
def seed_holidays(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, int]:
    created = seed_holiday_presets(db, current_user)
    return {"created": created}


@router.get("/reminders", response_model=list[ReminderOut])
def list_reminders(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ReminderOut]:
    items = list(
        db.scalars(
            select(ReminderNotification)
            .where(ReminderNotification.user_id == current_user.id)
            .order_by(ReminderNotification.scheduled_for.desc())
            .limit(100)
        )
    )
    return [ReminderOut.model_validate(r) for r in items]


@router.post("/reminders/process", response_model=list[ReminderOut])
def trigger_reminder_processing(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ReminderOut]:
    created = process_event_reminders(db, current_user)
    return [ReminderOut.model_validate(r) for r in created]


@router.patch("/reminders/{reminder_id}", response_model=ReminderOut)
def update_reminder_status(
    reminder_id: uuid.UUID,
    payload: ReminderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReminderOut:
    notif = db.scalar(
        select(ReminderNotification).where(
            ReminderNotification.id == reminder_id,
            ReminderNotification.user_id == current_user.id,
        )
    )
    if not notif:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reminder not found.")
    notif.status = payload.status
    db.commit()
    db.refresh(notif)
    return ReminderOut.model_validate(notif)
