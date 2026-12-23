from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from sqlalchemy import select

from app.models import Contact, ImportantEvent, ReminderNotification


def _register_and_auth(client, email: str, seed_sample: bool = False) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Test Architect",
            "password": "StrongPassword!123",
            "timezone": "Asia/Kolkata",
            "seed_sample_data": seed_sample,
        },
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_check(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_auth_lifecycle_and_sample_seed(client):
    headers = _register_and_auth(client, "seeduser@prmtest.example.com", seed_sample=True)
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "seeduser@prmtest.example.com"

    dash = client.get("/api/v1/dashboard", headers=headers)
    assert dash.status_code == 200
    data = dash.json()
    assert data["total_contacts"] == 5
    assert data["overdue_follow_ups"] >= 1
    assert len(data["daily_actions"]) >= 1

    # Login verification
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "seeduser@prmtest.example.com", "password": "StrongPassword!123"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["access_token"]


def test_encryption_at_rest_and_contact_custom_fields(client, db_session):
    headers = _register_and_auth(client, "crypto@prmtest.example.com")
    cats = client.get("/api/v1/categories", headers=headers).json()
    mentor_cat = next(c for c in cats if c["slug"] == "mentor")

    secret_note = "Discussed confidential startup pivot plans over coffee."
    secret_personal = "Allergic to peanuts; daughter starting college."
    bday = (date.today() + timedelta(days=2)).isoformat()

    created = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={
            "full_name": "Vikram Rao",
            "category_id": mentor_cat["id"],
            "email": "vikram@example.com",
            "company": "Apex Ventures",
            "designation": "Partner",
            "timezone": "America/New_York",
            "birthday": bday,
            "interests": ["Climate Tech", "Chess"],
            "how_we_met": "Seed demo day",
            "where_we_met": "New York",
            "shared_connections": ["Dr. Meera Iyer"],
            "relationship_notes": secret_note,
            "important_personal_info": secret_personal,
            "preferred_channel": "email",
            "importance_level": 5,
            "custom_fields": {"alma_mater": "Stanford", "assistant_name": "Maya"},
        },
    )
    assert created.status_code == 201, created.text
    c_json = created.json()
    assert c_json["relationship_notes"] == secret_note
    assert c_json["important_personal_info"] == secret_personal
    assert c_json["custom_fields"]["alma_mater"] == "Stanford"

    # Verify raw database columns are encrypted and not plaintext
    db_row = db_session.scalar(select(Contact).where(Contact.full_name == "Vikram Rao"))
    assert db_row is not None
    assert db_row.relationship_notes_enc != secret_note
    assert "startup pivot" not in (db_row.relationship_notes_enc or "")
    assert db_row.important_personal_info_enc != secret_personal


def test_interactions_engagement_and_followup_actions(client):
    headers = _register_and_auth(client, "followup@prmtest.example.com")
    cats = client.get("/api/v1/categories", headers=headers).json()
    acq = next(c for c in cats if c["slug"] == "professional-acquaintance")

    contact = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={
            "full_name": "Rahul Verma",
            "category_id": acq["id"],
            "custom_interval_days": 30,
            "preferred_channel": "linkedin",
            "importance_level": 4,
        },
    ).json()

    # Log an interaction 35 days ago -> triggers overdue recommendation
    old_date = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
    ix = client.post(
        "/api/v1/interactions",
        headers=headers,
        json={
            "contact_id": contact["id"],
            "interaction_type": "call",
            "channel": "phone",
            "subject": "Architecture sync",
            "notes": "Talked about microservices migration.",
            "occurred_at": old_date,
            "duration_minutes": 30,
        },
    )
    assert ix.status_code == 201, ix.text

    recs = client.get("/api/v1/follow-ups", headers=headers).json()
    assert len(recs) == 1
    assert "35 days ago" in recs[0]["reason_text"]
    assert "30 days" in recs[0]["reason_text"]
    rec_id = recs[0]["id"]

    # Snooze then reprioritize then complete with interaction
    snooze = client.patch(
        f"/api/v1/follow-ups/{rec_id}",
        headers=headers,
        json={"action": "snooze", "snooze_days": 5},
    )
    assert snooze.status_code == 200
    assert snooze.json()["status"] == "snoozed"

    prio = client.patch(
        f"/api/v1/follow-ups/{rec_id}",
        headers=headers,
        json={"action": "reprioritize", "priority": "high"},
    )
    assert prio.status_code == 200
    assert prio.json()["priority"] == "high"

    done = client.patch(
        f"/api/v1/follow-ups/{rec_id}",
        headers=headers,
        json={
            "action": "complete",
            "log_interaction": True,
            "interaction_notes": "Sent LinkedIn check-in.",
        },
    )
    assert done.status_code == 200
    assert done.json()["status"] == "completed"

    updated_contact = client.get(f"/api/v1/contacts/{contact['id']}", headers=headers).json()
    assert updated_contact["relationship_status"] == "active"
    assert updated_contact["engagement_score"] > 60


def test_events_and_reminder_deduplication(client, db_session):
    headers = _register_and_auth(client, "events@prmtest.example.com")
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    ev = client.post(
        "/api/v1/events",
        headers=headers,
        json={
            "event_type": "custom",
            "title": "Annual Mentorship Check-In",
            "event_date": tomorrow,
            "timezone": "Asia/Kolkata",
            "is_recurring_annual": True,
            "reminder_days_before": [7, 1, 0],
        },
    )
    assert ev.status_code == 201, ev.text

    # Process reminders twice -> must not duplicate!
    r1 = client.post("/api/v1/reminders/process", headers=headers)
    assert r1.status_code == 200
    r2 = client.post("/api/v1/reminders/process", headers=headers)
    assert r2.status_code == 200
    assert r2.json() == []

    all_rems = client.get("/api/v1/reminders", headers=headers).json()
    matching = [r for r in all_rems if "Annual Mentorship Check-In" in r["title"]]
    assert len(matching) == 2  # lead_days=7 and lead_days=1 have passed trigger date; 0 is tomorrow


def test_ai_draft_approval_and_no_fabrication_context(client):
    headers = _register_and_auth(client, "ai@prmtest.example.com")
    contact = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={
            "full_name": "Sophia Chen",
            "company": "Lumen Bio",
            "designation": "Research Lead",
            "interests": ["Bioinformatics"],
            "preferred_channel": "email",
        },
    ).json()

    draft_resp = client.post(
        "/api/v1/ai/drafts/generate",
        headers=headers,
        json={
            "contact_id": contact["id"],
            "occasion": "Reconnect after a long gap",
            "tone": "warm_distant",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft = draft_resp.json()
    assert "Sophia" in draft["body"]
    assert len(draft["context_used"]) >= 2

    # Cannot mark sent before approval
    premature = client.post(f"/api/v1/ai/drafts/{draft['id']}/mark-sent", headers=headers)
    assert premature.status_code == 400

    # Approve and mark sent
    approved = client.post(f"/api/v1/ai/drafts/{draft['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    sent = client.post(f"/api/v1/ai/drafts/{draft['id']}/mark-sent", headers=headers)
    assert sent.status_code == 200
    assert sent.json()["status"] == "sent"

    insights = client.get(f"/api/v1/ai/insights/{contact['id']}", headers=headers)
    assert insights.status_code == 200
    assert len(insights.json()["conversation_starters"]) >= 1


def test_integrations_and_privacy_export(client):
    headers = _register_and_auth(client, "privacy@prmtest.example.com", seed_sample=True)

    # Upgrade to Pro via sandbox webhook before configuring external integrations
    up = client.post(
        "/api/v1/billing/sandbox/complete?plan_code=pro&provider=stripe",
        headers=headers,
    )
    assert up.status_code == 200

    # Modular integration configuration
    upd = client.put(
        "/api/v1/integrations/google_calendar",
        headers=headers,
        json={
            "connect": True,
            "auto_sync_enabled": True,
            "config": {"client_id": "demo-oauth-client", "calendar_id": "primary"},
        },
    )
    assert upd.status_code == 200
    assert upd.json()["status"] == "configured"

    # Data export JSON & CSV
    exp_json = client.get("/api/v1/privacy/export?fmt=json", headers=headers)
    assert exp_json.status_code == 200
    assert len(exp_json.json()["contacts"]) == 5

    exp_csv = client.get("/api/v1/privacy/export?fmt=csv", headers=headers)
    assert exp_csv.status_code == 200
    assert "Rahul Sharma" in exp_csv.text

    # Account deletion
    deleted = client.delete("/api/v1/auth/me", headers=headers)
    assert deleted.status_code == 204
    after = client.get("/api/v1/auth/me", headers=headers)
    assert after.status_code == 401
