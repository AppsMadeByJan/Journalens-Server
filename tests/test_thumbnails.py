import io

import piexif
import pytest
from PIL import Image

from app.config import get_settings
from app.services.thumbnails import THUMBNAIL_WIDTH, store_photo


def _jpeg_bytes(size=(1200, 800), color="red", exif: bytes | None = None) -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif else {}
    img.save(buf, format="JPEG", **kwargs)
    return buf.getvalue()


def _heic_bytes(size=(64, 48), color="blue") -> bytes:
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="HEIF", quality=50)
    return buf.getvalue()


def test_store_photo_creates_original_web_and_thumbnail_files():
    settings = get_settings()
    result = store_photo(_jpeg_bytes(size=(600, 400)), "vakantie.jpg", journal_id=1)

    assert (settings.media_dir / result.storage_path).exists()
    assert (settings.media_dir / result.web_path).exists()
    assert (settings.media_dir / result.thumbnail_path).exists()
    assert result.width == 600
    assert result.height == 400
    assert result.mime_type == "image/jpeg"


def test_store_photo_nests_files_under_a_per_journal_subfolder():
    """Purely a filesystem-browsing convenience (see store_photo's
    docstring) — the DB row stores the full relative path either way, so
    this is the one place that convention is actually asserted."""
    settings = get_settings()
    result = store_photo(_jpeg_bytes(), "vakantie.jpg", journal_id=42)

    assert result.storage_path.startswith("originals/42/")
    assert result.web_path.startswith("web/42/")
    assert result.thumbnail_path.startswith("thumbnails/42/")


def test_thumbnail_is_exactly_400px_wide_for_larger_originals():
    settings = get_settings()
    result = store_photo(_jpeg_bytes(size=(1200, 800)), "big.jpg", journal_id=1)

    with Image.open(settings.media_dir / result.thumbnail_path) as thumb:
        assert thumb.width == THUMBNAIL_WIDTH
        assert thumb.height == round(800 * THUMBNAIL_WIDTH / 1200)


def test_thumbnail_is_not_upscaled_for_smaller_originals():
    settings = get_settings()
    result = store_photo(_jpeg_bytes(size=(100, 80)), "small.jpg", journal_id=1)

    with Image.open(settings.media_dir / result.thumbnail_path) as thumb:
        assert thumb.width == 100
        assert thumb.height == 80


def test_heic_original_gets_a_browser_displayable_jpeg_copy():
    settings = get_settings()
    result = store_photo(_heic_bytes(), "IMG_1234.heic", journal_id=1)

    assert result.mime_type == "image/heic"
    assert result.storage_path.endswith(".heic")
    assert result.web_path.endswith(".jpg")
    assert result.thumbnail_path.endswith(".jpg")
    # both derived files must be real, openable JPEGs
    with Image.open(settings.media_dir / result.web_path) as web_img:
        assert web_img.format == "JPEG"
    with Image.open(settings.media_dir / result.thumbnail_path) as thumb_img:
        assert thumb_img.format == "JPEG"


def test_exif_orientation_is_applied_before_resizing():
    """A landscape-stored JPEG with Orientation=6 ('rotate 90 CW to display')
    must come out portrait in the web/thumbnail copies, not sideways."""
    exif_bytes = piexif.dump(
        {"0th": {piexif.ImageIFD.Orientation: 6}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
    )
    settings = get_settings()
    result = store_photo(_jpeg_bytes(size=(100, 60), exif=exif_bytes), "rotated.jpg", journal_id=1)

    # stored dimensions reflect the corrected (post-rotation) orientation
    assert result.width == 60
    assert result.height == 100
    with Image.open(settings.media_dir / result.web_path) as web_img:
        assert web_img.size == (60, 100)
