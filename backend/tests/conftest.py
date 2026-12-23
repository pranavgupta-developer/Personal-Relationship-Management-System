from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["PRM_ENABLE_SCHEDULER"] = "false"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import SessionLocal, engine
from app.main import app
from app.services.rate_limit import rate_limiter


@pytest.fixture(autouse=True)
def clean_test_users():
    rate_limiter.reset()
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@prmtest.example.com'"))
        conn.execute(text("DELETE FROM payment_webhook_events WHERE external_event_id LIKE 'evt_%' OR external_event_id LIKE 'acc_%'"))


@pytest.fixture()
def client() -> TestClient:
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
