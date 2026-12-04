"""Serves photo files (originals/web/thumbnails) from the media directory.

Deliberately NOT a bare StaticFiles mount: photos are personal data, so this
stays behind get_current_user like every other endpoint — a StaticFiles
mount is a raw ASGI app that FastAPI dependencies don't apply to."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.config import get_settings
from app.deps import get_current_user

router = APIRouter(prefix="/api/media", tags=["media"], dependencies=[Depends(get_current_user)])


@router.get("/{path:path}")
def get_media_file(path: str) -> FileResponse:
    settings = get_settings()
    media_root = settings.media_dir.resolve()
    target = (media_root / path).resolve()

    # Reject any path that escapes media_dir (e.g. "../../etc/passwd").
    if media_root not in target.parents and target != media_root:
        raise HTTPException(status_code=404, detail="Niet gevonden")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Niet gevonden")

    return FileResponse(target)
