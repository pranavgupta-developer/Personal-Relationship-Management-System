from __future__ import annotations

import csv
import io
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.models import (
    Contact,
    ImportantEvent,
    Interaction,
    MessageDraft,
    RelationshipCategory,
    User,
)
from app.routers.contacts import serialize_contact
from app.security import decrypt_text, sanitize_csv_cell
from app.seed import seed_demo_network
from app.services.audit import log_audit_event

router = APIRouter(prefix="/privacy", tags=["privacy-and-backup"])


@router.get("/export")
def export_user_data(
    request: Request,
    fmt: str = Query(default="json", pattern="^(json|csv)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    log_audit_event(db, "privacy.export", user_id=current_user.id, request=request, metadata={"format": fmt})
    db.commit()
    contacts = list(
        db.scalars(
            select(Contact)
            .options(joinedload(Contact.category))
            .where(Contact.user_id == current_user.id)
        )
    )
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Full Name",
                "Category",
                "Email",
                "Phone",
                "Company",
                "Designation",
                "Location",
                "Birthday",
                "Preferred Channel",
                "Engagement Score",
                "Status",
                "How We Met",
            ]
        )
        for c in contacts:
            writer.writerow(
                [
                    sanitize_csv_cell(c.full_name),
                    sanitize_csv_cell(c.category.name if c.category else ""),
                    sanitize_csv_cell(c.email or ""),
                    sanitize_csv_cell(c.phone or ""),
                    sanitize_csv_cell(c.company or ""),
                    sanitize_csv_cell(c.designation or ""),
                    sanitize_csv_cell(c.location or ""),
                    sanitize_csv_cell(c.birthday.isoformat() if c.birthday else ""),
                    sanitize_csv_cell(c.preferred_channel),
                    c.engagement_score,
                    sanitize_csv_cell(c.relationship_status),
                    sanitize_csv_cell(c.how_we_met or ""),
                ]
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="prm-contacts-export.csv"'},
        )

    categories = list(
        db.scalars(select(RelationshipCategory).where(RelationshipCategory.user_id == current_user.id))
    )
    interactions = list(
        db.scalars(select(Interaction).where(Interaction.user_id == current_user.id))
    )
    events = list(
        db.scalars(select(ImportantEvent).where(ImportantEvent.user_id == current_user.id))
    )
    drafts = list(
        db.scalars(select(MessageDraft).where(MessageDraft.user_id == current_user.id))
    )
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "user": {
            "email": current_user.email,
            "full_name": current_user.full_name,
            "timezone": current_user.timezone,
        },
        "categories": [
            {"name": cat.name, "default_interval_days": cat.default_interval_days}
            for cat in categories
        ],
        "contacts": [serialize_contact(c).model_dump(mode="json") for c in contacts],
        "interactions": [
            {
                "contact_id": str(i.contact_id),
                "type": i.interaction_type,
                "channel": i.channel,
                "subject": i.subject,
                "notes": decrypt_text(i.notes_enc),
                "occurred_at": i.occurred_at.isoformat(),
            }
            for i in interactions
        ],
        "events": [
            {
                "title": ev.title,
                "type": ev.event_type,
                "date": ev.event_date.isoformat(),
                "is_recurring_annual": ev.is_recurring_annual,
            }
            for ev in events
        ],
        "drafts": [
            {
                "contact_id": str(d.contact_id),
                "occasion": d.occasion,
                "tone": d.tone,
                "status": d.status,
                "body": d.body,
            }
            for d in drafts
        ],
    }
    return JSONResponse(
        content=json.loads(json.dumps(payload, default=str)),
        headers={"Content-Disposition": 'attachment; filename="prm-full-export.json"'},
    )


@router.post("/seed-sample")
def seed_sample_for_current_user(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    existing_count = len(
        list(db.scalars(select(Contact.id).where(Contact.user_id == current_user.id)))
    )
    if existing_count > 0:
        return {"status": "skipped", "detail": "Contacts already exist in this account."}
    seed_demo_network(db, current_user)
    return {"status": "seeded", "detail": "Sample network loaded."}


@router.post("/backup")
def create_local_backup(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin),
) -> dict[str, str]:
    """Admin-only: trigger a local PostgreSQL pg_dump snapshot into backend/backups/."""
    log_audit_event(db, "admin.backup", user_id=current_user.id, request=request)
    db.commit()
    backup_dir = Path(__file__).resolve().parent.parent.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = backup_dir / f"prm_backup_{ts}.sql"

    # Strip SQLAlchemy driver prefix (+psycopg) for pg_dump
    pg_url = settings.database_url.replace("+psycopg", "")
    try:
        res = subprocess.run(
            ["pg_dump", pg_url, "-f", str(out_file)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if res.returncode != 0:
            return {"status": "error", "detail": res.stderr.strip() or "pg_dump failed."}
    except FileNotFoundError:
        return {"status": "unavailable", "detail": "pg_dump binary not found on host."}
    return {"status": "created", "path": str(out_file)}
