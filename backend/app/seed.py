from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Contact,
    ImportantEvent,
    Interaction,
    RelationshipCategory,
    User,
)
from app.security import encrypt_text
from app.services.events import process_event_reminders, seed_holiday_presets, sync_contact_date_events
from app.services.intelligence import recalculate_contact_metrics, refresh_follow_ups_for_user


def seed_demo_network(db: Session, user: User) -> None:
    """Populate realistic sample relationships, interactions, and events for immediate exploration."""
    categories = {
        c.slug: c
        for c in db.scalars(select(RelationshipCategory).where(RelationshipCategory.user_id == user.id))
    }
    now = datetime.now(timezone.utc)
    today = date.today()

    sample_contacts = [
        {
            "full_name": "Rahul Sharma",
            "category_slug": "professional-acquaintance",
            "company": "Vertex Cloud Systems",
            "designation": "Staff Platform Architect",
            "location": "Bengaluru, India",
            "timezone": "Asia/Kolkata",
            "email": "rahul.sharma@example.com",
            "phone": "+91 98100 11223",
            "birthday": date(1992, (today + timedelta(days=5)).month, min(28, (today + timedelta(days=5)).day)),
            "interests": ["Distributed Systems", "Specialty Coffee", "Trail Running"],
            "hobbies": ["Marathon training"],
            "how_we_met": "Met after the Cloud Native Architecture panel",
            "where_we_met": "Bengaluru Tech Summit",
            "shared_connections": ["Ananya Nair"],
            "notes": "Interested in migrating legacy event buses to Kafka and evaluating AI observability.",
            "personal_info": "Prefers crisp async messages before scheduling calls.",
            "preferred_channel": "linkedin",
            "importance_level": 4,
            "custom_interval_days": 30,
            "last_days_ago": 35,
            "custom_fields": {"alma_mater": "IIT Madras", "twitter_handle": "@rahul_builds"},
        },
        {
            "full_name": "Dr. Meera Iyer",
            "category_slug": "mentor",
            "company": "Horizon AI Labs",
            "designation": "VP of Applied Research",
            "location": "San Francisco, CA",
            "timezone": "America/Los_Angeles",
            "email": "meera.iyer@example.com",
            "birthday": date(1983, 6, 14),
            "interests": ["AI Safety", "Technical Leadership", "Classical Music"],
            "hobbies": ["Violin", "Mentoring founders"],
            "how_we_met": "Introduced by former engineering director",
            "where_we_met": "Quarterly Leadership Roundtable",
            "shared_connections": ["Vikram Rao"],
            "notes": "Gives candid feedback on architecture decisions and career growth.",
            "personal_info": "Morning Pacific time works best for 20-minute catch-ups.",
            "preferred_channel": "email",
            "importance_level": 5,
            "custom_interval_days": 21,
            "last_days_ago": 24,
            "custom_fields": {"mentorship_focus": "Staff Engineering & Product Strategy"},
        },
        {
            "full_name": "Ananya Nair",
            "category_slug": "close-professional",
            "company": "FinPulse Labs",
            "designation": "Product Lead",
            "location": "Mumbai, India",
            "timezone": "Asia/Kolkata",
            "email": "ananya.nair@example.com",
            "phone": "+91 98200 44556",
            "birthday": date(1994, 9, 19),
            "anniversary": date(2022, (today + timedelta(days=3)).month, min(28, (today + timedelta(days=3)).day)),
            "interests": ["Fintech UX", "Design Systems", "Pottery"],
            "hobbies": ["Ceramics"],
            "how_we_met": "Collaborated on payments checkout redesign",
            "where_we_met": "Mumbai Product Guild",
            "shared_connections": ["Rahul Sharma"],
            "notes": "Great sparring partner for product design critiques.",
            "preferred_channel": "whatsapp",
            "importance_level": 5,
            "custom_interval_days": 10,
            "last_days_ago": 2,
            "custom_fields": {"favorite_coffee": "Pour-over Ethiopian"},
        },
        {
            "full_name": "Kabir Malhotra",
            "category_slug": "friend",
            "company": "Studio K",
            "designation": "Industrial Designer",
            "location": "New Delhi, India",
            "timezone": "Asia/Kolkata",
            "email": "kabir.m@example.com",
            "birthday": date(1993, 11, 12),
            "interests": ["Architecture", "Photography", "Cycling"],
            "hobbies": ["Film photography", "Gravel biking"],
            "how_we_met": "College design club",
            "where_we_met": "Delhi",
            "shared_connections": [],
            "notes": "Recently launched a small furniture collection.",
            "preferred_channel": "phone",
            "importance_level": 4,
            "custom_interval_days": 14,
            "last_days_ago": 42,
            "custom_fields": {"hometown": "Chandigarh"},
        },
        {
            "full_name": "Elena Rostova",
            "category_slug": "recruiter",
            "company": "Northstar Talent Partners",
            "designation": "Principal Technical Recruiter",
            "location": "London, UK",
            "timezone": "Europe/London",
            "email": "elena.rostova@example.com",
            "interests": ["AI Infrastructure", "Hiring Trends"],
            "hobbies": ["Hiking"],
            "how_we_met": "Reached out regarding founding engineer roles",
            "where_we_met": "LinkedIn",
            "shared_connections": [],
            "notes": "Worth keeping warm every 45 days with brief updates.",
            "preferred_channel": "email",
            "importance_level": 3,
            "custom_interval_days": 45,
            "last_days_ago": 10,
            "custom_fields": {"focus_regions": "UK & Remote Europe"},
        },
    ]

    for spec in sample_contacts:
        cat = categories.get(spec["category_slug"])
        contact = Contact(
            user_id=user.id,
            category_id=cat.id if cat else None,
            full_name=spec["full_name"],
            company=spec.get("company"),
            designation=spec.get("designation"),
            location=spec.get("location"),
            timezone=spec.get("timezone"),
            email=spec.get("email"),
            phone=spec.get("phone"),
            birthday=spec.get("birthday"),
            anniversary=spec.get("anniversary"),
            interests=spec.get("interests", []),
            hobbies=spec.get("hobbies", []),
            how_we_met=spec.get("how_we_met"),
            where_we_met=spec.get("where_we_met"),
            shared_connections=spec.get("shared_connections", []),
            relationship_notes_enc=encrypt_text(spec.get("notes")),
            important_personal_info_enc=encrypt_text(spec.get("personal_info")),
            preferred_channel=spec["preferred_channel"],
            importance_level=spec["importance_level"],
            custom_interval_days=spec.get("custom_interval_days"),
            custom_fields=spec.get("custom_fields", {}),
        )
        db.add(contact)
        db.flush()

        # Add 1-2 historical interactions so timelines and trends are populated
        occurred = now - timedelta(days=spec["last_days_ago"])
        db.add(
            Interaction(
                user_id=user.id,
                contact_id=contact.id,
                interaction_type="meeting" if spec["last_days_ago"] < 15 else "call",
                channel=spec["preferred_channel"],
                subject=f"Catch-up with {spec['full_name']}",
                notes_enc=encrypt_text(spec.get("notes")),
                follow_up_action="Share architecture notes and check back in" if spec["last_days_ago"] == 2 else None,
                occurred_at=occurred,
                duration_minutes=25,
                source="manual",
            )
        )
        if spec["last_days_ago"] <= 25:
            db.add(
                Interaction(
                    user_id=user.id,
                    contact_id=contact.id,
                    interaction_type="message",
                    channel=spec["preferred_channel"],
                    subject="Quick article share",
                    notes_enc=encrypt_text("Shared a relevant engineering write-up."),
                    occurred_at=occurred - timedelta(days=18),
                    source="manual",
                )
            )
        db.flush()
        sync_contact_date_events(db, user, contact)
        recalculate_contact_metrics(db, contact, now=now)

    # Add a milestone event
    db.add(
        ImportantEvent(
            user_id=user.id,
            contact_id=None,
            event_type="personal_achievement",
            title="Q1 Networking Review",
            description="Review key mentors and close professional contacts for the quarter.",
            event_date=today + timedelta(days=10),
            timezone=user.timezone,
            is_recurring_annual=False,
            reminder_days_before=[7, 1, 0],
        )
    )
    db.commit()
    seed_holiday_presets(db, user)
    process_event_reminders(db, user)
    refresh_follow_ups_for_user(db, user)
