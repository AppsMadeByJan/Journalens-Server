"""
Entries CRUD, including the multi-photo flow used by the app: adding
photos from the photo library overwrites the entry's date/location with the
FIRST uploaded photo's EXIF data (missing EXIF is reported back as a warning
rather than silently guessed at).
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone as dt_timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.deps import get_current_user, get_db
from app.models import Entry, EntrySource, EntryType, Journal, Location, Photo, Tag, resolve_location
from app.schemas import (
    EntryCreateResponse,
    EntryCreateWarning,
    EntryOut,
    EntryUpdate,
    ManualLocationRequest,
)
from app.services.locations import get_or_create_location, get_or_create_named_location, location_alias_ids
from app.services.exif import extract_photo_metadata
from app.services.tags import parse_tags, sync_entry_tags
from app.services.thumbnails import store_photo
from app.services.weather import fetch_weather

router = APIRouter(prefix="/api/entries", tags=["entries"], dependencies=[Depends(get_current_user)])


def _entry_query():
    return select(Entry).options(
        selectinload(Entry.photos), selectinload(Entry.location), selectinload(Entry.tags)
    )


def _get_entry_or_404(db: Session, entry_id: int) -> Entry:
    entry = db.scalars(_entry_query().where(Entry.id == entry_id)).first()
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entry not found")
    return entry


def _get_journal_or_404(db: Session, journal_id: int) -> Journal:
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Journal not found")
    return journal


def _delete_photo_files(photo: Photo) -> None:
    _delete_files((photo.storage_path, photo.web_path, photo.thumbnail_path))


def _delete_files(rel_paths: tuple[str, str, str]) -> None:
    settings = get_settings()
    for rel_path in rel_paths:
        if not rel_path:
            continue
        path = settings.media_dir / rel_path
        path.unlink(missing_ok=True)


def _process_upload(db: Session, entry_id: int, upload: UploadFile, sort_order: int, journal_id: int) -> Photo:
    settings = get_settings()
    raw_bytes = upload.file.read()
    stored = store_photo(raw_bytes, upload.filename or "photo.jpg", journal_id)
    meta = extract_photo_metadata(settings.media_dir / stored.storage_path)

    photo = Photo(
        entry_id=entry_id,
        original_filename=upload.filename or "photo.jpg",
        storage_path=stored.storage_path,
        web_path=stored.web_path,
        thumbnail_path=stored.thumbnail_path,
        mime_type=stored.mime_type,
        width=stored.width,
        height=stored.height,
        file_size=len(raw_bytes),
        taken_at=meta.taken_at,
        latitude=meta.latitude,
        longitude=meta.longitude,
        exif_missing_date=meta.missing_date,
        exif_missing_location=meta.missing_location,
        sort_order=sort_order,
    )
    db.add(photo)
    return photo


@router.get("", response_model=list[EntryOut])
def list_entries(
    journal_id: list[int] | None = Query(default=None),
    location_id: int | None = None,
    for_date: date | None = Query(default=None, alias="date"),
    starred: bool | None = None,
    has_location: bool | None = None,
    tag: list[str] | None = Query(default=None),
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db),
) -> list[Entry]:
    """`date` filters to one calendar day in the server's default_timezone —
    used by Today's date navigation, which needs "everything written on
    this specific day" and can't rely on the default recency-limited list
    (a browsed-to date can easily be older than the most recent `limit`
    entries).

    `location_id` is merge-aware (see location_alias_ids) — "all entries
    at this location" should include entries pointing at any alias that got
    merged into it, not just that exact row."""
    stmt = _entry_query().order_by(Entry.entry_date.desc()).limit(min(limit, 200)).offset(offset)
    if journal_id:
        # Repeated ?journal_id= → entries in any of them (OR).
        stmt = stmt.where(Entry.journal_id.in_(journal_id))
    if location_id is not None:
        location = db.get(Location, location_id)
        if location is None:
            raise HTTPException(status_code=404, detail="Location not found")
        canonical = resolve_location(location)
        alias_ids = location_alias_ids(db, canonical.id)
        stmt = stmt.where(Entry.location_id.in_(alias_ids))
    if for_date is not None:
        tz = ZoneInfo(get_settings().default_timezone)
        day_start = datetime.combine(for_date, time.min, tzinfo=tz)
        day_end = datetime.combine(for_date, time.max, tzinfo=tz)
        stmt = stmt.where(Entry.entry_date >= day_start, Entry.entry_date <= day_end)
    if starred is not None:
        stmt = stmt.where(Entry.starred.is_(starred))
    if has_location is not None:
        stmt = stmt.where(Entry.location_id.isnot(None) if has_location else Entry.location_id.is_(None))
    for one_tag in tag or []:
        # Repeated ?tag= → entry must carry every one (AND).
        stmt = stmt.where(Entry.tags.any(Tag.name == one_tag.lower()))
    if q and q.strip():
        # One free-text box: title, body, location text, or tag name.
        needle = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Entry.title).like(needle),
                func.lower(Entry.body).like(needle),
                Entry.location.has(
                    or_(
                        func.lower(Location.display_name).like(needle),
                        func.lower(Location.custom_name).like(needle),
                        func.lower(Location.locality).like(needle),
                    )
                ),
                Entry.tags.any(func.lower(Tag.name).like(needle)),
            )
        )
    return list(db.scalars(stmt).unique().all())


@router.post("", response_model=EntryCreateResponse, status_code=status.HTTP_201_CREATED)
def create_entry(
    db: Session = Depends(get_db),
    journal_id: int = Form(...),
    title: str = Form(default=""),  # an empty form field counts as missing
    body: str = Form(default=""),
    entry_date: datetime | None = Form(default=None),
    timezone_name: str | None = Form(default=None, alias="timezone"),
    starred: bool = Form(default=False),
    is_pinned: bool = Form(default=False),
    latitude: float | None = Form(default=None),
    longitude: float | None = Form(default=None),
    location_id: int | None = Form(default=None),
    is_all_day: bool = Form(default=False),
    # Set by the app when it imports from another app: `import_id` keeps a
    # second run from creating duplicates, and the date and place it sends win
    # over what the photos say.
    import_id: str | None = Form(default=None),
    location_name: str | None = Form(default=None),
    country: str | None = Form(default=None),
    country_code: str | None = Form(default=None),
    # Used when the app moves journals to this server: an entry that is
    # already here with the same `import_id` is replaced instead of refused.
    replace_existing: bool = Form(default=False),
    photos: list[UploadFile] = File(default=[]),
) -> EntryCreateResponse:
    settings = get_settings()
    journal = _get_journal_or_404(db, journal_id)

    # actual files only — an empty multipart file field still shows up as an UploadFile
    photo_uploads = [p for p in photos if p.filename]

    # An import takes the entry as it is, like the server's own Day One import.
    if not import_id and journal.entry_type == EntryType.PHOTO and not photo_uploads:
        raise HTTPException(status_code=422, detail="This journal requires at least one photo per entry")
    if not import_id and journal.entry_type == EntryType.TEXT_ONLY and photo_uploads:
        raise HTTPException(status_code=422, detail="This is a text-only journal; photos aren't allowed")

    replaced = None
    if import_id:
        replaced = db.scalar(select(Entry).where(func.lower(Entry.day_one_uuid) == import_id.lower()))
        if replaced is not None and not replace_existing:
            raise HTTPException(status_code=409, detail="This entry has already been imported")

    entry = Entry(
        journal_id=journal.id,
        title=title,
        body=body,
        entry_date=entry_date or datetime.now(dt_timezone.utc),
        timezone=timezone_name or settings.default_timezone,
        starred=starred,
        is_pinned=is_pinned,
        is_all_day=is_all_day,
        day_one_uuid=import_id or None,
        source=EntrySource.IMPORT if import_id else EntrySource.MANUAL,
    )

    if location_id is not None:
        entry.location = db.get(Location, location_id)
        entry.location_was_manual = True
    elif latitude is not None and longitude is not None:
        if location_name:
            entry.location = get_or_create_named_location(
                db, latitude, longitude, location_name, country=country, country_code=country_code
            )
        else:
            entry.location = get_or_create_location(db, latitude, longitude)
        entry.location_was_manual = True

    # The old entry goes in the same transaction as the new one arrives, so a
    # failure leaves it in place. (Looking up a location above commits.)
    old_files = []
    if replaced is not None:
        old_files = [(p.storage_path, p.web_path, p.thumbnail_path) for p in replaced.photos]
        db.delete(replaced)
        db.flush()

    db.add(entry)
    db.flush()  # assign entry.id without committing yet

    warnings: list[EntryCreateWarning] = []

    for index, upload in enumerate(photo_uploads):
        _process_upload(db, entry.id, upload, sort_order=index, journal_id=journal.id)

    db.flush()
    db.refresh(entry)

    if journal.entry_type == EntryType.PHOTO and photo_uploads and not import_id:
        first_photo = min(entry.photos, key=lambda p: p.sort_order)
        if first_photo.taken_at is not None:
            entry.entry_date = first_photo.taken_at
        else:
            warnings.append(EntryCreateWarning(code="missing_date", message="No date found in the EXIF data of the first photo"))

        if first_photo.latitude is not None and first_photo.longitude is not None:
            entry.location = get_or_create_location(db, first_photo.latitude, first_photo.longitude)
            entry.location_was_manual = False
        elif entry.location_id is None:
            warnings.append(
                EntryCreateWarning(code="missing_location", message="No location found in the EXIF data of the first photo")
            )

    sync_entry_tags(db, entry, parse_tags(entry.body))

    db.add(entry)
    db.commit()
    for paths in old_files:
        _delete_files(paths)
    db.refresh(entry)
    entry = _get_entry_or_404(db, entry.id)  # reload with relationships eagerly loaded
    return EntryCreateResponse(entry=entry, warnings=warnings)


def _ensure_weather_cached(db: Session, entry: Entry) -> None:
    """Lazy fetch-once-cache-forever, see app/services/weather.py's
    docstring for why this happens here (on view) rather than at write time."""
    if entry.location is None or entry.weather_code is not None:
        return
    result = fetch_weather(entry.location.latitude, entry.location.longitude, entry.entry_date.date())
    if result is None:
        return  # best-effort — try again on a later view rather than caching a miss
    entry.weather_code = result.code
    entry.weather_temperature = result.temperature
    db.add(entry)
    db.commit()
    db.refresh(entry)


@router.get("/{entry_id}", response_model=EntryOut)
def get_entry(entry_id: int, db: Session = Depends(get_db)) -> Entry:
    entry = _get_entry_or_404(db, entry_id)
    _ensure_weather_cached(db, entry)
    return entry


@router.patch("/{entry_id}", response_model=EntryOut)
def update_entry(entry_id: int, body: EntryUpdate, db: Session = Depends(get_db)) -> Entry:
    entry = _get_entry_or_404(db, entry_id)
    fields = body.model_dump(exclude_unset=True)

    # Moving between journals is validated separately from the plain setattr
    # loop: the target must exist and its entry_type must fit what the entry
    # already holds (a photo entry can't move into a text-only journal, and
    # vice versa).
    new_journal_id = fields.pop("journal_id", None)
    if new_journal_id is not None and new_journal_id != entry.journal_id:
        target = db.get(Journal, new_journal_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Target journal not found")
        if target.entry_type == EntryType.PHOTO and not entry.photos:
            raise HTTPException(status_code=422, detail="This journal requires at least one photo per entry")
        if target.entry_type == EntryType.TEXT_ONLY and entry.photos:
            raise HTTPException(status_code=422, detail="This is a text-only journal; photos aren't allowed")
        entry.journal_id = new_journal_id

    for field, value in fields.items():
        setattr(entry, field, value)
    if "body" in fields:
        sync_entry_tags(db, entry, parse_tags(entry.body))
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return _get_entry_or_404(db, entry_id)


@router.post("/{entry_id}/location", response_model=EntryOut)
def set_entry_location(entry_id: int, body: ManualLocationRequest, db: Session = Depends(get_db)) -> Entry:
    entry = _get_entry_or_404(db, entry_id)
    if body.location_id is not None:
        location = db.get(Location, body.location_id)
        if location is None:
            raise HTTPException(status_code=404, detail="Location not found")
        entry.location = location
    elif body.latitude is not None and body.longitude is not None:
        entry.location = get_or_create_location(db, body.latitude, body.longitude)
    else:
        raise HTTPException(status_code=422, detail="Geef ofwel location_id, ofwel latitude+longitude op")
    entry.location_was_manual = True
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return _get_entry_or_404(db, entry_id)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry(entry_id: int, db: Session = Depends(get_db)) -> None:
    entry = _get_entry_or_404(db, entry_id)
    for photo in entry.photos:
        _delete_photo_files(photo)
    db.delete(entry)
    db.commit()


@router.post("/{entry_id}/photos", response_model=EntryOut)
def add_photos(entry_id: int, db: Session = Depends(get_db), photos: list[UploadFile] = File(...)) -> Entry:
    entry = _get_entry_or_404(db, entry_id)
    journal = _get_journal_or_404(db, entry.journal_id)
    if journal.entry_type == EntryType.TEXT_ONLY:
        raise HTTPException(status_code=422, detail="This is a text-only journal; photos aren't allowed")

    photo_uploads = [p for p in photos if p.filename]
    if not photo_uploads:
        raise HTTPException(status_code=422, detail="No photos received")

    next_sort_order = (max((p.sort_order for p in entry.photos), default=-1)) + 1
    for offset, upload in enumerate(photo_uploads):
        _process_upload(db, entry.id, upload, sort_order=next_sort_order + offset, journal_id=journal.id)

    db.commit()
    return _get_entry_or_404(db, entry_id)


@router.delete("/{entry_id}/photos/{photo_id}", response_model=EntryOut)
def delete_photo(entry_id: int, photo_id: int, db: Session = Depends(get_db)) -> Entry:
    entry = _get_entry_or_404(db, entry_id)
    journal = _get_journal_or_404(db, entry.journal_id)
    photo = next((p for p in entry.photos if p.id == photo_id), None)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")

    if journal.entry_type == EntryType.PHOTO and len(entry.photos) <= 1:
        raise HTTPException(status_code=400, detail="A photo journal requires at least one photo per entry")

    _delete_photo_files(photo)
    db.delete(photo)
    db.commit()
    return _get_entry_or_404(db, entry_id)
