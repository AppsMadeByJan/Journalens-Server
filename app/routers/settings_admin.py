"""Settings-page admin actions that don't fit journals/locations:
reset-database (used to verify a Day One import went well by being able to
cleanly start over — the app shows its own confirmation,
`confirm: true` in the body is a second, API-level guard against an
accidental call) and vacuum (routine maintenance, non-destructive)."""
import logging
import shutil
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.config import get_settings
from app.db import engine
from app.deps import get_current_user, get_db, get_session_factory
from app.models import Entry, EntrySource, EntryTag, ImportJob, Journal, Location, Photo, Tag
from app.schemas import (
    BackfillWeatherResult,
    FixImportedDataResult,
    FixPhotoTimezoneRequest,
    FixPhotoTimezoneResult,
    RegenerateThumbnailsResult,
    ResetDatabaseRequest,
)
from app.services.dayone_import import country_code_for_name, unescape_dayone_markdown
from app.services.thumbnails import regenerate_thumbnail
from app.services.weather import fetch_weather

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(get_current_user)])

# Diary content only — deliberately excludes users/push_subscriptions/
# notification_settings/notification_log, which are account config, not
# "data I imported and want to redo". Child tables first for FK safety.
_TABLES_TO_CLEAR = [EntryTag, Photo, Entry, ImportJob, Tag, Journal, Location]

# The moment the EXIF timezone fix (app/services/exif.py) shipped — any
# photo *created* (Photo.created_at, not taken_at) before this point went
# through the buggy naive-datetime path and needs fix_photo_timezone below;
# anything created from this point on is already correct and must be left
# alone. A relative "is this value wrong-looking" check can't tell those two
# cases apart (both are just "some UTC-labeled instant"), so this needs a
# real, fixed cutoff rather than trying to infer it — bump it only if this
# endpoint is ever intentionally reused for a similar future bug.
_TIMEZONE_BUG_FIXED_AT = datetime(2026, 9, 19, tzinfo=timezone.utc)


@router.post("/reset-database", status_code=204)
def reset_database(body: ResetDatabaseRequest, db: Session = Depends(get_db)) -> None:
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Bevestiging vereist (confirm: true) om de database te resetten")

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
    for directory in (settings.originals_dir, settings.web_dir, settings.thumbnails_dir, settings.import_staging_dir):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)


@router.post("/vacuum", status_code=204)
def vacuum_database() -> None:
    """Reclaims disk space SQLite otherwise leaves behind after deletes (e.g.
    a big Day One import that got reset). Non-destructive, but SQLite can't
    run VACUUM inside a transaction — bypasses the request-scoped ORM session
    for a dedicated AUTOCOMMIT connection instead."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))


@router.post("/fix-imported-data", response_model=FixImportedDataResult)
def fix_imported_data(db: Session = Depends(get_db)) -> FixImportedDataResult:
    """One-off repair for entries/locations that went through the Day One
    import before it started unescaping markdown and resolving country
    codes (see app/services/dayone_import.py) — safe to re-run any number of
    times, only touches rows that still need it. Scoped to source=IMPORT so
    a manually-typed backslash a user actually meant is never touched."""
    fixed_entries = 0
    imported_entries = db.scalars(select(Entry).where(Entry.source == EntrySource.IMPORT))
    for entry in imported_entries:
        new_title = unescape_dayone_markdown(entry.title)
        new_body = unescape_dayone_markdown(entry.body)
        if new_title != entry.title or new_body != entry.body:
            entry.title = new_title
            entry.body = new_body
            db.add(entry)
            fixed_entries += 1

    fixed_locations = 0
    needs_country_code = db.scalars(
        select(Location).where(Location.country_code.is_(None), Location.country.is_not(None))
    )
    for location in needs_country_code:
        code = country_code_for_name(location.country)
        if code:
            location.country_code = code
            db.add(location)
            fixed_locations += 1

    db.commit()
    return FixImportedDataResult(fixed_entries=fixed_entries, fixed_locations=fixed_locations)


@router.post("/fix-photo-timezone", response_model=FixPhotoTimezoneResult)
def fix_photo_timezone(body: FixPhotoTimezoneRequest, db: Session = Depends(get_db)) -> FixPhotoTimezoneResult:
    """One-off repair for a timezone bug: EXIF DateTimeOriginal carries no
    timezone (it's the camera's local wall-clock reading), but was being
    stored as if it were already UTC (see app/services/exif.py for the
    actual fix) — photo-dated entries ended up shown 1-2 hours later than
    they were actually taken. Corrects every already-stored photo/entry
    date that came from that buggy path, by re-interpreting the stored
    digits as the app's local timezone (ZoneInfo handles the DST offset
    for that specific date) and converting to the true UTC instant.

    Gated on Photo.created_at < _TIMEZONE_BUG_FIXED_AT (see that constant),
    so a photo created *after* the exif.py fix shipped — already correct —
    never gets swept up here too. That still doesn't make this re-runnable,
    though: a photo created *before* the cutoff looks identical whether or
    not this has already fixed it (both are just some UTC-labeled instant),
    so running this a second time would shift an already-fixed one again.
    Requires an explicit confirm like reset-database; run it once.

    Scoped to source=MANUAL: a Day One-imported photo's date normally comes
    from the export's own (already tz-aware) JSON `date` field, only
    falling back to this same buggy EXIF path when that's missing — but
    there's no way to tell those two cases apart after the fact without
    risking a correctly-dated import getting shifted, so imported entries
    are left untouched here on purpose."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Bevestiging vereist (confirm: true)")

    tz = ZoneInfo(get_settings().default_timezone)

    def _relocalize(value: datetime) -> datetime:
        return value.replace(tzinfo=None).replace(tzinfo=tz).astimezone(timezone.utc)

    # photo_id -> (old, new) — need the *old* value later to recognize which
    # entries copied it verbatim, so record it before overwriting.
    corrected: dict[int, tuple[datetime, datetime]] = {}
    photos = db.scalars(
        select(Photo)
        .join(Entry, Photo.entry_id == Entry.id)
        .where(
            Entry.source == EntrySource.MANUAL,
            Photo.exif_missing_date.is_(False),
            Photo.created_at < _TIMEZONE_BUG_FIXED_AT,
        )
    )
    for photo in photos:
        old_value = photo.taken_at
        new_value = _relocalize(old_value)
        if new_value != old_value:
            corrected[photo.id] = (old_value, new_value)
            photo.taken_at = new_value
            db.add(photo)

    fixed_entries = 0
    if corrected:
        manual_entries = db.scalars(
            select(Entry).where(Entry.source == EntrySource.MANUAL).options(selectinload(Entry.photos))
        )
        for entry in manual_entries:
            if not entry.photos:
                continue
            first_photo = min(entry.photos, key=lambda p: p.sort_order)
            if first_photo.id not in corrected:
                continue
            old_value, new_value = corrected[first_photo.id]
            # entry_date was a straight copy of the first photo's taken_at at
            # creation time (see entries.py's create_entry) — only follow
            # along if it still matches that, so a date the user edited by
            # hand afterward is never touched.
            if entry.entry_date == old_value:
                entry.entry_date = new_value
                db.add(entry)
                fixed_entries += 1

    db.commit()
    return FixPhotoTimezoneResult(fixed_photos=len(corrected), fixed_entries=fixed_entries)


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
    (Op deze dag, a dagboek-pagina) show a lot of entries that were never
    opened one-by-one, so their weather stays empty until this runs once."""
    queued = db.scalar(select(func.count()).select_from(_needs_weather_stmt().subquery())) or 0
    if queued:
        background_tasks.add_task(_run_weather_backfill, session_factory)
    return BackfillWeatherResult(queued=queued)


def _run_thumbnail_regeneration(session_factory: sessionmaker) -> None:
    """Re-derives every photo's thumbnail file from its still-intact
    original at the current THUMBNAIL_WIDTH (see thumbnails.py) — only the
    files on disk change, thumbnail_path itself never does, so this needs
    no DB writes at all. Safe to re-run: it just regenerates the same files
    again."""
    db = session_factory()
    try:
        for photo_id, storage_path, thumbnail_path in db.execute(
            select(Photo.id, Photo.storage_path, Photo.thumbnail_path)
        ):
            try:
                regenerate_thumbnail(storage_path, thumbnail_path)
            except Exception:
                logger.exception("Thumbnail regeneration failed for photo %s", photo_id)
    finally:
        db.close()


@router.post("/regenerate-thumbnails", response_model=RegenerateThumbnailsResult, status_code=status.HTTP_202_ACCEPTED)
def regenerate_thumbnails(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> RegenerateThumbnailsResult:
    """Run once after bumping THUMBNAIL_WIDTH so existing photos' grid
    thumbnails catch up to it too — a new upload already gets the new size,
    this backfills everything uploaded before the change."""
    queued = db.scalar(select(func.count()).select_from(Photo)) or 0
    if queued:
        background_tasks.add_task(_run_thumbnail_regeneration, session_factory)
    return RegenerateThumbnailsResult(queued=queued)
