from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models import Contact, Interaction, RelationshipCategory, User
from app.schemas import (
    ContactCreate,
    ContactImportResult,
    ContactOut,
    ContactUpdate,
    InteractionOut,
)
from app.security import decrypt_text, encrypt_text
from app.services.audit import track_analytics_event
from app.services.billing import check_contact_quota, require_plan_feature
from app.services.events import process_event_reminders, sync_contact_date_events
from app.services.intelligence import (
    detect_missing_fields,
    get_effective_interval_days,
    recalculate_contact_metrics,
    recommend_reconnection_interval,
    refresh_follow_ups_for_user,
)

router = APIRouter(prefix="/contacts", tags=["contacts"])

MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB


def _avatar_dir() -> Path:
    p = Path(__file__).resolve().parent.parent.parent / settings.upload_dir / "avatars"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _detect_image_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return None


def serialize_contact(contact: Contact, interactions: list[Interaction] | None = None) -> ContactOut:
    ix_list = interactions if interactions is not None else []
    return ContactOut(
        id=contact.id,
        category_id=contact.category_id,
        category_name=contact.category.name if contact.category else None,
        category_color=contact.category.color_token if contact.category else None,
        full_name=contact.full_name,
        profile_picture_url=contact.profile_picture_url,
        phone=contact.phone,
        email=contact.email,
        company=contact.company,
        organization=contact.organization,
        designation=contact.designation,
        location=contact.location,
        timezone=contact.timezone,
        birthday=contact.birthday,
        anniversary=contact.anniversary,
        interests=contact.interests or [],
        hobbies=contact.hobbies or [],
        preferences=contact.preferences or {},
        important_personal_info=decrypt_text(contact.important_personal_info_enc),
        how_we_met=contact.how_we_met,
        where_we_met=contact.where_we_met,
        shared_connections=contact.shared_connections or [],
        relationship_notes=decrypt_text(contact.relationship_notes_enc),
        preferred_channel=contact.preferred_channel,
        custom_interval_days=contact.custom_interval_days,
        effective_interval_days=get_effective_interval_days(contact),
        importance_level=contact.importance_level,
        last_interaction_at=contact.last_interaction_at,
        next_planned_interaction_at=contact.next_planned_interaction_at,
        custom_fields=contact.custom_fields or {},
        engagement_score=contact.engagement_score,
        engagement_breakdown=contact.engagement_breakdown or {},
        relationship_status=contact.relationship_status,
        missing_fields=detect_missing_fields(contact),
        recommended_interval_days=recommend_reconnection_interval(contact, ix_list),
        is_archived=contact.is_archived,
        created_at=contact.created_at,
        updated_at=contact.updated_at,
    )


@router.get("/avatars/{filename}")
def get_avatar(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid filename.")
    path = _avatar_dir() / filename
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Avatar not found.")
    return FileResponse(path)


@router.get("", response_model=list[ContactOut])
def list_contacts(
    search: str | None = Query(default=None),
    category_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ContactOut]:
    stmt = (
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.user_id == current_user.id)
    )
    if not include_archived:
        stmt = stmt.where(Contact.is_archived.is_(False))
    if category_id:
        stmt = stmt.where(Contact.category_id == category_id)
    if status_filter:
        stmt = stmt.where(Contact.relationship_status == status_filter)
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Contact.full_name.ilike(pattern),
                Contact.company.ilike(pattern),
                Contact.organization.ilike(pattern),
                Contact.designation.ilike(pattern),
                Contact.email.ilike(pattern),
                Contact.location.ilike(pattern),
            )
        )
    stmt = stmt.order_by(Contact.importance_level.desc(), Contact.full_name.asc())
    contacts = list(db.scalars(stmt))
    return [serialize_contact(c) for c in contacts]


@router.post("", response_model=ContactOut, status_code=status.HTTP_201_CREATED)
def create_contact(
    payload: ContactCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactOut:
    check_contact_quota(db, current_user, additional=1)

    if payload.category_id:
        cat = db.scalar(
            select(RelationshipCategory).where(
                RelationshipCategory.id == payload.category_id,
                RelationshipCategory.user_id == current_user.id,
            )
        )
        if not cat:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")

    contact = Contact(
        user_id=current_user.id,
        category_id=payload.category_id,
        full_name=payload.full_name.strip(),
        profile_picture_url=payload.profile_picture_url,
        phone=payload.phone,
        email=str(payload.email) if payload.email else None,
        company=payload.company,
        organization=payload.organization,
        designation=payload.designation,
        location=payload.location,
        timezone=payload.timezone or current_user.timezone,
        birthday=payload.birthday,
        anniversary=payload.anniversary,
        interests=payload.interests,
        hobbies=payload.hobbies,
        preferences=payload.preferences,
        important_personal_info_enc=encrypt_text(payload.important_personal_info),
        how_we_met=payload.how_we_met,
        where_we_met=payload.where_we_met,
        shared_connections=payload.shared_connections,
        relationship_notes_enc=encrypt_text(payload.relationship_notes),
        preferred_channel=payload.preferred_channel,
        custom_interval_days=payload.custom_interval_days,
        importance_level=payload.importance_level,
        next_planned_interaction_at=payload.next_planned_interaction_at,
        custom_fields=payload.custom_fields,
    )
    db.add(contact)
    db.flush()

    sync_contact_date_events(db, current_user, contact)
    recalculate_contact_metrics(db, contact)
    track_analytics_event(db, "contact_created", user_id=current_user.id)
    db.commit()
    db.refresh(contact)
    process_event_reminders(db, current_user)
    refresh_follow_ups_for_user(db, current_user)

    loaded = db.scalar(
        select(Contact).options(joinedload(Contact.category)).where(Contact.id == contact.id)
    )
    return serialize_contact(loaded or contact)


@router.post("/import", response_model=ContactImportResult)
async def import_contacts_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactImportResult:
    require_plan_feature(db, current_user, "allow_csv_import", "CSV Contact Import")
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file must be 2 MB or smaller.")
    try:
        text_data = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(text_data))
    rows = list(reader)
    if not rows:
        return ContactImportResult(imported_count=0, skipped_count=0, errors=["CSV file is empty."])

    categories = {
        c.name.lower(): c.id
        for c in db.scalars(
            select(RelationshipCategory).where(RelationshipCategory.user_id == current_user.id)
        )
    }

    imported = 0
    skipped = 0
    errors: list[str] = []
    for idx, row in enumerate(rows, start=2):
        name = (row.get("Full Name") or row.get("full_name") or row.get("name") or "").strip()
        if not name:
            skipped += 1
            errors.append(f"Row {idx}: missing Full Name")
            continue

        try:
            check_contact_quota(db, current_user, additional=1)
        except HTTPException as exc:
            skipped += len(rows) - (idx - 2)
            errors.append(str(exc.detail))
            break

        bday_val: date | None = None
        raw_bday = (row.get("Birthday") or row.get("birthday") or "").strip()
        if raw_bday:
            try:
                bday_val = date.fromisoformat(raw_bday)
            except ValueError:
                pass

        cat_name = (row.get("Category") or row.get("category") or "").strip().lower()
        contact = Contact(
            user_id=current_user.id,
            category_id=categories.get(cat_name),
            full_name=name[:200],
            email=(row.get("Email") or row.get("email") or "").strip() or None,
            phone=(row.get("Phone") or row.get("phone") or "").strip() or None,
            company=(row.get("Company") or row.get("company") or "").strip() or None,
            designation=(row.get("Designation") or row.get("designation") or "").strip() or None,
            location=(row.get("Location") or row.get("location") or "").strip() or None,
            birthday=bday_val,
            how_we_met=(row.get("How We Met") or row.get("how_we_met") or "").strip() or None,
            timezone=current_user.timezone,
            preferred_channel=(row.get("Preferred Channel") or row.get("preferred_channel") or "email").strip() or "email",
        )
        db.add(contact)
        db.flush()
        sync_contact_date_events(db, current_user, contact)
        recalculate_contact_metrics(db, contact)
        imported += 1

    if imported > 0:
        track_analytics_event(db, "contacts_imported", user_id=current_user.id, properties={"count": imported})
    db.commit()
    return ContactImportResult(imported_count=imported, skipped_count=skipped, errors=errors[:10])


@router.post("/{contact_id}/avatar", response_model=ContactOut)
async def upload_contact_avatar(
    contact_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactOut:
    contact = db.scalar(
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.id == contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    data = await file.read()
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Avatar image must be 2 MB or smaller.")
    ext = _detect_image_extension(data)
    if not ext:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image format. Upload a PNG, JPEG, or WebP image.",
        )

    filename = f"{contact.id}_{uuid.uuid4().hex[:8]}.{ext}"
    target = _avatar_dir() / filename
    target.write_bytes(data)

    contact.profile_picture_url = f"/api/v1/contacts/avatars/{filename}"
    db.commit()
    db.refresh(contact)
    return serialize_contact(contact)


@router.get("/{contact_id}", response_model=ContactOut)
def get_contact(
    contact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactOut:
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
    return serialize_contact(contact, interactions=interactions)


@router.patch("/{contact_id}", response_model=ContactOut)
def update_contact(
    contact_id: uuid.UUID,
    payload: ContactUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ContactOut:
    contact = db.scalar(
        select(Contact)
        .options(joinedload(Contact.category))
        .where(Contact.id == contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    data = payload.model_dump(exclude_unset=True)
    if "category_id" in data and data["category_id"] is not None:
        cat = db.scalar(
            select(RelationshipCategory).where(
                RelationshipCategory.id == data["category_id"],
                RelationshipCategory.user_id == current_user.id,
            )
        )
        if not cat:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")

    if "important_personal_info" in data:
        contact.important_personal_info_enc = encrypt_text(data.pop("important_personal_info"))
    if "relationship_notes" in data:
        contact.relationship_notes_enc = encrypt_text(data.pop("relationship_notes"))
    if "email" in data and data["email"] is not None:
        data["email"] = str(data["email"])

    for key, val in data.items():
        setattr(contact, key, val)

    db.flush()
    sync_contact_date_events(db, current_user, contact)
    recalculate_contact_metrics(db, contact)
    db.commit()
    process_event_reminders(db, current_user)
    refresh_follow_ups_for_user(db, current_user)

    loaded = db.scalar(
        select(Contact).options(joinedload(Contact.category)).where(Contact.id == contact.id)
    )
    return serialize_contact(loaded or contact)


@router.delete("/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contact(
    contact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    contact = db.scalar(
        select(Contact).where(Contact.id == contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")
    db.delete(contact)
    db.commit()


@router.get("/{contact_id}/timeline", response_model=list[InteractionOut])
def get_contact_timeline(
    contact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[InteractionOut]:
    contact = db.scalar(
        select(Contact).where(Contact.id == contact_id, Contact.user_id == current_user.id)
    )
    if not contact:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")

    items = list(
        db.scalars(
            select(Interaction)
            .where(Interaction.contact_id == contact.id)
            .order_by(Interaction.occurred_at.desc())
        )
    )
    return [
        InteractionOut(
            id=i.id,
            contact_id=i.contact_id,
            contact_name=contact.full_name,
            interaction_type=i.interaction_type,
            channel=i.channel,
            subject=i.subject,
            notes=decrypt_text(i.notes_enc),
            follow_up_action=i.follow_up_action,
            occurred_at=i.occurred_at,
            duration_minutes=i.duration_minutes,
            source=i.source,
            created_at=i.created_at,
        )
        for i in items
    ]
