"""Settings-page admin actions: reset the database (the app asks for confirmation,
`confirm: true` in the body is a second guard), vacuum and backfill weather."""
import logging
import shutil
import time

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.config import get_settings
from app.db import engine
from app.deps import get_current_user, get_db, get_session_factory
from app.models import Entry, EntryTag, Journal, Location, Photo, Tag
from app.schemas import (
    BackfillWeatherResult,
    ResetDatabaseRequest,
)
from app.services.weather import fetch_weather

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_user)])

# Diary content only, not the login. Child tables first for FK safety.
_TABLES_TO_CLEAR = [EntryTag, Photo, Entry, Tag, Journal, Location]

@router.post("/reset-database", status_code=204)
def reset_database(body: ResetDatabaseRequest, db: Session = Depends(get_db)) -> None:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Confirmation required (confirm: true) to reset the database")

    settings = get_settings()

    # Locations can point at each other via merged_into_id — clear that
    # self-reference first so the bulk deletes below never trip a foreign
    # key violation regardless of delete order.
    db.execute(update(Location).values(merged_into_id=None))
    for model in _TABLES_TO_CLEAR:
        db.query(model).delete()
    db.commit()

    # rmtree + recreate rather than an iterdir/unlink loop — originals/web/
    # thumbnails now nest a per-journal subfolder (see store_photo()), so a
    # files-only loop would silently leave every photo behind.
    for directory in (settings.originals_dir, settings.web_dir, settings.thumbnails_dir):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)


@router.post("/vacuum", status_code=204)
def vacuum_database() -> None:
    """Reclaims disk space SQLite otherwise leaves behind after deletes (e.g.
    a large import that got reset). Non-destructive, but SQLite can't
    run VACUUM inside a transaction — bypasses the request-scoped ORM session
    for a dedicated AUTOCOMMIT connection instead."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))


def _needs_weather_stmt():
    return select(Entry).options(selectinload(Entry.location)).where(
        Entry.location_id.is_not(None), Entry.weather_code.is_(None)
    )


def _run_weather_backfill(session_factory: sessionmaker) -> None:
    """Best-effort background sweep: fetch+cache weather (see
    app/services/weather.py) for every located entry that doesn't have it
    yet. Idempotent and resumable for free — it only ever looks at entries
    still missing weather, so interrupting it just means the next run picks
    up where this one left off. A small delay between calls keeps this
    polite to Open-Meteo's free tier rather than firing hundreds of
    requests at once."""
    db = session_factory()
    try:
        for entry in db.scalars(_needs_weather_stmt()).all():
            if entry.location is None:
                continue
            result = fetch_weather(entry.location.latitude, entry.location.longitude, entry.entry_date.date())
            if result is not None:
                entry.weather_code = result.code
                entry.weather_temperature = result.temperature
                db.add(entry)
                db.commit()
            time.sleep(0.2)
    finally:
        db.close()


@router.post("/backfill-weather", response_model=BackfillWeatherResult, status_code=status.HTTP_202_ACCEPTED)
def backfill_weather(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> BackfillWeatherResult:
    """Weather is normally only fetched lazily when an entry is opened
    individually (see entries.py's _ensure_weather_cached) — list views
    (On This Day, a journal page) show a lot of entries that were never
    opened one-by-one, so their weather stays empty until this runs once."""
    queued = db.scalar(select(func.count()).select_from(_needs_weather_stmt().subquery())) or 0
    if queued:
        background_tasks.add_task(_run_weather_backfill, session_factory)
    return BackfillWeatherResult(queued=queued)
