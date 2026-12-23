# AI-Powered Personal Relationship Management System (PRM) — Architecture & Design

> **Central Purpose:** *Never lose an important relationship simply because I forgot to reach out.*

---

## 1. Product Architecture

The PRM is built as a **proactive, privacy-first, modular web platform** following a clean 3-tier architecture with a deterministic scheduling/intelligence core and a strict, context-grounded AI communication layer.

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         Next.js + TypeScript UI                         │
│  Dashboard │ Contacts │ Insights │ Events │ Follow-Ups │ AI │ History   │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ HTTPS / REST JSON + Bearer JWT
┌───────────────────────────────────▼─────────────────────────────────────┐
│                          FastAPI Backend API                            │
│  ┌───────────────┐ ┌──────────────────┐ ┌────────────────────────────┐ │
│  │ Auth & Crypto │ │ Relationship &   │ │ Event, Timezone &          │ │
│  │ (JWT, Argon2, │ │ Follow-Up Engine │ │ Deduplicated Reminder      │ │
│  │  Fernet PII)  │ │ (Deterministic)  │ │ Scheduler (APScheduler)    │ │
│  └───────────────┘ └──────────────────┘ └────────────────────────────┘ │
│  ┌────────────────────────────────────┐ ┌────────────────────────────┐ │
│  │ AI Communication & Insights Layer  │ │ Modular Integration Hub    │ │
│  │ • Strict No-Fabrication Grounding  │ │ • Google Calendar / Gmail  │ │
│  │ • PII Minimization                 │ │ • Google Contacts / Outlook│ │
│  │ • Explicit Approval Workflow       │ │ • WhatsApp / LinkedIn APIs │ │
│  └────────────────────────────────────┘ └────────────────────────────┘ │
└───────────────────────────┬───────────────────────────┬─────────────────┘
                            │ SQLAlchemy 2.0            │ HTTPS (Optional)
┌───────────────────────────▼───────────┐   ┌───────────▼─────────────────┐
│         PostgreSQL 18 Database        │   │  External LLM Provider      │
│  • Encrypted PII columns at rest      │   │  (OpenAI / Gemini via       │
│  • Unique reminder deduplication keys │   │   pluggable provider, or    │
│  • JSONB custom fields & metadata     │   │   local grounded fallback)  │
└───────────────────────────────────────┘   └─────────────────────────────┘
```

### Core Architectural Principles
1. **Deterministic Logic for Math, Dates & Metrics:** Engagement scores, follow-up due dates, inactivity detection, recurring birthday/anniversary occurrences, leap-year handling, and timezone scheduling are computed deterministically using Python (`zoneinfo`, `datetime`) and SQL — never delegated to an LLM.
2. **Context-Grounded AI Without Fabrication:** The LLM receives only minimized, explicit relationship metadata (preferred name, role, category, interests, recent interaction notes, occasion) — never raw sensitive contact identifiers like phone numbers or credentials. Prompts and response checks forbid inventing past conversations or facts, and every draft lists `context_used` so the user can audit it before approving.
3. **Human-in-the-Loop Outbound Safety:** No external message is ever sent automatically by default. Every AI draft moves through `draft -> approved -> sent` with explicit user review and editing.
4. **Modularity & Honest Integration Boundaries:** Third-party integrations (Google Calendar, Gmail, Google Contacts, Microsoft Outlook, WhatsApp Business API, LinkedIn) sit behind a unified `IntegrationAdapter` contract with consent-based scopes and encrypted credential storage.

---

## 2. Recommended Technology Stack & Justification

| Layer | Choice | Justification |
|---|---|---|
| **Frontend** | **Next.js (App Router) + React + TypeScript + Tailwind CSS v4** | Type-safe UI, fast client/server transitions, responsive layout, native HTML `<dialog>` / `:user-invalid` / `light-dark()` / `Temporal` support without heavy runtime bloat. |
| **Backend** | **Python 3.14 + FastAPI + Pydantic v2** | Clean REST APIs, automatic OpenAPI docs, strict request/response validation, native Python `zoneinfo` and cryptography ecosystem. |
| **ORM & Migrations** | **SQLAlchemy 2.0 + psycopg 3 + Alembic** | Production-grade relational modeling, explicit schema migrations, JSONB support, and transactional integrity. |
| **Database** | **PostgreSQL 18** | ACID compliance, `JSONB` for extensible custom contact fields and engagement breakdowns, unique constraints for reminder deduplication, and `pg_dump` backups. |
| **Security & Crypto** | **PyJWT + PBKDF2/Argon2 + `cryptography.fernet`** | Standard stateless JWT auth, salted password hashing, and authenticated symmetric encryption (AES-128-CBC + HMAC-SHA256) at rest for sensitive notes, personal info, and integration secrets. |
| **Background Jobs** | **APScheduler (with idempotent DB tasks)** | Lightweight in-process/worker scheduler without requiring Redis/Celery operational overhead for a personal assistant MVP, backed by DB uniqueness guarantees. |
| **AI Provider** | **Pluggable `httpx` LLM Adapter (OpenAI / Gemini) + Local Grounded Fallback** | Zero-lock-in provider interface that degrades gracefully to deterministic context-grounded templates when offline or unconfigured. |

---

## 3. Database Schema & Entity Relationships

```
users (1) ──< (N) relationship_categories
  │
  ├──< (N) contacts >── (1) relationship_categories
  │         │
  │         ├──< (N) interactions
  │         ├──< (N) important_events ──< (N) reminder_notifications
  │         ├──< (N) follow_up_recommendations
  │         └──< (N) message_drafts
  │
  └──< (N) integration_connections
```

### Key Entities & Constraints
- **`users`**: `id` (UUID PK), `email` (unique), `full_name`, `password_hash`, `timezone` (IANA), `default_reminder_hour`, `created_at`, `updated_at`.
- **`relationship_categories`**: `id` (UUID PK), `user_id` (FK), `name`, `slug`, `default_interval_days`, `importance_weight`, `color_token`, `is_system`.
- **`contacts`**: `id` (UUID PK), `user_id` (FK), `category_id` (FK), `full_name`, `profile_picture_url`, `phone`, `email`, `company`, `organization`, `designation`, `location`, `timezone`, `birthday` (`DATE`), `anniversary` (`DATE`), `interests` (`JSONB`), `hobbies` (`JSONB`), `preferences` (`JSONB`), `important_personal_info_enc` (`TEXT`, encrypted), `how_we_met`, `where_we_met`, `shared_connections` (`JSONB`), `relationship_notes_enc` (`TEXT`, encrypted), `preferred_channel`, `custom_interval_days`, `importance_level` (1–5), `last_interaction_at` (`TIMESTAMPTZ`), `next_planned_interaction_at` (`TIMESTAMPTZ`), `custom_fields` (`JSONB`), `engagement_score` (`FLOAT`), `engagement_breakdown` (`JSONB`), `relationship_status`, `is_archived`.
- **`interactions`**: `id` (UUID PK), `user_id` (FK), `contact_id` (FK CASCADE), `interaction_type`, `channel`, `subject`, `notes_enc` (`TEXT`, encrypted), `follow_up_action`, `occurred_at` (`TIMESTAMPTZ`), `duration_minutes`, `source`, `external_id`.
- **`important_events`**: `id` (UUID PK), `user_id` (FK), `contact_id` (FK nullable), `event_type`, `title`, `description`, `event_date` (`DATE`), `event_time` (`TIME`), `timezone`, `is_recurring_annual` (`BOOL`), `reminder_days_before` (`JSONB`), `is_holiday_preset` (`BOOL`).
- **`reminder_notifications`**: `id` (UUID PK), `user_id` (FK), `event_id` (FK nullable), `contact_id` (FK nullable), `occurrence_date` (`DATE`), `lead_days` (`INT`), `scheduled_for` (`TIMESTAMPTZ`), `title`, `body`, `status`, `delivered_at`.
  - **Deduplication Unique Constraint:** `UNIQUE (user_id, event_id, occurrence_date, lead_days)`.
- **`follow_up_recommendations`**: `id` (UUID PK), `user_id` (FK), `contact_id` (FK CASCADE), `reason_code`, `reason_text`, `priority`, `recommended_for_date` (`DATE`), `snoozed_until` (`DATE`), `status`, `suggested_channel`, `resolved_at`.
- **`message_drafts`**: `id` (UUID PK), `user_id` (FK), `contact_id` (FK CASCADE), `event_id` (FK nullable), `occasion`, `tone`, `subject`, `body`, `context_used` (`JSONB`), `generation_mode`, `status`, `approved_at`, `sent_at`.
- **`integration_connections`**: `id` (UUID PK), `user_id` (FK), `provider`, `status`, `config_enc` (`TEXT`, encrypted), `scopes` (`JSONB`), `last_synced_at`, `auto_sync_enabled`.

---

## 4. Feature Breakdown

| Domain | Implemented Capabilities |
|---|---|
| **Contact Management** | Full CRUD, profile photo URL/initials avatar, category assignment, custom fields (`JSONB` key-value pairs), interests/hobbies/preferences, how/where we met, shared connections, encrypted personal info & notes, search/filter/archive. |
| **Relationship Intelligence** | Transparent 0–100 engagement score (`recency` 45% + `frequency_90d` 30% + `depth_and_reciprocity` 25%), automatic status classification (`active`, `needs_attention`, `inactive`, `dormant`), configurable category intervals + per-contact override, missing-info detection. |
| **Dates & Events** | Auto-synced birthday & anniversary occurrences, custom annual events, national/festival holiday presets, IANA timezone-aware reminders (`[7, 1, 0]` days configurable), deduplicated notification inbox. |
| **Smart Follow-Up Engine** | Deterministic daily recommendation generator with explicit human-readable reasoning, priority scoring, plus Complete / Snooze / Reschedule / Dismiss / Reprioritize actions. |
| **AI Assistant** | Personalized drafts for birthdays, anniversaries, check-ins, post-meeting thank-yous, and reconnection; 6 tone styles; conversation starters; interaction summaries; explicit `context_used` audit list; edit & approve workflow. |
| **Interaction History** | Chronological timeline per contact and globally across Calls, Meetings, Emails, Messages, Video Conferences, Social, and Discussions; follow-up action tracking; automatic recalculation of `last_interaction_at` and engagement score. |
| **Dashboard** | KPI cards, prioritized daily action list, overdue follow-ups, upcoming birthdays/anniversaries, inactive radar, pending drafts, weekly networking activity, engagement trends. |
| **Security & Privacy** | JWT authentication, encrypted-at-rest sensitive notes/secrets, full JSON/CSV data export, PostgreSQL backup command endpoint/script, full account/contact deletion, modular OAuth integration configuration. |

---

## 5. API Endpoint Design

All endpoints are prefixed with `/api/v1` (except `/health`):
- **Auth:** `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `PATCH /auth/me`, `DELETE /auth/me`
- **Categories:** `GET /categories`, `POST /categories`, `PATCH /categories/{id}`, `DELETE /categories/{id}`
- **Contacts:** `GET /contacts`, `POST /contacts`, `GET /contacts/{id}`, `PATCH /contacts/{id}`, `DELETE /contacts/{id}`, `GET /contacts/{id}/timeline`
- **Interactions:** `GET /interactions`, `POST /interactions`, `PATCH /interactions/{id}`, `DELETE /interactions/{id}`
- **Events & Reminders:** `GET /events`, `POST /events`, `PATCH /events/{id}`, `DELETE /events/{id}`, `POST /events/seed-holidays`, `GET /reminders`, `POST /reminders/process`, `PATCH /reminders/{id}`
- **Follow-Ups:** `GET /follow-ups`, `POST /follow-ups/refresh`, `PATCH /follow-ups/{id}` (complete, snooze, reschedule, dismiss, priority)
- **AI Assistant & Insights:** `POST /ai/drafts/generate`, `GET /ai/drafts`, `PATCH /ai/drafts/{id}`, `POST /ai/drafts/{id}/approve`, `POST /ai/drafts/{id}/mark-sent`, `GET /ai/insights/{contact_id}`, `GET /insights/overview`
- **Dashboard:** `GET /dashboard`
- **Integrations, Export & Backup:** `GET /integrations`, `PUT /integrations/{provider}`, `POST /integrations/{provider}/test`, `GET /privacy/export`, `POST /privacy/backup`

---

## 6. AI Integration Architecture

1. **Context Builder (`backend/app/services/ai_context.py`):**
   - Pulls contact metadata (`full_name`, `company`, `designation`, `category`, `how_we_met`, `interests`, `preferences`, `preferred_channel`), last 5 interaction summaries, and upcoming events.
   - **Privacy Filter:** Strips email addresses, phone numbers, street addresses, and raw credentials before building any prompt sent to an external LLM.
   - Returns both `sanitized_context` and `context_used` (a structured list of exact facts passed to the model).
2. **Prompting & Anti-Fabrication Contract:**
   - System instructions enforce: *"Use ONLY facts present in `RELATIONSHIP_CONTEXT`. Never invent past meetings, shared experiences, inside jokes, family details, or dates not explicitly provided. If context is sparse, keep the message warm, concise, and open-ended."*
   - Tone adapter maps `professional`, `friendly`, `casual`, `respectful`, `formal`, and `warm_distant` ("warm but not overly personal") to concrete stylistic rules.
3. **Provider Abstraction & Graceful Fallback:**
   - If `OPENAI_API_KEY` or `GEMINI_API_KEY` is configured in environment/settings, calls the respective REST endpoint via `httpx` with strict timeouts.
   - If no key is configured (or if an external call fails), falls back to a deterministic, context-grounded composition engine and marks `generation_mode = "local_template"` so the user always knows whether an LLM or local grounded template produced the draft.

---

## 7. Incremental Development Roadmap

- **Phase 1 — Foundation:** PostgreSQL schema, Alembic migrations, Auth + PII encryption, Relationship Categories, Contact CRUD + custom fields, Next.js layout & basic Dashboard.
- **Phase 2 — Relationship Management:** Interaction logging & timeline, deterministic engagement scoring & breakdown, inactive relationship detection, Smart Follow-Up recommendation engine with Snooze/Reschedule/Complete/Dismiss/Priority controls.
- **Phase 3 — Event Management:** Birthdays, anniversaries, milestones, national/festival holiday seeding, IANA timezone-aware reminder generator with DB deduplication, Calendar & Events UI.
- **Phase 4 — AI Integration:** Context-grounded message drafting across 6 tones & multiple occasions, edit/approve/send workflow, conversation starters, relationship summaries, missing-info prompts, Insights dashboard.
- **Phase 5 — Modular External Integrations:** Modular adapter framework & Settings UI for Google Calendar, Gmail, Google Contacts, Outlook, WhatsApp Business API, and LinkedIn Official API (honestly scoped as modular connectors requiring user OAuth/API credentials).
- **Phase 6 — Production Readiness:** Automated pytest test suite (auth, encryption, engagement scoring, deduplicated reminders, follow-up actions, AI anti-fabrication, privacy export/delete), Next.js production build & accessibility checks, database backup script & documentation.
