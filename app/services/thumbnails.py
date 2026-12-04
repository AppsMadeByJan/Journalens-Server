"""
Turns an uploaded photo (JPEG/HEIC/PNG/...) into the three files a Photo row
points at: the original as uploaded, a browser-displayable JPEG (HEIC doesn't
render in Safari/Chrome directly), and a thumbnail for the "alle foto's"
grid, entry-card mosaics, and "Op deze dag" cards — so those overviews never
have to load full originals.
"""
from __future__ import annotations

import io
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pillow_heif
from PIL import Image, ImageOps

from app.config import get_settings

pillow_heif.register_heif_opener()

# 400px looked visibly soft stretched across the wide grid tiles an iPad's
# larger, higher-density screen gives a thumbnail — 800px covers a 2x
# (Retina) tile up to ~400 logical px wide, which comfortably covers the
# grid/mosaic layouts this feeds today.
THUMBNAIL_WIDTH = 800
WEB_JPEG_QUALITY = 88
THUMBNAIL_JPEG_QUALITY = 80

_EXTRA_MIME_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class StoredImage:
    storage_path: str    # relative to media/, the original file untouched
    web_path: str         # relative to media/, browser-displayable JPEG
    thumbnail_path: str   # relative to media/, 400px-wide JPEG
    width: int             # of the original
    height: int
    mime_type: str         # of the original


def _guess_mime_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _resize_to_width(img: Image.Image, target_width: int) -> Image.Image:
    """Exactly `target_width` px wide,
    height following the aspect ratio. Never upscales a smaller original."""
    if img.width <= target_width:
        return img.copy()
    ratio = target_width / img.width
    target_height = max(1, round(img.height * ratio))
    return img.resize((target_width, target_height), Image.LANCZOS)


def store_photo(original_bytes: bytes, original_filename: str, journal_id: int) -> StoredImage:
    """journal_id organizes files on disk into originals/web/thumbnails/<journal_id>/ —
    purely a filesystem-browsing convenience (e.g. finding a journal's photos
    directly on disk outside the app); the DB rows store their own full
    relative path, so nothing else depends on this layout. Existing photos
    from before this per-journal split stay wherever they already are."""
    settings = get_settings()
    for base_dir in (settings.originals_dir, settings.web_dir, settings.thumbnails_dir):
        (base_dir / str(journal_id)).mkdir(parents=True, exist_ok=True)

    base_name = uuid4().hex
    ext = Path(original_filename).suffix or ".jpg"
    original_path = settings.originals_dir / str(journal_id) / f"{base_name}{ext}"
    original_path.write_bytes(original_bytes)

    with Image.open(original_path) as img:
        # Respect EXIF orientation — otherwise portrait phone photos with a
        # rotation tag come out sideways once the pixel data is re-encoded.
        img = ImageOps.exif_transpose(img)
        width, height = img.size
        rgb = img.convert("RGB") if img.mode not in ("RGB", "L") else img

        web_path = settings.web_dir / str(journal_id) / f"{base_name}.jpg"
        rgb.save(web_path, format="JPEG", quality=WEB_JPEG_QUALITY)

        thumbnail_path = settings.thumbnails_dir / str(journal_id) / f"{base_name}.jpg"
        _resize_to_width(rgb, THUMBNAIL_WIDTH).save(thumbnail_path, format="JPEG", quality=THUMBNAIL_JPEG_QUALITY)

    return StoredImage(
        storage_path=str(original_path.relative_to(settings.media_dir)),
        web_path=str(web_path.relative_to(settings.media_dir)),
        thumbnail_path=str(thumbnail_path.relative_to(settings.media_dir)),
        width=width,
        height=height,
        mime_type=_guess_mime_type(original_filename),
    )


def regenerate_thumbnail(original_relative_path: str, thumbnail_relative_path: str) -> None:
    """Re-derives one photo's thumbnail file from its still-intact original,
    overwriting whatever's already at thumbnail_relative_path in place — the
    DB row's thumbnail_path never changes, only the bytes on disk. Used to
    backfill existing photos after THUMBNAIL_WIDTH changes (see
    /settings/regenerate-thumbnails)."""
    settings = get_settings()
    original_path = settings.media_dir / original_relative_path
    thumbnail_path = settings.media_dir / thumbnail_relative_path

    with Image.open(original_path) as img:
        img = ImageOps.exif_transpose(img)
        rgb = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        _resize_to_width(rgb, THUMBNAIL_WIDTH).save(thumbnail_path, format="JPEG", quality=THUMBNAIL_JPEG_QUALITY)


AVATAR_SIZE = 256


def store_avatar(user_id: int, original_bytes: bytes) -> str:
    """Square-cropped, fixed-size JPEG, one per user — always the same
    filename so a re-upload just overwrites instead of piling up orphans.
    Returns the path relative to media/, for User.avatar_path."""
    settings = get_settings()
    settings.avatars_dir.mkdir(parents=True, exist_ok=True)

    with Image.open(io.BytesIO(original_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        rgb = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        square = ImageOps.fit(rgb, (AVATAR_SIZE, AVATAR_SIZE), Image.LANCZOS)

        avatar_path = settings.avatars_dir / f"{user_id}.jpg"
        square.save(avatar_path, format="JPEG", quality=THUMBNAIL_JPEG_QUALITY)

    return str(avatar_path.relative_to(settings.media_dir))


def delete_avatar(user_id: int) -> None:
    settings = get_settings()
    (settings.avatars_dir / f"{user_id}.jpg").unlink(missing_ok=True)
