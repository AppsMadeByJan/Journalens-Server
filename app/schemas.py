"""Pydantic request/response schemas, grouped by router. Grows alongside the
API — see app/routers/ for what's wired up so far."""
# Aliased: a `date: date` field annotation below (matching the frontend's
# `date` JSON key) shadows this import in a way pyflakes mis-flags as unused —
# the alias sidesteps that false positive rather than leaving it undiagnosed.
from datetime import date as _date
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models import EntryType


# --- auth ---------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


class UserOut(BaseModel):
    id: int
    username: str
    avatar_path: str | None

    model_config = {"from_attributes": True}


# --- journals -------------------------------------------------------------


class JournalCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    color: str = Field(default="#007AFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    icon: str | None = None
    entry_type: EntryType = EntryType.PHOTO
    sort_order: int = 0


class JournalUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    icon: str | None = None
    entry_type: EntryType | None = None
    sort_order: int | None = None
    excluded_from_on_this_day: bool | None = None


class JournalOut(BaseModel):
    id: int
    name: str
    description: str | None
    color: str
    icon: str | None
    entry_type: EntryType
    sort_order: int
    excluded_from_on_this_day: bool
    entry_count: int = 0

    model_config = {"from_attributes": True}


# --- locations --------------------------------------------------------------


class LocationOut(BaseModel):
    id: int
    latitude: float
    longitude: float
    display_name: str | None
    custom_name: str | None
    locality: str | None
    country: str | None
    country_code: str | None
    merged_into_id: int | None
    excluded_from_stats: bool
    label: str
    entry_count: int = 0

    model_config = {"from_attributes": True}


class LocationRenameRequest(BaseModel):
    custom_name: str | None = Field(default=None, max_length=120)
    # None = leave unchanged (the rename endpoint doubles as the "exclude from
    # stats" toggle so the settings page can PATCH either independently).
    excluded_from_stats: bool | None = None


class LocationMergeRequest(BaseModel):
    into_id: int


class LocationSearchResult(BaseModel):
    latitude: float
    longitude: float
    display_name: str
    locality: str | None
    country: str | None


class ManualLocationRequest(BaseModel):
    """Either coordinates (resolved via Photon) or an existing location id."""

    latitude: float | None = None
    longitude: float | None = None
    location_id: int | None = None


# --- photos -----------------------------------------------------------------


class PhotoOut(BaseModel):
    id: int
    web_path: str
    thumbnail_path: str
    width: int | None
    height: int | None
    taken_at: datetime | None
    latitude: float | None
    longitude: float | None
    exif_missing_date: bool
    exif_missing_location: bool
    sort_order: int

    model_config = {"from_attributes": True}


# --- entries ------------------------------------------------------------------


class EntryOut(BaseModel):
    id: int
    journal_id: int
    title: str
    body: str
    entry_date: datetime
    timezone: str
    is_all_day: bool
    starred: bool
    is_pinned: bool
    location_id: int | None
    location_was_manual: bool
    location: LocationOut | None
    photos: list[PhotoOut]
    weather_icon: str | None
    weather_temperature: float | None
    tags: list[str] = []

    model_config = {"from_attributes": True}

    @field_validator("tags", mode="before")
    @classmethod
    def _tag_names(cls, value):
        # ORM gives a list[Tag]; the API exposes plain sorted names.
        return sorted(t.name if hasattr(t, "name") else t for t in value or [])


class EntryUpdate(BaseModel):
    title: str | None = None
    body: str | None = None
    entry_date: datetime | None = None
    timezone: str | None = None
    starred: bool | None = None
    is_pinned: bool | None = None
    # Move the entry to another journal. Rejected if the target journal's
    # entry_type is incompatible with the entry's current photos.
    journal_id: int | None = None


class EntryCreateWarning(BaseModel):
    code: str  # "missing_date" | "missing_location"
    message: str


class EntryCreateResponse(BaseModel):
    entry: EntryOut
    warnings: list[EntryCreateWarning] = []


# --- stats / on this day -----------------------------------------------------


class StreakStats(BaseModel):
    current: int
    longest: int
    current_streak_alive: bool


class OnThisDayEntry(BaseModel):
    years_ago: int
    entry: EntryOut


class StatsSummary(BaseModel):
    total_entries: int
    starred_entries: int = 0


class HeatmapDay(BaseModel):
    date: _date
    count: int


class TopLocation(BaseModel):
    location: LocationOut
    entry_count: int


class CountryStat(BaseModel):
    country_code: str
    country: str | None
    entry_count: int


class TagOut(BaseModel):
    name: str
    entry_count: int


class PhotoGridItem(BaseModel):
    """One tile in the 'all photos' grid — no entry details, just enough for
    the thumbnail + date overlay."""

    id: int
    entry_id: int
    thumbnail_path: str
    display_date: datetime

    model_config = {"from_attributes": True}


# --- Day One import -----------------------------------------------------------


class MissingPhotoInfo(BaseModel):
    md5: str | None = None
    filename: str | None = None
    type: str | None = None  # the expected extension: photos/<md5>.<type>


class ImportWarning(BaseModel):
    type: str  # "missing_photos" | "skipped_media" | "failed"
    entry_id: int | None = None
    entry_title: str | None = None
    missing_photo_count: int | None = None
    missing_photos: list[MissingPhotoInfo] | None = None
    skipped_media_count: int | None = None
    error: str | None = None


class ImportJobOut(BaseModel):
    id: str
    journal_id: int
    source_filename: str
    status: str
    total_entries: int
    processed_entries: int
    failed_entries: int
    error_message: str | None
    warnings: list[ImportWarning] | None

    model_config = {"from_attributes": True}


class ResetDatabaseRequest(BaseModel):
    confirm: bool = False


class FixImportedDataResult(BaseModel):
    fixed_entries: int
    fixed_locations: int


class BackfillWeatherResult(BaseModel):
    queued: int


class FixPhotoTimezoneRequest(BaseModel):
    confirm: bool = False


class FixPhotoTimezoneResult(BaseModel):
    fixed_photos: int
    fixed_entries: int


class RegenerateThumbnailsResult(BaseModel):
    queued: int
