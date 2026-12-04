"""
SQLAlchemy engine/session setup.

SQLite in WAL mode: BackgroundTasks (imports, thumbnail generation) can write
while API requests read without locking the whole database.
"""
from collections.abc import Generator
from datetime import datetime, timezone

from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator

from app.config import get_settings


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator):
    """SQLite has no timezone-aware storage — even DateTime(timezone=True)
    silently comes back naive on this dialect, which made every datetime the
    API returned ambiguous to the frontend (discovered as entry times being
    off by the local UTC offset). This type stores naive-UTC and always
    hands back a tz-aware (UTC) datetime on read, so every datetime that
    flows through the ORM — and from there into API responses — is
    unambiguous, with no need to remember this per model/schema."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


def make_engine(db_path: str):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


settings = get_settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
engine = make_engine(str(settings.db_path))
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
# expire_on_commit stays at SQLAlchemy's default (True): after a commit, every
# already-loaded attribute — including relationship collections like
# Entry.photos — gets expired and transparently reloaded on next access. That
# is what makes "mutate a relationship, then re-fetch the parent for the
# response" reliably see the change; the request's session is still open
# during response_model serialization (get_db()'s cleanup runs after), so
# there's no risk of a DetachedInstanceError from the reload.


def init_db() -> None:
    """Create tables that don't exist yet. Real schema changes go through Alembic (see alembic/)."""
    from app import models  # noqa: F401  (ensure models are registered on Base.metadata)

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
