from __future__ import annotations

import hashlib
import hmac
import io
import json
import time
from datetime import date, timedelta

from sqlalchemy import select

from app.config import settings
from app.models import User


def _register(client, email: str, seed_sample: bool = False) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": email.split("@")[0].title(),
            "password": "StrongPassword!123",
            "timezone": "Asia/Kolkata",
            "privacy_consent": True,
            "seed_sample_data": seed_sample,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_cross_account_multi_tenant_isolation(client):
    user_a = _register(client, "tenant_a@prmtest.example.com")
    user_b = _register(client, "tenant_b@prmtest.example.com")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {user_b['access_token']}"}

    # User A creates contact, interaction, event, draft
    contact = client.post(
        "/api/v1/contacts",
        headers=hdr_a,
        json={"full_name": "Private Contact A", "email": "a@example.com"},
    ).json()
    ix = client.post(
        "/api/v1/interactions",
        headers=hdr_a,
        json={"contact_id": contact["id"], "interaction_type": "call", "channel": "phone", "notes": "Secret deal"},
    ).json()
    ev = client.post(
        "/api/v1/events",
        headers=hdr_a,
        json={"contact_id": contact["id"], "event_type": "custom", "title": "A Event", "event_date": (date.today() + timedelta(days=2)).isoformat()},
    ).json()
    draft = client.post(
        "/api/v1/ai/drafts/generate",
        headers=hdr_a,
        json={"contact_id": contact["id"], "occasion": "Catch up", "tone": "friendly"},
    ).json()

    # User B must NOT see or mutate any of User A's records
    assert client.get("/api/v1/contacts", headers=hdr_b).json() == []
    assert client.get(f"/api/v1/contacts/{contact['id']}", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/v1/contacts/{contact['id']}", headers=hdr_b, json={"full_name": "Hacked"}).status_code == 404
    assert client.delete(f"/api/v1/contacts/{contact['id']}", headers=hdr_b).status_code == 404
    assert client.get(f"/api/v1/contacts/{contact['id']}/timeline", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/v1/interactions/{ix['id']}", headers=hdr_b, json={"subject": "Hack"}).status_code == 404
    assert client.delete(f"/api/v1/events/{ev['id']}", headers=hdr_b).status_code == 404
    assert client.post(f"/api/v1/ai/drafts/{draft['id']}/approve", headers=hdr_b).status_code == 404
    assert client.get(f"/api/v1/ai/insights/{contact['id']}", headers=hdr_b).status_code == 404


def test_email_verification_password_reset_and_logout_revocation(client):
    reg = _register(client, "authflow@prmtest.example.com")
    hdr = {"Authorization": f"Bearer {reg['access_token']}"}
    assert reg["user"]["email_verified"] is False
    assert reg["verification_token_preview"]

    # Verify email
    v_resp = client.post("/api/v1/auth/verify-email", json={"token": reg["verification_token_preview"]})
    assert v_resp.status_code == 200
    assert client.get("/api/v1/auth/me", headers=hdr).json()["email_verified"] is True

    # Forgot + Reset password invalidates old JWT
    forgot = client.post("/api/v1/auth/forgot-password", json={"email": "authflow@prmtest.example.com"})
    assert forgot.status_code == 200
    reset_tok = forgot.json()["reset_token_preview"]
    assert reset_tok

    rst = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_tok, "new_password": "NewStrongPassword!456"},
    )
    assert rst.status_code == 200

    # Old token must now fail with 401
    assert client.get("/api/v1/auth/me", headers=hdr).status_code == 401

    # Login with new password succeeds, then logout revokes that token
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "authflow@prmtest.example.com", "password": "NewStrongPassword!456"},
    )
    assert login.status_code == 200
    new_hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.post("/api/v1/auth/logout", headers=new_hdr).status_code == 204
    assert client.get("/api/v1/auth/me", headers=new_hdr).status_code == 401


def test_admin_rbac_plan_limits_and_verified_payment_webhooks(client, db_session, monkeypatch):
    reg = _register(client, "billing@prmtest.example.com")
    user_id = reg["user"]["id"]
    hdr = {"Authorization": f"Bearer {reg['access_token']}"}

    # Regular user cannot access admin endpoints or DB backup
    assert client.get("/api/v1/admin/analytics", headers=hdr).status_code == 403
    assert client.post("/api/v1/privacy/backup", headers=hdr).status_code == 403

    # Free plan blocks CSV import & external integrations
    csv_bytes = io.BytesIO(b"Full Name,Email\nAlice,alice@example.com\n")
    imp_blocked = client.post(
        "/api/v1/contacts/import",
        headers=hdr,
        files={"file": ("contacts.csv", csv_bytes, "text/csv")},
    )
    assert imp_blocked.status_code == 402

    int_blocked = client.put(
        "/api/v1/integrations/google_calendar",
        headers=hdr,
        json={"connect": True, "config": {"client_id": "abc", "calendar_id": "primary"}},
    )
    assert int_blocked.status_code == 402

    # Checkout does NOT activate paid plan directly
    co = client.post(
        "/api/v1/billing/checkout",
        headers=hdr,
        json={"plan_code": "pro", "provider": "stripe", "currency": "USD"},
    )
    assert co.status_code == 200
    assert co.json()["mode"] == "sandbox_pending"
    assert client.get("/api/v1/billing/subscription", headers=hdr).json()["plan"]["code"] == "free"

    # Forged Stripe webhook MUST be rejected
    monkeypatch.setattr(settings, "stripe_webhook_secret", "whsec_test_secret_123")
    stripe_payload = json.dumps({
        "id": "evt_stripe_1",
        "type": "checkout.session.completed",
        "data": {"object": {"client_reference_id": user_id, "metadata": {"user_id": user_id, "plan_code": "pro"}, "currency": "usd", "subscription": "sub_1", "payment_intent": "pi_1"}},
    }).encode("utf-8")
    forged = client.post(
        "/api/v1/billing/webhooks/stripe",
        content=stripe_payload,
        headers={"Stripe-Signature": "t=123,v1=badhash", "Content-Type": "application/json"},
    )
    assert forged.status_code == 400
    assert client.get("/api/v1/billing/subscription", headers=hdr).json()["plan"]["code"] == "free"

    # Valid HMAC Stripe webhook activates Pro & creates paid invoice
    ts = str(int(time.time()))
    sig = hmac.new(b"whsec_test_secret_123", f"{ts}.".encode() + stripe_payload, hashlib.sha256).hexdigest()
    verified = client.post(
        "/api/v1/billing/webhooks/stripe",
        content=stripe_payload,
        headers={"Stripe-Signature": f"t={ts},v1={sig}", "Content-Type": "application/json"},
    )
    assert verified.status_code == 200
    sub = client.get("/api/v1/billing/subscription", headers=hdr).json()
    assert sub["plan"]["code"] == "pro"
    assert len(client.get("/api/v1/billing/invoices", headers=hdr).json()) == 1

    # Pro unlocks CSV import, integrations, and email briefings!
    csv_ok = client.post(
        "/api/v1/contacts/import",
        headers=hdr,
        files={"file": ("contacts.csv", io.BytesIO(b"Full Name,Email,Company\n=EvilFormula,evil@example.com,Acme\n"), "text/csv")},
    )
    assert csv_ok.status_code == 200
    assert csv_ok.json()["imported_count"] == 1

    # CSV export neutralizes formula injection
    csv_exp = client.get("/api/v1/privacy/export?fmt=csv", headers=hdr)
    assert "'=EvilFormula" in csv_exp.text

    # Razorpay webhook signature check (valid upgrade to premium)
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "rzp_secret_456")
    rzp_payload = json.dumps({
        "account_id": "acc_1",
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_rzp_1", "notes": {"user_id": user_id, "plan_code": "premium"}}}},
    }).encode("utf-8")
    rzp_sig = hmac.new(b"rzp_secret_456", rzp_payload, hashlib.sha256).hexdigest()
    rzp_resp = client.post(
        "/api/v1/billing/webhooks/razorpay",
        content=rzp_payload,
        headers={"X-Razorpay-Signature": rzp_sig, "Content-Type": "application/json"},
    )
    assert rzp_resp.status_code == 200
    assert client.get("/api/v1/billing/subscription", headers=hdr).json()["plan"]["code"] == "premium"

    # Elevate user to admin and check analytics
    db_user = db_session.scalar(select(User).where(User.email == "billing@prmtest.example.com"))
    db_user.role = "admin"
    db_session.commit()
    analytics = client.get("/api/v1/admin/analytics", headers=hdr)
    assert analytics.status_code == 200
    assert analytics.json()["mrr_usd_cents"] >= 3900


def test_ai_usage_caching_avatar_upload_and_briefing(client):
    reg = _register(client, "features@prmtest.example.com", seed_sample=True)
    hdr = {"Authorization": f"Bearer {reg['access_token']}"}
    contacts = client.get("/api/v1/contacts", headers=hdr).json()
    cid = contacts[0]["id"]

    # Avatar upload rejects invalid bytes, accepts PNG header
    bad_up = client.post(
        f"/api/v1/contacts/{cid}/avatar",
        headers=hdr,
        files={"file": ("hack.png", io.BytesIO(b"not-a-real-png"), "image/png")},
    )
    assert bad_up.status_code == 400

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    good_up = client.post(
        f"/api/v1/contacts/{cid}/avatar",
        headers=hdr,
        files={"file": ("avatar.png", io.BytesIO(png_bytes), "image/png")},
    )
    assert good_up.status_code == 200
    avatar_url = good_up.json()["profile_picture_url"]
    assert avatar_url.startswith("/api/v1/contacts/avatars/")
    assert client.get(avatar_url).status_code == 200

    # AI insights caching & usage summary
    ins1 = client.get(f"/api/v1/ai/insights/{cid}", headers=hdr).json()
    ins2 = client.get(f"/api/v1/ai/insights/{cid}", headers=hdr).json()
    assert ins1["cached"] is False
    assert ins2["cached"] is True

    usage = client.get("/api/v1/ai/usage", headers=hdr).json()
    assert usage["monthly_used"] >= 1

    # Daily Briefing & Notification emails log
    brief = client.get("/api/v1/briefing/daily", headers=hdr)
    assert brief.status_code == 200
    assert brief.json()["overdue_follow_ups_count"] >= 1
    assert len(client.get("/api/v1/notifications/emails", headers=hdr).json()) >= 1  # verification email logged
