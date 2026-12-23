from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


_PBKDF2_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a 16-byte random salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-HMAC-SHA256 hash in constant time."""
    try:
        algo, iter_str, salt_b64, digest_b64 = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def hash_opaque_token(raw_token: str) -> str:
    """Hash an opaque verification/reset token with SHA-256 before DB storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    user_id: str,
    token_version: int = 1,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed JWT access token bound to the user's token_version."""
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    payload = {"sub": user_id, "tv": token_version, "iat": now, "exp": expire}
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Decode and validate a JWT access token; return None when invalid or expired."""
    try:
        return jwt.decode(token, settings.secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def _get_fernet() -> Fernet:
    if settings.encryption_key:
        key_bytes = settings.encryption_key.encode("ascii")
    else:
        derived = hashlib.sha256(settings.secret_key.encode("utf-8")).digest()
        key_bytes = base64.urlsafe_b64encode(derived)
    return Fernet(key_bytes)


def encrypt_text(plaintext: str | None) -> str | None:
    """Encrypt sensitive plaintext for storage at rest."""
    if plaintext is None or plaintext == "":
        return None
    token = _get_fernet().encrypt(plaintext.encode("utf-8"))
    return token.decode("ascii")


def decrypt_text(ciphertext: str | None) -> str | None:
    """Decrypt sensitive ciphertext; returns None if empty or undecryptable."""
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return None


def encrypt_json(data: dict[str, Any] | None) -> str | None:
    """Serialize and encrypt a JSON dictionary."""
    if not data:
        return None
    return encrypt_text(json.dumps(data))


def decrypt_json(ciphertext: str | None) -> dict[str, Any]:
    """Decrypt a JSON dictionary; returns empty dict on empty or invalid payload."""
    raw = decrypt_text(ciphertext)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def sanitize_csv_cell(value: object) -> str:
    """Neutralize CSV formula injection (=, +, -, @, tab, CR) on spreadsheet export."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text
