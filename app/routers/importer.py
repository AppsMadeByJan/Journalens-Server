"""What the app needs to import: the export itself is read on the device and the
entries arrive through POST /api/entries."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import Entry

router = APIRouter(prefix="/api/import", tags=["import"], dependencies=[Depends(get_current_user)])


@router.get("/ids", response_model=list[str])
def list_import_ids(db: Session = Depends(get_db)) -> list[str]:
    """What's already imported, so the app can skip it."""
    return list(db.scalars(select(Entry.day_one_uuid).where(Entry.day_one_uuid.is_not(None))).all())
