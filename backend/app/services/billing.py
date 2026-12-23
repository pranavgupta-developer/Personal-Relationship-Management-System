from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import (
    AIUsageLog,
    BillingInvoice,
    Contact,
    PaymentWebhookEvent,
    SubscriptionPlan,
    User,
    UserSubscription,
)
from app.services.audit import log_audit_event, track_analytics_event
from app.services.email import send_email

DEFAULT_PLANS = [
    {
        "code": "free",
        "name": "Free",
        "description": "Essential relationship tracking for getting started.",
        "price_usd_cents": 0,
        "price_inr_paise": 0,
        "max_contacts": 25,
        "max_ai_drafts_per_month": 15,
        "allow_advanced_insights": False,
        "allow_integrations": False,
        "allow_email_briefings": False,
        "allow_csv_import": False,
        "features_json": [
            "Up to 25 contacts",
            "Manual interaction history & reminders",
            "15 AI message drafts / month",
            "Birthday & anniversary tracking",
        ],
        "sort_order": 1,
    },
    {
        "code": "pro",
        "name": "Pro",
        "description": "Full relationship intelligence and smart daily follow-ups for active networkers.",
        "price_usd_cents": 1500,
        "price_inr_paise": 99900,
        "max_contacts": 500,
        "max_ai_drafts_per_month": 250,
        "allow_advanced_insights": True,
        "allow_integrations": True,
        "allow_email_briefings": True,
        "allow_csv_import": True,
        "features_json": [
            "Up to 500 contacts + CSV import",
            "Smart Follow-Up Engine & engagement analytics",
            "250 AI drafts & insights / month",
            "Calendar & contact integrations + email briefings",
        ],
        "sort_order": 2,
    },
    {
        "code": "premium",
        "name": "Premium",
        "description": "Unlimited networking power, deep AI insights, and priority support.",
        "price_usd_cents": 3900,
        "price_inr_paise": 249900,
        "max_contacts": -1,
        "max_ai_drafts_per_month": -1,
        "allow_advanced_insights": True,
        "allow_integrations": True,
        "allow_email_briefings": True,
        "allow_csv_import": True,
        "features_json": [
            "Unlimited contacts & custom fields",
            "Unlimited AI message drafts & relationship memory",
            "All calendar, email & modular API integrations",
            "Daily briefings, full analytics & priority support",
        ],
        "sort_order": 3,
    },
]


def ensure_default_plans(db: Session) -> list[SubscriptionPlan]:
    """Ensure configurable Free/Pro/Premium plans exist in the database."""
    existing = {p.code: p for p in db.scalars(select(SubscriptionPlan))}
    created = False
    for spec in DEFAULT_PLANS:
        if spec["code"] not in existing:
            plan = SubscriptionPlan(**spec)
            db.add(plan)
            existing[spec["code"]] = plan
            created = True
    if created:
        db.commit()
    return sorted(existing.values(), key=lambda p: p.sort_order)


def get_or_create_user_subscription(db: Session, user: User) -> UserSubscription:
    """Return the user's subscription, creating a Free tier subscription if absent."""
    ensure_default_plans(db)
    sub = db.scalar(
        select(UserSubscription)
        .options(joinedload(UserSubscription.plan))
        .where(UserSubscription.user_id == user.id)
    )
    if sub:
        return sub

    free_plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "free"))
    assert free_plan is not None
    sub = UserSubscription(
        user_id=user.id,
        plan_id=free_plan.id,
        provider="free",
        status="active",
        current_period_start=datetime.now(timezone.utc),
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return db.scalar(
        select(UserSubscription)
        .options(joinedload(UserSubscription.plan))
        .where(UserSubscription.id == sub.id)
    )  # type: ignore[return-value]


def get_active_plan(db: Session, user: User) -> SubscriptionPlan:
    sub = get_or_create_user_subscription(db, user)
    if sub.status in ("active", "trialing"):
        return sub.plan
    # Past due or canceled subscriptions fall back to free entitlements
    free_plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "free"))
    assert free_plan is not None
    return free_plan


def get_monthly_ai_usage_count(db: Session, user: User) -> int:
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    count = db.scalar(
        select(func.count(AIUsageLog.id)).where(
            AIUsageLog.user_id == user.id,
            AIUsageLog.created_at >= month_start,
            AIUsageLog.cached.is_(False),
        )
    )
    return int(count or 0)


def check_contact_quota(db: Session, user: User, additional: int = 1) -> None:
    plan = get_active_plan(db, user)
    if plan.max_contacts < 0:
        return
    current_count = int(
        db.scalar(
            select(func.count(Contact.id)).where(
                Contact.user_id == user.id,
                Contact.is_archived.is_(False),
            )
        )
        or 0
    )
    if current_count + additional > plan.max_contacts:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"Your {plan.name} plan allows up to {plan.max_contacts} active contacts "
                f"(currently {current_count}). Upgrade to Pro or Premium to add more."
            ),
        )


def check_ai_quota(db: Session, user: User) -> SubscriptionPlan:
    plan = get_active_plan(db, user)
    if plan.max_ai_drafts_per_month < 0:
        return plan
    used = get_monthly_ai_usage_count(db, user)
    if used >= plan.max_ai_drafts_per_month:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                f"Monthly AI quota reached ({used}/{plan.max_ai_drafts_per_month} on {plan.name} plan). "
                "Upgrade your plan for higher limits."
            ),
        )
    return plan


def require_plan_feature(db: Session, user: User, feature_attr: str, feature_label: str) -> SubscriptionPlan:
    plan = get_active_plan(db, user)
    if not getattr(plan, feature_attr, False):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"{feature_label} requires a Pro or Premium subscription.",
        )
    return plan


def verify_stripe_signature(payload_bytes: bytes, signature_header: str, secret: str) -> bool:
    """Verify Stripe-Signature header (t=...,v1=...) using HMAC-SHA256."""
    if not secret or not signature_header:
        return False
    parts: dict[str, str] = {}
    for item in signature_header.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip()] = v.strip()
    ts = parts.get("t")
    v1 = parts.get("v1")
    if not ts or not v1:
        return False
    signed_payload = f"{ts}.".encode("utf-8") + payload_bytes
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


def verify_razorpay_signature(payload_bytes: bytes, signature_header: str, secret: str) -> bool:
    """Verify X-Razorpay-Signature header using HMAC-SHA256."""
    if not secret or not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def apply_verified_subscription_event(
    db: Session,
    *,
    provider: str,
    external_event_id: str,
    event_type: str,
    user: User,
    plan: SubscriptionPlan,
    provider_subscription_id: str | None = None,
    provider_payment_id: str | None = None,
    currency: str = "USD",
    payment_succeeded: bool = True,
    payload_summary: dict[str, Any] | None = None,
) -> UserSubscription:
    """
    Idempotently apply a verified payment/subscription webhook event:
    - Deduplicates via PaymentWebhookEvent
    - Activates paid plan ONLY when payment_succeeded is True
    - Records BillingInvoice and sends billing email log
    """
    existing_evt = db.scalar(
        select(PaymentWebhookEvent).where(
            PaymentWebhookEvent.provider == provider,
            PaymentWebhookEvent.external_event_id == external_event_id,
        )
    )
    sub = get_or_create_user_subscription(db, user)
    if existing_evt:
        return sub

    now = datetime.now(timezone.utc)
    db.add(
        PaymentWebhookEvent(
            provider=provider,
            external_event_id=external_event_id,
            event_type=event_type,
            signature_valid=True,
            payload_summary=payload_summary or {},
            processed_at=now,
        )
    )

    amount = plan.price_inr_paise if currency.upper() == "INR" else plan.price_usd_cents
    inv_num = f"INV-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

    if payment_succeeded:
        sub.plan = plan
        sub.plan_id = plan.id
        sub.provider = provider
        sub.provider_subscription_id = provider_subscription_id or sub.provider_subscription_id
        sub.status = "active"
        sub.cancel_at_period_end = False
        sub.current_period_start = now
        sub.current_period_end = now + timedelta(days=30)

        db.add(
            BillingInvoice(
                user_id=user.id,
                subscription_id=sub.id,
                invoice_number=inv_num,
                provider=provider,
                provider_payment_id=provider_payment_id,
                amount_cents=amount,
                currency=currency.upper(),
                status="paid",
                description=f"KithAI {plan.name} Plan ({plan.billing_interval})",
                issued_at=now,
            )
        )
        track_analytics_event(
            db,
            "subscription_upgraded",
            user_id=user.id,
            properties={"plan": plan.code, "provider": provider, "currency": currency.upper()},
        )
        log_audit_event(
            db,
            "billing.subscription_activated",
            user_id=user.id,
            resource_type="subscription",
            resource_id=str(sub.id),
            metadata={"plan": plan.code, "provider": provider},
        )
        if user.notification_preferences.get("billing_notifications", True):
            send_email(
                db,
                user_id=user.id,
                recipient_email=user.email,
                category="billing",
                subject=f"KithAI {plan.name} subscription active ({inv_num})",
                body_text=(
                    f"Hi {user.full_name},\n\n"
                    f"Your payment was verified and your KithAI {plan.name} plan is now active.\n"
                    f"Invoice: {inv_num}\nProvider: {provider}\n"
                ),
            )
    else:
        sub.status = "past_due"
        db.add(
            BillingInvoice(
                user_id=user.id,
                subscription_id=sub.id,
                invoice_number=inv_num,
                provider=provider,
                provider_payment_id=provider_payment_id,
                amount_cents=amount,
                currency=currency.upper(),
                status="failed",
                description=f"Failed charge for KithAI {plan.name} Plan",
                issued_at=now,
            )
        )
        log_audit_event(
            db,
            "billing.payment_failed",
            user_id=user.id,
            resource_type="subscription",
            resource_id=str(sub.id),
            metadata={"plan": plan.code, "provider": provider},
        )
        if user.notification_preferences.get("billing_notifications", True):
            send_email(
                db,
                user_id=user.id,
                recipient_email=user.email,
                category="billing",
                subject=f"Action required: KithAI payment failed ({inv_num})",
                body_text=(
                    f"Hi {user.full_name},\n\n"
                    f"We could not process your subscription payment for KithAI {plan.name}. "
                    "Please update your payment method in Billing settings."
                ),
            )

    db.commit()
    return db.scalar(
        select(UserSubscription)
        .options(joinedload(UserSubscription.plan))
        .where(UserSubscription.id == sub.id)
    )  # type: ignore[return-value]
