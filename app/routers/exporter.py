"""Exports a journal (or everything) back out — the reverse of importer.py.
See app/services/dayone_export.py for the actual mapping."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.services.dayone_export import build_dayone_export, build_plain_json_export

router = APIRouter(prefix="/api/export", tags=["export"], dependencies=[Depends(get_current_user)])


@router.get("/dayone")
def export_dayone(journal_id: int | None = None, db: Session = Depends(get_db)) -> Response:
    """A zip in the same shape the Day One importer reads (one .json at the
    root + photos/<md5>.<ext>) — directly re-importable, here or elsewhere."""
    try:
        content, filename = build_dayone_export(db, journal_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Dagboek niet gevonden")
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/json")
def export_json(journal_id: int | None = None, db: Session = Depends(get_db)) -> Response:
    """A readable, self-contained backup dump — no photo files, see
    build_plain_json_export's docstring for why."""
    try:
        content, filename = build_plain_json_export(db, journal_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Dagboek niet gevonden")
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
