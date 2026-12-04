"""The 'alle foto's' grid — flat, paginated, across every journal/entry. A
separate endpoint rather than flattening app/routers/entries.py's list
client-side, since that one caps at 200 entries and this app is explicitly
meant to hold thousands of imported Day One photos."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import Entry, Location, Photo, resolve_location
from app.schemas import PhotoGridItem
from app.services.locations import location_alias_ids

router = APIRouter(prefix="/api/photos", tags=["photos"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=list[PhotoGridItem])
def list_all_photos(
    journal_id: int | None = None,
    location_id: int | None = None,
    limit: int = Query(default=100, le=300),
    offset: int = 0,
    db: Session = Depends(get_db),
) -> list[PhotoGridItem]:
    # Sorted by the ENTRY's date, newest first — so every photo of an entry
    # stays together and the grid matches the journal's list order (a photo's
    # own EXIF `taken_at` can differ wildly from the entry it was filed under,
    # especially in Day One imports). `entry_id` then `sort_order` keep an
    # entry's own photos in their intended order; `Photo.id` is the final
    # deterministic tiebreaker for stable limit/offset paging.
    display_date = Entry.entry_date
    stmt = (
        select(Photo, display_date.label("display_date"))
        .join(Entry, Photo.entry_id == Entry.id)
        .order_by(Entry.entry_date.desc(), Entry.id.desc(), Photo.sort_order.asc(), Photo.id.asc())
        .limit(limit)
        .offset(offset)
    )
    if journal_id is not None:
        stmt = stmt.where(Entry.journal_id == journal_id)
    if location_id is not None:
        location = db.get(Location, location_id)
        if location is None:
            raise HTTPException(status_code=404, detail="Locatie niet gevonden")
        canonical = resolve_location(location)
        alias_ids = location_alias_ids(db, canonical.id)
        stmt = stmt.where(Entry.location_id.in_(alias_ids))
    rows = db.execute(stmt).all()
    return [
        PhotoGridItem(id=photo.id, entry_id=photo.entry_id, thumbnail_path=photo.thumbnail_path, display_date=display_date)
        for photo, display_date in rows
    ]
