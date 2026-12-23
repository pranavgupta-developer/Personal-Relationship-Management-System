# KithAI — AI-Powered Personal Relationship Management System

> **Never lose an important relationship simply because you forgot to reach out.**

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the full product architecture, stack justification, database schema, API endpoint design, and AI integration architecture.

---

## Running Locally

### Prerequisites
- Python 3.12+ (`uv` installed)
- Node.js 20+
- PostgreSQL 15+ running locally (database `prm_db` created)

### 1. Start the Backend (FastAPI + PostgreSQL)
```bash
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
```
- API Docs (Swagger): `http://localhost:8000/docs`
- Health check: `http://localhost:8000/health`

*(Optional LLM integration)*: Add `PRM_OPENAI_API_KEY=...` or `PRM_GEMINI_API_KEY=...` to `backend/.env`. When omitted, the AI Assistant uses a deterministic, strictly context-grounded local template mode (`generation_mode: "local_template"`) so zero facts are ever fabricated.

### 2. Start the Frontend (Next.js + TypeScript)
```bash
cd frontend
npm install
npm run dev
```
- Open `http://localhost:3000`
- Register a new workspace (check **"Load sample network"** to explore immediately with 5 contacts, interactions, birthdays, and follow-ups).

### 3. Run Tests & Production Build
```bash
# Backend tests (against PostgreSQL)
cd backend && uv run pytest -v

# Frontend production build & lint
cd frontend && npm run lint && npm run build
```

---

## Implementation Status by Phase

| Phase | Scope | Status |
|---|---|---|
| **Phase 1: Foundation** | PostgreSQL schema, Alembic migrations, PBKDF2 + JWT auth, Fernet PII encryption, Relationship Categories, Contact CRUD + Custom Fields, Responsive AppShell | **Implemented & Tested** |
| **Phase 2: Relationship Management** | Interaction timeline (7 types), transparent Engagement Score (`recency + frequency + depth`), status classification, Smart Follow-Up Engine (`complete`, `snooze`, `reschedule`, `dismiss`, `reprioritize`) | **Implemented & Tested** |
| **Phase 3: Event Management** | Auto-synced birthdays & anniversaries, leap-year handling, festivals & national holidays presets, IANA timezone-aware reminders with DB deduplication (`uq_reminder_dedup`) | **Implemented & Tested** |
| **Phase 4: AI Integration** | PII-minimized context builder, 6 communication tones, anti-fabrication grounding (`context_used` audit list), OpenAI/Gemini adapter + deterministic fallback, explicit `approve -> mark-sent` workflow, conversation starters | **Implemented & Tested** |
| **Phase 5: External Integrations** | Modular `IntegrationConnection` config & encrypted credential storage for Google Calendar, Gmail, Google Contacts, Outlook, WhatsApp Business API, LinkedIn | **Modular Config & Adapter Stubs Ready** (requires user OAuth client IDs / live Meta/LinkedIn API approval for production sync) |
| **Phase 6: Production Readiness** | Automated pytest integration suite, Next.js production build, JSON/CSV data portability, account deletion, `pg_dump` backup endpoint | **Implemented** |
