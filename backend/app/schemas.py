from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


# --- Auth & User ---

class UserRegister(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    timezone: str = Field(default="Asia/Kolkata", max_length=100)
    preferred_language: str = Field(default="en", max_length=20)
    privacy_consent: bool = True
    seed_sample_data: bool = False


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class GoogleAuthRequest(BaseModel):
    id_token: str = Field(min_length=10)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=10)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10)
    new_password: str = Field(min_length=8, max_length=128)


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, max_length=100)
    default_reminder_hour: int | None = Field(default=None, ge=0, le=23)
    preferred_language: str | None = Field(default=None, max_length=20)
    default_tone: str | None = Field(default=None, max_length=40)
    notification_preferences: dict[str, Any] | None = None
    ai_preferences: dict[str, Any] | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    email_verified: bool
    timezone: str
    default_reminder_hour: int
    preferred_language: str
    default_tone: str
    notification_preferences: dict[str, Any]
    ai_preferences: dict[str, Any]
    created_at: datetime


class AuthTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    verification_token_preview: str | None = None


# --- Categories ---

class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    default_interval_days: int = Field(default=30, ge=1, le=365)
    importance_weight: float = Field(default=1.0, ge=0.5, le=3.0)
    color_token: str = Field(default="indigo", max_length=40)


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    default_interval_days: int | None = Field(default=None, ge=1, le=365)
    importance_weight: float | None = Field(default=None, ge=0.5, le=3.0)
    color_token: str | None = Field(default=None, max_length=40)


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    default_interval_days: int
    importance_weight: float
    color_token: str
    is_system: bool
    contact_count: int = 0


# --- Contacts ---

ChannelType = Literal["email", "phone", "whatsapp", "linkedin", "in_person", "video", "message"]


class ContactCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    category_id: uuid.UUID | None = None
    profile_picture_url: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=64)
    email: EmailStr | None = None
    company: str | None = Field(default=None, max_length=200)
    organization: str | None = Field(default=None, max_length=200)
    designation: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    timezone: str | None = Field(default=None, max_length=100)
    birthday: date | None = None
    anniversary: date | None = None
    interests: list[str] = Field(default_factory=list)
    hobbies: list[str] = Field(default_factory=list)
    preferences: dict[str, Any] = Field(default_factory=dict)
    important_personal_info: str | None = None
    how_we_met: str | None = Field(default=None, max_length=500)
    where_we_met: str | None = Field(default=None, max_length=300)
    shared_connections: list[str] = Field(default_factory=list)
    relationship_notes: str | None = None
    preferred_channel: ChannelType = "email"
    custom_interval_days: int | None = Field(default=None, ge=1, le=365)
    importance_level: int = Field(default=3, ge=1, le=5)
    next_planned_interaction_at: datetime | None = None
    custom_fields: dict[str, Any] = Field(default_factory=dict)


class ContactUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    category_id: uuid.UUID | None = None
    profile_picture_url: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=64)
    email: EmailStr | None = None
    company: str | None = Field(default=None, max_length=200)
    organization: str | None = Field(default=None, max_length=200)
    designation: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    timezone: str | None = Field(default=None, max_length=100)
    birthday: date | None = None
    anniversary: date | None = None
    interests: list[str] | None = None
    hobbies: list[str] | None = None
    preferences: dict[str, Any] | None = None
    important_personal_info: str | None = None
    how_we_met: str | None = Field(default=None, max_length=500)
    where_we_met: str | None = Field(default=None, max_length=300)
    shared_connections: list[str] | None = None
    relationship_notes: str | None = None
    preferred_channel: ChannelType | None = None
    custom_interval_days: int | None = Field(default=None, ge=1, le=365)
    importance_level: int | None = Field(default=None, ge=1, le=5)
    next_planned_interaction_at: datetime | None = None
    custom_fields: dict[str, Any] | None = None
    is_archived: bool | None = None


class ContactOut(BaseModel):
    id: uuid.UUID
    category_id: uuid.UUID | None
    category_name: str | None = None
    category_color: str | None = None
    full_name: str
    profile_picture_url: str | None
    phone: str | None
    email: str | None
    company: str | None
    organization: str | None
    designation: str | None
    location: str | None
    timezone: str | None
    birthday: date | None
    anniversary: date | None
    interests: list[str]
    hobbies: list[str]
    preferences: dict[str, Any]
    important_personal_info: str | None = None
    how_we_met: str | None
    where_we_met: str | None
    shared_connections: list[str]
    relationship_notes: str | None = None
    preferred_channel: str
    custom_interval_days: int | None
    effective_interval_days: int = 30
    importance_level: int
    last_interaction_at: datetime | None
    next_planned_interaction_at: datetime | None
    custom_fields: dict[str, Any]
    engagement_score: float
    engagement_breakdown: dict[str, Any]
    relationship_status: str
    missing_fields: list[str] = Field(default_factory=list)
    recommended_interval_days: int = 30
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class ContactImportResult(BaseModel):
    imported_count: int
    skipped_count: int
    errors: list[str] = Field(default_factory=list)


# --- Interactions ---

InteractionType = Literal["call", "meeting", "email", "message", "video_conference", "social", "discussion"]


class InteractionCreate(BaseModel):
    contact_id: uuid.UUID
    interaction_type: InteractionType = "message"
    channel: str = Field(default="email", max_length=40)
    subject: str | None = Field(default=None, max_length=300)
    notes: str | None = None
    follow_up_action: str | None = None
    occurred_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)


class InteractionUpdate(BaseModel):
    interaction_type: InteractionType | None = None
    channel: str | None = Field(default=None, max_length=40)
    subject: str | None = Field(default=None, max_length=300)
    notes: str | None = None
    follow_up_action: str | None = None
    occurred_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)


class InteractionOut(BaseModel):
    id: uuid.UUID
    contact_id: uuid.UUID
    contact_name: str | None = None
    interaction_type: str
    channel: str
    subject: str | None
    notes: str | None = None
    follow_up_action: str | None
    occurred_at: datetime
    duration_minutes: int | None
    source: str
    created_at: datetime


# --- Important Events & Reminders ---

EventType = Literal[
    "birthday",
    "wedding_anniversary",
    "work_anniversary",
    "festival",
    "national_holiday",
    "professional_milestone",
    "personal_achievement",
    "meeting",
    "custom",
]


class EventCreate(BaseModel):
    contact_id: uuid.UUID | None = None
    event_type: EventType = "custom"
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    event_date: date
    event_time: time | None = None
    timezone: str | None = Field(default=None, max_length=100)
    is_recurring_annual: bool = True
    reminder_days_before: list[int] = Field(default_factory=lambda: [7, 1, 0])


class EventUpdate(BaseModel):
    contact_id: uuid.UUID | None = None
    event_type: EventType | None = None
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    event_date: date | None = None
    event_time: time | None = None
    timezone: str | None = Field(default=None, max_length=100)
    is_recurring_annual: bool | None = None
    reminder_days_before: list[int] | None = None


class EventOut(BaseModel):
    id: uuid.UUID
    contact_id: uuid.UUID | None
    contact_name: str | None = None
    event_type: str
    title: str
    description: str | None
    event_date: date
    next_occurrence: date
    days_until: int
    event_time: time | None
    timezone: str | None
    is_recurring_annual: bool
    reminder_days_before: list[int]
    is_holiday_preset: bool
    created_at: datetime


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID | None
    contact_id: uuid.UUID | None
    occurrence_date: date
    lead_days: int
    scheduled_for: datetime
    title: str
    body: str
    status: str
    delivered_at: datetime | None
    created_at: datetime


class ReminderUpdate(BaseModel):
    status: Literal["read", "dismissed"]


# --- Follow-Up Recommendations ---

class FollowUpAction(BaseModel):
    action: Literal["complete", "snooze", "reschedule", "dismiss", "reprioritize"]
    snooze_days: int | None = Field(default=None, ge=1, le=90)
    reschedule_date: date | None = None
    priority: Literal["high", "medium", "low"] | None = None
    log_interaction: bool = False
    interaction_notes: str | None = None


class FollowUpOut(BaseModel):
    id: uuid.UUID
    contact_id: uuid.UUID
    contact_name: str
    contact_company: str | None = None
    contact_category: str | None = None
    reason_code: str
    reason_text: str
    priority: str
    recommended_for_date: date
    snoozed_until: date | None
    status: str
    suggested_channel: str
    engagement_score: float = 0.0
    resolved_at: datetime | None
    created_at: datetime


# --- AI Assistant & Insights ---

ToneType = Literal["professional", "friendly", "casual", "respectful", "formal", "warm_distant"]


class DraftGenerateRequest(BaseModel):
    contact_id: uuid.UUID
    event_id: uuid.UUID | None = None
    occasion: str = Field(min_length=1, max_length=100)
    tone: ToneType = "friendly"
    extra_goal: str | None = Field(default=None, max_length=400)


class DraftUpdateRequest(BaseModel):
    subject: str | None = Field(default=None, max_length=300)
    body: str = Field(min_length=1)
    tone: ToneType | None = None


class DraftOut(BaseModel):
    id: uuid.UUID
    contact_id: uuid.UUID
    contact_name: str | None = None
    event_id: uuid.UUID | None
    occasion: str
    tone: str
    subject: str | None
    body: str
    context_used: list[str]
    generation_mode: str
    status: str
    approved_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


class ContactInsightsOut(BaseModel):
    contact_id: uuid.UUID
    contact_name: str
    engagement_score: float
    engagement_breakdown: dict[str, Any]
    relationship_status: str
    effective_interval_days: int
    recommended_interval_days: int
    interaction_summary: str
    conversation_starters: list[str]
    missing_fields: list[str]
    context_used: list[str]
    generation_mode: str
    cached: bool = False


class InsightsOverviewOut(BaseModel):
    total_contacts: int
    active_count: int
    needs_attention_count: int
    inactive_count: int
    dormant_count: int
    average_engagement_score: float
    category_distribution: list[dict[str, Any]]
    inactive_contacts: list[ContactOut]
    contacts_missing_info: list[dict[str, Any]]


class AIUsageSummaryOut(BaseModel):
    monthly_used: int
    monthly_limit: int
    total_tokens_30d: int
    estimated_cost_usd_30d: float


# --- Dashboard & Daily Briefing ---

class DashboardOut(BaseModel):
    total_contacts: int
    important_relationships: int
    people_to_contact_today: int
    overdue_follow_ups: int
    upcoming_events_count: int
    inactive_relationships: int
    pending_drafts: int
    unread_reminders: int
    daily_actions: list[FollowUpOut]
    upcoming_events: list[EventOut]
    recently_contacted: list[ContactOut]
    inactive_contacts: list[ContactOut]
    weekly_activity: list[dict[str, Any]]
    engagement_trends: list[dict[str, Any]]


class DailyBriefingOut(BaseModel):
    date: str
    timezone: str
    summary_text: str
    people_to_contact: list[FollowUpOut]
    upcoming_birthdays: list[EventOut]
    upcoming_anniversaries: list[EventOut]
    overdue_follow_ups_count: int
    important_connections: list[ContactOut]
    suggested_activities: list[str]


# --- Billing & Subscriptions ---

class SubscriptionPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str
    price_usd_cents: int
    price_inr_paise: int
    billing_interval: str
    max_contacts: int
    max_ai_drafts_per_month: int
    allow_advanced_insights: bool
    allow_integrations: bool
    allow_email_briefings: bool
    allow_csv_import: bool
    features_json: list[str]


class UserSubscriptionOut(BaseModel):
    id: uuid.UUID
    plan: SubscriptionPlanOut
    provider: str
    status: str
    current_period_start: datetime
    current_period_end: datetime | None
    cancel_at_period_end: bool
    contacts_used: int
    ai_drafts_used_this_month: int


class CheckoutRequest(BaseModel):
    plan_code: Literal["free", "pro", "premium"]
    provider: Literal["stripe", "razorpay", "sandbox"] = "stripe"
    currency: Literal["USD", "INR"] = "USD"


class CheckoutResponse(BaseModel):
    mode: str  # stripe_checkout | razorpay_order | sandbox_pending | downgraded | configuration_required
    checkout_url: str | None = None
    session_id: str | None = None
    razorpay_order_id: str | None = None
    razorpay_key_id: str | None = None
    amount_cents: int = 0
    currency: str = "USD"
    message: str


class BillingInvoiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    invoice_number: str
    provider: str
    amount_cents: int
    currency: str
    status: str
    description: str
    issued_at: datetime


# --- Integrations, Email Logs & Admin Analytics ---

ProviderType = Literal["google_calendar", "gmail", "google_contacts", "outlook", "whatsapp", "linkedin"]


class IntegrationUpdateRequest(BaseModel):
    auto_sync_enabled: bool = False
    scopes: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    connect: bool = True


class IntegrationOut(BaseModel):
    provider: str
    display_name: str
    description: str
    availability_note: str
    status: str
    scopes: list[str]
    auto_sync_enabled: bool
    last_synced_at: datetime | None
    required_fields: list[str]
    configured_keys: list[str]


class EmailDeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recipient_email: str
    category: str
    subject: str
    provider: str
    status: str
    error_message: str | None
    attempts: int
    created_at: datetime


class AdminAnalyticsOut(BaseModel):
    total_users: int
    verified_users: int
    active_users_30d: int
    new_registrations_30d: int
    total_contacts: int
    total_interactions: int
    follow_ups_completed: int
    ai_requests_30d: int
    estimated_ai_cost_usd_30d: float
    mrr_usd_cents: int
    subscriptions_by_plan: dict[str, int]
    recent_events: list[dict[str, Any]]
