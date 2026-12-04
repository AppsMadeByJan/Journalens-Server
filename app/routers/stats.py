"""'Vandaag'-widgets and "Op deze dag" — most of this is a thin wrapper
around the pure functions in app/periods.py, see that module for the actual
date logic and tests/test_periods.py for its test coverage. The
location-based widgets (top-locations, countries) live here instead because
they need the DB, not just dates."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.deps import get_current_user, get_db
from app.models import Entry, Journal, Location, resolve_location
from app.periods import compute_streaks, matches_on_this_day, years_ago
from app.schemas import (
    CountryStat,
    EntryOut,
    HeatmapDay,
    OnThisDayEntry,
    StatsSummary,
    StreakStats,
    TopLocation,
)

router = APIRouter(prefix="/api/stats", tags=["stats"], dependencies=[Depends(get_current_user)])


def _today(settings=None) -> date:
    settings = settings or get_settings()
    return datetime.now(ZoneInfo(settings.default_timezone)).date()


def _local_date(dt: datetime, tz: ZoneInfo) -> date:
    """entry_date always comes back UTC (see UTCDateTime) — every place that
    buckets entries by calendar day has to convert to the local timezone
    first, or anything written in the hour(s) either side of local midnight
    gets silently attributed to the wrong day."""
    return dt.astimezone(tz).date()


@router.get("/summary", response_model=StatsSummary)
def summary(db: Session = Depends(get_db)) -> StatsSummary:
    """Total entry count across every journal — the 3rd Vandaag stat card
    (iPad/desktop only, there's no room for it on iPhone)."""
    total = db.scalar(select(func.count()).select_from(Entry)) or 0
    starred = db.scalar(select(func.count()).select_from(Entry).where(Entry.starred.is_(True))) or 0
    return StatsSummary(total_entries=total, starred_entries=starred)


@router.get("/streaks", response_model=StreakStats)
def streaks(db: Session = Depends(get_db)) -> StreakStats:
    """Current + longest streak, counted across ALL journals — "did I journal
    today", not "did I journal in journal X"."""
    tz = ZoneInfo(get_settings().default_timezone)
    entry_dates = db.scalars(select(Entry.entry_date)).all()
    calendar_dates = {_local_date(d, tz) for d in entry_dates}
    info = compute_streaks(calendar_dates, today=_today())
    return StreakStats(current=info.current, longest=info.longest, current_streak_alive=info.current_streak_alive)


@router.get("/on-this-day", response_model=list[OnThisDayEntry])
def on_this_day(
    on_date: date | None = Query(default=None, alias="date"), db: Session = Depends(get_db)
) -> list[OnThisDayEntry]:
    """Defaults to real today, but Vandaag's date navigation can ask "on this
    day" relative to whichever date the user is currently browsing instead.
    Skips entries in a journal flagged excluded_from_on_this_day (a "Gedachten"
    journal you don't want memories surfaced from, say)."""
    tz = ZoneInfo(get_settings().default_timezone)
    anchor = on_date or _today()
    stmt = (
        select(Entry)
        .options(selectinload(Entry.photos), selectinload(Entry.location))
        .where(Entry.journal.has(Journal.excluded_from_on_this_day.is_(False)))
    )
    entries = db.scalars(stmt).unique().all()

    matches = [e for e in entries if matches_on_this_day(anchor, _local_date(e.entry_date, tz))]
    matches.sort(key=lambda e: e.entry_date, reverse=True)  # most recent year first

    return [
        OnThisDayEntry(years_ago=years_ago(anchor, _local_date(e.entry_date, tz)), entry=EntryOut.model_validate(e))
        for e in matches
    ]


@router.get("/heatmap", response_model=list[HeatmapDay])
def heatmap(days: int = Query(default=365, ge=1, le=1825), db: Session = Depends(get_db)) -> list[HeatmapDay]:
    """GitHub-style writing-activity heatmap, last `days` days ending today.

    Only returns days that actually have at least one entry — sparse on
    purpose, the frontend fills in the (usually many) zero-entry days itself
    rather than us shipping a mostly-zero JSON array over the wire.
    """
    tz = ZoneInfo(get_settings().default_timezone)
    end = _today()
    start = end - timedelta(days=days - 1)
    entry_dates = db.scalars(select(Entry.entry_date)).all()

    counts: dict[date, int] = {}
    for d in entry_dates:
        day = _local_date(d, tz)
        if start <= day <= end:
            counts[day] = counts.get(day, 0) + 1

    return [HeatmapDay(date=day, count=count) for day, count in sorted(counts.items())]


@router.get("/top-locations", response_model=list[TopLocation])
def top_locations(limit: int = Query(default=3, ge=1, le=20), db: Session = Depends(get_db)) -> list[TopLocation]:
    """Most-visited places, counted by canonical location (merged aliases
    count together) and skipping any location the settings page flagged
    excluded_from_stats (e.g. "Thuis", which would otherwise dominate)."""
    stmt = select(Entry).options(selectinload(Entry.location).selectinload(Location.merged_into))
    entries = db.scalars(stmt).unique().all()

    counts: dict[int, int] = {}
    canonical: dict[int, Location] = {}
    for entry in entries:
        loc = resolve_location(entry.location)
        if loc is None or loc.excluded_from_stats:
            continue
        counts[loc.id] = counts.get(loc.id, 0) + 1
        canonical[loc.id] = loc

    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [TopLocation(location=canonical[loc_id], entry_count=count) for loc_id, count in ranked]


@router.get("/countries", response_model=list[CountryStat])
def countries(db: Session = Depends(get_db)) -> list[CountryStat]:
    """Distinct countries visited (by resolved-location country_code), for the
    flags widget. Same excluded_from_stats rule as top-locations."""
    stmt = select(Entry).options(selectinload(Entry.location).selectinload(Location.merged_into))
    entries = db.scalars(stmt).unique().all()

    counts: dict[str, int] = {}
    names: dict[str, str | None] = {}
    for entry in entries:
        loc = resolve_location(entry.location)
        if loc is None or loc.excluded_from_stats or not loc.country_code:
            continue
        cc = loc.country_code.lower()
        counts[cc] = counts.get(cc, 0) + 1
        names[cc] = loc.country

    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return [CountryStat(country_code=cc, country=names[cc], entry_count=count) for cc, count in ranked]
