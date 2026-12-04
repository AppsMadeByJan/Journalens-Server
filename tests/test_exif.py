from datetime import timezone
from pathlib import Path

import piexif
import pytest
from PIL import Image

from app.services.exif import extract_photo_metadata


def _make_exif_bytes(*, date: str | None = None, lat: float | None = None, lon: float | None = None) -> bytes:
    exif_ifd = {}
    if date:
        exif_ifd[piexif.ExifIFD.DateTimeOriginal] = date

    gps_ifd = {}
    if lat is not None and lon is not None:
        def dms(value: float):
            deg = int(value)
            m_float = (value - deg) * 60
            minute = int(m_float)
            sec = round((m_float - minute) * 60 * 100)
            return ((deg, 1), (minute, 1), (sec, 100))

        gps_ifd = {
            piexif.GPSIFD.GPSLatitudeRef: "N" if lat >= 0 else "S",
            piexif.GPSIFD.GPSLatitude: dms(abs(lat)),
            piexif.GPSIFD.GPSLongitudeRef: "E" if lon >= 0 else "W",
            piexif.GPSIFD.GPSLongitude: dms(abs(lon)),
        }

    return piexif.dump({"0th": {}, "Exif": exif_ifd, "GPS": gps_ifd, "1st": {}, "thumbnail": None})


def _write_jpeg(path: Path, *, date: str | None = None, lat: float | None = None, lon: float | None = None,
                 size=(120, 80)) -> None:
    img = Image.new("RGB", size, color="red")
    kwargs = {}
    if date or (lat is not None):
        kwargs["exif"] = _make_exif_bytes(date=date, lat=lat, lon=lon)
    img.save(path, format="JPEG", **kwargs)


def test_extracts_date_and_gps_from_jpeg(tmp_path: Path):
    photo = tmp_path / "photo.jpg"
    _write_jpeg(photo, date="2024:05:01 12:00:00", lat=52.0907, lon=5.1213)

    meta = extract_photo_metadata(photo)

    assert meta.taken_at.strftime("%Y-%m-%d %H:%M:%S") == "2024-05-01 12:00:00"
    assert meta.latitude == pytest.approx(52.0907, abs=1e-3)
    assert meta.longitude == pytest.approx(5.1213, abs=1e-3)
    assert meta.width == 120
    assert meta.height == 80
    assert meta.missing_date is False
    assert meta.missing_location is False


def test_taken_at_is_localized_not_left_naive(tmp_path: Path):
    """Regression test: EXIF DateTimeOriginal is the camera's local
    wall-clock time with no timezone attached. Leaving it naive made
    UTCDateTime (see app/db.py) treat it as if it were already UTC, which
    showed photo-dated entries 1-2 hours later than they were actually
    taken. It must come back tz-aware, localized to default_timezone, so
    it converts to the correct UTC instant on save."""
    photo = tmp_path / "photo.jpg"
    _write_jpeg(photo, date="2024:07:15 14:30:00")  # CEST (UTC+2) in July

    meta = extract_photo_metadata(photo)

    assert meta.taken_at.tzinfo is not None
    as_utc = meta.taken_at.astimezone(timezone.utc)
    assert (as_utc.hour, as_utc.minute) == (12, 30)  # 14:30 CEST == 12:30 UTC


def test_southern_western_hemisphere_signs_are_negative(tmp_path: Path):
    photo = tmp_path / "photo.jpg"
    _write_jpeg(photo, date="2024:01:01 00:00:00", lat=-33.87, lon=-70.65)  # Santiago

    meta = extract_photo_metadata(photo)

    assert meta.latitude < 0
    assert meta.longitude < 0


def test_missing_exif_reports_missing_flags_without_crashing(tmp_path: Path):
    photo = tmp_path / "no-exif.jpg"
    _write_jpeg(photo)  # no exif kwarg at all

    meta = extract_photo_metadata(photo)

    assert meta.taken_at is None
    assert meta.latitude is None
    assert meta.longitude is None
    assert meta.missing_date is True
    assert meta.missing_location is True
    # dimensions still come through even without EXIF
    assert meta.width == 120
    assert meta.height == 80


def test_date_present_but_gps_missing(tmp_path: Path):
    photo = tmp_path / "date-only.jpg"
    _write_jpeg(photo, date="2022:06:15 08:30:00")

    meta = extract_photo_metadata(photo)

    assert meta.missing_date is False
    assert meta.missing_location is True


def test_heic_photo_via_pillow_heif(tmp_path: Path):
    photo = tmp_path / "photo.heic"
    img = Image.new("RGB", (64, 48), color="blue")
    exif_bytes = _make_exif_bytes(date="2023:05:01 10:00:00", lat=52.37, lon=4.90)
    img.save(photo, format="HEIF", quality=50, exif=exif_bytes)

    meta = extract_photo_metadata(photo)

    assert meta.taken_at.strftime("%Y-%m-%d") == "2023-05-01"
    assert meta.latitude == pytest.approx(52.37, abs=1e-2)
    assert meta.longitude == pytest.approx(4.90, abs=1e-2)
    assert meta.width == 64
    assert meta.height == 48


def test_corrupt_file_does_not_raise(tmp_path: Path):
    bogus = tmp_path / "not-a-photo.jpg"
    bogus.write_bytes(b"this is not image data at all")

    meta = extract_photo_metadata(bogus)

    assert meta.missing_date is True
    assert meta.missing_location is True
    assert meta.width is None
