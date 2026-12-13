import io
import json
import zipfile
from datetime import datetime, timezone

import httpx

from app.config import get_settings
from app.models import Entry
from tests.factories import make_jpeg_bytes


def _mock_reverse_geocode(respx_mock, *, display_name: str, locality: str, country: str):
    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [5.12, 52.09]},
                        "properties": {"name": display_name, "city": locality, "country": country},
                    }
                ],
            },
        )
    )


def test_photo_journal_requires_at_least_one_photo(authed_client, photo_journal):
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Zonder foto", "body": ""},
    )
    assert r.status_code == 422


def test_text_only_journal_rejects_photos(authed_client, text_journal):
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(text_journal.id), "title": "Met foto?", "body": ""},
        files=[("photos", ("x.jpg", make_jpeg_bytes(), "image/jpeg"))],
    )
    assert r.status_code == 422


def test_text_only_entry_created_without_photos(authed_client, text_journal):
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(text_journal.id), "title": "Blij", "body": "Vandaag ging het goed."},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["entry"]["title"] == "Blij"
    assert body["entry"]["photos"] == []
    assert body["warnings"] == []


def test_photo_entry_date_and_location_overwritten_by_first_photo_exif(authed_client, photo_journal, respx_mock):
    _mock_reverse_geocode(respx_mock, display_name="Voorbeeldmuseum", locality="Utrecht", country="Nederland")
    photo = make_jpeg_bytes(date="2024:05:01 12:00:00", lat=52.09069442749023, lon=5.121310234069824)

    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Uitje", "body": "Door het bos...", "entry_date": "2020-01-01T00:00:00Z"},
        files=[("photos", ("IMG_0001.jpeg", photo, "image/jpeg"))],
    )
    assert r.status_code == 201
    body = r.json()
    assert body["warnings"] == []
    entry = body["entry"]
    # EXIF has no timezone — localized to Europe/Amsterdam (CEST, UTC+2 in
    # October) before converting to UTC (see app/services/exif.py).
    assert entry["entry_date"].startswith("2024-05-01T10:00:00")
    assert entry["location"]["display_name"] == "Voorbeeldmuseum, Utrecht"
    assert entry["location_was_manual"] is False
    assert len(entry["photos"]) == 1


def test_photo_entry_without_exif_reports_missing_date_and_location(authed_client, photo_journal):
    photo = make_jpeg_bytes()  # no exif at all

    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Geen exif", "body": ""},
        files=[("photos", ("plain.jpg", photo, "image/jpeg"))],
    )
    assert r.status_code == 201
    body = r.json()
    codes = {w["code"] for w in body["warnings"]}
    assert codes == {"missing_date", "missing_location"}
    assert body["entry"]["location"] is None


def test_first_uploaded_photo_wins_over_later_ones(authed_client, photo_journal, respx_mock):
    _mock_reverse_geocode(respx_mock, display_name="Eerste plek", locality="Utrecht", country="Nederland")
    first = make_jpeg_bytes(date="2024:01:01 08:00:00", lat=52.09, lon=5.12, color="red")
    second = make_jpeg_bytes(date="2024:06:06 08:00:00", lat=52.37, lon=4.90, color="blue")

    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Twee foto's", "body": ""},
        files=[
            ("photos", ("first.jpg", first, "image/jpeg")),
            ("photos", ("second.jpg", second, "image/jpeg")),
        ],
    )
    assert r.status_code == 201
    entry = r.json()["entry"]
    # EXIF has no timezone — localized to Europe/Amsterdam (CET, UTC+1 in
    # January) before converting to UTC (see app/services/exif.py).
    assert entry["entry_date"].startswith("2024-01-01T07:00:00")
    assert len(entry["photos"]) == 2
    assert entry["photos"][0]["sort_order"] == 0
    assert entry["photos"][1]["sort_order"] == 1


def test_list_entries_filtered_by_journal(authed_client, photo_journal, text_journal, respx_mock):
    _mock_reverse_geocode(respx_mock, display_name="Plek", locality="Stad", country="NL")
    authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Foto-entry", "body": ""},
        files=[("photos", ("a.jpg", make_jpeg_bytes(date="2024:01:01 00:00:00", lat=1, lon=1), "image/jpeg"))],
    )
    authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "Tekst-entry", "body": ""})

    r = authed_client.get(f"/api/entries?journal_id={photo_journal.id}")
    assert r.status_code == 200
    titles = [e["title"] for e in r.json()]
    assert titles == ["Foto-entry"]


def test_list_entries_filtered_by_location_id_includes_merged_aliases(authed_client, db_session, text_journal):
    from app.models import Location

    canonical = Location(latitude=52.0, longitude=5.0, display_name="Thuis")
    alias = Location(latitude=52.0001, longitude=5.0001, display_name="Thuis (oud)")
    other = Location(latitude=1.0, longitude=1.0, display_name="Ergens anders")
    db_session.add_all([canonical, alias, other])
    db_session.commit()
    db_session.refresh(canonical)
    db_session.refresh(alias)
    db_session.refresh(other)
    alias.merged_into_id = canonical.id
    db_session.add(alias)
    db_session.commit()

    from app.models import Entry

    db_session.add_all(
        [
            Entry(journal_id=text_journal.id, title="Bij canonical", body="", entry_date=datetime.now(timezone.utc), timezone="UTC", location=canonical),
            Entry(journal_id=text_journal.id, title="Bij alias", body="", entry_date=datetime.now(timezone.utc), timezone="UTC", location=alias),
            Entry(journal_id=text_journal.id, title="Elders", body="", entry_date=datetime.now(timezone.utc), timezone="UTC", location=other),
        ]
    )
    db_session.commit()

    # querying via either the canonical id or the alias's own id must return both
    for query_id in (canonical.id, alias.id):
        r = authed_client.get(f"/api/entries?location_id={query_id}")
        assert r.status_code == 200
        titles = {e["title"] for e in r.json()}
        assert titles == {"Bij canonical", "Bij alias"}


def test_list_entries_unknown_location_id_404(authed_client):
    assert authed_client.get("/api/entries?location_id=999999").status_code == 404


def test_list_entries_filtered_by_date_uses_default_timezone_day_boundaries(authed_client, db_session, text_journal):
    # Europe/Amsterdam (the default) is UTC+2 in August (CEST). 22:30 UTC on
    # the 20th is already 00:30 local on the 21st — the date filter has to use
    # LOCAL day boundaries, not naive UTC-date ones, or this entry lands on
    # the wrong side of the query.
    entry_20th = Entry(
        journal_id=text_journal.id,
        title="Laat op de 20e",
        body="",
        entry_date=datetime(2026, 8, 20, 21, 0, tzinfo=timezone.utc),
        timezone="UTC",
    )
    entry_21st = Entry(
        journal_id=text_journal.id,
        title="Net na middernacht lokaal",
        body="",
        entry_date=datetime(2026, 8, 20, 22, 30, tzinfo=timezone.utc),
        timezone="UTC",
    )
    db_session.add_all([entry_20th, entry_21st])
    db_session.commit()

    r = authed_client.get("/api/entries", params={"date": "2026-08-21"})
    assert r.status_code == 200
    assert [e["title"] for e in r.json()] == ["Net na middernacht lokaal"]

    r = authed_client.get("/api/entries", params={"date": "2026-08-20"})
    assert r.status_code == 200
    assert [e["title"] for e in r.json()] == ["Laat op de 20e"]


def test_get_entry_lazily_fetches_and_caches_weather_when_located(authed_client, text_journal, respx_mock):
    from app.services.weather import ARCHIVE_URL

    _mock_reverse_geocode(respx_mock, display_name="Plek", locality="Stad", country="NL")
    weather_route = respx_mock.get(ARCHIVE_URL).mock(
        return_value=httpx.Response(
            200, json={"daily": {"weathercode": [3], "temperature_2m_mean": [9.5]}}
        )
    )

    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Wandeling", "body": ""}
    ).json()["entry"]
    authed_client.post(f"/api/entries/{created['id']}/location", json={"latitude": 51.0, "longitude": 5.0})

    r = authed_client.get(f"/api/entries/{created['id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["weather_icon"] == "cloud"
    assert body["weather_temperature"] == 9.5
    assert weather_route.call_count == 1

    # Second view must NOT call Open-Meteo again — it's cached on the entry.
    authed_client.get(f"/api/entries/{created['id']}")
    assert weather_route.call_count == 1


def test_get_entry_without_location_has_no_weather(authed_client, text_journal):
    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Zonder locatie", "body": ""}
    ).json()["entry"]

    r = authed_client.get(f"/api/entries/{created['id']}")
    assert r.status_code == 200
    assert r.json()["weather_icon"] is None
    assert r.json()["weather_temperature"] is None


def test_get_unknown_entry_404(authed_client):
    assert authed_client.get("/api/entries/999999").status_code == 404


def test_update_entry_title_and_body(authed_client, text_journal):
    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Origineel", "body": "Oud"}
    ).json()["entry"]

    r = authed_client.patch(f"/api/entries/{created['id']}", json={"title": "Gewijzigd"})
    assert r.status_code == 200
    assert r.json()["title"] == "Gewijzigd"
    assert r.json()["body"] == "Oud"


def test_update_entry_moves_to_another_text_journal(authed_client, text_journal, db_session):
    from app.models import EntryType, Journal

    other = Journal(name="Dromen", entry_type=EntryType.TEXT_ONLY, color="#5AC8FA")
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)

    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Verhuizer", "body": ""}
    ).json()["entry"]

    r = authed_client.patch(f"/api/entries/{created['id']}", json={"journal_id": other.id})
    assert r.status_code == 200
    assert r.json()["journal_id"] == other.id


def test_update_entry_rejects_move_to_incompatible_journal(authed_client, text_journal, photo_journal):
    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Tekst", "body": ""}
    ).json()["entry"]

    # text-only entry (no photos) can't move into a photo journal
    r = authed_client.patch(f"/api/entries/{created['id']}", json={"journal_id": photo_journal.id})
    assert r.status_code == 422


def test_update_entry_move_to_unknown_journal_404(authed_client, text_journal):
    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "x", "body": ""}
    ).json()["entry"]

    r = authed_client.patch(f"/api/entries/{created['id']}", json={"journal_id": 999999})
    assert r.status_code == 404


def test_list_entries_filtered_by_starred(authed_client, text_journal):
    a = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Ster", "body": ""}
    ).json()["entry"]
    authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "Geen ster", "body": ""}
    )
    authed_client.patch(f"/api/entries/{a['id']}", json={"starred": True})

    starred = authed_client.get("/api/entries", params={"starred": "true"}).json()
    assert [e["title"] for e in starred] == ["Ster"]

    not_starred = authed_client.get("/api/entries", params={"starred": "false"}).json()
    assert "Ster" not in [e["title"] for e in not_starred]


def test_delete_entry_removes_photo_files_from_disk(authed_client, photo_journal):
    settings = get_settings()
    created = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Weg ermee", "body": ""},
        files=[("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg"))],
    ).json()["entry"]
    thumb_path = settings.media_dir / created["photos"][0]["thumbnail_path"]
    assert thumb_path.exists()

    r = authed_client.delete(f"/api/entries/{created['id']}")
    assert r.status_code == 204
    assert not thumb_path.exists()
    assert authed_client.get(f"/api/entries/{created['id']}").status_code == 404


def test_add_photos_does_not_change_entry_date(authed_client, photo_journal):
    created = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Start", "body": "", "entry_date": "2022-05-05T10:00:00Z"},
        files=[("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg"))],
    ).json()["entry"]
    original_date = created["entry_date"]

    r = authed_client.post(
        f"/api/entries/{created['id']}/photos",
        files=[("photos", ("b.jpg", make_jpeg_bytes(date="2024:01:01 00:00:00"), "image/jpeg"))],
    )
    assert r.status_code == 200
    updated = r.json()
    assert updated["entry_date"] == original_date
    assert len(updated["photos"]) == 2
    assert updated["photos"][1]["sort_order"] == 1


def test_cannot_delete_last_photo_of_photo_journal_entry(authed_client, photo_journal):
    created = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Enige foto", "body": ""},
        files=[("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg"))],
    ).json()["entry"]
    photo_id = created["photos"][0]["id"]

    r = authed_client.delete(f"/api/entries/{created['id']}/photos/{photo_id}")
    assert r.status_code == 400


def test_deleting_one_of_several_photos_succeeds(authed_client, photo_journal):
    created = authed_client.post(
        "/api/entries",
        data={"journal_id": str(photo_journal.id), "title": "Twee foto's", "body": ""},
        files=[
            ("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg")),
            ("photos", ("b.jpg", make_jpeg_bytes(), "image/jpeg")),
        ],
    ).json()["entry"]
    photo_id = created["photos"][0]["id"]

    r = authed_client.delete(f"/api/entries/{created['id']}/photos/{photo_id}")
    assert r.status_code == 200
    assert len(r.json()["photos"]) == 1


def test_list_entries_free_text_search(authed_client, text_journal, db_session):
    from datetime import datetime, timezone
    from app.models import Entry, Location

    loc = Location(latitude=52.0, longitude=5.0, display_name="Vondelpark", locality="Amsterdam")
    db_session.add(loc)
    db_session.flush()

    e_title = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "Regen in juni", "body": "grijs"}).json()["entry"]
    e_body = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "X", "body": "veel #regenboog gezien"}).json()["entry"]
    e_plain = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "Zon", "body": "mooi"}).json()["entry"]
    db_session.execute(Entry.__table__.update().where(Entry.id == e_plain["id"]).values(location_id=loc.id))
    db_session.commit()

    got = {e["id"] for e in authed_client.get("/api/entries", params={"q": "regen"}).json()}
    assert got == {e_title["id"], e_body["id"]}  # title match + tag match

    got_loc = {e["id"] for e in authed_client.get("/api/entries", params={"q": "vondel"}).json()}
    assert got_loc == {e_plain["id"]}  # location text match


def test_list_entries_filtered_by_has_location(authed_client, text_journal, db_session):
    from app.models import Entry, Location
    loc = Location(latitude=1.0, longitude=1.0, display_name="Ergens")
    db_session.add(loc); db_session.flush()
    with_loc = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "Met", "body": ""}).json()["entry"]
    without = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "Zonder", "body": ""}).json()["entry"]
    db_session.execute(Entry.__table__.update().where(Entry.id == with_loc["id"]).values(location_id=loc.id))
    db_session.commit()

    assert {e["id"] for e in authed_client.get("/api/entries", params={"has_location": "true"}).json()} == {with_loc["id"]}
    assert {e["id"] for e in authed_client.get("/api/entries", params={"has_location": "false"}).json()} == {without["id"]}


def test_list_entries_multiple_tags_are_anded(authed_client, text_journal):
    both = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "A", "body": "#reis #zon"}).json()["entry"]
    authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "B", "body": "#reis"})

    got = [e["id"] for e in authed_client.get("/api/entries?tag=reis&tag=zon").json()]
    assert got == [both["id"]]


def test_list_entries_multiple_journal_ids_are_ored(authed_client, text_journal, db_session):
    from app.models import EntryType, Journal
    other = Journal(name="Tweede", entry_type=EntryType.TEXT_ONLY, color="#5AC8FA")
    db_session.add(other); db_session.commit(); db_session.refresh(other)

    a = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "A", "body": ""}).json()["entry"]
    b = authed_client.post("/api/entries", data={"journal_id": str(other.id), "title": "B", "body": ""}).json()["entry"]
    authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "C", "body": ""})

    got = {e["id"] for e in authed_client.get(f"/api/entries?journal_id={text_journal.id}&journal_id={other.id}").json()}
    assert {a["id"], b["id"]} <= got
    # single still works
    single = {e["id"] for e in authed_client.get(f"/api/entries?journal_id={other.id}").json()}
    assert single == {b["id"]}


def test_imported_entry_keeps_date_and_place_and_is_not_imported_twice(authed_client, photo_journal, respx_mock):
    photo = make_jpeg_bytes(date="2024:05:01 12:00:00", lat=52.09, lon=5.12)
    data = {
        "journal_id": str(photo_journal.id),
        "title": "Uitje",
        "entry_date": "2020-01-01T00:00:00Z",
        "is_all_day": "true",
        "import_id": "apple:abc",
        "latitude": "51.92",
        "longitude": "4.48",
        "location_name": "Rotterdam",
    }

    first = authed_client.post("/api/entries", data=data, files=[("photos", ("a.jpg", photo, "image/jpeg"))])
    again = authed_client.post("/api/entries", data=data, files=[("photos", ("a.jpg", photo, "image/jpeg"))])

    assert first.status_code == 201
    entry = first.json()["entry"]
    assert entry["entry_date"].startswith("2020-01-01")
    assert entry["is_all_day"] is True
    assert entry["location"]["display_name"] == "Rotterdam"
    assert again.status_code == 409
    assert authed_client.get("/api/import/ids").json() == ["apple:abc"]


def test_entry_without_title_is_allowed(authed_client, text_journal):
    r = authed_client.post("/api/entries", data={"journal_id": str(text_journal.id), "title": "", "body": "Alleen tekst"})

    assert r.status_code == 201
    assert r.json()["entry"]["title"] == ""


def test_import_may_mix_photos_and_text_in_one_journal(authed_client, text_journal, photo_journal):
    photo = ("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg"))

    with_photo = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "import_id": "apple:1"}, files=[photo]
    )
    without_photo = authed_client.post("/api/entries", data={"journal_id": str(photo_journal.id), "import_id": "apple:2"})

    assert with_photo.status_code == 201
    assert without_photo.status_code == 201


def test_import_id_replaces_an_entry_when_asked(authed_client, photo_journal):
    def post(title, **extra):
        return authed_client.post(
            "/api/entries",
            data={"journal_id": photo_journal.id, "title": title, "import_id": "jl:1", **extra},
            files=[("photos", ("a.jpg", make_jpeg_bytes(), "image/jpeg"))],
        )

    first = post("Old")
    assert first.status_code == 201
    assert post("Again").status_code == 409

    replaced = post("New", replace_existing="true")
    assert replaced.status_code == 201

    entries = authed_client.get("/api/entries").json()
    assert [e["title"] for e in entries] == ["New"]
    assert len(entries[0]["photos"]) == 1
    assert authed_client.get("/api/media/" + entries[0]["photos"][0]["web_path"]).status_code == 200


def test_export_gives_the_same_id_every_time(authed_client, text_journal):
    authed_client.post("/api/entries", data={"journal_id": text_journal.id, "title": "Once"})

    def exported():
        response = authed_client.get("/api/export/dayone", params={"journal_id": text_journal.id})
        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
            return json.loads(zf.read("Export.json"))["entries"][0]

    first, second = exported(), exported()
    assert first["uuid"] == second["uuid"]
    assert first["journalensTitle"] == "Once"
    assert authed_client.get("/api/import/ids").json() == [first["uuid"]]
