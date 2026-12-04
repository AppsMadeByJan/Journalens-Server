"""
SQLAlchemy data model.

Kept deliberately a bit wider than the v1 UI needs (tags, starred/pinned,
duration, notification settings) so later features don't
require reshaping tables that already hold real data. Every Day One field
that survives import round-trips into a column here, even if v1's UI doesn't
expose it yet.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Enum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime
from app.services.weather import weather_icon_for_code


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class EntryType(str, enum.Enum):
    PHOTO = "photo"
    TEXT_ONLY = "text-only"


class EntrySource(str, enum.Enum):
    MANUAL = "manual"
    IMPORT = "import"


class User(Base):
    """Single admin user today; kept as a real table (not a config value) so
    multi-user is a migration, not a rewrite."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_path: Mapped[str | None] = mapped_column(String(500), nullable=True)  # relative to media/avatars
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    push_subscriptions: Mapped[list["PushSubscription"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    notification_settings: Mapped["NotificationSettings | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class Journal(Base):
    """A 'dagboek': Dagboek (foto's), Recepten, Gedachten, ... each with its own
    accent color, description and entry_type driving which form the frontend shows."""

    __tablename__ = "journals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    color: Mapped[str] = mapped_column(String(7), default="#007AFF")  # hex accent, iOS blue default
    icon: Mapped[str | None] = mapped_column(String(100), nullable=True)  # filename under /import-icons
    entry_type: Mapped[EntryType] = mapped_column(Enum(EntryType), default=EntryType.PHOTO, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # A journal like "Gedachten" or an old test journal you don't want
    # surfacing memories from — opt its entries out of "op deze dag"
    # without hiding the journal itself.
    excluded_from_on_this_day: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now)

    entries: Mapped[list["Entry"]] = relationship(back_populates="journal", cascade="all, delete-orphan")


class Location(Base):
    """A resolved place. Two GPS points that Photon resolves slightly differently
    can be pointed at the same canonical Location via merged_into_id — see
    resolve_location() below and the /settings/locations endpoints."""

    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)

    # Photon's resolved label, kept as-is for reference/debugging.
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    locality: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)  # ISO 3166-1 alpha-2, for flag rendering
    raw_geocode: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # User-given friendly name, e.g. "Thuis" — shown instead of display_name when set.
    custom_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Opt a place out of the "Vandaag" top-locations widget (e.g. "Thuis" would
    # otherwise dominate it) without hiding it from the entry itself.
    excluded_from_stats: Mapped[bool] = mapped_column(Boolean, default=False)

    # Location-merging: when set, this row is an alias and lookups should follow
    # the chain to the canonical row (see resolve_location()).
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)
    merged_into: Mapped["Location | None"] = relationship(remote_side=[id])

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    @property
    def label(self) -> str:
        return self.custom_name or self.display_name or f"{self.latitude:.4f}, {self.longitude:.4f}"


def resolve_location(location: Location | None) -> Location | None:
    """Follow merged_into chain to the canonical Location. Guards against cycles
    defensively (merging is meant to be a DAG, but don't infinite-loop if one
    ever sneaks in)."""
    if location is None:
        return None
    seen: set[int] = set()
    current = location
    while current.merged_into is not None and current.id not in seen:
        seen.add(current.id)
        current = current.merged_into
    return current


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)


class EntryTag(Base):
    __tablename__ = "entry_tags"

    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)


class Entry(Base):
    """A single diary item: a title (first line), a body, zero-or-more photos
    (zero only allowed for text-only journals), a date/time + optional location."""

    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id", ondelete="CASCADE"), nullable=False)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")

    entry_date: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    is_all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)
    location_was_manual: Mapped[bool] = mapped_column(Boolean, default=False)  # user filled in a missing EXIF location

    starred: Mapped[bool] = mapped_column(Boolean, default=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)

    # Historical weather at entry_date/location — fetched once, lazily, and
    # cached here forever (a day's weather never changes); see
    # app/services/weather.py. Both null until a fetch succeeds, which only
    # happens for entries that have a location.
    weather_code: Mapped[int | None] = mapped_column(Integer, nullable=True)  # raw WMO code
    weather_temperature: Mapped[float | None] = mapped_column(Float, nullable=True)  # Celsius, daily mean

    source: Mapped[EntrySource] = mapped_column(Enum(EntrySource), default=EntrySource.MANUAL)
    day_one_uuid: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now)

    journal: Mapped["Journal"] = relationship(back_populates="entries")
    location: Mapped["Location | None"] = relationship()
    photos: Mapped[list["Photo"]] = relationship(
        back_populates="entry", cascade="all, delete-orphan", order_by="Photo.sort_order"
    )
    tags: Mapped[list["Tag"]] = relationship(secondary="entry_tags")

    @property
    def weather_icon(self) -> str | None:
        """One of the 8 icon names in /import-icons (clear, partly-cloudy,
        cloud, fog, drizzle, rain, snow, thunderstorm), or None if weather
        hasn't been fetched (or has no location to fetch it for)."""
        return weather_icon_for_code(self.weather_code)


class Photo(Base):
    """One photo in an entry's gallery/carousel. `taken_at`/lat/lon are the raw
    EXIF values of THIS photo; the entry's own entry_date/location are set from
    the first photo added (see services/exif.py) and can be overridden manually."""

    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), nullable=False)

    original_filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(500))     # original file, relative to media/originals
    web_path: Mapped[str] = mapped_column(String(500))         # browser-displayable JPEG/WebP, relative to media/web
    thumbnail_path: Mapped[str] = mapped_column(String(500))   # 400px wide, relative to media/thumbnails
    mime_type: Mapped[str] = mapped_column(String(100))
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)

    taken_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    exif_missing_date: Mapped[bool] = mapped_column(Boolean, default=False)
    exif_missing_location: Mapped[bool] = mapped_column(Boolean, default=False)

    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    # Day One import bookkeeping — MD5 is how DO matches JSON entries to zip files,
    # so we keep it for idempotent re-imports.
    day_one_identifier: Mapped[str | None] = mapped_column(String(64), nullable=True)
    day_one_md5: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    entry: Mapped["Entry"] = relationship(back_populates="photos")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    p256dh_key: Mapped[str] = mapped_column(String(255))
    auth_key: Mapped[str] = mapped_column(String(255))
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    user: Mapped["User"] = relationship(back_populates="push_subscriptions")


class NotificationSettings(Base):
    """Unused: the app schedules its own notifications. Kept so existing
    databases keep matching the migrations."""

    __tablename__ = "notification_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)

    on_this_day_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    on_this_day_time: Mapped[str] = mapped_column(String(5), default="09:00")  # "HH:MM"

    streak_reminder_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    streak_reminder_time: Mapped[str] = mapped_column(String(5), default="20:00")

    weekly_recap_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    weekly_recap_weekday: Mapped[int] = mapped_column(Integer, default=6)  # 0=Mon .. 6=Sun
    weekly_recap_time: Mapped[str] = mapped_column(String(5), default="18:00")

    monthly_recap_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    monthly_recap_day: Mapped[int] = mapped_column(Integer, default=1)  # 1-28, clamped to be month-safe
    monthly_recap_time: Mapped[str] = mapped_column(String(5), default="18:00")

    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Amsterdam")

    user: Mapped["User"] = relationship(back_populates="notification_settings")


class NotificationLog(Base):
    """Records a notification actually sent, so the future scheduler can stay
    idempotent (never send the same day's 'on this day' ping twice)."""

    __tablename__ = "notification_log"
    __table_args__ = (UniqueConstraint("user_id", "kind", "related_date", name="uq_notification_once_per_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40))  # "on_this_day" | "streak_reminder" | "weekly_recap" | "monthly_recap"
    related_date: Mapped[str] = mapped_column(String(10))  # ISO date the notification was computed for
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)


class ImportJob(Base):
    """Tracks a Day One import as a resumable background task: which entries/
    photos (by day_one_uuid / md5) have already landed, so a failed or re-run
    import never duplicates data."""

    __tablename__ = "import_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id"), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|done|failed
    total_entries: Mapped[int] = mapped_column(Integer, default=0)
    processed_entries: Mapped[int] = mapped_column(Integer, default=0)
    failed_entries: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Per-entry issues that didn't fail the whole job: a photo the export's
    # JSON references but that wasn't found (missing from the zip / not
    # pre-placed under import-data/photos/), or an entry whose import raised
    # partway through. Each item: {"type": "missing_photos"|"failed",
    # "entry_id"?, "entry_title", "missing_photo_count"?, "error"?}. Visible
    # in the import-history UI so this doesn't only live in server logs.
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now)
