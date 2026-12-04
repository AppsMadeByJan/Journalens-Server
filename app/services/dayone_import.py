"""
Day One JSON export -> our data model.

Three real-world details this accounts for, found by inspecting an actual
export rather than trusting the docs alone:

- `photos[].filename` does NOT match the zip member name. Files sit at
  `photos/<md5>.<ext>`, where <ext> comes from the photo's own `type` field
  (e.g. "jpeg") — matching must go through the MD5, not the filename.
- Exported photo *files* usually carry no useful EXIF (Day One strips it on
  export) — date/GPS live in the JSON instead. We still try EXIF on the file
  as a last-resort fallback, in case a particular export does carry it.
- `text` embeds inline photo placeholders as `![](dayone-moment://<id>)`.
  Our model shows photos in a separate gallery, so these lines are stripped
  rather than kept as broken markdown image syntax.

Resumability: import_entry() is the unit of atomicity. It only commits once,
right at the end, after the entry AND all its photos are built — so if the
process dies partway through one entry, nothing for that entry was ever
committed, and re-running the same zip reprocesses it cleanly (its
day_one_uuid won't be found yet). Entries that already made it into the
database are skipped outright. The only cost of a crash mid-entry is a
handful of orphaned files under media/ (new UUID names, so no collisions on
retry) — cosmetic, not a duplicate-data problem.
"""
from __future__ import annotations

import json
import logging
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import pycountry
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Entry, EntrySource, ImportJob, Location, Photo
from app.services.exif import extract_photo_metadata
from app.services.locations import find_nearby_location
from app.services.thumbnails import store_photo

logger = logging.getLogger(__name__)


class PhotoSource(Protocol):
    """Duck-types zipfile.ZipFile's .read(name) -> bytes (raises KeyError if
    missing) — satisfied by both a real zip (the original upload-a-zip
    import) and DirectoryPhotoSource below (the JSON-only import, photos
    already sitting on disk)."""

    def read(self, name: str) -> bytes: ...


class DirectoryPhotoSource:
    """JSON-only import mode: the export's `photos/` folder is pre-placed on
    the server (e.g. copied over a file share) instead of bundled in
    an uploaded .zip — sidesteps any HTTP body-size/reverse-proxy limit on a
    multi-GB photo library entirely, since only the (small) JSON travels
    over HTTP. Uses the exact same "photos/<md5>.<ext>" layout Day One's own
    zip export uses, so _import_photo's lookup logic needs no changes at
    all — only where the bytes come from."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir

    def read(self, name: str) -> bytes:
        path = self._base_dir / name
        if not path.is_file():
            raise KeyError(name)
        return path.read_bytes()


_MOMENT_MARKER_RE = re.compile(r"!\[\]\(dayone-moment://[a-zA-Z0-9-]+\)")
_EXTRA_BLANK_LINES_RE = re.compile(r"\n{3,}")
# CommonMark backslash-escapable punctuation. Day One's own `text` field is
# markdown-flavored, so it escapes any of these characters the user actually
# typed (\* \_ \[ ...) on export — this app shows entry text as plain text,
# never markdown, so left alone those escapes show up as literal backslashes.
_MARKDOWN_ESCAPE_RE = re.compile(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\]^_`{|}~\\])")

# Day One's `photos[].type` -> file extension used in the zip / mime type for
# the original file. Falls back to using `type` itself for anything unlisted.
_TYPE_TO_EXT = {"jpeg": "jpeg", "jpg": "jpg", "png": "png", "heic": "heic", "heif": "heif", "gif": "gif", "webp": "webp"}
_TYPE_TO_MIME = {
    "jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png", "heic": "image/heic",
    "heif": "image/heif", "gif": "image/gif", "webp": "image/webp",
}


def strip_dayone_moment_markers(text: str) -> str:
    without_markers = _MOMENT_MARKER_RE.sub("", text or "")
    # Removing an inline marker that sat on its own line leaves a run of 3+
    # newlines behind (blank line, empty marker line, blank line) — collapse
    # that back down to a single paragraph break.
    return _EXTRA_BLANK_LINES_RE.sub("\n\n", without_markers)


def unescape_dayone_markdown(text: str) -> str:
    """Reverses Day One's markdown backslash-escaping (\\* \\_ \\[ ...) —
    see _MARKDOWN_ESCAPE_RE above for why this app needs to undo it."""
    return _MARKDOWN_ESCAPE_RE.sub(r"\1", text or "")


def split_title_body(raw_text: str) -> tuple[str, str]:
    """Title = first line, body = the rest.
    Used for Day One import; the live API takes title/body as separate
    fields directly instead (see app/routers/entries.py)."""
    cleaned = unescape_dayone_markdown(strip_dayone_moment_markers(raw_text)).strip("\n")
    if not cleaned.strip():
        return "", ""
    first_line, _, rest = cleaned.partition("\n")
    title = first_line.strip()
    return title, rest.lstrip("\n")


def country_code_for_name(name: str | None) -> str | None:
    """Day One's location dict gives a country NAME, not an ISO code — this
    app's Location.country_code (flags widget, see app/services/weather.py's
    sibling concept for locations) is only ever populated from a live
    Photon reverse-geocode otherwise, which imported locations skip
    entirely. Fuzzy search handles the common variants (\"The Netherlands\",
    \"USA\", ...) a plain exact-name lookup would miss."""
    if not name:
        return None
    try:
        matches = pycountry.countries.search_fuzzy(name)
    except LookupError:
        return None
    return matches[0].alpha_2.lower() if matches else None


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _location_from_dayone_dict(db: Session, location: dict) -> Location | None:
    lat, lon = location.get("latitude"), location.get("longitude")
    if lat is None or lon is None:
        return None

    existing = find_nearby_location(db, lat, lon)
    if existing is not None:
        return existing

    label_parts = [p for p in [location.get("placeName"), location.get("localityName")] if p]
    display_name = ", ".join(label_parts) if label_parts else (location.get("country") or None)

    loc = Location(
        latitude=lat,
        longitude=lon,
        display_name=display_name,
        locality=location.get("localityName"),
        country=location.get("country"),
        country_code=country_code_for_name(location.get("country")),
        raw_geocode=location,
    )
    db.add(loc)
    db.flush()
    return loc


def _import_photo(
    db: Session, entry_id: int, photo_json: dict, zf: PhotoSource, sort_order: int, journal_id: int
) -> Photo | None:
    md5 = photo_json.get("md5")
    photo_type = (photo_json.get("type") or "jpeg").lower()
    ext = _TYPE_TO_EXT.get(photo_type, photo_type)
    member_name = f"photos/{md5}.{ext}"

    try:
        raw_bytes = zf.read(member_name)
    except KeyError:
        logger.warning("Photo %s missing from zip (expected %s) — skipping", md5, member_name)
        return None

    filename = photo_json.get("filename") or f"{md5}.{ext}"
    stored = store_photo(raw_bytes, filename, journal_id)
    settings = get_settings()
    meta = extract_photo_metadata(settings.media_dir / stored.storage_path)

    taken_at = _parse_iso(photo_json.get("date")) or meta.taken_at

    photo = Photo(
        entry_id=entry_id,
        original_filename=filename,
        storage_path=stored.storage_path,
        web_path=stored.web_path,
        thumbnail_path=stored.thumbnail_path,
        mime_type=_TYPE_TO_MIME.get(photo_type, stored.mime_type),
        width=photo_json.get("width") or stored.width,
        height=photo_json.get("height") or stored.height,
        file_size=len(raw_bytes),
        taken_at=taken_at,
        latitude=meta.latitude,
        longitude=meta.longitude,
        exif_missing_date=taken_at is None,
        exif_missing_location=meta.latitude is None,
        sort_order=sort_order,
        day_one_identifier=photo_json.get("identifier"),
        day_one_md5=md5,
    )
    db.add(photo)
    db.flush()
    return photo


@dataclass(frozen=True)
class EntryImportResult:
    created: bool  # False = already imported earlier (idempotent skip)
    entry_id: int | None
    title: str | None = None
    # One dict per photo the JSON referenced but that wasn't found under
    # photos/<md5>.<ext> — the entry still imports, just without that photo.
    missing_photos: list[dict] = field(default_factory=list)
    # Audio and video attachments are not imported.
    skipped_media: int = 0


def import_entry(db: Session, journal_id: int, entry_json: dict, zf: PhotoSource) -> EntryImportResult:
    day_one_uuid = entry_json["uuid"]
    existing = db.scalar(select(Entry).where(Entry.day_one_uuid == day_one_uuid))
    if existing is not None:
        return EntryImportResult(created=False, entry_id=existing.id, title=existing.title)

    title, body = split_title_body(entry_json.get("text", ""))
    settings = get_settings()

    entry = Entry(
        journal_id=journal_id,
        title=title,
        body=body,
        entry_date=_parse_iso(entry_json.get("creationDate")) or datetime.now(timezone.utc),
        timezone=entry_json.get("timeZone") or settings.default_timezone,
        is_all_day=bool(entry_json.get("isAllDay", False)),
        duration_seconds=entry_json.get("duration") or None,
        starred=bool(entry_json.get("starred", False)),
        is_pinned=bool(entry_json.get("isPinned", False)),
        source=EntrySource.IMPORT,
        day_one_uuid=day_one_uuid,
    )

    location_dict = entry_json.get("location")
    if location_dict:
        entry.location = _location_from_dayone_dict(db, location_dict)

    db.add(entry)
    db.flush()  # assign entry.id for the photos below

    photos_json = sorted(entry_json.get("photos", []), key=lambda p: p.get("orderInEntry", 0))
    first_photo: Photo | None = None
    missing_photos: list[dict] = []
    for index, photo_json in enumerate(photos_json):
        photo = _import_photo(db, entry.id, photo_json, zf, sort_order=index, journal_id=journal_id)
        if photo is not None and first_photo is None:
            first_photo = photo
        if photo is None:
            missing_photos.append(
                {
                    "md5": photo_json.get("md5"),
                    "filename": photo_json.get("filename"),
                    # the exact expected filename under photos/ (zip) or
                    # import-data/photos/ (JSON-only) — _TYPE_TO_EXT maps
                    # every currently-known `type` to itself, so this is
                    # accurate as shown, not just a hint.
                    "type": (photo_json.get("type") or "jpeg").lower(),
                }
            )

    # Day One's JSON gives no location for this entry, but its export format
    # occasionally does carry real EXIF GPS on the photo files themselves —
    # worth trying before leaving the entry without a location.
    if entry.location_id is None and first_photo is not None and first_photo.latitude is not None:
        entry.location = _location_from_dayone_dict(
            db, {"latitude": first_photo.latitude, "longitude": first_photo.longitude}
        )

    db.add(entry)
    db.commit()
    return EntryImportResult(
        created=True,
        entry_id=entry.id,
        title=entry.title,
        missing_photos=missing_photos,
        skipped_media=len(entry_json.get("audios") or []) + len(entry_json.get("videos") or []),
    )


def _process_entries(db: Session, job: ImportJob, entries: list[dict], photo_source: PhotoSource) -> None:
    """Shared by both import pathways (zip-upload and JSON-only) — the only
    difference between them is where photo bytes come from."""
    job.total_entries = len(entries)
    db.add(job)
    db.commit()

    # Reassigned (not mutated via .append() on job.warnings directly) so
    # SQLAlchemy's change-tracking on the JSON column actually notices —
    # see ImportJob.warnings' docstring for the shape of each item.
    warnings: list[dict] = []
    for entry_json in entries:
        try:
            result = import_entry(db, job.journal_id, entry_json, photo_source)
        except Exception as exc:
            logger.exception("Import failed for entry %s", entry_json.get("uuid"))
            db.rollback()
            job.failed_entries += 1
            title, _ = split_title_body(entry_json.get("text", ""))
            warnings.append({"type": "failed", "entry_title": title, "error": str(exc)})
        else:
            if result.missing_photos:
                warnings.append(
                    {
                        "type": "missing_photos",
                        "entry_id": result.entry_id,
                        "entry_title": result.title,
                        "missing_photo_count": len(result.missing_photos),
                        # md5/filename per photo — the md5 is exactly the
                        # filename it needs to exist as under
                        # import-data/photos/<md5>.<ext>, so this is what
                        # actually lets you go find/restore the right file.
                        "missing_photos": result.missing_photos,
                    }
                )
            if result.skipped_media:
                warnings.append(
                    {
                        "type": "skipped_media",
                        "entry_id": result.entry_id,
                        "entry_title": result.title,
                        "skipped_media_count": result.skipped_media,
                    }
                )
        job.processed_entries += 1
        job.warnings = warnings
        db.add(job)
        db.commit()


def run_import_job(job_id: str, zip_path: Path, session_factory: sessionmaker) -> None:
    """The BackgroundTasks entrypoint for the upload-a-zip import. Opens its
    own session — the request that scheduled this has already returned by
    the time it runs."""
    db = session_factory()
    try:
        job = db.get(ImportJob, job_id)
        if job is None:
            logger.error("Import job %s vanished before it could run", job_id)
            return

        job.status = "running"
        db.add(job)
        db.commit()

        try:
            with zipfile.ZipFile(zip_path) as zf:
                json_name = next((n for n in zf.namelist() if n.endswith(".json") and "/" not in n), None)
                if json_name is None:
                    raise ValueError("No journal JSON found in the zip (expected a .json file in the root)")

                entries = json.loads(zf.read(json_name)).get("entries", [])
                _process_entries(db, job, entries, zf)

            job.status = "done" if job.failed_entries == 0 else "done_with_errors"
        except Exception as exc:
            logger.exception("Import job %s failed", job_id)
            db.rollback()
            job = db.get(ImportJob, job_id)
            job.status = "failed"
            job.error_message = str(exc)

        db.add(job)
        db.commit()
    finally:
        db.close()
        zip_path.unlink(missing_ok=True)


def run_json_import_job(job_id: str, json_path: Path, photos_dir: Path, session_factory: sessionmaker) -> None:
    """The BackgroundTasks entrypoint for the JSON-only import: only the
    (small) JSON export was uploaded over HTTP, photos_dir is a directory
    the user placed on the server beforehand — see
    DirectoryPhotoSource. Unlike run_import_job, photos_dir is NOT deleted
    afterwards (it's the user's own persistent staging area, not scratch
    space we created)."""
    db = session_factory()
    try:
        job = db.get(ImportJob, job_id)
        if job is None:
            logger.error("Import job %s vanished before it could run", job_id)
            return

        job.status = "running"
        db.add(job)
        db.commit()

        try:
            entries = json.loads(json_path.read_text()).get("entries", [])
            _process_entries(db, job, entries, DirectoryPhotoSource(photos_dir))
            job.status = "done" if job.failed_entries == 0 else "done_with_errors"
        except Exception as exc:
            logger.exception("Import job %s failed", job_id)
            db.rollback()
            job = db.get(ImportJob, job_id)
            job.status = "failed"
            job.error_message = str(exc)

        db.add(job)
        db.commit()
    finally:
        db.close()
        json_path.unlink(missing_ok=True)
