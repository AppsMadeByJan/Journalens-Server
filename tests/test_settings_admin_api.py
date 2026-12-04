from datetime import datetime, timezone

from app.models import Entry, EntrySource, Journal, Location, Photo, User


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


def test_fix_imported_data_unescapes_text_and_backfills_country_code(authed_client, db_session, text_journal):
    imported = Entry(
        journal_id=text_journal.id,
        title="Koffie, ta\\.\\.\\.",
        body="Cafe De\\-Hoek",
        entry_date=datetime.now(timezone.utc),
        timezone="UTC",
        source=EntrySource.IMPORT,
    )
    manual = Entry(
        journal_id=text_journal.id,
        title=r"Ik typte hier zelf een \* ster",
        body="",
        entry_date=datetime.now(timezone.utc),
        timezone="UTC",
        source=EntrySource.MANUAL,
    )
    thailand = Location(latitude=13.75, longitude=100.5, country="Thailand", country_code=None)
    already_set = Location(latitude=1.0, longitude=1.0, country="België", country_code="be")
    db_session.add_all([imported, manual, thailand, already_set])
    db_session.commit()

    r = authed_client.post("/api/settings/fix-imported-data")
    assert r.status_code == 200
    assert r.json() == {"fixed_entries": 1, "fixed_locations": 1}

    db_session.refresh(imported)
    db_session.refresh(manual)
    db_session.refresh(thailand)
    db_session.refresh(already_set)

    assert imported.title == "Koffie, ta..."
    assert imported.body == "Cafe De-Hoek"
    assert manual.title == r"Ik typte hier zelf een \* ster"  # manual entries are never touched
    assert thailand.country_code == "th"
    assert already_set.country_code == "be"  # already had one, left alone

    # safe to re-run: nothing left to fix the second time
    r = authed_client.post("/api/settings/fix-imported-data")
    assert r.json() == {"fixed_entries": 0, "fixed_locations": 0}


def test_fix_photo_timezone_requires_confirm_true(authed_client):
    r = authed_client.post("/api/settings/fix-photo-timezone", json={"confirm": False})
    assert r.status_code == 400

    r = authed_client.post("/api/settings/fix-photo-timezone", json={})
    assert r.status_code == 400


def test_fix_photo_timezone_relocalizes_photo_and_matching_entry_date(authed_client, db_session, photo_journal):
    """The bug: EXIF gave a naive local wall-clock reading (14:30 CEST) that
    got stored as if it were already UTC. The fix re-interprets those same
    digits as Europe/Amsterdam and converts to the true UTC instant
    (12:30 UTC that day)."""
    wrong = datetime(2024, 7, 15, 14, 30, tzinfo=timezone.utc)
    entry = Entry(
        journal_id=photo_journal.id, title="Zomerdag", body="",
        entry_date=wrong, timezone="UTC", source=EntrySource.MANUAL,
    )
    db_session.add(entry)
    db_session.flush()
    photo = Photo(
        entry_id=entry.id, original_filename="a.jpg", storage_path="o/a.jpg",
        web_path="w/a.jpg", thumbnail_path="t/a.jpg", mime_type="image/jpeg",
        taken_at=wrong, exif_missing_date=False, sort_order=0,
        created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),  # before the fix shipped
    )
    db_session.add(photo)
    db_session.commit()

    r = authed_client.post("/api/settings/fix-photo-timezone", json={"confirm": True})
    assert r.status_code == 200
    assert r.json() == {"fixed_photos": 1, "fixed_entries": 1}

    db_session.refresh(entry)
    db_session.refresh(photo)
    expected = datetime(2024, 7, 15, 12, 30, tzinfo=timezone.utc)
    assert photo.taken_at == expected
    assert entry.entry_date == expected


def test_fix_photo_timezone_leaves_hand_edited_entry_date_alone(authed_client, db_session, photo_journal):
    """Only the photo's own taken_at is corrected if entry_date no longer
    matches it — that means the user changed the entry's date by hand at
    some point after creation, and this must never override that."""
    wrong = datetime(2024, 7, 15, 14, 30, tzinfo=timezone.utc)
    hand_edited = datetime(2024, 8, 1, 9, 0, tzinfo=timezone.utc)
    entry = Entry(
        journal_id=photo_journal.id, title="Aangepast", body="",
        entry_date=hand_edited, timezone="UTC", source=EntrySource.MANUAL,
    )
    db_session.add(entry)
    db_session.flush()
    photo = Photo(
        entry_id=entry.id, original_filename="a.jpg", storage_path="o/a.jpg",
        web_path="w/a.jpg", thumbnail_path="t/a.jpg", mime_type="image/jpeg",
        taken_at=wrong, exif_missing_date=False, sort_order=0,
        created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),  # before the fix shipped
    )
    db_session.add(photo)
    db_session.commit()

    r = authed_client.post("/api/settings/fix-photo-timezone", json={"confirm": True})
    assert r.json() == {"fixed_photos": 1, "fixed_entries": 0}

    db_session.refresh(entry)
    assert entry.entry_date == hand_edited  # untouched


def test_fix_photo_timezone_skips_imported_entries(authed_client, db_session, photo_journal):
    """A Day One-imported photo's date usually comes from the export's own
    tz-aware JSON field (never buggy) — there's no reliable way to tell
    that case apart from the rare EXIF-fallback one after the fact, so
    imported entries are deliberately left alone entirely."""
    wrong = datetime(2024, 7, 15, 14, 30, tzinfo=timezone.utc)
    entry = Entry(
        journal_id=photo_journal.id, title="Import", body="",
        entry_date=wrong, timezone="UTC", source=EntrySource.IMPORT,
    )
    db_session.add(entry)
    db_session.flush()
    photo = Photo(
        entry_id=entry.id, original_filename="a.jpg", storage_path="o/a.jpg",
        web_path="w/a.jpg", thumbnail_path="t/a.jpg", mime_type="image/jpeg",
        taken_at=wrong, exif_missing_date=False, sort_order=0,
        created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),  # before the fix shipped
    )
    db_session.add(photo)
    db_session.commit()

    r = authed_client.post("/api/settings/fix-photo-timezone", json={"confirm": True})
    assert r.json() == {"fixed_photos": 0, "fixed_entries": 0}

    db_session.refresh(entry)
    db_session.refresh(photo)
    assert entry.entry_date == wrong
    assert photo.taken_at == wrong


def test_fix_photo_timezone_leaves_photos_created_after_the_fix_shipped_alone(
    authed_client, db_session, photo_journal
):
    """A photo *created* after the exif.py fix shipped already has a
    correctly-localized taken_at — this must never touch it, even though
    its stored value looks exactly as "shiftable" as a genuinely broken
    one (both are just some UTC-labeled instant)."""
    from app.routers.settings_admin import _TIMEZONE_BUG_FIXED_AT

    already_correct = datetime(2024, 7, 15, 12, 30, tzinfo=timezone.utc)
    entry = Entry(
        journal_id=photo_journal.id, title="Na de fix", body="",
        entry_date=already_correct, timezone="UTC", source=EntrySource.MANUAL,
    )
    db_session.add(entry)
    db_session.flush()
    photo = Photo(
        entry_id=entry.id, original_filename="a.jpg", storage_path="o/a.jpg",
        web_path="w/a.jpg", thumbnail_path="t/a.jpg", mime_type="image/jpeg",
        taken_at=already_correct, exif_missing_date=False, sort_order=0,
        created_at=_TIMEZONE_BUG_FIXED_AT,  # not "< cutoff" — created at/after it
    )
    db_session.add(photo)
    db_session.commit()

    r = authed_client.post("/api/settings/fix-photo-timezone", json={"confirm": True})
    assert r.json() == {"fixed_photos": 0, "fixed_entries": 0}

    db_session.refresh(entry)
    db_session.refresh(photo)
    assert entry.entry_date == already_correct
    assert photo.taken_at == already_correct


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


def test_regenerate_thumbnails_rewrites_files_at_the_new_width(authed_client, db_session, photo_journal):
    from PIL import Image

    from app.config import get_settings
    from app.models import Photo
    from tests.factories import make_jpeg_bytes

    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Groot", "body": ""},
        files=[("photos", ("big.jpg", make_jpeg_bytes(size=(2000, 1500)), "image/jpeg"))],
    )
    assert r.status_code == 201
    photo_id = r.json()["entry"]["photos"][0]["id"]
    photo = db_session.get(Photo, photo_id)
    thumbnail_path = get_settings().media_dir / photo.thumbnail_path

    with Image.open(thumbnail_path) as img:
        assert img.width == 800  # already correct — a fresh upload uses THUMBNAIL_WIDTH directly

    # Simulate a pre-upgrade thumbnail sitting on disk at the old width.
    with Image.open(thumbnail_path) as img:
        img.resize((400, round(img.height * 400 / img.width))).save(thumbnail_path, format="JPEG")
    with Image.open(thumbnail_path) as img:
        assert img.width == 400

    r = authed_client.post("/api/settings/regenerate-thumbnails")
    assert r.status_code == 202
    assert r.json() == {"queued": 1}

    with Image.open(thumbnail_path) as img:
        assert img.width == 800  # regenerated from the still-intact original


def test_regenerate_thumbnails_reports_zero_queued_when_no_photos(authed_client):
    r = authed_client.post("/api/settings/regenerate-thumbnails")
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
