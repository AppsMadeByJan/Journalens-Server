from tests.factories import make_jpeg_bytes


def _create_entry_with_photo(authed_client, journal_id, title, date=None):
    kwargs = {"lat": 1.0, "lon": 1.0}
    if date:
        kwargs["date"] = date
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(journal_id), "title": title, "body": ""},
        files=[("photos", (f"{title}.jpg", make_jpeg_bytes(**kwargs), "image/jpeg"))],
    )
    assert r.status_code == 201
    return r.json()["entry"]


def test_photos_grid_requires_auth(client):
    assert client.get("/api/photos").status_code == 401


def test_photos_grid_lists_across_journals_newest_first(authed_client, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )

    _create_entry_with_photo(authed_client, photo_journal.id, "Oud", date="2020:01:01 00:00:00")
    _create_entry_with_photo(authed_client, photo_journal.id, "Nieuw", date="2024:01:01 00:00:00")

    r = authed_client.get("/api/photos")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 2
    # EXIF has no timezone — these get localized to Europe/Amsterdam (CET,
    # UTC+1 in January) before converting to UTC, so local midnight becomes
    # 23:00 the previous UTC day (see app/services/exif.py).
    assert body[0]["display_date"].startswith("2023-12-31T23:00:00")
    assert body[1]["display_date"].startswith("2019-12-31T23:00:00")
    assert "id" in body[0] and "thumbnail_path" in body[0] and "entry_id" in body[0]


def test_photos_grid_sorts_by_entry_date_not_photo_exif(authed_client, text_journal, db_session):
    """A photo's own EXIF `taken_at` can differ wildly from the entry it's
    filed under (common in Day One imports). The grid must order by the
    ENTRY's date and stamp each tile with it."""
    from datetime import datetime, timezone

    from app.models import Entry, Photo

    # Newer entry, but its photo was "taken" years earlier.
    new_entry = Entry(
        journal_id=text_journal.id, title="Nieuw", body="",
        entry_date=datetime(2025, 3, 15, tzinfo=timezone.utc), timezone="UTC",
    )
    old_entry = Entry(
        journal_id=text_journal.id, title="Oud", body="",
        entry_date=datetime(2013, 2, 8, tzinfo=timezone.utc), timezone="UTC",
    )
    db_session.add_all([new_entry, old_entry])
    db_session.flush()
    def _photo(entry_id, name, sort_order, taken_at=None):
        return Photo(
            entry_id=entry_id, original_filename=name, storage_path=f"o/{name}",
            web_path=f"w/{name}", thumbnail_path=f"t/{name}", mime_type="image/jpeg",
            taken_at=taken_at, sort_order=sort_order,
        )

    db_session.add_all([
        _photo(new_entry.id, "a.jpg", 0, datetime(2012, 12, 22, tzinfo=timezone.utc)),
        _photo(new_entry.id, "b.jpg", 1, datetime(2011, 5, 14, tzinfo=timezone.utc)),
        _photo(old_entry.id, "c.jpg", 0),
    ])
    db_session.commit()

    body = authed_client.get("/api/photos").json()
    # Both photos of the newer entry come first, in sort_order, then the old one.
    assert [p["entry_id"] for p in body] == [new_entry.id, new_entry.id, old_entry.id]
    assert body[0]["display_date"].startswith("2025-03-15")
    assert body[2]["display_date"].startswith("2013-02-08")


def test_photos_grid_respects_limit(authed_client, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    for i in range(3):
        _create_entry_with_photo(authed_client, photo_journal.id, f"E{i}", date=f"2024:01:0{i + 1} 00:00:00")

    r = authed_client.get("/api/photos?limit=2")
    assert r.status_code == 200
    assert len(r.json()) == 2


def test_photos_grid_ties_on_effective_date_break_deterministically(authed_client, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    # Same taken_at on every photo (e.g. a Recepten day where nothing carries
    # EXIF and everything falls back to the same entry_date) — without a
    # tiebreaker, repeated identical requests could come back in different
    # orders and paging could reshuffle/repeat photos.
    same_date = "2024:06:01 12:00:00"
    ids = [
        _create_entry_with_photo(authed_client, photo_journal.id, f"E{i}", date=same_date)["photos"][0]["id"]
        for i in range(3)
    ]

    r1 = authed_client.get("/api/photos").json()
    r2 = authed_client.get("/api/photos").json()
    order1 = [p["id"] for p in r1]
    order2 = [p["id"] for p in r2]

    assert order1 == order2 == sorted(ids, reverse=True)


def test_photos_grid_filtered_by_journal(authed_client, db_session, respx_mock):
    import httpx
    from app.config import get_settings
    from app.models import Journal

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    journal_a = Journal(name="A")
    journal_b = Journal(name="B")
    db_session.add_all([journal_a, journal_b])
    db_session.commit()
    db_session.refresh(journal_a)
    db_session.refresh(journal_b)

    _create_entry_with_photo(authed_client, journal_a.id, "In A")
    _create_entry_with_photo(authed_client, journal_b.id, "In B")

    r = authed_client.get(f"/api/photos?journal_id={journal_a.id}")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1


def test_photos_grid_filtered_by_location_id_includes_merged_aliases(authed_client, db_session, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings
    from app.models import Location

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    canonical = Location(latitude=52.0, longitude=5.0, display_name="Thuis")
    alias = Location(latitude=1.0, longitude=1.0, display_name="Thuis (oud)", merged_into_id=None)
    other = Location(latitude=9.0, longitude=9.0, display_name="Elders")
    db_session.add_all([canonical, alias, other])
    db_session.commit()
    db_session.refresh(canonical)
    db_session.refresh(alias)
    db_session.refresh(other)

    at_canonical = _create_entry_with_photo(authed_client, photo_journal.id, "Bij canonical")
    at_alias = _create_entry_with_photo(authed_client, photo_journal.id, "Bij alias")
    at_other = _create_entry_with_photo(authed_client, photo_journal.id, "Elders")

    from app.models import Entry

    db_session.query(Entry).filter(Entry.id == at_canonical["id"]).update({"location_id": canonical.id})
    db_session.query(Entry).filter(Entry.id == at_alias["id"]).update({"location_id": alias.id})
    db_session.query(Entry).filter(Entry.id == at_other["id"]).update({"location_id": other.id})
    alias.merged_into_id = canonical.id
    db_session.add(alias)
    db_session.commit()

    r = authed_client.get(f"/api/photos?location_id={canonical.id}")
    assert r.status_code == 200
    entry_ids = {item["entry_id"] for item in r.json()}
    assert entry_ids == {at_canonical["id"], at_alias["id"]}
