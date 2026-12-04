"""
Pure, dependency-free date logic: no DB, no FastAPI. Two things live here:

1. "On this day" anchor-date matching — given today's date, which past calendar
   dates count as "this day in a previous year". The only wrinkle is Feb 29:
   it doesn't exist in non-leap years, so we need an explicit rule for it.

2. Streak calculation — current + longest run of consecutive calendar days
   that have at least one entry, for the "Meer" streak widget.

Keeping these as small, pure functions (dates/sets in, dataclasses out) is what
makes them easy to unit test without touching the database — see
backend/tests/test_periods.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

ONE_DAY = timedelta(days=1)


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def period_key(d: date) -> str:
    """Daily period key (YYYY-MM-DD). One key per calendar day, used to group
    entries for streak calculation regardless of which journal they're in."""
    return d.isoformat()


# --- "Op deze dag" ---------------------------------------------------------


def anchor_date_for_year(today: date, year: int) -> date:
    """The calendar date in `year` that corresponds to `today`'s month/day.

    Special case: if today IS Feb 29 (only possible when today's own year is
    leap), a non-leap `year` has no Feb 29 — we anchor to Feb 28 rather than
    rolling forward into March. Every other month/day combination exists in
    every year, so no clamping is needed.
    """
    if today.month == 2 and today.day == 29:
        return date(year, 2, 29) if is_leap_year(year) else date(year, 2, 28)
    return date(year, today.month, today.day)


def matches_on_this_day(today: date, candidate: date) -> bool:
    """True if `candidate` is a previous year's occurrence of `today`.

    Same-year dates never match (that's just "today", not an old memory).
    """
    if candidate.year >= today.year:
        return False
    return candidate == anchor_date_for_year(today, candidate.year)


def years_ago(today: date, candidate: date) -> int:
    """How many years ago `candidate` was, assuming matches_on_this_day() is True."""
    return today.year - candidate.year


def filter_on_this_day(today: date, candidates: Iterable[date]) -> list[date]:
    """Convenience: keep only the dates that are an "on this day" match, sorted
    most-recent-year first (matches how the UI wants to list "1 jaar geleden"
    before "3 jaar geleden")."""
    matches = [c for c in candidates if matches_on_this_day(today, c)]
    return sorted(matches, key=lambda d: d.year, reverse=True)


# --- Streaks -----------------------------------------------------------------


@dataclass(frozen=True)
class StreakInfo:
    current: int
    longest: int
    current_streak_alive: bool  # False when current == 0 because today+yesterday are both empty


def compute_streaks(entry_dates: Iterable[date], today: date) -> StreakInfo:
    """
    entry_dates: every distinct calendar date that has at least one entry
                 (across all journals — a streak is "did I journal that day",
                 not per-journal).
    today:       the anchor "now" (injected, rather than date.today(), so this
                 stays a pure function for tests).

    Current streak counts backwards from `today`. If `today` itself has no
    entry yet, that alone shouldn't zero out a streak that's still "alive" —
    the day isn't over — so we also accept `today - 1 day` as a valid start.
    Any gap of more than one day breaks a run for both current and longest.
    """
    unique_dates = sorted(set(entry_dates))
    if not unique_dates:
        return StreakInfo(current=0, longest=0, current_streak_alive=False)

    date_set = set(unique_dates)

    # Longest run ever: walk the sorted dates once, O(n).
    longest = 1
    run = 1
    for prev, cur in zip(unique_dates, unique_dates[1:]):
        if cur - prev == ONE_DAY:
            run += 1
        elif cur == prev:  # defensive: duplicate dates shouldn't happen (it's a set) but stay safe
            continue
        else:
            run = 1
        longest = max(longest, run)

    # Current streak: start at today if present, else yesterday if present, else 0.
    if today in date_set:
        start = today
    elif (today - ONE_DAY) in date_set:
        start = today - ONE_DAY
    else:
        return StreakInfo(current=0, longest=longest, current_streak_alive=False)

    current = 0
    cursor = start
    while cursor in date_set:
        current += 1
        cursor -= ONE_DAY

    return StreakInfo(current=current, longest=max(longest, current), current_streak_alive=True)
