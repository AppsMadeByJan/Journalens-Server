"""
EXIF extraction for manually-uploaded photos (iPhone/Mac photo library —
these are real camera originals, unlike a Day One export's stripped copies,
see app/services/dayone_import.py for that separate case).

Strategy: Pillow (+ pillow-heif, so HEIC works) first — it's already a
dependency for thumbnailing, so trying it first avoids a second file read in
the common case. If it comes back empty, exifread gets a second try: its GPS
IFD parsing is occasionally more forgiving of real-world camera quirks than
Pillow's. Anything either library can't make sense of is treated as "missing",
never as a crash — the API surfaces it so the app can ask the user to fill
it in by hand.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import exifread
import pillow_heif
from PIL import Image

from app.config import get_settings

pillow_heif.register_heif_opener()

logger = logging.getLogger(__name__)

_EXIF_SUBIFD = 0x8769
_GPS_IFD = 0x8825
_DATETIME_ORIGINAL = 0x9003
_DATETIME_IFD0 = 0x0132
_GPS_LAT_REF, _GPS_LAT, _GPS_LON_REF, _GPS_LON = 1, 2, 3, 4


@dataclass(frozen=True)
class PhotoMetadata:
    width: int | None
    height: int | None
    taken_at: datetime | None
    latitude: float | None
    longitude: float | None

    @property
    def missing_date(self) -> bool:
        return self.taken_at is None

    @property
    def missing_location(self) -> bool:
        return self.latitude is None or self.longitude is None


def _parse_exif_datetime(value: object) -> datetime | None:
    """EXIF DateTimeOriginal carries no timezone — it's the camera's local
    wall-clock reading. Localize it to the app's configured timezone here
    (rather than leaving it naive) so UTCDateTime (see app/db.py) converts
    it to true UTC on save instead of silently treating it as UTC already —
    that mismatch was making photo-dated entries show up 1-2 hours later
    than they were actually taken."""
    if not value:
        return None
    try:
        naive = datetime.strptime(str(value).strip(), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return naive.replace(tzinfo=ZoneInfo(get_settings().default_timezone))


def _dms_to_decimal(dms: object, ref: object) -> float | None:
    try:
        deg, minutes, seconds = (float(x) for x in dms)  # type: ignore[misc]
    except (TypeError, ValueError):
        return None
    value = deg + minutes / 60 + seconds / 3600
    return -value if ref in ("S", "W") else value


def _extract_with_pillow(path: Path) -> tuple[datetime | None, float | None, float | None, int | None, int | None]:
    with Image.open(path) as img:
        width, height = img.size
        exif = img.getexif()

        taken_at = None
        sub_ifd = exif.get_ifd(_EXIF_SUBIFD)
        if _DATETIME_ORIGINAL in sub_ifd:
            taken_at = _parse_exif_datetime(sub_ifd[_DATETIME_ORIGINAL])
        if taken_at is None and _DATETIME_IFD0 in exif:
            taken_at = _parse_exif_datetime(exif[_DATETIME_IFD0])

        lat = lon = None
        gps_ifd = exif.get_ifd(_GPS_IFD)
        if _GPS_LAT in gps_ifd and _GPS_LON in gps_ifd:
            lat = _dms_to_decimal(gps_ifd[_GPS_LAT], gps_ifd.get(_GPS_LAT_REF, "N"))
            lon = _dms_to_decimal(gps_ifd[_GPS_LON], gps_ifd.get(_GPS_LON_REF, "E"))

        return taken_at, lat, lon, width, height


def _exifread_dms_to_decimal(tag, ref_tag) -> float | None:
    try:
        deg, minutes, seconds = (float(v.num) / float(v.den) for v in tag.values)
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        return None
    value = deg + minutes / 60 + seconds / 3600
    ref = str(ref_tag) if ref_tag is not None else "N"
    return -value if ref in ("S", "W") else value


def _extract_with_exifread(path: Path) -> tuple[datetime | None, float | None, float | None]:
    with open(path, "rb") as fh:
        tags = exifread.process_file(fh, details=False)

    taken_at = None
    for key in ("EXIF DateTimeOriginal", "Image DateTime"):
        if key in tags:
            taken_at = _parse_exif_datetime(str(tags[key]))
            if taken_at is not None:
                break

    lat = lon = None
    if "GPS GPSLatitude" in tags and "GPS GPSLongitude" in tags:
        lat = _exifread_dms_to_decimal(tags["GPS GPSLatitude"], tags.get("GPS GPSLatitudeRef"))
        lon = _exifread_dms_to_decimal(tags["GPS GPSLongitude"], tags.get("GPS GPSLongitudeRef"))

    return taken_at, lat, lon


def extract_photo_metadata(path: Path) -> PhotoMetadata:
    taken_at = lat = lon = width = height = None

    try:
        taken_at, lat, lon, width, height = _extract_with_pillow(path)
    except Exception:
        logger.warning("Pillow EXIF read failed for %s, falling back to exifread", path, exc_info=True)

    if taken_at is None or lat is None:
        try:
            fallback_date, fallback_lat, fallback_lon = _extract_with_exifread(path)
        except Exception:
            logger.warning("exifread fallback also failed for %s", path, exc_info=True)
            fallback_date = fallback_lat = fallback_lon = None
        taken_at = taken_at or fallback_date
        if lat is None and fallback_lat is not None:
            lat, lon = fallback_lat, fallback_lon

    return PhotoMetadata(width=width, height=height, taken_at=taken_at, latitude=lat, longitude=lon)
