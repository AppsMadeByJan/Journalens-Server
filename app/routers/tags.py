"""Read-only tag list — every hashtag in use, with how many entries carry it.
Tags themselves are created/removed implicitly when an entry's body changes
(see app/services/tags.py)."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import EntryTag, Tag
from app.schemas import TagOut

router = APIRouter(prefix="/api/tags", tags=["tags"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=list[TagOut])
def list_tags(db: Session = Depends(get_db)) -> list[TagOut]:
    rows = db.execute(
        select(Tag.name, func.count(EntryTag.entry_id))
        .join(EntryTag, EntryTag.tag_id == Tag.id, isouter=True)
        .group_by(Tag.id)
        .order_by(func.count(EntryTag.entry_id).desc(), Tag.name)
    ).all()
    return [TagOut(name=name, entry_count=count) for name, count in rows]
