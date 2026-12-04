from datetime import datetime, timezone

from freezegun import freeze_time

from app.models import Entry, Location


def _add_entry(db_session, journal_id: int, entry_date: datetime, title="E", location=None) -> Entry:
    entry = Entry(
        journal_id=journal_id, title=title, body="", entry_date=entry_date, timezone="UTC", location=location
    )
    db_session.add(entry)
    db_session.commit()
    db_session.refresh(entry)
    return entry


def _add_location(db_session, **kwargs) -> Location:
    location = Location(latitude=52.0, longitude=5.0, **kwargs)
    db_session.add(location)
    db_session.commit()
    db_session.refresh(location)
    return location


def _login(bootstrapped_client):
    """Log in *inside* a freeze_time block — logging in at the real wall-clock
    time and then freezing to an unrelated date would make the session JWT's
    `iat` look like it's from the future, which PyJWT correctly rejects."""
    r = bootstrapped_client.post("/api/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert r.status_code == 200
    return bootstrapped_client


def test_streaks_empty_when_no_entries(authed_client):
    r = authed_client.get("/api/stats/streaks")
    assert r.status_code == 200
    assert r.json() == {"current": 0, "longest": 0, "current_streak_alive": False}


@freeze_time("2026-08-22 10:00:00")
def test_streaks_counts_across_journals(bootstrapped_client, db_session, photo_journal, text_journal):
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 20, tzinfo=timezone.utc))
    _add_entry(db_session, photo_journal.id, datetime(2026, 8, 21, tzinfo=timezone.utc))
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 22, tzinfo=timezone.utc))

    r = client.get("/api/stats/streaks")
    assert r.status_code == 200
    body = r.json()
    assert body["current"] == 3
    assert body["longest"] == 3
    assert body["current_streak_alive"] is True


@freeze_time("2026-08-22 10:00:00")
def test_on_this_day_returns_previous_years_most_recent_first(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2024, 8, 22, tzinfo=timezone.utc), title="Twee jaar geleden")
    _add_entry(db_session, text_journal.id, datetime(2020, 8, 22, tzinfo=timezone.utc), title="Zes jaar geleden")
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 21, tzinfo=timezone.utc), title="Geen match")

    r = client.get("/api/stats/on-this-day")
    assert r.status_code == 200
    body = r.json()
    assert [item["entry"]["title"] for item in body] == ["Twee jaar geleden", "Zes jaar geleden"]
    assert [item["years_ago"] for item in body] == [2, 6]


@freeze_time("2026-08-22 10:00:00")
def test_on_this_day_skips_journal_flagged_excluded(bootstrapped_client, db_session):
    from app.models import Journal

    included = Journal(name="Dagboek")
    excluded = Journal(name="Gedachten", excluded_from_on_this_day=True)
    db_session.add_all([included, excluded])
    db_session.commit()
    db_session.refresh(included)
    db_session.refresh(excluded)

    client = _login(bootstrapped_client)
    _add_entry(db_session, included.id, datetime(2024, 8, 22, tzinfo=timezone.utc), title="Zichtbaar")
    _add_entry(db_session, excluded.id, datetime(2024, 8, 22, tzinfo=timezone.utc), title="Verborgen")

    r = client.get("/api/stats/on-this-day")
    assert r.status_code == 200
    assert [item["entry"]["title"] for item in r.json()] == ["Zichtbaar"]


@freeze_time("2024-02-29 10:00:00")
def test_on_this_day_leap_day_matches_feb28_in_non_leap_years(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2023, 2, 28, tzinfo=timezone.utc), title="Vorig jaar")
    _add_entry(db_session, text_journal.id, datetime(2023, 3, 1, tzinfo=timezone.utc), title="Geen match")

    r = client.get("/api/stats/on-this-day")
    assert r.status_code == 200
    titles = [item["entry"]["title"] for item in r.json()]
    assert titles == ["Vorig jaar"]


@freeze_time("2026-08-22 10:00:00")
def test_on_this_day_accepts_explicit_date_for_vandaag_date_navigation(bootstrapped_client, db_session, text_journal):
    """Vandaag's date-navigation browses a different day than real 'today' —
    on-this-day needs to anchor to THAT date, not always datetime.now()."""
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2023, 3, 1, tzinfo=timezone.utc), title="Match op 1 maart")
    _add_entry(db_session, text_journal.id, datetime(2024, 8, 22, tzinfo=timezone.utc), title="Match op vandaag")

    r = client.get("/api/stats/on-this-day", params={"date": "2026-03-01"})
    assert r.status_code == 200
    titles = [item["entry"]["title"] for item in r.json()]
    assert titles == ["Match op 1 maart"]


def test_summary_counts_entries_across_journals(bootstrapped_client, db_session, photo_journal, text_journal):
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2026, 1, 1, tzinfo=timezone.utc))
    _add_entry(db_session, photo_journal.id, datetime(2026, 1, 2, tzinfo=timezone.utc))

    r = client.get("/api/stats/summary")
    assert r.status_code == 200
    assert r.json() == {"total_entries": 2, "starred_entries": 0}


@freeze_time("2026-08-22 10:00:00")
def test_heatmap_only_returns_days_with_entries_within_range(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 20, tzinfo=timezone.utc))
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 20, 15, tzinfo=timezone.utc))  # same day, 2nd entry
    _add_entry(db_session, text_journal.id, datetime(2020, 1, 1, tzinfo=timezone.utc))  # way outside a 1yr window

    r = client.get("/api/stats/heatmap", params={"days": 365})
    assert r.status_code == 200
    body = r.json()
    assert body == [{"date": "2026-08-20", "count": 2}]


def test_heatmap_buckets_by_local_day_not_utc_day(bootstrapped_client, db_session, text_journal):
    # Europe/Amsterdam (the default) is UTC+2 in August (CEST). 22:30 UTC on
    # the 20th is already 00:30 local on the 21st — bucketing by raw UTC
    # date would misattribute this to the wrong day.
    client = _login(bootstrapped_client)
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 20, 22, 30, tzinfo=timezone.utc))

    r = client.get("/api/stats/heatmap", params={"days": 365})
    assert r.status_code == 200
    assert r.json() == [{"date": "2026-08-21", "count": 1}]


@freeze_time("2026-08-21 10:00:00")
def test_streaks_count_local_day_not_utc_day(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    # Same near-midnight entry as above: locally the 21st, so today (the
    # 21st, frozen) plus this entry should read as a 1-day streak, not 0
    # (which raw-UTC bucketing — landing it on the 20th — would produce).
    _add_entry(db_session, text_journal.id, datetime(2026, 8, 20, 22, 30, tzinfo=timezone.utc))

    r = client.get("/api/stats/streaks")
    assert r.status_code == 200
    assert r.json()["current"] == 1


@freeze_time("2026-08-21 10:00:00")
def test_on_this_day_matches_local_day_not_utc_day(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    # A year-ago entry at 22:30 UTC on the 20th is locally the 21st —
    # must match "today" (the 21st, frozen), not miss by a day.
    _add_entry(db_session, text_journal.id, datetime(2025, 8, 20, 22, 30, tzinfo=timezone.utc), title="Vorig jaar")

    r = client.get("/api/stats/on-this-day")
    assert r.status_code == 200
    assert [item["entry"]["title"] for item in r.json()] == ["Vorig jaar"]


def test_top_locations_excludes_flagged_and_counts_merged_aliases_together(
    bootstrapped_client, db_session, text_journal
):
    client = _login(bootstrapped_client)
    home = _add_location(db_session, display_name="Thuis", excluded_from_stats=True)
    cafe = _add_location(db_session, display_name="Café")
    cafe_alias = _add_location(db_session, display_name="Café (ingang)", merged_into_id=cafe.id)

    _add_entry(db_session, text_journal.id, datetime(2026, 1, 1, tzinfo=timezone.utc), location=home)
    _add_entry(db_session, text_journal.id, datetime(2026, 1, 2, tzinfo=timezone.utc), location=cafe)
    _add_entry(db_session, text_journal.id, datetime(2026, 1, 3, tzinfo=timezone.utc), location=cafe_alias)

    r = client.get("/api/stats/top-locations")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1
    assert body[0]["location"]["display_name"] == "Café"
    assert body[0]["entry_count"] == 2


def test_countries_lists_distinct_country_codes_by_entry_count(bootstrapped_client, db_session, text_journal):
    client = _login(bootstrapped_client)
    nl = _add_location(db_session, country="Nederland", country_code="nl")
    be = _add_location(db_session, country="België", country_code="be")

    _add_entry(db_session, text_journal.id, datetime(2026, 1, 1, tzinfo=timezone.utc), location=nl)
    _add_entry(db_session, text_journal.id, datetime(2026, 1, 2, tzinfo=timezone.utc), location=nl)
    _add_entry(db_session, text_journal.id, datetime(2026, 1, 3, tzinfo=timezone.utc), location=be)

    r = client.get("/api/stats/countries")
    assert r.status_code == 200
    body = r.json()
    assert body == [
        {"country_code": "nl", "country": "Nederland", "entry_count": 2},
        {"country_code": "be", "country": "België", "entry_count": 1},
    ]
