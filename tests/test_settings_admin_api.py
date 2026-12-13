from datetime import datetime, timezone

from app.models import Entry, Journal, Location, User


def test_reset_requires_confirm_true(authed_client):
    r = authed_client.post("/api/settings/reset-database", json={"confirm": False})
    assert r.status_code == 400

    r = authed_client.post("/api/settings/reset-database", json={})
    assert r.status_code == 400


def test_reset_wipes_diary_data_but_keeps_the_user(authed_client, db_session, text_journal):
    db_session.add(Entry(journal_id=text_journal.id, title="X", body="", entry_date=datetime.now(timezone.utc), timezone="UTC"))
    db_session.add(Location(latitude=1.0, longitude=1.0, display_name="Ergens"))
    db_session.commit()

    r = authed_client.post("/api/settings/reset-database", json={"confirm": True})
    assert r.status_code == 204

    assert db_session.query(Journal).count() == 0
    assert db_session.query(Entry).count() == 0
    assert db_session.query(Location).count() == 0
    assert db_session.query(User).count() == 1  # login account survives a reset

    # the still-logged-in client keeps working after the reset
    r = authed_client.get("/api/auth/me")
    assert r.status_code == 200


def test_reset_clears_photo_files_nested_under_per_journal_subfolders(authed_client):
    from app.config import get_settings

    settings = get_settings()
    # store_photo() nests files under originals/web/thumbnails/<journal_id>/
    # — a plain iterdir()-of-files loop wouldn't touch anything inside those
    # subfolders (they're directories, not files) and would silently leave
    # every photo behind. rmtree-and-recreate is what actually clears them.
    nested = settings.originals_dir / "3"
    nested.mkdir(parents=True)
    (nested / "photo.jpg").write_bytes(b"fake")

    r = authed_client.post("/api/settings/reset-database", json={"confirm": True})
    assert r.status_code == 204

    assert not (nested / "photo.jpg").exists()
    assert settings.originals_dir.exists()  # recreated, just empty


def test_vacuum_succeeds_and_database_stays_usable(authed_client, db_session, text_journal):
    db_session.add(Entry(journal_id=text_journal.id, title="X", body="", entry_date=datetime.now(timezone.utc), timezone="UTC"))
    db_session.commit()

    r = authed_client.post("/api/settings/vacuum")
    assert r.status_code == 204

    # the ORM session (and the app in general) still works after VACUUM ran
    # on its own dedicated connection
    assert db_session.query(Entry).count() == 1
    assert authed_client.get("/api/auth/me").status_code == 200


def test_backfill_weather_fetches_for_located_entries_missing_it(authed_client, db_session, text_journal, respx_mock):
    import httpx
    from app.services.weather import ARCHIVE_URL

    respx_mock.get(ARCHIVE_URL).mock(
        return_value=httpx.Response(200, json={"daily": {"weathercode": [3], "temperature_2m_mean": [9.5]}})
    )
    located = Location(latitude=52.0, longitude=5.0, display_name="Ergens")
    db_session.add(located)
    db_session.commit()
    db_session.refresh(located)

    with_location = Entry(
        journal_id=text_journal.id, title="Met locatie", body="",
        entry_date=datetime.now(timezone.utc), timezone="UTC", location=located,
    )
    without_location = Entry(
        journal_id=text_journal.id, title="Zonder locatie", body="",
        entry_date=datetime.now(timezone.utc), timezone="UTC",
    )
    db_session.add_all([with_location, without_location])
    db_session.commit()

    r = authed_client.post("/api/settings/backfill-weather")
    assert r.status_code == 202
    assert r.json() == {"queued": 1}

    db_session.refresh(with_location)
    db_session.refresh(without_location)
    assert with_location.weather_icon == "cloud"
    assert with_location.weather_temperature == 9.5
    assert without_location.weather_code is None


def test_backfill_weather_reports_zero_queued_when_nothing_missing(authed_client, db_session, text_journal):
    db_session.add(Entry(journal_id=text_journal.id, title="X", body="", entry_date=datetime.now(timezone.utc), timezone="UTC"))
    db_session.commit()

    r = authed_client.post("/api/settings/backfill-weather")
    assert r.status_code == 202
    assert r.json() == {"queued": 0}


def test_reset_clears_merged_locations_without_fk_errors(authed_client, db_session):
    a = Location(latitude=1.0, longitude=1.0, display_name="A")
    db_session.add(a)
    db_session.commit()
    db_session.refresh(a)
    b = Location(latitude=1.1, longitude=1.1, display_name="B", merged_into_id=a.id)
    db_session.add(b)
    db_session.commit()

    r = authed_client.post("/api/settings/reset-database", json={"confirm": True})
    assert r.status_code == 204
    assert db_session.query(Location).count() == 0
