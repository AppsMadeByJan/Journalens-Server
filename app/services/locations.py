"""
Turns a raw GPS point into a Location row, reusing an existing one nearby
instead of creating a near-duplicate every time someone journals from the
same spot. Photon's own resolution can still land on two *different* rows for
what is really one place (a park entrance vs. the café inside it, say) — that
gap is closed manually via merge_locations(), not automatically here.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Location
from app.services.geocoding import reverse_geocode

# ~0.0005 degrees is roughly 50m at these latitudes — close enough to be
# "the same spot" (repeat visits to Home, say) without swallowing genuinely
# distinct nearby addresses that the user might want to see as separate.
NEARBY_THRESHOLD_DEG = 0.0005


def find_nearby_location(db: Session, latitude: float, longitude: float) -> Location | None:
    stmt = select(Location).where(
        Location.merged_into_id.is_(None),
        Location.latitude.between(latitude - NEARBY_THRESHOLD_DEG, latitude + NEARBY_THRESHOLD_DEG),
        Location.longitude.between(longitude - NEARBY_THRESHOLD_DEG, longitude + NEARBY_THRESHOLD_DEG),
    )
    return db.scalars(stmt).first()


def get_or_create_location(db: Session, latitude: float, longitude: float) -> Location:
    existing = find_nearby_location(db, latitude, longitude)
    if existing is not None:
        return existing

    geocoded = reverse_geocode(latitude, longitude)
    location = Location(
        latitude=latitude,
        longitude=longitude,
        display_name=geocoded.display_name if geocoded else None,
        locality=geocoded.locality if geocoded else None,
        country=geocoded.country if geocoded else None,
        country_code=geocoded.country_code if geocoded else None,
        raw_geocode=geocoded.raw if geocoded else None,
    )
    db.add(location)
    db.commit()
    db.refresh(location)
    return location


def get_or_create_named_location(
    db: Session,
    latitude: float,
    longitude: float,
    name: str,
    country: str | None = None,
    country_code: str | None = None,
) -> Location:
    """For imports: the other app already named the place, so Photon isn't asked."""
    existing = find_nearby_location(db, latitude, longitude)
    if existing is not None:
        return existing

    location = Location(
        latitude=latitude, longitude=longitude, display_name=name, country=country, country_code=country_code
    )
    db.add(location)
    db.commit()
    db.refresh(location)
    return location


def location_alias_ids(db: Session, canonical_id: int) -> set[int]:
    """Every location id that resolves (via merged_into_id, possibly through
    a chain) to `canonical_id` — including canonical_id itself. Used to
    filter entries/photos "at this location" so a merged-in alias's own
    entries still show up under the canonical place (see
    routers/entries.py's location_id filter and routers/photos.py's)."""
    rows = db.execute(select(Location.id, Location.merged_into_id)).all()
    children_of: dict[int, list[int]] = {}
    for loc_id, merged_into_id in rows:
        if merged_into_id is not None:
            children_of.setdefault(merged_into_id, []).append(loc_id)

    result = {canonical_id}
    frontier = [canonical_id]
    while frontier:
        current = frontier.pop()
        for child in children_of.get(current, []):
            if child not in result:
                result.add(child)
                frontier.append(child)
    return result


def merge_locations(db: Session, source: Location, target: Location) -> None:
    if source.id == target.id:
        raise ValueError("A location can't be merged with itself")
    # walk target's own chain to make sure we're not about to create a cycle
    cursor = target
    seen = {target.id}
    while cursor.merged_into is not None:
        cursor = cursor.merged_into
        if cursor.id in seen or cursor.id == source.id:
            raise ValueError("This merge would create a loop")
        seen.add(cursor.id)
    source.merged_into_id = target.id
    db.add(source)
    db.commit()
