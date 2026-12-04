"""Settings-page backend: naming addresses ("Thuis") and merging duplicate
resolves of the same real-world place — see app/services/locations.py."""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import Entry, Location, resolve_location
from app.schemas import LocationMergeRequest, LocationOut, LocationRenameRequest, LocationSearchResult
from app.services.geocoding import search_locations
from app.services.locations import location_alias_ids, merge_locations

router = APIRouter(prefix="/api/locations", tags=["locations"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=list[LocationOut])
def list_locations(include_merged: bool = False, db: Session = Depends(get_db)) -> list[LocationOut]:
    stmt = select(Location).order_by(Location.display_name)
    if not include_merged:
        stmt = stmt.where(Location.merged_into_id.is_(None))
    locations = list(db.scalars(stmt).all())

    # entry_count is merge-aware: a canonical location counts entries filed
    # under any of its merged aliases too.
    result: list[LocationOut] = []
    for loc in locations:
        alias_ids = location_alias_ids(db, loc.id) if loc.merged_into_id is None else {loc.id}
        count = db.scalar(select(func.count(Entry.id)).where(Entry.location_id.in_(alias_ids))) or 0
        out = LocationOut.model_validate(loc)
        out.entry_count = count
        result.append(out)
    return result


@router.get("/search", response_model=list[LocationSearchResult])
def search(q: str = Query(min_length=2)) -> list[LocationSearchResult]:
    """Forward geocoding — used both to fill in a photo's missing GPS by hand
    and to look up an address for the settings-page address book."""
    results = search_locations(q)
    return [
        LocationSearchResult(latitude=r.latitude, longitude=r.longitude, display_name=r.display_name,
                              locality=r.locality, country=r.country)
        for r in results
    ]


def _get_location_or_404(db: Session, location_id: int) -> Location:
    location = db.get(Location, location_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Locatie niet gevonden")
    return location


@router.get("/{location_id}", response_model=LocationOut)
def get_location(location_id: int, db: Session = Depends(get_db)) -> Location:
    """Resolves through the merge chain — the "meer op deze locatie" page
    should show the canonical place's info even when reached via an alias
    id (e.g. an entry that still points at a since-merged-in location)."""
    location = _get_location_or_404(db, location_id)
    return resolve_location(location)


@router.patch("/{location_id}", response_model=LocationOut)
def rename_location(location_id: int, body: LocationRenameRequest, db: Session = Depends(get_db)) -> Location:
    """Doubles as the "exclude from stats" toggle. Only fields the caller
    actually sent are applied — a stats-only PATCH shouldn't wipe custom_name
    (or vice versa), so this uses exclude_unset rather than overwriting both
    unconditionally."""
    location = _get_location_or_404(db, location_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(location, field, value)
    db.add(location)
    db.commit()
    db.refresh(location)
    return location


@router.post("/{location_id}/merge", response_model=LocationOut)
def merge(location_id: int, body: LocationMergeRequest, db: Session = Depends(get_db)) -> Location:
    source = _get_location_or_404(db, location_id)
    target = _get_location_or_404(db, body.into_id)
    try:
        merge_locations(db, source, target)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.refresh(source)
    return source


@router.post("/{location_id}/unmerge", response_model=LocationOut)
def unmerge(location_id: int, db: Session = Depends(get_db)) -> Location:
    location = _get_location_or_404(db, location_id)
    location.merged_into_id = None
    db.add(location)
    db.commit()
    db.refresh(location)
    return location
