from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_admin
from app.models import (
    AIUsageLog,
    AnalyticsEvent,
    Contact,
    FollowUpRecommendation,
    Interaction,
    SubscriptionPlan,
    User,
    UserSubscription,
)
from app.schemas import AdminAnalyticsOut, SubscriptionPlanOut
from app.services.billing import ensure_default_plans

router = APIRouter(prefix="/admin", tags=["admin-analytics"])


class PlanLimitPatch(BaseModel):
    max_contacts: int | None = None
    max_ai_drafts_per_month: int | None = None
    price_usd_cents: int | None = None
    price_inr_paise: int | None = None
    allow_advanced_insights: bool | None = None
    allow_integrations: bool | None = None
    allow_email_briefings: bool | None = None
    allow_csv_import: bool | None = None


@router.get("/analytics", response_model=AdminAnalyticsOut)
def get_admin_analytics(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
) -> AdminAnalyticsOut:
    ensure_default_plans(db)
    cutoff_30d = datetime.now(timezone.utc) - timedelta(days=30)

    total_users = int(db.scalar(select(func.count(User.id))) or 0)
    verified_users = int(db.scalar(select(func.count(User.id)).where(User.email_verified.is_(True))) or 0)
    new_regs = int(db.scalar(select(func.count(User.id)).where(User.created_at >= cutoff_30d)) or 0)
    active_users_30d = int(
        db.scalar(
            select(func.count(func.distinct(AnalyticsEvent.user_id))).where(
                AnalyticsEvent.created_at >= cutoff_30d,
                AnalyticsEvent.user_id.is_not(None),
            )
        )
        or 0
    )
    total_contacts = int(db.scalar(select(func.count(Contact.id))) or 0)
    total_interactions = int(db.scalar(select(func.count(Interaction.id))) or 0)
    follow_ups_completed = int(
        db.scalar(
            select(func.count(FollowUpRecommendation.id)).where(
                FollowUpRecommendation.status == "completed"
            )
        )
        or 0
    )

    ai_row = db.execute(
        select(
            func.count(AIUsageLog.id),
            func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0.0),
        ).where(AIUsageLog.created_at >= cutoff_30d)
    ).one()

    subs = list(db.scalars(select(UserSubscription).options(joinedload(UserSubscription.plan))))
    by_plan: dict[str, int] = {}
    mrr_usd_cents = 0
    for s in subs:
        if s.plan:
            by_plan[s.plan.code] = by_plan.get(s.plan.code, 0) + 1
            if s.status == "active":
                mrr_usd_cents += s.plan.price_usd_cents

    recent_evts = list(
        db.scalars(
            select(AnalyticsEvent).order_by(AnalyticsEvent.created_at.desc()).limit(25)
        )
    )
    return AdminAnalyticsOut(
        total_users=total_users,
        verified_users=verified_users,
        active_users_30d=active_users_30d,
        new_registrations_30d=new_regs,
        total_contacts=total_contacts,
        total_interactions=total_interactions,
        follow_ups_completed=follow_ups_completed,
        ai_requests_30d=int(ai_row[0] or 0),
        estimated_ai_cost_usd_30d=round(float(ai_row[1] or 0.0), 6),
        mrr_usd_cents=mrr_usd_cents,
        subscriptions_by_plan=by_plan,
        recent_events=[
            {
                "event_name": e.event_name,
                "properties": e.properties,
                "created_at": e.created_at.isoformat(),
            }
            for e in recent_evts
        ],
    )


@router.patch("/plans/{plan_code}", response_model=SubscriptionPlanOut)
def update_plan_limits(
    plan_code: str,
    payload: PlanLimitPatch,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_admin),
) -> SubscriptionPlanOut:
    ensure_default_plans(db)
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == plan_code))
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    for key, val in payload.model_dump(exclude_unset=True).items():
        setattr(plan, key, val)
    db.commit()
    db.refresh(plan)
    return SubscriptionPlanOut.model_validate(plan)
