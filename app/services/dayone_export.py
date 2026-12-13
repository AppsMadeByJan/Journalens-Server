"""Our data model -> a Day One-compatible JSON export: a zip with one .json file
per journal at the root + photos/<md5>.<ext>. The Journalens app imports that
format, so an export doubles as a backup.

Also offers a second, simpler "plain JSON" format for anyone who just wants
a readable backup/portability dump rather than a Day One-shaped re-import —
see build_plain_json_export(). It skips photo bytes entirely (base64-in-JSON
would balloon the file for no real benefit over the zip export above).
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import Entry, Journal


def _entries_query(journal_id: int | None):
    stmt = (
        select(Entry)
        .options(selectinload(Entry.photos), selectinload(Entry.location), selectinload(Entry.journal))
        .order_by(Entry.entry_date)
    )
    if journal_id is not None:
        stmt = stmt.where(Entry.journal_id == journal_id)
    return stmt


def _iso(dt) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-") or "export"


def _file_name(journal_name: str) -> str:
    return "".join("-" if c in '/\\:' else c for c in journal_name).strip(" .") or "Journal"


def _resolve_journal(db: Session, journal_id: int | None) -> Journal | None:
    if journal_id is None:
        return None
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError("journal not found")
    return journal


def build_dayone_export(db: Session, journal_id: int | None) -> tuple[bytes, str]:
    """Returns (zip_bytes, suggested_filename)."""
    settings = get_settings()
    journal = _resolve_journal(db, journal_id)
    entries = list(db.scalars(_entries_query(journal_id)).unique().all())

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        entry_dicts: list[dict] = []
        written_md5s: set[str] = set()

        for entry in entries:
            # Kept, so that every export of this entry carries the same id and
            # moving it back and forth never creates a second copy.
            if not entry.day_one_uuid:
                entry.day_one_uuid = uuid4().hex.upper()
            entry_dict: dict = {
                "uuid": entry.day_one_uuid,
                "creationDate": _iso(entry.entry_date),
                "timeZone": entry.timezone,
                "text": "\n\n".join(part for part in (entry.title, entry.body) if part),
                "starred": entry.starred,
                "isPinned": entry.is_pinned,
                "isAllDay": entry.is_all_day,
                # Ignored by Day One; lets the Journalens app keep title and
                # body exactly as they were.
                "journalensTitle": entry.title,
                "journalensBody": entry.body,
            }
            if entry.weather_icon is not None:
                entry_dict["weather"] = {
                    "weatherCode": entry.weather_icon,
                    "temperatureCelsius": entry.weather_temperature,
                }
            if entry.duration_seconds is not None:
                entry_dict["duration"] = entry.duration_seconds

            if entry.location is not None:
                loc = entry.location
                entry_dict["location"] = {
                    "latitude": loc.latitude,
                    "longitude": loc.longitude,
                    "placeName": loc.custom_name or loc.display_name,
                    "localityName": loc.locality,
                    "country": loc.country,
                }

            photo_dicts = []
            for photo in entry.photos:
                original_path = settings.media_dir / photo.storage_path
                if not original_path.exists():
                    continue  # original file missing on disk — skip rather than fail the whole export
                original_bytes = original_path.read_bytes()
                md5 = hashlib.md5(original_bytes).hexdigest()
                ext = (Path(photo.storage_path).suffix.lstrip(".") or "jpeg").lower()

                if md5 not in written_md5s:
                    zf.writestr(f"photos/{md5}.{ext}", original_bytes)
                    written_md5s.add(md5)

                photo_dict = {
                    "identifier": photo.day_one_identifier or md5[:8].upper(),
                    "md5": md5,
                    "type": ext,
                    "filename": photo.original_filename,
                    "orderInEntry": photo.sort_order,
                }
                if photo.taken_at is not None:
                    photo_dict["date"] = _iso(photo.taken_at)
                if photo.width is not None:
                    photo_dict["width"] = photo.width
                if photo.height is not None:
                    photo_dict["height"] = photo.height
                photo_dicts.append(photo_dict)

            if photo_dicts:
                entry_dict["photos"] = photo_dicts

            entry_dicts.append(entry_dict)

        # One JSON file per journal, named after it, like Day One itself does.
        per_journal: dict[int, list[dict]] = {}
        names: dict[int, str] = {}
        for entry, entry_dict in zip(entries, entry_dicts):
            per_journal.setdefault(entry.journal_id, []).append(entry_dict)
            names[entry.journal_id] = entry.journal.name
        used: set[str] = set()
        for key, dicts in per_journal.items() or [(0, [])]:
            base = _file_name(names.get(key, "Export"))
            name, number = base, 2
            while name.lower() in used:
                name, number = f"{base} {number}", number + 1
            used.add(name.lower())
            zf.writestr(
                f"{name}.json",
                json.dumps({"metadata": {"version": "1.0"}, "entries": dicts}, indent=2, ensure_ascii=False),
            )

    scope = _slug(journal.name) if journal is not None else "all-journals"
    db.commit()
    return buf.getvalue(), f"journalens-export-{scope}.zip"


def build_plain_json_export(db: Session, journal_id: int | None) -> tuple[bytes, str]:
    """A readable, self-contained backup: every entry's own fields plus its
    journal name and location, no Day One-specific reshaping. Photo files
    themselves aren't included (see module docstring) — original_filename
    and taken_at are, so a photo can still be matched up by hand if needed."""
    journal = _resolve_journal(db, journal_id)
    entries = list(db.scalars(_entries_query(journal_id)).unique().all())

    entry_dicts = []
    for entry in entries:
        entry_dicts.append(
            {
                "id": entry.id,
                "journal": entry.journal.name,
                "title": entry.title,
                "body": entry.body,
                "entry_date": _iso(entry.entry_date),
                "timezone": entry.timezone,
                "starred": entry.starred,
                "is_pinned": entry.is_pinned,
                "location": (
                    {
                        "latitude": entry.location.latitude,
                        "longitude": entry.location.longitude,
                        "label": entry.location.label,
                    }
                    if entry.location
                    else None
                ),
                "photos": [
                    {
                        "original_filename": photo.original_filename,
                        "taken_at": _iso(photo.taken_at) if photo.taken_at else None,
                    }
                    for photo in entry.photos
                ],
            }
        )

    scope = _slug(journal.name) if journal is not None else "all-journals"
    payload = json.dumps({"entries": entry_dicts}, indent=2, ensure_ascii=False).encode("utf-8")
    return payload, f"journalens-export-{scope}.json"
