from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    AICacheEntry,
    AIUsageLog,
    Contact,
    ImportantEvent,
    Interaction,
    User,
)
from app.security import decrypt_text
from app.services.events import compute_next_occurrence

TONE_GUIDES = {
    "professional": "clear, polished, courteous, and business-appropriate",
    "friendly": "warm, approachable, upbeat, and natural",
    "casual": "relaxed, conversational, and brief",
    "respectful": "polite, deferential, appreciative, and thoughtful (ideal for mentors or professors)",
    "formal": "structured, dignified, and proper without slang",
    "warm_distant": "warm and thoughtful while maintaining comfortable personal boundaries",
}

# Approximate per-1M token blended pricing (USD) for cost monitoring
MODEL_COST_PER_1M_TOKENS = {
    "gpt-4o-mini": 0.30,
    "gpt-4o": 5.00,
    "gemini-2.5-flash": 0.25,
    "gemini-2.5-pro": 2.50,
    "local_grounded_v1": 0.0,
}


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _record_ai_usage(
    db: Session,
    *,
    user_id: Any,
    contact_id: Any,
    task_type: str,
    model_used: str,
    generation_mode: str,
    prompt_text: str,
    output_text: str,
    cached: bool = False,
) -> None:
    p_tok = 0 if cached else _estimate_tokens(prompt_text)
    c_tok = 0 if cached else _estimate_tokens(output_text)
    rate = MODEL_COST_PER_1M_TOKENS.get(model_used, 0.30)
    cost = round(((p_tok + c_tok) / 1_000_000.0) * rate, 6) if generation_mode == "llm" and not cached else 0.0
    db.add(
        AIUsageLog(
            user_id=user_id,
            contact_id=contact_id,
            task_type=task_type,
            model_used=model_used,
            generation_mode=generation_mode,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            estimated_cost_usd=cost,
            cached=cached,
        )
    )


def build_sanitized_context(
    db: Session,
    contact: Contact,
    event: ImportantEvent | None = None,
    include_notes: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """
    Build a PII-minimized context dictionary (no phone numbers, emails, or secret keys)
    plus an explicit human-readable list of facts used so nothing is fabricated.
    """
    first_name = contact.full_name.strip().split()[0]
    context_used: list[str] = [f"Name: {contact.full_name}"]

    ctx: dict[str, Any] = {
        "full_name": contact.full_name,
        "first_name": first_name,
        "relationship_category": contact.category.name if contact.category else "Connection",
        "preferred_channel": contact.preferred_channel,
    }
    if contact.category:
        context_used.append(f"Category: {contact.category.name}")

    if contact.designation or contact.company or contact.organization:
        role_parts = [p for p in [contact.designation, contact.company or contact.organization] if p]
        ctx["role_and_org"] = " at ".join(role_parts) if len(role_parts) == 2 else role_parts[0]
        context_used.append(f"Role: {ctx['role_and_org']}")

    if contact.how_we_met or contact.where_we_met:
        met_parts = [p for p in [contact.how_we_met, contact.where_we_met] if p]
        ctx["how_we_met"] = " — ".join(met_parts)
        context_used.append(f"How we met: {ctx['how_we_met']}")

    combined_interests = list(dict.fromkeys([*(contact.interests or []), *(contact.hobbies or [])]))
    if combined_interests:
        ctx["interests"] = combined_interests[:6]
        context_used.append(f"Interests: {', '.join(ctx['interests'])}")

    if include_notes:
        notes = decrypt_text(contact.relationship_notes_enc)
        if notes:
            ctx["relationship_notes"] = notes[:280].strip()
            context_used.append("Relationship notes (summary)")

    interactions = list(
        db.scalars(
            select(Interaction)
            .where(Interaction.contact_id == contact.id)
            .order_by(Interaction.occurred_at.desc())
            .limit(4)
        )
    )
    if interactions:
        summaries = []
        for item in interactions:
            item_note = decrypt_text(item.notes_enc) if include_notes else None
            label = f"{item.occurred_at.date().isoformat()} ({item.interaction_type})"
            if item.subject:
                label += f": {item.subject}"
            elif item_note:
                label += f": {item_note[:120]}"
            summaries.append(label)
        ctx["recent_interactions"] = summaries
        context_used.append(f"Last {len(summaries)} logged interaction(s)")

    if event:
        occ, days_until = compute_next_occurrence(event.event_date, event.is_recurring_annual)
        ctx["event"] = {
            "title": event.title,
            "type": event.event_type,
            "date": occ.isoformat(),
            "days_until": days_until,
        }
        context_used.append(f"Event: {event.title} ({occ.isoformat()})")

    return ctx, context_used


def _compose_local_draft(
    ctx: dict[str, Any],
    occasion: str,
    tone: str,
    extra_goal: str | None = None,
) -> tuple[str | None, str]:
    """Deterministic, strictly grounded message composer when no external LLM is used."""
    first = ctx["first_name"]
    occ_lower = occasion.lower()
    interests = ctx.get("interests") or []
    recent = ctx.get("recent_interactions") or []
    role_org = ctx.get("role_and_org")

    salutation = {
        "formal": f"Dear {ctx['full_name']},",
        "respectful": f"Dear {first},",
        "professional": f"Hi {first},",
        "warm_distant": f"Hi {first},",
        "friendly": f"Hey {first},",
        "casual": f"Hey {first}!",
    }.get(tone, f"Hi {first},")

    signoff = {
        "formal": "Best regards,",
        "respectful": "Warm regards,",
        "professional": "Best,",
        "warm_distant": "Warm wishes,",
        "friendly": "Take care,",
        "casual": "Cheers,",
    }.get(tone, "Best,")

    subject: str | None = None
    lines: list[str] = [salutation, ""]

    if "birthday" in occ_lower:
        subject = f"Happy Birthday, {first}!"
        lines.append(f"Wishing you a very happy birthday, {first}! Hope you have a wonderful day ahead.")
        if interests:
            lines.append(f"Hope you get some time to enjoy {interests[0]} as well.")
    elif "anniversary" in occ_lower:
        subject = f"Happy Anniversary, {first}!"
        lines.append(f"Warmest wishes on your anniversary, {first}! Wishing you a joyful celebration and a great year ahead.")
    elif "thank" in occ_lower or "meeting" in occ_lower:
        subject = f"Thank you for connecting, {first}"
        if recent:
            lines.append(f"Thank you again for our recent conversation ({recent[0]}). I really appreciated your time and perspective.")
        else:
            lines.append("Thank you for taking the time to connect recently. I appreciated the conversation.")
    elif "reconnect" in occ_lower or "catch up" in occ_lower or "long" in occ_lower:
        subject = f"Checking in — hope all is well, {first}"
        if role_org:
            lines.append(f"It has been a while since we last caught up, and I wanted to check in and see how things are going with your work ({role_org}).")
        else:
            lines.append("It has been a little while since we last connected, so I wanted to reach out and see how you have been.")
        if interests:
            lines.append(f"Would love to hear what you've been exploring lately, especially around {interests[0]}.")
    else:
        subject = f"Checking in, {first}"
        lines.append(f"Hope your week is going well! I wanted to reach out regarding {occasion}.")
        if recent:
            lines.append(f"Following up after our note from {recent[0].split(' ')[0]}, I'd love to stay in touch.")

    if extra_goal:
        lines.append(f"Specifically: {extra_goal.strip()}")

    if tone in ("professional", "formal", "respectful"):
        lines.append("If you have a few minutes in the coming week, I would be glad to catch up briefly.")
    else:
        lines.append("Would be great to catch up whenever you have a few spare minutes.")

    lines.extend(["", signoff, "[Your Name]"])
    return subject, "\n".join(lines)


def _call_external_llm(
    system_prompt: str,
    user_prompt: str,
    complex_task: bool = False,
) -> tuple[str | None, str, str]:
    """Select model by complexity, call OpenAI/Gemini if configured; return (text, mode, model_name)."""
    provider = settings.ai_provider.lower()
    use_openai = (provider in ("auto", "openai")) and bool(settings.openai_api_key)
    use_gemini = (provider in ("auto", "gemini")) and bool(settings.gemini_api_key) and not use_openai

    if use_openai:
        model = settings.openai_complex_model if complex_task else settings.openai_model
        try:
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={
                    "model": model,
                    "temperature": 0.4,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return content, "llm", model
        except Exception:
            return None, "local_template", "local_grounded_v1"

    if use_gemini:
        model = settings.gemini_complex_model if complex_task else settings.gemini_model
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            resp = httpx.post(
                url,
                params={"key": settings.gemini_api_key},
                json={
                    "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                    "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"},
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return text, "llm", model
        except Exception:
            return None, "local_template", "local_grounded_v1"

    return None, "local_template", "local_grounded_v1"


def generate_personalized_draft(
    db: Session,
    user: User,
    contact: Contact,
    occasion: str,
    tone: str,
    event: ImportantEvent | None = None,
    extra_goal: str | None = None,
) -> dict[str, Any]:
    """Generate a strictly grounded message draft with usage tracking and cost logging."""
    include_notes = bool((user.ai_preferences or {}).get("include_relationship_notes", True))
    ctx, context_used = build_sanitized_context(db, contact, event=event, include_notes=include_notes)
    tone_desc = TONE_GUIDES.get(tone, TONE_GUIDES["friendly"])

    system_prompt = (
        "You are an ethical, privacy-conscious Personal Relationship Assistant. "
        "STRICT RULES: Use ONLY facts explicitly present in RELATIONSHIP_CONTEXT. "
        "NEVER invent shared memories, prior conversations, mutual friends, family members, or dates. "
        "If context is minimal, write a natural, sincere, concise message without guessing details. "
        "Return strict JSON with keys: subject (string or null), body (string)."
    )
    user_prompt = json.dumps(
        {
            "occasion": occasion,
            "tone": tone,
            "tone_style": tone_desc,
            "preferred_language": user.preferred_language,
            "extra_goal": extra_goal or "",
            "RELATIONSHIP_CONTEXT": ctx,
        },
        ensure_ascii=False,
    )

    # Complex model only when deep multi-interaction synthesis + custom goal are present
    complex_task = bool(extra_goal and len(ctx.get("recent_interactions", [])) >= 3)
    raw_llm, mode, model_used = _call_external_llm(system_prompt, user_prompt, complex_task=complex_task)
    if raw_llm and mode == "llm":
        try:
            parsed = json.loads(raw_llm)
            subject = parsed.get("subject")
            body = str(parsed.get("body", "")).strip()
            if body:
                _record_ai_usage(
                    db,
                    user_id=user.id,
                    contact_id=contact.id,
                    task_type="draft_generate",
                    model_used=model_used,
                    generation_mode="llm",
                    prompt_text=system_prompt + user_prompt,
                    output_text=body,
                )
                return {
                    "subject": subject,
                    "body": body,
                    "context_used": context_used,
                    "generation_mode": "llm",
                }
        except (json.JSONDecodeError, KeyError, TypeError):
            pass

    subject, body = _compose_local_draft(ctx, occasion=occasion, tone=tone, extra_goal=extra_goal)
    _record_ai_usage(
        db,
        user_id=user.id,
        contact_id=contact.id,
        task_type="draft_generate",
        model_used="local_grounded_v1",
        generation_mode="local_template",
        prompt_text=user_prompt,
        output_text=body,
    )
    return {
        "subject": subject,
        "body": body,
        "context_used": context_used,
        "generation_mode": "local_template",
    }


def generate_contact_insights(db: Session, user: User, contact: Contact) -> dict[str, Any]:
    """Generate a grounded interaction summary and conversation starters with 6h response caching."""
    include_notes = bool((user.ai_preferences or {}).get("include_relationship_notes", True))
    last_ix_iso = contact.last_interaction_at.isoformat() if contact.last_interaction_at else "none"
    cache_raw = f"insights:{contact.id}:{contact.updated_at.isoformat()}:{last_ix_iso}:{include_notes}"
    cache_key = hashlib.sha256(cache_raw.encode("utf-8")).hexdigest()[:64]
    now = datetime.now(timezone.utc)

    cached = db.scalar(
        select(AICacheEntry).where(
            AICacheEntry.user_id == user.id,
            AICacheEntry.cache_key == cache_key,
            AICacheEntry.expires_at > now,
        )
    )
    if cached:
        _record_ai_usage(
            db,
            user_id=user.id,
            contact_id=contact.id,
            task_type="contact_insights",
            model_used="cache",
            generation_mode=cached.response_json.get("generation_mode", "local_template"),
            prompt_text="",
            output_text="",
            cached=True,
        )
        db.commit()
        return {**cached.response_json, "cached": True}

    ctx, context_used = build_sanitized_context(db, contact, include_notes=include_notes)
    recent = ctx.get("recent_interactions") or []
    interests = ctx.get("interests") or []
    role_org = ctx.get("role_and_org")
    how_met = ctx.get("how_we_met")

    system_prompt = (
        "Summarize this relationship using ONLY RELATIONSHIP_CONTEXT and propose 3 grounded conversation starters. "
        "Never invent facts or past conversations. Return JSON: {\"summary\": str, \"starters\": [str, str, str]}."
    )
    user_prompt = json.dumps({"RELATIONSHIP_CONTEXT": ctx})
    raw_llm, mode, model_used = _call_external_llm(system_prompt, user_prompt, complex_task=False)

    result: dict[str, Any] | None = None
    if raw_llm and mode == "llm":
        try:
            parsed = json.loads(raw_llm)
            summary = str(parsed.get("summary", "")).strip()
            starters = [str(s) for s in parsed.get("starters", []) if str(s).strip()]
            if summary and starters:
                result = {
                    "summary": summary,
                    "starters": starters[:5],
                    "context_used": context_used,
                    "generation_mode": "llm",
                    "cached": False,
                }
        except (json.JSONDecodeError, TypeError):
            pass

    if result is None:
        summary_parts = [f"{contact.full_name} is categorized as {ctx['relationship_category']}"]
        if role_org:
            summary_parts.append(f"working as {role_org}")
        if how_met:
            summary_parts.append(f"originally met via {how_met}")
        summary = ", ".join(summary_parts) + "."
        if recent:
            summary += f" Most recent logged interaction: {recent[0]}."
        else:
            summary += " No interactions have been logged yet."

        starters: list[str] = []
        if interests:
            starters.append(f"Ask how their recent interest in {interests[0]} has been going.")
        if role_org:
            starters.append(f"Check in on current projects or priorities in their role ({role_org}).")
        if recent:
            starters.append(f"Follow up naturally on your previous touchpoint ({recent[0]}).")
        if how_met:
            starters.append(f"Reference your shared context ({how_met}) and ask what they're focusing on this quarter.")
        if not starters:
            starters.append("Send a brief, low-pressure check-in asking how their month is going and offering to catch up.")

        model_used = "local_grounded_v1"
        result = {
            "summary": summary,
            "starters": starters[:4],
            "context_used": context_used,
            "generation_mode": "local_template",
            "cached": False,
        }

    _record_ai_usage(
        db,
        user_id=user.id,
        contact_id=contact.id,
        task_type="contact_insights",
        model_used=model_used,
        generation_mode=result["generation_mode"],
        prompt_text=user_prompt,
        output_text=result["summary"],
        cached=False,
    )
    entry = AICacheEntry(
        user_id=user.id,
        cache_key=cache_key,
        response_json=result,
        expires_at=now + timedelta(hours=6),
    )
    try:
        with db.begin_nested():
            db.add(entry)
            db.flush()
    except Exception:
        pass
    db.commit()
    return result
