"""
Test isolation strategy: the env vars below must be set BEFORE `app.core.config`
is imported anywhere, since Settings() reads them at import time and the values
get baked into module-level objects (engine, STORAGE_ROOT, etc). That's why this
happens at the very top of conftest.py, ahead of any `from app...` import.

Each test session gets its own temp SQLite file and its own temp storage/trash/
chunk directories, so running the suite never touches your real minidrive.db or
uploaded files, and repeated runs always start from a clean slate.
"""
import os
import tempfile
import shutil
from pathlib import Path

_TEST_DIR = Path(tempfile.mkdtemp(prefix="minidrive_test_"))
os.environ["MINIDRIVE_DATABASE_URL"] = f"sqlite:///{_TEST_DIR / 'test.db'}"
os.environ["MINIDRIVE_STORAGE_ROOT"] = str(_TEST_DIR / "uploads")
os.environ["MINIDRIVE_TRASH_ROOT"] = str(_TEST_DIR / "trash")
os.environ["MINIDRIVE_CHUNK_ROOT"] = str(_TEST_DIR / "chunks")
os.environ["MINIDRIVE_EXPOSE_RESET_TOKEN"] = "true"  # tests need the token to exercise the reset flow
os.environ["MINIDRIVE_DISABLE_RATE_LIMIT"] = "true"  # test volume would otherwise trip production-tuned limits

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.database import Base, engine


@pytest.fixture(scope="session", autouse=True)
def _setup_and_teardown_db():
    Base.metadata.create_all(bind=engine)
    yield
    shutil.rmtree(_TEST_DIR, ignore_errors=True)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _register(client, username, email=None, password="pass1234"):
    resp = client.post("/api/auth/register", json={
        "username": username,
        "email": email or f"{username}@test.com",
        "password": password,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture()
def auth_headers(client):
    """A single freshly-registered user (first user overall => admin), ready to use."""
    data = _register(client, f"user_{os.urandom(4).hex()}")
    token = data["access_token"]
    return {"Authorization": f"Bearer {token}"}, data["user"]


@pytest.fixture()
def two_users(client):
    """Two independent users, for cross-account permission/isolation tests."""
    a = _register(client, f"alice_{os.urandom(4).hex()}")
    b = _register(client, f"bob_{os.urandom(4).hex()}")
    headers_a = {"Authorization": f"Bearer {a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {b['access_token']}"}
    return (headers_a, a["user"]), (headers_b, b["user"])
