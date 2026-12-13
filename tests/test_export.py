import io
import json
import zipfile

from app.models import Entry, ImportJob
from app.services.dayone_import import run_import_job
from tests.factories import make_jpeg_bytes


def _create_entry_with_photo(authed_client, journal_id, title, *, lat=52.0, lon=5.0, date="2024:06:01 12:00:00"):
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(journal_id), "title": title, "body": "Wat tekst hier."},
        files=[("photos", (f"{title}.jpg", make_jpeg_bytes(date=date, lat=lat, lon=lon), "image/jpeg"))],
    )
    assert r.status_code == 201
    return r.json()["entry"]


def test_export_dayone_requires_auth(client):
    assert client.get("/api/export/dayone").status_code == 401
    assert client.get("/api/export/json").status_code == 401


def test_export_dayone_unknown_journal_404(authed_client):
    assert authed_client.get("/api/export/dayone?journal_id=999999").status_code == 404


def test_export_dayone_zip_contains_entry_json_and_photo_file(authed_client, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    entry = _create_entry_with_photo(authed_client, photo_journal.id, "Strandwandeling")

    r = authed_client.get("/api/export/dayone")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        json_name = next(n for n in names if n.endswith(".json"))
        data = json.loads(zf.read(json_name))
        assert len(data["entries"]) == 1
        exported = data["entries"][0]
        assert exported["text"].startswith("Strandwandeling\n\n")
        assert exported["location"]["latitude"] == 52.0
        assert len(exported["photos"]) == 1

        photo_meta = exported["photos"][0]
        photo_member = f"photos/{photo_meta['md5']}.{photo_meta['type']}"
        assert photo_member in names
        assert len(zf.read(photo_member)) > 0

    assert entry["title"] == "Strandwandeling"  # sanity on the fixture itself


def test_export_dayone_scoped_to_one_journal(authed_client, db_session, text_journal, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    r1 = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "In tekstdagboek", "body": ""}
    )
    assert r1.status_code == 201
    _create_entry_with_photo(authed_client, photo_journal.id, "In fotodagboek")

    r = authed_client.get(f"/api/export/dayone?journal_id={text_journal.id}")
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        json_name = next(n for n in zf.namelist() if n.endswith(".json"))
        data = json.loads(zf.read(json_name))

    assert len(data["entries"]) == 1
    assert data["entries"][0]["text"] == "In tekstdagboek"


def test_export_json_returns_readable_dump_without_photo_bytes(authed_client, photo_journal, respx_mock):
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    _create_entry_with_photo(authed_client, photo_journal.id, "Museumbezoek")

    r = authed_client.get("/api/export/json")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json"

    data = r.json()
    assert len(data["entries"]) == 1
    entry = data["entries"][0]
    assert entry["title"] == "Museumbezoek"
    assert entry["journal"] == photo_journal.name
    assert entry["location"]["latitude"] == 52.0
    assert entry["photos"][0]["original_filename"] == "Museumbezoek.jpg"


def test_export_dayone_round_trips_through_the_importer(
    authed_client, db_session, test_session_factory, photo_journal, text_journal, respx_mock, tmp_path
):
    """The strongest correctness check: what export_dayone produces must be
    exactly what the importer accepts — export, then feed the zip straight
    back into run_import_job() against a different journal, and the entry
    should land with the same title/body/location/photo."""
    import httpx
    from app.config import get_settings

    settings = get_settings()
    respx_mock.get(f"{settings.photon_url}/reverse").mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    _create_entry_with_photo(authed_client, photo_journal.id, "Bergwandeling")

    r = authed_client.get("/api/export/dayone")
    assert r.status_code == 200
    zip_path = tmp_path / "roundtrip.zip"
    zip_path.write_bytes(r.content)

    # Exporting gives the entry a lasting id, so importing it on top of itself
    # is skipped. Remove it first, as when restoring on another server.
    db_session.expire_all()
    db_session.delete(db_session.query(Entry).one())
    db_session.commit()

    job = ImportJob(journal_id=text_journal.id, source_filename="roundtrip.zip", status="pending")
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    run_import_job(job.id, zip_path, test_session_factory)

    db_session.refresh(job)
    assert job.status == "done"
    assert job.failed_entries == 0

    reimported = db_session.query(Entry).filter(Entry.journal_id == text_journal.id).one()
    assert reimported.title == "Bergwandeling"
    assert reimported.body == "Wat tekst hier."
    assert reimported.location is not None
    assert len(reimported.photos) == 1
