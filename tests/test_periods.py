from datetime import date, timedelta

import pytest

from app.periods import (
    anchor_date_for_year,
    compute_streaks,
    filter_on_this_day,
    is_leap_year,
    matches_on_this_day,
    period_key,
    years_ago,
)


# --- period_key ---------------------------------------------------------


def test_period_key_is_iso_date():
    assert period_key(date(2026, 8, 22)) == "2026-08-22"
    assert period_key(date(2024, 2, 29)) == "2024-02-29"


# --- is_leap_year ---------------------------------------------------------


@pytest.mark.parametrize(
    "year,expected",
    [
        (2024, True),   # divisible by 4
        (2025, False),
        (1900, False),  # divisible by 100, not 400
        (2000, True),   # divisible by 400
        (2026, False),
    ],
)
def test_is_leap_year(year, expected):
    assert is_leap_year(year) is expected


# --- anchor_date_for_year / matches_on_this_day (the ankerdatum-gedrag) ----


def test_ordinary_date_anchors_to_same_month_day_every_year():
    today = date(2026, 8, 22)
    assert anchor_date_for_year(today, 2020) == date(2020, 8, 22)
    assert anchor_date_for_year(today, 1999) == date(1999, 8, 22)


def test_leap_day_anchors_to_feb_29_in_leap_years():
    today = date(2024, 2, 29)
    assert anchor_date_for_year(today, 2020) == date(2020, 2, 29)
    assert anchor_date_for_year(today, 2016) == date(2016, 2, 29)


def test_leap_day_anchors_to_feb_28_in_non_leap_years():
    today = date(2024, 2, 29)
    assert anchor_date_for_year(today, 2023) == date(2023, 2, 28)
    assert anchor_date_for_year(today, 2025) == date(2025, 2, 28)
    assert anchor_date_for_year(today, 1900) == date(1900, 2, 28)


def test_matches_on_this_day_normal_case():
    today = date(2026, 8, 22)
    assert matches_on_this_day(today, date(2022, 8, 22)) is True
    assert matches_on_this_day(today, date(2022, 8, 21)) is False
    assert matches_on_this_day(today, date(2022, 8, 23)) is False


def test_matches_on_this_day_excludes_same_year_and_future():
    today = date(2026, 8, 22)
    assert matches_on_this_day(today, date(2026, 8, 22)) is False  # today itself, not "years ago"
    assert matches_on_this_day(today, date(2027, 8, 22)) is False  # future


def test_matches_on_this_day_leap_day_today_matches_feb28_in_non_leap_years():
    today = date(2024, 2, 29)
    assert matches_on_this_day(today, date(2023, 2, 28)) is True
    assert matches_on_this_day(today, date(2023, 3, 1)) is False   # never rolls into March
    assert matches_on_this_day(today, date(2020, 2, 29)) is True   # leap year -> exact match


def test_matches_on_this_day_ordinary_feb28_does_not_pull_in_old_leap_days():
    """A regular Feb 28 should NOT surface Feb 29 entries from old leap years —
    only a literal Feb 29 "today" triggers the clamped lookup."""
    today = date(2026, 2, 28)
    assert matches_on_this_day(today, date(2024, 2, 29)) is False
    assert matches_on_this_day(today, date(2024, 2, 28)) is True


def test_years_ago():
    assert years_ago(date(2026, 8, 22), date(2022, 8, 22)) == 4
    assert years_ago(date(2026, 8, 22), date(2025, 8, 22)) == 1


def test_filter_on_this_day_sorts_most_recent_first():
    today = date(2026, 8, 22)
    candidates = [
        date(2019, 8, 22),
        date(2023, 8, 22),
        date(2021, 8, 22),
        date(2023, 8, 21),  # no match, must be dropped
        date(2026, 8, 22),  # today itself, must be dropped
    ]
    result = filter_on_this_day(today, candidates)
    assert result == [date(2023, 8, 22), date(2021, 8, 22), date(2019, 8, 22)]


# --- compute_streaks ---------------------------------------------------------


def test_streaks_empty_input():
    info = compute_streaks([], today=date(2026, 8, 22))
    assert info.current == 0
    assert info.longest == 0
    assert info.current_streak_alive is False


def test_streaks_single_entry_today():
    today = date(2026, 8, 22)
    info = compute_streaks([today], today=today)
    assert info.current == 1
    assert info.longest == 1
    assert info.current_streak_alive is True


def test_streaks_single_old_entry_gives_zero_current_but_keeps_longest():
    today = date(2026, 8, 22)
    info = compute_streaks([date(2026, 8, 1)], today=today)
    assert info.current == 0
    assert info.longest == 1
    assert info.current_streak_alive is False


def test_streaks_consecutive_run_up_to_today():
    today = date(2026, 8, 22)
    dates = [date(2026, 8, d) for d in range(18, 23)]  # 18,19,20,21,22 -> 5 days
    info = compute_streaks(dates, today=today)
    assert info.current == 5
    assert info.longest == 5


def test_streaks_today_not_yet_logged_but_yesterday_was_keeps_streak_alive():
    """If it's 23:50 and you haven't logged today yet, the streak shouldn't
    already read 0 — it counts from yesterday until the day is over."""
    today = date(2026, 8, 22)
    dates = [date(2026, 8, d) for d in range(18, 22)]  # up to and including the 21st
    info = compute_streaks(dates, today=today)
    assert info.current == 4
    assert info.current_streak_alive is True


def test_streaks_gap_breaks_current_but_longest_survives():
    today = date(2026, 8, 22)
    dates = [
        date(2026, 7, 1),
        date(2026, 7, 2),
        date(2026, 7, 3),
        date(2026, 7, 4),
        date(2026, 7, 5),
        date(2026, 7, 6),  # a 6-day streak in July, long since broken
        date(2026, 8, 22),  # single day, today
    ]
    info = compute_streaks(dates, today=today)
    assert info.current == 1
    assert info.longest == 6


def test_streaks_neither_today_nor_yesterday_present_is_zero_even_with_long_history():
    today = date(2026, 8, 22)
    dates = [date(2026, 8, d) for d in range(1, 15)]  # ends on the 14th, 8 days ago
    info = compute_streaks(dates, today=today)
    assert info.current == 0
    assert info.longest == 14
    assert info.current_streak_alive is False


def test_streaks_duplicate_dates_are_deduplicated():
    today = date(2026, 8, 22)
    dates = [today, today, today - timedelta(days=1)]
    info = compute_streaks(dates, today=today)
    assert info.current == 2
    assert info.longest == 2
