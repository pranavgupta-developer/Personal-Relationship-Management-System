from __future__ import annotations

import os
import secrets
from pathlib import Path
from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict


def _ensure_local_env() -> Path:
    """Create a local .env with random runtime keys if none exists yet."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists() and os.getenv("PRM_SKIP_ENV_GEN") != "1":
        secret_key = secrets.token_urlsafe(48)
        fernet_key = Fernet.generate_key().decode("ascii")
        env_path.write_text(
            f"PRM_DATABASE_URL=postgresql+psycopg://pranavgupta@localhost:5432/prm_db\n"
            f"PRM_SECRET_KEY={secret_key}\n"
            f"PRM_ENCRYPTION_KEY={fernet_key}\n"
            f"PRM_CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000\n"
            f"PRM_ALLOW_TEST_BILLING_SIMULATION=true\n",
            encoding="utf-8",
        )
    return env_path


_ENV_FILE = _ensure_local_env()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PRM_",
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "KithAI — Personal Relationship Management"
    environment: str = "development"
    app_base_url: str = "http://localhost:3000"
    database_url: str = "postgresql+psycopg://pranavgupta@localhost:5432/prm_db"
    secret_key: str = secrets.token_urlsafe(48)
    encryption_key: str = ""
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    enable_scheduler: bool = True
    upload_dir: str = "uploads"

    # Rate limits (requests per minute)
    rate_limit_auth_per_min: int = 30
    rate_limit_ai_per_min: int = 20

    # Optional external LLM configuration
    ai_provider: str = "auto"  # auto | openai | gemini | local
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_complex_model: str = "gpt-4o"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_complex_model: str = "gemini-2.5-pro"

    # Optional Google OAuth
    google_oauth_client_id: str = ""

    # Payment providers (Stripe & Razorpay)
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    allow_test_billing_simulation: bool = True

    # Email delivery (SMTP or Resend)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "noreply@kithai.app"
    resend_api_key: str = ""


settings = Settings()
