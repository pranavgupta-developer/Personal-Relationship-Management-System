from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Contact, RelationshipCategory, User
from app.schemas import CategoryCreate, CategoryOut, CategoryUpdate

router = APIRouter(prefix="/categories", tags=["categories"])


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "category"


@router.get("", response_model=list[CategoryOut])
def list_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[CategoryOut]:
    cats = list(
        db.scalars(
            select(RelationshipCategory)
            .where(RelationshipCategory.user_id == current_user.id)
            .order_by(RelationshipCategory.default_interval_days.asc(), RelationshipCategory.name.asc())
        )
    )
    counts = dict(
        db.execute(
            select(Contact.category_id, func.count(Contact.id))
            .where(Contact.user_id == current_user.id, Contact.is_archived.is_(False))
            .group_by(Contact.category_id)
        ).all()
    )
    return [
        CategoryOut(
            id=c.id,
            name=c.name,
            slug=c.slug,
            default_interval_days=c.default_interval_days,
            importance_weight=c.importance_weight,
            color_token=c.color_token,
            is_system=c.is_system,
            contact_count=int(counts.get(c.id, 0)),
        )
        for c in cats
    ]


@router.post("", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CategoryOut:
    base_slug = _slugify(payload.name)
    slug = base_slug
    idx = 2
    while db.scalar(
        select(RelationshipCategory).where(
            RelationshipCategory.user_id == current_user.id,
            RelationshipCategory.slug == slug,
        )
    ):
        slug = f"{base_slug}-{idx}"
        idx += 1

    cat = RelationshipCategory(
        user_id=current_user.id,
        name=payload.name.strip(),
        slug=slug,
        default_interval_days=payload.default_interval_days,
        importance_weight=payload.importance_weight,
        color_token=payload.color_token,
        is_system=False,
    )
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return CategoryOut(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        default_interval_days=cat.default_interval_days,
        importance_weight=cat.importance_weight,
        color_token=cat.color_token,
        is_system=cat.is_system,
        contact_count=0,
    )


@router.patch("/{category_id}", response_model=CategoryOut)
def update_category(
    category_id: uuid.UUID,
    payload: CategoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CategoryOut:
    cat = db.scalar(
        select(RelationshipCategory).where(
            RelationshipCategory.id == category_id,
            RelationshipCategory.user_id == current_user.id,
        )
    )
    if not cat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")

    if payload.name is not None:
        cat.name = payload.name.strip()
    if payload.default_interval_days is not None:
        cat.default_interval_days = payload.default_interval_days
    if payload.importance_weight is not None:
        cat.importance_weight = payload.importance_weight
    if payload.color_token is not None:
        cat.color_token = payload.color_token

    db.commit()
    db.refresh(cat)
    count = db.scalar(
        select(func.count(Contact.id)).where(
            Contact.category_id == cat.id,
            Contact.is_archived.is_(False),
        )
    )
    return CategoryOut(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        default_interval_days=cat.default_interval_days,
        importance_weight=cat.importance_weight,
        color_token=cat.color_token,
        is_system=cat.is_system,
        contact_count=int(count or 0),
    )


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    cat = db.scalar(
        select(RelationshipCategory).where(
            RelationshipCategory.id == category_id,
            RelationshipCategory.user_id == current_user.id,
        )
    )
    if not cat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found.")
    if cat.is_system:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Default system categories cannot be deleted; you can customize their follow-up intervals instead.",
        )
    db.delete(cat)
    db.commit()
