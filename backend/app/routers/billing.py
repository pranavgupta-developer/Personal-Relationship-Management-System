from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models import (
    BillingInvoice,
    Contact,
    SubscriptionPlan,
    User,
    UserSubscription,
)
from app.schemas import (
    BillingInvoiceOut,
    CheckoutRequest,
    CheckoutResponse,
    SubscriptionPlanOut,
    UserSubscriptionOut,
)
from app.services.audit import log_audit_event, track_analytics_event
from app.services.billing import (
    apply_verified_subscription_event,
    ensure_default_plans,
    get_monthly_ai_usage_count,
    get_or_create_user_subscription,
    verify_razorpay_signature,
    verify_stripe_signature,
)

router = APIRouter(prefix="/billing", tags=["billing"])


def _serialize_subscription(db: Session, user: User, sub: UserSubscription) -> UserSubscriptionOut:
    contacts_used = int(
        db.scalar(
            select(func.count(Contact.id)).where(
                Contact.user_id == user.id,
                Contact.is_archived.is_(False),
            )
        )
        or 0
    )
    ai_used = get_monthly_ai_usage_count(db, user)
    return UserSubscriptionOut(
        id=sub.id,
        plan=SubscriptionPlanOut.model_validate(sub.plan),
        provider=sub.provider,
        status=sub.status,
        current_period_start=sub.current_period_start,
        current_period_end=sub.current_period_end,
        cancel_at_period_end=sub.cancel_at_period_end,
        contacts_used=contacts_used,
        ai_drafts_used_this_month=ai_used,
    )


@router.get("/plans", response_model=list[SubscriptionPlanOut])
def list_plans(db: Session = Depends(get_db)) -> list[SubscriptionPlanOut]:
    plans = ensure_default_plans(db)
    return [SubscriptionPlanOut.model_validate(p) for p in plans if p.is_active]


@router.get("/subscription", response_model=UserSubscriptionOut)
def get_my_subscription(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UserSubscriptionOut:
    sub = get_or_create_user_subscription(db, current_user)
    return _serialize_subscription(db, current_user, sub)


@router.get("/invoices", response_model=list[BillingInvoiceOut])
def list_my_invoices(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BillingInvoiceOut]:
    invoices = list(
        db.scalars(
            select(BillingInvoice)
            .where(BillingInvoice.user_id == current_user.id)
            .order_by(BillingInvoice.issued_at.desc())
        )
    )
    return [BillingInvoiceOut.model_validate(inv) for inv in invoices]


@router.post("/checkout", response_model=CheckoutResponse)
def create_checkout(
    payload: CheckoutRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CheckoutResponse:
    ensure_default_plans(db)
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == payload.plan_code))
    if not plan or not plan.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    sub = get_or_create_user_subscription(db, current_user)

    # Downgrade to Free directly
    if plan.code == "free":
        sub.plan_id = plan.id
        sub.provider = "free"
        sub.status = "active"
        sub.cancel_at_period_end = False
        sub.current_period_end = None
        track_analytics_event(db, "subscription_downgraded", user_id=current_user.id)
        db.commit()
        return CheckoutResponse(
            mode="downgraded",
            amount_cents=0,
            currency=payload.currency,
            message="Switched to the Free plan.",
        )

    amount = plan.price_inr_paise if payload.currency == "INR" else plan.price_usd_cents

    # Live Stripe Checkout Session when Stripe key is configured
    if payload.provider == "stripe" and settings.stripe_secret_key:
        try:
            resp = httpx.post(
                "https://api.stripe.com/v1/checkout/sessions",
                auth=(settings.stripe_secret_key, ""),
                data={
                    "mode": "subscription",
                    "success_url": f"{settings.app_base_url}/billing?checkout=success",
                    "cancel_url": f"{settings.app_base_url}/billing?checkout=canceled",
                    "client_reference_id": str(current_user.id),
                    "customer_email": current_user.email,
                    "metadata[user_id]": str(current_user.id),
                    "metadata[plan_code]": plan.code,
                    "line_items[0][quantity]": "1",
                    "line_items[0][price_data][currency]": payload.currency.lower(),
                    "line_items[0][price_data][unit_amount]": str(amount),
                    "line_items[0][price_data][recurring][interval]": plan.billing_interval,
                    "line_items[0][price_data][product_data][name]": f"KithAI {plan.name}",
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            session = resp.json()
            return CheckoutResponse(
                mode="stripe_checkout",
                checkout_url=session.get("url"),
                session_id=session.get("id"),
                amount_cents=amount,
                currency=payload.currency,
                message="Redirecting to Stripe Checkout. Paid features activate upon verified webhook confirmation.",
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Stripe Checkout creation failed: {exc}",
            ) from exc

    # Live Razorpay Order when Razorpay keys are configured
    if payload.provider == "razorpay" and settings.razorpay_key_id and settings.razorpay_key_secret:
        try:
            resp = httpx.post(
                "https://api.razorpay.com/v1/orders",
                auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
                json={
                    "amount": plan.price_inr_paise,
                    "currency": "INR",
                    "receipt": f"rcpt_{uuid.uuid4().hex[:12]}",
                    "notes": {"user_id": str(current_user.id), "plan_code": plan.code},
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            order = resp.json()
            return CheckoutResponse(
                mode="razorpay_order",
                razorpay_order_id=order.get("id"),
                razorpay_key_id=settings.razorpay_key_id,
                amount_cents=plan.price_inr_paise,
                currency="INR",
                message="Razorpay order created. Complete payment; subscription activates upon verified webhook.",
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Razorpay order creation failed: {exc}",
            ) from exc

    # Sandbox checkout flow (only when explicitly allowed in dev/test; STILL requires webhook confirmation step)
    if settings.allow_test_billing_simulation and settings.environment != "production":
        session_id = f"sbx_{plan.code}_{uuid.uuid4().hex[:10]}"
        return CheckoutResponse(
            mode="sandbox_pending",
            session_id=session_id,
            amount_cents=amount,
            currency=payload.currency,
            message=(
                "Test-mode checkout session created. Paid features remain locked until webhook confirmation completes."
            ),
        )

    return CheckoutResponse(
        mode="configuration_required",
        amount_cents=amount,
        currency=payload.currency,
        message=(
            f"Live {payload.provider} credentials are not configured on this server. "
            "Set PRM_STRIPE_SECRET_KEY / PRM_STRIPE_WEBHOOK_SECRET or PRM_RAZORPAY_KEY_ID / PRM_RAZORPAY_KEY_SECRET."
        ),
    )


@router.post("/sandbox/complete", response_model=UserSubscriptionOut)
def complete_sandbox_checkout(
    plan_code: str,
    provider: str = "stripe",
    currency: str = "USD",
    simulate_failure: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UserSubscriptionOut:
    """Dev/Test-only helper that dispatches a verified sandbox payment event through the billing engine."""
    if not settings.allow_test_billing_simulation or settings.environment == "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sandbox billing simulation is disabled in production.",
        )
    ensure_default_plans(db)
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == plan_code))
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    sub = apply_verified_subscription_event(
        db,
        provider=f"{provider}_sandbox",
        external_event_id=f"evt_sbx_{uuid.uuid4().hex[:12]}",
        event_type="payment_failed" if simulate_failure else "checkout.session.completed",
        user=current_user,
        plan=plan,
        provider_subscription_id=f"sub_sbx_{uuid.uuid4().hex[:8]}",
        provider_payment_id=f"pay_sbx_{uuid.uuid4().hex[:8]}",
        currency=currency,
        payment_succeeded=not simulate_failure,
        payload_summary={"plan_code": plan.code, "sandbox": True},
    )
    return _serialize_subscription(db, current_user, sub)


@router.post("/webhooks/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str = Header(default="", alias="Stripe-Signature"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    raw_body = await request.body()
    if not verify_stripe_signature(raw_body, stripe_signature, settings.stripe_webhook_secret):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe signature.")

    event = json.loads(raw_body.decode("utf-8"))
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    obj = event.get("data", {}).get("object", {})
    metadata = obj.get("metadata") or {}
    user_id_str = metadata.get("user_id") or obj.get("client_reference_id")
    plan_code = metadata.get("plan_code") or "pro"

    if not user_id_str or not event_id:
        return {"status": "ignored"}

    user = db.scalar(select(User).where(User.id == uuid.UUID(str(user_id_str))))
    ensure_default_plans(db)
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == plan_code))
    if not user or not plan:
        return {"status": "ignored"}

    if event_type in ("checkout.session.completed", "invoice.payment_succeeded"):
        apply_verified_subscription_event(
            db,
            provider="stripe",
            external_event_id=event_id,
            event_type=event_type,
            user=user,
            plan=plan,
            provider_subscription_id=obj.get("subscription"),
            provider_payment_id=obj.get("payment_intent") or obj.get("id"),
            currency=str(obj.get("currency") or "USD").upper(),
            payment_succeeded=True,
            payload_summary={"event_type": event_type, "plan_code": plan_code},
        )
    elif event_type == "invoice.payment_failed":
        apply_verified_subscription_event(
            db,
            provider="stripe",
            external_event_id=event_id,
            event_type=event_type,
            user=user,
            plan=plan,
            provider_subscription_id=obj.get("subscription"),
            currency=str(obj.get("currency") or "USD").upper(),
            payment_succeeded=False,
            payload_summary={"event_type": event_type},
        )
    elif event_type == "customer.subscription.deleted":
        sub = get_or_create_user_subscription(db, user)
        free_plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "free"))
        if free_plan:
            sub.plan_id = free_plan.id
        sub.status = "canceled"
        sub.cancel_at_period_end = True
        db.commit()

    return {"status": "processed"}


@router.post("/webhooks/razorpay")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str = Header(default="", alias="X-Razorpay-Signature"),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    raw_body = await request.body()
    if not verify_razorpay_signature(raw_body, x_razorpay_signature, settings.razorpay_webhook_secret):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Razorpay signature.")

    event = json.loads(raw_body.decode("utf-8"))
    event_type = str(event.get("event") or "")
    payment_entity = event.get("payload", {}).get("payment", {}).get("entity", {})
    notes = payment_entity.get("notes") or {}
    event_id = str(event.get("account_id", "") + ":" + str(payment_entity.get("id", "")) + ":" + event_type)
    user_id_str = notes.get("user_id")
    plan_code = notes.get("plan_code") or "pro"

    if not user_id_str:
        return {"status": "ignored"}

    user = db.scalar(select(User).where(User.id == uuid.UUID(str(user_id_str))))
    ensure_default_plans(db)
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == plan_code))
    if not user or not plan:
        return {"status": "ignored"}

    if event_type in ("payment.captured", "subscription.charged"):
        apply_verified_subscription_event(
            db,
            provider="razorpay",
            external_event_id=event_id,
            event_type=event_type,
            user=user,
            plan=plan,
            provider_payment_id=payment_entity.get("id"),
            currency="INR",
            payment_succeeded=True,
            payload_summary={"event_type": event_type, "plan_code": plan_code},
        )
    elif event_type == "payment.failed":
        apply_verified_subscription_event(
            db,
            provider="razorpay",
            external_event_id=event_id,
            event_type=event_type,
            user=user,
            plan=plan,
            provider_payment_id=payment_entity.get("id"),
            currency="INR",
            payment_succeeded=False,
            payload_summary={"event_type": event_type},
        )

    return {"status": "processed"}


@router.post("/cancel", response_model=UserSubscriptionOut)
def cancel_subscription(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UserSubscriptionOut:
    sub = get_or_create_user_subscription(db, current_user)
    free_plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "free"))
    if free_plan and sub.plan_id != free_plan.id:
        sub.cancel_at_period_end = True
        sub.status = "canceled"
        sub.plan_id = free_plan.id
        sub.provider = "free"
        track_analytics_event(db, "subscription_canceled", user_id=current_user.id)
        log_audit_event(db, "billing.subscription_canceled", user_id=current_user.id)
        db.commit()
    loaded = db.scalar(
        select(UserSubscription).options(joinedload(UserSubscription.plan)).where(UserSubscription.id == sub.id)
    )
    return _serialize_subscription(db, current_user, loaded or sub)
