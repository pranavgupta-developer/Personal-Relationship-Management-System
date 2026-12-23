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


@pytest.fixture(autouse=True)
def clean_test_users():
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE email LIKE '%@prmtest.example.com'"))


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
