from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import IntegrationConnection, User
from app.schemas import IntegrationOut, IntegrationUpdateRequest, ProviderType
from app.security import decrypt_json, encrypt_json
from app.services.billing import require_plan_feature
from app.services.integrations import INTEGRATION_CATALOG

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _serialize_integration(conn: IntegrationConnection) -> IntegrationOut:
    meta = INTEGRATION_CATALOG[conn.provider]
    cfg = decrypt_json(conn.config_enc)
    return IntegrationOut(
        provider=conn.provider,
        display_name=meta["display_name"],
        description=meta["description"],
        availability_note=meta["availability_note"],
        status=conn.status,
        scopes=conn.scopes or meta["default_scopes"],
        auto_sync_enabled=conn.auto_sync_enabled,
        last_synced_at=conn.last_synced_at,
        required_fields=meta["required_fields"],
        configured_keys=sorted(k for k, v in cfg.items() if v),
    )


@router.get("", response_model=list[IntegrationOut])
def list_integrations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[IntegrationOut]:
    existing = {
        c.provider: c
        for c in db.scalars(
            select(IntegrationConnection).where(IntegrationConnection.user_id == current_user.id)
        )
    }
    created_any = False
    for provider in INTEGRATION_CATALOG:
        if provider not in existing:
            conn = IntegrationConnection(
                user_id=current_user.id,
                provider=provider,
                status="disconnected",
                scopes=INTEGRATION_CATALOG[provider]["default_scopes"],
            )
            db.add(conn)
            existing[provider] = conn
            created_any = True
    if created_any:
        db.commit()

    return [_serialize_integration(existing[p]) for p in INTEGRATION_CATALOG]


@router.put("/{provider}", response_model=IntegrationOut)
def update_integration(
    provider: ProviderType,
    payload: IntegrationUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> IntegrationOut:
    conn = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.user_id == current_user.id,
            IntegrationConnection.provider == provider,
        )
    )
    if not conn:
        conn = IntegrationConnection(user_id=current_user.id, provider=provider)
        db.add(conn)

    meta = INTEGRATION_CATALOG[provider]
    if not payload.connect:
        conn.status = "disconnected"
        conn.auto_sync_enabled = False
        conn.config_enc = None
    else:
        require_plan_feature(db, current_user, "allow_integrations", "External Integrations")
        existing_cfg = decrypt_json(conn.config_enc)
        merged = {**existing_cfg, **{k: str(v) for k, v in payload.config.items() if v}}
        missing = [req for req in meta["required_fields"] if not merged.get(req)]
        conn.config_enc = encrypt_json(merged)
        conn.scopes = payload.scopes or meta["default_scopes"]
        conn.auto_sync_enabled = payload.auto_sync_enabled
        conn.status = "configured" if not missing else "disconnected"
        if not missing:
            conn.last_synced_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(conn)
    return _serialize_integration(conn)


@router.post("/{provider}/test")
def test_integration(
    provider: ProviderType,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    conn = db.scalar(
        select(IntegrationConnection).where(
            IntegrationConnection.user_id == current_user.id,
            IntegrationConnection.provider == provider,
        )
    )
    if not conn or conn.status == "disconnected":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide required OAuth/API credentials first before validating the connector.",
        )
    cfg = decrypt_json(conn.config_enc)
    meta = INTEGRATION_CATALOG[provider]
    missing = [f for f in meta["required_fields"] if not cfg.get(f)]
    return {
        "provider": provider,
        "ready_for_oauth_flow": len(missing) == 0,
        "missing_fields": missing,
        "note": (
            "Credentials stored encrypted at rest. Complete live OAuth consent in production deployment with registered redirect URIs."
        ),
    }
