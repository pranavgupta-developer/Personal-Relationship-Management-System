from __future__ import annotations

from typing import Any

INTEGRATION_CATALOG: dict[str, dict[str, Any]] = {
    "google_calendar": {
        "display_name": "Google Calendar",
        "description": "Sync important meetings, calendar reminders, and upcoming contact events.",
        "availability_note": "Modular OAuth 2.0 connector. Requires Google Cloud OAuth client credentials and explicit user consent.",
        "required_fields": ["client_id", "calendar_id"],
        "default_scopes": ["https://www.googleapis.com/auth/calendar.readonly"],
    },
    "gmail": {
        "display_name": "Gmail",
        "description": "Log email touchpoints automatically and prepare approved drafts for review.",
        "availability_note": "Modular OAuth 2.0 connector. Read-only metadata sync by default; never sends without explicit user approval.",
        "required_fields": ["client_id", "user_email"],
        "default_scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
    },
    "google_contacts": {
        "display_name": "Google Contacts",
        "description": "Import and synchronize contact profiles, birthdays, and phone/email metadata.",
        "availability_note": "Modular OAuth 2.0 People API connector. Requires Google OAuth credentials.",
        "required_fields": ["client_id"],
        "default_scopes": ["https://www.googleapis.com/auth/contacts.readonly"],
    },
    "outlook": {
        "display_name": "Microsoft Outlook",
        "description": "Sync Microsoft Graph calendar meetings and email interaction timestamps.",
        "availability_note": "Modular Microsoft Graph OAuth connector. Requires Azure App Registration credentials.",
        "required_fields": ["tenant_id", "client_id"],
        "default_scopes": ["Calendars.Read", "Mail.Read"],
    },
    "whatsapp": {
        "display_name": "WhatsApp",
        "description": "Track approved outbound check-ins via the official WhatsApp Cloud API.",
        "availability_note": "Subject to official Meta WhatsApp Business Cloud API approval. Never automates unauthorized personal account scraping.",
        "required_fields": ["phone_number_id", "business_account_id"],
        "default_scopes": ["whatsapp_business_messaging"],
    },
    "linkedin": {
        "display_name": "LinkedIn",
        "description": "Store profile links and sync permitted official API profile/share updates.",
        "availability_note": "Subject to official LinkedIn Partner/API permissions. Does not scrape or automate unauthorized messaging.",
        "required_fields": ["client_id"],
        "default_scopes": ["r_liteprofile"],
    },
}
