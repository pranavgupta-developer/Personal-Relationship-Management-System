from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.services.events import process_event_reminders
from app.services.intelligence import refresh_follow_ups_for_user

logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler(timezone="UTC")


def run_periodic_intelligence_job() -> None:
    """Refresh reminders and follow-up recommendations for all users."""
    db = SessionLocal()
    try:
        users = list(db.scalars(select(User)))
        for user in users:
            try:
                process_event_reminders(db, user)
                refresh_follow_ups_for_user(db, user)
            except Exception as exc:
                logger.warning("Periodic job failed for user %s: %s", user.id, exc)
                db.rollback()
    finally:
        db.close()


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.add_job(
            run_periodic_intelligence_job,
            trigger="interval",
            minutes=30,
            id="prm_periodic_intelligence",
            replace_existing=True,
        )
        scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
