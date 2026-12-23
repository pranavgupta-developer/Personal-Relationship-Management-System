# KithAI Technical & Commercial Readiness Audit Report

**Audit Date:** 2026-12-23  
**Scope:** Full-stack inspection of `backend/app/`, `backend/tests/`, and `frontend/src/`.

---

## Executive Summary

The initial KithAI MVP delivers a clean PostgreSQL + FastAPI + Next.js foundation with working contact management, encrypted sensitive notes, deterministic engagement scoring, timezone-aware deduplicated reminders, and context-grounded AI message drafting. However, it is currently a **single-tenant-style MVP** lacking commercial SaaS infrastructure: there are no subscription plans or payment webhooks, no AI usage quotas or cost controls, incomplete auth lifecycle flows (email verification, password reset, session revocation), unrestricted admin-level backup access, and missing CSV import / avatar upload / email delivery / product analytics.

---

## Prioritized Findings

### CRITICAL (Security & Commercial Blockers)

1. **Unrestricted Database Backup Endpoint (`backend/app/routers/privacy.py`)**
   - `POST /api/v1/privacy/backup` executes `pg_dump` on the entire multi-tenant `prm_db` for *any* authenticated user and returns the server file path. Must be restricted strictly to `admin` users.
2. **No Rate Limiting, Security Headers, or Security Audit Trail (`backend/app/main.py`)**
   - Auth endpoints (`/auth/login`, `/auth/register`) and AI endpoints have no brute-force or cost-abuse rate limiting, HTTP responses lack hardening headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), and security-sensitive actions are not recorded in an audit log.
3. **Missing Subscription, Plan Quota & Verified Payment Infrastructure**
   - No `subscription_plans`, `user_subscriptions`, `billing_invoices`, or `payment_webhook_events` models. Paid features cannot be gated and Stripe/Razorpay webhooks cannot be verified.
4. **Unbounded AI Usage & Cost Exposure (`backend/app/services/ai_assistant.py`, `backend/app/routers/ai.py`)**
   - No per-user monthly AI quotas, token/cost logging, or response caching for repeated insight queries. Unlimited external LLM calls pose direct margin risk.
5. **CSV Export Formula Injection (`backend/app/routers/privacy.py`)**
   - Contact strings beginning with `=`, `+`, `-`, `@` are written unescaped into CSV exports.

### HIGH (Essential Functionality & SaaS Gaps)

6. **Incomplete SaaS Auth & Session Lifecycle (`backend/app/routers/auth.py`, `frontend/src/components/AuthContext.tsx`)**
   - Missing email verification, password reset tokens, server-side logout/session revocation (`token_version`), optional Google ID token authentication, and `admin` vs `user` RBAC.
7. **Missing Contact CSV Import & Secure Avatar Upload (`backend/app/routers/contacts.py`, `frontend/src/components/ContactFormModal.tsx`)**
   - Users can export CSV/JSON and enter an external image URL, but cannot import contacts from CSV or upload profile images with server-side MIME/size validation.
8. **Missing Email Notification Delivery & Daily Briefing Pipeline (`backend/app/services/events.py`)**
   - Reminders exist only in-app (`reminder_notifications`); there is no email delivery adapter (SMTP/Resend), delivery attempt ledger, or Daily Relationship Briefing generator.
9. **Missing Product Analytics & Admin BI Dashboard**
   - No aggregated tracking for registrations, active users, contact creation, follow-up completions, AI usage, or subscription conversions/cancellations.
10. **Missing Legal Pages & Production Deployment Configuration**
    - No Privacy Policy, Terms of Service, or Subscription Disclosures in the UI, and no `Dockerfile` / `docker-compose.yml` / `.env.production.example` / `DEPLOYMENT.md`.

### MEDIUM (Reliability, UX & Testing Gaps)

11. **Browser `window.confirm()` Used for Destructive Operations**
    - `contacts/page.tsx`, `events/page.tsx`, `interactions/page.tsx`, and `settings/page.tsx` use native browser `confirm()` instead of accessible `<ModalDialog>` confirmation flows.
12. **Missing Global Error/Success Toast Feedback & 401 Session Sync**
    - Failed mutations (such as hitting plan limits) are not consistently surfaced via accessible toast/status alerts, and `401` token expiration in `apiFetch` does not immediately update `AuthContext`.
13. **Cross-Account Multi-Tenant Isolation Not Explicitly Tested**
    - `backend/tests/test_prm.py` tests single-user flows but does not assert that User B is blocked from reading, updating, or deleting User A's contacts, interactions, events, drafts, or billing data.

### LOW (Polish & Enhancements)

14. **Server-Local `date.today()` in `dashboard.py` & `intelligence.py`**
    - Should derive today's date in the authenticated user's configured `user.timezone`.
15. **No Plan Comparison / Product Overview on Landing Auth Screen**
    - New visitors see only an auth card without clear plan tiers or value summary.

---

## Remediation Plan

We will resolve all Critical, High, Medium, and Low findings across the existing codebase in clean phases:
1. **Database & Models + Alembic Migration:** Extend `User` and add `AuthToken`, `AuditLog`, `SubscriptionPlan`, `UserSubscription`, `BillingInvoice`, `PaymentWebhookEvent`, `AIUsageLog`, `AICacheEntry`, `EmailDeliveryLog`, and `AnalyticsEvent`.
2. **Backend Security, Multi-Tenancy, Auth, Upload, Import & Notifications:** Implement rate limiting, security headers, audit logging, email verification/reset, Google auth adapter, avatar upload, CSV import/sanitization, and email/briefing pipeline.
3. **Monetization & AI Cost Engine:** Configurable DB-driven plans (`free`, `pro`, `premium`), plan quota enforcement, Stripe + Razorpay checkout & HMAC-verified webhooks, AI token/cost tracking, and insight caching.
4. **Frontend SaaS Experience:** Pricing & Billing page, Admin Analytics dashboard, Legal pages, Auth reset/verify flows, CSV import & avatar upload UI, accessible confirmation dialogs & toasts.
5. **Verification & Deployment:** Full backend + cross-account isolation + webhook + frontend test suite, production Docker/deployment configuration, and `DEPLOYMENT.md`.
