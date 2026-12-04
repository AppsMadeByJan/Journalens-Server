"""
Shared test fixtures.

Env vars are set *before* anything under app/ is imported (Settings() reads
them once at import time), and every test gets its own isolated in-memory
SQLite DB via a get_db dependency override — nothing here touches the real
DATA_DIR the app would use outside of tests.
"""
import os
import tempfile

os.environ.setdefault("JWT_SECRET", "test-secret-do-not-use-in-prod-please-32bytes")
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="journalens-test-"))
os.environ.setdefault("COOKIE_SECURE", "false")  # TestClient talks plain http
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password")
os.environ.setdefault("PHOTON_URL", "http://photon.test")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db import Base, get_db  # noqa: E402
from app.deps import get_session_factory  # noqa: E402
from app.main import app  # noqa: E402
from app.routers.auth import ensure_bootstrap_user  # noqa: E402


@pytest.fixture()
def test_session_factory():
    """The sessionmaker itself, bound to a fresh in-memory DB. StaticPool
    keeps ONE underlying connection for the whole engine, so any session
    created from this factory — including one opened later by a
    BackgroundTask via the get_session_factory override — sees the same
    data as `db_session` below."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    yield factory
    engine.dispose()


@pytest.fixture()
def db_session(test_session_factory):
    session = test_session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session, test_session_factory):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: test_session_factory
    app.state.limiter.reset()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def bootstrapped_client(client, db_session):
    """A client whose admin user (admin / test-admin-password) already exists,
    without going through the real startup event (which runs against the
    default DB, not db_session)."""
    ensure_bootstrap_user(db_session)
    return client


@pytest.fixture()
def authed_client(bootstrapped_client):
    """Logged-in client, ready to call protected endpoints."""
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert r.status_code == 200
    return bootstrapped_client


@pytest.fixture()
def photo_journal(db_session):
    from app.models import EntryType, Journal

    journal = Journal(name="Dagboek", entry_type=EntryType.PHOTO, color="#FF9500")
    db_session.add(journal)
    db_session.commit()
    db_session.refresh(journal)
    return journal


@pytest.fixture()
def text_journal(db_session):
    from app.models import EntryType, Journal

    journal = Journal(name="Gedachten", entry_type=EntryType.TEXT_ONLY, color="#34C759")
    db_session.add(journal)
    db_session.commit()
    db_session.refresh(journal)
    return journal
